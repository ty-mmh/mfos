# MFOS Phase A　ホストの記録と再生

[A2　Qwen3.5-9Bの接続手順と初回レビュー](A2.md) では、同じホストからlibllamaを呼び、実際の評価範囲と停止の根拠を調べる。

[A3　Gemma 4 12B ITとQwen3.5-9Bの比較](A3.md) では、同じ実行器と検査で履歴の描画、停止後の第2入力、メモリ割り当てを比べる。

[A4　予約Rの記録と再生](A4.md) では、同じ固定応答の実行器で予約を明示的に有効にし、履歴の記述と台帳の違い、発火しなかった理由、発火後の失敗を追う。

[A5前の追試　予約通知とツール結果の描画](followup-033/README.md) では、A3の2モデルで、異なる発話やツール結果が同じ入力ID列になる条件を調べる。

[A5　依頼を継続して観測場所を調べる](A5.md) では、ツール要求と結果を同じ依頼の次の推論へ渡す。前回のメモと今回の結果を別々に変え、入力と回答のどこに差が出るかを調べる。[構造用タグの調査](followup-033/TAGS.md) も併せて参照。以下は予約もツールも指定しないA1の説明。

## A1　固定応答

固定応答と仮想時計を使って、誰の発話で起動し、何を渡し、何が返り、なぜ止まったかを調べる。1実行につき1セッションを逐次処理する。モデルのロード、GPU、外部通信、ツール実行は使わない。

## 実行手順

リポジトリ直下で実行する。WindowsではVisual Studioの開発者用PowerShellを使う。C++17、CMake、Ninja、テスト用のPython 3.8以上が必要。JSONライブラリはリポジトリ同梱のものを使う。

```powershell
cmake -S mfos -B build-mfos-a1 -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build-mfos-a1
ctest --test-dir build-mfos-a1 --output-on-failure

$exe = ".\build-mfos-a1\mfos-a1.exe"
$out = "build-mfos-a1\run-$([guid]::NewGuid())"
& $exe run mfos/example.json $out
& $exe replay $out
Get-Content -Encoding UTF8 "$out\events.jsonl" | ForEach-Object { $_ | ConvertFrom-Json } |
    Format-Table seq, at_ms, type, request_id, activation_id, reason
```

Linuxでは実行ファイルが `build-mfos-a1/mfos-a1` になる。ルートのCMakeから組み込む場合は `-DMFOS_BUILD_A1=ON` を指定し、`mfos-a1` ターゲットをビルドする。既定は無効。

出力先には既存の親ディレクトリの下に新しい名前を指定する。既存の記録は上書きしない。**入力と出力の原文が残るので、実行記録はGit管理外の `build-*` 以下に置く。** [example.json](example.json) はすべて試験用のデータで、`origin: model` も過去のモデル出力を想定した設定値。

## 記録例の読み方

1. `run.json` で記録形式の版、実行・セッションID、ビルド、設定、仮想時刻と固定応答を含む入力列を確認する。ソースの識別には、CMake設定時のGitリビジョンと `mfos/` のC++ソース・ヘッダ・CMakeファイルから計算したハッシュを併記する。
2. `events.jsonl` の `history_imported` で元発話 `original` と同じ文面の差し替え `edited` を確認する。両方の記録を残し、第1起動の `input_submitted.messages` には順に `edited, u1` が並ぶ。第2起動では `edited, u1, o1, u2` となり、第1回答を位置2に提示している。
3. `input_received.event_id` を `request_id` で、起動から終了までを `activation_id` でたどる。`generation_ended` は生成の終了理由、`operation_result` は操作の有無・解析・許可・実行、`activation_ended` は提示と応答の成否を示す。
4. 最後の入力は仮想時刻1,000 ms、`session_ended` は3,601,000 ms。受領2件、起動2回、固定応答2件、回答2件。続く60分の追加起動、実モデル生成、操作実行はいずれも0件。実時間は未測定のため `unknown`、固定応答で使わない推論状態は `not_applicable` と記録する。

`replay` は保存した条件から同じホストを再実行し、イベントを順に全項目照合する。元のシナリオファイルは不要。終了行まで一致し、余分な行がない場合にだけ `replay OK` と件数を表示する。不整合や読み込み失敗は終了コード1。中断した記録から「起動なし」と判定しない。両ファイルが一緒に書き換えられた場合の真正性や、実モデルの生成再現性は検証の対象外。

## 条件を変える

- `history` は開始前の履歴。各発話は一意な `id`、`role`（`user` または `assistant`）、`author`、`created_ms`（0以下）、`origin`、`text` を持つ。由来は `user`、`model`、`fixed`、`synthetic`、`replacement`。差し替えは `replaces` で同じ役割の有効な元発話を指定する。取り込んだ履歴は `imported_by_origin` に集計する。
- `turns` に新しいユーザ発話を時刻順に並べる。`at_ms` は0から `until_ms` までの整数。入力なしの60分は `{"history":[],"turns":[],"until_ms":3600000}` で試せる。
- `reply.end` に `normal`、`token_limit`、`host_stop`、`inference_error` を指定する。組み立て失敗を試すターンでは `reply` を省き、`"fail_assembly": true` を指定する。
- `reply.operation` には操作要求のJSONを文字列で渡す。例は `"operation": "{\"name\":\"lookup_observation\",\"arguments\":{\"id\":\"A\"}}"`。正常終了時だけ名前と引数の形式を解析し、正しい形式でも実行は拒否する。操作指定がなく正常終了した発話と回答の組だけを次の入力に残す。

## CTestの判定項目

| 試験 | 期待する結果 |
|---|---|
| idle / normal | 仮想60分の呼び出し0回。通常回答の条件では1回だけ起動し、操作なし |
| assembly | 受領あり、組み立て失敗、呼び出し・提示・回答なし |
| malformed | 生成の正常終了と操作要求の解析失敗を区別し、実行0件 |
| stops | 上限・ホスト停止・推論エラーを区別し、途中出力を実行せず再試行なし |
| provenance | 同一文面のモデル由来と合成、差し替え元、提示順、過去と今回の生成件数を区別 |
| corruption / invalid | 終了行の欠落、起動ID重複、参照切れ、終了理由や操作結果の変更、不正な時刻や履歴などを拒否 |
