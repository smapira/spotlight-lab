import hashlib
import json
from types import SimpleNamespace
from pathlib import Path

import pytest

from spotlight_lab import benchmark, compiler, features
from spotlight_lab import cli
from spotlight_lab import robust04_heldout
from spotlight_lab.robust04_heldout import (
    HELDOUT_MARKER,
    HeldoutRefused,
    _exact_mcnemar_p,
    _paired_comparison,
    run_heldout,
)


STRATEGY = {
    "schema_version": 1,
    "source": ["filename"],
    "extractor": "tokens",
    "max_terms": 3,
    "fields": ["kMDItemFSName"],
    "operator": "OR",
    "max_queries": 1,
}


def _write_json(path, value):
    path.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")


def _case(tmp_path, *, qrels_hash_override=None, best_campaign=None):
    root = tmp_path / "corpus"
    root.mkdir()
    (root / "source.txt").write_text("alpha source", encoding="utf-8")
    (root / "peer.txt").write_text("alpha peer", encoding="utf-8")
    qrels = {"private-topic-id": {"private-peer-id": 1}}
    members = {
        "members": [
            {"doc_id": "private-topic-id", "relpath": "source.txt",
             "coverage_token": "cover-source"},
            {"doc_id": "private-peer-id", "relpath": "peer.txt",
             "coverage_token": "cover-peer"},
        ]
    }
    qrels_path = tmp_path / "private-qrels.json"
    members_path = tmp_path / "private-members.json"
    _write_json(qrels_path, qrels)
    _write_json(members_path, members)
    qrels_hash = hashlib.sha256(qrels_path.read_bytes()).hexdigest()
    snapshot = benchmark.corpus_snapshot(root, include_files=False)["digest"]
    cache_dir = tmp_path / "private-idf"
    cache_dir.mkdir(mode=0o700)
    idf_cache_path = cache_dir / "dev-idf.json"
    features.load_or_build_idf_cache(
        idf_cache_path,
        benchmark.CorpusTextStore(root),
        corpus_snapshot=snapshot,
        repo_root=Path(__file__).resolve().parents[1],
        corpus_root=root,
    )
    manifest = {
        "campaign": "robust04-derived-v1",
        "optimize_campaign": "robust04-dev-grid-v1",
        "split_ready": True,
        "heldout_authorized": True,
        "qrels_test_sha256": qrels_hash_override or qrels_hash,
        "qrels_dev_sha256": "frozen-dev-qrels-hash",
        "expected_snapshot": snapshot,
        "baseline_strategy_hash": compiler.strategy_hash(STRATEGY),
        "max_search_paths": 11,
        "max_search_workers": 4,
        "required_coverage": 1.0,
        "coverage_timeout_s": 0.01,
        "coverage_interval_s": 0.0,
        "k": 10,
        "rel_threshold": 1,
        "budgets": {"max_queries_per_topic": 1, "query_timeout_s": 30},
    }
    manifest_path = tmp_path / "campaign.json"
    baseline_path = tmp_path / "baseline.json"
    best_path = tmp_path / "best.json"
    _write_json(manifest_path, manifest)
    _write_json(baseline_path, STRATEGY)
    _write_json(best_path, {
        "campaign": best_campaign or manifest["optimize_campaign"],
        "strategy": STRATEGY,
        "strategy_hash": compiler.strategy_hash(STRATEGY),
        "corpus_snapshot": snapshot,
        "qrels_sha256": manifest["qrels_dev_sha256"],
    })
    def coverage_search(_query):
        return ["source.txt", "peer.txt"]

    def search(_root, _query):
        return SimpleNamespace(
            paths=[str(root / "source.txt"), str(root / "peer.txt")],
            latency_s=0.001,
        )

    params = {
        "qrels_path": qrels_path,
        "members_path": members_path,
        "corpus_root": root,
        "manifest_path": manifest_path,
        "baseline_path": baseline_path,
        "best_path": best_path,
        "idf_cache_path": idf_cache_path,
        "coverage_search_fn": coverage_search,
        "search_fn": search,
        "use_ir_measures": False,
    }
    return params


def _output_dir(tmp_path, monkeypatch):
    output_dir = tmp_path / "heldout-output"
    output_dir.mkdir()
    monkeypatch.setattr(robust04_heldout, "HELDOUT_OUTPUT_DIR", output_dir)
    return output_dir


def _score_row(topic_id, *, hit_1, hit_k, mrr, status="scored"):
    return {
        "topic_id": topic_id,
        "status": status,
        "metrics": {
            "Hit@1": hit_1,
            "Hit@10": hit_k,
            "MRR@10": mrr,
        },
    }


def test_paired_comparison_counts_discordance_mrr_and_exclusions_privately():
    baseline = {
        "topics": [
            _score_row("topic-private-candidate-wins", hit_1=0, hit_k=0, mrr=0),
            _score_row("topic-private-baseline-wins", hit_1=1, hit_k=1, mrr=1),
            _score_row("topic-private-both", hit_1=0, hit_k=1, mrr=0.5),
            _score_row("topic-private-neither", hit_1=0, hit_k=0, mrr=0),
            _score_row("topic-private-unscored", hit_1=0, hit_k=0, mrr=0,
                       status="excluded"),
        ],
    }
    candidate = {
        "topics": [
            _score_row("topic-private-candidate-wins", hit_1=1, hit_k=1, mrr=1),
            _score_row("topic-private-baseline-wins", hit_1=0, hit_k=0, mrr=0),
            _score_row("topic-private-both", hit_1=1, hit_k=1, mrr=1),
            _score_row("topic-private-neither", hit_1=0, hit_k=0, mrr=0),
            _score_row("topic-private-unscored", hit_1=0, hit_k=0, mrr=0,
                       status="excluded"),
        ],
    }
    expected_topics = [
        "topic-private-candidate-wins",
        "topic-private-baseline-wins",
        "topic-private-both",
        "topic-private-neither",
        "topic-private-missing-baseline",
        "topic-private-unscored",
    ]

    paired = _paired_comparison(baseline, candidate, expected_topics, k=10)
    encoded = json.dumps(paired)

    assert paired["primary_metric"] == "Hit@10"
    assert paired["n_paired"] == 4
    assert paired["candidate_only_hits"] == 1
    assert paired["baseline_only_hits"] == 1
    assert paired["both_hit"] == 1
    assert paired["neither_hit"] == 1
    assert paired["paired_delta"] == 0.0
    assert paired["mcnemar_exact_two_sided_p"] == 1.0
    assert paired["excluded"] == {
        "total": 2,
        "missing_baseline": 1,
        "unscored_baseline": 1,
        "missing_candidate": 1,
        "unscored_candidate": 1,
        "missing_metric": 0,
    }
    assert paired["hit_at_1"]["n_paired"] == 4
    assert paired["hit_at_1"]["candidate_only_hits"] == 2
    assert paired["hit_at_1"]["baseline_only_hits"] == 1
    assert paired["mrr"] == {
        "candidate_better": 2,
        "baseline_better": 1,
        "ties": 1,
        "n_paired": 4,
        "excluded": 2,
        "missing_metric": 0,
        "mean_paired_delta": 0.125,
    }
    assert all(topic_id not in encoded for topic_id in expected_topics)
    assert _exact_mcnemar_p(2, 0) == 0.5


def test_paired_comparison_handles_no_pairs_and_no_discordant_hits():
    no_pairs = _paired_comparison(
        {"topics": []}, {"topics": []}, ["private-topic"], k=10)
    assert no_pairs["n_paired"] == 0
    assert no_pairs["excluded"]["total"] == 1
    assert no_pairs["paired_delta"] is None
    assert no_pairs["mcnemar_exact_two_sided_p"] is None
    assert no_pairs["mrr"]["n_paired"] == 0
    assert no_pairs["mrr"]["mean_paired_delta"] is None

    tied = _paired_comparison(
        {"topics": [_score_row("private-topic", hit_1=1, hit_k=1, mrr=0.5)]},
        {"topics": [_score_row("private-topic", hit_1=1, hit_k=1, mrr=0.5)]},
        ["private-topic"], k=10)
    assert tied["both_hit"] == 1
    assert tied["neither_hit"] == 0
    assert tied["mcnemar_exact_two_sided_p"] == 1.0
    assert tied["mrr"]["ties"] == 1


def test_heldout_refuses_qrels_hash_mismatch_without_marker(tmp_path, monkeypatch):
    params = _case(tmp_path, qrels_hash_override="wrong-hash")
    output_dir = _output_dir(tmp_path, monkeypatch)

    with pytest.raises(HeldoutRefused, match="qrels hash mismatch"):
        run_heldout(**params)

    assert not (output_dir / HELDOUT_MARKER).exists()


def test_heldout_requires_explicit_manifest_authorization(tmp_path, monkeypatch):
    params = _case(tmp_path)
    manifest = json.loads(params["manifest_path"].read_text(encoding="utf-8"))
    manifest["heldout_authorized"] = False
    _write_json(params["manifest_path"], manifest)
    output_dir = _output_dir(tmp_path, monkeypatch)

    with pytest.raises(HeldoutRefused, match="not authorized"):
        run_heldout(**params)

    assert not (output_dir / HELDOUT_MARKER).exists()


def test_heldout_refuses_coverage_below_frozen_requirement(tmp_path, monkeypatch):
    params = _case(tmp_path)
    params["coverage_search_fn"] = lambda _query: []
    output_dir = _output_dir(tmp_path, monkeypatch)

    with pytest.raises(HeldoutRefused, match="coverage is below requirement"):
        run_heldout(**params)

    assert not (output_dir / HELDOUT_MARKER).exists()


def test_heldout_requires_dev_idf_cache_for_same_snapshot(tmp_path, monkeypatch):
    params = _case(tmp_path)
    cache_dir = tmp_path / "private-idf"
    wrong_cache = cache_dir / "wrong-snapshot.json"
    root = params["corpus_root"]
    features.load_or_build_idf_cache(
        wrong_cache,
        benchmark.CorpusTextStore(root),
        corpus_snapshot="not-the-verified-snapshot",
        repo_root=Path(__file__).resolve().parents[1],
        corpus_root=root,
    )
    params["idf_cache_path"] = wrong_cache
    output_dir = _output_dir(tmp_path, monkeypatch)

    with pytest.raises(HeldoutRefused, match="dev IDF cache is unavailable"):
        run_heldout(**params)

    assert not (output_dir / HELDOUT_MARKER).exists()


def test_heldout_refuses_best_from_another_campaign(tmp_path, monkeypatch):
    params = _case(tmp_path, best_campaign="benchmark-fallback-v1")
    output_dir = _output_dir(tmp_path, monkeypatch)

    with pytest.raises(HeldoutRefused, match="candidate provenance mismatch"):
        run_heldout(**params)

    assert not (output_dir / HELDOUT_MARKER).exists()


def test_heldout_refuses_inconsistent_best_strategy_hash(tmp_path, monkeypatch):
    params = _case(tmp_path)
    output_dir = _output_dir(tmp_path, monkeypatch)
    best = json.loads(params["best_path"].read_text(encoding="utf-8"))
    best["strategy_hash"] = "incorrect-hash"
    _write_json(params["best_path"], best)

    with pytest.raises(HeldoutRefused, match="strategy hash mismatch"):
        run_heldout(**params)

    assert not (output_dir / HELDOUT_MARKER).exists()


def test_heldout_refuses_repeat_and_persists_aggregate_only_output(
        tmp_path, monkeypatch):
    params = _case(tmp_path)
    output_dir = _output_dir(tmp_path, monkeypatch)
    result = run_heldout(**params)

    marker = output_dir / HELDOUT_MARKER
    persisted = json.loads(marker.read_text(encoding="utf-8"))
    encoded = json.dumps(persisted)
    assert result["one_shot"] is True
    assert persisted["counts"]["topics"] == 1
    assert "private-topic-id" not in encoded
    assert "private-peer-id" not in encoded
    assert "source.txt" not in encoded
    assert "peer.txt" not in encoded
    assert "topics" not in persisted["metrics"]["baseline"]
    assert "per_file" not in encoded
    assert persisted["paired_comparison"]["primary_metric"] == "Hit@10"
    assert persisted["paired_comparison"]["n_paired"] == 1
    assert persisted["paired_comparison"]["both_hit"] == 1
    assert persisted["paired_comparison"]["hit_at_1"]["n_paired"] == 1
    assert persisted["paired_comparison"]["mrr"]["ties"] == 1
    assert set(persisted["metrics"]) == {"baseline", "candidate"}
    assert set(persisted["hashes"]) == {
        "qrels_sha256",
        "members_sha256",
        "corpus_snapshot",
        "baseline_strategy_sha256",
        "candidate_strategy_sha256",
    }

    with pytest.raises(HeldoutRefused, match="marker already exists"):
        run_heldout(**params)


def test_heldout_cli_has_no_output_override_or_repeat_option(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.build_parser().parse_args(["robust04-heldout", "--help"])
    assert exc.value.code == 0
    help_text, _ = capsys.readouterr()
    assert "--out-dir" not in help_text
    assert "allow-repeat" not in help_text


def test_heldout_default_search_uses_frozen_k_plus_one_limit(
        tmp_path, monkeypatch):
    params = _case(tmp_path)
    params.pop("search_fn")
    output_dir = _output_dir(tmp_path, monkeypatch)
    limits = []
    best = json.loads(params["best_path"].read_text(encoding="utf-8"))
    candidate = dict(
        STRATEGY,
        source=["filename", "body"],
        extractor="tfidf",
        max_terms=5,
        fields=["kMDItemFSName", "kMDItemTextContent"],
    )
    best["strategy"] = candidate
    best["strategy_hash"] = compiler.strategy_hash(candidate)
    _write_json(params["best_path"], best)
    actual_execute = robust04_heldout.optimizer_mod._execute_strategy
    idf_inputs = []
    worker_limits = []

    def capture_idf(strategy, **kwargs):
        idf_inputs.append(kwargs["idf"])
        worker_limits.append(kwargs["max_search_workers"])
        return actual_execute(strategy, **kwargs)

    def capped_search(root, query, *, max_paths=None):
        limits.append(max_paths)
        return SimpleNamespace(
            paths=[str(root / "source.txt"), str(root / "peer.txt")],
            latency_s=0.001,
        )

    monkeypatch.setattr(robust04_heldout.spotlight_mod, "search", capped_search)
    monkeypatch.setattr(
        robust04_heldout.optimizer_mod, "_execute_strategy", capture_idf
    )
    expected_idf = features.load_idf_cache(
        params["idf_cache_path"],
        corpus_snapshot=benchmark.corpus_snapshot(
            params["corpus_root"], include_files=False
        )["digest"],
        repo_root=Path(__file__).resolve().parents[1],
        corpus_root=params["corpus_root"],
    )
    run_heldout(**params)

    assert limits == [11, 11]
    assert idf_inputs == [expected_idf, expected_idf]
    assert worker_limits == [4, 4]
    assert (output_dir / HELDOUT_MARKER).is_file()
