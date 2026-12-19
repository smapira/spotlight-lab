#!/usr/bin/env python3
"""Read-only, aggregate-only inventory validation for authorized Robust04 data.

The validator reads corpus metadata and qrels but never writes to either source
or to the repository. It emits counts and check statuses only; source paths,
filenames, qrels rows, and identifiers are never included in its output.

Example:
    python datasets/prepare_robust04.py \
        --workspace "$HOME/Documents/kaseifu-benchmark"

An inventory verification is not campaign readiness. The scoring universe is
the set of qrels-labeled topics; an official source topic absent from qrels is
excluded rather than treated as nonrelevant. Derivation, split, and Spotlight
coverage still need separate validation before scoring.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
from typing import Any

EXPECTED_DOC_COUNT = 528155
# The authorized qrels and D2D manifests define 249 label-bearing topics.
# The official source topic set has 250; its one topic without qrels is not a
# scorable unit and must not be imputed as a negative.
EXPECTED_TOPIC_COUNT = 249
EXPECTED_QRELS_SHA256 = (
    "f8f2c972d3c710d85daa7ead02daf4ffe2bbe3647c9f3904500182f43ddbf4c3"
)


def _is_within(path: Path, root: Path) -> bool:
    """Return whether resolved path is root or one of its descendants."""
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _count_corpus_documents(corpus_root: Path) -> int:
    """Count regular .txt files without exposing any entry names."""
    total = 0

    def raise_walk_error(error: OSError) -> None:
        raise error

    for directory, subdirs, files in os.walk(
        corpus_root, followlinks=False, onerror=raise_walk_error
    ):
        # Do not traverse symlinked directories, even if os.walk reports them.
        subdirs[:] = [
            name for name in subdirs
            if not (Path(directory) / name).is_symlink()
        ]
        for name in files:
            entry = Path(directory) / name
            if name.endswith(".txt") and not entry.is_symlink():
                try:
                    if entry.is_file():
                        total += 1
                except OSError:
                    # A changing or unreadable source cannot be treated as a
                    # complete inventory. Signal this through the walk error.
                    raise
    return total


def _qrels_inventory(qrels_file: Path) -> dict[str, int | str]:
    """Stream qrels bytes, returning only digest and aggregate counts."""
    digest = hashlib.sha256()
    topics: set[bytes] = set()
    qrels_rows = 0
    positive_judgments = 0
    malformed_rows = 0
    with qrels_file.open("rb") as source:
        for raw_line in source:
            digest.update(raw_line)
            fields = raw_line.split()
            if not fields:
                continue
            if len(fields) != 4:
                malformed_rows += 1
                continue
            try:
                grade = int(fields[3])
            except ValueError:
                malformed_rows += 1
                continue
            topics.add(fields[0])
            qrels_rows += 1
            if grade > 0:
                positive_judgments += 1
    return {
        "sha256": digest.hexdigest(),
        "topics": len(topics),
        "qrels_rows": qrels_rows,
        "positive_judgments": positive_judgments,
        "malformed_rows": malformed_rows,
    }


def validate_inventory(
    authorized_root: str | Path,
    corpus_root: str | Path,
    qrels_file: str | Path,
    *,
    expected_docs: int = EXPECTED_DOC_COUNT,
    expected_topics: int = EXPECTED_TOPIC_COUNT,
    expected_qrels_sha256: str = EXPECTED_QRELS_SHA256,
) -> dict[str, Any]:
    """Validate sources and return a privacy-safe aggregate-only result.

    The input paths are used only for containment and reading. They are never
    copied into the result. A successful result means inventory checks passed,
    not that the Robust04 campaign is ready to score.
    """
    result: dict[str, Any] = {
        "status": "blocked",
        "campaign": "robust04-derived-v1",
        "expected": {
            "documents": expected_docs,
            "topics": expected_topics,
            "qrels_sha256": expected_qrels_sha256,
        },
        "observed": {
            "documents": None,
            "topics": None,
            "qrels_rows": None,
            "positive_judgments": None,
            "malformed_qrels_rows": None,
            "qrels_sha256": None,
        },
        "checks": {
            "sources_within_authorized_root": False,
            "document_count_matches": False,
            "topic_count_matches": False,
            "qrels_sha256_matches": False,
            "qrels_rows_well_formed": False,
        },
        "blockers": [],
    }

    try:
        root = Path(authorized_root).resolve(strict=True)
        corpus = Path(corpus_root).resolve(strict=True)
        qrels = Path(qrels_file).resolve(strict=True)
        contained = (
            root.is_dir()
            and corpus.is_dir()
            and qrels.is_file()
            and _is_within(corpus, root)
            and _is_within(qrels, root)
        )
        result["checks"]["sources_within_authorized_root"] = contained
        if not contained:
            result["blockers"].append("source-scope-invalid")
            return result

        documents = _count_corpus_documents(corpus)
        qrels_counts = _qrels_inventory(qrels)
    except (OSError, RuntimeError, ValueError):
        # Avoid exception text: OS errors can disclose private source paths.
        result["blockers"].append("source-unavailable-or-unreadable")
        return result

    result["observed"].update({
        "documents": documents,
        "topics": qrels_counts["topics"],
        "qrels_rows": qrels_counts["qrels_rows"],
        "positive_judgments": qrels_counts["positive_judgments"],
        "malformed_qrels_rows": qrels_counts["malformed_rows"],
        "qrels_sha256": qrels_counts["sha256"],
    })
    result["checks"].update({
        "document_count_matches": documents == expected_docs,
        "topic_count_matches": qrels_counts["topics"] == expected_topics,
        "qrels_sha256_matches": qrels_counts["sha256"] == expected_qrels_sha256,
        "qrels_rows_well_formed": qrels_counts["malformed_rows"] == 0,
    })
    result["blockers"] = [
        name for name, passed in (
            ("document-count-mismatch", result["checks"]["document_count_matches"]),
            ("topic-count-mismatch", result["checks"]["topic_count_matches"]),
            ("qrels-sha256-mismatch", result["checks"]["qrels_sha256_matches"]),
            ("malformed-qrels-rows", result["checks"]["qrels_rows_well_formed"]),
        )
        if not passed
    ]
    if not result["blockers"]:
        result["status"] = "inventory-verified"
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    conventional_workspace = Path.home() / "Documents" / "kaseifu-benchmark"
    parser.add_argument(
        "--workspace",
        default=None,
        help="Kaseifu-style workspace root (default when present: ~/Documents/kaseifu-benchmark).",
    )
    parser.add_argument("--authorized-root")
    parser.add_argument("--corpus-root")
    parser.add_argument("--qrels-file")
    args = parser.parse_args(argv)
    workspace_option = args.workspace
    if (workspace_option is None and not any(
            (args.authorized_root, args.corpus_root, args.qrels_file))
            and conventional_workspace.is_dir()):
        workspace_option = str(conventional_workspace)
    if workspace_option:
        workspace = Path(workspace_option).expanduser()
        authorized_root = workspace
        corpus_root = workspace / "corpus"
        qrels_file = workspace / "datasets" / "robust04" / "qrels.robust2004.txt"
    elif args.authorized_root and args.corpus_root and args.qrels_file:
        authorized_root = args.authorized_root
        corpus_root = args.corpus_root
        qrels_file = args.qrels_file
    else:
        parser.error("supply --workspace or all three explicit source paths")
    result = validate_inventory(
        authorized_root,
        corpus_root,
        qrels_file,
    )
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "inventory-verified" else 2


if __name__ == "__main__":
    raise SystemExit(main())
