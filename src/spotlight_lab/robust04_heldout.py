"""Privacy-safe, one-shot Robust04 held-out evaluation.

This runner deliberately does not share the benchmark ``run --split test``
path: test inputs stay in memory, coverage detail is discarded, and the only
persisted artifact is an aggregate-only one-shot result.
"""

from __future__ import annotations

import fcntl
from functools import partial
import hashlib
import json
import math
import os
import platform
from pathlib import Path

from . import __version__
from . import benchmark as benchmark_mod
from . import compiler as compiler_mod
from . import features as features_mod
from . import optimizer as optimizer_mod
from . import probe as probe_mod
from . import spotlight as spotlight_mod

HELDOUT_OUTPUT_DIR = (
    Path(__file__).resolve().parents[2] / "results/robust04-heldout")
HELDOUT_MARKER = "one-shot.json"


class HeldoutRefused(RuntimeError):
    """A fixed-message refusal that cannot disclose private input details."""


def _read_json(path: str | Path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        raise HeldoutRefused("private input could not be read") from None


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _normalize_qrels(raw, raw_members) -> dict:
    """Normalize a split-only qrels mapping to optimizer topic inputs."""
    if not isinstance(raw, dict) or not raw:
        raise HeldoutRefused("held-out qrels are invalid")
    entries = raw_members.get("files", raw_members.get("members", []))
    id_to_path = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        relpath = entry.get("relpath")
        if not isinstance(relpath, str):
            continue
        id_to_path[relpath] = relpath
        id_to_path[Path(relpath).stem] = relpath
        if isinstance(entry.get("doc_id"), str):
            id_to_path[entry["doc_id"]] = relpath
    normalized = {}
    for topic, value in raw.items():
        if not isinstance(value, dict):
            raise HeldoutRefused("held-out qrels are invalid")
        if "relevant" in value:
            source = value.get("source")
            relevant = value.get("relevant")
        else:
            # The Robust04 D2D private artifact keys each source input and
            # maps its relevant peers directly.
            source = id_to_path.get(topic, topic)
            relevant = value
        if (not isinstance(source, str) or not source
                or not isinstance(relevant, dict)
                or any(not isinstance(doc, str) or not isinstance(grade, int)
                       for doc, grade in relevant.items())):
            raise HeldoutRefused("held-out qrels are invalid")
        normalized[topic] = {
            "source": id_to_path.get(source, source),
            "relevant": {id_to_path.get(doc, doc): grade
                         for doc, grade in relevant.items()},
        }
    return normalized


def _normalize_members(raw) -> dict:
    if not isinstance(raw, dict):
        raise HeldoutRefused("private member table is invalid")
    entries = raw.get("files", raw.get("members"))
    if not isinstance(entries, list) or not entries:
        raise HeldoutRefused("private member table is invalid")
    for entry in entries:
        if (not isinstance(entry, dict)
                or not isinstance(entry.get("relpath"), str)
                or not isinstance(entry.get("coverage_token"), str)
                or not entry.get("coverage_token")):
            raise HeldoutRefused("private member table is invalid")
    # Keep only fields consumed by coverage; caller-owned metadata never
    # leaves this function.
    return {"files": [
        {"relpath": entry["relpath"],
         "coverage_token": entry["coverage_token"]}
        for entry in entries
    ]}


def _validate_manifest(manifest, best, baseline) -> tuple[str, str]:
    if not isinstance(manifest, dict):
        raise HeldoutRefused("campaign manifest is invalid")
    campaign = manifest.get("campaign")
    expected_campaign = manifest.get("optimize_campaign")
    optimization = manifest.get("optimization") or {}
    max_search_workers = manifest.get("max_search_workers")
    if (not isinstance(campaign, str) or not campaign.startswith("robust04")
            or not isinstance(expected_campaign, str)
            or not expected_campaign.startswith("robust04")
            or type(max_search_workers) is not int
            or not 1 <= max_search_workers <= optimizer_mod.MAX_SEARCH_WORKERS
            or manifest.get("split_ready") is not True
            or (optimization and optimization.get("campaign") != expected_campaign)
            or (optimization and optimization.get("baseline_strategy_hash")
                != manifest.get("baseline_strategy_hash"))
            or (optimization and optimization.get("max_search_paths")
                != manifest.get("max_search_paths"))
            or (optimization and optimization.get("max_search_workers")
                != max_search_workers)):
        raise HeldoutRefused("Robust04 held-out campaign is not frozen")
    if manifest.get("heldout_authorized") is not True:
        raise HeldoutRefused("held-out execution is not authorized")
    if (not isinstance(manifest.get("qrels_test_sha256"), str)
            or not isinstance(manifest.get("expected_snapshot"), str)
            or not manifest.get("expected_snapshot")
            or not isinstance(manifest.get("baseline_strategy_hash"), str)):
        raise HeldoutRefused("Robust04 held-out manifest is incomplete")
    if not isinstance(best, dict) or not isinstance(baseline, dict):
        raise HeldoutRefused("frozen strategy input is invalid")
    if best.get("campaign") != expected_campaign:
        raise HeldoutRefused("selected candidate provenance mismatch")
    try:
        budgets = manifest.get("budgets", {})
        candidate_strategy = compiler_mod.validate_strategy(
            best["strategy"], budgets=budgets)
        candidate_hash = compiler_mod.strategy_hash(candidate_strategy)
        baseline_strategy = compiler_mod.validate_strategy(
            baseline, budgets=budgets)
        baseline_hash = compiler_mod.strategy_hash(baseline_strategy)
    except Exception:
        raise HeldoutRefused("frozen strategy input is invalid") from None
    if not isinstance(best.get("strategy_hash"), str) or (
            best["strategy_hash"] != candidate_hash):
        raise HeldoutRefused("selected candidate strategy hash mismatch")
    expected_baseline = manifest["baseline_strategy_hash"]
    if expected_baseline != baseline_hash:
        raise HeldoutRefused("frozen baseline strategy hash mismatch")
    # If the freeze artifact carries dev provenance, bind it to this snapshot
    # and to the frozen dev-qrels digest as well.
    if ("corpus_snapshot" in best
            and best["corpus_snapshot"] != manifest["expected_snapshot"]):
        raise HeldoutRefused("selected candidate snapshot provenance mismatch")
    if ("qrels_sha256" in best and manifest.get("qrels_dev_sha256")
            and best["qrels_sha256"] != manifest["qrels_dev_sha256"]):
        raise HeldoutRefused("selected candidate dev provenance mismatch")
    return baseline_hash, candidate_hash


def _aggregate_only(result: dict) -> dict:
    """Strip evaluator topic rows and retain only bounded aggregate fields."""
    return {
        "metrics": dict(result.get("aggregate", {})),
        "counts": {
            "topics": int(result.get("n_topics", 0)),
            "scored": int(result.get("n_scored", 0)),
            "excluded_or_disqualified": int(
                result.get("n_excluded_or_disqualified", 0)),
        },
        "latency_s": dict(result.get("latency_s", {})),
        "metric_engine": dict(result.get("metric_engine", {})),
    }


def _write_marker(marker: Path, payload: dict) -> None:
    encoded = (json.dumps(payload, sort_keys=True, indent=2,
                          ensure_ascii=False) + "\n").encode("utf-8")
    try:
        fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as output:
            output.write(encoded)
            output.flush()
            os.fsync(output.fileno())
    except FileExistsError:
        raise HeldoutRefused("held-out one-shot marker already exists") from None
    except Exception:
        raise HeldoutRefused("aggregate result could not be committed") from None


def run_heldout(
    *,
    qrels_path,
    members_path,
    corpus_root,
    manifest_path,
    baseline_path,
    best_path,
    idf_cache_path,
    search_fn=None,
    coverage_search_fn=None,
    use_ir_measures=None,
) -> dict:
    """Run baseline and selected candidate once, writing only aggregates."""
    out_dir = HELDOUT_OUTPUT_DIR
    marker = out_dir / HELDOUT_MARKER
    try:
        if not out_dir.is_dir():
            raise HeldoutRefused("fixed held-out output directory is unavailable")
        directory_fd = os.open(out_dir, os.O_RDONLY)
        try:
            # Serializes concurrent launch attempts without creating a
            # pre-evaluation marker or any extra persistent artifact.
            fcntl.flock(directory_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(directory_fd)
            raise HeldoutRefused("held-out evaluation is already in progress") from None
        try:
            if marker.exists():
                raise HeldoutRefused("held-out one-shot marker already exists")
            manifest = _read_json(manifest_path)
            best = _read_json(best_path)
            baseline_raw = _read_json(baseline_path)
            if isinstance(baseline_raw, dict) and "strategy" in baseline_raw:
                baseline_raw = baseline_raw["strategy"]
            baseline_hash, candidate_hash = _validate_manifest(
                manifest, best, baseline_raw)
            max_search_workers = manifest["max_search_workers"]
            try:
                qrels_bytes = Path(qrels_path).read_bytes()
                members_bytes = Path(members_path).read_bytes()
                raw_qrels = json.loads(qrels_bytes.decode("utf-8"))
                raw_members = json.loads(members_bytes.decode("utf-8"))
                qrels = _normalize_qrels(raw_qrels, raw_members)
                members = _normalize_members(
                    raw_members)
            except HeldoutRefused:
                raise
            except Exception:
                raise HeldoutRefused("private input could not be read") from None
            qrels_sha256 = _sha256_bytes(qrels_bytes)
            if qrels_sha256 != manifest["qrels_test_sha256"]:
                raise HeldoutRefused("held-out qrels hash mismatch")

            root = Path(corpus_root)
            if not root.is_dir():
                raise HeldoutRefused("authorized corpus root is unavailable")
            try:
                snapshot = benchmark_mod.corpus_snapshot(
                    root, include_files=False)
            except Exception:
                raise HeldoutRefused("authorized corpus snapshot failed") from None
            if snapshot.get("digest") != manifest["expected_snapshot"]:
                raise HeldoutRefused("authorized corpus snapshot mismatch")

            config = benchmark_mod.manifest_config(manifest)
            if (not math.isfinite(config.required_coverage)
                    or not 0.0 <= config.required_coverage <= 1.0):
                raise HeldoutRefused("frozen coverage requirement is invalid")
            search_result_limit = manifest.get("max_search_paths")
            if (type(search_result_limit) is not int
                    or search_result_limit != config.k + 1):
                raise HeldoutRefused("frozen search result cap is invalid")
            try:
                idf = features_mod.load_idf_cache(
                    idf_cache_path,
                    corpus_snapshot=snapshot["digest"],
                    repo_root=Path(__file__).resolve().parents[2],
                    corpus_root=root,
                )
            except Exception:
                raise HeldoutRefused("dev IDF cache is unavailable or mismatched") from None
            try:
                coverage = probe_mod.measure_coverage(
                    root, members,
                    interval_s=float(manifest.get("coverage_interval_s", 5.0)),
                    timeout_s=float(manifest.get("coverage_timeout_s", 180.0)),
                    max_workers=int(manifest.get("coverage_workers", 1)),
                    batch_size=int(manifest.get("coverage_batch_size", 1)),
                    search_fn=coverage_search_fn)
            except Exception:
                raise HeldoutRefused("private-member coverage check failed") from None
            coverage_value = float(coverage.get("coverage", 0.0))
            if (not math.isfinite(coverage_value)
                    or not 0.0 <= coverage_value <= 1.0
                    or coverage_value < config.required_coverage):
                raise HeldoutRefused("private-member coverage is below requirement")

            corpus_texts = benchmark_mod.CorpusTextStore(root)
            adapter = search_fn or partial(
                spotlight_mod.search, max_paths=search_result_limit
            )
            executions = {}
            for label, strategy in (
                    ("baseline", baseline_raw),
                    ("candidate", best["strategy"])):
                try:
                    executed = optimizer_mod._execute_strategy(
                        strategy, dev_qrels=qrels,
                        corpus_texts=corpus_texts, corpus_root=root,
                        search_fn=adapter, k=config.k, idf=idf,
                        max_search_workers=max_search_workers)
                    ranks, _queries, latencies, _errors, num_queries, _expansions = executed
                    executions[label] = optimizer_mod._score_rankings(
                        ranks, latencies, qrels, manifest,
                        corpus_snapshot=snapshot["digest"],
                        coverage=coverage_value,
                        use_ir_measures=use_ir_measures,
                        num_queries=num_queries)
                except Exception:
                    raise HeldoutRefused("held-out evaluation failed") from None

            result = {
                "one_shot": True,
                "idf_source": "dev-global-cache",
                "max_search_paths": search_result_limit,
                "hashes": {
                    "qrels_sha256": qrels_sha256,
                    "members_sha256": _sha256_bytes(members_bytes),
                    "corpus_snapshot": snapshot["digest"],
                    "baseline_strategy_sha256": baseline_hash,
                    "candidate_strategy_sha256": candidate_hash,
                },
                "counts": {
                    "members": len(members["files"]),
                    "topics": len(qrels),
                    "coverage_found": int(coverage.get("found", 0)),
                    "coverage_total": int(coverage.get("total", 0)),
                },
                "coverage": coverage_value,
                "metrics": {
                    "baseline": _aggregate_only(executions["baseline"]),
                    "candidate": _aggregate_only(executions["candidate"]),
                },
                "os": {
                    "system": platform.system(),
                    "release": platform.release(),
                    "version": platform.version(),
                    "python": platform.python_version(),
                    "spotlight_lab": __version__,
                },
            }
            _write_marker(marker, result)
            return result
        finally:
            os.close(directory_fd)
    except HeldoutRefused:
        raise
    except Exception:
        # Never expose arbitrary OS/library exception strings: they may
        # include private paths, document IDs, or query text.
        raise HeldoutRefused("held-out evaluation failed") from None
