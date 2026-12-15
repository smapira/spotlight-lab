"""Tests for the Robust04 preparation path (T2-01 abnormal branch). Offline."""

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "datasets"))

import prepare_robust04 as prep  # noqa: E402


def test_manifest_records_successor_and_agreement(tmp_path):
    out = tmp_path / "robust04_manifest.json"
    rc = prep.main(["--out", str(out)])
    manifest = json.loads(out.read_text(encoding="utf-8"))
    assert manifest["successor"] == "disks45/nocr/trec-robust-2004"
    assert manifest["deprecated"] == "trec-robust04"
    assert "NIST" in manifest["agreement"]
    assert any("agreement" in step for step in manifest["acquisition"])
    assert "split_definition" in manifest and "topic" in manifest["split_definition"]
    assert "kaseifu_gate" in manifest
    if manifest["status"] == "pending-entity":
        assert rc == 2
        assert manifest["hashes"] == {}
        assert manifest["corpus_version"] is None
    else:
        assert rc == 0  # entity present (not expected in this environment)


def test_entity_absent_in_this_environment():
    check = prep.local_entity_present()
    assert check["present"] is False
