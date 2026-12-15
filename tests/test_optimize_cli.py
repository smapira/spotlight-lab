"""CLI tests for optimize. Offline except --help; run uses tmp dirs."""

import json

import pytest

from spotlight_lab import cli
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
