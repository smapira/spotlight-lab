"""Fit-for-purpose synthetic evaluation for ThinkQE-inspired expansion (T5).

This harness is intentionally separate from the frozen Robust04/fallback
campaigns: it uses a deterministic synthetic fixture (6 topics, ~32 docs)
built to discriminate the ThinkQE components (multi-round feedback, the
redundancy filter, cross-round accumulation, base retention/branch ordering,
multiple expansions per round, and the reasoning on/off ablation). All
retrieval is an in-process deterministic fake adapter that mimics the
compiled-predicate semantics (substring match over filename/body, order by
matched-term count then relpath) - no host corpus, no ``mdfind``, no network,
no ``Spotlight`` index access, no held-out data.

Protocol (frozen in ``configs/thinkqe-synthetic-eval-v1.json``):

- split: synthetic dev-only fixture; no held-out split;
- K=10, hit cutoffs Hit@2 and Hit@10; primary metric Hit@10 (reachability),
  secondary Hit@2 (fusion-order sensitive) and MRR@10;
- denominator: all synthetic topics (n=6); excluded/unscored inputs are
  counted, never treated as misses;
- fusion: the frozen ``concat-dedup-first`` rule (evaluator unchanged);
- search budget: every executed search is counted in ``num_queries`` and
  gated against ``max_queries_per_topic`` (8) by the unchanged evaluator;
- baselines/ablations: ``none`` baseline, existing single-round ``prf``, and
  ``thinkqe`` arms toggling reasoning, redundancy filter, accumulation,
  rounds, expansion count, base branch and branch order.

Persisted output is aggregate-only (no per-topic rows, terms, queries, or
rankings). The stub reasoning provider is deterministic and labelled
``stub-reasoning``; this harness never reports it as real reasoning
evidence, and real-model effects remain unmeasured.

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import math
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import compiler as compiler_mod
from . import evaluator as evaluator_mod
from . import features as features_mod
from . import optimizer as optimizer_mod

CAMPAIGN = "thinkqe-synthetic-eval-v1"
FIXTURE_VERSION = "thinkqe-synthetic-v1"
FIXTURE_SEED = 20261221
K_EVAL = 10
HIT_CUTOFFS = (2, 10)
PRIMARY_METRIC = "Hit@10"
SECONDARY_METRICS = ("Hit@2", "MRR@10")
DEFAULT_CONFIG = "configs/thinkqe-synthetic-eval-v1.json"
REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass
class _SyntheticResult:
    query: str
    root: str
    paths: list
    latency_s: float = 0.0


def build_fixture() -> dict:
    """Deterministic synthetic corpus/topics designed for the ablations.

    - TQ-01/02: baseline-hit topics (relevant docs carry base terms).
    - TQ-03/04: reasoning-sensitive (a high-tf single-doc distractor beats a
      cross-document bridge term in pure tf*idf order, while df>=2 concepts
      prefer the bridge term; only the bridge term reaches the relevant docs).
    - TQ-05/06: multi-round + redundancy-filter + accumulation topics (a hop
      term is reachable only via a bridge document selected after excluding
      prior-round feedback documents).
    """
    texts: dict = {}
    topics: dict = {}
    for index in range(1, 7):
        tid = f"TQ-{index:02d}"
        prefix = f"tq{index:02d}"
        alpha, beta = f"{prefix}alpha", f"{prefix}beta"
        bridge = f"bridge{index:02d}"
        source = f"{prefix}alpha-{prefix}beta.txt"
        texts[source] = f"{alpha} {beta} source record archive"
        if index <= 2:
            texts[f"{prefix}arel.txt"] = (
                f"{alpha} {beta} ledger entry answer{index:02d}")
            texts[f"{prefix}brel.txt"] = f"{alpha} answer{index:02d} entry"
            texts[f"{prefix}znear1.txt"] = f"{alpha} archive {bridge} {bridge}"
            texts[f"{prefix}znear2.txt"] = f"{alpha} archive {bridge}"
        elif index <= 4:
            distract = f"distract{index:02d}"
            texts[f"{prefix}znear1.txt"] = (
                f"{alpha} " + " ".join([distract] * 5) + f" {bridge}")
            texts[f"{prefix}znear2.txt"] = f"{alpha} {bridge}"
            texts[f"{prefix}arel.txt"] = (
                f"{bridge} answer{index:02d} ledger")
            texts[f"{prefix}brel.txt"] = f"{bridge} evidence{index:02d}"
        else:
            hop = f"hop{index:02d}"
            texts[f"{prefix}znear1.txt"] = (
                f"{alpha} " + " ".join([bridge] * 3))
            texts[f"{prefix}znear2.txt"] = f"{alpha} {bridge}"
            texts[f"{prefix}zlink.txt"] = (
                f"{bridge} " + " ".join([hop] * 3))
            texts[f"{prefix}arel.txt"] = f"{hop} answer{index:02d}"
            texts[f"{prefix}brel.txt"] = f"{hop} evidence{index:02d}"
        topics[tid] = {
            "source": source,
            "relevant": [f"{prefix}arel.txt", f"{prefix}brel.txt"],
        }
    return {"version": FIXTURE_VERSION, "seed": FIXTURE_SEED,
            "synthetic": True, "texts": texts, "topics": topics}


def _synthetic_search_fn(texts: dict):
    stop = {"kmditemfsname", "kmditemtextcontent", "cd", "c", "d"}
    import re
    pattern = re.compile(r"[a-z0-9]+")

    def search_fn(root_arg, query):
        words = {w for w in pattern.findall(query.lower())
                 if len(w) >= 2 and w not in stop}
        ranked = []
        for rel, body in texts.items():
            hay = (rel + " " + body).lower()
            matched = sum(1 for word in words if word in hay)
            if matched:
                ranked.append((-matched, rel))
        ranked.sort()
        return _SyntheticResult(
            query=query, root=str(root_arg),
            paths=[str(Path(root_arg) / rel) for _, rel in ranked])
    return search_fn


def load_protocol(path=None) -> dict:
    """Load and validate the frozen synthetic evaluation protocol config."""
    config_path = Path(path) if path else REPO_ROOT / DEFAULT_CONFIG
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    if raw.get("campaign") != CAMPAIGN:
        raise ValueError("synthetic evaluation campaign name mismatch")
    if (raw.get("fixture") or {}).get("version") != FIXTURE_VERSION:
        raise ValueError("synthetic evaluation fixture version mismatch")
    arms = raw.get("arms") or []
    if not arms:
        raise ValueError("synthetic evaluation has no arms")
    seen = set()
    for arm in arms:
        arm_id = arm.get("arm")
        if not isinstance(arm_id, str) or not arm_id or arm_id in seen:
            raise ValueError(f"invalid or duplicate arm id: {arm_id!r}")
        seen.add(arm_id)
        compiler_mod.validate_strategy(arm.get("strategy") or {})
    for ablation in raw.get("ablations") or []:
        if ablation.get("on") not in seen or ablation.get("off") not in seen:
            raise ValueError(
                f"ablation references unknown arm: {ablation.get('name')!r}")
    return raw


def _topic_hits(topic_rows: list, metric: str) -> dict:
    return {
        row["topic_id"]: (row.get("metrics", {}).get(metric, 0.0) > 0)
        for row in topic_rows if row.get("status") == "scored"
    }


def _paired_counts(base_hits: dict, cand_hits: dict) -> dict:
    counts = {"candidate_only": 0, "baseline_only": 0,
              "both": 0, "neither": 0}
    for topic_id in sorted(set(base_hits) | set(cand_hits)):
        if topic_id not in base_hits or topic_id not in cand_hits:
            continue
        base_hit = bool(base_hits[topic_id])
        cand_hit = bool(cand_hits[topic_id])
        if base_hit and cand_hit:
            counts["both"] += 1
        elif cand_hit:
            counts["candidate_only"] += 1
        elif base_hit:
            counts["baseline_only"] += 1
        else:
            counts["neither"] += 1
    counts["n_paired"] = sum(counts[key] for key in
                             ("candidate_only", "baseline_only", "both", "neither"))
    counts["paired_delta"] = (
        (counts["candidate_only"] - counts["baseline_only"]) / counts["n_paired"]
        if counts["n_paired"] else None)
    return counts


def _run_arm(arm: dict, fixture: dict, idf: dict, corpus_root: Path) -> dict:
    strategy = arm["strategy"]
    typed = tuple(HIT_CUTOFFS)
    manifest = evaluator_mod.ManifestConfig(
        k=K_EVAL, rel_threshold=1, max_queries_per_topic=8,
        query_timeout_s=30.0, max_cost_per_topic=0.0, required_coverage=1.0,
        expected_snapshot="", fusion=evaluator_mod.FUSION_CONCAT_DEDUP_FIRST,
        unjudged_policy=evaluator_mod.UNJUDGED_REPORT_ONLY)
    dev = {
        tid: {"source": info["source"],
              "relevant": {rel: 1 for rel in info["relevant"]}}
        for tid, info in fixture["topics"].items()
    }
    rankings, queries, _latencies, errors, num_queries, expansions = (
        optimizer_mod._execute_strategy(
            strategy, dev_qrels=dev, corpus_texts=fixture["texts"],
            corpus_root=corpus_root, search_fn=_synthetic_search_fn(
                fixture["texts"]), k=K_EVAL, idf=idf))
    qrels = {tid: {rel: 1 for rel in info["relevant"]}
             for tid, info in fixture["topics"].items()}
    topics = tuple(
        evaluator_mod.TopicInput(
            topic_id=tid, ranking=tuple(rankings.get(tid, ())),
            source_doc=info["source"], latency_s=0.0, cost=0.0,
            num_queries=int(num_queries.get(tid, 1)))
        for tid, info in fixture["topics"].items())
    scored = evaluator_mod.evaluate_campaign(
        evaluator_mod.CampaignInput(
            topics=topics, qrels=qrels, corpus_snapshot=
            f"synthetic:{FIXTURE_VERSION}", coverage=1.0),
        manifest, use_ir_measures=False, hit_cutoffs=typed)
    aggregate = scored.get("aggregate", {})
    topic_rows = scored.get("topics", [])
    n_scored = int(scored.get("n_scored", 0))

    def hit_block(metric: str) -> dict:
        hits = sum(1 for row in topic_rows
                   if row.get("status") == "scored"
                   and row.get("metrics", {}).get(metric, 0.0) > 0)
        rate = aggregate.get(metric)
        return {"hits": hits, "n": n_scored,
                "rate": (hits / n_scored) if n_scored else None,
                "aggregate_rate": rate}

    query_counts = [int(num_queries.get(tid, 0))
                    for tid in fixture["topics"]]
    provenance = optimizer_mod._reasoning_provenance(expansions)
    return {
        "arm": arm["arm"],
        "family": arm.get("family", ""),
        "note": arm.get("note", ""),
        "rewriter": compiler_mod.validate_strategy(strategy).get("rewriter"),
        "strategy_hash": compiler_mod.strategy_hash(strategy),
        "metrics": {
            PRIMARY_METRIC: hit_block(PRIMARY_METRIC),
            "Hit@2": hit_block("Hit@2"),
            "MRR@10": aggregate.get("MRR@10"),
        },
        "num_queries": {
            "min": min(query_counts) if query_counts else 0,
            "max": max(query_counts) if query_counts else 0,
            "mean": (sum(query_counts) / len(query_counts)
                     if query_counts else 0.0),
        },
        "within_budget": bool(max(query_counts or [0]) <= 8
                              and scored.get("n_excluded_or_disqualified", 0) == 0),
        "n_scored": n_scored,
        "n_excluded_or_disqualified": int(
            scored.get("n_excluded_or_disqualified", 0)),
        "n_error_topics": sum(1 for value in errors.values() if value),
        "reasoning": provenance,
        "_topic_hits_primary": _topic_hits(topic_rows, PRIMARY_METRIC),
        "_topic_hits_secondary": _topic_hits(topic_rows, "Hit@2"),
    }


def run_evaluation(protocol: dict | None = None) -> dict:
    """Run every configured arm on the synthetic fixture; return aggregates."""
    protocol = protocol or load_protocol()
    fixture = build_fixture()
    if (fixture["version"] != (protocol.get("fixture") or {}).get("version")):
        raise ValueError("fixture/protocol version mismatch")
    idf = features_mod.build_idf(fixture["texts"])
    with tempfile.TemporaryDirectory(prefix="spotlight-lab-thinkqe-") as tmp:
        root = Path(tmp)
        for rel, body in fixture["texts"].items():
            (root / rel).write_text(body, encoding="utf-8")
        arm_results = [_run_arm(arm, fixture, idf, root)
                       for arm in protocol["arms"]]
    by_id = {result["arm"]: result for result in arm_results}
    baseline = by_id.get((protocol.get("protocol") or {}).get(
        "baseline_arm", "baseline-none"))
    for result in arm_results:
        paired = None
        if baseline is not None and result is not baseline:
            paired = {
                PRIMARY_METRIC: _paired_counts(
                    baseline["_topic_hits_primary"],
                    result["_topic_hits_primary"]),
                "Hit@2": _paired_counts(
                    baseline["_topic_hits_secondary"],
                    result["_topic_hits_secondary"]),
                "baseline_arm": baseline["arm"],
            }
        result["paired_vs_baseline"] = paired
    ablations = []
    for ablation in protocol.get("ablations") or []:
        on = by_id.get(ablation["on"])
        off = by_id.get(ablation["off"])
        if on is None or off is None:
            continue
        on_rate = on["metrics"][PRIMARY_METRIC]["rate"]
        off_rate = off["metrics"][PRIMARY_METRIC]["rate"]
        paired_primary = _paired_counts(
            off["_topic_hits_primary"], on["_topic_hits_primary"])
        paired_secondary = _paired_counts(
            off["_topic_hits_secondary"], on["_topic_hits_secondary"])
        on_hit2 = on["metrics"]["Hit@2"]["rate"]
        off_hit2 = off["metrics"]["Hit@2"]["rate"]
        ablations.append({
            "name": ablation["name"],
            "on_arm": on["arm"],
            "off_arm": off["arm"],
            "note": ablation.get("note", ""),
            "primary_metric": PRIMARY_METRIC,
            "on_rate": on_rate,
            "off_rate": off_rate,
            "delta": ((on_rate - off_rate)
                      if on_rate is not None and off_rate is not None else None),
            "delta_percentage_points": (
                round((on_rate - off_rate) * 100.0, 4)
                if on_rate is not None and off_rate is not None else None),
            "on_hit2_rate": on_hit2,
            "off_hit2_rate": off_hit2,
            "delta_hit2": ((on_hit2 - off_hit2)
                           if on_hit2 is not None and off_hit2 is not None
                           else None),
            "on_mrr_at_10": on["metrics"]["MRR@10"],
            "off_mrr_at_10": off["metrics"]["MRR@10"],
            "delta_mrr_at_10": (
                (on["metrics"]["MRR@10"] - off["metrics"]["MRR@10"])
                if (on["metrics"]["MRR@10"] is not None
                    and off["metrics"]["MRR@10"] is not None) else None),
            "paired_primary": paired_primary,
            "paired_secondary_Hit@2": paired_secondary,
        })
    for result in arm_results:
        result.pop("_topic_hits_primary", None)
        result.pop("_topic_hits_secondary", None)
    return {
        "campaign": CAMPAIGN,
        "fixture": {"version": fixture["version"], "seed": fixture["seed"],
                    "synthetic": True, "n_topics": len(fixture["topics"]),
                    "n_docs": len(fixture["texts"])},
        "protocol": protocol.get("protocol", {}),
        "arms": arm_results,
        "ablations": ablations,
        "limitations": protocol.get("limitations", []),
        "privacy": protocol.get("privacy", ""),
    }


def _format_rate(block: dict) -> str:
    hits = block.get("hits")
    n = block.get("n")
    rate = block.get("rate")
    if rate is None:
        return "n/a"
    return f"{hits}/{n} = {rate * 100:.1f}%"


def render_markdown(result: dict) -> str:
    lines = [
        f"# Synthetic ThinkQE-inspired evaluation: {result['campaign']}",
        "",
        f"fixture: {result['fixture']['version']} (synthetic, seed "
        f"{result['fixture']['seed']}, {result['fixture']['n_topics']} topics, "
        f"{result['fixture']['n_docs']} docs)",
        "",
        "## Protocol",
        "",
    ]
    for key in ("split", "k", "hit_cutoffs", "primary_metric",
                "secondary_metrics", "denominator", "fusion",
                "max_queries_per_topic", "baseline_arm", "selection",
                "latency"):
        if key in result["protocol"]:
            value = result["protocol"][key]
            if isinstance(value, (list, dict)):
                value = json.dumps(value, ensure_ascii=False)
            lines.append(f"- {key}: {value}")
    lines += ["", "## Arms (aggregate-only)", "",
              "| arm | rewriter | Hit@10 | Hit@2 | MRR@10 | queries mean/max | within budget |",
              "|---|---|---:|---:|---:|---:|---|"]
    for arm in result["arms"]:
        metrics = arm["metrics"]
        lines.append(
            f"| {arm['arm']} | {arm['rewriter']} | "
            f"{_format_rate(metrics[PRIMARY_METRIC])} | "
            f"{_format_rate(metrics['Hit@2'])} | "
            f"{metrics['MRR@10']:.4f} | "
            f"{arm['num_queries']['mean']:.2f}/{arm['num_queries']['max']} | "
            f"{arm['within_budget']} |")
    lines += ["", "## Ablations (aggregate paired counts)", "",
              "| ablation | on | off | on Hit@10 | off Hit@10 | delta (pp) | on/off Hit@2 | MRR@10 on/off | on-only/off-only/both/neither |",
              "|---|---|---|---:|---:|---:|---:|---:|---|"]
    for ablation in result["ablations"]:
        paired = ablation["paired_primary"]
        lines.append(
            f"| {ablation['name']} | {ablation['on_arm']} | "
            f"{ablation['off_arm']} | "
            f"{ablation['on_rate'] * 100:.1f}% | "
            f"{ablation['off_rate'] * 100:.1f}% | "
            f"{ablation['delta_percentage_points']:+.2f} | "
            f"{ablation['on_hit2_rate'] * 100:.1f}%/"
            f"{ablation['off_hit2_rate'] * 100:.1f}% | "
            f"{ablation['on_mrr_at_10']:.4f}/"
            f"{ablation['off_mrr_at_10']:.4f} | "
            f"{paired['candidate_only']}/{paired['baseline_only']}/"
            f"{paired['both']}/{paired['neither']} |")
    lines += ["", "## Limitations", ""]
    lines += [f"- {item}" for item in result["limitations"]]
    lines += ["", "## Privacy", "", result["privacy"], ""]
    return "\n".join(lines)


def write_report(out_dir, result: dict) -> list:
    """Write aggregate-only JSON + Markdown into ``out_dir``."""
    directory = Path(out_dir)
    directory.mkdir(parents=True, exist_ok=True)
    json_path = directory / "report.json"
    md_path = directory / "report.md"
    json_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")
    md_path.write_text(render_markdown(result) + "\n", encoding="utf-8")
    return [str(json_path), str(md_path)]


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the synthetic offline ThinkQE-inspired evaluation.")
    parser.add_argument("--config", default=str(REPO_ROOT / DEFAULT_CONFIG))
    parser.add_argument("--out-dir", default=None)
    args = parser.parse_args(argv)
    result = run_evaluation(load_protocol(args.config))
    if args.out_dir:
        files = write_report(args.out_dir, result)
        print(json.dumps({
            "campaign": CAMPAIGN,
            "n_arms": len(result["arms"]),
            "primary_metric": result["protocol"].get("primary_metric"),
            "files": [Path(path).name for path in files],
        }, sort_keys=True))
    else:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
