"""Controlled probe definitions and execution (T1, Phase 1A).

Covers T1-01 (coverage procedure), T1-02 (attributes), T1-03 (match
semantics), T1-04 (boolean), T1-05 (text/context), T1-06 (stability).

Conventions (program.md / evaluation):

- Result order is recorded as *observed order* only; this module never
  emits claims about internal ranking or scores.
- The ledger stores corpus-relative paths only, never full paths or file
  contents.
- Coverage below 100% excludes the affected trial from scored
  aggregation and records the reason (ingestion wait, missing attribute).

Standard library only.
"""

from __future__ import annotations

import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from . import compiler
from . import spotlight

COVERAGE_FIELD = "kMDItemTextContent"
DEFAULT_POLL_INTERVAL_S = 5.0
DEFAULT_COVERAGE_TIMEOUT_S = 180.0
DEFAULT_STABILITY_REPEATS = 10

# Phrases that assert internal implementation/ranking. Reports must use
# observed-order wording instead (see T1-05 acceptance).
FORBIDDEN_OBSERVATION_PHRASES = (
    "ランキングが改善",
    "ランキングが向上",
    "relevance score",
    "関連度スコア",
    "内部スコア",
    "内部ランキング",
    "Spotlight は重み",
    "Spotlight が重み",
    "TF-IDF として動作",
    "BM25 として動作",
    "スコア順",
)


def lint_observation_text(text: str) -> list[str]:
    """Return forbidden internal-implementation phrases found in ``text``."""
    return [p for p in FORBIDDEN_OBSERVATION_PHRASES if p in text]


@dataclass
class ProbeCase:
    id: str
    group: str
    description: str
    query: str
    expected: list[str] = field(default_factory=list)
    expect_kind: str = "record"  # record | exact | superset | empty


@dataclass
class ProbeRow:
    id: str
    group: str
    description: str
    query: str
    returned: list[str]
    expected: list[str]
    expect_kind: str
    verdict: str
    latency_s: float
    extra: dict = field(default_factory=dict)


def _relpaths(result: spotlight.SearchResult, root: Path) -> list[str]:
    rels = []
    for p in result.paths:
        try:
            rels.append(str(Path(p).resolve().relative_to(root.resolve())))
        except ValueError:
            continue
    return rels


def judge(expected: list[str], returned: list[str], kind: str) -> str:
    exp, ret = set(expected), set(returned)
    if kind == "record":
        return "recorded"
    if kind == "empty":
        return "as-expected" if not ret else "non-empty"
    if kind == "exact":
        return "as-expected" if exp == ret else "differs"
    if kind == "superset":
        return "as-expected" if exp <= ret else "missing-expected"
    raise ValueError(f"unknown expect_kind: {kind}")


def run_cases(root: str | Path, cases: list[ProbeCase],
              search_fn=None) -> list[ProbeRow]:
    """Execute probe cases; observations, never implementation claims."""
    root_path = Path(root)
    rows = []
    for case in cases:
        compiler.validate_expression(case.query)
        if search_fn is None:
            result = spotlight.search(root_path, case.query)
        else:
            result = search_fn(case.query)
        returned = _relpaths(result, root_path) if search_fn is None else list(result)
        latency = result.latency_s if search_fn is None else 0.0
        rows.append(ProbeRow(
            id=case.id, group=case.group, description=case.description,
            query=case.query, returned=returned, expected=list(case.expected),
            expect_kind=case.expect_kind,
            verdict=judge(case.expected, returned, case.expect_kind),
            latency_s=latency,
        ))
    return rows


# --- T1-01 coverage procedure ---

def coverage_expectations(members: dict) -> list[tuple[str, str, str]]:
    """(relpath, field, token) triples every member must satisfy."""
    triples = []
    for entry in members["files"]:
        triples.append((entry["relpath"], COVERAGE_FIELD, entry["coverage_token"]))
    return triples


def measure_coverage(root: str | Path, members: dict, *,
                     interval_s: float = DEFAULT_POLL_INTERVAL_S,
                     timeout_s: float = DEFAULT_COVERAGE_TIMEOUT_S,
                     max_workers: int = 1,
                     batch_size: int = 1,
                     search_fn=None) -> dict:
    """Poll ``mdfind`` until all coverage tokens hit or timeout.

    Returns per-file findings plus the aggregate coverage. Files still
    missing at timeout carry an exclusion reason (``ingestion-timeout``)
    so scored aggregation can drop them honestly. When ``batch_size`` is
    greater than one, each clause pairs an exact filename with that file's
    body token before the clauses are ORed, preserving per-file attribution.
    """
    if type(max_workers) is not int or max_workers < 1:
        raise ValueError("max_workers must be a positive integer")
    if type(batch_size) is not int or batch_size < 1:
        raise ValueError("batch_size must be a positive integer")
    root_path = Path(root)
    pending = {rel: (fld, tok) for rel, fld, tok in coverage_expectations(members)}
    found_at: dict[str, float] = {}
    started = time.monotonic()
    attempts = 0
    deadline = started + timeout_s
    while pending and time.monotonic() <= deadline:
        attempts += 1

        def search_batch(relpaths: list[str]) -> tuple[str, ...]:
            clauses = []
            for rel in relpaths:
                fld, tok = pending[rel]
                body = compiler.predicate(fld, tok)
                if batch_size == 1:
                    clauses.append(body)
                else:
                    filename = compiler.predicate(
                        "kMDItemFSName", Path(rel).name, match="exact"
                    )
                    clauses.append(compiler.boolean("AND", [filename, body]))
            query = compiler.boolean("OR", clauses)
            remaining = max(0.0, deadline - time.monotonic())
            if remaining == 0.0:
                return ()
            if search_fn is None:
                result = spotlight.search(
                    root_path, query,
                    timeout=min(spotlight.DEFAULT_QUERY_TIMEOUT_S, remaining),
                )
                returned = set(_relpaths(result, root_path))
            else:
                returned = set(search_fn(query))
            return tuple(rel for rel in relpaths if rel in returned)

        pending_relpaths = list(pending)
        batches = [
            pending_relpaths[start:start + batch_size]
            for start in range(0, len(pending_relpaths), batch_size)
        ]
        if max_workers == 1:
            checked = map(search_batch, batches)
        else:
            executor = ThreadPoolExecutor(
                max_workers=min(max_workers, len(batches))
            )
            checked = executor.map(search_batch, batches)
        try:
            for found_relpaths in checked:
                for rel in found_relpaths:
                    if rel not in pending:
                        continue
                    found_at[rel] = time.monotonic() - started
                    del pending[rel]
        finally:
            if max_workers > 1:
                executor.shutdown(wait=True, cancel_futures=True)
        if pending and time.monotonic() <= deadline:
            time.sleep(min(interval_s, max(0.0, deadline - time.monotonic())))
    total = len(members["files"])
    elapsed = time.monotonic() - started
    per_file = []
    for entry in members["files"]:
        rel = entry["relpath"]
        per_file.append({
            "relpath": rel,
            "found": rel in found_at,
            "found_after_s": round(found_at[rel], 2) if rel in found_at else None,
            "exclusion_reason": None if rel in found_at else "ingestion-timeout",
        })
    return {
        "coverage": (total - len(pending)) / total if total else 0.0,
        "found": total - len(pending),
        "total": total,
        "converged": not pending,
        "attempts": attempts,
        "elapsed_s": round(elapsed, 2),
        "per_file": per_file,
    }


# --- T1-02..T1-05 case builders (from the independent member table) ---

def build_attribute_cases() -> list[ProbeCase]:
    P = compiler.predicate
    return [
        ProbeCase("attr-01", "attr", "filename 既知語 (FSName 部分一致)",
                  P("kMDItemFSName", "labinvoice-042"),
                  ["attrfn-labinvoice-042.txt"], "superset"),
        ProbeCase("attr-02", "attr", "本文既知語 (TextContent 部分一致)",
                  P("kMDItemTextContent", "SpotlightLabProbe"),
                  ["generic-body-01.txt"], "superset"),
        ProbeCase("attr-03", "attr", "本文既知語の完全一致形",
                  P("kMDItemTextContent", "SpotlightLabProbe", match="exact"),
                  [], "record"),
        ProbeCase("attr-04", "attr", "DisplayName での filename 既知語",
                  P("kMDItemDisplayName", "labinvoice-042"),
                  [], "record"),
        ProbeCase("attr-05", "attr",
                  "Title query (.txt; mdls 値未確認、検索可否は未判定)",
                  P("kMDItemTitle", "SpotlightLabProbe"), [], "record"),
        ProbeCase("attr-06", "attr",
                  "Keywords query (.txt; mdls 値未確認、検索可否は未判定)",
                  P("kMDItemKeywords", "SpotlightLabProbe"), [], "record"),
        ProbeCase("attr-07", "attr", "content-type 一致 (text 形式)",
                  'kMDItemContentType == "public.plain-text"', [], "record"),
        ProbeCase("attr-08", "attr", "Kind 属性の観測 (text)",
                  P("kMDItemKind", "text", match="substring"), [], "record"),
        ProbeCase("attr-09", "attr", "修飾子なし (case/diacritic 既定の観測)",
                  P("kMDItemTextContent", "SpotlightLabProbe", modifiers=""),
                  [], "record"),
        ProbeCase("attr-10", "attr", "修飾子 [c] のみ",
                  compiler.predicate("kMDItemTextContent", "SpotlightLabProbe",
                                     modifiers="c"), [], "record"),
        ProbeCase("attr-11", "attr", "修飾子 [d] のみ",
                  compiler.predicate("kMDItemTextContent", "SpotlightLabProbe",
                                     modifiers="d"), [], "record"),
    ]


def build_match_cases() -> list[ProbeCase]:
    P = compiler.predicate
    F = "kMDItemTextContent"
    return [
        ProbeCase("match-01", "match", "完全一致 paris",
                  P(F, "paris", match="exact"), [], "record"),
        ProbeCase("match-02", "match", "部分一致 *paris* (既定)",
                  P(F, "paris"), [], "record"),
        ProbeCase("match-03", "match", "前方一致 paris*",
                  P(F, "paris", match="prefix"), [], "record"),
        ProbeCase("match-04", "match", "後方一致 *paris",
                  P(F, "paris", match="suffix"), [], "record"),
        ProbeCase("match-05", "match", "大文字 Paris (修飾子 cd)",
                  P(F, "Paris"), [], "record"),
        ProbeCase("match-06", "match", "小文字 paris (修飾子 cd)",
                  P(F, "paris"), [], "record"),
        ProbeCase("match-07", "match", "修飾子なし paris (既定観測)",
                  P(F, "paris", modifiers=""), [], "record"),
        ProbeCase("match-08", "match", "単一文字 wildcard c?t (raw)",
                  P(F, "c?t", match="raw"), [], "record"),
        ProbeCase("match-09", "match", "diacritic: cafe (修飾子 cd)",
                  P(F, "cafe"), [], "record"),
        ProbeCase("match-10", "match", "diacritic: café (修飾子 cd)",
                  P(F, "café"), [], "record"),
        ProbeCase("match-11", "match", "diacritic: cafe (修飾子なし)",
                  P(F, "cafe", modifiers=""), [], "record"),
        ProbeCase("match-12", "match", "引用符を含む語 (compiler escaping)",
                  P(F, 'said "hello"'), [], "record"),
        ProbeCase("match-13", "match", "filename 側の部分一致 paris*",
                  P("kMDItemFSName", "paris"), [], "record"),
        ProbeCase("match-14", "match", "star のみ対照 c*t (同語幹の陽性対照)",
                  P(F, "c*t", match="raw"),
                  ["cat.txt", "cut.txt", "cart.txt"], "superset"),
        ProbeCase("match-15", "match", "filename 側の ? (ca?.txt)",
                  P("kMDItemFSName", "ca?.txt", match="raw"), [], "record"),
        ProbeCase("match-16", "match", "引用符の陽性対照 AND(said, hello)",
                  compiler.compile_group({"op": "AND", "clauses": [
                      {"field": F, "value": "said"},
                      {"field": F, "value": "hello"}]}),
                  ["quotetest.txt"], "superset"),
    ]


def build_boolean_cases() -> list[ProbeCase]:
    C = compiler.compile_group
    return [
        ProbeCase("bool-01", "bool", "AND: author-aoi && kind-alpha",
                  C({"op": "AND", "clauses": [
                      {"field": "kMDItemTextContent", "value": "author-aoi"},
                      {"field": "kMDItemTextContent", "value": "kind-alpha"}]}),
                  ["bool-01.txt"], "superset"),
        ProbeCase("bool-02", "bool", "OR: author-aoi || author-ren",
                  C({"op": "OR", "clauses": [
                      {"field": "kMDItemTextContent", "value": "author-aoi"},
                      {"field": "kMDItemTextContent", "value": "author-ren"}]}),
                  ["bool-01.txt", "bool-02.txt", "bool-03.txt",
                   "bool-04.txt", "bool-05.txt"], "superset"),
        ProbeCase("bool-03", "bool", "grouped: (aoi||ren)&&(alpha||beta)",
                  C({"op": "AND", "clauses": [
                      {"op": "OR", "clauses": [
                          {"field": "kMDItemTextContent", "value": "author-aoi"},
                          {"field": "kMDItemTextContent", "value": "author-ren"}]},
                      {"op": "OR", "clauses": [
                          {"field": "kMDItemTextContent", "value": "kind-alpha"},
                          {"field": "kMDItemTextContent", "value": "kind-beta"}]}]}),
                  ["bool-01.txt", "bool-02.txt", "bool-03.txt", "bool-04.txt"],
                  "superset"),
        ProbeCase("bool-04", "bool", "空結果: 存在しない語 (empty-result)",
                  C({"op": "AND", "clauses": [
                      {"field": "kMDItemTextContent", "value": "author-aoi"},
                      {"field": "kMDItemTextContent",
                       "value": "no-such-token-zzz"}]}),
                  [], "empty"),
        ProbeCase("bool-05", "bool", "over-broad 候補: filler 由来の汎用語",
                  C({"op": "OR", "clauses": [
                      {"field": "kMDItemTextContent", "value": "filler"},
                      {"field": "kMDItemTextContent", "value": "generic"}]}),
                  [], "record"),
    ]


def build_text_cases() -> list[ProbeCase]:
    P = compiler.predicate
    F = "kMDItemTextContent"
    return [
        ProbeCase("text-01", "text", "語頻度: freqtoken-dense-21 (1回 vs 20回)",
                  P(F, "freqtoken-dense-21"),
                  ["freq-once.txt", "freq-dense.txt"], "superset"),
        ProbeCase("text-02", "text", "文書長: lentoken-shared-33 (短 vs 長)",
                  P(F, "lentoken-shared-33"),
                  ["short-doc.txt", "long-doc.txt"], "superset"),
        ProbeCase("text-03", "text", "希少語: hapax-rareword-55",
                  P(F, "hapax-rareword-55"), ["rare-word.txt"], "superset"),
        ProbeCase("text-04", "text", "配置: edgetoken-place-77 (文頭 vs 文末)",
                  P(F, "edgetoken-place-77"),
                  ["place-start.txt", "place-end.txt"], "superset"),
        ProbeCase("text-05", "text", "timestamp 対照: timetoken-stamp-88",
                  P(F, "timetoken-stamp-88"),
                  ["old-doc.txt", "new-doc.txt"], "superset"),
        ProbeCase("text-06", "text", "形式対照: formattoken-mixed-91 (md/txt)",
                  P(F, "formattoken-mixed-91"),
                  ["format-note.md", "format-note.txt"], "superset"),
        ProbeCase("text-07", "text", "言語対照 EN: invoice EN-0707",
                  P(F, "EN-0707"),
                  ["english-invoice.txt", "english-lab-invoice-07.txt"],
                  "superset"),
        ProbeCase("text-08", "text", "言語対照 JA: 請求書番号 (日本語)",
                  P(F, "請求書番号"),
                  ["japanese-seikyu.txt", "seikyu-lab-請求書-07.txt"],
                  "superset"),
        ProbeCase("text-09", "text", "日本語 filename: 請求書 (FSName)",
                  P("kMDItemFSName", "請求書"),
                  ["seikyu-lab-請求書-07.txt"], "superset"),
        ProbeCase("text-10", "text", "同一 JA 文書の ASCII 対照: JP-0707",
                  P(F, "JP-0707"),
                  ["japanese-seikyu.txt", "seikyu-lab-請求書-07.txt"],
                  "superset"),
        ProbeCase("text-11", "text", "日本語本文の陽性例: 費用",
                  P(F, "費用"), ["japanese-seikyu.txt"], "superset"),
    ]


def build_stability_queries() -> list[ProbeCase]:
    P = compiler.predicate
    return [
        ProbeCase("stab-01", "stability", "本文語の繰返し (SpotlightLabProbe)",
                  P("kMDItemTextContent", "SpotlightLabProbe"), [], "record"),
        ProbeCase("stab-02", "stability", "filename 語の繰返し (labinvoice-042)",
                  P("kMDItemFSName", "labinvoice-042"), [], "record"),
        ProbeCase("stab-03", "stability", "boolean grouped の繰返し",
                  compiler.compile_group({"op": "AND", "clauses": [
                      {"field": "kMDItemTextContent", "value": "author-aoi"},
                      {"field": "kMDItemTextContent", "value": "kind-alpha"}]}),
                  [], "record"),
    ]


def build_all_cases() -> list[ProbeCase]:
    return (build_attribute_cases() + build_match_cases()
            + build_boolean_cases() + build_text_cases()
            + build_stability_queries())


# --- T1-06 stability ---

def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * (pct / 100.0)
    low = int(rank)
    frac = rank - low
    if low + 1 >= len(ordered):
        return ordered[-1]
    return ordered[low] + (ordered[low + 1] - ordered[low]) * frac


def repeat_query(root: str | Path, query: str, n: int = DEFAULT_STABILITY_REPEATS,
                 search_fn=None) -> dict:
    """Run one query N times; set/order agreement + latency percentiles."""
    root_path = Path(root)
    compiler.validate_expression(query)
    ordered_runs: list[list[str]] = []
    latencies: list[float] = []
    for _ in range(n):
        if search_fn is None:
            result = spotlight.search(root_path, query)
            ordered_runs.append(_relpaths(result, root_path))
            latencies.append(result.latency_s)
        else:
            ordered_runs.append(list(search_fn(query)))
            latencies.append(0.0)
    sets = [tuple(sorted(run)) for run in ordered_runs]
    orders = [tuple(run) for run in ordered_runs]
    from collections import Counter
    top_set = Counter(sets).most_common(1)[0][1] if sets else 0
    top_order = Counter(orders).most_common(1)[0][1] if orders else 0
    return {
        "query": query,
        "runs": n,
        "set_agreement": round(top_set / n, 4) if n else 0.0,
        "order_agreement": round(top_order / n, 4) if n else 0.0,
        "p50_latency_s": round(percentile(latencies, 50), 4),
        "p95_latency_s": round(percentile(latencies, 95), 4),
        "mean_latency_s": round(statistics.fmean(latencies), 4) if latencies else 0.0,
        "first_run_count": len(ordered_runs[0]) if ordered_runs else 0,
    }


# --- ledger + tables ---

def ledger_row(*, probe_id: str, group: str, query: str, verdict: str,
               latency_s: float, coverage: float | None,
               exclusion_reason: str | None = None,
               note: str = "") -> dict:
    return {
        "probe_id": probe_id,
        "group": group,
        "query": query,
        "verdict": verdict,
        "latency_s": round(latency_s, 4),
        "coverage": coverage,
        "exclusion_reason": exclusion_reason,
        "note": note,
    }


def size_class(hit_count: int, broad_threshold: int = 10) -> str | None:
    """Classify result-set extremes for the ledger (T1-04 edges).

    ``empty-result`` for zero hits, ``over-broad`` at or above the
    threshold, else ``None``. Pure observation labels, not judgments.
    """
    if hit_count == 0:
        return "empty-result"
    if hit_count >= broad_threshold:
        return f"over-broad ({hit_count} hits)"
    return None


def append_ledger(path: str | Path, rows: list[dict]) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return out


def rows_to_markdown(title: str, rows: list[ProbeRow]) -> str:
    lines = [f"## {title}", "",
             "| probe | query | returned | expected | verdict | latency_s |",
             "|---|---|---|---|---|---|"]
    for row in rows:
        returned = "<br>".join(row.returned) if row.returned else "(none)"
        expected = "<br>".join(row.expected) if row.expected else "—"
        lines.append(f"| {row.id} | `{row.query}` | {returned} | "
                     f"{expected} | {row.verdict} | {row.latency_s:.3f} |")
    lines.append("")
    lines.append("順序は観測順序であり、Spotlight 内部のランキングを示すものではない。")
    lines.append("")
    return "\n".join(lines)
