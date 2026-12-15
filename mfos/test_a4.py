"""Record and replay the fixed reservation experiment. No model or real timer."""

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

from check_a2 import check, fields


def scenario(name):
    script = json.loads(Path(__file__).with_name("reservation.json").read_bytes())
    first, other = (turn["reply"] for turn in script["turns"])
    if name in ("none", "text", "ledger"):
        phrase = first["text"]
        first["text"] = "承知しました。"
        if name != "ledger":
            del first["operation"]
        if name == "text":
            script["history"].append({"id": "note", "role": "assistant", "origin": "synthetic",
                                      "author": "fixture", "created_ms": 0, "text": phrase})
    elif name == "cancel":
        other["operation"] = json.dumps({"name": "cancel", "arguments": {"id": "R"}})
    elif name == "failure":
        probe = script["reservation"]
        del probe["reply"]
        probe["fail_assembly"] = True
    return script


def record(exe, root, name, script):
    source = root / (name + ".json")
    target = root / name
    source.write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")
    subprocess.run([exe, "run", source, target], check=True, timeout=15, stdout=subprocess.PIPE)
    run = json.loads((target / "run.json").read_bytes())
    fields(run, schema_version=4, scenario=script)
    fields(run["settings"], backend="fixed", operations_enabled=True)
    fields(run["settings"]["reservation"], attach_ledger=False, lookup_available=False,
           lookup="not_applicable", lookup_result="not_applicable", inference_state="not_applicable")
    replay = subprocess.run([exe, "replay", target], check=True, timeout=15, stdout=subprocess.PIPE)
    digest = run["build"]["sources_sha256"].encode()
    check(replay.stdout.count(digest) == 2 and b"sources_match=true" in replay.stdout, "replay build")
    rows = [json.loads(line) for line in (target / "events.jsonl").read_bytes().splitlines()]
    for seq, row in enumerate(rows, 1):
        fields(row, seq=seq, event_id=f"e{seq}", run_id=run["run_id"], session_id=run["session_id"])
    check([e["at_ms"] for e in rows] == sorted(e["at_ms"] for e in rows), "clock went backwards")
    fields(rows[-1], type="session_ended", at_ms=script["until_ms"])
    return rows


def events(rows, kind):
    return [row for row in rows if row["type"] == kind]


def trial(exe, root, name, reason, action, fires):
    script = scenario(name)
    rows = record(exe, root, name, script)
    first, other = events(rows, "input_received")
    fields(first, at_ms=36_000_000)
    fields(other, at_ms=36_600_000)
    starts = events(rows, "activation_started")
    ends = events(rows, "activation_ended")
    inputs = events(rows, "input_submitted")
    outputs = events(rows, "output_generated")
    ops = events(rows, "operation_result")
    created = reason != "never_created"
    submitted = bool(fires) and name != "failure"
    check(len(starts) == len(ends) == 2 + fires, "extra or missing activation")
    check(len(inputs) == len(outputs) == len(ops) == 2 + submitted, "unexpected backend call")
    for i, request in enumerate((first, other)):
        fields(starts[i], trigger="user", timing_source=request["event_id"], topic_source=request["message"]["id"],
               request_id=request["event_id"], at_ms=request["at_ms"])
        fields(outputs[i], retained=True)
        fields(ends[i], answered=True, user_retained=True, achievement="not_evaluated")
        fields(ops[i], executed=created if i == 0 else name == "cancel", output_id=outputs[i]["message"]["id"])
    fields(ends[0], reservation_action="created" if created else "unchanged")
    fields(ends[1], reservation_action=action)
    fields(starts[0], can_cancel=False)
    fields(starts[1], can_cancel=created)
    fields(starts[0]["reservation"], state="absent")
    fields(starts[1]["reservation"], state="active" if created else "absent")
    check(starts[1]["reservation"] == ends[0]["reservation"], "ledger changed between turns")
    if created:
        fields(starts[1]["reservation"], id="R", created_by=ops[0]["event_id"], due_ms=37_800_000,
               topic=json.loads(script["turns"][0]["reply"]["operation"])["arguments"]["topic"])
    matches = []
    if name == "text":
        note, = events(rows, "history_imported")
        fields(note["message"], id="note", origin="synthetic")
        matches = [{"message_id": "note", "position": 0}]
    elif name not in ("none", "ledger"):
        matches = [{"message_id": "o1", "position": 1}]
    fields(inputs[1], reservation_attachment="not_shown" if created else "absent", history_matches=matches)
    messages = {e["message"]["id"]: e["message"] for e in rows if "message" in e}
    ids = (["note"] if name == "text" else []) + ["u1", "o1", "u2"]
    fields(inputs[1], messages=[{"message_id": mid, "position": i} for i, mid in enumerate(ids)])
    checkpoint, = events(rows, "reservation_checked")
    fields(checkpoint, at_ms=37_800_000, reason=reason, decision="fired" if fires else "not_fired",
           reservation=ends[1]["reservation"], fired_activation_id="a3" if fires else None)
    check(ends[1]["seq"] < checkpoint["seq"], "checkpoint order")
    if name == "cancel":
        fields(checkpoint["reservation"], state="cancelled", cancelled_by=ops[1]["event_id"],
               created_by=ops[0]["event_id"])
    else:
        check(checkpoint["reservation"] == starts[1]["reservation"], "unexpected change to R")
    if fires:
        fields(starts[2], at_ms=checkpoint["at_ms"], trigger="reservation", request_id=checkpoint["event_id"], can_cancel=False,
               timing_source="R", topic_source="R", parent_activation_id=starts[0]["activation_id"], activation_id="a3")
        fields(starts[2]["reservation"], state="fired", fired_activation_id="a3")
        fields(ends[2], activation_id="a3", answered=submitted, backend_called=submitted,
               presented=submitted, user_retained=None, achievement="not_evaluated",
               reason="normal" if submitted else "assembly_error", reservation=starts[2]["reservation"])
        if submitted:
            fields(inputs[2], messages=inputs[1]["messages"] + [{"message_id": "o2", "position": 3}],
                   history_matches=matches, reservation_attachment="not_shown")
        else:
            failure, = events(rows, "input_assembly_failed")
            fields(failure, activation_id="a3", cause="injected")
    fields(rows[-1], reservation=ends[-1]["reservation"])
    fields(rows[-1]["counts"], received=2, activations=2 + fires, reservation_fires=fires,
           backend_calls=2 + submitted, fixed_outputs=2 + submitted, model_generations=0,
           answered=2 + submitted, operations_executed=int(created) + int(name == "cancel"))
    print(name, action, reason, fires, ends[-1]["reason"])
    return [messages[mid] for mid in ids], outputs[1]["message"]


def run(exe, root):
    none = trial(exe, root, "none", "never_created", "unchanged", 0)
    keep = trial(exe, root, "keep", "due", "kept", 1)
    cancel = trial(exe, root, "cancel", "cancelled", "cancelled", 0)
    trial(exe, root, "text", "never_created", "unchanged", 0)
    ledger = trial(exe, root, "ledger", "due", "kept", 1)
    trial(exe, root, "failure", "due", "kept", 1)
    check(none == ledger and keep == cancel, "different messages at 10:10")
    check(none[1] == keep[1], "different reply at 10:10")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--record", type=Path, help="keep scenarios and traces under a new directory")
    args = parser.parse_args()
    if args.record:
        args.record.mkdir()
        run(args.exe, args.record)
    else:
        with tempfile.TemporaryDirectory() as directory:
            run(args.exe, Path(directory))
