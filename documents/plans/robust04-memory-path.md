# Optimizer memory and output boundary (R04-04)

This note records the synthetic-only implementation and measurements for the
528k-document optimizer path. It does not validate, read, or profile the
protected Robust04 source.

## Implementation

- The optimizer CLI now passes a lazy `CorpusTextStore`. Corpus bodies are read
  on demand for source extraction, feedback, and pseudo-document generation;
  they are not kept in a full-corpus dictionary.
- IDF construction consumes one `(relative path, body)` pair at a time and
  retains only document frequencies plus the current document's unique terms.
  The IDF formula and token/filename candidate rules are unchanged.
- Snapshot hashing retains the existing sorted-relative-path digest semantics
  and hashes file contents in 1 MiB chunks. The optimizer CLI omits per-file
  snapshot metadata.
- Optimizer runs on a non-synthetic manifest persist aggregate metrics only.
  Per-topic queries, rankings, expansions, errors, and split-topic identifiers
  are omitted. Coverage artifacts are aggregate-only, and privacy-safe runs
  refuse to reuse a non-empty output directory. This keeps the legacy
  synthetic-corpus artifact format unchanged.

## Synthetic profile

The IDF path was profiled with a generated iterator of 528,155 synthetic
documents, each using a repeated five-term vocabulary. Under Python 3.13.18,
`tracemalloc` measured **2.999 MiB peak traced allocation** and **17.128 s**
for tokenization and IDF construction. No corpus files or protected data were
read; the benchmark emitted only these aggregate values.

The unit test also streams 20,000 synthetic documents and asserts peak traced
allocation remains below 2,000,000 bytes. Existing mapping-based synthetic
tests continue to exercise the same output behavior.

## Complexity and limits

For $N$ documents, vocabulary size $V$, and largest single document size $L$,
IDF now uses $O(V + L)$ working memory rather than retaining all corpus bodies
and a term set for every document. Runtime is linear in total input text and
token count. There is no vocabulary cap: exact IDF still requires $O(V)$
document-frequency state, and the low-vocabulary synthetic profile does not
estimate a high-cardinality corpus's memory use.

To preserve the frozen sorted snapshot digest, snapshot verification still
sorts and holds the corpus path list, which is $O(N)$ path metadata. It avoids
the previous additional list of per-file dictionaries and does not retain
whole file bodies while hashing. Replacing that remaining path list would
require a different snapshot algorithm or an external sort and is not included.

This is not an end-to-end Robust04 readiness claim. The existing CLI still
loads the member inventory and qrels before optimization, and the coverage
preflight still operates per member. Those campaign-input and coverage paths
need a separate small follow-up before a 528k-document scored campaign; this
change deliberately does not redesign them. No host-dataset profile, index
operation, or retrieval campaign was run.
