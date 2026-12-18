"""Tests for the fallback benchmark (T2-01 / T2-03). Offline; no volume."""

import json
import re
from pathlib import Path

import pytest

from spotlight_lab import benchmark, compiler
from spotlight_lab.benchmark import (
    BENCHMARK_SEED,
    DEV_TOPICS,
    TEST_TOPICS,
)
from spotlight_lab.spotlight import SearchResult


def spec():
    return benchmark.build_spec(BENCHMARK_SEED)


def test_spec_is_deterministic():
    a = benchmark.build_spec(BENCHMARK_SEED)
    b = benchmark.build_spec(BENCHMARK_SEED)
    assert a["files"] == b["files"]
    assert benchmark.spec_digest(a["files"]) == benchmark.spec_digest(b["files"])
    assert len(a["files"]) == 56
    assert len(a["topics"]) == 12


def test_splits_are_frozen_topic_unit_and_disjoint():
    assert len(DEV_TOPICS) == 8
    assert len(TEST_TOPICS) == 4
    assert not (set(DEV_TOPICS) & set(TEST_TOPICS))
    s = spec()
    assert set(DEV_TOPICS) | set(TEST_TOPICS) == set(s["topics"])
    dev_langs = {s["topics"][t]["lang"] for t in DEV_TOPICS}
    test_langs = {s["topics"][t]["lang"] for t in TEST_TOPICS}
    assert dev_langs == {"en", "ja"} and test_langs == {"en", "ja"}
    assert any(s["topics"][t]["difficulty"].startswith("hard")
               for t in DEV_TOPICS)
    assert any(s["topics"][t]["difficulty"].startswith("hard")
               for t in TEST_TOPICS)


def test_qrels_shape_and_independence():
    s = spec()
    qrels = benchmark.build_qrels(s["topics"],
                                  {"dev": DEV_TOPICS, "test": TEST_TOPICS})
    for split, tids in (("dev", DEV_TOPICS), ("test", TEST_TOPICS)):
        assert set(qrels[split]) == set(tids)
        for tid in tids:
            info = qrels[split][tid]
            assert info["source"] not in info["relevant"]
            assert all(g == 1 for g in info["relevant"].values())
            n = len(info["relevant"])
            assert n == (2 if info["lang"] == "ja" else 3)
    assert benchmark.qrels_hash(qrels["dev"]) != benchmark.qrels_hash(qrels["test"])


def test_keys_are_unique_and_contained():
    s = spec()
    keys = [info["key"] for info in s["topics"].values()]
    assert len(set(keys)) == len(keys)
    for tid, info in s["topics"].items():
        for doc in [info["source"], *info["relevant"]]:
            assert info["key"] in s["files"][doc]
        for other, oinfo in s["topics"].items():
            if other == tid:
                continue
            for doc in [info["source"], *info["relevant"]]:
                assert oinfo["key"] not in s["files"][doc]
    for relpath, body in s["files"].items():
        if relpath.startswith("bmk-distractor"):
            assert not re.search(r"zxq-\S+", body), relpath


def test_filename_overlap_design_easy_vs_hard():
    s = spec()
    for tid, info in s["topics"].items():
        src_terms = set(benchmark.filename_terms(info["source"]))
        assert src_terms, tid
        overlaps = [rel for rel in info["relevant"]
                    if src_terms & set(benchmark.filename_terms(rel))]
        if info["difficulty"].startswith("hard"):
            assert not overlaps, (tid, src_terms)
        else:
            assert len(overlaps) == len(info["relevant"]), (tid, src_terms)


def test_filename_terms_examples():
    assert benchmark.filename_terms("bmk-en-01-harbor-invoice-src.txt") == [
        "harbor", "invoice"]
    assert benchmark.filename_terms("bmk-ja-01-seikyu-請求書-src.txt") == [
        "seikyu", "請求書"]
    assert benchmark.filename_terms("bmk-en-09-quay-receipt-src.txt") == [
        "quay", "receipt"]


def test_members_table_matches_files():
    s = spec()
    members = benchmark.build_members(BENCHMARK_SEED, s["files"],
                                      s["order"], s["topics"])
    assert members["file_count"] == 56
    tokens = [f["coverage_token"] for f in members["files"]]
    assert len(set(tokens)) == 56
    for entry in members["files"]:
        body = s["files"][entry["relpath"]]
        assert entry["coverage_token"] in body
        import hashlib
        assert entry["sha256"] == hashlib.sha256(body.encode()).hexdigest()


def test_strategy_a_file_is_frozen_and_valid():
    repo = Path(__file__).resolve().parents[1]
    strategy = json.loads((repo / "strategies" / "baseline-a.json").read_text())
    normalized = compiler.validate_strategy(strategy)
    assert normalized["source"] == ["filename"]
    assert normalized["fields"] == ["kMDItemFSName"]
    assert normalized["operator"] == "OR"
    assert normalized["max_terms"] == 3
    assert normalized["max_queries"] == 1
    queries = compiler.compile_strategy(
        strategy, ["harbor", "invoice"])
    assert len(queries) == 1 and "||" in queries[0]


def test_write_corpus_stays_under_root(tmp_path):
    s = spec()
    root = tmp_path / "bench"
    benchmark.write_corpus(root, s["files"])
    written = {p.relative_to(root).as_posix()
               for p in root.rglob("*") if p.is_file()}
    assert written == set(s["files"])
    snap = benchmark.corpus_snapshot(root)
    assert snap["digest"] == benchmark.spec_digest(s["files"])
    assert snap["file_count"] == 56
    streamed = benchmark.corpus_snapshot(root, include_files=False)
    assert streamed == {"digest": snap["digest"], "file_count": snap["file_count"]}


def _coverage_fake_factory(members):
    token_to_rel = {f["relpath"]: f["coverage_token"]
                    for f in members["files"]}
    rel_to_token = {v: k for k, v in token_to_rel.items()}

    def fake(query):
        m = re.search(r"bmcov\d+", query)
        if m and m.group(0) in rel_to_token:
            return [rel_to_token[m.group(0)]]
        return []
    return fake


def _spotlight_fake_factory(root, files):
    """Fake FSName matcher: filename contains a query word (len>=2)."""
    stop = {"kmditemfsname", "cd", "c", "d"}

    def fake(root_arg, query):
        words = {w for w in re.findall(r"[a-z0-9\u3040-\u30ff\u4e00-\u9fff]+",
                                       query.lower())
                 if len(w) >= 2 and w not in stop}
        hits = [str(Path(root) / rel)
                for rel in files
                if any(w in Path(rel).name.lower() for w in words)]
        return SearchResult(query=query, root=str(root_arg), paths=hits,
                            latency_s=0.001)
    return fake


def _manifest(tmp_path, spec_digest, dev_sha, test_sha, **over):
    manifest = {
        "campaign": "benchmark-fallback-test",
        "date": "2026-12-16",
        "corpus_version": benchmark.CORPUS_VERSION,
        "expected_snapshot": spec_digest,
        "qrels_dev_sha256": dev_sha,
        "qrels_test_sha256": test_sha,
        "splits": {"dev": list(DEV_TOPICS), "test": list(TEST_TOPICS)},
        "k": 100,
        "rel_threshold": 1,
        "budgets": {"max_queries_per_topic": 1, "query_timeout_s": 30.0,
                   "max_cost_per_topic": 0.0},
        "required_coverage": 1.0,
        "coverage_interval_s": 0.0,
        "coverage_timeout_s": 30.0,
        "fusion": "concat-dedup-first",
        "unjudged_policy": "report-only",
        "adapter": "fake (offline test)",
        "baselines": {"spotlight-a": "strategy A", "bm25": "stdlib",
                     "tfidf": "stdlib"},
        "limitations": "offline test manifest",
    }
    manifest.update(over)
    return manifest


def _run_dev(tmp_path, **manifest_over):
    s = spec()
    root = tmp_path / "bench"
    benchmark.write_corpus(root, s["files"])
    members = benchmark.build_members(BENCHMARK_SEED, s["files"],
                                      s["order"], s["topics"])
    qrels = benchmark.build_qrels(s["topics"],
                                  {"dev": DEV_TOPICS, "test": TEST_TOPICS})
    manifest = _manifest(tmp_path, members["spec_digest"],
                         benchmark.qrels_hash(qrels["dev"]),
                         benchmark.qrels_hash(qrels["test"]),
                         **manifest_over)
    repo = Path(__file__).resolve().parents[1]
    strategy = json.loads((repo / "strategies" / "baseline-a.json").read_text())
    out = tmp_path / "results"
    result = benchmark.run_campaign(
        campaign_manifest=manifest, corpus_root=root,
        split_qrels=qrels["dev"], split="dev", strategy_a=strategy,
        out_dir=out, search_fn=_spotlight_fake_factory(root, s["files"]),
        coverage_search_fn=_coverage_fake_factory(members),
        members={"files": members["files"]}, use_ir_measures=False)
    return result, manifest, qrels, members, root


def test_offline_campaign_run_scores_all_baselines(tmp_path):
    result, manifest, qrels, members, root = _run_dev(tmp_path)
    assert result["snapshot_match"] is True
    assert result["coverage"] == pytest.approx(1.0)
    assert set(result["scores"]) == {"spotlight-a", "bm25", "tfidf"}
    for name, score in result["scores"].items():
        assert score["n_topics"] == 8
        assert score["n_scored"] == 8
        assert score["exclusion_rate"] == pytest.approx(0.0)
    assert (tmp_path / "results" / "dev.json").exists()
    # BM25 over body text finds filename-mismatched hard relevants.
    bm25 = result["scores"]["bm25"]["aggregate"]
    assert bm25["Hit@100"] == pytest.approx(1.0)


def test_sealed_guard_refuses_reuse(tmp_path):
    s = spec()
    root = tmp_path / "bench"
    benchmark.write_corpus(root, s["files"])
    members = benchmark.build_members(BENCHMARK_SEED, s["files"],
                                      s["order"], s["topics"])
    qrels = benchmark.build_qrels(s["topics"],
                                  {"dev": DEV_TOPICS, "test": TEST_TOPICS})
    manifest = _manifest(tmp_path, members["spec_digest"],
                         benchmark.qrels_hash(qrels["dev"]),
                         benchmark.qrels_hash(qrels["test"]))
    repo = Path(__file__).resolve().parents[1]
    strategy = json.loads((repo / "strategies" / "baseline-a.json").read_text())
    out = tmp_path / "results"
    kwargs = {"campaign_manifest": manifest, "corpus_root": root,
              "split_qrels": qrels["test"], "split": "test",
              "strategy_a": strategy, "out_dir": out,
              "search_fn": _spotlight_fake_factory(root, s["files"]),
              "coverage_search_fn": _coverage_fake_factory(members),
              "members": {"files": members["files"]},
              "use_ir_measures": False}
    first = benchmark.run_campaign(**kwargs)
    assert first["sealed_run_number"] == 1
    assert benchmark.sealed_run_count(out) == 1
    with pytest.raises(benchmark.SealedReuseError):
        benchmark.run_campaign(**kwargs)
    with pytest.raises(benchmark.SealedReuseError):
        benchmark.run_campaign(**kwargs, allow_repeat_test=True)  # no reason
    second = benchmark.run_campaign(**kwargs, allow_repeat_test=True,
                                    repeat_reason="offline test repeat")
    assert second["sealed_run_number"] == 2


def test_qrels_mismatch_fails_fast(tmp_path):
    result, manifest, qrels, members, root = _run_dev(tmp_path)
    tampered = json.loads(json.dumps(qrels["dev"]))
    tampered["FB-EN-01"]["relevant"]["bmk-distractor-01-invoice-draft.txt"] = 1
    repo = Path(__file__).resolve().parents[1]
    strategy = json.loads((repo / "strategies" / "baseline-a.json").read_text())
    with pytest.raises(benchmark.QrelsMismatchError):
        benchmark.run_campaign(
            campaign_manifest=manifest, corpus_root=root,
            split_qrels=tampered, split="dev", strategy_a=strategy,
            out_dir=tmp_path / "r2", use_ir_measures=False)


def test_snapshot_mismatch_excludes_all(tmp_path):
    result, manifest, qrels, members, root = _run_dev(
        tmp_path, expected_snapshot="deadbeefdeadbeef")
    for score in result["scores"].values():
        assert score["n_scored"] == 0
        assert score["exclusion_rate"] == pytest.approx(1.0)
        assert any("snapshot-mismatch" in r
                   for r in score["exclusions_by_reason"])
    assert result["snapshot_match"] is False


def test_runner_error_is_recorded_not_crash(tmp_path):
    s = spec()
    qrels = benchmark.build_qrels(s["topics"], {"dev": DEV_TOPICS})

    def boom(root_arg, query):
        raise RuntimeError("fake adapter failure")
    repo = Path(__file__).resolve().parents[1]
    strategy = json.loads((repo / "strategies" / "baseline-a.json").read_text())
    records = benchmark.run_spotlight_baseline(qrels["dev"], tmp_path,
                                              strategy, boom)
    assert all(rec["error"].startswith("RuntimeError")
               for rec in records.values())
    assert all(rec["ranking"] == [] for rec in records.values())
