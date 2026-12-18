---
name: robust04-campaign
description: Validate and run the locally authorized TREC Robust04 benchmark using the existing host corpus and scoped Spotlight queries. Use when preparing the Robust04 manifest, implementing its validator, or running its separate benchmark campaign.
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

Use the project's frozen primary metric (Hit@100), with MRR@100 as the
predeclared tie-breaker. Do not promise an improvement: a valid result may be
positive, negative, or inconclusive. Definition of done:

1. The data source, qrels hash, document/topic universe, derivation, and
   topic-level split are verified and frozen in a separate Robust04 campaign.
   Use the existing seed-42 100-input D2D pilot, derive relevance from positive
   qrels topics, and keep co-occurring topic components together across splits.
2. Scoped Spotlight controls pass, and every eligible input has the required
   indexed/search coverage. Otherwise stop before scoring and report the
   campaign as unscored.
3. The predeclared baseline and frozen candidate are compared on dev without
   changing the evaluator, labels, corpus, or budget.
4. After the protocol and candidate are fixed, a single held-out evaluation is
   run only when separately authorized. Do not tune from held-out results.
5. A report states the comparison and uncertainty, data/index scope, failures,
   and limitations using aggregate-only information. The conclusion explicitly
   says whether the synthetic-corpus result generalized, did not generalize, or
   could not be determined.

The terminal outcome is an evidence-based recommendation on whether to retain
the fallback-validated strategy for Robust04-derived use—not automatic
production approval. The campaign uses deterministic local code and Spotlight;
LLM rewriting is not part of this goal.

## Data locations and handling

- Corpus: `$ROBUST04_CORPUS`
- qrels: `$ROBUST04_QRELS`
- D2D source manifest: `$ROBUST04_MANIFESTS/d2d-seed42-100.json`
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
   `mdfind -onlyin "$ROBUST04_CORPUS" ...`.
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

For dev optimization, use a separate fresh `--out-dir` for each proposer
(`grid`, `random`, and `stub`). A shared global IDF cache can avoid rebuilding
document frequencies for each proposer: pass the same `--idf-cache` path to
each run, outside both the repository and corpus. The cache contains
body-derived terms, is restricted data, and must remain owner-only; never
commit, print, or place it in the corpus. A cache is valid only for the exact
corpus snapshot and IDF algorithm version that created it. Topic query
concurrency defaults to one and may be bounded with the campaign's
`max_search_workers`.
That worker cap is per optimizer process; run the proposer commands
sequentially unless an explicitly reviewed total concurrency budget allows
multiple processes.
The current Robust04 config freezes four workers, and held-out reads the same
worker count from the manifest so latency comparisons use the same contention
policy.
The held-out scorer must load this same dev cache without rebuilding it.
Robust04 dev and held-out searches cap parsing to the manifest's
`max_search_paths` unique scoped paths per query (expected `k+1`), preserving
Spotlight's observed order; the general Spotlight adapter remains unbounded by
default. With this cap, measured search latency is time to the capped number
of unique in-root results (top-k latency), not time to enumerate every match;
compare latency only under the same cap and worker policy.
The Robust04 optimizer config reads private paths from
`ROBUST04_CORPUS`, `ROBUST04_D2D_MEMBERS_DEV`, `ROBUST04_D2D_QRELS_DEV`, and
`ROBUST04_IDF_CACHE`; keep their values in the process environment, not in
committed config.

## Safe execution order

1. Run read-only source, checksum, count, and scoped Spotlight-control checks.
2. Validate the inventory and build private D2D inputs/split with synthetic
   tests covering privacy and topic separation.
3. Confirm the adapter can use the existing corpus root without writing there;
   persist only privacy-safe aggregate results.
4. Build/reuse one private IDF cache for the verified corpus snapshot, then run
   grid, seeded-random, and deterministic stub with the same frozen budgets
   and distinct fresh output directories.
5. Run the held-out comparison once using the privacy-safe scorer only after
   the protocol and one-shot test authorization are explicit.
6. Report counts, hashes, metrics, limitations, and whether coverage passed.

Stop on hash mismatch, unexpected source changes, partial indexing, attempted
source writes, or any output that could expose restricted data. Do not infer
owner approval for a future sealed run or a change in data-handling policy from
approval to use the existing corpus.
