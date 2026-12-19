import json
import os
import re
import stat
from pathlib import Path

import pytest

from spotlight_lab import compiler, features, robust04_covering as covering
from spotlight_lab import robust04_covering_runner as runner
from spotlight_lab.spotlight import SearchResult

DOCS = {
    "alpha.txt": "alpha beta gamma",
    "beta.txt": "beta gamma delta",
    "gamma.txt": "gamma delta epsilon",
}
STOP = {
    "kmditemfsname", "kmditemtextcontent", "cd", "c", "d", "or", "and",
}


def _fixture(tmp_path):
    root = tmp_path / "corpus"
    root.mkdir()
    for relpath, body in DOCS.items():
        (root / relpath).write_text(body, encoding="utf-8")
    dev_qrels = {
        "private-topic-alpha": {
            "source": "alpha.txt",
            "relevant": {"gamma.txt": 1},
        },
        "private-topic-beta": {
            "source": "beta.txt",
            "relevant": {"alpha.txt": 1},
        },
    }
    manifest = {
        "expected_snapshot": "synthetic-snapshot",
        "k": 100,
        "rel_threshold": 1,
        "budgets": {
            "max_queries_per_topic": 8,
            "query_timeout_s": 30.0,
            "max_cost_per_topic": 0.0,
        },
        "required_coverage": 1.0,
        "fusion": "concat-dedup-first",
        "unjudged_policy": "report-only",
    }
    return root, dev_qrels, manifest


def _fake_search_factory(*, calls=None, timeout_on=None, fail_on=None):
    def fake(root_arg, query):
        if calls is not None:
            calls.append(query)
        if timeout_on and timeout_on in query:
            return SearchResult(
                query=query,
                root=str(root_arg),
                paths=[],
                latency_s=0.002,
                returncode=-1,
                timed_out=True,
            )
        if fail_on and fail_on in query:
            return SearchResult(
                query=query,
                root=str(root_arg),
                paths=[],
                latency_s=0.002,
                returncode=2,
            )
        words = {
            word for word in re.findall(r"[a-z0-9]+", query.lower())
            if len(word) >= 2 and word not in STOP
        }
        hits = []
        for relpath, body in DOCS.items():
            name = Path(relpath).name.lower()
            if any(word in name or word in body.lower() for word in words):
                hits.append(str(Path(root_arg) / relpath))
        return SearchResult(
            query=query,
            root=str(root_arg),
            paths=hits,
            latency_s=0.001,
        )
    return fake


def _strategy(**overrides):
    raw = dict(covering.BASELINE_ANCHOR)
    raw.update(overrides)
    return compiler.validate_strategy(raw, budgets={"max_queries_per_topic": 8})


def _items(strategies):
    return [
        {
            "ordinal": index,
            "strategy_id": f"s{index:010d}",
            "strategy": strategy,
            "stage": "test",
        }
        for index, strategy in enumerate(strategies)
    ]


def _make_cache(tmp_path, root):
    run_dir = tmp_path / "run"
    run_dir.mkdir(exist_ok=True, parents=True)
    cache = runner.PrivateCoveringQueryCache(
        run_dir / "cache.sqlite3",
        corpus_snapshot="synthetic-snapshot",
        index_snapshot="synthetic-index",
        corpus_root=root,
    )
    return run_dir, cache


def test_execute_sequence_scores_pairs_reuses_cache_and_projects_coverage(tmp_path):
    root, dev_qrels, manifest = _fixture(tmp_path)
    run_dir, cache = _make_cache(tmp_path, root)
    baseline = _strategy()
    body_strategy = _strategy(
        source=["body"],
        fields=["kMDItemTextContent"],
        max_terms=3,
        max_queries=1,
    )
    body_mq8 = dict(body_strategy, max_queries=8)
    metadata_error = _strategy(
        source=["metadata"],
        fields=["kMDItemTextContent"],
    )
    strategies = [baseline, body_strategy, body_mq8, metadata_error]
    items = _items(strategies)
    journal = runner.CoveringShardJournal(
        run_dir, 0, 0, len(items), len(items),
        campaign="test-campaign", fingerprint="fingerprint-a",
    )
    calls = []
    search_fn = _fake_search_factory(calls=calls)
    cache.search_fn = search_fn
    progress = []
    aggregate, _elapsed = runner._execute_covering_sequence(
        items=items,
        journal=journal,
        cache=cache,
        dev_qrels=dev_qrels,
        corpus_texts=DOCS,
        corpus_root=root,
        search_fn=search_fn,
        idf=features.build_idf(DOCS),
        scoring_manifest=manifest,
        corpus_snapshot="synthetic-snapshot",
        coverage=1.0,
        baseline_strategy=baseline,
        shard=0,
        shard_count=1,
        total=len(items),
        checkpoint_every=1,
        execution_settings=runner.EXECUTION_SETTINGS,
        progress_fn=progress.append,
    )
    cache.close()

    assert aggregate["strategy_outcomes"] == 4
    assert aggregate["coverage_observations"] == 4
    assert aggregate["coverage_sum"] == pytest.approx(4.0)
    assert aggregate["baseline"] is not None
    assert aggregate["baseline"]["coverage"] == 1.0
    assert aggregate["baseline"]["n_scored"] == 2
    assert aggregate["baseline"]["candidate_Hit@K"]["hits"] == 1
    assert aggregate["baseline"]["primary_Hit@1"]["hits"] == 1
    assert aggregate["errors"] == 2
    assert aggregate["error_strategies"] == 0
    # Baseline + body queries are shared by the anchor and max_queries=8 duplicate.
    assert len(calls) == 4
    assert aggregate["cache_misses"] == 2
    assert aggregate["cache_hits"] == 4
    assert cache.misses == 4
    assert cache.hits == 4
    best = aggregate["best"]
    assert best is not None
    # The first two body candidates have identical metrics; latency becomes
    # the deterministic tie-break input only after equal hit/MRR values.
    assert best["ordinal"] in (1, 2)
    assert best["strategy_hash"] in {
        compiler.strategy_hash(body_strategy),
        compiler.strategy_hash(body_mq8),
    }
    assert best["strategy_id"] == f"s{best['ordinal']:010d}"
    assert best["primary_Hit@1"] == {
        "metric": "Hit@1", "rate": 0.5, "hits": 1, "n": 2,
    }
    assert best["candidate_Hit@K"] == {
        "metric": "Candidate Hit@100", "rate": 1.0, "hits": 2, "n": 2,
    }
    paired = best["paired_baseline"]
    assert paired["hit_at_100"]["candidate_only_hits"] == 1
    assert paired["hit_at_100"]["baseline_only_hits"] == 0
    assert paired["hit_at_100"]["both_hit"] == 1
    assert paired["hit_at_100"]["neither_hit"] == 0
    assert paired["hit_at_100"]["paired_delta"] == 0.5
    assert paired["hit_at_1"]["candidate_only_hits"] == 0
    assert paired["hit_at_1"]["baseline_only_hits"] == 0
    assert paired["hit_at_1"]["both_hit"] == 1
    assert paired["hit_at_1"]["neither_hit"] == 1

    # Aggregate-only durable artifacts contain no topic IDs, paths, terms, or queries.
    log_text = (run_dir / "shard-00000.covering.jsonl").read_text(encoding="utf-8")
    for private_value in (
        "private-topic-alpha", "private-topic-beta", "gamma.txt",
        "alpha.txt", "kMDItem", "TextContent", "FSName",
    ):
        assert private_value not in log_text
    assert "private-topic" not in json.dumps(progress, sort_keys=True)
    assert len(log_text.splitlines()) == 4
    assert stat.S_IMODE((run_dir / "shard-00000.covering.jsonl").stat().st_mode) & 0o077 == 0
    assert stat.S_IMODE((run_dir / "cache.sqlite3").stat().st_mode) & 0o077 == 0
    reopened = runner.CoveringShardJournal(
        run_dir, 0, 0, len(items), len(items),
        campaign="test-campaign", fingerprint="fingerprint-a",
    )
    assert reopened.next_ordinal == len(items)
    assert reopened.aggregate["strategy_outcomes"] == 4
    with pytest.raises(ValueError, match="fingerprint"):
        runner.CoveringShardJournal(
            run_dir, 0, 0, len(items), len(items),
            campaign="test-campaign", fingerprint="fingerprint-b",
        )

    # Re-running a completed journal skips every strategy outcome and only
    # re-evaluates the baseline from cached raw results.
    resumed_cache = runner.PrivateCoveringQueryCache(
        run_dir / "cache.sqlite3",
        corpus_snapshot="synthetic-snapshot",
        index_snapshot="synthetic-index",
        corpus_root=root,
    )
    resumed_cache.search_fn = search_fn
    resumed_aggregate, _ = runner._execute_covering_sequence(
        items=items,
        journal=reopened,
        cache=resumed_cache,
        dev_qrels=dev_qrels,
        corpus_texts=DOCS,
        corpus_root=root,
        search_fn=search_fn,
        idf=features.build_idf(DOCS),
        scoring_manifest=manifest,
        corpus_snapshot="synthetic-snapshot",
        coverage=1.0,
        baseline_strategy=baseline,
        shard=0,
        shard_count=1,
        total=len(items),
        checkpoint_every=1,
        execution_settings=runner.EXECUTION_SETTINGS,
    )
    resumed_cache.close()
    assert len(calls) == 4
    assert resumed_aggregate["strategy_outcomes"] == 4
    assert resumed_aggregate["best"]["ordinal"] == best["ordinal"]


def test_timeout_and_nonzero_are_errors_and_not_cached(tmp_path):
    root, dev_qrels, manifest = _fixture(tmp_path)
    run_dir, cache = _make_cache(tmp_path, root)
    calls = []
    search_fn = _fake_search_factory(calls=calls, timeout_on="alpha")
    cache.search_fn = search_fn
    baseline = _strategy()
    items = _items([baseline])
    journal = runner.CoveringShardJournal(
        run_dir, 0, 0, len(items), len(items),
        campaign="test-campaign", fingerprint="fp",
    )
    aggregate, _ = runner._execute_covering_sequence(
        items=items,
        journal=journal,
        cache=cache,
        dev_qrels=dev_qrels,
        corpus_texts=DOCS,
        corpus_root=root,
        search_fn=search_fn,
        idf=features.build_idf(DOCS),
        scoring_manifest=manifest,
        corpus_snapshot="synthetic-snapshot",
        coverage=1.0,
        baseline_strategy=baseline,
        shard=0,
        shard_count=1,
        total=len(items),
        checkpoint_every=1,
        execution_settings=runner.EXECUTION_SETTINGS,
    )
    cache.close()
    assert aggregate["errors"] == 1
    assert aggregate["timeouts"] == 1
    best = aggregate["best"]
    assert best["errors"] == 1
    assert best["timeouts"] == 1
    assert best["coverage"] == 1.0
    assert best["n_scored"] == 2

    # A failed query is not persisted as a successful cache row.
    run_dir2, cache2 = _make_cache(tmp_path / "second", root)
    failing = _fake_search_factory(fail_on="alpha")
    cache2.search_fn = failing
    for _ in range(2):
        with pytest.raises(runner.AdapterSearchError) as excinfo:
            cache2.search(root, 'kMDItemFSName == "*alpha*"cd', source="alpha.txt", phase="single")
        assert "timeout" not in str(excinfo.value).lower()
    assert cache2.misses == 2 and cache2.hits == 0
    cache2.close()
    timed_out = _fake_search_factory(timeout_on="alpha")
    _run_dir3, cache3 = _make_cache(tmp_path / "third", root)
    cache3.search_fn = timed_out
    with pytest.raises(runner.AdapterSearchError, match="timeout"):
        cache3.search(root, 'kMDItemFSName == "*alpha*"cd', source="alpha.txt", phase="single")
    cache3.close()


def test_shard_journal_resume_torn_tail_and_fingerprint(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    journal = runner.CoveringShardJournal(
        run_dir, 0, 0, 4, 4, campaign="test-campaign", fingerprint="fp"
    )
    aggregate = runner._empty_aggregate()
    aggregate["strategy_outcomes"] = 2
    journal.append_checkpoint(2, aggregate)
    resumed = runner.CoveringShardJournal(
        run_dir, 0, 0, 4, 4, campaign="test-campaign", fingerprint="fp"
    )
    assert resumed.next_ordinal == 2
    assert resumed.aggregate["strategy_outcomes"] == 2
    with pytest.raises(ValueError, match="next contiguous"):
        resumed.append_checkpoint(1, aggregate)
    with pytest.raises(ValueError, match="next contiguous"):
        resumed.append_checkpoint(5, aggregate)
    with (run_dir / "shard-00000.covering.jsonl").open("ab") as stream:
        stream.write(b'{"partial":')
    recovered = runner.CoveringShardJournal(
        run_dir, 0, 0, 4, 4, campaign="test-campaign", fingerprint="fp"
    )
    assert recovered.next_ordinal == 2
    assert recovered.aggregate["strategy_outcomes"] == 2
    with pytest.raises(ValueError, match="fingerprint"):
        runner.CoveringShardJournal(
            run_dir, 0, 0, 4, 4, campaign="test-campaign", fingerprint="other"
        )
    ranges = runner.shard_ranges(101, 7)
    assert runner.verify_shard_union(ranges, 101)
    assert runner.verify_completed_counts({0: 15, 1: 15, 2: 15}, ((0, 15), (15, 30), (30, 45)), 45)
    assert not runner.verify_completed_counts({0: 15, 1: 14, 2: 15}, ((0, 15), (15, 30), (30, 45)), 45)


def test_outcome_projection_is_privacy_safe_with_verified_coverage():
    strategy = _strategy()
    scored = {
        "aggregate": {"Hit@1": 0.5, "Hit@100": 0.75, "MRR@100": 0.4},
        "n_scored": 4,
        "n_excluded_or_disqualified": 0,
        "latency_s": {"mean": 0.01},
        "topics": [
            {"topic_id": "private-a", "status": "scored", "metrics": {"Hit@1": 1, "Hit@100": 1}},
            {"topic_id": "private-b", "status": "scored", "metrics": {"Hit@1": 1, "Hit@100": 1}},
            {"topic_id": "private-c", "status": "scored", "metrics": {"Hit@1": 0, "Hit@100": 1}},
            {"topic_id": "private-d", "status": "scored", "metrics": {"Hit@1": 0, "Hit@100": 0}},
        ],
    }
    outcome = runner._privacy_safe_outcome(
        0,
        "s0000000000",
        strategy,
        scored,
        {"private-a": "private timeout detail"},
        (0, 0),
        (2, 3),
        {"candidate_only_hits": 1},
        {"private-a": ["private/doc.txt"], "private-b": []},
        coverage=1.0,
        latencies={"private-a": 0.1, "private-b": 0.2},
    )
    encoded = json.dumps(outcome, sort_keys=True)
    assert outcome["coverage"] == 1.0
    assert outcome["primary_Hit@1"] == {"metric": "Hit@1", "rate": 0.5, "hits": 2, "n": 4}
    assert outcome["candidate_Hit@K"]["hits"] == 3
    assert outcome["zero_candidates"] == 1
    assert outcome["errors"] == 1
    assert outcome["timeouts"] == 1
    assert outcome["latency_n"] == 1
    assert outcome["cache_hits"] == 2 and outcome["cache_misses"] == 3
    for private_value in ("private-a", "private-b", "private-c", "private-d", "private/doc.txt", "private timeout detail"):
        assert private_value not in encoded

    aggregate = runner._empty_aggregate()
    aggregate = runner._accumulate_outcome(aggregate, outcome)
    assert aggregate["coverage_sum"] == 1.0
    assert aggregate["coverage_observations"] == 1



def test_selection_prioritizes_hit1_then_candidate_hitk():
    low_hit1 = runner._privacy_safe_outcome(
        0, "s0", _strategy(),
        {"aggregate": {"Hit@1": 0.0, "Hit@100": 1.0, "MRR@100": 0.6},
         "n_scored": 2, "n_excluded_or_disqualified": 0, "topics": []},
        {}, (0, 0), (0, 1), None, {},
        coverage=1.0, latencies={"t1": 0.1},
    )
    high_hit1 = runner._privacy_safe_outcome(
        1, "s1", _strategy(),
        {"aggregate": {"Hit@1": 0.5, "Hit@100": 0.5, "MRR@100": 0.3},
         "n_scored": 2, "n_excluded_or_disqualified": 0, "topics": []},
        {}, (0, 0), (0, 1), None, {},
        coverage=1.0, latencies={"t1": 0.1},
    )
    assert runner._select_best(low_hit1, high_hit1)["ordinal"] == 1


def test_comparison_to_reference_reports_targets_without_claiming_generalization():
    config = runner._campaign_config()
    think = lambda hits: {
        "candidate_Hit@K": {"hits": hits, "n": 80, "rate": hits / 80},
        "primary_Hit@1": {"hits": 0, "n": 80, "rate": 0.0},
    }
    comparison = runner._comparison_to_reference(think(48), config, full_design_complete=True)
    assert comparison["beats_or_ties_historical_dev_best"] is True
    assert comparison["reaches_60pct_target_48_of_80"] is True
    assert comparison["reaches_80pct_target_64_of_80"] is False
    assert "full declared design complete" in comparison["scope"]
    partial = runner._comparison_to_reference(think(33), config, full_design_complete=False)
    assert partial["reaches_60pct_target_48_of_80"] is False
    assert "completed prefix only" in partial["scope"]
    assert "does not authorize a held-out run" in partial["note"]


def test_run_fingerprint_binds_design_and_shard_configuration():
    repo = Path(__file__).resolve().parents[1]
    kwargs = {
        "config_path": repo / "configs" / "optimize-robust04-covering-dev-v1.json",
        "base_manifest_path": repo / "datasets" / "robust04_manifest.json",
        "baseline_strategy_path": repo / "strategies" / "baseline-a.json",
        "corpus_snapshot": "snapshot-x",
        "index_snapshot": "index-x",
        "qrels_dev_sha256": "qrels-x",
        "members_dev_sha256": "members-x",
        "qrels_dev_file_sha256": "qrels-file-x",
        "members_dev_file_sha256": "members-file-x",
        "strategies_count": 3_531,
        "design_fingerprint_value": covering.design_fingerprint(),
        "shard_count": 1,
        "scoring_budgets": {"max_queries_per_topic": 8},
    }
    first = runner._run_fingerprint(**kwargs)
    second = runner._run_fingerprint(**kwargs)
    assert first == second and len(first) == 64
    assert runner._run_fingerprint(**{**kwargs, "shard_count": 2}) != first
    assert runner._run_fingerprint(**{**kwargs, "design_fingerprint_value": "other"}) != first
    assert runner._run_fingerprint(**{**kwargs, "index_snapshot": "index-y"}) != first


def test_cli_design_summary_and_blocked_workspace_are_privacy_safe(capsys):
    assert runner.main(["--design-summary"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["strategy_count"] == 3_531
    assert payload["pairwise_coverage"]["missing_level_pairs"] == 0
    assert "/Users/" not in json.dumps(payload)

    missing = Path("/nonexistent-private-parent/workspace")
    assert runner.main(["--workspace", str(missing)]) == 2
    blocked_text = capsys.readouterr().out
    blocked = json.loads(blocked_text)
    assert blocked == {
        "campaign": runner.CAMPAIGN,
        "status": "blocked",
        "reason": "ValueError",
    }
    assert "nonexistent-private-parent" not in blocked_text

    config = runner._campaign_config()
    assert config["split"] == "dev"
    assert config["execution"]["strategy_limit"] == 3_531
    assert config["execution"]["wallclock_limit_s"] is None
    assert config["execution"]["no_silent_truncation"] is True
    assert config["budgets"]["max_queries_per_topic"] == 8
    assert config["max_search_workers"] == 4
    assert config["max_search_paths"] == 101
    assert config["query_timeout_s"] == 30
    assert config["llm"] is False
    assert config["heldout"].startswith("prohibited")
    assert config["search_space"]["total_strategies"] == 3_531
    assert config["search_space"]["full_cartesian_strategies"] == 6_345_216_000
    assert config["cache"]["private"] is True
    assert config["output"]["aggregate_only"] is True
    assert config["output"]["run_directory"] == "runs/robust04-covering-dev-v1"
