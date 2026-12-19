# Synthetic ThinkQE-inspired evaluation: thinkqe-synthetic-eval-v1

fixture: thinkqe-synthetic-v1 (synthetic, seed 20261221, 6 topics, 32 docs)

## Protocol

- split: synthetic-dev-only fixture (no held-out split)
- k: 10
- hit_cutoffs: [2, 10]
- primary_metric: Hit@10
- secondary_metrics: ["Hit@2", "MRR@10"]
- denominator: all synthetic topics (n=6); excluded/unscored inputs are counted, never treated as misses
- fusion: concat-dedup-first
- max_queries_per_topic: 8
- baseline_arm: baseline-none
- selection: descriptive paired contrasts only; no arm selection, no sealed/held-out evaluation
- latency: not measured: deterministic in-process fake adapter (zero Spotlight/network latency; latency differences are not claimed)

## Arms (aggregate-only)

| arm | rewriter | Hit@10 | Hit@2 | MRR@10 | queries mean/max | within budget |
|---|---|---:|---:|---:|---:|---|
| baseline-none | none | 2/6 = 33.3% | 2/6 = 33.3% | 0.3333 | 1.00/1 | True |
| prf-single-round | prf | 4/6 = 66.7% | 2/6 = 33.3% | 0.4444 | 2.00/2 | True |
| thinkqe-r3-reasoning-on | thinkqe | 6/6 = 100.0% | 2/6 = 33.3% | 0.5556 | 3.67/4 | True |
| thinkqe-r3-reasoning-off | thinkqe | 4/6 = 66.7% | 2/6 = 33.3% | 0.4444 | 3.00/4 | True |
| thinkqe-r3-no-redundancy-filter | thinkqe | 4/6 = 66.7% | 2/6 = 33.3% | 0.4444 | 3.00/4 | True |
| thinkqe-r3-no-accumulate | thinkqe | 4/6 = 66.7% | 2/6 = 33.3% | 0.4444 | 3.67/4 | True |
| thinkqe-r1 | thinkqe | 4/6 = 66.7% | 2/6 = 33.3% | 0.4444 | 2.00/2 | True |
| thinkqe-r3-expansions-2 | thinkqe | 6/6 = 100.0% | 2/6 = 33.3% | 0.5556 | 5.00/5 | True |
| thinkqe-r3-no-base-branch | thinkqe | 6/6 = 100.0% | 6/6 = 100.0% | 1.0000 | 3.67/4 | True |
| thinkqe-r3-expanded-first | thinkqe | 6/6 = 100.0% | 6/6 = 100.0% | 1.0000 | 3.67/4 | True |
| thinkqe-r3-no-keep-base | thinkqe | 6/6 = 100.0% | 2/6 = 33.3% | 0.5556 | 3.67/4 | True |

## Ablations (aggregate paired counts)

| ablation | on | off | on Hit@10 | off Hit@10 | delta (pp) | on/off Hit@2 | MRR@10 on/off | on-only/off-only/both/neither |
|---|---|---|---:|---:|---:|---:|---:|---|
| reasoning_on_off | thinkqe-r3-reasoning-on | thinkqe-r3-reasoning-off | 100.0% | 66.7% | +33.33 | 33.3%/33.3% | 0.5556/0.4444 | 2/0/4/0 |
| redundancy_filter_on_off | thinkqe-r3-reasoning-on | thinkqe-r3-no-redundancy-filter | 100.0% | 66.7% | +33.33 | 33.3%/33.3% | 0.5556/0.4444 | 2/0/4/0 |
| accumulate_on_off | thinkqe-r3-reasoning-on | thinkqe-r3-no-accumulate | 100.0% | 66.7% | +33.33 | 33.3%/33.3% | 0.5556/0.4444 | 2/0/4/0 |
| rounds_3_vs_1 | thinkqe-r3-reasoning-on | thinkqe-r1 | 100.0% | 66.7% | +33.33 | 33.3%/33.3% | 0.5556/0.4444 | 2/0/4/0 |
| expansion_count_1_vs_2 | thinkqe-r3-reasoning-on | thinkqe-r3-expansions-2 | 100.0% | 100.0% | +0.00 | 33.3%/33.3% | 0.5556/0.5556 | 0/0/6/0 |
| base_branch_on_off | thinkqe-r3-reasoning-on | thinkqe-r3-no-base-branch | 100.0% | 100.0% | +0.00 | 33.3%/100.0% | 0.5556/1.0000 | 0/0/6/0 |
| branch_order_base_vs_expanded_first | thinkqe-r3-reasoning-on | thinkqe-r3-expanded-first | 100.0% | 100.0% | +0.00 | 33.3%/100.0% | 0.5556/1.0000 | 0/0/6/0 |
| keep_base_on_off | thinkqe-r3-reasoning-on | thinkqe-r3-no-keep-base | 100.0% | 100.0% | +0.00 | 33.3%/33.3% | 0.5556/0.5556 | 0/0/6/0 |

## Limitations

- Synthetic 6-topic / ~32-document fixture: toy scale; no statistical inference from n=6; no external validity claim.
- The synthetic fake adapter ranks by matched-term count then relpath, not by Spotlight's internal ranking; latency is not measured.
- Reasoning uses the deterministic stub-reasoning provider (labelled real_reasoning=false); real-LLM/reasoning effects are unmeasured.
- Hit@10 is reachability on a small fixture where a topic has at most 6 docs; Hit@2 is fusion-order sensitive and reported only as a secondary descriptive metric.
- Excluded/unscored inputs exceed none by construction; denominators are always n=6 synthetic topics.
- This evaluation is not a substitute for issues #7/#8 exhaustive work and does not authorize held-out evaluation or production use.

## Privacy

Aggregate-only reporting over a synthetic in-repo fixture. No real corpus content, topic/document IDs, paths, query text, models, or raw retrieval output is used or persisted. No private data leaves the host; no network calls are made.
