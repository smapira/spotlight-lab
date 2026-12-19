"""Streaming, resumable exhaustive Robust04 dev strategy search.

This module keeps restricted inputs, the IDF/query cache, and retrieval paths
under the local Kaseifu-style workspace. Its only search outputs are
privacy-safe cumulative aggregates and durable shard checkpoints.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import itertools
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
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from . import compiler

CAMPAIGN = "robust04-full-cartesian-dev-v1"
DEFAULT_WORKSPACE = Path.home() / "Documents" / "kaseifu-benchmark"
EXPECTED_QRELS_SHA256 = (
    "f8f2c972d3c710d85daa7ead02daf4ffe2bbe3647c9f3904500182f43ddbf4c3"
)
EXPECTED_SOURCE_SHA256 = (
    "395c0966d624819f360eea8d979f18b4daa5364ae6587bf679603c878473e64b"
)
DEFAULT_CHECKPOINT_EVERY = 100_000
MIN_FREE_BYTES = 2 * 1024**3
EXECUTION_SETTINGS = {
    "adapter": "mdfind -onlyin",
    "timeout_s": 30.0,
    "workers": 4,
    "max_paths": 101,
    "K": 100,
}

# The frozen expanded campaign enumerates the pre-ThinkQE local arms. ThinkQE
# (issue #9) and non-default query modes are separate campaigns; they are
# listed explicitly in the read-only summary rather than silently omitted.
FROZEN_REWRITER_ARMS = ("none", "prf", "q2d-distill", "q2d-naive")
FIXED_DIMENSIONS = {
    "query_mode": "single",
    "spotlight_ranking_weights": (
        "not exposed by Spotlight; TF-IDF weights rank extracted terms only"
    ),
}
EXCLUDED_COMPILER_DIMENSIONS = {
    "rewriter=thinkqe": (
        "separate issue #9 campaign; the frozen exhaustive config declares 81 "
        "local non-ThinkQE arm/parameter combinations"
    ),
    "query_mode=term-chunks/rewriter-branches": (
        "outside the frozen exhaustive axis set; every enumerated strategy uses "
        "the compiler's default query_mode=single"
    ),
}
NOOP_AND_ALIAS_ACCOUNTING = {
    "max_queries": (
        "values 1..8 compile to one query under query_mode=single; all 8 values "
        "are enumerated as distinct valid ordinals, not omitted"
    ),
    "match": (
        "match=raw and match=exact emit identical predicates for generated token "
        "terms; all 5 values are enumerated"
    ),
    "source": (
        "metadata and dir origins contribute no terms for flat dev relpaths; all "
        "15 nonempty source subsets are enumerated, including empty-term cases"
    ),
    "rewriter_params": (
        "omitted or partial parameter dicts normalize to one of the 81 explicit "
        "parameter combinations; normalized aliases are not separate strategies"
    ),
}


def _rewriter_value_choices(arm: str) -> list[dict]:
    """Derive every normalized parameter combination for a frozen arm.

    Values come from the compiler's own parameter specs so a newly added range
    or parameter cannot be silently omitted. ThinkQE is excluded by arm name
    (see ``EXCLUDED_COMPILER_DIMENSIONS``), not by dropping individual values.
    """
    spec = compiler.REWRITER_PARAM_SPECS.get(arm, {})
    keys = sorted(spec)
    if not keys:
        return [{}]
    axes: list[list[tuple[str, Any]]] = []
    for key in keys:
        entry = spec[key]
        if isinstance(entry, tuple):
            minimum, maximum, _default = entry
            values: list[Any] = list(range(int(minimum), int(maximum) + 1))
        elif entry.get("type") == "int":
            values = list(range(int(entry["minimum"]), int(entry["maximum"]) + 1))
        elif entry.get("type") == "bool":
            values = [False, True]
        elif entry.get("type") == "choice":
            values = list(entry["allowed"])
        else:
            raise ValueError(f"unsupported rewriter parameter spec: {arm}.{key}")
        axes.append([(key, value) for value in values])
    return [dict(items) for items in itertools.product(*axes)]


def _parameter_choices() -> tuple[list, ...]:
    """Return compiler-ordered Cartesian axes, including every frozen arm."""
    sources = [
        list(values)
        for size in range(1, len(compiler.ALLOWED_SOURCES) + 1)
        for values in itertools.combinations(compiler.ALLOWED_SOURCES, size)
    ]
    fields = [
        list(values)
        for size in range(1, len(compiler.ALLOWED_ATTRIBUTES) + 1)
        for values in itertools.combinations(compiler.ALLOWED_ATTRIBUTES, size)
    ]
    rewriters: list[tuple[str, dict]] = []
    for arm in FROZEN_REWRITER_ARMS:
        rewriters.extend(
            (arm, params) for params in _rewriter_value_choices(arm)
        )
    return (
        sources,
        list(compiler.ALLOWED_EXTRACTORS),
        list(range(1, compiler.MAX_TERMS_LIMIT + 1)),
        fields,
        list(compiler.ALLOWED_OPERATORS),
        list(range(1, compiler.MAX_QUERIES_LIMIT + 1)),
        list(compiler.ALLOWED_MATCHES),
        list(compiler.ALLOWED_MODIFIERS),
        rewriters,
    )


AXES = _parameter_choices()
AXIS_NAMES = (
    "source", "extractor", "max_terms", "fields", "operator",
    "max_queries", "match", "modifiers", "rewriter",
)


def _raw_strategy(values: tuple) -> dict:
    source, extractor, max_terms, fields, operator, max_queries, match, modifiers, rewrite = values
    rewriter, params = rewrite
    return {
        "schema_version": 1,
        "source": list(source),
        "extractor": extractor,
        "max_terms": max_terms,
        "fields": list(fields),
        "operator": operator,
        "max_queries": max_queries,
        "match": match,
        "modifiers": modifiers,
        "rewriter": rewriter,
        "rewriter_params": dict(params),
    }


@lru_cache(maxsize=1)
def _campaign_config() -> dict:
    """Load and validate the frozen config for this exhaustive campaign."""
    repo_root = Path(__file__).resolve().parents[2]
    config_path = repo_root / "configs" / "optimize-robust04-expanded-dev-v1.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if config.get("campaign") != CAMPAIGN:
        raise ValueError("expanded-dev config campaign name mismatch")
    query_budget = config.get("max_queries_per_topic")
    if (type(query_budget) is not int or query_budget < 2
            or query_budget > compiler.MAX_QUERIES_LIMIT):
        raise ValueError("expanded-dev query budget must allow PRF and fit compiler limits")
    return config


def _campaign_budgets() -> dict:
    return {
        "max_queries_per_topic": _campaign_config()["max_queries_per_topic"],
    }


def _campaign_scoring_manifest(base_manifest: dict) -> dict:
    """Apply this campaign's frozen query budget without changing its base manifest."""
    manifest = dict(base_manifest)
    budgets = dict(base_manifest.get("budgets", {}))
    budgets["max_queries_per_topic"] = _campaign_budgets()[
        "max_queries_per_topic"
    ]
    manifest["budgets"] = budgets
    return manifest


def _execution_settings(base_manifest: dict) -> dict:
    """Read and verify frozen execution settings without mutating the manifest."""
    config = _campaign_config()
    settings = {
        "adapter": "mdfind -onlyin",
        "timeout_s": float(config.get("query_timeout_s", 30.0)),
        "workers": int(config.get("max_search_workers", 4)),
        "max_paths": int(config.get("max_search_paths", 101)),
        "K": int(base_manifest.get("k", 100)),
    }
    if settings != EXECUTION_SETTINGS:
        raise ValueError("execution settings do not match frozen exhaustive campaign")
    return settings


def _validate_factorized_domains() -> dict:
    """Use the real compiler to verify every independent accepted value.

    `validate_strategy` has only separable per-axis checks plus the declared
    max_queries campaign budget. Validating each axis against the real
    compiler and the widest supported query budget therefore gives the exact
    accepted product without attempting billions of redundant validations.
    """
    defaults = {
        "schema_version": 1,
        "source": ["filename"],
        "extractor": "tokens",
        "max_terms": 1,
        "fields": [compiler.ALLOWED_ATTRIBUTES[0]],
        "operator": "OR",
        "max_queries": 1,
        "match": compiler.DEFAULT_MATCH,
        "modifiers": compiler.DEFAULT_MODIFIERS,
        "rewriter": "none",
        "rewriter_params": {},
    }
    accepted: dict[str, int] = {}
    invalid: dict[str, int] = {}
    fields_by_axis = {
        "source": "source",
        "extractor": "extractor",
        "max_terms": "max_terms",
        "fields": "fields",
        "operator": "operator",
        "max_queries": "max_queries",
        "match": "match",
        "modifiers": "modifiers",
    }
    for name, axis_name in fields_by_axis.items():
        accepted[name] = 0
        invalid[name] = 0
        axis = AXES[AXIS_NAMES.index(axis_name)]
        for value in axis:
            candidate = dict(defaults)
            candidate[axis_name] = list(value) if isinstance(value, list) else value
            try:
                compiler.validate_strategy(candidate, budgets=_campaign_budgets())
                accepted[name] += 1
            except (TypeError, ValueError):
                invalid[name] += 1
    accepted["rewriter"] = 0
    invalid["rewriter"] = 0
    for arm, params in AXES[-1]:
        candidate = dict(defaults, rewriter=arm, rewriter_params=dict(params))
        try:
            compiler.validate_strategy(candidate, budgets=_campaign_budgets())
            accepted["rewriter"] += 1
        except (TypeError, ValueError):
            invalid["rewriter"] += 1
    return {"accepted_by_axis": accepted, "invalid_by_axis": invalid}


def validated_space_summary() -> dict:
    """Return exact counts for the full frozen compiler-supported product."""
    domain_checks = _validate_factorized_domains()
    accepted_domains = [
        len(AXES[0]), len(AXES[1]), len(AXES[2]), len(AXES[3]),
        len(AXES[4]), len(AXES[5]), len(AXES[6]), len(AXES[7]), len(AXES[8]),
    ]
    accepted_by_axis = domain_checks["accepted_by_axis"]
    invalid_by_axis = domain_checks["invalid_by_axis"]
    any_invalid = any(invalid_by_axis.values())
    accepted = (
        math.prod(accepted_by_axis[name] for name in AXIS_NAMES)
        if any_invalid else math.prod(accepted_domains)
    )
    prevalidation = math.prod(len(axis) for axis in AXES)
    config = _campaign_config()
    declared = config.get("search_space") or {}
    expected_validated = declared.get("expected_validated_strategies")
    expected_prevalidation = (
        (config.get("execution") or {}).get("prevalidation_bound")
    )
    expected_invalid = declared.get("invalid_strategies")
    frozen_config_checks = {
        "path": "configs/optimize-robust04-expanded-dev-v1.json",
        "expected_validated_strategies": expected_validated,
        "validated_matches_expected": (
            expected_validated is None
            or (type(expected_validated) is int and expected_validated == accepted)
        ),
        "expected_prevalidation_bound": expected_prevalidation,
        "prevalidation_matches_expected": (
            expected_prevalidation is None
            or (type(expected_prevalidation) is int
                and expected_prevalidation == prevalidation)
        ),
        "expected_invalid_strategies": expected_invalid,
        "invalid_matches_expected": (
            expected_invalid is None
            or (type(expected_invalid) is int
                and expected_invalid == prevalidation - accepted)
        ),
    }
    return {
        "campaign": CAMPAIGN,
        "prevalidation_bound": prevalidation,
        "validated_total": accepted,
        "invalid_total": prevalidation - accepted,
        "axis_sizes": dict(zip(AXIS_NAMES, accepted_domains)),
        "accepted_axis_values": dict(accepted_by_axis),
        "invalid_by_axis": dict(invalid_by_axis),
        "axis_values_checked": sum(
            accepted_by_axis[name] + invalid_by_axis[name]
            for name in AXIS_NAMES
        ),
        "compiler_domain_checks": domain_checks,
        "campaign_budgets": _campaign_budgets(),
        "fixed_dimensions": dict(FIXED_DIMENSIONS),
        "excluded_compiler_dimensions": dict(EXCLUDED_COMPILER_DIMENSIONS),
        "noop_and_alias_accounting": dict(NOOP_AND_ALIAS_ACCOUNTING),
        "frozen_config_checks": frozen_config_checks,
        "enumeration": "lexicographic-cartesian-by-compiler-domain-order",
    }


def _require_exhaustive_space(summary: dict) -> None:
    """Refuse to enumerate or claim a space that is not the frozen target."""
    if summary.get("invalid_total") != 0:
        raise ValueError(
            "validated space contains compiler-rejected axis values "
            "(invalid_total is non-zero)"
        )
    checks = summary.get("frozen_config_checks") or {}
    for key in (
        "validated_matches_expected",
        "prevalidation_matches_expected",
        "invalid_matches_expected",
    ):
        if checks.get(key) is False:
            raise ValueError("validated space does not match frozen exhaustive campaign")


def strategy_at(ordinal: int, *, validate: bool = True) -> dict:
    """Directly unrank one strategy without materializing prior strategies."""
    total = math.prod(len(axis) for axis in AXES)
    if type(ordinal) is not int or not 0 <= ordinal < total:
        raise IndexError("strategy ordinal out of range")
    remainder = ordinal
    indexes = [0] * len(AXES)
    for index in range(len(AXES) - 1, -1, -1):
        remainder, indexes[index] = divmod(remainder, len(AXES[index]))
    raw = _raw_strategy(tuple(
        AXES[index][value] for index, value in enumerate(indexes)
    ))
    return compiler.validate_strategy(raw, budgets=_campaign_budgets()) if validate else raw


def iter_strategies(start: int = 0, stop: int | None = None) -> Iterable[tuple[int, str, dict]]:
    """Stream `(ordinal, stable ID, validated strategy)` over an ordinal range."""
    summary = validated_space_summary()
    _require_exhaustive_space(summary)
    total = summary["validated_total"]
    end = total if stop is None else stop
    if type(start) is not int or type(end) is not int or not 0 <= start <= end <= total:
        raise ValueError("invalid strategy ordinal range")
    for ordinal in range(start, end):
        strategy = strategy_at(ordinal)
        yield ordinal, f"s{ordinal:010d}", strategy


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


def _canonical_digest(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def query_cache_key(
    *,
    corpus_snapshot: str,
    index_snapshot: str,
    input_identity: str,
    input_sha256: str,
    query: str,
    k: int,
    scope_hash: str,
    path_cap: int,
    execution_settings: dict,
    phase: str,
    feedback_state: Any = None,
) -> str:
    """Hash every semantic/execution input to a private exact-result cache."""
    return _canonical_digest({
        "cache_version": 1,
        "corpus_snapshot": corpus_snapshot,
        "index_snapshot": index_snapshot,
        "input_identity": input_identity,
        "input_sha256": input_sha256,
        "query_utf8_hex": query.encode("utf-8").hex(),
        "K": k,
        "scope_hash": scope_hash,
        "path_cap": path_cap,
        "execution_settings": execution_settings,
        "phase": phase,
        "feedback_state_sha256": _canonical_digest(feedback_state),
    })


class PrivateQueryCache:
    """Owner-only SQLite cache; raw scoped relpaths never leave this object."""

    def __init__(
        self,
        path: Path,
        *,
        corpus_snapshot: str,
        index_snapshot: str,
        corpus_root: Path,
        input_records: dict[str, dict],
        execution_settings: dict | None = None,
    ):
        self.path = path
        if self.path.is_symlink():
            raise ValueError("private query cache must not be a symlink")
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.path.parent, 0o700)
        _ensure_workspace_reserve(self.path)
        self.corpus_snapshot = corpus_snapshot
        self.index_snapshot = index_snapshot
        self.corpus_root = corpus_root
        self.input_records = input_records
        self.execution_settings = dict(
            execution_settings if execution_settings is not None
            else EXECUTION_SETTINGS
        )
        self.scope_hash = _canonical_digest({"scope": str(corpus_root)})
        if self.path.is_symlink():
            raise ValueError("private query cache must not be a symlink")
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
        self.hits = 0
        self.misses = 0

    def search(self, root: Path, query: str, *, source: str, phase: str, feedback_state=None):
        from . import optimizer

        record = self.input_records.get(source, {})
        input_identity = hashlib.sha256(source.encode("utf-8")).hexdigest()
        key = query_cache_key(
            corpus_snapshot=self.corpus_snapshot,
            index_snapshot=self.index_snapshot,
            input_identity=input_identity,
            input_sha256=str(record.get("sha256", "")),
            query=query,
            k=int(self.execution_settings.get("K", EXECUTION_SETTINGS["K"])),
            scope_hash=self.scope_hash,
            path_cap=int(self.execution_settings.get(
                "max_paths", EXECUTION_SETTINGS["max_paths"])),
            execution_settings=self.execution_settings,
            phase=phase,
            feedback_state=feedback_state,
        )
        with self.lock:
            row = self.connection.execute(
                "SELECT result_json, latency_s FROM results WHERE cache_key=?",
                (key,),
            ).fetchone()
        if row is not None:
            with self.lock:
                self.hits += 1
            return json.loads(row[0]), float(row[1])
        with self.lock:
            self.misses += 1
        relpaths, latency = optimizer._search_once(
            self.search_fn, root, query
        )
        _ensure_workspace_reserve(self.path)
        with self.lock:
            self.connection.execute(
                "INSERT OR IGNORE INTO results(cache_key,result_json,latency_s) VALUES(?,?,?)",
                (key, json.dumps(relpaths, separators=(",", ":")), float(latency)),
            )
            self.connection.commit()
        return relpaths, float(latency)

    @property
    def search_fn(self):
        return self._search_fn

    @search_fn.setter
    def search_fn(self, value):
        self._search_fn = value

    def storage_stats(self) -> dict:
        """Return aggregate-only row/size accounting for the private cache."""
        with self.lock:
            row = self.connection.execute(
                "SELECT COUNT(*), COALESCE(SUM(LENGTH(cache_key)), 0), "
                "COALESCE(SUM(LENGTH(result_json)), 0) FROM results"
            ).fetchone()
        def size_of(candidate: Path) -> int:
            try:
                return int(candidate.stat().st_size)
            except OSError:
                return 0
        return {
            "rows": int(row[0] or 0),
            "key_bytes": int(row[1] or 0),
            "result_bytes": int(row[2] or 0),
            "db_bytes": size_of(self.path),
            "wal_bytes": size_of(Path(f"{self.path}-wal")),
        }

    def close(self):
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


def _empty_aggregate() -> dict:
    return {
        "strategy_outcomes": 0,
        "error_strategies": 0,
        "scored_input_outcomes": 0,
        "excluded_inputs": 0,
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
    }


def _accumulate_outcome(aggregate: dict, row: dict) -> dict:
    updated = dict(aggregate)
    updated["strategy_outcomes"] += 1
    updated["errors"] += int(row.get("errors", 0))
    updated["timeouts"] += int(row.get("timeouts", 0))
    updated["zero_candidates"] += int(row.get("zero_candidates", 0))
    updated["cache_hits"] += int(row.get("cache_hits", 0))
    updated["cache_misses"] += int(row.get("cache_misses", 0))
    updated["excluded_inputs"] += int(row.get("n_excluded", 0))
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
    updated["best"] = _select_best(updated.get("best"), row)
    return updated


class ShardJournal:
    """Append-only cumulative aggregates plus atomic contiguous checkpoints."""

    def __init__(self, directory: Path, shard: int, start: int, stop: int, total: int):
        if (type(start) is not int or type(stop) is not int or type(total) is not int
                or not 0 <= start <= stop <= total):
            raise ValueError("invalid shard range")
        self.log_path = directory / f"shard-{shard:05d}.aggregate.jsonl"
        self.checkpoint_path = directory / f"shard-{shard:05d}.aggregate.checkpoint.json"
        self.start, self.stop, self.total = start, stop, total
        self.shard = shard
        self.completed = 0
        self.aggregate = _empty_aggregate()
        self.has_checkpoint = False
        self.checkpoint_count = 0
        self.log_bytes = 0
        self.checkpoint_bytes = 0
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
                        # Remove only a torn trailing append; completed rows
                        # remain immutable and are the recovery frontier.
                        stream.truncate(line_start)
                        stream.flush()
                        os.fsync(stream.fileno())
                        break
                    if not isinstance(row, dict) or "next_ordinal" not in row:
                        stream.truncate(line_start)
                        stream.flush()
                        os.fsync(stream.fileno())
                        break
                    if row.get("campaign") != CAMPAIGN:
                        raise ValueError("aggregate checkpoint campaign mismatch")
                    if row.get("first_ordinal") != start + self.completed:
                        raise ValueError("aggregate checkpoints are not contiguous")
                    next_ordinal = row.get("next_ordinal")
                    if (type(next_ordinal) is not int
                            or next_ordinal <= start + self.completed
                            or next_ordinal > stop):
                        raise ValueError("aggregate checkpoint range is invalid")
                    if (row.get("shard") != shard
                            or row.get("completed") != next_ordinal - start
                            or not isinstance(row.get("aggregate"), dict)):
                        raise ValueError("aggregate checkpoint contents are invalid")
                    self.completed = next_ordinal - start
                    self.aggregate = row["aggregate"]
                    self.checkpoint_count += 1
                    self.has_checkpoint = True
            self.log_bytes = self.log_path.stat().st_size
        if self.completed > stop - start:
            raise ValueError("shard aggregate log is not a contiguous prefix")
        self.next_ordinal = start + self.completed
        if self.checkpoint_path.exists():
            try:
                checkpoint = json.loads(
                    self.checkpoint_path.read_text(encoding="utf-8")
                )
            except (OSError, UnicodeError, json.JSONDecodeError) as error:
                raise ValueError("shard checkpoint is unreadable") from error
            if (not isinstance(checkpoint, dict)
                    or checkpoint.get("shard") != shard
                    or checkpoint.get("campaign") != CAMPAIGN
                    or checkpoint.get("range") != [start, stop]):
                raise ValueError("shard checkpoint belongs to another run")
            checkpoint_completed = checkpoint.get("completed")
            if (type(checkpoint_completed) is not int
                    or not 0 <= checkpoint_completed <= self.completed):
                raise ValueError("shard checkpoint is ahead of its aggregate log")
            if (checkpoint_completed != self.completed
                    or checkpoint.get("next_ordinal") != self.next_ordinal
                    or checkpoint.get("aggregate") != self.aggregate):
                # The append-only log is the durable recovery frontier. A
                # crash between the log fsync and atomic checkpoint replace
                # leaves a stale checkpoint file; repair it from the log.
                self._write_checkpoint()
            else:
                self.checkpoint_bytes = self.checkpoint_path.stat().st_size
        elif self.has_checkpoint:
            # Crash after the first durable log append and before the first
            # checkpoint file was written: recreate it from the log.
            self._write_checkpoint()

    def _checkpoint_payload(self) -> dict:
        return {
            "campaign": CAMPAIGN,
            "shard": self.shard,
            "range": [self.start, self.stop],
            "next_ordinal": self.next_ordinal,
            "completed": self.completed,
            "complete": self.next_ordinal == self.stop,
            "aggregate": self.aggregate,
        }

    def _write_checkpoint(self) -> None:
        _atomic_private_json(self.checkpoint_path, self._checkpoint_payload())
        self.checkpoint_bytes = self.checkpoint_path.stat().st_size

    def storage_stats(self) -> dict:
        """Return aggregate-only checkpoint/log accounting (no strategy data)."""
        return {
            "checkpoint_count": int(self.checkpoint_count),
            "log_bytes": int(self.log_bytes),
            "checkpoint_bytes": int(self.checkpoint_bytes),
            "completed": int(self.completed),
            "next_ordinal": int(self.next_ordinal),
        }

    def append_checkpoint(self, next_ordinal: int, aggregate: dict) -> None:
        first_ordinal = self.next_ordinal
        if (type(next_ordinal) is not int
                or not first_ordinal < next_ordinal <= self.stop):
            raise ValueError("aggregate checkpoint is not the next contiguous range")
        if not isinstance(aggregate, dict):
            raise ValueError("aggregate checkpoint must be an object")
        _ensure_workspace_reserve(self.log_path)
        encoded = json.dumps({
            "campaign": CAMPAIGN,
            "shard": self.shard,
            "first_ordinal": first_ordinal,
            "next_ordinal": next_ordinal,
            "completed": next_ordinal - self.start,
            "aggregate": aggregate,
        }, sort_keys=True, separators=(",", ":")) + "\n"
        with self.log_path.open("a", encoding="utf-8") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(self.log_path, 0o600)
        self.completed = next_ordinal - self.start
        self.next_ordinal = next_ordinal
        self.aggregate = aggregate
        self.has_checkpoint = True
        self.checkpoint_count += 1
        self.log_bytes = self.log_path.stat().st_size
        self._write_checkpoint()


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


def _prepare_dev_only(workspace: Path, target: Path, base_manifest: dict) -> tuple[Path, Path]:
    """Create only dev input files; never create/read a held-out artifact."""
    repo_root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location(
        "spotlight_lab_private_d2d_generator",
        repo_root / "datasets" / "generate_d2d_pilot.py",
    )
    generator = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(generator)

    source_manifest = workspace / "manifests" / "d2d-seed42-100.json"
    qrels_file = workspace / "datasets" / "robust04" / "qrels.robust2004.txt"
    corpus_root = workspace / "corpus"
    try:
        source_manifest.resolve(strict=True).relative_to(workspace)
        qrels_file.resolve(strict=True).relative_to(workspace)
        corpus_root.resolve(strict=True).relative_to(workspace)
    except (OSError, ValueError):
        raise ValueError("workspace inputs are outside the selected workspace")
    if generator._sha256_file(source_manifest) != EXPECTED_SOURCE_SHA256:
        raise ValueError("source manifest hash mismatch")
    if generator._sha256_file(qrels_file) != EXPECTED_QRELS_SHA256:
        raise ValueError("qrels hash mismatch")

    members_path, qrels_path = target / "members_dev.json", target / "qrels_dev.json"
    frozen_split = base_manifest["split_definition"]
    if target.is_symlink() or members_path.is_symlink() or qrels_path.is_symlink():
        raise ValueError("private dev input paths must not be symlinks")
    if members_path.exists() and qrels_path.exists():
        if (generator._sha256_file(members_path) != frozen_split["members_dev_sha256"]
                or generator._sha256_file(qrels_path)
                != frozen_split["qrels_dev_file_sha256"]):
            raise ValueError("existing private dev inputs do not match frozen hashes")
        return members_path, qrels_path
    if members_path.exists() or qrels_path.exists():
        raise ValueError("private dev input set is incomplete")

    source_meta, sources = generator._read_sources(source_manifest)
    qrels, _ = generator._read_qrels(qrels_file)
    # Split from the frozen seed and source metadata first. Relevance and
    # source bodies are then materialized for dev indices only.
    prepared = []
    for source in sources:
        topics = tuple(topic for topic in source["positive_topics"] if topic in qrels)
        if topics:
            prepared.append({
                **source,
                "scored_positive_topics": topics,
            })
    if len(prepared) != len(sources):
        raise ValueError("frozen D2D pilot eligibility changed")
    dev_indices, _unused_test_indices = generator._split_components(
        prepared, int(frozen_split["seed"])
    )
    if len(dev_indices) != int(frozen_split["dev_inputs"]):
        raise ValueError("frozen dev input count changed")

    dev_members = []
    dev_qrels = {}
    for index in sorted(dev_indices, key=lambda item: prepared[item]["doc_id"]):
        source = prepared[index]
        doc_id = source["doc_id"]
        body_path = generator._source_path(corpus_root, doc_id)
        topics = source["scored_positive_topics"]
        relevant = {
            relevant_id
            for topic in topics
            for relevant_id, grade in qrels.get(topic, {}).items()
            if grade != 0 and relevant_id != doc_id
        }
        if not relevant:
            raise ValueError("a frozen dev input has no positive qrels peers")
        for relevant_id in relevant:
            generator._source_path(corpus_root, relevant_id)
        text = body_path.read_text(encoding="utf-8", errors="replace")
        relpath = f"{doc_id}.txt"
        dev_members.append({
            "doc_id": doc_id,
            "relpath": relpath,
            "positive_topics": list(topics),
            "coverage_token": generator.coverage_token_from_text(text),
            "sha256": generator._sha256_file(body_path),
            "bytes": body_path.stat().st_size,
        })
        dev_qrels[doc_id] = {
            "source": relpath,
            "relevant": {f"{peer}.txt": 1 for peer in sorted(relevant)},
        }

    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(target, 0o700)
    _atomic_private_text(
        members_path,
        json.dumps(
            {"files": dev_members}, sort_keys=True, ensure_ascii=False, indent=2
        ) + "\n",
    )
    _atomic_private_text(
        qrels_path,
        json.dumps(dev_qrels, sort_keys=True, ensure_ascii=False, indent=2) + "\n",
    )
    if (generator._sha256_file(members_path) != frozen_split["members_dev_sha256"]
            or generator._sha256_file(qrels_path)
            != frozen_split["qrels_dev_file_sha256"]):
        raise ValueError("generated dev inputs do not match frozen hashes")
    return members_path, qrels_path


def _metric(metrics: dict, name: str) -> float | None:
    value = metrics.get(name)
    return float(value) if isinstance(value, (int, float)) and math.isfinite(value) else None


def _privacy_safe_strategy_result(
    ordinal: int,
    strategy_id: str,
    strategy: dict,
    scored: dict,
    errors: dict,
    cache_before: tuple[int, int],
    cache_after: tuple[int, int],
    paired: dict | None,
    rankings: dict,
    latencies: dict | None = None,
) -> dict:
    aggregate = scored.get("aggregate", {})
    n_scored = int(scored.get("n_scored") or 0)
    error_count = sum(bool(value) for value in errors.values())
    timeout_count = sum("timeout" in str(value).lower() for value in errors.values() if value)
    latency = scored.get("latency_s", {})
    hits = []
    # The evaluator uses metric-name conventions from manifest K.
    hit1 = _metric(aggregate, "Hit@1") if n_scored else None
    hitk = _metric(aggregate, "Hit@100") if n_scored else None
    mrr = _metric(aggregate, "MRR@100") if n_scored else None
    coverage_value = scored.get("coverage")
    coverage = (
        float(coverage_value)
        if isinstance(coverage_value, (int, float))
        and not isinstance(coverage_value, bool)
        and math.isfinite(coverage_value)
        else 0.0
    )

    topic_rows = [
        row for row in scored.get("topics", [])
        if isinstance(row, dict) and row.get("status") == "scored"
    ]

    def exact_hits(metric_name: str) -> int | None:
        values = [row.get("metrics", {}).get(metric_name) for row in topic_rows]
        if not values or any(
            not isinstance(value, (int, float)) or not math.isfinite(value)
            for value in values
        ):
            return None
        return sum(value > 0 for value in values)

    if hit1 is not None:
        hits.append({"metric": "Hit@1", "rate": hit1, "hits": exact_hits("Hit@1"), "n": n_scored})
    if hitk is not None:
        hits.append({"metric": "Candidate Hit@100", "rate": hitk, "hits": exact_hits("Hit@100"), "n": n_scored})
    zero_candidates = sum(
        1 for topic_id, ranking in rankings.items()
        if not errors.get(topic_id) and not ranking
    )
    if latencies is not None:
        successful_latencies = sorted(
            float(value)
            for topic_id, value in latencies.items()
            if not errors.get(topic_id)
            and isinstance(value, (int, float))
            and math.isfinite(value)
        )
        latency_n = len(successful_latencies)
        latency = {
            "n": latency_n,
            "mean": (
                sum(successful_latencies) / latency_n if latency_n else None
            ),
            "p50": (
                successful_latencies[max(0, math.ceil(0.50 * latency_n) - 1)]
                if latency_n else None
            ),
            "p95": (
                successful_latencies[max(0, math.ceil(0.95 * latency_n) - 1)]
                if latency_n else None
            ),
        }
    else:
        latency_n = n_scored
        latency = {**latency, "n": latency_n}
    return {
        "ordinal": ordinal,
        "strategy_id": strategy_id,
        "strategy_hash": compiler.strategy_hash(strategy),
        "status": "scored" if not error_count else "scored-with-errors",
        "primary_Hit@1": hits[0] if hits and hits[0]["metric"] == "Hit@1" else {
            "hits": None, "n": n_scored, "rate": None,
        },
        "candidate_Hit@K": next(
            (value for value in hits if value["metric"] == "Candidate Hit@100"),
            {"hits": None, "n": n_scored, "rate": None},
        ),
        "Hit@100_secondary": next(
            (value for value in hits if value["metric"] == "Candidate Hit@100"),
            {"hits": None, "n": n_scored, "rate": None},
        ),
        "MRR@100": mrr,
        "n_scored": n_scored,
        "latency_n": latency_n,
        "n_excluded": int(scored.get("n_excluded_or_disqualified") or 0),
        "coverage": coverage,
        "zero_candidates": zero_candidates,
        "errors": error_count,
        "timeouts": timeout_count,
        "latency_s": latency,
        "paired_baseline": paired,
        "cache_hits": cache_after[0] - cache_before[0],
        "cache_misses": cache_after[1] - cache_before[1],
    }


def _select_best(current: dict | None, candidate: dict) -> dict:
    def key(row):
        hit1 = row["primary_Hit@1"].get("rate")
        hitk = row["candidate_Hit@K"].get("rate")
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
    return candidate if current is None or key(candidate) > key(current) else current


def _attach_verified_coverage(scored: dict, coverage: float) -> dict:
    """Echo the verified campaign coverage into one scored outcome."""
    updated = dict(scored)
    updated["coverage"] = float(coverage)
    return updated


def _score_with_error_exclusions(
    rankings: dict,
    latencies: dict,
    dev_qrels: dict,
    errors: dict | None,
    num_queries: dict | None,
    *,
    scoring_manifest: dict,
    corpus_snapshot: str,
    verified_coverage: float,
) -> dict:
    """Score only successfully completed topics; count errors as excluded."""
    from . import optimizer

    error_ids = {
        topic_id for topic_id, error in (errors or {}).items() if error
    }
    scored_qrels = {
        topic_id: qrels
        for topic_id, qrels in dev_qrels.items()
        if topic_id not in error_ids
    }
    scored = optimizer._score_rankings(
        rankings,
        latencies,
        scored_qrels,
        scoring_manifest,
        corpus_snapshot=corpus_snapshot,
        coverage=float(verified_coverage),
        use_ir_measures=None,
        num_queries=num_queries,
    )
    if error_ids:
        scored = dict(scored)
        scored["n_excluded_or_disqualified"] = (
            int(scored.get("n_excluded_or_disqualified", 0)) + len(error_ids)
        )
        reasons = dict(scored.get("exclusions_by_reason", {}))
        reasons["search-error"] = reasons.get("search-error", 0) + len(error_ids)
        scored["exclusions_by_reason"] = reasons
        rows = list(scored.get("topics", []))
        seen = {
            row.get("topic_id") for row in rows if isinstance(row, dict)
        }
        for topic_id in sorted(error_ids):
            if topic_id not in seen:
                rows.append({
                    "topic_id": topic_id,
                    "status": "excluded",
                    "reason": "search-error",
                    "metrics": {},
                    "latency_s": 0.0,
                    "cost": 0.0,
                    "num_queries": 0,
                    "num_retrieved": 0,
                    "empty": True,
                    "self_excluded": False,
                })
        scored["topics"] = rows
        scored["n_topics"] = len(rows)
        scored["exclusion_rate"] = (
            (len(rows) - int(scored.get("n_scored", 0))) / len(rows)
            if rows else 0.0
        )
    return _attach_verified_coverage(scored, verified_coverage)


def _scoped_search(
    spotlight_mod,
    root: Path,
    query: str,
    *,
    timeout_s: float,
    max_paths: int,
):
    """Run one scoped search and surface timeout/failure as an explicit error."""
    result = spotlight_mod.search(
        root, query, timeout=timeout_s, max_paths=max_paths
    )
    if getattr(result, "timed_out", False):
        raise RuntimeError("search-timeout")
    if int(getattr(result, "returncode", 0)) != 0:
        raise RuntimeError("search-failed")
    return result


def _checkpoint_counts(
    run_dir: Path,
) -> tuple[dict[int, int], dict[int, tuple[int, int]]]:
    counts: dict[int, int] = {}
    recorded_ranges: dict[int, tuple[int, int]] = {}
    for checkpoint_path in sorted(
        run_dir.glob("shard-*.aggregate.checkpoint.json")
    ):
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        if not isinstance(checkpoint, dict) or "shard" not in checkpoint:
            raise ValueError("shard summary checkpoint is invalid")
        shard_index = int(checkpoint["shard"])
        counts[shard_index] = int(checkpoint.get("completed", 0))
        recorded_ranges[shard_index] = tuple(checkpoint.get("range", ()))
    return counts, recorded_ranges


def _checkpoint_completion(
    run_dir: Path,
    ranges: Iterable[tuple[int, int]],
    total: int,
) -> dict:
    """Return aggregate-only per-shard progress and complete-union status."""
    expected_ranges = tuple(ranges)
    checkpoint_counts, checkpoint_ranges = _checkpoint_counts(run_dir)
    for index, (range_start, range_stop) in enumerate(expected_ranges):
        if range_start == range_stop and index not in checkpoint_counts:
            checkpoint_counts[index] = 0
            checkpoint_ranges[index] = (range_start, range_stop)
    ranges_match = (
        set(checkpoint_ranges) == set(range(len(expected_ranges)))
        and all(
            checkpoint_ranges[index] == expected_ranges[index]
            for index in range(len(expected_ranges))
        )
    )
    completed_total = sum(
        int(checkpoint_counts.get(index, 0))
        for index in range(len(expected_ranges))
    )
    progress = [
        {
            "shard": index,
            "range": [range_start, range_stop],
            "completed": int(checkpoint_counts.get(index, 0)),
            "complete": (
                int(checkpoint_counts.get(index, 0)) == range_stop - range_start
            ),
            "recorded_range_matches": (
                checkpoint_ranges.get(index) == (range_start, range_stop)
            ),
        }
        for index, (range_start, range_stop) in enumerate(expected_ranges)
    ]
    return {
        "checkpoint_counts": checkpoint_counts,
        "checkpoint_ranges_match": ranges_match,
        "completed_total": completed_total,
        "full_search_complete": (
            ranges_match
            and verify_completed_counts(checkpoint_counts, expected_ranges, total)
        ),
        "shard_progress": progress,
    }


def run_exhaustive(
    *,
    workspace: Path,
    shard: int = 0,
    shard_count: int = 1,
    checkpoint_every: int = DEFAULT_CHECKPOINT_EVERY,
) -> dict:
    """Execute or resume one contiguous shard with no strategy/time cutoff."""
    from . import benchmark, features, optimizer, probe, spotlight

    invocation_begin = time.monotonic()
    if type(checkpoint_every) is not int or checkpoint_every <= 0:
        raise ValueError("checkpoint interval must be positive")
    workspace = workspace.resolve(strict=True)
    summary = validated_space_summary()
    _require_exhaustive_space(summary)
    total = summary["validated_total"]
    ranges = shard_ranges(total, shard_count)
    if type(shard) is not int or not 0 <= shard < shard_count:
        raise ValueError("shard index is out of range")
    start, stop = ranges[shard]
    repo_root = Path(__file__).resolve().parents[2]
    corpus_root = (workspace / "corpus").resolve(strict=True)
    qrels_file = (workspace / "datasets" / "robust04" / "qrels.robust2004.txt").resolve(strict=True)
    run_dir = workspace / "runs" / CAMPAIGN
    private_input_dir = workspace / "runs" / "spotlight-lab-private-dev-v1"
    if (_within(run_dir, repo_root) or _within(run_dir, corpus_root)
            or not _within(run_dir, workspace)):
        raise ValueError("campaign output overlaps protected data")
    if (_within(private_input_dir, repo_root)
            or _within(private_input_dir, corpus_root)
            or not _within(private_input_dir, workspace)):
        raise ValueError("private input directory overlaps protected data")
    run_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(run_dir, 0o700)

    inventory_spec = importlib.util.spec_from_file_location(
        "spotlight_lab_private_inventory",
        repo_root / "datasets" / "prepare_robust04.py",
    )
    inventory = importlib.util.module_from_spec(inventory_spec)
    assert inventory_spec.loader is not None
    inventory_spec.loader.exec_module(inventory)
    preflight = inventory.validate_inventory(workspace, corpus_root, qrels_file)
    if preflight.get("status") != "inventory-verified":
        raise ValueError("read-only source inventory preflight failed")
    index_enabled, index_snapshot = _read_only_index_status(corpus_root)
    if not index_enabled:
        raise ValueError("containing-volume Spotlight indexing is not enabled")

    base_manifest_path = repo_root / "datasets" / "robust04_manifest.json"
    base_manifest = json.loads(base_manifest_path.read_text(encoding="utf-8"))
    scoring_manifest = _campaign_scoring_manifest(base_manifest)
    settings = _execution_settings(base_manifest)
    members_path, qrels_path = _prepare_dev_only(
        workspace, private_input_dir, base_manifest
    )
    members = json.loads(members_path.read_text(encoding="utf-8"))
    dev_qrels = json.loads(qrels_path.read_text(encoding="utf-8"))
    if len(members.get("files", [])) != 80 or len(dev_qrels) != 80:
        raise ValueError("frozen dev input count mismatch")
    actual_dev_hash = benchmark.qrels_hash(dev_qrels)
    if actual_dev_hash != base_manifest.get("qrels_dev_sha256"):
        raise ValueError("dev qrels do not match frozen hash")
    print(json.dumps({
        "campaign": CAMPAIGN,
        "stage": "dev-inputs-verified",
        "dev_inputs": 80,
        "heldout_artifacts_accessed": False,
    }, sort_keys=True), flush=True)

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
    print(json.dumps({
        "campaign": CAMPAIGN,
        "stage": "scoped-coverage-passed",
        "found": 80,
        "total": 80,
        "coverage": 1.0,
    }, sort_keys=True), flush=True)
    verified_coverage = float(coverage.get("coverage", 0.0))

    snapshot = benchmark.corpus_snapshot(corpus_root, include_files=False)
    if snapshot.get("digest") != base_manifest.get("expected_snapshot"):
        raise ValueError("corpus snapshot does not match frozen manifest")
    index_snapshot = _canonical_digest({
        "index_status_snapshot": index_snapshot,
        "volume_index_enabled": index_enabled,
        "host": platform.node(),
        "os": platform.platform(),
        "scope_method": "mdfind-onlyin",
    })
    idf_cache_path = run_dir / "idf-cache.json"
    idf, idf_status = features.load_or_build_idf_cache(
        idf_cache_path,
        benchmark.CorpusTextStore(corpus_root),
        corpus_snapshot=snapshot["digest"],
        repo_root=repo_root,
        corpus_root=corpus_root,
    )
    print(json.dumps({
        "campaign": CAMPAIGN,
        "stage": "idf-cache-ready",
        "cache_status": idf_status,
    }, sort_keys=True), flush=True)
    corpus_texts = benchmark.CorpusTextStore(corpus_root)
    search_fn = lambda root, query: _scoped_search(
        spotlight,
        root,
        query,
        timeout_s=settings["timeout_s"],
        max_paths=settings["max_paths"],
    )
    input_records = {
        record["relpath"]: record for record in members["files"]
    }
    cache = PrivateQueryCache(
        run_dir / "query-cache.sqlite3",
        corpus_snapshot=snapshot["digest"],
        index_snapshot=index_snapshot,
        corpus_root=corpus_root,
        input_records=input_records,
        execution_settings=settings,
    )
    cache.search_fn = search_fn
    cache_start = (cache.hits, cache.misses)

    journal = ShardJournal(run_dir, shard, start, stop, total)
    aggregate = journal.aggregate

    baseline_rel = _campaign_config().get(
        "baseline_strategy", "strategies/baseline-a.json"
    )
    if (not isinstance(baseline_rel, str) or not baseline_rel
            or Path(baseline_rel).is_absolute()):
        raise ValueError("invalid frozen baseline strategy path")
    baseline_strategy = json.loads(
        (repo_root / baseline_rel).read_text(encoding="utf-8")
    )
    expected_baseline_hash = base_manifest.get("baseline_strategy_hash")
    if (expected_baseline_hash
            and compiler.strategy_hash(baseline_strategy) != expected_baseline_hash):
        raise ValueError("baseline strategy hash does not match frozen manifest")
    # Recompute baseline per-input outcomes in memory on resume; raw outcomes
    # are not persisted and the exact query cache avoids duplicate Spotlight.
    baseline_data = optimizer._execute_strategy(
        baseline_strategy,
        dev_qrels=dev_qrels,
        corpus_texts=corpus_texts,
        corpus_root=corpus_root,
        search_fn=search_fn,
        k=settings["K"],
        idf=idf,
        pseudodoc_provider=None,
        max_search_workers=settings["workers"],
        search_cache=cache,
    )
    baseline_rankings, _, baseline_latencies, baseline_errors, baseline_queries, _ = baseline_data
    baseline_error_ids = {
        topic_id for topic_id, error in baseline_errors.items() if error
    }
    baseline_scored = _score_with_error_exclusions(
        baseline_rankings,
        baseline_latencies,
        dev_qrels,
        baseline_errors,
        baseline_queries,
        scoring_manifest=scoring_manifest,
        corpus_snapshot=snapshot["digest"],
        verified_coverage=verified_coverage,
    )
    baseline_rows = baseline_scored.get("topics", [])
    baseline_outcome = _privacy_safe_strategy_result(
        -1,
        "baseline",
        baseline_strategy,
        baseline_scored,
        baseline_errors,
        cache_start,
        (cache.hits, cache.misses),
        None,
        baseline_rankings,
        latencies=baseline_latencies,
    )
    aggregate["baseline"] = baseline_outcome

    strategy_loop_begin = time.monotonic()
    checkpoint_counts_start, _ = _checkpoint_counts(run_dir)
    other_completed = sum(
        completed for index, completed in checkpoint_counts_start.items()
        if index != shard
    )
    for ordinal, strategy_id, strategy in iter_strategies(journal.next_ordinal, stop):
        before = (cache.hits, cache.misses)
        try:
            result = optimizer._execute_strategy(
                strategy,
                dev_qrels=dev_qrels,
                corpus_texts=corpus_texts,
                corpus_root=corpus_root,
                search_fn=search_fn,
                k=settings["K"],
                idf=idf,
                pseudodoc_provider=None,
                max_search_workers=settings["workers"],
                search_cache=cache,
            )
            rankings, _queries, latencies, errors, num_queries, _expansions = result
            scored = _score_with_error_exclusions(
                rankings,
                latencies,
                dev_qrels,
                errors,
                num_queries,
                scoring_manifest=scoring_manifest,
                corpus_snapshot=snapshot["digest"],
                verified_coverage=verified_coverage,
            )
            paired = optimizer._paired_baseline_comparison(
                baseline_rows,
                scored.get("topics", []),
                k=settings["K"],
                baseline_error_ids=baseline_error_ids,
                candidate_error_ids={
                    topic_id for topic_id, error in errors.items() if error
                },
            )
            row = _privacy_safe_strategy_result(
                ordinal,
                strategy_id,
                strategy,
                scored,
                errors,
                before,
                (cache.hits, cache.misses),
                paired,
                rankings,
                latencies=latencies,
            )
        except Exception as error:
            if getattr(error, "campaign_fatal", False):
                raise
            # Exception text can contain terms or paths. Persist type only.
            row = {
                "ordinal": ordinal,
                "strategy_id": strategy_id,
                "strategy_hash": compiler.strategy_hash(strategy),
                "status": "error",
                "error_type": type(error).__name__,
                "n_scored": 0,
                "n_excluded": 80,
                "coverage": 0.0,
                "zero_candidates": 80,
                "errors": 80,
                "timeouts": 0,
                "cache_hits": cache.hits - before[0],
                "cache_misses": cache.misses - before[1],
            }
        aggregate = _accumulate_outcome(aggregate, row)
        completed_count = ordinal - start + 1
        # Progress is aggregate-only. No path, term, ID, query, or output rows.
        if completed_count % checkpoint_every == 0 or ordinal + 1 == stop:
            journal.append_checkpoint(ordinal + 1, aggregate)
            print(json.dumps({
                "campaign": CAMPAIGN,
                "shard": shard,
                "shard_count": shard_count,
                "completed_in_shard": completed_count,
                "shard_total": stop - start,
                "completed_total": other_completed + completed_count,
                "validated_total": total,
                "error_strategies": aggregate["error_strategies"],
                "cache_hits": aggregate["cache_hits"],
                "cache_misses": aggregate["cache_misses"],
            }, sort_keys=True), flush=True)

    strategy_loop_s = time.monotonic() - strategy_loop_begin
    elapsed_s = time.monotonic() - invocation_begin
    cache_storage = cache.storage_stats()
    journal_storage = journal.storage_stats()
    cache.close()
    best = aggregate.get("best")
    if best is not None:
        best = {
            **best,
            "strategy": strategy_at(int(best["ordinal"])),
        }
    completion = _checkpoint_completion(run_dir, ranges, total)
    result = {
        "campaign": CAMPAIGN,
        "shard": shard,
        "shard_count": shard_count,
        "shard_range": [start, stop],
        "shard_completed": journal.next_ordinal - start,
        "validated_total": total,
        "accepted_total": summary["validated_total"],
        "invalid_total": summary["invalid_total"],
        "scoring_budgets": scoring_manifest["budgets"],
        "completed_total": completion["completed_total"],
        "full_search_complete": completion["full_search_complete"],
        "shard_progress": completion["shard_progress"],
        "checkpoint_every": checkpoint_every,
        "storage": {
            "checkpoint": journal_storage,
            "cache": cache_storage,
            "min_free_reserve_bytes": MIN_FREE_BYTES,
        },
        "execution_settings": settings,
        "elapsed_s_this_invocation": elapsed_s,
        "elapsed_s_strategy_loop": strategy_loop_s,
        "coverage": {"found": 80, "total": 80, "rate": verified_coverage},
        "idf_cache": idf_status,
        "cache_hits": aggregate["cache_hits"],
        "cache_misses": aggregate["cache_misses"],
        "aggregate": aggregate,
        "best_aggregate": best,
        "shared_host_index": True,
    }
    _atomic_private_json(run_dir / f"shard-{shard:05d}.summary.json", result)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run/resume the full Robust04 dev Cartesian strategy search."
    )
    parser.add_argument(
        "--workspace",
        default=None,
        help="Kaseifu-style workspace root (default: ~/Documents/kaseifu-benchmark).",
    )
    parser.add_argument("--shard", type=int, default=0)
    parser.add_argument("--shards", type=int, default=1)
    parser.add_argument("--checkpoint-every", type=int, default=DEFAULT_CHECKPOINT_EVERY)
    parser.add_argument("--count-only", action="store_true")
    parser.add_argument(
        "--equivalence-summary",
        action="store_true",
        help="Print the read-only structural equivalence-class analysis (no scoring).",
    )
    args = parser.parse_args(argv)
    try:
        if args.equivalence_summary:
            from .robust04_equivalence import structural_equivalence_plan

            output = structural_equivalence_plan()
        elif args.count_only:
            output = validated_space_summary()
        else:
            output = run_exhaustive(
                workspace=_resolve_workspace(args.workspace),
                shard=args.shard,
                shard_count=args.shards,
                checkpoint_every=args.checkpoint_every,
            )
    except (OSError, RuntimeError, sqlite3.Error, ValueError, TypeError, KeyError) as error:
        # Exception messages may contain restricted workspace paths or content.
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
