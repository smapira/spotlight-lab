# program.md — Spotlight Lab 自律研究規則

> 本書は agent が守る研究規則の正本である。`documents/plan.md` §4 と `README.md` §6・§9 の運用化であり、項目立ては Karpathy autoresearch の `program.md` (setup / loop / logging / timeout) を踏襲する。campaign 固有の数値 (試行数・予算・分割) は `configs/` の凍結 manifest が定め、本書の規則に従って記録する。

## 1. Setup: 実験開始前の合意

1. 対象 campaign の凍結 manifest (`configs/`) を読み、主指標・tie-break・制約 (候補・クエリ・latency・API 費上限)・dev/test 分割・seed・adapter・fusion 則を確認する。凍結されていない campaign は開始しない。
2. 使用するファイルを読む: `README.md` (研究骨子)、本書 (規則)、凍結 manifest、直前の trial ledger。評価器 (`evaluator.py`)・正解データ・sealed test の中身は読まない、変更しない。
3. データの存在を確認する: 研究コーパスが隔離 volume に mount され、index coverage が手順通り確認できること。coverage 100% 未満では scored 実験に入らない。
4. ledger を初期化する: 追記専用 ledger (JSONL) + campaign manifest。既存 ledger がある campaign では先頭から再開し、二重計上しない。
5. 上記を確認してから loop に入る。sealed test の実行は本書 §6 の条件でのみ行う。

## 2. AI の役割: 仮説生成と分析のみ

- AI がしてよいのは (a) 現戦略と過去 ledger の分析、(b) 1 つの構造化 mutation + 明示仮説の提案、(c) 開発診断 (bounded: 件数・文字数上限) に基づく失敗要因の分類、である。
- 評価・採否の判定は決定論プログラム (evaluator) が行う。AI は自己採点しない。開発指標の改善は意思決定の入力であり、採否そのものではない。
- 開発診断のみを入力とする。sealed test のラベル・内容を仮説生成に使わない。失敗分析が文書対応表 (lookup table) にならないよう、ledger 要約は集計に留める。
- 開発ラベルは per-document の本番クエリ生成器に見せない。
- 迷ったら単純な方を選ぶ: 同程度の改善なら複雑な戦略を採らない。等価で単純化できる変更は積極的に残す。

## 3. 禁止事項: 変えてはならない面

1. 評価器・正解データ・予算 (試行/時間/API 費)・test split・corpus を変更しない。変更の必要を感じたら人間向け issue として出し、新規 campaign の承認を待つ。
2. 検索は read-only のみ。research volume 外の探索・書込み、自動 reindex (誘発操作を含む) を禁止する。`mdfind -onlyin <corpus_root>` の範囲限定を外さない。
3. private 内容・フルパス・認証情報を remote LLM に送らない。既定では remote に送るのは bounded 診断 (戦略・指標・集計) のみとし、ファイル内容・メタデータ本文は送らない。
4. 新規パッケージの導入・依存の追加を独断で行わない (`pyproject.toml` の変更は人間の承認が必要)。
5. sealed test の評価コード・ラベルへの書込み、sealed 分割の繰り返し利用 (test-set tuning) を禁止する。
6. 戦略は構造化 JSON + schema 検証 + query compiler 経由でのみ Spotlight に届ける。shell への素朴な文字列連結・直接コマンド実行で検索しない。

## 4. Experimentation: 実験 loop

以下を繰り返す (`README.md` §6 の擬似コードを正とする):

1. 現戦略・過去 ledger を取得する。
2. 成功・失敗要因を分析する (開発診断のみ入力)。
3. 1 つの構造化 mutation + 明示仮説を提案する。
4. schema 検証→重複検査 (`already_tested`)→同一予算で実行する。
5. 決定論 evaluator が指標・制約から採否を判定する。
6. 条件・結果・判定理由を ledger に永続化する (成功も失敗も crash も残す。revert した試行は `discard`/`crash` として記録する)。
7. 結果を次の仮説生成に利用する。incumbent の微修正に固執せず、定期的に非 incumbent の対照探索を混ぜる。
8. いずれかの上限に達したら freeze し、sealed test は別コマンドでのみ実行する。

## 5. Logging: 全試行の記録

- 1 trial の必須項目: strategy hash・親試行・仮説文・データセット版+split hash・OS build・index coverage・query adapter (interface を含む)・生成クエリ・出力参照 (privacy-safe)・指標・latency・model/version・prompt hash・token/cost・判定・失敗理由。
- ledger・report に private 内容・フルパス・認証情報を含めない。
- 順序は「観測順序」としてのみ記録し、Spotlight 内部ランキングの断定文を書かない。

## 6. Sealed test: 別コマンドのみ

- sealed test は採否確定後の最終評価コマンド (`evaluate --split test`) でのみ実行し、1 回を原則とする。開発 loop 中に実行しない。
- sealed 実行回数を ledger に記録する。2 回目以降は test-set tuning の疑いがあるため、人間の承認なしに行わない。
- sealed 結果で開発戦略を修正しない。修正が必要なら新規 campaign として分岐する。

### Split-aware comparison and denominators

- Dev is the strategy-selection split; the selected best dev score is
  selection-optimistic. Held-out is a separate, untouched evaluation split.
  Do not interpret a difference between their aggregate rates as a paired
  decline or as a direct before/after comparison.
- Report binary hits as `x/n` and a proportion/percentage-point difference.
  The proportion already normalizes different denominators; do not
  log-transform hit counts or rates. State n because one hit has a larger
  effect on a smaller split.
- Compare baseline and candidate on the same inputs using paired outcomes.
  For binary Hit@K/Hit@1, report aggregate discordant/concordant counts and an
  exact two-sided McNemar test. For MRR@K, use per-input paired differences.
  Missing or unscored inputs are reported as excluded, not counted as misses.
- Persist only privacy-safe aggregates, never input/topic IDs or per-input
  rows. A legacy one-shot result without paired outcomes cannot be repaired by
  rerunning a consumed held-out split; label the paired analysis limitation.
- Describe search coverage as exhaustive only over the frozen values actually
  enumerated. List fixed and untested dimensions; never call a small grid
  exhaustive over every parameter supported by the compiler or Spotlight.
  Distinguish term-selection weights (for example TF-IDF) from weights sent to
  the search engine; do not imply Spotlight accepts a weight it does not expose.

## 7. Timeout と停止条件

- 停止条件は凍結 manifest の `max_trials`・wall-clock 上限・API 費上限のいずれか早いもの。到達したら loop を止めて best を seal する。
- 1 試行が既定 timeout を超えたら kill して失敗として記録し、revert する。timeout 値自体の変更は新規 campaign 扱いとする。
- 上限到達後に「あと少し」と続行しない。継続は人間が新しい上限の campaign を承認した場合のみ。
- 人間に停止されたら直ちに止め、進行中試行の状態を ledger に残す。
