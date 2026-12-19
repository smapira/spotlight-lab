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


def _parameter_choices() -> tuple[list, ...]:
    """Return compiler-ordered Cartesian axes, including every local arm."""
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
    rewriters: list[tuple[str, dict]] = [("none", {})]
    for feedback_docs, expansion_terms in itertools.product(range(1, 9), repeat=2):
        rewriters.append(("prf", {
            "feedback_docs": feedback_docs,
            "expansion_terms": expansion_terms,
        }))
    for arm in ("q2d-distill", "q2d-naive"):
        rewriters.extend(
            (arm, {"expansion_terms": amount}) for amount in range(1, 9)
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
    """Return exact counts for the full compiler-supported product."""
    domain_checks = _validate_factorized_domains()
    accepted_domains = [
        len(AXES[0]), len(AXES[1]), len(AXES[2]), len(AXES[3]),
        len(AXES[4]), len(AXES[5]), len(AXES[6]), len(AXES[7]), len(AXES[8]),
    ]
    if any(domain_checks["invalid_by_axis"].values()):
        accepted = math.prod(
            domain_checks["accepted_by_axis"][name]
            for name in AXIS_NAMES
        )
    else:
        accepted = math.prod(accepted_domains)
    prevalidation = math.prod(len(axis) for axis in AXES)
    return {
        "campaign": CAMPAIGN,
        "prevalidation_bound": prevalidation,
        "validated_total": accepted,
        "invalid_total": prevalidation - accepted,
        "axis_sizes": dict(zip(AXIS_NAMES, accepted_domains)),
        "compiler_domain_checks": domain_checks,
        "campaign_budgets": _campaign_budgets(),
        "enumeration": "lexicographic-cartesian-by-compiler-domain-order",
    }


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
    total = math.prod(len(axis) for axis in AXES)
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
    ):
        self.path = path
        _ensure_workspace_reserve(self.path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.path.parent, 0o700)
        self.corpus_snapshot = corpus_snapshot
        self.index_snapshot = index_snapshot
        self.corpus_root = corpus_root
        self.input_records = input_records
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
            k=EXECUTION_SETTINGS["K"],
            scope_hash=self.scope_hash,
            path_cap=EXECUTION_SETTINGS["max_paths"],
            execution_settings=EXECUTION_SETTINGS,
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
                        continue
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
                    self.has_checkpoint = True
        if self.completed > stop - start:
            raise ValueError("shard aggregate log is not a contiguous prefix")
        self.next_ordinal = start + self.completed
        if self.checkpoint_path.exists():
            checkpoint = json.loads(self.checkpoint_path.read_text(encoding="utf-8"))
            if (checkpoint.get("shard") != shard
                    or checkpoint.get("campaign") != CAMPAIGN
                    or checkpoint.get("range") != [start, stop]
                    or checkpoint.get("completed") != self.completed
                    or checkpoint.get("next_ordinal") != self.next_ordinal
                    or checkpoint.get("aggregate") != self.aggregate):
                raise ValueError("shard checkpoint does not match its log")

    def append_checkpoint(self, next_ordinal: int, aggregate: dict) -> None:
        first_ordinal = self.next_ordinal
        if (type(next_ordinal) is not int
                or not first_ordinal < next_ordinal <= self.stop):
            raise ValueError("aggregate checkpoint is not the next contiguous range")
        _ensure_workspace_reserve(self.log_path)
        with self.log_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({
                "campaign": CAMPAIGN,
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
            "campaign": CAMPAIGN,
            "shard": self.shard,
            "range": [self.start, self.stop],
            "next_ordinal": self.next_ordinal,
            "completed": self.completed,
            "complete": self.next_ordinal == self.stop,
            "aggregate": aggregate,
        })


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
    hit1 = _metric(aggregate, "Hit@1")
    hitk = _metric(aggregate, "Hit@100")
    mrr = _metric(aggregate, "MRR@100")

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
    zero_candidates = sum(not ranking for ranking in rankings.values())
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
        "coverage": float(scored.get("coverage", 0.0)),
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
    search_fn = lambda root, query: spotlight.search(
        root,
        query,
        timeout=EXECUTION_SETTINGS["timeout_s"],
        max_paths=EXECUTION_SETTINGS["max_paths"],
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
    )
    cache.search_fn = search_fn
    cache_start = (cache.hits, cache.misses)

    journal = ShardJournal(run_dir, shard, start, stop, total)
    aggregate = journal.aggregate

    baseline_strategy = json.loads(
        (repo_root / "strategies" / "baseline-a.json").read_text(encoding="utf-8")
    )
    # Recompute baseline per-input outcomes in memory on resume; raw outcomes
    # are not persisted and the exact query cache avoids duplicate Spotlight.
    baseline_data = optimizer._execute_strategy(
        baseline_strategy,
        dev_qrels=dev_qrels,
        corpus_texts=corpus_texts,
        corpus_root=corpus_root,
        search_fn=search_fn,
        k=100,
        idf=idf,
        pseudodoc_provider=None,
        max_search_workers=EXECUTION_SETTINGS["workers"],
        search_cache=cache,
    )
    baseline_rankings, _, baseline_latencies, baseline_errors, baseline_queries, _ = baseline_data
    baseline_scored = optimizer._score_rankings(
        baseline_rankings,
        baseline_latencies,
        dev_qrels,
        scoring_manifest,
        corpus_snapshot=snapshot["digest"],
        coverage=1.0,
        use_ir_measures=None,
        num_queries=baseline_queries,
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
    other_completed = 0
    for checkpoint_path in run_dir.glob("shard-*.aggregate.checkpoint.json"):
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        if checkpoint.get("shard") != shard:
            other_completed += int(checkpoint.get("completed", 0))
    for ordinal, strategy_id, strategy in iter_strategies(journal.next_ordinal, stop):
        before = (cache.hits, cache.misses)
        try:
            result = optimizer._execute_strategy(
                strategy,
                dev_qrels=dev_qrels,
                corpus_texts=corpus_texts,
                corpus_root=corpus_root,
                search_fn=search_fn,
                k=100,
                idf=idf,
                pseudodoc_provider=None,
                max_search_workers=EXECUTION_SETTINGS["workers"],
                search_cache=cache,
            )
            rankings, _queries, latencies, errors, num_queries, _expansions = result
            scored = optimizer._score_rankings(
                rankings,
                latencies,
                dev_qrels,
                scoring_manifest,
                corpus_snapshot=snapshot["digest"],
                coverage=1.0,
                use_ir_measures=None,
                num_queries=num_queries,
            )
            paired = optimizer._paired_baseline_comparison(
                baseline_rows,
                scored.get("topics", []),
                k=100,
                baseline_error_ids={
                    topic_id for topic_id, error in baseline_errors.items() if error
                },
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
    cache.close()
    best = aggregate.get("best")
    if best is not None:
        best = {
            **best,
            "strategy": strategy_at(int(best["ordinal"])),
        }
    checkpoint_counts = {}
    checkpoint_ranges = {}
    for checkpoint_path in run_dir.glob("shard-*.aggregate.checkpoint.json"):
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        checkpoint_counts[int(checkpoint["shard"])] = int(checkpoint["completed"])
        checkpoint_ranges[int(checkpoint["shard"])] = tuple(checkpoint["range"])
    for index, (range_start, range_stop) in enumerate(ranges):
        if range_start == range_stop and index not in checkpoint_counts:
            checkpoint_counts[index] = 0
            checkpoint_ranges[index] = (range_start, range_stop)
    checkpoint_ranges_match = (
        set(checkpoint_ranges) == set(range(len(ranges)))
        and all(checkpoint_ranges[index] == ranges[index]
                for index in range(len(ranges)))
    )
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
        "completed_total": sum(checkpoint_counts.values()),
        "full_search_complete": (
            checkpoint_ranges_match
            and verify_completed_counts(checkpoint_counts, ranges, total)
        ),
        "elapsed_s_this_invocation": elapsed_s,
        "elapsed_s_strategy_loop": strategy_loop_s,
        "coverage": {"found": 80, "total": 80, "rate": 1.0},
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
    except (OSError, RuntimeError, sqlite3.Error, ValueError) as error:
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
