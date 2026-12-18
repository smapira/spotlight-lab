"""Features (term extraction) tests. Offline."""

import math
import os
import tracemalloc

import pytest

from spotlight_lab import benchmark, features

STRATEGY_A = {
    "schema_version": 1, "source": ["filename"], "extractor": "tokens",
    "max_terms": 3, "fields": ["kMDItemFSName"], "operator": "OR", "max_queries": 1,
}


def test_filename_tokens_preserves_benchmark():
    spec = benchmark.build_spec(benchmark.BENCHMARK_SEED)
    texts = dict(spec["files"])
    terms = features.extract_terms(STRATEGY_A, "bmk-en-01-harbor-invoice-src.txt", texts)
    assert terms == benchmark.filename_terms("bmk-en-01-harbor-invoice-src.txt", 3)


def test_body_adds_key_and_tfidf_reranks():
    spec = benchmark.build_spec(benchmark.BENCHMARK_SEED)
    texts = dict(spec["files"])
    strat = dict(STRATEGY_A, source=["filename", "body"], max_terms=5)
    tokens = features.extract_terms(strat, "bmk-en-09-quay-receipt-src.txt", texts)
    assert len(tokens) <= 5
    # Body carries the topic key shared with relevants.
    key = spec["topics"]["FB-EN-09"]["key"]
    assert any(part in tokens for part in key.lower().split("-"))
    tfidf = features.extract_terms(dict(strat, extractor="tfidf"),
                                   "bmk-en-09-quay-receipt-src.txt", texts)
    assert len(tfidf) <= 5
    assert not any(t.startswith("bmcov") for t in tokens + tfidf)
    assert any(part in tfidf for part in key.lower().split("-") if len(part) >= 2)


def test_metadata_contributes_nothing_documented():
    spec = benchmark.build_spec(benchmark.BENCHMARK_SEED)
    texts = dict(spec["files"])
    only_meta = dict(STRATEGY_A, source=["metadata"])
    assert features.extract_terms(only_meta, "bmk-en-01-harbor-invoice-src.txt", texts) == []


def test_idf_streams_large_synthetic_corpus_with_bounded_memory():
    def documents():
        for i in range(20_000):
            yield f"synthetic-document-{i}.txt", "sharedword alpha beta"

    tracemalloc.start()
    try:
        idf = features.build_idf(documents())
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert idf["sharedword"] == math.log(2)
    assert peak < 2_000_000


def test_corpus_text_store_reads_on_demand_and_streams_idf(tmp_path):
    root = tmp_path / "synthetic"
    root.mkdir()
    (root / "first.txt").write_text("sharedword alpha", encoding="utf-8")
    (root / "second.txt").write_text("sharedword beta", encoding="utf-8")
    store = benchmark.CorpusTextStore(root)

    assert store.get("first.txt") == "sharedword alpha"
    assert "second.txt" in store
    assert "../outside.txt" not in store
    assert features.build_idf(store) == features.build_idf({
        "first.txt": "sharedword alpha",
        "second.txt": "sharedword beta",
    })


def test_private_idf_cache_builds_once_and_reuses_for_same_snapshot(tmp_path):
    cache_root = tmp_path / "private-scratch"
    cache_root.mkdir(mode=0o700)
    cache_path = cache_root / "robust04-idf.json"
    repo = tmp_path / "repo"
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    texts = {
        "first.txt": "sharedword alpha",
        "second.txt": "sharedword beta",
    }

    idf_built, status = features.load_or_build_idf_cache(
        cache_path,
        texts,
        corpus_snapshot="snapshot-a",
        repo_root=repo,
        corpus_root=corpus,
    )
    assert status == "built"
    if os.name == "posix":
        assert cache_path.stat().st_mode & 0o777 == 0o600

    class NoReadStore:
        def iter_texts(self):
            raise AssertionError("cache hit must not re-scan the corpus")

    idf_loaded, status = features.load_or_build_idf_cache(
        cache_path,
        NoReadStore(),
        corpus_snapshot="snapshot-a",
        repo_root=repo,
        corpus_root=corpus,
    )
    assert status == "loaded"
    assert idf_loaded == idf_built
    assert features.load_idf_cache(
        cache_path,
        corpus_snapshot="snapshot-a",
        repo_root=repo,
        corpus_root=corpus,
    ) == idf_built
    with pytest.raises(ValueError, match="does not match the corpus snapshot"):
        features.load_or_build_idf_cache(
            cache_path,
            NoReadStore(),
            corpus_snapshot="snapshot-b",
            repo_root=repo,
            corpus_root=corpus,
        )
    with pytest.raises(ValueError, match="does not match the corpus snapshot"):
        features.load_idf_cache(
            cache_path,
            corpus_snapshot="snapshot-b",
            repo_root=repo,
            corpus_root=corpus,
        )


def test_idf_cache_rejects_repository_and_corpus_paths(tmp_path):
    repo = tmp_path / "repo"
    corpus = tmp_path / "corpus"
    repo.mkdir()
    corpus.mkdir()
    with pytest.raises(ValueError, match="outside the repository and corpus"):
        features.validate_idf_cache_path(
            repo / "cache.json", repo_root=repo, corpus_root=corpus
        )
    with pytest.raises(ValueError, match="outside the repository and corpus"):
        features.validate_idf_cache_path(
            corpus / "cache.json", repo_root=repo, corpus_root=corpus
        )
