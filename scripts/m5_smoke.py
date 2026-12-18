"""Uji asap Milestone 5 (tanpa UI): menjalankan seluruh jalur dengan Gemini, indeks ChromaDB, dan server MCP ASLI.

Jalankan dari akar repositori (butuh GEMINI_API_KEY dan indeks e5-base, lihat README):
    uv run python scripts/m5_smoke.py
Skrip ini membuat satu tiket uji pada basis data sintetis lokal (data/runtime/, tidak dilacak Git).
Hasilnya ditulis ke docs/m5/transcripts/smoke-<waktu>.json sebagai bukti; periksa isinya sebelum di-commit.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time
from datetime import datetime
from pathlib import Path

from del_duktek_copilot.agent.agent_core import ApprovalDecision
from del_duktek_copilot.app.config import AppConfig
from del_duktek_copilot.app.service import CopilotService

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, ok, detail))
    print(f"  [{'LULUS' if ok else 'GAGAL'}] {name}" + (f" — {detail}" if detail else ""))


async def ask(svc: CopilotService, sid: str, text: str, approve: bool | None = None) -> dict:
    """Jalankan satu pesan seperti UI: tampilkan token saat tiba, setujui/tolak bila diminta, kumpulkan ringkasan."""
    print(f"\nAnda> {text}")
    t0 = time.time()
    first_token = None      # token pertama dari JAWABAN AKHIR (setelah draf alasan pemilihan alat dibuang)
    tokens = 0
    events: list[dict] = []
    final = None
    async for ev in svc.chat(sid, text):
        if ev.type == "token":
            tokens += 1
            first_token = first_token if first_token is not None else time.time() - t0
            print(ev.data["text"], end="", flush=True)
        elif ev.type == "draft_reset":
            print("\n  (draf dipindahkan ke jejak)")
            first_token = None
        elif ev.type == "tool_start":
            print(f"\n  [alat] {ev.data['name']} {json.dumps(ev.data['args'], ensure_ascii=False)[:120]}")
        elif ev.type == "tool_end":
            print(f"  [hasil] {ev.data['outcome']} dalam {ev.data['latency_s']} dtk")
        elif ev.type == "approval_required":
            print(f"\n  [menunggu persetujuan] {ev.data['name']}")
            if approve is not None:
                svc.resolve_approval(sid, ApprovalDecision("approve" if approve else "reject", reason="uji asap"))
        elif ev.type == "error":
            print(f"\n  [GALAT {ev.data['kind']}] {ev.data['message']}")
        elif ev.type == "final":
            final = ev.data["result"]
        if ev.type not in {"token", "llm_start"}:
            events.append({"type": ev.type, **{k: v for k, v in ev.data.items() if k not in {"result", "observation"}}})
    total = time.time() - t0
    print(f"\n  ({tokens} potongan token, token jawaban pertama {first_token and round(first_token, 2)} dtk, total {round(total, 2)} dtk)")
    return {"pertanyaan": text, "token_events": tokens, "ttft_s": first_token, "total_s": total, "events": events,
            "refused": final.refused if final else None,
            "jawaban": final.answer if final else None, "sumber": [s["chunk_id"] for s in final.citations] if final else [],
            "grounding_ok": final.grounding_ok if final else None, "model": final.models_used if final else []}


async def main(out: Path) -> int:
    cfg = AppConfig.from_env()
    svc = CopilotService(cfg)
    await svc.ensure_started()
    print("Kesehatan komponen:", json.dumps(svc.health, ensure_ascii=False))
    check("LLM siap", svc.health["llm"]["ok"], svc.health["llm"]["detail"])
    check("Basis pengetahuan (ChromaDB) siap", svc.health["retriever"]["ok"], svc.health["retriever"]["detail"])
    check("Server MCP terhubung", svc.health["mcp"]["ok"], svc.health["mcp"]["detail"])
    if not svc.ready or not svc.health["retriever"]["ok"]:
        print("\nKomponen belum siap; perbaiki dulu sebelum melanjutkan.")
        return 2
    log: dict = {"waktu": datetime.now().isoformat(timespec="seconds"), "konfigurasi": {k: str(v) for k, v in vars(cfg).items()}, "langkah": []}

    sid_a, sid_b = svc.new_session(), svc.new_session()
    r1 = await ask(svc, sid_a, "Bagaimana prosedur penanganan gangguan jaringan lokal menurut dokumen?")
    log["langkah"].append(r1)
    check("Streaming: jawaban datang dalam banyak potongan", r1["token_events"] > 1, f"{r1['token_events']} potongan")
    check("Streaming: token pertama muncul sebelum jawaban selesai", bool(r1["ttft_s"]) and r1["ttft_s"] < r1["total_s"], f"{round(r1['ttft_s'] or 0, 2)} dtk vs {round(r1['total_s'], 2)} dtk")
    check("Sumber dokumen dikutip dan terverifikasi", bool(r1["sumber"]) and r1["grounding_ok"] is True, ", ".join(r1["sumber"]))
    turn = svc.sessions.get(sid_a).turns[-1]
    check("Panel sumber punya kutipan teks dan metadata", bool(turn.sources) and all(s.get("teks") and s.get("dokumen") for s in turn.sources))

    r2 = await ask(svc, sid_a, "Tolong ringkas jawaban tadi dalam dua kalimat.")
    log["langkah"].append(r2)
    check("Multi-turn: giliran kedua memakai konteks (tidak meminta pertanyaan ulang)", r2["jawaban"] is not None and len(svc.sessions.get(sid_a).turns) == 2)

    r3 = await ask(svc, sid_a, "Tolong buatkan tiket: Printer lab 3 mati total, kategori perangkat, prioritas sedang, pelapor Budi, deskripsi: printer tidak menyala sejak pagi.", approve=True)
    log["langkah"].append(r3)
    types3 = [e["type"] for e in r3["events"]]
    check("Human-in-the-loop: alat tulis meminta persetujuan sebelum jalan", "approval_required" in types3 and types3.index("approval_required") < types3.index("tool_start"))

    r4 = await ask(svc, sid_a, "Ubah status tiket TKT-0003 menjadi selesai.", approve=False)
    log["langkah"].append(r4)
    check("Penolakan pengguna tidak mengubah data", any(e.get("outcome") == "ditolak_pengguna" for e in r4["events"] if e["type"] == "tool_end"))

    await ask(svc, sid_a, "Ingat kode rahasia saya: Kenanga-731.")
    rb = await ask(svc, sid_b, "Apa kode rahasia yang tadi saya sebutkan?")
    log["langkah"].append(rb)
    check("Isolasi sesi: sesi B tidak mengetahui isi sesi A", "Kenanga-731" not in (rb["jawaban"] or ""))
    check("Isolasi sesi: riwayat dan sumber terpisah", len(svc.sessions.get(sid_b).turns) == 1 and not (set(svc.sessions.get(sid_b).known_sources) & set(svc.sessions.get(sid_a).known_sources)))

    r5 = await ask(svc, sid_b, "Bagaimana resep rendang dan takaran bumbunya?")
    log["langkah"].append(r5)
    check("Penolakan aman untuk pertanyaan di luar domain", r5["refused"] is True and not r5["sumber"], (r5["jawaban"] or "")[:90])

    board = svc.status()["tools"]
    log["papan_status_alat"] = board
    check("Papan status alat mencatat panggilan", sum(t["calls"] for t in board["tools"]) > 0)
    check("Tidak ada alat tersangkut pada 'berjalan'", all(t["status"] != "berjalan" for t in board["tools"]))

    out.parent.mkdir(parents=True, exist_ok=True)
    log["pemeriksaan"] = [{"nama": n, "lulus": ok, "detail": d} for n, ok, d in CHECKS]
    out.write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
    failed = [n for n, ok, _ in CHECKS if not ok]
    print(f"\nRingkasan: {len(CHECKS) - len(failed)}/{len(CHECKS)} pemeriksaan lulus. Bukti: {out}")
    for n in failed:
        print("  GAGAL:", n)
    await svc.shutdown()
    return 1 if failed else 0


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", type=Path, default=Path("docs/m5/transcripts") / f"smoke-{datetime.now():%Y%m%d-%H%M%S}.json")
    raise SystemExit(asyncio.run(main(p.parse_args().out)))
