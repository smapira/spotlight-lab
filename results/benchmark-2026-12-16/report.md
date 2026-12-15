# Campaign report: benchmark-fallback-2026-12-16

date: 2026-12-16 / corpus: benchmark-fallback-v1 (snapshot cf39e80d5a306fee)

## 代表表 (主 Hit@K + MRR@K + latency / 副指標)

| baseline | split | n_topics | n_scored | Hit@1 | Hit@10 | Hit@100 | Recall@100 | MRR@100 | nDCG@100 | Judged@100 | empty_rate | coverage | excluded | excl_rate | p50_lat_s | p95_lat_s | cost_total | sealed_runs | notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| spotlight-a | dev | 8 | 8 | 0.8750 | 0.8750 | 0.8750 | 0.8750 | 0.8750 | 0.8409 | 0.6875 | 0.1250 | 1.0000 | 0 | 0.0000 | 0.0485 | 0.0511 | 0.0000 | 0 | — |
| bm25 | dev | 8 | 8 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.0523 | 0.0000 | 1.0000 | 0 | 0.0000 | 0.0005 | 0.0006 | 0.0000 | 0 | Judged@K < 0.5 のため結論割引 |
| tfidf | dev | 8 | 8 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.0523 | 0.0000 | 1.0000 | 0 | 0.0000 | 0.0002 | 0.0003 | 0.0000 | 0 | Judged@K < 0.5 のため結論割引 |
| spotlight-a | test | 4 | 4 | 0.5000 | 0.5000 | 0.5000 | 0.5000 | 0.5000 | 0.5000 | 0.3750 | 0.5000 | 1.0000 | 0 | 0.0000 | 0.0482 | 0.0506 | 0.0000 | 1 | Judged@K < 0.5 のため結論割引 |
| bm25 | test | 4 | 4 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.0500 | 0.0000 | 1.0000 | 0 | 0.0000 | 0.0005 | 0.0005 | 0.0000 | 1 | Judged@K < 0.5 のため結論割引 |
| tfidf | test | 4 | 4 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.0500 | 0.0000 | 1.0000 | 0 | 0.0000 | 0.0002 | 0.0003 | 0.0000 | 1 | Judged@K < 0.5 のため結論割引 |

## 指標の読み方

- Hit@K は「1 件でも既知適合を拾えた入力の割合」、Recall@K は「既知適合集合のうち拾えた割合の平均」。下流 ranker が固定候補集合を並べ替えるだけなら Hit@1 ≤ 候補 Hit@K の上限を越えられない。
- Judged@K は上位 K 件中の判断済み (qrels に含まれる) 文書の割合。unjudged は一律不適合とみなさず (report-only)、Judged@K が低いcampaign の結論は割り引く。

## ベースライン対照の条件差

- BM25 / TF-IDF 参照系は Spotlight と情報可用性・索引・計算が異なる外部参照であり、Spotlight がこれらに一致すべきという前提を置かない。
- README §1 の歴史値 (BM25 / TF-IDF / Spotlight / Kaseifu Discovery の報告値) は統制比較ではないため本報告のベースラインに転用しない。以下の値は同一 topics/qrels・同一指標での再測定値のみである。

## カバレッジ・除外

- spotlight-a/dev: coverage=1.0000 excluded=0 (rate 0.0000) notes=—
- bm25/dev: coverage=1.0000 excluded=0 (rate 0.0000) notes=Judged@K < 0.5 のため結論割引
- tfidf/dev: coverage=1.0000 excluded=0 (rate 0.0000) notes=Judged@K < 0.5 のため結論割引
- spotlight-a/test: coverage=1.0000 excluded=0 (rate 0.0000) notes=Judged@K < 0.5 のため結論割引
- bm25/test: coverage=1.0000 excluded=0 (rate 0.0000) notes=Judged@K < 0.5 のため結論割引
- tfidf/test: coverage=1.0000 excluded=0 (rate 0.0000) notes=Judged@K < 0.5 のため結論割引

## 再現メタ

- adapter: mdfind -onlyin CLI (Spotlight baseline only; bm25/tfidf-stdlib are in-process over full body text)
- metric_engine: {'engine': 'ir_measures', 'version': '0.4.3'}
- budgets: {'max_queries_per_topic': 1, 'query_timeout_s': 30, 'max_cost_per_topic': 0.0}
- fusion: concat-dedup-first
- unjudged_policy: report-only
- splits: {'dev': ['FB-EN-01', 'FB-EN-02', 'FB-EN-03', 'FB-EN-04', 'FB-EN-05', 'FB-EN-06', 'FB-EN-09', 'FB-JA-01'], 'test': ['FB-EN-07', 'FB-EN-08', 'FB-EN-10', 'FB-JA-02']}
- qrels_dev_sha256: 4f55aea259aac9a2
- qrels_test_sha256: 38b9bfd42533ee0f
- baselines: {'spotlight-a': 'frozen strategy A: filename tokens, kMDItemFSName, OR, max_terms 3, max_queries 1. Development + sealed fixed value; keep even if beaten.', 'bm25': 'stdlib Okapi BM25 (k1=1.2, b=0.75) over full body text (reference.py). External reference; different information/index/compute from Spotlight.', 'tfidf': 'stdlib TF-IDF cosine over full body text (reference.py). External reference; same caveat as bm25.'}
- sealed_runs: 1

## 失敗事例・限界

フォールバック corpus は 56 文書・12 topic の小規模合成のため Hit@100 が飽和しやすく、識別力は Robust 実体 (別 campaign) に譲る。本 campaign の価値は評価パイプラインの凍結・固定ベースライン値の記録・report 雛形の固定にある。

## 警告

- dev/bm25: Judged@100=0.052 < 0.5
- dev/tfidf: Judged@100=0.052 < 0.5
- test/spotlight-a: Judged@100=0.375 < 0.5
- test/bm25: Judged@100=0.050 < 0.5
- test/tfidf: Judged@100=0.050 < 0.5

