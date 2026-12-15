"""Tests for the fixed campaign report (T2-04). Offline."""

from spotlight_lab import report
from spotlight_lab.report import columns_for_k

K = 100


def _score(hit1=1.0, hit10=1.0, hitk=1.0, rec=0.8, mrr=0.7, ndcg=0.75,
           judged=0.9, empty=0.0, n_topics=8, n_out=0, lat=0.05):
    return {
        "n_topics": n_topics, "n_scored": n_topics - n_out,
        "n_excluded_or_disqualified": n_out,
        "exclusion_rate": n_out / n_topics if n_topics else 0.0,
        "exclusions_by_reason": {},
        "aggregate": {"Hit@1": hit1, "Hit@10": hit10, f"Hit@{K}": hitk,
                      f"Recall@{K}": rec, f"MRR@{K}": mrr,
                      f"nDCG@{K}": ndcg, f"Judged@{K}": judged},
        "empty_result_rate": empty,
        "latency_s": {"p50": lat, "p95": lat + 0.01, "mean": lat},
        "cost_total": 0.0,
    }


def _meta(**over):
    meta = {"campaign": "benchmark-fallback-2026-12-16", "date": "2026-12-16",
            "corpus_version": "benchmark-fallback-v1",
            "corpus_snapshot": "abc123", "qrels_dev_sha256": "d1",
            "qrels_test_sha256": "t1",
            "splits": {"dev": ["a"], "test": ["b"]},
            "adapter": "mdfind -onlyin CLI",
            "metric_engine": {"engine": "ir_measures", "version": "0.4.3"},
            "budgets": {"max_queries_per_topic": 1},
            "fusion": "concat-dedup-first", "unjudged_policy": "report-only",
            "sealed_runs": 1,
            "baselines": {"spotlight-a": "strategy A"},
            "limitations": "fallback は小規模で Hit@100 が飽和しやすい。"}
    meta.update(over)
    return meta


def _results(**over):
    base = {"coverage": 1.0,
            "scores": {"spotlight-a": _score(), "bm25": _score(hit1=0.5),
                       "tfidf": _score(hit1=0.4)}}
    base.update(over)
    return base


def test_fixed_column_order():
    assert columns_for_k(100) == [
        "baseline", "split", "n_topics", "n_scored", "Hit@1", "Hit@10",
        "Hit@100", "Recall@100", "MRR@100", "nDCG@100", "Judged@100",
        "empty_rate", "coverage", "excluded", "excl_rate", "p50_lat_s",
        "p95_lat_s", "cost_total", "sealed_runs", "notes"]


def test_report_carries_caveats_not_history_values():
    rep = report.generate_report(dev_results=_results(),
                                 test_results=_results(), meta=_meta(), k=K)
    md = rep["markdown"]
    assert "Hit@1 ≤ 候補" in md  # ceiling note
    assert "1 件でも既知適合" in md  # Hit vs Recall distinction
    assert "Judged@100" in md
    assert "sealed_runs" in md
    assert "一致すべきという前提を置かない" in md
    assert "転用しない" in md
    for historical in ("44%", "40%", "16%", "14%"):
        assert historical not in md
    assert rep["warnings"] == []


def test_missing_meta_warns_instead_of_blank():
    rep = report.generate_report(dev_results=_results(),
                                 test_results=None, meta={}, k=K)
    assert any("未記入の再現メタ" in w for w in rep["warnings"])
    assert any("test(sealed) 結果なし" in w for w in rep["warnings"])
    assert "TBD" in rep["markdown"]


def test_exclusions_and_low_judged_warn():
    bad = _score(judged=0.2, n_out=2)
    bad["exclusions_by_reason"] = {"coverage-insufficient": 2}
    rep = report.generate_report(
        dev_results=_results(scores={"spotlight-a": bad}),
        test_results=None, meta=_meta(), k=K)
    assert any("除外あり" in w for w in rep["warnings"])
    assert any("Judged@100" in w and "0.5" in w for w in rep["warnings"])
    row = rep["rows"][0]
    assert "結論割引" in row["notes"]


def test_rows_cover_both_splits_with_sealed_count():
    rep = report.generate_report(dev_results=_results(),
                                 test_results=_results(), meta=_meta(), k=K)
    splits = [(r["baseline"], r["split"], r["sealed_runs"])
              for r in rep["rows"]]
    assert ("spotlight-a", "dev", 0) in splits
    assert ("spotlight-a", "test", 1) in splits
    assert len(rep["rows"]) == 6
