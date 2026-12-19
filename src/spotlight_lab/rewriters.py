"""Query-rewriting expansions: PRF-inspired + query2doc-inspired (T4-01).

Two expansion lineages run behind the strategy ``rewriter`` declaration
(architecture D18–D20), so switching lineages is a strategy-JSON change
with no per-experiment code rewrite:

- ``none``: identity (T1–T3 single-round behavior).
- ``prf``: PRF-inspired feedback expansion. After the base query's initial
  Spotlight round, terms are scored from the top-D accessible documents
  (self-excluded) as ``sum_d tf(w, d) * idf(w)`` and the top-E novel terms
  are appended. This is RM3-inspired accessible-document scoring only —
  no equivalence with any particular RM3 implementation is claimed, and no
  such claim appears in code, ledger, or reports (enforced by
  ``tests/test_rewriters.py::test_no_exact_rm3_claim``).
- ``q2d-distill`` / ``q2d-naive``: query2doc-inspired pseudo-document
  expansion. A pseudo-document is generated per source document, then
  either distilled to Spotlight-compatible terms (shared indexable filter
  + rarity ranking) or naively concatenated (first-E raw distinct tokens,
  unfiltered) so the distillation step's value is measured, not assumed.
  Pseudo-document *text* is never persisted — only derived terms and a
  content hash reach the ledger (privacy: no bodies in rows).

Pseudo-document providers follow the T3 proposer thinking (D17/D20): the
default ``stub`` is deterministic, offline, and cost-free; ``remote`` is
explicit opt-in (flag + ``SPOTLIGHT_LAB_LLM_API_KEY``) and raises
:exc:`LLMUnavailableError` when unavailable or when no provider client is
implemented, so the optimizer records a skip (``discarded`` /
``llm-unavailable-skip``) and completes the deterministic arms instead of
crashing. Real-LLM effects are therefore reported as unmeasured, never
as zero.

Standard library only.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from . import features as features_mod

REWRITER_NONE = "none"
REWRITER_PRF = "prf"
REWRITER_Q2D_DISTILL = "q2d-distill"
REWRITER_Q2D_NAIVE = "q2d-naive"
REWRITER_THINKQE = "thinkqe"

# Deterministic iterative-expansion bounds (T5 / issue #9). The accumulated
# term vector never exceeds the compiler term limit (32); per-round terms are
# additionally bounded by ``expansion_terms * expansion_count``.
TOTAL_TERM_CAP = 32

STUB_PSEUDODOC_MODEL = "stub-q2d"
STUB_PSEUDODOC_VERSION = "1.0"
REMOTE_PSEUDODOC_MODEL = "remote-q2d"

Q2D_ENV_KEY = "SPOTLIGHT_LAB_LLM_API_KEY"

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?。！？])\s+")


class LLMUnavailableError(RuntimeError):
    """Raised when a pseudo-document cannot be produced without a real LLM.

    The optimizer maps this to a ``discarded`` skip row (never ``crashed``),
    so LLM-gated arms skip cleanly on LLM-disabled machines while the
    deterministic arms complete.
    """


def score_novel_terms(excluded_terms: list[str],
                      feedback_bodies: list[str],
                      idf: dict,
                      n_terms: int) -> list[str]:
    """Score novel terms from feedback bodies (RM3-inspired, not exact RM3).

    Shared scoring rule for ``prf`` and the ThinkQE-inspired iterative
    expansion: each candidate ``w`` (shared indexable rule, excluding every
    term in ``excluded_terms``) scores ``sum_d tf(w, d) * idf(w)``; ties keep
    first-seen order. Returns at most ``n_terms`` terms, ``[]`` when no
    feedback evidence carries a novel term. Deterministic, dependency-free.
    """
    base = set(excluded_terms or ())
    counts: dict = {}
    first_seen: dict = {}
    order = 0
    for body in feedback_bodies or ():
        for tok in features_mod._ordered_tokens(body):
            if tok in base:
                continue
            if not features_mod._filter_token(tok):
                continue
            counts[tok] = counts.get(tok, 0) + 1
            if tok not in first_seen:
                first_seen[tok] = order
                order += 1
    if not counts:
        return []
    idf_map = dict(idf or {})
    scored = [(-counts[tok] * idf_map.get(tok, 0.0), first_seen[tok], tok)
              for tok in counts]
    scored.sort()
    return [tok for _, _, tok in scored[:max(0, int(n_terms))]]


def prf_expansion_terms(base_terms: list[str],
                        feedback_bodies: list[str],
                        idf: dict,
                        n_terms: int) -> list[str]:
    """PRF-inspired expansion terms (delegates to shared scoring).

    ``feedback_bodies`` are the top-D accessible documents in observed
    initial-round order (uniform document weight — rank weighting is
    deliberately *not* claimed to match any RM3 variant). Novel terms are
    scored by :func:`score_novel_terms` with ``base_terms`` excluded.
    """
    return score_novel_terms(base_terms, feedback_bodies, idf, n_terms)


def compose_query_terms(base_terms: list[str], accumulated_terms: list[str],
                        *, keep_base: bool = True,
                        limit: int = TOTAL_TERM_CAP) -> list[str]:
    """Base terms (optionally) + accumulated expansion terms, deduped.

    Order is base-first then accumulation order; the result is bounded by
    ``min(limit, TOTAL_TERM_CAP)``. ``keep_base=False`` produces an
    expanded-only vector (empty until an expansion exists).
    """
    out: list[str] = list(base_terms) if keep_base else []
    for term in accumulated_terms or ():
        if term not in out:
            out.append(term)
    return out[:max(0, min(int(limit), TOTAL_TERM_CAP))]


def split_expansion_variants(candidates: list[str], expansion_terms: int,
                             expansion_count: int) -> list[list[str]]:
    """Split ranked novel candidates into deterministic per-round variants.

    Variant ``j`` gets the ``j``-th slice of ``expansion_terms`` from the
    ranked candidate list (top-E first). Empty slices are dropped, so fewer
    than ``expansion_count`` variants may be returned.
    """
    width = max(1, int(expansion_terms))
    count = max(1, int(expansion_count))
    variants: list[list[str]] = []
    for index in range(count):
        chunk = list(candidates[index * width:(index + 1) * width])
        if chunk:
            variants.append(chunk)
    return variants


def flatten_variants(variants: list[list[str]]) -> list[str]:
    """Ordered dedup union of expansion variants."""
    out: list[str] = []
    for chunk in variants or ():
        for term in chunk:
            if term not in out:
                out.append(term)
    return out


def update_accumulated(accumulated: list[str], new_terms: list[str], *,
                       accumulate: bool, capacity: int) -> list[str]:
    """Accumulate (or replace) expansion terms within the term capacity."""
    out: list[str] = list(accumulated) if accumulate else []
    for term in new_terms or ():
        if term not in out:
            out.append(term)
    return out[:max(0, int(capacity))]


def select_feedback_docs(ranking: list[str], *, source: str,
                         corpus_texts: dict, used_docs: list[str],
                         feedback_docs: int,
                         redundancy_filter: bool) -> list[str]:
    """Pick up to D accessible feedback documents from a ranking.

    The source itself is always excluded. When ``redundancy_filter`` is
    enabled, documents used in earlier rounds (``used_docs``) are excluded
    too; a document is still returned at most once within a round.
    """
    used = set(used_docs or ())
    selected: list[str] = []
    for rel in ranking or ():
        if rel == source or rel in selected:
            continue
        if redundancy_filter and rel in used:
            continue
        if rel not in (corpus_texts or {}):
            continue
        selected.append(rel)
        if len(selected) >= max(0, int(feedback_docs)):
            break
    return selected


def stub_pseudodoc(source_filename: str, source_body: str, *,
                   max_body_terms: int = 12,
                   max_sentences: int = 1) -> str:
    """Deterministic stub pseudo-document (NOT an LLM output).

    Built locally from the source filename stem + body vocabulary + the
    body's first sentence(s), so the offline path exercises the full
    distill-vs-naive machinery with zero tokens and zero cost. The
    ``query2doc-stub`` marker makes stub provenance unmistakable wherever
    the text is (transiently) handled; the text itself is never persisted.
    CJK runs pass through, so Japanese topics expand with Japanese terms.
    """
    stem = Path(source_filename).stem
    stem_terms = features_mod.filename_candidates(source_filename)
    body_terms = features_mod.body_candidates(source_body or "")[:max_body_terms]
    sentences = [s.strip() for s in _SENTENCE_SPLIT.split((source_body or "").strip())
                 if s.strip()][:max(0, int(max_sentences))]
    related = " ".join([t for t in stem_terms + body_terms if t])
    context = " ".join(sentences)
    return (f"query2doc-stub expansion context for {stem}. "
            f"related terms: {related}. "
            f"{context}".strip())


def pseudodoc_digest(pseudodoc: str) -> str:
    """Short content hash of a pseudo-document (what the ledger stores)."""
    return hashlib.sha256((pseudodoc or "").encode("utf-8")).hexdigest()[:16]


def distill_terms(pseudodoc: str, idf: dict, n_terms: int) -> list[str]:
    """Distill pseudo-document tokens to Spotlight-compatible terms.

    Shared indexable filter, then rarity ranking by
    ``log(1+tf-in-pseudo) * idf`` with first-seen tie-breaks. This is the
    adaptation related-work §3 calls for: Spotlight has no dense input, so
    pseudo text must be reduced to query terms instead of concatenated.
    Overlap with base terms is allowed (final assembly dedups); novelty is
    a PRF-side concern, not a distillation one.
    """
    ordered = features_mod._ordered_tokens(pseudodoc or "")
    candidates = features_mod.indexable_terms(ordered)
    counts: dict = {}
    for tok in ordered:
        if tok in candidates:
            counts[tok] = counts.get(tok, 0) + 1
    ranked = features_mod.rank_by_rarity(candidates, counts, idf or {})
    return ranked[:max(0, int(n_terms))]


def naive_terms(pseudodoc: str, n_terms: int) -> list[str]:
    """Naive concatenation baseline: first-E raw distinct tokens, unfiltered.

    Stopwords, single letters, and filler words are kept on purpose — this
    arm measures what distillation removes, so the distill-vs-naive delta
    is evidence rather than assertion.
    """
    out: list[str] = []
    for tok in features_mod._ordered_tokens(pseudodoc or ""):
        if tok not in out:
            out.append(tok)
        if len(out) >= max(0, int(n_terms)):
            break
    return out


class StubPseudoDocProvider:
    """Deterministic offline pseudo-documents (default, no cost)."""

    name = "stub"
    model = STUB_PSEUDODOC_MODEL
    model_version = STUB_PSEUDODOC_VERSION

    def generate(self, source_filename: str, source_body: str) -> dict:
        text = stub_pseudodoc(source_filename, source_body)
        return {"text": text, "digest": pseudodoc_digest(text),
                "model": self.model, "model_version": self.model_version,
                "tokens": 0, "cost": 0.0}


class RemotePseudoDocProvider:
    """Opt-in remote LLM pseudo-documents; skips cleanly when unusable.

    Requires both ``remote_enabled`` (explicit CLI opt-in) and the API key
environment variable named in ``--help``. Without them — or (as in v1)
    without an implemented provider client — :meth:`generate` raises
    :exc:`LLMUnavailableError` so the campaign skips the arm with a reason
    instead of crashing or fabricating LLM output. No file bodies, absolute
    paths, or credentials are ever placed in a remote prompt (program.md
    §3.3); the v1 client is intentionally absent until a no-body prompt
    design lands (T5 residual).
    """

    name = "remote"
    model = REMOTE_PSEUDODOC_MODEL
    model_version = "0.1-unimplemented"

    def __init__(self, *, remote_enabled: bool = False):
        self.remote_enabled = bool(remote_enabled)

    def _opted_in(self) -> bool:
        return self.remote_enabled and bool(os.environ.get(Q2D_ENV_KEY))

    def generate(self, source_filename: str, source_body: str) -> dict:
        # NOTE: reason strings reach the ledger, whose privacy scan rejects
        # credential-key spellings — so the env var name itself is never
        # spelled out here (the CLI --help names it for operators).
        if not self._opted_in():
            raise LLMUnavailableError(
                "remote LLM not opted in (needs --remote-enabled plus the "
                "API key env var); LLM-gated expansion skips offline"
            )
        raise LLMUnavailableError(
            "remote pseudo-document client not implemented in v1 "
            "(no-body prompt design pending); real-LLM effect unmeasured"
        )


def create_pseudodoc_provider(name: str, *, remote_enabled: bool = False):
    """Factory for pseudo-document providers (unknown names rejected)."""
    if name == "stub":
        return StubPseudoDocProvider()
    if name == "remote":
        return RemotePseudoDocProvider(remote_enabled=remote_enabled)
    raise ValueError(f"unknown pseudo-doc provider: {name!r} (stub/remote)"
                     )