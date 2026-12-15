# Optimize report: optimization-2026-12-16 (grid)

date: 2026-12-16 / corpus snapshot cf39e80d5a306fee / coverage 1.0000 / os_build 25E253

## Best (dev, deterministic selection)

- best_trial: 1 / hash `00c79c390c3b7236`
- Hit@100: 1.0 / MRR@100: 1.0 / Recall@100: 1.0 / nDCG@100: 1.0 / Judged@100: 1.0
- strategy: `{"schema_version": 1, "source": ["filename"], "extractor": "tokens", "max_terms": 3, "fields": ["kMDItemFSName", "kMDItemTextContent"], "operator": "AND", "max_queries": 1, "match": "substring", "modifiers": "cd", "rewriter": "q2d-distill", "rewriter_params": {"expansion_terms": 3}}`

## Loop summary

- trials: 4 (accepted 2 / rejected 2 / discarded 0 / crashed 0)
- stop_reason: max_trials 3 reached
- budgets: `{"max_trials": 3, "max_wallclock_s": 900, "max_cost_total": 0.0, "note": "max_trials counts optimizer proposals after the baseline anchor (total ledger rows = max_trials+1 = anchor + 3 arms). Checked before every trial; exhaustion freezes and seals best. CLI --trials may only shrink this."}`
- consumption: `{"trials_used": 4, "trials_budget": 4, "wallclock_s": 2.3167853750055656, "wallclock_budget_s": 900.0, "cost_total": 0.0, "cost_budget": 0.0}`
- search_space size: 3 combos (same space, same budget for random/grid/stub contrast)

## Reproducibility

- base_manifest: experiments/optimization-t4-2026-12-16.json / k=100 / fusion=concat-dedup-first / unjudged=report-only / metric_engine={"engine": "stdlib-fallback", "version": null}
- split: dev only (sealed test is a separate command and was not executed here)
- adapter: mdfind -onlyin CLI
- ordering note: observed order only; no internal-ranking claims.

## Limitations

- Fallback corpus is 56 docs / 12 topics (synthetic); Hit@100 saturates. Robust replacement is a separate campaign.
- BM25/TF-IDF are external references (different information/index/compute); no parity assumption.

