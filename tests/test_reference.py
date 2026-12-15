"""Tests for the stdlib reference retrievers (T2-03). Offline."""

import pytest

from spotlight_lab import reference
from spotlight_lab.reference import BM25Index, TfidfIndex, tokenize

DOCS = {
    "d1": "Harbor invoice settlement proceeds through the quay office.",
    "d2": "The orchard ledger lists apple crates and pressing dates.",
    "d3": "Harbor invoice duplicate kept for the audit trail.",
    "d4": "請求書番号JB-0701 の費用をご請求します。",
}


def test_tokenize_ascii_and_cjk():
    assert tokenize("Hello World 123") == ["hello", "world", "123"]
    assert tokenize("費用") == ["費", "用", "費用"]
    assert tokenize("") == []
    assert tokenize("Invoice 費用") == ["invoice", "費", "用", "費用"]


def test_bm25_unique_term_ranks_first():
    index = BM25Index(DOCS)
    ranked = index.search("orchard apple crates", top_k=10)
    assert ranked[0][0] == "d2"
    assert all(score >= 0 for _, score in ranked)


def test_bm25_shared_term_prefers_both_harbor_docs():
    index = BM25Index(DOCS)
    top2 = [doc for doc, _ in index.search("harbor invoice", top_k=2)]
    assert top2 == ["d1", "d3"]  # tie (identical profile) -> doc id order


def test_bm25_excludes_source_and_is_deterministic():
    index = BM25Index(DOCS)
    first = index.search("harbor invoice settlement", top_k=10, exclude="d1")
    second = index.search("harbor invoice settlement", top_k=10, exclude="d1")
    assert first == second
    assert all(doc != "d1" for doc, _ in first)
    assert first[0][0] == "d3"


def test_bm25_japanese_query_matches():
    index = BM25Index(DOCS)
    ranked = index.search("請求書 費用", top_k=10)
    assert ranked[0][0] == "d4"


def test_bm25_empty_query_and_empty_corpus():
    index = BM25Index(DOCS)
    assert index.search("", top_k=10) == []
    assert index.search("   ", top_k=10) == []
    with pytest.raises(ValueError):
        BM25Index({})


def test_tfidf_deterministic_and_excludes_source():
    index = TfidfIndex(DOCS)
    first = index.search("harbor invoice settlement", top_k=10, exclude="d1")
    second = index.search("harbor invoice settlement", top_k=10, exclude="d1")
    assert first == second
    assert all(doc != "d1" for doc, _ in first)
    assert first[0][0] == "d3"
    assert all(0.0 <= score <= 1.0 + 1e-9 for _, score in first)


def test_tfidf_unknown_vocabulary_returns_id_order():
    index = TfidfIndex(DOCS)
    ranked = index.search("zxq-no-such-term", top_k=10)
    assert [doc for doc, _ in ranked] == sorted(DOCS)
    assert all(score == 0.0 for _, score in ranked)


def test_reference_indices_are_stdlib_only():
    import ast
    tree = ast.parse(__import__("pathlib").Path(
        reference.__file__).read_text(encoding="utf-8"))
    imports = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.add((node.module or "").split(".")[0])
    assert imports <= {"math", "re", "dataclasses", "__future__"}, imports