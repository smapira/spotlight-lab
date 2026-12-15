# T4-01 contrast: PRF-inspired vs query2doc-inspired (optimization-2026-12-16)

Same budget ceiling, same dev topics, same metrics. PRF-inspired scoring is RM3-inspired accessible-document scoring only; exact RM3 equivalence is not claimed.

## Arms (dev, deterministic selection order = trial order)

| trial | rewriter | decision | Hit@100 | MRR@100 | Recall@100 | nDCG@100 | mean_lat_s | max_q/topic | cost | hash |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | none | accepted | 1.0000 | 0.9000 | 1.0000 | 0.9381 | 0.0580 | 1 | 0.0 | `2c5a9f7b6b53f307` |
| 1 | q2d-distill | accepted | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.0571 | 1 | 0.0 | `00c79c390c3b7236` |
| 2 | q2d-naive | rejected | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0568 | 1 | 0.0 | `f7cd2ba918c9463e` |
| 3 | prf | rejected | 0.8750 | 0.8750 | 0.8750 | 0.8750 | 0.1713 | 2 | 0.0 | `42da65c02df6d9f8` |

## Distill vs naive (query2doc-inspired)

| metric | q2d-distill | q2d-naive |
| --- | --- | --- |
| Hit@100 | 1.0 | 0.0 |
| MRR@100 | 1.0 | 0.0 |
| Recall@100 | 1.0 | 0.0 |
| nDCG@100 | 1.0 | 0.0 |
| Judged@100 | 1.0 | 0.0 |

## Japanese-fixture diffs (RQ4 seed, dev only)

changed entries: 3 / 3 (acceptance needs >= 1).
- FB-JA-01 trial 1 (q2d-distill): anchor=['seikyu', '請求書'] -> arm=['seikyu', '請求書', '請求書番号']
- FB-JA-01 trial 2 (q2d-naive): anchor=['seikyu', '請求書'] -> arm=['seikyu', '請求書', 'query2doc', 'stub', 'expansion']
- FB-JA-01 trial 3 (prf): anchor=['seikyu', '請求書'] -> arm=['seikyu', '請求書', 'the', '請求書番号', 'の費用をご請求します']

## Skipped LLM arms

- none (all arms executed; stub pseudo-docs are deterministic, not LLM output).

## G4 headroom input

- anchor Hit@100: 1.0
- all arms saturated at Hit@100 == 1.0: False
- Real-LLM q2d effect: unmeasured in this campaign (stub path only). See g4-decision.json for the gate verdict.

