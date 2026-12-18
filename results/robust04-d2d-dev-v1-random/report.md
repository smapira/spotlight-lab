# Optimize report: robust04-d2d-dev-v1 (random)

date: 2026-12-20 / corpus snapshot b903a62612afaa46 / coverage 1.0000 / os_build 25E253

## Best (dev, deterministic selection)

- best_trial: 4 / hash `cb086d79d2867073`
- Hit@100: 0.35 / MRR@100: 0.040180965834124366 / Recall@100: 0.00837070881674223 / nDCG@100: 0.014103035934036726 / Judged@100: 0.012125
- strategy: `{"schema_version": 1, "source": ["filename", "body"], "extractor": "tfidf", "max_terms": 5, "fields": ["kMDItemFSName", "kMDItemTextContent"], "operator": "OR", "max_queries": 1, "match": "substring", "modifiers": "cd", "rewriter": "none", "rewriter_params": {}}`

## Loop summary

- trials: 5 (accepted 2 / rejected 2 / discarded 1 / crashed 0)
- stop_reason: max_trials 4 reached
- budgets: `{"max_trials": 4, "max_wallclock_s": 1800, "max_cost_total": 0.0}`
- consumption: `{"trials_used": 5, "trials_budget": 5, "wallclock_s": 821.6616625408642, "wallclock_budget_s": 1800.0, "cost_total": 0.0, "cost_budget": 0.0}`
- search_space size: 4 combos (same space, same budget for random/grid/stub contrast)

## Reproducibility

- base_manifest: withheld (private corpus) / k=100 / fusion=concat-dedup-first / unjudged=report-only / metric_engine={"engine": "ir_measures", "version": "0.4.3"}
- split: dev only (sealed test is a separate command and was not executed here)
- max_search_paths: 101
- adapter: scoped local adapter
- ordering note: observed order only; no internal-ranking claims.

## Limitations

- Restricted document IDs, text, and per-input results are omitted.
- The campaign uses the authorized local corpus and shared Spotlight index.
