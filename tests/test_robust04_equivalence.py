import itertools
import json
import stat

import pytest

from spotlight_lab import compiler, features, robust04_exhaustive
from spotlight_lab.robust04_equivalence import (
    BundleOutcomeIndex,
    SOURCE_CLASS_MEMBERS,
    compile_bundle_digest,
    effective_match,
    effective_source_origins,
    group_equivalent_strategies,
    query_bundle_digest,
    shape_class_counts,
    source_behavior_class,
    structural_equivalence_plan,
)


def _strategy(**overrides):
    strategy = {
        "schema_version": 1,
        "source": ["filename", "body"],
        "extractor": "tokens",
        "max_terms": 3,
        "fields": ["kMDItemFSName", "kMDItemTextContent"],
        "operator": "OR",
        "max_queries": 1,
        "match": "substring",
        "modifiers": "cd",
        "rewriter": "none",
        "rewriter_params": {},
    }
    strategy.update(overrides)
    return strategy


def test_structural_equivalence_plan_counts_and_member_coverage():
    plan = structural_equivalence_plan()
    assert plan["validated_total"] == 6_345_216_000
    assert plan["validated_total"] == robust04_exhaustive.validated_space_summary()["validated_total"]
    assert plan["axis_product_matches"] is True
    assert plan["structural_upper_bound_classes"] == 127_034_882
    assert plan["minimum_reduction_factor"] == pytest.approx(
        6_345_216_000 / 127_034_882
    )
    assert plan["by_rewriter"]["none"] == {
        "arms": 1,
        "classes_upper_bound": 1_566_721,
        "members": 78_336_000,
    }
    assert plan["by_rewriter"]["q2d"] == {
        "arms": 16,
        "classes_upper_bound": 25_198_080,
        "members": 1_253_376_000,
    }
    assert plan["by_rewriter"]["prf"] == {
        "arms": 64,
        "classes_upper_bound": 100_270_081,
        "members": 5_013_504_000,
    }
    assert sum(
        group["members"] for group in plan["by_rewriter"].values()
    ) == plan["validated_total"]
    assert plan["factors"]["max_queries_noop_factor"] == 8
    assert plan["factors"]["effective_match_classes"] == 4
    assert plan["factors"]["source_class_members"] == SOURCE_CLASS_MEMBERS
    assert shape_class_counts()["shape_classes"] == 8_160
    assert plan["scoring_budget"] == {
        "max_queries_per_topic": 8,
        "prf_searches_per_topic": 2,
        "sufficient_for_prf": True,
        "source": "configs/optimize-robust04-expanded-dev-v1.json",
    }


def test_max_queries_compiles_identically_for_every_value():
    terms = ["alpha", "beta", "gamma"]
    queries = [
        compiler.compile_strategy(_strategy(max_queries=value), terms)
        for value in range(1, compiler.MAX_QUERIES_LIMIT + 1)
    ]
    assert all(len(bundle) == 1 for bundle in queries)
    assert all(bundle == queries[0] for bundle in queries)
    # Rewriter declarations do not change compiler query construction.
    for rewriter, params in (
        ("prf", {"feedback_docs": 2, "expansion_terms": 2}),
        ("q2d-distill", {"expansion_terms": 2}),
        ("q2d-naive", {"expansion_terms": 2}),
    ):
        assert compiler.compile_strategy(
            _strategy(max_queries=1, rewriter=rewriter, rewriter_params=params), terms
        ) == compiler.compile_strategy(
            _strategy(max_queries=8, rewriter=rewriter, rewriter_params=params), terms
        )


def test_raw_and_exact_match_are_identical_for_generated_terms():
    generated_terms = ["alpha", "abc123", "東京", "query2doc"]
    for term in generated_terms:
        assert not any(ch in term for ch in '"\\*?')
        for field in compiler.ALLOWED_ATTRIBUTES:
            assert compiler.predicate(
                field, term, match="raw", modifiers="cd"
            ) == compiler.predicate(field, term, match="exact", modifiers="cd")
    terms = ["alpha", "beta"]
    assert compiler.compile_strategy(
        _strategy(match="raw"), terms
    ) == compiler.compile_strategy(_strategy(match="exact"), terms)
    assert effective_match("raw") == effective_match("exact") == "exact"
    assert {
        effective_match(match) for match in compiler.ALLOWED_MATCHES
    } == {"exact", "substring", "prefix", "suffix"}


def test_flat_source_aliases_form_exact_term_equivalence_classes():
    subsets = [
        list(values)
        for size in range(1, len(compiler.ALLOWED_SOURCES) + 1)
        for values in itertools.combinations(compiler.ALLOWED_SOURCES, size)
    ]
    counts = {name: 0 for name in SOURCE_CLASS_MEMBERS}
    for source in subsets:
        counts[source_behavior_class(source)] += 1
    assert counts == SOURCE_CLASS_MEMBERS
    assert effective_source_origins(["filename", "metadata", "dir"]) == (
        "filename",
    )
    assert effective_source_origins(["body", "dir"]) == ("body",)
    assert effective_source_origins(["metadata", "dir"]) == ()

    texts = {"doc-one.txt": "alpha beta gamma"}
    idf = {"alpha": 1.0, "beta": 2.0, "gamma": 3.0, "doc": 2.0, "one": 2.0}

    def terms(source):
        strategy = _strategy(source=source, max_terms=8)
        return features.extract_terms(strategy, "doc-one.txt", texts, idf=idf)

    by_class = {}
    for source in subsets:
        by_class.setdefault(source_behavior_class(source), set()).add(
            tuple(terms(source))
        )
    assert all(len(values) == 1 for values in by_class.values())
    assert by_class["empty"] == {()}
    assert by_class["filename"] and by_class["body"] and by_class["filename_body"]


def test_single_term_operator_is_identical_but_multi_term_is_not():
    single = ["alpha"]
    assert compiler.compile_strategy(
        _strategy(operator="AND"), single
    ) == compiler.compile_strategy(_strategy(operator="OR"), single)
    multi = ["alpha", "beta"]
    assert compiler.compile_strategy(
        _strategy(operator="AND"), multi
    ) != compiler.compile_strategy(_strategy(operator="OR"), multi)


def test_bundle_digest_and_external_index_group_strategies(tmp_path):
    queries_a = {
        "topic-private-a": ['kMDItemFSName == "*alpha*"cd'],
        "topic-private-b": ['kMDItemFSName == "*beta*"cd'],
    }
    queries_b = {
        "topic-private-a": ['kMDItemFSName == "*alpha*"cd'],
        "topic-private-b": ['kMDItemFSName == "*gamma*"cd'],
    }
    digest_a = query_bundle_digest(queries_a, plan_fingerprint="plan-a")
    assert digest_a == query_bundle_digest(queries_a, plan_fingerprint="plan-a")
    assert digest_a != query_bundle_digest(queries_a, plan_fingerprint="plan-b")
    assert digest_a != query_bundle_digest(queries_b, plan_fingerprint="plan-a")
    compiled_digest = compile_bundle_digest(
        _strategy(max_queries=1, fields=["kMDItemFSName"]),
        {"topic-private-a": ["alpha"], "topic-private-b": ["beta"]},
        plan_fingerprint="plan-a",
    )
    assert compiled_digest == query_bundle_digest(
        {
            "topic-private-a": ['kMDItemFSName == "*alpha*"cd'],
            "topic-private-b": ['kMDItemFSName == "*beta*"cd'],
        },
        plan_fingerprint="plan-a",
    )
    assert len(compiled_digest) == 64

    db_path = tmp_path / "bundle-outcomes.sqlite3"
    strategies = [
        (0, "s0", {"query_digest": digest_a}),
        (1, "s1", {"query_digest": digest_a}),
        (2, "s2", {"query_digest": query_bundle_digest(queries_b, plan_fingerprint="plan-a")}),
        (3, "s3", {"query_digest": digest_a}),
    ]
    evaluations = []

    def evaluate(item):
        evaluations.append(item[0])
        return {
            "primary_Hit@1": {"hits": item[0] % 2, "n": 2, "rate": 0.0},
            "class_marker": item[0],
        }

    with BundleOutcomeIndex(db_path, plan_fingerprint="plan-a") as index:
        rows = list(group_equivalent_strategies(
            strategies,
            bundle_key_fn=lambda item: item[2]["query_digest"],
            outcome_index=index,
            evaluate=evaluate,
        ))
        assert [row[0][0] for row in rows] == [0, 1, 2, 3]
        assert rows[0][2] == rows[1][2] == rows[3][2]
        assert rows[0][2] != rows[2][2]
        assert evaluations == [0, 2]
        assert index.misses == 2 and index.hits == 2
        assert stat.S_IMODE(db_path.stat().st_mode) & 0o077 == 0
    raw_bytes = db_path.read_bytes()
    assert b"topic-private" not in raw_bytes
    assert b"alpha" not in raw_bytes
    assert b"beta" not in raw_bytes

    with BundleOutcomeIndex(db_path, plan_fingerprint="plan-a") as reopened:
        hits_before = reopened.hits
        result = reopened.get_or_compute(
            digest_a, lambda: (_ for _ in ()).throw(AssertionError("recomputed"))
        )
        assert result == rows[0][2]
        assert reopened.hits == hits_before + 1
    with pytest.raises(ValueError, match="another plan"):
        BundleOutcomeIndex(db_path, plan_fingerprint="plan-b")


def test_equivalence_summary_cli_is_read_only(capsys):
    assert robust04_exhaustive.main(["--equivalence-summary"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["validated_total"] == 6_345_216_000
    assert output["structural_upper_bound_classes"] == 127_034_882
    assert "workspace" not in json.dumps(output).lower()
