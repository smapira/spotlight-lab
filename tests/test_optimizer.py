"""T3-03 optimizer tests. Offline; fake adapter, stdlib metrics."""

import json
import itertools
import re
import threading
import time
from pathlib import Path

import pytest

from spotlight_lab import benchmark, compiler, ledger, optimizer, robust04_matrix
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


def _run(
    tmp_path,
    proposer="stub",
    max_trials=4,
    wallclock_s=600,
    run_kwargs=None,
    **over,
):
    privacy_safe_outputs = over.pop("privacy_safe_outputs", False)
    manifest_overrides = over.pop("manifest_overrides", {})
    spec = _spec()
    root = tmp_path / "bench"
    benchmark.write_corpus(root, spec["files"])
    members = benchmark.build_members(benchmark.BENCHMARK_SEED, spec["files"], spec["order"], spec["topics"])
    qrels = benchmark.build_qrels(spec["topics"], {"dev": benchmark.DEV_TOPICS, "test": benchmark.TEST_TOPICS})
    manifest = _manifest(members, qrels)
    manifest.update(manifest_overrides)
    texts = {rel: body for rel, body in spec["files"].items()}
    cfg = _opt_config(**over)
    cfg["budgets"] = dict(
        cfg["budgets"],
        max_trials=max_trials,
        max_wallclock_s=wallclock_s,
    )
    out = tmp_path / f"out-{proposer}"
    summary = optimizer.run_campaign(
        optimize_config=cfg, base_manifest=manifest, dev_qrels=qrels["dev"],
        corpus_texts=texts, corpus_root=root, corpus_snapshot=members["spec_digest"],
        qrels_sha256=benchmark.qrels_hash(qrels["dev"]), coverage=1.0, os_build="test-build",
        out_dir=out, search_fn=_fake_search_factory(root, spec["files"]),
        baseline_strategy=BASELINE, proposer_name=proposer, seed=20261216,
        use_ir_measures=False, privacy_safe_outputs=privacy_safe_outputs,
        **(run_kwargs or {}))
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


def test_robust04_expanded_matrix_covers_declared_axes_and_selected_pairs():
    matrix = robust04_matrix.build_search_matrix()
    hashes = [compiler.strategy_hash(strategy) for strategy in matrix]
    summary = robust04_matrix.design_summary()

    assert len(matrix) == 99
    assert len(set(hashes)) == 99
    assert summary["usable_design_product"] == 161280
    assert summary["schema_values_product"] == 9792000
    assert {strategy["max_terms"] for strategy in matrix} == set(range(1, 33))
    assert {strategy["extractor"] for strategy in matrix} == {"tokens", "tfidf"}
    assert {strategy["operator"] for strategy in matrix} == {"AND", "OR"}
    assert {strategy["match"] for strategy in matrix} == set(compiler.ALLOWED_MATCHES)
    assert {strategy["modifiers"] for strategy in matrix} == set(compiler.ALLOWED_MODIFIERS)
    assert {tuple(strategy["fields"]) for strategy in matrix} == {
        (field,) for field in compiler.ALLOWED_ATTRIBUTES
    } | {("kMDItemFSName", "kMDItemTextContent")}
    assert all("metadata" not in strategy["source"] for strategy in matrix)
    assert {tuple(strategy["source"]) for strategy in matrix} == {
        tuple(combo)
        for size in range(1, 4)
        for combo in itertools.combinations(("filename", "body", "dir"), size)
    }

    matrix_by_pair = {
        (strategy["extractor"], strategy["max_terms"])
        for strategy in matrix
    }
    assert matrix_by_pair == {
        (extractor, terms)
        for extractor in compiler.ALLOWED_EXTRACTORS
        for terms in range(1, 33)
    }
    assert {
        (strategy["match"], strategy["modifiers"])
        for strategy in matrix
    } == {
        (match, modifiers)
        for match in compiler.ALLOWED_MATCHES
        for modifiers in compiler.ALLOWED_MODIFIERS
    }
    assert {
        (strategy["extractor"], strategy["operator"])
        for strategy in matrix
    } == {
        (extractor, operator)
        for extractor in compiler.ALLOWED_EXTRACTORS
        for operator in compiler.ALLOWED_OPERATORS
    }


def test_robust04_full_config_has_no_trial_or_wallclock_cutoff():
    config = json.loads(
        Path("configs/optimize-robust04-expanded-dev-v1.json").read_text()
    )
    assert config["split"] == "dev"
    assert config["execution"]["mode"] == "streaming-cartesian"
    assert config["execution"]["strategy_limit"] is None
    assert config["execution"]["wallclock_limit_s"] is None
    assert config["search_space"]["expected_validated_strategies"] == 6_345_216_000
    assert config["workspace"]["cli_option"] == "--workspace"
    assert config["workspace"]["environment_variables_required"] is False
    assert config["llm"] is False
    assert config["heldout"].startswith("prohibited")
    assert config["max_search_workers"] == 4
    assert config["max_search_paths"] == 101


def test_paired_baseline_comparison_is_aggregate_only():
    baseline = [
        {"topic_id": "private-topic-candidate-hit", "status": "scored",
         "metrics": {"Hit@100": 0, "Hit@1": 0, "MRR@100": 0.0}},
        {"topic_id": "private-topic-baseline-hit", "status": "scored",
         "metrics": {"Hit@100": 1, "Hit@1": 1, "MRR@100": 0.5}},
        {"topic_id": "private-topic-unscored", "status": "excluded",
         "metrics": {}},
    ]
    candidate = [
        {"topic_id": "private-topic-candidate-hit", "status": "scored",
         "metrics": {"Hit@100": 1, "Hit@1": 1, "MRR@100": 1.0}},
        {"topic_id": "private-topic-baseline-hit", "status": "scored",
         "metrics": {"Hit@100": 0, "Hit@1": 0, "MRR@100": 0.0}},
        {"topic_id": "private-topic-unscored", "status": "excluded",
         "metrics": {}},
    ]

    paired = optimizer._paired_baseline_comparison(
        baseline, candidate, k=100)
    encoded = json.dumps(paired)

    assert paired["n_paired"] == 2
    assert paired["excluded"] == 1
    assert paired["hit_at_100"]["candidate_only_hits"] == 1
    assert paired["hit_at_100"]["baseline_only_hits"] == 1
    assert paired["hit_at_100"]["mcnemar_exact_two_sided_p"] == 1.0
    assert paired["hit_at_1"]["candidate_only_hits"] == 1
    assert paired["mrr_at_100"]["mean_paired_delta"] == 0.25
    assert paired["mrr_at_100"]["candidate_better"] == 1
    assert paired["mrr_at_100"]["baseline_better"] == 1
    assert "private-topic" not in encoded

    errored = optimizer._paired_baseline_comparison(
        baseline,
        candidate,
        k=100,
        candidate_error_ids={"private-topic-candidate-hit"},
    )
    assert errored["n_paired"] == 1
    assert errored["excluded"] == 2
    assert errored["hit_at_100"]["baseline_only_hits"] == 1
    assert "private-topic" not in json.dumps(errored)


def test_selection_is_deterministic_hit_then_mrr(tmp_path):
    # Improvement adopts; tie/non-improvement rejects with reason.
    summary, out = _run(tmp_path, proposer="stub", max_trials=6)
    rows = ledger.load_ledger(out / "ledger.jsonl")
    accepted = [r for r in rows if r["decision"] == "accepted"]
    hits = [r["metrics"]["aggregate"]["Hit@100"] for r in accepted]
    assert hits == sorted(hits)  # never regresses


def test_privacy_safe_optimizer_persists_aggregates_only(tmp_path):
    summary, out = _run(tmp_path, proposer="grid", max_trials=2,
                        privacy_safe_outputs=True,
                        base_manifest="/Users/example/private/manifest.json",
                        base_corpus_root="/Volumes/private/corpus",
                        members="/private/member-ids.json",
                        qrels_dev="/private/qrels.json",
                        manifest_overrides={
                            "adapter": "mdfind -onlyin /Users/example/private/corpus",
                        })
    assert summary["n_trials"] == 3
    rows = ledger.load_ledger(out / "ledger.jsonl")
    assert rows
    for row in rows:
        assert row["queries"] == {}
        assert row["outputs_ref"] == {}
        assert "topic_errors" not in row
        assert "expansion" not in row
        assert "split_topics" not in row["dataset"]
        if "paired_baseline_comparison" in row.get("metrics", {}):
            assert row["metrics"]["paired_baseline_comparison"]["n_paired"] == 8
            assert "FB-EN-" not in json.dumps(
                row["metrics"]["paired_baseline_comparison"])
    assert any("paired_baseline_comparison" in row.get("metrics", {})
               for row in rows[1:])
    artifact_text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in out.iterdir() if path.is_file())
    assert "FB-EN-" not in artifact_text
    assert "bmk-en-01-harbor-invoice-src.txt" not in artifact_text
    assert "harbor" not in artifact_text
    assert "/Users/example" not in artifact_text
    assert "/Volumes/private" not in artifact_text
    assert "/private/" not in artifact_text
    best = json.loads((out / "best.json").read_text(encoding="utf-8"))
    assert best["corpus_snapshot"]
    assert len(best["qrels_sha256"]) == 16
    frozen = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert frozen["search_space_size"] == 32
    assert frozen["optimize_config"]["search_space_size"] == 32
    assert "search_space" not in frozen["optimize_config"]


def test_privacy_safe_report_counts_space_without_emitting_dimensions():
    terms = (
        "private-source-alpha",
        "private-source-beta",
        "private-extractor-one",
        "private-extractor-two",
    )
    original = _opt_config(search_space={
        "source": [["private-source-alpha"], ["private-source-beta"]],
        "extractor": ["private-extractor-one", "private-extractor-two"],
    })
    safe = optimizer._safe_optimize_config(original)

    report = optimizer.build_report(
        {"campaign": "synthetic", "proposer": "stub"},
        safe,
        {},
        "synthetic-os",
        "synthetic-snapshot",
        1.0,
        privacy_safe_outputs=True,
    )

    assert safe["search_space_size"] == 4
    assert "search_space" not in safe
    assert "- search_space size: 4 combos" in report
    assert all(term not in report and term not in json.dumps(safe)
               for term in terms)


def test_privacy_safe_ledger_latency_remains_available_for_selection():
    row = {
        "metrics": {"aggregate": {"Hit@100": 0.5, "MRR@100": 0.2}},
        "latency_s": {"mean": 0.03, "p50": 0.02, "p95": 0.07},
    }
    restored = optimizer._metrics_from_ledger_row(row)
    assert restored["latency_s"]["mean"] == 0.03
    faster = {
        "aggregate": {"Hit@100": 0.5, "MRR@100": 0.2},
        "latency_s": {"mean": 0.01, "p50": 0.01, "p95": 0.02},
    }
    assert benchmark.evaluator.compare_for_selection(
        faster, restored, 100) > 0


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


def test_wallclock_budget_stops_before_next_proposal(tmp_path):
    summary, _out = _run(
        tmp_path=tmp_path,
        proposer="stub",
        max_trials=2,
        wallclock_s=1,
        run_kwargs={"clock": lambda: 0.0, "idf": {}, "initial_elapsed_s": 1.1},
    )
    assert summary["n_trials"] == 1  # required baseline anchor only
    assert summary["stop_reason"].startswith("wallclock")
    assert summary["budget_consumption"]["wallclock_s"] >= 1.1


def test_parallel_topic_search_is_bounded_and_deterministic(tmp_path):
    spec = _spec()
    root = tmp_path / "bench"
    benchmark.write_corpus(root, spec["files"])
    qrels = benchmark.build_qrels(
        spec["topics"], {"dev": benchmark.DEV_TOPICS}
    )["dev"]
    search = _fake_search_factory(root, spec["files"])
    active = 0
    peak_active = 0
    lock = threading.Lock()

    def tracked_search(root_arg, query):
        nonlocal active, peak_active
        with lock:
            active += 1
            peak_active = max(peak_active, active)
        try:
            time.sleep(0.01)
            return search(root_arg, query)
        finally:
            with lock:
                active -= 1

    serial = optimizer._execute_strategy(
        BASELINE,
        dev_qrels=qrels,
        corpus_texts=dict(spec["files"]),
        corpus_root=root,
        search_fn=tracked_search,
        k=100,
        idf={},
        max_search_workers=1,
    )
    serial_peak = peak_active
    peak_active = 0
    parallel = optimizer._execute_strategy(
        BASELINE,
        dev_qrels=qrels,
        corpus_texts=dict(spec["files"]),
        corpus_root=root,
        search_fn=tracked_search,
        k=100,
        idf={},
        max_search_workers=4,
    )

    assert serial_peak == 1
    assert 1 < peak_active <= 4
    for index in (0, 1, 3, 4, 5):
        assert parallel[index] == serial[index]
