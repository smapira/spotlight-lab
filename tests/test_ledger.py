"""T3-02 ledger tests. Offline; no volume."""

import json

import pytest

from spotlight_lab import compiler, ledger

STRATEGY_A = {
    "schema_version": 1, "source": ["filename"], "extractor": "tokens",
    "max_terms": 3, "fields": ["kMDItemFSName"], "operator": "OR", "max_queries": 1,
}


def _entry(trial_id=0, strategy=None, decision="accepted"):
    strategy = compiler.validate_strategy(strategy or STRATEGY_A)
    return {
        "trial_id": trial_id,
        "timestamp": "2026-12-16T00:00:00+00:00",
        "strategy": strategy,
        "strategy_hash": compiler.strategy_hash(strategy),
        "parent_trial": None,
        "hypothesis": "test hypothesis",
        "dataset": {"corpus_version": "v", "corpus_snapshot": "snap",
                    "split": "dev", "qrels_sha256": "qr"},
        "os_build": "25E253",
        "coverage": 1.0,
        "adapter": "fake",
        "queries": {"t1": ["q"]},
        "outputs_ref": {"t1": {"ranking": ["a"], "ranking_digest": "d",
                               "top5": ["a"], "num_retrieved": 1, "empty": False}},
        "metrics": {"aggregate": {"Hit@100": 1.0}},
        "latency_s": {"mean": 0.01},
        "model": "stub",
        "model_version": "1.0",
        "prompt_hash": "ph",
        "tokens": 0,
        "cost": 0.0,
        "decision": decision,
        "failure_reason": "",
    }


def test_required_columns_and_resume_dedup(tmp_path):
    path = tmp_path / "ledger.jsonl"
    assert ledger.load_ledger(path) == []
    ledger.append_trial(path, _entry(0))
    ledger.append_trial(path, _entry(1, decision="rejected"))
    rows = ledger.load_ledger(path)
    assert [r["trial_id"] for r in rows] == [0, 1]
    assert ledger.next_trial_id(rows) == 2
    hashes = ledger.already_tested_hashes(rows)
    assert compiler.strategy_hash(STRATEGY_A) in hashes
    assert ledger.best_accepted(rows)["trial_id"] == 0
    # Resume appends without recounting.
    ledger.append_trial(path, _entry(2, decision="discarded"))
    assert len(ledger.load_ledger(path)) == 3


def test_crash_and_discard_rows_validate(tmp_path):
    path = tmp_path / "ledger.jsonl"
    ledger.append_trial(path, _entry(0, decision="crashed"))
    ledger.append_trial(path, _entry(1, decision="discarded"))
    rows = ledger.load_ledger(path)
    assert {r["decision"] for r in rows} == {"crashed", "discarded"}
    bad = _entry(2)
    del bad["strategy_hash"]
    with pytest.raises(ValueError):
        ledger.append_trial(tmp_path / "b.jsonl", bad)


def test_privacy_scan_rejects_paths_and_credentials(tmp_path):
    path = tmp_path / "ledger.jsonl"
    entry = _entry(0)
    entry["queries"] = {"t1": ['kMDItemFSName == "*x*"cd  # /Volumes/SpotlightLab/secret.txt']}
    with pytest.raises(ValueError, match="privacy"):
        ledger.append_trial(path, entry)
    entry2 = _entry(0)
    entry2["hypothesis"] = "use api_key=sk-abcdefgh12345678 please"
    with pytest.raises(ValueError, match="privacy"):
        ledger.append_trial(path, entry2)
    assert not path.exists() or ledger.load_ledger(path) == []


def test_outputs_ref_rejects_absolute():
    with pytest.raises(ValueError):
        ledger.to_outputs_ref({"t1": ["/Volumes/SpotlightLab/benchmark/a.txt"]})
    ref = ledger.to_outputs_ref({"t1": ["a.txt", "b.txt"]})
    assert ref["t1"]["top5"] == ["a.txt", "b.txt"]
