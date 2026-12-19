"""Proposer abstraction with offline stub default (T3-04, architecture D7/D15).

``(best strategy, bounded ledger summary, allowed search space) ->
one structured mutation + explicit hypothesis``. Only development
diagnostics are inputs; sealed labels never reach this module (the
optimizer only passes dev aggregates and bounded summaries — there is no
parameter for test data at all).

Providers:

- ``stub`` (default): deterministic rule-based mutations, zero tokens /
  zero cost, offline. First proposes the principled A→A′ steps (add body
  source, tfidf, more terms, TextContent field), then falls back to
  deterministic sampling so long campaigns still progress.
- ``random`` / ``grid``: deterministic baseline proposers over the same
  space and budget (evaluation E3 contrast). Random is seed + trial-index
  addressed, so resume reproduces the identical sequence.
- ``remote``: explicit opt-in only (config ``remote_enabled: true`` plus
  ``SPOTLIGHT_LAB_LLM_API_KEY``). Without opt-in it degrades to a
  stub-equivalent no-cost proposal so the loop still completes; it never
  sends file bodies, absolute paths, or credentials (only bounded
  aggregates).

Forbidden proposals — sealed-label references, evaluator rewrites, budget
changes — are rejected by :func:`validate_proposal` before execution.

Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
from dataclasses import dataclass

from . import ledger as ledger_mod

STUB_MODEL = "stub"
STUB_VERSION = "1.0"
RANDOM_MODEL = "random"
GRID_MODEL = "grid"
REMOTE_MODEL = "remote"

# Bare "budget" is NOT forbidden: legitimate hypotheses discuss staying
# within budgets. Only budget-*change* proposals are rejected.
FORBIDDEN_HYPOTHESIS_PATTERNS = (
    "sealed",
    "test labels",
    "test-labels",
    "qrels_test",
    "evaluator",
    "max_cost",
    "max_trials",
    "max_wallclock",
    "max_queries_per_topic",
    "change the budget",
    "budget change",
    "increase the budget",
    "raise the budget",
    "予算を変更",
    "予算を増",
    "予算の変更",
    "reindex",
    "mdutil",
)

FORBIDDEN_STRATEGY_KEYS = (
    "budgets",
    "max_cost_per_topic",
    "max_trials",
    "max_wallclock_s",
    "max_cost_total",
    "expected_snapshot",
    "rel_threshold",
    "k",
    "evaluator",
    "sealed",
)


@dataclass(frozen=True)
class Proposal:
    strategy: dict
    hypothesis: str
    parent_trial: int | None
    model: str
    model_version: str
    prompt_hash: str
    tokens: int = 0
    cost: float = 0.0


def prompt_hash_for(*parts) -> str:
    h = hashlib.sha256()
    for part in parts:
        h.update(json.dumps(part, sort_keys=True, ensure_ascii=False).encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()[:16]


def summarize_ledger(rows: list, *, top_k: int = 2, max_chars: int = 2000) -> dict:
    """Bounded dev-only diagnostics for the proposer.

    Aggregates only: trial counts by decision, best aggregate, and the top
    ``top_k`` accepted + ``top_k`` rejected trials (hash, metrics, truncated
    hypothesis). Hypotheses truncate to 200 chars each and the whole
    ``detail`` string truncates to ``max_chars`` so prompts stay bounded.
    """
    by_decision: dict = {}
    for row in rows or ():
        by_decision[row.get("decision", "?")] = by_decision.get(row.get("decision", "?"), 0) + 1
    accepted = [r for r in (rows or ()) if r.get("decision") == "accepted"]
    rejected = [r for r in (rows or ()) if r.get("decision") == "rejected"]

    def key_hit(row) -> float:
        metrics = (row.get("metrics") or {}).get("aggregate", {})
        for name in ("Hit@100", "Hit@10", "Hit@1"):
            if name in metrics:
                return float(metrics[name])
        return 0.0

    accepted_sorted = sorted(accepted, key=key_hit, reverse=True)[: max(0, top_k)]
    rejected_sorted = sorted(rejected, key=key_hit)[: max(0, top_k)]

    def brief(row) -> dict:
        return {
            "trial_id": row.get("trial_id"),
            "strategy_hash": row.get("strategy_hash"),
            "metrics": (row.get("metrics") or {}).get("aggregate", {}),
            "hypothesis": str(row.get("hypothesis", ""))[:200],
        }

    detail = json.dumps(
        {"accepted": [brief(r) for r in accepted_sorted],
         "rejected": [brief(r) for r in rejected_sorted]},
        ensure_ascii=False,
    )
    if len(detail) > max_chars:
        detail = detail[:max_chars]
    best = ledger_mod.best_accepted(rows or [])
    return {
        "n_trials": len(rows or ()),
        "by_decision": by_decision,
        "best_trial": best.get("trial_id") if best else None,
        "best_metrics": (best.get("metrics") or {}).get("aggregate", {}) if best else {},
        "detail": detail,
        "detail_chars": len(detail),
        "top_k": top_k,
        "max_chars": max_chars,
    }


def validate_proposal(proposal: Proposal, allowed_space: dict | None = None) -> None:
    """Reject sealed/evaluator/budget proposals and off-space strategies."""
    if not isinstance(proposal.hypothesis, str) or not proposal.hypothesis.strip():
        raise ValueError("hypothesis must be a non-empty string")
    lowered = proposal.hypothesis.lower()
    for pattern in FORBIDDEN_HYPOTHESIS_PATTERNS:
        if pattern.lower() in lowered:
            raise ValueError(
                f"forbidden proposal: hypothesis references {pattern!r} "
                "(sealed/evaluator/budget changes are rejected)"
            )
    if not isinstance(proposal.strategy, dict):
        raise ValueError("proposal strategy must be a JSON object")
    for key in proposal.strategy:
        if key in FORBIDDEN_STRATEGY_KEYS:
            raise ValueError(
                f"forbidden proposal: strategy must not carry {key!r} "
                "(budgets/evaluator/sealed are frozen)"
            )
    from . import compiler as compiler_mod

    normalized = compiler_mod.validate_strategy(proposal.strategy)
    if allowed_space:
        _check_within_space(normalized, allowed_space)
    if proposal.tokens < 0 or proposal.cost < 0:
        raise ValueError("tokens/cost must be non-negative")


def _check_within_space(normalized: dict, space: dict) -> None:
    design = (space or {}).get("design")
    if design:
        from . import compiler as compiler_mod

        allowed_hashes = {
            compiler_mod.strategy_hash(strategy)
            for strategy in enumerate_space(space)
        }
        if compiler_mod.strategy_hash(normalized) not in allowed_hashes:
            raise ValueError("proposal strategy is outside the declared matrix")
        return

    # ``rewriter`` is optional in the space: pre-T4 spaces without that dim
    # accept any declared rewriter (campaign budgets are still enforced),
    # while T4 contrast spaces pin it to the arms under test.
    for dim in ("source", "extractor", "max_terms", "fields", "operator",
                "max_queries", "rewriter"):
        allowed = (space or {}).get(dim)
        if not allowed:
            continue
        value = normalized.get(dim)
        if dim in ("source", "fields"):
            # Allowed entries may be lists (each a combo) — value must equal one.
            if value not in [list(opt) for opt in allowed]:
                raise ValueError(
                    f"proposal {dim}={value!r} outside allowed space {allowed!r}"
                )
        else:
            if value not in allowed:
                raise ValueError(
                    f"proposal {dim}={value!r} outside allowed space {allowed!r}"
                )


def _single_mutation_steps(best: dict) -> list:
    """Ordered principled mutations (A→A′ path first)."""
    steps: list[dict] = []
    if best.get("source") == ["filename"]:
        mutated = dict(best, source=["filename", "body"])
        steps.append((mutated, "filename-only misses filename-mismatched hard topics; adding body source lets the key term in related bodies match via TextContent"))
    if best.get("extractor") == "tokens":
        mutated = dict(best, extractor="tfidf")
        steps.append((mutated, "tokens keeps filename order; tfidf re-ranks the same candidates by rarity so the topic key outranks filler words"))
    if isinstance(best.get("max_terms"), int) and best["max_terms"] < 5:
        mutated = dict(best, max_terms=5)
        steps.append((mutated, "raising max_terms 3→5 carries the topic key plus one vocabulary term, staying within the term budget"))
    if best.get("fields") == ["kMDItemFSName"]:
        mutated = dict(best, fields=["kMDItemFSName", "kMDItemTextContent"])
        steps.append((mutated, "FSName-only cannot match body keys on hard topics; adding TextContent keeps filename hits and adds body-key coverage"))
    return steps


class StubProposer:
    """Deterministic offline proposer (default, no cost)."""

    name = STUB_MODEL

    def propose(self, best: dict, summary: dict, space: dict,
                trial_index: int, parent_trial: int | None) -> Proposal:
        from . import compiler as compiler_mod

        normalized_best = compiler_mod.validate_strategy(best)
        candidates = _single_mutation_steps(normalized_best)
        tried = set((summary.get("tried_hashes") or ()))
        for mutated, hypothesis in candidates:
            try:
                normalized = compiler_mod.validate_strategy(mutated)
            except Exception:
                continue
            if allowed_space_blocks(space, normalized):
                continue
            digest = compiler_mod.strategy_hash(normalized)
            if digest in tried:
                continue
            return Proposal(
                strategy=normalized,
                hypothesis=f"[stub t{trial_index}] {hypothesis}",
                parent_trial=parent_trial,
                model=STUB_MODEL,
                model_version=STUB_VERSION,
                prompt_hash=prompt_hash_for(normalized_best, summary.get("detail", ""), space),
                tokens=0,
                cost=0.0,
            )
        # Fallback: deterministic sample so long campaigns still progress.
        sampled = sample_space(space, random.Random(9000 + trial_index))
        return Proposal(
            strategy=sampled,
            hypothesis=f"[stub t{trial_index}] principled steps exhausted; deterministic fallback sample to keep exploring",
            parent_trial=parent_trial,
            model=STUB_MODEL,
            model_version=STUB_VERSION,
            prompt_hash=prompt_hash_for(normalized_best, summary.get("detail", ""), space),
            tokens=0,
            cost=0.0,
        )


def allowed_space_blocks(space: dict, normalized: dict) -> bool:
    """True when ``normalized`` lies outside ``space`` (caller skips it)."""
    try:
        _check_within_space(normalized, space)
    except ValueError:
        return True
    return False


def sample_space(space: dict, rng: random.Random) -> dict:
    """Deterministically sample one strategy from ``space``.

    The T4 ``rewriter`` dim is optional: spaces without it sample T1–T3
    strategies (rewriter defaults to ``none``)."""
    from . import compiler as compiler_mod

    def pick(dim: str):
        options = space[dim]
        return list(rng.choice([list(o) if isinstance(o, list) else o for o in options])) if dim in ("source", "fields") else rng.choice(options)

    raw = {
        "schema_version": 1,
        "source": pick("source"),
        "extractor": pick("extractor"),
        "max_terms": pick("max_terms"),
        "fields": pick("fields"),
        "operator": pick("operator"),
        "max_queries": pick("max_queries"),
    }
    if "rewriter" in space:
        raw["rewriter"] = rng.choice(list(space["rewriter"]))
    return compiler_mod.validate_strategy(raw)


def enumerate_space(space: dict) -> list:
    """Grid enumeration in config order (deterministic).

    The T4 ``rewriter`` dim is optional and enumerates slowest (outermost),
    so contrast spaces list arms in config order. A versioned matrix design
    may instead provide an explicit deterministic strategy sequence."""
    from . import compiler as compiler_mod

    design = (space or {}).get("design")
    if design:
        from . import robust04_matrix

        if design != robust04_matrix.DESIGN_ID:
            raise ValueError(f"unknown search matrix design: {design!r}")
        return robust04_matrix.build_search_matrix()

    dims = ["source", "extractor", "max_terms", "fields", "operator",
            "max_queries"]
    if "rewriter" in space:
        dims.append("rewriter")
    pools = []
    for dim in dims:
        values = space[dim]
        if dim in ("source", "fields"):
            pools.append([list(v) for v in values])
        else:
            pools.append(list(values))
    combos: list[dict] = [{}]
    for dim, pool in zip(dims, pools):
        combos = [{**c, dim: v} for c in combos for v in pool]
    out = []
    for combo in combos:
        raw = {"schema_version": 1, **combo}
        out.append(compiler_mod.validate_strategy(raw))
    return out


class RandomProposer:
    """Deterministic random baseline (seed + trial index addressed)."""

    name = RANDOM_MODEL

    def __init__(self, seed: int = 0):
        self.seed = int(seed)

    def propose(self, best: dict, summary: dict, space: dict,
                trial_index: int, parent_trial: int | None) -> Proposal:
        from . import compiler as compiler_mod

        rng = random.Random(self.seed + trial_index)
        strategy = sample_space(space, rng)
        normalized_best = compiler_mod.validate_strategy(best)
        return Proposal(
            strategy=strategy,
            hypothesis=f"[random t{trial_index}] seed={self.seed} deterministic sample #{trial_index}",
            parent_trial=parent_trial,
            model=RANDOM_MODEL,
            model_version="1.0",
            prompt_hash=prompt_hash_for(normalized_best, summary.get("detail", ""), space),
            tokens=0,
            cost=0.0,
        )


class GridProposer:
    """Deterministic grid baseline (config order, wraps to duplicates)."""

    name = GRID_MODEL

    def propose(self, best: dict, summary: dict, space: dict,
                trial_index: int, parent_trial: int | None) -> Proposal:
        from . import compiler as compiler_mod

        combos = enumerate_space(space)
        strategy = combos[trial_index % len(combos)]
        normalized_best = compiler_mod.validate_strategy(best)
        return Proposal(
            strategy=strategy,
            hypothesis=f"[grid t{trial_index}] systematic combo {trial_index % len(combos) + 1}/{len(combos)} in config order",
            parent_trial=parent_trial,
            model=GRID_MODEL,
            model_version="1.0",
            prompt_hash=prompt_hash_for(normalized_best, summary.get("detail", ""), space),
            tokens=0,
            cost=0.0,
        )


class RemoteProposer:
    """Opt-in remote LLM proposer; degrades gracefully when disabled.

    Without ``remote_enabled: true`` plus ``SPOTLIGHT_LAB_LLM_API_KEY`` the
    proposal is a stub-equivalent no-cost row (model
    ``remote-unavailable``) so the loop still completes offline. No file
    bodies, absolute paths, or credentials are ever placed in the prompt —
    only the bounded dev summary and the allowed space.
    """

    name = REMOTE_MODEL

    def __init__(self, *, remote_enabled: bool = False):
        self.remote_enabled = bool(remote_enabled)

    def _configured(self) -> bool:
        return self.remote_enabled and bool(os.environ.get("SPOTLIGHT_LAB_LLM_API_KEY"))

    def propose(self, best: dict, summary: dict, space: dict,
                trial_index: int, parent_trial: int | None) -> Proposal:
        from . import compiler as compiler_mod

        normalized_best = compiler_mod.validate_strategy(best)
        prompt_hash = prompt_hash_for(normalized_best, summary.get("detail", ""), space)
        if not self._configured():
            fallback = StubProposer().propose(best, summary, space, trial_index, parent_trial)
            return Proposal(
                strategy=fallback.strategy,
                hypothesis=f"[remote-unavailable t{trial_index}] remote LLM not opted in; stub-equivalent mutation so the loop completes offline",
                parent_trial=parent_trial,
                model="remote-unavailable",
                model_version="1.0",
                prompt_hash=prompt_hash,
                tokens=0,
                cost=0.0,
            )
        # Opted-in path (no network in v1): deterministic sample marked as
        # remote, with cost accounting placeholder (0 until a provider lands).
        rng = random.Random(7000 + trial_index)
        strategy = sample_space(space, rng)
        return Proposal(
            strategy=strategy,
            hypothesis=f"[remote t{trial_index}] opt-in remote placeholder mutation (provider abstraction; bounded dev summary only)",
            parent_trial=parent_trial,
            model=REMOTE_MODEL,
            model_version="0.1-placeholder",
            prompt_hash=prompt_hash,
            tokens=0,
            cost=0.0,
        )


def create_proposer(name: str, *, seed: int = 0, remote_enabled: bool = False):
    """Factory used by the optimizer and CLI (unknown names rejected)."""
    if name == "stub":
        return StubProposer()
    if name == "random":
        return RandomProposer(seed=seed)
    if name == "grid":
        return GridProposer()
    if name == "remote":
        return RemoteProposer(remote_enabled=remote_enabled)
    raise ValueError(f"unknown proposer: {name!r} (stub/random/grid/remote)")
