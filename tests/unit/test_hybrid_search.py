"""Pengujian retrieval hibrida: BM25, fusi RRF, gerbang penolakan, dan ablasi terhadap dense saja."""

import json
from types import SimpleNamespace

import pytest

from del_duktek_copilot.knowledge_base.hybrid_search import (
    DenseOnlyRetriever,
    HybridRetriever,
    LexicalIndex,
    tokenize,
)

RECORDS = [
    {"chunk_id": "net-p001-c0001", "text": "Prosedur penanganan gangguan jaringan internet kampus: periksa kabel, switch, dan access point.",
     "metadata": {"document_id": "net", "document_title": "SOP Jaringan", "page_number": 1, "authority_status": "referensi eksternal"}},
    {"chunk_id": "pc-p001-c0001", "text": "Perbaikan komputer: bila PC tidak menyala periksa kabel power, power supply, dan RAM.",
     "metadata": {"document_id": "pc", "document_title": "SOP Perbaikan PC", "page_number": 1, "authority_status": "referensi eksternal"}},
    {"chunk_id": "bak-p002-c0001", "text": "Prosedur backup data server dilakukan harian dan salinan disimpan di media terpisah.",
     "metadata": {"document_id": "bak", "document_title": "SOP Backup", "page_number": 2, "authority_status": "referensi eksternal"}},
]


class FakeDense:
    """Dense palsu: mengembalikan urutan dan similarity yang ditentukan test (menguji logika fusi/gerbang)."""

    def __init__(self, ranking):
        self.ranking = ranking  # list[(chunk_id, similarity)]

    def search(self, query, *, top_k=5):
        by_id = {r["chunk_id"]: r for r in RECORDS}
        out = []
        for rank, (cid, sim) in enumerate(self.ranking[:top_k], 1):
            r = by_id[cid]
            out.append(SimpleNamespace(rank=rank, chunk_id=cid, text=r["text"], metadata=r["metadata"], distance=1 - sim, similarity=sim))
        return out


@pytest.fixture()
def lex():
    return LexicalIndex(RECORDS)


def test_tokenize_drops_stopwords_and_short_tokens():
    assert tokenize("Bagaimana PC dan jaringan di kampus?") == ["jaringan", "kampus"]


def test_bm25_ranks_matching_chunk_first_and_ignores_unknown_terms(lex):
    top = lex.top("komputer tidak menyala power supply", 3)
    assert lex.records[top[0][0]]["chunk_id"] == "pc-p001-c0001"
    assert lex.top("resep rendang bumbu masakan", 3) == []


def test_lexical_index_from_jsonl_validates(tmp_path):
    good = tmp_path / "c.jsonl"
    good.write_text("\n".join(json.dumps({"text": r["text"], "metadata": {**r["metadata"], "chunk_id": r["chunk_id"]}}) for r in RECORDS), encoding="utf-8")
    assert len(LexicalIndex.from_jsonl(good).records) == 3
    bad = tmp_path / "b.jsonl"
    bad.write_text('{"text": "x"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="invalid chunk record"):
        LexicalIndex.from_jsonl(bad)


def test_hybrid_recovers_chunk_that_dense_ranked_too_low(lex):
    """Meniru q02 M3: dense menaruh SOP PC di luar top-k, BM25 menemukannya; fusi mengangkatnya."""
    dense = FakeDense([("net-p001-c0001", 0.85), ("bak-p002-c0001", 0.84), ("pc-p001-c0001", 0.83)])
    dense_only = DenseOnlyRetriever(dense).search("komputer tidak menyala power supply", k=2)
    assert "pc-p001-c0001" not in [h.chunk_id for h in dense_only.hits]
    hybrid = HybridRetriever(dense, lex).search("komputer tidak menyala power supply", k=2)
    assert hybrid.accepted and hybrid.hits[0].chunk_id == "pc-p001-c0001"


def test_gate_rejects_when_dense_is_below_threshold(lex):
    out = HybridRetriever(FakeDense([("net-p001-c0001", 0.80)]), lex).search("gangguan jaringan kampus")
    assert not out.accepted and out.hits == [] and "ambang" in out.reason


def test_gate_rejects_ood_query_with_high_dense_but_zero_lexical_overlap(lex):
    """Meniru 'resep rendang' M3: similarity 0,8234 lolos ambang dense, tetapi tidak berbagi istilah dengan korpus."""
    dense = FakeDense([("bak-p002-c0001", 0.8234)])
    assert DenseOnlyRetriever(dense, min_similarity=0.8171).search("resep rendang bumbu masakan").accepted is True       # kelemahan M3
    out = HybridRetriever(dense, lex, min_similarity=0.8171).search("resep rendang bumbu masakan")
    assert not out.accepted and out.lexical_max == 0.0 and "BM25" in out.reason


def test_lexical_only_hit_has_no_dense_similarity_but_keeps_provenance(lex):
    dense = FakeDense([("net-p001-c0001", 0.86)])
    out = HybridRetriever(dense, lex).search("komputer tidak menyala power supply", k=3)
    pc = next(h for h in out.hits if h.chunk_id == "pc-p001-c0001")
    assert pc.similarity is None and pc.lexical_score > 0 and pc.document_title == "SOP Perbaikan PC" and pc.page_number == 1


def test_search_validates_k_and_pool(lex):
    with pytest.raises(ValueError):
        HybridRetriever(FakeDense([]), lex).search("jaringan kampus", k=0)
    with pytest.raises(ValueError):
        HybridRetriever(FakeDense([]), lex, pool=0)
    with pytest.raises(ValueError):
        LexicalIndex([])
