"""Focused dev-only Robust04 evaluation of ThinkQE-inspired expansion (T5+).

Uses the existing authorized workspace read-only corpus/dev split, a fresh
private run cache under the workspace, and an aggregate-only report in the
repository. The evaluation protocol is independent of prior campaigns (owner:
"each evaluation method can be original") and never accesses or reruns the
consumed held-out split or its one-shot artifact.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import os
import platform
import sqlite3
import time
from pathlib import Path

from . import benchmark
from . import compiler
from . import features
from . import optimizer
from . import probe
from . import reasoning
from . import robust04_exhaustive
from . import spotlight

CAMPAIGN = "thinkqe-robust04-dev-v1"
DEFAULT_WORKSPACE = Path.home() / "Documents" / "kaseifu-benchmark"
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = REPO_ROOT / "configs" / "thinkqe-robust04-dev-v1.json"


def _load_config(path=None) -> dict:
    config_path = Path(path) if path else DEFAULT_CONFIG
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if config.get("campaign") != CAMPAIGN:
        raise ValueError("thinkqe Robust04 campaign name mismatch")
    execution = config.get("execution") or {}
    if int(execution.get("max_queries_per_topic", 0)) > compiler.MAX_QUERIES_LIMIT:
        raise ValueError("campaign query budget exceeds compiler limit")
    budget = {"max_queries_per_topic": int(execution["max_queries_per_topic"])}
    for arm in config.get("arms") or []:
        compiler.validate_strategy(arm.get("strategy") or {}, budgets=budget)
    return config


def _resolve_workspace(value: str | None) -> Path:
    root = Path(value).expanduser() if value else DEFAULT_WORKSPACE
    try:
        return root.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise ValueError("workspace is unavailable") from error


def _within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _preflight(workspace: Path, config: dict) -> dict:
    """Validate authorized dev-only inputs and read-only index conditions."""
    corpus_root = (workspace / "corpus").resolve(strict=True)
    qrels_file = (workspace / "datasets" / "robust04"
                  / "qrels.robust2004.txt").resolve(strict=True)
    base_manifest_path = REPO_ROOT / config.get(
        "base_manifest", "datasets/robust04_manifest.json")
    base_manifest = json.loads(base_manifest_path.read_text(encoding="utf-8"))
    inventory_spec = importlib.util.spec_from_file_location(
        "spotlight_lab_private_inventory_t5",
        REPO_ROOT / "datasets" / "prepare_robust04.py",
    )
    inventory = importlib.util.module_from_spec(inventory_spec)
    assert inventory_spec.loader is not None
    inventory_spec.loader.exec_module(inventory)
    print(json.dumps({"campaign": CAMPAIGN,
                      "stage": "inventory-check-started"}), flush=True)
    verified = inventory.validate_inventory(workspace, corpus_root, qrels_file)
    if verified.get("status") != "inventory-verified":
        raise ValueError("read-only source inventory preflight failed")
    print(json.dumps({"campaign": CAMPAIGN, "stage": "inventory-verified",
                      "documents": verified.get("observed", {}).get("documents"),
                      "qrels_topics": verified.get("observed", {}).get("topics")},
                     sort_keys=True), flush=True)
    index_enabled, index_status_digest = robust04_exhaustive._read_only_index_status(
        corpus_root)
    if not index_enabled:
        raise ValueError("containing-volume Spotlight indexing is not enabled")
    private_dir = workspace / "runs" / "spotlight-lab-private-dev-v1"
    members_path, qrels_path = robust04_exhaustive._prepare_dev_only(
        workspace, private_dir, base_manifest)
    members = json.loads(members_path.read_text(encoding="utf-8"))
    dev_qrels = json.loads(qrels_path.read_text(encoding="utf-8"))
    if len(members.get("files", [])) != 80 or len(dev_qrels) != 80:
        raise ValueError("frozen dev input count mismatch")
    if benchmark.qrels_hash(dev_qrels) != base_manifest.get("qrels_dev_sha256"):
        raise ValueError("dev qrels do not match frozen hash")
    full_dev_inputs = len(dev_qrels)
    subset_cfg = config.get("dev_subset") or {}
    subset_size = int(subset_cfg.get("size", full_dev_inputs))
    if not 0 < subset_size <= full_dev_inputs:
        raise ValueError("dev subset size is invalid")
    subset_seed = str(subset_cfg.get("seed", 0))
    ordered_topics = sorted(
        dev_qrels.items(),
        key=lambda item: hashlib.sha256(
            f"{subset_seed}:{item[1]['source']}".encode("utf-8")
        ).hexdigest(),
    )[:subset_size]
    dev_qrels = {topic_id: info for topic_id, info in ordered_topics}
    print(json.dumps({"campaign": CAMPAIGN, "stage": "dev-inputs-verified",
                      "dev_inputs_full": 80,
                      "evaluated_dev_inputs": len(dev_qrels),
                      "subset_method": "score-free deterministic hash subset",
                      "heldout_artifacts_accessed": False},
                     sort_keys=True), flush=True)
    coverage = probe.measure_coverage(
        corpus_root,
        {"files": members["files"]},
        interval_s=float(base_manifest.get("coverage_interval_s", 5.0)),
        timeout_s=float(base_manifest.get("coverage_timeout_s", 180.0)),
        max_workers=int(base_manifest.get("coverage_workers", 1)),
        batch_size=int(base_manifest.get("coverage_batch_size", 20)),
    )
    if (not coverage.get("converged")
            or coverage.get("coverage") != 1.0
            or coverage.get("found") != 80
            or coverage.get("total") != 80):
        raise ValueError("scoped dev coverage gate failed")
    print(json.dumps({"campaign": CAMPAIGN, "stage": "coverage-verified",
                      "found": int(coverage.get("found", 0)),
                      "total": int(coverage.get("total", 0)),
                      "coverage": float(coverage.get("coverage", 0.0))},
                     sort_keys=True), flush=True)
    # The full byte-level corpus snapshot re-hash walks/read 528k files and is
    # not repeated in this focused dev run; the frozen manifest snapshot is
    # used and the live inventory count/qrels hash/dev-input hashes/coverage
    # are verified above.
    corpus_snapshot = str(base_manifest.get("expected_snapshot", ""))
    if not corpus_snapshot:
        raise ValueError("frozen corpus snapshot is missing from manifest")
    execution = config["execution"]
    scoring_manifest = dict(base_manifest)
    budgets = dict(base_manifest.get("budgets", {}))
    budgets["max_queries_per_topic"] = int(execution["max_queries_per_topic"])
    budgets["query_timeout_s"] = float(
        execution.get("topic_latency_gate_s",
                      int(execution["max_queries_per_topic"])
                      * float(execution["query_timeout_s"])))
    budgets["note"] = (
        "per-query adapter timeout is configured separately; evaluator "
        "query_timeout_s is the cumulative per-topic gate scaled for multi-search arms")
    scoring_manifest["budgets"] = budgets
    index_snapshot = robust04_exhaustive._canonical_digest({
        "index_status_snapshot": index_status_digest,
        "volume_index_enabled": True,
        "host": platform.node(),
        "os": platform.platform(),
        "scope_method": "mdfind-onlyin",
    })
    return {
        "workspace": workspace,
        "corpus_root": corpus_root,
        "base_manifest": base_manifest,
        "scoring_manifest": scoring_manifest,
        "members": members,
        "dev_qrels": dev_qrels,
        "dev_inputs_full": full_dev_inputs,
        "dev_subset": subset_cfg,
        "coverage": coverage,
        "corpus_snapshot": corpus_snapshot,
        "corpus_snapshot_verification": (
            "frozen manifest expected_snapshot; live inventory count, qrels "
            "hash, dev-input hashes and scoped coverage verified; full "
            "file-content re-hash not repeated"),
        "index_snapshot": index_snapshot,
        "inventory": {
            "status": verified.get("status"),
            "documents": verified.get("observed", {}).get("documents"),
            "qrels_topics": verified.get("observed", {}).get("topics"),
            "qrels_rows": verified.get("observed", {}).get("qrels_rows"),
            "positive_judgments": verified.get("observed", {}).get("positive_judgments"),
            "malformed_qrels_rows": verified.get("observed", {}).get("malformed_qrels_rows"),
            "qrels_sha256_matches": bool(
                verified.get("checks", {}).get("qrels_sha256_matches")),
        },
        "coverage_summary": {
            "converged": bool(coverage.get("converged")),
            "found": int(coverage.get("found", 0)),
            "total": int(coverage.get("total", 0)),
            "coverage": float(coverage.get("coverage", 0.0)),
        },
    }


def _load_idf(workspace: Path, run_dir: Path, ctx: dict) -> tuple[dict, str]:
    """Load a snapshot-compatible private IDF cache, building only if needed."""
    existing = (workspace / "runs" / "robust04-full-cartesian-dev-v1"
                / "idf-cache.json")
    if existing.is_file():
        try:
            return features.load_idf_cache(
                existing,
                corpus_snapshot=ctx["corpus_snapshot"],
                repo_root=REPO_ROOT,
                corpus_root=ctx["corpus_root"],
            ), "loaded-existing"
        except ValueError:
            pass
    return features.load_or_build_idf_cache(
        run_dir / "idf-cache.json",
        benchmark.CorpusTextStore(ctx["corpus_root"]),
        corpus_snapshot=ctx["corpus_snapshot"],
        repo_root=REPO_ROOT,
        corpus_root=ctx["corpus_root"],
    )


def _warm_local_provider(config: dict) -> dict:
    provider = reasoning.LocalReasoningProvider()
    request = reasoning.build_reasoning_request(
        round_index=1,
        query_terms=["amber", "invoice"],
        feedback_excerpts=["amber invoice receipt cobalt cobalt"],
        max_terms=3,
    )
    analysis = provider.analyze(request)
    return {
        "provider": "local",
        "model": provider.model,
        "model_version": provider.model_version,
        "real_reasoning": True,
        "endpoint": provider.base_url,
        "transport": "loopback OpenAI-compatible /chat/completions",
        "warmup_malformed": bool(analysis.get("malformed")),
        "warmup_tokens": int(analysis.get("tokens", 0) or 0),
    }


def _num_queries_summary(values: dict) -> dict:
    cleaned = [int(v) for v in values.values()
               if isinstance(v, int) and not isinstance(v, bool)]
    if not cleaned:
        return {"mean": 0.0, "max": 0}
    return {
        "mean": sum(cleaned) / len(cleaned),
        "max": max(cleaned),
        "min": min(cleaned),
    }


def _attach_verified_coverage(scored: dict, coverage: float) -> dict:
    """Return the evaluator result with the preflight-verified coverage.

    ``evaluator.evaluate_campaign`` gates on coverage but does not echo it in
    its result dict. The privacy-safe outcome projection reads
    ``scored["coverage"]``, so without this the report would record 0.0 for a
    fully covered campaign.
    """
    return {**scored, "coverage": float(coverage)}


def _paired_for_report(paired: dict | None) -> dict | None:
    if not paired:
        return None
    return {
        "n_paired": paired.get("n_paired"),
        "excluded": paired.get("excluded"),
        "hit_at_1": paired.get("hit_at_1"),
        "hit_at_100": paired.get("hit_at_100"),
        "mrr_at_100": paired.get("mrr_at_100"),
    }


def _percent_field(value) -> str:
    if not isinstance(value, dict):
        return "n/a"
    hits, n, rate = value.get("hits"), value.get("n"), value.get("rate")
    if hits is None or n is None or rate is None:
        return "n/a"
    return f"{hits}/{n} = {float(rate) * 100:.2f}%"


def _p_field(value) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool) \
            and math.isfinite(float(value)):
        return f"{float(value):.4f}"
    return "n/a"


def _render_markdown(report: dict) -> str:
    lines = [
        "# ThinkQE-inspired iterative expansion — Robust04 dev (local reasoning model)",
        "",
        f"campaign: `{report['campaign']}`",
        f"date: {report['date']}",
        f"split: `{report['protocol']['split']}` (frozen {report['preflight']['dev_inputs_full']} dev inputs; evaluated deterministic subset n={report['preflight']['evaluated_dev_inputs']}; held-out untouched)",
        f"corpus snapshot: `{report['preflight']['corpus_snapshot']}`",
        f"coverage: {report['preflight']['coverage']['found']}/{report['preflight']['coverage']['total']} ({report['preflight']['coverage']['coverage']:.1%})",
        f"reasoning: provider=`{report['reasoning']['provider']}` model=`{report['reasoning']['model']}` version=`{report['reasoning']['model_version']}` real_reasoning={report['reasoning']['real_reasoning']}",
        f"transport: {report['reasoning']['transport']} (loopback only; no relpaths/IDs/raw results sent)",
        "",
        "## Protocol",
        "",
        f"- K={report['execution']['k']}, max_queries_per_topic={report['execution']['max_queries_per_topic']}, workers={report['execution']['max_search_workers']}, path_cap={report['execution']['max_search_paths']}, per_query_timeout={report['execution']['query_timeout_s']}s, per_topic_latency_gate={report['execution']['topic_latency_gate_s']}s",
        "- primary: Hit@1; secondary: Candidate Hit@100, MRR@100, nDCG@100, Judged@100, latency, queries/topic",
        f"- denominator: evaluated subset n={report['preflight']['evaluated_dev_inputs']} of the frozen 80 dev inputs; excluded/unscored inputs counted separately, never treated as misses",
        "- paired comparisons are against baseline-none on the same inputs; aggregate-only output (no topic/document IDs, terms, or ranks)",
        "- consumed held-out split/one-shot artifact were not opened, scored, regenerated, or tuned from",
        "",
        "## Arms (aggregate-only)",
        "",
        "| arm | Hit@1 | Candidate Hit@100 | MRR@100 | nDCG@100 | Judged@100 | queries mean/max | latency mean s | errors | empty |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in report["arms"]:
        metrics = row.get("aggregate_metrics") or {}
        latency = (row.get("latency_s") or {}).get("mean")
        latency_text = f"{latency:.3f}" if isinstance(latency, (int, float)) else "n/a"
        nq = row.get("queries") or {}
        lines.append(
            "| {arm} | {hit1} | {hitk} | {mrr} | {ndcg} | {judged} | {qmean:.2f}/{qmax} | {lat} | {errors} | {empty} |".format(
                arm=row["arm"],
                hit1=_percent_field(row.get("primary_Hit@1")),
                hitk=_percent_field(row.get("candidate_Hit@K")),
                mrr=f"{row.get('MRR@100'):.4f}" if isinstance(row.get("MRR@100"), (int, float)) else "n/a",
                ndcg=f"{metrics.get('nDCG@100', 0.0):.4f}",
                judged=f"{metrics.get('Judged@100', 0.0):.4f}",
                qmean=float(nq.get("mean", 0.0)),
                qmax=int(nq.get("max", 0)),
                lat=latency_text,
                errors=int(row.get("errors", 0)),
                empty=int(row.get("zero_candidates", 0)),
            )
        )
    lines.extend(["", "## Paired vs baseline-none (aggregate counts)", ""])
    lines.append("| arm | Hit@1 candidate-only/baseline-only/both/neither | Hit@100 c/o/b/n | Hit@100 delta (pp) | Hit@100 McNemar p | MRR@100 mean delta |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    for row in report["arms"]:
        paired = row.get("paired_baseline")
        if not paired:
            lines.append(f"| {row['arm']} | baseline | baseline | 0.00 | 1.000 | 0.0000 |")
            continue
        h1 = paired.get("hit_at_1") or {}
        hk = paired.get("hit_at_100") or {}
        mr = paired.get("mrr_at_100") or {}
        lines.append(
            f"| {row['arm']} | {h1.get('candidate_only_hits')}/{h1.get('baseline_only_hits')}/{h1.get('both_hit')}/{h1.get('neither_hit')} | "
            f"{hk.get('candidate_only_hits')}/{hk.get('baseline_only_hits')}/{hk.get('both_hit')}/{hk.get('neither_hit')} | "
            f"{100 * float(hk.get('paired_delta') or 0.0):+.2f} | "
            f"{_p_field(hk.get('mcnemar_exact_two_sided_p'))} | "
            f"{float(mr.get('mean_paired_delta') or 0.0):+.4f} |"
        )
    lines.extend(["", "## Reasoning provenance (aggregate-only)", ""])
    for row in report["arms"]:
        prov = row.get("reasoning_provenance")
        if prov:
            lines.append(
                f"- {row['arm']}: provider={prov.get('provider')} model={prov.get('model')} "
                f"real_reasoning={prov.get('real_reasoning')} enabled={prov.get('reasoning_enabled')} "
                f"rounds={prov.get('rounds_per_topic')} analysis_rounds={prov.get('analysis_rounds')} "
                f"malformed_rounds={prov.get('malformed_rounds')} tokens={prov.get('tokens')} cost={prov.get('cost')} "
                f"n_topics={prov.get('n_topics')} measured={prov.get('measured')}"
            )
    lines.extend(["", "## Limitations", ""])
    for item in report.get("limitations", []):
        lines.append(f"- {item}")
    lines.extend(["", "## Privacy", "", report["privacy"]])
    lines.append("")
    return "\n".join(lines)


def run_campaign(*, workspace: Path, config_path=None, out_dir=None,
                 preflight_only: bool = False) -> dict:
    started = time.monotonic()
    config = _load_config(config_path)
    out_path = Path(out_dir) if out_dir else (REPO_ROOT / "results" / CAMPAIGN)
    if out_path.is_symlink():
        raise ValueError("output directory must not be a symlink")
    ctx = _preflight(workspace, config)
    if preflight_only:
        return {
            "campaign": CAMPAIGN,
            "status": "preflight-passed",
            "preflight": {
                "dev_inputs_full": ctx["dev_inputs_full"],
                "evaluated_dev_inputs": len(ctx["dev_qrels"]),
                "dev_subset": ctx["dev_subset"],
                "coverage": ctx["coverage_summary"],
                "inventory": ctx["inventory"],
                "corpus_snapshot": ctx["corpus_snapshot"],
                "shared_host_index": True,
                "heldout_artifacts_accessed": False,
            },
        }
    execution = config["execution"]
    verified_coverage = float(ctx["coverage_summary"]["coverage"])
    private_runs = str((config.get("workspace") or {}).get(
        "private_runs", f"runs/{CAMPAIGN}"))
    run_dir = (workspace / private_runs).resolve()
    if not _within(run_dir, workspace) or _within(run_dir, ctx["corpus_root"]):
        raise ValueError("private runs directory is outside the workspace")
    run_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(run_dir, 0o700)
    idf, idf_status = _load_idf(workspace, run_dir, ctx)
    reasoning_info = _warm_local_provider(config)
    input_records = {record["relpath"]: record
                     for record in ctx["members"]["files"]}
    cache = robust04_exhaustive.PrivateQueryCache(
        run_dir / "query-cache.sqlite3",
        corpus_snapshot=ctx["corpus_snapshot"],
        index_snapshot=ctx["index_snapshot"],
        corpus_root=ctx["corpus_root"],
        input_records=input_records,
    )
    def search_fn(root, query):
        result = spotlight.search(
            root, query, timeout=float(execution["query_timeout_s"]),
            max_paths=int(execution["max_search_paths"]))
        if getattr(result, "timed_out", False):
            raise RuntimeError("search-timeout")
        if int(getattr(result, "returncode", 0)) != 0:
            raise RuntimeError("search-failed")
        return result

    cache.search_fn = search_fn
    corpus_texts = benchmark.CorpusTextStore(ctx["corpus_root"])
    provider = reasoning.LocalReasoningProvider()
    budget = {"max_queries_per_topic": int(execution["max_queries_per_topic"])}
    arm_rows = []
    baseline_rows = None
    baseline_error_ids: set = set()
    try:
        for index, arm in enumerate(config["arms"]):
            arm_id = arm["arm"]
            strategy = arm["strategy"]
            compiler.validate_strategy(strategy, budgets=budget)
            before = (cache.hits, cache.misses)
            (rankings, _queries, latencies, errors, num_queries,
             expansions) = optimizer._execute_strategy(
                strategy,
                dev_qrels=ctx["dev_qrels"],
                corpus_texts=corpus_texts,
                corpus_root=ctx["corpus_root"],
                search_fn=search_fn,
                k=int(execution["k"]),
                idf=idf,
                pseudodoc_provider=None,
                reasoning_provider=provider,
                max_search_workers=int(execution["max_search_workers"]),
                search_cache=cache,
            )
            scored = optimizer._score_rankings(
                rankings, latencies, ctx["dev_qrels"],
                ctx["scoring_manifest"],
                corpus_snapshot=ctx["corpus_snapshot"],
                coverage=verified_coverage,
                use_ir_measures=None,
                num_queries=num_queries,
            )
            scored = _attach_verified_coverage(scored, verified_coverage)
            candidate_error_ids = {tid for tid, error in errors.items() if error}
            if baseline_rows is None:
                paired = None
                baseline_rows = scored.get("topics", [])
                baseline_error_ids = set(candidate_error_ids)
            else:
                paired = optimizer._paired_baseline_comparison(
                    baseline_rows,
                    scored.get("topics", []),
                    k=int(execution["k"]),
                    baseline_error_ids=baseline_error_ids,
                    candidate_error_ids=candidate_error_ids,
                )
            row = robust04_exhaustive._privacy_safe_strategy_result(
                index, arm_id, strategy, scored, errors, before,
                (cache.hits, cache.misses), paired, rankings,
                latencies=latencies,
            )
            row.update({
                "arm": arm_id,
                "family": arm.get("family", ""),
                "aggregate_metrics": scored.get("aggregate", {}),
                "metric_engine": scored.get("metric_engine", {}),
                "queries": _num_queries_summary(num_queries),
                "paired_baseline": _paired_for_report(paired),
                "reasoning_provenance": optimizer._reasoning_provenance(expansions),
            })
            arm_rows.append(row)
            print(json.dumps({
                "campaign": CAMPAIGN,
                "stage": "arm-complete",
                "arm": arm_id,
                "Hit@1": row["primary_Hit@1"],
                "Candidate_Hit@100": row["candidate_Hit@K"],
                "MRR@100": row.get("MRR@100"),
                "queries_mean": row["queries"]["mean"],
                "errors": row.get("errors", 0),
                "elapsed_s_bucket": int(time.monotonic() - started),
            }, sort_keys=True), flush=True)
    finally:
        cache.close()
    report = {
        "campaign": CAMPAIGN,
        "date": config.get("date"),
        "protocol": {
            "split": "dev (frozen 80-input pilot; held-out untouched)",
            "primary_metric": "Hit@1",
            "secondary_metrics": ["Candidate Hit@100", "MRR@100",
                                  "nDCG@100", "Judged@100", "latency",
                                  "queries per topic"],
            "denominator": (
                f"evaluated deterministic {len(ctx['dev_qrels'])}-input dev subset "
                "of the frozen 80-input dev pilot; excluded/unscored inputs "
                "counted, never treated as misses"),
            "paired_baseline": "baseline-none",
            "evaluation_method": "independent focused protocol (owner-approved); not a replay of prior campaign metrics",
            "selection": "descriptive only; no arm selection; no held-out evaluation; no production claim",
        },
        "execution": {
            "k": int(execution["k"]),
            "max_queries_per_topic": int(execution["max_queries_per_topic"]),
            "max_search_workers": int(execution["max_search_workers"]),
            "max_search_paths": int(execution["max_search_paths"]),
            "query_timeout_s": float(execution["query_timeout_s"]),
            "topic_latency_gate_s": float(
                execution.get("topic_latency_gate_s",
                              int(execution["max_queries_per_topic"])
                              * float(execution["query_timeout_s"]))),
            "fusion": execution.get("fusion"),
            "unjudged_policy": execution.get("unjudged_policy"),
        },
        "preflight": {
            "inventory": ctx["inventory"],
            "dev_inputs_full": ctx["dev_inputs_full"],
            "evaluated_dev_inputs": len(ctx["dev_qrels"]),
            "dev_subset": ctx["dev_subset"],
            "coverage": ctx["coverage_summary"],
            "corpus_snapshot": ctx["corpus_snapshot"],
            "corpus_snapshot_verification": ctx["corpus_snapshot_verification"],
            "idf_cache_status": idf_status,
            "shared_host_index": True,
            "heldout_artifacts_accessed": False,
        },
        "reasoning": reasoning_info,
        "arms": arm_rows,
        "limitations": config.get("limitations", []),
        "privacy": (
            "Aggregate-only output. No document/topic IDs, query terms, "
            "relpaths, raw rankings, document bodies, or raw model output "
            "are persisted in the repository or report. The local reasoning "
            "provider uses a loopback-only transport and receives only the "
            "ID-free bounded thinking request. Private inputs/cache remain "
            "under the authorized workspace. The consumed held-out split and "
            "its one-shot artifact were not accessed."
        ),
        "elapsed_s_bucket": int(time.monotonic() - started),
    }
    out_path.mkdir(parents=True, exist_ok=True)
    (out_path / "report.json").write_text(
        json.dumps(report, sort_keys=True, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    (out_path / "report.md").write_text(_render_markdown(report), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run focused Robust04 dev ThinkQE local-reasoning evaluation.")
    parser.add_argument("--workspace", default=None,
                        help="Kaseifu-style workspace root (default: ~/Documents/kaseifu-benchmark).")
    parser.add_argument("--config", default=None)
    parser.add_argument("--out-dir", default=None)
    parser.add_argument("--preflight-only", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = run_campaign(
            workspace=_resolve_workspace(args.workspace),
            config_path=args.config,
            out_dir=args.out_dir,
            preflight_only=args.preflight_only,
        )
    except (OSError, RuntimeError, sqlite3.Error, ValueError) as error:
        print(json.dumps({
            "campaign": CAMPAIGN,
            "status": "blocked",
            "reason": type(error).__name__,
        }, sort_keys=True))
        return 2
    print(json.dumps({
        "campaign": CAMPAIGN,
        "status": result.get("status", "completed"),
        "arms": len(result.get("arms", [])),
        "primary_metric": "Hit@1",
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
