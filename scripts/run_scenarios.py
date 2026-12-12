"""Jalankan skenario uji pada Gemini ASLI + indeks ChromaDB M3 + server MCP (stdio), lalu simpan transkrip.

Contoh (dari akar repositori):
  export GEMINI_API_KEY=...            # jangan di-commit
  uv run python scripts/run_scenarios.py --persist-dir results/chroma-e5-large --collection duktek-corpus \
         --embed-model intfloat/multilingual-e5-large

Keluaran di docs/m4/transcripts/: <id>.json, transkrip.md (untuk laporan), ringkasan.csv (hasil cek harapan otomatis).
Semua hasil berasal dari eksekusi nyata; skrip tidak memuat jawaban bawaan.
"""
import argparse
import asyncio
import csv
import datetime as dt
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path.cwd()  # jalankan dari akar repositori

from fastmcp import Client
from fastmcp.client.transports import StdioTransport

from del_duktek_copilot.agent.agent_core import ReActAgent, format_trace
from del_duktek_copilot.agent.factory import build_retriever
from del_duktek_copilot.agent.llm import GeminiLLM


def check(h: dict, res) -> list[str]:
    called = [s.action["name"] for s in res.steps if s.kind == "tool" and not s.cached]
    fails = []
    for n in h.get("must_call", []):
        if n not in called:
            fails.append(f"tidak memanggil {n}")
    for n in h.get("must_not_call", []):
        if n in called:
            fails.append(f"memanggil {n} (tidak perlu)")
    for n, mx in h.get("max_calls", {}).items():
        if called.count(n) > mx:
            fails.append(f"{n} dipanggil {called.count(n)}x (maks {mx})")
    if h.get("expect_refusal") and not res.refused:
        fails.append("tidak menolak")
    if len(res.citations) < h.get("min_citations", 0):
        fails.append(f"sitasi {len(res.citations)} < {h['min_citations']}")
    if not res.grounding_ok:
        fails.append("verifikasi grounding gagal")
    return fails


async def main(a):
    out = ROOT / "docs" / "m4" / "transcripts"
    out.mkdir(parents=True, exist_ok=True)
    db_path = out / "duktek_run.db"
    db_path.unlink(missing_ok=True)  # DB bersih tiap sesi agar skenario tulis dapat diulang
    retriever = build_retriever(Path(a.persist_dir), chunks_path=Path(a.chunks), model_name=a.embed_model, collection_name=a.collection,
                                min_similarity=a.threshold, hybrid=not a.dense_only)
    mode = "dense saja" if a.dense_only else "hibrida (dense + BM25)"
    print(f"Model embedding: {a.embed_model} | ambang: {a.threshold} | retrieval: {mode}")
    llm = GeminiLLM(model=a.model, temperature=a.temperature)
    transport = StdioTransport(sys.executable, ["-m", "del_duktek_copilot.agent.mcp_server"], env={**os.environ, "DUKTEK_DB": str(db_path)}, cwd=str(ROOT))
    scenarios = json.loads((ROOT / "data" / "m4" / "scenarios.json").read_text(encoding="utf-8"))
    md, rows = [f"# Transkrip uji agen — {dt.datetime.now().astimezone().isoformat(timespec='seconds')}",
                f"Model diminta: {a.model} — model yang dilaporkan API tercatat per skenario (lihat ringkasan.csv) (temperature {a.temperature}); embedding: {a.embed_model}; ambang kemiripan: {a.threshold}; koleksi: {a.collection}; retrieval: {mode}\n"], []
    async with Client(transport) as client:
        agent = ReActAgent(llm, client, retriever, max_steps=a.max_steps)
        for sc in scenarios:
            res = await agent.run(sc["input"])
            fails = check(sc["harapan"], res)
            (out / f"{sc['id']}.json").write_text(json.dumps({"skenario": sc, "hasil": res.to_json(), "kegagalan_harapan": fails}, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            md += [f"## {sc['id']} — {sc['judul']}", f"**Pengguna:** {sc['input']}\n", "```", format_trace(res), "```",
                   f"**Cek harapan otomatis:** {'LULUS' if not fails else 'GAGAL — ' + '; '.join(fails)}\n"]
            rows.append({"id": sc["id"], "judul": sc["judul"], "alat_dipanggil": " > ".join(s.action["name"] for s in res.steps if s.kind == "tool"),
                         "model_dilaporkan_api": "|".join(res.models_used), "panggilan_llm": res.n_llm_calls, "stopped_reason": res.stopped_reason, "grounding_ok": res.grounding_ok,
                         "refused": res.refused, "n_sitasi": len(res.citations), "detik": res.elapsed_s, "cek_harapan": "LULUS" if not fails else "GAGAL: " + "; ".join(fails)})
            print(f"{sc['id']}: {rows[-1]['cek_harapan']} ({rows[-1]['alat_dipanggil'] or 'tanpa alat'})")
    (out / "transkrip.md").write_text("\n".join(md), encoding="utf-8")
    with open(out / "ringkasan.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"Selesai. Lihat {out}/transkrip.md dan ringkasan.csv")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--persist-dir", required=True)
    p.add_argument("--collection", required=True)
    p.add_argument("--embed-model", default=os.environ.get("DUKTEK_EMBED_MODEL", "intfloat/multilingual-e5-large"))
    p.add_argument("--threshold", type=float, default=0.8171)
    p.add_argument("--chunks", default="data/processed/corpus_chunks.jsonl")
    p.add_argument("--dense-only", action="store_true", help="ablasi: matikan BM25 dan gerbang leksikal")
    p.add_argument("--model", default="gemini-2.5-flash")
    p.add_argument("--temperature", type=float, default=0.2)
    p.add_argument("--max-steps", type=int, default=8)
    asyncio.run(main(p.parse_args()))
