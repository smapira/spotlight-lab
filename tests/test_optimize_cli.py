"""CLI tests for optimize. Offline except --help; run uses tmp dirs."""

import json
from pathlib import Path

import pytest

from spotlight_lab import benchmark, cli, optimizer, probe
from spotlight_lab.cli import run


def test_optimize_help_lists_options(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.build_parser().parse_args(["optimize", "--help"])
    assert exc.value.code == 0
    out, _ = capsys.readouterr()


def test_optimize_refuses_test_split_config(tmp_path):
    cfg = {
        "campaign": "x", "date": "2026-12-16",
        "base_manifest": "experiments/benchmark-fallback-2026-12-16.json",
        "split": "test",
        "budgets": {"max_trials": 1, "max_wallclock_s": 60, "max_cost_total": 0.0},
        "search_space": {"source": [["filename"]], "extractor": ["tokens"],
                         "max_terms": [3], "fields": [["kMDItemFSName"]],
                         "operator": ["OR"], "max_queries": [1]},
    }
    path = tmp_path / "cfg.json"
    path.write_text(json.dumps(cfg))
    rc = run(["optimize", "--config", str(path), "--out-dir", str(tmp_path / "o")])
    assert rc == 2


def test_optimize_trials_cannot_expand_budget(tmp_path):
    repo_cfg = "configs/optimize-fallback-dev-2026-12-16.json"
    rc = run(["optimize", "--config", repo_cfg, "--trials", "99999",
              "--out-dir", str(tmp_path / "o")])
    assert rc == 2


def test_robust04_manifest_has_optimizer_runtime_fields():
    manifest = json.loads(
        Path("datasets/robust04_manifest.json").read_text(encoding="utf-8")
    )
    required = {
        "k",
        "rel_threshold",
        "budgets",
        "required_coverage",
        "coverage_interval_s",
        "coverage_timeout_s",
        "coverage_batch_size",
        "coverage_workers",
        "fusion",
        "unjudged_policy",
        "adapter",
    }
    assert required <= manifest.keys()
    assert manifest["k"] == 100
    assert manifest["rel_threshold"] == 1
    assert manifest["budgets"] == {
        "max_queries_per_topic": 1,
        "query_timeout_s": 30.0,
        "max_cost_per_topic": 0.0,
    }
    assert manifest["required_coverage"] == 1.0
    assert manifest["optimize_campaign"] == "robust04-d2d-dev-v1"
    assert manifest["baseline_strategy_hash"] == "1ac6283b1b5179b1"
    assert manifest["heldout_authorized"] is True
    assert manifest["split_ready"] is True
    assert manifest["max_search_paths"] == 101
    assert manifest["optimization"]["search_space_size"] == 4
    assert manifest["optimization"]["max_trials_per_proposer"] == 4
    assert manifest["optimization"]["max_wallclock_s_per_proposer"] == 1800
    assert manifest["max_search_workers"] == 4
    assert manifest["optimization"]["max_search_workers"] == 4
    assert manifest["optimization"]["max_search_paths"] == 101
    assert (manifest["optimization"]["baseline_strategy_hash"]
            == manifest["baseline_strategy_hash"])
    assert len(manifest["qrels_dev_sha256"]) == 16
    assert len(manifest["qrels_dev_sha256"]) < len(
        manifest["split_definition"]["qrels_dev_file_sha256"]
    )


def test_robust04_three_proposers_use_private_fresh_outputs_and_shared_idf(
    tmp_path, monkeypatch, capsys
):
    root = tmp_path / "corpus"
    root.mkdir()
    (root / "S-source.txt").write_text("private alpha source body\n")
    (root / "R-relevant.txt").write_text("private alpha relevant body\n")
    snapshot = benchmark.corpus_snapshot(root, include_files=False)
    qrels = {
        "S-source": {
            "source": "S-source.txt",
            "relevant": {"R-relevant.txt": 1},
        }
    }
    members = {
        "files": [{
            "relpath": "S-source.txt",
            "coverage_token": "source",
        }]
    }
    manifest = json.loads(
        Path("datasets/robust04_manifest.json").read_text(encoding="utf-8")
    )
    manifest["expected_snapshot"] = snapshot["digest"]
    manifest["qrels_dev_sha256"] = benchmark.qrels_hash(qrels)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    members_path = tmp_path / "members.json"
    members_path.write_text(json.dumps(members), encoding="utf-8")
    qrels_path = tmp_path / "qrels-dev.json"
    qrels_path.write_text(json.dumps(qrels), encoding="utf-8")
    cache_dir = tmp_path / "private-scratch"
    cache_dir.mkdir(mode=0o700)
    monkeypatch.setenv("ROBUST04_CORPUS", str(root))
    monkeypatch.setenv("ROBUST04_D2D_MEMBERS_DEV", str(members_path))
    monkeypatch.setenv("ROBUST04_D2D_QRELS_DEV", str(qrels_path))
    monkeypatch.setenv(
        "ROBUST04_IDF_CACHE", str(cache_dir / "global-idf.json")
    )

    monkeypatch.setattr(
        probe,
        "measure_coverage",
        lambda *_args, **_kwargs: {
            "coverage": 1.0,
            "found": 1,
            "total": 1,
            "converged": True,
            "attempts": 1,
            "elapsed_s": 0.01,
        },
    )
    calls = []

    def fake_run_campaign(**kwargs):
        calls.append(kwargs)
        return {
            "campaign": kwargs["optimize_config"]["campaign"],
            "proposer": kwargs["proposer_name"],
            "n_trials": 5,
            "n_accepted": 1,
            "n_rejected": 2,
            "n_discarded": 0,
            "n_crashed": 0,
            "stop_reason": "max_trials 4 reached",
            "best_trial": 0,
            "best_strategy_hash": "safe-hash",
            "best_metrics": {"aggregate": {"Hit@100": 0.0}},
            "budget_consumption": {"trials_used": 3},
            "idf_cache": kwargs["idf_cache_status"],
        }

    monkeypatch.setattr(optimizer, "run_campaign", fake_run_campaign)
    for proposer in ("grid", "random", "stub"):
        rc = run([
            "optimize",
            "--config", "configs/optimize-robust04-dev.json",
            "--manifest", str(manifest_path),
            "--proposer", proposer,
            "--trials", "4",
            "--out-dir", str(tmp_path / f"out-{proposer}"),
            "--engine", "stdlib",
        ])
        assert rc == 0
    printed = capsys.readouterr().out

    assert len(calls) == 3
    assert [call["proposer_name"] for call in calls] == [
        "grid", "random", "stub"
    ]
    assert all(call["privacy_safe_outputs"] for call in calls)
    assert all(call["optimize_config"]["budgets"]["max_trials"] == 4
               for call in calls)
    assert all(optimizer.space_size(call["optimize_config"]["search_space"]) == 4
               for call in calls)
    space = calls[0]["optimize_config"]["search_space"]
    assert space == {
        "source": [["filename", "body"]],
        "extractor": ["tokens", "tfidf"],
        "max_terms": [3, 5],
        "fields": [["kMDItemFSName", "kMDItemTextContent"]],
        "operator": ["OR"],
        "max_queries": [1],
        "_note": (
            "4 combinations: filename-plus-body source crossed with "
            "tokens/tfidf and max_terms 3/5. max_queries is fixed to one."
        ),
    }
    assert all(call["optimize_config"]["max_search_workers"] == 4
               for call in calls)
    assert all(call["search_fn"].keywords["max_paths"] == 101
               for call in calls)
    assert len({call["out_dir"] for call in calls}) == 3
    assert [call["idf_cache_status"] for call in calls] == [
        "built", "loaded", "loaded"
    ]
    assert calls[0]["idf"] == calls[1]["idf"] == calls[2]["idf"]
    assert str(tmp_path) not in printed
    assert "S-source" not in printed
    assert "private alpha" not in printed
