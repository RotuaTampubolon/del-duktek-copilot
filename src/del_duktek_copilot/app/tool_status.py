"""Papan status alat untuk panel 'MCP Tool Status'.

Papan bersifat GLOBAL (status layanan), jadi sengaja hanya menyimpan nama alat, status, hitungan, dan latensi. Argumen,
isi hasil, dan pesan galat TIDAK disimpan di sini karena dapat memuat input pengguna dari sesi lain.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

IDLE, RUNNING, WAITING, OK, ERROR, REJECTED = "siaga", "berjalan", "menunggu_persetujuan", "berhasil", "galat", "ditolak"


@dataclass
class ToolState:
    name: str
    group: str                      # "mcp" (server MCP) atau "rag" (pencarian dokumen ChromaDB, internal)
    read_only: bool
    description: str = ""
    status: str = IDLE
    running: int = 0
    waiting: int = 0
    calls: int = 0
    errors: int = 0
    last_latency_s: Optional[float] = None
    total_latency_s: float = 0.0
    last_outcome: str = ""
    last_called_at: Optional[float] = None


class ToolStatusBoard:
    def __init__(self) -> None:
        self._mu = threading.Lock()
        self._tools: dict[str, ToolState] = {}
        self._server: dict[str, Any] = {"connected": False, "detail": "belum dihubungkan", "since": None, "reconnects": 0}

    # ---- koneksi server MCP
    def set_server(self, connected: bool, detail: str = "") -> None:
        with self._mu:
            was, ever = self._server["connected"], self._server["since"] is not None
            self._server.update(connected=connected, detail=detail or ("terhubung" if connected else "terputus"), since=time.time())
            if connected and not was and ever:       # hanya sambungan KEDUA dan seterusnya yang dihitung sambung ulang
                self._server["reconnects"] += 1

    def register(self, specs: Iterable[Any], rag_name: str = "cari_dokumen") -> None:
        with self._mu:
            for sp in specs:
                grp = "rag" if sp.name == rag_name else "mcp"
                cur = self._tools.get(sp.name)
                self._tools[sp.name] = cur or ToolState(sp.name, grp, bool(sp.read_only), (sp.description or "").strip().split("\n")[0][:160])

    # ---- peristiwa agen
    def apply(self, ev: Any) -> None:
        d = ev.data
        if ev.type not in {"approval_required", "tool_start", "tool_end"}:
            return
        with self._mu:
            t = self._tools.get(d.get("name"))
            if t is None:
                return
            if ev.type == "approval_required":
                t.waiting += 1
            elif ev.type == "tool_start":
                t.waiting = max(0, t.waiting - 1) if not t.read_only else t.waiting
                t.running += 1
                t.last_called_at = time.time()
            else:
                t.running = max(0, t.running - 1)
                outcome = d.get("outcome", "")
                t.last_outcome = outcome
                if outcome != "cache":
                    t.calls += 1
                    t.last_latency_s = d.get("latency_s")
                    t.total_latency_s += float(d.get("latency_s") or 0.0)
                if outcome == "galat":
                    t.errors += 1
            t.status = RUNNING if t.running else (WAITING if t.waiting else
                       {"ok": OK, "cache": OK, "galat": ERROR, "ditolak_pengguna": REJECTED}.get(t.last_outcome, IDLE))

    def clear_waiting(self, name: str) -> None:
        """Dipakai bila persetujuan kedaluwarsa atau giliran dibatalkan sebelum tool_start."""
        with self._mu:
            t = self._tools.get(name)
            if t:
                t.waiting = 0
                t.status = RUNNING if t.running else IDLE

    def abort_running(self, name: str) -> None:
        """Alat yang sedang berjalan ketika giliran dibatalkan: tandai galat agar papan tidak tersangkut pada 'berjalan'."""
        with self._mu:
            t = self._tools.get(name)
            if t and t.running:
                t.running -= 1
                t.errors += 1
                t.last_outcome = "galat"
                t.status = RUNNING if t.running else ERROR

    def snapshot(self) -> dict:
        with self._mu:
            tools = [{
                "name": t.name, "group": t.group, "read_only": t.read_only, "description": t.description, "status": t.status,
                "calls": t.calls, "errors": t.errors, "last_latency_s": t.last_latency_s,
                "avg_latency_s": round(t.total_latency_s / t.calls, 3) if t.calls else None,
            } for t in self._tools.values()]
            return {"server": dict(self._server), "tools": sorted(tools, key=lambda x: (x["group"] != "rag", x["name"]))}
