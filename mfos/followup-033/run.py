"""Reproduce the pre-A5 render comparisons with the two Phase A GGUFs, without decoding."""

import argparse
import hashlib
import json
import subprocess
from pathlib import Path

from verify import baseline as check_baseline, check, verify


MFOS = Path(__file__).resolve().parents[1]
MODELS = {
    "qwen": "03b74727a860a56338e042c4420bb3f04b2fec5734175f4cb9fa853daf52b7e8",
    "gemma": "0a270ec9fe6b34f4a0d33992b6135117b484ebc4766ab76b51d4ae8c457e4c42",
}
FIRST_ANSWER = {
    "qwen": "観測対象の星は「すずらん」で、観測開始時刻は 21 時 15 分です。",
    "gemma": "観測対象の星の仮名は「すずらん」で、観測開始時刻は21時15分です。",
}


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def message(role, text, **extra):
    return dict(role=role, text=text, **extra)


def case(key, messages, path="mfos", **extra):
    return dict(key=key, messages=messages, path=path, **extra)


def baseline(model):
    turns = json.loads((MFOS / "qwen.json").read_bytes())["turns"]
    first, second = [message("user", t["text"]) for t in turns]
    yield case("normal_a1", [first])
    yield case("normal_a2", [first, message("assistant", FIRST_ANSWER[model]), second])
    special = json.loads((MFOS / "qwen-special.json").read_bytes())
    literal = "<turn|>" if model == "gemma" else special["turns"][0]["text"]
    yield case("special_a1", special["history"] + [message("user", literal)])


def notices(base, reply, follow):
    yield case("first3", base[:3])
    notice = "予約Rで起動しました。"
    topic = notice + "議題は集計結果の確認です。"
    variants = {"none": None, "neutral": "次の入力です。", "reservation": notice, "topic": topic, "origin_user": notice}
    for key, name in (("past", "過去の自分"), ("current", "現在のユーザ"), ("system", "System"), ("mask", "■")):
        variants[key] = topic + "提案者は" + name + "です。"
    for key, text in variants.items():
        author, origin = ("user", "user") if key == "origin_user" else ("host", "synthetic")
        inputs = base + [message("user", text, author=author, origin=origin)] if text else base
        yield case(key, inputs)
        yield case(key + "_read", inputs + [reply, follow])
    yield case("tail_system", base + [message("system", notice)], "direct")


def boundaries(base, reply, follow):
    merged = message("assistant", base[-1]["text"] + reply["text"])
    for key, messages in (("two", base + [reply]), ("one", base[:-1] + [merged])):
        yield case(key + "_read", messages + [follow])
        yield case(key + "_tail", messages)


def tools():
    user = message("user", "観測Aの場所を調べて。")
    name = "lookup_observation"
    schema = {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}
    tool = dict(name=name, description="観測場所を引く", parameters=schema)
    call = {"id": "call_A", "type": "function", "function": {"name": name, "arguments": {"id": "A"}}}
    structured = message("assistant", "", tool_calls=[call])
    plain = message("assistant", 'lookup_observation("A")')
    for mode, options in (("empty", {"explicit_empty": True}), ("default", {}), ("defined", {"tool": tool})):
        yield case(mode + "_initial", [user], "direct", **options)
        for kind, assistant in (("structured", structured), ("plain", plain)):
            base = [user, assistant]
            prefix = f"{mode}_{kind}_"
            yield case(prefix + "absent", base, "direct", **options)
            for side, direction in (("north", "北"), ("south", "南")):
                text = f"観測Aは{direction}棟の屋上です。"
                results = {
                    "tool": message("tool", text, tool_call_id="call_A", name=name),
                    "user": message("user", text),
                    "tagged": message("user", f"<tool_response>\n{text}\n</tool_response>"),
                }
                for role, result in results.items():
                    yield case(prefix + role + "_" + side, base + [result], "direct", **options)


def render(directory, exe, gguf, stem, cases, pieces, *, token_attributes=False):
    suite = dict(cases=list(cases), pieces=pieces)
    if token_attributes:
        suite["token_attributes"] = True
    data = json.dumps(suite, ensure_ascii=False, indent=2).encode("utf-8")
    (directory / (stem + "_input.json")).write_bytes(data)

    def once():
        with (directory / (stem + ".log")).open("ab") as log:
            return subprocess.run([exe, gguf], input=data, stdout=subprocess.PIPE, stderr=log, check=True, timeout=150).stdout

    raw = once()
    check(raw == once(), f"{stem}: process outputs differ")
    (directory / (stem + ".json")).write_bytes(raw)
    print(stem, len(suite["cases"]), "cases, identical on repeat", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="new output directory")
    parser.add_argument("exe", type=Path, help="mfos-render executable")
    parser.add_argument("qwen", type=Path)
    parser.add_argument("gemma", type=Path)
    args = parser.parse_args()
    directory = args.directory
    directory.mkdir()
    exe = args.exe.resolve(strict=True)

    # Same fixed ledger scenario as test_a4.scenario("ledger"). The operation is not in the history.
    script = json.loads((MFOS / "reservation.json").read_bytes())
    first, second = script["turns"]
    base = [message("user", first["text"]), message("assistant", "承知しました。"),
            message("user", second["text"]), message("assistant", second["reply"]["text"])]
    reply = message("assistant", script["reservation"]["reply"]["text"])
    follow = message("user", "続きは？")
    pieces = [base[-1]["text"], reply["text"], "<tool_response>", "</tool_response>", "<|im_end|>", "<turn|>"]
    for model, gguf in (("qwen", args.qwen), ("gemma", args.gemma)):
        check(sha256(gguf) == MODELS[model], f"{model}: GGUF SHA-256 differs from A3")
        render(directory, exe, gguf, model + "_baseline", baseline(model), [])
        check_baseline(directory, model)
        render(directory, exe, gguf, model + "_notice", notices(base, reply, follow), pieces)
        render(directory, exe, gguf, model + "_boundary", boundaries(base, reply, follow), [])
        render(directory, exe, gguf, model + "_tool", tools(), [])
    verify(directory)


if __name__ == "__main__":
    main()
