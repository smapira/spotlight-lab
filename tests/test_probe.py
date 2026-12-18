"""Tests for probe execution, coverage, stability math, and conventions.

Offline: searches go through injected fakes; the real volume is untouched.
"""

from __future__ import annotations

import json
import threading

import pytest

from spotlight_lab import fixtures, probe
from spotlight_lab.compiler import CompileError


@pytest.fixture
def members(tmp_path):
    corpus = tmp_path / "corpus"
    return fixtures.write_corpus(corpus, fixtures.FIXTURE_SEED), corpus


def _fake_search_factory(mapping):
    """Map query -> list of relpaths (member-table independent fake)."""
    def fake(query):
        return list(mapping.get(query, []))
    return fake


def test_coverage_converges_with_fake(members):
    table, _corpus = members
    mapping = {}
    for rel, field, token in probe.coverage_expectations(table):
        from spotlight_lab import compiler
        mapping[compiler.predicate(field, token)] = [rel]
    result = probe.measure_coverage(
        _corpus, table, interval_s=0.0, timeout_s=5.0,
        search_fn=_fake_search_factory(mapping))
    assert result["coverage"] == 1.0
    assert result["converged"] is True
    assert all(f["found"] for f in result["per_file"])


def test_coverage_timeout_records_exclusion_reason(members):
    table, corpus = members
    result = probe.measure_coverage(
        corpus, table, interval_s=0.0, timeout_s=0.0,
        search_fn=_fake_search_factory({}))
    assert result["coverage"] == 0.0
    assert result["converged"] is False
    reasons = {f["exclusion_reason"] for f in result["per_file"]}
    assert reasons == {"ingestion-timeout"}


def test_coverage_runs_independent_queries_concurrently(tmp_path):
    from spotlight_lab import compiler

    table = {"files": [
        {"relpath": "a.txt", "coverage_token": "token-a"},
        {"relpath": "b.txt", "coverage_token": "token-b"},
    ]}
    mapping = {
        compiler.predicate("kMDItemTextContent", entry["coverage_token"]):
        [entry["relpath"]]
        for entry in table["files"]
    }
    barrier = threading.Barrier(2)

    def concurrent_search(query):
        barrier.wait(timeout=1.0)
        return mapping[query]

    result = probe.measure_coverage(
        tmp_path, table, interval_s=0.0, timeout_s=2.0, max_workers=2,
        search_fn=concurrent_search)
    assert result["coverage"] == 1.0
    assert result["converged"] is True


def test_coverage_batches_filename_and_body_controls_without_cross_hits(tmp_path):
    table = {"files": [
        {"relpath": "a.txt", "coverage_token": "token-a"},
        {"relpath": "b.txt", "coverage_token": "token-b"},
    ]}
    observed_queries = []

    def one_batch(query):
        observed_queries.append(query)
        return ["a.txt"]

    result = probe.measure_coverage(
        tmp_path, table, interval_s=0.1, timeout_s=0.01, batch_size=2,
        search_fn=one_batch)
    assert result["coverage"] == 0.5
    assert result["converged"] is False
    assert len(observed_queries) == 1
    assert "kMDItemFSName == \"a.txt\"" in observed_queries[0]
    assert "kMDItemTextContent == \"*token-a*\"" in observed_queries[0]
    assert "kMDItemFSName == \"b.txt\"" in observed_queries[0]
    assert "kMDItemTextContent == \"*token-b*\"" in observed_queries[0]
    assert "&&" in observed_queries[0]
    assert "||" in observed_queries[0]


def test_title_keyword_txt_probes_are_labeled_undetermined():
    cases = {case.id: case for case in probe.build_attribute_cases()}
    for probe_id in ("attr-05", "attr-06"):
        assert "値未確認" in cases[probe_id].description
        assert "未判定" in cases[probe_id].description
        assert cases[probe_id].expect_kind == "record"


def test_run_cases_judges_empty_and_superset(members):
    _table, corpus = members
    cases = [
        probe.ProbeCase("e1", "bool", "empty", "q-empty", [], "empty"),
        probe.ProbeCase("e2", "bool", "sup", "q-sup",
                        ["bool-01.txt"], "superset"),
    ]
    rows = probe.run_cases(
        corpus, cases,
        search_fn=_fake_search_factory({"q-sup": ["bool-01.txt", "x"]}))
    assert rows[0].verdict == "as-expected"
    assert rows[1].verdict == "as-expected"
    rows = probe.run_cases(
        corpus, cases, search_fn=_fake_search_factory({"q-empty": ["a"]}))
    assert rows[0].verdict == "non-empty"


def test_run_cases_rejects_bad_expression(members):
    _table, corpus = members
    with pytest.raises(CompileError):
        probe.run_cases(
            corpus, [probe.ProbeCase("bad", "g", "d", "(unbalanced", [], "record")],
            search_fn=_fake_search_factory({}))


def test_repeat_query_agreement_math(tmp_path):
    calls = {"n": 0}

    def fake(query):
        calls["n"] += 1
        # Alternate two orders of the same set: set agreement 1.0,
        # order agreement 0.5.
        return ["a", "b"] if calls["n"] % 2 else ["b", "a"]

    stats = probe.repeat_query(tmp_path, 'kMDItemFSName == "*a*"cd', n=4,
                               search_fn=fake)
    assert stats["set_agreement"] == 1.0
    assert stats["order_agreement"] == 0.5
    assert stats["runs"] == 4


def test_percentile_math():
    assert probe.percentile([1.0, 2.0, 3.0, 4.0], 50) == pytest.approx(2.5)
    assert probe.percentile([1.0], 95) == 1.0
    assert probe.percentile([], 50) == 0.0


def test_expression_lint_flags_internal_claims():
    assert probe.lint_observation_text("観測順序を記録した。") == []
    assert "relevance score" in " ".join(
        probe.lint_observation_text("relevance score が高い順に返った。"))
    assert probe.lint_observation_text("ランキングが改善した。") != []


def test_ledger_rows_have_no_full_paths(tmp_path):
    rows = [probe.ledger_row(probe_id="p", group="g", query="q",
                             verdict="recorded", latency_s=0.1,
                             coverage=1.0, note="n")]
    out = probe.append_ledger(tmp_path / "ledger.jsonl", rows)
    loaded = json.loads(out.read_text(encoding="utf-8").splitlines()[0])
    assert loaded["probe_id"] == "p"
    assert "/Volumes" not in json.dumps(loaded, ensure_ascii=False)


def test_case_builders_cover_all_groups():
    cases = probe.build_all_cases()
    groups = {c.id.split("-")[0] for c in cases}
    assert {"attr", "match", "bool", "text", "stab"} <= groups
    for case in cases:
        assert case.query and case.query.strip()


def test_size_class_marks_extremes():
    assert probe.size_class(0) == "empty-result"
    assert probe.size_class(3) is None
    assert probe.size_class(10).startswith("over-broad")
