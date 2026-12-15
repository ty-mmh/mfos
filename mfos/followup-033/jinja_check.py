"""Check the example and embedded templates against saved llama.cpp renders with Jinja2."""

import argparse
import json
from pathlib import Path

from jinja2.sandbox import SandboxedEnvironment


TEMPLATES = Path(__file__).resolve().parents[2] / "models" / "templates"
OFFSETS = {"qwen": [251, 216, 178, 143], "gemma": [198, 171, None, 123]}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def reject(message):
    raise ValueError(message)


def render(template, row, model):
    messages = []
    for item in row["messages"]:
        msg = {k: item[k] for k in ("role", "name", "tool_calls", "tool_call_id") if k in item}
        messages.append(dict(msg, content=item["text"]))
    return template.render(messages=messages, tools=[], bos_token="<bos>" if model == "gemma" else "",
                           add_generation_prompt=True, enable_thinking=False)


def offsets(outputs):
    positions = []
    for request in ("structured", "plain"):
        for role in ("tool", "user"):
            key = f"empty_{request}_{role}_"
            north, south = (outputs[key + side].encode("utf-8") for side in ("north", "south"))
            first = next((i for i, (a, b) in enumerate(zip(north, south)) if a != b), min(len(north), len(south)))
            positions.append(None if north == south else first)
    return positions


def trial(directory, env, model, filename):
    cases = {}
    sources = {"example": (TEMPLATES / filename).read_text(encoding="utf-8")}
    for section in ("notice", "boundary", "tool"):
        stem = f"{model}_{section}"
        rows = json.loads((directory / (stem + "_input.json")).read_bytes())["cases"]
        result = json.loads((directory / (stem + ".json")).read_bytes())
        if section == "notice":
            sources["gguf"] = result["embedded"]
        for row in rows:
            key = row["key"]
            if not key.startswith(("default_", "defined_")):
                check(key not in cases, f"duplicate case {key}")
                cases[key] = row, result["cases"][key]
    check(len(cases) == 39 and "tail_system" in cases, f"{model}: incomplete cases")

    for variant, source in sources.items():
        template = env.from_string(source)
        differences = set()
        outputs = {}
        for key, (row, saved) in cases.items():
            expected_error = model == "qwen" and key == "tail_system"
            try:
                outputs[key] = render(template, row, model)
            except ValueError as error:
                if not expected_error or str(error) != "System message must be at the beginning.":
                    raise
                check(str(error) in saved["error"], f"{model}: different system error")
                continue
            check(not expected_error, f"{variant}: expected system error")
            # Gemma's BOS is in parts, outside the raw prompt string.
            target = "".join(part["text"] for part in saved["parts"])
            if outputs[key] != target:
                differences.add(key)
                joined = outputs[key].replace("12です。<turn|>\n集計", "12です。集計")
                check(joined == target, f"{model} {variant} {key}: unexpected difference")
        expected = {"none_read", "two_read", "two_tail"} if (model, variant) == ("gemma", "example") else set()
        check(differences == expected, f"{model} {variant}: differences {sorted(differences)}")
        positions = offsets(outputs)
        check(positions == OFFSETS[model], f"{model} {variant}: north/south offsets {positions}")
        print(model, variant, len(cases), "cases, different", sorted(differences), "north/south bytes", positions)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    env = SandboxedEnvironment(trim_blocks=True, lstrip_blocks=True)
    env.globals["raise_exception"] = reject
    trial(args.directory, env, "qwen", "Qwen3.5-4B.jinja")
    trial(args.directory, env, "gemma", "google-gemma-4-31B-it.jinja")
