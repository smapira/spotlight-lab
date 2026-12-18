#!/usr/bin/env python3
"""Build private, reproducible inputs and qrels for the Robust04 D2D pilot.

The builder reads only the explicitly supplied source manifest, qrels, and
corpus root. It writes ID-bearing artifacts only beneath an explicit private
output directory and prints aggregate metadata only. It does not run Spotlight
or score a campaign.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any

DEFAULT_SPLIT_SEED = 20261220
EXPECTED_QRELS_SHA256 = (
    "f8f2c972d3c710d85daa7ead02daf4ffe2bbe3647c9f3904500182f43ddbf4c3"
)
EXPECTED_INPUTS = 100
EXPECTED_QRELS_TOPICS = 249
EXPECTED_OFFICIAL_TOPICS = 250
EXPECTED_SOURCE_TOPICS = 74
EXPECTED_MULTI_TOPIC_SOURCES = 9
EXPECTED_MISSING_TOPICS = 1
EXPECTED_SAMPLING_SEED = 42
EXPECTED_REQUESTED_INPUTS = 100
EXPECTED_ELIGIBLE_DOCUMENTS = 15940
EXPECTED_STORED_GT_EXACT_INPUTS = 83
EXPECTED_STORED_GT_UNDERINCLUSIVE_INPUTS = 17


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _is_exact_int(value: Any, expected: int) -> bool:
    return type(value) is int and value == expected


def coverage_token_from_text(text: str) -> str:
    """Select a deterministic, body-present token for the coverage gate.

    The token is derived from source text and is intended for private member
    records only. Callers must not print or publish its return value.
    """
    candidates = set(re.findall(
        r"(?<!\w)[A-Za-z][A-Za-z0-9]{7,31}(?!\w)", text
    ))
    if not candidates:
        candidates = set(re.findall(
            r"(?<!\w)[A-Za-z0-9]{4,32}(?!\w)", text
        ))
    if not candidates:
        raise ValueError("source body has no coverage-token candidate")
    return min(
        candidates,
        key=lambda word: (
            -len(word),
            hashlib.sha256((text + "\0" + word).encode("utf-8")).digest(),
        ),
    )


def _read_qrels(path: Path) -> tuple[dict[str, dict[str, int]], int]:
    qrels: dict[str, dict[str, int]] = {}
    rows = 0
    with path.open("r", encoding="utf-8") as stream:
        for line in stream:
            fields = line.split()
            if not fields:
                continue
            if len(fields) != 4:
                raise ValueError("qrels contain a malformed row")
            topic, _iteration, doc_id, raw_grade = fields
            try:
                grade = int(raw_grade)
            except ValueError as error:
                raise ValueError("qrels contain a malformed grade") from error
            topic_rows = qrels.setdefault(topic, {})
            if doc_id in topic_rows:
                raise ValueError("qrels contain a duplicate topic-document pair")
            topic_rows[doc_id] = grade
            rows += 1
    return qrels, rows


def _read_sources(
    path: Path,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError("source manifest is unreadable or invalid") from error
    sources = manifest.get("entries") if isinstance(manifest, dict) else None
    if not isinstance(sources, list):
        raise ValueError("source manifest must contain an entries list")
    parsed: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for record in sources:
        if not isinstance(record, dict):
            raise ValueError("source manifest contains an invalid source entry")
        doc_id = record.get("source_doc_id")
        topics = record.get("positive_topics")
        if (
            not isinstance(doc_id, str)
            or not doc_id
            or doc_id in {".", ".."}
            or Path(doc_id).name != doc_id
            or "/" in doc_id
            or "\\" in doc_id
            or "\x00" in doc_id
        ):
            raise ValueError("source manifest contains an invalid document ID")
        if doc_id in seen_ids:
            raise ValueError("source manifest contains duplicate source IDs")
        if not isinstance(topics, list) or not topics:
            raise ValueError("source manifest contains invalid positive topics")
        topic_ids: list[str] = []
        for item in topics:
            if not isinstance(item, dict):
                raise ValueError("source manifest contains invalid positive topics")
            topic = item.get("topic")
            rel = item.get("rel")
            if (
                isinstance(topic, bool)
                or not isinstance(topic, (str, int))
                or topic == ""
                or isinstance(rel, bool)
                or not isinstance(rel, int)
                or rel == 0
            ):
                raise ValueError("source manifest contains invalid positive topics")
            topic_ids.append(str(topic))
        if len(set(topic_ids)) != len(topic_ids):
            raise ValueError("source manifest contains duplicate positive topics")
        stored_truth = record.get("ground_truth_doc_ids")
        if stored_truth is None:
            stored_truth = []
        if (
            not isinstance(stored_truth, list)
            or any(not isinstance(value, str) or not value for value in stored_truth)
            or len(set(stored_truth)) != len(stored_truth)
        ):
            raise ValueError("source manifest contains invalid stored ground truth")
        seen_ids.add(doc_id)
        parsed.append({
            "doc_id": doc_id,
            "positive_topics": tuple(topic_ids),
            "stored_ground_truth_doc_ids": tuple(stored_truth),
        })
    return manifest, parsed


def _source_path(corpus_root: Path, doc_id: str) -> Path:
    path = corpus_root / f"{doc_id}.txt"
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise ValueError("a source document is unavailable") from error
    if (
        not _is_within(resolved, corpus_root)
        or resolved == corpus_root
        or not resolved.is_file()
        or path.is_symlink()
    ):
        raise ValueError("a source document is outside the corpus root")
    return resolved


def _validate_manifest_universe(
    manifest: dict[str, Any],
    qrels: dict[str, dict[str, int]],
    sources: list[dict[str, Any]],
    *,
    qrels_sha256: str,
    expected_qrels_topics: int,
    expected_official_topics: int,
    expected_inputs: int,
    expected_sampling_seed: int,
    expected_requested_inputs: int,
    expected_eligible_documents: int,
    expected_missing_topics: int,
    expected_source_topics: int,
    expected_multi_topic_sources: int,
) -> tuple[set[str], int]:
    dataset = manifest.get("dataset")
    sampling = manifest.get("sampling")
    if not isinstance(dataset, dict) or not isinstance(sampling, dict):
        raise ValueError("source manifest campaign metadata is invalid")
    if dataset.get("sha256") != qrels_sha256:
        raise ValueError("source manifest qrels hash metadata mismatch")
    missing = dataset.get("topics_missing")
    if not isinstance(missing, list):
        raise ValueError("source manifest topic metadata mismatch")
    missing_topics: list[str] = []
    for topic in missing:
        if (
            isinstance(topic, bool)
            or not isinstance(topic, (str, int))
            or topic == ""
        ):
            raise ValueError("source manifest topic metadata mismatch")
        missing_topics.append(str(topic))
    if (
        not _is_exact_int(dataset.get("topics_total"), expected_qrels_topics)
        or len(set(missing_topics)) != len(missing_topics)
        or len(missing_topics) != expected_missing_topics
    ):
        raise ValueError("source manifest topic metadata mismatch")
    if (
        len(qrels) != expected_qrels_topics
        or len(qrels) + len(missing_topics) != expected_official_topics
        or set(missing_topics) & qrels.keys()
    ):
        raise ValueError("qrels topic universe mismatch")

    if (
        len(sources) != expected_inputs
        or not _is_exact_int(sampling.get("seed"), expected_sampling_seed)
        or not _is_exact_int(
            sampling.get("requested"), expected_requested_inputs
        )
        or not _is_exact_int(sampling.get("selected"), expected_inputs)
        or not _is_exact_int(
            sampling.get("eligible_inputs"), expected_eligible_documents
        )
    ):
        raise ValueError("source sampling metadata mismatch")

    source_topics = {
        topic for source in sources for topic in source["positive_topics"]
    }
    if (
        len(source_topics) != expected_source_topics
        or not source_topics <= qrels.keys()
        or sum(len(source["positive_topics"]) > 1 for source in sources)
        != expected_multi_topic_sources
    ):
        raise ValueError("source positive topics do not match the qrels universe")
    return source_topics, len(missing)


def _topic_components(
    sources: list[dict[str, Any]],
) -> list[list[int]]:
    """Return input index groups connected by shared positive topics."""
    parent: dict[str, str] = {}

    def find(topic: str) -> str:
        parent.setdefault(topic, topic)
        while parent[topic] != topic:
            parent[topic] = parent[parent[topic]]
            topic = parent[topic]
        return topic

    def union(left: str, right: str) -> None:
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parent[max(left_root, right_root)] = min(left_root, right_root)

    for source in sources:
        topics = source.get("scored_positive_topics", source["positive_topics"])
        for topic in topics:
            find(topic)
        for topic in topics[1:]:
            union(topics[0], topic)

    grouped: dict[str, list[int]] = {}
    for index, source in enumerate(sources):
        topics = source.get("scored_positive_topics", source["positive_topics"])
        root = find(topics[0])
        grouped.setdefault(root, []).append(index)
    return list(grouped.values())


def _split_components(
    sources: list[dict[str, Any]], seed: int
) -> tuple[set[int], set[int]]:
    """Choose a deterministic component subset nearest an 80/20 input split."""
    components = _topic_components(sources)
    components.sort(
        key=lambda group: hashlib.sha256(
            f"{seed}:{','.join(sorted(sources[i]['doc_id'] for i in group))}"
            .encode("utf-8")
        ).digest()
    )
    # Subset-sum preserves whole components and finds the closest achievable
    # dev input count. Stable iteration resolves ties reproducibly.
    reachable: dict[int, tuple[int, ...]] = {0: ()}
    for index, component in enumerate(components):
        size = len(component)
        additions = {
            count + size: chosen + (index,)
            for count, chosen in list(reachable.items())
            if count + size not in reachable
        }
        reachable.update(additions)
    target = len(sources) * 0.8
    dev_count = min(
        reachable,
        key=lambda count: (abs(count - target), -count),
    )
    chosen_components = set(reachable[dev_count])
    dev = {
        source_index
        for component_index in chosen_components
        for source_index in components[component_index]
    }
    test = set(range(len(sources))) - dev
    return dev, test


def _validate_output_path(
    output_dir: Path,
    repo_root: Path,
    corpus_root: Path,
    source_roots: tuple[Path, ...],
) -> None:
    if _is_within(output_dir, repo_root):
        raise ValueError("private output directory must be outside the repository")
    if _is_within(output_dir, corpus_root) or _is_within(corpus_root, output_dir):
        raise ValueError("private output directory must not overlap the corpus tree")
    if any(_is_within(output_dir, root) for root in source_roots):
        raise ValueError("private output directory must be outside source metadata")
    if output_dir.exists() and (not output_dir.is_dir() or any(output_dir.iterdir())):
        raise ValueError("private output directory must be empty or absent")


def build_pilot(
    source_manifest: str | Path,
    qrels_file: str | Path,
    corpus_root: str | Path,
    output_dir: str | Path,
    *,
    expected_source_sha256: str,
    expected_qrels_sha256: str = EXPECTED_QRELS_SHA256,
    split_seed: int = DEFAULT_SPLIT_SEED,
    expected_inputs: int = EXPECTED_INPUTS,
    expected_qrels_topics: int = EXPECTED_QRELS_TOPICS,
    expected_official_topics: int = EXPECTED_OFFICIAL_TOPICS,
    expected_source_topics: int = EXPECTED_SOURCE_TOPICS,
    expected_multi_topic_sources: int = EXPECTED_MULTI_TOPIC_SOURCES,
    expected_missing_topics: int = EXPECTED_MISSING_TOPICS,
    expected_sampling_seed: int = EXPECTED_SAMPLING_SEED,
    expected_requested_inputs: int = EXPECTED_REQUESTED_INPUTS,
    expected_eligible_documents: int = EXPECTED_ELIGIBLE_DOCUMENTS,
    expected_stored_gt_exact_inputs: int = EXPECTED_STORED_GT_EXACT_INPUTS,
    expected_stored_gt_underinclusive_inputs: int = (
        EXPECTED_STORED_GT_UNDERINCLUSIVE_INPUTS
    ),
    repo_root: str | Path | None = None,
) -> dict[str, Any]:
    """Validate authorized inputs and write private members and split qrels.

    The return value is aggregate-only: it contains counts and SHA-256 hashes,
    never document/topic IDs, paths, source text, or coverage tokens.
    """
    source_path = Path(source_manifest).resolve(strict=True)
    labels_path = Path(qrels_file).resolve(strict=True)
    corpus = Path(corpus_root).resolve(strict=True)
    output = Path(output_dir).resolve()
    repo = Path(repo_root or Path(__file__).resolve().parents[1]).resolve()
    if not source_path.is_file() or not labels_path.is_file() or not corpus.is_dir():
        raise ValueError("source inputs or corpus root are unavailable")
    _validate_output_path(
        output,
        repo,
        corpus,
        (source_path.parent, labels_path.parent),
    )

    source_hash = _sha256_file(source_path)
    qrels_hash = _sha256_file(labels_path)
    if source_hash != expected_source_sha256:
        raise ValueError("source manifest hash mismatch")
    if qrels_hash != expected_qrels_sha256:
        raise ValueError("qrels hash mismatch")

    manifest, sources = _read_sources(source_path)
    qrels, qrels_rows = _read_qrels(labels_path)
    source_topics, missing_topic_count = _validate_manifest_universe(
        manifest,
        qrels,
        sources,
        qrels_sha256=qrels_hash,
        expected_qrels_topics=expected_qrels_topics,
        expected_official_topics=expected_official_topics,
        expected_inputs=expected_inputs,
        expected_sampling_seed=expected_sampling_seed,
        expected_requested_inputs=expected_requested_inputs,
        expected_eligible_documents=expected_eligible_documents,
        expected_missing_topics=expected_missing_topics,
        expected_source_topics=expected_source_topics,
        expected_multi_topic_sources=expected_multi_topic_sources,
    )

    prepared: list[dict[str, Any]] = []
    excluded = 0
    checked_relevant_docs: set[str] = set()
    stored_ground_truth_exact = 0
    stored_ground_truth_underinclusive = 0
    stored_ground_truth_contradictions = 0
    stored_ground_truth_pairs = 0
    derived_ground_truth_pairs = 0
    for source in sources:
        doc_id = source["doc_id"]
        body_path = _source_path(corpus, doc_id)
        scored_topics = tuple(
            topic for topic in source["positive_topics"] if topic in qrels
        )
        relevant = {
            relevant_id
            for topic in scored_topics
            for relevant_id, grade in qrels.get(topic, {}).items()
            if grade != 0 and relevant_id != doc_id
        }
        for relevant_id in relevant - checked_relevant_docs:
            _source_path(corpus, relevant_id)
            checked_relevant_docs.add(relevant_id)
        stored = set(source["stored_ground_truth_doc_ids"])
        stored_ground_truth_pairs += len(stored)
        derived_ground_truth_pairs += len(relevant)
        if not stored <= relevant:
            stored_ground_truth_contradictions += 1
        elif stored == relevant:
            stored_ground_truth_exact += 1
        else:
            stored_ground_truth_underinclusive += 1
        if not relevant:
            excluded += 1
            continue
        try:
            text = body_path.read_text(encoding="utf-8", errors="replace")
        except (OSError, UnicodeError) as error:
            raise ValueError("a source document body is unreadable") from error
        prepared.append({
            **source,
            "scored_positive_topics": scored_topics,
            "relevant_doc_ids": sorted(relevant),
            "coverage_token": coverage_token_from_text(text),
            "source_sha256": _sha256_file(body_path),
            "source_bytes": body_path.stat().st_size,
        })

    if (
        stored_ground_truth_contradictions
        or stored_ground_truth_exact != expected_stored_gt_exact_inputs
        or stored_ground_truth_underinclusive
        != expected_stored_gt_underinclusive_inputs
        or stored_ground_truth_exact + stored_ground_truth_underinclusive
        != len(sources)
    ):
        raise ValueError("stored ground truth contradicts qrels-derived truth")

    dev_indices, test_indices = _split_components(prepared, split_seed)
    splits = {
        "dev": sorted(dev_indices),
        "test": sorted(test_indices),
    }
    members: dict[str, list[dict[str, Any]]] = {"dev": [], "test": []}
    private_qrels: dict[str, dict[str, dict[str, Any]]] = {
        "dev": {},
        "test": {},
    }
    split_topics: dict[str, set[str]] = {"dev": set(), "test": set()}
    for split, indices in splits.items():
        for index in indices:
            item = prepared[index]
            members[split].append({
                "doc_id": item["doc_id"],
                "relpath": f"{item['doc_id']}.txt",
                "positive_topics": list(item["scored_positive_topics"]),
                "coverage_token": item["coverage_token"],
                "sha256": item["source_sha256"],
                "bytes": item["source_bytes"],
            })
            private_qrels[split][item["doc_id"]] = {
                "source": f"{item['doc_id']}.txt",
                "relevant": {
                    f"{relevant_id}.txt": 1
                    for relevant_id in item["relevant_doc_ids"]
                },
            }
            split_topics[split].update(item["scored_positive_topics"])
        members[split].sort(key=lambda record: record["doc_id"])

    output.mkdir(parents=True, exist_ok=True)
    private_paths = {
        "members_dev_sha256": output / "members_dev.json",
        "members_test_sha256": output / "members_test.json",
        "qrels_dev_sha256": output / "qrels_dev.json",
        "qrels_test_sha256": output / "qrels_test.json",
    }
    payloads = {
        output / "members_dev.json": {"files": members["dev"]},
        output / "members_test.json": {"files": members["test"]},
        output / "qrels_dev.json": private_qrels["dev"],
        output / "qrels_test.json": private_qrels["test"],
    }
    for path, payload in payloads.items():
        path.write_text(
            json.dumps(payload, sort_keys=True, ensure_ascii=False, indent=2)
            + "\n",
            encoding="utf-8",
        )

    result = {
        "status": "built",
        "campaign": "robust04-d2d-pilot-v1",
        "source_sha256": source_hash,
        "qrels_sha256": qrels_hash,
        "split_seed": split_seed,
        "split_method": (
            "topic-connected-component subset-sum nearest 80/20 over eligible "
            "inputs; ties favor larger dev"
        ),
        "topic_policy": "score qrels-labeled topics only; missing qrels excluded",
        "counts": {
            "source_inputs": len(sources),
            "eligible_inputs": len(prepared),
            "excluded_zero_relevant_peers": excluded,
            "qrels_topics": len(qrels),
            "source_positive_topics": len(source_topics),
            "manifest_missing_topics": missing_topic_count,
            "qrels_rows": qrels_rows,
            "dev_inputs": len(splits["dev"]),
            "test_inputs": len(splits["test"]),
            "dev_positive_topics": len(split_topics["dev"]),
            "test_positive_topics": len(split_topics["test"]),
            "shared_topic_components": len(_topic_components(prepared)),
        },
        "stored_ground_truth_comparison": {
            "inputs_compared": len(sources),
            "exact_inputs": stored_ground_truth_exact,
            "underinclusive_inputs": stored_ground_truth_underinclusive,
            "contradictory_inputs": stored_ground_truth_contradictions,
            "stored_pairs": stored_ground_truth_pairs,
            "qrels_derived_pairs": derived_ground_truth_pairs,
        },
        "artifact_sha256": {
            key: _sha256_file(path) for key, path in private_paths.items()
        },
    }
    (output / "summary.json").write_text(
        json.dumps(result, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-manifest", required=True)
    parser.add_argument("--expected-source-sha256", required=True)
    parser.add_argument("--qrels-file", required=True)
    parser.add_argument("--corpus-root", required=True)
    parser.add_argument("--private-output-dir", required=True)
    parser.add_argument("--split-seed", type=int, default=DEFAULT_SPLIT_SEED)
    args = parser.parse_args(argv)
    try:
        result = build_pilot(
            args.source_manifest,
            args.qrels_file,
            args.corpus_root,
            args.private_output_dir,
            expected_source_sha256=args.expected_source_sha256,
            split_seed=args.split_seed,
        )
    except (OSError, RuntimeError, ValueError):
        # Deliberately omit exception details: they may contain IDs or paths.
        print(json.dumps({
            "status": "blocked",
            "reason": "input-validation-or-build-failed",
        }, sort_keys=True))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
