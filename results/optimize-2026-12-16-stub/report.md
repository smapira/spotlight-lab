# Optimize report: optimize-fallback-2026-12-16 (stub)

date: 2026-12-16 / corpus snapshot cf39e80d5a306fee / coverage 1.0000 / os_build 25E253

## Best (dev, deterministic selection)

- best_trial: 11 / hash `cb086d79d2867073`
- Hit@100: 1.0 / MRR@100: 0.6420454545454546 / Recall@100: 1.0 / nDCG@100: 0.7692223049113273 / Judged@100: 0.6556318681318681
- strategy: `{"schema_version": 1, "source": ["filename", "body"], "extractor": "tfidf", "max_terms": 5, "fields": ["kMDItemFSName", "kMDItemTextContent"], "operator": "OR", "max_queries": 1, "match": "substring", "modifiers": "cd"}`

## Loop summary

- trials: 13 (accepted 3 / rejected 8 / discarded 2 / crashed 0)
- stop_reason: max_trials 12 reached
- budgets: `{"max_trials": 12, "max_wallclock_s": 900, "max_cost_total": 0.0, "note": "max_trials counts optimizer proposals after the baseline anchor (total ledger rows = max_trials+1). Checked before every trial; exhaustion freezes and seals best. CLI --trials may only shrink this."}`
- consumption: `{"trials_used": 13, "trials_budget": 13, "wallclock_s": 4.656194083043374, "wallclock_budget_s": 900.0, "cost_total": 0.0, "cost_budget": 0.0}`
- search_space size: 32 combos (same space, same budget for random/grid/stub contrast)

## Reproducibility

- base_manifest: experiments/benchmark-fallback-2026-12-16.json / k=100 / fusion=concat-dedup-first / unjudged=report-only / metric_engine={"engine": "ir_measures", "version": "0.4.3"}
- split: dev only (sealed test is a separate command and was not executed here)
- adapter: mdfind -onlyin CLI (Spotlight baseline only; bm25/tfidf-stdlib are in-process over full body text)
- ordering note: observed order only; no internal-ranking claims.

## Limitations

- Fallback corpus is 56 docs / 12 topics (synthetic); Hit@100 saturates. Robust replacement is a separate campaign.
- BM25/TF-IDF are external references (different information/index/compute); no parity assumption.

