"""Append-only trial ledger (T3-02, architecture D6/D12).

One JSON object per line (JSONL), append-only, resumable. The strategy
canonical-form hash is the dedup key: any hash already present counts as
``already_tested`` regardless of its earlier decision, so resumed campaigns
never double-count. Crashes/timeouts are recorded as ``crashed`` /
``discarded`` rows (never silently dropped) and the incumbent is reverted
(optimizer keeps the old best).

Required columns per trial (README §9 / program.md §5): strategy hash,
parent trial, hypothesis, dataset/split hash, OS build, index coverage,
adapter, generated queries, output references (privacy-safe), metrics,
latency, model/version, prompt hash, token/cost, decision, failure reason.
Ledger rows store corpus-*relative* doc ids only — never absolute paths,
file bodies, or credentials. ``assert_privacy_safe`` scans the serialized
row for forbidden patterns and refuses to append.

Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

DECISION_ACCEPTED = "accepted"
DECISION_REJECTED = "rejected"
DECISION_DISCARDED = "discarded"
DECISION_CRASHED = "crashed"
DECISIONS = (DECISION_ACCEPTED, DECISION_REJECTED, DECISION_DISCARDED, DECISION_CRASHED)

REQUIRED_COLUMNS = (
    "trial_id",
    "timestamp",
    "strategy",
    "strategy_hash",
    "parent_trial",
    "hypothesis",
    "dataset",
    "os_build",
    "coverage",
    "adapter",
    "queries",
    "outputs_ref",
    "metrics",
    "latency_s",
    "model",
    "model_version",
    "prompt_hash",
    "tokens",
    "cost",
    "decision",
    "failure_reason",
)

REQUIRED_DATASET_KEYS = (
    "corpus_version",
    "corpus_snapshot",
    "split",
    "qrels_sha256",
)

# Privacy scan: absolute research paths, home dirs, credential keys/values.
_FORBIDDEN_PATH_PATTERNS = (
    "/Volumes/",
    "/Users/",
    "/private/",
    "SpotlightLab.sparseimage",
)
_FORBIDDEN_KEY_PATTERNS = (
    "api_key",
    "apikey",
    "api-key",
    "secret",
    "password",
    "passwd",
    "credential",
    "bearer ",
)
_CREDENTIAL_VALUE = re.compile(
    r"(sk-[A-Za-z0-9]{8,}|xox[bpas]-[A-Za-z0-9-]{8,}|AKIA[0-9A-Z]{12,})"
)


def strategy_hash_for(strategy: dict) -> str:
    from . import compiler as compiler_mod

    return compiler_mod.strategy_hash(strategy)


def ranking_digest(ranking: list) -> str:
    canonical = json.dumps(list(ranking or ()), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def to_outputs_ref(rankings: dict) -> dict:
    """Build the privacy-safe output reference from {topic: [relpaths]}.

    Stores the full relative ranking (synthetic corpus ids are safe),
    plus a digest and top-5 shortcut for bounded diagnostics. Absolute
    paths are rejected here (callers must relativize first).
    """
    ref: dict = {}
    for topic, ranking in (rankings or {}).items():
        rels = list(ranking or ())
        for doc in rels:
            if not isinstance(doc, str):
                raise ValueError(f"non-string doc id for {topic!r}: {doc!r}")
            if doc.startswith("/") or ".." in Path(doc).parts:
                raise ValueError(
                    f"absolute/escaping doc id refused in ledger: {doc!r}"
                )
        ref[topic] = {
            "ranking": rels,
            "ranking_digest": ranking_digest(rels),
            "top5": rels[:5],
            "num_retrieved": len(rels),
            "empty": not rels,
        }
    return ref


def validate_entry(entry: dict) -> None:
    missing = [c for c in REQUIRED_COLUMNS if c not in entry]
    if missing:
        raise ValueError(f"ledger entry missing columns: {missing}")
    if entry["decision"] not in DECISIONS:
        raise ValueError(f"unknown decision: {entry['decision']!r}")
    dataset = entry.get("dataset") or {}
    missing_ds = [k for k in REQUIRED_DATASET_KEYS if k not in dataset]
    if missing_ds:
        raise ValueError(f"ledger dataset missing keys: {missing_ds}")
    if not isinstance(entry["trial_id"], int) or entry["trial_id"] < 0:
        raise ValueError(f"bad trial_id: {entry['trial_id']!r}")
    if not isinstance(entry["strategy_hash"], str) or not entry["strategy_hash"]:
        raise ValueError("strategy_hash must be a non-empty string")


def assert_privacy_safe(entry: dict) -> None:
    """Refuse rows carrying private content, full paths, or credentials."""
    text = json.dumps(entry, ensure_ascii=False)
    lowered = text.lower()
    for pattern in _FORBIDDEN_PATH_PATTERNS:
        if pattern.lower() in lowered:
            raise ValueError(
                f"privacy violation: ledger must not contain {pattern!r}"
            )
    for pattern in _FORBIDDEN_KEY_PATTERNS:
        if pattern in lowered:
            raise ValueError(
                f"privacy violation: ledger must not contain {pattern!r}"
            )
    if _CREDENTIAL_VALUE.search(text):
        raise ValueError("privacy violation: credential-like token in ledger")


def append_trial(ledger_path, entry: dict) -> Path:
    """Validate, privacy-scan, and append one trial row (creates parents)."""
    validate_entry(entry)
    assert_privacy_safe(entry)
    path = Path(ledger_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
    return path


def load_ledger(ledger_path) -> list:
    """Load ledger rows in file order; missing file means no trials yet."""
    path = Path(ledger_path)
    if not path.exists():
        return []
    rows: list = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def already_tested_hashes(rows: list) -> set:
    """Hashes already tried (any decision) — the resume dedup set."""
    return {row["strategy_hash"] for row in rows if row.get("strategy_hash")}


def next_trial_id(rows: list) -> int:
    if not rows:
        return 0
    return max(int(row.get("trial_id", -1)) for row in rows) + 1


def best_accepted(rows: list):
    """Latest accepted row, or None when nothing was accepted yet."""
    for row in reversed(rows):
        if row.get("decision") == DECISION_ACCEPTED:
            return row
    return None
