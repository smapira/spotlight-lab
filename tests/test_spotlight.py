"""Tests for the read-only Spotlight adapter (T1).

Offline: a fake runner stands in for `mdfind`/`mdls`; the real CLIs and
the research volume are never touched.
"""

from __future__ import annotations

import subprocess
import sys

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


def test_search_max_paths_stops_after_unique_scoped_paths(tmp_path, monkeypatch):
    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"
    third = tmp_path / "third.txt"
    outside = tmp_path.parent / "outside.txt"
    stdout = "\n".join(map(str, (first, first, outside, second, third)))
    original_resolve = spotlight.resolve_under_root
    seen = []

    def counting_resolve(path, root):
        seen.append(str(path))
        return original_resolve(path, root)

    monkeypatch.setattr(spotlight, "resolve_under_root", counting_resolve)
    result = spotlight.search(
        tmp_path,
        "query",
        max_paths=2,
        runner=lambda *_args: FakeProc(stdout=stdout),
    )

    assert result.paths == [str(first.resolve()), str(second.resolve())]
    # It stops once two unique in-root paths have been accepted; the final
    # stdout path is never resolved.
    assert str(third) not in seen
    assert len(seen) == 3  # duplicate raw output is skipped before resolution


@pytest.mark.parametrize("limit", [0, -1, True, 1.5])
def test_search_rejects_invalid_max_paths(tmp_path, limit):
    with pytest.raises(SearchError, match="max_paths"):
        spotlight.search(tmp_path, "query", max_paths=limit)


def test_default_search_streams_partial_lines_and_stops_child_at_cap(tmp_path):
    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"
    third = tmp_path / "third.txt"
    outside = tmp_path.parent / "outside.txt"
    processes = []
    script = (
        "import os,sys,time\n"
        "first,second,outside,third=sys.argv[1:]\n"
        "raw=first.encode(); os.write(1,raw[:4]); os.write(1,raw[4:]+b'\\n')\n"
        "os.write(1,b'bad\\x00path\\n')\n"
        "os.write(1,(outside+'\\n'+second+'\\n').encode())\n"
        "time.sleep(5)\n"
        "os.write(1,(third+'\\n').encode())\n"
    )

    def fake_popen(_cmd, **kwargs):
        process = subprocess.Popen(
            [sys.executable, "-c", script, str(first), str(second),
             str(outside), str(third)],
            **kwargs,
        )
        processes.append(process)
        return process

    result = spotlight.search(
        tmp_path,
        "query",
        timeout=2,
        max_paths=2,
        popen_factory=fake_popen,
    )

    assert result.paths == [str(first.resolve()), str(second.resolve())]
    assert result.returncode == 0
    assert result.timed_out is False
    assert result.latency_s < 2
    assert processes[0].poll() is not None


def test_default_search_timeout_terminates_and_reaps_child(tmp_path):
    processes = []

    def fake_popen(_cmd, **kwargs):
        process = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(5)"],
            **kwargs,
        )
        processes.append(process)
        return process

    result = spotlight.search(
        tmp_path,
        "query",
        timeout=0.1,
        max_paths=1,
        popen_factory=fake_popen,
    )

    assert result.timed_out is True
    assert result.returncode == -1
    assert result.paths == []
    assert processes[0].poll() is not None


def test_default_search_without_cap_reads_all_paths(tmp_path):
    first, second = tmp_path / "first.txt", tmp_path / "second.txt"
    script = (
        "import os,sys\n"
        "os.write(1,(sys.argv[1]+'\\n'+sys.argv[2]+'\\n').encode())\n"
    )

    def fake_popen(_cmd, **kwargs):
        return subprocess.Popen(
            [sys.executable, "-c", script, str(first), str(second)],
            **kwargs,
        )

    result = spotlight.search(
        tmp_path, "query", popen_factory=fake_popen
    )

    assert result.paths == [str(first.resolve()), str(second.resolve())]
    assert result.returncode == 0
    assert result.timed_out is False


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
