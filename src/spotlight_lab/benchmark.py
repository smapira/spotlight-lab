"""Fallback benchmark campaign (T2-01 / T2-03, protocol P5 / evaluation E3-E4).

The TREC Robust04 entity requires a NIST agreement and is absent from
this environment, so the runnable campaign uses a deterministic synthetic
document-to-document benchmark (``benchmark-fallback-v1``): 12 topics with
a source document and known-relevant documents each (English + minimal
Japanese contrast), frozen topic-unit dev/test splits, and independent
qrels/member tables. Replacing it with the Robust entity is a separate
campaign (see ``datasets/prepare_robust04.py``); the two are never mixed.

Baselines on identical topics/qrels/metrics:

- ``spotlight-a``: frozen strategy A (filename tokens, FSName, OR,
  few terms, max_queries 1) through the real compiler + read-only
  Spotlight adapter.
- ``bm25-stdlib`` / ``tfidf-stdlib``: ``reference.py`` over full body
  text. External references: different information, index, and compute
  from Spotlight (every report carries that caveat).

Sealed discipline (program.md §6 / evaluation E4): ``run_campaign`` with
``split="test"`` refuses to run twice into the same output directory
unless ``allow_repeat_test`` is given with a recorded reason; each sealed
run is appended to ``sealed_runs.jsonl``.

Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import time
from pathlib import Path

from . import compiler
from . import evaluator

BENCHMARK_SEED = 20261217
CORPUS_VERSION = "benchmark-fallback-v1"
BENCHMARK_DIRNAME = "benchmark"

DEV_TOPICS = ("FB-EN-01", "FB-EN-02", "FB-EN-03", "FB-EN-04",
              "FB-EN-05", "FB-EN-06", "FB-EN-09", "FB-JA-01")
TEST_TOPICS = ("FB-EN-07", "FB-EN-08", "FB-EN-10", "FB-JA-02")

_FILENAME_TOKEN = re.compile(r"[a-z0-9]+|[\u3040-\u30ff\u4e00-\u9fff]+")
_FILENAME_STOP = frozenset({"bmk", "en", "ja", "src", "rel", "txt"})

FILLER_SENTENCES = (
    "The archive reading room closes at dusk on weekdays. ",
    "A clerk filed the duplicate form under the counter index. ",
    "Rain delayed the morning delivery across the valley road. ",
    "The committee approved the minutes without further amendment. ",
    "A spare key hangs beside the ledger in the side office. ",
    "The night bus runs late during the winter timetable. ",
)


class SealedReuseError(RuntimeError):
    """Raised when the sealed split would be reused without approval."""


class QrelsMismatchError(ValueError):
    """Raised when a qrels file hash does not match the campaign manifest."""


def filename_terms(filename: str, max_terms: int = 3) -> list[str]:
    """Derive strategy-A query terms from a source filename.

    Lowercase ``[a-z0-9]+`` / CJK runs in filename order, dropping the
    corpus prefix (``bmk``), language tags, role tags, pure digits, and
    single ASCII letters. Fixed rule, frozen for the fallback campaign.
    """
    stem = Path(filename).name.rsplit(".", 1)[0].lower()
    terms = []
    for tok in _FILENAME_TOKEN.findall(stem):
        if tok in _FILENAME_STOP:
            continue
        if tok.isdigit():
            continue
        if len(tok) < 2 and tok.isascii():
            continue
        if tok not in terms:
            terms.append(tok)
    return terms[:max_terms]


def _topic_defs() -> list:
    """Frozen topic definitions: (id, split, lang, hard, slug, key,
    src_name, rel_names, vocab_src, vocab_rel)."""
    defs = []
    easy_en = [
        ("FB-EN-01", "harbor-invoice",
         ("Harbor invoice settlement proceeds through the quay office.",
          "The invoiced harbor fees were settled before departure.")),
        ("FB-EN-02", "lighthouse-repair",
         ("Lighthouse repair crews replaced the cracked lens panels.",
          "The repair log records lantern oil and masonry work.")),
        ("FB-EN-03", "orchard-ledger",
         ("The orchard ledger lists apple crates and pressing dates.",
          "Ledger entries track cider barrels through autumn.")),
        ("FB-EN-04", "ferry-schedule",
         ("The ferry schedule adds a dawn crossing on market days.",
          "Schedule changes are posted at the ferry landing office.")),
        ("FB-EN-05", "glacier-survey",
         ("The glacier survey measured ablation stakes above the moraine.",
          "Survey teams photographed the retreating glacier terminus.")),
        ("FB-EN-06", "copper-archive",
         ("The copper archive holds smelter logs and assay certificates.",
          "Archived copper shipments are stamped with assay marks.")),
        ("FB-EN-07", "willow-clinic",
         ("The willow clinic keeps vaccination records by the garden ward.",
          "Clinic rosters note willow bark tea for convalescents.")),
        ("FB-EN-08", "meadow-transit",
         ("Meadow transit passes connect the pasture halt to the mill.",
          "The transit timetable skips the meadow stop on Sundays.")),
    ]
    for tid, slug, vocab_pair in easy_en:
        nn = tid.rsplit("-", 1)[1]
        key = f"zxq-{slug}-{nn}"
        src = f"bmk-en-{nn}-{slug}-src.txt"
        rels = [f"bmk-en-{nn}-{slug}-rel-{s}.txt" for s in ("a", "b", "c")]
        vocab = list(vocab_pair)
        defs.append((tid, "dev" if tid in DEV_TOPICS else "test",
                      "en", False, slug, key, src, rels, vocab, vocab))
    hard_en = [
        ("FB-EN-09", "quay-receipt",
         ("Quay receipt tallies were reconciled against harbor invoices.",
          "The receipt clerk stamped each quay delivery chit."),
         ["dockside-invoice-entry-a.txt", "dockside-invoice-entry-b.txt",
          "dockside-invoice-entry-c.txt"]),
        ("FB-EN-10", "beacon-toll",
         ("Beacon toll collectors logged night passages in the toll book.",
          "The toll ledger records beacon oil funded by passage fees."),
         ["harbor-dues-record-a.txt", "harbor-dues-record-b.txt",
          "harbor-dues-record-c.txt"]),
    ]
    for tid, slug, vocab_pair, rels in hard_en:
        nn = tid.rsplit("-", 1)[1]
        key = f"zxq-{slug}-{nn}"
        src = f"bmk-en-{nn}-{slug}-src.txt"
        vocab = list(vocab_pair)
        defs.append((tid, "dev" if tid in DEV_TOPICS else "test",
                      "en", True, slug, key, src, rels, vocab, vocab))
    ja = [
        ("FB-JA-01", False, "seikyu-請求書",
         "bmk-ja-01-seikyu-請求書-src.txt",
         ["bmk-ja-01-seikyu-請求書-rel-a.txt",
          "bmk-ja-01-seikyu-請求書-rel-b.txt"],
         ["請求書番号JB-0701 の費用をご請求します。",
          "コンサルティング費用の請求書控えです。"]),
        ("FB-JA-02", True, "nouhin-納品",
         "bmk-ja-02-nouhin-納品-src.txt",
         ["keihi-seisan-doc-a.txt", "keihi-seisan-doc-b.txt"],
         ["納品書番号JB-0702 の費用を精算します。",
          "経費精算のため納品内容を確認しました。"]),
    ]
    for tid, hard, slug, src, rels, vocab in ja:
        nn = tid.rsplit("-", 1)[1]
        key = f"zxq-{slug}-{nn}"
        defs.append((tid, "dev" if tid in DEV_TOPICS else "test",
                      "ja", hard, slug, key, src, rels, vocab, vocab))
    return defs


_DISTRACTORS = [
    ("bmk-distractor-01-invoice-draft.txt",
     "Draft invoice for office supplies and postage. "),
    ("bmk-distractor-02-report-summary.txt",
     "Summary report of quarterly meetings and memos. "),
    ("bmk-distractor-03-memo-office.txt",
     "Office memo about the supply cabinet inventory. "),
    ("bmk-distractor-04-schedule-note.txt",
     "A note on the holiday schedule and duty roster. "),
    ("bmk-distractor-05-ledger-copy.txt",
     "A copied ledger page of stationery purchases. "),
    ("bmk-distractor-06-transit-slip.txt",
     "A transit slip for the downtown depot run. "),
    ("bmk-distractor-07-clinic-form.txt",
     "A blank clinic intake form with garden maps. "),
    ("bmk-distractor-08-survey-sketch.txt",
     "A sketch of the survey baseline near the mill. "),
    ("bmk-distractor-09-invoice-duplicate.txt",
     "Duplicate invoice kept for the audit trail. "),
    ("bmk-distractor-10-harbor-notice.txt",
     "A public notice pinned at the harbor gate. "),
]


def build_spec(seed: int = BENCHMARK_SEED) -> dict:
    """Build the deterministic fallback corpus spec.

    Returns ``{"files": {relpath: body}, "topics": {...}, "order": [...]}``
    where ``topics`` maps topic id to its source/relevant doc ids. Same
    seed always yields byte-identical bodies.
    """
    rng = random.Random(seed)
    files: dict = {}
    topics: dict = {}
    order: list = []
    cov_n = 0

    def add(relpath: str, body: str) -> None:
        nonlocal cov_n
        cov_n += 1
        token = f"bmcov{cov_n:03d}"
        full = body if body.endswith("\n") else body + "\n"
        full = f"{full.rstrip()} {token}\n"
        files[relpath] = full
        order.append((relpath, token))

    def body_for(key: str, vocab: list, filler_n: int) -> str:
        filler = "".join(rng.choice(FILLER_SENTENCES)
                          for _ in range(filler_n))
        head = f"{key} {key} " + " ".join(vocab) + " "
        return head + key + " " + filler

    for (tid, split, lang, hard, slug, key, src, rels,
         vocab_src, vocab_rel) in _topic_defs():
        add(src, body_for(key, vocab_src, 2 + (cov_n % 3)))
        for i, rel in enumerate(rels):
            add(rel, body_for(key, vocab_rel, 3 + ((cov_n + i) % 3)))
        topics[tid] = {
            "split": split,
            "lang": lang,
            "difficulty": ("hard-filename-mismatch" if hard
                            else "easy-filename-overlap"),
            "key": key,
            "source": src,
            "relevant": list(rels),
        }
    for relpath, sentence in _DISTRACTORS:
        filler = "".join(rng.choice(FILLER_SENTENCES) for _ in range(3))
        add(relpath, sentence + filler)
    assert set(DEV_TOPICS) | set(TEST_TOPICS) == set(topics)
    assert not (set(DEV_TOPICS) & set(TEST_TOPICS))
    return {"files": files, "topics": topics, "order": order}


def spec_digest(files: dict) -> str:
    """Digest {relpath: body} with the same construction as on-disk
    :func:`corpus_snapshot` (relpath + NUL + sha256(body) + NUL)."""
    h = hashlib.sha256()
    for relpath in sorted(files):
        h.update(relpath.encode("utf-8"))
        h.update(b"\0")
        h.update(hashlib.sha256(files[relpath].encode("utf-8")).digest())
        h.update(b"\0")
    return h.hexdigest()[:16]


def write_corpus(root, files: dict) -> None:
    """Write corpus files under ``root`` (creates it if missing).

    Only writes inside ``root``; callers choose a benchmark-only root
    (never the probe corpus). Refuses to replace non-regular files.
    """
    root_path = Path(root)
    root_path.mkdir(parents=True, exist_ok=True)
    for relpath, body in files.items():
        target = root_path / relpath
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise ValueError(f"refusing to overwrite non-file: {target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")


def corpus_snapshot(root, *, include_files: bool = True) -> dict:
    """Digest the on-disk corpus root (sorted relpath + bytes).

    The digest construction matches :func:`spec_digest`, so the frozen
    manifest digest verifies directly against the on-disk snapshot. Large
    campaigns can omit per-file metadata while retaining the exact digest.
    """
    root_path = Path(root)
    paths = sorted(p for p in root_path.rglob("*") if p.is_file())
    entries = [] if include_files else None
    h = hashlib.sha256()
    for path in paths:
        rel = path.relative_to(root_path).as_posix()
        body_digest = hashlib.sha256()
        byte_count = 0
        with path.open("rb") as body_file:
            for chunk in iter(lambda: body_file.read(1024 * 1024), b""):
                body_digest.update(chunk)
                byte_count += len(chunk)
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(body_digest.digest())
        h.update(b"\0")
        if entries is not None:
            entries.append({
                "relpath": rel,
                "sha256": body_digest.hexdigest(),
                "bytes": byte_count,
            })
    result = {"digest": h.hexdigest()[:16], "file_count": len(paths)}
    if entries is not None:
        result["files"] = entries
    return result


class CorpusTextStore:
    """Read corpus bodies on demand instead of retaining the corpus in RAM.

    ``iter_texts`` yields one decoded body at a time for aggregate statistics.
    Iteration order is intentionally unspecified: document frequency is an
    order-independent count, while extraction tie-breaking follows the
    source document's own token order.
    """

    def __init__(self, root):
        self.root = Path(root)
        self._resolved_root = self.root.resolve()

    def _path_for(self, relpath) -> Path:
        rel = Path(relpath)
        if rel.is_absolute() or ".." in rel.parts:
            raise KeyError(relpath)
        path = self.root / rel
        try:
            path.resolve().relative_to(self._resolved_root)
        except (OSError, ValueError):
            raise KeyError(relpath) from None
        if not path.is_file():
            raise KeyError(relpath)
        return path

    def __getitem__(self, relpath) -> str:
        path = self._path_for(relpath)
        return path.read_text(encoding="utf-8", errors="replace")

    def __contains__(self, relpath) -> bool:
        try:
            self._path_for(relpath)
        except (KeyError, OSError, TypeError):
            return False
        return True

    def get(self, relpath, default=None):
        try:
            return self[relpath]
        except KeyError:
            return default

    def iter_texts(self):
        """Yield ``(relative_path, body)`` pairs without caching bodies."""
        for path in self.root.rglob("*"):
            if not path.is_file():
                continue
            try:
                path.resolve().relative_to(self._resolved_root)
            except (OSError, ValueError):
                continue
            yield path.relative_to(self.root).as_posix(), path.read_text(
                encoding="utf-8", errors="replace")


def build_members(seed: int, files: dict, order: list, topics: dict) -> dict:
    """Spotlight-independent member table (coverage + corpus inventory)."""
    doc_topic = {}
    for tid, info in topics.items():
        doc_topic[info["source"]] = {"topic": tid, "role": "source"}
        for rel in info["relevant"]:
            doc_topic[rel] = {"topic": tid, "role": "relevant"}
    members = []
    for relpath, token in order:
        body = files[relpath]
        info = doc_topic.get(relpath, {"topic": None, "role": "distractor"})
        members.append({
            "relpath": relpath,
            "topic": info["topic"],
            "role": info["role"],
            "coverage_token": token,
            "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
            "bytes": len(body.encode("utf-8")),
        })
    return {
        "corpus_version": CORPUS_VERSION,
        "seed": seed,
        "spec_digest": spec_digest(files),
        "file_count": len(members),
        "files": members,
    }


def build_qrels(topics: dict, splits: dict) -> dict:
    """Independent qrels per split: {topic: {source, relevant: {doc: 1}}}."""
    out = {}
    for split, tids in splits.items():
        sq = {}
        for tid in tids:
            info = topics[tid]
            sq[tid] = {
                "source": info["source"],
                "lang": info["lang"],
                "difficulty": info["difficulty"],
                "relevant": {doc: 1 for doc in info["relevant"]},
            }
        out[split] = sq
    return out


def qrels_for_evaluator(split_qrels: dict) -> dict:
    return {tid: dict(info["relevant"]) for tid, info in split_qrels.items()}


def sources_for_evaluator(split_qrels: dict) -> dict:
    return {tid: info["source"] for tid, info in split_qrels.items()}


def qrels_hash(split_qrels: dict) -> str:
    canonical = json.dumps(split_qrels, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _relpath(root: Path, abspath: str) -> str | None:
    try:
        return Path(abspath).resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return None


def run_spotlight_baseline(
    split_qrels: dict,
    corpus_root,
    strategy: dict,
    search_fn,
    k: int = 100,
) -> dict:
    """Run frozen strategy A via compiler + read-only adapter.

    ``search_fn(root, query)`` returns an object with ``paths`` (absolute)
    and ``latency_s`` (e.g. ``spotlight.search``). Returns per-topic
    records with the generated query, fused ranking, latency, and any
    runner error (runner errors never touch the evaluator: the topic is
    recorded with an empty ranking and the error surfaces in results).
    """
    from . import spotlight as spotlight_mod

    normalized_strategy = compiler.validate_strategy(strategy)
    if (normalized_strategy.get("rewriter", "none") != "none"
            or normalized_strategy.get("query_mode")
            == "rewriter-branches"):
        raise ValueError(
            "benchmark baseline runner executes no rewriter; use the optimizer "
            "or thinkqe_eval for rewriter strategies")
    search = search_fn or spotlight_mod.search
    root_path = Path(corpus_root)
    records = {}
    for tid, info in split_qrels.items():
        rec: dict = {"topic_id": tid, "source": info["source"],
                     "ranking": [], "latency_s": 0.0, "cost": 0.0,
                     "num_queries": 0, "queries": [], "error": ""}
        try:
            terms = filename_terms(info["source"],
                                   strategy.get("max_terms", 3))
            queries = compiler.compile_strategy(strategy, terms)
            rec["queries"] = queries
            rec["terms"] = terms
            fused: list = []
            seen: set = set()
            latency = 0.0
            for query in queries:
                result = search(root_path, query)
                latency += float(getattr(result, "latency_s", 0.0))
                for path in getattr(result, "paths", []):
                    rel = _relpath(root_path, path)
                    if rel is not None and rel not in seen:
                        seen.add(rel)
                        fused.append(rel)
            rec["ranking"] = fused[:k] if k >= 0 else []
            rec["truncated"] = len(fused) > len(rec["ranking"])
            rec["latency_s"] = latency
            rec["num_queries"] = len(queries)
        except Exception as exc:  # defensive: record, never crash campaign
            rec["error"] = f"{type(exc).__name__}: {exc}"
        records[tid] = rec
    return records


def run_reference_baseline(
    kind: str,
    split_qrels: dict,
    corpus_texts: dict,
    k: int = 100,
) -> dict:
    """Run the stdlib BM25 / TF-IDF reference over full body text."""
    from . import reference as reference_mod

    if kind == "bm25":
        index = reference_mod.BM25Index(corpus_texts)
    elif kind == "tfidf":
        index = reference_mod.TfidfIndex(corpus_texts)
    else:
        raise ValueError(f"unknown reference kind: {kind!r}")
    records = {}
    for tid, info in split_qrels.items():
        rec: dict = {"topic_id": tid, "source": info["source"],
                     "ranking": [], "latency_s": 0.0, "cost": 0.0,
                     "num_queries": 1, "queries": [], "error": ""}
        try:
            query_text = info["source"] + "\n" + corpus_texts[info["source"]]
            started = time.monotonic()
            hits = index.search(query_text, top_k=k, exclude=info["source"])
            rec["latency_s"] = time.monotonic() - started
            rec["ranking"] = [doc for doc, _ in hits]
            rec["scores"] = {doc: score for doc, score in hits}
        except Exception as exc:
            rec["error"] = f"{type(exc).__name__}: {exc}"
        records[tid] = rec
    return records


def read_corpus_texts(corpus_root) -> dict:
    texts = {}
    root_path = Path(corpus_root)
    for path in sorted(p for p in root_path.rglob("*") if p.is_file()):
        texts[path.relative_to(root_path).as_posix()] = path.read_text(
            encoding="utf-8", errors="replace")
    return texts


def manifest_config(manifest: dict) -> evaluator.ManifestConfig:
    budgets = manifest.get("budgets", {})
    return evaluator.ManifestConfig(
        k=int(manifest.get("k", evaluator.DEFAULT_K)),
        rel_threshold=int(manifest.get("rel_threshold",
                                       evaluator.DEFAULT_REL_THRESHOLD)),
        max_queries_per_topic=int(budgets.get("max_queries_per_topic", 1)),
        query_timeout_s=float(budgets.get("query_timeout_s", 30.0)),
        max_cost_per_topic=float(budgets.get("max_cost_per_topic", 0.0)),
        required_coverage=float(manifest.get("required_coverage", 1.0)),
        expected_snapshot=str(manifest.get("expected_snapshot", "")),
        fusion=str(manifest.get("fusion",
                               evaluator.FUSION_CONCAT_DEDUP_FIRST)),
        unjudged_policy=str(manifest.get("unjudged_policy",
                                         evaluator.UNJUDGED_REPORT_ONLY)),
    )


def sealed_runs_file(out_dir) -> Path:
    return Path(out_dir) / "sealed_runs.jsonl"


def build_report_meta(campaign_manifest: dict, dev_result: dict | None,
                      test_result: dict | None, *, os_build: str,
                      sealed_runs: int) -> dict:
    """Assemble fixed-shape report metadata from manifest + results."""
    first = dev_result or test_result or {}
    engine = (first.get("metric_engine")
              or {"engine": "unknown", "version": None})
    return {
        "campaign": campaign_manifest.get("campaign"),
        "date": campaign_manifest.get("date"),
        "corpus_version": campaign_manifest.get("corpus_version"),
        "corpus_snapshot": first.get("corpus_snapshot"),
        "qrels_dev_sha256": campaign_manifest.get("qrels_dev_sha256"),
        "qrels_test_sha256": campaign_manifest.get("qrels_test_sha256"),
        "splits": campaign_manifest.get("splits"),
        "adapter": campaign_manifest.get(
            "adapter", "mdfind -onlyin CLI (reference baselines: in-process)"),
        "metric_engine": engine,
        "budgets": campaign_manifest.get("budgets"),
        "fusion": campaign_manifest.get(
            "fusion", evaluator.FUSION_CONCAT_DEDUP_FIRST),
        "unjudged_policy": campaign_manifest.get(
            "unjudged_policy", evaluator.UNJUDGED_REPORT_ONLY),
        "sealed_runs": sealed_runs,
        "baselines": campaign_manifest.get("baselines"),
        "os_build": os_build,
        "limitations": campaign_manifest.get("limitations", ""),
    }


def sealed_run_count(out_dir) -> int:
    """Number of sealed runs recorded in ``out_dir`` (0 when none)."""
    path = sealed_runs_file(out_dir)
    if not path.exists():
        return 0
    return sum(1 for line in path.read_text(encoding="utf-8"
                                            ).splitlines() if line.strip())


def check_sealed_guard(out_dir, *, allow_repeat: bool = False,
                       reason: str = "") -> int:
    """Enforce single sealed use; return the number of prior sealed runs."""
    prior = sealed_run_count(out_dir)
    if prior and not allow_repeat:
        raise SealedReuseError(
            f"sealed split already ran {prior} time(s) in {out_dir}; "
            "refusing reuse (test-set tuning 禁止). Re-run with "
            "explicit allow_repeat_test + reason, recorded in "
            "sealed_runs.jsonl.")
    if prior and not reason:
        raise SealedReuseError(
            "repeating the sealed split requires a recorded reason.")
    return prior


def record_sealed_run(out_dir, entry: dict) -> Path:
    path = sealed_runs_file(out_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return path


def run_campaign(
    *,
    campaign_manifest: dict,
    corpus_root,
    split_qrels: dict,
    split: str,
    strategy_a: dict,
    out_dir,
    search_fn=None,
    coverage_search_fn=None,
    members: dict | None = None,
    allow_repeat_test: bool = False,
    repeat_reason: str = "",
    use_ir_measures: bool | None = None,
) -> dict:
    """Run all baselines on one split and score them.

    Verifies qrels + corpus snapshot hashes against the manifest,
    measures coverage, runs ``spotlight-a`` / ``bm25`` / ``tfidf``,
    evaluates each with the frozen config, and writes ``<split>.json``
    (+ ``coverage.json``) under ``out_dir``. Pure orchestration: scoring
    itself stays inside ``evaluator``.
    """
    from . import probe as probe_mod

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    if split == "test":
        prior = check_sealed_guard(out_path, allow_repeat=allow_repeat_test,
                                   reason=repeat_reason)
    else:
        prior = 0
    manifest_key = "qrels_test_sha256" if split == "test" else "qrels_dev_sha256"
    expected_qrels = campaign_manifest.get(manifest_key, "")
    actual_qrels = qrels_hash(split_qrels)
    if expected_qrels and actual_qrels != expected_qrels:
        raise QrelsMismatchError(
            f"{split} qrels hash mismatch: manifest {expected_qrels!r} "
            f"vs actual {actual_qrels!r}")
    snapshot = corpus_snapshot(corpus_root)
    if members is not None:
        coverage = probe_mod.measure_coverage(
            corpus_root, members,
            interval_s=float(campaign_manifest.get("coverage_interval_s", 5.0)),
            timeout_s=float(campaign_manifest.get("coverage_timeout_s", 180.0)),
            search_fn=coverage_search_fn)
    else:
        coverage = {"coverage": 1.0, "converged": True,
                    "note": "coverage check skipped (no member table)"}
    (out_path / "coverage.json").write_text(
        json.dumps(coverage, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    k = int(campaign_manifest.get("k", evaluator.DEFAULT_K))
    texts = read_corpus_texts(corpus_root)
    baselines = {}
    baselines["spotlight-a"] = run_spotlight_baseline(
        split_qrels, corpus_root, strategy_a, search_fn, k)
    for kind in ("bm25", "tfidf"):
        baselines[kind] = run_reference_baseline(
            kind, split_qrels, texts, k)
    config = manifest_config(campaign_manifest)
    qrels_eval = qrels_for_evaluator(split_qrels)
    sources = sources_for_evaluator(split_qrels)
    scored = {}
    for name, records in baselines.items():
        topics = tuple(
            evaluator.TopicInput(
                topic_id=tid,
                ranking=tuple(rec["ranking"]),
                source_doc=sources[tid],
                latency_s=float(rec["latency_s"]),
                cost=float(rec["cost"]),
                num_queries=int(rec["num_queries"]),
            )
            for tid, rec in records.items()
        )
        campaign = evaluator.CampaignInput(
            topics=topics, qrels=qrels_eval,
            corpus_snapshot=snapshot["digest"],
            coverage=float(coverage.get("coverage", 0.0)))
        scored[name] = evaluator.evaluate_campaign(
            campaign, config, use_ir_measures=use_ir_measures)
    result = {
        "campaign": campaign_manifest.get("campaign"),
        "split": split,
        "k": k,
        "corpus_snapshot": snapshot["digest"],
        "corpus_file_count": snapshot["file_count"],
        "snapshot_match": (snapshot["digest"] == config.expected_snapshot),
        "qrels_sha256": actual_qrels,
        "coverage": coverage.get("coverage"),
        "coverage_converged": coverage.get("converged"),
        "metric_engine": scored["spotlight-a"]["metric_engine"],
        "baselines": baselines,
        "scores": scored,
    }
    (out_path / f"{split}.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    if split == "test":
        record_sealed_run(out_path, {
            "split": split,
            "prior_runs": prior,
            "repeat": bool(prior),
            "reason": repeat_reason or "initial frozen-baseline recording",
            "manifest": campaign_manifest.get("campaign"),
            "snapshot": snapshot["digest"],
            "qrels_sha256": actual_qrels,
        })
        result["sealed_run_number"] = prior + 1
    return result