"""Tests for the synthetic offline ThinkQE-inspired evaluation harness."""

import copy
import json
from pathlib import Path

import pytest

from spotlight_lab import spotlight, thinkqe_eval


def test_fixture_is_deterministic_and_synthetic():
    first = thinkqe_eval.build_fixture()
    second = thinkqe_eval.build_fixture()
    assert first == second
    assert first["version"] == thinkqe_eval.FIXTURE_VERSION
    assert first["synthetic"] is True
    assert len(first["topics"]) == 6
    assert len(first["texts"]) >= 30
    # No real-corpus paths/ids: every relpath is a synthetic tqNN name.
    for rel in first["texts"]:
        assert rel.startswith("tq")


def test_protocol_config_validates_and_covers_required_ablations():
    protocol = thinkqe_eval.load_protocol()
    assert protocol["campaign"] == thinkqe_eval.CAMPAIGN
    assert protocol["protocol"]["primary_metric"] == "Hit@10"
    assert protocol["protocol"]["baseline_arm"] == "baseline-none"
    arms = {arm["arm"]: arm for arm in protocol["arms"]}
    assert "baseline-none" in arms and "prf-single-round" in arms
    canonical = arms["thinkqe-r3-reasoning-on"]["strategy"]
    assert canonical["rewriter"] == "thinkqe"
    assert canonical["query_mode"] == "rewriter-branches"
    params = canonical["rewriter_params"]
    assert params["reasoning"] is True
    assert params["reasoning_provider"] == "stub"
    assert params["rounds"] == 3
    ablation_names = {item["name"] for item in protocol["ablations"]}
    assert "reasoning_on_off" in ablation_names
    for name in ("redundancy_filter_on_off", "accumulate_on_off",
                 "rounds_3_vs_1", "expansion_count_1_vs_2",
                 "base_branch_on_off",
                 "branch_order_base_vs_expanded_first"):
        assert name in ablation_names


def test_protocol_rejects_bad_config(tmp_path):
    protocol = thinkqe_eval.load_protocol()
    bad = copy.deepcopy(protocol)
    bad["campaign"] = "other"
    path = tmp_path / "bad1.json"
    path.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError, match="campaign"):
        thinkqe_eval.load_protocol(path)
    bad = copy.deepcopy(protocol)
    bad["arms"].append(copy.deepcopy(bad["arms"][0]))
    path = tmp_path / "bad2.json"
    path.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate arm"):
        thinkqe_eval.load_protocol(path)
    bad = copy.deepcopy(protocol)
    bad["ablations"][0]["off"] = "missing-arm"
    path = tmp_path / "bad3.json"
    path.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError, match="ablation"):
        thinkqe_eval.load_protocol(path)


def test_evaluation_discriminates_thinkqe_components_aggregate_only(
        monkeypatch):
    # The harness must never call the host adapter or a subprocess.
    def forbidden(*args, **kwargs):
        raise AssertionError("host search must not be used by synthetic eval")

    monkeypatch.setattr(spotlight, "search", forbidden)

    result = thinkqe_eval.run_evaluation()
    arms = {arm["arm"]: arm for arm in result["arms"]}
    baseline = arms["baseline-none"]["metrics"]["Hit@10"]
    canonical = arms["thinkqe-r3-reasoning-on"]["metrics"]["Hit@10"]
    prf = arms["prf-single-round"]["metrics"]["Hit@10"]
    assert baseline["hits"] == 2 and baseline["n"] == 6
    assert prf["hits"] == 4 and prf["n"] == 6
    assert canonical["hits"] == 6 and canonical["n"] == 6
    assert all(arm["within_budget"] for arm in result["arms"])
    assert all(arm["n_excluded_or_disqualified"] == 0
               for arm in result["arms"])
    assert all(arm["n_error_topics"] == 0 for arm in result["arms"])
    # Stub reasoning provenance is labelled non-real and unmeasured-LLM.
    reasoning = arms["thinkqe-r3-reasoning-on"]["reasoning"]
    assert reasoning["provider"] == "stub"
    assert reasoning["real_reasoning"] is False
    assert reasoning["measured"] is True
    assert reasoning["tokens"] == 0 and reasoning["cost"] == 0.0
    assert arms["thinkqe-r3-reasoning-off"]["reasoning"]["provider"] == "ablation"
    assert arms["baseline-none"]["reasoning"] is None
    ablations = {item["name"]: item for item in result["ablations"]}
    for name in ("reasoning_on_off", "redundancy_filter_on_off",
                 "accumulate_on_off", "rounds_3_vs_1"):
        ablation = ablations[name]
        assert ablation["on_rate"] == 1.0
        assert ablation["off_rate"] == 4 / 6
        assert ablation["paired_primary"]["candidate_only"] == 2
        assert ablation["paired_primary"]["baseline_only"] == 0
    # Aggregate-only: no per-topic rows, relpaths, or terms in the result.
    serialized = json.dumps(result, ensure_ascii=False)
    for forbidden_value in ("TQ-01", "tq01arel.txt", "bridge03",
                            "distract03", "hop05", ".txt"):
        assert forbidden_value not in serialized
    assert "_topic_hits" not in serialized
    assert "topic_id" not in serialized


def test_evaluation_is_reproducible_and_report_files_are_aggregate(
        tmp_path):
    first = thinkqe_eval.run_evaluation()
    second = thinkqe_eval.run_evaluation()
    assert first == second
    files = thinkqe_eval.write_report(tmp_path, first)
    assert [Path(path).name for path in files] == ["report.json", "report.md"]
    payload = json.loads((tmp_path / "report.json").read_text())
    assert payload["campaign"] == thinkqe_eval.CAMPAIGN
    markdown = (tmp_path / "report.md").read_text()
    assert "Hit@10" in markdown and "Limitations" in markdown
    assert "Privacy" in markdown and "Ablations" in markdown
    assert ".txt" not in markdown and "TQ-0" not in markdown


def test_cli_writes_report(tmp_path, capsys):
    out = tmp_path / "eval"
    assert thinkqe_eval.main(["--out-dir", str(out)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["campaign"] == thinkqe_eval.CAMPAIGN
    assert printed["primary_metric"] == "Hit@10"
    assert (out / "report.json").exists()
    assert (out / "report.md").exists()
    payload = json.loads((out / "report.json").read_text())
    assert payload["fixture"]["synthetic"] is True
    assert payload["privacy"].startswith("Aggregate-only")
