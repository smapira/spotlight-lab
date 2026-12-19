---
name: robust04-campaign
description: Validate, run, and correctly report the locally authorized TREC Robust04 benchmark using the existing host corpus and scoped Spotlight queries, including split-aware paired comparisons.
---

# Work with the existing Robust04 data

Use the host corpus already covered by the owner's NIST/TREC agreement. Do not
download another copy, build `~/.ir_datasets`, copy the corpus, or create a new
volume. The selected approach is to read from the existing host corpus and
scope every Spotlight query to that corpus directory.

## Goal and definition of done

The goal is **not merely to make the Robust04 manifest say `ready` or replay a
fixed strategy**. Produce a reproducible, privacy-safe Robust04-derived
evaluation that answers:

> Does non-LLM autonomous search discover a useful Spotlight strategy on the
> Robust04-derived development set, compared with the predeclared deterministic
> baseline under the same candidate and query budgets, and does the frozen
> strategy retain its result on held-out inputs?

For the exhaustive dev search, select by **Hit@1 first**, report Candidate
Hit@K (not conventional Recall@K), and retain Hit@100 as a secondary diagnostic.
Use MRR@100, fewer errors/timeouts, and lower successful-input latency as later
tie-breakers. The already-consumed
held-out result is historical and must not be opened, regenerated, scored, or
rerun. Do not promise an improvement: a valid result may be positive, negative,
or inconclusive. Definition of done for the current dev assignment:

1. The data source, qrels hash, document/topic universe, derivation, and
   topic-level split are verified and frozen in a separate Robust04 campaign.
   Use the existing seed-42 100-input D2D pilot, derive relevance from positive
   qrels topics, and keep co-occurring topic components together across splits.
2. Scoped Spotlight controls pass, and every eligible input has the required
   indexed/search coverage. Otherwise stop before scoring and report the
   campaign as unscored.
3. The predeclared baseline and frozen candidate are compared on dev without
   changing the evaluator, labels, corpus, or budget.
4. Stream every compiler-validated non-LLM strategy through dev scoring, with
   stable ordinal IDs, exact-result caching, and durable resumable shard
   checkpoints. No trial or time cap may silently truncate the target.
5. A report states the comparison and uncertainty, data/index scope, failures,
   and limitations using aggregate-only information. The conclusion explicitly
   says whether the synthetic-corpus result generalized, did not generalize, or
   could not be determined.

The terminal outcome is an evidence-based recommendation on whether to retain
the fallback-validated strategy for Robust04-derived use—not automatic
production approval. The campaign uses deterministic local code and Spotlight;
LLM rewriting is not part of this goal.

## Split-aware comparison and reporting

- **Dev and held-out answer different questions.** Dev is used to compare and
  select strategies, so its selected best score is selection-optimistic.
  Held-out inputs are topic-disjoint and stay unused until the strategy and
  protocol are frozen. Do not describe a difference between the dev and
  held-out aggregate rates as a measured decline on the same inputs.
- Report binary hit outcomes with both the numerator/denominator and the rate
  (`hits / evaluated inputs`), plus the percentage-point difference. Hit@K is
  already a proportion; do not log-transform hit counts or rates. Different
  denominators affect uncertainty: one hit is 1.25 percentage points at n=80
  and 5 points at n=20.
- Compare baseline and candidate **within the same split**, pairing outcomes
  for each input. For Hit@K and Hit@1, retain only aggregate counts for
  candidate-only hits, baseline-only hits, both-hit, neither-hit, paired
  difference, and exact two-sided McNemar p-value. For MRR@K, report the
  per-input paired mean difference and candidate-better/baseline-better/tie
  counts. Missing or unscored inputs are excluded and counted, never treated
  as misses.
- Keep every report privacy-safe: persist aggregate cross-tabs only, never
  topic/document IDs, per-input rows, rankings, or qrels. The current scorer
  emits these aggregates for future authorized held-out runs. The existing
  one-shot artifact predates paired output and must not be edited or rerun.
- The Kaseifu README's historical Hit@1 values (TF-IDF 0.40, BM25 0.44) are
  aspirational numerical references, not same-condition controls. The current
  current exhaustive Robust04 D2D search uses Hit@1 as its primary metric and
  reports Candidate Hit@K and Hit@100 secondarily;
  baseline and selected candidate each scored 0/80 on dev and 0/20 on held-out.
  Do not claim that a value near a reference on another benchmark establishes
  equivalent performance.
- The historical four-strategy grid and the 99-row axial/pairwise matrix are
  not the exhaustive completion target. The full declared product is 15 source
  subsets × 2 extractors × 32 `max_terms` × 255 nonempty field subsets × 2
  operators × 8 `max_queries` × 5 match modes × 4 modifiers × 81 valid local
  rewriter arm/parameter combinations. Validate domains with the compiler and
  campaign budget; stream the product instead of materializing it. No-op/alias
  values (`max_queries` 1–8 under single query mode, raw/exact match, empty
  metadata/dir sources) are enumerated and counted, not dropped; fixed or
  separate dimensions (`query_mode=single`, `rewriter=thinkqe` from issue #9,
  and Spotlight's unexposed ranking weights) are listed explicitly.
- TF-IDF weights rank extracted terms only; no term, field, or ranking weights
  are passed to Spotlight, whose internal ranking weights are not exposed.

## Data locations and handling

- Workspace root: `--workspace <root>`; default
  `~/Documents/kaseifu-benchmark`
- Corpus: `<workspace>/corpus`
- qrels: `<workspace>/datasets/robust04/qrels.robust2004.txt`
- D2D source manifest: `<workspace>/manifests/d2d-seed42-100.json`
- Project manifest: `datasets/robust04_manifest.json`
- Preparation entry point: `datasets/prepare_robust04.py`

Treat the host corpus, qrels, manifests, VM images, and runs as read-only source
material. Do not alter, move, delete, clean up, or stage them. Do not use
hardlinks. Never copy restricted data into the repository or GitHub. Do not
print or commit document IDs, document text, qrels rows, candidate lists, or
raw result logs; reports and committed manifests may contain only approved
aggregate counts, hashes, configuration, and metrics. Avoid listing the corpus
directory: it contains hundreds of thousands of entries. The large
`corpus-ingest-manifest.json` must not be dumped or loaded wholesale merely to
inspect it; stream only the fields needed and emit aggregate output.

The owner confirmed that the NIST agreement is already obtained. Do not ask for
another agreement or download. Do not use the stopped `spotlight-test` VM or
attach either VM image unless the owner changes the selected approach.

## Read-only preflight

Recheck the following when starting work; prior observations can become stale:

1. Confirm the corpus and qrels paths exist without enumerating filenames.
2. Verify the qrels SHA-256 against the expected
   `f8f2c972d3c710d85daa7ead02daf4ffe2bbe3647c9f3904500182f43ddbf4c3`.
   Stop on mismatch.
3. Count corpus files and qrels/topics in memory, emitting counts only.
   The official source inventory has 250 topics, while the authorized qrels
   label 249; the D2D source metadata records one topic missing from qrels, and
   the full D2D manifest's positive-topic union matches all 249 qrels topics.
   The campaign scoring universe is therefore the 249 qrels-labeled topics;
   exclude the one unscorable topic and never impute it as nonrelevant.
4. Scope all search commands as
   `mdfind -onlyin "<workspace>/corpus" ...`.
   Never use an unscoped search. The last preflight found 528,155 `.txt` files
   and 528,155 scoped `public.plain-text` results; repeat the count and test
   body-search positive controls before claiming content coverage.
5. The host volume's index was enabled at the last check, but the corpus
   directory itself returned an unknown state when passed to `mdutil`. Check
   only the containing volume status. Never run `mdutil -i on`, `mdutil -E`,
   `mdimport`, or any other indexing/reindex operation.

The shared host Spotlight index is not an isolated volume. `mdfind -onlyin`
scopes returned results to the corpus, but does not make the index independent.
Record this limitation in the Robust04 campaign manifest and report; do not
claim isolated-index results. If scoped controls fail or coverage is incomplete,
stop and record the campaign as unscored. Do not repair indexing or switch to a
new volume without explicit owner direction.

## Manifest and preparation implementation

`datasets/prepare_robust04.py` performs read-only aggregate inventory
verification. `datasets/generate_d2d_pilot.py` derives private runtime inputs
from the seed-42 pilot manifest and qrels. Keep ID-bearing member and qrels
files outside both the repository and source tree. The generator must:

- checks the exact qrels hash and expected corpus count;
- counts topics and judgments without printing IDs or rows;
- validates the 249-labeled / 1-unscorable topic policy and source manifest;
- derives each input's ground truth from nonzero qrels judgments for its
  positive topics, removes the source itself, and does not trust stored
  `ground_truth_doc_ids` lists when they are incomplete;
- verifies source paths stay within the authorized host workspace;
- records corpus/qrels versions, hashes, split definition, and the shared-index
  caveat in a new Robust04 campaign manifest;
- keeps the Robust04 campaign separate from `benchmark-fallback-v1`; and
- never copies restricted material or stores raw retrieval outputs in the repo.

The source-level topic discrepancy has been resolved by the explicit scoring
policy above. Do not mark the campaign ready until the D2D split and full
eligible-input coverage both pass. Use a new output directory for aggregate
campaign artifacts; do not overwrite fallback results, sealed records, or
existing Kaseifu manifests.

Run the full search with
`uv run python -m spotlight_lab.robust04_exhaustive --workspace <root>`.
If omitted, the documented Kaseifu workspace convention is used. The runner
preflights and generates only dev inputs, creates/reuses a snapshot-bound
owner-only IDF cache, and keeps the query cache and checkpoints under the
workspace's `runs/`. There are no `ROBUST04_*` environment variables to set.
Use four per-input workers, 101 scoped paths, and the frozen 30-second timeout.
Search latency is time to the capped number of unique in-root results, not time
to enumerate every match. Spotlight results, input IDs, query terms, and raw
rankings remain private. Each strategy outcome contributes to durable
cumulative shard aggregates; the append-only ledger stores checkpoint
summaries and the selected best/paired aggregate, never per-input or
per-strategy result rows.

## Safe execution order

1. Run read-only source, checksum, count, and scoped Spotlight-control checks.
2. Validate the inventory and build private D2D inputs/split with synthetic
   tests covering privacy and topic separation.
3. Confirm the adapter can use the existing corpus root without writing there;
   persist only privacy-safe aggregate results.
4. Generate/verify only private dev artifacts and a compatible IDF cache.
5. Run/resume each requested full-search shard; verify the shard union and
   completed count against the compiler-validated total (`full_search_complete`
   and `completed_total`). Never present a partial run or the 99-row matrix as
   exhaustive completion.
6. Report counts, metrics, cache totals, limitations, and coverage. Never
   access the consumed held-out data or one-shot artifact.

Stop on hash mismatch, unexpected source changes, partial indexing, attempted
source writes, or any output that could expose restricted data. Do not infer
owner approval for a future sealed run or a change in data-handling policy from
approval to use the existing corpus.
