"""Environment diagnostics for `spotlight-lab doctor`.

Standard library only (T0 core has zero added dependencies).

The research volume path is injectable so that tests can reproduce
abnormal cases with temporary directories and a faked PATH instead of
requiring the real /Volumes/SpotlightLab on the test machine.
"""

from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import DEFAULT_VOLUME, __version__

REQUIRED_PYTHON = (3, 12)
REQUIRED_CLIS = ("mdfind", "mdls")


@dataclass
class Check:
    ok: bool
    detail: dict = field(default_factory=dict)
    issues: list = field(default_factory=list)  # list[dict[str, str]]


def _issue(code: str, reason: str, hint: str) -> dict:
    return {"code": code, "reason": reason, "hint": hint}


def check_python() -> Check:
    current = sys.version_info[:3]
    ok = sys.version_info[:2] >= REQUIRED_PYTHON
    check = Check(
        ok=ok,
        detail={
            "version": platform.python_version(),
            "executable": sys.executable,
            "required": f">={REQUIRED_PYTHON[0]}.{REQUIRED_PYTHON[1]}",
            "meets_requirement": ok,
        },
    )
    if not ok:
        check.issues.append(
            _issue(
                "python-version",
                f"Python {platform.python_version()} は要件 {check.detail['required']} を満たしません。",
                "uv 管理の Python 3.12 を使ってください: `.python-version` (3.12) のもとで `uv sync --frozen` し直してください。Homebrew の 3.15 系は使わない方針です (documents/design/architecture.md D10)。",
            )
        )
    return check


def check_os() -> Check:
    system = platform.system()
    mac_version = platform.mac_ver()[0] or "unknown"
    build = "unknown"
    if system == "Darwin" and shutil.which("sw_vers") is not None:
        try:
            out = subprocess.run(
                ["sw_vers", "-buildVersion"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if out.returncode == 0 and out.stdout.strip():
                build = out.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            build = "unknown"
    detail = {
        "system": system,
        "mac_version": mac_version,
        "build": build,
    }
    check = Check(ok=True, detail=detail)
    if system != "Darwin":
        check.ok = False
        check.issues.append(
            _issue(
                "os-unsupported",
                f"この研究は macOS が前提ですが、現在の OS は {system} です。",
                "macOS マシンで実行してください。Spotlight (`mdfind`/`mdls`) と research volume は macOS でのみ利用できます。",
            )
        )
    return check


def check_cli(name: str) -> Check:
    path = shutil.which(name)
    if path is None:
        return Check(
            ok=False,
            detail={"name": name, "found": False, "path": None},
            issues=[
                _issue(
                    f"cli-missing-{name}",
                    f"必須 CLI `{name}` が見つかりません (PATH 上に存在しません)。",
                    f"macOS の Spotlight CLI が必要です。Xcode Command Line Tools 等で `{name}` を利用可能にしてから再実行してください (`xcode-select --install` 等)。",
                )
            ],
        )
    executable = os.access(path, os.X_OK)
    check = Check(ok=executable, detail={"name": name, "found": True, "path": path})
    if not executable:
        check.issues.append(
            _issue(
                f"cli-not-executable-{name}",
                f"`{name}` ({path}) に実行権限がありません。",
                f"`chmod +x {path}` で実行権限を付与するか、管理者に相談してください。",
            )
        )
    return check


def check_volume(path: str | os.PathLike = DEFAULT_VOLUME) -> Check:
    volume = Path(path)
    detail = {"path": str(volume), "mounted": False, "is_dir": False,
              "readable": False, "writable": False}
    if not os.path.exists(volume):
        return Check(
            ok=False,
            detail=detail,
            issues=[
                _issue(
                    "volume-not-mounted",
                    f"research volume `{volume}` が mount されていません (パスが存在しません)。",
                    f"隔離 volume を mount して `{volume}` に配置してください。別パスで運用する場合は `spotlight-lab doctor --volume <path>` で指定できます。手順は documents/setup.md を参照してください。",
                )
            ],
        )
    detail["mounted"] = True
    if not os.path.isdir(volume):
        return Check(
            ok=False,
            detail=detail,
            issues=[
                _issue(
                    "volume-not-a-directory",
                    f"research volume のパス `{volume}` がディレクトリではありません。",
                    f"`{volume}` を研究用ディレクトリ (隔離 volume の mount 先) として用意してください。手順は documents/setup.md を参照してください。",
                )
            ],
        )
    detail["is_dir"] = True
    readable = os.access(volume, os.R_OK | os.X_OK)
    detail["readable"] = readable
    # NOTE: the adapter is read-only by design (architecture D2/P3), so
    # writability is reported for information only and never fails doctor.
    detail["writable"] = os.access(volume, os.W_OK)
    if not readable:
        return Check(
            ok=False,
            detail=detail,
            issues=[
                _issue(
                    "volume-not-readable",
                    f"research volume `{volume}` に読み取り権限がありません。",
                    f"volume の所有者・権限を確認し、実行ユーザーが読み取れるようにしてください (`ls -ld {volume}` で確認)。",
                )
            ],
        )
    return Check(ok=True, detail=detail)


def check_java() -> Check:
    """Optional: Java is only needed for the PyTerrier path (T2+)."""
    path = shutil.which("java")
    if path is None:
        return Check(
            ok=True,
            detail={"found": False, "path": None, "status": "unavailable"},
        )
    version = "unknown"
    runtime_ok = False
    try:
        out = subprocess.run(
            ["java", "-version"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        first_line = (out.stderr or out.stdout).strip().splitlines()
        if first_line:
            version = first_line[0].strip()
        # macOS ships a /usr/bin/java stub that exits non-zero when no
        # runtime is installed; a present binary is not a working JVM.
        combined = f"{out.stderr or ''}\n{out.stdout or ''}".lower()
        runtime_ok = out.returncode == 0 and (
            "unable to locate a java runtime" not in combined
            and "no java runtime" not in combined
        )
    except (OSError, subprocess.SubprocessError):
        version = "unknown"
        runtime_ok = False
    if runtime_ok:
        return Check(ok=True, detail={"found": True, "path": path,
                                      "version": version, "status": "available"})
    return Check(
        ok=True,
        detail={"found": True, "path": path, "version": version,
                "status": "unavailable",
                "note": "java コマンドはあるが runtime が動作していない。"},
    )


def check_pyterrier() -> Check:
    """Optional: report importability without importing (no Java init)."""
    spec = importlib.util.find_spec("pyterrier")
    if spec is None:
        return Check(
            ok=True,
            detail={"found": False, "status": "unavailable",
                    "note": "Phase 2 (T2) の evaluator 拡張で使用。T0/T1 には不要。"},
        )
    return Check(ok=True, detail={"found": True, "status": "available",
                                   "origin": getattr(spec, "origin", None)})


def collect_report(volume: str | os.PathLike = DEFAULT_VOLUME) -> dict:
    python = check_python()
    os_check = check_os()
    clis = {name: check_cli(name) for name in REQUIRED_CLIS}
    vol = check_volume(volume)
    java = check_java()
    pyterrier = check_pyterrier()

    required_ok = all(
        [python.ok, os_check.ok, vol.ok] + [c.ok for c in clis.values()]
    )
    issues = (
        python.issues + os_check.issues + vol.issues
        + [i for c in clis.values() for i in c.issues]
    )
    return {
        "ok": required_ok,
        "spotlight_lab_version": __version__,
        "python": python.detail,
        "os": os_check.detail,
        "cli": {name: c.detail for name, c in clis.items()},
        "volume": vol.detail,
        "optional": {
            "java": java.detail,
            "pyterrier": pyterrier.detail,
        },
        "issues": issues,
    }


def exit_code_for(report: dict) -> int:
    return 0 if report["ok"] else 1
