"""Read-only Spotlight search adapter (T1, architecture D2 / protocol P3).

The adapter issues read-only searches scoped with ``mdfind -onlyin`` and
attribute inspections with ``mdls``. It never reindexes, never writes
outside the corpus, and refuses any path outside the declared corpus root
before executing anything.

Standard library only. The ``runner`` dependency is injectable so unit
tests can run offline with a fake ``mdfind``/``mdls``.
"""

from __future__ import annotations

import io
import os
import re
import selectors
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
    try:
        candidate = Path(path).resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise SearchError("path could not be safely resolved") from exc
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
    max_paths: int | None = None,
    popen_factory=None,
) -> SearchResult:
    """Run ``mdfind -onlyin <root> <query>`` read-only.

    The query is passed as a single argv element (no shell), so compiler
    escaping only needs to satisfy Spotlight expression syntax.
    """
    if not query or not query.strip():
        raise SearchError("空クエリは実行しません。")
    if (max_paths is not None
            and (type(max_paths) is not int or max_paths <= 0)):
        raise SearchError("max_paths must be a positive integer or None")
    root_path = Path(root)
    if not root_path.is_dir():
        raise SearchError(f"corpus root が存在しません: {root}")
    cmd = ["mdfind", "-onlyin", str(root_path), query]
    if runner is _default_runner:
        return _stream_search(
            cmd,
            root_path,
            timeout=timeout,
            max_paths=max_paths,
            popen_factory=popen_factory or subprocess.Popen,
        )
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
        seen: set[Path] = set()
        seen_raw: set[str] = set()
        for line in io.StringIO(stdout):
            line = line.strip()
            if not line or line in seen_raw:
                continue
            seen_raw.add(line)
            # Defensive: never report paths outside the root.
            try:
                candidate = resolve_under_root(line, root_path)
            except SearchError:
                continue
            if candidate in seen:
                continue
            seen.add(candidate)
            paths.append(str(candidate))
            if max_paths is not None and len(paths) >= max_paths:
                break
    return SearchResult(
        query=query,
        root=str(root_path),
        paths=paths,
        latency_s=latency,
        returncode=proc.returncode,
        stderr=stderr,
    )


def _stream_search(
    cmd: list[str],
    root: Path,
    *,
    timeout: float,
    max_paths: int | None,
    popen_factory,
) -> SearchResult:
    """Stream mdfind output, terminating early after a requested path cap."""
    started = time.monotonic()
    process = popen_factory(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
    )
    selector = selectors.DefaultSelector()
    stdout_pipe = process.stdout
    stderr_pipe = process.stderr
    if stdout_pipe is None or stderr_pipe is None:
        process.kill()
        process.wait()
        raise SearchError("search output pipes are unavailable")
    selector.register(stdout_pipe, selectors.EVENT_READ, "stdout")
    selector.register(stderr_pipe, selectors.EVENT_READ, "stderr")

    root_resolved = root.resolve()
    paths: list[str] = []
    seen: set[Path] = set()
    seen_raw: set[str] = set()
    stdout_pending = b""
    stderr_prefix = bytearray()
    early_complete = False
    early_completed_at: float | None = None
    timed_out = False

    def accept_line(raw_line: bytes) -> bool:
        nonlocal timed_out
        if time.monotonic() - started >= timeout:
            timed_out = True
            return False
        line = raw_line.decode("utf-8", errors="replace").strip()
        if not line or line in seen_raw:
            return False
        seen_raw.add(line)
        try:
            candidate = Path(line).resolve()
        except (OSError, RuntimeError, ValueError):
            return False
        if candidate != root_resolved and root_resolved not in candidate.parents:
            return False
        if candidate in seen:
            return False
        seen.add(candidate)
        paths.append(str(candidate))
        return max_paths is not None and len(paths) >= max_paths

    def consume_stdout(data: bytes) -> bool:
        nonlocal stdout_pending
        stdout_pending += data
        while True:
            newline = stdout_pending.find(b"\n")
            if newline < 0:
                return False
            line = stdout_pending[:newline]
            stdout_pending = stdout_pending[newline + 1:]
            if accept_line(line):
                return True
            if timed_out:
                return False

    try:
        while selector.get_map():
            remaining = timeout - (time.monotonic() - started)
            if remaining <= 0:
                timed_out = True
                break
            try:
                events = selector.select(remaining)
            except InterruptedError:
                continue
            if not events:
                if process.poll() is None:
                    timed_out = True
                break
            for key, _mask in events:
                try:
                    chunk = os.read(key.fileobj.fileno(), 64 * 1024)
                except InterruptedError:
                    continue
                if not chunk:
                    selector.unregister(key.fileobj)
                    if key.data == "stdout" and stdout_pending:
                        if accept_line(stdout_pending):
                            early_complete = True
                            early_completed_at = time.monotonic()
                        stdout_pending = b""
                    continue
                if key.data == "stdout":
                    if consume_stdout(chunk):
                        early_complete = True
                        early_completed_at = time.monotonic()
                        break
                    if timed_out:
                        break
                elif len(stderr_prefix) < 512:
                    stderr_prefix.extend(chunk[:512 - len(stderr_prefix)])
            if early_complete or timed_out:
                break

        if early_complete or timed_out:
            _terminate_and_reap(process)
        else:
            remaining = timeout - (time.monotonic() - started)
            if remaining <= 0:
                timed_out = process.poll() is None
            if timed_out:
                _terminate_and_reap(process)
            else:
                try:
                    process.wait(timeout=max(0.0, remaining))
                except subprocess.TimeoutExpired:
                    timed_out = True
                    _terminate_and_reap(process)

        latency = time.monotonic() - started
        if early_complete:
            return SearchResult(
                query=cmd[-1],
                root=str(root),
                paths=paths,
                latency_s=(early_completed_at or latency) - started,
                returncode=0,
                stderr=stderr_prefix.decode("utf-8", errors="replace"),
            )
        if timed_out:
            return SearchResult(
                query=cmd[-1],
                root=str(root),
                latency_s=latency,
                returncode=-1,
                stderr="timeout",
                timed_out=True,
            )

        if process.returncode == 0 and stdout_pending:
            if accept_line(stdout_pending):
                early_complete = True
                early_completed_at = time.monotonic()
        if early_complete:
            return SearchResult(
                query=cmd[-1],
                root=str(root),
                paths=paths,
                latency_s=(early_completed_at or time.monotonic()) - started,
                returncode=0,
                stderr=stderr_prefix.decode("utf-8", errors="replace"),
            )
        return SearchResult(
            query=cmd[-1],
            root=str(root),
            paths=paths if process.returncode == 0 else [],
            latency_s=latency,
            returncode=process.returncode,
            stderr=stderr_prefix.decode("utf-8", errors="replace"),
        )
    except BaseException:
        _terminate_and_reap(process)
        raise
    finally:
        selector.close()
        for pipe in (stdout_pipe, stderr_pipe):
            try:
                pipe.close()
            except OSError:
                pass


def _terminate_and_reap(process) -> None:
    """Stop a capped/timed-out child and always reap it."""
    if process.poll() is None:
        try:
            process.terminate()
        except OSError:
            pass
        try:
            process.wait(timeout=0.25)
        except subprocess.TimeoutExpired:
            try:
                process.kill()
            finally:
                process.wait()
    else:
        process.wait()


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
