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

The goal is **not merely to make the Robust04 manifest say `ready`**. Produce a
reproducible, privacy-safe Robust04-derived evaluation that answers:

> Does the fixed Spotlight strategy validated on the synthetic fallback retain
> its retrieval effectiveness on the authorized Robust04-derived
> document-to-document task, compared with the predeclared deterministic
> baseline, under the same candidate and query budgets?

Use the project's frozen primary metric (Hit@100), with MRR@100 as the
predeclared tie-breaker. Do not promise an improvement: a valid result may be
positive, negative, or inconclusive. Definition of done:

1. The data source, qrels hash, document/topic universe, derivation, and
   topic-level split are verified and frozen in a separate Robust04 campaign.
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
- Related manifests: `$ROBUST04_MANIFESTS`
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
   The supplied inventory says 528,155 documents and 249 topics, while the
   project manifest currently expects 250 topics. Do not silently change this:
   resolve what the topic universe means from authorized metadata, record the
   discrepancy, and stop scored campaign preparation until resolved.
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

`datasets/prepare_robust04.py` currently performs only a local presence check;
do not treat its `ready` status as data validation. Replace or extend it with
read-only verification that:

- checks the exact qrels hash and expected corpus count;
- counts topics and judgments without printing IDs or rows;
- verifies source paths stay within the authorized host workspace;
- records corpus/qrels versions, hashes, split definition, and the shared-index
  caveat in a new Robust04 campaign manifest;
- keeps the Robust04 campaign separate from `benchmark-fallback-v1`; and
- never copies restricted material or stores raw retrieval outputs in the repo.

Do not mark the manifest ready until all checks pass and the 249-versus-250
topic discrepancy is resolved. Use a new output directory for campaign
artifacts; do not overwrite fallback results, sealed records, or existing
Kaseifu manifests.

## Safe execution order

1. Run read-only source, checksum, count, and scoped Spotlight-control checks.
2. Implement and test the manifest validator using aggregate-only output.
3. Resolve the topic universe and freeze a separate dev/test split by topic.
4. Confirm the adapter can use the existing corpus root without writing there;
   persist only privacy-safe aggregate results.
5. Run the Robust04 dev campaign in a new results directory. Do not run sealed
   evaluation until its protocol and one-shot test authorization are explicit.
6. Report counts, hashes, metrics, limitations, and whether coverage passed.

Stop on hash mismatch, unexpected source changes, unresolved topic counts,
partial indexing, attempted source writes, or any output that could expose
restricted data. Do not infer owner approval for a sealed run or a change in
data-handling policy from approval to use the existing corpus.
