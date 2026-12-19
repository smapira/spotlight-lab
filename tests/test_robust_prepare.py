"""Synthetic-only tests for the privacy-safe Robust04 inventory validator."""

import hashlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "datasets"))

import prepare_robust04 as prep  # noqa: E402


def _fixture(tmp_path, *, documents=2, qrels=None):
    authorized = tmp_path / "authorized"
    corpus = authorized / "corpus"
    corpus.mkdir(parents=True)
    for index in range(documents):
        (corpus / f"synthetic-{index}.txt").write_text(
            "synthetic fixture only\n", encoding="utf-8"
        )
    qrels_path = authorized / "labels.txt"
    qrels_path.write_text(
        qrels or "T1 0 D1 1\nT2 0 D2 0\n", encoding="utf-8"
    )
    expected_hash = hashlib.sha256(qrels_path.read_bytes()).hexdigest()
    return authorized, corpus, qrels_path, expected_hash


def _validate(paths, **kwargs):
    authorized, corpus, qrels, expected_hash = paths
    options = {
        "expected_docs": 2,
        "expected_topics": 2,
        "expected_qrels_sha256": expected_hash,
    }
    options.update(kwargs)
    return prep.validate_inventory(
        authorized,
        corpus,
        qrels,
        **options,
    )


def test_inventory_validation_reports_aggregate_counts_only(tmp_path):
    result = _validate(_fixture(tmp_path))

    assert result["status"] == "inventory-verified"
    assert result["campaign"] == "robust04-derived-v1"
    assert result["observed"] == {
        "documents": 2,
        "topics": 2,
        "qrels_rows": 2,
        "positive_judgments": 1,
        "malformed_qrels_rows": 0,
        "qrels_sha256": result["expected"]["qrels_sha256"],
    }
    serialized = json.dumps(result)
    assert "synthetic-0.txt" not in serialized
    assert "D1" not in serialized
    assert "T1" not in serialized
    assert "synthetic fixture only" not in serialized
    assert str(tmp_path) not in serialized


def test_topic_universe_mismatch_blocks_inventory(tmp_path):
    paths = _fixture(tmp_path)
    result = _validate(paths, expected_topics=3)

    assert result["status"] == "blocked"
    assert result["observed"]["topics"] == 2
    assert result["blockers"] == ["topic-count-mismatch"]


def test_bad_hash_and_malformed_qrels_are_aggregate_blockers(tmp_path):
    paths = _fixture(
        tmp_path,
        qrels="T1 0 D1 1\nnot-a-qrels-row\nT3 0 D3 invalid\n",
    )
    result = _validate(paths, expected_qrels_sha256="0" * 64)

    assert result["status"] == "blocked"
    assert result["observed"]["qrels_rows"] == 1
    assert result["observed"]["positive_judgments"] == 1
    assert result["observed"]["malformed_qrels_rows"] == 2
    assert result["blockers"] == [
        "topic-count-mismatch",
        "qrels-sha256-mismatch",
        "malformed-qrels-rows",
    ]


def test_document_count_mismatch_blocks_inventory(tmp_path):
    result = _validate(_fixture(tmp_path), expected_docs=3)

    assert result["status"] == "blocked"
    assert result["observed"]["documents"] == 2
    assert result["blockers"] == ["document-count-mismatch"]


def test_missing_sources_fail_closed_without_disclosing_paths(tmp_path, capsys):
    authorized, corpus, qrels, expected_hash = _fixture(tmp_path)
    options = {
        "expected_docs": 2,
        "expected_topics": 2,
        "expected_qrels_sha256": expected_hash,
    }
    qrels.unlink()
    result = prep.validate_inventory(authorized, corpus, qrels, **options)

    assert result["status"] == "blocked"
    assert result["blockers"] == ["source-unavailable-or-unreadable"]
    assert all(value is None for value in result["observed"].values())
    assert str(tmp_path) not in json.dumps(result)

    rc = prep.main([
        "--authorized-root", str(authorized),
        "--corpus-root", str(corpus),
        "--qrels-file", str(qrels),
    ])
    output = capsys.readouterr().out
    assert rc == 2
    assert json.loads(output)["blockers"] == ["source-unavailable-or-unreadable"]
    assert str(tmp_path) not in output

    missing_corpus = tmp_path / "missing-corpus"
    result = prep.validate_inventory(
        authorized, missing_corpus, qrels, **options
    )
    assert result["status"] == "blocked"
    assert result["blockers"] == ["source-unavailable-or-unreadable"]


def test_sources_outside_authorized_root_are_not_read(tmp_path):
    authorized, corpus, qrels, expected_hash = _fixture(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    result = prep.validate_inventory(
        authorized,
        outside,
        qrels,
        expected_docs=2,
        expected_topics=2,
        expected_qrels_sha256=expected_hash,
    )

    assert result["status"] == "blocked"
    assert result["observed"]["documents"] is None
    assert result["blockers"] == ["source-scope-invalid"]


def test_topic_count_mismatch_never_returns_ready(tmp_path):
    result = _validate(_fixture(tmp_path), expected_topics=250)
    assert result["status"] != "ready"
    assert result["blockers"] == ["topic-count-mismatch"]


def test_cli_emits_aggregate_json_without_source_details(tmp_path, capsys):
    authorized, corpus, qrels, _ = _fixture(tmp_path)
    rc = prep.main([
        "--authorized-root", str(authorized),
        "--corpus-root", str(corpus),
        "--qrels-file", str(qrels),
    ])
    output = capsys.readouterr().out

    assert rc == 2
    assert json.loads(output)["status"] == "blocked"
    assert str(tmp_path) not in output
    assert "synthetic-0.txt" not in output
    assert "T1" not in output
    assert "D1" not in output


def test_committed_manifest_contains_no_private_absolute_paths():
    manifest = json.loads((REPO_ROOT / "datasets" / "robust04_manifest.json").read_text())
    serialized = json.dumps(manifest)
    assert "robust04-derived-v1" in serialized
    assert "/Users/" not in serialized
    assert "local_mirror" not in serialized
