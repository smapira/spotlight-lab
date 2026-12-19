import json

import pytest

from spotlight_lab import benchmark, compiler
from spotlight_lab.robust04_exhaustive import (
    ShardJournal,
    _accumulate_outcome,
    _campaign_budgets,
    _campaign_scoring_manifest,
    _empty_aggregate,
    _privacy_safe_strategy_result,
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
