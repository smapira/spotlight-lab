"""Read-only Spotlight search adapter (T1, architecture D2 / protocol P3).

The adapter issues read-only searches scoped with ``mdfind -onlyin`` and
attribute inspections with ``mdls``. It never reindexes, never writes
outside the corpus, and refuses any path outside the declared corpus root
before executing anything.

Standard library only. The ``runner`` dependency is injectable so unit
tests can run offline with a fake ``mdfind``/``mdls``.
"""

from __future__ import annotations

import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_QUERY_TIMEOUT_S = 30.0
INTERFACE = "mdfind -onlyin CLI"


class SearchError(RuntimeError):
    """Raised when a search cannot be executed safely or fails."""


def resolve_under_root(path: str | Path, root: str | Path) -> Path:
    """Resolve ``path`` and require it to equal ``root`` or lie under it.

    Raises :class:`SearchError` without touching the filesystem beyond
    resolution when the path escapes the root.
    """
    root_resolved = Path(root).resolve()
    candidate = Path(path).resolve()
    if candidate != root_resolved and root_resolved not in candidate.parents:
        raise SearchError(
            f"root 外パスは拒否します: {path} (root: {root_resolved})"
        )
    return candidate


def _default_runner(cmd: list[str], timeout: float) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


@dataclass
class SearchResult:
    query: str
    root: str
    interface: str = INTERFACE
    paths: list[str] = field(default_factory=list)
    latency_s: float = 0.0
    returncode: int = 0
    stderr: str = ""
    timed_out: bool = False


def search(
    root: str | Path,
    query: str,
    *,
    timeout: float = DEFAULT_QUERY_TIMEOUT_S,
    runner=_default_runner,
) -> SearchResult:
    """Run ``mdfind -onlyin <root> <query>`` read-only.

    The query is passed as a single argv element (no shell), so compiler
    escaping only needs to satisfy Spotlight expression syntax.
    """
    if not query or not query.strip():
        raise SearchError("空クエリは実行しません。")
    root_path = Path(root)
    if not root_path.is_dir():
        raise SearchError(f"corpus root が存在しません: {root}")
    cmd = ["mdfind", "-onlyin", str(root_path), query]
    started = time.monotonic()
    try:
        proc = runner(cmd, timeout)
    except subprocess.TimeoutExpired as exc:
        return SearchResult(
            query=query,
            root=str(root_path),
            latency_s=time.monotonic() - started,
            returncode=-1,
            stderr=f"timeout after {timeout}s: {exc}",
            timed_out=True,
        )
    latency = time.monotonic() - started
    stdout = proc.stdout or ""
    stderr = proc.stderr or ""
    paths: list[str] = []
    if proc.returncode == 0:
        for line in stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            # Defensive: never report paths outside the root.
            try:
                resolve_under_root(line, root_path)
            except SearchError:
                continue
            paths.append(line)
    return SearchResult(
        query=query,
        root=str(root_path),
        paths=paths,
        latency_s=latency,
        returncode=proc.returncode,
        stderr=stderr,
    )


_MDLS_LINE = re.compile(r"^(\w+)\s*=\s*(.*)$")


def parse_mdls_output(stdout: str) -> dict:
    """Parse ``mdls`` output into ``{attribute: raw_value}``.

    ``(null)`` values are kept as the string ``"(null)"`` so callers can
    distinguish "attribute absent" from "empty value".
    """
    parsed: dict = {}
    for line in (stdout or "").splitlines():
        match = _MDLS_LINE.match(line.strip())
        if match:
            parsed[match.group(1)] = match.group(2).strip()
    return parsed


def mdls_attributes(
    path: str | Path,
    root: str | Path,
    *,
    attributes: list[str] | None = None,
    timeout: float = DEFAULT_QUERY_TIMEOUT_S,
    runner=_default_runner,
) -> dict:
    """Inspect attributes of ``path`` (must be under ``root``) with ``mdls``."""
    target = resolve_under_root(path, root)
    cmd = ["mdls"]
    if attributes:
        for name in attributes:
            cmd += ["-name", name]
    cmd.append(str(target))
    try:
        proc = runner(cmd, timeout)
    except subprocess.TimeoutExpired as exc:
        raise SearchError(f"mdls が timeout しました: {exc}") from exc
    if proc.returncode != 0:
        raise SearchError(f"mdls が失敗しました: {(proc.stderr or '').strip()}")
    return parse_mdls_output(proc.stdout or "")
