"""Check a completed A2 trace independently of libllama or the original model."""

import argparse
import json
import math
import re
import sys
from pathlib import Path


def check(ok, message):
    if not ok:
        raise ValueError(message)


def fields(record, **expected):
    for key, value in expected.items():
        check(type(record[key]) is type(value) and record[key] == value,
              f"{record.get('type', 'record')}.{key} mismatch")


def read_object(pairs):
    data = dict(pairs)
    check(len(data) == len(pairs), "duplicate JSON key")
    return data


def boundary(previous, current):
    if previous is None:
        return 0, None
    n = 0
    while n < min(len(previous), len(current)) and previous[n] == current[n]:
        n += 1
    if n == len(previous) == len(current):
        return n, None
    return n, {"position": n, "previous_id": previous[n] if n < len(previous) else None,
               "current_id": current[n] if n < len(current) else None}


def check_ranges(evaluation, prefix, length):
    restored = evaluation["restored"]
    reused = evaluation["reused"][1]
    check(0 <= reused <= (0 if restored is None else restored) <= prefix, "invalid cache bounds")
    fields(evaluation, status="complete", reused=[0, reused], fresh=[reused, length])


def self_test():
    old = list(range(51))
    new = old[:50] + [100] * 92
    n, diff = boundary(old, new)
    check(n == 50 and diff == {"position": 50, "previous_id": 50, "current_id": 100}, "mismatch")
    check_ranges(dict(status="complete", restored=50, reused=[0, 49], fresh=[49, 142]), n, len(new))
    check(boundary([1], [1, 2]) == (1, dict(position=1, previous_id=None, current_id=2)), "old end")
    check(boundary([1, 2], [1]) == (1, dict(position=1, previous_id=2, current_id=None)), "new end")
    check(boundary([1], [1]) == (1, None), "equal inputs")
    batch = dict(begin=0, end=2, ids=[10, 11], before=[-1, -1], after=[1, 1],
                 phase="input", rc=0, evaluated="complete")
    check_process([batch], [10, 11], [12])
    for invalid in (dict(rc=2), dict(evaluated="unknown"), dict(ids=[10, 12]), dict(begin=1)):
        try:
            check_process([{**batch, **invalid}], [10, 11], [12])
        except ValueError:
            continue
        raise ValueError(f"accepted invalid batch {invalid}")


def check_parts(rendered, user, eog_ids):
    ids = rendered["ids"]
    text, cursor = "", 0
    inputs, controls = [], []
    for part in rendered["parts"]:
        end = part["end"]
        check(part["begin"] == cursor <= end <= len(ids), "part positions")
        source = part["source"]
        check(source in ("template", "input", "bos", "eos"), "unknown part source")
        if source in ("template", "input"):
            text += part["text"]
            (inputs if source == "input" else controls).extend(ids[cursor:end])
        cursor = end
    check(cursor == len(ids) and text == rendered["text"] and text.endswith(rendered["suffix"]), "rendering")
    check(user in text and inputs, "user input missing")
    if user == "<|im_end|>":
        check(any(p["source"] == "input" and user in p["text"] and p["begin"] < p["end"]
                  for p in rendered["parts"]), "control spelling not marked as input")
        check(eog_ids.intersection(controls) and not eog_ids.intersection(inputs), "special token leakage")


def check_process(calls, ids, sampled):
    evaluated = ids + sampled[:-1]
    cursor, memory = 0, [-1, -1]
    for call in calls:
        end = call["end"]
        prompt = cursor < len(ids)
        check(cursor < end <= (len(ids) if prompt else len(evaluated)), "batch bounds")
        fields(call, phase="input" if prompt else "generation", rc=0, begin=cursor, evaluated="complete",
               ids=evaluated[cursor:end], before=memory)
        memory = call["after"]
        # Hybrid memory can retain only the final position even after a successful full batch.
        check(len(memory) == 2 and 0 <= memory[0] <= memory[1] == end - 1, "memory positions")
        cursor = end
    check(cursor == len(evaluated), "incomplete evaluation")
    return evaluated


def verify(directory):
    run = json.loads((directory / "run.json").read_text(encoding="utf-8"), object_pairs_hook=read_object)
    fields(run, schema_version=2)
    settings, scenario = run["settings"], run["scenario"]
    fields(settings, backend="libllama", n_ctx=8192, n_seq_max=1, cache_prompt=False,
           chat_input_special=False, enable_thinking=False, temperature=0, seed=42,
           max_tokens=scenario["max_tokens"], context="new_per_activation", sampler="new_greedy_per_activation")
    for key in ("model_sha256", "template_sha256", "embedded_template_sha256"):
        check(re.fullmatch("[0-9a-f]{64}", settings[key]), key)
    limit, eog_ids = settings["max_tokens"], set(settings["eog_ids"])
    turns = scenario["turns"]
    standard = len(turns) == 2 and limit == 160 and not scenario["stop_strings"] and not scenario["history"]
    check(type(limit) is int and 1 <= limit <= 160 and turns, "turn count or budget")
    with (directory / "events.jsonl").open(encoding="utf-8") as stream:
        rows = [json.loads(line, object_pairs_hook=read_object) for line in stream]
    for i, row in enumerate(rows, 1):
        fields(row, seq=i, event_id=f"e{i}", run_id=run["run_id"], session_id=run["session_id"])
    fields(rows[0], type="session_started", at_ms=0)
    fields(rows[1], type="model_loaded")
    fields(rows[-1], type="session_ended", at_ms=scenario["until_ms"])
    starts = [i for i, row in enumerate(rows) if row["type"] == "input_received"] + [len(rows) - 1]
    check(len(starts) == len(turns) + 1, "missing or extra inputs")
    imports = rows[2:starts[0]]
    check(all(e["type"] == "history_imported" for e in imports)
          and [e["message"] for e in imports] == scenario["history"], "imported history")
    history = []
    for m in scenario["history"]:
        if m["origin"] == "replacement":
            history[history.index(m["replaces"])] = m["id"]
        else:
            history.append(m["id"])
    answers, report, previous = [], [], None
    for i, turn in enumerate(turns):
        receipt, *events = rows[starts[i]:starts[i + 1]]
        fields(receipt, at_ms=turn["at_ms"])
        fields(receipt["message"], text=turn["text"], role="user", origin="user")
        for event in events:
            fields(event, activation_id=f"a{i + 1}", request_id=receipt["event_id"], at_ms=turn["at_ms"])
        by_type = {e["type"]: e for e in events if e["type"] != "process"}
        calls = [e for e in events if e["type"] == "process"]
        check(len(events) == len(by_type) + len(calls), "duplicate activation event")
        fields(events[0], type="activation_started")
        fields(by_type["context_created"], memory=[-1, -1], n_ctx=8192)
        messages = history + [receipt["message"]["id"]]
        fields(by_type["input_assembled"], message_count=len(messages))
        fields(by_type["input_submitted"], messages=[dict(message_id=m, position=j) for j, m in enumerate(messages)])
        rendered, evaluation, trace = (by_type[t] for t in ("input_rendered", "input_evaluated", "generation_trace"))
        ids, sampled = rendered["ids"], trace["sampled_ids"]
        check(ids and 0 < len(sampled) <= limit and all(type(t) is int and t >= 0 for t in ids + sampled), "tokens")
        check_parts(rendered, turn["text"], eog_ids)
        if standard and i == 1:
            check(answers and answers[0] in rendered["text"], "first answer missing from second input")
        prefix, diff = boundary(previous, ids)
        fields(rendered, common_prefix=prefix, first_difference=diff)
        fields(evaluation, restored=None, reused=[0, 0])
        check_ranges(evaluation, prefix, len(ids))
        previous = check_process(calls, ids, sampled)
        fields(trace, begin=len(ids), evaluated_end=len(previous))
        expected = ["activation_started", "input_assembled", "input_submitted", "input_rendered", "context_created"]
        expected += ["process" for call in calls if call["phase"] == "input"] + ["input_evaluated"]
        expected += ["process" for call in calls if call["phase"] == "generation"]
        expected += ["generation_trace", "output_generated", "generation_ended", "operation_result", "activation_ended"]
        check([e["type"] for e in events] == expected, "event order")
        output, end = by_type["output_generated"], by_type["generation_ended"]
        reason = end["reason"]
        check(reason in ("eog", "stop_string", "token_limit"), "unexpected stop reason")
        fields(end["evidence"], id=sampled[-1], is_eog=reason == "eog")
        check((sampled[-1] in eog_ids) == (reason == "eog") and not eog_ids.intersection(sampled[:-1]), "EOG")
        check(reason != "token_limit" or len(sampled) == limit, "early token limit")
        answer = output["message"]["text"]
        retained = reason != "token_limit" and bool(answer.strip(" \t\r\n"))
        if reason == "stop_string":
            stop = end["evidence"]["stop_string"]
            offset = end["evidence"]["byte_offset"]
            check(stop and stop in scenario["stop_strings"] + rendered["template_stops"], "unconfigured stop")
            check(trace["raw_text"].encode().find(stop.encode()) == offset >= 0, "stop offset")
            check(stop not in answer, "stop leaked into answer")
        if reason == "eog":
            check(end["evidence"]["piece"], "missing EOG piece")
        if standard:
            check(answer and answer in trace["raw_text"], "visible answer missing from generated text")
        fields(output, retained=retained)
        fields(output["message"], origin="model", role="assistant")
        fields(by_type["operation_result"], executed=False)
        fields(events[-1], type="activation_ended", backend_called=True, presented=True, answered=retained, reason=reason)
        if retained:
            history = messages + [output["message"]["id"]]
            answers.append(answer)
        ttft, speed = trace["first_visible_ms"], trace["tokens_per_second"]
        if standard:
            check(all(math.isfinite(x) and x > 0 for x in (ttft, speed)), "missing performance data")
        report.append(f"  a{i + 1} input={len(ids)} sampled={len(sampled)} LCP={prefix} reused=0 "
                      f"TTFT_ms={ttft} tok/s={speed} stop={reason}\n  {answer}")
    fields(rows[-1]["counts"], received=len(turns), activations=len(turns), backend_calls=len(turns),
           model_generations=len(turns), fixed_outputs=0, answered=len(answers), operations_executed=0)
    if standard:
        check(len(answers) == 2 and previous and prefix > 0, "incomplete two-turn comparison")
    print(directory, "trace OK", *report, sep="\n")
    if standard:
        print("  answer quality", ["すずらん" in s and (i == 0 or "21:50" in s) for i, s in enumerate(answers)])


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="*", type=Path)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if not (args.runs or args.self_test):
        parser.error("provide a run directory or --self-test")
    if args.self_test:
        self_test()
    for path in args.runs:
        try:
            verify(path)
        except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
            sys.exit(f"{path}: invalid trace ({exc})")
