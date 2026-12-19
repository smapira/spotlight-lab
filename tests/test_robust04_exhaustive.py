import json
import os
import stat
from pathlib import Path

import pytest

from spotlight_lab import benchmark, compiler, optimizer, robust04_exhaustive
from spotlight_lab.robust04_exhaustive import (
    AXES,
    AXIS_NAMES,
    CapacityLimitError,
    PrivateQueryCache,
    ShardJournal,
    _accumulate_outcome,
    _campaign_budgets,
    _campaign_scoring_manifest,
    _checkpoint_completion,
    _empty_aggregate,
    _execution_settings,
    _privacy_safe_strategy_result,
    _require_exhaustive_space,
    _score_with_error_exclusions,
    _scoped_search,
    iter_strategies,
    query_cache_key,
    shard_ranges,
    strategy_at,
    validated_space_summary,
    verify_completed_counts,
    verify_shard_union,
)


def test_full_space_count_is_compiler_checked_and_exhaustive():
    summary = validated_space_summary()
    assert summary["prevalidation_bound"] == 6_345_216_000
    assert summary["validated_total"] == 6_345_216_000
    assert summary["invalid_total"] == 0
    assert summary["axis_sizes"] == {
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
    assert not any(summary["compiler_domain_checks"]["invalid_by_axis"].values())


def test_scoring_uses_frozen_exhaustive_budget_without_mutating_base_manifest():
    base_manifest = {
        "budgets": {
            "max_queries_per_topic": 1,
            "query_timeout_s": 30.0,
            "max_cost_per_topic": 0.0,
        },
    }
    scoring_manifest = _campaign_scoring_manifest(base_manifest)

    assert _campaign_budgets() == {"max_queries_per_topic": 8}
    assert benchmark.manifest_config(scoring_manifest).max_queries_per_topic == 8
    assert scoring_manifest["budgets"]["query_timeout_s"] == 30.0
    assert base_manifest["budgets"]["max_queries_per_topic"] == 1


def test_strategy_ids_and_unranking_are_stable_without_materialization():
    first = list(iter_strategies(0, 4))
    second = list(iter_strategies(0, 4))
    assert first == second
    assert [strategy_id for _, strategy_id, _ in first] == [
        "s0000000000", "s0000000001", "s0000000002", "s0000000003",
    ]
    for ordinal, strategy_id, strategy in first:
        assert strategy == strategy_at(ordinal)
        assert compiler.strategy_hash(strategy) == compiler.strategy_hash(
            compiler.validate_strategy(strategy)
        )
        assert strategy_id == f"s{ordinal:010d}"


def test_shard_partition_has_no_gaps_or_duplicates():
    ranges = shard_ranges(101, 7)
    assert verify_shard_union(ranges, 101)
    ordinals = [ordinal for start, stop in ranges for ordinal in range(start, stop)]
    assert ordinals == list(range(101))
    assert len(set(ordinals)) == len(ordinals)
    assert not verify_shard_union(((0, 4), (5, 10)), 10)
    assert not verify_shard_union(((0, 6), (4, 10)), 10)
    assert verify_completed_counts({0: 15, 1: 15, 2: 15}, ((0, 15), (15, 30), (30, 45)), 45)
    assert not verify_completed_counts({0: 15, 1: 14, 2: 15}, ((0, 15), (15, 30), (30, 45)), 45)
    assert not verify_completed_counts({0: 15, 1: 15}, ((0, 15), (15, 30), (30, 45)), 45)
    assert verify_completed_counts({0: 101}, ((0, 101), (101, 101)), 101)


def test_shard_journal_resume_is_contiguous_and_durable(tmp_path):
    journal = ShardJournal(tmp_path, shard=1, start=10, stop=14, total=20)
    aggregate = _empty_aggregate()
    for ordinal in range(10, 12):
        aggregate = _accumulate_outcome(aggregate, {
            "ordinal": ordinal,
            "status": "scored",
            "primary_Hit@1": {"rate": 0.25, "hits": 1, "n": 4},
            "candidate_Hit@K": {"rate": 0.5, "hits": 2, "n": 4},
            "MRR@100": 0.125,
            "latency_s": {"mean": 1.0},
            "n_scored": 4,
            "errors": 0,
            "timeouts": 0,
            "zero_candidates": 0,
            "cache_hits": 0,
            "cache_misses": 1,
        })
    journal.append_checkpoint(12, aggregate)

    resumed = ShardJournal(tmp_path, shard=1, start=10, stop=14, total=20)
    assert resumed.next_ordinal == 12
    assert resumed.completed == 2
    assert resumed.aggregate["strategy_outcomes"] == 2
    resumed.append_checkpoint(13, aggregate)
    again = ShardJournal(tmp_path, shard=1, start=10, stop=14, total=20)
    assert again.next_ordinal == 13
    with pytest.raises(ValueError, match="next contiguous"):
        again.append_checkpoint(15, aggregate)

    log_text = (tmp_path / "shard-00001.aggregate.jsonl").read_text()
    assert "topic_id" not in log_text
    assert "query" not in log_text
    assert len([json.loads(line) for line in log_text.splitlines()]) == 2
    assert json.loads(
        (tmp_path / "shard-00001.aggregate.checkpoint.json").read_text()
    )["next_ordinal"] == 13


def test_shard_journal_discards_only_a_torn_trailing_checkpoint(tmp_path):
    journal = ShardJournal(tmp_path, shard=0, start=0, stop=4, total=4)
    aggregate = _empty_aggregate()
    aggregate["strategy_outcomes"] = 1
    journal.append_checkpoint(1, aggregate)
    with (tmp_path / "shard-00000.aggregate.jsonl").open("ab") as stream:
        stream.write(b'{"partial":')

    resumed = ShardJournal(tmp_path, shard=0, start=0, stop=4, total=4)
    assert resumed.next_ordinal == 1
    assert resumed.aggregate["strategy_outcomes"] == 1
    aggregate["strategy_outcomes"] = 2
    resumed.append_checkpoint(2, aggregate)
    lines = (tmp_path / "shard-00000.aggregate.jsonl").read_text().splitlines()
    assert len(lines) == 2
    assert json.loads(lines[-1])["next_ordinal"] == 2


def _cache_key(**changes):
    values = {
        "corpus_snapshot": "corpus-a",
        "index_snapshot": "index-a",
        "input_identity": "input-a",
        "input_sha256": "input-sha-a",
        "query": 'kMDItemFSName == "*term*"cd',
        "k": 100,
        "scope_hash": "scope-a",
        "path_cap": 101,
        "execution_settings": {"workers": 4, "timeout_s": 30},
        "phase": "single",
        "feedback_state": None,
    }
    values.update(changes)
    return query_cache_key(**values)


def test_exact_query_cache_key_covers_all_execution_inputs():
    baseline = _cache_key()
    assert baseline == _cache_key()
    for changed in (
        {"corpus_snapshot": "corpus-b"},
        {"index_snapshot": "index-b"},
        {"input_identity": "input-b"},
        {"input_sha256": "input-sha-b"},
        {"query": 'kMDItemFSName == "*other*"cd'},
        {"k": 99},
        {"scope_hash": "scope-b"},
        {"path_cap": 100},
        {"execution_settings": {"workers": 1, "timeout_s": 30}},
        {"phase": "prf-final"},
        {"feedback_state": {"feedback_docs": ["private"], "expansion_terms": ["private"]}},
    ):
        assert baseline != _cache_key(**changed)


def test_persisted_strategy_outcome_is_aggregate_only():
    strategy = strategy_at(0)
    scored = {
        "aggregate": {
            "Hit@1": 0.5,
            "Hit@100": 0.75,
            "MRR@100": 0.4,
        },
        "n_scored": 4,
        "n_excluded_or_disqualified": 0,
        "coverage": 1.0,
        "latency_s": {"mean": 0.01},
        "topics": [
            {
                "topic_id": "private-topic",
                "status": "scored",
                "metrics": {"Hit@1": 1, "Hit@100": 1},
            },
            {
                "topic_id": "another-private-topic",
                "status": "scored",
                "metrics": {"Hit@1": 1, "Hit@100": 1},
            },
            {
                "topic_id": "third-private-topic",
                "status": "scored",
                "metrics": {"Hit@1": 0, "Hit@100": 1},
            },
            {
                "topic_id": "fourth-private-topic",
                "status": "scored",
                "metrics": {"Hit@1": 0, "Hit@100": 0},
            },
        ],
    }
    outcome = _privacy_safe_strategy_result(
        0,
        "s0000000000",
        strategy,
        scored,
        {"private-topic": "private retrieval error"},
        (0, 0),
        (2, 3),
        {"candidate_only_hits": 1},
        {
            "private-topic": ["private/doc.txt"],
            "another-private-topic": [],
        },
    )
    persisted = json.dumps(outcome, sort_keys=True)
    assert outcome["primary_Hit@1"] == {
        "metric": "Hit@1", "rate": 0.5, "hits": 2, "n": 4,
    }
    assert outcome["candidate_Hit@K"]["hits"] == 3
    assert outcome["zero_candidates"] == 1
    assert outcome["errors"] == 1
    assert outcome["cache_hits"] == 2
    assert outcome["cache_misses"] == 3
    for private_value in (
        "private-topic",
        "another-private-topic",
        "private retrieval error",
        "private/doc.txt",
    ):
        assert private_value not in persisted


def test_validated_space_accounts_for_noops_invalids_and_fixed_dimensions():
    summary = validated_space_summary()
    assert summary["validated_total"] == 6_345_216_000
    assert summary["invalid_total"] == 0
    assert summary["axis_values_checked"] == 404
    assert sum(summary["accepted_axis_values"].values()) == 404
    assert summary["invalid_by_axis"] == {
        name: 0 for name in AXIS_NAMES
    }
    checks = summary["frozen_config_checks"]
    assert checks["expected_validated_strategies"] == 6_345_216_000
    assert checks["expected_prevalidation_bound"] == 6_345_216_000
    assert checks["validated_matches_expected"] is True
    assert checks["prevalidation_matches_expected"] is True
    assert checks["invalid_matches_expected"] is True
    assert summary["fixed_dimensions"]["query_mode"] == "single"
    assert "ThinkQE" in summary["excluded_compiler_dimensions"]["rewriter=thinkqe"]
    assert "max_queries" in summary["noop_and_alias_accounting"]
    _require_exhaustive_space(summary)


def test_axis_domains_keep_noop_and_alias_values_explicit():
    axes = dict(zip(AXIS_NAMES, AXES))
    assert axes["max_queries"] == list(range(1, 9))
    assert axes["match"] == list(compiler.ALLOWED_MATCHES)
    assert len(axes["source"]) == 15
    assert any("metadata" in source for source in axes["source"])
    assert any("dir" in source for source in axes["source"])
    assert len(axes["fields"]) == 255
    assert len(axes["max_terms"]) == 32
    assert len(axes["modifiers"]) == 4
    rewriters = axes["rewriter"]
    arms = [arm for arm, _params in rewriters]
    assert len(rewriters) == 81
    assert arms.count("none") == 1
    assert arms.count("prf") == 64
    assert arms.count("q2d-distill") == 8
    assert arms.count("q2d-naive") == 8
    assert "thinkqe" not in arms
    # Omitted params normalize to an enumerated explicit combination.
    default_prf = compiler.validate_strategy({
        "schema_version": 1,
        "source": ["filename"],
        "extractor": "tokens",
        "max_terms": 3,
        "fields": [compiler.ALLOWED_ATTRIBUTES[0]],
        "operator": "OR",
        "max_queries": 1,
        "rewriter": "prf",
        "rewriter_params": {},
    }, budgets=_campaign_budgets())
    assert any(
        arm == "prf" and params == default_prf["rewriter_params"]
        for arm, params in rewriters
    )


def test_invalid_axis_values_are_reported_and_block_enumeration(monkeypatch):
    bad_axes = list(robust04_exhaustive.AXES)
    bad_axes[1] = list(bad_axes[1]) + ["bogus"]
    monkeypatch.setattr(robust04_exhaustive, "AXES", tuple(bad_axes))
    summary = validated_space_summary()
    assert summary["invalid_by_axis"]["extractor"] == 1
    assert summary["invalid_total"] > 0
    assert summary["frozen_config_checks"]["prevalidation_matches_expected"] is False
    assert summary["frozen_config_checks"]["invalid_matches_expected"] is False
    with pytest.raises(ValueError, match="compiler-rejected"):
        _require_exhaustive_space(summary)
    with pytest.raises(ValueError, match="compiler-rejected"):
        list(iter_strategies(0, 1))


def test_execution_settings_match_frozen_config_without_mutation():
    base_manifest = {"k": 100, "budgets": {"max_queries_per_topic": 1}}
    settings = _execution_settings(base_manifest)
    assert settings == {
        "adapter": "mdfind -onlyin",
        "timeout_s": 30.0,
        "workers": 4,
        "max_paths": 101,
        "K": 100,
    }
    assert base_manifest == {"k": 100, "budgets": {"max_queries_per_topic": 1}}
    with pytest.raises(ValueError, match="execution settings"):
        _execution_settings({"k": 10})


def test_unranking_handles_boundaries_and_rejects_out_of_range():
    total = 6_345_216_000
    last = strategy_at(total - 1)
    assert compiler.validate_strategy(last) == last
    emitted = list(iter_strategies(total - 1, total))
    assert len(emitted) == 1
    ordinal, strategy_id, streamed = emitted[0]
    assert ordinal == total - 1
    assert strategy_id == "s6345215999"
    assert streamed == last
    with pytest.raises(IndexError):
        strategy_at(-1)
    with pytest.raises(IndexError):
        strategy_at(total)
    with pytest.raises(ValueError):
        list(iter_strategies(-1, 0))
    with pytest.raises(ValueError):
        list(iter_strategies(0, total + 1))


def test_shard_journal_repairs_stale_checkpoint_from_durable_log(tmp_path):
    journal = ShardJournal(tmp_path, shard=0, start=0, stop=10, total=20)
    aggregate_one = _empty_aggregate()
    aggregate_one["strategy_outcomes"] = 1
    journal.append_checkpoint(4, aggregate_one)
    checkpoint_path = tmp_path / "shard-00000.aggregate.checkpoint.json"
    stale_checkpoint = checkpoint_path.read_text(encoding="utf-8")
    aggregate_two = dict(aggregate_one)
    aggregate_two["strategy_outcomes"] = 2
    journal.append_checkpoint(6, aggregate_two)
    # Crash after durable log append but before atomic checkpoint replace.
    checkpoint_path.write_text(stale_checkpoint, encoding="utf-8")
    reopened = ShardJournal(tmp_path, shard=0, start=0, stop=10, total=20)
    assert reopened.completed == 6
    assert reopened.next_ordinal == 6
    assert reopened.aggregate["strategy_outcomes"] == 2
    repaired = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    assert repaired["next_ordinal"] == 6
    assert repaired["completed"] == 6
    assert reopened.storage_stats()["checkpoint_count"] == 2


def test_shard_journal_recreates_missing_checkpoint_from_log(tmp_path):
    journal = ShardJournal(tmp_path, shard=0, start=0, stop=2, total=2)
    aggregate = _empty_aggregate()
    aggregate["strategy_outcomes"] = 2
    journal.append_checkpoint(2, aggregate)
    checkpoint_path = tmp_path / "shard-00000.aggregate.checkpoint.json"
    checkpoint_path.unlink()
    reopened = ShardJournal(tmp_path, shard=0, start=0, stop=2, total=2)
    assert reopened.completed == 2
    assert reopened.next_ordinal == 2
    recreated = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    assert recreated["completed"] == 2
    assert recreated["complete"] is True
    assert _checkpoint_completion(tmp_path, ((0, 2),), 2)["full_search_complete"] is True


def test_shard_journal_rejects_checkpoint_ahead_of_log(tmp_path):
    journal = ShardJournal(tmp_path, shard=0, start=0, stop=10, total=20)
    aggregate_one = _empty_aggregate()
    aggregate_one["strategy_outcomes"] = 1
    journal.append_checkpoint(2, aggregate_one)
    aggregate_two = dict(aggregate_one)
    aggregate_two["strategy_outcomes"] = 2
    journal.append_checkpoint(4, aggregate_two)
    log_path = tmp_path / "shard-00000.aggregate.jsonl"
    lines = log_path.read_text(encoding="utf-8").splitlines()
    log_path.write_text(lines[0] + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="ahead of its aggregate log"):
        ShardJournal(tmp_path, shard=0, start=0, stop=10, total=20)


def test_shard_journal_storage_stats_are_aggregate_only(tmp_path):
    journal = ShardJournal(tmp_path, shard=2, start=100, stop=110, total=200)
    aggregate = _empty_aggregate()
    for ordinal in range(100, 104):
        aggregate = _accumulate_outcome(aggregate, {
            "ordinal": ordinal,
            "status": "scored",
            "primary_Hit@1": {"rate": 0.25, "hits": 1, "n": 4},
            "candidate_Hit@K": {"rate": 0.5, "hits": 2, "n": 4},
            "MRR@100": 0.125,
            "latency_s": {"mean": 1.0},
            "n_scored": 4,
            "errors": 0,
            "timeouts": 0,
            "zero_candidates": 0,
            "cache_hits": 0,
            "cache_misses": 1,
        })
    journal.append_checkpoint(104, aggregate)
    stats = journal.storage_stats()
    assert stats["checkpoint_count"] == 1
    assert stats["log_bytes"] == (
        tmp_path / "shard-00002.aggregate.jsonl"
    ).stat().st_size
    assert stats["checkpoint_bytes"] == (
        tmp_path / "shard-00002.aggregate.checkpoint.json"
    ).stat().st_size
    persisted = (
        (tmp_path / "shard-00002.aggregate.jsonl").read_text(encoding="utf-8")
        + (tmp_path / "shard-00002.aggregate.checkpoint.json").read_text(encoding="utf-8")
    )
    assert "topic_id" not in persisted
    assert "query" not in persisted
    assert "private" not in persisted


def test_checkpoint_completion_requires_complete_disjoint_union(tmp_path):
    total = 12
    ranges = shard_ranges(total, 3)
    assert _checkpoint_completion(tmp_path, ranges, total)["full_search_complete"] is False
    for index, (start, stop) in enumerate(ranges):
        journal = ShardJournal(tmp_path, shard=index, start=start, stop=stop, total=total)
        aggregate = _empty_aggregate()
        aggregate["strategy_outcomes"] = stop - start
        journal.append_checkpoint(stop, aggregate)
    complete = _checkpoint_completion(tmp_path, ranges, total)
    assert complete["full_search_complete"] is True
    assert complete["completed_total"] == total
    assert [item["complete"] for item in complete["shard_progress"]] == [True, True, True]
    (tmp_path / "shard-00001.aggregate.checkpoint.json").unlink()
    partial = _checkpoint_completion(tmp_path, ranges, total)
    assert partial["full_search_complete"] is False
    assert partial["completed_total"] == 8
    assert partial["shard_progress"][1]["complete"] is False


def test_checkpoint_completion_accepts_declared_empty_shard_ranges(tmp_path):
    ranges = shard_ranges(2, 3)
    assert ranges == ((0, 1), (1, 2), (2, 2))
    for index, (start, stop) in enumerate(ranges[:2]):
        journal = ShardJournal(tmp_path, shard=index, start=start, stop=stop, total=2)
        aggregate = _empty_aggregate()
        aggregate["strategy_outcomes"] = stop - start
        journal.append_checkpoint(stop, aggregate)
    completion = _checkpoint_completion(tmp_path, ranges, 2)
    assert completion["full_search_complete"] is True
    assert completion["completed_total"] == 2
    assert completion["shard_progress"][2]["complete"] is True


def test_private_query_cache_reuses_exact_key_and_reports_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(robust04_exhaustive, "MIN_FREE_BYTES", 0)
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    cache_path = workspace / "runs" / "query-cache.sqlite3"
    calls = []

    class FakeResult:
        def __init__(self, paths):
            self.paths = paths
            self.latency_s = 0.25

    def search_fn(root, query):
        calls.append(query)
        return FakeResult([str(corpus / "doc-a.txt"), str(corpus / "doc-b.txt")])

    cache = PrivateQueryCache(
        cache_path,
        corpus_snapshot="snap-a",
        index_snapshot="index-a",
        corpus_root=corpus,
        input_records={"doc-a.txt": {"sha256": "sha-a"}},
    )
    cache.search_fn = search_fn
    query = 'kMDItemFSName == "*alpha*"cd'
    first = cache.search(corpus, query, source="doc-a.txt", phase="single")
    second = cache.search(corpus, query, source="doc-a.txt", phase="single")
    assert first == second == (["doc-a.txt", "doc-b.txt"], 0.25)
    assert len(calls) == 1
    assert cache.hits == 1 and cache.misses == 1
    cache.search(
        corpus,
        query,
        source="doc-a.txt",
        phase="prf-final",
        feedback_state={"feedback_docs": ["doc-b.txt"], "expansion_terms": ["beta"]},
    )
    assert len(calls) == 2 and cache.hits == 1 and cache.misses == 2
    stats = cache.storage_stats()
    assert stats["rows"] == 2
    assert stats["result_bytes"] > 0
    assert stats["db_bytes"] > 0
    assert stat.S_IMODE(cache_path.stat().st_mode) & 0o077 == 0
    assert stat.S_IMODE(cache_path.parent.stat().st_mode) & 0o077 == 0
    cache.close()

    reopened = PrivateQueryCache(
        cache_path,
        corpus_snapshot="snap-a",
        index_snapshot="index-a",
        corpus_root=corpus,
        input_records={"doc-a.txt": {"sha256": "sha-a"}},
    )
    reopened.search_fn = search_fn
    again = reopened.search(corpus, query, source="doc-a.txt", phase="single")
    assert again == first
    assert len(calls) == 2
    assert reopened.hits == 1
    assert reopened.storage_stats()["rows"] == 2
    reopened.close()


def test_workspace_reserve_guard_is_campaign_fatal(tmp_path, monkeypatch):
    class Usage:
        free = 0

    monkeypatch.setattr(
        robust04_exhaustive.shutil, "disk_usage", lambda _path: Usage()
    )
    with pytest.raises(CapacityLimitError) as caught:
        robust04_exhaustive._ensure_workspace_reserve(tmp_path / "query-cache.sqlite3")
    assert caught.value.campaign_fatal is True


class _SearchStub:
    def __init__(self, *, timed_out=False, returncode=0, paths=()):
        self.timed_out = timed_out
        self.returncode = returncode
        self.paths = list(paths)
        self.latency_s = 1.0


class _SpotlightStub:
    def __init__(self, result):
        self.result = result

    def search(self, root, query, *, timeout, max_paths):
        return self.result


def test_scoped_search_surfaces_timeout_and_failure():
    ok = _SearchStub(paths=["/tmp/synthetic"])
    assert _scoped_search(_SpotlightStub(ok), Path("/tmp"), "synthetic", timeout_s=30.0, max_paths=101) is ok
    with pytest.raises(RuntimeError, match="search-timeout"):
        _scoped_search(
            _SpotlightStub(_SearchStub(timed_out=True, returncode=-1)),
            Path("/tmp"),
            "synthetic",
            timeout_s=30.0,
            max_paths=101,
        )
    with pytest.raises(RuntimeError, match="search-failed"):
        _scoped_search(
            _SpotlightStub(_SearchStub(returncode=2)),
            Path("/tmp"),
            "synthetic",
            timeout_s=30.0,
            max_paths=101,
        )


def _synthetic_manifest(**budget_overrides):
    budgets = {
        "max_queries_per_topic": 1,
        "query_timeout_s": 30.0,
        "max_cost_per_topic": 0.0,
    }
    budgets.update(budget_overrides)
    return {
        "k": 100,
        "rel_threshold": 1,
        "budgets": budgets,
        "required_coverage": 1.0,
        "expected_snapshot": "",
        "fusion": "concat-dedup-first",
        "unjudged_policy": "report-only",
    }


def test_error_timeout_inputs_are_excluded_and_coverage_is_attached():
    dev_qrels = {
        "topic-a": {"source": "a.txt", "relevant": {"doc-a.txt": 1}},
        "topic-b": {"source": "b.txt", "relevant": {"doc-b.txt": 1}},
    }
    rankings = {"topic-a": ["doc-a.txt"], "topic-b": []}
    latencies = {"topic-a": 1.0, "topic-b": 0.0}
    errors = {"topic-a": "", "topic-b": "RuntimeError: search-timeout"}
    num_queries = {"topic-a": 1, "topic-b": 0}
    scoring_manifest = _campaign_scoring_manifest(_synthetic_manifest())
    scored = _score_with_error_exclusions(
        rankings,
        latencies,
        dev_qrels,
        errors,
        num_queries,
        scoring_manifest=scoring_manifest,
        corpus_snapshot="snap-a",
        verified_coverage=1.0,
    )
    assert scored["coverage"] == 1.0
    assert scored["n_scored"] == 1
    assert scored["n_excluded_or_disqualified"] == 1
    assert scored["exclusions_by_reason"] == {"search-error": 1}
    assert {row["topic_id"]: row["status"] for row in scored["topics"]} == {
        "topic-a": "scored",
        "topic-b": "excluded",
    }
    paired = optimizer._paired_baseline_comparison(
        scored["topics"],
        scored["topics"],
        k=100,
        baseline_error_ids={"topic-b"},
        candidate_error_ids={"topic-b"},
    )
    assert paired["n_paired"] == 1
    assert paired["excluded"] == 1
    outcome = _privacy_safe_strategy_result(
        0,
        "s0000000000",
        strategy_at(0),
        scored,
        errors,
        (0, 0),
        (0, 0),
        None,
        rankings,
        latencies=latencies,
    )
    assert outcome["coverage"] == 1.0
    assert outcome["primary_Hit@1"] == {
        "metric": "Hit@1", "rate": 1.0, "hits": 1, "n": 1,
    }
    assert outcome["n_excluded"] == 1
    assert outcome["errors"] == 1
    assert outcome["timeouts"] == 1
    assert outcome["zero_candidates"] == 0

    all_errors = {topic_id: "CompileError: no terms" for topic_id in dev_qrels}
    unscored = _score_with_error_exclusions(
        rankings,
        latencies,
        dev_qrels,
        all_errors,
        {topic_id: 0 for topic_id in dev_qrels},
        scoring_manifest=scoring_manifest,
        corpus_snapshot="snap-a",
        verified_coverage=1.0,
    )
    assert unscored["n_scored"] == 0
    assert unscored["n_excluded_or_disqualified"] == 2
    unscored_outcome = _privacy_safe_strategy_result(
        1,
        "s0000000001",
        strategy_at(1),
        unscored,
        all_errors,
        (0, 0),
        (0, 0),
        None,
        rankings,
        latencies=latencies,
    )
    assert unscored_outcome["coverage"] == 1.0
    assert unscored_outcome["primary_Hit@1"] == {
        "hits": None, "n": 0, "rate": None,
    }


def test_scoring_budget_accepts_two_search_strategy_and_preserves_base_manifest():
    base_manifest = _synthetic_manifest()
    scoring_manifest = _campaign_scoring_manifest(base_manifest)
    dev_qrels = {"topic-a": {"source": "a.txt", "relevant": {"doc-a.txt": 1}}}
    rankings = {"topic-a": ["doc-a.txt"]}
    latencies = {"topic-a": 1.0}
    num_queries = {"topic-a": 2}
    accepted = optimizer._score_rankings(
        rankings,
        latencies,
        dev_qrels,
        scoring_manifest,
        corpus_snapshot="snap-a",
        coverage=1.0,
        use_ir_measures=False,
        num_queries=num_queries,
    )
    assert accepted["n_scored"] == 1
    assert accepted["n_excluded_or_disqualified"] == 0
    rejected = optimizer._score_rankings(
        rankings,
        latencies,
        dev_qrels,
        base_manifest,
        corpus_snapshot="snap-a",
        coverage=1.0,
        use_ir_measures=False,
        num_queries=num_queries,
    )
    assert rejected["n_scored"] == 0
    assert "budget-exceeded:queries 2>1" in rejected["exclusions_by_reason"]

    repo_root = Path(__file__).resolve().parents[1]
    frozen_base = json.loads(
        (repo_root / "datasets" / "robust04_manifest.json").read_text(encoding="utf-8")
    )
    frozen_config = json.loads(
        (repo_root / "configs" / "optimize-robust04-expanded-dev-v1.json").read_text(encoding="utf-8")
    )
    assert frozen_base["budgets"]["max_queries_per_topic"] == 1
    assert frozen_config["max_queries_per_topic"] == 8
    assert _campaign_scoring_manifest(frozen_base)["budgets"]["max_queries_per_topic"] == 8
    assert frozen_base["budgets"]["max_queries_per_topic"] == 1


def test_count_only_and_workspace_cli_interface(capsys, tmp_path, monkeypatch):
    assert robust04_exhaustive.main(["--count-only"]) == 0
    counted = json.loads(capsys.readouterr().out)
    assert counted["validated_total"] == 6_345_216_000
    assert counted["invalid_total"] == 0
    assert counted["frozen_config_checks"]["validated_matches_expected"] is True

    for key in list(os.environ):
        if key.startswith("ROBUST04_"):
            monkeypatch.delenv(key, raising=False)
    captured = {}

    def fake_run_exhaustive(**kwargs):
        captured.update(kwargs)
        return {"status": "synthetic"}

    monkeypatch.setattr(robust04_exhaustive, "run_exhaustive", fake_run_exhaustive)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    assert robust04_exhaustive.main(["--workspace", str(workspace)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed == {"status": "synthetic"}
    assert captured["workspace"] == workspace.resolve()

    missing = tmp_path / "missing"
    assert robust04_exhaustive.main(["--workspace", str(missing)]) == 2
    blocked = json.loads(capsys.readouterr().out)
    assert blocked == {
        "campaign": robust04_exhaustive.CAMPAIGN,
        "reason": "ValueError",
        "status": "blocked",
    }
    assert str(missing) not in json.dumps(blocked)
