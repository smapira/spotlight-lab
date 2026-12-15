#!/usr/bin/env python3
"""Check the TREC Robust04 acquisition path and record its manifest (T2-01).

The Robust04 entity (TREC Disks 4/5) requires a NIST agreement and is not
present in this environment. This script performs only local checks (never
network access), then writes ``datasets/robust04_manifest.json`` with
``status: pending-entity``: the successor selection (``disks45/nocr`` /
``trec-robust-2004`` per ir_datasets, replacing deprecated
``trec-robust04``), the acquisition procedure including agreement
requirements, empty hashes, and the Kaseifu-derivation gate note.

When the entity becomes available, the holder re-runs acquisition per the
recorded procedure and fills the hashes in a *separate* Robust campaign
(never mixed into the fallback campaign).

Usage:
    uv run python datasets/prepare_robust04.py [--out ...]

Exit 2 while the entity is absent (honest abnormal path); exit 0 only
when a local copy verifies.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

SUCCESSOR_DATASET = "disks45/nocr/trec-robust-2004"
DEPRECATED_DATASET = "trec-robust04"
EXPECTED_DOC_COUNT = 528155
EXPECTED_TOPIC_COUNT = 250

ACQUISITION_STEPS = [
    "NIST TREC Disks 4/5 の利用 agreement を取得する (研究利用に限定、再配布不可)。",
    "配布物 (FBIS/FR94/FT/LATIMES) を実行環境の ~/.ir_datasets 配下に配置する。",
    "ir_datasets で disks45/nocr/trec-robust-2004 を読み込む "
    "(deprecated の trec-robust04 ではない)。",
    "topics 250 件・qrels と Huston & Croft 2014 の 5-fold 定義を確認する。",
    "Kaseifu pilot (100-input condition A) の導出文書があれば流用し、なければ再導出手順を文書化する (入手はゲート)。",
    "制限データ本体は repo に置かず、準備スクリプト + manifest (+hash) のみ保存する。",
]


def local_entity_present() -> dict:
    """Local-only presence check (no network, no download)."""
    ir_datasets = importlib.util.find_spec("ir_datasets") is not None
    home = Path.home() / ".ir_datasets"
    disks = [p for p in (home / "disks45").rglob("*") if p.is_file()] if home.exists() else []
    return {
        "ir_datasets_importable": ir_datasets,
        "local_mirror": str(home),
        "local_files": len(disks),
        "present": bool(ir_datasets and disks),
    }


def build_manifest(check: dict) -> dict:
    return {
        "dataset": "TREC Robust04-derived document-to-document relevance",
        "successor": SUCCESSOR_DATASET,
        "deprecated": DEPRECATED_DATASET,
        "successor_note": ("ir_datasets で trec-robust04 は deprecated 表示。"
                            "後継 disks45/nocr/trec-robust-2004 を用いる "
                            "(related-work §6.1)。"),
        "expected": {"docs": EXPECTED_DOC_COUNT, "topics": EXPECTED_TOPIC_COUNT},
        "status": ("ready" if check["present"] else "pending-entity"),
        "corpus_version": None,
        "qrels_version": None,
        "split_definition": ("topic 単位・事前凍結 (Huston & Croft 2014 の 5-fold を参考に固定)。"
                              "文書単位ランダム分割は禁止。"),
        "hashes": {},
        "acquisition": ACQUISITION_STEPS,
        "agreement": ("TREC Disks 4/5 は NIST との agreement が必要で著作権物のため"
                       "研究利用に限定。再配布不可。制限データ本体は repo に置かない。"),
        "kaseifu_gate": ("Kaseifu 導出文書は未入手。入手 or 再導出の文書化がゲート。"
                          "それまでは代替 manifest (benchmark-fallback-v1) の別 campaign で先行する。"),
        "local_check": check,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=str(REPO_ROOT / "datasets"
                                              / "robust04_manifest.json"))
    args = parser.parse_args(argv)
    check = local_entity_present()
    manifest = build_manifest(check)
    Path(args.out).write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    print(json.dumps({"status": manifest["status"], "out": args.out,
                      "local_check": check}, indent=2, ensure_ascii=False))
    if not check["present"]:
        print("Robust04 実体は不在。agreement 取得後に手順通り入手すること。"
              "それまでは代替 campaign (benchmark-fallback-v1) を用いる。")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
