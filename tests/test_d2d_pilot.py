"""Synthetic-only tests for the private Robust04 D2D pilot builder."""

import hashlib
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "datasets"))

import generate_d2d_pilot as pilot  # noqa: E402


def _fixture(tmp_path):
    authorized = tmp_path / "authorized"
    corpus = authorized / "corpus"
    corpus.mkdir(parents=True)
    sources = [
        {
            "source_doc_id": "s0",
            "positive_topics": [{"topic": "T1", "rel": 1}, {"topic": "T2", "rel": 1}],
            "ground_truth_doc_ids": ["s1", "s2", "s3", "rel1", "rel2"],
        },
        {
            "source_doc_id": "s1",
            "positive_topics": [{"topic": "T1", "rel": 1}],
            "ground_truth_doc_ids": None,
        },
        {
            "source_doc_id": "s2",
            "positive_topics": [{"topic": "T1", "rel": 1}],
            "ground_truth_doc_ids": ["s0", "s1", "rel1"],
        },
        {
            "source_doc_id": "s3",
            "positive_topics": [{"topic": "T2", "rel": 1}],
            "ground_truth_doc_ids": ["s0"],
        },
        {
            "source_doc_id": "s4",
            "positive_topics": [{"topic": "T3", "rel": 1}, {"topic": "T4", "rel": 1}],
            "ground_truth_doc_ids": ["s5", "rel3", "s6"],
        },
        {
            "source_doc_id": "s5",
            "positive_topics": [{"topic": "T3", "rel": 1}],
            "ground_truth_doc_ids": ["s4"],
        },
        {
            "source_doc_id": "s6",
            "positive_topics": [{"topic": "T4", "rel": 1}],
            "ground_truth_doc_ids": [],
        },
    ]
    source_path = authorized / "sources.json"
    qrels_rows = [
        "T1 0 s0 1",
        "T1 0 s1 1",
        "T1 0 s2 1",
        "T1 0 rel1 2",
        "T2 0 s0 1",
        "T2 0 s3 1",
        "T2 0 rel2 1",
        "T3 0 s4 1",
        "T3 0 s5 1",
        "T3 0 rel3 1",
        "T4 0 s6 1",
    ]
    qrels_path = authorized / "qrels.txt"
    qrels_path.write_text("\n".join(qrels_rows) + "\n", encoding="utf-8")
    qrels_hash = hashlib.sha256(qrels_path.read_bytes()).hexdigest()
    source_path.write_text(
        json.dumps({
            "dataset": {
                "sha256": qrels_hash,
                "topics_total": 4,
                "topics_missing": [999],
            },
            "sampling": {
                "seed": 42,
                "requested": 7,
                "selected": 7,
                "eligible_inputs": 10,
            },
            "entries": sources,
        }),
        encoding="utf-8",
    )
    all_doc_ids = {
        field.split()[2] for field in qrels_rows
    } | {entry["source_doc_id"] for entry in sources}
    for doc_id in all_doc_ids:
        (corpus / f"{doc_id}.txt").write_text(
            f"Private body phrase for {doc_id} coverage\n", encoding="utf-8"
        )
    options = {
        "expected_source_sha256": hashlib.sha256(
            source_path.read_bytes()
        ).hexdigest(),
        "expected_qrels_sha256": hashlib.sha256(
            qrels_path.read_bytes()
        ).hexdigest(),
        "expected_inputs": 7,
        "expected_qrels_topics": 4,
        "expected_official_topics": 5,
        "expected_source_topics": 4,
        "expected_multi_topic_sources": 2,
        "expected_missing_topics": 1,
        "expected_requested_inputs": 7,
        "expected_eligible_documents": 10,
        "expected_stored_gt_exact_inputs": 4,
        "expected_stored_gt_underinclusive_inputs": 3,
        "repo_root": tmp_path / "repo",
    }
    return source_path, qrels_path, corpus, options


def _build(paths, output):
    source_path, qrels_path, corpus, options = paths
    return pilot.build_pilot(
        source_path, qrels_path, corpus, output, **options
    )


def test_build_is_deterministic_and_uses_topic_connected_splits(tmp_path):
    paths = _fixture(tmp_path)
    result_a = _build(paths, tmp_path / "private-a")
    result_b = _build(paths, tmp_path / "private-b")

    assert result_a == result_b
    assert result_a["counts"] == {
        "source_inputs": 7,
        "eligible_inputs": 6,
        "excluded_zero_relevant_peers": 1,
        "qrels_topics": 4,
        "source_positive_topics": 4,
        "manifest_missing_topics": 1,
        "qrels_rows": 11,
        "dev_inputs": 4,
        "test_inputs": 2,
        "dev_positive_topics": 2,
        "test_positive_topics": 2,
        "shared_topic_components": 2,
    }
    for filename in (
        "members_dev.json",
        "members_test.json",
        "qrels_dev.json",
        "qrels_test.json",
        "summary.json",
    ):
        assert (
            (tmp_path / "private-a" / filename).read_bytes()
            == (tmp_path / "private-b" / filename).read_bytes()
        )

    dev = json.loads(
        (tmp_path / "private-a" / "members_dev.json").read_text()
    )["files"]
    test = json.loads(
        (tmp_path / "private-a" / "members_test.json").read_text()
    )["files"]
    dev_topics = {topic for item in dev for topic in item["positive_topics"]}
    test_topics = {topic for item in test for topic in item["positive_topics"]}
    assert dev_topics.isdisjoint(test_topics)
    assert "999" not in dev_topics | test_topics
    assert {item["doc_id"] for item in dev}.isdisjoint(
        {item["doc_id"] for item in test}
    )
    assert "s6" not in {item["doc_id"] for item in dev + test}
    summary = json.loads(
        (tmp_path / "private-a" / "summary.json").read_text()
    )
    assert summary["stored_ground_truth_comparison"] == {
        "inputs_compared": 7,
        "exact_inputs": 4,
        "underinclusive_inputs": 3,
        "contradictory_inputs": 0,
        "stored_pairs": 13,
        "qrels_derived_pairs": 18,
    }


def test_qrels_union_nonzero_judgments_and_remove_source(tmp_path):
    paths = _fixture(tmp_path)
    _build(paths, tmp_path / "private")
    qrels = {}
    for split in ("dev", "test"):
        qrels.update(json.loads(
            (tmp_path / "private" / f"qrels_{split}.json").read_text()
        ))
    assert qrels["s0"] == {
        "source": "s0.txt",
        "relevant": {
            "rel1.txt": 1,
            "rel2.txt": 1,
            "s1.txt": 1,
            "s2.txt": 1,
            "s3.txt": 1,
        },
    }
    assert "s0.txt" not in qrels["s0"]["relevant"]
    assert qrels["s1"] == {
        "source": "s1.txt",
        "relevant": {
            "rel1.txt": 1,
            "s0.txt": 1,
            "s2.txt": 1,
        },
    }


def test_coverage_token_is_body_present_but_not_in_aggregate_result(tmp_path):
    paths = _fixture(tmp_path)
    result = _build(paths, tmp_path / "private")
    serialized_result = json.dumps(result)
    serialized_summary = (
        (tmp_path / "private" / "summary.json").read_text()
    )
    assert "Private body phrase" not in serialized_result
    assert str(tmp_path) not in serialized_result
    assert "s0" not in serialized_result
    assert "Private body phrase" not in serialized_summary
    assert str(tmp_path) not in serialized_summary
    assert "s0" not in serialized_summary

    member_files = [
        tmp_path / "private" / "members_dev.json",
        tmp_path / "private" / "members_test.json",
    ]
    for member_file in member_files:
        members = json.loads(member_file.read_text())["files"]
        for member in members:
            body = (paths[2] / member["relpath"]).read_text()
            assert member["coverage_token"] in body
            assert member["doc_id"] in member["relpath"]


def test_coverage_token_prefers_bounded_specific_body_terms():
    text = "alpha interoperability information"
    token = pilot.coverage_token_from_text(text)
    assert token == "interoperability"
    assert token in text
    assert len(token) <= 32


def test_source_hash_and_output_containment_are_enforced(tmp_path):
    paths = _fixture(tmp_path)
    source_path, qrels_path, corpus, options = paths
    with pytest.raises(ValueError, match="source manifest hash mismatch"):
        pilot.build_pilot(
            source_path, qrels_path, corpus, tmp_path / "private",
            **{**options, "expected_source_sha256": "0" * 64},
        )
    with pytest.raises(ValueError, match="outside the repository"):
        pilot.build_pilot(
            source_path,
            qrels_path,
            corpus,
            REPO_ROOT / "private-output-for-test",
            **{**options, "repo_root": REPO_ROOT},
        )
    with pytest.raises(ValueError, match="overlap the corpus tree"):
        _build(paths, corpus / "private")
    with pytest.raises(ValueError, match="outside source metadata"):
        _build(paths, source_path.parent / "private")


def test_source_path_traversal_is_rejected_without_writing_outputs(tmp_path):
    paths = _fixture(tmp_path)
    source_path, qrels_path, corpus, options = paths
    source_path.write_text(
        json.dumps({
            "dataset": {
                "sha256": options["expected_qrels_sha256"],
                "topics_total": 4,
                "topics_missing": ["MISSING"],
            },
            "sampling": {
                "seed": 42, "requested": 7, "selected": 7,
                "eligible_inputs": 10,
            },
            "entries": [{
                "source_doc_id": "../outside",
                "positive_topics": [{"topic": "T1", "rel": 1}],
                "ground_truth_doc_ids": [],
            }],
        }),
        encoding="utf-8",
    )
    options = {
        **options,
        "expected_source_sha256": hashlib.sha256(
            source_path.read_bytes()
        ).hexdigest(),
    }
    output = tmp_path / "private"
    with pytest.raises(ValueError, match="invalid document ID"):
        pilot.build_pilot(source_path, qrels_path, corpus, output, **options)
    assert not output.exists()


def test_qrels_hash_is_enforced(tmp_path):
    paths = _fixture(tmp_path)
    source_path, qrels_path, corpus, options = paths
    with pytest.raises(ValueError, match="qrels hash mismatch"):
        pilot.build_pilot(
            source_path,
            qrels_path,
            corpus,
            tmp_path / "private",
            **{**options, "expected_qrels_sha256": "0" * 64},
        )


def test_numeric_topic_ids_are_normalized_for_qrels_matching(tmp_path):
    source_path = tmp_path / "numeric-source.json"
    source_path.write_text(
        json.dumps({
            "entries": [{
                "source_doc_id": "s",
                "positive_topics": [{"topic": 301, "rel": 1}],
                "ground_truth_doc_ids": [],
            }],
        }),
        encoding="utf-8",
    )
    _manifest, sources = pilot._read_sources(source_path)
    assert sources[0]["positive_topics"] == ("301",)


def test_manifest_qrels_hash_and_missing_topic_universe_are_verified(tmp_path):
    paths = _fixture(tmp_path)
    source_path, qrels_path, corpus, options = paths
    manifest = json.loads(source_path.read_text())
    manifest["dataset"]["sha256"] = "0" * 64
    source_path.write_text(json.dumps(manifest), encoding="utf-8")
    options = {
        **options,
        "expected_source_sha256": hashlib.sha256(
            source_path.read_bytes()
        ).hexdigest(),
    }
    with pytest.raises(ValueError, match="manifest qrels hash metadata mismatch"):
        pilot.build_pilot(
            source_path, qrels_path, corpus, tmp_path / "private", **options
        )


def test_missing_topic_must_be_absent_and_source_topics_qrels_covered(tmp_path):
    paths = _fixture(tmp_path)
    source_path, qrels_path, corpus, options = paths
    manifest = json.loads(source_path.read_text())
    manifest["dataset"]["topics_missing"] = ["T1"]
    source_path.write_text(json.dumps(manifest), encoding="utf-8")
    options = {
        **options,
        "expected_source_sha256": hashlib.sha256(
            source_path.read_bytes()
        ).hexdigest(),
    }
    with pytest.raises(ValueError, match="qrels topic universe mismatch"):
        pilot.build_pilot(
            source_path, qrels_path, corpus, tmp_path / "private", **options
        )

    paths = _fixture(tmp_path / "second")
    source_path, qrels_path, corpus, options = paths
    manifest = json.loads(source_path.read_text())
    manifest["entries"][0]["positive_topics"][0]["topic"] = "MISSING"
    source_path.write_text(json.dumps(manifest), encoding="utf-8")
    options = {
        **options,
        "expected_source_sha256": hashlib.sha256(
            source_path.read_bytes()
        ).hexdigest(),
    }
    with pytest.raises(ValueError, match="source positive topics"):
        pilot.build_pilot(
            source_path, qrels_path, corpus, tmp_path / "private", **options
        )


def test_stored_ground_truth_contradictions_block_build(tmp_path):
    paths = _fixture(tmp_path)
    source_path, qrels_path, corpus, options = paths
    manifest = json.loads(source_path.read_text())
    manifest["entries"][0]["ground_truth_doc_ids"].append("not-relevant")
    source_path.write_text(json.dumps(manifest), encoding="utf-8")
    options = {
        **options,
        "expected_source_sha256": hashlib.sha256(
            source_path.read_bytes()
        ).hexdigest(),
    }
    with pytest.raises(ValueError, match="stored ground truth contradicts"):
        pilot.build_pilot(
            source_path, qrels_path, corpus, tmp_path / "private", **options
        )


def test_cli_failure_output_is_aggregate_only(tmp_path, capsys):
    source_path, qrels_path, corpus, _options = _fixture(tmp_path)
    code = pilot.main([
        "--source-manifest", str(source_path),
        "--expected-source-sha256", "0" * 64,
        "--qrels-file", str(qrels_path),
        "--corpus-root", str(corpus),
        "--private-output-dir", str(tmp_path / "private"),
    ])
    output = capsys.readouterr().out

    assert code == 2
    assert json.loads(output) == {
        "reason": "input-validation-or-build-failed",
        "status": "blocked",
    }
    for private_value in (str(tmp_path), "s0", "T1", "Private body phrase"):
        assert private_value not in output
    assert not (tmp_path / "private").exists()
