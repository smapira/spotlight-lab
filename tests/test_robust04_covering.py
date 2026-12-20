import itertools
import json
from pathlib import Path

import pytest

from spotlight_lab import compiler, robust04_covering as covering, robust04_exhaustive


def test_full_product_and_declared_stage_counts_are_exact():
    summary = covering.design_summary()
    product = summary["full_cartesian_product"]
    assert product["strategies"] == 6_345_216_000
    assert product["strategies"] == robust04_exhaustive.validated_space_summary()["validated_total"]
    assert product["axis_sizes"] == {
        "source": 15,
        "extractor": 2,
        "max_terms": 32,
        "fields": 255,
        "operator": 2,
        "max_queries": 8,
        "match": 5,
        "modifiers": 4,
        "rewriter": 81,
    }
    assert summary["strategy_count"] == 3_531
    assert summary["stages"]["counts"] == {
        "anchor": 2,
        "oat-baseline": 395,
        "oat-prior-best": 395,
        "pairwise": 2_739,
    }
    assert summary["anchors"]["baseline"]["strategy_hash"] == "1ac6283b1b5179b1"
    assert summary["anchors"]["prior_dev_best"]["strategy_hash"] == "c92eaa140905bc25"
    baseline_file = json.loads(Path("strategies/baseline-a.json").read_text(encoding="utf-8"))
    assert compiler.strategy_hash(baseline_file) == "1ac6283b1b5179b1"


def test_design_is_deterministic_with_stable_ids_and_no_duplicates():
    first = covering.build_design()
    second = covering.build_design()
    assert first == second
    assert len(first) == 3_531
    assert [item["ordinal"] for item in first] == list(range(3_531))
    assert [item["strategy_id"] for item in first] == [
        f"s{index:010d}" for index in range(3_531)
    ]
    assert len({json.dumps(item["strategy"], sort_keys=True) for item in first}) == len(first)
    assert first[0]["stage"] == "anchor"
    assert first[1]["stage"] == "anchor"
    assert compiler.strategy_hash(first[0]["strategy"]) == "1ac6283b1b5179b1"
    assert compiler.strategy_hash(first[1]["strategy"]) == "c92eaa140905bc25"
    assert covering.design_fingerprint() == covering.design_fingerprint()
    assert len(covering.design_fingerprint()) == 64


def test_single_factor_sweeps_cover_every_compiler_schema_value():
    items = covering.build_design()
    strategies = [item["strategy"] for item in items]
    full_domains = covering._full_domains()
    assert {tuple(s["source"]) for s in strategies} == set(full_domains["source"])
    assert {s["extractor"] for s in strategies} == set(full_domains["extractor"])
    assert {s["max_terms"] for s in strategies} == set(full_domains["max_terms"])
    assert {tuple(s["fields"]) for s in strategies} == set(full_domains["fields"])
    assert {s["operator"] for s in strategies} == set(full_domains["operator"])
    assert {s["max_queries"] for s in strategies} == set(full_domains["max_queries"])
    assert {s["match"] for s in strategies} == set(full_domains["match"])
    assert {s["modifiers"] for s in strategies} == set(full_domains["modifiers"])
    rewriters = {
        (s["rewriter"], tuple(sorted(s["rewriter_params"].items())))
        for s in strategies
    }
    assert rewriters == {
        (arm, tuple(sorted(dict(params).items())))
        for arm, params in full_domains["rewriter"]
    }
    assert len(full_domains["fields"]) == 255
    assert covering.single_factor_matrix(covering.BASELINE_ANCHOR)[0]["source"] == ["filename"]
    assert len(covering.single_factor_matrix(covering.BASELINE_ANCHOR)) == 396
    assert len(covering.single_factor_matrix(covering.PRIOR_DEV_BEST_ANCHOR)) == 396
    assert all(s["rewriter"] in ("none", "prf", "q2d-distill", "q2d-naive") for s in strategies)
    assert all(s["query_mode"] == "single" for s in strategies)


def test_pairwise_stage_is_complete_over_declared_domains():
    coverage = covering.pairwise_coverage()
    assert coverage["dimension_pairs"] == 36
    assert coverage["grid_rows"] == 2_592
    assert coverage["repair_rows"] == 147
    assert coverage["rows"] == 2_739
    assert coverage["missing_level_pairs"] == 0
    assert coverage["required_level_pairs"] == 8_480
    assert coverage["covered_level_pairs"] == 8_480
    assert all(
        row["covered"] == row["required"]
        for row in coverage["pairs"].values()
    )
    assert coverage["declared_axis_sizes"]["fields"] == 9
    assert coverage["declared_axis_sizes"]["rewriter"] == 81
    matrix = covering.pairwise_matrix()
    assert len(matrix) == 2_739
    assert len({json.dumps(row, sort_keys=True) for row in matrix}) == 2_739
    field_choices = {tuple(row["fields"]) for row in matrix}
    assert field_choices == {
        (field,) for field in compiler.ALLOWED_ATTRIBUTES
    } | {("kMDItemFSName", "kMDItemTextContent")}
    # Every one of the 36 pairs is covered by the standalone pairwise matrix.
    names = covering.AXIS_NAMES

    def _level_value(row, name):
        if name == "rewriter":
            return (
                row["rewriter"],
                json.dumps(row["rewriter_params"], sort_keys=True),
            )
        return json.dumps(row[name], sort_keys=True)

    for left, right in itertools.combinations(names, 2):
        seen = {
            (_level_value(row, left), _level_value(row, right))
            for row in matrix
        }
        assert len(seen) == len(covering._pairwise_domains()[left]) * len(
            covering._pairwise_domains()[right]
        )


def test_frozen_config_matches_design_summary_and_reference_targets():
    summary = covering.design_summary()
    config = json.loads(
        Path("configs/optimize-robust04-covering-dev-v1.json").read_text(encoding="utf-8")
    )
    assert config["campaign"] == summary["design"]
    assert config["split"] == "dev"
    assert config["execution"]["strategy_limit"] == summary["strategy_count"]
    assert config["execution"]["wallclock_limit_s"] is None
    assert config["search_space"]["total_strategies"] == summary["strategy_count"]
    assert config["search_space"]["stage_counts"] == summary["stages"]["counts"]
    assert config["search_space"]["full_cartesian_strategies"] == summary["full_cartesian_product"]["strategies"]
    assert config["search_space"]["pairwise_coverage"]["pairwise_rows"] == summary["pairwise_coverage"]["rows"]
    assert config["search_space"]["pairwise_coverage"]["required_level_pairs"] == summary["pairwise_coverage"]["required_level_pairs"]
    assert config["search_space"]["pairwise_coverage"]["missing_level_pairs"] == 0
    assert config["search_space"]["residual_untested"]["non_pairwise_field_subsets"] == 246
    assert config["historical_dev_best"]["Hit@100"] == {"hits": 33, "n": 80, "rate": 0.4125}
    assert config["historical_dev_best"]["Hit@1"] == {"hits": 0, "n": 80, "rate": 0.0}
    assert config["issue_targets_aspirational"]["Hit@100_60pct"]["hits"] == 48
    assert config["issue_targets_aspirational"]["Hit@100_80pct"]["hits"] == 64
    assert config["issue_targets_aspirational"]["Hit@100_100pct"] == {"hits": 80, "n": 80, "rate": 1.0}
    assert config["dev_hit100_target"]["hits"] == 80
    assert config["dev_hit100_target"]["n"] == 80
    assert config["dev_hit100_target"]["rate"] == 1.0
    assert config["llm"] is False
    assert config["heldout"].startswith("prohibited")


def test_residual_scope_and_resource_estimate_are_explicit():
    summary = covering.design_summary()
    residual = summary["residual_untested"]
    assert residual["full_cartesian_strategies_not_executed"] == 6_345_216_000 - 3_531
    assert residual["non_pairwise_field_subsets"] == 246
    assert "three-or-more-factor" in residual["higher_order_interactions"].lower()
    assert "term-chunks" in residual["query_mode_term_chunks"]
    assert "not the full" in summary["scope_note"].lower()
    estimate = summary["resource_estimate"]
    assert estimate["strategy_input_evaluations"] == 3_531 * 80
    assert estimate["rewriter_counts"] == {"none": 667, "prf": 2_295, "q2d": 569}
    assert estimate["worst_case_query_calls_before_cache_reuse"] == 466_080
    assert estimate["query_only_upper_bound_hours_at_prior_rate"] == pytest.approx(3.57)
    encoded = json.dumps(summary, sort_keys=True)
    assert "/Users/" not in encoded
    assert "topic_id" not in encoded
    assert "qrels" not in encoded.lower()
