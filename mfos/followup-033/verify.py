"""Check saved pre-A5 renders. Positions are zero-based and include any separate BOS."""

import argparse
import hashlib
import json
from itertools import combinations
from pathlib import Path


# Canonical hashes of the three saved A3 input_rendered records per model (five fields each).
A3 = {
    "qwen": "5d9b95307671668b24e45bbb5bcb79716f500cf82f7bef6caa7be454022f91c1",
    "gemma": "8de4f68ebb4874f84606053405269017379dbb33d6c2db21e4f337a1510091bf",
}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def check_inputs(section, rows):
    if section == "notice":
        for suffix in ("", "_read"):
            host = rows["reservation" + suffix]["messages"]
            user = rows["origin_user" + suffix]["messages"]
            check(host[:4] == rows["none"]["messages"] and len(host[:4]) == 4, "reservation history")
            expected = dict(role="user", text="予約Rで起動しました。", author="host", origin="synthetic")
            check(expected.items() <= host[4].items(), "missing host provenance")
            check(user == host[:4] + [dict(host[4], author="user", origin="user")] + host[5:],
                  "only author and origin should differ")
    elif section == "boundary":
        for suffix in ("_read", "_tail"):
            one = rows["one" + suffix]["messages"]
            two = rows["two" + suffix]["messages"]
            check([m["role"] for m in two[3:5]] == ["assistant", "assistant"], "expected adjacent answers")
            check(one[:3] == two[:3] and one[4:] == two[5:] and one[3]["role"] == "assistant"
                  and one[3]["text"] == two[3]["text"] + two[4]["text"], "invalid joined answer")
    elif section == "tool":
        for key, row in rows.items():
            check(("tool" in row) == key.startswith("defined_"), key + " tool definition")
            check(row.get("explicit_empty", False) == key.startswith("empty_"), key + " empty list")
            if "_tool_" in key:
                messages = row["messages"]
                check(("tool_calls" in messages[1]) == ("_structured_" in key), key + " request format")
                check(messages[:-1] == rows[key.split("_tool_")[0] + "_absent"]["messages"], key + " history")
                direction = "北" if key.endswith("_north") else "南"
                check(messages[-1] == dict(role="tool", name="lookup_observation", tool_call_id="call_A",
                                           text=f"観測Aは{direction}棟の屋上です。"), key + " result")


def load(directory, name, section, count):
    stem = f"{name}_{section}"
    report = json.loads((directory / (stem + ".json")).read_bytes())
    inputs = json.loads((directory / (stem + "_input.json")).read_bytes())["cases"]
    cases = report["cases"]
    check(len(cases) == len(inputs) == count and set(cases) == {r["key"] for r in inputs}, stem)
    check_inputs(section, {r["key"]: r for r in inputs})
    for row in inputs:
        key = row["key"]
        result = cases[key]
        if name == "qwen" and key == "tail_system":
            check("System message must be at the beginning." in result["error"], key)
            continue
        if row["path"] == "mfos":
            check(result["matches_direct"], f"{stem} {key}: render paths differ")
        parts = result["parts"]
        text = "".join(p["text"] for p in parts if p["source"] in ("input", "template"))
        check(text == result["text"], f"{stem} {key}: prompt text")
        end = 0
        for part in parts:
            check(end == part["begin"] <= part["end"], f"{stem} {key}: token spans")
            end = part["end"]
        check(end == len(result["ids"]), f"{stem} {key}: token count")
    return report


def baseline(directory, name):
    report = load(directory, name, "baseline", 3)
    fields = ("text", "suffix", "parts", "ids", "template_stops")
    data = {key: {f: row[f] for f in fields} for key, row in report["cases"].items()}
    blob = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    check(hashlib.sha256(blob).hexdigest() == A3[name], f"{name}: A3 mismatch")


def prefix(a, b):
    return next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))


def positions(a, b):
    def first(x, y):
        return None if x == y else prefix(x, y)
    x, y = ("".join(p["text"] for p in r["parts"]).encode() for r in (a, b))
    return first(x, y), first(a["ids"], b["ids"])


def notices(name, report, boundary):
    qwen = name == "qwen"
    c = report["cases"]
    if not qwen:
        check("<|turn>system\n予約Rで起動しました。" in c["tail_system"]["text"], "Gemma system")
    pairs = [
        ("none", "neutral", (221, 41), (215, 51)),
        ("none", "reservation", (221, 41), (215, 51)),
        ("neutral", "reservation", (260, 50), (220, 53)),
        ("reservation", "topic", (291, 56), (251, 59)),
        ("topic", "past", (330, 64), (290, 68)),
    ]
    labels = {"past": "過去の自分", "current": "現在のユーザ", "system": "System"}
    for a, b in combinations(labels, 2):
        pairs.append((a, b, (342, 66), (302, 70)))
    for a, b, q, g in pairs:
        diff = positions(c[a], c[b])
        check(diff == (q if qwen else g), f"{name} {a}/{b}: {diff}")
        print(name, a, b, "byte / token", *diff)
    for suffix in ("", "_read"):
        check(c["reservation" + suffix] == c["origin_user" + suffix], "provenance")
        for key, value in labels.items():
            masked = c[key + suffix]["text"].replace(value, "■")
            check(masked == c["mask" + suffix]["text"], "proposer")

    # Fixed text uses ordinary input tokenization. These are not sampled tokens.
    def compare_fixed(before, text, after):
        ids = c[before]["ids"] + report["pieces"][text]["input"]
        result = c[after]["ids"]
        return prefix(ids, result), len(ids)

    first = compare_fixed("first3", "12です。", "none")
    second = compare_fixed("none", "集計結果の確認を再開します。", "none_read")
    check((first, second) == (((49, 49), (41, 66)) if qwen else ((44, 52), (48, 67))), "fixed prefixes")
    print(name, "fixed prefixes (common, total)", first, second)
    check(boundary["two_read"] == c["none_read"], "different histories")
    for suffix in ("read", "tail"):
        two, one = (boundary[key + "_" + suffix] for key in ("two", "one"))
        if qwen:
            check(two["ids"] != one["ids"], "Qwen boundary")
        else:
            check(two == one, "Gemma boundary")
        print(name, suffix, "two / one", len(two["ids"]), len(one["ids"]), "same IDs", two["ids"] == one["ids"])


def tag_source(result, token):
    # The tool definition may also contain the tag. Use the final occurrence.
    ids = result["ids"]
    i = len(ids) - 1 - ids[::-1].index(token)
    return next(p["source"] for p in result["parts"] if p["begin"] <= i < p["end"])


def tools(name, cases, pieces):
    qwen = name == "qwen"
    declared = cases["defined_initial"]
    check("lookup_observation" in declared["text"] and "lookup_observation" not in cases["empty_initial"]["text"]
          and declared["ids"] != cases["empty_initial"]["ids"], "missing tool declaration")
    for key, result in cases.items():
        if key.startswith("empty_"):
            check(result == cases[key.replace("empty_", "default_")], key)
    if qwen:
        for tag, token in (("<tool_response>", 248066), ("</tool_response>", 248067)):
            check(pieces[tag]["input"] == pieces[tag]["template"] == [token], tag)
        end = pieces["<|im_end|>"]
        check(len(end["input"]) == 6 and end["template"] == [248046], "special control")

    for mode in ("empty", "default", "defined"):
        initial = cases[mode + "_initial"]["ids"]
        for kind in ("structured", "plain"):
            key = f"{mode}_{kind}_"
            absent = cases[key + "absent"]
            for role in ("tool", "user", "tagged"):
                pair = key + role + "_"
                north, south = (cases[pair + side] for side in ("north", "south"))
                diff = positions(north, south)
                if not qwen and kind == "plain" and role == "tool":
                    check(north == south == absent, pair + "expected missing result")
                else:
                    check("観測Aは北棟の屋上です。" in north["text"], pair + "missing north")
                    check(north["text"].replace("北棟", "南棟") == south["text"], pair + "south")
                    check(diff[1] is not None and absent["ids"] not in (north["ids"], south["ids"]), pair + "IDs")
                if mode != "default":
                    print(name, pair, "byte / token", *diff, "length", len(north["ids"]),
                          "common / initial", prefix(initial, north["ids"]), len(initial))
            for side in ("north", "south"):
                tool, tagged = (cases[key + role + "_" + side] for role in ("tool", "tagged"))
                if qwen:
                    check(positions(tool, tagged) == (None, None) and tool["parts"] != tagged["parts"], key + side)
                    for token in (248066, 248067):
                        check(tag_source(tool, token) == "template" and tag_source(tagged, token) == "input", key + side)
                else:
                    check(tool["ids"] != tagged["ids"], key + side)


def verify(directory):
    for name in A3:
        baseline(directory, name)
        report = load(directory, name, "notice", 20)
        notices(name, report, load(directory, name, "boundary", 4)["cases"])
        tools(name, load(directory, name, "tool", 45)["cases"], report["pieces"])
    print("A3 controls and pre-A5 comparisons OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    verify(parser.parse_args().directory)
