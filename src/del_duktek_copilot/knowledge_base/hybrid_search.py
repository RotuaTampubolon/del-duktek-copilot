"""Retrieval hibrida (dense + leksikal) dengan gerbang penolakan untuk agen Milestone 4.

Latar belakang (hasil terukur Milestone 3, ``docs/semantic-retrieval-benchmark.md``):
- query PC ("komputer tidak menyala") gagal menemukan ``sop-it-perbaikan-pc`` pada top-5 dense;
- query OOD "resep rendang" memiliki similarity 0,8234 sehingga lolos ambang 0,8171.

Rancangan:
1. Dense  : ``SemanticRetriever`` (ChromaDB cosine, similarity = 1 - distance), kolam kandidat ``pool``.
2. Leksikal: BM25 Okapi atas teks chunk yang sama (``corpus_chunks.jsonl``), tanpa dependency tambahan.
3. Fusi   : Reciprocal Rank Fusion (RRF, k=60) atas peringkat dense dan leksikal.
4. Gerbang: query DITERIMA hanya bila ``similarity dense teratas >= min_similarity`` DAN
            ``skor BM25 tertinggi > min_lexical`` (minimal satu istilah isi query muncul di korpus).
            Selain itu agen wajib menolak. Gerbang dense menyaring query jauh dari domain; gerbang
            leksikal menyaring query yang dekat secara vektor tetapi tidak berbagi istilah apa pun.

Batas validitas (terukur, lihat ``docs/m4/temuan-audit.md``):
- Fusi BM25 + dense menaikkan RECALL (menutup kegagalan q02), karena BM25 menemukan SOP PC yang dense lewatkan.
- Gerbang leksikal ``skor > 0`` HANYA menolak query yang tidak berbagi istilah apa pun dengan korpus
  (kasus "resep rendang"). Pada 6 query OOD tambahan (draf), seluruhnya memiliki skor BM25 > 0 karena
  kata umum ("cara", "prosedur", "data"), sehingga gerbang ini TIDAK cukup sebagai pertahanan OOD.
  Pertahanan berlapis yang sesungguhnya: ambang dense -> penilaian relevansi oleh LLM (aturan grounding) ->
  verifikasi sitasi. Ketiganya diuji pada skenario S4, S5, S15.
- Parameter gerbang harus dikalibrasi ulang pada set query lebih besar yang TERPISAH dari set uji, dan pada
  model embedding yang benar-benar dipakai untuk indexing.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Protocol

DEFAULT_MIN_SIMILARITY = 0.8323  # kalibrasi M4 untuk intfloat/multilingual-e5-base (e5-large memakai 0.8171, lihat M3)
DEFAULT_MIN_LEXICAL = 0.0
RRF_K = 60

_STOPWORDS = frozenset(
    "dan yang di ke dari untuk pada dengan atau tidak perlu bagaimana apa adalah itu ini dalam sebagai "
    "oleh akan dapat ada saya kami kita anda mau ingin tolong mohon bisa agar karena sudah belum juga "
    "besok hari langkah".split()
)
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    """Tokenisasi sederhana: huruf kecil, alfanumerik, buang stopword dan token <= 2 karakter."""
    return [t for t in _TOKEN_RE.findall(text.lower()) if len(t) > 2 and t not in _STOPWORDS]


@dataclass(frozen=True)
class Chunk:
    """Potongan dokumen beserta provenance penuh untuk sitasi."""

    chunk_id: str
    document_id: str
    document_title: str
    page_number: Optional[int]
    text: str
    similarity: Optional[float]  # cosine dense; None bila chunk hanya ditemukan jalur leksikal
    lexical_score: Optional[float] = None
    status_sumber: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SearchOutcome:
    """Hasil satu pencarian beserta keputusan gerbang (agar penolakan dapat diaudit)."""

    hits: list[Chunk]
    accepted: bool
    top_similarity: float
    lexical_max: Optional[float]
    reason: str


class Retriever(Protocol):
    def search(self, query: str, k: int = 4) -> SearchOutcome: ...


class LexicalIndex:
    """BM25 Okapi dalam memori atas chunk korpus."""

    def __init__(self, records: Sequence[dict[str, Any]], *, k1: float = 1.5, b: float = 0.75) -> None:
        if not records:
            raise ValueError("records must be non-empty")
        self.records = list(records)
        self._k1, self._b = k1, b
        self._tfs = [Counter(tokenize(r["text"])) for r in self.records]
        self._lens = [sum(tf.values()) for tf in self._tfs]
        self._avg = (sum(self._lens) / len(self._lens)) or 1.0
        df: Counter[str] = Counter()
        for tf in self._tfs:
            df.update(tf.keys())
        n = len(self.records)
        self._idf = {t: math.log(1 + (n - d + 0.5) / (d + 0.5)) for t, d in df.items()}

    @classmethod
    def from_jsonl(cls, path: Path) -> "LexicalIndex":
        records: list[dict[str, Any]] = []
        with Path(path).open(encoding="utf-8") as handle:
            for number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                    chunk_id = record["metadata"]["chunk_id"]
                except (json.JSONDecodeError, KeyError, TypeError) as error:
                    raise ValueError(f"{path}:{number}: invalid chunk record") from error
                records.append({"chunk_id": chunk_id, "text": record["text"], "metadata": record["metadata"]})
        return cls(records)

    def scores(self, query: str) -> list[float]:
        terms = [t for t in set(tokenize(query)) if t in self._idf]
        out = []
        for tf, length in zip(self._tfs, self._lens):
            score = 0.0
            for term in terms:
                f = tf.get(term, 0)
                if f:
                    norm = f + self._k1 * (1 - self._b + self._b * length / self._avg)
                    score += self._idf[term] * f * (self._k1 + 1) / norm
            out.append(score)
        return out

    def top(self, query: str, n: int) -> list[tuple[int, float]]:
        """Indeks record dan skor, hanya yang skornya > 0, terurut menurun."""
        scored = [(i, s) for i, s in enumerate(self.scores(query)) if s > 0]
        scored.sort(key=lambda p: (-p[1], p[0]))
        return scored[:n]


def _chunk_from_meta(chunk_id: str, text: str, meta: dict[str, Any], sim: Optional[float], lex: Optional[float]) -> Chunk:
    page = meta.get("page_number")
    return Chunk(
        chunk_id=chunk_id,
        document_id=str(meta.get("document_id", "")),
        document_title=str(meta.get("document_title") or meta.get("source_file") or meta.get("document_id", "")),
        page_number=page if isinstance(page, int) else None,
        text=text,
        similarity=sim,
        lexical_score=lex,
        status_sumber=str(meta.get("authority_status") or meta.get("source_status") or ""),
        extra={k: v for k, v in meta.items() if k not in {"document_id", "document_title", "page_number"}},
    )


class DenseOnlyRetriever:
    """Pembanding (ablasi): hanya dense + ambang similarity, seperti desain M3."""

    def __init__(self, dense: Any, *, min_similarity: float = DEFAULT_MIN_SIMILARITY) -> None:
        self._dense, self.min_similarity = dense, min_similarity

    def search(self, query: str, k: int = 4) -> SearchOutcome:
        results = self._dense.search(query, top_k=k)
        top = max((r.similarity for r in results), default=0.0)
        hits = [_chunk_from_meta(r.chunk_id, r.text, r.metadata, r.similarity, None) for r in results]
        if top < self.min_similarity:
            return SearchOutcome([], False, top, None, f"similarity dense teratas {top:.4f} < ambang {self.min_similarity}")
        return SearchOutcome(hits, True, top, None, "lolos ambang dense")


class HybridRetriever:
    """Dense + BM25 + RRF dengan gerbang penolakan dua syarat."""

    def __init__(
        self,
        dense: Any,
        lexical: LexicalIndex,
        *,
        min_similarity: float = DEFAULT_MIN_SIMILARITY,
        min_lexical: float = DEFAULT_MIN_LEXICAL,
        pool: int = 20,
    ) -> None:
        if pool < 1:
            raise ValueError("pool must be positive")
        self._dense, self._lex = dense, lexical
        self.min_similarity, self.min_lexical, self._pool = min_similarity, min_lexical, pool
        self._by_id = {r["chunk_id"]: i for i, r in enumerate(lexical.records)}

    def search(self, query: str, k: int = 4) -> SearchOutcome:
        if not isinstance(k, int) or isinstance(k, bool) or k < 1:
            raise ValueError("k must be a positive integer")
        pool = max(self._pool, k)
        dense = self._dense.search(query, top_k=pool)
        lex = self._lex.top(query, pool)
        top_sim = max((r.similarity for r in dense), default=0.0)
        lex_max = lex[0][1] if lex else 0.0

        reasons = []
        if top_sim < self.min_similarity:
            reasons.append(f"similarity dense teratas {top_sim:.4f} < ambang {self.min_similarity}")
        if lex_max <= self.min_lexical:
            reasons.append(f"skor BM25 tertinggi {lex_max:.2f} <= {self.min_lexical} (tidak ada istilah query di korpus)")
        if reasons:
            return SearchOutcome([], False, top_sim, lex_max, "; ".join(reasons))

        sims = {r.chunk_id: r for r in dense}
        lex_scores = {self._lex.records[i]["chunk_id"]: s for i, s in lex}
        fused: dict[str, float] = {}
        for rank, r in enumerate(dense, 1):
            fused[r.chunk_id] = fused.get(r.chunk_id, 0.0) + 1.0 / (RRF_K + rank)
        for rank, (i, _) in enumerate(lex, 1):
            cid = self._lex.records[i]["chunk_id"]
            fused[cid] = fused.get(cid, 0.0) + 1.0 / (RRF_K + rank)
        order = sorted(fused, key=lambda c: (-fused[c], c))[:k]

        hits: list[Chunk] = []
        for cid in order:
            if cid in sims:
                r = sims[cid]
                hits.append(_chunk_from_meta(cid, r.text, r.metadata, r.similarity, lex_scores.get(cid)))
            else:
                rec = self._lex.records[self._by_id[cid]]
                hits.append(_chunk_from_meta(cid, rec["text"], rec["metadata"], None, lex_scores.get(cid)))
        return SearchOutcome(hits, True, top_sim, lex_max, "lolos gerbang dense dan leksikal")
