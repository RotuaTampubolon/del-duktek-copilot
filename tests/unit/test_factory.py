"""Pengujian perakitan retriever di atas ChromaDB NYATA (persisten) dengan embedder hash.

Embedder hash hanya menguji mekanika (persistensi, dimensi, koleksi kosong, gerbang). Kualitas semantik
hanya dapat dibuktikan dengan model e5 pada indeks M3 (lihat scripts/verify_index.py).
"""

import hashlib
import json
import math
import os
import re
import subprocess
import sys

import pytest

from del_duktek_copilot.agent.factory import IndexNotReadyError, build_retriever, e5_query_prefix
from del_duktek_copilot.embedding.vector_store import PersistentVectorStore
from del_duktek_copilot.knowledge_base.hybrid_search import DenseOnlyRetriever, HybridRetriever

DIM = 64
COLLECTION = "duktek-corpus"
DOCS = [
    ("net-p001-c0001", "Prosedur penanganan gangguan jaringan internet kampus: periksa kabel, switch, dan access point.", "net", "SOP Jaringan", 1),
    ("pc-p003-c0001", "Perbaikan komputer: bila PC tidak menyala periksa kabel power, power supply, dan RAM.", "pc", "SOP Perbaikan PC", 3),
    ("bak-p002-c0001", "Prosedur backup data server dilakukan harian dan salinan disimpan di media terpisah.", "bak", "SOP Backup", 2),
]


def toy(text: str, dim: int = DIM):
    v = [0.0] * dim
    for w in re.findall(r"\w+", text.lower()):
        v[int(hashlib.md5(w.encode()).hexdigest(), 16) % dim] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def meta(d):
    return {"document_id": d[2], "document_title": d[3], "page_number": d[4], "chunk_id": d[0], "authority_status": "referensi eksternal"}


@pytest.fixture()
def built(tmp_path):
    storage = tmp_path / "chroma"
    store = PersistentVectorStore(storage, COLLECTION)
    store.upsert([d[0] for d in DOCS], [toy(d[1]) for d in DOCS], [d[1] for d in DOCS], [meta(d) for d in DOCS])
    chunks = tmp_path / "chunks.jsonl"
    chunks.write_text("\n".join(json.dumps({"text": d[1], "metadata": meta(d)}) for d in DOCS), encoding="utf-8")
    return storage, chunks


def test_index_persists_and_is_readable_from_a_fresh_python_process(built):
    """Inti umpan balik M3: indeks harus terbaca oleh proses Python yang benar-benar baru."""
    storage, _ = built
    code = (
        "import sys;from pathlib import Path;"
        "from del_duktek_copilot.embedding.vector_store import PersistentVectorStore as P;"
        "s=P(Path(sys.argv[1]),'duktek-corpus');print(s.count, s.dimension)"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    out = subprocess.run([sys.executable, "-c", code, str(storage)], capture_output=True, text=True, check=True, env=env).stdout.split()
    assert out == ["3", str(DIM)]


def test_build_retriever_hybrid_end_to_end_on_real_chroma(built):
    storage, chunks = built
    r = build_retriever(storage, chunks_path=chunks, encode=toy, min_similarity=0.2)
    assert isinstance(r, HybridRetriever)
    out = r.search("komputer tidak menyala power supply", k=2)
    assert out.accepted and out.hits[0].chunk_id == "pc-p003-c0001" and out.hits[0].page_number == 3
    assert out.hits[0].status_sumber == "referensi eksternal"


def test_build_retriever_dense_only_ablation_mode(built):
    storage, chunks = built
    assert isinstance(build_retriever(storage, chunks_path=chunks, encode=toy, hybrid=False), DenseOnlyRetriever)


def test_empty_or_wrong_collection_fails_loudly_instead_of_silently(built, tmp_path):
    _, chunks = built
    with pytest.raises(IndexNotReadyError, match="kosong atau tidak ditemukan"):
        build_retriever(tmp_path / "path-salah", chunks_path=chunks, encode=toy)
    storage, _ = built
    with pytest.raises(IndexNotReadyError, match="kosong atau tidak ditemukan"):
        build_retriever(storage, chunks_path=chunks, encode=toy, collection_name="nama-salah")


def test_dimension_mismatch_between_index_and_query_model_is_detected(built):
    storage, chunks = built
    with pytest.raises(IndexNotReadyError, match="Dimensi indeks 64 tidak sama dengan dimensi model query 32"):
        build_retriever(storage, chunks_path=chunks, encode=lambda q: toy(q, 32))


def test_e5_prefix_rule_matches_m3_benchmark():
    assert e5_query_prefix("intfloat/multilingual-e5-large", "jaringan") == "query: jaringan"
    assert e5_query_prefix("intfloat/multilingual-e5-base", "jaringan") == "query: jaringan"
    assert e5_query_prefix("sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2", "jaringan") == "jaringan"
