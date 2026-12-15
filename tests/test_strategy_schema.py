"""T3-01 strategy schema tests. Offline; no volume."""

import json
from pathlib import Path

import pytest

from spotlight_lab import compiler
from spotlight_lab.compiler import CompileError

STRATEGY_A = {
    "schema_version": 1,
    "source": ["filename"],
    "extractor": "tokens",
    "max_terms": 3,
    "fields": ["kMDItemFSName"],
    "operator": "OR",
    "max_queries": 1,
}

STRATEGY_APRIME = {
    "schema_version": 1,
    "source": ["filename", "body"],
    "extractor": "tfidf",
    "max_terms": 5,
    "fields": ["kMDItemFSName", "kMDItemTextContent"],
    "operator": "OR",
    "max_queries": 1,
}


def test_golden_a_to_aprime():
    (qa,) = compiler.compile_strategy(STRATEGY_A, ["a", "b", "c"])
    assert qa == ('(kMDItemFSName == "*a*"cd || kMDItemFSName == "*b*"cd || kMDItemFSName == "*c*"cd)')
    (qb,) = compiler.compile_strategy(STRATEGY_APRIME, ["t1"])
    assert qb == ('(kMDItemFSName == "*t1*"cd || kMDItemTextContent == "*t1*"cd)')


def test_required_optional_and_underscore_comment():
    norm = compiler.validate_strategy({**STRATEGY_A, "_note": "comment ok"})
    assert norm["match"] == "substring" and norm["modifiers"] == "cd"
    with pytest.raises(CompileError):
        compiler.validate_strategy({k: v for k, v in STRATEGY_A.items() if k != "source"})
    with pytest.raises(CompileError):
        # T4-01 (D18): ``rewriter`` is a valid optional key now; a still-
        # unknown key keeps proving the rejection rule.
        compiler.validate_strategy({**STRATEGY_A, "query_hint": "prf"})
    with pytest.raises(CompileError):
        compiler.validate_strategy({**STRATEGY_A, "match": "fuzzy"})
    with pytest.raises(CompileError):
        compiler.validate_strategy({**STRATEGY_A, "modifiers": "x"})


def test_unknown_attribute_syntax_budget_unescaped_rejected():
    with pytest.raises(CompileError):
        compiler.validate_strategy({**STRATEGY_A, "fields": ["kMDItemNope"]})
    with pytest.raises(CompileError):
        compiler.validate_expression("(a || (b)")
    with pytest.raises(CompileError):
        compiler.validate_strategy({**STRATEGY_A, "max_queries": 2},
                                   budgets={"max_queries_per_topic": 1})
    # Injection attempt is escaped, never executed as syntax.
    q = compiler.predicate("kMDItemFSName", 'a" || evil || "b')
    assert '\\" ' in q or '\\"' in q
    compiler.validate_expression(q)
    with pytest.raises(CompileError):
        compiler.predicate("kMDItemFSName", "***", match="raw")


def test_boundary_values():
    for good_terms, good_q in ((1, 1), (32, 8)):
        norm = compiler.validate_strategy({**STRATEGY_A, "max_terms": good_terms, "max_queries": good_q})
        assert norm["max_terms"] == good_terms
    for bad in ({"max_terms": 0}, {"max_terms": 33}, {"max_queries": 0}, {"max_queries": 9},
                {"max_terms": True}, {"max_terms": "3"}):
        with pytest.raises(CompileError):
            compiler.validate_strategy({**STRATEGY_A, **bad})


def test_schema_migration_old_reruns():
    # Pre-extension v1 without optional keys migrates to defaults.
    norm = compiler.migrate_strategy(dict(STRATEGY_A))
    assert norm["match"] == "substring"
    repo = Path(__file__).resolve().parents[1]
    frozen = json.loads((repo / "strategies" / "baseline-a.json").read_text())
    assert compiler.strategy_hash(frozen) == compiler.strategy_hash(compiler.migrate_strategy(frozen))
    with pytest.raises(CompileError):
        compiler.migrate_strategy({**STRATEGY_A, "schema_version": 99})
    with pytest.raises(CompileError):
        compiler.migrate_strategy({k: v for k, v in STRATEGY_A.items() if k != "schema_version"})


def test_dedup_normalization_same_hash():
    dup = {**STRATEGY_A, "source": ["filename", "filename"],
           "fields": ["kMDItemFSName", "kMDItemFSName"]}
    assert compiler.strategy_hash(dup) == compiler.strategy_hash(STRATEGY_A)


def test_schema_freeze_file_matches_code():
    repo = Path(__file__).resolve().parents[1]
    frozen = json.loads((repo / "configs" / "strategy-schema-v1.json").read_text())
    assert frozen["schema_version"] == compiler.CURRENT_SCHEMA_VERSION
    assert set(frozen["required"]) == set(compiler.REQUIRED_STRATEGY_KEYS)
