# セットアップと doctor 目視手順 (T0-01)

> `spotlight-lab doctor` の目視確認手順。Python 環境方針は `documents/design/architecture.md` D10 を正とする。

## 1. 前提

- macOS (Spotlight の `mdfind` / `mdls` が必要)。
- `uv` が導入済みであること (`uv --version` で確認)。
- Homebrew の `python3` (3.15 系) は使わない。uv 管理の Python 3.12 を使う。

## 2. 環境再現

```bash
uv sync --frozen
```

- `.python-version` (3.12) のもとでプロジェクト直下 `.venv/` が作られる。
- 再現の正は `pyproject.toml` + `uv.lock`。`uv.lock` との不整合があれば `--frozen` が失敗するので、その場合は `uv lock` し直して差分をレビューする。
- `.venv/` は追跡対象外 (`.gitignore`)。グローバル環境は汚さない。
- 評価用 extra (Phase 2, `ir-measures` 等) が必要な場合のみ:

```bash
uv sync --extra eval --frozen
```

## 3. doctor の実行

```bash
uv run spotlight-lab doctor
```

- 正常時は終了コード 0 で版情報が JSON で出力される (OS build・Python 版・`mdfind`/`mdls` 有無・research volume 有無・Java/PyTerrier 有無)。
- research volume を別パスで運用する場合は `--volume` で指定する (既定: `/Volumes/SpotlightLab`):

```bash
uv run spotlight-lab doctor --volume /tmp/fakevol
uv run spotlight-lab doctor --volume /tmp/fakevol --format text
```

## 4. 期待結果 (正常系)

- `"ok": true`、終了コード 0。
- `python.meets_requirement: true` (3.12.x で実行されていること)。
- `cli.mdfind` / `cli.mdls` が `found: true`。
- `volume` が `mounted/is_dir/readable: true`。
- `optional.java` / `optional.pyterrier` は `available` / `unavailable` のいずれでもよい (doctor の成否に影響しない)。

## 5. 異常時の対処

| doctor の issue | 意味 | 対処 |
|---|---|---|
| `volume-not-mounted` | research volume が mount されていない | 隔離 volume を mount して既定パスに配置する。別運用なら `--volume` で指定する。T1 の実験開始には coverage 確認が別途必要。 |
| `volume-not-a-directory` | パスがディレクトリでない | 研究用ディレクトリを用意し直す。 |
| `volume-not-readable` | 読み取り権限がない | `ls -ld <path>` で所有者・権限を確認し、実行ユーザーが読めるようにする。 |
| `cli-missing-mdfind` / `cli-missing-mdls` | Spotlight CLI 不在 | macOS 上で `mdfind` / `mdls` を利用可能にする (Xcode Command Line Tools 等)。非 macOS では研究自体が不可 (`os-unsupported`)。 |
| `python-version` | Python < 3.12 | `.python-version` のもとで `uv sync --frozen` し直す。Homebrew の 3.15 系を直接使わない。 |
| `os-unsupported` | 非 macOS | macOS マシンで実行する。 |

Java に関する注意: `/usr/bin/java` が存在しても runtime 未導入の stub の場合がある (doctor は `status: "unavailable"` と報告する)。Java 不在でも doctor 自体は成功し、PyTerrier 経路のみ「不可/未検出」となる。PyTerrier/Java が必須になるのは Phase 2 (T2) 以降であり、その場合も `ir-measures` 直利用への切替えが可能 (T0-02 の診断で分岐し、campaign manifest に記録する)。

## 6. research volume の準備 (T1)

> 実績日: 2026-12-16。実機 macOS 26.4.1 (build 25E253) / arm64 での再現手順。

### 6.1 構成の正

- 実体: `~/.local/share/spotlight-lab/SpotlightLab.sparseimage` (HFS+、名目 4GB、volume 名 `SpotlightLab`)。
- mount 先: `/Volumes/SpotlightLab`。corpus root: `/Volumes/SpotlightLab/corpus`。
- 索引: `mdutil -i on /Volumes/SpotlightLab` 済み。
- volume には probe 用 fixture (corpus root 配下) 以外を書かない。

### 6.2 再現手順

```bash
# 初回作成 (済み。再作成が必要な場合のみ。HFS+ を指定する。§6.3 参照)
hdiutil create -size 4g -type SPARSE -fs HFS+ -volname SpotlightLab \
  ~/.local/share/spotlight-lab/SpotlightLab.sparseimage

# mount (未 mount の場合。ユーザー承認済みの当該 sparseimage に限る)
hdiutil attach ~/.local/share/spotlight-lab/SpotlightLab.sparseimage

# 索引有効化の確認 (無効なら on にする。reindex 操作はしない)
mdutil -s /Volumes/SpotlightLab
mdutil -i on /Volumes/SpotlightLab

# mount と doctor の確認
ls /Volumes/SpotlightLab
uv run spotlight-lab doctor
```

### 6.3 APFS では索引されなかった記録 (重要)

- APFS 形式の sparsebundle では、新規ファイルが `mdfind -onlyin` に
  ヒットしなかった (索引されなかった)。
- HFS+ 形式の sparseimage では索引された。新規ファイル作成後、数秒〜十数秒で
  `mdfind -onlyin /Volumes/SpotlightLab` の名前・本文クエリにヒットする。
- よって research volume は HFS+ の sparseimage を正とする。
  APFS での再作成・形式変換はしない。
- 参考観測: `mdls -name kMDItemTextContent` は .txt で null を返すが、
  `mdfind` の `kMDItemTextContent == "*...*"cd` 本文クエリはヒットする。
  (`mdls` の null は「本文が索引されていない」ことを意味しない。)

### 6.4 probe 実行手順 (T1)

```bash
# fixture 生成 (seed 固定・決定論的。メンバー表は datasets/ に保存)
uv run spotlight-lab probe make-fixtures

# coverage 確認 (100% 未満では scored 集計に進まない)
uv run spotlight-lab probe coverage

# 全 probe 実行 (表 + ledger を results/ に保存)
uv run spotlight-lab probe run --out-dir results/probe-YYYY-MM-DD --repeats 10
```

- ingestion 待ちの目安: 新規ファイルは数秒〜十数秒でヒットした
  (2026-12-16 の別途試験では約 2–3s、事前確認では 12–15s)。
  coverage poll の既定 (interval 5s / timeout 180s) は保守的なまま据え置く。
- 禁止: `mdutil -E` 等の reindex 操作、volume 外への書込み・探索。

### 6.5 T1-02 Title / Keywords 追試 (2026-12-19)

- 専用 fixture root の basename は `attribute-reprobe-2026-12-16`。
  既存の `corpus` / `benchmark` / sealed は変更せず、`mdutil -s` で indexing
  enabled を確認した。OS は macOS 26.4.1 (build 25E253) / arm64、filesystem
  は HFS+、query adapter は `mdfind -onlyin` CLI。
- RTF info group に固有 Title / Keywords token を書いた fixture と、PDF 1.4
  形式を意図した Info dictionary (`/Title` / `/Keywords`) に別 token を書いた
  fixture を Python 標準ライブラリで生成し、通常の `.txt` body-only control
  も置いた。生成 PDF の stream validity は独立検証していない。
- 新規ファイル後の filename poll (5 秒間隔 / 180 秒 timeout / 35 attempts)
  は 0/3 件のまま収束しなかった。全 fixture の `mdls` で Title / Keywords /
  ContentType / TextContent は `(null)`。各 Title / Keywords query に加え、
  同じ root の filename / body control query も 0 件だった。既存 corpus の
  filename と body の既知 query は結果を返した。
- よって値の Spotlight 上の存在確認ができておらず、Title / Keywords の検索可否は
  **未判定**。新規 root の query miss を属性不対応の根拠にしない。RTF/PDF
  container に値を書いたことは Spotlight が値を抽出した証明ではない。
- 別試行 (親 worktree で直接実行・再実行): volume root 直下に Python 標準ライブラリで RTF
  info group の Title `T1RootRtfTitleK9Q4` / Keywords `T1RootRtfKeywordM7P2`
  / body `T1RootRtfBodyZ3X8` を含む fixture を作成。indexing enabled の状態で、
  5 秒間隔の filename poll は2回目 (約10秒) に hit し、`mdls` は
  `kMDItemContentType=public.rtf`、両属性の既知値、`kMDItemFSName` を返した
  (`kMDItemTextContent` は `(null)`)。Title / Keywords / TextContent / FSName の
  各属性 query は fixture を返した。`mdimport` / reindex なし。
- この陽性観測は**当該 RTF route に限る**。`mdfind -onlyin` は volume root
  scope (専用 subdirectory ではない) であり、検索範囲は前の試行より広い。
  query tokens は固有で、corpus / benchmark / sealed は変更されていない。
  この試行の実行環境は macOS 26.4.1 (build 25E253) / arm64、HFS+。
  サブエージェントの初回報告後に fixture を再生成して同じ属性 query を再実行し、
  結果取得後に fixture を削除した。したがって追報だけでなく、親 worktree で
  直接取得した観測として記録する。ただし1環境・1形式・1 metadata route の結果であり、
  他形式や OS 条件への一般化はしない。
- `mdutil -E`、`mdimport`、再索引を誘発する操作は実施していない。raw 結果・
  manifest・制約・公開資料の URL は
  `results/attribute-reprobe-2026-12-19/` に保存。

## 7. フォールバック benchmark の手順 (T2)

> 実績日: 2026-12-16。当時 TREC Robust04 実体は NIST agreement が必要でこの環境になかったため、決定論的合成の別 campaign (`benchmark-fallback-v1`) で先行した。Robust 置換は別 campaign とし、混ぜない。NIST agreement 取得後、2026-12-20 に §10 の Robust04 D2D campaign を実施した。

### 7.1 評価用 extra の使い方

```bash
# 指標計算の委譲先 ir-measures を入れる場合のみ (通常は不要)
uv sync --extra eval --frozen

# 通常に戻す (既定 env は dependency-free のまま)
uv sync --frozen
```

- `eval` extra の現内容: `ir-measures>=0.4.1` のみ。T2 で scikit-learn 等の追加は見送った (理由: Java 不可のため PyTerrier 経路が動かず、56 文書の参照系に重い依存は不要。stdlib の BM25/TF-IDF (`src/spotlight_lab/reference.py`) で代替し、式・トークナイザを文書化した)。
- テストは core 環境でも通る (委譲の差分テストのみ skip)。実 campaign の計測は eval extra 導入状態で行い、エンジン名・版を結果に記録する。
- core (`src/spotlight_lab/`) に重い依存を入れない方針は維持する。将来の追加は `eval`/`dev` extra に限り、理由と版を記録する。

### 7.2 フォールバック campaign の実行手順

```bash
# Robust04 inventory の読み取り専用検証 (aggregate-only、実体が許可済みの場合)
uv run python datasets/prepare_robust04.py \
  --workspace "$HOME/Documents/kaseifu-benchmark"

# corpus 生成 (benchmark 専用 root。probe の corpus には触れない)
uv run spotlight-lab benchmark make-corpus

# coverage 確認 (100% 未満では scored 集計に進まない)
uv run spotlight-lab benchmark coverage

# dev 実行 → sealed test (1 回のみ。2 回目はガードが拒否する)
uv run spotlight-lab benchmark run --split dev
uv run spotlight-lab benchmark run --split test

# report 再生成 (保存済み JSON から決定論的に再作成)
uv run spotlight-lab benchmark report --in-dir results/benchmark-2026-12-16
```

- 成果物: `datasets/benchmark_fallback_{members,qrels_dev,qrels_test}.json`、`experiments/benchmark-fallback-2026-12-16.json` (凍結 manifest)、`results/benchmark-2026-12-16/` (dev/test/coverage/meta/report/sealed_runs)。
- 確定ポリシー (G2 レビューで凍結): 主指標 Hit@100・tie-break MRR@100→latency 低、K=100・rel=1・fusion `concat-dedup-first`・unjudged `report-only` (Judged@K を併記し、低い campaign の結論は割り引く)、予算 (max_queries 1 / timeout 30s / cost 0)、dev/test は topic 単位・事前凍結 (dev 8 / test 4)。
- 注意: BM25/TF-IDF 参照系は Spotlight と情報・索引・計算が異なる外部参照であり、一致を前提にしない。README §1 の歴史値はベースラインに転用しない。

## 8. optimize 実行手順 (T3)

> 実績日: 2026-12-16。フォールバック benchmark の dev split のみを使う。sealed test は実行しない (別コマンド `benchmark run --split test` のみ。今回 T3 では新規実行なし)。

```bash
# 凍結 config の確認 (予算・split・search space。max_trials=12 / wallclock 900s / cost 0、dev 固定)
cat configs/optimize-fallback-dev-2026-12-16.json

# 3 方式を同一空間・同一予算で実行 (各 13 行 = baseline + 12 提案)
uv run spotlight-lab optimize --proposer grid --out-dir results/optimize-2026-12-16-grid
uv run spotlight-lab optimize --proposer random --out-dir results/optimize-2026-12-16-random
uv run spotlight-lab optimize --proposer stub --out-dir results/optimize-2026-12-16-stub

# 縮小実行の例 (--trials は縮小のみ可。拡大は拒否される)
uv run spotlight-lab optimize --proposer grid --trials 4 --out-dir /tmp/opt-smoke
```

- 成果物 (各 out-dir): `ledger.jsonl` (13 行)・`summary.json`・`report.md`・`best.json`・`manifest.json`・`coverage.json`。best 戦略は `strategies/optimize-fallback-dev-2026-12-16-{grid,random,stub}-best.json` に versioned 保存する。
- 実測 (2026-12-16、OS build 25E253、coverage 1.0、snapshot `cf39e80d5a306fee`、metric engine `ir_measures` 0.4.3): grid/random/stub いずれも dev Hit@100 0.875 → 1.0 に改善。best は grid trial 3 (`filename/tokens/3/FSName+TextContent/AND`、MRR 0.9)、random trial 4 (同形で max_terms 5、MRR 0.9)、stub trial 11 (`filename+body/tfidf/5/FSName+TextContent/OR`、MRR 0.642)。baseline A は残す。
- 注意: 同一クエリでも観測順序が benchmark 時と変わることがある (例: baseline OR の dev MRR が benchmark 時 0.875 → optimize 時 0.575。Hit@100 は 0.875 で安定)。MRR の tie-break は順序ノイズを含むため、採否の主根拠は Hit@100 とする。詳細は implementation-plan の T3 記録を参照。
- 禁止: optimizer 経路での sealed 実行 (config に test を渡すと起動拒否)、`mdutil -E` 等の reindex、volume 外への書込み・探索、probe/benchmark corpus の変更。

## 9. T4 対照実験の実行手順 (contrast)

> 実績日: 2026-12-16。T3 best 決定論戦略を anchor に、PRF-inspired / query2doc-inspired (distill/naive) を同一 budget 上限・同一指標で対照する dev-only campaign。sealed test は実行しない。

```bash
# 凍結条件の確認 (T4 manifest は新規 P2 分岐。T2 manifest は変更しない)
cat experiments/optimization-t4-2026-12-16.json
cat configs/optimize-t4-dev-2026-12-16.json

# 対照実行 (anchor=T3 grid best、grid 列挙で 3 arms、各 ledger 4 行)
uv run spotlight-lab optimize \
  --config configs/optimize-t4-dev-2026-12-16.json \
  --strategy strategies/optimize-fallback-dev-2026-12-16-grid-best.json \
  --proposer grid --out-dir results/optimization-2026-12-16

# remote 経路の skip 確認はオフラインテストで (鍵なし環境での実機実行は不要)
uv run pytest tests/test_rewriters.py -q
```

- 成果物 (`results/optimization-2026-12-16/`): `ledger.jsonl`・`summary.json`・`report.md`・`best.json`・`manifest.json`・`coverage.json` に加え、T4 固有の `contrast.json`/`contrast.md` (arm 対照表・distill-vs-naive・日本語差分・skip・G4 headroom) と `g4-decision.json` (G4 判定記録) が自動生成される。
- 実測 (2026-12-16、OS build 25E253、coverage 1.0、snapshot `cf39e80d5a306fee`): anchor Hit@100 1.0 / MRR 0.9 → stub-distill 1.0 / 1.0 (採択) / stub-naive 0.0 (AND 過剰限定で全空) / prf 0.875 (feedback drift 1 件、latency 約 3x)。cost 0.0。実 LLM 効果は未測定 (stub 経路のみ)。
- 注意: T4 manifest の `max_queries_per_topic: 2` は T2 予算の変更ではなく新規 campaign の凍結値 (PRF の feedback+final 2 round 用。全 arm 同一上限)。metric engine は stdlib-fallback で完走し、凍結 ledger の再計算で `ir_measures` 0.4.3 と一致を確認した。
- 禁止: sealed 実行 (`sealed_runs.jsonl` は 1 のまま)、T2 manifest・evaluator・qrels・corpus の変更、`mdutil -E` 等の reindex、volume 外への書込み・探索。

## 10. Robust04 D2D campaign: exhaustive dev search (non-LLM)

The historic 2026-12-20 dev run and consumed held-out one-shot are results of
the earlier four-candidate campaign. They are not the full search, and the
held-out input/artifact must not be opened, recreated, or run again. The old
99-row axial/pairwise matrix is retained as a smoke fixture only.

### One workspace-root interface

The runner accepts the workspace root directly. With no option it uses the
documented local convention `~/Documents/kaseifu-benchmark`; there are no
project-invented `ROBUST04_*` environment variables to set.

```bash
# Count and compiler-validate the Cartesian target without touching private data.
uv run python -m spotlight_lab.robust04_exhaustive --count-only

# Start or resume shard 0. Omit --workspace when using the convention above.
uv run python -m spotlight_lab.robust04_exhaustive \
  --workspace "$HOME/Documents/kaseifu-benchmark"

# For an explicitly partitioned run, invoke each shard serially or under a
# separately reviewed total concurrency budget. Resuming the same shard reads
# its durable checkpoint and aggregate log.
uv run python -m spotlight_lab.robust04_exhaustive \
  --workspace "$HOME/Documents/kaseifu-benchmark" --shard 1 --shards 8
```

The workspace layout is `corpus/`, `datasets/robust04/qrels.robust2004.txt`,
`manifests/d2d-seed42-100.json`, and `runs/`. The runner performs read-only
inventory and containing-volume index checks; verifies qrels/source hashes;
reuses or generates only frozen dev members/qrels; checks their frozen hashes
and scoped 80/80 coverage; and creates an owner-only snapshot-bound IDF cache.
It never generates held-out members/qrels or opens the consumed one-shot file.
The corpus, source manifest, qrels, and Spotlight index are read-only.

### Exhaustive workload and reporting

- The compiler-validated target is 6,345,216,000 strategies with 0 invalid
  values under the campaign `max_queries_per_topic=8` budget. All 404 declared
  axis values are checked against the real compiler (15 source subsets, 2
  extractors, 32 `max_terms`, 255 field subsets, 2 operators, 8 `max_queries`,
  5 match modes, 4 modifiers, 81 local arm/parameter combinations). The
  streaming enumerator uses stable ordinal IDs and direct unranking; it never
  materializes the Cartesian product, and it refuses to enumerate or resume if
  any declared axis value is compiler-rejected or the count no longer matches
  the frozen config. There is no trial or wall-clock cutoff.
- Fixed and excluded dimensions are explicit, not silently dropped:
  `query_mode` is fixed to the compiler default `single` for every enumerated
  strategy; `rewriter=thinkqe` (including its reasoning-provider options) is
  separate issue #9 scope and outside the frozen 81-arm config. Spotlight's
  internal ranking weights are not exposed, so TF-IDF weighting remains term
  selection only and has no engine weight control to enumerate. No-op/alias
  values are still enumerated and counted as distinct valid ordinals:
  `max_queries` 1–8 all compile to one query under `query_mode=single`,
  `match=raw` equals `match=exact` for generated token terms, metadata/dir
  origins emit no terms on flat dev relpaths (including empty-term cases),
  and omitted/partial rewriter parameters normalize to an enumerated explicit
  combination rather than forming a separate strategy.
- Resume state is durable by contiguous shard range. The append-only shard
  ledger (`shard-<id>.aggregate.jsonl`) stores cumulative aggregate checkpoints
  every 100,000 outcomes by default (plus a final shard checkpoint), and
  `shard-<id>.aggregate.checkpoint.json` mirrors the latest checkpoint
  atomically. Each strategy outcome contributes to cumulative shard metrics;
  the ledger stores only cumulative aggregates and the selected best/paired
  aggregate, never per-input or per-strategy result rows. If a crash leaves a
  stale checkpoint file after a durable log append, resume trusts the
  append-only log and repairs the checkpoint; a checkpoint ahead of its log or
  a mismatched shard range is rejected.
- Exact Spotlight result caching stays private in
  `runs/robust04-full-cartesian-dev-v1/query-cache.sqlite3` with owner-only
  permissions. Keys cover corpus/index snapshot, input identity and SHA-256
  fingerprint, exact compiled query bytes, K, scope, path cap, execution
  settings, and rewriter round/phase/feedback state. A cache hit still scores
  the full strategy; only aggregate hit/miss and cache size/row counts are
  reported. Search timeout or adapter failure is surfaced as an explicit
  per-input error: errored inputs are excluded from metric denominators and
  counted under errors/timeouts/exclusions rather than silently scored as
  misses. Verified campaign coverage is attached to every scored outcome.
- The runner preserves a 2-GiB workspace free-space reserve and stops
  resumably before cache/output writes if the reserve would be crossed; this
  is a storage safety guard, not a strategy or wall-clock cutoff. Each shard
  summary reports aggregate-only storage accounting (`storage.checkpoint` and
  `storage.cache` byte/row/checkpoint counts), `checkpoint_every`, per-shard
  progress (`shard_progress`), `completed_total`, and
  `full_search_complete`.
- Complete no-sampling execution plan: pass the read-only inventory/coverage
  gates, enumerate every validated ordinal across contiguous disjoint shard
  ranges (for example `--shards 8`), and run/resume every shard until
  `full_search_complete` is true (all shard checkpoints match the declared
  ranges and `completed_total == validated_total`). The 99-row matrix,
  any subset, and any sampled sweep are not substitutes; no prior
  dedup-rate or throughput benchmark is a prerequisite because aggregate
  cache hit/miss and progress counters are collected during execution. If
  capacity ends before completion, stop and resume later; report the partial
  counts and do not call the search exhaustive.
- Controls remain dev-only, K=100, four input workers, 101 unique scoped paths,
  and the frozen 30-second timeout. Report Hit@1 first, Candidate Hit@K
  (not Recall@K), Hit@100 secondarily, MRR@100, exact denominators, coverage,
  zero-candidate/error/timeout counts, successful-input latency with its
  denominator, and paired aggregate tables. Ties after MRR prefer fewer errors
  and timeouts, then lower successful-input latency.
  Kaseifu condition-A values BM25 0.44, TF-IDF 0.40, Spotlight 0.16, Kaseifu
  Discovery 0.14, and random 0.00 are context only unless cohort, condition,
  information, and index completeness match. The shared-host-index caveat
  remains.
- **Observed status:** the final-code dev run was stopped before its first
  durable strategy checkpoint (0 of 6,345,216,000). The private IDF cache is
  ready and the exact-query cache holds 4,080 rows, but an observed 31-second
  interval grew that cache from 1,764 to 2,889 rows (~36.3 cache entries/s).
  This is not a pure Spotlight query rate: entries are separated by input and
  phase even when raw query bytes match. No exhaustive result or best Hit@1
  metric exists yet. The first checkpoint interval is 100,000 outcomes, so
  resuming currently repeats the uncheckpointed prefix. Do not present the
  99-row smoke fixture as a substitute.
- **Read-only equivalence analysis:** run
  `uv run python -m spotlight_lab.robust04_exhaustive --equivalence-summary`
  for compiler-proven class counts without workspace access or scoring. The
  structural reduction is at most 127,034,882 classes (49.95×); read-only dev
  term grouping measured 12,031,921 exact static classes plus a conservative
  50,135,041 PRF upper bound (62,166,962 total, ~102× fewer). For static
  `none`+`q2d` queries, the current cache creates 1,050,861,120 context entries
  for 709,401,840 exact raw query strings; identical raw results could be shared
  across contexts. The former ~4.4-year runtime estimate is not a strict bound
  and overstates static raw-query work; PRF final-query count and component
  timings remain unmeasured. `src/spotlight_lab/robust04_equivalence.py`
  provides the private SQLite `BundleOutcomeIndex` and
  `group_equivalent_strategies()` primitives, but they are not wired into the
  default scoring loop. The scorer now uses the frozen exhaustive-campaign
  budget (8) for baseline and candidate evaluation while leaving the base
  manifest's budget (1) unchanged. This correction has a regression test; no
  Robust04 scoring was rerun.

## 11. ThinkQE-inspired synthetic evaluation (offline, issue #9)

The ThinkQE-inspired iterative rewriter (`rewriter=thinkqe`) and its mandatory
reasoning layer are covered by an offline, synthetic, aggregate-only
evaluation. It never touches the host corpus, `mdfind`, Spotlight, the network,
sealed splits, or held-out artifacts.

```bash
# Regenerate the aggregate-only synthetic report (deterministic)
uv run python -m spotlight_lab.thinkqe_eval --out-dir results/thinkqe-synthetic-eval-v1

# Targeted tests
uv run pytest -q tests/test_thinkqe.py tests/test_thinkqe_eval.py
uv run pytest -q
```

- Frozen protocol: `configs/thinkqe-synthetic-eval-v1.json` (fixture
  `thinkqe-synthetic-v1`: 6 synthetic topics / 32 docs, seed 20261221; K=10;
  primary Hit@10, secondary Hit@2 and MRR@10; denominator all 6 topics;
  max_queries_per_topic=8; 11 arms and 8 ablations including reasoning on/off).
- The fixture and the in-process deterministic matcher live in
  `src/spotlight_lab/thinkqe_eval.py`. The fake adapter ranks by matched-term
  count then relpath; latency is not measured and no Spotlight ranking claim
  is made.
- Reasoning uses the deterministic `stub-reasoning` provider
  (`real_reasoning=false`, tokens/cost 0). It is never reported as real
  reasoning evidence. The `remote` provider is opt-in only and currently
  raises `LLMUnavailableError` (no approved privacy-safe transport), so the
  optimizer records `discarded` / `llm-unavailable-skip` and reports the arm
  as unmeasured.
- Strategy usage: `{"rewriter": "thinkqe", "rewriter_params": {...}}` with
  `query_mode` omitted defaults to `rewriter-branches` (requires
  `max_queries >= base_branch + expansion_count`). `query_mode=term-chunks` is
  available for `rewriter=none` with `max_queries >= 2`. Unsupported
  combinations and budget excess are rejected by `compiler.validate_strategy`.
- This synthetic evaluation does not authorize held-out evaluation or
  production use and is not a substitute for the exhaustive work in issues
  #7/#8.

## 12. Local reasoning model and focused Robust04 dev evaluation (issue #9)

The `thinkqe` reasoning layer has a privacy-safe `local` provider: an
OpenAI-compatible `/chat/completions` client implemented with stdlib
`urllib.request`. It accepts only loopback URLs (`127.0.0.1`, `localhost`,
`::1`) and rejects any non-loopback endpoint before a request is made. Only
the ID-free bounded thinking request (query terms plus anonymous <=512-char
excerpts) is sent; no relpaths, document IDs, raw retrieval results, or
credentials leave the host. No repository dependency is added.

External local runtime used for the recorded run (not repo dependencies; model
files stay outside the repository and workspace):

```bash
# Example local server (llama.cpp, Metal on Apple Silicon)
llama-server -m "$HOME/.cache/spotlight-lab-models/qwen2.5-1.5b-instruct-q4_k_m.gguf" \
  --host 127.0.0.1 --port 8080 --alias qwen2.5-1.5b-instruct \
  --ctx-size 32768 -np 4 -ngl 99 --no-webui

export SPOTLIGHT_LAB_LOCAL_REASONING_URL=http://127.0.0.1:8080/v1
export SPOTLIGHT_LAB_LOCAL_REASONING_MODEL=qwen2.5-1.5b-instruct
export SPOTLIGHT_LAB_LOCAL_REASONING_MODEL_VERSION=qwen2.5-1.5b-instruct-q4_k_m
export SPOTLIGHT_LAB_LOCAL_REASONING_TIMEOUT_S=90

# Focused dev-only Robust04 evaluation (aggregate-only report in repo)
uv run python -m spotlight_lab.thinkqe_robust04 --workspace "$HOME/Documents/kaseifu-benchmark"
```

- Config: `configs/thinkqe-robust04-dev-v1.json`; runner:
  `src/spotlight_lab/thinkqe_robust04.py`; report:
  `results/thinkqe-robust04-dev-v1/{report.json,report.md}`.
- The protocol verifies the live qrels hash/dev-input hashes/80-input coverage
  and uses a score-free deterministic 20-input subset of the frozen dev split
  for the focused run. The consumed held-out split and its one-shot artifact
  are never opened or rerun. Full-corpus byte-level snapshot re-hashing is not
  repeated (frozen manifest snapshot is used and stated in the report).
- The private runs directory is `runs/thinkqe-robust04-dev-v1/` under the
  authorized workspace; raw query results stay there in a private SQLite cache
  and are never copied into the repository.
- `reasoning_provider=local` records provider/model/version/prompt hash,
  reasoning on/off, token totals and zero cost in privacy-safe aggregate
  provenance. Raw model output and document bodies are not persisted.
- Recorded focused result (2026-12-21, aggregate-only): n=10 deterministic dev
  subset; baseline-none / thinkqe-local / thinkqe-local-reasoning-off all
  0/10 Hit@1, 2/10 Candidate Hit@100, MRR@100 0.0058; prf-single-round 1/10.
  Real local reasoning ran all 30/30 rounds (`malformed_rounds=0`, tokens
  38,331, `real_reasoning=true`); latency mean 97.82s vs baseline 12.11s.
  This is a small focused pilot, not evidence of a general ThinkQE effect; see
  `results/thinkqe-robust04-dev-v1/report.md` and research report §3.11.
- Tests: `tests/test_thinkqe_local.py`, `tests/test_thinkqe_robust04.py` plus
  the existing ThinkQE suites.

## 13. Issue #7 systematic covering design (dev-only, additive)

`configs/optimize-robust04-covering-dev-v1.json`,
`src/spotlight_lab/robust04_covering.py`, and
`src/spotlight_lab/robust04_covering_runner.py` provide an additive,
dev-only systematic expanded search. This is a **declared covering subset**
(3,531 strategies), never the full 6,345,216,000-strategy Cartesian product:
anchors (baseline + historical dev best) + full-domain single-factor sweeps +
complete pairwise coverage over declared domains (all 36 dimension pairs;
`fields` uses 9 meaningful choices for pairwise while all 255 field subsets
remain in single-factor coverage). Higher-order interactions, 246 non-pairwise
field subsets, `query_mode=term-chunks`, `thinkqe`/LLM arms, and Spotlight
internal weights remain explicitly untested.

```bash
# Print exact scope, stage counts, pair coverage, residual list, and resource
# bounds without touching the workspace or Spotlight.
uv run python -m spotlight_lab.robust04_covering_runner --design-summary

# Start or resume the fixed 3,531-strategy dev design in the fresh private
# run directory runs/robust04-covering-dev-v1 (never repo or corpus).
uv run python -m spotlight_lab.robust04_covering_runner \
  --workspace "$HOME/Documents/kaseifu-benchmark"

# Optional explicit sharding; do not run shards concurrently against a loaded
# shared host Spotlight index. Resuming the same shard verifies its run
# fingerprint and continues from the durable contiguous checkpoint.
uv run python -m spotlight_lab.robust04_covering_runner \
  --workspace "$HOME/Documents/kaseifu-benchmark" --shard 0 --shards 2 \
  --checkpoint-every 100
```

- The runner records Hit@1 first **among complete strategies only**
  (`n_scored == 80`, `coverage == 1.0`, `status != "error"`; `scored-with-errors`
  is eligible and ranks below error-free peers via the errors/timeouts
  tie-breakers), then Candidate Hit@K / Hit@100 secondary (exact
  numerators/denominators), then MRR@100, errors/timeouts, and successful-input
  latency. A separate max-Candidate-Hit@100 tracker (`best_hit100`, same
  completeness rule with a Hit@100-first ordering) is reported alongside `best`.
  Outcomes include aggregate paired baseline cross-tabs (candidate-
  only/baseline-only/both/neither, paired delta, exact McNemar p; MRR paired
  delta and wins/ties) and never persist topic/document IDs, paths, terms,
  queries, or raw rankings. Exclusion accounting is aggregate-only
  (`exclusions_by_reason` counts, no per-input rows). `error_strategies` counts
  whole-strategy exceptions only; per-topic adapter errors are the separate
  `errors`/`timeouts` counters. The owner-only SQLite exact-query cache lives under
  the workspace run directory and is keyed by snapshot + exact query bytes +
  scope + path cap + timeout + adapter protocol; every strategy is still
  scored, and identical raw results are reused across inputs/phases.
- Controls stay consistent with the frozen campaign: dev only, K=100, four
  workers, 101 scoped paths, 30-second per-query timeout, `max_queries_per_topic=8`
  applied from this config without changing `datasets/robust04_manifest.json`.
  Runner scoring scales the evaluator latency gate to
  `max_queries_per_topic * query_timeout_s` (8 * 30s = 240s) so summed
  multi-query topic latency is gated with per-query timeout semantics; the
  frozen base manifest and evaluator are unchanged and per-query cache
  keys/timeout behavior is unchanged.
  The benchmark inventory/hash and dev-input checks plus 80/80 scoped coverage
  gate run before scoring. Held-out inputs/artifacts are never opened or rerun.
- Resource bound and measured dry check: 282,480 strategy-input evaluations;
  466,080 worst-case query calls before exact-query cache reuse (667
  no-rewriter, 2,295 PRF x 2 searches, 569 q2d). A no-Spotlight dry enumeration
  of the 667 no-rewriter strategies on the frozen 80 dev inputs produced 52,240
  query calls and 33,041 unique compiled query byte strings (14 empty-source
  strategies issue no searches). At the currently observed ~0.35 new unique
  Spotlight queries/s under loaded host conditions, the no-rewriter subset
  alone is >26 hours before q2d/PRF strategies; plan days for the full 3,531-row
  sweep, not the earlier ~3.57-hour cache-entry estimate.
- The private run artifacts are `runs/robust04-covering-dev-v1/`
  (`query-cache.sqlite3`, `idf-cache.json`, `shard-*` logs/checkpoints/summary,
  all owner-only). Do not copy raw cache contents into the repository or issue;
  the shard summary JSON is aggregate-only and includes the design scope,
  completed/partial status, best strategy, `best_hit100` strategy, and bounded
  comparisons of each leader against 33/80 (historical), 48/80 (60%), 64/80 (80%),
  and the ultimate 80/80 (100% baseline-uplift) dev target. The ultimate dev
  Hit@100 target is 80/80; 48/80 and 64/80 are intermediate milestones
  (exploratory dev targets only; no held-out authorization).
- Safe rerun after the latency-gate/completeness fix (parent handles the live
  workspace; this worktree never touches it): stop the live sweep, keep
  `runs/robust04-covering-dev-v1/query-cache.sqlite3` (cache-key dimensions are
  unchanged, so exact raw results remain reusable; keep `idf-cache.json` while
  the corpus snapshot is unchanged), delete prior-fingerprint
  `shard-*.covering.jsonl` / `shard-*.covering.checkpoint.json` /
  `shard-*.covering.summary.json` (the run fingerprint binds runner code and
  scoring budgets, so old shard aggregates cannot be resumed), then restart the
  runner. Design sequence/counts (3,531), budgets, dev-only/held-out/privacy
  constraints, and the historical reference are unchanged.
- Existing full-cartesian/staged runners, prior campaign results, the consumed
  one-shot held-out artifact, evaluator, qrels, split, and base budgets are
  unchanged. No new dependencies or `pyproject.toml` changes.
