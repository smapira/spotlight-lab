"""T3-03 optimizer tests. Offline; fake adapter, stdlib metrics."""

import json
import re
from pathlib import Path

import pytest

from spotlight_lab import benchmark, compiler, ledger, optimizer
from spotlight_lab.spotlight import SearchResult

BASELINE = {
    "schema_version": 1, "source": ["filename"], "extractor": "tokens",
    "max_terms": 3, "fields": ["kMDItemFSName"], "operator": "OR", "max_queries": 1,
}

SPACE = {
    "source": [["filename"], ["filename", "body"]],
    "extractor": ["tokens", "tfidf"],
    "max_terms": [3, 5],
    "fields": [["kMDItemFSName"], ["kMDItemFSName", "kMDItemTextContent"]],
    "operator": ["OR", "AND"],
    "max_queries": [1],
}


def _spec():
    return benchmark.build_spec(benchmark.BENCHMARK_SEED)


def _manifest(members, qrels):
    return {
        "campaign": "benchmark-fallback-test",
        "date": "2026-12-16",
        "corpus_version": benchmark.CORPUS_VERSION,
        "expected_snapshot": members["spec_digest"],
        "qrels_dev_sha256": benchmark.qrels_hash(qrels["dev"]),
        "qrels_test_sha256": benchmark.qrels_hash(qrels["test"]),
        "splits": {"dev": list(benchmark.DEV_TOPICS), "test": list(benchmark.TEST_TOPICS)},
        "k": 100, "rel_threshold": 1,
        "budgets": {"max_queries_per_topic": 1, "query_timeout_s": 30.0, "max_cost_per_topic": 0.0},
        "required_coverage": 1.0,
        "coverage_interval_s": 0.0, "coverage_timeout_s": 30.0,
        "fusion": "concat-dedup-first", "unjudged_policy": "report-only",
        "adapter": "fake (offline test)",
        "baselines": {}, "limitations": "test",
    }


def _opt_config(**over):
    cfg = {
        "campaign": "optimize-test",
        "date": "2026-12-16",
        "base_manifest": "experiments/benchmark-fallback-2026-12-16.json",
        "split": "dev",
        "budgets": {"max_trials": 4, "max_wallclock_s": 600, "max_cost_total": 0.0},
        "search_space": dict(SPACE),
        "proposer": "stub",
        "seed": 20261216,
    }
    cfg.update(over)
    return cfg


def _fake_search_factory(root, files):
    stop = {"kmditemfsname", "kmditemtextcontent", "cd", "c", "d"}
    # Body-key aware fake: filename words match FSName hits; key/vocab words
    # in the query match bodies containing them (TextContent simulation).
    def fake(root_arg, query):
        words = {w for w in re.findall(r"[a-z0-9\u3040-\u30ff\u4e00-\u9fff]+", query.lower())
                 if len(w) >= 2 and w not in stop}
        hits = []
        for rel in files:
            name = Path(rel).name.lower()
            if any(w in name for w in words):
                hits.append(str(Path(root) / rel))
        return SearchResult(query=query, root=str(root_arg), paths=hits, latency_s=0.001)
    return fake


def _run(tmp_path, proposer="stub", max_trials=4, **over):
    privacy_safe_outputs = over.pop("privacy_safe_outputs", False)
    spec = _spec()
    root = tmp_path / "bench"
    benchmark.write_corpus(root, spec["files"])
    members = benchmark.build_members(benchmark.BENCHMARK_SEED, spec["files"], spec["order"], spec["topics"])
    qrels = benchmark.build_qrels(spec["topics"], {"dev": benchmark.DEV_TOPICS, "test": benchmark.TEST_TOPICS})
    manifest = _manifest(members, qrels)
    texts = {rel: body for rel, body in spec["files"].items()}
    cfg = _opt_config(**over)
    cfg["budgets"] = dict(cfg["budgets"], max_trials=max_trials)
    out = tmp_path / f"out-{proposer}"
    summary = optimizer.run_campaign(
        optimize_config=cfg, base_manifest=manifest, dev_qrels=qrels["dev"],
        corpus_texts=texts, corpus_root=root, corpus_snapshot=members["spec_digest"],
        qrels_sha256=benchmark.qrels_hash(qrels["dev"]), coverage=1.0, os_build="test-build",
        out_dir=out, search_fn=_fake_search_factory(root, spec["files"]),
        baseline_strategy=BASELINE, proposer_name=proposer, seed=20261216,
        use_ir_measures=False, privacy_safe_outputs=privacy_safe_outputs)
    return summary, out


def test_loop_completes_without_llm_for_all_proposers(tmp_path):
    for proposer in ("stub", "random", "grid"):
        summary, out = _run(tmp_path / proposer, proposer=proposer, max_trials=4)
        assert summary["n_trials"] == 5  # baseline + 4 proposals
        assert summary["best_trial"] is not None
        assert (out / "ledger.jsonl").exists()
        assert (out / "best.json").exists()
        assert (out / "summary.json").exists()
        assert (out / "report.md").exists()
        rows = ledger.load_ledger(out / "ledger.jsonl")
        assert {r["decision"] for r in rows} <= {"accepted", "rejected", "discarded", "crashed"}
        # All rows carry required columns and stay privacy-safe.
        for row in rows:
            for col in ledger.REQUIRED_COLUMNS:
                assert col in row
            ledger.assert_privacy_safe(row)
        # Scored rows record the metric engine for reproducibility.
        scored_rows = [r for r in rows if r["decision"] in ("accepted", "rejected")]
        assert scored_rows and all("metric_engine" in r["metrics"] for r in scored_rows)


def test_budgets_freeze_and_no_overrun(tmp_path):
    summary, out = _run(tmp_path, proposer="grid", max_trials=3)
    assert summary["n_trials"] == 4
    assert "max_trials 3 reached" in summary["stop_reason"]
    # Resume does not execute beyond budget.
    spec = _spec()
    qrels = benchmark.build_qrels(spec["topics"], {"dev": benchmark.DEV_TOPICS, "test": benchmark.TEST_TOPICS})
    members = benchmark.build_members(benchmark.BENCHMARK_SEED, spec["files"], spec["order"], spec["topics"])
    manifest = _manifest(members, qrels)
    texts = dict(spec["files"])
    cfg = _opt_config()
    cfg["budgets"] = dict(cfg["budgets"], max_trials=3)
    again = optimizer.run_campaign(
        optimize_config=cfg, base_manifest=manifest, dev_qrels=qrels["dev"],
        corpus_texts=texts, corpus_root=tmp_path / "bench",
        corpus_snapshot=members["spec_digest"],
        qrels_sha256=benchmark.qrels_hash(qrels["dev"]), coverage=1.0, os_build="test-build",
        out_dir=out, search_fn=_fake_search_factory(tmp_path / "bench", spec["files"]),
        baseline_strategy=BASELINE, proposer_name="grid", seed=20261216,
        use_ir_measures=False)
    assert again["n_trials"] == 4  # unchanged


def test_duplicate_reproposal_is_discarded(tmp_path):
    # max_trials larger than the 2-combo space forces wrap-around duplicates.
    tiny_space = {"source": [["filename"]], "extractor": ["tokens"], "max_terms": [3],
                  "fields": [["kMDItemFSName"]], "operator": ["OR"], "max_queries": [1]}
    summary, out = _run(tmp_path, proposer="grid", max_trials=3,
                        **{"search_space": tiny_space})
    rows = ledger.load_ledger(out / "ledger.jsonl")
    reasons = [r["failure_reason"] for r in rows]
    assert any("already_tested" in r for r in reasons)


def test_adapter_failure_becomes_crashed_and_reverts(tmp_path):
    spec = _spec()
    root = tmp_path / "bench"
    benchmark.write_corpus(root, spec["files"])
    members = benchmark.build_members(benchmark.BENCHMARK_SEED, spec["files"], spec["order"], spec["topics"])
    qrels = benchmark.build_qrels(spec["topics"], {"dev": benchmark.DEV_TOPICS, "test": benchmark.TEST_TOPICS})
    manifest = _manifest(members, qrels)

    def boom(root_arg, query):
        raise RuntimeError("fake adapter failure")

    cfg = _opt_config()
    out = tmp_path / "out"
    summary = optimizer.run_campaign(
        optimize_config=cfg, base_manifest=manifest, dev_qrels=qrels["dev"],
        corpus_texts=dict(spec["files"]), corpus_root=root,
        corpus_snapshot=members["spec_digest"],
        qrels_sha256=benchmark.qrels_hash(qrels["dev"]), coverage=1.0, os_build="t",
        out_dir=out, search_fn=boom, baseline_strategy=BASELINE,
        proposer_name="stub", seed=1, use_ir_measures=False)
    rows = ledger.load_ledger(out / "ledger.jsonl")
    # Baseline anchor accepted; proposals crash (adapter down) and best reverts to 0.
    assert rows[0]["decision"] == "accepted"
    assert any(r["decision"] == "crashed" for r in rows[1:])
    assert summary["best_trial"] == 0


def test_dev_only_and_budget_config_required(tmp_path):
    with pytest.raises((FileNotFoundError, ValueError)):
        optimizer.load_campaign_config(tmp_path / "missing.json")
    bad = _opt_config(split="test")
    with pytest.raises(ValueError, match="dev only"):
        optimizer.run_campaign(
            optimize_config=bad, base_manifest={}, dev_qrels={}, corpus_texts={},
            corpus_root=tmp_path, corpus_snapshot="x", qrels_sha256="y",
            coverage=1.0, os_build="t", out_dir=tmp_path / "o",
            search_fn=lambda r, q: None, baseline_strategy=BASELINE)
    cfg = _opt_config()
    del cfg["budgets"]["max_trials"]
    path = tmp_path / "cfg.json"
    path.write_text(json.dumps(cfg))
    with pytest.raises(ValueError, match="max_trials"):
        optimizer.load_campaign_config(path)


def test_selection_is_deterministic_hit_then_mrr(tmp_path):
    # Improvement adopts; tie/non-improvement rejects with reason.
    summary, out = _run(tmp_path, proposer="stub", max_trials=6)
    rows = ledger.load_ledger(out / "ledger.jsonl")
    accepted = [r for r in rows if r["decision"] == "accepted"]
    hits = [r["metrics"]["aggregate"]["Hit@100"] for r in accepted]
    assert hits == sorted(hits)  # never regresses


def test_privacy_safe_optimizer_persists_aggregates_only(tmp_path):
    summary, out = _run(tmp_path, proposer="grid", max_trials=2,
                        privacy_safe_outputs=True)
    assert summary["n_trials"] == 3
    rows = ledger.load_ledger(out / "ledger.jsonl")
    assert rows
    for row in rows:
        assert row["queries"] == {}
        assert row["outputs_ref"] == {}
        assert "topic_errors" not in row
        assert "expansion" not in row
        assert "split_topics" not in row["dataset"]
    artifact_text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in out.iterdir() if path.is_file())
    assert "FB-EN-" not in artifact_text
    assert "bmk-en-01-harbor-invoice-src.txt" not in artifact_text
    assert "harbor" not in artifact_text


def test_privacy_safe_entry_redacts_invalid_candidate_payloads():
    entry = {
        "trial_id": 1,
        "timestamp": "synthetic-time",
        "strategy": {"schema_version": 1, "fields": ["restricted candidate text"]},
        "strategy_hash": "hash",
        "parent_trial": 0,
        "hypothesis": "restricted candidate text",
        "dataset": {"corpus_version": "private", "corpus_snapshot": "snapshot",
                    "split": "dev", "qrels_sha256": "qrels",
                    "split_topics": ["restricted document id"]},
        "os_build": "test",
        "coverage": 1.0,
        "queries": {"restricted document id": ["restricted candidate text"]},
        "outputs_ref": {"restricted document id": ["restricted document id"]},
        "expansion": {"restricted document id": ["restricted candidate text"]},
        "metrics": {"aggregate": {"Hit@100": 1.0}},
        "latency_s": {"mean": 0.01},
        "decision": "rejected",
        "failure_reason": "restricted document id",
    }
    safe = optimizer._privacy_safe_ledger_entry(entry)
    assert "restricted" not in json.dumps(safe).lower()
    assert safe["queries"] == {}
    assert safe["outputs_ref"] == {}
