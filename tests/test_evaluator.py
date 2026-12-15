"""Tests for the fixed evaluator (T2-02). Offline; no volume needed."""

import copy
import math
import random
from pathlib import Path

import pytest

from spotlight_lab import evaluator
from spotlight_lab.evaluator import (
    CampaignInput,
    ManifestConfig,
    TopicInput,
)

QRELS = {
    "t1": {"R1": 1, "R2": 1, "D0": 0},
    "t2": {"R3": 1},
}


def make_manifest(**over) -> ManifestConfig:
    base = {"k": 3, "rel_threshold": 1, "max_queries_per_topic": 1,
            "query_timeout_s": 30.0, "max_cost_per_topic": 0.0,
            "required_coverage": 1.0, "expected_snapshot": "snap1",
            "fusion": "concat-dedup-first", "unjudged_policy": "report-only"}
    base.update(over)
    return ManifestConfig(**base)


def make_campaign(topics, qrels=None, snapshot="snap1", coverage=1.0):
    return CampaignInput(topics=tuple(topics),
                         qrels=copy.deepcopy(qrels if qrels is not None else QRELS),
                         corpus_snapshot=snapshot, coverage=coverage)


def test_hand_computed_metrics_stdlib():
    m = evaluator.score_ranking_stdlib(
        ["R1", "U1", "R2"], QRELS["t1"], {"R1", "R2"}, k=3)
    assert m["Hit@1"] == 1.0
    assert m["Hit@10"] == 1.0
    assert m["Hit@100"] == 1.0
    assert m["Recall@3"] == pytest.approx(1.0)
    assert m["MRR@3"] == pytest.approx(1.0)
    assert m["nDCG@3"] == pytest.approx(1.5 / (1 + 1 / math.log2(3)))
    assert m["Judged@3"] == pytest.approx(2 / 3)
    assert m["num_relevant"] == 2.0


def test_hand_computed_miss_and_rank():
    m = evaluator.score_ranking_stdlib(
        ["U1", "U2", "R2"], QRELS["t1"], {"R1", "R2"}, k=3)
    assert m["Hit@1"] == 0.0
    assert m["Hit@10"] == 1.0
    assert m["Recall@3"] == pytest.approx(0.5)
    assert m["MRR@3"] == pytest.approx(1 / 3)
    assert m["Judged@3"] == pytest.approx(1 / 3)


def test_empty_ranking_scores_zero():
    m = evaluator.score_ranking_stdlib([], QRELS["t2"], {"R3"}, k=3)
    for key in ("Hit@1", "Hit@10", "Hit@100", "Recall@3", "MRR@3",
                "nDCG@3", "Judged@3"):
        assert m[key] == 0.0


def test_unjudged_majority_is_scored_not_penalized_as_labels():
    # All-unjudged ranking: zero scores but still "scored"; the evaluator
    # emits no per-document non-relevant labels (report-only policy).
    campaign = make_campaign([TopicInput("t2", ("U1", "U2"), "SRC",
                                          0.01, 0.0, 1)])
    out = evaluator.evaluate_campaign(campaign, make_manifest(),
                                      use_ir_measures=False)
    row = out["topics"][0]
    assert row["status"] == "scored"
    assert row["metrics"]["Hit@1"] == 0.0
    assert row["metrics"]["Judged@3"] == 0.0
    assert "U1" not in str(row["metrics"])  # no per-doc verdicts stored


def test_self_document_is_excluded_before_truncation():
    prep = evaluator.prepare_ranking(["SRC", "R1", "R2"], "SRC", k=2)
    assert prep["ranking"] == ["R1", "R2"]
    assert prep["self_excluded"] is True
    # Self at rank 1 must not inflate Hit@1.
    m = evaluator.score_ranking_stdlib(prep["ranking"], QRELS["t1"],
                                       {"R1", "R2"}, k=3)
    assert m["Hit@1"] == 1.0
    prep2 = evaluator.prepare_ranking(["R9"], "SRC", k=3)
    assert prep2["self_excluded"] is False


def test_fusion_dedup_and_truncation():
    fused = evaluator.fuse_rankings([["A", "B"], ["B", "C", "A"]])
    assert fused == ["A", "B", "C"]
    prep = evaluator.prepare_ranking([["A", "B"], ["B", "C"]], "SRC", k=2)
    assert prep["ranking"] == ["A", "B"]
    assert prep["truncated"] is True
    with pytest.raises(ValueError):
        evaluator.fuse_rankings([["A"]], rule="no-such-rule")


def test_campaign_aggregation_and_exclusion_rate():
    topics = [TopicInput("t1", ("R1", "U1"), "SRC1", 0.02, 0.0, 1),
              TopicInput("t2", (), "SRC2", 0.03, 0.0, 1),
              TopicInput("t-missing", ("X",), "SRC3", 0.01, 0.0, 1)]
    out = evaluator.evaluate_campaign(make_campaign(topics), make_manifest(),
                                      use_ir_measures=False)
    assert out["n_topics"] == 3
    assert out["n_scored"] == 2
    assert out["exclusion_rate"] == pytest.approx(1 / 3)
    assert out["exclusions_by_reason"] == {"missing-qrels": 1}
    assert out["aggregate"]["Hit@1"] == pytest.approx(0.5)
    assert out["empty_result_rate"] == pytest.approx(0.5)
    assert out["latency_s"]["mean"] == pytest.approx(0.025)


def test_budget_overruns_are_disqualified_with_reasons():
    topics = [TopicInput("t1", ("R1",), "S", 0.01, 0.0, 2),
              TopicInput("t2", ("R3",), "S", 99.0, 0.0, 1),
              TopicInput("t1", ("R1",), "S", 0.01, 1.0, 1)]
    campaign = make_campaign(topics)
    out = evaluator.evaluate_campaign(campaign, make_manifest(),
                                      use_ir_measures=False)
    reasons = [r["reason"] for r in out["topics"]]
    assert out["n_scored"] == 0
    assert all(r["status"] == "disqualified" for r in out["topics"])
    assert reasons[0].startswith("budget-exceeded:queries")
    assert reasons[1].startswith("budget-exceeded:latency")
    assert reasons[2].startswith("budget-exceeded:cost")


def test_coverage_shortfall_excludes_campaign():
    topics = [TopicInput("t1", ("R1",), "S", 0.01, 0.0, 1)]
    out = evaluator.evaluate_campaign(
        make_campaign(topics, coverage=0.5), make_manifest(),
        use_ir_measures=False)
    assert out["n_scored"] == 0
    assert out["topics"][0]["reason"].startswith("coverage-insufficient")
    assert out["exclusion_rate"] == pytest.approx(1.0)


def test_snapshot_mismatch_excludes_campaign():
    topics = [TopicInput("t1", ("R1",), "S", 0.01, 0.0, 1)]
    out = evaluator.evaluate_campaign(
        make_campaign(topics, snapshot="other"), make_manifest(),
        use_ir_measures=False)
    assert out["n_scored"] == 0
    assert out["topics"][0]["reason"].startswith("snapshot-mismatch")


def test_no_relevant_after_threshold_is_excluded():
    qrels = {"t1": {"R1": 0}}  # explicit non-relevant only
    topics = [TopicInput("t1", ("R1",), "S", 0.01, 0.0, 1)]
    out = evaluator.evaluate_campaign(
        make_campaign(topics, qrels=qrels), make_manifest(),
        use_ir_measures=False)
    assert out["topics"][0]["status"] == "excluded"
    assert out["topics"][0]["reason"] == "no-relevant"


def test_rel_threshold_selects_grades():
    qrels = {"t1": {"A": 2, "B": 1}}
    m1 = evaluator.score_ranking_stdlib(
        ["B", "A"], qrels["t1"], {"A", "B"}, k=2)
    assert m1["Hit@1"] == 1.0
    campaign = make_campaign([TopicInput("t1", ("B", "A"), "S",
                                          0.01, 0.0, 1)], qrels=qrels)
    out = evaluator.evaluate_campaign(
        campaign, make_manifest(rel_threshold=2), use_ir_measures=False)
    row = out["topics"][0]
    assert row["metrics"]["Hit@1"] == 0.0  # B no longer counts
    assert row["metrics"]["Hit@10"] == 1.0


def test_selection_tiebreak_hit_then_mrr_then_latency():
    def agg(hit, mrr, lat):
        return {"aggregate": {"Hit@3": hit, "MRR@3": mrr},
                "latency_s": {"mean": lat}}
    assert evaluator.compare_for_selection(agg(1, 0, 9), agg(0, 1, 0), 3) == 1
    assert evaluator.compare_for_selection(agg(1, 0.5, 9), agg(1, 1.0, 0), 3) == -1
    assert evaluator.compare_for_selection(agg(1, 1, 0.1), agg(1, 1, 0.2), 3) == 1
    assert evaluator.compare_for_selection(agg(1, 1, 0.1), agg(1, 1, 0.1), 3) == 0


def test_inputs_are_never_mutated():
    qrels = {"t1": {"R1": 1, "R2": 1}}
    topics = [TopicInput("t1", ("R1", "R1", "U1"), "SRC", 0.01, 0.0, 1)]
    campaign = make_campaign(topics, qrels=qrels)
    before = copy.deepcopy((campaign.topics, campaign.qrels))
    evaluator.evaluate_campaign(campaign, make_manifest(), use_ir_measures=False)
    assert (campaign.topics, campaign.qrels) == before


def test_evaluator_performs_no_file_io():
    # Boundary: the evaluator is pure computation. If it ever gains file
    # writes, label protection review must approve the change first.
    src = Path(evaluator.__file__).read_text(encoding="utf-8")
    for token in ("open(", "write_text", "write_bytes", ".write(",
                  "mkdir", "unlink", "os.utime", "shutil", "subprocess"):
        assert token not in src, f"evaluator must not use {token}"


ir_measures = None  # resolved lazily; delegated tests skip without eval extra


def _require_ir_measures():
    return pytest.importorskip("ir_measures", reason="eval extra only")


def test_delegated_matches_hand_computed():
    _require_ir_measures()
    binary = evaluator.binarize_qrels(QRELS, 1)
    m = evaluator.score_ranking_ir_measures(
        "t1", ["R1", "U1", "R2"], binary, set(QRELS["t1"]), k=3)
    assert m["Hit@1"] == 1.0
    assert m["Recall@3"] == pytest.approx(1.0)
    assert m["MRR@3"] == pytest.approx(1.0)
    assert m["nDCG@3"] == pytest.approx(1.5 / (1 + 1 / math.log2(3)))
    assert m["Judged@3"] == pytest.approx(2 / 3)


def test_engines_agree_on_random_cases():
    _require_ir_measures()
    rng = random.Random(20261216)
    pool = [f"D{i:02d}" for i in range(12)]
    for trial in range(200):
        docs = rng.sample(pool, rng.randint(0, 6))
        grades = {d: rng.choice([0, 1, 1, 2]) for d in docs}
        qrels = {"q": grades}
        ranking = rng.sample(pool, rng.randint(0, 8))
        threshold = rng.choice([1, 2])
        binary = evaluator.binarize_qrels(qrels, threshold)
        relevant = {d for d, g in binary["q"].items() if g}
        if not relevant:
            continue  # evaluator excludes no-relevant topics pre-scoring
        k = rng.choice([1, 3, 5, 10])
        cutoffs = (1, 10, 100)
        a = evaluator.score_ranking_stdlib(ranking, grades, relevant, k,
                                           cutoffs)
        b = evaluator.score_ranking_ir_measures("q", ranking, binary,
                                                set(grades), k, cutoffs)
        for key in a:
            assert a[key] == pytest.approx(b[key], abs=1e-9), (
                trial, key, ranking, grades, threshold, k, a[key], b[key])


def test_campaign_delegated_matches_stdlib():
    _require_ir_measures()
    topics = [TopicInput("t1", ("R1", "U1", "R2"), "SRC1", 0.02, 0.0, 1),
              TopicInput("t2", ("U9", "R3"), "SRC2", 0.03, 0.0, 1)]
    campaign = make_campaign(topics)
    manifest = make_manifest()
    a = evaluator.evaluate_campaign(campaign, manifest, use_ir_measures=False)
    b = evaluator.evaluate_campaign(campaign, manifest, use_ir_measures=True)
    assert b["metric_engine"]["engine"] == "ir_measures"
    assert a["aggregate"] == pytest.approx(b["aggregate"])
