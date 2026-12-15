"""T5-02 validated-strategy export golden test. Offline; no volume."""

import json
from pathlib import Path

from spotlight_lab import compiler

REPO = Path(__file__).resolve().parents[1]
STRATEGY_PATH = REPO / "strategies" / "validated-fallback-2026-12-16.json"
META_PATH = REPO / "strategies" / "validated-fallback-2026-12-16.meta.json"

EXPECTED_HASH = "2c5a9f7b6b53f307"
EXPECTED_GOLDEN_ABC = (
    '((kMDItemFSName == "*a*"cd || kMDItemTextContent == "*a*"cd) && '
    '(kMDItemFSName == "*b*"cd || kMDItemTextContent == "*b*"cd) && '
    '(kMDItemFSName == "*c*"cd || kMDItemTextContent == "*c*"cd))'
)


def _load_strategy():
    return json.loads(STRATEGY_PATH.read_text(encoding="utf-8"))


def test_validated_strategy_validates_and_hash_pins():
    strategy = _load_strategy()
    normalized = compiler.validate_strategy(strategy)
    assert normalized["schema_version"] == 1
    assert normalized["rewriter"] == "none"
    assert normalized["rewriter_params"] == {}
    assert compiler.strategy_hash(strategy) == EXPECTED_HASH


def test_validated_strategy_golden_output():
    strategy = _load_strategy()
    (query,) = compiler.compile_strategy(strategy, ["a", "b", "c"])
    assert query == EXPECTED_GOLDEN_ABC


def test_validated_export_metadata_consistent():
    strategy = _load_strategy()
    meta = json.loads(META_PATH.read_text(encoding="utf-8"))
    assert strategy.get("_export", {}).get("strategy_hash") == EXPECTED_HASH
    assert meta["strategy_hash"] == EXPECTED_HASH
    assert meta["schema_version"] == 1
    assert meta["strategy_file"] == "strategies/validated-fallback-2026-12-16.json"
    # Export metadata lives outside the hashed body: stripping underscore
    # keys must not change the hash.
    body = {k: v for k, v in strategy.items() if not k.startswith("_")}
    assert compiler.strategy_hash(body) == EXPECTED_HASH
