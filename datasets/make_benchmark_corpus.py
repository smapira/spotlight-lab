#!/usr/bin/env python3
"""Generate the deterministic fallback benchmark corpus (T2-01).

Writes synthetic document-to-document files under a benchmark-only root
(default ``/Volumes/SpotlightLab/benchmark``; never the probe corpus),
plus the independent member table and dev/test qrels under ``datasets/``.
Seed-fixed: regeneration yields byte-identical files.

Usage:
    uv run python datasets/make_benchmark_corpus.py [--root ...] [--seed ...]
    # or equivalently:
    uv run spotlight-lab benchmark make-corpus [--root ...] [--seed ...]

Only writes inside the given benchmark root and the datasets paths.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from spotlight_lab import benchmark  # noqa: E402

DEFAULT_ROOT = f"/Volumes/SpotlightLab/{benchmark.BENCHMARK_DIRNAME}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=DEFAULT_ROOT)
    parser.add_argument("--seed", type=int, default=benchmark.BENCHMARK_SEED)
    parser.add_argument("--members",
                        default=str(REPO_ROOT / "datasets"
                                    / "benchmark_fallback_members.json"))
    parser.add_argument("--qrels-dev",
                        default=str(REPO_ROOT / "datasets"
                                    / "benchmark_fallback_qrels_dev.json"))
    parser.add_argument("--qrels-test",
                        default=str(REPO_ROOT / "datasets"
                                    / "benchmark_fallback_qrels_test.json"))
    args = parser.parse_args(argv)
    spec = benchmark.build_spec(args.seed)
    benchmark.write_corpus(args.root, spec["files"])
    members = benchmark.build_members(args.seed, spec["files"],
                                      spec["order"], spec["topics"])
    Path(args.members).write_text(
        json.dumps(members, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    qrels = benchmark.build_qrels(
        spec["topics"],
        {"dev": benchmark.DEV_TOPICS, "test": benchmark.TEST_TOPICS})
    Path(args.qrels_dev).write_text(
        json.dumps(qrels["dev"], indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    Path(args.qrels_test).write_text(
        json.dumps(qrels["test"], indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    print(f"wrote {len(spec['files'])} files to {args.root} "
          f"(seed={args.seed}, digest={members['spec_digest']})")
    print(f"wrote member table to {args.members}")
    print(f"dev qrels {args.qrels_dev} "
          f"(sha={benchmark.qrels_hash(qrels['dev'])})")
    print(f"test qrels {args.qrels_test} "
          f"(sha={benchmark.qrels_hash(qrels['test'])})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
