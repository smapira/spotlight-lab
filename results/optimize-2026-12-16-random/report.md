# Optimize report: optimize-fallback-2026-12-16 (random)

date: 2026-12-16 / corpus snapshot cf39e80d5a306fee / coverage 1.0000 / os_build 25E253

## Best (dev, deterministic selection)

- best_trial: 4 / hash `f4f82b8889769b75`
- Hit@100: 1.0 / MRR@100: 0.9 / Recall@100: 1.0 / nDCG@100: 0.9381410611888925 / Judged@100: 0.9285714285714286
- strategy: `{"schema_version": 1, "source": ["filename"], "extractor": "tokens", "max_terms": 5, "fields": ["kMDItemFSName", "kMDItemTextContent"], "operator": "AND", "max_queries": 1, "match": "substring", "modifiers": "cd"}`

## Loop summary

- trials: 13 (accepted 4 / rejected 6 / discarded 3 / crashed 0)
- stop_reason: max_trials 12 reached
- budgets: `{"max_trials": 12, "max_wallclock_s": 900, "max_cost_total": 0.0, "note": "max_trials counts optimizer proposals after the baseline anchor (total ledger rows = max_trials+1). Checked before every trial; exhaustion freezes and seals best. CLI --trials may only shrink this."}`
- consumption: `{"trials_used": 13, "trials_budget": 13, "wallclock_s": 4.248171124956571, "wallclock_budget_s": 900.0, "cost_total": 0.0, "cost_budget": 0.0}`
- search_space size: 32 combos (same space, same budget for random/grid/stub contrast)

## Reproducibility

- base_manifest: experiments/benchmark-fallback-2026-12-16.json / k=100 / fusion=concat-dedup-first / unjudged=report-only / metric_engine={"engine": "ir_measures", "version": "0.4.3"}
- split: dev only (sealed test is a separate command and was not executed here)
- adapter: mdfind -onlyin CLI (Spotlight baseline only; bm25/tfidf-stdlib are in-process over full body text)
- ordering note: observed order only; no internal-ranking claims.

## Limitations

- Fallback corpus is 56 docs / 12 topics (synthetic); Hit@100 saturates. Robust replacement is a separate campaign.
- BM25/TF-IDF are external references (different information/index/compute); no parity assumption.

