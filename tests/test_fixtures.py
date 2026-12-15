"""Tests for deterministic fixtures + member table (T1-01).

Offline: fixtures are generated into temporary directories, never the
research volume.
"""

from __future__ import annotations

from spotlight_lab import fixtures


def test_regeneration_is_identical(tmp_path):
    first = fixtures.write_corpus(tmp_path / "a", fixtures.FIXTURE_SEED)
    second = fixtures.write_corpus(tmp_path / "b", fixtures.FIXTURE_SEED)
    assert first["spec_digest"] == second["spec_digest"]
    assert first == second
    a_files = sorted((tmp_path / "a").rglob("*"))
    b_files = sorted((tmp_path / "b").rglob("*"))
    assert [p.name for p in a_files] == [p.name for p in b_files]
    for pa, pb in zip(a_files, b_files):
        if pa.is_file():
            assert pa.read_bytes() == pb.read_bytes()


def test_japanese_minimal_present(tmp_path):
    members = fixtures.write_corpus(tmp_path / "corpus", fixtures.FIXTURE_SEED)
    relpaths = [f["relpath"] for f in members["files"]]
    assert "seikyu-lab-請求書-07.txt" in relpaths
    ja = next(f for f in members["files"]
              if f["relpath"] == "seikyu-lab-請求書-07.txt")
    assert "請求書" in ja["filename_tokens"]
    assert any("請求" in t for t in ja["body_tokens"])


def test_plan_example_tokens_present(tmp_path):
    members = fixtures.write_corpus(tmp_path / "corpus", fixtures.FIXTURE_SEED)
    by_rel = {f["relpath"]: f for f in members["files"]}
    assert "labinvoice-042" in by_rel["attrfn-labinvoice-042.txt"]["filename_tokens"]
    assert "SpotlightLabProbe" in by_rel["generic-body-01.txt"]["body_tokens"]


def test_every_file_has_unique_coverage_token(tmp_path):
    members = fixtures.write_corpus(tmp_path / "corpus", fixtures.FIXTURE_SEED)
    tokens = [f["coverage_token"] for f in members["files"]]
    assert len(set(tokens)) == len(tokens)
    for entry in members["files"]:
        body = (tmp_path / "corpus" / entry["relpath"]).read_text(encoding="utf-8")
        assert entry["coverage_token"] in body


def test_members_table_roundtrip(tmp_path):
    members = fixtures.write_corpus(tmp_path / "corpus", fixtures.FIXTURE_SEED)
    out = fixtures.write_members_table(members, tmp_path / "m.json")
    assert fixtures.load_members_table(out) == members
