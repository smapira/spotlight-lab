"""Tests for the read-only Spotlight adapter (T1).

Offline: a fake runner stands in for `mdfind`/`mdls`; the real CLIs and
the research volume are never touched.
"""

from __future__ import annotations

import subprocess

import pytest

from spotlight_lab import spotlight
from spotlight_lab.spotlight import SearchError


class FakeProc:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


def test_search_uses_onlyin_and_single_argv(tmp_path):
    seen = {}

    def runner(cmd, timeout):
        seen["cmd"] = cmd
        return FakeProc(stdout=str(tmp_path / "a.txt") + "\n")

    result = spotlight.search(tmp_path, 'kMDItemFSName == "*a*"cd',
                              runner=runner)
    assert seen["cmd"][:3] == ["mdfind", "-onlyin", str(tmp_path)]
    assert seen["cmd"][3] == 'kMDItemFSName == "*a*"cd'
    assert result.paths == [str(tmp_path / "a.txt")]
    assert result.returncode == 0
    assert result.latency_s >= 0.0


def test_search_drops_paths_outside_root(tmp_path):
    def runner(cmd, timeout):
        return FakeProc(stdout="/etc/passwd\n" + str(tmp_path / "a.txt") + "\n")

    result = spotlight.search(tmp_path, "q", runner=runner)
    assert result.paths == [str(tmp_path / "a.txt")]


def test_search_rejects_empty_query(tmp_path):
    with pytest.raises(SearchError):
        spotlight.search(tmp_path, "   ")


def test_search_rejects_missing_root(tmp_path):
    with pytest.raises(SearchError):
        spotlight.search(tmp_path / "nope", "q")


def test_search_timeout_recorded(tmp_path):
    def runner(cmd, timeout):
        raise subprocess.TimeoutExpired(cmd, timeout)

    result = spotlight.search(tmp_path, "q", runner=runner)
    assert result.timed_out is True
    assert result.paths == []


def test_resolve_under_root_rejects_escape(tmp_path):
    outside = tmp_path.parent / "outside.txt"
    with pytest.raises(SearchError):
        spotlight.resolve_under_root(outside, tmp_path)
    inside = tmp_path / "sub" / "a.txt"
    assert spotlight.resolve_under_root(inside, tmp_path) == inside.resolve()


def test_mdls_parsing(tmp_path):
    target = tmp_path / "a.txt"
    target.write_text("hi", encoding="utf-8")
    seen = {}

    def runner(cmd, timeout):
        seen["cmd"] = cmd
        return FakeProc(stdout='kMDItemFSName = "a.txt"\n'
                              'kMDItemTextContent = (null)\n')

    parsed = spotlight.mdls_attributes(
        target, tmp_path, attributes=["kMDItemFSName"], runner=runner)
    assert seen["cmd"][:2] == ["mdls", "-name"]
    assert parsed["kMDItemFSName"] == '"a.txt"'
    assert parsed["kMDItemTextContent"] == "(null)"


def test_mdls_rejects_outside_path(tmp_path):
    with pytest.raises(SearchError):
        spotlight.mdls_attributes("/etc/hosts", tmp_path)
