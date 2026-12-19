# ThinkQE-inspired 反復クエリ拡張計画 (issue #9 / T5)

> 対象: GitHub issue #9「Introduce ThinkQE-inspired iterative query expansion」（2026-12-21 更新版、reasoning/thinking layer を必須化）
> 参照: ThinkQE (EMNLP 2025 Findings, DOI 10.18653/v1/2025.findings-emnlp.965, code https://github.com/Yibin-Lei/Think_QE, 解説 https://blog.routeflags.com/2026/12/19/thinkqe-query-expansion/)
> 状態: 実装・synthetic 評価・テスト・文書化まで完了（実 host corpus 実行・held-out アクセスなし）

## 1. 目的とスコープ

現行 pipeline (決定論的 term 抽出 → flat Boolean compile → 単一 round の PRF-inspired `prf` → stub `q2d-*`) に、ThinkQE の核を **新しい構造化 rewriter `thinkqe`** として追加する。

- (a) 複数ラウンドの反復フィードバック
- (b) 前ラウンドで使った文書を除外する冗長性フィルタ
- (c) ラウンドをまたいだ拡張語の累積
- (d) 元クエリの保持・強調（Spotlight に term weight がないため、base 語保持 + base/expanded query branch の fusion で代替）
- (e) 各ラウンドの複数拡張と決定論的 fusion
- (f) **必須の reasoning/thinking layer**（二相: thinking → expansion）と provider 抽象

あわせて、`compiler.compile_strategy` が `[query][:max_queries]` を返すため実質未使用だった複数クエリを、`query_mode` により strategy JSON から到達可能にする。

**非スコープ / 禁止（遵守）**: 既存 evaluator・corpus・qrels・split・凍結 budget・既存 campaign 結果の変更。実 host corpus 検索・実データ探索・consumed held-out / one-shot artifact アクセス。依存追加・`pyproject.toml` 変更。外部 push/commit/issue comment。実 LLM/reasoning 効果の主張。issue #7/#8 の代替・完了扱い。

## 2. 設計

### 2.1 schema 拡張（additive optional、v1 のまま）

T3 凍結ファイル `configs/strategy-schema-v1.json` と T4 addendum は byte-identical のまま、`configs/strategy-schema-v1-t5-addendum.json` に差分を記録。

- 新任意鍵 `query_mode`: `single`（既定）/ `term-chunks` / `rewriter-branches`。`thinkqe` のみ既定が `rewriter-branches`（省略時）。
- `rewriter` に `thinkqe` を追加。
- `rewriter_params.thinkqe`（型付き検証: int range / 厳格 bool / 宣言 choice）:
  - `rounds` 1..4 既定 2、`feedback_docs` 1..8 既定 3、`expansion_terms` 1..8 既定 3、`expansion_count` 1..4 既定 1
  - `redundancy_filter` 既定 true、`accumulate` 既定 true、`keep_base` 既定 true、`base_branch` 既定 true
  - `branch_order` (`base-first`/`expanded-first`) 既定 `base-first`、`fusion` (`concat-dedup-first` のみ) 既定 `concat-dedup-first`
  - `reasoning` 既定 true（**必須フェーズ**。`false` は評価用 ablation で ledger に `enabled=false`/`provider=ablation` と明示）、`reasoning_provider` (`stub`/`remote`) 既定 `stub`
- 未知 key 拒否は維持。既存 rewriter の既定充填結果・hash・golden 出力は不変（`strategy_hash` は既定 `query_mode: single` を除外）。

### 2.2 `query_mode` と複数クエリ fusion

- `single`: 従来どおり 1 term vector → 1 query（`none`/`prf`/`q2d-*` は byte-identical）。
- `term-chunks`: `rewriter=none` 専用、`max_queries >= 2`。bounded term vector を最大 `max_queries` の連続 balanced chunk に分割し、各 chunk を compiler 経由で compile。optimizer は chunk 順に既存 `concat-dedup-first` で fusion。`num_queries` は chunk 数を数える。他 rewriter では明示拒否。
- `rewriter-branches`: `rewriter=thinkqe` 専用。base branch（`base_branch`）+ 最終ラウンドの expansion variant branches を `branch_order` 順に compile（`compile_strategy_branches`、重複 query は first-occurrence dedup、`max_queries` 超過は明示エラー）。
- 未対応組合せ（例: `none` + `rewriter-branches`、`prf` + `term-chunks`、`thinkqe` + `single` + `base_branch=true`、branch 数 > `max_queries`）は実行前に `CompileError`。

### 2.3 反復 rewriter 実行意味（`thinkqe`）

各 round r = 1..rounds:

1. 現在クエリ語 = r=1 は base 語、r>1 は `compose_query_terms(base, accumulated, keep_base, limit=32)`（空なら base fallback）。compiler で単一 query に compile。
2. scoped search（adapter は read-only の既存 `search_fn` のみ。shell 連結なし）。同一 query bytes は topic 内で最初の結果を再利用し、実行した検索だけを `num_queries` に加算。
3. 観測順から最大 D 件の accessible feedback docs を選択（self 常時除外、`redundancy_filter=true` なら便宜上の `used_docs` を除外、`corpus_texts` に無い doc は除外）。
4. **thinking phase**（2.4）→ **expansion phase**: analysis と feedback evidence から novel term を `E * C` 件まで生成。
5. `expansion_count` 個の決定的 variant（ranked candidates を E 語ずつスライス）に分割し、`accumulate=true` なら累積 / `false` なら置換。総語数は compiler 上限 32 - (keep_base の base 語数) で bound。

最終 branch:

- `rewriter-branches`: `prior_accumulated`（最終ラウンド前の累積、accumulate=true のとき）+ 最終ラウンド variant を base（keep_base 時）に合成した expanded branch 群 + base branch。variant が無い場合は最終累積 query に fallback。`branch_order` が `base-first`/`expanded-first` を制御し、optimizer は branch 順に連結・dedup（既存 `concat-dedup-first`）。
- `single`: 最終累積 query 1 本（`base_branch=false` 必須）。

### 2.4 reasoning/thinking layer（必須、二相分離）

新モジュール `src/spotlight_lab/reasoning.py`。

- リクエスト `build_reasoning_request`: `phase=thinking`、`template` id、`round`、`query_terms`、匿名 passage 番号 + 上限 `MAX_EXCERPT_CHARS=512` の excerpt、bounds。**relpath / doc ID / 生 retrival 結果は含めない**。
- `ReasoningProvider.analyze(request)` 抽象。
  - `StubReasoningProvider`（既定、決定論・無課金・無送信、`model=stub-reasoning`、`real_reasoning=false`）: 共有 indexable filter で feedback excerpt を解析し、`concepts`（df>=2 の novel term）/ `ambiguities`（feedback に現れない query term）/ `alternative_interpretations`（passage ごとの最希少 novel term）/ `missed_facets`（df==1 の novel term）/ `proposed_terms` を bounded structured 出力。
  - `RemoteReasoningProvider`（`--remote-enabled` + API key env の明示 opt-in のみ）: v1 では privacy-safe prompt transport が未承認のため常に `LLMUnavailableError`。optimizer は `discarded` / `llm-unavailable-skip` と `reasoning_provenance.measured=false` を記録し、reasoning arm は**未測定**として報告する。private 内容・ID・path・raw 結果は送らない。
  - 注入可能: `run_campaign(..., reasoning_provider=...)` / `_execute_strategy(..., reasoning_provider=...)` により実 reasoning model が thinking phase を駆動できる（テストの `_FakeReasoningProvider` が契約例）。
- `normalize_analysis`: provider 出力を shared filter の token のみに sanitize（quote/paren/演算子は消える）、件数・長さを bound、malformed は空 analysis に degrade、token/cost/model/version/prompt_hash を検証。raw model text を query に補間しない（compiler/escaping 境界経由のみ）。
- expansion phase `derive_expansion_terms`: analysis の `proposed_terms` → `missed_facets` → `concepts` → `alternative_interpretations` を優先し、**shared indexable filter を通り、現在 query に無く、feedback evidence vocabulary に grounded な term のみ**採用。残り枠を `score_novel_terms`（`Σ tf*idf`）で充填。`reasoning=false` ablation では evidence のみ。
- provenance: 各 round の `provider/model/version/real_reasoning/prompt_hash/request_digest/analysis_digest/counts/tokens/cost/malformed` を `expansion.rounds` に記録。ledger row には集約 `reasoning_provenance`（provider/model/version/prompt_hash/real_reasoning/reasoning_enabled/rounds_per_topic/tokens/cost/n_topics/measured）を追加し、privacy-safe 投影でも保持。raw output・document body は保存しない。

### 2.5 予算・evaluator `num_queries`・cache key

- `required_search_queries(normalized)`（thinkqe のみ）: `rewriter-branches` は `rounds + expansion_count`、`single` は `rounds + 1`。`check_budgets` が `max_queries_per_topic` 超過を `budget-exceeded` で拒否。
- optimizer は実際に実行した全検索を topic 別 `n_searches` に数え、evaluator へ `num_queries` として渡す（既存 evaluator は不変。gate は `max_queries_per_topic`）。
- private query cache: thinkqe round は `phase=thinkqe-round-{r}`、state に `round`/`used_docs`/`current_terms`/`accumulated_terms`。final は `phase=thinkqe-final`、state に `round`/`branch_index`/`branch_count`/`accumulated_terms`/`used_docs`/`analysis_digest`。term-chunks は `phase=term-chunks`、state に `chunk_index`/`chunk_count`/`final_terms`。既存 rewriter の phase/state は不変。
- 同一 query bytes の final branch は round 検索結果を再利用（重複 adapter 呼出しなし）。

### 2.6 互換性

- `none`/`prf`/`q2d-*` の既定実行は byte-identical（既存 golden・hash pin・optimizer/contrast テストすべて通過）。
- 既存 exhaustive campaign の 81 local rewriter arm 数は不変（`robust04_equivalence.rewriter_arm_counts` は凍結 4 arm のみ集計し、thinkqe を除外）。`configs/optimize-robust04-expanded-dev-v1.json` の validated_total 6,345,216,000 は不変。
- `robust04_exhaustive` の再実行・変更なし。新規 campaign/config/output path のみ追加。

## 3. 評価プロトコル（独自設計、synthetic・offline・aggregate-only）

`configs/thinkqe-synthetic-eval-v1.json` + `src/spotlight_lab/thinkqe_eval.py`。既存 campaign の metrics/Kaseifu 基準には縛られない。

- **fixture**: 完全 synthetic な `thinkqe-synthetic-v1`（6 topics, 32 docs, seed 20261221）。TQ-01/02 は base で hit、TQ-03/04 は高 tf の単一文書 distractor と cross-doc bridge concept を分離（reasoning on/off 用）、TQ-05/06 は bridge 文書経由の hop term が multi-round + redundancy filter + accumulation でのみ到達可能。
- **adapter**: in-process の決定的 synthetic matcher（filename/body の substring、matched-term 数降順→relpath 昇順）。`mdfind`/Spotlight/network/実 corpus は一切呼ばない。
- **metrics / denominator**: K=10、hit cutoffs Hit@2/Hit@10。主指標 **Hit@10**（到達性）、副次 **Hit@2**（fusion 順序に敏感）と **MRR@10**。分母は全 synthetic topics (n=6)。excluded/unscored は除外として数え misses 扱いしない。
- **baseline**: `baseline-none`（base 戦略のみ、単一 query）を anchor に、既存 `prf-single-round` と `thinkqe` 各 ablation arm を同一 fixture・同一 K・同一 budget (max_queries_per_topic=8) で比較。paired 集計（candidate-only/baseline-only/both/neither）を aggregate のみ保存。
- **ablation**: reasoning on/off（必須要件）、redundancy filter、accumulate、rounds 3 vs 1、expansion_count 1 vs 2、base_branch、branch_order、keep_base。
- **latency**: fake adapter のため未測定（latency 差を主張しない）。
- **結果（synthetic, n=6, aggregate-only）**: baseline-none Hit@10 2/6、prf 4/6、thinkqe 正規 arm (r3, reasoning on, filter on, accumulate on) 6/6。reasoning on/off・redundancy filter・accumulate・rounds3/1 の各比較で +2/6 (+33.33pp、candidate-only 2 / baseline-only 0)。expansion_count/base_branch/branch_order/keep_base は Hit@10 で差なし（base-first は Hit@2/MRR@10 で expanded-first・no-base-branch より低い: 2/6 vs 6/6、MRR 0.5556 vs 1.0000 — fusion 順序の記述的観察）。全 arm budget 内・除外 0・error 0。
- **limitations**: toy scale・fake ranking・stub reasoning (`real_reasoning=false`, tokens/cost 0)・real LLM 未測定・Hit@10 到達性のみ・#7/#8 の代替でない・held-out/本番を許可しない。

## 4. BDD タスク一覧と状態

| ID | タスク（振る舞い単位） | 期待する振る舞い / 具体例 | 状態 |
|---|---|---|---|
| TK-01 | schema 後方互換拡張 | `query_mode` 省略の既存戦略が同じ正規形・hash `1ac6283b1b5179b1`・golden query を維持。`thinkqe` 省略時 `query_mode=rewriter-branches`、既定 params 充填。`strategy_hash` は既定 rewriter/既定 query_mode を除外 | 完了 |
| TK-02 | 明示拒否（異常系） | 未知 param、bool に int(1)、`branch_order=random`、`fusion=sum`、`reasoning_provider=cloud`、`rounds=0/5` を拒否。`none`+`rewriter-branches`、`prf`+`term-chunks`、`term-chunks`+`max_queries=1`、`thinkqe`+`single`+`base_branch=true`、branch 数>max_queries、検索予算不足（rounds+C > max_queries_per_topic）を `CompileError` | 完了 |
| TK-03 | 反復 round + 冗長性フィルタ | corpus `{amber, near1(amber,cobalt×3,silver), near2(amber,cobalt,silver), rel1(cobalt,garnet)}`、rounds=2, D=2, E=2。round1 feedback=`[near1,near2]`、round2 は filter により `[rel1]` のみ。filter=false では round2 が `[near1,near2]` を再利用し `garnet` を獲得しない | 完了 |
| TK-04 | 拡張語の累積 | 同 corpus で accumulate=true: `expansion_terms=[cobalt,silver,garnet]`、final branch `[amber,cobalt,silver,garnet]`。accumulate=false: round2 後 `[garnet]` のみ、final branch `[amber,garnet]` | 完了 |
| TK-05 | base 保持・branch・fusion 順序 | `expansion_count=2, E=1, max_queries=3` で variants `[[cobalt],[silver]]`、base-first の branches `[[amber],[amber,cobalt],[amber,silver]]`。base-first fusion は base branch ranking 先頭、expanded-first は expanded branch 先頭。`keep_base=false, single` は final query に base 語を含めない。base_branch 無効で branches=expanded のみ | 完了 |
| TK-06 | 複数拡張の決定論的 fusion | 2 拡張/round を E 語スライスし決定的に順序付け、重複 query は compile で dedup。`max_queries < base_branch + expansion_count` は拒否 | 完了 |
| TK-07 | reasoning 二相 handoff（正常系） | stub: `near1=amber distract×5 bridge`, `near2=amber bridge`, `rel=bridge target` で、reasoning on は `bridgeword`（concept df>=2）を E=1 で選択し rel を hit、off は `zeta`（tf*idf 上位）を選択し rel を miss。analysis は concepts/ambiguities/alternative_interpretations/missed_facets/proposed_terms を bounded 構造化 | 完了 |
| TK-08 | reasoning provider 抽象・real model 注入 | 注入 provider（`model=thinker-7b`, `real_reasoning=true`, tokens=42, cost=0.01, prompt_hash=ph-test-1）が thinking phase を駆動し、expansion に proposed term を使い、provenance に model/version/prompt_hash/tokens/cost を記録。request に relpath/ID が含まれない | 完了 |
| TK-09 | reasoning 出力の sanitize / 境界 | 悪意ある `proposed_terms`（quote/paren/演算子入り）は shared filter token のみに還元され、feedback vocabulary に grounded な term だけ採用。`normalize_analysis` は非 dict を malformed 空 analysis に degrade。raw text が compiled query に現れない | 完了 |
| TK-10 | remote/unavailable は clean skip + 未測定 | opt-in なし/鍵なし/transport 未実装の remote provider は `LLMUnavailableError`。optimizer は `discarded` + `llm-unavailable-skip` + `reasoning_provenance.measured=false` を記録し、決定論 baseline は完走。summary `reasoning_skips` に集約。stub を LLM 証拠として扱わない | 完了 |
| TK-11 | 複数クエリ実動作（term-chunks） | `none` + `query_mode=term-chunks` + `max_queries=2` + terms `[alpha,beta,gamma,delta]` → 2 queries `[alpha,beta]`/`[gamma,delta]`、2 検索、`num_queries=2`、chunk 順 fusion、evaluator budget gate 通過。single 既定は従来 golden と同一 | 完了 |
| TK-12 | 検索予算・cache key 状態 | thinkqe rounds=2,C=1 branches で searches=`rounds+expansion_count=3`（base branch は round1 結果を再利用）、`num_queries=3`。cache 呼出し phase=`thinkqe-round-1`/`thinkqe-round-2`/`thinkqe-final`、feedback_state に round/used_docs/current_terms/accumulated/branch_index が入り round 間で異なる。`query_cache_key` は round/feedback state 変更で別 key | 完了 |
| TK-13 | ledger privacy / provenance 保持 | thinkqe 行が `ledger.assert_privacy_safe` を通過。privacy-safe 投影は `queries`/`expansion` を落とし `reasoning_provenance` を保持（term/relpath を含まない）。skip 行に measured=false provenance | 完了 |
| TK-14 | synthetic 評価 harness | 11 arms を決定的に実行、report.json/report.md は aggregate-only（per-topic row・relpath・term・topic id なし）、paired 集計と ablation を出力、再実行で完全一致、host adapter/subprocess を呼ばない | 完了 |
| TK-15 | 文書化・検証 | plan / architecture D22-D26 / research-report §3.10, §5, §8, §9 / setup §11 / schema addendum 更新。`uv run pytest -q` 全通過（239 passed, 3 skipped）、`git diff --check` クリーン | 完了 |

## 5. Plan Architect レビュー記録（同環境で実施）

利用可能な専用スキル（/researcher, /plan-architect, /implementer, /reviewer, /qa）がこの実行環境に存在しなかったため、各工程のチェックリストを会話内で直接適用した。

- 既存パターンとの整合: 加法的 optional key + `strategy_hash` の既定値 strip は T4-01 (D18) と同型。未知 key 拒否・予算検査・compiler/adapter 境界を維持。
- 見つけて修正した問題:
  1. `robust04_equivalence.rewriter_arm_counts` が `REWRITER_PARAM_SPECS` の tuple 前提で unpack 失敗 → 凍結 4 arm のみ明示集計 + 型付き spec 対応に修正（81 arm と validated_total を不変に保つ）。
  2. typed spec の bool が Python の `isinstance(True, int)` で通る → 厳格 bool 検証を追加。
  3. thinkqe 既定 `base_branch=true` と `query_mode=single` が no-op になる組合せ → 明示拒否。`max_queries` 不足も明示拒否（silent truncation なし）。
  4. reasoning stub の concept 選択が高 df の共通 filler に引っ張られる問題 → fixture で共通 filler を feedback に置かず、また expansion phase で feedback vocabulary grounding を必須にした（幻覚/未索引 term の混入も同時に防止）。
  5. 同一 query の重複検索を topic 内 memo で抑止（budget は実検索のみ計上、evaluator gate と整合）。
  6. privacy-safe ledger 投影で reasoning provenance が消える問題 → 集約 `reasoning_provenance` を top-level に保持。
  7. `check_budgets` が既存 rewriter の挙動を変えないよう、新規の検索予算検査は thinkqe のみに適用。

## 6. 検証結果

- `uv run pytest -q`: 全テスト成功（既存 211 + 新規 test_thinkqe 22 + test_thinkqe_eval 6 = 239 passed, 3 skipped）。
- `git diff --check`: クリーン。
- `uv run python -m spotlight_lab.thinkqe_eval --out-dir results/thinkqe-synthetic-eval-v1` で結果を再生成可能（決定的、aggregate-only）。
- 実 host corpus 検索・実データ探索・held-out アクセス・外部 push/comment は未実施。

## 7. 残課題・要承認・未測定

- **実 reasoning model の測定**: local model provider 実装と privacy-safe prompt transport の承認が必要。現状 `remote` は clean skip のみで、reasoning 効果は stub の synthetic 結果に限る（real reasoning の証拠ではない）。依存追加なしでは local model runtime を同梱できないため、実装は provider 注入インタフェースまで。
- 実 host corpus / Robust04 での thinkqe 実行は別 campaign 承認事項（新 config/output path が必要。既存 frozen manifest・budget・結果は不変）。
- `search_space.rewriter` の grid 列挙は rewriter 名のみで params を表現できないため、thinkqe arm は明示 strategy JSON / 評価 config で定義する必要がある（必要なら将来 `rewriter_arms` 拡張を別 issue で）。
- 多言語（日本語）での reasoning/expansion の実証は synthetic fixture 外は未実施。
