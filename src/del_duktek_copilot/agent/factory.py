"""Perakitan retriever produksi dari indeks ChromaDB persisten Milestone 3.

Fungsi ``build_retriever`` sengaja gagal KERAS (bukan diam-diam) pada dua jebakan yang ditemukan saat
audit repositori M3:
1. ``PersistentVectorStore`` memakai ``get_or_create_collection``: path atau nama koleksi yang salah
   menghasilkan koleksi KOSONG tanpa galat, sehingga indexing tampak "tidak tersimpan".
2. ``index_corpus`` memakai e5-base (768-d) sedangkan benchmark M3 memakai e5-large (1024-d); query
   dengan model yang berbeda dari model indexing tidak bermakna (atau ditolak ChromaDB).
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Sequence

from ..embedding.vector_store import PersistentVectorStore
from ..knowledge_base.hybrid_search import (
    DEFAULT_MIN_LEXICAL,
    DEFAULT_MIN_SIMILARITY,
    DenseOnlyRetriever,
    HybridRetriever,
    LexicalIndex,
)
from ..knowledge_base.semantic_search import SemanticRetriever


class IndexNotReadyError(RuntimeError):
    """Indeks ChromaDB kosong atau tidak cocok dengan model embedding yang diminta."""


def e5_query_prefix(model_name: str, query: str) -> str:
    """Aturan prefix yang sama dengan ``semantic_search.from_embedding_pipeline`` dan benchmark M3."""
    return f"query: {query}" if model_name.startswith("intfloat/multilingual-e5") else query


def check_index(store: PersistentVectorStore, probe_dimension: int, *, storage_path: Path, collection: str) -> None:
    if store.count == 0:
        raise IndexNotReadyError(
            f"Koleksi '{collection}' di {storage_path} kosong atau tidak ditemukan. "
            "Jalankan indexing terlebih dahulu dan pastikan path serta nama koleksi benar."
        )
    stored = store.dimension
    if stored is not None and stored != probe_dimension:
        raise IndexNotReadyError(
            f"Dimensi indeks {stored} tidak sama dengan dimensi model query {probe_dimension}. "
            "Model embedding untuk query harus sama dengan model yang dipakai saat indexing."
        )


def make_query_encoder(model_name: str, device: str | None = None) -> Callable[[str], Sequence[float]]:
    """Muat model sekali dan kembalikan fungsi encode query (dipakai bersama oleh beberapa retriever)."""
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as error:
        raise RuntimeError("sentence-transformers diperlukan untuk meng-encode query") from error
    model = SentenceTransformer(model_name, **({} if device is None else {"device": device}))

    def encode(query: str) -> Sequence[float]:
        vec = model.encode([e5_query_prefix(model_name, query)], normalize_embeddings=True,
                           convert_to_numpy=True, show_progress_bar=False)[0]
        return vec.tolist()

    return encode


def build_retriever(
    storage_path: Path,
    *,
    chunks_path: Path,
    model_name: str = "intfloat/multilingual-e5-large",
    collection_name: str = "duktek-corpus",
    device: str | None = None,
    min_similarity: float = DEFAULT_MIN_SIMILARITY,
    min_lexical: float = DEFAULT_MIN_LEXICAL,
    hybrid: bool = True,
    encode: Callable[[str], Sequence[float]] | None = None,
) -> HybridRetriever | DenseOnlyRetriever:
    """Rakit retriever. ``encode`` dapat disuplai (pengujian, atau berbagi model antar-retriever)."""
    encode = encode or make_query_encoder(model_name, device)
    store = PersistentVectorStore(storage_path, collection_name)
    check_index(store, len(encode("probe dimensi")), storage_path=Path(storage_path), collection=collection_name)
    dense = SemanticRetriever(store, encode)
    if not hybrid:
        return DenseOnlyRetriever(dense, min_similarity=min_similarity)
    return HybridRetriever(dense, LexicalIndex.from_jsonl(chunks_path), min_similarity=min_similarity, min_lexical=min_lexical)
