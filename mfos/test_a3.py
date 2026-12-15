"""Run or recheck the paired Phase A3 experiments. No downloads or shared state."""

import argparse
import json
import subprocess
from pathlib import Path

from check_a2 import TURN_END, boundary, check, fields, verify


HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_bytes())


def trials(directory, architecture, command):
    if command:
        directory.mkdir()

    def record(name, scenario):
        target = directory / name
        if command:
            path = directory / (name + ".json")
            with path.open("x", encoding="utf-8") as stream:
                json.dump(scenario, stream, ensure_ascii=False, indent=2)
            subprocess.run([*command, path, target], check=True)
        run, rows = verify(target)
        fields(run, scenario=scenario)
        fields(run["settings"], architecture=architecture)
        events = {a: {e["type"]: e for e in rows if e.get("activation_id") == a and e["type"] != "process"}
                  for a in ("a1", "a2")}
        return run, events

    base = read(HERE / "qwen.json")
    special = read(HERE / "qwen-special.json")
    special["turns"][0]["text"] = TURN_END[architecture]
    stops = read(HERE / "qwen-stop.json")["stop_strings"]
    normal, reference = record("normal", base)

    def compare(name, scenario):
        run, events = record(name, scenario)
        fields(run, build=normal["build"])
        fields(run["settings"], **dict(normal["settings"], max_tokens=scenario["max_tokens"],
                                       swa_full=scenario.get("swa_full", False)))
        if scenario["turns"] == base["turns"]:
            fields(events["a1"]["input_rendered"], ids=reference["a1"]["input_rendered"]["ids"])
        return events

    compare("special", special)
    if architecture == "gemma4":
        full = compare("full", dict(base, swa_full=True))
        for a in ("a1", "a2"):
            same = [full[a][key][field] == reference[a][key][field]
                    for key, field in (("input_rendered", "ids"), ("generation_trace", "sampled_ids"))]
            print("full vs normal", a, "identical input / samples", *same)

    stop = compare("stop", dict(base, stop_strings=stops))
    print("second input (normal vs stop)", boundary(reference["a2"]["input_rendered"]["ids"],
                                                   stop["a2"]["input_rendered"]["ids"]))
    first = stop["a1"]
    limits = [10]
    if first["generation_ended"]["evidence"].get("stop_string") == stops[0]:
        n = len(first["generation_trace"]["sampled_ids"])
        if n not in limits and n < base["max_tokens"]:
            limits.append(n)
    else:
        print("The requested string did not trigger the stop. No matched limit.")

    for limit in limits:
        suffix = "" if limit == 10 else "-" + str(limit)
        capped = dict(base, max_tokens=limit)
        left = compare("limit" + suffix, capped)
        right = compare("both" + suffix, dict(capped, stop_strings=stops))
        matched = left["a1"]["generation_trace"]["sampled_ids"] == right["a1"]["generation_trace"]["sampled_ids"]
        print("limit", limit, "equal first-turn samples", matched)
        for events in (left, right):
            submitted = events["a2"]["input_submitted"]["messages"]
            print(events["a1"]["generation_ended"]["reason"], [m["message_id"] for m in submitted])
        print("second input (limit vs both)", boundary(left["a2"]["input_rendered"]["ids"],
                                                      right["a2"]["input_rendered"]["ids"]))
    return normal


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--run", nargs=3, type=Path, metavar=("EXE", "GEMMA", "QWEN"),
                        help="create a new batch instead of checking saved traces")
    args = parser.parse_args()
    gemma_command = qwen_command = None
    if args.run:
        exe, gemma_model, qwen_model = args.run
        gemma_command = [exe, gemma_model]
        qwen_command = [exe, qwen_model]
        args.directory.mkdir()
    gemma = trials(args.directory / "gemma", "gemma4", gemma_command)
    qwen = trials(args.directory / "qwen", "qwen35", qwen_command)
    fields(qwen, scenario=gemma["scenario"], build=gemma["build"])
    for key in ("device", "threads", "flash_attention", "n_batch", "n_ubatch", "swa_full"):
        check(qwen["settings"][key] == gemma["settings"][key], "different " + key)


if __name__ == "__main__":
    main()
