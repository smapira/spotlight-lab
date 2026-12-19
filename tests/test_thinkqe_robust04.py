"""T5+ focused Robust04 dev ThinkQE campaign config tests."""

from spotlight_lab import compiler, robust04_exhaustive, thinkqe_robust04


def test_thinkqe_robust04_config_valid_and_dev_only():
    config = thinkqe_robust04._load_config()
    assert config["campaign"] == "thinkqe-robust04-dev-v1"
    assert config["split"] == "dev"
    assert config["dev_subset"]["size"] == 10
    assert config["execution"]["max_queries_per_topic"] == 8
    assert config["reasoning"]["provider"] == "local"
    assert "loopback" in config["reasoning"]["transport"].lower()
    assert "held-out" in config["protocol"]["heldout"].lower()
    budget = {"max_queries_per_topic": config["execution"]["max_queries_per_topic"]}
    arms = config["arms"]
    assert [arm["arm"] for arm in arms] == [
        "baseline-none", "prf-single-round", "thinkqe-local",
        "thinkqe-local-reasoning-off",
    ]
    normalized = {}
    for arm in arms:
        normalized[arm["arm"]] = compiler.validate_strategy(
            arm["strategy"], budgets=budget)
    assert normalized["baseline-none"]["rewriter"] == "none"
    assert normalized["prf-single-round"]["rewriter"] == "prf"
    for name in ("thinkqe-local", "thinkqe-local-reasoning-off"):
        params = normalized[name]["rewriter_params"]
        assert params["rounds"] == 3
        assert params["feedback_docs"] == 5
        assert params["expansion_count"] == 2
        assert params["reasoning_provider"] == "local"
    assert normalized["thinkqe-local"]["rewriter_params"]["reasoning"] is True
    assert normalized["thinkqe-local-reasoning-off"]["rewriter_params"]["reasoning"] is False
    assert compiler.required_search_queries(normalized["thinkqe-local"]) == 5
    assert compiler.required_search_queries(
        normalized["thinkqe-local-reasoning-off"]) == 5


def test_arm_outcome_reports_preflight_verified_coverage():
    scored = {
        "aggregate": {"Hit@1": 0.0, "Hit@100": 0.2},
        "n_scored": 10,
        "n_excluded_or_disqualified": 0,
        "topics": [],
    }
    attached = thinkqe_robust04._attach_verified_coverage(scored, 1.0)

    assert attached["coverage"] == 1.0
    assert "coverage" not in scored
    outcome = robust04_exhaustive._privacy_safe_strategy_result(
        0,
        "thinkqe-local",
        {
            "schema_version": 1, "source": ["filename"],
            "extractor": "tokens", "max_terms": 2,
            "fields": ["kMDItemFSName"], "operator": "OR",
            "max_queries": 1,
        },
        attached,
        {},
        (0, 0),
        (0, 0),
        None,
        {},
    )
    assert outcome["coverage"] == 1.0
    assert outcome["candidate_Hit@K"]["hits"] is None


def test_thinkqe_robust04_summary_helpers():
    assert thinkqe_robust04._num_queries_summary({}) == {"mean": 0.0, "max": 0}
    summary = thinkqe_robust04._num_queries_summary({"a": 1, "b": 5, "c": 3})
    assert summary == {"mean": 3.0, "max": 5, "min": 1}
    assert thinkqe_robust04._percent_field(
        {"hits": 4, "n": 80, "rate": 0.05}) == "4/80 = 5.00%"
    assert thinkqe_robust04._percent_field(None) == "n/a"
    assert thinkqe_robust04._p_field(None) == "n/a"
    assert thinkqe_robust04._p_field(0.125) == "0.1250"
