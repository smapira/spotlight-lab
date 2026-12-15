"""Lightweight reference retrievers (T2-03, evaluation E3).

Pure-standard-library BM25 and TF-IDF/cosine reference implementations used
as *external* baselines on the same topics/qrels and the same metrics as
the Spotlight baseline.

Why stdlib instead of PyTerrier or scikit-learn: Java is unavailable on
this machine (``spotlight-lab doctor`` reports ``java: unavailable``), so
the Terrier index path cannot run here; adding scikit-learn to the eval
extra for a ~60-document corpus would trade a heavy binary dependency for
no methodological gain. These transparent implementations are
deterministic, auditable, dependency-free, and documented with their exact
formulas below. They are reference points, not claims that Spotlight
should match them: information availability (full body text vs Spotlight
index), indexing, and computation all differ (README §7 / evaluation E3),
and every report must carry that caveat.

Formulas (fixed, recorded in campaign manifests):

- Tokenization: lowercase; ASCII runs ``[a-z0-9]+``; each CJK
  (hiragana/katakana/CJK-unified) run contributes character unigrams and
  adjacent bigrams. Deterministic; no stemming, no stopwords.
- BM25: ``score = Σ idf(t) * tf*(k1+1)/(tf*+k1*(1-b+b*dl/avgdl))`` with
  ``k1=1.2``, ``b=0.75``, ``idf(t)=log(((N-df+0.5)/(df+0.5))+1)`` over the
  query's unique tokens (``tf*`` = query-term frequency in the doc).
  Ties break by doc id ascending.
- TF-IDF: ``tf=log(1+count)``, ``idf=log(1+N/df)``, cosine over the
  shared vocabulary. Ties break by doc id ascending.

Standard library only.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

BM25_K1 = 1.2
BM25_B = 0.75

_ASCII_TOKEN = re.compile(r"[a-z0-9]+")
_CJK_RUN = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]+")
_SPLIT = re.compile(r"[a-z0-9]+|[\u3040-\u30ff\u4e00-\u9fff]+")


def tokenize(text: str) -> list[str]:
    """Deterministic tokenizer (ASCII words + CJK unigrams/bigrams)."""
    out: list[str] = []
    for piece in _SPLIT.findall((text or "").lower()):
        if _ASCII_TOKEN.fullmatch(piece):
            out.append(piece)
        else:
            chars = list(piece)
            out.extend(chars)
            out.extend(a + b for a, b in zip(chars, chars[1:]))
    return out


@dataclass
class _CorpusStats:
    doc_tokens: dict = field(default_factory=dict)  # doc_id -> list[str]
    doc_len: dict = field(default_factory=dict)  # doc_id -> int
    doc_freq: dict = field(default_factory=dict)  # term -> doc count
    avgdl: float = 0.0
    n_docs: int = 0


def _build_stats(docs: dict) -> _CorpusStats:
    stats = _CorpusStats()
    for doc_id in sorted(docs):
        toks = tokenize(docs[doc_id])
        stats.doc_tokens[doc_id] = toks
        stats.doc_len[doc_id] = len(toks)
        for term in set(toks):
            stats.doc_freq[term] = stats.doc_freq.get(term, 0) + 1
    stats.n_docs = len(stats.doc_tokens)
    if stats.n_docs:
        stats.avgdl = sum(stats.doc_len.values()) / stats.n_docs
    return stats


def _bm25_idf(n_docs: int, doc_freq: int) -> float:
    return math.log(((n_docs - doc_freq + 0.5) / (doc_freq + 0.5)) + 1.0)


class BM25Index:
    """Deterministic Okapi BM25 over an in-memory corpus."""

    name = "bm25-stdlib"

    def __init__(self, docs: dict, k1: float = BM25_K1, b: float = BM25_B):
        if not docs:
            raise ValueError("BM25Index 需要空でない corpus")
        self.k1 = k1
        self.b = b
        self._stats = _build_stats(dict(docs))

    def search(self, query_text: str, top_k: int = 100,
               exclude: str | None = None) -> list:
        """Return [(doc_id, score)] sorted by score desc, doc id asc."""
        stats = self._stats
        qterms = tokenize(query_text)
        if not qterms:
            return []
        scores: dict = {}
        for doc_id, toks in stats.doc_tokens.items():
            if doc_id == exclude:
                continue
            if not toks:
                continue
            counts: dict = {}
            for t in toks:
                counts[t] = counts.get(t, 0) + 1
            total = 0.0
            dl = stats.doc_len[doc_id]
            norm = (1.0 - self.b + self.b * dl / stats.avgdl) if stats.avgdl else 1.0
            for term in set(qterms):
                tf = counts.get(term, 0)
                if not tf:
                    continue
                idf = _bm25_idf(stats.n_docs, stats.doc_freq.get(term, 0))
                total += idf * tf * (self.k1 + 1.0) / (
                    tf + self.k1 * norm)
            scores[doc_id] = total
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
        return ranked[:top_k] if top_k >= 0 else []


class TfidfIndex:
    """Deterministic TF-IDF cosine over an in-memory corpus."""

    name = "tfidf-stdlib"

    def __init__(self, docs: dict):
        if not docs:
            raise ValueError("TfidfIndex 需要空でない corpus")
        self._stats = _build_stats(dict(docs))
        self._idf: dict = {}
        for term, df in self._stats.doc_freq.items():
            self._idf[term] = math.log(1.0 + self._stats.n_docs / df)
        self._doc_vecs: dict = {}
        for doc_id, toks in self._stats.doc_tokens.items():
            counts: dict = {}
            for t in toks:
                counts[t] = counts.get(t, 0) + 1
            vec = {t: math.log(1.0 + c) * self._idf[t]
                   for t, c in counts.items()}
            norm = math.sqrt(sum(v * v for v in vec.values()))
            self._doc_vecs[doc_id] = (vec, norm)

    def search(self, query_text: str, top_k: int = 100,
               exclude: str | None = None) -> list:
        """Return [(doc_id, cosine)] sorted desc, doc id asc."""
        qterms = tokenize(query_text)
        if not qterms:
            return []
        counts: dict = {}
        for t in qterms:
            if t in self._idf:
                counts[t] = counts.get(t, 0) + 1
        if not counts:
            # Query shares no vocabulary: all zeros, deterministic id order.
            ids = sorted(d for d in self._stats.doc_tokens if d != exclude)
            return [(d, 0.0) for d in ids[:top_k]] if top_k >= 0 else []
        qvec = {t: math.log(1.0 + c) * self._idf[t]
                for t, c in counts.items()}
        qnorm = math.sqrt(sum(v * v for v in qvec.values()))
        scored = []
        for doc_id, (vec, dnorm) in self._doc_vecs.items():
            if doc_id == exclude:
                continue
            dot = sum(qvec[t] * vec.get(t, 0.0) for t in qvec)
            cos = (dot / (qnorm * dnorm)) if qnorm and dnorm else 0.0
            scored.append((doc_id, cos))
        scored.sort(key=lambda kv: (-kv[1], kv[0]))
        return scored[:top_k] if top_k >= 0 else []