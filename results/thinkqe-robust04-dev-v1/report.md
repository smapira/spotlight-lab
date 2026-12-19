# ThinkQE-inspired iterative expansion — Robust04 dev (local reasoning model)

campaign: `thinkqe-robust04-dev-v1`
date: 2026-12-21
split: `dev (frozen 80-input pilot; held-out untouched)` (frozen 80 dev inputs; evaluated deterministic subset n=10; held-out untouched)
corpus snapshot: `b903a62612afaa46`
coverage: 80/80 (100.0%)
reasoning: provider=`local` model=`qwen2.5-1.5b-instruct` version=`qwen2.5-1.5b-instruct-q4_k_m` real_reasoning=True
transport: loopback OpenAI-compatible /chat/completions (loopback only; no relpaths/IDs/raw results sent)

## Protocol

- K=100, max_queries_per_topic=8, workers=4, path_cap=101, per_query_timeout=60.0s, per_topic_latency_gate=300.0s
- primary: Hit@1; secondary: Candidate Hit@100, MRR@100, nDCG@100, Judged@100, latency, queries/topic
- denominator: evaluated subset n=10 of the frozen 80 dev inputs; excluded/unscored inputs counted separately, never treated as misses
- paired comparisons are against baseline-none on the same inputs; aggregate-only output (no topic/document IDs, terms, or ranks)
- consumed held-out split/one-shot artifact were not opened, scored, regenerated, or tuned from

## Arms (aggregate-only)

| arm | Hit@1 | Candidate Hit@100 | MRR@100 | nDCG@100 | Judged@100 | queries mean/max | latency mean s | errors | empty |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline-none | 0/10 = 0.00% | 2/10 = 20.00% | 0.0058 | 0.0050 | 0.0050 | 1.00/1 | 12.115 | 0 | 0 |
| prf-single-round | 0/10 = 0.00% | 1/10 = 10.00% | 0.0042 | 0.0034 | 0.0030 | 2.00/2 | 30.838 | 0 | 0 |
| thinkqe-local | 0/10 = 0.00% | 2/10 = 20.00% | 0.0058 | 0.0050 | 0.0050 | 5.00/5 | 97.822 | 0 | 0 |
| thinkqe-local-reasoning-off | 0/10 = 0.00% | 2/10 = 20.00% | 0.0058 | 0.0050 | 0.0050 | 5.00/5 | 41.240 | 0 | 0 |

## Paired vs baseline-none (aggregate counts)

| arm | Hit@1 candidate-only/baseline-only/both/neither | Hit@100 c/o/b/n | Hit@100 delta (pp) | Hit@100 McNemar p | MRR@100 mean delta |
|---|---:|---:|---:|---:|---:|
| baseline-none | baseline | baseline | 0.00 | 1.000 | 0.0000 |
| prf-single-round | 0/0/0/10 | 0/1/1/8 | -10.00 | 1.0000 | -0.0017 |
| thinkqe-local | 0/0/0/10 | 0/0/2/8 | +0.00 | 1.0000 | +0.0000 |
| thinkqe-local-reasoning-off | 0/0/0/10 | 0/0/2/8 | +0.00 | 1.0000 | +0.0000 |

## Reasoning provenance (aggregate-only)

- thinkqe-local: provider=local model=qwen2.5-1.5b-instruct real_reasoning=True enabled=True rounds=3 analysis_rounds=30 malformed_rounds=0 tokens=38331 cost=0.0 n_topics=10 measured=True
- thinkqe-local-reasoning-off: provider=ablation model=ablation real_reasoning=False enabled=False rounds=3 analysis_rounds=30 malformed_rounds=0 tokens=0 cost=0.0 n_topics=10 measured=True

## Limitations

- Descriptive dev-only evaluation on a score-free deterministic 10-input subset of the frozen 80-input dev pilot (full 80-dev hashes and coverage verified before subsetting); n=10, not a held-out or production claim.
- Real reasoning is a small local instruction model (Qwen2.5-1.5B-Instruct Q4_K_M behind llama.cpp); larger/other models may behave differently, and structured-output compliance is limited.
- Spotlight uses the shared host index; scoped queries do not constitute an isolated index.
- Reasoning token cost is zero (local inference); latency includes local model generation and Spotlight search time and is not a controlled end-to-end comparison across machines.
- No general superiority claim is made; paired uncertainty is reported only as aggregate counts and exact McNemar p-values.
- Per-query adapter timeout is 60s and the per-topic latency gate is 300s (5 x 60s) for this focused protocol under the measured host Spotlight load; multi-round/multi-branch arms legitimately issue up to 5 searches per topic. Timeout/error topics are counted as errors and excluded from paired comparisons, not silently treated as misses.

## Privacy

Aggregate-only output. No document/topic IDs, query terms, relpaths, raw rankings, document bodies, or raw model output are persisted in the repository or report. The local reasoning provider uses a loopback-only transport and receives only the ID-free bounded thinking request. Private inputs/cache remain under the authorized workspace. The consumed held-out split and its one-shot artifact were not accessed.
