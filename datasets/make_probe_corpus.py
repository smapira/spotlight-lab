#!/usr/bin/env python3
"""Generate Phase 1A probe fixtures (T1-01).

Deterministic (seed-fixed) synthetic corpus plus the Spotlight-independent
member table. The corpus is written under the research volume; the member
table lives in ``datasets/`` next to this script.

Usage:
    uv run python datasets/make_probe_corpus.py [--root ...] [--seed ...]
    # or equivalently:
    uv run spotlight-lab probe make-fixtures [--root ...] [--seed ...]

Only writes inside the given corpus root (default
``/Volumes/SpotlightLab/corpus``). Never touches anything else.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from spotlight_lab import fixtures  # noqa: E402

DEFAULT_ROOT = f"/Volumes/SpotlightLab/{fixtures.CORPUS_DIRNAME}"
DEFAULT_MEMBERS = REPO_ROOT / "datasets" / fixtures.MEMBERS_FILENAME


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=DEFAULT_ROOT)
    parser.add_argument("--seed", type=int, default=fixtures.FIXTURE_SEED)
    parser.add_argument("--members", default=str(DEFAULT_MEMBERS))
    args = parser.parse_args(argv)
    members = fixtures.write_corpus(args.root, args.seed)
    out = fixtures.write_members_table(members, args.members)
    print(f"wrote {members['file_count']} files to {args.root} "
          f"(seed={args.seed}, digest={members['spec_digest']})")
    print(f"wrote member table to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
