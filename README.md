# Spotlight Lab

**Autonomous Black-Box Retrieval Optimization for macOS Spotlight**

An independent research project for characterizing Spotlight's observable retrieval behavior and automatically optimizing the information and queries supplied to it.

Status: Implemented through Phase 5 (T0–T5) on the fallback synthetic benchmark. The harness below is implemented and exercised end to end (probe → benchmark → optimize → contrast → sealed final evaluation → validated export). The authorized Robust04 corpus is also available under the owner's NIST agreement, and its separate non-LLM D2D campaign (100-input pilot: 80 dev / 20 held-out) was run once. On dev (n=80), baseline/candidate Hit@100 was 0.10/0.4125; on the separate held-out split (n=20), it was 0.20/0.25. These are split-specific rates, not a paired dev-to-test decline; the held-out within-split gain was one input and does not establish generalization. Real-LLM rewriting remains unmeasured (stub path only), and DSPy/MIPRO was declined (G4 not met). See [documents/research-report.md](documents/research-report.md) for the full report and [documents/setup.md](documents/setup.md) for reproduction steps.

## 1. Motivation

macOS Spotlight provides an existing, OS-maintained index of local files. Its query interface exposes searchable metadata and text attributes, but the exact internal ranking algorithm is not publicly established by the documentation cited here.

In the Kaseifu project's 100-input TREC Robust04-derived pilot (condition A), BM25 achieved Hit@1 of 44%, TF-IDF 40%, Spotlight 16%, and Kaseifu Discovery 14%. These are historical end-to-end results, not controlled comparisons of ranking algorithms: information sources differ, and the Spotlight index in condition A was incomplete.

This project investigates whether better input selection and query construction can improve Spotlight retrieval without replacing its index or modifying its implementation.

Kaseifu is one downstream application, not the research target. The longer-term motivation is AI-assisted context-aware action recommendation and reduced human cognitive workload. Retrieval quality alone does not establish either action accuracy or cognitive-load reduction.

- Kaseifu: https://github.com/routeflags/kaseifu

## 2. Research Questions

- RQ1: Which observable file attributes and query operators affect candidate retrieval, ranking, and latency?
- RQ2: Which input features (filename, text, metadata, extracted terms, contextual information) and query-generation strategies maximize relevant candidate coverage under a fixed retrieval budget?
- RQ3: Can autonomous experimentation discover strategies that outperform fixed, non-LLM baselines on unseen documents?
- RQ4: Do the improvements generalize across languages, file formats, directory layouts, and macOS versions?

The project seeks an empirical model of observable behavior, not a claim to reconstruct Apple's exact proprietary algorithm. Different internal implementations may produce indistinguishable observations.

## 3. Research Methods

| Method | Role | Adoption |
| --- | --- | --- |
| Controlled experiments / factorial design | Isolate the effects of attributes, operators and interactions using synthetic fixtures | Implemented and exercised in T1 |
| Karpathy autoresearch | Agent proposes changes, runs fixed evaluation, records evidence and retains improvements | Implemented as a constrained T3 workflow; engineering pattern, not a peer-reviewed retrieval method |
| Rewrite–Retrieve–Read (Ma et al., 2023) | Decouple query construction from a frozen retrieval engine | Architectural principle reflected in the strategy/compiler/adapter/evaluator boundaries |
| TF-IDF term selection | Deterministic query-generation baseline using training-corpus statistics | Implemented in T2 baselines and T3 strategy search |
| Pseudo-relevance feedback (RM3-inspired) | Expand queries using terms extracted from initial results | Implemented and contrasted in T4; adapted method, not a claim of exact RM3 equivalence |
| Query2doc (Wang et al., 2023) | Generate context or pseudo-document text and derive Spotlight-compatible search terms | T4 stub path implemented and tested; real-LLM effectiveness has not been measured |
| ThinkQE (Lei et al., 2025) | Iterative query expansion with a thinking -> expansion reasoning phase, feedback rounds, redundancy filter, accumulation and base retention | T5 (`issue #9`): implemented as the `thinkqe` rewriter with a mandatory reasoning layer (`stub` deterministic offline heuristic; `local` loopback-only OpenAI-compatible real model with privacy-safe transport; `remote` opt-in placeholder skipped cleanly and unmeasured). Synthetic offline evaluation and a focused Robust04 dev evaluation with a local model are recorded; held-out remains untouched |
| DSPy MIPRO | Optimize prompts and examples using an external retrieval metric | Not implemented: conditional G4 was not met, so adoption was deferred |

The default research loop uses deterministic evaluation. The agent proposes hypotheses; it does not grade its own experiments. Training a new language model is out of scope for the MVP.

## 4. Architecture

```mermaid
flowchart TD
    D[Versioned corpus and development labels] --> E[Fixed evaluator]
    H[Research agent] --> S[Candidate strategy JSON]
    S --> V[Schema validator and query compiler]
    V --> M[Spotlight adapter]
    M --> E
    E --> L[Trial ledger and diagnostics]
    L --> H
    L --> B[Accepted strategy]
    B --> T[Sealed test evaluation]
    B --> K[Downstream consumers including Kaseifu]
```

Separate the system into two components:

- **Probe:** controlled black-box experiments to characterize Spotlight behavior.
- **Optimizer:** search over query-generation strategies using a fixed objective and reproducible experiments.

The optimizer may change strategy parameters and, in later phases, rewriter prompts. It must not change the corpus, ground truth, evaluator, search budget, or test split during a campaign.

## 5. Phase 1A — Black-Box Probing

Create an isolated Spotlight-indexed volume containing synthetic files. Vary one feature at a time, then run small factorial experiments to identify interactions.

| Probe | Controlled variables | Observations |
| --- | --- | --- |
| Attribute availability | filename, title, keywords, text, content type | Whether each attribute is indexed and searchable |
| Match semantics | exact match, wildcard, case/diacritic modifiers | Returned document sets |
| Boolean composition | AND, OR, grouped expressions | Coverage and candidate count |
| Text behavior | word frequency, document length, rare words | Result sets and exposed ordering |
| Context | folder layout, timestamps, format, language | Changes in matching and ordering |
| Index stability | ingestion delay, repeated queries, reindexing | Coverage, reproducibility, latency |

Use `mdls` to inspect available attributes, `mdfind -onlyin` for scoped CLI queries, and optionally an adapter using public metadata query APIs. Record which interface was used. Do not assume CLI output order is identical to Finder UI ranking or that an API exposes a relevance score. Treat result order as observed behavior only.

Example probe (illustrative; validate against the installed macOS version):

```bash
mdls /Volumes/SpotlightLab/corpus/example.txt
mdfind -onlyin /Volumes/SpotlightLab/corpus \
  'kMDItemTextContent == "*invoice*"cd'
```

Use synthetic fixtures to isolate properties and record expected membership independently of Spotlight. Verify indexing coverage before running scored experiments.

## 6. Phase 1B — Autonomous Optimization

A strategy is structured configuration, not unrestricted shell code. The initial search space includes source features, term extraction, term count, attributes, boolean operators, query count and candidate fusion.

Example strategy A:

```json
{
  "source": ["filename"],
  "extractor": "tokens",
  "max_terms": 3,
  "fields": ["kMDItemFSName"],
  "operator": "OR",
  "max_queries": 1
}
```

Example strategy A′:

```json
{
  "source": ["filename", "body"],
  "extractor": "tfidf",
  "max_terms": 5,
  "fields": ["kMDItemFSName", "kMDItemTextContent"],
  "operator": "OR",
  "max_queries": 1
}
```

These are hypothetical strategies, not validated improvements. Actual probe experiments should isolate changes before testing combinations. The compiler constructs escaped, schema-validated Spotlight expressions from the chosen strategy; the agent cannot inject shell commands.

### How A becomes A′

1. Run A on the development corpus and retain per-input results and timings.
2. Categorize misses using observed evidence: absent index attributes, empty result sets, overly restrictive predicates, excessive matches, or relevant results outside the candidate budget.
3. Supply the strategy, metrics, and bounded diagnostics to the research agent. The agent proposes one structured mutation and an explicit hypothesis.
4. Validate the mutation, execute it under the same budget, and compute the metric from ground truth.
5. Retain the candidate if its development objective improves reproducibly and constraints pass; otherwise record the rejection. Periodically explore alternative strategies instead of only mutating the incumbent.
6. Repeat until the configured trial, time, or API-cost budget is exhausted.

```python
# Pseudocode; not an implemented API.
best = baseline_strategy
best_result = evaluate_dev(best)
for trial in range(max_trials):
    proposal = propose(best, ledger, allowed_search_space)
    if not validate(proposal) or already_tested(proposal):
        continue
    result = evaluate_dev(proposal.strategy)
    accepted = passes_constraints(result) and better(result, best_result)
    ledger.record(proposal, result, accepted)
    if accepted:
        best, best_result = proposal.strategy, result
    if budget_exhausted():
        break
freeze(best)
# Run sealed test only in a separate final evaluation command.
```

The first optimizer must also support deterministic grid/random search over the same space and trial budget, so the value of the LLM proposer can be measured rather than assumed.

The agent receives development diagnostics only, never sealed test labels. Development labels are not available to the per-document production query generator. Failure analyses may inform global strategy development but must not become document-specific lookup tables.

## 7. Evaluation Protocol

### Datasets

- Synthetic probe corpus: controlled attribute and operator experiments.
- TREC Robust04-derived document-to-document relevance: comparable to the Kaseifu benchmark; reuse or reproduce its documented derivation and split by topic to reduce leakage. Respect corpus and qrels distribution terms; store preparation scripts and manifests, not restricted data.
- Separate multilingual and mixed-format fixtures: assess Japanese and other languages not covered by the English TREC corpus.

Maintain disjoint development and sealed test sets. Freeze the candidate budget, query budget, timeout, corpus snapshot, relevance judgments, seed, query adapter and ordering/fusion rules per campaign. Exclude the input document from its own result set. Treat missing or unjudged labels according to a declared policy; report judgment coverage rather than treating every unjudged document as irrelevant.

### Metrics

Primary: Hit@100, the fraction of eligible inputs for which at least one known relevant document occurs in the first 100 unique candidates (K is configurable but fixed per campaign). For multiple queries, apply the same predetermined deduplication/fusion policy and total candidate budget.

Secondary: Hit@1, Hit@10, Recall@K, MRR@K, empty-result rate, index coverage, p50/p95 latency, query count and LLM cost.

Hit@K is not Recall@K: the former checks for at least one relevant item, while the latter measures the fraction of known relevant items retrieved. If a downstream ranker only reorders the fixed candidate set, its Hit@1 cannot exceed candidate Hit@K.

### Objective and acceptance

Maximize development Hit@100 subject to fixed candidate, query, latency and cost budgets. Use MRR@100 as a predefined tie-breaker, then lower latency. Keep the original baseline even if it is beaten. Repeat trials with unstable results, and record confidence intervals or paired uncertainty estimates on held-out data. Do not repeatedly tune against the test set.

Compare native Spotlight queries, deterministic query generators, random/grid optimization and LLM-proposed optimization. Use BM25 and TF-IDF as external reference retrievers and explicitly report differences in information availability, indexing and computation. No assumption that Spotlight should match BM25 under all conditions.

## 8. Repository Layout (implemented)

```text
spotlight-lab/
├── README.md
├── program.md               # Agent research rules and stopping criteria
├── pyproject.toml           # Core stdlib-only; eval/dev layered via uv
├── uv.lock                  # Reproduction ground truth (committed)
├── .python-version          # 3.12 (uv-managed)
├── configs/                 # Frozen campaign configs and strategy schemas
├── src/spotlight_lab/
│   ├── __init__.py             # Package marker
│   ├── cli.py                # spotlight-lab entry point
│   ├── doctor.py             # Environment diagnosis
│   ├── probe.py              # Controlled experiments (+ fixtures.py)
│   ├── spotlight.py          # Read-only search adapter
│   ├── compiler.py           # Structured strategies to query expressions
│   ├── features.py           # Filename, text and metadata extraction
│   ├── evaluator.py          # Fixed metrics and constraints
│   ├── reference.py          # Stdlib BM25/TF-IDF external references
│   ├── benchmark.py          # Fallback benchmark campaigns + sealed guard
│   ├── report.py             # Fixed-shape campaign reports
│   ├── ledger.py             # Append-only trial ledger
│   ├── optimizer.py          # Trial orchestration and baseline optimizers
│   ├── proposer.py           # Optional local/remote LLM proposer (+ stub)
│   ├── rewriters.py          # PRF/query2doc-inspired expansion (Phase 4)
│   ├── reasoning.py          # ThinkQE-inspired two-phase reasoning layer (T5)
│   ├── thinkqe_eval.py       # Synthetic offline ThinkQE-inspired evaluation (T5)
│   ├── thinkqe_robust04.py   # Focused Robust04 dev ThinkQE local-reasoning evaluation (T5)
│   ├── robust04_heldout.py   # Privacy-safe one-shot Robust04 held-out scorer
│   └── contrast.py           # Arm-contrast tables (Phase 4)
├── datasets/                # Preparation scripts, manifests, synthetic fixtures
├── strategies/              # Versioned accepted and rejected strategies (+ validated export)
├── experiments/             # Probe definitions and campaign manifests
├── results/                 # Trial summaries, diagnostics and reports
├── tests/                   # Offline-first unit/integration tests
└── documents/               # Design, research, planning and setup docs
```

Python is proposed for the research harness because of its scientific tooling. A stable strategy schema and JSON interface keep it independent of the Rust-based Kaseifu implementation. The validated strategy can later be ported to Rust or exposed through a library without a Python runtime dependency. The frozen export is [`strategies/validated-fallback-2026-12-16.json`](strategies/validated-fallback-2026-12-16.json) with its handoff memo at [`documents/validated-strategy.md`](documents/validated-strategy.md).

### CLI (implemented)

```bash
spotlight-lab doctor [--volume /Volumes/SpotlightLab] [--format json|text]
spotlight-lab probe {make-fixtures,coverage,run,list} [--root ...] [--repeats 10] [--out-dir ...]
spotlight-lab benchmark {make-corpus,coverage,run,report} [--split dev|test] [--strategy ...] [--out-dir ...]
spotlight-lab optimize [--config ...] [--strategy ...] [--proposer stub|random|grid|remote] [--out-dir ...] [--trials N]
spotlight-lab robust04-heldout --qrels ... --members ... --root ... --manifest ... --baseline ... --best ... [--idf-cache ...]
```

Run `spotlight-lab <command> --help` for the exact arguments. Sealed fallback evaluation uses `benchmark run --split test` (there is no separate `evaluate` command); reuse is refused by the sealed guard without an explicit recorded reason. The separate Robust04 held-out scorer writes only an aggregate one-shot result and refuses a repeat. See §9 and [`documents/setup.md`](documents/setup.md).

## 9. Reproducibility and Agent Boundaries

Every trial records strategy hash, parent trial, hypothesis, dataset and split hashes, OS build, index coverage, query adapter, generated queries, retrieval outputs or privacy-safe references, metrics, latency, model/version, prompt hash, token usage, cost, decision and failure reason.

Use an isolated research corpus and read-only search operations. Never allow automatic reindexing or file changes outside the explicitly designated research volume. Do not transmit personal file contents, full paths, credentials or private metadata to a remote LLM by default. Use local models or public/synthetic research data for agent diagnostics. The evaluator and sealed labels are outside agent write scope. Apply explicit API and time limits and record failed trials as well as successful ones.

## 10. Implementation status

The historical phase labels in early design notes differ from the task IDs used during implementation. Current status follows T0–T5 in [`documents/plans/implementation-plan.md`](documents/plans/implementation-plan.md), with the Robust04 D2D work tracked in [`documents/plans/robust04-autonomous-optimization.md`](documents/plans/robust04-autonomous-optimization.md):

- **T0 — Environment and CLI:** implemented (Python/uv setup and `doctor`).
- **T1 — Spotlight probe:** implemented and run on the isolated synthetic volume; observations and limits are recorded.
- **T2 — Benchmark:** evaluator, baselines and fallback synthetic campaign implemented and run. The original T2 campaign used the fallback because Robust04 was not then available. Its separate Robust04 inventory, 249-topic policy, seed-42 D2D derivation, topic-connected 80/20 split and 100/100 scoped coverage are verified in `datasets/robust04_manifest.json`; the Robust04 D2D campaign is recorded in §3.6 of the research report.
- **T3 — Research loop:** strategy validation, ledger, grid/random/stub search implemented and run on the fallback dev data and on the Robust04 D2D dev split (same 4-strategy space and budget; no LLM). Robust04 held-out one-shot results are in `results/robust04-heldout/one-shot.json`; no generalized superiority is claimed.
- **T4 — Optimization contrasts:** PRF- and Query2doc-inspired comparisons implemented and run with the available stub path. DSPy/MIPRO was not implemented because its G4 entry condition was not met.
- **T5 — Report and export:** report, validated fallback strategy export and final sealed evaluation implemented and recorded. The ThinkQE-inspired iterative rewriter (`thinkqe`) and mandatory reasoning layer (`issue #9`) were added afterwards as a backward-compatible v1 extension with a synthetic offline evaluation (`results/thinkqe-synthetic-eval-v1/`, `documents/plans/thinkqe-iterative-expansion.md`). A loopback-only local reasoning provider and a focused Robust04 dev evaluation (`results/thinkqe-robust04-dev-v1/`) were then added with owner authorization; the consumed held-out split was not accessed.

**Not completed or not claimed:** full-corpus Robust04 evaluation beyond the 100-input D2D pilot, measured real-LLM rewriting, DSPy/MIPRO optimization, and downstream destination-recommendation or cognitive-load evaluation. These are data-scope, evidence, conditional-scope, or out-of-scope limitations—not missing implementation of the completed T0–T5 harness.

Measured gains are reported only for the measured conditions in [`documents/research-report.md`](documents/research-report.md) (fallback synthetic corpus, n=4 sealed topics; Robust04 D2D 80 dev / 20 held-out inputs). The Robust04 dev best was selected on dev; the held-out split is a different sample. The historical one-shot artifact lacks the full paired outcome table; the within-held-out Hit@100 difference was +1/20 (exact two-sided McNemar p=1). No general superiority is claimed.

## References

1. Karpathy, A. (2026). [autoresearch](https://github.com/karpathy/autoresearch/blob/master/README.md) and [program.md](https://github.com/karpathy/autoresearch/blob/master/program.md). Open-source autonomous experimentation workflow.
2. Ma, X. et al. (2023). [Query Rewriting in Retrieval-Augmented Large Language Models](https://aclanthology.org/2023.emnlp-main.322/). EMNLP, 5303–5315. DOI: 10.18653/v1/2023.emnlp-main.322.
3. Wang, L. et al. (2023). [Query2doc: Query Expansion with Large Language Models](https://aclanthology.org/2023.emnlp-main.585/). EMNLP.
4. Opsahl-Ong, K. et al. (2024). [Optimizing Instructions and Demonstrations for Multi-Stage Language Model Programs](https://arxiv.org/abs/2406.11695). See [DSPy MIPROv2 implementation](https://dspy.ai/api/optimizers/MIPROv2/).
5. Apple. [File Metadata Query Expression Syntax](https://developer.apple.com/library/archive/documentation/Carbon/Conceptual/SpotlightQuery/Concepts/QueryFormat.html). Public query syntax, not a specification of internal ranking.
6. [Kaseifu](https://github.com/routeflags/kaseifu). Downstream application and historical benchmark context.

## License

Proposed: MIT for original project code. Third-party code, models and datasets retain their own licenses and access conditions. Confirm compatibility before incorporating implementations or redistributing data.
