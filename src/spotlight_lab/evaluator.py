"""Fixed deterministic evaluator (T2-02, architecture D5 / evaluation E1-E6).

Given candidate rankings + frozen qrels, compute Hit@1/10/100, Recall@K,
MRR@K, nDCG@K, Judged@K, latency and cost deterministically, and return
disqualification / exclusion verdicts with reasons for budget overruns,
insufficient coverage, or snapshot mismatches.

Metric computation delegates to ``ir_measures`` when importable
(``uv sync --extra eval``); otherwise a standard-library fallback with
identical definitions is used. The manifest records which engine produced
each result. ``rel`` thresholds are applied by binarizing qrels *before*
delegation (grade >= threshold -> 1 else 0), so the delegated measures run
on binary relevance with their defaults and the manifest semantics stay
explicit regardless of the ``ir_measures`` version.

Unjudged policy (evaluation E5, ``report-only``): unjudged documents are
never labelled non-relevant in outputs. Metrics follow the standard
convention (unjudged contribute zero gain, as ``ir_measures`` computes),
but every topic reports Judged@K and campaigns with low judgment coverage
carry a discount warning. Input qrels are never mutated.

Pure computation only: this module performs no file I/O (no ``open``,
no writes). Runners and reporters own persistence. A boundary test asserts
this property so the agent loop cannot smuggle label writes through here.

Standard library only (``ir_measures`` is an optional, lazily imported
delegate).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

DEFAULT_K = 100
DEFAULT_REL_THRESHOLD = 1
HIT_CUTOFFS = (1, 10, 100)

# Fixed fusion/dedup rule id. ``concat-dedup-first``: concatenate per-query
# rankings in query order, keep each document's first occurrence, then
# exclude the source document, then truncate to K. Frozen per campaign.
FUSION_CONCAT_DEDUP_FIRST = "concat-dedup-first"

# Declared unjudged policy id (evaluation E5).
UNJUDGED_REPORT_ONLY = "report-only"

# Campaign-level precondition failures.
REASON_SNAPSHOT_MISMATCH = "snapshot-mismatch"
REASON_COVERAGE_INSUFFICIENT = "coverage-insufficient"
# Per-topic gating failures.
REASON_BUDGET_EXCEEDED = "budget-exceeded"
REASON_NO_RELEVANT = "no-relevant"
REASON_MISSING_QRELS = "missing-qrels"

STATUS_SCORED = "scored"
STATUS_EXCLUDED = "excluded"
STATUS_DISQUALIFIED = "disqualified"


@dataclass(frozen=True)
class TopicInput:
    """One topic's retrieval outcome (immutable)."""

    topic_id: str
    ranking: tuple = ()  # observed order, unique doc ids expected
    source_doc: str = ""
    latency_s: float = 0.0
    cost: float = 0.0
    num_queries: int = 1


@dataclass(frozen=True)
class CampaignInput:
    """Evaluator input for one baseline on one split (immutable)."""

    topics: tuple = ()  # tuple[TopicInput, ...]
    # {topic_id: {doc_id: grade}}; grades are ints (binary or graded).
    qrels: dict = field(default_factory=dict)
    corpus_snapshot: str = ""
    coverage: float = 1.0


@dataclass(frozen=True)
class ManifestConfig:
    """Frozen campaign settings the evaluator enforces."""

    k: int = DEFAULT_K
    rel_threshold: int = DEFAULT_REL_THRESHOLD
    max_queries_per_topic: int = 1
    query_timeout_s: float = 30.0
    max_cost_per_topic: float = 0.0
    required_coverage: float = 1.0
    expected_snapshot: str = ""
    fusion: str = FUSION_CONCAT_DEDUP_FIRST
    unjudged_policy: str = UNJUDGED_REPORT_ONLY


def metric_engine_info() -> dict:
    """Report which metric engine is available (recorded in results)."""
    try:
        import ir_measures  # type: ignore[import-not-found]
    except ImportError:
        return {"engine": "stdlib-fallback", "version": None}
    return {
        "engine": "ir_measures",
        "version": getattr(ir_measures, "__version__", "unknown"),
    }


def fuse_rankings(rankings: list, rule: str = FUSION_CONCAT_DEDUP_FIRST) -> list:
    """Apply the fixed fusion/dedup rule to per-query rankings."""
    if rule != FUSION_CONCAT_DEDUP_FIRST:
        raise ValueError(f"unknown fusion rule: {rule!r}")
    fused: list = []
    seen: set = set()
    for ranking in rankings:
        for doc_id in ranking or ():
            if doc_id not in seen:
                seen.add(doc_id)
                fused.append(doc_id)
    return fused


def prepare_ranking(
    raw_rankings,
    source_doc: str,
    k: int,
    rule: str = FUSION_CONCAT_DEDUP_FIRST,
) -> dict:
    """Fuse, dedup, self-exclude, then truncate to K.

    ``raw_rankings`` is either one ranking list or a list of per-query
    ranking lists (a single list of str is treated as one query). The
    source document never consumes budget: it is removed before truncation.
    Returns the final ranking plus diagnostics (never the labels).
    """
    if raw_rankings and all(isinstance(d, str) for d in raw_rankings):
        per_query = [list(raw_rankings)]
        multi = False
    else:
        per_query = [list(r or ()) for r in (raw_rankings or ())]
        multi = True
    flat = [d for r in per_query for d in r]
    self_hits = sum(1 for d in flat if d == source_doc) if source_doc else 0
    fused = fuse_rankings(per_query, rule)
    without_self = [d for d in fused if d != source_doc]
    truncated = without_self[:k] if k >= 0 else []
    return {
        "ranking": truncated,
        "self_hits_raw": self_hits,
        "self_excluded": bool(self_hits),
        "dedup_removed": len(flat) - len(fused),
        "truncated": len(without_self) > len(truncated),
        "num_queries": len(per_query) if multi else 1,
    }


def binarize_qrels(qrels: dict, rel_threshold: int) -> dict:
    """Map grades to {0, 1}; returns a new dict, inputs untouched."""
    return {
        topic: {doc: (1 if grade >= rel_threshold else 0)
                for doc, grade in docs.items()}
        for topic, docs in (qrels or {}).items()
    }


def _dcg(gains: list) -> float:
    return sum(g / math.log2(i + 2) for i, g in enumerate(gains))


def score_ranking_stdlib(
    ranking: list,
    judged: dict,
    relevant: set,
    k: int,
    hit_cutoffs=HIT_CUTOFFS,
) -> dict:
    """Score one truncated ranking with the fallback definitions.

    ``judged`` maps doc_id -> grade (any grade counts as judged).
    ``relevant`` is the set of doc ids with binarized grade 1.
    Matches ``ir_measures`` defaults on binary relevance:
    Success@k / R@k / RR@k / nDCG@k (linear gains) / Judged@k, where
    Judged@k divides by the number retrieved in top-K (0.0 when empty).
    """
    top = list(ranking or ())[:k] if k >= 0 else []
    n_rel = len(relevant)
    hits = [d for d in top if d in relevant]
    metrics = {}
    for cutoff in hit_cutoffs:
        metrics[f"Hit@{cutoff}"] = (
            1.0 if any(d in relevant for d in top[:cutoff]) else 0.0
        )
    metrics[f"Recall@{k}"] = (len(hits) / n_rel) if n_rel else 0.0
    first = next((i for i, d in enumerate(top) if d in relevant), None)
    metrics[f"MRR@{k}"] = (1.0 / (first + 1)) if first is not None else 0.0
    gains = [1 if d in relevant else 0 for d in top]
    ideal = [1] * min(n_rel, k if k >= 0 else 0)
    ideal_dcg = _dcg(ideal)
    metrics[f"nDCG@{k}"] = (_dcg(gains) / ideal_dcg) if ideal_dcg else 0.0
    judged_in_top = sum(1 for d in top if d in judged)
    metrics[f"Judged@{k}"] = (judged_in_top / len(top)) if top else 0.0
    metrics["num_retrieved"] = float(len(top))
    metrics["num_relevant"] = float(n_rel)
    return metrics


def _as_scored_docs(topic_id: str, ranking: list) -> list:
    from ir_measures import ScoredDoc  # lazy: optional delegate

    return [ScoredDoc(topic_id, doc, float(len(ranking) - i))
            for i, doc in enumerate(ranking)]


def score_ranking_ir_measures(
    topic_id: str,
    ranking: list,
    qrels_binary: dict,
    judged_doc_ids: set,
    k: int,
    hit_cutoffs=HIT_CUTOFFS,
) -> dict:
    """Score one topic by delegating to ``ir_measures``.

    ``qrels_binary`` is {topic_id: {doc_id: 0/1}} after thresholding;
    ``judged_doc_ids`` comes from the *unthresholded* qrels so explicit
    grade-0 judgments still count as judged. Raises ImportError when the
    delegate is unavailable (callers fall back to stdlib).
    """
    import ir_measures  # lazy: optional delegate

    top = list(ranking or ())[:k] if k >= 0 else []
    measures = ([ir_measures.Success@c for c in hit_cutoffs]
                + [ir_measures.R@k, ir_measures.RR@k, ir_measures.nDCG@k])
    qrel_objs = [ir_measures.Qrel(topic_id, doc, grade)
                 for doc, grade in qrels_binary.get(topic_id, {}).items()]
    run_objs = _as_scored_docs(topic_id, top)
    # NB: delegated Judged@k counts qrels membership after binarization,
    # which drops explicit grade-0 entries. Recompute judged coverage here
    # from the unthresholded set so grade-0 judgments count as judged.
    per_measure: dict = {}
    for metric in ir_measures.iter_calc(measures, qrel_objs, run_objs):
        per_measure[str(metric.measure)] = float(metric.value)

    def get(name: str) -> float:
        return float(per_measure.get(name, 0.0))

    metrics = {}
    for cutoff in hit_cutoffs:
        metrics[f"Hit@{cutoff}"] = get(f"Success@{cutoff}")
    metrics[f"Recall@{k}"] = get(f"R@{k}")
    metrics[f"MRR@{k}"] = get(f"RR@{k}")
    metrics[f"nDCG@{k}"] = get(f"nDCG@{k}")
    judged_in_top = sum(1 for d in top if d in judged_doc_ids)
    metrics[f"Judged@{k}"] = (judged_in_top / len(top)) if top else 0.0
    metrics["num_retrieved"] = float(len(top))
    metrics["num_relevant"] = float(
        sum(1 for g in qrels_binary.get(topic_id, {}).values() if g))
    return metrics


def _gate_topic(topic: TopicInput, manifest: ManifestConfig) -> tuple:
    """Return (status, reason) for budget gating of one topic."""
    if topic.num_queries > manifest.max_queries_per_topic:
        return (STATUS_DISQUALIFIED,
                f"{REASON_BUDGET_EXCEEDED}:queries "
                f"{topic.num_queries}>{manifest.max_queries_per_topic}")
    if topic.latency_s > manifest.query_timeout_s:
        return (STATUS_DISQUALIFIED,
                f"{REASON_BUDGET_EXCEEDED}:latency "
                f"{topic.latency_s:.3f}s>{manifest.query_timeout_s}s")
    if topic.cost > manifest.max_cost_per_topic:
        return (STATUS_DISQUALIFIED,
                f"{REASON_BUDGET_EXCEEDED}:cost "
                f"{topic.cost}>{manifest.max_cost_per_topic}")
    return (STATUS_SCORED, "")


def _percentile(values: list, pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * (pct / 100.0)
    low = int(rank)
    frac = rank - low
    if low + 1 >= len(ordered):
        return ordered[-1]
    return ordered[low] + (ordered[low + 1] - ordered[low]) * frac


def evaluate_campaign(
    campaign: CampaignInput,
    manifest: ManifestConfig,
    *,
    use_ir_measures: bool | None = None,
    hit_cutoffs=HIT_CUTOFFS,
) -> dict:
    """Score one baseline on one split; gate, then aggregate.

    Returns a JSON-serializable dict with per-topic rows (status, reason,
    metrics, latency, cost) and campaign aggregates (macro means over
    scored topics, exclusion accounting, latency percentiles, engine).
    ``use_ir_measures`` forces the engine (None = auto-detect). Inputs
    are never mutated.
    """
    k = manifest.k
    if use_ir_measures is None:
        try:
            import ir_measures  # noqa: F401  # type: ignore[import-not-found]
            use_ir_measures = True
        except ImportError:
            use_ir_measures = False
    engine = metric_engine_info() if use_ir_measures else {
        "engine": "stdlib-fallback", "version": None}
    if use_ir_measures and engine["engine"] != "ir_measures":
        raise ImportError("ir_measures was requested but is not importable")
    qrels_binary = binarize_qrels(campaign.qrels, manifest.rel_threshold)
    campaign_blocked: tuple | None = None
    if (manifest.expected_snapshot
            and campaign.corpus_snapshot != manifest.expected_snapshot):
        campaign_blocked = (
            STATUS_EXCLUDED,
            f"{REASON_SNAPSHOT_MISMATCH}: expected "
            f"{manifest.expected_snapshot!r} got "
            f"{campaign.corpus_snapshot!r}")
    elif campaign.coverage < manifest.required_coverage:
        campaign_blocked = (
            STATUS_EXCLUDED,
            f"{REASON_COVERAGE_INSUFFICIENT}: "
            f"{campaign.coverage:.4f}<{manifest.required_coverage}")
    rows: list = []
    for topic in campaign.topics:
        prepared = prepare_ranking(
            list(topic.ranking), topic.source_doc, k, manifest.fusion)
        final = prepared["ranking"]
        if campaign_blocked is not None:
            status, reason = campaign_blocked
            metrics: dict = {}
        else:
            status, reason = _gate_topic(topic, manifest)
            metrics = {}
            if status == STATUS_SCORED:
                if topic.topic_id not in campaign.qrels:
                    status, reason = STATUS_EXCLUDED, REASON_MISSING_QRELS
                elif not any(g >= manifest.rel_threshold for g in
                             campaign.qrels[topic.topic_id].values()):
                    status, reason = STATUS_EXCLUDED, REASON_NO_RELEVANT
        if status == STATUS_SCORED:
            judged_ids = set(campaign.qrels[topic.topic_id])
            relevant = {d for d, g in qrels_binary[topic.topic_id].items()
                        if g}
            if use_ir_measures:
                metrics = score_ranking_ir_measures(
                    topic.topic_id, final, qrels_binary, judged_ids,
                    k, hit_cutoffs)
            else:
                metrics = score_ranking_stdlib(
                    final, campaign.qrels[topic.topic_id], relevant,
                    k, hit_cutoffs)
        rows.append({
            "topic_id": topic.topic_id,
            "status": status,
            "reason": reason,
            "metrics": metrics,
            "latency_s": topic.latency_s,
            "cost": topic.cost,
            "num_queries": topic.num_queries,
            "num_retrieved": len(final),
            "empty": not final,
            "self_excluded": prepared["self_excluded"],
        })
    scored = [r for r in rows if r["status"] == STATUS_SCORED]
    metric_keys = ([f"Hit@{c}" for c in hit_cutoffs]
                   + [f"Recall@{k}", f"MRR@{k}", f"nDCG@{k}",
                      f"Judged@{k}"])
    aggregate = {}
    for key in metric_keys:
        vals = [r["metrics"][key] for r in scored]
        aggregate[key] = (sum(vals) / len(vals)) if vals else 0.0
    latencies = [r["latency_s"] for r in scored]
    total = len(rows)
    n_out = total - len(scored)
    by_reason: dict = {}
    for r in rows:
        if r["status"] != STATUS_SCORED:
            by_reason[r["reason"]] = by_reason.get(r["reason"], 0) + 1
    return {
        "k": k,
        "rel_threshold": manifest.rel_threshold,
        "fusion": manifest.fusion,
        "unjudged_policy": manifest.unjudged_policy,
        "metric_engine": engine,
        "n_topics": total,
        "n_scored": len(scored),
        "n_excluded_or_disqualified": n_out,
        "exclusion_rate": (n_out / total) if total else 0.0,
        "exclusions_by_reason": by_reason,
        "aggregate": aggregate,
        "empty_result_rate": ((sum(1 for r in scored if r["empty"])
                                 / len(scored)) if scored else 0.0),
        "latency_s": {
            "p50": _percentile(latencies, 50),
            "p95": _percentile(latencies, 95),
            "mean": ((sum(latencies) / len(latencies))
                       if latencies else 0.0),
        },
        "cost_total": sum(r["cost"] for r in scored),
        "topics": rows,
    }


def compare_for_selection(a: dict, b: dict, k: int) -> int:
    """Tie-break order for dev selection: Hit@K, then MRR@K, then latency.

    Returns 1 if ``a`` is better, -1 if ``b`` is better, 0 if tied.
    Operates on campaign ``aggregate`` dicts plus ``latency_s`` summaries.
    """
    for key in (f"Hit@{k}", f"MRR@{k}"):
        va, vb = a["aggregate"][key], b["aggregate"][key]
        if va != vb:
            return 1 if va > vb else -1
    la, lb = a["latency_s"]["mean"], b["latency_s"]["mean"]
    if la != lb:
        return 1 if la < lb else -1
    return 0