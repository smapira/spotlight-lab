"""T4-01 rewriter tests: schema extension, expansions, providers, skip, JA diff.

Offline; fake adapter, stdlib metrics. No volume, no network, no API keys.
"""

import re
from pathlib import Path

import pytest

from spotlight_lab import benchmark, compiler, contrast, ledger, optimizer, rewriters
from spotlight_lab.compiler import CompileError
from spotlight_lab.proposer import enumerate_space
from spotlight_lab.spotlight import SearchResult

STRATEGY_A = {
    "schema_version": 1, "source": ["filename"], "extractor": "tokens",
    "max_terms": 3, "fields": ["kMDItemFSName"], "operator": "OR", "max_queries": 1,
}
# T3-frozen hashes (pinned 2026-12-16, pre-T4): the v1 extension must keep
# rewriter-less strategies byte-identical.
HASH_A = "1ac6283b1b5179b1"
HASH_APRIME = "cb086d79d2867073"
STRATEGY_APRIME = {
    "schema_version": 1, "source": ["filename", "body"], "extractor": "tfidf",
    "max_terms": 5, "fields": ["kMDItemFSName", "kMDItemTextContent"],
    "operator": "OR", "max_queries": 1,
}
ANCHOR_GRID_BEST = {
    "schema_version": 1, "source": ["filename"], "extractor": "tokens",
    "max_terms": 3, "fields": ["kMDItemFSName", "kMDItemTextContent"],
    "operator": "AND", "max_queries": 1,
}
SPACE_T4 = {
    "source": [["filename"]],
    "extractor": ["tokens"],
    "max_terms": [3],
    "fields": [["kMDItemFSName", "kMDItemTextContent"]],
    "operator": ["AND"],
    "max_queries": [1],
    "rewriter": ["prf", "q2d-distill", "q2d-naive"],
}


# --- schema extension: backward compatible -------------------------------

def test_hash_stability_for_rewriter_less_strategies():
    assert compiler.strategy_hash(STRATEGY_A) == HASH_A
    assert compiler.strategy_hash(STRATEGY_APRIME) == HASH_APRIME
    explicit_none = dict(STRATEGY_A, rewriter="none")
    assert compiler.strategy_hash(explicit_none) == HASH_A
    assert compiler.strategy_hash(dict(STRATEGY_A, rewriter_params={})) == HASH_A


def test_rewriter_defaults_and_golden_unchanged():
    norm = compiler.validate_strategy(dict(STRATEGY_A))
    assert norm["rewriter"] == "none" and norm["rewriter_params"] == {}
    (qa,) = compiler.compile_strategy(dict(STRATEGY_A, rewriter="none"), ["a", "b"])
    (qb,) = compiler.compile_strategy(STRATEGY_A, ["a", "b"])
    assert qa == qb
    prf = compiler.validate_strategy(dict(STRATEGY_A, rewriter="prf"))
    assert prf["rewriter_params"] == {"feedback_docs": 3, "expansion_terms": 3}
    q2d = compiler.validate_strategy(dict(STRATEGY_A, rewriter="q2d-distill"))
    assert q2d["rewriter_params"] == {"expansion_terms": 3}
    assert compiler.strategy_hash(prf) != HASH_A  # distinct behavior, distinct hash


def test_rewriter_params_rejected():
    with pytest.raises(CompileError):
        compiler.validate_strategy(dict(STRATEGY_A, rewriter="rm3-exact"))
    with pytest.raises(CompileError):
        compiler.validate_strategy(dict(STRATEGY_A, rewriter="prf",
                                        rewriter_params={"unknown": 1}))
    with pytest.raises(CompileError):
        compiler.validate_strategy(dict(STRATEGY_A, rewriter="prf",
                                        rewriter_params={"expansion_terms": 99}))
    with pytest.raises(CompileError):
        compiler.validate_strategy(dict(STRATEGY_A, rewriter_params="prf"))
    with pytest.raises(CompileError):
        # ``none`` with params would silently do nothing.
        compiler.validate_strategy(dict(STRATEGY_A, rewriter="none",
                                        rewriter_params={"expansion_terms": 2}))


def test_space_helpers_accept_optional_rewriter_dim(tmp_path):
    import json
    combos = enumerate_space(SPACE_T4)
    assert [c["rewriter"] for c in combos] == ["prf", "q2d-distill", "q2d-naive"]
    assert optimizer.space_size(SPACE_T4) == 3
    cfg_path = tmp_path / "t4config.json"
    cfg_path.write_text(json.dumps(_opt_config()), encoding="utf-8")
    loaded = optimizer.load_campaign_config(cfg_path)
    assert loaded["search_space"]["rewriter"] == ["prf", "q2d-distill", "q2d-naive"]
    bad = _opt_config()
    bad["search_space"] = dict(SPACE_T4, rewriter=["rm3-exact"])
    bad_path = tmp_path / "bad.json"
    bad_path.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError, match="rewriter"):
        optimizer.load_campaign_config(bad_path)


# --- expansion units ------------------------------------------------------

def test_prf_expansion_is_deterministic_and_novel():
    spec = benchmark.build_spec(benchmark.BENCHMARK_SEED)
    texts = dict(spec["files"])
    idf = benchmark_idf(texts)
    bodies = [texts["dockside-invoice-entry-a.txt"],
              texts["dockside-invoice-entry-b.txt"]]
    base = ["quay", "receipt"]
    first = rewriters.prf_expansion_terms(base, bodies, idf, 3)
    assert first == rewriters.prf_expansion_terms(base, bodies, idf, 3)
    assert len(first) == 3
    assert not (set(first) & set(base))  # novel terms only
    assert rewriters.prf_expansion_terms(base, [], idf, 3) == []
    # English stopwords survive the shared indexable filter (it only drops
    # coverage tokens / corpus prefixes / digits / single ASCII letters) —
    # demoting them is the distillation step's job, not the filter's.
    assert rewriters.prf_expansion_terms(base, ["the the the"], idf, 3) == ["the"]


def benchmark_idf(texts):
    from spotlight_lab import features
    return features.build_idf(texts)


def test_prf_passes_cjk_through():
    spec = benchmark.build_spec(benchmark.BENCHMARK_SEED)
    texts = dict(spec["files"])
    idf = benchmark_idf(texts)
    src = "bmk-ja-01-seikyu-請求書-src.txt"
    bodies = [texts[r] for r in spec["topics"]["FB-JA-01"]["relevant"]]
    expanded = rewriters.prf_expansion_terms(["seikyu", "請求書"], bodies, idf, 3)
    assert expanded  # the RQ4 seed: Japanese feedback yields Japanese terms
    assert any(any("\u3040" <= ch <= "\u30ff" or "\u4e00" <= ch <= "\u9fff"
                   for ch in term) for term in expanded)


def test_stub_pseudodoc_deterministic_and_marked():
    spec = benchmark.build_spec(benchmark.BENCHMARK_SEED)
    texts = dict(spec["files"])
    src = "bmk-en-09-quay-receipt-src.txt"
    first = rewriters.stub_pseudodoc(src, texts[src])
    assert first == rewriters.stub_pseudodoc(src, texts[src])
    assert "query2doc-stub" in first
    assert rewriters.pseudodoc_digest(first) == rewriters.pseudodoc_digest(first)


def test_distill_vs_naive_differs():
    pseudo = ("query2doc-stub expansion context. the archive reading room "
              "closes at dusk. zxq-quay-receipt-09 quay receipt tallies.")
    idf = {"the": 0.1, "archive": 0.5, "zxq": 4.0, "quay": 3.0,
           "receipt": 3.0, "tallies": 3.5}
    distilled = rewriters.distill_terms(pseudo, idf, 3)
    naive = rewriters.naive_terms(pseudo, 10)
    assert distilled != naive[:3]
    assert "the" in naive and "the" not in distilled  # filtering is the delta
    assert len(distilled) <= 3 and len(naive) <= 10


# --- providers ------------------------------------------------------------

def test_stub_provider_offline_zero_cost():
    provider = rewriters.create_pseudodoc_provider("stub")
    generated = provider.generate("bmk-en-01-harbor-invoice-src.txt", "Harbor invoice body.")
    assert generated["tokens"] == 0 and generated["cost"] == 0.0
    assert generated["digest"] and generated["model"] == "stub-q2d"
    with pytest.raises(ValueError):
        rewriters.create_pseudodoc_provider("nope")


def test_remote_provider_skips_without_opt_in(monkeypatch):
    monkeypatch.delenv(rewriters.Q2D_ENV_KEY, raising=False)
    provider = rewriters.create_pseudodoc_provider("remote", remote_enabled=False)
    with pytest.raises(rewriters.LLMUnavailableError):
        provider.generate("src.txt", "body")
    flagged = rewriters.create_pseudodoc_provider("remote", remote_enabled=True)
    with pytest.raises(rewriters.LLMUnavailableError):
        flagged.generate("src.txt", "body")  # no key in this environment


# --- expression convention: no exact-RM3 claims ---------------------------

def test_no_exact_rm3_claim():
    root = Path(__file__).resolve().parents[1] / "src" / "spotlight_lab"
    forbidden = [re.compile(p, re.IGNORECASE) for p in
                 (r"equivalent to RM3", r"identical to RM3",
                  r"exact RM3 implementation", r"true RM3")] 
    violations = []
    for path in sorted(root.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "rm3" not in text.lower():
            continue
        assert "inspir" in text.lower(), f"{path.name} mentions RM3 without -inspired hedge"
        for pattern in forbidden:
            if pattern.search(text):
                violations.append(f"{path.name}: {pattern.pattern}")
    assert not violations, violations


# --- optimizer integration (offline fake Spotlight) -----------------------

def _body_aware_fake(root, files):
    stop = {"kmditemfsname", "kmditemtextcontent", "cd", "c", "d"}

    def fake(root_arg, query):
        words = {w for w in re.findall(r"[a-z0-9\u3040-\u30ff\u4e00-\u9fff]+",
                                       query.lower())
                 if len(w) >= 2 and w not in stop}
        hits = []
        for rel, body in files.items():
            hay = (Path(rel).name + "\n" + body).lower()
            if any(w in hay for w in words):
                hits.append(str(Path(root) / rel))
        return SearchResult(query=query, root=str(root_arg), paths=hits,
                            latency_s=0.001)
    return fake


def _manifest(members, qrels):
    return {
        "campaign": "optimization-t4-test",
        "date": "2026-12-16",
        "corpus_version": benchmark.CORPUS_VERSION,
        "expected_snapshot": members["spec_digest"],
        "qrels_dev_sha256": benchmark.qrels_hash(qrels["dev"]),
        "qrels_test_sha256": benchmark.qrels_hash(qrels["test"]),
        "splits": {"dev": list(benchmark.DEV_TOPICS), "test": list(benchmark.TEST_TOPICS)},
        "k": 100, "rel_threshold": 1,
        "budgets": {"max_queries_per_topic": 2, "query_timeout_s": 30.0,
                      "max_cost_per_topic": 0.0},
        "required_coverage": 1.0,
        "coverage_interval_s": 0.0, "coverage_timeout_s": 30.0,
        "fusion": "concat-dedup-first", "unjudged_policy": "report-only",
        "adapter": "fake (offline test)",
        "baselines": {}, "limitations": "test",
    }


def _opt_config():
    return {
        "campaign": "optimization-t4-test",
        "date": "2026-12-16",
        "base_manifest": "experiments/optimization-t4-2026-12-16.json",
        "split": "dev",
        "budgets": {"max_trials": 3, "max_wallclock_s": 600, "max_cost_total": 0.0},
        "search_space": dict(SPACE_T4),
        "proposer": "grid",
        "seed": 20261216,
    }


def _run_t4(tmp_path, *, remote_enabled=False):
    spec = benchmark.build_spec(benchmark.BENCHMARK_SEED)
    root = tmp_path / "bench"
    benchmark.write_corpus(root, spec["files"])
    members = benchmark.build_members(benchmark.BENCHMARK_SEED, spec["files"],
                                       spec["order"], spec["topics"])
    qrels = benchmark.build_qrels(spec["topics"],
                                  {"dev": benchmark.DEV_TOPICS,
                                   "test": benchmark.TEST_TOPICS})
    manifest = _manifest(members, qrels)
    out = tmp_path / "out-t4"
    summary = optimizer.run_campaign(
        optimize_config=_opt_config(), base_manifest=manifest,
        dev_qrels=qrels["dev"], corpus_texts=dict(spec["files"]),
        corpus_root=root, corpus_snapshot=members["spec_digest"],
        qrels_sha256=benchmark.qrels_hash(qrels["dev"]), coverage=1.0,
        os_build="test-build", out_dir=out,
        search_fn=_body_aware_fake(root, spec["files"]),
        baseline_strategy=ANCHOR_GRID_BEST, proposer_name="grid", seed=20261216,
        use_ir_measures=False, remote_enabled=remote_enabled)
    return summary, out, qrels


def test_t4_contrast_completes_with_stub_and_reports_ja_diff(tmp_path):
    summary, out, qrels = _run_t4(tmp_path)
    assert summary["n_trials"] == 4  # anchor + prf + distill + naive
    rows = ledger.load_ledger(out / "ledger.jsonl")
    assert len(rows) == 4
    for row in rows:
        for col in ledger.REQUIRED_COLUMNS:
            assert col in row
        ledger.assert_privacy_safe(row)  # terms + relpaths only, never bodies
    scored = [r for r in rows if r["decision"] in ("accepted", "rejected")]
    assert len(scored) == 4  # stub path executes every arm offline
    assert all("expansion" in r for r in scored)
    assert all(r["expansion"]["FB-JA-01"]["rewriter"]
               == r["strategy"]["rewriter"] for r in scored)
    # PRF arm issues the feedback + final rounds within the frozen ceiling.
    prf = next(r for r in scored if r["strategy"]["rewriter"] == "prf")
    assert prf["expansion"]["FB-EN-01"]["num_queries"] == 2
    assert prf["expansion"]["FB-EN-01"]["feedback_docs"]
    # Contrast artifacts exist with the distill-vs-naive delta.
    assert (out / "contrast.json").exists() and (out / "contrast.md").exists()
    payload = contrast.build_contrast(rows, qrels["dev"])
    assert payload["n_arms_scored"] == 4
    assert payload["distill_vs_naive"] is not None
    # RQ4 seed: the dev Japanese topic differs from the anchor on >= 1 arm.
    assert payload["japanese_diff_count"] >= 1
    ja = [d for d in payload["japanese_diffs"]
          if d["topic"] == "FB-JA-01" and d["changed"]]
    assert ja, "FB-JA-01 must differ from the anchor on at least one arm"


def test_llm_disabled_campaign_skips_q2d_and_completes(tmp_path, monkeypatch):
    monkeypatch.delenv(rewriters.Q2D_ENV_KEY, raising=False)
    summary, out, qrels = _run_t4(tmp_path, remote_enabled=True)
    rows = ledger.load_ledger(out / "ledger.jsonl")
    assert summary["n_trials"] == 4
    skips = [r for r in rows
             if r["decision"] == "discarded"
             and "llm-unavailable-skip" in r["failure_reason"]]
    assert len(skips) == 2  # q2d-distill + q2d-naive skip via remote provider
    assert {r["strategy"]["rewriter"] for r in skips} == {"q2d-distill", "q2d-naive"}
    scored = [r for r in rows if r["decision"] in ("accepted", "rejected")]
    assert {r["strategy"]["rewriter"] for r in scored} == {"none", "prf"}
    assert summary["best_trial"] in {r["trial_id"] for r in scored}
    payload = contrast.build_contrast(rows, qrels["dev"])
    assert len(payload["skipped_llm_arms"]) == 2
