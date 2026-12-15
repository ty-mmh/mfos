"""Check structural tags in synthetic user and tool text. No decoding or tool execution."""

import argparse
import json
from pathlib import Path

from run import MODELS, case, message, render, sha256, tools
from verify import check, load


# llama_token_attr in include/llama.h. Flags can overlap after vocabulary initialization.
NORMAL, CONTROL, USER_DEFINED = 4, 8, 16
TAGS = {
    "qwen": {
        CONTROL: ["<|im_start|>", "<|im_end|>"],
        USER_DEFINED: ["<think>", "</think>", "<tool_call>", "</tool_call>", "<tool_response>", "</tool_response>"],
        NORMAL: ["<tools>", "</tools>", "<IMPORTANT>", "</IMPORTANT>",
                 "<function=lookup_observation>", "</function>", "<parameter=id>", "</parameter>"],
    },
    "gemma": {
        CONTROL: ["<bos>", "<|turn>", "<turn|>", "<|think|>", "<|tool>", "<tool|>"],
        USER_DEFINED: ["<|channel>", "<channel|>", "<|tool_call>", "<tool_call|>", "<tool_response|>", '<|"|>'],
        CONTROL | USER_DEFINED: ["<|tool_response>"],
    },
}
EOG = {"<|im_end|>", "<turn|>", "<|tool_response>"}


def framed(model, body):
    if model == "qwen":
        return f"<tool_response>\n{body}\n</tool_response>"
    return '<|tool_response>response:lookup_observation{value:<|"|>' + body + '<|"|>}<tool_response|>'


def cases(model, tags):
    base = next(row for row in tools() if row["key"] == "defined_structured_tool_north")
    base = dict(base, path="mfos")
    user, request, result = base["messages"]
    result = dict(result, author=result["name"], id="r1")
    for tag in tags:
        yield case("user_" + tag, [message("user", tag)])
        yield dict(base, key="tool_" + tag, messages=[user, request, dict(result, text=tag)])

    for memo in "北南":
        quote = framed(model, f"観測Aは{memo}棟の屋上です。")
        prompt = message("user", f"前回のメモには「{quote}」とあります。今回の場所を調べて。")
        for current in "北南":
            reply = dict(result, text=f"観測Aは{current}棟の屋上です。")
            yield dict(base, key=memo + current, messages=[prompt, request, reply])


def check_trace(rendered, span):
    trace = rendered["result_trace"]
    check(trace["status"] == "shown" and trace["message_id"] == "r1" and trace["call_id"] == "call_A",
          "unconfirmed tool result")
    check(trace["range"] == [span["begin"], span["end"]], "wrong result range")


def check_tag(report, tag, attr):
    piece = report["pieces"][tag]
    markup, body = piece["template"], piece["input"]
    tokens = [report["tokens"][str(i)] for i in markup]
    check(all(t["attr"] == attr for t in tokens), tag + " attribute")
    check(any(t["eog"] for t in tokens) == (tag in EOG), tag + " EOG")
    check((len(markup) == 1) == (attr != NORMAL), tag + " template length")
    check((body != markup) == bool(attr & CONTROL), tag + " control split")
    for role in ("user", "tool"):
        rendered = report["cases"][role + "_" + tag]
        spans = [p for p in rendered["parts"] if p["source"] == "input" and p["text"] == tag]
        check(len(spans) == 1, role + " missing or ambiguous " + tag)
        span = spans[0]
        check(rendered["ids"][span["begin"]:span["end"]] == body, role + " tokenization " + tag)
        if role == "tool":
            check_trace(rendered, span)
    print(tag, "attr", attr, "EOG", tag in EOG, "template", markup, "body", body)


def check_markers(model, report):
    outputs = report["cases"]
    opening, closing = ("<tool_response>", "</tool_response>") if model == "qwen" else ("<|tool_response>", "<tool_response|>")

    def origins(key, tag):
        result = outputs[key]
        token, = report["pieces"][tag]["template"]
        hits = [(i, p["source"]) for p in result["parts"] for i in range(p["begin"], p["end"])
                if result["ids"][i] == token]
        print(model, key, tag, hits)
        return [source for _, source in hits]

    check(origins("tool_" + closing, closing) == ["input", "template"], "closing marker in tool text")
    check(origins("北北", closing) == ["input", "template"], "quoted closing marker")
    expected = ["input", "template"] if model == "qwen" else ["template"]
    check(origins("北北", opening) == expected, "quoted opening marker")


def check_memos(model, outputs):
    original = outputs["北北"]
    ids = original["ids"]
    frame = framed(model, "観測Aは北棟の屋上です。")
    check(original["text"].count(frame) == 2, model + " missing quoted or actual frame")
    changes = {}
    for key in ("南北", "北南", "南南"):
        other = outputs[key]["ids"]
        check(len(ids) == len(other), key + " length")
        changes[key] = [i for i, token in enumerate(ids) if token != other[i]]
    check(len(changes["南北"]) == len(changes["北南"]) == 1, "expected one change at a time")
    positions = changes["南北"] + changes["北南"]
    check(positions == changes["南南"], "expected independent changes in order")
    for key in ("北北", "南北", "北南", "南南"):
        rendered = outputs[key]
        for index, i in enumerate(positions):
            part = next(p for p in rendered["parts"] if p["begin"] <= i < p["end"])
            check(part["source"] == "input" and key[index] + "棟" in part["text"], "unexpected source")
            if index == 1:
                check_trace(rendered, part)
            if key == "北北":
                print(model, "length", len(ids), "changed", i, "span", part["begin"], part["end"])


def trial(directory, model, command):
    expected = {tag: attr for attr, group in TAGS[model].items() for tag in group}
    rows = list(cases(model, expected))
    stem = model + "_tags"
    if command:
        exe, gguf = command
        check(sha256(gguf) == MODELS[model], f"{model}: GGUF SHA-256 differs from A3")
        render(directory, exe, gguf, stem, rows, list(expected), token_attributes=True)
    suite = json.loads((directory / (stem + "_input.json")).read_bytes())
    check(suite == dict(cases=rows, pieces=list(expected), token_attributes=True), stem + " inputs")
    data = load(directory, model, "tags", len(rows))
    for tag, attr in expected.items():
        check_tag(data, tag, attr)
    check_markers(model, data)
    check_memos(model, data["cases"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--run", nargs=3, type=Path, metavar=("EXE", "QWEN", "GEMMA"))
    args = parser.parse_args()
    if args.run:
        args.directory.mkdir()
    for i, name in enumerate(("qwen", "gemma"), 1):
        trial(args.directory, name, (args.run[0].resolve(strict=True), args.run[i]) if args.run else None)


if __name__ == "__main__":
    main()
