"""Bukti indeks ChromaDB persisten (menjawab umpan balik M3: indexing/persistensi belum terbukti).

Skrip membuka indeks di PROSES PYTHON BARU, memeriksa jumlah chunk, keunikan dan format ID, kelengkapan metadata,
lalu menjalankan query contoh. Simpan keluarannya sebagai bukti:
    uv run python scripts/verify_index.py --persist-dir results/chroma-e5-base --collection duktek-corpus --expected-count 114 --embed-model intfloat/multilingual-e5-base | tee docs/m4/transcripts/verifikasi_indeks_1_sebelum_restart.txt
Jalankan dua kali (sebelum dan sesudah restart terminal/komputer) untuk menunjukkan persistensi.
"""
import argparse
import re
import sys
from pathlib import Path

import chromadb  # noqa: E402

REQUIRED_META = ["document_id", "document_title", "page_number", "chunk_id"]
ID_RE = re.compile(r".+-p\d{3}-c\d{4}$")
    

def main(a):
    client = chromadb.PersistentClient(path=a.persist_dir)
    print("Koleksi yang ada:", [c if isinstance(c, str) else c.name for c in client.list_collections()])
    col = client.get_collection(a.collection)
    n = col.count()
    print(f"Jumlah chunk: {n}" + (f" (harapan {a.expected_count}: {'SESUAI' if n == a.expected_count else 'TIDAK SESUAI'})" if a.expected_count else ""))
    got = col.get(include=["metadatas", "documents", "embeddings"])
    ids = got["ids"]
    print(f"ID unik: {len(set(ids)) == len(ids)} | sesuai pola document_id-pNNN-cNNNN: {sum(bool(ID_RE.match(i)) for i in ids)}/{len(ids)}")
    dim = len(got["embeddings"][0]) if len(got["embeddings"]) else None
    print(f"Dimensi embedding: {dim} | metadata koleksi: {col.metadata}")
    missing = {k: sum(1 for m in got["metadatas"] if k not in (m or {})) for k in REQUIRED_META}
    print("Chunk tanpa metadata wajib:", missing)
    print("Contoh metadata:", got["metadatas"][0])
    if a.embed_model:
        from del_duktek_copilot.agent.factory import build_retriever
        r = build_retriever(Path(a.persist_dir), chunks_path=Path(a.chunks), model_name=a.embed_model, collection_name=a.collection, hybrid=False)
        for q in ["Internet kampus terputus dan jaringan lokal terganggu", "Resep rendang dan takaran bumbu"]:
            out = r.search(q, 3)
            print(f"\nQuery: {q}\n  keputusan: {'DITERIMA' if out.accepted else 'DITOLAK'} ({out.reason})")
            for h in out.hits:
                print(f"  {h.similarity:.4f}  {h.chunk_id}  ({h.document_title}, hal. {h.page_number})")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--persist-dir", required=True)
    p.add_argument("--collection", required=True)
    p.add_argument("--expected-count", type=int, default=None)
    p.add_argument("--embed-model", default=None, help="isi bila ingin menjalankan query contoh (butuh sentence-transformers)")
    p.add_argument("--chunks", default="data/processed/corpus_chunks.jsonl")
    main(p.parse_args())
