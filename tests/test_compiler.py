"""Tests for the strategy compiler (T1-02..T1-04, T3-01 minimal shape).

Offline: no volume, no mdfind. Covers golden compilation of the README
A/A' examples, allow-list rejection, paren/empty-clause rejection, and
escaping of special characters.
"""

from __future__ import annotations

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


def test_strategy_a_golden():
    (query,) = compiler.compile_strategy(STRATEGY_A, ["a", "b", "c"])
    assert query == (
        '(kMDItemFSName == "*a*"cd || '
        'kMDItemFSName == "*b*"cd || '
        'kMDItemFSName == "*c*"cd)'
    )


def test_strategy_aprime_golden():
    (query,) = compiler.compile_strategy(STRATEGY_APRIME, ["t1"])
    assert query == (
        '(kMDItemFSName == "*t1*"cd || '
        'kMDItemTextContent == "*t1*"cd)'
    )


def test_max_terms_truncates():
    (query,) = compiler.compile_strategy(STRATEGY_A, ["a", "b", "c", "d"])
    assert "*d*" not in query


def test_unknown_attribute_rejected():
    with pytest.raises(CompileError):
        compiler.predicate("kMDItemNoSuchAttr", "x")
    bad = dict(STRATEGY_A, fields=["kMDItemFSNmae"])  # typo
    with pytest.raises(CompileError):
        compiler.validate_strategy(bad)


def test_empty_and_unbalanced_rejected():
    with pytest.raises(CompileError):
        compiler.boolean("AND", [])
    with pytest.raises(CompileError):
        compiler.boolean("AND", ["kMDItemFSName == \"*a*\"cd", "  "])
    with pytest.raises(CompileError):
        compiler.validate_expression("(a || (b)")
    with pytest.raises(CompileError):
        compiler.validate_expression("a || b)")
    with pytest.raises(CompileError):
        compiler.validate_expression("(a || ())")
    with pytest.raises(CompileError):
        compiler.validate_expression('kMDItemFSName == "*a*')
    with pytest.raises(CompileError):
        compiler.compile_strategy(STRATEGY_A, [])
    with pytest.raises(CompileError):
        compiler.predicate("kMDItemFSName", "***", match="raw")


def test_grouped_expression():
    query = compiler.compile_group({"op": "AND", "clauses": [
        {"op": "OR", "clauses": [
            {"field": "kMDItemTextContent", "value": "a"},
            {"field": "kMDItemTextContent", "value": "b"}]},
        {"op": "OR", "clauses": [
            {"field": "kMDItemTextContent", "value": "c"},
            {"field": "kMDItemTextContent", "value": "d"}]},
    ]})
    assert "&&" in query and "||" in query
    compiler.validate_expression(query)  # balanced


def test_escaping_quote_passes_through():
    query = compiler.predicate("kMDItemTextContent", 'said "hello"')
    assert query == 'kMDItemTextContent == "*said \\"hello\\"*"cd'
    compiler.validate_expression(query)


def test_match_modes():
    assert compiler.predicate("kMDItemFSName", "paris", match="exact") == \
        'kMDItemFSName == "paris"cd'
    assert compiler.predicate("kMDItemFSName", "paris", match="prefix") == \
        'kMDItemFSName == "paris*"cd'
    assert compiler.predicate("kMDItemFSName", "paris", match="suffix") == \
        'kMDItemFSName == "*paris"cd'
    assert compiler.predicate("kMDItemFSName", "c?t", match="raw") == \
        'kMDItemFSName == "c?t"cd'


def test_strategy_hash_stable():
    assert compiler.strategy_hash(STRATEGY_A) == compiler.strategy_hash(
        dict(STRATEGY_A))
    assert compiler.strategy_hash(STRATEGY_A) != compiler.strategy_hash(
        STRATEGY_APRIME)
