"""T4-01 contrast tables: PRF-inspired vs query2doc-inspired (distill/naive).

Reads a frozen optimize ``ledger.jsonl`` (dev only) plus the dev qrels and
writes ``contrast.json`` / ``contrast.md``: per-arm aggregates under the
same budget and metrics, the distill-vs-naive delta, the Japanese-fixture
diffs (RQ4 seed; dev topics with ``lang == 'ja'``), skipped LLM arms, and
the G4 headroom inputs. Pure reporting: no retrieval, no sealed labels,
no strategy mutation. Auto-invoked by the optimizer when the campaign
search space carries the ``rewriter`` dim; also importable for offline
regeneration.

Standard library only.
"""

from __future__ import annotations

import json
from pathlib import Path

HIT_KEY = "Hit@100"
MRR_KEY = "MRR@100"


def _per_topic_hits(outputs_ref: dict, relevant: dict) -> dict:
    """Hit@100 per topic from stored (self-excluded, truncated) rankings."""
    out = {}
    for topic, ref in (outputs_ref or {}).items():
        rel = set((relevant.get(topic) or {}))
        ranking = (ref or {}).get("ranking", [])
        out[topic] = 1.0 if any(doc in rel for doc in ranking[:100]) else 0.0
    return out


def summarize_arms(rows: list, dev_qrels: dict, k: int = 100) -> dict:
    """Group scored ledger rows by ``rewriter`` arm (trial order kept)."""
    relevant = {tid: dict(info.get("relevant", {}))
                for tid, info in (dev_qrels or {}).items()}
    arms = []
    for row in rows or ():
        if row.get("decision") not in ("accepted", "rejected"):
            continue
        strategy = row.get("strategy", {}) or {}
        expansion = row.get("expansion", {}) or {}
        per_topic_queries = {t: (expansion.get(t) or {}).get("num_queries", 1)
                             for t in (dev_qrels or {})}
        arms.append({
            "trial_id": row.get("trial_id"),
            "rewriter": strategy.get("rewriter", "none"),
            "rewriter_params": strategy.get("rewriter_params", {}),
            "strategy_hash": row.get("strategy_hash"),
            "decision": row.get("decision"),
            "model": row.get("model"),
            "aggregate": ((row.get("metrics") or {}).get("aggregate", {})),
            "latency_s": row.get("latency_s", {}),
            "cost": float(row.get("cost", 0.0)),
            "num_queries_per_topic": per_topic_queries,
            "max_queries_per_topic": max(per_topic_queries.values()) if per_topic_queries else 0,
            "per_topic_hit@100": _per_topic_hits(row.get("outputs_ref", {}), relevant),
        })
    return {"k": k, "arms": arms}


def japanese_diffs(rows: list, dev_qrels: dict) -> list:
    """Dev Japanese topics whose expansion diagnostics differ from trial 0.

    A diff entry records changed final terms / queries / per-topic hits —
    the RQ4 seed T4-01 requires (at least one entry). Compares against the
    anchor (first row, trial 0) using recorded ``expansion`` + ``queries``.
    """
    ja_topics = [tid for tid, info in (dev_qrels or {}).items()
                 if info.get("lang") == "ja"]
    if not rows:
        return []
    anchor = rows[0]
    anchor_exp = anchor.get("expansion", {}) or {}
    anchor_q = anchor.get("queries", {}) or {}
    diffs = []
    for row in rows[1:]:
        if row.get("decision") not in ("accepted", "rejected"):
            continue
        expansion = row.get("expansion", {}) or {}
        queries = row.get("queries", {}) or {}
        for tid in ja_topics:
            a_terms = ((anchor_exp.get(tid) or {}).get("final_terms")
                       or (anchor_exp.get(tid) or {}).get("base_terms"))
            b_terms = ((expansion.get(tid) or {}).get("final_terms")
                       or (expansion.get(tid) or {}).get("base_terms"))
            a_q = anchor_q.get(tid, [])
            b_q = queries.get(tid, [])
            changed = (a_terms != b_terms) or (a_q != b_q)
            diffs.append({
                "topic": tid,
                "trial_id": row.get("trial_id"),
                "rewriter": (row.get("strategy", {}) or {}).get("rewriter", "none"),
                "changed": bool(changed),
                "anchor_final_terms": a_terms,
                "arm_final_terms": b_terms,
            })
    return diffs


def skipped_llm_arms(rows: list) -> list:
    """Discarded rows whose reason is an LLM-unavailable skip."""
    out = []
    for row in rows or ():
        reason = str(row.get("failure_reason", ""))
        if row.get("decision") == "discarded" and "llm-unavailable-skip" in reason:
            out.append({
                "trial_id": row.get("trial_id"),
                "rewriter": (row.get("strategy", {}) or {}).get("rewriter", "none"),
                "reason": reason,
            })
    return out


def build_contrast(rows: list, dev_qrels: dict, *, k: int = 100) -> dict:
    """Assemble the full contrast payload (JSON-serializable)."""
    summary = summarize_arms(rows, dev_qrels, k)
    diffs = japanese_diffs([r for r in rows or ()
                            if r.get("decision") in ("accepted", "rejected")]
                           or list(rows or ()), dev_qrels)
    skips = skipped_llm_arms(rows)
    arms = summary["arms"]
    anchor_hit = (arms[0]["aggregate"].get(HIT_KEY) if arms else None)
    saturated = bool(arms) and all(a["aggregate"].get(HIT_KEY) == 1.0
                                   for a in arms)
    distill = next((a for a in arms if a["rewriter"] == "q2d-distill"), None)
    naive = next((a for a in arms if a["rewriter"] == "q2d-naive"), None)
    distill_delta = None
    if distill and naive:
        distill_delta = {
            key: (distill["aggregate"].get(key), naive["aggregate"].get(key))
            for key in (HIT_KEY, MRR_KEY, f"Recall@{k}", f"nDCG@{k}",
                        f"Judged@{k}")
        }
    return {
        "k": k,
        "n_arms_scored": len(arms),
        "arms": arms,
        "anchor_hit@100": anchor_hit,
        "all_saturated_hit@100": saturated,
        "distill_vs_naive": distill_delta,
        "japanese_diffs": diffs,
        "japanese_diff_count": sum(1 for d in diffs if d["changed"]),
        "skipped_llm_arms": skips,
    }


def render_markdown(contrast: dict, *, campaign: str = "") -> str:
    """Render the human-readable contrast table."""
    k = contrast.get("k", 100)
    lines = [f"# T4-01 contrast: PRF-inspired vs query2doc-inspired{campaign and f' ({campaign})' or ''}",
             "",
             "Same budget ceiling, same dev topics, same metrics. "
             "PRF-inspired scoring is RM3-inspired accessible-document scoring only; "
             "exact RM3 equivalence is not claimed.",
             "",
             "## Arms (dev, deterministic selection order = trial order)",
             "",
             f"| trial | rewriter | decision | Hit@{k} | MRR@{k} | Recall@{k} | nDCG@{k} | mean_lat_s | max_q/topic | cost | hash |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for arm in contrast.get("arms", []):
        agg = arm.get("aggregate", {})
        lat = arm.get("latency_s", {}) or {}

        def fmt(value):
            return f"{value:.4f}" if isinstance(value, float) else str(value)
        lines.append(
            f"| {arm.get('trial_id')} | {arm.get('rewriter')} | {arm.get('decision')} | "
            f"{fmt(agg.get(f'Hit@{k}'))} | {fmt(agg.get(f'MRR@{k}'))} | "
            f"{fmt(agg.get(f'Recall@{k}'))} | {fmt(agg.get(f'nDCG@{k}'))} | "
            f"{fmt(lat.get('mean'))} | {arm.get('max_queries_per_topic')} | "
            f"{arm.get('cost')} | `{arm.get('strategy_hash')}` |")
    lines += ["", "## Distill vs naive (query2doc-inspired)", ""]
    delta = contrast.get("distill_vs_naive")
    if delta:
        lines.append("| metric | q2d-distill | q2d-naive |")
        lines.append("| --- | --- | --- |")
        for metric, (distilled, naive) in delta.items():
            lines.append(f"| {metric} | {distilled} | {naive} |")
    else:
        lines.append("q2d-distill / q2d-naive pair not both scored (see skipped arms).")
    lines += ["", "## Japanese-fixture diffs (RQ4 seed, dev only)", ""]
    diffs = contrast.get("japanese_diffs", [])
    changed = [d for d in diffs if d["changed"]]
    lines.append(f"changed entries: {len(changed)} / {len(diffs)} "
                 f"(acceptance needs >= 1).")
    for diff in changed:
        lines.append(f"- {diff['topic']} trial {diff['trial_id']} "
                     f"({diff['rewriter']}): anchor={diff['anchor_final_terms']} "
                     f"-> arm={diff['arm_final_terms']}")
    if not changed:
        lines.append("- none (acceptance NOT met — investigate before freezing).")
    lines += ["", "## Skipped LLM arms", ""]
    skips = contrast.get("skipped_llm_arms", [])
    if skips:
        for skip in skips:
            lines.append(f"- trial {skip['trial_id']} ({skip['rewriter']}): {skip['reason']}")
    else:
        lines.append("- none (all arms executed; stub pseudo-docs are deterministic, not LLM output).")
    lines += ["",
              "## G4 headroom input",
              "",
              f"- anchor Hit@{k}: {contrast.get('anchor_hit@100')}",
              f"- all arms saturated at Hit@{k} == 1.0: {contrast.get('all_saturated_hit@100')}",
              "- Real-LLM q2d effect: unmeasured in this campaign (stub path only). "
              "See g4-decision.json for the gate verdict.",
              ""]
    return "\n".join(lines)


def write_contrast(out_dir, rows: list, dev_qrels: dict, *, k: int = 100,
                   campaign: str = "") -> dict:
    """Write ``contrast.json`` + ``contrast.md``; return the payload."""
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    payload = build_contrast(rows, dev_qrels, k=k)
    (out_path / "contrast.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    (out_path / "contrast.md").write_text(
        render_markdown(payload, campaign=campaign) + "\n", encoding="utf-8")
    return payload