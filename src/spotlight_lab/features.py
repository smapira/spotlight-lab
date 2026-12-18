"""Deterministic term extraction for the optimizer (T3-03, architecture D3/D16).

Maps a strategy's ``source`` x ``extractor`` x ``max_terms`` to query terms
without touching code per experiment. Baseline preservation is explicit:
``filename`` + ``tokens`` reuses ``benchmark.filename_terms`` byte-for-byte,
so frozen strategy A compiles to the same queries as the T2 benchmark.
``body`` adds the source document's key/vocabulary terms (the fallback
corpus stores the topic key in every related body, so body+TextContent is
the principled fix for filename-mismatch hard topics). ``metadata``/``dir``
contribute nothing on the fallback corpus (no per-file metadata layout);
they remain schema-valid but are excluded from the frozen fallback search
space with the reason recorded in the campaign config.

Extractors:

- ``tokens``: source order, deduped, truncated to ``max_terms``.
- ``tfidf``: same candidates ranked by tf-in-source * idf-over-corpus
  (log(1+N/df)), ties keep source order. Deterministic, dependency-free.

T4-01 reuse: :func:`indexable_terms` (the shared filter rule) and
:func:`rank_by_rarity` (the shared rarity ordering) back the PRF-inspired
and query2doc-distill expansion paths in ``rewriters.py``.

Standard library only.
"""

from __future__ import annotations

import json
import math
import os
import re
import stat
import tempfile
from pathlib import Path

_ORDER_TOKEN = re.compile(r"[a-z0-9]+|[\u3040-\u30ff\u4e00-\u9fff]+")
_FILENAME_STOP = frozenset({"bmk", "en", "ja", "src", "rel", "txt"})
_COVERAGE_TOKEN = re.compile(r"^bmcov\d+$")
IDF_CACHE_FORMAT_VERSION = 1


def _ordered_tokens(text: str) -> list[str]:
    return _ORDER_TOKEN.findall((text or "").lower())


def _filter_token(tok: str) -> bool:
    if _COVERAGE_TOKEN.match(tok):
        return False
    if tok in _FILENAME_STOP:
        return False
    if tok.isdigit():
        return False
    if len(tok) < 2 and tok.isascii():
        return False
    return True


def indexable_terms(tokens: list[str]) -> list[str]:
    """Dedup tokens preserving order, dropping non-indexable ones.

    Same filter rule as body/filename extraction (coverage tokens, corpus
    prefix stopwords, pure digits, single ASCII letters). Shared by the
    T4-01 PRF and query2doc-distill paths so naive-vs-distilled contrasts
    use one documented rule.
    """
    out: list[str] = []
    for tok in tokens or ():
        if not _filter_token(tok):
            continue
        if tok not in out:
            out.append(tok)
    return out


def rank_by_rarity(candidates: list[str], source_counts: dict,
                   idf: dict) -> list[str]:
    """Rank candidates by log(1+tf) * idf; ties keep input order.

    Public wrapper of the extractor's deterministic tf-idf ordering, reused
    by PRF-inspired feedback scoring and query2doc-inspired distillation.
    """
    return _tfidf_rank(list(candidates), dict(source_counts), dict(idf or {}))


def filename_candidates(filename: str) -> list[str]:
    """Filename candidates in filename order (same rule as benchmark)."""
    from . import benchmark as benchmark_mod

    return benchmark_mod.filename_terms(Path(filename).name, 32)


def body_candidates(body: str) -> list[str]:
    """Body candidates in body order, deduped."""
    out: list[str] = []
    for tok in _ordered_tokens(body):
        if not _filter_token(tok):
            continue
        if tok not in out:
            out.append(tok)
    return out


def dir_candidates(source_filename: str) -> list[str]:
    """Parent-directory name tokens (fallback corpus: single root, weak)."""
    parent = Path(source_filename).parent.as_posix()
    out: list[str] = []
    for tok in _ordered_tokens(parent):
        if not _filter_token(tok):
            continue
        if tok not in out:
            out.append(tok)
    return out


def build_idf(corpus_texts) -> dict:
    """Compute idf = log(1+N/df) using one document body at a time.

    ``corpus_texts`` may be a normal mapping or expose ``iter_texts()``.
    Only document frequencies and the current document's unique terms stay
    resident; corpus bodies and a per-document term-set table are not kept.
    """
    if hasattr(corpus_texts, "iter_texts"):
        documents = corpus_texts.iter_texts()
    elif hasattr(corpus_texts, "items"):
        documents = corpus_texts.items()
    else:
        documents = iter(corpus_texts)
    df: dict = {}
    n_docs = 0
    for relpath, body in documents:
        n_docs += 1
        terms = set(body_candidates(body)) | set(filename_candidates(relpath))
        for term in terms:
            df[term] = df.get(term, 0) + 1
    n_docs = n_docs or 1
    return {term: math.log(1.0 + n_docs / count) for term, count in df.items()}


def validate_idf_cache_path(
    cache_path: str | Path,
    *,
    repo_root: str | Path,
    corpus_root: str | Path,
) -> Path:
    """Resolve an IDF cache path and reject repository/corpus destinations."""
    requested = Path(cache_path).expanduser()
    if requested.is_symlink():
        raise ValueError("IDF cache path must not be a symlink")
    path = requested.resolve()
    repo = Path(repo_root).resolve()
    corpus = Path(corpus_root).resolve()

    def within(candidate: Path, root: Path) -> bool:
        try:
            candidate.relative_to(root)
            return True
        except ValueError:
            return False

    if within(path, repo) or within(path, corpus):
        raise ValueError("IDF cache must be outside the repository and corpus")
    return path


def load_idf_cache(
    cache_path: str | Path,
    *,
    corpus_snapshot: str,
    repo_root: str | Path,
    corpus_root: str | Path,
) -> dict[str, float]:
    """Load an existing private IDF cache without ever rebuilding it."""
    path = validate_idf_cache_path(
        cache_path, repo_root=repo_root, corpus_root=corpus_root
    )
    if not path.exists() or not path.is_file():
        raise ValueError("IDF cache is unavailable")
    if os.name == "posix" and stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError("IDF cache permissions are not private")
    try:
        with path.open("r", encoding="utf-8") as stream:
            payload = json.load(stream)
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError("IDF cache is unreadable or invalid") from error
    if (
        not isinstance(payload, dict)
        or payload.get("format_version") != IDF_CACHE_FORMAT_VERSION
        or payload.get("algorithm") != "build_idf-v1"
        or payload.get("corpus_snapshot") != corpus_snapshot
    ):
        raise ValueError("IDF cache does not match the corpus snapshot")
    idf = payload.get("idf")
    if (
        not isinstance(idf, dict)
        or any(
            not isinstance(term, str)
            or isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value < 0
            for term, value in idf.items()
        )
    ):
        raise ValueError("IDF cache contents are invalid")
    return {term: float(value) for term, value in idf.items()}


def load_or_build_idf_cache(
    cache_path: str | Path,
    corpus_texts,
    *,
    corpus_snapshot: str,
    repo_root: str | Path,
    corpus_root: str | Path,
) -> tuple[dict[str, float], str]:
    """Load or atomically create a private, snapshot-bound global IDF cache.

    IDF terms are derived from private corpus text. The cache is therefore
    restricted data: it must live outside the repository and corpus and use
    owner-only file permissions. The returned status is aggregate-only.
    """
    path = validate_idf_cache_path(
        cache_path, repo_root=repo_root, corpus_root=corpus_root
    )
    if path.exists():
        return load_idf_cache(
            path,
            corpus_snapshot=corpus_snapshot,
            repo_root=repo_root,
            corpus_root=corpus_root,
        ), "loaded"

    idf = build_idf(corpus_texts)
    payload = {
        "format_version": IDF_CACHE_FORMAT_VERSION,
        "algorithm": "build_idf-v1",
        "corpus_snapshot": corpus_snapshot,
        "idf": idf,
    }
    parent = path.parent
    if not parent.is_dir():
        raise ValueError("IDF cache parent directory must already exist")
    temporary_path: Path | None = None
    try:
        fd, temporary_name = tempfile.mkstemp(
            prefix=".spotlight-lab-idf-", suffix=".tmp", dir=parent
        )
        temporary_path = Path(temporary_name)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, sort_keys=True, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, path)
    except OSError as error:
        raise ValueError("IDF cache could not be written") from error
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()
    return idf, "built"


def _tfidf_rank(candidates: list[str], source_counts: dict, idf: dict) -> list[str]:
    scored = []
    for order, term in enumerate(candidates):
        tf = source_counts.get(term, 0)
        weight = math.log(1.0 + tf) * idf.get(term, 0.0) if tf else 0.0
        scored.append((-weight, order, term))
    scored.sort()
    return [term for _, _, term in scored]


def extract_terms(
    strategy: dict,
    source_filename: str,
    corpus_texts: dict,
    *,
    idf: dict | None = None,
) -> list[str]:
    """Extract up to ``max_terms`` query terms for one source document.

    ``strategy`` is validated (unknown sources rejected by the compiler).
    ``corpus_texts`` maps relpath -> body text. ``metadata`` contributes
    nothing on the fallback corpus (documented, not an error). Returns at
    most ``max_terms`` terms; may be empty only when no source yields a
    candidate (caller treats empty as a compile rejection).
    """
    from . import compiler as compiler_mod

    normalized = compiler_mod.validate_strategy(strategy)
    max_terms = normalized["max_terms"]
    extractor = normalized["extractor"]
    body = (corpus_texts or {}).get(source_filename, "")
    # Per-source candidates in strategy source order, deduped globally.
    pooled: list[str] = []
    for origin in normalized["source"]:
        if origin == "filename":
            part = filename_candidates(source_filename)
        elif origin == "body":
            part = body_candidates(body)
        elif origin == "dir":
            part = dir_candidates(source_filename)
        elif origin == "metadata":
            part = []
        else:  # pragma: no cover - compiler already rejected
            raise ValueError(f"unknown source: {origin!r}")
        for term in part:
            if term not in pooled:
                pooled.append(term)
    if extractor == "tokens":
        return pooled[:max_terms]
    # tfidf: rank pooled candidates by tf-in-source * idf.
    if idf is None:
        idf = build_idf(corpus_texts or {})
    counts: dict = {}
    for term in _ordered_tokens(source_filename) + _ordered_tokens(body):
        if term in pooled:
            counts[term] = counts.get(term, 0) + 1
    # Ensure every pooled candidate has at least tf=1 so idf alone orders
    # filename-only terms that never appear in the body text.
    for term in pooled:
        counts.setdefault(term, 1)
    return _tfidf_rank(pooled, counts, idf)[:max_terms]
