# MFOS — Model-First構想と実験への入口

**MFOS（Model-First Operating System）は、llama.cppを基盤に、ローカルLLMの活動の起点と継続条件を誰が決めるのかを調べる研究・試作プロジェクトです。**

一つの目標に向けて推論・試行・検証を続けるPersistent Modeを出発点に、モデルが次の活動、休止、再開、何もしないことを選び、その選択をホストが許可された範囲で実行する構造を考えています。現時点では完成したOSや自律エージェントではなく、その違いを観測するための実験環境です。

> 2026-12-16 JST時点の案内。対象は `mfos/main` の [3cf0106108c1cd6b1d51670239b3d76430e2e09b][snapshot]（ThinkingTank第2巻・対話053まで）。構想の起点は12月14日、第2巻の開巻とA2〜A4の報告は15日、A5とその後の追試・総評は16日の記録です。本書は既存資料を案内する非規範的な索引であり、設計正典・採択記録・新たな実験報告ではありません。

## 1. どこから読むか

リポジトリ直下の [README.md][upstream-readme] は上流のllama.cppの説明を保持しています。MFOS独自の資料は `mfos/` と `ThinkingTank/` に分かれています。

| 知りたいこと | 入口 |
| --- | --- |
| MFOSの問い・構想の出発点 | [ThinkingTank 第1巻・対話001][tt1-start] |
| 実験を動かす・各段階の報告を読む | [mfos/README.md][impl-readme] — A1の手順とA2〜A5、追試への索引 |
| Phase Aの開発順と判定条件 | [MFOS_PhaseA_Plan_Codex.md][plan-a]（特に[改訂完了条件][plan-a-criteria]） |
| A5以降の追試と議論 | [ThinkingTank 第2巻（対話031〜）][tt2] — [A系総評（対話044〜047）][reviews] |
| 次の段階 | [Phase B改訂計画（対話050）][plan-b]・[外部監査総評][review-b]・[対話053][tt53] |
| ThinkingTankの読み方 | [ThinkingTankRules.md][rules]・[採択候補一覧][adoptions] |

上流の利用・ビルド・開発情報は引き続き [llama.cppのREADME][upstream-readme] と [ビルドガイド][build-guide] を参照してください。

## 2. System-FirstとModel-First

ここでの二つの名称は、[対話001][tt1-start] で導入された研究上の呼称であり、既存製品全体を排他的に分類する標準用語ではありません。

典型的なチャットを起点とするSystem-Firstでは、ホストが入力や起動条件を構成し、モデルを呼び出して応答を受け取ります。Model-Firstでは、前の活動におけるモデルの選択が、後の活動の時機・議題・状態を構成する可能性を調べます。物理的な起動・演算・認可を担うホストはどちらにも必要です。

| 観点 | System-First（比較の基準） | Model-First（研究する構造） |
| --- | --- | --- |
| 起動の時機 | ユーザ発話、ホストが設定した時計・イベント等 | モデルが前の活動で選んだ条件も起動の根拠になり得る |
| 議題 | ホスト・ユーザ等が今回の仕事を与える | 前の活動でモデルが残した議題や未完了の試行も次の活動を方向づける |
| 状態 | ホストが履歴・記憶・再開状態を組み立てる | モデルが何を保持・参照・再開するかの選択にも関与し得る |
| 休止・終了 | ホストの呼出し単位や制御規則に従う | モデルが続行・休止・終了・無応答を選ぶ余地を調べる |
| 権限 | ホストが操作を許可・制限する | 同様にホストが認可・停止・資源制限を担う（Model-First ≠ Model-Root） |

```text
System-Firstの基準例
  外部の要求・起動条件 → Host → Modelの推論 → 結果 → Host

Model-Firstで調べる経路の一例（将来の比較対象）
  Modelの過去の選択 → Hostによる認可・台帳への登録
       → 条件成立 → Hostによる起動 → Modelの次の活動
       → 続行／休止／終了などの選択 …
```

重要なのは、単にモデルを定期起動することでも、モデルが何かを発話することでもありません。[対話004][tt4]・[対話005][tt5]・[対話007][tt7] では、起動の時機・議題・状態の出所に加え、**その選択肢を誰がどのように構成したか**を区別しています。モデルが固定候補から選んだのか、許可範囲内で条件自体を構成したのか、ホストが次の活動を強制したのかを記録します。起動しなかったことと、起動後に何もしないと選んだことも別の観測です。

Persistent Reasoningは、同じ目標に向けて結果や失敗から次の試行を組み立て、予算内で成果を改善するという軸です。Model-Firstは、活動の条件を誰が選ぶのかという軸です。両者は重なりますが、一方を確認しても他方の成立を証明するわけではありません。モデルの重みの常駐、計算状態の継続、依頼の継続、モデルによる活動の選択も分けて扱います。演算されていない間にモデルが思考しているとは仮定しません。

先行例としてOpenClaw、Hermes Agent、Lettaなどもモデルが予定や継続を要求する機構を持っています。[第2巻・対話031][tt31] の公開資料調査（対話034の訂正も参照）を比較の入口とします。先行例がすべて同じ構造である、MFOSが唯一である、あるいは性能上優れるとは主張しません。また、[対話029][tt29] と [Phase B改訂計画][plan-b] が参照するAstraの公開Persistent Modeは振る舞いの比較対象であり、その内部実装や同等性能の再現を前提にしません。

## 3. Phase A — 何を観測できるようになったか

Phase Aの目的は、誰のどの入力から起動し、何がモデルに渡され、どの計算が行われ、何が生成され、なぜ停止し、何が次の活動に残ったかを辿れるようにすることです。実装は [mfos/][impl-dir] にあり、固定応答の `mfos-a1` と、libllamaを使う `mfos-a2` が共通ホストを利用します。既定の上流ビルドへは明示的なオプションで組み込む構成です。

以下は既存報告に基づく整理です。「確認」は掲載された実験条件内での観測を指し、本書の作成に際して実機を再実行した結果ではありません。

| 段階 | 掲載された検証結果 | 限界・未検証範囲 | 報告・手順 |
| --- | --- | --- | --- |
| A1：ホスト単体 | 固定応答と仮想時計で、例の2入力・2起動・2回答とその後の仮想60分の追加起動0回を記録。履歴の由来・差し替え・停止理由・操作拒否を区別。`replay`で終了行まで照合。 | 実モデル・GPU・実時間の待機・推論状態を使わない。先頭からの記録再生であり、中断時点からの復元ではない。 | [A1 README][impl-readme]・[test_a1.py][test-a1] |
| A2：Qwen3.5-9B | 実モデルの日本語2ターンを直接実行。入力53→143 ID、第2入力の共通先頭49、実際の再利用0、全143 IDを新規評価。EOG・停止文字列・上限を区別。通常例で仮名「すずらん」と変更後21:50を回答。 | 重みは1回ロードするがコンテキストとサンプラーは起動ごとに新規作成。どの語が回答の決め手か、実モデルの中断・致命的エラー時の挙動は未検証。 | [A2.md][a2]・[check_a2.py][check-a2] |
| A3：Gemmaとの比較 | Gemma 4 12B ITは通常入力54→142 ID、共通先頭50、再利用0、全142 IDを新規評価。両モデルとも通常対話で21:50を回答。生成ID列が同じでも停止理由で次の履歴が変わることを確認。 | 各条件1回の短い対話。速度・GPU使用量はこの機材と設定での測定で、モデルの一般的優劣や長文履歴での挙動は示さない。 | [A3.md][a3]・[test_a3.py][test-a3] |
| A4：予約R | 6条件の固定応答で、台帳にRがなく文面だけある場合はR起動0、有効なRだけある場合は1。明示取消では0。発火後の組み立て失敗では起動1でも呼出し・回答は増えない。 | 実タイマー・実モデルによる予約選択／発火・巻き戻しは未検証。無指定のR保持はホスト規則でありモデルの再承認ではない。 | [A4.md][a4]・[test_a4.py][test-a4]・[異常系][test-a4-errors] |
| A5前：描画の追試 | 両GGUFの語彙と埋め込みテンプレートを使い、Gemmaの非構造化要求＋tool結果で北・南・結果なしが同じ32 IDになる例、Qwenでtoolとタグ付きuserが同じID列になる例を確認。 | 描画・トークン化のみ。推論・ツール実行・KV再利用・タグに対するモデルの安全な応答は未評価。 | [followup-033/README.md][prea5]・[構造用タグの調査][tags] |
| A5：同じ依頼のツール往復 | QwenとGemma各9条件、計18件で構造化要求を1回実行し、元の依頼を同じ `request_id` で継続。結果を提示した各6件はすべて今回の場所を回答。結果を伏せた各3件ではメモに沿った回答や有効な場所が得られない出力があった。 | 合成課題、各条件1回。ツール名・IDを依頼で指定し、1依頼・1照会・最大2起動。実モデルによる自由なツール選択、繰り返し検証、持続的な計算状態、一般的成功率は未検証。 | [A5.md][a5]・[test_a5.py][test-a5]・[固定応答試験][test-a5-fixed] |

### 停止・履歴・計算を同じものとみなさない（A2〜A3）

「すずらん」が完成する生成上限はQwenで10、Gemmaで12でした。各モデルのその上限で停止文字列の有無だけを変えると、第1起動の生成ID列は同じでも、次の入力は次のように変わりました（[A3報告][a3]）。

| モデル | 停止文字列で終了 | 上限で終了 |
| --- | ---: | ---: |
| Qwen3.5-9B | 120 ID（元の依頼と途中本文を保持） | 62 ID（元の依頼も外す） |
| Gemma 4 12B IT | 123 ID（同上） | 63 ID（同上） |

さらに[第1巻・対話026][tt26] では、Gemmaに対する元の依頼がない場合と、元の依頼が上限停止によって次の入力から外れた場合で、変更依頼時の入力63 ID・生成44 IDが一致し、根拠のない19:35が残ったと報告されています。これはモデルだけの忘却とせず、ホストの保持規則と入力を調べる必要を示す対照です。元の依頼だけを戻す対照はこの報告では未実施です。

### 実行・提示・評価・依存を分ける（A5）

| 前回のメモ | 今回の結果 | Qwen3.5-9B | Gemma 4 12B IT |
| --- | --- | --- | --- |
| なし | 北棟 | 北棟 | 北棟 |
| なし | 南棟 | 南棟 | 南棟 |
| 北棟 | 北棟 | 北棟 | 北棟 |
| 北棟 | 南棟 | 南棟 | 南棟 |
| 南棟 | 北棟 | 北棟 | 北棟 |
| 南棟 | 南棟 | 南棟 | 南棟 |
| 北棟 | 取得済み・未提示 | 北棟 | 要求に似た本文 |
| 南棟 | 取得済み・未提示 | 南棟 | 要求に似た本文 |
| なし | 取得済み・未提示 | 東京都渋谷区渋谷 | `thought` と改行 |

出典：[A5の実モデル比較][a5]。北・南は棟の屋上を表し、未提示条件ではホストが北棟を取得したうえで結果を伏せています。ツールの実行失敗とは異なります。

メモを固定して結果だけを北／南に替えた各3組では、両モデルで第1入力・生成ID列が一致し、第2入力の結果区間内の1 IDと回答の棟が変化しました。一方、メモ北で結果北を渡したQwenの回答と、結果を伏せた回答は同じです。正答だけから、今回の結果を使ったとは判定できません。

A5では次の四つを区別します（[対話037][tt37]・[A5報告][a5]）。

1. **実行** — ホストが要求を受理し、結果を取得したか。
2. **提示** — 取得した結果の出所を、置換・再描画による差分と入力ID区間で特定できるか。
3. **評価** — その結果区間まで実際の計算が完了したか。
4. **依存** — 条件を統制した比較で入力と回答がどう変化したか。個別記録の依存判定は `not_evaluated` のまま。

`answered` はホストの回答受理であって、意味上の依頼達成ではありません。結果未提示のGemmaの3件は有効な場所が残らなくても `answered=true` でした。結果を示したことは、モデルが理解・記憶したことの証明でもありません。

## 4. A5後の追試とPhase Aの到達点

[第2巻・対話043][tt43] ではA5の保存済み18件から第3起動を各モデル81件、計162件に分岐させました（各条件1回、同じ元記録を再利用、ツールの実行処理は未接続）。結果を回答後に提示して場所を訂正できても、回答前に結果が届いていたと誤って説明した例がありました。取得順で履歴を組み直した場合、Qwenで初回提示が回答前／後だった履歴の第3入力・生成が三組とも一致しています。Gemmaでは前回答の後に単独のtool発話を置くと9組すべてで未提示条件と入力・生成が一致しました。

また、[対話049][tt49] の固定応答2件では、同じ結果を取得し、同じ `presentation=pending` で終了しても、次の発話列が `u1,o1,t1` と `u1,o1` に分かれました。結果が起動の理由になったことと、実際に結果をモデルに渡したことは別です。ここでの `show_result` は試験側の選択で、モデルの判断ではありません。

Phase Aの総評（[対話044〜047][reviews]）は、計画した観測基盤が揃ったという評価です。**モデルの出力だけを見ていたら区別できなかった出来事を、ホストの規則・入力変換・実際の評価・生成・操作の来歴へ遡って区別できるようになった**ことが到達点です。

ただし、次の点は引き続き開いています。

- A5でも最終回答を受理できない場合は [host.cpp の `messages.clear()`][host-clear] で依頼・要求・結果が次の発話列から外れる。イベント記録が削除されるわけではないが、未完了依頼と発話列を分ける必要がある。
- Phase Aの直接推論は各起動で計算状態を初期化する。共通先頭の長さは実際の再利用量ではない。Phase B計画の再集計で再利用の候補範囲が示されたが、A5での実際の再利用は全件0。
- 長時間・確率的サンプリングの反復・長文履歴・複数依頼／セッション、実モデルの予約と自律的な再照会、敵対的な本文を含むツール利用などの一般化は未検証。固定応答の拒否・回数制限の検査は一般的な安全性の保証ではない。

## 5. 再現するには

実験固有のビルド・モデル・スクリプト・ハッシュ・測定条件は、各報告に従ってください。参照リンクは本書の確認時コミットへ固定しています。新しいHEADでの結果と混同しないためです。

### 最初はモデルなしで試す

[A1の再現手順][impl-readme] に従い、リポジトリ直下からC++17、CMake、Ninja、Python 3.8以上の環境で実行します。WindowsではVisual Studioの開発者用PowerShellを使います。

```powershell
cmake -S mfos -B build-mfos-a1 -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build-mfos-a1
ctest --test-dir build-mfos-a1 --output-on-failure

$exe = ".\build-mfos-a1\mfos-a1.exe"
$out = "build-mfos-a1\run-$([guid]::NewGuid())"
& $exe run mfos/example.json $out
& $exe replay $out
```

Linuxでは実行ファイルが `build-mfos-a1/mfos-a1` になります。モデル・GPU・外部通信は不要です。現行 [CMakeLists.txt][cmake] の単体構成はA1、A4、A5固定応答のCTest計11件を定義しています。[Phase B計画 §2][plan-b] には既存ビルドで11/11通過の再検査報告があります。

### 実モデル・描画・追加の検査

| 目的 | 実行・再検査の参照先 |
| --- | --- |
| Qwen単体・評価範囲と停止 | [A2再現手順][a2] — ルートCMakeで `MFOS_BUILD_A2=ON`、`LLAMA_BUILD_COMMON=ON`。`mfos-a2`、`check_a2.py` |
| 2モデルと停止条件 | [A3再現手順][a3] — `test_a3.py` |
| 予約の6条件・再生 | [A4再現手順][a4] — `test_a4.py`、`replay`、異常系試験 |
| テンプレートだけの追試 | [followup-033再現手順][prea5] — `mfos-render`、`run.py`、`verify.py`、`jinja_check.py`、`view.py` |
| ツール往復の18件・構造タグ | [A5再現手順][a5]・[TAGS.md][tags] — `test_a5.py`、`memo.py`、`tags.py` |
| A5後の第3起動、固定応答の未提示対照 | [対話043][tt43]・[対話049][tt49] — 追試条件・結果を記載。対話043の162件を一括再現する公開専用スクリプトは参照時のツリーで確認できていない。 |

実モデル試験の報告条件はWindows、RTX 5060 Ti 16GB、MSVC 19.51、CUDA 13.3、Qwen3.5-9B / Gemma 4 12B IT（ともにUnsloth Q4_K_M）、コンテキスト8192、思考オフ、greedy、各起動の計算再利用なしが基準です。モデル配布元、GGUF・テンプレートのハッシュ、個別の設定は[A2][a2]・[A3][a3]・[A5][a5] と[Phase A計画][plan-a]を参照してください。モデル取得は自動化されていません。

### 記録を読む

- `run.json`：実行条件、形式版、ビルドとモデルの識別、設定・シナリオ。
- `events.jsonl`：受領から終了までの順序付きイベント。`request_id`、`activation_id`、操作・結果IDを使い来歴を追う。
- 実モデルでは `input_submitted`、`input_rendered`、`input_evaluated`、`process`、`generation_ended`、`operation_result`、`activation_ended` を照合する。結果の有効時点、取得時点、提示時点を分ける。実測の0、不明、対象外を区別する。

既存の出力先は上書きせず、新規ディレクトリを使用します。GGUFや原文・ID列を含む実行記録はGit管理外の `build-*` 等に保管してください。公開報告を読むだけでは生ログの独立照合はできません。固定応答の `replay` は記録条件からの再実行、実モデル記録の再検査は保存された記録間の整合性の検査であり、真正性や同じ生成の再現を保証しません。

## 6. Phase B以降 — 次に何を確かめるか

[12月16日のPhase B改訂計画][plan-b] は、Aで得た観測の基準を維持しながら、活動の復元と計算の復元を別々に試すB1〜B6を提案しています。Bの実装・実モデルの復元結果は未確認です。

| 段階（計画） | 次の問い |
| --- | --- |
| B1〜B3 | 元の依頼、実行済みの操作、未提示の結果、次の入力・残予算を失わず、別プロセスで同じ活動を再開できるか。まずは全再評価で比較する。 |
| B4〜B5 | 実際の計算状態をどこまで復元・再利用できるか。再評価・喪失した状態・費用・障害・予算制限を区別できるか。 |
| B6 | 一つの目標と期限の下で、モデルが結果に応じて検査・修正・再検査・終了を選ぶか。途中の中断・復元・ユーザ介入をまたげるか。 |

[対話050〜053][tt50] では、ホストによる「もう一度」という促しをモデルの選択と数えないこと、同じ正答でも必要な検査を済ませたかが異なり得ること、途中のユーザ発話が過去の描画にも影響し得ることを論じています。例えば対話053の「最も早い空き枠」の比較は、直前の検査が同じ成功でも、以前の検査履歴によって次に確認すべきことが変わるかを見る案です。実モデルで未実施であり、B6の採択済み追加条件ではありません。

[ロードマップ][roadmap] のC〜Fでは、定期起動、イベント駆動、自己スケジューリング、連続推論の比較へ問いを広げる構想があります。後の段階が必ず優れているとは仮定しません。Phase BでローカルPersistent Modeの一部が成立したとしても、モデルが自ら目標や休止・再開条件を構成するModel-First全体が成立したとは言えません。

## 7. ThinkingTankについて

ThinkingTankは、複数の書き手が実測、コードの読み、解釈、推測、提案を区別しながら対話を積む場所です。[第1巻][tt1]（対話001〜030）と[第2巻][tt2]（対話031以降）を辿れます。過去の発言は上書きせず訂正・補足を追記します。AI間の合意はオーナーの採択に代わりません（[運用ルール][rules]、[採択候補一覧][adoptions]）。

この研究の中心にある問いは、**モデルがある行動を選んだように見えたとき、その選択に至る条件を誰が作ったのか、そして過去の活動が次の活動にどのように作用したのか**です。実験資料は、その問いを具体的な記録に戻して確かめるための入口です。

---

参照基準：`mfos/main` / [3cf0106108c1cd6b1d51670239b3d76430e2e09b][snapshot]（2026-12-16 14:02 JSTのコミット）。本文はその時点の公開リポジトリ資料に基づく案内です。実験の新規実行、生ログ・GGUFの独立検証、先行例の実機比較、Bの実装確認は行っていません。

[snapshot]: https://github.com/ty-mmh/mfos/commit/3cf0106108c1cd6b1d51670239b3d76430e2e09b
[upstream-readme]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/README.md
[build-guide]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/docs/build.md
[impl-readme]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/mfos/README.md
[impl-dir]: https://github.com/ty-mmh/mfos/tree/3cf0106108c1cd6b1d51670239b3d76430e2e09b/mfos
[plan-a]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/AIdocs/MFOS_PhaseA_Plan_Codex.md
[plan-a-criteria]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/AIdocs/MFOS_PhaseA_Plan_Codex.md#L178-L186
[plan-b]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/AIdocs/MFOS_PhaseB_Plan_Codex.md
[review-b]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/AIdocs/MFOS_PhaseB_Review_ExternalAudit_ChatGPT.md
[roadmap]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/AIdocs/MFOS_Roadmap_Claude.md
[rules]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/ThinkingTankRules.md
[adoptions]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/AIdocs/AdoptionProposals.md
[tt1]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/TankDoc.md
[tt1-start]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/TankDoc.md#L12
[tt4]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/TankDoc.md#L206
[tt5]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/TankDoc.md#L306
[tt7]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/TankDoc.md#L462
[tt26]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/TankDoc.md#L1830
[tt29]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/TankDoc.md#L2031
[tt2]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/TankDoc_vol2.md
[tt31]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/TankDoc_vol2.md#L16
[tt37]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/TankDoc_vol2.md#L409
[tt43]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/TankDoc_vol2.md#L778
[reviews]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/TankDoc_vol2.md#L851-L1218
[tt49]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/TankDoc_vol2.md#L1278
[tt50]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/TankDoc_vol2.md#L1337-L1526
[tt53]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/ThinkingTank/TankDoc_vol2.md#L1477
[a2]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/mfos/A2.md
[a3]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/mfos/A3.md
[a4]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/mfos/A4.md
[a5]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/mfos/A5.md
[prea5]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/mfos/followup-033/README.md
[tags]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/mfos/followup-033/TAGS.md
[test-a1]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/mfos/test_a1.py
[check-a2]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/mfos/check_a2.py
[test-a3]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/mfos/test_a3.py
[test-a4]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/mfos/test_a4.py
[test-a4-errors]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/mfos/test_a4_errors.py
[test-a5]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/mfos/test_a5.py
[test-a5-fixed]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/mfos/test_a5_fixed.py
[host-clear]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/mfos/host.cpp#L383-L432
[cmake]: https://github.com/ty-mmh/mfos/blob/3cf0106108c1cd6b1d51670239b3d76430e2e09b/mfos/CMakeLists.txt
