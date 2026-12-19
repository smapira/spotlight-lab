# Robust04 自律最適化計画（LLMなし）

## 1. 目的

README §6–§7 の研究目的に沿い、許可済み Robust04-derived document-to-document task で、**自律探索が固定した決定論的ベースラインより有効な Spotlight retrieval strategy を発見できるか**を評価する。単に既存の synthetic-best strategy を再実行するだけではなく、開発分割上で複数候補を自動提案・評価・選択する。

最適化目標は固定予算下の Hit@100。tie-break は MRR@100、その後に低 latency。結論は改善・改善なし・判定不能のいずれでもよく、改善を前提にしない。

## 2. 実装方針

- **LLMを実装・使用しない。** LLM proposer、DSPy/MIPRO、外部API、API key は本計画の対象外。
- 第1段階は既存の `grid` / seeded `random` / deterministic `stub` を使う。全方式で同じ search space・dev labels・試行/時間予算を使う。
- 528k corpusのglobal IDFは同一snapshotで一度だけ算出し、以降のproposer実行では同一の`--idf-cache`を再利用する。cacheは本文由来tokenを含むrestricted dataなので、owner-only権限のscratch領域に置き、repo・corpus・公開artifactには置かない。
- privacy-safe optimizer出力はproposerごとに異なるfresh `--out-dir`へ保存する。非空の出力先を別proposerで共有しない。各runでは`max_search_workers`でtopic-level query concurrencyを制限でき、既定値1は逐次実行を保つ。
- parentのscoped sampleでは4 workersが1 workerより短いwall timeだったため、Robust04 configは`max_search_workers=4`を使う。上限はprocessごとなので、grid / random / stubのCLI自体は逐次実行する。
- Robust04のfocused search spaceはbody+filename source、tokens/tfidf、3/5 termsの4候補で、各proposerは同じ4-trial予算を使う。各queryは観測順の最大`k+1`（101）ユニークなin-root pathだけを処理し、source除外後のtop-100を保つ。held-outも同じcapを使う。
- gridはこの宣言済み4候補を全探索したが、compilerやSpotlightが許容する全strategyを網羅したわけではない。fields・operator・query count・match/modifier・worker/cap/timeout等は固定値であり、未試行の値と次に拡張する空間を明示して報告する。TF-IDF重みは語選択専用で、Spotlightへranking weightを渡す仕組みはない。
- 歴史的な held-out scorer はdev cacheをload-onlyで使ったが、そのone-shotは消費済みである。現在の完全探索ではheld-out scorer・入力・artifactを開かず、再実行しない。
- latency tie-breakはbounded-path parsingと4-worker contentionを含むdev観測 latencyで比較する。`max_search_paths`適用時は、latencyは全結果の列挙時間ではなく、観測順にユニークなin-root pathを上限数まで得るtop-k latencyとして解釈する。同じcapとworker設定内の比較に限る。
- 現在の完全探索runnerは一つの`--workspace` rootを受け取り、既定値は`~/Documents/kaseifu-benchmark`。`ROBUST04_*`環境変数をownerに要求しない。履歴用の旧4-candidate configは本探索に使わない。
- 現行 fallback search space は32候補。Robust04 campaign 用の空間・予算は別manifestで定義し、既存 fallback config / results は変更しない。
- 現行空間の全探索コストを実測する。探索空間を拡張する必要性が後で確認された場合に限り、Bayesian optimization (例: Optuna TPE) を別計画で検討する。今回の依存には追加しない。
- 既存の許可済み host corpus を読み取り専用で使用し、すべてのSpotlight queryを `mdfind -onlyin <authorized-corpus-root>` に限定する。コーパス複製、新規volume、index設定変更、reindexは行わない。
- hostのSpotlight indexは共有Data volume上であり、専用indexではない。この制約をcampaign manifest/reportに記録し、隔離index上の結果とは表現しない。
- 制限データ、document IDs、本文、qrels行、候補一覧、raw per-input resultsはrepo・issue・公開reportに保存しない。許可された入力から処理中に再生成し、永続化はaggregate counts、hash、strategy、metrics、privacy-safe ledgerに限る。

## 3. 現状と前提ゲート

2026-12-20 の読み取り専用確認:

- 既存 corpus は528,155件の `.txt`。
- corpus rootを `mdfind -onlyin` で検索した `public.plain-text` 件数も528,155件。これは属性coverageの確認であり、本文tokenの検索可否までは証明しない。
- 追加の読み取り専用確認では、`kMDItemTextContent` の4つのpositive controlsがすべて scoped queryでhitした。これは本文検索のサンプル確認であり、全 eligible inputs の本文coverageを証明しない。共有host indexであることも変わらない。
- read-only validatorで、qrels file hash一致、528,155文書、311,410 qrels rows、17,412 positive judgments、malformed rows 0を確認した。出力はaggregateのみ。
- Robust04の公式source topic universeは250件だが、authorized qrelsは249件のlabel-bearing topicsを持つ。Kaseifu D2D manifestも `topics_total=249` と `topics_missing` 1件を記録し、all-inputs manifestのpositive-topic unionはqrelsの249 topicsと一致する。したがって、このcampaignのscoring universeを249 label-bearing topicsとし、qrelsのない1 topicはunscorableとして除外する（非関連ラベルには補完しない）。
- 既存 `d2d-seed42-100.json` はseed 42で100 inputsを選択したpilotで、74 topicsを含み、9 inputsが複数topicに属する。source `positive_topics` ごとにpositive qrels文書をunionし、source自身を除く規則でrelevanceを再生成する。manifest内の保存済み `ground_truth_doc_ids` は100件中83件のみqrels-derived集合と完全一致し、残る17件ではqrels-derived集合のsubsetだったため、再生成では保存済み配列を正解データとして使わない。
- topic universeの不一致は「249 label-bearing / 1 unscorable」の明示的な評価方針で解決。`datasets/prepare_robust04.py` のread-only inventory validatorはこの249件を期待値として検証する。campaign manifestはtopic-connected split（80 dev / 20 held-out、64 components、topic overlapなし）と100/100 eligible-input coverageを記録している。
- D2D qrels導出とcoverage readinessはmanifest上で検証済み。2026-12-20にnon-LLM dev optimization (grid / random / stub、各max_trials 4) と、ownerの完了指示に基づくheld-out一回評価を完了した。
- Dev (80 inputs, baseline Hit@1 0/80 and Hit@100 0.1 / MRR@100 0.00324): grid best `filename+body/tfidf/3/FSName+TextContent/OR` (`c92eaa140905bc25`) Hit@1 0/80, Hit@100 0.4125 / MRR@100 0.04423 (trial 2); random best tfidf/5 (`cb086d79d2867073`) Hit@100 0.35 / MRR@100 0.04018 (trial 4); stub best tfidf/3 (`c92eaa140905bc25`) Hit@100 0.4125 / MRR@100 0.04254 (trial 2)。各proposer 5 rows、crashed 0、metric engine ir_measures 0.4.3。
- Held-out (20 inputs、1回のみ、coverage 20/20): baseline Hit@1 0/20, Hit@100 0.2 (4/20) / MRR@100 0.00476 vs candidate Hit@1 0/20, Hit@100 0.25 (5/20) / MRR@100 0.03601。分母を正規化したheld-out内のHit@100差は+5 percentage points（+1/20）。Devは別topic集合で、dev-to-held-outのrate差を同じ入力上の性能低下とは解釈しない。one-shot artifactはper-input pair tableを含まないため、統計的なpaired差の不確実性は復元できず、一般化の優越主張はしない。
- 結果成果物: `results/robust04-d2d-dev-v1-{grid,random,stub}/` と `results/robust04-heldout/one-shot.json`。

### G0 — Data / derivation readiness

状態: 完了。文書数、qrels hash、qrels/topic universe、Kaseifu document-to-document seed derivationを読み取り専用で検証し、249 labeled / 1 unscorableの方針、seed-42 100-input D2D導出、topic-connected 80/20 splitを `datasets/robust04_manifest.json` に固定した。文書ID等は出力していない。

### G1 — Spotlight readiness

状態: 完了。`public.plain-text` coverageだけでなく、各memberのbody tokenとexact filenameを組み合わせたscoped positive controlで、eligible inputsのcoverage 100/100 (dev/held-outを含む) を確認した。共有host indexであり、index操作・再索引は行っていない。

### G2 — Autonomous dev optimization

状態: 完了。baselineをanchorとして記録後、grid / random / stubを同一search space (4 combos)・同一予算 (max_trials 4 / wallclock 1800s / cost 0) でdev実行した。全trialをprivacy-safe ledgerへ記録し、Hit@100最大、MRR@100 tie-break、latency tie-breakの規則で自動採択した。dev以外のラベルはoptimizerに渡していない。

### G3 — Held-out evaluation and report

状態: 完了。dev選択後にcandidate・protocol・budgetを固定し、ownerの完了指示を実行許可として記録したうえで、privacy-safeなone-shot scorerによりheld-outを1回だけ評価した。結果からの再調整はしていない。held-outの再実行はmarkerにより拒否される。集計・不確実性・制限は本計画と `documents/research-report.md` に記録した。

## 4. 自律最適化の具体的なループ

1. frozen campaign configから許可strategy空間と予算を読む。
2. 固定baselineをdevで評価し、incumbentとして記録する。
3. proposer (`grid` / `random` / `stub`) が次の構造化strategy JSONを返す。
4. schema compilerが未知属性・範囲外値・予算超過を拒否する。
5. term extraction → query compilation → scoped Spotlight searchを実行する。
6. 固定evaluatorがqrelsに対するHit@100 / MRR@100 / latency / coverageを計算する。
7. Hit@100改善かつ制約通過なら候補を採択し、そうでなければincumbentを維持する。全試行をledgerへ記録する。
8. trial/time budget到達で停止し、最良strategyをfreezeする。
9. G3許可後のみ、一度のheld-out evaluationを別コマンドで行う。

Grid / random / stubはそれぞれ別のfresh output directoryで実行し、同一のprivate `--idf-cache`を再利用する。cacheはcorpus snapshotとalgorithm versionに結び付け、別snapshotのcacheは拒否する。`max_wallclock_s`はbaseline anchorを含むrun開始から計測し、提案前と完了したtrial後に確認するsoft limitであり、実行中queryを中断しない。

### Strategy例

以下は計画段階の候補例（tfidf/5）。実測では4戦略のうち tfidf/3 が grid/stub の best として選択された（§3）。

```json
{
  "schema_version": 1,
  "source": ["filename", "body"],
  "extractor": "tfidf",
  "max_terms": 5,
  "fields": ["kMDItemFSName", "kMDItemTextContent"],
  "operator": "OR",
  "max_queries": 1
}
```

`tfidf` は語頻度・文書頻度に基づく決定論的特徴量であり、学習済みMLモデルではない。TPEも本計画では使わない。

## 5. 分割タスク

| ID | タスク | 依存 | 主な成果物 |
|---|---|---|---|
| R04-01 | qrels/corpus validatorと249/250 topic差の解決 | なし | 検証済みaggregate manifest、単体テスト |
| R04-02 | Kaseifu D2D derivation・seed・topic splitの監査とfreeze | R04-01 | Robust04 campaign manifest、再生成可能なsplit手順 |
| R04-03 | 既存rootのSpotlight body controls・coverage検証 | R04-01 | privacy-safe coverage/control report |
| R04-04 | 528k corpus向けoptimizerのメモリ・privacy対応 | R04-01 | bounded/streaming feature path、境界テスト |
| R04-05 | Robust04 dev上でnon-LLM自律探索を実行・比較 | R04-02〜04 | grid/random/stub ledger、aggregate report |
| R04-06 | held-out一回評価とREADME research report更新 | R04-05 + owner許可 | final report、frozen strategy decision |

GitHub issue:

- R04-01: [#3 Validate Robust04 inventory and resolve topic count](https://github.com/smapira/spotlight-lab/issues/3)
- R04-02: [#4 Freeze Robust04 document-to-document derivation and split](https://github.com/smapira/spotlight-lab/issues/4)
- R04-03: [#6 Verify scoped Spotlight body search and Robust04 coverage](https://github.com/smapira/spotlight-lab/issues/6)
- R04-04: [#5 Make optimizer data access scalable and privacy-safe for Robust04](https://github.com/smapira/spotlight-lab/issues/5)
- R04-05: [#2 Run non-LLM autonomous optimization on Robust04 dev](https://github.com/smapira/spotlight-lab/issues/2)
- R04-06: [#1 Run one-shot Robust04 held-out evaluation and report](https://github.com/smapira/spotlight-lab/issues/1)

進捗 (2026-12-20): R04-01〜R04-06 の実装・検証・dev最適化・held-out一回評価を完了し、上記 manifest と結果成果物を保存した。GitHub issue はローカル成果と対応づけて後日更新できる。

## 6. 完了判定

計画全体の完了は、G0–G3の成果物が揃い、次の問いに証拠ベースで回答した時点とする。

> Robust04-derived task上で、許可された自律探索は固定baselineよりHit@100を改善したか。差がある場合、held-outでも維持されたか。

結論が「改善なし」または「データ/index制約により判定不能」でも、手順・ledger・aggregate reportが再現可能で、LLMを使わず、制限データが露出していなければ実験として完了とする。性能改善や下流本番採用は完了条件にしない。

## 7. Full Cartesian dev search (current assignment)

- The 99-row axial/pairwise matrix is retained only as a smoke fixture. The
  required search is the validated compiler Cartesian product: 15 source
  subsets × 2 extractors × 32 term limits × 255 nonempty field subsets × 2
  operators × 8 query limits × 5 match modes × 4 modifiers × 81 local
  non-LLM rewriter/parameter combinations.
- The full-run module derives the exact accepted/invalid counts with the
  compiler's domains and the expanded per-input query budget (8). It streams
  stable ordinal IDs directly, supports contiguous shard resume, records
  privacy-safe aggregate outcomes, and keeps exact Spotlight results in a
  private workspace cache. Rewriter cache entries include their round and
  feedback state.
- Evaluation is dev only, with K=100, four workers, 101 scoped paths, and a
  30-second timeout. Selection is Hit@1 first, Candidate Hit@K / Hit@100
  secondary, then MRR@100 and latency. No strategy or wall-clock cutoff is
  allowed to redefine completion. The consumed held-out artifact is not read,
  regenerated, scored, tuned from, or rerun.
- Run entry point: `uv run python -m spotlight_lab.robust04_exhaustive
  --workspace <workspace-root>`. Private members/qrels, IDF cache, query cache,
  and shard results are placed under the workspace, never in the corpus or
  repository. The shared host Spotlight index remains a limitation.
