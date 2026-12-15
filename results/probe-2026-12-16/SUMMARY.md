# Phase 1A probe 実施サマリ (2026-12-16, T1 G1 根拠)

> 実機: macOS 26.4.1 (build 25E253) / arm64。interface は `mdfind -onlyin` CLI。
> 順序は観測順序であり、Spotlight 内部のランキングを示すものではない。
> 内部実装・スコアに関する断定文は含めない (表現規約 lint 済み)。
> G1 判定は人間レビュー待ち。

## 成果物

- corpus: `/Volumes/SpotlightLab/corpus` (35 files, seed 20261216,
  digest `ab9ac86abd11fb35`)
- メンバー表 (Spotlight 独立): `datasets/probe_corpus_members.json`
- manifest: `experiments/probe-phase1a.json` +
  `results/probe-2026-12-16/manifest.json`
- 表: `results/probe-2026-12-16/results.md` (+ `attrs/match/boolean/text.json`,
  `stability.json`, `coverage.json`, `ledger.jsonl`)

## T1-01 coverage

- 35/35 (100.0%)、1 attempt で収束 (elapsed 約 1.7s)。
- 手順: `mdls` 属性確認 → `mdfind -onlyin` (coverage token `slcovNNN`) →
  poll (interval 5s / timeout 180s)。除外 0 件のため scored 集計の除外は発生せず。
- 日本語最小 fixture: filename `請求書`・本文 `請求書番号JP-0707` 等を含む
  `seikyu-lab-請求書-07.txt` を配置し、メンバー表に記録した。

## T1-02 属性可用性 (観測事実)

- 取得できた: `kMDItemFSName` (labinvoice-042)、`kMDItemTextContent`
  (SpotlightLabProbe)、`kMDItemDisplayName` (同 filename 語)、
  `kMDItemContentType == "public.plain-text"` (txt 34 件)、
  `kMDItemKind == "*text*"` (同 34 件)。
- 取得できなかった: `kMDItemTitle`、`kMDItemKeywords` (0 件)。`mdls` でも
  当該 .txt に同属性はなく、両者の観測は一致した。
- 修飾子 `cd` / `c` / `d` / なし のいずれでも `SpotlightLabProbe` は取得できた。
- 未知・typo 属性は compiler allow-list が実行前に拒否する (単体テストで確認)。
- allow-list 確定案: FSName / DisplayName / TextContent / ContentType /
  Kind を有効、Title / Keywords を .txt では無効として記録する。
  最終確定は G1 レビューで行う。

## T1-03 一致意味 (観測事実)

- `paris` 対照: 完全一致 (`== "paris"cd`) は paris.txt・Paris-guide.txt の
  2 件。部分一致 (`*paris*`cd) は paris-france.txt・comparison.txt を加えた 4 件。
  前方一致 (`paris*`) は 3 件 (comparison 除外)。後方一致 (`*paris`) は 2 件。
- 大文字小文字: `cd` 付きは `paris`/`Paris` いずれの表記でも 4 件が一致した。
  修飾子なし `*paris*` は 3 件で、本文が `Paris` (大文字始まり) の
  Paris-guide.txt を含まなかった。
- `?`: `c?t`、` *c?t*`、`ca?.txt` (FSName) のいずれも 0 件だった。
  同語幹の `c*t` は cat/cut/cart の 3 件を取得した。
- diacritic: `cafe`/`café` + `cd` は cafe.txt を取得した。修飾子なし `cafe`
  は 0 件だった (本文表記は `café`)。
- 特殊文字: `*said \"hello\"*` は compiler escaping を通過して実行され
  (rc=0, injection なし)、結果は 0 件だった。`hello` 単独・`said` 単独・
  AND 結合は quotetest.txt を取得した。

## T1-04 boolean (観測事実)

- AND (author-aoi && kind-alpha) → bool-01 のみ。OR (aoi || ren) → 5 件。
  grouped `(aoi||ren)&&(alpha||beta)` → bool-01〜04 の 4 件。
  いずれもメンバー表の直交設計と一致した。
- 空結果 (存在しない語との AND) → 0 件。ledger に `empty-result` として記録。
- over-broad 候補 (filler/generic の OR) → 10 件。ledger に `over-broad` として記録。
- 括弧不整合・空節は compiler が実行前に拒否する (単体テストで確認)。

## T1-05 テキスト・文脈 (観測事実)

- 頻度 (1 回 vs 20 回)・文書長 (短 vs 長)・希少語・配置 (文頭 vs 文末)・
  timestamp (2020 vs 2026)・形式 (md/txt) の各対照は、いずれも両文書が
  取得された (集合の差は観測されなかった)。観測順序は freq/len 対照で
  短・低頻度側が先に記録されたが、順序の意味づけはしない (観測のみ)。
- 言語対照: 英語 `EN-0707` は両 EN 文書を取得した。日本語本文は
  `費用` が japanese-seikyu.txt を取得した一方、`請求書番号`・`請求書*`・
  `納品書確認`・`コンサル*` は 0 件だった。同一文書内の ASCII 語
  (`JP-0707`、空白区切り) は取得できたが、日英境界に接する `JP-0707`
  (`請求書番号JP-0707`、区切りなし) は取得できなかった。
  日本語 filename (`FSName == "*請求書*"`) は取得できた。
- 日本語 tokenizer の内部動作については断定しない。追加の切り分けは T2 以降の課題とする。

## T1-06 安定性 (観測事実)

- 同一クエリ 10 回: 集合一致率 1.0・順序一致率 1.0 (3 クエリとも)。
- latency: p50 約 0.046s、p95 約 0.048–0.049s、mean 約 0.047s。
- ingestion 待ち: 本 campaign 時は coverage が初回 poll で 100% だった。
  別途の新規ファイル追加試験では約 2–3s で `mdfind` にヒットした
  (親エージェントの事前確認では 12–15s)。ばらつきがあるため既定
  timeout (coverage 180s、単一クエリ 30s) は保守的なまま据え置く。
- reindex 操作は行っていない (mdutil -E / mdimport 未使用)。

## G1 判定用チェックリスト

- [x] T1-01–T1-06 の表が `results/probe-2026-12-16/` に揃っている
- [x] coverage 手順 (poll 条件・timeout) が文書化されている (本書 + manifest)
- [x] 既定 timeout (coverage 180s / query 30s / repeats 10) の根拠値がある
- [x] allow-list 属性の確定案がある (G1 レビューで凍結)
- [ ] G1 人間レビュー (待ち)
