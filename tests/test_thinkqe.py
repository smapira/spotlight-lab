"""T5 / issue #9 tests: ThinkQE-inspired iterative expansion + reasoning.

Offline, synthetic fixtures, fake adapter, stdlib metrics. No host corpus,
no network, no API keys, no held-out data.
"""

import json
import re
from pathlib import Path

import pytest

from spotlight_lab import (benchmark, compiler, features, ledger, optimizer,
                          reasoning, rewriters, robust04_exhaustive)
from spotlight_lab.compiler import CompileError
from spotlight_lab.spotlight import SearchResult

STRATEGY_A = {
    "schema_version": 1, "source": ["filename"], "extractor": "tokens",
    "max_terms": 3, "fields": ["kMDItemFSName"], "operator": "OR",
    "max_queries": 1,
}
HASH_A = "1ac6283b1b5179b1"  # pre-T4/T5 pinned hash (unchanged)


def _fake_search(root, texts):
    stop = {"kmditemfsname", "kmditemtextcontent", "cd", "c", "d"}

    def fake(root_arg, query):
        words = [w for w in re.findall(r"[a-z0-9]+", query.lower())
                 if len(w) >= 2 and w not in stop]
        ranked = []
        for rel, body in texts.items():
            hay = (rel + " " + body).lower()
            matched = sum(1 for w in set(words) if w in hay)
            if matched:
                ranked.append((-matched, rel))
        ranked.sort()
        paths = [str(Path(root_arg) / rel) for _, rel in ranked]
        return SearchResult(query=query, root=str(root_arg), paths=paths,
                            latency_s=0.001)
    return fake


def _write(root, texts):
    root.mkdir(parents=True, exist_ok=True)
    for rel, body in texts.items():
        (root / rel).write_text(body, encoding="utf-8")


def _thinkqe(max_queries=2, **params):
    base = {
        "schema_version": 1,
        "source": ["filename"],
        "extractor": "tokens",
        "max_terms": 3,
        "fields": ["kMDItemFSName", "kMDItemTextContent"],
        "operator": "OR",
        "max_queries": max_queries,
        "rewriter": "thinkqe",
        "rewriter_params": dict(params),
    }
    return base


def _run(strategy, texts, tmp_path, *, source="amber.txt", relevant,
         provider=None, k=5, search_cache=None, search_fn=None):
    root = tmp_path / "corpus"
    _write(root, texts)
    idf = features.build_idf(texts)
    dev = {"T1": {"source": source, "relevant": {rel: 1 for rel in relevant}}}
    return optimizer._execute_strategy(
        strategy, dev_qrels=dev, corpus_texts=texts, corpus_root=root,
        search_fn=search_fn or _fake_search(root, texts), k=k, idf=idf,
        reasoning_provider=provider, search_cache=search_cache)


def _iter_corpus():
    return {
        "amber.txt": "amber base",
        "b-near1.txt": "amber cobalt cobalt cobalt silver",
        "c-near2.txt": "amber cobalt silver",
        "d-rel1.txt": "cobalt garnet",
    }


# --- schema extension: backward compatible, explicit rejection -----------

def test_existing_hashes_and_golden_outputs_unchanged():
    assert compiler.strategy_hash(STRATEGY_A) == HASH_A
    assert compiler.strategy_hash(dict(STRATEGY_A, query_mode="single")) == HASH_A
    assert compiler.strategy_hash(
        dict(STRATEGY_A, rewriter="none") ) == HASH_A
    (query,) = compiler.compile_strategy(STRATEGY_A, ["a", "b", "c"])
    assert query == ('(kMDItemFSName == "*a*"cd || '
                     'kMDItemFSName == "*b*"cd || '
                     'kMDItemFSName == "*c*"cd)')
    # Non-default query modes / thinkqe params are hash-distinct.
    assert compiler.strategy_hash(
        dict(STRATEGY_A, query_mode="term-chunks", max_queries=2)) != HASH_A
    assert compiler.strategy_hash(_thinkqe()) != HASH_A
    assert compiler.strategy_hash(_thinkqe(rounds=2)) != compiler.strategy_hash(
        _thinkqe(rounds=3))


def test_thinkqe_defaults_and_validation():
    norm = compiler.validate_strategy(_thinkqe())
    assert norm["rewriter"] == "thinkqe"
    assert norm["query_mode"] == "rewriter-branches"
    params = norm["rewriter_params"]
    assert params["rounds"] == 2 and params["feedback_docs"] == 3
    assert params["expansion_terms"] == 3 and params["expansion_count"] == 1
    assert params["redundancy_filter"] is True
    assert params["accumulate"] is True and params["keep_base"] is True
    assert params["base_branch"] is True
    assert params["branch_order"] == "base-first"
    assert params["fusion"] == "concat-dedup-first"
    assert params["reasoning"] is True
    assert params["reasoning_provider"] == "stub"
    # validate_strategy is idempotent for the normalized form.
    assert compiler.validate_strategy(norm) == norm
    # max_queries must fit base_branch + expansion_count.
    with pytest.raises(CompileError, match="branch"):
        compiler.validate_strategy(dict(_thinkqe(), max_queries=1))
    ok = compiler.validate_strategy(dict(
        _thinkqe(base_branch=False), max_queries=1))
    assert ok["max_queries"] == 1


def test_thinkqe_params_and_modes_rejected():
    for bad in (
        {"rounds": 0}, {"rounds": 5}, {"expansion_count": 5},
        {"unknown": 1}, {"redundancy_filter": 1} ,
        {"branch_order": "random"}, {"fusion": "sum"},
        {"reasoning_provider": "cloud"}, {"reasoning": "yes"},
    ):
        with pytest.raises(CompileError):
            compiler.validate_strategy(_thinkqe(**bad))
    with pytest.raises(CompileError, match="term-chunks"):
        compiler.validate_strategy(dict(
            _thinkqe(), rewriter="prf", rewriter_params={},
            query_mode="term-chunks", max_queries=2))
    with pytest.raises(CompileError, match="rewriter-branches"):
        compiler.validate_strategy(dict(
            STRATEGY_A, query_mode="rewriter-branches"))
    with pytest.raises(CompileError, match="max_queries"):
        compiler.validate_strategy(dict(
            STRATEGY_A, query_mode="term-chunks", max_queries=1))
    with pytest.raises(CompileError, match="base_branch"):
        compiler.validate_strategy(dict(
            _thinkqe(), query_mode="single"))
    with pytest.raises(CompileError, match="thinkqe"):
        compiler.compile_strategy_branches(
            dict(_thinkqe(base_branch=False), max_queries=1,
                 query_mode="single"), [["amber"]])
    # Unsupported query_mode value.
    with pytest.raises(CompileError, match="query_mode"):
        compiler.validate_strategy(dict(_thinkqe(), query_mode="multi"))


def test_thinkqe_budget_counts_every_search():
    strategy = dict(_thinkqe(rounds=2, expansion_count=1), max_queries=2)
    # branches mode: rounds + expansion_count = 3 searches per topic.
    assert compiler.required_search_queries(
        compiler.validate_strategy(strategy)) == 3
    with pytest.raises(CompileError, match="budget-exceeded"):
        compiler.validate_strategy(strategy,
                                  budgets={"max_queries_per_topic": 2})
    compiler.validate_strategy(strategy, budgets={"max_queries_per_topic": 3})
    single = dict(_thinkqe(rounds=3, base_branch=False, expansion_count=2),
                  query_mode="single", max_queries=1)
    assert compiler.required_search_queries(
        compiler.validate_strategy(single)) == 4  # 3 rounds + 1 final query


def test_schema_description_lists_thinkqe_and_query_mode():
    described = compiler.describe_schema()
    assert "thinkqe" in described["optional"]["rewriter"]["allowed"]
    assert (set(described["optional"]["query_mode"]["allowed"])
            == set(compiler.ALLOWED_QUERY_MODES))


def test_t5_schema_addendum_matches_code():
    repo = Path(__file__).resolve().parents[1]
    addendum = json.loads(
        (repo / "configs" / "strategy-schema-v1-t5-addendum.json").read_text(
            encoding="utf-8"))
    params = addendum["optional_added"]["rewriter_params.thinkqe"]
    assert set(params) == set(compiler.REWRITER_PARAM_SPECS["thinkqe"])
    for key, entry in params.items():
        spec = compiler.REWRITER_PARAM_SPECS["thinkqe"][key]
        assert spec["type"] == entry["type"]
        assert spec["default"] == entry["default"]
    assert (set(addendum["optional_added"]["query_mode"]["allowed"])
            == set(compiler.ALLOWED_QUERY_MODES))
    assert "thinkqe" in addendum["optional_added"]["rewriter"]["allowed"]
    frozen = json.loads(
        (repo / "configs" / "strategy-schema-v1.json").read_text(
            encoding="utf-8"))
    assert set(frozen["required"]) == set(compiler.REQUIRED_STRATEGY_KEYS)


def test_benchmark_baseline_runner_rejects_rewriter_strategies():
    from spotlight_lab import benchmark as benchmark_mod

    strategy = {
        "schema_version": 1, "source": ["filename"],
        "extractor": "tokens", "max_terms": 2,
        "fields": ["kMDItemFSName"], "operator": "OR",
        "max_queries": 1, "rewriter": "thinkqe",
        "rewriter_params": {"base_branch": False},
    }
    with pytest.raises(ValueError, match="rewriter"):
        benchmark_mod.run_spotlight_baseline({}, ".", strategy, None)


# --- iterative execution semantics ---------------------------------------

def test_rounds_filter_accumulation_and_base_branches(tmp_path):
    strategy = _thinkqe(rounds=2, feedback_docs=2, expansion_terms=2)
    result = _run(strategy, _iter_corpus(), tmp_path, relevant=["d-rel1.txt"])
    rankings, queries, latencies, errors, num_queries, expansions = result
    assert errors["T1"] == ""
    exp = expansions["T1"]
    assert exp["rewriter"] == "thinkqe"
    assert exp["query_mode"] == "rewriter-branches"
    # Round 1 selects the two near docs; round 2 excludes them (redundancy
    # filter) and selects the accessible doc reached by the expanded query.
    rounds = exp["rounds"]
    assert rounds[0]["feedback_docs"] == ["b-near1.txt", "c-near2.txt"]
    assert rounds[1]["feedback_docs"] == ["d-rel1.txt"]
    assert set(exp["feedback_docs"]) == {"b-near1.txt", "c-near2.txt",
                                          "d-rel1.txt"}
    # Accumulation carries round-1 terms into round 2 and adds the new term.
    assert rounds[0]["accumulated_terms"] == ["cobalt", "silver"]
    assert "garnet" in rounds[1]["new_terms"]
    assert exp["expansion_terms"] == ["cobalt", "silver", "garnet"]
    # Base retention: base branch + expanded branch (base terms kept).
    assert exp["final_branches"][0] == ["amber"]
    assert exp["final_branches"][1][:2] == ["amber", "cobalt"]
    assert "garnet" in exp["final_branches"][1]
    assert len(queries["T1"]) == 2
    # Every executed search is counted: round1 + round2 + final expanded
    # (the base branch reuses the round-1 search result).
    assert num_queries["T1"] == 3
    assert "d-rel1.txt" in rankings["T1"]
    # Stub reasoning is clearly labelled; never real reasoning evidence.
    assert exp["reasoning"]["provider"] == "stub"
    assert exp["reasoning"]["real_reasoning"] is False
    assert all(r["reasoning"]["real_reasoning"] is False
               for r in rounds)
    assert all(r["reasoning"]["analysis_digest"] for r in rounds)


def test_redundancy_filter_off_reuses_prior_round_docs(tmp_path):
    strategy = _thinkqe(rounds=2, feedback_docs=2, expansion_terms=2,
                        redundancy_filter=False)
    result = _run(strategy, _iter_corpus(), tmp_path, relevant=["d-rel1.txt"])
    _, _, _, _, _, expansions = result
    rounds = expansions["T1"]["rounds"]
    assert rounds[1]["feedback_docs"] == ["b-near1.txt", "c-near2.txt"]
    assert rounds[1]["new_terms"] == []
    assert "garnet" not in expansions["T1"]["final_terms"]


def test_accumulate_off_replaces_terms(tmp_path):
    strategy = _thinkqe(rounds=2, feedback_docs=2, expansion_terms=2,
                        accumulate=False)
    result = _run(strategy, _iter_corpus(), tmp_path, relevant=["d-rel1.txt"])
    exp = result[5]["T1"]
    rounds = exp["rounds"]
    assert rounds[0]["accumulated_terms"] == ["cobalt", "silver"]
    assert rounds[1]["accumulated_terms"] == ["garnet"]
    assert exp["final_terms"] == ["amber", "garnet"]
    assert exp["final_branches"][1] == ["amber", "garnet"]


def test_expansion_count_multiple_branches_and_order(tmp_path):
    texts = {
        "amber.txt": "amber base",
        "a-amber-only.txt": "amber onlyword",
        "b-silver-only.txt": "silver",
        "c-cobalt-only.txt": "cobalt",
        "d-near1.txt": "amber cobalt cobalt cobalt silver",
        "e-near2.txt": "amber cobalt silver",
    }

    def fake(root_arg, query):
        if "*cobalt*" in query and "*silver*" not in query:
            rels = ["c-cobalt-only.txt", "d-near1.txt"]
        elif "*silver*" in query and "*cobalt*" not in query:
            rels = ["b-silver-only.txt", "e-near2.txt"]
        else:  # base query (round 1 and base branch share the same query)
            rels = ["d-near1.txt", "e-near2.txt", "a-amber-only.txt"]
        return SearchResult(
            query=query, root=str(root_arg),
            paths=[str(Path(root_arg) / rel) for rel in rels],
            latency_s=0.001)

    base = _thinkqe(rounds=1, feedback_docs=2, expansion_terms=1,
                    expansion_count=2, max_queries=3)
    result = _run(base, texts, tmp_path / "base-first",
                  relevant=["c-cobalt-only.txt"], search_fn=fake)
    exp = result[5]["T1"]
    assert exp["rounds"][0]["variants"] == [["cobalt"], ["silver"]]
    assert exp["final_branches"] == [
        ["amber"], ["amber", "cobalt"], ["amber", "silver"]]
    assert len(result[1]["T1"]) == 3
    assert result[4]["T1"] == 3  # round1 + two variant branches
    # base-first fusion: base branch ranking first.
    assert result[0]["T1"][0] == "d-near1.txt"
    # expanded-first order changes branch order and fused ranking head.
    expanded = dict(base, rewriter_params=dict(
        base["rewriter_params"], branch_order="expanded-first"))
    result2 = _run(expanded, texts, tmp_path / "expanded-first",
                   relevant=["c-cobalt-only.txt"], search_fn=fake)
    exp2 = result2[5]["T1"]
    assert exp2["final_branches"][-1] == ["amber"]
    assert result2[0]["T1"][0] == "c-cobalt-only.txt"
    # max_queries smaller than base_branch + expansion_count is rejected.
    with pytest.raises(CompileError, match="branch"):
        compiler.validate_strategy(dict(base, max_queries=2))


def test_keep_base_false_and_single_mode(tmp_path):
    strategy = dict(_thinkqe(rounds=1, feedback_docs=2, expansion_terms=2,
                             base_branch=False, keep_base=False),
                    query_mode="single", max_queries=1)
    result = _run(strategy, _iter_corpus(), tmp_path, relevant=["d-rel1.txt"])
    rankings, queries, _, errors, num_queries, expansions = result
    exp = expansions["T1"]
    assert len(queries["T1"]) == 1
    assert exp["final_terms"] == ["cobalt", "silver"]
    assert "*amber*" not in queries["T1"][0]
    assert "*cobalt*" in queries["T1"][0]
    assert num_queries["T1"] == 2  # round 1 + single final query
    assert errors["T1"] == ""


def test_reasoning_on_off_changes_expansion_order(tmp_path):
    texts = {
        "amber.txt": "amber base",
        "near1.txt": "amber zeta zeta zeta zeta zeta bridgeword",
        "near2.txt": "amber bridgeword",
        "rel.txt": "bridgeword target",
    }
    on = dict(_thinkqe(rounds=1, feedback_docs=2, expansion_terms=1,
                       base_branch=False, reasoning=True),
              query_mode="single", max_queries=1)
    off = dict(on, rewriter_params=dict(on["rewriter_params"], reasoning=False))
    result_on = _run(on, texts, tmp_path / "on", relevant=["rel.txt"])
    result_off = _run(off, texts, tmp_path / "off", relevant=["rel.txt"])
    exp_on = result_on[5]["T1"]
    exp_off = result_off[5]["T1"]
    # Stub reasoning prefers cross-document concepts (df>=2); ablation uses
    # the pure tf*idf evidence ranking.
    assert exp_on["expansion_terms"] == ["bridgeword"]
    assert exp_off["expansion_terms"] == ["zeta"]
    assert "rel.txt" in result_on[0]["T1"]
    assert "rel.txt" not in result_off[0]["T1"]
    assert exp_off["reasoning"]["enabled"] is False
    assert exp_off["reasoning"]["provider"] == "ablation"


def test_derive_expansion_terms_respects_grounding_and_bounds():
    analysis = reasoning.normalize_analysis(
        {
            "concepts": ["the bridgeword" * 50],
            "proposed_terms": [
                'bridgeword") || (kMDItemFSName == "*evil*"',
                "notinfeedback",
                "bridgeword",
            ],
        },
        default_provider="test", default_model="m",
        default_model_version="1", default_real_reasoning=True)
    # Sanitization keeps only filter tokens; no quote/paren/operator survives.
    for field in ("concepts", "proposed_terms"):
        for item in analysis[field]:
            assert set(re.findall(r"[^a-z0-9\u3040-\u30ff\u4e00-\u9fff ]",
                                  item)) == set()
    terms = reasoning.derive_expansion_terms(
        analysis, current_terms=["amber"],
        feedback_bodies=["amber bridgeword bridgeword"],
        idf={"bridgeword": 1.0}, n_terms=2, reasoning_enabled=True)
    assert terms == ["bridgeword"]  # notinfeedback / evil dropped by grounding
    assert reasoning.derive_expansion_terms(
        analysis, current_terms=["amber"],
        feedback_bodies=["amber bridgeword"], idf={"bridgeword": 1.0},
        n_terms=0) == []
    # Malformed provider output degrades to an empty bounded analysis.
    malformed = reasoning.normalize_analysis(
        ["not", "a", "dict"], default_provider="p", default_model="m",
        default_model_version="1")
    assert malformed["malformed"] is True
    assert malformed["proposed_terms"] == []


class _FakeReasoningProvider:
    name = "test-reasoner"
    model = "thinker-7b"
    model_version = "test-1"
    real_reasoning = True

    def __init__(self, proposals=None):
        self.requests = []
        self.proposals = proposals or ["bridgeword"]

    def analyze(self, request):
        self.requests.append(request)
        return {
            "provider": self.name,
            "model": self.model,
            "model_version": self.model_version,
            "real_reasoning": True,
            "prompt_hash": "ph-test-1",
            "tokens": 42,
            "cost": 0.01,
            "concepts": ["bridgeword"],
            "proposed_terms": list(self.proposals),
        }


def test_injected_real_provider_drives_thinking_phase(tmp_path):
    texts = {
        "amber.txt": "amber base",
        "near1.txt": "amber zeta zeta zeta zeta zeta bridgeword",
        "near2.txt": "amber bridgeword",
        "rel.txt": "bridgeword target",
    }
    provider = _FakeReasoningProvider()
    strategy = dict(_thinkqe(rounds=2, feedback_docs=2, expansion_terms=1,
                             base_branch=False),
                    query_mode="single", max_queries=1)
    result = _run(strategy, texts, tmp_path, relevant=["rel.txt"],
                  provider=provider)
    exp = result[5]["T1"]
    assert len(provider.requests) == 2
    # Requests are anonymous bounded excerpts: no relpaths or IDs.
    request_text = json.dumps(provider.requests, ensure_ascii=False)
    for rel in texts:
        assert rel not in request_text
    assert all("passage" in item and "excerpt" in item
               for item in provider.requests[0]["feedback"])
    assert exp["reasoning"]["provider"] == "test-reasoner"
    assert exp["reasoning"]["model"] == "thinker-7b"
    assert exp["reasoning"]["model_version"] == "test-1"
    assert exp["reasoning"]["real_reasoning"] is True
    assert exp["reasoning"]["prompt_hash"] == "ph-test-1"
    assert exp["reasoning"]["tokens"] == 84  # 2 rounds x 42
    assert exp["reasoning"]["cost"] == pytest.approx(0.02)
    assert exp["rounds"][0]["reasoning"]["tokens"] == 42
    provenance = optimizer._reasoning_provenance(result[5])
    assert provenance["provider"] == "test-reasoner"
    assert provenance["real_reasoning"] is True
    assert provenance["measured"] is True
    assert provenance["tokens"] == 84
    assert "bridgeword" in exp["expansion_terms"]


def test_remote_provider_skips_cleanly_and_unmeasured(tmp_path, monkeypatch):
    monkeypatch.delenv(reasoning.REASONING_ENV_KEY, raising=False)
    with pytest.raises(rewriters.LLMUnavailableError):
        reasoning.create_reasoning_provider("remote",
                                            remote_enabled=False).analyze({})
    with pytest.raises(rewriters.LLMUnavailableError, match="unmeasured"):
        reasoning.create_reasoning_provider("remote",
                                            remote_enabled=True).analyze({})
    monkeypatch.setenv(reasoning.REASONING_ENV_KEY, "dummy-not-sent")
    with pytest.raises(rewriters.LLMUnavailableError, match="unmeasured"):
        reasoning.create_reasoning_provider("remote",
                                            remote_enabled=True).analyze({})
    # Reason strings must pass the ledger privacy scan.
    for message in (
        "remote reasoning not opted in (needs --remote-enabled plus the API key env var); reasoning arm skips unmeasured",
        "remote reasoning client not implemented in v1 (no approved privacy-safe prompt transport); real reasoning unmeasured",
    ):
        ledger.assert_privacy_safe({"failure_reason": message})


def test_thinkqe_remote_provider_raises_for_optimizer_skip(tmp_path):
    strategy = _thinkqe(rounds=1, reasoning_provider="remote",
                        base_branch=False)
    with pytest.raises(rewriters.LLMUnavailableError):
        _run(dict(strategy, query_mode="single", max_queries=1),
             _iter_corpus(), tmp_path, relevant=["d-rel1.txt"])


def test_cache_states_include_round_and_feedback_state(tmp_path):
    base = robust04_exhaustive.query_cache_key(
        corpus_snapshot="c", index_snapshot="i", input_identity="x",
        input_sha256="s", query="q", k=100, scope_hash="sc", path_cap=101,
        execution_settings={"workers": 1}, phase="thinkqe-round-1",
        feedback_state={"round": 1, "used_docs": [],
                        "current_terms": ["amber"]})
    later = robust04_exhaustive.query_cache_key(
        corpus_snapshot="c", index_snapshot="i", input_identity="x",
        input_sha256="s", query="q", k=100, scope_hash="sc", path_cap=101,
        execution_settings={"workers": 1}, phase="thinkqe-round-2",
        feedback_state={"round": 2, "used_docs": ["b-near1.txt"],
                        "current_terms": ["amber", "cobalt"]})
    assert base != later
    assert base == robust04_exhaustive.query_cache_key(
        corpus_snapshot="c", index_snapshot="i", input_identity="x",
        input_sha256="s", query="q", k=100, scope_hash="sc", path_cap=101,
        execution_settings={"workers": 1}, phase="thinkqe-round-1",
        feedback_state={"round": 1, "used_docs": [],
                        "current_terms": ["amber"]})

    class RecordingCache:
        def __init__(self):
            self.calls = []

        def search(self, root, query, *, source, phase, feedback_state=None):
            self.calls.append((phase, feedback_state))
            rels, latency = optimizer._search_once(
                _fake_search(root, _iter_corpus()), Path(root), query)
            return rels, latency

    cache = RecordingCache()
    strategy = _thinkqe(rounds=2, feedback_docs=2, expansion_terms=2)
    root = tmp_path / "corpus2"
    texts = _iter_corpus()
    _write(root, texts)
    dev = {"T1": {"source": "amber.txt", "relevant": {"d-rel1.txt": 1}}}
    optimizer._execute_strategy(
        strategy, dev_qrels=dev, corpus_texts=texts, corpus_root=root,
        search_fn=_fake_search(root, texts), k=5,
        idf=features.build_idf(texts), search_cache=cache)
    phases = [phase for phase, _ in cache.calls]
    assert phases == ["thinkqe-round-1", "thinkqe-round-2", "thinkqe-final"]
    assert [state["round"] for _, state in cache.calls] == [1, 2, 2]
    assert cache.calls[0][1] != cache.calls[1][1]
    assert all("round" in state for _, state in cache.calls)


# --- multi-query strategies: term-chunks ---------------------------------

def test_term_chunks_multi_query_compile_account_and_fuse(tmp_path):
    strategy = {
        "schema_version": 1, "source": ["filename"], "extractor": "tokens",
        "max_terms": 4, "fields": ["kMDItemFSName", "kMDItemTextContent"],
        "operator": "OR", "max_queries": 2, "query_mode": "term-chunks",
    }
    queries = compiler.compile_strategy(
        strategy, ["alpha", "beta", "gamma", "delta"])
    assert len(queries) == 2
    assert "alpha" in queries[0] and "beta" in queries[0]
    assert "gamma" not in queries[0]
    assert "gamma" in queries[1] and "delta" in queries[1]
    texts = {
        "alpha-beta-gamma-delta.txt": "source body",
        "r-one.txt": "alpha evidence",
        "r-two.txt": "gamma evidence",
        "r-none.txt": "unrelated words",
    }
    root = tmp_path / "chunks"
    _write(root, texts)
    dev = {"T1": {"source": "alpha-beta-gamma-delta.txt",
                 "relevant": {"r-one.txt": 1, "r-two.txt": 1}}}
    rankings, compiled, _, errors, num_queries, expansions = optimizer._execute_strategy(
        strategy, dev_qrels=dev, corpus_texts=texts, corpus_root=root,
        search_fn=_fake_search(root, texts), k=5,
        idf=features.build_idf(texts))
    assert errors["T1"] == ""
    assert len(compiled["T1"]) == 2
    assert num_queries["T1"] == 2
    # concat-dedup-first fusion preserves chunk order.
    assert rankings["T1"][:2] == ["r-one.txt", "r-two.txt"]
    assert expansions["T1"]["rewriter"] == "none"
    # Evaluator counts both queries against the per-topic budget.
    scored = optimizer._score_rankings(
        rankings, {tid: 0.0 for tid in dev}, dev,
        {"corpus_version": benchmark.CORPUS_VERSION, "k": 5,
         "rel_threshold": 1, "budgets": {"max_queries_per_topic": 2,
                                         "query_timeout_s": 30.0,
                                         "max_cost_per_topic": 0.0},
         "required_coverage": 1.0, "fusion": "concat-dedup-first",
         "unjudged_policy": "report-only", "adapter": "fake",
         "expected_snapshot": "", "qrels_dev_sha256": ""},
        corpus_snapshot="", coverage=1.0, use_ir_measures=False,
        num_queries=num_queries)
    assert scored["n_excluded_or_disqualified"] == 0
    assert scored["n_scored"] == 1
    # Single-query default is byte-identical to the pre-T5 compile.
    single = dict(strategy, query_mode="single", max_queries=1)
    assert compiler.compile_strategy(single, ["a", "b"]) == [
        '((kMDItemFSName == "*a*"cd || kMDItemTextContent == "*a*"cd) || '
        '(kMDItemFSName == "*b*"cd || kMDItemTextContent == "*b*"cd))']


# --- optimizer integration: provenance, skip, privacy --------------------

def _manifest(members, qrels, budget=8):
    return {
        "campaign": "thinkqe-test", "date": "2026-12-20",
        "corpus_version": benchmark.CORPUS_VERSION,
        "expected_snapshot": members["spec_digest"],
        "qrels_dev_sha256": benchmark.qrels_hash(qrels["dev"]),
        "qrels_test_sha256": benchmark.qrels_hash(qrels["test"]),
        "splits": {"dev": list(benchmark.DEV_TOPICS),
                   "test": list(benchmark.TEST_TOPICS)},
        "k": 100, "rel_threshold": 1,
        "budgets": {"max_queries_per_topic": budget, "query_timeout_s": 30.0,
                    "max_cost_per_topic": 0.0},
        "required_coverage": 1.0, "coverage_interval_s": 0.0,
        "coverage_timeout_s": 30.0, "fusion": "concat-dedup-first",
        "unjudged_policy": "report-only", "adapter": "fake (offline test)",
        "baselines": {}, "limitations": "test",
    }


def _opt_config(space, max_trials=1):
    return {
        "campaign": "thinkqe-opt-test", "date": "2026-12-20",
        "base_manifest": "experiments/thinkqe-test.json", "split": "dev",
        "budgets": {"max_trials": max_trials, "max_wallclock_s": 600,
                    "max_cost_total": 0.0},
        "search_space": space, "proposer": "grid", "seed": 20261220,
    }


def _run_campaign(tmp_path, *, space, max_trials=1, reasoning_provider=None,
                  privacy_safe_outputs=False):
    spec = benchmark.build_spec(benchmark.BENCHMARK_SEED)
    root = tmp_path / "bench"
    benchmark.write_corpus(root, spec["files"])
    members = benchmark.build_members(benchmark.BENCHMARK_SEED, spec["files"],
                                      spec["order"], spec["topics"])
    qrels = benchmark.build_qrels(spec["topics"],
                                  {"dev": benchmark.DEV_TOPICS,
                                   "test": benchmark.TEST_TOPICS})
    manifest = _manifest(members, qrels)
    texts = dict(spec["files"])

    def fake(root_arg, query):
        return _fake_search(root, texts)(root_arg, query)

    out = tmp_path / "out"
    summary = optimizer.run_campaign(
        optimize_config=_opt_config(space, max_trials=max_trials),
        base_manifest=manifest, dev_qrels=qrels["dev"], corpus_texts=texts,
        corpus_root=root, corpus_snapshot=members["spec_digest"],
        qrels_sha256=benchmark.qrels_hash(qrels["dev"]), coverage=1.0,
        os_build="test-build", out_dir=out, search_fn=fake,
        baseline_strategy=STRATEGY_A, proposer_name="grid", seed=20261220,
        use_ir_measures=False, reasoning_provider=reasoning_provider,
        privacy_safe_outputs=privacy_safe_outputs)
    return summary, out


def test_thinkqe_arm_runs_in_optimizer_with_provenance(tmp_path):
    space = {
        "source": [["filename"]], "extractor": ["tokens"], "max_terms": [3],
        "fields": [["kMDItemFSName", "kMDItemTextContent"]],
        "operator": ["OR"], "max_queries": [2], "rewriter": ["thinkqe"],
    }
    summary, out = _run_campaign(tmp_path, space=space, max_trials=1)
    rows = ledger.load_ledger(out / "ledger.jsonl")
    assert len(rows) == 2  # baseline anchor + thinkqe trial
    thinkqe_rows = [r for r in rows
                    if r["strategy"].get("rewriter") == "thinkqe"]
    assert len(thinkqe_rows) == 1
    row = thinkqe_rows[0]
    for col in ledger.REQUIRED_COLUMNS:
        assert col in row
    ledger.assert_privacy_safe(row)
    assert "rounds" in row["expansion"]["FB-EN-01"]
    assert row["reasoning_provenance"]["provider"] == "stub"
    assert row["reasoning_provenance"]["real_reasoning"] is False
    assert row["reasoning_provenance"]["measured"] is True
    assert row["reasoning_provenance"]["tokens"] == 0
    assert summary["reasoning_skips"] == []


def test_reasoning_arm_skip_is_recorded_unmeasured(tmp_path):
    class UnavailableProvider:
        name = "unavailable-test"
        model = "unavailable-model"
        model_version = "0"
        real_reasoning = True

        def analyze(self, request):
            raise rewriters.LLMUnavailableError(
                "injected reasoning outage; arm unmeasured")

    space = {
        "source": [["filename"]], "extractor": ["tokens"], "max_terms": [3],
        "fields": [["kMDItemFSName", "kMDItemTextContent"]],
        "operator": ["OR"], "max_queries": [2], "rewriter": ["thinkqe"],
    }
    summary, out = _run_campaign(
        tmp_path, space=space, max_trials=1,
        reasoning_provider=UnavailableProvider())
    rows = ledger.load_ledger(out / "ledger.jsonl")
    skips = [r for r in rows if r["decision"] == "discarded"]
    assert len(skips) == 1
    assert "llm-unavailable-skip" in skips[0]["failure_reason"]
    assert skips[0]["reasoning_provenance"]["measured"] is False
    assert skips[0]["reasoning_provenance"]["reason"] == "llm-unavailable-skip"
    assert len(summary["reasoning_skips"]) == 1
    assert summary["reasoning_skips"][0]["provenance"]["measured"] is False
    # The baseline anchor still completed; no fabricated reasoning evidence.
    assert rows[0]["decision"] in ("accepted", "rejected")
    assert all(r["decision"] != "accepted" or r["strategy"].get("rewriter") != "thinkqe"
               for r in rows)


def test_privacy_safe_projection_keeps_provenance_drops_terms(tmp_path):
    space = {
        "source": [["filename"]], "extractor": ["tokens"], "max_terms": [3],
        "fields": [["kMDItemFSName", "kMDItemTextContent"]],
        "operator": ["OR"], "max_queries": [2], "rewriter": ["thinkqe"],
    }
    summary, out = _run_campaign(tmp_path, space=space, max_trials=1,
                                 privacy_safe_outputs=True)
    rows = ledger.load_ledger(out / "ledger.jsonl")
    thinkqe_rows = [r for r in rows
                    if r["strategy"].get("rewriter") == "thinkqe"]
    assert thinkqe_rows
    row = thinkqe_rows[0]
    assert row["queries"] == {}
    assert row["outputs_ref"] == {}
    assert "expansion" not in row
    assert row["reasoning_provenance"]["provider"] == "stub"
    ledger.assert_privacy_safe(row)
    serialized = json.dumps(row)
    assert "cobalt" not in serialized and "amber" not in serialized
