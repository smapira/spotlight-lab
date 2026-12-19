"""Trial orchestration with deterministic baselines (T3-03, arch D6/D13/D14).

Loop: propose → validate → execute → record → adopt → budget-check, until
``max_trials`` / wall-clock / API-cost exhaustion, then freeze and seal the
best. Adoption is deterministic (dev Hit@100 improvement ∧ constraints
pass ∧ untried; tie MRR@100 → lower latency via
``evaluator.compare_for_selection``). Rejections carry reasons; crashes /
timeouts become ``crashed`` rows and revert to the incumbent.

Boundaries (program.md): dev split only (test configs refused), sealed
evaluation only via the separate ``benchmark run --split test`` path,
budgets frozen per campaign and checked every trial, duplicate strategies
skipped via canonical hash (``already_tested``) without double execution.

Standard library only.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import compiler as compiler_mod
from . import evaluator as evaluator_mod
from . import ledger as ledger_mod
from . import proposer as proposer_mod

REQUIRED_BUDGET_KEYS = ("max_trials", "max_wallclock_s", "max_cost_total")
MAX_SEARCH_WORKERS = 8
DECISION_FOR_DUPLICATE = ledger_mod.DECISION_DISCARDED
REASON_ALREADY_TESTED = "already_tested"


def default_search_space() -> dict:
    """Frozen fallback search space (32 combos; see campaign config)."""
    return {
        "source": [["filename"], ["filename", "body"]],
        "extractor": ["tokens", "tfidf"],
        "max_terms": [3, 5],
        "fields": [["kMDItemFSName"], ["kMDItemFSName", "kMDItemTextContent"]],
        "operator": ["OR", "AND"],
        "max_queries": [1],
    }


def space_size(space: dict) -> int:
    if (space or {}).get("design"):
        return len(proposer_mod.enumerate_space(space))
    n = 1
    for dim in ("source", "extractor", "max_terms", "fields", "operator",
                "max_queries", "rewriter"):
        if dim in (space or {}):
            n *= len(space[dim])
    return n


def load_campaign_config(path) -> dict:
    """Load + validate a frozen optimize config (budgets required)."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    for key in ("campaign", "base_manifest", "split", "budgets", "search_space"):
        if key not in raw:
            raise ValueError(f"optimize config missing required key: {key}")
    if raw["split"] != "dev":
        raise ValueError(
            f"optimizer runs on dev only (sealed test is a separate command); got split={raw['split']!r}"
        )
    budgets = raw["budgets"]
    for key in REQUIRED_BUDGET_KEYS:
        if key not in budgets:
            raise ValueError(f"optimize config budgets missing required key: {key}")
    if int(budgets["max_trials"]) <= 0:
        raise ValueError("max_trials must be positive")
    if float(budgets["max_wallclock_s"]) <= 0:
        raise ValueError("max_wallclock_s must be positive")
    if float(budgets["max_cost_total"]) < 0:
        raise ValueError("max_cost_total must be non-negative")
    workers = raw.get("max_search_workers", 1)
    if type(workers) is not int or not 1 <= workers <= MAX_SEARCH_WORKERS:
        raise ValueError(
            f"max_search_workers must be an integer from 1 to {MAX_SEARCH_WORKERS}"
        )
    max_search_paths = raw.get("max_search_paths")
    if (max_search_paths is not None
            and (type(max_search_paths) is not int or max_search_paths <= 0)):
        raise ValueError("max_search_paths must be a positive integer")
    space = raw["search_space"]
    if space.get("design"):
        if len(proposer_mod.enumerate_space(space)) == 0:
            raise ValueError("search_space design enumerates to nothing")
    else:
        for dim in ("source", "extractor", "max_terms", "fields", "operator", "max_queries"):
            if dim not in space or not space[dim]:
                raise ValueError(f"search_space missing/empty dimension: {dim}")
    # T4-01 optional dim: when present it must list known rewriter arms.
    if "rewriter" in space:
        if not space["rewriter"]:
            raise ValueError("search_space 'rewriter' dimension is empty")
        for name in space["rewriter"]:
            if name not in compiler_mod.ALLOWED_REWRITERS:
                raise ValueError(f"search_space unknown rewriter: {name!r}")
    # Validate every grid combo compiles (fail fast on bad space).
    combos = proposer_mod.enumerate_space(space)
    if not combos:
        raise ValueError("search_space enumerates to nothing")
    return raw


def _manifest_config_for(base_manifest: dict) -> evaluator_mod.ManifestConfig:
    from . import benchmark as benchmark_mod

    return benchmark_mod.manifest_config(base_manifest)


def _search_once(search_fn, root_path, query: str) -> tuple:
    """Run one compiler-output query; return (relpaths, latency)."""
    result = search_fn(root_path, query)
    latency = float(getattr(result, "latency_s", 0.0))
    rels: list = []
    seen: set = set()
    for abspath in getattr(result, "paths", []):
        try:
            rel = Path(abspath).resolve().relative_to(root_path.resolve()).as_posix()
        except (ValueError, OSError):
            continue
        if rel not in seen:
            seen.add(rel)
            rels.append(rel)
    return rels, latency


def _execute_thinkqe_topic(
    *,
    normalized: dict,
    base_terms: list[str],
    source: str,
    corpus_texts,
    idf: dict,
    search_call,
    reasoning_provider,
) -> dict:
    """Run the ThinkQE-inspired iterative rewriter for one topic.

    Deterministic multi-round loop (architecture D22-D24):

    1. Round 1 searches the base query; each following round searches
       base (+ accumulated expansions, per ``keep_base``/``accumulate``).
    2. Up to ``feedback_docs`` accessible documents are selected from the
       observed result order (self always excluded; prior-round used
       documents excluded when ``redundancy_filter`` is enabled).
    3. Thinking phase: the reasoning provider returns a bounded structured
       analysis (concepts, ambiguities, alternative interpretations, missed
       facets, proposed terms) over anonymous bounded excerpts.
    4. Expansion phase: ``derive_expansion_terms`` turns the analysis plus
       feedback evidence into E*C novel terms; they are split into C
       deterministic variants and accumulated (or replacing) up to the
       compiler term cap.
    5. Final branches: optional base branch + expansion variant branches
       (``rewriter-branches``) or one final accumulated query (``single``),
       ordered by ``branch_order``; the optimizer fuses the branch rankings
       with the existing ``concat-dedup-first`` rule.

    Returns diagnostics plus every executed search count/latency; identical
    compiled queries are reused within the topic (no duplicate adapter
    call). Every executed search is counted in ``num_queries`` and uses a
    round/feedback-specific cache phase + state.
    """
    from . import compiler as compiler_mod
    from . import reasoning as reasoning_mod
    from . import rewriters as rewriters_mod

    params = normalized["rewriter_params"]
    rounds = int(params["rounds"])
    want_docs = int(params["feedback_docs"])
    expansion_per_round = int(params["expansion_terms"])
    expansion_count = int(params["expansion_count"])
    redundancy_filter = bool(params["redundancy_filter"])
    accumulate = bool(params["accumulate"])
    keep_base = bool(params["keep_base"])
    base_branch = bool(params["base_branch"])
    branch_order = params["branch_order"]
    reasoning_enabled = bool(params["reasoning"])
    query_mode = normalized["query_mode"]
    texts = corpus_texts or {}
    total_term_cap = rewriters_mod.TOTAL_TERM_CAP

    accumulated: list[str] = []
    used_docs: list[str] = []
    feedback_docs_all: list[str] = []
    all_new_terms: list[str] = []
    round_diags: list[dict] = []
    prior_accumulated: list[str] = []
    final_variants: list[list[str]] = []
    memo: dict = {}
    n_searches = 0
    search_latency = 0.0
    tokens_total = 0
    cost_total = 0.0
    reasoning_meta: dict | None = None

    def run_query(query: str, phase: str, state: dict):
        nonlocal n_searches, search_latency
        if query in memo:
            return memo[query]
        rels, latency = search_call(query, phase, state)
        n_searches += 1
        search_latency += float(latency or 0.0)
        memo[query] = rels
        return rels

    for round_index in range(1, rounds + 1):
        if round_index == 1:
            current_terms = list(base_terms)
        else:
            current_terms = rewriters_mod.compose_query_terms(
                base_terms, accumulated, keep_base=keep_base,
                limit=total_term_cap)
            if not current_terms:
                current_terms = list(base_terms)
        strategy_for_terms = dict(
            normalized, max_terms=max(1, len(current_terms)))
        (round_query,) = compiler_mod.compile_strategy(
            strategy_for_terms, current_terms)
        state = {
            "round": round_index,
            "used_docs": sorted(used_docs),
            "current_terms": list(current_terms),
            "accumulated_terms": list(accumulated),
        }
        rels = run_query(round_query, f"thinkqe-round-{round_index}", state)
        selected = rewriters_mod.select_feedback_docs(
            rels, source=source, corpus_texts=texts,
            used_docs=used_docs, feedback_docs=want_docs,
            redundancy_filter=redundancy_filter)
        for rel in selected:
            if rel not in used_docs:
                used_docs.append(rel)
            if rel not in feedback_docs_all:
                feedback_docs_all.append(rel)
        bodies = [texts[rel] for rel in selected]
        if reasoning_enabled:
            excerpts = [reasoning_mod.bounded_excerpt(body) for body in bodies]
            request = reasoning_mod.build_reasoning_request(
                round_index=round_index, query_terms=current_terms,
                feedback_excerpts=excerpts,
                max_terms=int(normalized["max_terms"]))
            raw_analysis = reasoning_provider.analyze(request)
            analysis = reasoning_mod.normalize_analysis(
                raw_analysis,
                default_provider=getattr(reasoning_provider, "name", "unknown"),
                default_model=getattr(reasoning_provider, "model", "unknown"),
                default_model_version=getattr(
                    reasoning_provider, "model_version", "unknown"),
                default_real_reasoning=bool(
                    getattr(reasoning_provider, "real_reasoning", False)),
                request_digest_value=reasoning_mod.request_digest(request))
        else:
            analysis = reasoning_mod.empty_analysis()
        tokens_total += int(analysis.get("tokens", 0))
        cost_total += float(analysis.get("cost", 0.0))
        reasoning_meta = {
            "provider": analysis["provider"],
            "model": analysis["model"],
            "model_version": analysis["model_version"],
            "real_reasoning": bool(analysis["real_reasoning"]),
            "prompt_hash": analysis["prompt_hash"],
        }
        candidates = reasoning_mod.derive_expansion_terms(
            analysis, current_terms=current_terms,
            feedback_bodies=bodies, idf=idf,
            n_terms=expansion_per_round * expansion_count,
            reasoning_enabled=reasoning_enabled)
        variants = rewriters_mod.split_expansion_variants(
            candidates, expansion_per_round, expansion_count)
        new_terms = rewriters_mod.flatten_variants(variants)
        prior_accumulated = list(accumulated)
        capacity = total_term_cap - (len(base_terms) if keep_base else 0)
        accumulated = rewriters_mod.update_accumulated(
            accumulated, new_terms, accumulate=accumulate, capacity=capacity)
        final_variants = variants
        for term in new_terms:
            if term not in all_new_terms:
                all_new_terms.append(term)
        round_diags.append({
            "round": round_index,
            "query_terms": list(current_terms),
            "feedback_docs": list(selected),
            "feedback_docs_count": len(selected),
            "reasoning": {
                "provider": analysis["provider"],
                "model": analysis["model"],
                "model_version": analysis["model_version"],
                "real_reasoning": bool(analysis["real_reasoning"]),
                "prompt_hash": analysis["prompt_hash"],
                "request_digest": analysis["request_digest"],
                "analysis_digest": analysis["analysis_digest"],
                "counts": dict(analysis["counts"]),
                "tokens": int(analysis["tokens"]),
                "cost": float(analysis["cost"]),
                "malformed": bool(analysis.get("malformed", False)),
            },
            "variants": [list(variant) for variant in variants],
            "new_terms": list(new_terms),
            "accumulated_terms": list(accumulated),
        })

    final_terms = rewriters_mod.compose_query_terms(
        base_terms, accumulated, keep_base=keep_base, limit=total_term_cap)
    if not final_terms:
        final_terms = list(base_terms)
    if query_mode == "rewriter-branches":
        expanded_branches: list[list[str]] = []
        if final_variants:
            context = list(prior_accumulated) if accumulate else []
            for variant in final_variants:
                terms = rewriters_mod.compose_query_terms(
                    base_terms, context + variant, keep_base=keep_base,
                    limit=total_term_cap)
                if not terms:
                    terms = list(base_terms)
                expanded_branches.append(terms)
        if not expanded_branches:
            expanded_branches = [list(final_terms)]
        if base_branch:
            if branch_order == "expanded-first":
                branch_vectors = expanded_branches + [list(base_terms)]
            else:
                branch_vectors = [list(base_terms)] + expanded_branches
        else:
            branch_vectors = expanded_branches
        compiled = compiler_mod.compile_strategy_branches(
            normalized, branch_vectors)
    else:
        branch_vectors = [list(final_terms)]
        strategy_for_final = dict(
            normalized, max_terms=max(1, len(final_terms)))
        compiled = compiler_mod.compile_strategy(
            strategy_for_final, final_terms)
    branch_rankings: list = []
    final_analysis_digest = (round_diags[-1]["reasoning"]["analysis_digest"]
                             if round_diags else "")
    for index, query in enumerate(compiled):
        state = {
            "round": rounds,
            "branch_index": index,
            "branch_count": len(compiled),
            "accumulated_terms": list(accumulated),
            "used_docs": sorted(used_docs),
            "analysis_digest": final_analysis_digest,
        }
        branch_rankings.append(run_query(query, "thinkqe-final", state))
    reasoning_summary = {
        "enabled": reasoning_enabled,
        "provider": reasoning_meta["provider"] if reasoning_meta else "unknown",
        "model": reasoning_meta["model"] if reasoning_meta else "unknown",
        "model_version": (reasoning_meta["model_version"]
                          if reasoning_meta else "unknown"),
        "real_reasoning": bool(reasoning_meta["real_reasoning"]
                               if reasoning_meta else False),
        "prompt_hash": reasoning_meta["prompt_hash"] if reasoning_meta else "",
        "tokens": tokens_total,
        "cost": cost_total,
        "rounds_per_topic": rounds,
    }
    return {
        "expansion_terms": list(accumulated),
        "all_new_terms": list(all_new_terms),
        "final_terms": list(final_terms),
        "feedback_docs": list(feedback_docs_all),
        "num_queries": n_searches,
        "search_latency": search_latency,
        "compiled": list(compiled),
        "branch_vectors": branch_vectors,
        "branch_rankings": branch_rankings,
        "rounds": round_diags,
        "reasoning": reasoning_summary,
        "query_mode": query_mode,
    }


def _execute_strategy(
    strategy: dict,
    *,
    dev_qrels: dict,
    corpus_texts,
    corpus_root,
    search_fn,
    k: int,
    idf: dict | None = None,
    pseudodoc_provider=None,
    reasoning_provider=None,
    remote_enabled: bool = False,
    max_search_workers: int = 1,
    search_cache=None,
) -> tuple:
    """Run one strategy over all dev topics.

    Returns ``(rankings, queries, latencies, errors, num_queries,
    expansions)``. Only compiler output reaches the adapter (no direct
    shell). Adapter exceptions become per-topic errors with empty rankings
    (never a campaign crash). ``LLMUnavailableError`` from the
    pseudo-document provider propagates to the caller, which records a
    skip (``discarded`` / ``llm-unavailable-skip``) instead of a crash.

    Rewriter execution (architecture D19):

    - ``none``: base terms -> one compiled query -> one search.
    - ``prf``: base query -> initial search -> top-D accessible docs
      (self-excluded) -> RM3-inspired expansion -> final query -> final
      search (2 queries; the evaluated ranking comes from the final one).
    - ``q2d-distill`` / ``q2d-naive``: pseudo-doc -> distilled / naive
      terms appended to base terms -> one search.
    """
    from . import features as features_mod
    from . import reasoning as reasoning_mod
    from . import rewriters as rewriters_mod

    root_path = Path(corpus_root)
    normalized = compiler_mod.validate_strategy(strategy)
    if idf is None:
        idf = features_mod.build_idf(corpus_texts)
    rewriter = normalized.get("rewriter", "none")
    params = normalized.get("rewriter_params", {}) or {}
    provider = pseudodoc_provider
    if rewriter in (rewriters_mod.REWRITER_Q2D_DISTILL,
                    rewriters_mod.REWRITER_Q2D_NAIVE) and provider is None:
        provider = rewriters_mod.create_pseudodoc_provider("stub")
    thinking_provider = None
    if rewriter == rewriters_mod.REWRITER_THINKQE:
        if reasoning_provider is not None:
            thinking_provider = reasoning_provider
        else:
            thinking_provider = reasoning_mod.create_reasoning_provider(
                str(params.get("reasoning_provider", "stub")),
                remote_enabled=remote_enabled)
    if type(max_search_workers) is not int or not 1 <= max_search_workers <= MAX_SEARCH_WORKERS:
        raise ValueError(
            f"max_search_workers must be an integer from 1 to {MAX_SEARCH_WORKERS}"
        )
    rankings: dict = {}
    queries: dict = {}
    latencies: dict = {}
    errors: dict = {}
    num_queries: dict = {}
    expansions: dict = {}

    def execute_topic(topic_item):
        topic_id, info = topic_item
        source = info["source"]
        try:
            gen_started = time.monotonic()
            terms = features_mod.extract_terms(strategy, source, corpus_texts, idf=idf)
            base_terms = list(terms[:normalized["max_terms"]])
            expansion_terms: list = []
            final_terms = list(base_terms)
            feedback_docs: list = []
            pseudo_model = ""
            pseudo_digest = ""
            n_searches = 0
            search_latency = 0.0

            def search(query, phase, feedback_state=None):
                if search_cache is None:
                    return _search_once(search_fn, root_path, query)
                return search_cache.search(
                    root_path,
                    query,
                    source=source,
                    phase=phase,
                    feedback_state=feedback_state,
                )

            thinkqe_result = None
            if rewriter == rewriters_mod.REWRITER_PRF:
                base_compiled = compiler_mod.compile_strategy(strategy, base_terms)
                initial_ranking: list = []
                for query in base_compiled:
                    rels, latency = search(query, "prf-initial")
                    n_searches += 1
                    search_latency += latency
                    for rel in rels:
                        if rel != source and rel not in initial_ranking:
                            initial_ranking.append(rel)
                want_docs = int(params.get("feedback_docs", 3))
                for rel in initial_ranking:
                    if rel in (corpus_texts or {}) and rel not in feedback_docs:
                        feedback_docs.append(rel)
                    if len(feedback_docs) >= want_docs:
                        break
                expansion_terms = rewriters_mod.prf_expansion_terms(
                    base_terms,
                    [corpus_texts[r] for r in feedback_docs],
                    idf, int(params.get("expansion_terms", 3)))
                feedback_state = {
                    "feedback_docs": feedback_docs,
                    "expansion_terms": expansion_terms,
                }
                for term in expansion_terms:
                    if term not in final_terms:
                        final_terms.append(term)
            elif rewriter in (rewriters_mod.REWRITER_Q2D_DISTILL,
                              rewriters_mod.REWRITER_Q2D_NAIVE):
                generated = provider.generate(source, (corpus_texts or {}).get(source, ""))
                pseudo_model = generated["model"]
                pseudo_digest = generated["digest"]
                want_terms = int(params.get("expansion_terms", 3))
                if rewriter == rewriters_mod.REWRITER_Q2D_DISTILL:
                    expansion_terms = rewriters_mod.distill_terms(
                        generated["text"], idf, want_terms)
                else:
                    expansion_terms = rewriters_mod.naive_terms(
                        generated["text"], want_terms)
                for term in expansion_terms:
                    if term not in final_terms:
                        final_terms.append(term)
            elif rewriter == rewriters_mod.REWRITER_THINKQE:
                thinkqe_result = _execute_thinkqe_topic(
                    normalized=normalized, base_terms=base_terms,
                    source=source, corpus_texts=corpus_texts, idf=idf,
                    search_call=search, reasoning_provider=thinking_provider)
                expansion_terms = thinkqe_result["expansion_terms"]
                final_terms = thinkqe_result["final_terms"]
                feedback_docs = thinkqe_result["feedback_docs"]
                n_searches = thinkqe_result["num_queries"]
                search_latency = thinkqe_result["search_latency"]
                compiled = thinkqe_result["compiled"]
            gen_s = time.monotonic() - gen_started
            if thinkqe_result is None:
                final_terms = final_terms[:compiler_mod.MAX_TERMS_LIMIT]
                final_strategy = dict(normalized, max_terms=max(1, len(final_terms)) or 1)
                compiled = compiler_mod.compile_strategy(final_strategy, final_terms)
                per_topic_ranking: list = []
                seen: set = set()
                for index, query in enumerate(compiled):
                    if rewriter == rewriters_mod.REWRITER_PRF:
                        phase = "prf-final"
                        cache_state = feedback_state
                    elif rewriter in (rewriters_mod.REWRITER_Q2D_DISTILL,
                                      rewriters_mod.REWRITER_Q2D_NAIVE):
                        phase = "q2d-final"
                        cache_state = {
                            "pseudo_digest": pseudo_digest,
                            "expansion_terms": expansion_terms,
                        }
                    elif normalized.get("query_mode") == "term-chunks":
                        phase = "term-chunks"
                        cache_state = {
                            "chunk_index": index,
                            "chunk_count": len(compiled),
                            "final_terms": final_terms,
                        }
                    else:
                        phase = "single"
                        cache_state = None
                    rels, step_latency = search(query, phase, cache_state)
                    n_searches += 1
                    search_latency += step_latency
                    for rel in rels:
                        if rel not in seen:
                            seen.add(rel)
                            per_topic_ranking.append(rel)
            else:
                # Branch rankings are already in deterministic branch order;
                # concatenating with first-occurrence dedup is the frozen
                # ``concat-dedup-first`` fusion rule.
                per_topic_ranking = []
                seen = set()
                for rels in thinkqe_result["branch_rankings"]:
                    for rel in rels:
                        if rel not in seen:
                            seen.add(rel)
                            per_topic_ranking.append(rel)
            # Self-exclusion + K truncation follow the frozen fusion rule.
            prepared = evaluator_mod.prepare_ranking(per_topic_ranking, source, k)
            expansion = {
                "rewriter": rewriter,
                "rewriter_params": dict(params),
                "base_terms": base_terms,
                "expansion_terms": expansion_terms,
                "final_terms": final_terms,
                "feedback_docs": feedback_docs,
                "pseudo_model": pseudo_model,
                "pseudo_digest": pseudo_digest,
                "num_queries": n_searches,
            }
            if thinkqe_result is not None:
                expansion.update({
                    "query_mode": thinkqe_result["query_mode"],
                    "final_branches": thinkqe_result["branch_vectors"],
                    "rounds": thinkqe_result["rounds"],
                    "reasoning": thinkqe_result["reasoning"],
                    "all_new_terms": thinkqe_result["all_new_terms"],
                })
            return (
                topic_id,
                prepared["ranking"],
                compiled,
                search_latency + gen_s,
                "",
                n_searches,
                expansion,
            )
        except Exception as exc:  # defensive: per-topic crash, not campaign crash
            if (isinstance(exc, rewriters_mod.LLMUnavailableError)
                    or getattr(exc, "campaign_fatal", False)):
                raise
            error = f"{type(exc).__name__}: {exc}"
            return (
                topic_id,
                [],
                [],
                0.0,
                error,
                0,
                {"rewriter": rewriter, "error": error},
            )

    topic_items = list(dev_qrels.items())
    if max_search_workers == 1:
        topic_results = map(execute_topic, topic_items)
        for topic_id, ranking, compiled, latency, error, n_queries, expansion in topic_results:
            rankings[topic_id] = ranking
            queries[topic_id] = compiled
            latencies[topic_id] = latency
            errors[topic_id] = error
            num_queries[topic_id] = n_queries
            expansions[topic_id] = expansion
    else:
        # executor.map returns in input order, so per-topic artifact ordering is
        # stable even though independent Spotlight searches run concurrently.
        with ThreadPoolExecutor(max_workers=max_search_workers) as executor:
            topic_results = executor.map(execute_topic, topic_items)
            for topic_id, ranking, compiled, latency, error, n_queries, expansion in topic_results:
                rankings[topic_id] = ranking
                queries[topic_id] = compiled
                latencies[topic_id] = latency
                errors[topic_id] = error
                num_queries[topic_id] = n_queries
                expansions[topic_id] = expansion
    return rankings, queries, latencies, errors, num_queries, expansions


def _score_rankings(
    rankings: dict,
    latencies: dict,
    dev_qrels: dict,
    base_manifest: dict,
    *,
    corpus_snapshot: str,
    coverage: float,
    use_ir_measures,
    num_queries: dict | None = None,
) -> dict:
    from . import benchmark as benchmark_mod

    config = benchmark_mod.manifest_config(base_manifest)
    qrels_eval = benchmark_mod.qrels_for_evaluator(dev_qrels)
    sources = benchmark_mod.sources_for_evaluator(dev_qrels)
    topics = tuple(
        evaluator_mod.TopicInput(
            topic_id=tid,
            ranking=tuple(rankings.get(tid, ())),
            source_doc=sources[tid],
            latency_s=float(latencies.get(tid, 0.0)),
            cost=0.0,
            num_queries=int((num_queries or {}).get(tid, 1)),
        )
        for tid in dev_qrels
    )
    campaign = evaluator_mod.CampaignInput(
        topics=topics,
        qrels=qrels_eval,
        corpus_snapshot=corpus_snapshot,
        coverage=float(coverage),
    )
    return evaluator_mod.evaluate_campaign(campaign, config, use_ir_measures=use_ir_measures)


def _paired_baseline_comparison(
    baseline_rows: list[dict],
    candidate_rows: list[dict],
    *,
    k: int,
    baseline_error_ids: set | None = None,
    candidate_error_ids: set | None = None,
) -> dict:
    """Summarize paired dev outcomes without persisting input-level rows."""
    baseline_by_id = {
        row["topic_id"]: row for row in baseline_rows
        if isinstance(row, dict) and "topic_id" in row
    }
    candidate_by_id = {
        row["topic_id"]: row for row in candidate_rows
        if isinstance(row, dict) and "topic_id" in row
    }
    topic_ids = tuple(baseline_by_id)
    baseline_error_ids = baseline_error_ids or set()
    candidate_error_ids = candidate_error_ids or set()
    metrics = (("Hit@100", f"Hit@{k}"), ("Hit@1", "Hit@1"))
    hit_results = {}
    mrr_deltas = []
    mrr_wins = {"candidate_better": 0, "baseline_better": 0, "ties": 0}
    eligible = 0
    excluded = 0
    for topic_id in topic_ids:
        baseline = baseline_by_id[topic_id]
        candidate = candidate_by_id.get(topic_id)
        if (candidate is None or baseline.get("status") != "scored"
                or candidate.get("status") != "scored"
                or topic_id in baseline_error_ids
                or topic_id in candidate_error_ids):
            excluded += 1
            continue
        eligible += 1
        baseline_metrics = baseline.get("metrics", {})
        candidate_metrics = candidate.get("metrics", {})
        baseline_mrr = baseline_metrics.get(f"MRR@{k}")
        candidate_mrr = candidate_metrics.get(f"MRR@{k}")
        if (isinstance(baseline_mrr, (int, float))
                and math.isfinite(baseline_mrr)
                and isinstance(candidate_mrr, (int, float))
                and math.isfinite(candidate_mrr)):
            delta = float(candidate_mrr) - float(baseline_mrr)
            mrr_deltas.append(delta)
            if delta > 0:
                mrr_wins["candidate_better"] += 1
            elif delta < 0:
                mrr_wins["baseline_better"] += 1
            else:
                mrr_wins["ties"] += 1
    for label, metric in metrics:
        counts = {
            "candidate_only_hits": 0,
            "baseline_only_hits": 0,
            "both_hit": 0,
            "neither_hit": 0,
        }
        deltas = []
        metric_excluded = 0
        for topic_id in topic_ids:
            baseline = baseline_by_id[topic_id]
            candidate = candidate_by_id.get(topic_id)
            if (candidate is None or baseline.get("status") != "scored"
                    or candidate.get("status") != "scored"
                    or topic_id in baseline_error_ids
                    or topic_id in candidate_error_ids):
                continue
            baseline_value = baseline.get("metrics", {}).get(metric)
            candidate_value = candidate.get("metrics", {}).get(metric)
            if not all(isinstance(value, (int, float)) and math.isfinite(value)
                       for value in (baseline_value, candidate_value)):
                metric_excluded += 1
                continue
            baseline_hit = baseline_value > 0
            candidate_hit = candidate_value > 0
            if baseline_hit and candidate_hit:
                counts["both_hit"] += 1
            elif candidate_hit:
                counts["candidate_only_hits"] += 1
            elif baseline_hit:
                counts["baseline_only_hits"] += 1
            else:
                counts["neither_hit"] += 1
            deltas.append(int(candidate_hit) - int(baseline_hit))
        discordant = counts["candidate_only_hits"] + counts["baseline_only_hits"]
        tail = min(counts["candidate_only_hits"], counts["baseline_only_hits"])
        exact_p = (
            min(1.0, 2.0 * sum(
                math.comb(discordant, i) for i in range(tail + 1)
            ) / (2 ** discordant))
            if deltas else None
        )
        hit_results[label] = {
            "n_paired": len(deltas),
            "excluded": len(topic_ids) - len(deltas),
            **counts,
            "paired_delta": sum(deltas) / len(deltas) if deltas else None,
            "mcnemar_exact_two_sided_p": exact_p,
            "missing_metric": metric_excluded,
        }
    return {
        "n_paired": eligible,
        "excluded": excluded,
        "hit_at_100": hit_results["Hit@100"],
        "hit_at_1": hit_results["Hit@1"],
        "mrr_at_100": {
            **mrr_wins,
            "n_paired": len(mrr_deltas),
            "excluded": len(topic_ids) - len(mrr_deltas),
            "mean_paired_delta": (
                sum(mrr_deltas) / len(mrr_deltas) if mrr_deltas else None
            ),
        },
    }


def _constraints_pass(scored: dict) -> tuple:
    """Return (ok, reason): no exclusions/disqualifications allowed."""
    if scored.get("n_excluded_or_disqualified"):
        reasons = scored.get("exclusions_by_reason", {})
        return False, f"constraints-failed: {reasons}"
    return True, ""


def run_campaign(
    *,
    optimize_config: dict,
    base_manifest: dict,
    dev_qrels: dict,
    corpus_texts,
    corpus_root,
    corpus_snapshot: str,
    qrels_sha256: str,
    coverage: float,
    os_build: str,
    out_dir,
    search_fn,
    baseline_strategy: dict,
    proposer_name: str = "stub",
    seed: int = 0,
    use_ir_measures=None,
    clock=None,
    remote_enabled: bool = False,
    reasoning_provider=None,
    privacy_safe_outputs: bool | None = None,
    idf: dict | None = None,
    idf_cache_status: str | None = None,
    initial_elapsed_s: float = 0.0,
) -> dict:
    """Run the propose→validate→execute→record→adopt loop to budget exhaustion.

    Resumes from ``out_dir/ledger.jsonl`` when present. Writes ``ledger.jsonl``
    incrementally plus ``best.json`` / ``summary.json`` / ``manifest.json`` /
    ``report.md`` on freeze. Returns the summary dict.
    """
    from . import features as features_mod
    from . import reasoning as reasoning_mod
    from . import rewriters as rewriters_mod
    if privacy_safe_outputs is None:
        from . import benchmark as benchmark_mod

        privacy_safe_outputs = (
            base_manifest.get("corpus_version") != benchmark_mod.CORPUS_VERSION)

    if optimize_config.get("split") != "dev":
        raise ValueError("optimizer runs on dev only")
    if (optimize_config.get("search_space", {}).get("design")
            and proposer_name != "grid"):
        raise ValueError("versioned matrix designs require the deterministic grid proposer")
    max_search_workers = optimize_config.get("max_search_workers", 1)
    if type(max_search_workers) is not int or not 1 <= max_search_workers <= MAX_SEARCH_WORKERS:
        raise ValueError(
            f"max_search_workers must be an integer from 1 to {MAX_SEARCH_WORKERS}"
        )
    budgets = optimize_config["budgets"]
    max_trials = int(budgets["max_trials"])
    max_wallclock = float(budgets["max_wallclock_s"])
    max_cost = float(budgets["max_cost_total"])
    space = optimize_config["search_space"]
    k = int(base_manifest.get("k", evaluator_mod.DEFAULT_K))
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    ledger_path = out_path / "ledger.jsonl"

    rows = ledger_mod.load_ledger(ledger_path)
    if privacy_safe_outputs and any(
            _privacy_safe_ledger_entry(row) != row for row in rows):
        raise ValueError(
            "existing optimizer ledger contains per-input data; "
            "use a fresh output directory for privacy-safe campaigns")
    tried = ledger_mod.already_tested_hashes(rows)
    trial_index = ledger_mod.next_trial_id(rows)
    clock_fn = clock or time.monotonic
    initial_elapsed_s = float(initial_elapsed_s)
    if not math.isfinite(initial_elapsed_s) or initial_elapsed_s < 0:
        raise ValueError("initial_elapsed_s must be finite and non-negative")
    start = clock_fn() - initial_elapsed_s

    def record_trial(entry):
        if privacy_safe_outputs:
            entry = _privacy_safe_ledger_entry(entry)
        ledger_mod.append_trial(ledger_path, entry)
        return entry

    baseline_norm = compiler_mod.validate_strategy(baseline_strategy)
    baseline_hash = compiler_mod.strategy_hash(baseline_norm)
    if idf is None:
        idf = features_mod.build_idf(corpus_texts)

    # Establish the incumbent: latest accepted row, else the frozen baseline
    # scored once (trial 0) so adoption has a deterministic anchor.
    best_strategy = baseline_norm
    best_scored: dict | None = None
    best_trial: int | None = None
    cost_total = sum(float(r.get("cost", 0.0)) for r in rows)
    accepted_row = ledger_mod.best_accepted(rows)
    baseline_topic_rows = None
    if accepted_row is not None:
        best_strategy = compiler_mod.validate_strategy(accepted_row["strategy"])
        best_scored = _metrics_from_ledger_row(accepted_row)
        best_trial = accepted_row["trial_id"]
        tried.add(accepted_row["strategy_hash"])

    proposer = proposer_mod.create_proposer(
        proposer_name, seed=int(optimize_config.get("seed", seed)),
        remote_enabled=remote_enabled,
    )
    # T4-01: the pseudo-doc provider follows the same opt-in flag as the
    # proposer. Default stub executes q2d arms deterministically (offline
    # path validation); --remote-enabled selects the remote provider, which
    # raises LLMUnavailableError when unusable so those arms skip cleanly.
    pseudodoc_provider = rewriters_mod.create_pseudodoc_provider(
        "remote" if remote_enabled else "stub",
        remote_enabled=remote_enabled,
    )
    stop_reason = ""
    trials_executed_this_run = 0

    # Baseline anchor when the ledger is empty.
    if not rows:
        rankings, queries, latencies, errors, per_topic_queries, expansions = _execute_strategy(
            baseline_norm, dev_qrels=dev_qrels, corpus_texts=corpus_texts,
            corpus_root=corpus_root, search_fn=search_fn, k=k, idf=idf,
            pseudodoc_provider=pseudodoc_provider,
            reasoning_provider=reasoning_provider,
            remote_enabled=remote_enabled,
            max_search_workers=max_search_workers)
        baseline_reasoning = _reasoning_provenance(expansions)
        scored = _score_rankings(
            rankings, latencies, dev_qrels, base_manifest,
            corpus_snapshot=corpus_snapshot, coverage=coverage,
            use_ir_measures=use_ir_measures, num_queries=per_topic_queries)
        baseline_topic_rows = scored.get("topics", [])
        entry = {
            "trial_id": 0,
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "strategy": baseline_norm,
            "strategy_hash": baseline_hash,
            "parent_trial": None,
            "hypothesis": "[baseline] frozen strategy A anchor (dev only; keep even if beaten)",
            "dataset": {
                "corpus_version": base_manifest.get("corpus_version"),
                "corpus_snapshot": corpus_snapshot,
                "split": "dev",
                "split_topics": sorted(dev_qrels),
                "qrels_sha256": qrels_sha256,
            },
            "os_build": os_build,
            "coverage": float(coverage),
            "adapter": base_manifest.get("adapter", "mdfind -onlyin CLI"),
            "queries": queries,
            "outputs_ref": ledger_mod.to_outputs_ref(rankings),
            "expansion": expansions,
            **({"reasoning_provenance": baseline_reasoning}
               if baseline_reasoning else {}),
            "metrics": {"aggregate": scored.get("aggregate", {}), "n_scored": scored.get("n_scored"),
                        "n_excluded_or_disqualified": scored.get("n_excluded_or_disqualified"),
                        "exclusions_by_reason": scored.get("exclusions_by_reason", {}),
                        "metric_engine": scored.get("metric_engine", {})},
            "latency_s": scored.get("latency_s", {}),
            "model": "baseline",
            "model_version": "frozen-a",
            "prompt_hash": "none",
            "tokens": 0,
            "cost": 0.0,
            "decision": ledger_mod.DECISION_ACCEPTED,
            "failure_reason": "",
            "topic_errors": errors,
            "budgets": budgets,
        }
        entry = record_trial(entry)
        rows.append(entry)
        tried.add(baseline_hash)
        best_strategy, best_scored, best_trial = (
            baseline_norm, _metrics_from_ledger_row(entry), 0
        )
        trial_index = 1

    while trial_index < max_trials + 1 and not stop_reason:
        # Budget inspection happens BEFORE every proposal (no overrun trials).
        elapsed = clock_fn() - start
        if elapsed >= max_wallclock:
            stop_reason = f"wallclock {elapsed:.1f}s >= {max_wallclock}s"
            break
        if cost_total > max_cost:
            stop_reason = f"cost {cost_total} > {max_cost}"
            break
        if trial_index > max_trials:
            stop_reason = f"max_trials {max_trials} reached"
            break

        summary = proposer_mod.summarize_ledger(rows)
        summary["tried_hashes"] = sorted(tried)
        try:
            proposal = proposer.propose(best_strategy, summary, space, trial_index, best_trial)
        except Exception as exc:
            entry = _discard_entry(
                trial_index, best_trial, budgets, os_build, coverage, base_manifest,
                corpus_snapshot, dev_qrels, qrels_sha256,
                hypothesis=f"proposer raised {type(exc).__name__}: {exc}",
                reason=f"proposer-error: {exc}", model="proposer", model_version="?",
                prompt_hash="error", tokens=0, cost=0.0)
            entry = record_trial(entry)
            rows.append(entry)
            trial_index += 1
            continue
        try:
            proposer_mod.validate_proposal(proposal, space)
            normalized = compiler_mod.validate_strategy(proposal.strategy)
            compiler_mod.check_budgets(normalized, {"max_queries_per_topic": base_manifest.get("budgets", {}).get("max_queries_per_topic", 1)})
        except Exception as exc:
            entry = _discard_entry(
                trial_index, best_trial, budgets, os_build, coverage, base_manifest,
                corpus_snapshot, dev_qrels, qrels_sha256,
                hypothesis=proposal.hypothesis, reason=f"invalid-proposal: {exc}",
                model=proposal.model, model_version=proposal.model_version,
                prompt_hash=proposal.prompt_hash, tokens=proposal.tokens, cost=float(proposal.cost),
                strategy=getattr(proposal, "strategy", {}))
            entry = record_trial(entry)
            rows.append(entry)
            cost_total += float(proposal.cost)
            trial_index += 1
            continue
        digest = compiler_mod.strategy_hash(normalized)
        if digest in tried:
            entry = _discard_entry(
                trial_index, best_trial, budgets, os_build, coverage, base_manifest,
                corpus_snapshot, dev_qrels, qrels_sha256,
                hypothesis=proposal.hypothesis, reason=REASON_ALREADY_TESTED,
                model=proposal.model, model_version=proposal.model_version,
                prompt_hash=proposal.prompt_hash, tokens=proposal.tokens, cost=float(proposal.cost),
                strategy=normalized, strategy_hash=digest)
            entry = record_trial(entry)
            rows.append(entry)
            cost_total += float(proposal.cost)
            trial_index += 1
            continue
        # Execute under the same budget (adapter failures -> crashed row;
        # LLM-gated arms without a usable provider -> discarded skip row).
        try:
            rankings, queries, latencies, errors, per_topic_queries, expansions = _execute_strategy(
                normalized, dev_qrels=dev_qrels, corpus_texts=corpus_texts,
                corpus_root=corpus_root, search_fn=search_fn, k=k, idf=idf,
                pseudodoc_provider=pseudodoc_provider,
                reasoning_provider=reasoning_provider,
                remote_enabled=remote_enabled,
                max_search_workers=max_search_workers)
            trial_reasoning = _reasoning_provenance(expansions)
            if any(errors.values()):
                first_err = next(v for v in errors.values() if v)
                raise RuntimeError(f"adapter-failure: {first_err}")
            scored = _score_rankings(
                rankings, latencies, dev_qrels, base_manifest,
                corpus_snapshot=corpus_snapshot, coverage=coverage,
                use_ir_measures=use_ir_measures, num_queries=per_topic_queries)
        except rewriters_mod.LLMUnavailableError as exc:
            reasoning_skip = _reasoning_skip_provenance(normalized)
            entry = _discard_entry(
                trial_index, best_trial, budgets, os_build, coverage, base_manifest,
                corpus_snapshot, dev_qrels, qrels_sha256,
                hypothesis=proposal.hypothesis,
                reason=f"llm-unavailable-skip: {exc}",
                model=proposal.model, model_version=proposal.model_version,
                prompt_hash=proposal.prompt_hash, tokens=proposal.tokens,
                cost=float(proposal.cost),
                strategy=normalized, strategy_hash=digest,
                reasoning_provenance=reasoning_skip)
            entry = record_trial(entry)
            rows.append(entry)
            tried.add(digest)
            cost_total += float(proposal.cost)
            trial_index += 1
            continue
        except Exception as exc:
            entry = {
                "trial_id": trial_index,
                "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "strategy": normalized,
                "strategy_hash": digest,
                "parent_trial": best_trial,
                "hypothesis": proposal.hypothesis,
                "dataset": {
                    "corpus_version": base_manifest.get("corpus_version"),
                    "corpus_snapshot": corpus_snapshot,
                    "split": "dev",
                    "split_topics": sorted(dev_qrels),
                    "qrels_sha256": qrels_sha256,
                },
                "os_build": os_build,
                "coverage": float(coverage),
                "adapter": base_manifest.get("adapter", "mdfind -onlyin CLI"),
                "queries": {},
                "outputs_ref": {},
                "metrics": {},
                "latency_s": {},
                "model": proposal.model,
                "model_version": proposal.model_version,
                "prompt_hash": proposal.prompt_hash,
                "tokens": proposal.tokens,
                "cost": float(proposal.cost),
                "decision": ledger_mod.DECISION_CRASHED,
                "failure_reason": f"crash: {type(exc).__name__}: {exc}",
                "budgets": budgets,
            }
            entry = record_trial(entry)
            rows.append(entry)
            tried.add(digest)
            cost_total += float(proposal.cost)
            trial_index += 1
            continue
        ok, constraint_reason = _constraints_pass(scored)
        paired_comparison = (
            _paired_baseline_comparison(
                baseline_topic_rows, scored.get("topics", []), k=k)
            if baseline_topic_rows is not None else {
                "status": "unavailable_baseline_input_rows_not_retained"
            }
        )
        candidate_view = {"aggregate": scored["aggregate"], "latency_s": scored["latency_s"]}
        best_view = {"aggregate": best_scored["aggregate"], "latency_s": best_scored.get("latency_s", {"mean": 0.0})} if isinstance(best_scored, dict) and "aggregate" in best_scored else None
        if not ok:
            decision, reason = ledger_mod.DECISION_REJECTED, constraint_reason
        elif best_view is not None and evaluator_mod.compare_for_selection(candidate_view, best_view, k) <= 0:
            decision, reason = ledger_mod.DECISION_REJECTED, "no-improvement (Hit@100, tie MRR@100→latency)"
        else:
            decision, reason = ledger_mod.DECISION_ACCEPTED, ""
        entry = {
            "trial_id": trial_index,
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "strategy": normalized,
            "strategy_hash": digest,
            "parent_trial": best_trial,
            "hypothesis": proposal.hypothesis,
            "dataset": {
                "corpus_version": base_manifest.get("corpus_version"),
                "corpus_snapshot": corpus_snapshot,
                "split": "dev",
                "split_topics": sorted(dev_qrels),
                "qrels_sha256": qrels_sha256,
            },
            "os_build": os_build,
            "coverage": float(coverage),
            "adapter": base_manifest.get("adapter", "mdfind -onlyin CLI"),
            "queries": queries,
            "outputs_ref": ledger_mod.to_outputs_ref(rankings),
            "expansion": expansions,
            **({"reasoning_provenance": trial_reasoning}
               if trial_reasoning else {}),
            "metrics": {"aggregate": scored.get("aggregate", {}), "n_scored": scored.get("n_scored"),
                        "n_excluded_or_disqualified": scored.get("n_excluded_or_disqualified"),
                        "exclusions_by_reason": scored.get("exclusions_by_reason", {}),
                        "metric_engine": scored.get("metric_engine", {}),
                        "paired_baseline_comparison": paired_comparison},
            "latency_s": scored.get("latency_s", {}),
            "model": proposal.model,
            "model_version": proposal.model_version,
            "prompt_hash": proposal.prompt_hash,
            "tokens": proposal.tokens,
            "cost": float(proposal.cost),
            "decision": decision,
            "failure_reason": reason,
            "topic_errors": errors,
            "budgets": budgets,
        }
        entry = record_trial(entry)
        rows.append(entry)
        tried.add(digest)
        cost_total += float(proposal.cost)
        trials_executed_this_run += 1
        if decision == ledger_mod.DECISION_ACCEPTED:
            best_strategy, best_scored, best_trial = (
                normalized, _metrics_from_ledger_row(entry), trial_index
            )
        trial_index += 1
        # Post-trial budget freeze check.
        if trial_index > max_trials:
            stop_reason = f"max_trials {max_trials} reached"
        elif (clock_fn() - start) >= max_wallclock:
            stop_reason = f"wallclock {clock_fn() - start:.1f}s >= {max_wallclock}s"
        elif cost_total > max_cost:
            stop_reason = f"cost {cost_total} > {max_cost}"

    if not stop_reason:
        stop_reason = f"max_trials {max_trials} reached"
    summary_out = {
        "campaign": optimize_config.get("campaign"),
        "proposer": proposer_name,
        "n_trials": len(rows),
        "n_accepted": sum(1 for r in rows if r["decision"] == "accepted"),
        "n_rejected": sum(1 for r in rows if r["decision"] == "rejected"),
        "n_discarded": sum(1 for r in rows if r["decision"] == "discarded"),
        "n_crashed": sum(1 for r in rows if r["decision"] == "crashed"),
        "stop_reason": stop_reason,
        "budgets": budgets,
        "budget_consumption": {
            "trials_used": len(rows),
            "trials_budget": max_trials + 1,
            "wallclock_s": clock_fn() - start,
            "wallclock_budget_s": max_wallclock,
            "cost_total": cost_total,
            "cost_budget": max_cost,
        },
        "idf_cache": idf_cache_status,
        "best_trial": best_trial,
        "max_search_workers": max_search_workers,
        "max_search_paths": base_manifest.get("max_search_paths"),
        "best_strategy": best_strategy,
        "best_strategy_hash": compiler_mod.strategy_hash(best_strategy),
        "best_metrics": best_scored,
        "metric_engine": (best_scored or {}).get("metric_engine", {}) if isinstance(best_scored, dict) else {},
        "best_reasoning_provenance": next(
            (row.get("reasoning_provenance") for row in rows
             if row.get("trial_id") == best_trial
             and row.get("reasoning_provenance")), None),
        "reasoning_skips": [
            {"trial_id": row.get("trial_id"),
             "reason": row.get("failure_reason", ""),
             "provenance": row.get("reasoning_provenance")}
            for row in rows
            if (row.get("reasoning_provenance") or {}).get("measured") is False
        ],
    }
    _write_freeze_files(out_path, optimize_config, base_manifest, summary_out, os_build,
                        corpus_snapshot, qrels_sha256, coverage,
                        privacy_safe_outputs=privacy_safe_outputs)
    # T4-01: campaigns whose space carries the ``rewriter`` dim are contrast
    # experiments — freeze the arm comparison table alongside the ledger.
    if ("rewriter" in (optimize_config.get("search_space") or {})
            and not privacy_safe_outputs):
        from . import contrast as contrast_mod

        k_contrast = int(base_manifest.get("k", evaluator_mod.DEFAULT_K))
        contrast_mod.write_contrast(
            out_path, rows, dev_qrels, k=k_contrast,
            campaign=str(optimize_config.get("campaign", "")))
    return summary_out


def _privacy_safe_ledger_entry(entry: dict) -> dict:
    """Keep aggregate trial evidence and discard per-input campaign details."""
    try:
        safe_strategy = compiler_mod.validate_strategy(entry.get("strategy") or {})
    except Exception:
        safe_strategy = {
            "schema_version": 1, "source": ["filename"], "extractor": "tokens",
            "max_terms": 3, "fields": ["kMDItemFSName"], "operator": "OR",
            "max_queries": 1, "match": "substring", "modifiers": "cd",
            "rewriter": "none", "rewriter_params": {},
        }
    metrics = entry.get("metrics") or {}
    aggregate_metrics = {
        key: metrics[key]
        for key in ("aggregate", "n_scored", "n_excluded_or_disqualified",
                    "exclusions_by_reason", "metric_engine",
                    "paired_baseline_comparison")
        if key in metrics
    }
    dataset = entry.get("dataset") or {}
    return {
        "trial_id": entry.get("trial_id"),
        "timestamp": entry.get("timestamp"),
        "strategy": safe_strategy,
        "strategy_hash": entry.get("strategy_hash"),
        "parent_trial": entry.get("parent_trial"),
        "hypothesis": "candidate details withheld",
        "dataset": {
            key: dataset[key]
            for key in ("corpus_version", "corpus_snapshot", "split",
                        "qrels_sha256")
            if key in dataset
        },
        "os_build": entry.get("os_build"),
        "coverage": entry.get("coverage"),
        "adapter": "scoped local adapter",
        "queries": {},
        "outputs_ref": {},
        "metrics": aggregate_metrics,
        **({"reasoning_provenance": entry["reasoning_provenance"]}
           if isinstance(entry.get("reasoning_provenance"), dict) else {}),
        "latency_s": {
            key: (entry.get("latency_s") or {})[key]
            for key in ("mean", "p50", "p95")
            if key in (entry.get("latency_s") or {})
        },
        "model": entry.get("model"),
        "model_version": entry.get("model_version"),
        "prompt_hash": entry.get("prompt_hash"),
        "tokens": entry.get("tokens"),
        "cost": entry.get("cost"),
        "decision": entry.get("decision"),
        "failure_reason": ("details redacted"
                           if entry.get("failure_reason") else ""),
        "budgets": {
            key: value
            for key, value in (entry.get("budgets") or {}).items()
            if isinstance(value, (int, float, bool))
        },
    }


def _metrics_from_ledger_row(row: dict) -> dict:
    """Restore aggregate latency kept beside metrics in privacy-safe rows."""
    metrics = dict(row.get("metrics") or {})
    latency = row.get("latency_s")
    if isinstance(latency, dict):
        metrics["latency_s"] = {
            key: latency[key] for key in ("mean", "p50", "p95")
            if key in latency
        }
    return metrics


def _reasoning_provenance(expansions) -> dict | None:
    """Aggregate privacy-safe reasoning provenance from per-topic rows."""
    summaries = []
    for item in (expansions or {}).values():
        if isinstance(item, dict) and isinstance(item.get("reasoning"), dict):
            summaries.append(item["reasoning"])
    if not summaries:
        return None

    def single(key, default=""):
        values = sorted({str(summary.get(key, default))
                         for summary in summaries})
        return values[0] if len(values) == 1 else values

    first = summaries[0]
    analysis_rounds = 0
    malformed_rounds = 0
    for item in (expansions or {}).values():
        if not isinstance(item, dict):
            continue
        for diag in item.get("rounds") or []:
            if not isinstance(diag, dict):
                continue
            reasoning_diag = diag.get("reasoning")
            if not isinstance(reasoning_diag, dict):
                continue
            analysis_rounds += 1
            if reasoning_diag.get("malformed"):
                malformed_rounds += 1
    return {
        "provider": single("provider"),
        "model": single("model"),
        "model_version": single("model_version"),
        "prompt_hash": single("prompt_hash"),
        "real_reasoning": bool(first.get("real_reasoning", False)),
        "reasoning_enabled": bool(first.get("enabled", False)),
        "rounds_per_topic": int(first.get("rounds_per_topic", 0) or 0),
        "analysis_rounds": analysis_rounds,
        "malformed_rounds": malformed_rounds,
        "tokens": sum(int(summary.get("tokens", 0) or 0)
                      for summary in summaries),
        "cost": sum(float(summary.get("cost", 0.0) or 0.0)
                    for summary in summaries),
        "n_topics": len(summaries),
        "measured": True,
    }


def _reasoning_skip_provenance(normalized: dict) -> dict | None:
    """Provenance for a cleanly skipped reasoning arm (unmeasured)."""
    if normalized.get("rewriter") != "thinkqe":
        return None
    from . import reasoning as reasoning_mod

    params = normalized.get("rewriter_params") or {}
    meta = reasoning_mod.provider_metadata(
        str(params.get("reasoning_provider", "stub")))
    return {
        **meta,
        "reasoning_enabled": bool(params.get("reasoning", True)),
        "rounds_per_topic": int(params.get("rounds", 0) or 0),
        "tokens": 0,
        "cost": 0.0,
        "measured": False,
        "reason": "llm-unavailable-skip",
    }


def _discard_entry(trial_id, parent, budgets, os_build, coverage, base_manifest,
                   corpus_snapshot, dev_qrels, qrels_sha256, *, hypothesis,
                   reason, model, model_version, prompt_hash, tokens, cost,
                   strategy=None, strategy_hash=None,
                   reasoning_provenance=None) -> dict:
    if strategy is None:
        strategy = {"schema_version": 1, "source": ["filename"], "extractor": "tokens",
                    "max_terms": 3, "fields": ["kMDItemFSName"], "operator": "OR",
                    "max_queries": 1, "match": "substring", "modifiers": "cd"}
    if strategy_hash is None:
        try:
            strategy_hash = compiler_mod.strategy_hash(strategy)
        except Exception:
            strategy_hash = "invalid"
    return {
        "trial_id": trial_id,
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "strategy": strategy,
        "strategy_hash": strategy_hash,
        "parent_trial": parent,
        "hypothesis": hypothesis,
        "dataset": {
            "corpus_version": base_manifest.get("corpus_version"),
            "corpus_snapshot": corpus_snapshot,
            "split": "dev",
            "split_topics": sorted(dev_qrels),
            "qrels_sha256": qrels_sha256,
        },
        "os_build": os_build,
        "coverage": float(coverage),
        "adapter": base_manifest.get("adapter", "mdfind -onlyin CLI"),
        "queries": {},
        "outputs_ref": {},
        "metrics": {},
        "latency_s": {},
        "model": model,
        "model_version": model_version,
        "prompt_hash": prompt_hash,
        "tokens": tokens,
        "cost": float(cost),
        "decision": ledger_mod.DECISION_DISCARDED,
        "failure_reason": reason,
        "budgets": budgets,
        **({"reasoning_provenance": reasoning_provenance}
           if reasoning_provenance else {}),
    }


def _safe_optimize_config(config: dict) -> dict:
    """Project configuration to approved fields for private-corpus artifacts."""
    budgets = {
        key: value for key, value in (config.get("budgets") or {}).items()
        if isinstance(value, (int, float, bool))
    }
    space = config.get("search_space") or {}
    digest = hashlib.sha256(
        json.dumps(space, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    safe: dict = {
        "proposer": config.get("proposer"),
        "split": "dev",
        "budgets": budgets,
        "search_space_size": space_size(space),
        "search_space_sha256": digest,
    }
    campaign = config.get("campaign")
    if isinstance(campaign, str) and re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", campaign):
        safe["campaign"] = campaign
    date = config.get("date")
    if isinstance(date, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        safe["date"] = date
    seed = config.get("seed")
    if isinstance(seed, int) and not isinstance(seed, bool):
        safe["seed"] = seed
    workers = config.get("max_search_workers", 1)
    if isinstance(workers, int) and not isinstance(workers, bool):
        safe["max_search_workers"] = workers
    result_limit = config.get("max_search_paths")
    if isinstance(result_limit, int) and not isinstance(result_limit, bool):
        safe["max_search_paths"] = result_limit
    return safe


def _write_freeze_files(out_path: Path, optimize_config: dict, base_manifest: dict,
                        summary: dict, os_build: str, corpus_snapshot: str,
                        qrels_sha256: str, coverage: float, *,
                        privacy_safe_outputs: bool = False) -> None:
    from . import evaluator as evaluator_mod

    config_for_output = (
        _safe_optimize_config(optimize_config)
        if privacy_safe_outputs else optimize_config
    )
    summary_for_output = dict(summary)
    if privacy_safe_outputs:
        summary_for_output["campaign"] = config_for_output.get(
            "campaign", "private-campaign")
        summary_for_output["proposer"] = config_for_output.get(
            "proposer", "unknown")
        summary_for_output["budgets"] = config_for_output.get("budgets", {})
    manifest_for_report = dict(base_manifest)
    if privacy_safe_outputs:
        manifest_for_report = {
            key: base_manifest[key]
            for key in ("k", "rel_threshold", "fusion", "unjudged_policy")
            if key in base_manifest
        }
        manifest_for_report["adapter"] = "scoped local adapter"

    (out_path / "summary.json").write_text(
        json.dumps(summary_for_output, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    best_artifact = {
        "strategy": summary_for_output["best_strategy"],
        "strategy_hash": summary_for_output["best_strategy_hash"],
        "trial": summary_for_output["best_trial"],
        "metrics": summary_for_output["best_metrics"],
        "campaign": summary_for_output["campaign"],
        "proposer": summary_for_output["proposer"],
    }
    if privacy_safe_outputs:
        best_artifact.update({
            "corpus_snapshot": corpus_snapshot,
            "qrels_sha256": qrels_sha256,
        })
    (out_path / "best.json").write_text(
        json.dumps(best_artifact, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    frozen = {
        "optimize_campaign": summary_for_output["campaign"],
        "date": config_for_output.get("date"),
        "proposer": summary_for_output["proposer"],
        "optimize_config": config_for_output,
        "search_space_size": config_for_output.get(
            "search_space_size",
            space_size(optimize_config.get("search_space") or {}),
        ),
        "k": base_manifest.get("k"),
        "rel_threshold": base_manifest.get("rel_threshold"),
        "fusion": base_manifest.get("fusion"),
        "unjudged_policy": base_manifest.get("unjudged_policy"),
        "corpus_snapshot": corpus_snapshot,
        "qrels_sha256": qrels_sha256,
        "coverage": coverage,
        "os_build": os_build,
        "metric_engine": summary_for_output.get("metric_engine", {}),
        "stop_reason": summary_for_output["stop_reason"],
        "budget_consumption": summary_for_output["budget_consumption"],
        "max_search_paths": summary_for_output.get("max_search_paths"),
        "note": (
            "dev-only optimization. Held-out evaluation is a separate "
            "privacy-safe one-shot operation."
            if privacy_safe_outputs else
            "dev-only optimization. Sealed test only via benchmark run --split test (not executed here)."
        ),
    }
    if not privacy_safe_outputs:
        frozen["base_manifest"] = optimize_config.get("base_manifest")
    else:
        frozen["privacy_safe_outputs"] = True
    (out_path / "manifest.json").write_text(
        json.dumps(frozen, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_path / "report.md").write_text(
        build_report(summary_for_output, config_for_output, manifest_for_report, os_build,
                     corpus_snapshot, coverage,
                     privacy_safe_outputs=privacy_safe_outputs) + "\n",
        encoding="utf-8")


def build_report(summary: dict, optimize_config: dict, base_manifest: dict,
                 os_build: str, corpus_snapshot: str, coverage: float, *,
                 privacy_safe_outputs: bool = False) -> str:
    k = int(base_manifest.get("k", 100))
    search_space_size = optimize_config.get("search_space_size")
    if type(search_space_size) is not int:
        search_space_size = space_size(optimize_config.get("search_space") or {})
    best_metrics = (summary.get("best_metrics") or {})
    agg = best_metrics.get("aggregate", {}) if isinstance(best_metrics, dict) else {}
    manifest_reference = (
        "withheld (private corpus)" if privacy_safe_outputs
        else str(optimize_config.get("base_manifest"))
    )
    limitations = [
        "- Restricted document IDs, text, and per-input results are omitted.",
        "- The campaign uses the authorized local corpus and shared Spotlight index.",
    ] if privacy_safe_outputs else [
        "- Fallback corpus is 56 docs / 12 topics (synthetic); Hit@100 saturates. "
        "Robust replacement is a separate campaign.",
        "- BM25/TF-IDF are external references (different information/index/compute); no parity assumption.",
    ]
    lines = [
        f"# Optimize report: {summary.get('campaign')} ({summary.get('proposer')})",
        "",
        f"date: {optimize_config.get('date')} / corpus snapshot {corpus_snapshot} / coverage {float(coverage):.4f} / os_build {os_build}",
        "",
        "## Best (dev, deterministic selection)",
        "",
        f"- best_trial: {summary.get('best_trial')} / hash `{summary.get('best_strategy_hash')}`",
        f"- Hit@{k}: {agg.get(f'Hit@{k}', 'TBD')} / MRR@{k}: {agg.get(f'MRR@{k}', 'TBD')} / "
        f"Recall@{k}: {agg.get(f'Recall@{k}', 'TBD')} / nDCG@{k}: {agg.get(f'nDCG@{k}', 'TBD')} / Judged@{k}: {agg.get(f'Judged@{k}', 'TBD')}",
        f"- strategy: `{json.dumps(summary.get('best_strategy'), ensure_ascii=False)}`",
        "",
        "## Loop summary",
        "",
        f"- trials: {summary.get('n_trials')} (accepted {summary.get('n_accepted')} / rejected {summary.get('n_rejected')} / "
        f"discarded {summary.get('n_discarded')} / crashed {summary.get('n_crashed')})",
        f"- stop_reason: {summary.get('stop_reason')}",
        f"- budgets: `{json.dumps(summary.get('budgets'), ensure_ascii=False)}`",
        f"- consumption: `{json.dumps(summary.get('budget_consumption'), ensure_ascii=False)}`",
        f"- search_space size: {search_space_size} combos (same space, same budget for random/grid/stub contrast)",
        "",
        "## Reproducibility",
        "",
        f"- base_manifest: {manifest_reference} / k={k} / fusion={base_manifest.get('fusion')} / "
        f"unjudged={base_manifest.get('unjudged_policy')} / metric_engine={json.dumps(summary.get('metric_engine', {}), ensure_ascii=False)}",
        f"- split: dev only (sealed test is a separate command and was not executed here)",
        f"- max_search_paths: {summary.get('max_search_paths')}",
        f"- adapter: {base_manifest.get('adapter') if not privacy_safe_outputs else 'scoped local adapter'}",
        "- ordering note: observed order only; no internal-ranking claims.",
        "",
        "## Limitations",
        "",
        *limitations,
        "",
    ]
    _ = hashlib  # keep import used for future digest extensions
    _ = evaluator_mod
    return "\n".join(lines)
