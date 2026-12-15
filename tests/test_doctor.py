"""Tests for `spotlight-lab doctor` (T0-02 acceptance).

All tests run offline: the research volume path is injected (temporary
directories) and Spotlight CLIs are faked via a temporary PATH, so the
real /Volumes/SpotlightLab is never required.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import stat
from pathlib import Path

import pytest

from spotlight_lab import cli, doctor
from spotlight_lab.doctor import (
    check_cli,
    check_java,
    check_pyterrier,
    check_volume,
    collect_report,
    exit_code_for,
)


@pytest.fixture
def darwin(monkeypatch):
    """Pretend to be macOS so results are deterministic on any OS."""
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    monkeypatch.setattr(
        platform, "mac_ver", lambda: ("14.0", ("", "", ""), "arm64")
    )
    return monkeypatch


@pytest.fixture
def fake_bin(tmp_path, monkeypatch):
    """A PATH containing fake `mdfind`/`mdls` executables (and nothing else)."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name in ("mdfind", "mdls"):
        exe = bindir / name
        exe.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    monkeypatch.setenv("PATH", str(bindir))
    return bindir


@pytest.fixture
def fake_volume(tmp_path):
    vol = tmp_path / "SpotlightLab"
    vol.mkdir()
    return vol


# --- normal path ---

def test_success_with_fake_volume(darwin, fake_bin, fake_volume):
    report = collect_report(volume=fake_volume)
    assert report["ok"] is True
    assert exit_code_for(report) == 0
    assert report["python"]["meets_requirement"] is True
    assert report["os"]["system"] == "Darwin"
    assert report["cli"]["mdfind"]["found"] is True
    assert report["cli"]["mdls"]["found"] is True
    assert report["volume"]["mounted"] is True
    assert report["volume"]["readable"] is True
    assert report["issues"] == []


def test_report_json_shape(darwin, fake_bin, fake_volume):
    report = collect_report(volume=fake_volume)
    # T0-02 acceptance: version info as JSON.
    for key in ("ok", "spotlight_lab_version", "python", "os",
                "cli", "volume", "optional", "issues"):
        assert key in report
    assert report["os"]["build"]  # key present even when sw_vers is faked away
    assert set(report["optional"]) == {"java", "pyterrier"}


def test_cli_json_output(darwin, fake_bin, fake_volume, capsys):
    code = cli.run(["doctor", "--volume", str(fake_volume)])
    assert code == 0
    out = capsys.readouterr().out
    report = json.loads(out)  # must be parseable JSON
    assert report["ok"] is True


def test_cli_text_format(darwin, fake_bin, fake_volume, capsys):
    code = cli.run(["doctor", "--volume", str(fake_volume), "--format", "text"])
    assert code == 0
    out = capsys.readouterr().out
    assert "ok: True" in out


# --- abnormal paths ---

def test_volume_not_mounted(darwin, fake_bin, tmp_path, capsys):
    missing = tmp_path / "not-mounted"
    report = collect_report(volume=missing)
    assert report["ok"] is False
    assert exit_code_for(report) != 0
    codes = [i["code"] for i in report["issues"]]
    assert "volume-not-mounted" in codes
    hint = next(i["hint"] for i in report["issues"]
                if i["code"] == "volume-not-mounted")
    assert "--volume" in hint  # remediation shown
    code = cli.run(["doctor", "--volume", str(missing)])
    assert code != 0
    capsys.readouterr()  # drain


def test_volume_path_is_file(darwin, fake_bin, tmp_path):
    f = tmp_path / "file-as-volume"
    f.write_text("x", encoding="utf-8")
    check = check_volume(f)
    assert not check.ok
    assert check.detail["mounted"] is True
    assert any(i["code"] == "volume-not-a-directory" for i in check.issues)


def test_volume_not_readable(darwin, fake_bin, fake_volume, monkeypatch):
    real_access = os.access

    def fake_access(path, mode, *args, **kwargs):
        if Path(path) == fake_volume and (mode & os.R_OK):
            return False
        return real_access(path, mode, *args, **kwargs)

    monkeypatch.setattr(os, "access", fake_access)
    check = check_volume(fake_volume)
    assert not check.ok
    assert any(i["code"] == "volume-not-readable" for i in check.issues)
    assert all(i["hint"] for i in check.issues)  # remediation shown


def test_cli_missing(tmp_path, monkeypatch):
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    for name in ("mdfind", "mdls"):
        check = check_cli(name)
        assert not check.ok
        assert check.detail["found"] is False
        assert any(i["code"] == f"cli-missing-{name}" for i in check.issues)
        assert all(i["hint"] for i in check.issues)


def test_missing_cli_fails_doctor(darwin, tmp_path, monkeypatch, fake_volume):
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    report = collect_report(volume=fake_volume)
    assert report["ok"] is False
    assert exit_code_for(report) != 0


# --- edge: Java absent must not fail doctor ---

def test_java_missing_still_ok(darwin, fake_bin, fake_volume, monkeypatch):
    assert shutil.which("java") is None
    java = check_java()
    assert java.ok is True
    assert java.detail["status"] == "unavailable"
    report = collect_report(volume=fake_volume)
    assert report["ok"] is True
    assert report["optional"]["java"]["status"] == "unavailable"
    assert report["optional"]["pyterrier"]["status"] in ("available", "unavailable")


def test_java_present_reported(fake_bin):
    java_exe = fake_bin / "java"
    java_exe.write_text(
        "#!/bin/sh\necho 'openjdk version \"21.0.1\" 2023-10-17' >&2\n",
        encoding="utf-8",
    )
    java_exe.chmod(java_exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    java = check_java()
    assert java.ok is True
    assert java.detail["found"] is True
    assert java.detail["status"] == "available"


def test_java_stub_runtime_reported_unavailable(fake_bin):
    # macOS without a runtime: /usr/bin/java exists but only prints a stub
    # message and exits non-zero. Must not fail doctor, must not read "available".
    java_exe = fake_bin / "java"
    java_exe.write_text(
        "#!/bin/sh\necho 'The operation couldn\\'t be completed. "
        "Unable to locate a Java Runtime.' >&2\nexit 1\n",
        encoding="utf-8",
    )
    java_exe.chmod(java_exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    java = check_java()
    assert java.ok is True
    assert java.detail["found"] is True
    assert java.detail["status"] == "unavailable"


def test_pyterrier_check_never_fails():
    check = check_pyterrier()
    assert check.ok is True  # optional path: never fails doctor
    assert check.detail["status"] in ("available", "unavailable")


# --- probe CLI (offline: list + make-fixtures into tmp) ---

def test_probe_list(darwin, capsys):
    code = cli.run(["probe", "list", "--probe", "boolean"])
    assert code == 0
    out = capsys.readouterr().out
    assert "bool-03" in out


def test_probe_make_fixtures_offline(tmp_path, capsys):
    root = tmp_path / "corpus"
    members = tmp_path / "members.json"
    code = cli.run(["probe", "make-fixtures", "--root", str(root),
                    "--members", str(members)])
    assert code == 0
    out = capsys.readouterr().out
    assert "file_count" in out
    assert root.is_dir()
    assert members.is_file()


def test_probe_help(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.run(["probe", "--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "make-fixtures" in out and "coverage" in out and "run" in out
