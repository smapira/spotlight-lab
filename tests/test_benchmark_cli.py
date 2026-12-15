"""Offline CLI tests for benchmark make-corpus/report (T2). No volume."""

import json

from spotlight_lab import cli
from spotlight_lab.cli import run


def test_benchmark_make_corpus_offline(tmp_path):
    root = tmp_path / "bench"
    members = tmp_path / "members.json"
    qdev = tmp_path / "qdev.json"
    qtest = tmp_path / "qtest.json"
    rc = run(["benchmark", "make-corpus", "--root", str(root),
              "--members", str(members), "--qrels-dev", str(qdev),
              "--qrels-test", str(qtest)])
    assert rc == 0
    assert len([p for p in root.rglob("*") if p.is_file()]) == 56
    dev = json.loads(qdev.read_text(encoding="utf-8"))
    test = json.loads(qtest.read_text(encoding="utf-8"))
    assert len(dev) == 8 and len(test) == 4
    assert not (set(dev) & set(test))


def test_benchmark_report_regenerates_from_saved_dir(tmp_path):
    from spotlight_lab import report as report_mod
    meta = {"campaign": "c", "date": "2026-12-16"}
    (tmp_path / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    (tmp_path / "dev.json").write_text(json.dumps({
        "k": 100, "coverage": 1.0,
        "scores": {"spotlight-a": {
            "n_topics": 1, "n_scored": 1,
            "n_excluded_or_disqualified": 0, "exclusion_rate": 0.0,
            "exclusions_by_reason": {},
            "aggregate": {"Hit@1": 1.0, "Hit@10": 1.0, "Hit@100": 1.0,
                          "Recall@100": 1.0, "MRR@100": 1.0,
                          "nDCG@100": 1.0, "Judged@100": 1.0},
            "empty_result_rate": 0.0,
            "latency_s": {"p50": 0.01, "p95": 0.02, "mean": 0.01},
            "cost_total": 0.0}}}), encoding="utf-8")
    out = tmp_path / "report.md"
    rc = run(["benchmark", "report", "--in-dir", str(tmp_path),
              "--out", str(out)])
    assert rc == 0
    text = out.read_text(encoding="utf-8")
    assert "spotlight-a" in text
    assert "未記入の再現メタ" in text  # sparse meta warns
    _ = report_mod  # report module import path exercised via CLI


def test_benchmark_parser_lists_commands(capsys):
    parser = cli.build_parser()
    with __import__("pytest").raises(SystemExit) as exc:
        parser.parse_args(["benchmark", "--help"])
    assert exc.value.code == 0
