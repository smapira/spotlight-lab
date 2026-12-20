# Spotlight Lab 研究報告 (T5-01): フォールバック campaign の公開報告

> 実施日: 2026-12-16（Robust04 D2D campaign は 2026-12-20 追記、§3.6）。対象: T1–T4 の全 campaign + T5-02 最終 sealed 評価 + Robust04 D2D dev/held-out。
> 日本語で記す。技術識別子・引用は原語のまま。
> 順序は観測順序としてのみ記録し、Spotlight 内部実装の断定文は含めない (表現規約 lint 済み)。
> 制限データの再配布は含めない (準備スクリプト + manifest + hash のみ)。

## 1. 要旨

- macOS Spotlight をブラックボックスとして扱い、供給する情報とクエリ生成の最適化で候補取得性能が変わるかを、凍結 campaign で測定した。
- フォールバック合成 corpus (56 文書・12 topics) 上では、決定論の凍結戦略 (`filename/tokens/3/FSName+TextContent/AND`、hash `2c5a9f7b6b53f307`) が dev Hit@100 1.0 に到達し、sealed test (4 topics) でも Hit@100 1.0 / MRR@100 1.0 を観測した (T2 固定ベースライン sealed 値 Hit@100 0.5 / MRR@100 0.5 からの paired 差 +0.5。n=4 のため Wilson 95% 区間は重なり、一般化の優越主張はしない)。
- 同時に、フォールバック合成 corpus の識別力不足と Hit@100 飽和、実 LLM 効果未測定、G4 未達 (DSPy/MIPRO 見送り) を含む失敗・限界を記録した。2026-12-20 には、owner の NIST agreement 下で既存 host corpus を使う Robust04-derived D2D campaign を non-LLM で実施した（§3.6）。dev では baseline Hit@100 0.1 から 0.4125 へ改善したが、held-out (n=20) では 0.2 から 0.25 へ縮小し、一般化の優越主張はしない。
- 成果物: 本報告 / 凍結 validated 戦略 (`strategies/validated-fallback-2026-12-16.json`、golden テスト付き) / 互換メモ (`documents/validated-strategy.md`) / 最終評価一式 (`results/final-2026-12-16/`)。
- 2026-12-21 には issue #9 の ThinkQE-inspired 反復拡張を synthetic 評価 (§3.10) と owner 承認下の focused Robust04 dev subset (n=10, local real model) (§3.11) で検証した。実 model は 30/30 rounds 有効な structured analysis を返したが、n=10 subset では Hit@1/Hit@100/MRR は baseline と同値で改善せず、latency は約8倍だった。held-out は未アクセスで、一般化の主張はしない。

## 2. 研究課題 (RQ) と回答の所在

| RQ | 問い | 回答の所在 |
|---|---|---|
| RQ1 | どの属性・演算子が候補取得・順序・latency に効くか | §3.1 probe 表 (属性可用性・一致意味・boolean・安定性)。内部実装の断定なし |
| RQ2 | どの入力特徴・クエリ生成が固定予算下の coverage を最大化するか | §3.2–§3.5 (dev Hit@100 主指標、予算超過は失格)。AND+TextContent 形が hard 2 件を拾った |
| RQ3 | 自律探索は固定・非 LLM 最適化を上回るか | §3.3 同一空間・同一予算の grid/random/stub 対照。grid/random (MRR 0.9) が stub (MRR 0.642) を上回った |
| RQ4 | 言語・形式・配置・OS 版を超えて汎化するか | 日本語最小対照 (T1–T4 の JA 差分) のみ。英語 Robust と混ぜた平均では結論しない。OS build 別再現は未実施 |

## 3. Campaign 結果

再現メタ (全 campaign 共通): 実機 macOS 26.4.1 (build `25E253`) / arm64、interface は `mdfind -onlyin` CLI、reindex なし。corpus snapshot `cf39e80d5a306fee` (benchmark)、probe corpus digest `ab9ac86abd11fb35`。指標エンジンは `ir_measures` 0.4.3 (不在時は定義一致の stdlib fallback。200 件のランダム差分で一致検証済み)。主指標 Hit@100、tie-break MRR@100→latency 低。K=100、`rel_threshold` 1、fusion `concat-dedup-first`、unjudged `report-only` (Judged@K 併記。0.5 未満は結論割引)。

### 3.1 T1 — Phase 1A probe (観測)

- corpus: `/Volumes/SpotlightLab/corpus` 35 件 (seed 20261216)。coverage 35/35 (100.0%)、初回 poll で収束。除外 0 件。
- 属性可用性 (観測事実): 既存 fixture では `kMDItemFSName` / `kMDItemDisplayName` / `kMDItemTextContent` / `kMDItemContentType` / `kMDItemKind` の検索結果を観測した。T1 の `.txt` では Title / Keywords 値を確認できず検索可否は未判定。2026-12-19 の専用 root RTF/PDF 試行も索引 poll が収束せず未判定だった。一方、親 worktree で直接実行・再実行した volume-root RTF 試行では `mdls` が既知 Title / Keywords 値を返し、両属性 query が fixture を返した。環境は macOS 26.4.1 (build `25E253`) / arm64 / HFS+、indexing enabled。この結果は当該 RTF metadata route に限定し、他形式・import route・OS 条件への一般化はしない。詳細・provenance: `results/attribute-reprobe-2026-12-19/`。
- 一致意味 (観測事実): 完全/前方/後方/部分一致の差分表を記録。`?` は 0 件 (`c*t` は 3 件の陽性対照あり)。`[d]` の差分あり (café)。引用符は escaping 通過・実行可 (0 件)。
- boolean (観測事実): AND/OR/grouped が直交設計と一致。空結果は `empty-result`、filler OR の 10 件は `over-broad` として ledger に記録。
- テキスト・文脈 (観測事実): 頻度・長さ・希少語・配置・timestamp・形式の各対照は両文書とも取得 (集合差なし)。日本語は filename `請求書`・本文 `費用` が取得可の一方、`請求書番号` 等の本文語は 0 件 (同一文書の ASCII 語は取得可)。tokenizer 内部の断定はしない。
- 安定性 (観測事実): 同一クエリ 10 回で集合一致率 1.0・観測順序一致率 1.0。p50 約 0.046s、p95 約 0.048–0.049s。新規ファイルの索引反映は別途試験で約 2–3s (事前確認 12–15s)。既定 timeout (coverage 180s / query 30s) は保守的なまま据え置く。
- 表: `results/probe-2026-12-16/` (`SUMMARY.md`、`results.md`、`coverage.json`、各 `*.json`、`manifest.json`、`ledger.jsonl` 87 行)。

### 3.2 T2 — Phase 2 benchmark (評価基盤・ベースライン)

- corpus: `/Volumes/SpotlightLab/benchmark` 56 文書・12 topics (EN 10 + JA 2、easy 8 + hard 4、seed 20261217)。coverage 56/56 (100.0%)。dev 8 / test 4 (topic 単位・事前凍結)。
- dev (8 topics): spotlight-a (strategy A) Hit@100 0.875 / MRR@100 0.875 / Judged@100 0.688。bm25・tfidf は Hit@100 1.0 (Judged@100 ≈ 0.05 のため結論割引の警告付き)。
- test/sealed (4 topics、sealed 1 回目=固定ベースライン記録): spotlight-a Hit@100 0.500 / MRR@100 0.500 / Judged@100 0.375 / empty 0.5。bm25・tfidf は Hit@100 1.0 (Judged@100 ≈ 0.05)。
- BM25/TF-IDF 参照系は Spotlight と情報・索引・計算が異なる外部参照であり、一致を前提にしない。README §1 の歴史値は統制比較ではないためベースラインに転用していない。
- sealed 再実行ガードの動作を確認 (2 回目は拒否)。report 雛形を固定 (`report.py`、固定列順・Judged・除外率・sealed 回数・未記入警告)。
- Wilson 95% 区間 (参考): dev baseline-a 7/8 → [0.53, 0.98]。sealed baseline-a 2/4 → [0.15, 0.85]。

### 3.3 T3 — Phase 3 research loop (同一空間・同一予算の対照)

- 凍結空間 32 通り、予算 max_trials 12 / wallclock 900s / cost 0、dev 固定。3 proposer が各 13 行 (baseline + 12 提案) の ledger を残した。予算消化: trials 13/13、wallclock 4–7s/900s、cost 0/0。sealed 新規実行なし。
- grid best (trial 3、`2c5a9f7b6b53f307`、`filename/tokens/3/FSName+TextContent/AND`): dev Hit@100 1.0 / MRR@100 0.9。
- random best (trial 4、`f4f82b8889769b75`、`filename/tokens/5/FSName+TextContent/AND`): dev Hit@100 1.0 / MRR@100 0.9 (filename 語が 2 語のため max_terms 3/5 は同動作の等価例。単純な 3 を凍結対象とした)。
- stub best (trial 11、`cb086d79d2867073`、`filename+body/tfidf/5/FSName+TextContent/OR`): dev Hit@100 1.0 / MRR@100 0.642。stub の principled 順は operator を変えないため AND に届かず、fallback 采样でも予算内に AND+TextContent を引けなかった (stub の operator 変異なし弱点の特定)。
- 採否例: Hit@100 改善 ∧ 制約 pass ∧ 未試行で採択、Hit 同値・MRR 劣位で棄却、再提案は `already_tested` で破棄。実機 39 試行中 crash 0。
- 観測順序の不安定 (正直な記録): 同一クエリ (baseline OR) の dev MRR が benchmark 時 0.875 → optimize 時 0.575 に変動した (Hit@100 は 0.875 で安定)。T1 安定性 probe (連続 10 回・一致率 1.0) と矛盾せず、短時間の連続実行は安定だが時間を置くと順序が変わる。MRR の tie-break は順序ノイズを含むため、採否の主根拠は Hit@100 とする。

### 3.4 T4 — Phase 4 対照 (PRF-inspired / query2doc-inspired)

- T3 grid best を anchor とする dev-only campaign (4 行=anchor+3 arms)。T2 manifest は不変 (新規 P2 分岐、arm 上限 `max_queries_per_topic: 2` は全 arm 同一)。sealed 未実行。cost 全 arm 0.0、wallclock 2.3s/900s。
- anchor (`none`): Hit@100 1.0 / MRR@100 0.9。`q2d-distill` (stub): Hit@100 1.0 / MRR@100 1.0 (採択。FB-EN-01 が rank 5→1)。`q2d-naive` (stub): Hit@100 0.0 (index にない marker 語の AND 付加で全 topic 空結果)。`prf`: Hit@100 0.875 / MRR@100 0.875 (FB-EN-01 で feedback drift。latency 平均 0.17s ≈ 3x)。
- 日本語差分 3/3 (例: distill は `請求書番号` を付加。sealed の FB-JA-02 には触れていない)。exact RM3 等価の主張なし (lint で強制)。
- 限界 (正直な記録): 実 LLM API は未使用 (鍵なし・v1 client 未実装) のため実 LLM 効果は未測定。distill の勝ちは source 語彙 echo の stub 人工物であり LLM の証拠ではない。naive の崩壊も stub marker の人工物を含む。dev Hit@100 は anchor 時点で飽和 (1.0) している。
- G4 判定: 未達のため DSPy/MIPRO は導入せず (`pyproject.toml` / `uv.lock` 不変)。理由・残課題は `results/optimization-2026-12-16/g4-decision.json` に記録。

### 3.5 T5-02 最終 sealed 評価 (sealed 全体 2 回目)

- 凍結対象の選定: T3 grid best の決定論戦略を 1 つ凍結した (`strategies/validated-fallback-2026-12-16.json`、hash `2c5a9f7b6b53f307`)。T4 stub `q2d-distill` (MRR 1.0) は stub 人工物であり実 LLM の証拠ではないため validated として採用しない。選定の全文は `documents/validated-strategy.md` および sidecar `.meta.json`。
- 実行: `benchmark run --split test` を新規 out-dir (`results/final-2026-12-16/`) で 1 回のみ。T2 の固定ベースライン記録 (sealed 1 回目) とは別の最終評価であり、全体で sealed 使用は 2 回 (各 dir の `sealed_runs.jsonl` に 1 件ずつ)。T3/T4 では sealed 未実行。sealed 結果を見て戦略を調整していない。
- 結果 (test 4 topics、snapshot 一致、coverage 1.0、engine `ir_measures` 0.4.3): validated Hit@100 1.0 / MRR@100 1.0 / Judged@100 1.0 / empty 0.0 / 除外 0.0 / latency mean 約 0.094s / cost 0.0。
- 対照 (T2 baseline-a sealed 値): Hit@100 0.5 / MRR@100 0.5 / Judged@100 0.375 / empty 0.5 / latency mean 約 0.049s。paired Hit@100 差 (validated−baseline): FB-EN-07 0、FB-EN-08 0、FB-EN-10 +1、FB-JA-02 +1、平均 +0.5。hard 2 件 (EN filename-mismatch・JA hard) が miss→hit に変わった。
- 不確かさ: Wilson 95% 区間は validated 4/4 → [0.51, 1.0]、baseline-a 2/4 → [0.15, 0.85] で重なる。n=4 のため、改善は「4 topics 上の観測された paired 差」として報告し、一般化の優越主張はしない。
- 付随観測: dev 再測定では Hit@100 1.0 (一致) / MRR@100 1.0 (T3 時 0.9 から変動。同一 hash・同一 snapshot のため、観測順序の変動と判断する)。latency は AND・2 fields のため baseline-a sealed の約 2x。
- 記録: `results/final-2026-12-16/` (`dev.json`・`test.json`・`coverage.json`・`meta.json`・`report.md`・`sealed_runs.jsonl`・`final-evaluation.json`)、record manifest `experiments/final-2026-12-16.json`。

### 3.6 Robust04-derived D2D campaign (2026-12-20、non-LLM)

- データ: owner が NIST agreement を取得済みの既存 host corpus を読み取り専用で使用。528,155 文書、authorized qrels は 249 labeled topics（公式 250 topics のうち 1 topic は qrels 不在で unscorable。非関連として補完しない）。qrels SHA-256 は期待値 `f8f2c972d3c710d85daa7ead02daf4ffe2bbe3647c9f3904500182f43ddbf4c3` と一致し、corpus snapshot は `b903a62612afaa46`。seed-42 D2D 100-input pilot（74 topics、9 multi-topic inputs）から、各 source の positive topics に対する全 nonzero qrels judgment の union で関連を再生成し、source 自身を除外した。保存済み `ground_truth_doc_ids` は 83 件でのみ完全一致、17 件は subset だったため正解には使っていない。topic-connected components を保持した seed 20261220 の split は 80 dev / 20 held-out（64 components、topic/input overlap なし）。文書 ID・本文・qrels 行は repo 外の private scratch で処理し、公開成果物には aggregate・hash・strategy・metrics のみを残した。manifest は `datasets/robust04_manifest.json`。
- coverage: 各 input の body token と exact filename を組にした scoped `mdfind -onlyin` positive control（20 件ずつ OR batch）で 100/100（dev 80/80、held-out 20/20）。共有 host Spotlight index を使用し、再索引・volume 作成・corpus 変更は行っていない。
- dev optimization: LLM を使わない 4 戦略空間（source `filename+body`、extractor `tokens`/`tfidf`、max_terms 3/5、fields `FSName+TextContent`、operator OR、max_queries 1）を、grid / seeded random / deterministic stub が同一预算（max_trials 4、wallclock 1800s soft limit、cost 0）で実行した。baseline strategy A（`filename/tokens/3/FSName/OR`、hash `1ac6283b1b5179b1`）は全 run で Hit@100 0.1 / MRR@100 0.003244。各 proposer は baseline+4 提案の 5 rows、crashed 0、metric engine は `ir_measures` 0.4.3、検索は 4 workers・観測順の最大 101 unique scoped paths（top-100 維持の cap）。
  - 網羅性の範囲: grid はこの4候補を全て評価したが、これは凍結した小さなsearch space内だけの全探索であり、Spotlight/compilerの全パラメータ空間の網羅ではない。sourceは`filename+body`のみ、fieldsは`FSName+TextContent`、operatorは`OR`、`max_queries=1`、`max_terms`は3/5のみ。`match=substring`、`modifiers=cd`、query timeout 30s、4 workers、101-path capも固定した。AND、別field組合せ、他のmatch/modifier、より多い/少ない語数、複数queryは今回比較していない。
  - 重み: TF-IDFは`ln(1+tf) × ln(1+N/df)`（`N=528,155`）で入力文書から抽出する語の順番を決め、上位語をクエリに入れるために使った。TF-IDF係数やfield weightをSpotlightへ渡したわけではない。Spotlight内部のranking weightは公開インターフェースから設定・観測できない。
  - **grid best** (trial 2): `filename+body/tfidf/3/FSName+TextContent/OR`（hash `c92eaa140905bc25`）、dev Hit@100 0.4125 / MRR@100 0.044234 / Judged@100 0.01803。accepted 2 / rejected 3、wallclock 1140.9s。
  - **random best** (trial 4): `filename+body/tfidf/5/FSName+TextContent/OR`（hash `cb086d79d2867073`）、dev Hit@100 0.35 / MRR@100 0.040181 / Judged@100 0.012125。accepted 2 / rejected 2 / discarded 1、wallclock 821.7s。
  - **stub best** (trial 2): tfidf/3（hash `c92eaa140905bc25`）、dev Hit@100 0.4125 / MRR@100 0.042545 / Judged@100 0.017906。accepted 3 / rejected 1 / discarded 1、wallclock 808.7s。
  - grid と stub は同じ best strategy hash を選択した。同一 hash でも MRR の小差があったため観測順序の変動として扱い、主指標 Hit@100 で grid の結果を代表に採用した。dev の Hit@100 差は +0.3125（baseline 8/80 → candidate 33/80、Wilson 95% 区間 baseline [0.052, 0.185] / candidate [0.311, 0.522]）。dev Hit@1 はbaseline 0/80、grid best 0/80。
- 分母をそろえた表示（Hit@100）:

  | split | 件数 | baseline | frozen candidate | candidate − baseline |
  |---|---:|---:|---:|---:|
  | dev | 80 | 8/80 = 10.00% | 33/80 = 41.25% | +31.25ポイント |
  | held-out | 20 | 4/20 = 20.00% | 5/20 = 25.00% | +5.00ポイント |

  Hit@100 は「hit件数 ÷ 評価件数」の割合であり、ここでは分母差を既に正規化している。1件の差はdevで1.25ポイント、held-outで5ポイントに相当する。Hitの二値結果に対するlog変換は行わない。率を並べて記述することはできるが、devとheld-outは異なるtopic集合なので、両split間の率の差を同一入力における低下とは解釈しない。
- held-out one-shot: dev 選択後に `robust04-heldout` で 1 回だけ評価した（20 topics、coverage 1.0、one-shot marker により再実行拒否、dev で作った IDF cache を共有）。baseline Hit@1 0/20、Hit@100 0.2（4/20）/ MRR@100 0.004762 / nDCG@100 0.002119 / Judged@100 0.0025。candidate Hit@1 0/20、Hit@100 0.25（5/20）/ MRR@100 0.036014 / nDCG@100 0.018874 / Judged@100 0.0155。held-out内のHit@100集計差は +0.05（1/20）だが、成果物はbaseline/candidate別のaggregateのみで、同じ入力ごとの勝ち・負け・引き分けを保存していない。Wilson区間 baseline [0.081, 0.416] / candidate [0.112, 0.469] は周辺率の記述統計であり、paired比較の検定ではない。
- 比較上の注意: baselineとcandidateは各split内では同じ入力に適用したが、保存された一回評価結果にper-input outcomeがないため、Held-outのpaired hit表・paired不確実性は事後再構成できない。Hit@100の+1 net差と20組すべてのscored件数から、通常のtwo-sided exact McNemar p値はdiscordant pair数によらず1となるが、勝ち/負け数やpaired差の区間は分からない。Wilson区間の重なりはpaired testではない。one-shot markerにより同じsplitを再実行して補うこともしない。Held-out scorerは今後の許可済みrun向けにHit@100・Hit@1のpaired cross-tabとexact McNemar p値、MRR@100のpaired差・勝敗数を集計出力する。既存one-shot成果物は変更していない。
- 結論: devの0.4125は4候補を比較・選択したdev上の最良値であり、選択に伴う楽観バイアスを含みうる。held-outの0.25は別のtopic-disjoint 20件上の観測値で、devとheld-outの差を同一入力上の性能低下としては解釈できない。READMEのKaseifu参照値（Hit@1 0.40 / 0.44）に対し、本campaignのHit@1はdev・held-outとも0/件数。指標は同じだが、別benchmark条件なので直接的な優劣とは解釈しない。Held-out内ではcandidateがbaselineをHit@100で1件上回ったという記述的結果までで、paired結果を保存していないため統計的な優越は判定できず、n=20・低Judged@100もあって一般化したとは主張しない。合成 fallback の結果がRobust04 D2Dへ一般化した証拠でもない。shared host index、100-input pilot、D2D relevance導出、1回のheld-outという条件付き観測として報告する。LLMは未使用。成果物: `results/robust04-d2d-dev-v1-{grid,random,stub}/`、`results/robust04-heldout/one-shot.json`。

### 3.7 99-row matrix — smoke fixture only

`robust04_matrix.py` retains the historical 99-candidate axial/pairwise
matrix for fast synthetic testing. It is not an exhaustive search, completion
target, or evidence that all compiler-supported parameters were evaluated.
The prior four-candidate campaign remains a historical result: its best was
33/80 Candidate Hit@100 and 0/80 Hit@1. Do not relabel its Hit@100 result as
Hit@1. Its held-out one-shot remains consumed and must not be opened, changed,
regenerated, or rerun.

### 3.8 Full compiler-supported dev search

- **Target:** 15 nonempty source subsets × 2 extractors × 32 `max_terms` values
  × 255 nonempty field subsets × 2 operators × 8 `max_queries` values × 5
  match modes × 4 modifiers × 81 valid local rewriter/parameter combinations.
  The pre-validation bound is 6,345,216,000.
- **Compiler/budget count:** direct domain validation with the real compiler
  checks all 404 declared axis values under `max_queries_per_topic=8` and
  accepts all 6,345,216,000 strategies with 0 rejected. No-op/alias values are
  enumerated and counted rather than dropped: `max_queries` 1–8 all compile to
  one query under `query_mode=single`, `match=raw` equals `match=exact` for
  generated token terms, metadata/dir source origins emit no terms on flat dev
  relpaths, and omitted/partial rewriter params normalize to one of the 81
  explicit combinations. Fixed/excluded dimensions are explicit:
  `query_mode=single` is fixed; `rewriter=thinkqe` is separate issue #9 scope
  outside the frozen 81-arm config; Spotlight internal ranking weights are not
  exposed (TF-IDF weights only select terms). The iterator streams stable
  ordinal IDs; shards are contiguous, resumable, and checked for a complete
  union. It does not construct billions of strategy objects in memory, refuses
  rejected or mismatched spaces, and uses no trial/time cutoff.
- **Execution:** uses the single `--workspace` interface, with the conventional
  local root as default. Dev-only members/qrels and a snapshot-compatible IDF
  cache are private under workspace `runs/`. Scoped Spotlight outputs are
  cached by corpus/index snapshot, input fingerprint, exact compiled query
  bytes, K, scope, path cap, execution settings, and rewriter round/phase/
  feedback state. Every strategy is still scored on a cache hit. Timeout or
  adapter failure is surfaced as an explicit per-input error; errored inputs
  are excluded from metric denominators and counted under errors/timeouts/
  exclusions instead of being scored as misses, and verified campaign coverage
  is attached to every scored outcome. Persistent output contains aggregate
  metrics, progress/checkpoint counts, storage counters, and cache hit/miss
  totals only (plus the selected best strategy definition). A stale checkpoint
  file after a durable log append is repaired from the log on resume; a
  checkpoint ahead of its log or a mismatched shard range is rejected.
- **Controls/selection:** dev only; K=100, four workers, 101 unique scoped
  paths, 30-second query timeout; Hit@1 primary, Candidate Hit@K and Hit@100
  secondary, then MRR@100, fewer errors/timeouts, and lower successful-input
  latency. Report exact denominators, coverage,
  zero candidates, errors/timeouts, and paired baseline aggregates. The shared
  host index caveat remains. Kaseifu condition-A references (BM25 .44,
  TF-IDF .40, Spotlight .16, Kaseifu Discovery .14, random .00) are context,
  not same-condition pass/fail thresholds.
- **Run status (stopped before the first durable strategy checkpoint):** the
  workspace inventory, exact source/qrels hashes, frozen dev-input hashes, and
  scoped 80/80 coverage gates passed. The compatible read-only-corpus IDF cache
  was built, and the private exact-query cache holds 4,080 result rows. The
  process was stopped safely after an observed 31-second interval where cache
  rows grew from 1,764 to 2,889 (~36 exact-query results/s). The
  compiler-validated target is 6,345,216,000 strategies × 80 dev inputs; an
  all-miss query pass at that rate is a multi-century job, and even a
  cache-dominated pass still requires billions of strategy scorings. Because no
  trial/time cap exists, leaving it running would be an opaque multi-year job.
  Durable strategy completion is 0 of 6,345,216,000 (all 6,345,216,000 remain;
  first checkpoint interval is 100,000), no durable best candidate exists, and
  no full-search hit/miss totals have been recorded. The query cache passed
  `quick_check`; 19.4 GiB workspace space remained against the 2-GiB reserve.
  This is not an exhaustive result. A post-stop precondition audit of the #8
  code added synthetic-only fixes and tests for error/timeout exclusion,
  verified-coverage attachment, stale-checkpoint repair, cache/storage
  accounting, and no-op/fixed-dimension reporting; no live scoring was rerun
  and the durable completion count remains 0 of 6,345,216,000.

### 3.9 Scalability and exact equivalence analysis (no new scoring)

- **Retained run measurement:** there is no durable strategy checkpoint or
  aggregate log from the stopped run, so per-strategy throughput cannot be
  recovered. The private query cache finished at 4,080 rows; during the
  retained 31-second interval it grew from 1,764 to 2,889 rows (36.3 cache
  entries/s). This is not a pure `mdfind` rate: it combines query execution,
  result handling, and SQLite writes, and the cache key can create multiple
  entries for the same raw query.
- **Exact compiler-level equivalences:** `compiler.compile_strategy` returns
  `[query][:max_queries]`, so `max_queries` 1–8 compile to the same single-query
  bundle (8× exact multiplicity). Generated terms contain only alphanumeric/CJK
  token characters, so `match=raw` and `match=exact` emit identical predicate
  bytes (5 match values become 4 classes). Dev members use flat relpaths and
  `metadata` contributes no terms, so the 15 source subsets collapse to four
  behavior classes: empty (3 subsets), filename, body, and filename+body (4
  subsets each). Empty-source `none`/`prf` strategies compile-fail identically
  across every shape/parameter value; empty-source `q2d` collapses only
  extractor and `max_terms`. Single-term `AND`/`OR` is also identical.
- **Structural bound:** after only those compiler-proven rules, the strategy
  product collapses to an upper bound of 127,034,882 classes (≥49.95× fewer):
  none 1,566,721 classes / 78,336,000 members; q2d 25,198,080 / 1,253,376,000;
  PRF 100,270,081 / 5,013,504,000. Class counts, not raw strategy counts,
  govern the remaining work.
- **Dev term-vector measurement (read-only, no Spotlight):** feature extraction
  over the frozen dev inputs and existing IDF cache yielded 97 distinct term
  vectors across 256 source-class × extractor × `max_terms` combinations (96
  non-empty, 1 empty). Grouping the exact final term vectors of `none` plus all
  16 q2d arms produced 1,477 unique vectors and 12,031,920 exact static
  query-bundle classes (plus one none empty-source compile-failure class). A
  conservative PRF upper bound (64 parameter arms × 96 non-empty term vectors ×
  8,160 shapes, plus the one empty failure class) is 50,135,041 classes. Total
  exact-static plus PRF bound: 62,166,962 classes (~102× fewer than 6.345B).
- **Raw-query cache bottleneck:** the current cache key includes input identity,
  input hash, phase, and PRF feedback state in addition to exact query bytes,
  even though `_search_once` calls the adapter with only the corpus root and
  query. These context fields do not affect raw Spotlight paths when the query
  bytes, corpus/index snapshot, scope, path cap, and execution settings are
  identical. Self-exclusion happens after the raw result is returned. They
  therefore prevent safe cross-input/phase reuse of identical raw results.
- **Read-only duplicate count:** over the frozen dev input term vectors and
  query shapes, the static `none` + `q2d` set has 1,050,861,120 current cache
  contexts but 709,401,840 unique raw query byte strings (341,459,280 duplicate
  contexts). The current cache key creates 1.48 contexts per raw query on this
  set. PRF initial queries add 61,689,600 contexts under the current key but
  zero new raw query strings because they equal the corresponding base
  queries. PRF final queries depend on feedback retrieval and were not measured.
  These counts were derived from dev data and the IDF cache only; no Spotlight
  query or scoring was run.
- **Runtime estimate correction:** the previous ~4.4-year estimate multiplied
  the 62.17M query-bundle class upper bound by 80 inputs and divided by the
  short-sample cache-entry rate. It is not a strict lower or upper bound and
  overstates the static raw-query count: that estimate implies ~963M
  class-input queries, versus 709.4M unique static query byte strings (~1.36×
  fewer raw queries, or ~0.62 years at the same sampled rate). PRF final query
  count, per-topic scoring overhead, index latency variation, and the cache
  entry rate for truly unique queries remain unmeasured. The evidence identifies
  query/result volume and repeated per-topic work as the bottlenecks, but does
  not support one exact total runtime or isolate `mdfind` from SQLite overhead.
- **Execution implication:** query-level result reuse can reduce repeated
  `mdfind` calls without merging different query strings or changing strategy
  outcomes. However, the default loop still enumerates strategies and scores
  their topic outcomes separately; the equivalence helpers below are not wired
  into it. The current evidence therefore does not establish that full coverage
  is feasible on one host.
- **Implemented grouping helpers:** `src/spotlight_lab/robust04_equivalence.py`
  now provides `structural_equivalence_plan()` (and
  `python -m spotlight_lab.robust04_exhaustive --equivalence-summary`),
  one-way exact bundle digests, a private SQLite `BundleOutcomeIndex`, and
  `group_equivalent_strategies()` which streams every strategy in order, scores
  each exact bundle class once, and yields the same aggregate outcome for all
  members. Tests cover no-op axes, source aliases, raw/exact equality, digest
  dimensions, class reuse, privacy, and reopen/rejection. No new scoring or
  full-run restart was performed; the default scoring loop was not wired to
  this helper because full coverage remains infeasible.
- **Concrete full-coverage execution design (not executed):** (1) generate
  symbolic class descriptors from the factored axes and dev term vectors,
  using external-memory bucket/partition files or SQLite keyed by plan-bound
  bundle digest, never materializing 6.345B strategy objects; (2) key raw
  Spotlight results by query semantics so identical query bytes share one
  result across inputs and phases; (3) for none/q2d precompute exact class keys
  and evaluate one representative per class; (4) for PRF run a two-phase
  group: evaluate each base query bundle once, derive feedback expansion per
  (feedback_docs, expansion_terms), then dynamically group final query bundles
  by digest; (5) fold each class outcome into shard aggregates using symbolic
  member multiplicities and retain class/ordinal lookup for best selection;
  (6) keep raw queries/results private and publish aggregate counts only.
  Even with this design, providing all 6.345B individual strategy outcomes
  requires streaming/symbolic member expansion and external storage; no domain
  reduction or sampling is proposed.
- **Scoring-budget correction:** the audit found that strategy validation used
  `max_queries_per_topic=8` while `run_exhaustive()` passed the base
  `datasets/robust04_manifest.json` budget of 1 to the evaluator. Since PRF uses
  two searches per topic, that mismatch would have disqualified PRF outcomes.
  The runner now loads the frozen exhaustive campaign config and applies its
  budget of 8 to baseline and candidate scoring without modifying the base
  manifest. Synthetic regression tests exercise a two-search scored outcome
  under the campaign budget of 8 and confirm the source manifest remains at 1.
  This code correction has not been exercised on Robust04 data; no scoring was
  run.

### 3.10 ThinkQE-inspired iterative expansion + reasoning layer (synthetic, offline, 2026-12-21)

- **スコープ**: GitHub issue #9。ThinkQE (EMNLP 2025 Findings, DOI 10.18653/v1/2025.findings-emnlp.965) に着想を得た反復クエリ拡張を、新 rewriter `thinkqe`（schema v1 加法的拡張、`configs/strategy-schema-v1-t5-addendum.json`）として追加した。実装は stdlib のみ、依存追加・`pyproject.toml` 変更なし。既存 rewriter (`none`/`prf`/`q2d-*`) の既定挙動・hash・golden 出力は byte-identical、既存 campaign/evaluator/corpus/split/budget/結果は不変。
- **実装内容**: (a) `rounds` 1..4 の反復フィードバック、(b) 前ラウンド使用文書を除外する `redundancy_filter`、(c) `accumulate` によるラウンド間累積 (上限 compiler 32 語)、(d) `keep_base` と base branch/expanded branch の `branch_order` 付き fusion（Spotlight に term weight がないための代替）、(e) `expansion_count` 個の決定的拡張と `concat-dedup-first` fusion、(f) **必須の二相 reasoning/thinking layer**（thinking provider が bounded structured analysis を返し、expansion phase が analysis + feedback evidence から grounded な novel term を生成）、および `query_mode` (`term-chunks` / `rewriter-branches`) による複数クエリの実動作化。全実行検索を `num_queries` に数え、evaluator の `max_queries_per_topic` で gate、cache key に round/feedback state を含める。
- **reasoning provider**: 既定 `stub`（決定論・無課金・無送信、`model=stub-reasoning`、`real_reasoning=false`）はオフライン検証・deterministic ablation 専用であり、実 reasoning の証拠ではない。`local`（owner 承認済み privacy-safe transport）は loopback (`127.0.0.1`/`localhost`/`::1`) の OpenAI-compatible `/chat/completions` に stdlib `urllib` で接続し、非 loopback/credentials 付き/API base path なし URL をリクエスト前に拒否する。送信は ID-free bounded thinking request のみで、`json_schema` 制約（5 フィールド必須・各配列 maxItems 4・additionalProperties false）と `max_tokens=512` で小型 model の truncation を防ぎ、bare term array も `proposed_terms` として受理する。`prompt_hash` は system prompt + response schema を含み、provider/model/version/tokens/cost=0/`real_reasoning=true` を記録する。`remote` は明示 opt-in なし/鍵なし/transport 未実装で `LLMUnavailableError` を送出し、optimizer は `discarded` / `llm-unavailable-skip` + `reasoning_provenance.measured=false` を記録して arm を未測定として報告する（private 内容・ID・path・raw 結果は送らない）。実 model は `reasoning_provider` 注入で thinking phase を駆動可能（テストで fake provider の契約を検証、§3.11 で local real model を実測）。
- **評価プロトコル（独自）**: `configs/thinkqe-synthetic-eval-v1.json` + `src/spotlight_lab/thinkqe_eval.py`。完全 synthetic な 6 topics/32 docs (`thinkqe-synthetic-v1`, seed 20261221) と in-process 決定的 matcher（filename/body substring、matched-term 数降順→relpath 昇順）を使用。host corpus・`mdfind`・Spotlight・network・held-out は不使用。K=10、hit cutoffs Hit@2/Hit@10、主指標 Hit@10、副次 Hit@2/MRR@10、分母は全 6 synthetic topics（excluded/unscored は除外として数える）。max_queries_per_topic=8。全 arm budget 内・除外 0・error 0。
- **結果（aggregate-only, n=6）**:

  | arm | Hit@10 | Hit@2 | MRR@10 | queries mean/max |
  |---|---:|---:|---:|---:|
  | baseline-none | 2/6 = 33.3% | 2/6 = 33.3% | 0.3333 | 1.00/1 |
  | prf-single-round | 4/6 = 66.7% | 2/6 = 33.3% | 0.4444 | 2.00/2 |
  | thinkqe-r3-reasoning-on | 6/6 = 100.0% | 2/6 = 33.3% | 0.5556 | 3.67/4 |
  | thinkqe-r3-reasoning-off | 4/6 = 66.7% | 2/6 = 33.3% | 0.4444 | 3.00/4 |
  | thinkqe-r3-no-redundancy-filter | 4/6 = 66.7% | 2/6 = 33.3% | 0.4444 | 3.00/4 |
  | thinkqe-r3-no-accumulate | 4/6 = 66.7% | 2/6 = 33.3% | 0.4444 | 3.67/4 |
  | thinkqe-r1 | 4/6 = 66.7% | 2/6 = 33.3% | 0.4444 | 2.00/2 |
  | thinkqe-r3-expansions-2 | 6/6 = 100.0% | 2/6 = 33.3% | 0.5556 | 5.00/5 |
  | thinkqe-r3-no-base-branch | 6/6 = 100.0% | 6/6 = 100.0% | 1.0000 | 3.67/4 |
  | thinkqe-r3-expanded-first | 6/6 = 100.0% | 6/6 = 100.0% | 1.0000 | 3.67/4 |
  | thinkqe-r3-no-keep-base | 6/6 = 100.0% | 2/6 = 33.3% | 0.5556 | 3.67/4 |

- **ablation（主指標 Hit@10, paired aggregate）**: reasoning on/off・redundancy filter・accumulate・rounds 3 vs 1 の各比較で on 6/6 vs off 4/6（Δ +2/6 = +33.33pp, candidate-only 2 / baseline-only 0 / both 4 / neither 0）。expansion_count 1 vs 2、base_branch on/off、branch_order、keep_base は Hit@10 差なし。ただし base-first は Hit@2/MRR@10 で expanded-first / no-base-branch より低い（2/6・0.5556 vs 6/6・1.0000）— fusion 順序の記述的観察であり、一般化の主張ではない。
- **成果物**: `configs/strategy-schema-v1-t5-addendum.json`、`configs/thinkqe-synthetic-eval-v1.json`、`results/thinkqe-synthetic-eval-v1/{report.json,report.md}`、`documents/plans/thinkqe-iterative-expansion.md`、tests (`test_thinkqe.py` 22 件、`test_thinkqe_eval.py` 6 件)。
- **制限**: synthetic toy fixture (n=6) のため統計的推論はしない。fake adapter は Spotlight 内部 ranking を模擬せず latency 未測定。reasoning は stub (`real_reasoning=false`, tokens/cost 0) のみで実 LLM/reasoning 効果は未測定。実 host corpus 実行・held-out アクセスは行わず、#7/#8 の代替・完了扱いではない。

### 3.11 ThinkQE local reasoning provider + focused Robust04 dev evaluation (2026-12-21, owner-authorized)

- **スコープ**: issue #9 の残課題だった実 reasoning model の local provider 実装と privacy-safe transport、および実 host corpus / Robust04 dev での `thinkqe` 実行。owner コメント「go」「すべての権限をあたえる」に基づく追加作業。既存 evaluator・corpus・qrels・split・凍結 budget・既存 campaign/config/結果は不変。consumed held-out split と one-shot artifact は開いていない。
- **local provider**: `LocalReasoningProvider` は loopback のみ許可、ID-free bounded request のみ送信、raw output 不保存。`json_schema` 応答制約・prompt 上限・bare term array fallback を実装。実 model は `qwen2.5-1.5b-instruct-q4_k_m`（llama.cpp server, loopback 127.0.0.1:8080）。外部 model file は `~/.cache/spotlight-lab-models/` に置き、repository/workspace には置かない。`pyproject.toml`/`uv.lock`/既存依存は不変。
- **評価プロトコル（独自、dev-only、aggregate-only）**: `configs/thinkqe-robust04-dev-v1.json` + `src/spotlight_lab/thinkqe_robust04.py`。live inventory 検証（528,155 documents, 249 topics, 311,410 qrels rows, 17,412 positive judgments, malformed 0, qrels SHA-256 一致）、dev input hash、80/80 scoped coverage を確認。corpus snapshot は frozen manifest の `b903a62612afaa46` を使用（528k files の byte-level 再ハッシュは focused run では繰り返さず、その旨を report に明記）。評価対象は frozen 80-input dev からの score-free deterministic 10-input subset（seed 20261221、hash 順）。K=100、max_queries_per_topic=8、4 workers、101 scoped paths、per-query timeout 60s、per-topic latency gate 300s（5 allowed searches × 60s; 既存 exhaustive campaign の 30s 値は不変）。主指標 Hit@1、副次 Candidate Hit@100 / MRR@100 / nDCG@100 / Judged@100 / latency / queries。paired は同一 subset の baseline-none と比較。全 arm errors/timeouts 0。
- **結果（aggregate-only, n=10）**:

  | arm | Hit@1 | Candidate Hit@100 | MRR@100 | nDCG@100 | Judged@100 | queries mean/max | latency mean s |
  |---|---:|---:|---:|---:|---:|---:|---:|
  | baseline-none | 0/10 = 0.0% | 2/10 = 20.0% | 0.0058 | 0.0050 | 0.0050 | 1.00/1 | 12.11 |
  | prf-single-round | 0/10 = 0.0% | 1/10 = 10.0% | 0.0042 | 0.0034 | 0.0030 | 2.00/2 | 30.84 |
  | thinkqe-local | 0/10 = 0.0% | 2/10 = 20.0% | 0.0058 | 0.0050 | 0.0050 | 5.00/5 | 97.82 |
  | thinkqe-local-reasoning-off | 0/10 = 0.0% | 2/10 = 20.0% | 0.0058 | 0.0050 | 0.0050 | 5.00/5 | 41.24 |

- **paired vs baseline-none (aggregate)**: thinkqe-local / reasoning-off は Hit@1 0/0/0/10（candidate-only/baseline-only/both/neither）、Hit@100 0/0/2/8（Δ 0pp, exact McNemar p=1.0）、MRR@100 mean delta 0.0。prf-single-round は Hit@100 0/1/1/8（Δ -10pp, p=1.0）、MRR delta -0.0017。
- **reasoning provenance**: thinkqe-local は `provider=local`, `model=qwen2.5-1.5b-instruct`, `model_version=qwen2.5-1.5b-instruct-q4_k_m`, `real_reasoning=true`, `prompt_hash=6c6b028a2435fe8c`, `analysis_rounds=30`, `malformed_rounds=0`, `tokens=38331`, `cost=0.0`, `n_topics=10`, `measured=true`。reasoning-off ablation は `provider=ablation`, `real_reasoning=false`, `tokens=0`。warmup も malformed false。
- **解釈と制限**: n=10 の focused subset では、thinkqe-local は baseline と全指標で同値、reasoning-off とも同値、PRF は Candidate Hit@100 が 1/10 とわずかに低かった。実 local model は 30/30 rounds で有効な structured analysis を返したが、この subset では Hit@1/Hit@100/MRR の改善は観測されなかった。n=10（1 hit = 10pp）、Judged@100 0.5%、score-free subset、単一の小型量子化 model、単一 run、共有 host index（実行中 `mds_stores` 高負荷）ため統計的推論・一般化はできない。latency は model 生成と Spotlight 検索を含み、thinkqe-local は baseline の約8倍（reasoning-off の約2.4倍）。ThinkQE 論文の結果や実 LLM 一般の効果の再現とは主張しない。
- **成果物**: `src/spotlight_lab/thinkqe_robust04.py`, `src/spotlight_lab/reasoning.py` (local provider), `configs/thinkqe-robust04-dev-v1.json`, `results/thinkqe-robust04-dev-v1/{report.json,report.md}`, `tests/test_thinkqe_local.py`, `tests/test_thinkqe_robust04.py`, `documents/setup.md` §12。private query cache/入力は authorized workspace の `runs/thinkqe-robust04-dev-v1-run2/` に留め、repository には集約結果のみ。

## 4. ベースライン対照表

| 対照 | dev Hit@100 | sealed Hit@100 | 条件差の注意 |
|---|---|---|---|
| Spotlight baseline (strategy A) | 0.875 | 0.500 | 固定値として常時残す。素朴戦略 (filename tokens / FSName / OR) |
| Validated (T3 grid best 凍結) | 1.0 | 1.0 | 決定論・実 adapter 測定。sealed は T5-02 の 1 回のみ |
| BM25 (stdlib 参照系) | 1.0 | 1.0 | 全文テキスト上の外部参照。Judged@100 ≈ 0.05 のため結論割引。一致前提なし |
| TF-IDF (stdlib 参照系) | 1.0 | 1.0 | 同上 |
| random best (T3) | 1.0 | — (未実行) | 同一空間・同一予算。grid と等価形 |
| grid best (T3) | 1.0 | — (validated として §3.5 で実行) | 同一空間・同一予算 |
| stub best (T3) | 1.0 (MRR 0.642) | — | OR 経路に残留。operator 変異なし弱点 |
| PRF-inspired (T4) | 0.875 | — | feedback drift 1 件。latency 約 3x |
| query2doc-inspired distill (T4 stub) | 1.0 (MRR 1.0) | — | stub 人工物。実 LLM の証拠ではない |
| query2doc-inspired naive (T4 stub) | 0.0 | — | AND 過剰限定。崩壊の一因は stub marker の人工物 |

— は sealed 未実行 (dev-only)。sealed 実行は T2 baseline 記録と T5-02 最終評価の計 2 回のみ。

### Robust04 D2D campaign (separate campaign, 2026-12-20)

| 条件 | dev Hit@100 | held-out Hit@100 | 条件差の注意 |
|---|---|---|---|
| baseline strategy A (`1ac6283b1b5179b1`) | 0.1 | 0.2 | 80 dev / 20 held-out inputs。共有 host index |
| grid/stub best tfidf/3 (`c92eaa140905bc25`) | 0.4125 | 0.25 | held-out は 1 回のみ。n=20、Wilson 区間は重なる |
| random best tfidf/5 (`cb086d79d2867073`) | 0.35 | — (held-out 未実行) | 同一 space・同一 budget |

## 5. 失敗事例・限界 (必須記載)

1. フォールバック合成 corpus の識別力不足と Hit@100 飽和: 56 文書・12 topics の小規模合成のため dev Hit@100 が T3 時点で 1.0 に飽和し、LLM 拡張の Hit 超過の見込みを立てられない。識別力は Robust 実体 (別 campaign) に譲る。
2. Robust04 評価の範囲: NIST agreement は取得済みで、既存 host corpus を使う D2D 100-input pilot の歴史的 dev/held-out は実施済み（§3.6）。held-out one-shot は消費済みで再実行禁止。新しい探索はdevのみで行い、全249 topics・全 eligible 15,940文書の評価とは主張しない。共有host indexの制約も残る。
3. Kaseifu D2D の適用範囲: 2026-12-20 の Robust04 campaign では既存の Kaseifu D2D 100-input pilot を利用した。全 249 topics・全 eligible 15,940 文書ではなく、別 campaign での拡張・検証が残る。README §1 の歴史値は統制比較ではないため転用していない。
4. 実 LLM 効果未測定 (stub のみ・API キーなし・remote client 未実装): q2d 系の結果は stub 経路の検証であり、実 LLM 擬似文書が助けになるか・無効か・hallucinate するかは未測定。
5. G4 未達で DSPy/MIPRO 見送り: 主指標飽和・stub 勝ちの人工物・費用対効果が立たないため導入せず。重い依存も追加しない。
6. stub の operator 変異なし弱点: principled 順が operator を変えないため AND 系に届かない。
7. PRF の feedback drift: 初回上位が非適合の場合に拡張語で適合を除外する事例 (FB-EN-01) を観測した。
8. naive 連結の崩壊 (stub 人工物を含む): index にない marker 語の AND 付加で全空。蒸留の価値の対照にはなるが、実 LLM 素朴連結の定量化ではない。
9. MRR の観測順序不安定: 同一 hash・同一 snapshot の再測定で dev MRR が 0.875→0.575 (T3 時)、0.9→1.0 (T5 時) と変動した (Hit@100 は安定)。MRR tie-break は順序ノイズを含む。
10. Java/PyTerrier 不可: doctor は `java.status: "unavailable"` (stub runtime)・PyTerrier 未検出と報告した。Terrier 経路は不可のため stdlib 参照系で代替し、scikit-learn 追加を見送った。
11. 参照系の Judged@100 の低さ: BM25/TF-IDF の Judged@100 ≈ 0.05 のため、その Hit@100 1.0 には結論割引の警告が付く。
12. ThinkQE-inspired 反復拡張 (§3.10–§3.11): synthetic (n=6) の offline 評価に加え、owner 承認下で local real model (`qwen2.5-1.5b-instruct-q4_k_m`) による focused Robust04 dev subset (n=10) を実行した。但し n=10・単一小型量子化 model・score-free subset・共有 host index・高負荷下の単一 run であり、Hit@1/Hit@100/MRR は baseline と同値（改善なし）、PRF は Candidate Hit@100 がわずかに低下。latency は thinkqe-local が baseline の約8倍。full 80 dev / held-out / 他 model / 本番の効果は未測定であり、ThinkQE 論文や実 LLM 一般の再現とは主張しない。synthetic の stub 結果も実 reasoning の証拠ではない (remote は clean skip で未測定)。

## 6. 再現手順 (第三者が追試できる粒度)

```bash
# 0. 前提: macOS + uv。Python は uv 管理の 3.12 を使う
uv sync --frozen
uv run spotlight-lab doctor   # "ok": true を確認

# 1. research volume の mount (未 mount の場合。承認済み sparseimage のみ)
hdiutil attach ~/.local/share/spotlight-lab/SpotlightLab.sparseimage

# 2. T1 probe (fixture 生成→coverage→実行)
uv run spotlight-lab probe make-fixtures
uv run spotlight-lab probe coverage
uv run spotlight-lab probe run --out-dir results/probe-YYYY-MM-DD --repeats 10

# 3. Robust04 full Cartesian dev search (single workspace-root option;
#    never run against held-out data)
uv run python datasets/prepare_robust04.py \
  --workspace "$HOME/Documents/kaseifu-benchmark"
uv run python -m spotlight_lab.robust04_exhaustive \
  --workspace "$HOME/Documents/kaseifu-benchmark"

# 3b. ThinkQE local-reasoning focused Robust04 dev evaluation
#     (loopback llama.cpp server + env vars; see documents/setup.md §12)
uv run python -m spotlight_lab.thinkqe_robust04 \
  --workspace "$HOME/Documents/kaseifu-benchmark"

# 4. T3 optimize (dev のみ。sealed を実行しない)
uv run spotlight-lab optimize --proposer grid --out-dir results/optimize-YYYY-MM-DD-grid
uv run spotlight-lab optimize --proposer random --out-dir results/optimize-YYYY-MM-DD-random
uv run spotlight-lab optimize --proposer stub --out-dir results/optimize-YYYY-MM-DD-stub

# 5. T4 対照 (dev のみ。sealed を実行しない)
uv run spotlight-lab optimize \
  --config configs/optimize-t4-dev-2026-12-16.json \
  --strategy strategies/optimize-fallback-dev-2026-12-16-grid-best.json \
  --proposer grid --out-dir results/optimization-YYYY-MM-DD

# 6. T5-02 最終評価 (sealed 1 回のみ。新規 out-dir。戦略調整なし)
uv run spotlight-lab benchmark run --split dev --strategy strategies/validated-fallback-2026-12-16.json --out-dir results/final-YYYY-MM-DD
uv run spotlight-lab benchmark run --split test --strategy strategies/validated-fallback-2026-12-16.json --out-dir results/final-YYYY-MM-DD \
  --repeat-reason "T5-02 validated final evaluation (overall sealed 2nd use)"

# 7. テスト (core は標準ライブラリのみ。eval extra で指標委譲の差分も実行)
uv run pytest
uv sync --extra eval --frozen && uv run pytest
```

- 凍結 manifest: `experiments/benchmark-fallback-2026-12-16.json` (T2)、`experiments/optimization-t4-2026-12-16.json` (T4)、`experiments/final-2026-12-16.json` (T5-02 record)、`configs/optimize-fallback-dev-2026-12-16.json` / `configs/optimize-t4-dev-2026-12-16.json`。
- 再現メタ: OS build `25E253`、snapshot `cf39e80d5a306fee`、seed (probe 20261216 / benchmark 20261217 / optimize 20261216)、metric engine `ir_measures` 0.4.3 (stdlib fallback と parity 検証済み)、schema 版 1 (+T4 addendum)。
- 禁止: `mdutil -E` 等の reindex、volume 外への書込み・探索、probe/benchmark corpus の変更、T2 manifest・evaluator・qrels の変更、制限データ本体の repo 配置。
- Robust04 D2D campaign の再現手順は `documents/setup.md` §10 に記載（private input は repo 外で生成し、`optimize` 3 proposer → `robust04-heldout` 1回）。

## 7. ゲート状態と完了の定義 (§11) との対応

| ゲート/定義 | 状態 |
|---|---|
| G1 (T1 probe) | 実施記録上完了。T1 の調査・結果・条件を記録済み。オーナー承認は実行条件ではなく、allow-list の再選択・再凍結や追加調査も不要 |
| G2 (T2 benchmark) | 実施記録上完了。主指標・tie-break・制約・dev/test は凍結 manifest にあり、追加のオーナー承認は実行条件でない。Robust04 は別計画の G0–G3 を完了 |
| G3 (T3 loop) | 実施記録上完了。stub/random/grid が dev で完走し best・ledger・report が再現した。追加レビュー待ちではない。LLM 有効化は G3 後の opt-in のまま |
| G4 (T4b MIPRO・人間) | 未達。DSPy/MIPRO 見送り (理由は §3.4 および `g4-decision.json`) |
| 全 campaign の ledger・manifest・report が `experiments/`・`results/` に揃い再現手順を辿れる | [x] (T1/T2/T3×3/T4/最終評価。各 `report.md`・`manifest.json`・`ledger.jsonl` あり) |
| ソースコードがタスク ID と対応づけられ、未実施・スキップ理由 (特に T4b) が記録されている | [x] (T4-02 未実施=G4 未達として記録。本報告 §3.4・§5) |
| 公開報告に失敗事例・限界・ライセンスが明記されている | [x] (失敗・限界は §5。ライセンス: プロジェクト code は MIT 予定、第三者 data/model は各条件に従う。README §License 参照。制限データ本体は repo に置かない) |

## 8. 横断チェック (X-01–X-03 相当) の結果

- X-01 テスト: 2026-12-16 時点 core `uv run pytest` → 142 passed + 3 skipped、eval extra → 145 passed。2026-12-20 の Robust04 追加後は core → 194 passed（`tests/test_robust04_heldout.py`・`tests/test_d2d_pilot.py`・`tests/test_optimize_cli.py` 等を含む）。2026-12-21 の ThinkQE-inspired 追加後は core → 239 passed + 3 skipped（既存 211 + `test_thinkqe.py` 22 + `test_thinkqe_eval.py` 6）。同日の local provider + focused Robust04 dev 追加後は core → 246 passed + 3 skipped（`test_thinkqe_local.py` 5 + `test_thinkqe_robust04.py` 2 を追加）。その後の #3 不足テスト・#9 coverage 修正・#8 前提実装テスト・#7 covering design テスト追加後は core → 280 passed + 3 skipped。既存 T0–T4 テストは全て通過 (破壊なし)。`git diff --check` クリーン。
- X-02 再現性 lint: optimizer ledger 43 行 (T3 39 + T4 4) の必須列・hash・判定を検証通過。probe ledger 87 行は privacy 検査通過 (行 shape は probe 固有)。sealed 実行回数は benchmark dir 1 + final dir 1 = 全体 2 (T3/T4 で新規なし)。主指標は凍結 manifest に固定。内部断定文 lint は全 `report.md`・本報告で検出なし。unjudged は `report-only` 運用であり、一律不適合扱いの混入なし (Judged@K 併記・0.5 未満警告)。Robust04 の 3 proposer ledger は各 5 行で privacy 検査通過。
- X-03 privacy lint: 全 ledger 行の privacy 検査通過 (相対 relpath のみ)。新規 T5 ファイル (`results/final-2026-12-16/*`、export JSON/meta、record manifest) に private 内容・フルパス (home 等)・認証情報の混入なし。Robust04 成果物 (`results/robust04-d2d-dev-v1-*`、`results/robust04-heldout/one-shot.json`、manifest/config) に private document ID・coverage token・private path の混入なし。manifest 内の `/Volumes/SpotlightLab/benchmark` は T2 manifest と同じ指定 research-volume 根であり private ではない。
- `uv run spotlight-lab doctor` → `ok: true`。`uv.lock` 不変 (`uv sync --frozen` 整合あり、依存追加なし)。

## 9. 残課題

1. 計画上の追加オーナー承認は不要。任意の運用レビューは残るが、実装・計測・報告は完了している。
2. Robust04 D2D campaign は 100-input pilot の範囲で実施済み。全 eligible 15,940 文書・全 249 topics への拡張、Kaseifu 導出範囲の確認は別 campaign の課題として残る。
3. 実 LLM q2d の測定 (API キー・no-body prompt 設計・provider client・cost-bearing campaign)。非飽和 split/corpus での G4 再訪 (auto=light から、dev/test 分離を維持)。
4. MRR tie-break の順序ノイズに対する反復測定・分散記録の運用化。
5. ThinkQE-inspired 反復拡張の実 reasoning model 測定: owner 承認下で local loopback provider と privacy-safe transport を実装し、focused Robust04 dev subset (n=10) を実測した (§3.11)。ただし full 80 dev / 他 model・より大型 model / 日本語 / 本番一般化は未測定。`remote` provider は引き続き未承認 transport のため clean skip のみ。`search_space.rewriter` は params を表現できないため、必要なら `rewriter_arms` 拡張を別 issue で検討する。
6. destination recommendation・cognitive load の評価は本研究の範囲外であり、別途設計が必要 (Kaseifu 側の利用条件は `documents/validated-strategy.md` §2–§3)。

## 10. Issue #7 systematic covering design (implemented; unscored)

- **Status and honest scope:** this adds a deterministic, dev-only,
frozen-config systematic expanded search for issue #7. It is a **declared
covering subset**, not the full Cartesian product: the compiler-supported
non-LLM product remains 6,345,216,000 strategies (0 invalid under the campaign
`max_queries_per_topic=8` budget). No live Spotlight scoring was run from this
worktree; the only dev results remain the historical four-candidate result
(best Candidate Hit@100 33/80 = 41.25%, Hit@1 0/80, baseline Hit@100 8/80 =
10.00%) and the consumed one-shot held-out artifact was not opened, changed,
or rerun.
- **Design (`robust04-covering-dev-v1`):** 3,531 canonical strategies in stable
ordinal order (`s0000000000`...), built from:
  1. anchors: predeclared baseline A (`1ac6283b1b5179b1`) and historical dev
     best (`c92eaa140905bc25`);
  2. full-domain single-factor (OAT) sweeps around both anchors covering every
     compiler-supported non-LLM value: all 15 source subsets, both extractors,
     `max_terms` 1–32, all 255 nonempty field subsets, both operators,
     `max_queries` 1–8, all five match modes, all four modifiers, and all 81
     local non-LLM rewriter arms/parameter combinations;
  3. complete pairwise coverage over all 36 dimension pairs (2,592
     `max_terms x rewriter` grid rows + 147 deterministic greedy repair rows =
     2,739 pairwise strategies; 8,480/8,480 required level pairs covered).
     Pairwise domains are full schema domains except `fields`, which uses nine
     declared meaningful choices: eight attribute singletons plus
     `[kMDItemFSName, kMDItemTextContent]`.
- **Exact stage counts:** anchors 2; OAT baseline 395 new + anchor; OAT prior
  best 395 new + anchor; pairwise 2,739; total 3,531. Every compiler-supported
  non-LLM value appears at least once through OAT; this does not make the
  design exhaustive over combinations.
- **Explicit untested residual:** the remaining 6,345,212,469 full-product
  strategies; the 246 field subsets outside the nine pairwise choices (they
  are OAT-covered only, not pairwise-crossed); all three-or-more-factor
  interactions not represented by anchor/OAT/pairwise rows; compiler-supported
  `query_mode=term-chunks` (outside the frozen nine-axis product);
  `rewriter=thinkqe`, local/remote reasoning providers, and any LLM expansion;
  and Spotlight internal ranking weights (not exposed). Exact compiler alias
  effects are retained rather than silently omitted: `max_queries` 1–8 compiles
  to one query for non-thinkqe single query_mode, `match=raw` equals
  `match=exact` for generated terms, and metadata/flat-relpath `dir` can
  contribute no terms (empty-source strategies yield per-input compile errors
  with no searches and are still counted).
- **Runner and privacy/cache semantics:** `src/spotlight_lab/robust04_covering_runner.py`
  uses the workspace-root interface (`--workspace`, default
  `~/Documents/kaseifu-benchmark`) and writes only under
  `runs/robust04-covering-dev-v1/` (fresh path; never repo/corpus). It
  reuses the existing read-only inventory/hash checks, frozen dev-only inputs,
  and 80/80 scoped coverage gate. The owner-only SQLite query cache is keyed
  by corpus/index snapshot, exact compiled query bytes, resolved corpus root,
  scope hash, path cap, timeout, and adapter protocol; input identity, K,
  phase, and PRF feedback state are post-retrieval and are not key dimensions,
  so identical raw results are reused exactly across inputs/phases while every
  strategy is still scored. Adapter timeouts/nonzero status are per-topic
  errors, not empty hits, and are not cached. Durable append-only shard logs
  and atomic checkpoints are contiguous and validated against a run
  fingerprint on resume. Only aggregate counts/metrics and public strategy
  values are persisted; topic IDs, paths, terms, queries, and raw rankings
  remain private in the workspace cache. The outcome projection records the
  preflight-verified coverage explicitly because `evaluate_campaign` does not
  echo a `coverage` key (regression tested).
- **Selection and reporting:** Hit@1 first **among complete strategies only**
  (`n_scored == 80`, `coverage == 1.0`, `status != "error"`; `scored-with-errors`
  is eligible and ranks below error-free peers via errors/timeouts); Candidate
  Hit@K / Hit@100 secondary (exact numerators/denominators); then MRR@100, fewer
  errors/timeouts, lower successful-input latency. A separate max-Candidate-Hit@100
  tracker (`best_hit100`, same completeness rule with a Hit@100-first ordering:
  Hit@100 rate, then hits/n_scored/coverage, then MRR/errors/timeouts/latency) is
  reported alongside `best`. Each outcome carries paired
  baseline aggregate cross-tabs (candidate-only/baseline-only/both/neither,
  paired delta, exact McNemar p for Hit@1 and Hit@100; MRR mean paired delta and
  win/tie counts) with no per-input rows. Exclusion accounting is aggregate-only
  (`exclusions_by_reason` counts); `error_strategies` counts whole-strategy
  exceptions only while per-topic errors are the separate `errors`/`timeouts`
  counters. Summary JSON reports both completed leaders, their strategy values
  and exact hits/80 with paired baselines, full/partial design scope, and bounded
  comparisons of each leader against 33/80, 48/80 (60%), 64/80 (80%), and the
  ultimate 80/80 (100% baseline-uplift) dev target; 48/80 and 64/80 are
  intermediate milestones and all are
  exploratory dev targets, not a held-out authorization. Kaseifu Hit@1
  references 0.40/0.44 remain aspirational context only.
- **Latency-gate fix (runner-level; frozen evaluator/base manifest unchanged):**
  per-query execution timeout stays 30s, but the optimizer reports summed
  per-topic latency (all queries plus extraction) while `evaluator._gate_topic`
  compares one `latency_s` value against `query_timeout_s`. The runner scoring
  manifest therefore scales the gate to `max_queries_per_topic * query_timeout_s`
  (8 * 30s = 240s) so successful multi-query (e.g. PRF two-query) topics with
  summed latency above 30s are no longer disqualified when each query respected
  30s. Query-cache keys/timeout behavior are unchanged, so the existing private
  `query-cache.sqlite3` remains reusable; the run fingerprint binds the new
  scoring budgets/runner code, so the live sweep must restart from fresh shard
  logs (keep the cache, delete prior-fingerprint shard logs/checkpoints/summaries;
  parent handles the live workspace). Regression tests use synthetic 2 x 20s
  multi-query latencies to prove `n_scored == 80`, no latency disqualification,
  and an 80-topic paired comparison.
- **Resource estimate and parent dry check:** 3,531 strategies x 80 dev inputs =
  282,480 strategy-input evaluations; worst-case query calls before exact-query
  cache reuse = 466,080 (667 no-rewriter x 1, 2,295 PRF x 2,569 q2d x 1 per
  input). A no-Spotlight dry enumeration over the 667 no-rewriter strategies on
  the frozen 80 dev inputs produced 52,240 query calls and **33,041 unique
  compiled query byte strings** (14 empty-source strategies fail compile per
  input and issue no searches). At the currently observed ~0.35 new unique
  Spotlight queries/s under the loaded shared host index, the no-rewriter
  subset alone is >26 hours before q2d/PRF strategies, so the full 3,531-row
  sweep requires days of host time and was not completed in this session. The
  earlier ~3.57-hour all-miss figure used ~36.3 cache entries/s from a short
  stopped-run interval and is not a reliable unique-query throughput estimate.
  The shared host Spotlight index remains a limitation; do not run concurrently
  with another live Spotlight sweep.
- **Commands:** `uv run python -m spotlight_lab.robust04_covering_runner
  --design-summary` (no workspace/Spotlight access) prints the exact design
  scope/counts; execution uses
  `uv run python -m spotlight_lab.robust04_covering_runner --workspace
  "$HOME/Documents/kaseifu-benchmark"` with optional `--shard/--shards` and
  `--checkpoint-every 100` (see `documents/setup.md` §13). Private dev inputs
  and the IDF cache follow the existing workspace layout. No new dependencies
  or `pyproject.toml` changes; `datasets/robust04_manifest.json`, evaluator,
  qrels, split, budgets, prior results, and all one-shot artifacts are
  unchanged.
- **Checks:** `uv run pytest -q tests/test_robust04_covering.py
  tests/test_robust04_covering_runner.py` -> 18 passed; full
  `uv run pytest -q` -> 284 passed, 3 skipped; `git diff --check` clean.
  No live scoring or held-out access is part of this implementation workspace.

---

*入力文書: `documents/plan.md`、`README.md`、`documents/research/related-work.md`、`documents/design/{architecture,experiment-protocol,evaluation}.md`、`experiments/*.json`、`configs/*.json`、`results/**/report.md`・`summary.json`・`sealed_runs.jsonl`、`results/optimization-2026-12-16/g4-decision.json`。本報告の数値は上記からの観測事実であり、内部実装の断定を含まない。*
