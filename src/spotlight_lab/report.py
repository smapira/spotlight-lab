"""Fixed campaign report generator (T2-04, evaluation §6 / protocol P1).

Every campaign report prints the same columns in the same order for the
main / secondary metrics, baseline contrast, coverage, latency/cost,
reproduction metadata, failure cases, and limits. Hit@K vs Recall@K are
labelled with their distinction and ceiling note (a re-ranker over the
fixed candidate set cannot exceed candidate Hit@K with Hit@1). Judged@K,
exclusion rate, and sealed-run count are mandatory columns. Missing
entries produce warnings instead of silent blanks.

Standard library only.
"""

from __future__ import annotations

HISTORICAL_NOTE = (
    "README §1 の歴史値 (BM25 / TF-IDF / Spotlight / Kaseifu Discovery の報告値) は"
    "統制比較ではないため本報告のベースラインに転用しない。"
    "以下の値は同一 topics/qrels・同一指標での再測定値のみである。"
)
CONDITION_CAVEAT = (
    "BM25 / TF-IDF 参照系は Spotlight と情報可用性・索引・計算が異なる外部参照であり、"
    "Spotlight がこれらに一致すべきという前提を置かない。"
)
HIT_RECALL_NOTE = (
    "Hit@K は「1 件でも既知適合を拾えた入力の割合」、Recall@K は"
    "「既知適合集合のうち拾えた割合の平均」。下流 ranker が固定候補集合を"
    "並べ替えるだけなら Hit@1 ≤ 候補 Hit@K の上限を越えられない。"
)
JUDGED_NOTE = (
    "Judged@K は上位 K 件中の判断済み (qrels に含まれる) 文書の割合。"
    "unjudged は一律不適合とみなさず (report-only)、Judged@K が低い"
    "campaign の結論は割り引く。"
)


def columns_for_k(k: int) -> list:
    return ["baseline", "split", "n_topics", "n_scored",
            "Hit@1", "Hit@10", f"Hit@{k}", f"Recall@{k}",
            f"MRR@{k}", f"nDCG@{k}", f"Judged@{k}",
            "empty_rate", "coverage", "excluded", "excl_rate",
            "p50_lat_s", "p95_lat_s", "cost_total", "sealed_runs",
            "notes"]


REQUIRED_META = ("campaign", "date", "corpus_version", "corpus_snapshot",
                 "qrels_dev_sha256", "qrels_test_sha256", "splits",
                 "adapter", "metric_engine", "budgets", "fusion",
                 "unjudged_policy", "sealed_runs", "baselines")


def _fmt(value, digits: int = 4):
    if value is None:
        return "TBD"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def build_rows(split_results: dict, split: str, k: int,
               sealed_runs: int) -> tuple:
    """Build fixed-order row dicts for one split; collect warnings."""
    rows = []
    warnings = []
    scores = (split_results or {}).get("scores", {})
    coverage = (split_results or {}).get("coverage")
    order = ["spotlight-a", "bm25", "tfidf"]
    names = [n for n in order if n in scores]
    names += [n for n in scores if n not in order]
    if set(scores) - set(order):
        warnings.append(f"{split}: 未知のベースライン {sorted(set(scores) - set(order))}")
    for name in names:
        score = scores[name]
        agg = score.get("aggregate", {})
        notes = []
        if score.get("n_excluded_or_disqualified"):
            by_reason = score.get("exclusions_by_reason", {})
            notes.append(f"excluded: {by_reason}")
            warnings.append(f"{split}/{name}: 除外あり {by_reason}")
        judged = agg.get(f"Judged@{k}")
        if judged is not None and score.get("n_scored") and judged < 0.5:
            notes.append("Judged@K < 0.5 のため結論割引")
            warnings.append(f"{split}/{name}: Judged@{k}={judged:.3f} < 0.5")
        rows.append({
            "baseline": name, "split": split,
            "n_topics": score.get("n_topics"),
            "n_scored": score.get("n_scored"),
            "Hit@1": agg.get("Hit@1"), "Hit@10": agg.get("Hit@10"),
            f"Hit@{k}": agg.get(f"Hit@{k}"),
            f"Recall@{k}": agg.get(f"Recall@{k}"),
            f"MRR@{k}": agg.get(f"MRR@{k}"),
            f"nDCG@{k}": agg.get(f"nDCG@{k}"),
            f"Judged@{k}": judged,
            "empty_rate": score.get("empty_result_rate"),
            "coverage": coverage,
            "excluded": score.get("n_excluded_or_disqualified"),
            "excl_rate": score.get("exclusion_rate"),
            "p50_lat_s": (score.get("latency_s") or {}).get("p50"),
            "p95_lat_s": (score.get("latency_s") or {}).get("p95"),
            "cost_total": score.get("cost_total"),
            "sealed_runs": sealed_runs if split == "test" else 0,
            "notes": "; ".join(notes),
        })
    if not rows:
        warnings.append(f"{split}: ベースライン結果なし")
    return rows, warnings


def generate_report(*, dev_results: dict | None, test_results: dict | None,
                    meta: dict, k: int = 100) -> dict:
    """Generate the fixed-shape campaign report.

    Returns ``{"markdown", "columns", "rows", "warnings"}``. ``meta``
    carries reproduction metadata; missing keys become TBD cells plus
    warnings (never silent blanks).
    """
    meta = dict(meta or {})
    warnings = []
    for key in REQUIRED_META:
        if key not in meta:
            warnings.append(f"未記入の再現メタ: {key}")
            meta[key] = "TBD"
    columns = columns_for_k(k)
    sealed_runs = meta["sealed_runs"]
    sealed_n = sealed_runs if isinstance(sealed_runs, int) else "TBD"
    rows, w1 = build_rows(dev_results, "dev", k,
                          sealed_n if isinstance(sealed_n, int) else 0)
    rows_t, w2 = build_rows(test_results, "test", k,
                            sealed_n if isinstance(sealed_n, int) else 0)
    warnings += w1 + w2
    if dev_results is None:
        warnings.append("dev 結果なし")
    if test_results is None:
        warnings.append("test(sealed) 結果なし")
    rows += rows_t

    def cell(row, col):
        if col in ("baseline", "split", "notes"):
            return row.get(col) or "—"
        return _fmt(row.get(col))

    lines = [f"# Campaign report: {meta['campaign']}", "",
             f"date: {meta['date']} / corpus: {meta['corpus_version']} "
             f"(snapshot {meta['corpus_snapshot']})", "",
             "## 代表表 (主 Hit@K + MRR@K + latency / 副指標)", "",
             "| " + " | ".join(columns) + " |",
             "| " + " | ".join(["---"] * len(columns)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(cell(row, c) for c in columns) + " |")
    lines += ["", "## 指標の読み方", "", f"- {HIT_RECALL_NOTE}",
              f"- {JUDGED_NOTE}", "", "## ベースライン対照の条件差", "",
              f"- {CONDITION_CAVEAT}", f"- {HISTORICAL_NOTE}", "",
              "## カバレッジ・除外", ""]
    for row in rows:
        lines.append(
            f"- {row['baseline']}/{row['split']}: coverage={_fmt(row['coverage'])} "
            f"excluded={_fmt(row['excluded'], 0)} "
            f"(rate {_fmt(row['excl_rate'])}) notes={row['notes'] or '—'}")
    lines += ["", "## 再現メタ", ""]
    for key in ("adapter", "metric_engine", "budgets", "fusion",
                "unjudged_policy", "splits", "qrels_dev_sha256",
                "qrels_test_sha256", "baselines", "sealed_runs"):
        lines.append(f"- {key}: {meta[key]}")
    lines += ["", "## 失敗事例・限界", "",
              str(meta.get("limitations", "TBD")), ""]
    if warnings:
        lines += ["## 警告", ""]
        lines += [f"- {w}" for w in warnings]
        lines += [""]
    else:
        lines += ["## 警告", "", "- なし", ""]
    return {"markdown": "\n".join(lines) + "\n", "columns": columns,
            "rows": rows, "warnings": warnings}