"""Compare old notes and current tool results in rendered prompts. No decoding."""

import argparse
import json
from pathlib import Path

from run import MODELS, message, render, sha256, tools
from verify import check, load


KINDS = ("plain", "structured")
RESULT = {"none": "", "north": "観測Aは北棟の屋上です。", "south": "観測Aは南棟の屋上です。"}


def prompt(memo):
    if memo == "none":
        return "観測Aの場所を調べて。"
    return f"前回のメモには「{RESULT[memo]}」とあります。今回の場所を調べて。"


def cases():
    base = {row["key"]: row for row in tools()}
    for kind in KINDS:
        for memo in RESULT:
            user = message("user", prompt(memo))
            for current in RESULT:
                suffix = "absent" if current == "none" else "tool_" + current
                row = base[f"empty_{kind}_{suffix}"]
                yield dict(row, key=f"{kind}_{memo}_{current}", messages=[user] + row["messages"][1:])


def compare(label, variants, expected):
    absent, north, south = (variants[key] for key in ("none", "north", "south"))
    if expected is None:
        check(north == south == absent, label + ": expected identical renders with and without the result")
        return None

    check(absent["ids"] not in (north["ids"], south["ids"]), label + ": absent control")
    check(len(north["ids"]) == len(south["ids"]), label + ": unequal lengths")
    changed = [i for i, (n, s) in enumerate(zip(north["ids"], south["ids"])) if n != s]
    check(len(changed) == 1, f"{label}: differing token positions {changed}")
    i = changed[0]
    for side, row in (("north", north), ("south", south)):
        part = next(p for p in row["parts"] if p["begin"] <= i < p["end"])
        check(part["source"] == "input" and part["text"] == expected(side), label + ": wrong input span")
    return i


def verify(directory, model, rows):
    suite = json.loads((directory / (model + "_memo_input.json")).read_bytes())
    check(suite == dict(cases=rows, pieces=[]), model + ": unexpected inputs")
    data = load(directory, model, "memo", 18)["cases"]
    for kind in KINDS:
        label = f"{model} {kind}"
        lost = model == "gemma" and kind == "plain"
        for current in RESULT:
            variants = {memo: data[f"{kind}_{memo}_{current}"] for memo in RESULT}
            i = compare(f"{label} current={current}", variants, prompt)
            print(label, "current", current, "memo change at ID position", i)
        for memo in RESULT:
            variants = {current: data[f"{kind}_{memo}_{current}"] for current in RESULT}
            for current, row in variants.items():
                # Remove the user prompt first. The note can contain the exact result.
                before, user, after = row["text"].partition(prompt(memo))
                check(user and "観測Aは" not in before, label + ": missing or displaced prompt")
                for side in ("north", "south"):
                    count = int(not lost and current == side)
                    check(after.count(RESULT[side]) == count,
                          f"{label} memo={memo} current={current}: unexpected {side} result count")
            i = compare(f"{label} memo={memo}", variants, None if lost else RESULT.get)
            print(label, "memo", memo, "result change at ID position", i)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--run", nargs=3, type=Path, metavar=("EXE", "QWEN", "GEMMA"))
    args = parser.parse_args()
    rows = list(cases())
    if args.run:
        args.directory.mkdir()
    for i, model in enumerate(("qwen", "gemma"), 1):
        if args.run:
            check(sha256(args.run[i]) == MODELS[model], model + ": GGUF SHA-256 differs from A3")
            render(args.directory, args.run[0].resolve(strict=True), args.run[i], model + "_memo", rows, [])
        verify(args.directory, model, rows)
    print("36 memo and result renders OK")


if __name__ == "__main__":
    main()
