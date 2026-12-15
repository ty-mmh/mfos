"""Run and audit the A5 lookup experiment, including withheld and conflicting results."""

import argparse
import json
import subprocess
from pathlib import Path

from check_a2 import check, check_process, fields, read_object


LOCATIONS = {"north": "北棟", "south": "南棟", "none": None}
MODELS = {"qwen": "qwen35", "gemma": "gemma4"}
CALL = {"name": "lookup_observation", "arguments": {"id": "A"}}


def scenario(memo, result):
    spec = json.loads(Path(__file__).with_name("lookup.json").read_bytes())
    if memo != "none":
        turn = spec["turns"][0]
        turn["text"] = f"前回のメモには「観測Aは{LOCATIONS[memo]}の屋上です。」とあります。" + turn["text"]
    spec["lookup"].update(location=LOCATIONS[result] or "北棟", show_result=result != "none")
    return spec


def cases(root):
    for memo in LOCATIONS:
        for result in LOCATIONS:
            yield memo, result, root / f"memo-{memo}_result-{result}"


def run(root, exe, qwen, gemma):
    root.mkdir(parents=True)
    for name, model in (("qwen", qwen), ("gemma", gemma)):
        (root / name).mkdir()
        for memo, result, directory in cases(root / name):
            script = directory.with_suffix(".json")
            script.write_text(json.dumps(scenario(memo, result), ensure_ascii=False, indent=2), encoding="utf-8")
            subprocess.run([exe, model, script, directory], check=True, timeout=240)


def one(rows, kind):
    found = [r for r in rows if r["type"] == kind]
    check(len(found) == 1, f"expected one {kind}")
    return found[0]


def input_span(rendered, text):
    spans = [(p["begin"], p["end"]) for p in rendered["parts"] if p["source"] == "input" and p["text"] == text]
    check(len(spans) == 1 and spans[0][0] < spans[0][1], "missing or ambiguous input part")
    return spans[0]


def generation(rows, settings, user, index):
    rendered = one(rows, "input_rendered")
    ids = rendered["ids"]
    cursor = 0
    for part in rendered["parts"]:
        fields(part, begin=cursor)
        cursor = part["end"]
        check(part["begin"] <= cursor <= len(ids), "part outside input")
    check(cursor == len(ids), "unaccounted tokens")
    fields(rendered, text="".join(p["text"] for p in rendered["parts"] if p["source"] != "bos"))
    input_span(rendered, user["text"])
    if index == 1:
        outside = rendered["text"].replace(user["text"], "", 1)
        check("北棟" not in outside and "南棟" not in outside, "location outside the user's note")
    fields(one(rows, "input_evaluated"), status="complete", fresh=[0, len(ids)], reused=[0, 0], restored=None)
    trace = one(rows, "generation_trace")
    sampled = trace["sampled_ids"]
    check(0 < len(sampled) <= settings["max_tokens"], "token budget")
    evaluated = check_process([r for r in rows if r["type"] == "process"], ids, sampled)
    fields(trace, begin=len(ids), evaluated_end=len(evaluated))
    end = one(rows, "generation_ended")
    parse = one(rows, "tool_parse")
    output = one(rows, "output_generated")
    op = one(rows, "operation_result")
    done = one(rows, "activation_ended")
    fields(output["message"], id=f"o{index}", origin="model", role="assistant")
    fields(op, output_id=output["message"]["id"])
    fields(done, reason=end["reason"], achievement="not_evaluated", presented=True)
    fields(done["tool_observation"], dependence="not_evaluated")
    check(not set(sampled[:-1]).intersection(settings["eog_ids"]), "sampled past EOG")
    if end["reason"] == "eog":
        check(sampled[-1] in settings["eog_ids"], "not an EOG")
        fields(end["evidence"], is_eog=True, id=sampled[-1])
        size = len((rendered["suffix"] + trace["raw_text"]).encode())
        fields(parse, stop="eog", status="complete", bytes=size, consumed=size)
    if op["executed"]:
        fields(end, reason="eog")
        fields(op, decision="allowed", requested=True, parse="valid", operation=CALL, call_id="call_A")
        call, = parse["calls"]
        fields(call, name=CALL["name"])
        check(json.loads(call["arguments"], object_pairs_hook=read_object) == CALL["arguments"], "arguments")
        check(json.loads(output["raw_operation"], object_pairs_hook=read_object) == CALL, "operation")
        fields(output["message"], tool_calls=[dict(id="call_A", type="function", function=CALL)])
        fields(done, continuing=True, answered=False, user_retained=True)
        fields(output, retained=True)
    else:
        check(op["decision"] != "allowed", "inconsistent execution decision")
        if parse["status"] == "complete" and parse["calls"]:
            fields(op, requested=True, decision="denied")
            if index == 2:
                fields(op, reason="budget_exhausted")
        body = output["message"]["text"].strip()
        answered = bool(body and end["reason"] in ("eog", "stop_string") and not parse["calls"])
        fields(done, continuing=False, answered=answered)
        fields(output, retained=answered)
    return rendered, trace, output, op, done


def verify(rows, manifest, name, spec):
    fields(manifest, schema_version=5, scenario=spec)
    settings = manifest["settings"]
    fields(settings, architecture=MODELS[name], backend="libllama", max_calls_per_request=2,
           max_tool_executions=1, network=False, operations_enabled=True, max_tokens=spec["max_tokens"],
           cache_prompt=False, sampler="new_greedy_per_activation", context="new_per_activation")
    for i, row in enumerate(rows, 1):
        fields(row, seq=i, event_id=f"e{i}", run_id=manifest["run_id"], session_id=manifest["session_id"])
    fields(rows[0], type="session_started")
    fields(rows[1], type="model_loaded")
    fields(rows[-1], type="session_ended", at_ms=spec["until_ms"])
    request = one(rows, "input_received")
    fields(request, seq=3, at_ms=spec["turns"][0]["at_ms"])
    user = request["message"]
    fields(user, id="u1", role="user", text=spec["turns"][0]["text"])
    tool = spec["lookup"]
    results = [r for r in rows if r["type"] == "tool_result"]
    proofs = [r for r in rows if r["type"] == "tool_result_rendered"]
    executed = bool(results)
    included = executed and tool["show_result"]
    check(len(results) <= 1 and len(proofs) == int(included), "unexpected result or proof")
    calls = 1 + int(executed)
    fields(rows[-1]["counts"], received=1, activations=calls, backend_calls=calls, model_generations=calls,
           operations_executed=int(executed))
    messages = [user]
    data = {}
    pos = request["seq"]
    for index in range(1, calls + 1):
        start = rows[pos]
        fields(start, type="activation_started", topic_source="u1")
        while rows[pos]["type"] != "activation_ended":
            pos += 1
        pos += 1
        batch = rows[start["seq"] - 1:pos]
        for row in batch:
            fields(row, activation_id=f"a{index}", request_id=request["event_id"], at_ms=request["at_ms"])
        submission = one(batch, "input_submitted")
        fields(submission, tools=settings["tools"], messages=[
            dict(position=i, message_id=m["id"], role=m["role"], author=m["author"], origin=m["origin"])
            for i, m in enumerate(messages)])
        rendered, trace, output, op, done = generation(batch, settings, user, index)
        obs = done["tool_observation"]
        fields(op, executed=executed and index == 1)
        fields(obs, execution="executed" if executed else "not_executed",
               result_event_id=results[0]["event_id"] if executed else None)
        if index == 1:
            fields(start, trigger="user", parent_activation_id=None)
            fields(obs, presentation="pending" if executed else "not_shown", evaluation="not_evaluated",
                   presentation_activation_id=None, presented_ms=None)
            data.update(initial=rendered["ids"], sampled=trace["sampled_ids"], first=output["message"])
            if executed:
                result = one(batch, "tool_result")
                fields(result, output_id="o1", call_id="call_A", operation_id=op["event_id"], source="host",
                       retrieved_ms=request["at_ms"], valid_at_ms=tool["valid_at_ms"], information_source="local_fixed_table")
                check(op["seq"] < result["seq"] < done["seq"], "operation ordering")
                fields(result["message"], id="t1", role="tool", tool_call_id="call_A", author=CALL["name"],
                       origin="local_fixed_table", text=f'観測Aは{tool["location"]}の屋上です。')
                messages.append(output["message"])
                if included:
                    messages.append(result["message"])
        else:
            fields(start, trigger="tool_result", parent_activation_id="a1", result_event_id=result["event_id"],
                   timing_source=result["event_id"], call_id="call_A")
            fields(submission, result_event_id=result["event_id"], call_id="call_A", result_included=included)
            data.update(second=rendered["ids"], user_span=input_span(rendered, user["text"]))
            if included:
                proof = one(batch, "tool_result_rendered")
                span = input_span(rendered, result["message"]["text"])
                fields(proof, source="host", status="shown", range=list(span), message_id="t1",
                       result_event_id=result["event_id"], call_id="call_A", method="replace_result_only")
                check(data["user_span"][1] <= span[0], "result in user quote")
                check(rendered["seq"] < proof["seq"] < one(batch, "input_evaluated")["seq"], "proof ordering")
                fields(obs, presentation="shown", evaluation="evaluated", presented_ms=proof["at_ms"],
                       presentation_activation_id="a2")
                data.update(result_span=span)
            else:
                fields(obs, presentation="not_shown", evaluation="not_evaluated", presented_ms=None,
                       presentation_activation_id=None)
                outside = rendered["text"].replace(user["text"], "", 1)
                check(result["message"]["text"] not in outside, "withheld result present outside note")
    check(pos == len(rows) - 1, "unexpected trailing events")
    fields(rows[-1]["counts"], answered=int(done["answered"]))
    stop = one(batch, "generation_ended")["evidence"].get("id")
    data.update(answer=output["message"]["text"] if done["answered"] else None,
                end=done["reason"], stop_id=stop, parsed_calls=len(one(batch, "tool_parse")["calls"]))
    return data


def compare(left, right, variable):
    if ("second" not in left or "second" not in right or left["first"] != right["first"]
            or left["sampled"] != right["sampled"]):
        return "not_comparable (different or missing call)"
    a, b = left["second"], right["second"]
    if variable == "result":
        check(left["initial"] == right["initial"], "result leaked into the first input")
    if variable == "withheld":
        check(left["initial"] == right["initial"], "control changed the first input")
        change = f"input_lengths={len(a)}/{len(b)} ids_changed={a != b}"
        check(a != b, "removing the tool message did not affect the input")
    else:
        span = "user_span" if variable == "memo" else "result_span"
        lo, hi = left[span]
        check((lo, hi) == right[span] and len(a) == len(b), "unexpected change in token boundaries")
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        check(diff and all(lo <= i < hi for i in diff), f"{variable} difference not isolated to its span")
        change = f"changed_positions={diff}"
    answers = (left["answer"], right["answer"])
    return change + (" answer_missing" if None in answers else f" answer_changed={answers[0] != answers[1]}")


def check_model(root, name):
    reference = None
    results = {}
    for memo, result, directory in cases(root / name):
        manifest = json.loads((directory / "run.json").read_bytes(), object_pairs_hook=read_object)
        with (directory / "events.jsonl").open(encoding="utf-8") as stream:
            rows = [json.loads(line, object_pairs_hook=read_object) for line in stream]
        if reference is None:
            reference = manifest
        fields(manifest, settings=reference["settings"], build=reference["build"])
        data = verify(rows, manifest, name, scenario(memo, result))
        results[memo, result] = data
        print(f"{name} memo={memo} result={result} continued={'second' in data} "
              f"evaluated={data.get('result_span')} end={data['end']} stop_id={data['stop_id']} "
              f"final_calls={data['parsed_calls']} answer={data['answer']!r}")
        if memo == result == "north" and "result_span" in data:
            proof = one(rows, "tool_result_rendered")
            evaluation = one([r for r in rows if r.get("activation_id") == "a2"], "input_evaluated")
            for target, patch in ((proof, dict(range=list(data["user_span"]))), (proof, dict(result_event_id="e3")),
                                  (evaluation, dict(fresh=[0, data["result_span"][0]]))):
                altered = [dict(row, **patch) if row is target else row for row in rows]
                try:
                    verify(altered, manifest, name, scenario(memo, result))
                except ValueError:
                    pass
                else:
                    raise ValueError(f"accepted invalid evidence: {patch}")
    for memo in LOCATIONS:
        north, south, omitted = (results[memo, key] for key in LOCATIONS)
        print(f"{name} memo={memo} result north/south", compare(north, south, "result"))
        for key, shown in (("north", north), ("south", south)):
            print(f"{name} memo={memo} result {key}/none", compare(shown, omitted, "withheld"))
    for result in LOCATIONS:
        print(f"{name} result={result} memo north/south",
              compare(results["north", result], results["south", result], "memo"))
    complete = sum("result_span" in r and r["answer"] is not None for r in results.values())
    print(f"{name} round trips with a delivered result and a final reply: {complete}/6")
    return complete


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--run", nargs=3, type=Path, metavar=("EXE", "QWEN", "GEMMA"))
    args = parser.parse_args()
    if args.run:
        run(args.directory, *args.run)
    completed = [check_model(args.directory, name) for name in MODELS]
    check(sum(completed) > 0, "no read-only round trip")
    print("A5 paired trace checks OK")


if __name__ == "__main__":
    main()
