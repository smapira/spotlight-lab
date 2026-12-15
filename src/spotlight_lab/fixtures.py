"""Deterministic synthetic fixture generation (T1-01).

Every fixture file carries a unique coverage token (``slcovNNN``) in its
body so indexing coverage can be verified independently of Spotlight:
the expected membership table is derived from this spec, never from
search results.

Regeneration with the same seed yields byte-identical files (fixed
filler pool, fixed mtimes via ``os.utime``). One seed only; the default
is :data:`FIXTURE_SEED`.

Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
from dataclasses import dataclass, field
from pathlib import Path

FIXTURE_SEED = 20261216
CORPUS_DIRNAME = "corpus"
MEMBERS_FILENAME = "probe_corpus_members.json"

# Fixed mtimes (UTC epoch) so regeneration is byte/mtime-identical.
MTIME_DEFAULT = 1797379200  # 2026-12-16 00:00:00 UTC
MTIME_OLD = 1577836800  # 2020-01-01 00:00:00 UTC

FILLER_SENTENCES = (
    "This is a generic filler sentence for the Spotlight Lab probe corpus. ",
    "The quick brown fox jumps over the lazy dog near the river bank. ",
    "Pack my box with five dozen liquor jugs for the winter store. ",
    "How vexingly quick daft zebras jump across the meadow. ",
    "Bright vixens jump; dozy fowl quack beside the old mill. ",
    "Sphinx of black quartz, judge my vow at dawn. ",
)


@dataclass
class FileSpec:
    relpath: str
    group: str
    purpose: str
    body: str
    filename_tokens: list[str] = field(default_factory=list)
    body_tokens: list[str] = field(default_factory=list)
    coverage_token: str = ""
    mtime: int = MTIME_DEFAULT


def _filler(rng: random.Random, sentences: int) -> str:
    return "".join(rng.choice(FILLER_SENTENCES) for _ in range(sentences))


def _cov(n: int) -> str:
    return f"slcov{n:03d}"


def build_spec(seed: int = FIXTURE_SEED) -> list[FileSpec]:
    """Build the full deterministic fixture spec for ``seed``."""
    rng = random.Random(seed)
    specs: list[FileSpec] = []

    def add(relpath, group, purpose, body, filename_tokens=(),
            body_tokens=(), n=0, mtime=MTIME_DEFAULT):
        token = _cov(n)
        full_body = body if token in body else f"{body.rstrip()} {token}\n"
        specs.append(FileSpec(
            relpath=relpath, group=group, purpose=purpose, body=full_body,
            filename_tokens=list(filename_tokens),
            body_tokens=list(body_tokens) + [token],
            coverage_token=token, mtime=mtime,
        ))

    f = _filler
    # --- attribute availability (T1-02) ---
    add("attrfn-labinvoice-042.txt", "attr",
        "filename 既知語 labinvoice-042。本文には含めない (filename 分離)",
        f(rng, 4), filename_tokens=["labinvoice-042"], n=1)
    add("generic-body-01.txt", "attr",
        "本文既知語 SpotlightLabProbe / quixotic-bridge-13 (text 分離)",
        "SpotlightLabProbe quixotic-bridge-13 " + f(rng, 3),
        body_tokens=["SpotlightLabProbe", "quixotic-bridge-13"], n=2)
    add("generic-body-02.txt", "attr",
        "title/keywords 負例対照 (素通し・否定観測用)",
        f(rng, 4), n=3)
    add("kind-check.txt", "attr",
        "kMDItemKind 観測用", f(rng, 3), n=4)
    # --- match semantics (T1-03) ---
    add("paris.txt", "match", "完全一致・部分一致の基準 (小文字 paris)",
        "paris " + f(rng, 2), body_tokens=["paris"], n=5)
    add("Paris-guide.txt", "match", "大文字 Paris (修飾子 [c] 対照)",
        "Paris " + f(rng, 2), filename_tokens=["Paris-guide"],
        body_tokens=["Paris"], n=6)
    add("paris-france.txt", "match", "複合語 paris-france (境界観測)",
        "paris-france " + f(rng, 2), filename_tokens=["paris-france"],
        body_tokens=["paris-france"], n=7)
    add("comparison.txt", "match", "comparison (内部に paris を含む語)",
        "comparison " + f(rng, 2), body_tokens=["comparison"], n=8)
    add("cat.txt", "match", "単一文字 wildcard 対照 c?t (cat)",
        "cat " + f(rng, 2), body_tokens=["cat"], n=9)
    add("cut.txt", "match", "単一文字 wildcard 対照 c?t (cut)",
        "cut " + f(rng, 2), body_tokens=["cut"], n=10)
    add("cart.txt", "match", "単一文字 wildcard 対照 c?t (cart, 否定例)",
        "cart " + f(rng, 2), body_tokens=["cart"], n=11)
    add("cafe.txt", "match", "diacritic 対照 (café / 修飾子 [d])",
        "café visit " + f(rng, 2), body_tokens=["café"], n=12)
    add("quotetest.txt", "match", "特殊文字 escaping 対照 (引用符)",
        'He said "hello" loudly. ' + f(rng, 2),
        body_tokens=['said "hello"'], n=13)
    # --- boolean orthogonal author x kind (T1-04) ---
    add("bool-01.txt", "bool", "author-aoi × kind-alpha", "author-aoi kind-alpha " + f(rng, 2),
        body_tokens=["author-aoi", "kind-alpha"], n=14)
    add("bool-02.txt", "bool", "author-aoi × kind-beta", "author-aoi kind-beta " + f(rng, 2),
        body_tokens=["author-aoi", "kind-beta"], n=15)
    add("bool-03.txt", "bool", "author-ren × kind-alpha", "author-ren kind-alpha " + f(rng, 2),
        body_tokens=["author-ren", "kind-alpha"], n=16)
    add("bool-04.txt", "bool", "author-ren × kind-beta", "author-ren kind-beta " + f(rng, 2),
        body_tokens=["author-ren", "kind-beta"], n=17)
    add("bool-05.txt", "bool", "author のみ (AND 絞り込み対照)", "author-aoi " + f(rng, 3),
        body_tokens=["author-aoi"], n=18)
    add("bool-06.txt", "bool", "kind のみ (AND 絞り込み対照)", "kind-alpha " + f(rng, 3),
        body_tokens=["kind-alpha"], n=19)
    add("bool-07.txt", "bool", "どちらも含まない (AND 空結果対照)", f(rng, 4), n=20)
    # --- text / context (T1-05) ---
    add("freq-once.txt", "text", "語頻度 1 回 (freqtoken-dense-21)",
        "freqtoken-dense-21 " + f(rng, 3),
        body_tokens=["freqtoken-dense-21"], n=21)
    add("freq-dense.txt", "text", "語頻度 20 回 (freqtoken-dense-21)",
        ("freqtoken-dense-21 " * 20) + f(rng, 2),
        body_tokens=["freqtoken-dense-21"], n=22)
    add("short-doc.txt", "text", "短文書 (lentoken-shared-33)",
        "lentoken-shared-33 short.\n",
        body_tokens=["lentoken-shared-33"], n=23)
    add("long-doc.txt", "text", "長文書 (lentoken-shared-33 を 1 回)",
        f(rng, 120) + "lentoken-shared-33 " + f(rng, 20),
        body_tokens=["lentoken-shared-33"], n=24)
    add("rare-word.txt", "text", "希少語 (hapax-rareword-55, 全 corpus で 1 回)",
        "hapax-rareword-55 " + f(rng, 3),
        body_tokens=["hapax-rareword-55"], n=25)
    add("place-start.txt", "text", "配置: 文頭 (edgetoken-place-77)",
        "edgetoken-place-77 " + f(rng, 4),
        body_tokens=["edgetoken-place-77"], n=26)
    add("place-end.txt", "text", "配置: 文末 (edgetoken-place-77)",
        f(rng, 4).rstrip() + " edgetoken-place-77\n",
        body_tokens=["edgetoken-place-77"], n=27)
    add("old-doc.txt", "text", "timestamp: 旧 (2020-01-01)",
        "timetoken-stamp-88 " + f(rng, 3),
        body_tokens=["timetoken-stamp-88"], n=28, mtime=MTIME_OLD)
    add("new-doc.txt", "text", "timestamp: 新 (既定 mtime)",
        "timetoken-stamp-88 " + f(rng, 3),
        body_tokens=["timetoken-stamp-88"], n=29)
    add("format-note.md", "text", "形式: Markdown (formattoken-mixed-91)",
        "# Note\n\nformattoken-mixed-91 in markdown.\n",
        body_tokens=["formattoken-mixed-91"], n=30)
    add("format-note.txt", "text", "形式: plain text (formattoken-mixed-91)",
        "formattoken-mixed-91 in plain text. " + f(rng, 2),
        body_tokens=["formattoken-mixed-91"], n=31)
    add("english-invoice.txt", "text", "言語: 英語 invoice 文書",
        "Invoice number EN-0707 for consulting services rendered. " + f(rng, 2),
        body_tokens=["Invoice", "EN-0707"], n=32)
    add("japanese-seikyu.txt", "text", "言語: 日本語 請求書文書",
        "請求書番号 JP-0707 コンサルティング費用のご請求です。" + f(rng, 1),
        body_tokens=["請求書番号", "JP-0707"], n=33)
    # --- Japanese minimal pair (T1-01 受け入れ + T1-05 RQ4 の種) ---
    add("seikyu-lab-請求書-07.txt", "ja", "日本語最小: filename 既知語「請求書」",
        "請求書番号JP-0707 の納品書確認用文書です。" + f(rng, 2),
        filename_tokens=["請求書", "seikyu-lab-請求書-07"],
        body_tokens=["請求書番号JP-0707", "納品書確認"], n=34)
    add("english-lab-invoice-07.txt", "ja", "日本語最小の英語対照 (invoice)",
        "Invoice number EN-0707 confirmation document. " + f(rng, 2),
        filename_tokens=["english-lab-invoice-07"],
        body_tokens=["EN-0707"], n=35)
    return specs


def spec_digest(specs: list[FileSpec]) -> str:
    h = hashlib.sha256()
    for spec in sorted(specs, key=lambda s: s.relpath):
        h.update(spec.relpath.encode("utf-8"))
        h.update(b"\0")
        h.update(spec.body.encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()[:16]


def write_corpus(root: str | Path, seed: int = FIXTURE_SEED) -> dict:
    """Write fixture files under ``root``; return the member table dict.

    ``root`` is created if missing. Existing fixture files are overwritten
    deterministically; unrelated files are left untouched.
    """
    root_path = Path(root)
    root_path.mkdir(parents=True, exist_ok=True)
    specs = build_spec(seed)
    files = []
    for spec in specs:
        target = root_path / spec.relpath
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(spec.body, encoding="utf-8")
        os.utime(target, (spec.mtime, spec.mtime))
        files.append({
            "relpath": spec.relpath,
            "group": spec.group,
            "purpose": spec.purpose,
            "filename_tokens": spec.filename_tokens,
            "body_tokens": spec.body_tokens,
            "coverage_token": spec.coverage_token,
            "sha256": hashlib.sha256(spec.body.encode("utf-8")).hexdigest(),
            "bytes": len(spec.body.encode("utf-8")),
        })
    members = {
        "seed": seed,
        "spec_digest": spec_digest(specs),
        "file_count": len(files),
        "files": files,
    }
    return members


def write_members_table(members: dict, path: str | Path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(members, indent=2, ensure_ascii=False) + "\n",
                   encoding="utf-8")
    return out


def load_members_table(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))
