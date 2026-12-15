"""Render the saved prompt and token comparisons as a standalone HTML file."""

import argparse
import json
from html import escape
from pathlib import Path


HEADER = """<!doctype html>
<html lang="ja">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>MFOS　描画と入力ID列</title>
<style>
* { box-sizing: border-box }
body {
    max-width: 1200px; margin: auto; padding: 2rem 4%; color: #172d36; background: #f5f6f3;
    font: 16px/1.65 system-ui, "Yu Gothic UI", sans-serif;
}
h1, h2, h3, p { margin: .5em 0 }
h1 { font-size: clamp(1.5rem, 4vw, 2.3rem); line-height: 1.3 }
h2 { margin-top: 2em; font-size: 1.25rem }
h3 { font-size: 1rem }
small { color: #4d6265; font-weight: 600 }
nav { display: flex; gap: 1rem; flex-wrap: wrap; margin: 1.4rem 0 }
a { color: #146365 }
details { background: white; margin: .8em 0; border: 1px solid #ccd6d5; border-radius: 12px; overflow: hidden }
summary { padding: 1rem; cursor: pointer; font-weight: bold }
summary:hover { background: #f1f7f5 }
.cols { display: grid; grid-template-columns: 1fr 1fr; gap: 1px; background: #dae3e1 }
.col { background: white; min-width: 0; padding: 0 1rem 1rem }
pre { font: 14px/1.65 Consolas, monospace; white-space: pre-wrap; overflow-wrap: anywhere; margin: .4em 0 1em }
.input { color: #074c4c; background: #c9f2e6 }
.template { color: #293e6d; background: #e2eafe }
.bos, .eos { background: #e8e2ee }
.delta { box-shadow: inset 0 -3px #cc4c22; background: #ffe1cb; color: #6d2205 }
.cell { display: inline-block; margin: 1px 3px 1px 0; padding: 2px 4px; border-radius: 2px }
table { border-collapse: collapse; width: 100%; font: 13px/1.55 Consolas, monospace }
th, td { text-align: left; vertical-align: top; padding: .3em; border-bottom: 1px solid #e5e8ea; overflow-wrap: anywhere }
th:first-child { width: 76px }
th:nth-child(2) { width: 67px }
@media (max-width: 810px) {
    body { padding: 1em 3% }
    .cols { grid-template-columns: 1fr }
}
</style>
<body>
<small>MFOS ／ Phase A　　描画とトークン化のみ</small>
<h1>どの段階まで違いが残ったか</h1>
<p>各行を開いて、描画した文字列と区間ごとのトークンIDを比較する。Gemmaは外付けのBOSを含む。
位置は0から数え、区間の右端は含めない。IDにカーソルを合わせると位置を確認できる。</p>
<p><span class="input cell">input</span> 入力由来　<span class="template cell">template</span> テンプレート由来
　<span class="bos cell">bos</span> 先頭記号　<span class="delta cell">最初の差</span> 文字とIDを個別に強調</p>
<nav><a href="#notice">予約通知</a><a href="#join">回答の連結</a>
<a href="#result">結果の内容</a><a href="#role">結果のロール</a></nav>"""


def first_diff(a, b):
    if a == b:
        return None
    return next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))


def column(label, case, char_pos, id_pos):
    ids = case["ids"]
    spans, rows = [], []
    offset = 0
    for part in case["parts"]:
        source, text = part["source"], part["text"]
        begin, end = part["begin"], part["end"]
        if source not in ("input", "template", "bos", "eos") or not 0 <= begin <= end <= len(ids):
            raise ValueError("Invalid prompt part")
        if char_pos is not None and offset <= char_pos < offset + len(text):
            i = char_pos - offset
            body = escape(text[:i]) + '<span class="delta">' + escape(text[i]) + "</span>" + escape(text[i + 1:])
        else:
            body = escape(text)
        spans.append(f'<span class="{source}">{body}</span>')
        offset += len(text)
        tokens = []
        for i in range(begin, end):
            color = "delta" if i == id_pos else source
            tokens.append(f'<span class="{color} cell" title="位置 {i}">{escape(str(ids[i]))}</span>')
        rows.append(f'<tr><td>[{begin},{end})</td><td><span class="{source}">{source}</span></td>'
                    f'<td>{"".join(tokens)}</td></tr>')
    return f"""<div class="col"><h3>{escape(label)}　{len(ids)} ID</h3>
<pre>{"".join(spans)}</pre>
<table><thead><tr><th>位置</th><th>由来</th><th>トークンID</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></div>"""


def compare(title, left, right, opened=False):
    a, b = left[1], right[1]
    x, y = ("".join(p["text"] for p in case["parts"]) for case in (a, b))
    char_pos = first_diff(x, y)
    byte_pos = first_diff(x.encode(), y.encode())
    id_pos = first_diff(a["ids"], b["ids"])
    summary = [
        "文字列一致" if byte_pos is None else f"UTF-8位置 {byte_pos} バイトで分岐",
        "区間一致" if a["parts"] == b["parts"] else "区間に差",
        "ID列一致" if id_pos is None else f"ID位置 {id_pos} で分岐",
    ]
    cols = "".join(column(label, case, char_pos, id_pos) for label, case in (left, right))
    return (f'<details{" open" if opened else ""}><summary>{escape(title)}　'
            f'<small>{" ／ ".join(summary)}</small></summary><div class="cols">{cols}</div></details>')


def page(folder):
    models = {"qwen": "Qwen3.5-9B", "gemma": "Gemma 4 12B IT"}

    def cases(model, section):
        return json.loads((folder / f"{model}_{section}.json").read_bytes())["cases"]

    yield HEADER
    yield '<h2 id="notice">01　「12です。」より前が変わるか</h2>'
    for model, name in models.items():
        c = cases(model, "notice")
        yield compare(name + "　通知を追加", ("通知なし", c["none"]), ("中立文", c["neutral"]), model == "qwen")
        yield compare(name + "　通知の内容", ("中立文", c["neutral"]), ("予約通知", c["reservation"]))
        yield compare(name + "　出所だけ変更", ("host / synthetic", c["reservation"]), ("user / user", c["origin_user"]))

    yield '<h2 id="join">02　2回答と1回答を見分けられるか</h2>'
    for model, name in models.items():
        c = cases(model, "boundary")
        yield compare(name + "　「続きは？」で読み返す", ("回答を2件として保持", c["two_read"]),
                      ("最初から1件に連結", c["one_read"]), model == "gemma")

    yield '<h2 id="result">03　「北棟」「南棟」「結果なし」は別の入力か</h2>'
    yield "<p>ここからは合成した要求と結果を直接描画した。ツールの実行はない。</p>"
    tools = {model: cases(model, "tool") for model in models}
    for model, name in models.items():
        c = tools[model]
        for kind, label in (("plain", "通常の本文"), ("structured", "構造化要求")):
            prefix = f"empty_{kind}_tool_"
            yield compare(name + "　" + label + " ＋ tool", ("北棟", c[prefix + "north"]),
                          ("南棟", c[prefix + "south"]), model == "gemma")
        if model == "gemma":
            for mode, label in (("empty", "関数定義なし"), ("defined", "関数定義あり")):
                yield compare(name + "　通常の本文 ＋ " + label, ("北棟", c[mode + "_plain_tool_north"]),
                              ("結果なし", c[mode + "_plain_absent"]))

    yield '<h2 id="role">04　タグの由来とIDはどうなるか</h2>'
    for model, name in models.items():
        c = tools[model]
        yield compare(name + "　構造化要求の後のロール", ("tool", c["empty_structured_tool_north"]),
                      ("タグ付き user", c["empty_structured_tagged_north"]), model == "qwen")
    yield "</body></html>"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", type=Path, metavar="OUTPUT_DIR")
    args = parser.parse_args()
    target = args.output_dir / "view.html"
    html = "\n".join(page(args.output_dir))
    try:
        with target.open("x", encoding="utf-8", newline="\n") as out:
            out.write(html)
    except FileExistsError:
        parser.error(f"{target} already exists")
    print(target)


if __name__ == "__main__":
    main()
