"""Resumable dev-only runner for the Robust04 covering design (issue #7).

This module is additive to the existing full-cartesian runner. It scores the
fixed 3,531-strategy covering design from :mod:`robust04_covering` in stable
ordinal order with:

- workspace-root/private dev inputs and snapshot-bound IDF cache under
  ``runs/robust04-covering-dev-v1/`` (never repo or corpus);
- an owner-only SQLite cache keyed by the adapter-visible request (snapshot,
  exact query bytes, scope, path cap, timeout, adapter protocol); identical raw
  results are reused across inputs/phases and every strategy is still scored;
- durable contiguous shard checkpoints plus an append-only aggregate log
  validated against a run fingerprint on resume;
- aggregate-only metrics, exact numerators/denominators, paired baseline
  cross-tabs, a Hit@1-first selection key over complete strategies, and a
  separate max-Candidate-Hit@100 tracker.

Latency-gate semantics (runner-level, frozen evaluator unchanged):
Spotlight searches use a per-query timeout (30s). The optimizer sums
per-query search latency plus extraction time into one per-topic
``latency_s`` value. ``_scoring_manifest`` therefore scales the scoring
``query_timeout_s`` to ``max_queries_per_topic * query_timeout_s``
(8 * 30s = 240s) so a topic whose individual queries each respect the
per-query timeout is never disqualified because of summed latency. The
frozen base manifest and ``evaluator._gate_topic`` are unchanged; only the
runner-supplied scoring copy carries the scaled gate. Query-cache keys keep
the per-query 30s timeout dimension, so the private query cache remains
reusable across this fix.

Selection completeness: ``best`` (Hit@1-first) and ``best_hit100``
(max Candidate Hit@100) only consider complete outcomes
(``n_scored == expected`` dev inputs, ``coverage == 1.0``,
``status != "error"``). ``scored-with-errors`` (some per-topic adapter
errors but a full denominator) is eligible and ranks below error-free
peers through the errors/timeouts tie-breakers. Whole-strategy exceptions
(``status == "error"``) increment ``error_strategies`` only; per-topic
adapter errors increment the separate ``errors``/``timeouts`` counters.
Exclusion accounting is aggregate-only (``exclusions_by_reason`` counts,
no topic IDs/paths/terms/queries).

The runner never opens held-out inputs/artifacts, never writes outside the
workspace, and only emits aggregate counts/metrics or public schema values.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import os
import platform
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
from concurrent.futures import Future
from pathlib import Path
from typing import Any, Callable, Iterable

from . import compiler, robust04_covering

CAMPAIGN = robust04_covering.DESIGN_ID
DEFAULT_WORKSPACE = Path.home() / "Documents" / "kaseifu-benchmark"
DEFAULT_CHECKPOINT_EVERY = 100
MIN_FREE_BYTES = 2 * 1024**3
CACHE_KEY_VERSION = 1
ADAPTER_PROTOCOL = "mdfind -onlyin CLI;Spotlight SearchResult/v2"
EXECUTION_SETTINGS = {
    "adapter": "mdfind -onlyin",
    "adapter_protocol": ADAPTER_PROTOCOL,
    "timeout_s": 30.0,
    "workers": 4,
    "max_paths": 101,
    "K": 100,
}


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_digest(value: Any) -> str:
    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class AdapterSearchError(RuntimeError):
    """Typed adapter failure retained as a per-topic error, never an empty hit."""

    def __init__(self, *, returncode: int, timed_out: bool):
        self.returncode = returncode
        self.timed_out = timed_out
        status = "timeout" if timed_out else f"exit-{returncode}"
        super().__init__(f"Spotlight adapter failed ({status})")


def _strict_search_once(search_fn, root_path: Path, query: str) -> tuple[list[str], float]:
    """Run one compiler-output query and keep non-success as an error."""
    result = search_fn(root_path, query)
    timed_out = bool(getattr(result, "timed_out", False))
    returncode = getattr(result, "returncode", 0)
    if returncode is None:
        returncode = 0
    if timed_out or returncode != 0:
        raise AdapterSearchError(returncode=int(returncode), timed_out=timed_out)
    latency = float(getattr(result, "latency_s", 0.0) or 0.0)
    rels: list[str] = []
    seen: set[str] = set()
    root_resolved = Path(root_path).resolve()
    for abspath in getattr(result, "paths", []) or []:
        try:
            rel = Path(abspath).resolve().relative_to(root_resolved).as_posix()
        except (ValueError, OSError):
            continue
        if rel not in seen:
            seen.add(rel)
            rels.append(rel)
    return rels, latency


def query_cache_key(
    *,
    corpus_snapshot: str,
    index_snapshot: str,
    query: str,
    root_scope: str,
    scope_hash: str,
    path_cap: int,
    timeout_s: float,
    adapter_protocol: str = ADAPTER_PROTOCOL,
) -> str:
    """Hash adapter-visible retrieval inputs to an exact-result cache key."""
    return _canonical_digest({
        "cache_version": CACHE_KEY_VERSION,
        "corpus_snapshot": corpus_snapshot,
        "index_snapshot": index_snapshot,
        "query_utf8_hex": query.encode("utf-8").hex(),
        "root_scope": root_scope,
        "scope_hash": scope_hash,
        "path_cap": path_cap,
        "timeout_s": float(timeout_s),
        "adapter_protocol": adapter_protocol,
    })


class PrivateCoveringQueryCache:
    """Owner-only SQLite cache; raw scoped relpaths never leave this object."""

    def __init__(
        self,
        path: Path,
        *,
        corpus_snapshot: str,
        index_snapshot: str,
        corpus_root: Path,
        adapter_protocol: str = ADAPTER_PROTOCOL,
        timeout_s: float = EXECUTION_SETTINGS["timeout_s"],
        path_cap: int = EXECUTION_SETTINGS["max_paths"],
    ):
        self.path = Path(path)
        _ensure_workspace_reserve(self.path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.path.parent, 0o700)
        if self.path.is_symlink():
            raise ValueError("private query cache must not be a symlink")
        self.corpus_snapshot = corpus_snapshot
        self.index_snapshot = index_snapshot
        self.corpus_root = Path(corpus_root)
        self.root_scope = str(self.corpus_root.resolve())
        self.scope_hash = _canonical_digest({"scope": self.root_scope})
        self.adapter_protocol = adapter_protocol
        self.timeout_s = float(timeout_s)
        self.path_cap = int(path_cap)
        self.connection = sqlite3.connect(self.path, check_same_thread=False)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA synchronous=FULL")
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS results ("
            "cache_key TEXT PRIMARY KEY, result_json TEXT NOT NULL, "
            "latency_s REAL NOT NULL)"
        )
        self.connection.commit()
        os.chmod(self.path, 0o600)
        self.lock = threading.Lock()
        self.inflight_lock = threading.Lock()
        self.inflight: dict[str, Future] = {}
        self.hits = 0
        self.misses = 0
        self._search_fn = None

    def _cache_key(self, query: str) -> str:
        return query_cache_key(
            corpus_snapshot=self.corpus_snapshot,
            index_snapshot=self.index_snapshot,
            query=query,
            root_scope=self.root_scope,
            scope_hash=self.scope_hash,
            path_cap=self.path_cap,
            timeout_s=self.timeout_s,
            adapter_protocol=self.adapter_protocol,
        )

    def search(
        self,
        root: Path,
        query: str,
        *,
        source: str = "",
        phase: str = "",
        feedback_state=None,
    ) -> tuple[list[str], float]:
        """Return exact raw relpaths/latency, reusing identical query results.

        ``source``, ``phase`` and ``feedback_state`` are accepted for the
        optimizer search-cache interface; they affect post-retrieval context,
        not the raw adapter output, so they are not key dimensions.
        """
        request_root = str(Path(root).resolve())
        if request_root != self.root_scope:
            raise ValueError("query cache request root differs from its bound scope")
        key = self._cache_key(query)
        with self.inflight_lock:
            future = self.inflight.get(key)
            owner = future is None
            if owner:
                future = Future()
                self.inflight[key] = future
        if not owner:
            result = future.result()
            with self.lock:
                self.hits += 1
            return result
        try:
            with self.lock:
                row = self.connection.execute(
                    "SELECT result_json, latency_s FROM results WHERE cache_key=?",
                    (key,),
                ).fetchone()
                if row is not None:
                    try:
                        cached = json.loads(row[0])
                    except (TypeError, json.JSONDecodeError):
                        cached = None
                    if (
                        isinstance(cached, dict)
                        and cached.get("status") == "success"
                        and isinstance(cached.get("paths"), list)
                        and all(isinstance(value, str) for value in cached["paths"])
                    ):
                        self.hits += 1
                        result = (cached["paths"], float(row[1]))
                        future.set_result(result)
                        return result
                    self.connection.execute(
                        "DELETE FROM results WHERE cache_key=?", (key,)
                    )
                    self.connection.commit()
                self.misses += 1
            if self._search_fn is None:
                raise RuntimeError("query cache search function is not configured")
            relpaths, latency = _strict_search_once(self._search_fn, root, query)
            _ensure_workspace_reserve(self.path)
            with self.lock:
                self.connection.execute(
                    "INSERT OR REPLACE INTO results(cache_key,result_json,latency_s) VALUES(?,?,?)",
                    (
                        key,
                        json.dumps(
                            {"status": "success", "paths": relpaths},
                            separators=(",", ":"),
                        ),
                        float(latency),
                    ),
                )
                self.connection.commit()
            result = (relpaths, float(latency))
            future.set_result(result)
            return result
        except BaseException as error:
            try:
                future.set_exception(error)
            except Exception:
                pass
            raise
        finally:
            with self.inflight_lock:
                if self.inflight.get(key) is future:
                    self.inflight.pop(key, None)

    @property
    def search_fn(self):
        return self._search_fn

    @search_fn.setter
    def search_fn(self, value):
        self._search_fn = value

    def close(self) -> None:
        self.connection.commit()
        self.connection.close()
        if self.path.exists():
            os.chmod(self.path, 0o600)


def _atomic_private_text(path: Path, text: str) -> None:
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            os.chmod(temporary, 0o600)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
        os.chmod(path, 0o600)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def _atomic_private_json(path: Path, payload: dict) -> None:
    _atomic_private_text(
        path, json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n"
    )


class CapacityLimitError(RuntimeError):
    """Stop before private cache/output writes consume the workspace reserve."""

    campaign_fatal = True


def _ensure_workspace_reserve(path: Path) -> None:
    if shutil.disk_usage(path.parent).free < MIN_FREE_BYTES:
        raise CapacityLimitError("workspace capacity reserve reached")


def _within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def shard_ranges(total: int, shard_count: int) -> tuple[tuple[int, int], ...]:
    if type(total) is not int or total < 0:
        raise ValueError("total must be a non-negative integer")
    if type(shard_count) is not int or shard_count <= 0:
        raise ValueError("shard_count must be a positive integer")
    quotient, remainder = divmod(total, shard_count)
    ranges = []
    start = 0
    for shard in range(shard_count):
        stop = start + quotient + (1 if shard < remainder else 0)
        ranges.append((start, stop))
        start = stop
    return tuple(ranges)


def verify_shard_union(ranges: Iterable[tuple[int, int]], total: int) -> bool:
    ordered = sorted(ranges)
    cursor = 0
    for start, stop in ordered:
        if start != cursor or stop < start:
            return False
        cursor = stop
    return cursor == total


def verify_completed_counts(
    completed_by_shard: dict[int, int],
    ranges: Iterable[tuple[int, int]],
    total: int,
) -> bool:
    ordered_ranges = tuple(ranges)
    if not verify_shard_union(ordered_ranges, total):
        return False
    expected_shards = set(range(len(ordered_ranges)))
    if not set(completed_by_shard).issubset(expected_shards):
        return False
    return all(
        completed_by_shard.get(index, 0) == stop - start
        for index, (start, stop) in enumerate(ordered_ranges)
    ) and sum(completed_by_shard.values()) == total


def _empty_aggregate() -> dict:
    return {
        "strategy_outcomes": 0,
        # Whole-strategy exceptions only (row status == "error"). Per-topic
        # adapter failures are counted separately in errors/timeouts and do
        # not increment this counter.
        "error_strategies": 0,
        "scored_input_outcomes": 0,
        "excluded_inputs": 0,
        # Aggregate-only exclusion counts by evaluator reason string (no
        # topic IDs/paths/terms/queries). Example keys:
        # "budget-exceeded:latency ...", "budget-exceeded:queries ...",
        # "no-relevant", "missing-qrels".
        "exclusions_by_reason": {},
        "coverage_sum": 0.0,
        "coverage_observations": 0,
        "hit1_hits": 0,
        "candidate_hit_k_hits": 0,
        "mrr_sum": 0.0,
        "zero_candidates": 0,
        "errors": 0,
        "timeouts": 0,
        "latency_sum_s": 0.0,
        "latency_observations": 0,
        "cache_hits": 0,
        "cache_misses": 0,
        "best": None,
        # Max Candidate Hit@100 among complete strategies (Hit@100-first
        # ordering; see _select_best_hit100). Reported alongside best.
        "best_hit100": None,
        "baseline": None,
    }


def _percentile_ceil(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(fraction * len(ordered)) - 1)
    return ordered[index]


def _privacy_safe_outcome(
    ordinal: int,
    strategy_id: str,
    strategy: dict,
    scored: dict,
    errors: dict,
    cache_before: tuple[int, int],
    cache_after: tuple[int, int],
    paired: dict | None,
    rankings: dict,
    *,
    coverage: float,
    latencies: dict | None = None,
    k: int = 100,
) -> dict:
    """Project evaluator output to aggregate-only, privacy-safe strategy metrics.

    ``evaluate_campaign`` does not echo campaign coverage. The caller supplies
    the preflight-verified coverage explicitly so outcomes never record a
    spurious 0.0.

    Exclusion accounting is aggregate-only: ``exclusions_by_reason`` copies
    the evaluator's per-reason counts (reason string -> count) without topic
    IDs, paths, terms, queries, or rankings.
    """
    aggregate = scored.get("aggregate", {})
    n_scored = int(scored.get("n_scored") or 0)
    error_count = sum(bool(value) for value in errors.values())
    timeout_count = sum(
        "timeout" in str(value).lower()
        for value in errors.values()
        if value
    )
    hit_metric = f"Hit@{k}"
    mrr_metric = f"MRR@{k}"
    topic_rows = [
        row for row in scored.get("topics", [])
        if isinstance(row, dict) and row.get("status") == "scored"
    ]

    def numeric_metric(name: str) -> float | None:
        value = aggregate.get(name)
        return float(value) if isinstance(value, (int, float)) and math.isfinite(value) else None

    def exact_hits(name: str) -> int | None:
        values = [row.get("metrics", {}).get(name) for row in topic_rows]
        if not values or any(
            not isinstance(value, (int, float)) or not math.isfinite(value)
            for value in values
        ):
            return None
        return sum(value > 0 for value in values)

    hit1_rate = numeric_metric("Hit@1")
    hitk_rate = numeric_metric(hit_metric)
    mrr = numeric_metric(mrr_metric)
    primary = {
        "metric": "Hit@1",
        "rate": hit1_rate,
        "hits": exact_hits("Hit@1"),
        "n": n_scored,
    }
    candidate = {
        "metric": f"Candidate Hit@{k}",
        "rate": hitk_rate,
        "hits": exact_hits(hit_metric),
        "n": n_scored,
    }
    if latencies is not None:
        successful = sorted(
            float(value)
            for topic_id, value in latencies.items()
            if not errors.get(topic_id)
            and isinstance(value, (int, float))
            and math.isfinite(value)
        )
        latency_n = len(successful)
        latency = {
            "n": latency_n,
            "mean": (sum(successful) / latency_n) if latency_n else None,
            "p50": _percentile_ceil(successful, 0.50),
            "p95": _percentile_ceil(successful, 0.95),
        }
    else:
        latency_summary = scored.get("latency_s", {})
        latency_n = int(latency_summary.get("n", n_scored) or 0)
        latency = {
            "n": latency_n,
            "mean": latency_summary.get("mean"),
            "p50": latency_summary.get("p50"),
            "p95": latency_summary.get("p95"),
        }
    raw_reasons = scored.get("exclusions_by_reason", {})
    exclusions_by_reason: dict[str, int] = {}
    if isinstance(raw_reasons, dict):
        for reason, count in raw_reasons.items():
            if isinstance(reason, str) and isinstance(count, int) and count > 0:
                exclusions_by_reason[reason] = count
    return {
        "ordinal": ordinal,
        "strategy_id": strategy_id,
        "strategy_hash": compiler.strategy_hash(strategy),
        "status": "scored" if not error_count else "scored-with-errors",
        "primary_Hit@1": primary,
        "candidate_Hit@K": candidate,
        "Hit@100_secondary": dict(candidate),
        "MRR@100": mrr,
        "n_scored": n_scored,
        "n_excluded": int(scored.get("n_excluded_or_disqualified") or 0),
        "exclusions_by_reason": exclusions_by_reason,
        "coverage": float(coverage),
        "zero_candidates": sum(not ranking for ranking in rankings.values()),
        "errors": error_count,
        "timeouts": timeout_count,
        "latency_n": latency_n,
        "latency_s": latency,
        "paired_baseline": paired,
        "cache_hits": cache_after[0] - cache_before[0],
        "cache_misses": cache_after[1] - cache_before[1],
    }


def _accumulate_outcome(
    aggregate: dict, row: dict, *, expected_n: int | None = None
) -> dict:
    """Fold one privacy-safe outcome into cumulative shard aggregates.

    ``error_strategies`` counts whole-strategy exceptions only
    (``row status == "error"``). Per-topic adapter failures stay in the
    separate ``errors``/``timeouts`` counters. ``exclusions_by_reason``
    accumulates aggregate-only evaluator exclusion counts.
    """
    if expected_n is None:
        expected_n = int(robust04_covering.DEV_INPUTS)
    updated = dict(aggregate)
    # Tolerate aggregates persisted before best_hit100/exclusions_by_reason
    # existed (e.g. in-memory migration in tests); fresh aggregates from
    # _empty_aggregate already carry both keys.
    if not isinstance(updated.get("exclusions_by_reason"), dict):
        updated["exclusions_by_reason"] = {}
    else:
        updated["exclusions_by_reason"] = dict(updated["exclusions_by_reason"])
    if "best_hit100" not in updated:
        updated["best_hit100"] = None
    updated["strategy_outcomes"] += 1
    updated["errors"] += int(row.get("errors", 0))
    updated["timeouts"] += int(row.get("timeouts", 0))
    updated["zero_candidates"] += int(row.get("zero_candidates", 0))
    updated["cache_hits"] += int(row.get("cache_hits", 0))
    updated["cache_misses"] += int(row.get("cache_misses", 0))
    updated["excluded_inputs"] += int(row.get("n_excluded", 0))
    row_reasons = row.get("exclusions_by_reason", {})
    if isinstance(row_reasons, dict):
        merged = updated["exclusions_by_reason"]
        for reason, count in row_reasons.items():
            if isinstance(reason, str) and isinstance(count, int) and count > 0:
                merged[reason] = int(merged.get(reason, 0)) + count
    coverage = row.get("coverage")
    if isinstance(coverage, (int, float)) and math.isfinite(coverage):
        updated["coverage_sum"] += float(coverage)
        updated["coverage_observations"] += 1
    if row.get("status") == "error":
        updated["error_strategies"] += 1
        return updated
    n_scored = int(row.get("n_scored", 0))
    updated["scored_input_outcomes"] += n_scored
    hit1 = row.get("primary_Hit@1", {}).get("hits")
    hitk = row.get("candidate_Hit@K", {}).get("hits")
    if isinstance(hit1, int):
        updated["hit1_hits"] += hit1
    if isinstance(hitk, int):
        updated["candidate_hit_k_hits"] += hitk
    mrr = row.get("MRR@100")
    if isinstance(mrr, (int, float)) and math.isfinite(mrr):
        updated["mrr_sum"] += float(mrr) * n_scored
    latency = (row.get("latency_s") or {}).get("mean")
    if isinstance(latency, (int, float)) and math.isfinite(latency):
        latency_n = int(row.get("latency_n", n_scored))
        updated["latency_sum_s"] += float(latency) * latency_n
        updated["latency_observations"] += latency_n
    updated["best"] = _select_best(
        updated.get("best"), row, expected_n=int(expected_n)
    )
    updated["best_hit100"] = _select_best_hit100(
        updated.get("best_hit100"), row, expected_n=int(expected_n)
    )
    return updated


def _is_complete_outcome(row: dict, expected_n: int) -> bool:
    """Eligibility for best/best_hit100 selection.

    A strategy is complete when it scored the full expected denominator
    (``n_scored == expected_n``), carries the preflight-verified coverage
    (``coverage == 1.0``), and did not fail as a whole
    (``status != "error"``). ``scored-with-errors`` is eligible: per-topic
    adapter errors keep the full denominator but rank below error-free
    peers via the errors/timeouts tie-breakers.
    """
    if not isinstance(row, dict):
        return False
    if row.get("status") == "error":
        return False
    try:
        n_scored = int(row.get("n_scored", -1))
    except (TypeError, ValueError):
        return False
    if n_scored != int(expected_n):
        return False
    coverage = row.get("coverage")
    if not isinstance(coverage, (int, float)) or not math.isfinite(coverage):
        return False
    return float(coverage) == 1.0


def _select_best(
    current: dict | None, candidate: dict, *, expected_n: int | None = None
) -> dict | None:
    """Hit@1-first selection among complete strategies only.

    Incomplete candidates (fewer than ``expected_n`` scored inputs,
    coverage != 1.0, or whole-strategy error) never displace a complete
    best and never become best on their own. ``expected_n`` defaults to
    the frozen 80-input dev denominator; synthetic tests pass their own
    denominator explicitly.
    """
    if expected_n is None:
        expected_n = int(robust04_covering.DEV_INPUTS)
    candidate_ok = _is_complete_outcome(candidate, int(expected_n))
    current_ok = (
        _is_complete_outcome(current, int(expected_n))
        if current is not None else False
    )
    if not candidate_ok:
        return current
    if current is None or not current_ok:
        return candidate

    def key(row: dict) -> tuple:
        hit1 = (row.get("primary_Hit@1") or {}).get("rate")
        hitk = (row.get("candidate_Hit@K") or {}).get("rate")
        mrr = row.get("MRR@100")
        latency = (row.get("latency_s") or {}).get("mean")
        return (
            -1.0 if hit1 is None else hit1,
            -1.0 if hitk is None else hitk,
            -1.0 if mrr is None else mrr,
            -int(row.get("errors", 0)),
            -int(row.get("timeouts", 0)),
            -(float("inf") if latency is None else latency),
        )
    return candidate if key(candidate) > key(current) else current


def _select_best_hit100(
    current: dict | None, candidate: dict, *, expected_n: int | None = None
) -> dict | None:
    """Max-Candidate-Hit@100 selection among complete strategies only.

    Ordering prefers higher Candidate Hit@100 rate, then exact hit count,
    n_scored/coverage, then MRR@100, then fewer errors/timeouts, then lower
    successful-input latency. Completeness uses the same rule as
    :func:`_select_best` (``scored-with-errors`` eligible).
    """
    if expected_n is None:
        expected_n = int(robust04_covering.DEV_INPUTS)
    candidate_ok = _is_complete_outcome(candidate, int(expected_n))
    current_ok = (
        _is_complete_outcome(current, int(expected_n))
        if current is not None else False
    )
    if not candidate_ok:
        return current
    if current is None or not current_ok:
        return candidate

    def key(row: dict) -> tuple:
        candidate_block = row.get("candidate_Hit@K") or {}
        hitk_rate = candidate_block.get("rate")
        hitk_hits = candidate_block.get("hits")
        mrr = row.get("MRR@100")
        latency = (row.get("latency_s") or {}).get("mean")
        try:
            n_scored = int(row.get("n_scored", 0))
        except (TypeError, ValueError):
            n_scored = 0
        try:
            coverage = float(row.get("coverage", 0.0))
        except (TypeError, ValueError):
            coverage = 0.0
        return (
            -1.0 if hitk_rate is None else float(hitk_rate),
            -1 if not isinstance(hitk_hits, int) else hitk_hits,
            n_scored,
            coverage,
            -1.0 if mrr is None else float(mrr),
            -int(row.get("errors", 0)),
            -int(row.get("timeouts", 0)),
            -(float("inf") if latency is None else float(latency)),
        )
    return candidate if key(candidate) > key(current) else current


class CoveringShardJournal:
    """Append-only aggregate log with atomic contiguous checkpoints."""

    def __init__(
        self,
        directory: Path,
        shard: int,
        start: int,
        stop: int,
        total: int,
        *,
        campaign: str,
        fingerprint: str,
    ):
        if (
            type(start) is not int
            or type(stop) is not int
            or type(total) is not int
            or not 0 <= start <= stop <= total
        ):
            raise ValueError("invalid shard range")
        self.directory = Path(directory)
        self.log_path = self.directory / f"shard-{shard:05d}.covering.jsonl"
        self.checkpoint_path = self.directory / f"shard-{shard:05d}.covering.checkpoint.json"
        self.start, self.stop, self.total = start, stop, total
        self.shard = shard
        self.campaign = campaign
        self.fingerprint = fingerprint
        self.completed = 0
        self.aggregate = _empty_aggregate()
        self.has_checkpoint = False
        if self.log_path.exists():
            with self.log_path.open("r+b") as stream:
                while line := stream.readline():
                    line_start = stream.tell() - len(line)
                    if not line.endswith(b"\n"):
                        stream.truncate(line_start)
                        stream.flush()
                        os.fsync(stream.fileno())
                        break
                    try:
                        row = json.loads(line.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        stream.truncate(line_start)
                        stream.flush()
                        os.fsync(stream.fileno())
                        break
                    if not isinstance(row, dict) or "next_ordinal" not in row:
                        continue
                    if row.get("campaign") != campaign:
                        raise ValueError("aggregate checkpoint campaign mismatch")
                    if row.get("fingerprint") != fingerprint:
                        raise ValueError("aggregate checkpoint fingerprint mismatch")
                    if row.get("first_ordinal") != start + self.completed:
                        raise ValueError("aggregate checkpoints are not contiguous")
                    next_ordinal = row.get("next_ordinal")
                    if (
                        type(next_ordinal) is not int
                        or next_ordinal <= start + self.completed
                        or next_ordinal > stop
                    ):
                        raise ValueError("aggregate checkpoint range is invalid")
                    if (
                        row.get("shard") != shard
                        or row.get("completed") != next_ordinal - start
                        or not isinstance(row.get("aggregate"), dict)
                    ):
                        raise ValueError("aggregate checkpoint contents are invalid")
                    self.completed = next_ordinal - start
                    self.aggregate = row["aggregate"]
                    self.has_checkpoint = True
        if self.completed > stop - start:
            raise ValueError("shard aggregate log is not a contiguous prefix")
        self.next_ordinal = start + self.completed
        if self.checkpoint_path.exists():
            checkpoint = json.loads(self.checkpoint_path.read_text(encoding="utf-8"))
            if (
                checkpoint.get("shard") != shard
                or checkpoint.get("campaign") != campaign
                or checkpoint.get("fingerprint") != fingerprint
                or checkpoint.get("range") != [start, stop]
                or checkpoint.get("completed") != self.completed
                or checkpoint.get("next_ordinal") != self.next_ordinal
                or checkpoint.get("aggregate") != self.aggregate
            ):
                raise ValueError("shard checkpoint does not match its log")

    def append_checkpoint(self, next_ordinal: int, aggregate: dict) -> None:
        first_ordinal = self.next_ordinal
        if (
            type(next_ordinal) is not int
            or not first_ordinal < next_ordinal <= self.stop
        ):
            raise ValueError("aggregate checkpoint is not the next contiguous range")
        _ensure_workspace_reserve(self.log_path)
        with self.log_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({
                "campaign": self.campaign,
                "fingerprint": self.fingerprint,
                "shard": self.shard,
                "first_ordinal": first_ordinal,
                "next_ordinal": next_ordinal,
                "completed": next_ordinal - self.start,
                "aggregate": aggregate,
            }, sort_keys=True, separators=(",", ":")) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(self.log_path, 0o600)
        self.completed = next_ordinal - self.start
        self.next_ordinal = next_ordinal
        self.aggregate = aggregate
        self.has_checkpoint = True
        _atomic_private_json(self.checkpoint_path, {
            "campaign": self.campaign,
            "fingerprint": self.fingerprint,
            "shard": self.shard,
            "range": [self.start, self.stop],
            "next_ordinal": self.next_ordinal,
            "completed": self.completed,
            "complete": self.next_ordinal == self.stop,
            "aggregate": aggregate,
        })


def _campaign_config() -> dict:
    """Load and validate the frozen covering campaign config."""
    repo_root = _repo_root()
    config_path = repo_root / "configs" / "optimize-robust04-covering-dev-v1.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if config.get("campaign") != CAMPAIGN:
        raise ValueError("covering campaign config identity mismatch")
    if config.get("split") != "dev":
        raise ValueError("covering campaign must remain dev-only")
    if config.get("dev_inputs") != robust04_covering.DEV_INPUTS:
        raise ValueError("covering campaign dev input target mismatch")
    execution = config.get("execution", {})
    if (
        execution.get("mode") != "deterministic-covering"
        or execution.get("strategy_limit") != robust04_covering.EXPECTED_STRATEGY_COUNT
        or execution.get("wallclock_limit_s") is not None
        or execution.get("no_silent_truncation") is not True
    ):
        raise ValueError("covering campaign execution policy mismatch")
    if config.get("max_search_workers") != EXECUTION_SETTINGS["workers"]:
        raise ValueError("covering campaign workers differ from frozen settings")
    if config.get("max_search_paths") != EXECUTION_SETTINGS["max_paths"]:
        raise ValueError("covering campaign path cap differs from frozen settings")
    if float(config.get("query_timeout_s", 0)) != EXECUTION_SETTINGS["timeout_s"]:
        raise ValueError("covering campaign timeout differs from frozen settings")
    if config.get("k") != EXECUTION_SETTINGS["K"]:
        raise ValueError("covering campaign K differs from frozen settings")
    if config.get("llm") is not False:
        raise ValueError("covering campaign must remain non-LLM")
    if not str(config.get("heldout", "")).startswith("prohibited"):
        raise ValueError("covering campaign held-out policy mismatch")
    budgets = config.get("budgets", {})
    if budgets.get("max_queries_per_topic") != 8:
        raise ValueError("covering campaign query budget mismatch")
    space = config.get("search_space", {})
    if (
        space.get("design") != CAMPAIGN
        or space.get("full_cartesian_strategies")
        != robust04_covering.RAW_CARTESIAN_STRATEGIES
        or space.get("total_strategies")
        != robust04_covering.EXPECTED_STRATEGY_COUNT
        or space.get("stage_counts") != {
            "anchor": 2,
            "oat-baseline": 395,
            "oat-prior-best": 395,
            "pairwise": 2739,
        }
    ):
        raise ValueError("covering campaign search space counts mismatch")
    pairwise = space.get("pairwise_coverage", {})
    if (
        pairwise.get("dimension_pairs_covered") != 36
        or pairwise.get("pairwise_rows") != robust04_covering.PAIRWISE_ROWS
        or pairwise.get("missing_level_pairs") != 0
        or pairwise.get("declared_axis_sizes", {}).get("fields")
        != robust04_covering.MEANINGFUL_FIELD_CHOICES
    ):
        raise ValueError("covering campaign pairwise metadata mismatch")
    coverage = config.get("coverage_gate", {})
    if (
        coverage.get("required") is not True
        or coverage.get("expected_dev_inputs") != robust04_covering.DEV_INPUTS
        or coverage.get("dev_scoped_coverage") != 1.0
        or coverage.get("fail_closed") is not True
    ):
        raise ValueError("covering campaign coverage gate mismatch")
    # Ultimate dev Hit@100 target: 80/80 (100% baseline uplift) with 48/80
    # and 64/80 as intermediate milestones. Historical reference is unchanged.
    target = config.get("dev_hit100_target", {})
    if (
        target.get("hits") != robust04_covering.DEV_INPUTS
        or target.get("n") != robust04_covering.DEV_INPUTS
        or float(target.get("rate", 0)) != 1.0
    ):
        raise ValueError("covering campaign ultimate Hit@100 target mismatch")
    aspirational = config.get("issue_targets_aspirational", {})
    if (
        (aspirational.get("Hit@100_60pct", {}).get("hits") != 48)
        or (aspirational.get("Hit@100_80pct", {}).get("hits") != 64)
        or (aspirational.get("Hit@100_100pct", {}).get("hits")
            != robust04_covering.DEV_INPUTS)
        or (aspirational.get("Hit@100_100pct", {}).get("n")
            != robust04_covering.DEV_INPUTS)
    ):
        raise ValueError("covering campaign aspirational Hit@100 milestones mismatch")
    return config


def _scoring_manifest(base_manifest: dict, config: dict) -> dict:
    """Derive the runner scoring manifest without mutating frozen inputs.

    The frozen base manifest keeps its historical single-query budget
    (``max_queries_per_topic=1``, ``query_timeout_s=30``) and the frozen
    evaluator is unchanged. The covering campaign scores up to 8 queries
    per topic, and the optimizer reports summed per-topic latency (all
    queries plus extraction). The scoring copy therefore keeps the
    per-query 30s execution timeout but scales the evaluator latency gate
    to ``max_queries_per_topic * query_timeout_s`` (8 * 30s = 240s), so a
    topic whose individual queries each respect 30s is never disqualified
    for summed latency. Query-cache keys keep the per-query timeout and
    are unaffected.
    """
    manifest = dict(base_manifest)
    budgets = dict(base_manifest.get("budgets", {}))
    max_queries = int(config["budgets"]["max_queries_per_topic"])
    budgets["max_queries_per_topic"] = max_queries
    try:
        per_query_timeout = float(config.get(
            "query_timeout_s", budgets.get("query_timeout_s", 30.0)))
    except (TypeError, ValueError):
        per_query_timeout = 30.0
    budgets["query_timeout_s"] = per_query_timeout * max_queries
    manifest["budgets"] = budgets
    return manifest


def _resolve_workspace(value: str | None) -> Path:
    root = Path(value).expanduser() if value else DEFAULT_WORKSPACE
    try:
        return root.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise ValueError("workspace is unavailable") from error


def _read_only_index_status(corpus_root: Path) -> tuple[bool, str]:
    disk = subprocess.run(
        ["df", "-P", str(corpus_root)],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if disk.returncode != 0:
        return False, ""
    rows = disk.stdout.splitlines()
    if len(rows) < 2:
        return False, ""
    mount = Path(rows[-1].split()[-1])
    result = subprocess.run(
        ["mdutil", "-s", str(mount)],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    output = (result.stdout + result.stderr).lower()
    enabled = result.returncode == 0 and "indexing enabled" in output
    return enabled, _canonical_digest({
        "mount_hash": hashlib.sha256(str(mount).encode("utf-8")).hexdigest(),
        "status_output": hashlib.sha256(output.encode("utf-8")).hexdigest(),
    })


def _run_fingerprint(
    *,
    config_path: Path,
    base_manifest_path: Path,
    baseline_strategy_path: Path,
    corpus_snapshot: str,
    index_snapshot: str,
    qrels_dev_sha256: str,
    members_dev_sha256: str,
    qrels_dev_file_sha256: str,
    members_dev_file_sha256: str,
    strategies_count: int,
    design_fingerprint_value: str,
    shard_count: int,
    scoring_budgets: dict,
) -> str:
    repo_root = _repo_root()
    files = {
        "campaign_config": config_path,
        "base_manifest": base_manifest_path,
        "baseline_strategy": baseline_strategy_path,
        "covering_design": repo_root / "src" / "spotlight_lab" / "robust04_covering.py",
        "runner": Path(__file__),
        "compiler": repo_root / "src" / "spotlight_lab" / "compiler.py",
        "evaluator": repo_root / "src" / "spotlight_lab" / "evaluator.py",
        "adapter": repo_root / "src" / "spotlight_lab" / "spotlight.py",
        "optimizer": repo_root / "src" / "spotlight_lab" / "optimizer.py",
        "features": repo_root / "src" / "spotlight_lab" / "features.py",
        "rewriters": repo_root / "src" / "spotlight_lab" / "rewriters.py",
        "benchmark": repo_root / "src" / "spotlight_lab" / "benchmark.py",
        "probe": repo_root / "src" / "spotlight_lab" / "probe.py",
        "prepare_inventory": repo_root / "datasets" / "prepare_robust04.py",
        "dev_generator": repo_root / "datasets" / "generate_d2d_pilot.py",
        "shared_runner_helpers": repo_root / "src" / "spotlight_lab" / "robust04_exhaustive.py",
    }
    return _canonical_digest({
        "fingerprint_schema": 1,
        "campaign": CAMPAIGN,
        "file_sha256": {name: _file_sha256(path) for name, path in files.items()},
        "design_fingerprint": design_fingerprint_value,
        "corpus_snapshot": corpus_snapshot,
        "index_snapshot": index_snapshot,
        "qrels_dev_sha256": qrels_dev_sha256,
        "members_dev_sha256": members_dev_sha256,
        "qrels_dev_file_sha256": qrels_dev_file_sha256,
        "members_dev_file_sha256": members_dev_file_sha256,
        "strategies_count": strategies_count,
        "shard_count": shard_count,
        "sharding_ranges": shard_ranges(strategies_count, shard_count),
        "scoring_budgets": scoring_budgets,
        "execution_settings": EXECUTION_SETTINGS,
    })


def _inventory_module():
    repo_root = _repo_root()
    spec = importlib.util.spec_from_file_location(
        "spotlight_lab_covering_private_inventory",
        repo_root / "datasets" / "prepare_robust04.py",
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _checkpoint_summary(
    run_dir: Path,
    *,
    total: int,
    shard_count: int,
    campaign: str,
    fingerprint: str,
) -> tuple[dict[int, int], dict[int, tuple[int, int]], bool]:
    ranges = shard_ranges(total, shard_count)
    counts: dict[int, int] = {}
    range_map: dict[int, tuple[int, int]] = {}
    for path in run_dir.glob("shard-*.covering.checkpoint.json"):
        checkpoint = json.loads(path.read_text(encoding="utf-8"))
        if (
            checkpoint.get("campaign") != campaign
            or checkpoint.get("fingerprint") != fingerprint
        ):
            raise ValueError("shard checkpoint belongs to another run")
        index = int(checkpoint["shard"])
        counts[index] = int(checkpoint["completed"])
        range_map[index] = tuple(checkpoint["range"])
    for index, (start, stop) in enumerate(ranges):
        if start == stop and index not in counts:
            counts[index] = 0
            range_map[index] = (start, stop)
    ranges_match = (
        set(range_map) == set(range(len(ranges)))
        and all(range_map[index] == ranges[index] for index in range(len(ranges)))
    )
    return counts, range_map, ranges_match


def _other_completed(
    run_dir: Path,
    *,
    shard: int,
    total: int,
    shard_count: int,
    campaign: str,
    fingerprint: str,
) -> int:
    counts, _range_map, _match = _checkpoint_summary(
        run_dir,
        total=total,
        shard_count=shard_count,
        campaign=campaign,
        fingerprint=fingerprint,
    )
    return sum(value for index, value in counts.items() if index != shard)


def _execute_covering_sequence(
    *,
    items: list[dict],
    journal: CoveringShardJournal,
    cache: PrivateCoveringQueryCache,
    dev_qrels: dict,
    corpus_texts,
    corpus_root: Path,
    search_fn,
    idf: dict,
    scoring_manifest: dict,
    corpus_snapshot: str,
    coverage: float,
    baseline_strategy: dict,
    shard: int,
    shard_count: int,
    total: int,
    checkpoint_every: int,
    execution_settings: dict,
    other_completed: int = 0,
    progress_fn: Callable[[dict], None] | None = None,
) -> tuple[dict, float]:
    """Execute or resume the strategy range held by ``journal``.

    The sequence items are the frozen ordered design entries; this function is
    split from workspace preflight so synthetic tests can exercise execution,
    cache reuse, checkpointing, paired comparisons, and privacy projection.
    """
    from . import optimizer

    k = int(execution_settings["K"])
    workers = int(execution_settings["workers"])
    aggregate = journal.aggregate
    if not isinstance(aggregate, dict) or "strategy_outcomes" not in aggregate:
        raise ValueError("shard aggregate has an unexpected shape")
    # Migrate pre-fix aggregates that lack the newer aggregate-only keys.
    if not isinstance(aggregate.get("exclusions_by_reason"), dict):
        aggregate["exclusions_by_reason"] = {}
    if "best_hit100" not in aggregate:
        aggregate["best_hit100"] = None
    # Completeness denominator follows the scored dev universe for this
    # invocation (80 in production; synthetic fixtures pass their own size).
    expected_n = len(dev_qrels)

    baseline_before = (cache.hits, cache.misses)
    baseline_data = optimizer._execute_strategy(
        baseline_strategy,
        dev_qrels=dev_qrels,
        corpus_texts=corpus_texts,
        corpus_root=corpus_root,
        search_fn=search_fn,
        k=k,
        idf=idf,
        pseudodoc_provider=None,
        max_search_workers=workers,
        search_cache=cache,
    )
    baseline_rankings, _, baseline_latencies, baseline_errors, baseline_queries, _ = baseline_data
    baseline_scored = optimizer._score_rankings(
        baseline_rankings,
        baseline_latencies,
        dev_qrels,
        scoring_manifest,
        corpus_snapshot=corpus_snapshot,
        coverage=coverage,
        use_ir_measures=None,
        num_queries=baseline_queries,
    )
    baseline_rows = baseline_scored.get("topics", [])
    baseline_outcome = _privacy_safe_outcome(
        -1,
        "baseline",
        baseline_strategy,
        baseline_scored,
        baseline_errors,
        baseline_before,
        (cache.hits, cache.misses),
        None,
        baseline_rankings,
        coverage=coverage,
        latencies=baseline_latencies,
        k=k,
    )
    aggregate["baseline"] = baseline_outcome

    strategy_loop_begin = time.monotonic()
    start, stop = journal.start, journal.stop
    for ordinal in range(journal.next_ordinal, stop):
        item = items[ordinal]
        if item.get("ordinal") != ordinal:
            raise ValueError("design ordinal mismatch")
        strategy = item["strategy"]
        strategy_id = item["strategy_id"]
        before = (cache.hits, cache.misses)
        try:
            result = optimizer._execute_strategy(
                strategy,
                dev_qrels=dev_qrels,
                corpus_texts=corpus_texts,
                corpus_root=corpus_root,
                search_fn=search_fn,
                k=k,
                idf=idf,
                pseudodoc_provider=None,
                max_search_workers=workers,
                search_cache=cache,
            )
            rankings, _queries, latencies, errors, num_queries, _expansions = result
            scored = optimizer._score_rankings(
                rankings,
                latencies,
                dev_qrels,
                scoring_manifest,
                corpus_snapshot=corpus_snapshot,
                coverage=coverage,
                use_ir_measures=None,
                num_queries=num_queries,
            )
            paired = optimizer._paired_baseline_comparison(
                baseline_rows,
                scored.get("topics", []),
                k=k,
                baseline_error_ids={
                    topic_id for topic_id, error in baseline_errors.items() if error
                },
                candidate_error_ids={
                    topic_id for topic_id, error in errors.items() if error
                },
            )
            row = _privacy_safe_outcome(
                ordinal,
                strategy_id,
                strategy,
                scored,
                errors,
                before,
                (cache.hits, cache.misses),
                paired,
                rankings,
                coverage=coverage,
                latencies=latencies,
                k=k,
            )
        except Exception as error:
            if getattr(error, "campaign_fatal", False):
                raise
            n_inputs = len(dev_qrels)
            row = {
                "ordinal": ordinal,
                "strategy_id": strategy_id,
                "strategy_hash": compiler.strategy_hash(strategy),
                "status": "error",
                "error_type": type(error).__name__,
                "n_scored": 0,
                "n_excluded": n_inputs,
                "coverage": 0.0,
                "zero_candidates": n_inputs,
                "errors": n_inputs,
                "timeouts": 0,
                "cache_hits": cache.hits - before[0],
                "cache_misses": cache.misses - before[1],
            }
        aggregate = _accumulate_outcome(aggregate, row, expected_n=expected_n)
        completed_count = ordinal - start + 1
        if completed_count % checkpoint_every == 0 or ordinal + 1 == stop:
            journal.append_checkpoint(ordinal + 1, aggregate)
            if progress_fn is not None:
                progress_fn({
                    "campaign": CAMPAIGN,
                    "shard": shard,
                    "shard_count": shard_count,
                    "completed_in_shard": completed_count,
                    "shard_total": stop - start,
                    "completed_total": other_completed + completed_count,
                    "design_total": total,
                    "error_strategies": aggregate["error_strategies"],
                    "cache_hits": aggregate["cache_hits"],
                    "cache_misses": aggregate["cache_misses"],
                })
    strategy_loop_s = time.monotonic() - strategy_loop_begin
    return aggregate, strategy_loop_s


def _comparison_to_reference(best: dict | None, config: dict, *, full_design_complete: bool) -> dict | None:
    """Bounded dev comparison for one selected outcome.

    Shared by the Hit@1-first ``best`` and the Hit@100-first ``best_hit100``
    trackers: both report exact Candidate Hit@100 hits/n against the frozen
    historical 33/80 reference, the 48/80 (60%) and 64/80 (80%) intermediate
    milestones, and the ultimate 80/80 (100% baseline-uplift) dev target.
    These are exploratory dev targets, not a held-out authorization.
    """
    if best is None:
        return None
    candidate = best.get("candidate_Hit@K") or {}
    hits = candidate.get("hits")
    n = candidate.get("n")
    if not isinstance(hits, int) or not isinstance(n, int) or n <= 0:
        return {
            "status": "unavailable",
            "note": "Best outcome lacks exact Hit@K numerator/denominator.",
        }
    historical = config["historical_dev_best"]
    historical_hits = int(historical["Hit@100"]["hits"])
    historical_n = int(historical["Hit@100"]["n"])
    return {
        "scope": (
            "full declared design complete"
            if full_design_complete else "completed prefix only (design incomplete)"
        ),
        "best_candidate_Hit@K": {
            "hits": hits,
            "n": n,
            "rate": candidate.get("rate"),
        },
        "best_primary_Hit@1": best.get("primary_Hit@1"),
        "historical_dev_best": historical["Hit@100"],
        "historical_dev_best_n": historical_n,
        "beats_or_ties_historical_dev_best": hits >= historical_hits if n == historical_n else None,
        "reaches_60pct_target_48_of_80": hits >= 48 if n == 80 else None,
        "reaches_80pct_target_64_of_80": hits >= 64 if n == 80 else None,
        "reaches_100pct_target_80_of_80": hits >= 80 if n == 80 else None,
        "note": (
            "Best is selected on dev from complete strategies only "
            "(n_scored == expected dev inputs, coverage == 1.0, status not "
            "error) by Hit@1 first, then Candidate Hit@K/Hit@100, "
            "MRR@100, errors/timeouts, and latency. The separate best_hit100 "
            "tracker uses the same completeness rule with a Hit@100-first "
            "ordering. Dev selection is optimistic "
            "and does not authorize a held-out run."
        ),
    }


def run_covering(
    *,
    workspace: Path,
    shard: int = 0,
    shard_count: int = 1,
    checkpoint_every: int = DEFAULT_CHECKPOINT_EVERY,
    progress_fn: Callable[[dict], None] | None = None,
) -> dict:
    """Preflight, execute, and summarize one resumable covering-dev shard."""
    from . import benchmark, features, probe, robust04_exhaustive as exhaustive, spotlight

    invocation_begin = time.monotonic()
    if type(checkpoint_every) is not int or checkpoint_every <= 0:
        raise ValueError("checkpoint interval must be positive")
    if type(shard) is not int or type(shard_count) is not int or shard_count <= 0 or not 0 <= shard < shard_count:
        raise ValueError("shard index is out of range")
    workspace = Path(workspace).resolve(strict=True)
    config = _campaign_config()
    items = robust04_covering.build_design()
    total = len(items)
    if total != config["execution"]["strategy_limit"]:
        raise ValueError("covering design count differs from frozen config")
    ranges = shard_ranges(total, shard_count)
    start, stop = ranges[shard]
    repo_root = _repo_root()
    corpus_root = (workspace / "corpus").resolve(strict=True)
    qrels_file = (workspace / "datasets" / "robust04" / "qrels.robust2004.txt").resolve(strict=True)
    run_dir = workspace / "runs" / CAMPAIGN
    private_input_dir = workspace / "runs" / "spotlight-lab-private-dev-v1"
    if (
        _within(run_dir, repo_root)
        or _within(run_dir, corpus_root)
        or not _within(run_dir, workspace)
    ):
        raise ValueError("covering campaign output overlaps protected data")
    run_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(run_dir, 0o700)

    inventory = _inventory_module()
    preflight = inventory.validate_inventory(workspace, corpus_root, qrels_file)
    if preflight.get("status") != "inventory-verified":
        raise ValueError("read-only source inventory preflight failed")
    index_enabled, index_status_snapshot = _read_only_index_status(corpus_root)
    if not index_enabled:
        raise ValueError("containing-volume Spotlight indexing is not enabled")

    base_manifest_path = repo_root / config["base_manifest"]
    base_manifest = json.loads(base_manifest_path.read_text(encoding="utf-8"))
    scoring_manifest = _scoring_manifest(base_manifest, config)
    members_path, dev_qrels_path = exhaustive._prepare_dev_only(
        workspace, private_input_dir, base_manifest
    )
    members = json.loads(members_path.read_text(encoding="utf-8"))
    dev_qrels = json.loads(dev_qrels_path.read_text(encoding="utf-8"))
    if (
        len(members.get("files", [])) != config["dev_inputs"]
        or len(dev_qrels) != config["dev_inputs"]
    ):
        raise ValueError("frozen dev input count mismatch")
    if benchmark.qrels_hash(dev_qrels) != base_manifest.get("qrels_dev_sha256"):
        raise ValueError("dev qrels do not match frozen hash")

    coverage = probe.measure_coverage(
        corpus_root,
        {"files": members["files"]},
        interval_s=float(base_manifest.get("coverage_interval_s", 5.0)),
        timeout_s=float(base_manifest.get("coverage_timeout_s", 180.0)),
        max_workers=int(base_manifest.get("coverage_workers", 1)),
        batch_size=int(base_manifest.get("coverage_batch_size", 20)),
    )
    if (
        not coverage.get("converged")
        or coverage.get("coverage") != 1.0
        or coverage.get("found") != config["dev_inputs"]
        or coverage.get("total") != config["dev_inputs"]
    ):
        raise ValueError("scoped dev coverage gate failed")

    snapshot = benchmark.corpus_snapshot(corpus_root, include_files=False)
    if snapshot.get("digest") != base_manifest.get("expected_snapshot"):
        raise ValueError("corpus snapshot does not match frozen manifest")
    index_snapshot = _canonical_digest({
        "index_status_snapshot": index_status_snapshot,
        "volume_index_enabled": index_enabled,
        "host": platform.node(),
        "os": platform.platform(),
        "scope_method": "mdfind-onlyin",
    })

    baseline_strategy_path = repo_root / config["baseline_strategy"]
    baseline_strategy = compiler.validate_strategy(
        json.loads(baseline_strategy_path.read_text(encoding="utf-8")),
        budgets={"max_queries_per_topic": config["budgets"]["max_queries_per_topic"]},
    )
    if compiler.strategy_hash(baseline_strategy) != robust04_covering.BASELINE_STRATEGY_HASH:
        raise ValueError("baseline strategy hash mismatch")
    design_fp = robust04_covering.design_fingerprint()
    fingerprint = _run_fingerprint(
        config_path=repo_root / "configs" / "optimize-robust04-covering-dev-v1.json",
        base_manifest_path=base_manifest_path,
        baseline_strategy_path=baseline_strategy_path,
        corpus_snapshot=snapshot["digest"],
        index_snapshot=index_snapshot,
        qrels_dev_sha256=str(base_manifest.get("qrels_dev_sha256", "")),
        members_dev_sha256=str(base_manifest.get("split_definition", {}).get("members_dev_sha256", "")),
        qrels_dev_file_sha256=str(base_manifest.get("split_definition", {}).get("qrels_dev_file_sha256", "")),
        members_dev_file_sha256=_file_sha256(members_path),
        strategies_count=total,
        design_fingerprint_value=design_fp,
        shard_count=shard_count,
        scoring_budgets=scoring_manifest["budgets"],
    )
    journal = CoveringShardJournal(
        run_dir,
        shard,
        start,
        stop,
        total,
        campaign=CAMPAIGN,
        fingerprint=fingerprint,
    )
    other_completed = _other_completed(
        run_dir,
        shard=shard,
        total=total,
        shard_count=shard_count,
        campaign=CAMPAIGN,
        fingerprint=fingerprint,
    )

    corpus_texts = benchmark.CorpusTextStore(corpus_root)
    idf, idf_status = features.load_or_build_idf_cache(
        run_dir / "idf-cache.json",
        corpus_texts,
        corpus_snapshot=snapshot["digest"],
        repo_root=repo_root,
        corpus_root=corpus_root,
    )
    cache = PrivateCoveringQueryCache(
        run_dir / "query-cache.sqlite3",
        corpus_snapshot=snapshot["digest"],
        index_snapshot=index_snapshot,
        corpus_root=corpus_root,
        adapter_protocol=EXECUTION_SETTINGS["adapter_protocol"],
    )
    search_fn = lambda root, query: spotlight.search(
        root,
        query,
        timeout=EXECUTION_SETTINGS["timeout_s"],
        max_paths=EXECUTION_SETTINGS["max_paths"],
    )
    cache.search_fn = search_fn
    try:
        aggregate, strategy_loop_s = _execute_covering_sequence(
            items=items,
            journal=journal,
            cache=cache,
            dev_qrels=dev_qrels,
            corpus_texts=corpus_texts,
            corpus_root=corpus_root,
            search_fn=search_fn,
            idf=idf,
            scoring_manifest=scoring_manifest,
            corpus_snapshot=snapshot["digest"],
            coverage=1.0,
            baseline_strategy=baseline_strategy,
            shard=shard,
            shard_count=shard_count,
            total=total,
            checkpoint_every=checkpoint_every,
            execution_settings=EXECUTION_SETTINGS,
            other_completed=other_completed,
            progress_fn=progress_fn,
        )
    finally:
        cache.close()

    elapsed_s = time.monotonic() - invocation_begin
    best = aggregate.get("best")
    if best is not None:
        ordinal = int(best["ordinal"])
        if not 0 <= ordinal < total:
            raise ValueError("best strategy ordinal is outside the design")
        best = {
            **best,
            "strategy": items[ordinal]["strategy"],
            "stage": items[ordinal]["stage"],
        }
    best_hit100 = aggregate.get("best_hit100")
    if best_hit100 is not None:
        ordinal_hit100 = int(best_hit100["ordinal"])
        if not 0 <= ordinal_hit100 < total:
            raise ValueError("best_hit100 strategy ordinal is outside the design")
        best_hit100 = {
            **best_hit100,
            "strategy": items[ordinal_hit100]["strategy"],
            "stage": items[ordinal_hit100]["stage"],
        }
    checkpoint_counts, _range_map, ranges_match = _checkpoint_summary(
        run_dir,
        total=total,
        shard_count=shard_count,
        campaign=CAMPAIGN,
        fingerprint=fingerprint,
    )
    full_design_complete = (
        ranges_match and verify_completed_counts(checkpoint_counts, ranges, total)
    )
    design_summary = robust04_covering.design_summary()
    result = {
        "campaign": CAMPAIGN,
        "design": robust04_covering.DESIGN_ID,
        "shard": shard,
        "shard_count": shard_count,
        "shard_range": [start, stop],
        "shard_completed": journal.next_ordinal - start,
        "strategy_total": total,
        "full_cartesian_strategies": robust04_covering.RAW_CARTESIAN_STRATEGIES,
        "completed_total": sum(checkpoint_counts.values()),
        "full_design_complete": full_design_complete,
        "stage_counts": design_summary["stages"]["counts"],
        "design_summary": design_summary,
        "scoring_budgets": scoring_manifest["budgets"],
        "execution_settings": EXECUTION_SETTINGS,
        "coverage": {"found": config["dev_inputs"], "total": config["dev_inputs"], "rate": 1.0},
        "idf_cache": idf_status,
        "cache_hits": aggregate["cache_hits"],
        "cache_misses": aggregate["cache_misses"],
        "aggregate": aggregate,
        "best_aggregate": best,
        "best_hit100_aggregate": best_hit100,
        "historical_dev_best": config["historical_dev_best"],
        "issue_targets_aspirational": config["issue_targets_aspirational"],
        "dev_hit100_target": config["dev_hit100_target"],
        "comparison_to_reference": _comparison_to_reference(
            best, config, full_design_complete=full_design_complete
        ),
        "comparison_hit100_to_reference": _comparison_to_reference(
            best_hit100, config, full_design_complete=full_design_complete
        ),
        "elapsed_s_this_invocation": elapsed_s,
        "elapsed_s_strategy_loop": strategy_loop_s,
        "shared_host_index": True,
        "heldout_accessed": False,
        "heldout_prohibited": True,
    }
    _atomic_private_json(
        run_dir / f"shard-{shard:05d}.covering.summary.json", result
    )
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run/resume the Robust04 dev covering-design strategy search."
    )
    parser.add_argument(
        "--workspace",
        default=None,
        help="Kaseifu-style workspace root (default: ~/Documents/kaseifu-benchmark).",
    )
    parser.add_argument("--shard", type=int, default=0)
    parser.add_argument("--shards", type=int, default=1)
    parser.add_argument("--checkpoint-every", type=int, default=DEFAULT_CHECKPOINT_EVERY)
    parser.add_argument(
        "--design-summary",
        "--count-only",
        action="store_true",
        dest="design_summary",
        help="Print the aggregate-only declared design scope/counts without workspace access.",
    )
    args = parser.parse_args(argv)
    try:
        if args.design_summary:
            output = robust04_covering.design_summary()
        else:
            output = run_covering(
                workspace=_resolve_workspace(args.workspace),
                shard=args.shard,
                shard_count=args.shards,
                checkpoint_every=args.checkpoint_every,
                progress_fn=lambda payload: print(
                    json.dumps(payload, sort_keys=True), flush=True
                ),
            )
    except (OSError, RuntimeError, sqlite3.Error, ValueError, KeyError) as error:
        print(json.dumps({
            "campaign": CAMPAIGN,
            "status": "blocked",
            "reason": type(error).__name__,
        }, sort_keys=True))
        return 2
    print(json.dumps(output, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
