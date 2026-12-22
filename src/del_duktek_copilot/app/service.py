"""CopilotService: satu-satunya jalur dari UI ke agen M4, retriever M3, dan server MCP.

Tanggung jawab: siklus hidup komponen bersama, isolasi sesi, pembatasan konkurensi, gerbang persetujuan manusia,
penerjemahan galat menjadi pesan yang dapat dibaca pengguna, dan pembaruan papan status alat.
Agen, retriever, LLM, dan klien MCP bersifat tanpa-keadaan-percakapan; seluruh konteks percakapan ada pada ChatSession.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any, Optional

from ..agent.agent_core import AgentEvent, AgentResult, ApprovalDecision, ApprovalRequest, LLMTimeoutError, ReActAgent
from ..agent.llm import GeminiLLM
from .config import AppConfig
from .sessions import ChatSession, PendingApproval, SessionStore, TurnRecord
from .tool_status import ToolStatusBoard

ClientFactory = Callable[[], Any]


class UnavailableRetriever:
    """Pengganti saat basis pengetahuan belum siap. Alat cari_dokumen mengembalikan galat jelas; alat operasional tetap jalan."""

    def __init__(self, reason: str):
        self.reason = reason

    def search(self, query: str, k: int = 4):
        raise RuntimeError(f"Basis pengetahuan tidak tersedia: {self.reason}")


TRACE_EVENTS = frozenset({"tool_start", "tool_end", "approval_required", "grounding_correction", "draft_reset"})
PREVIEW_CHARS = 1500


def trace_entry(ev: AgentEvent) -> Optional[dict]:
    """Entri jejak yang aman ditampilkan: alasan pemilihan alat, alat, argumen, hasil (dipotong), dan latensi.
    Ringkasan pemikiran internal model (``thoughts``) tidak pernah ada di peristiwa, jadi tidak mungkin bocor lewat sini."""
    if ev.type not in TRACE_EVENTS:
        return None
    entry = {"type": ev.type, **{k: v for k, v in ev.data.items() if k != "observation"}}
    if ev.type == "tool_end":
        raw = json.dumps(ev.data.get("observation"), ensure_ascii=False, default=str)
        entry["preview"] = raw if len(raw) <= PREVIEW_CHARS else raw[:PREVIEW_CHARS] + "…"
    return entry


def friendly_error(exc: BaseException) -> tuple[str, str]:
    """(jenis, pesan untuk pengguna). Detail teknis tidak ditampilkan; pemanggil mencatatnya ke log."""
    if isinstance(exc, LLMTimeoutError) or isinstance(exc, asyncio.TimeoutError):
        return "llm_timeout", "Model bahasa tidak merespons tepat waktu. Silakan kirim ulang pesan Anda."
    code = getattr(exc, "code", None)
    if code in (401, 403):
        return "llm_auth", "Kunci API model ditolak. Periksa GEMINI_API_KEY lalu muat ulang aplikasi."
    if code == 404:
        return "llm_model", "Model yang dikonfigurasi tidak tersedia untuk akun ini. Periksa DUKTEK_LLM_MODEL."
    if code == 429:
        return "llm_quota", "Kuota atau batas laju model terlampaui. Tunggu sebentar lalu coba lagi."
    if code in (500, 502, 503, 504):
        return "llm_unavailable", "Layanan model sedang sibuk atau tidak tersedia. Coba lagi beberapa saat."
    if isinstance(exc, RuntimeError) and "GEMINI_API_KEY" in str(exc):
        return "llm_auth", "GEMINI_API_KEY belum diatur. Atur kunci API lalu jalankan ulang aplikasi."
    if isinstance(exc, (ConnectionError, OSError)):
        return "koneksi", "Koneksi ke layanan terputus. Periksa jaringan lalu coba lagi."
    return "tak_terduga", "Terjadi kesalahan tak terduga. Pesan Anda tidak disimpan; silakan coba lagi."


class CopilotService:
    def __init__(self, config: AppConfig, *, llm: Any = None, retriever: Any = None, client_factory: Optional[ClientFactory] = None,
                 root: Optional[Path] = None, log: Optional[Callable[[str], None]] = None):
        self.config = config
        self.root = Path(root) if root else Path.cwd()
        self.sessions = SessionStore(config.max_sessions, config.session_ttl_s)
        self.board = ToolStatusBoard()
        self.health: dict[str, dict] = {k: {"ok": False, "detail": "belum dimulai"} for k in ("llm", "retriever", "mcp")}
        self._llm, self._retriever, self._client_factory = llm, retriever, client_factory
        self._client: Any = None
        self._agent: Optional[ReActAgent] = None
        self._start_lock: Optional[asyncio.Lock] = None
        self._sem: Optional[asyncio.Semaphore] = None
        self._log = log or (lambda msg: print(f"[copilot] {msg}", file=sys.stderr))
        self.started = False

    # ------------------------------------------------------------------ siklus hidup
    def _default_client(self) -> Any:
        from fastmcp import Client
        from fastmcp.client.transports import StdioTransport

        env = {**os.environ}
        return Client(StdioTransport(sys.executable, ["-m", "del_duktek_copilot.agent.mcp_server"], env=env, cwd=str(self.root)))

    async def _build_retriever(self) -> Any:
        if self._retriever is not None:
            self.health["retriever"] = {"ok": True, "detail": "disuntikkan"}
            return self._retriever
        c = self.config
        try:
            from ..agent.factory import build_retriever

            ret = await asyncio.to_thread(
                build_retriever, self.root / c.persist_dir, chunks_path=self.root / c.chunks_path, model_name=c.embed_model,
                collection_name=c.collection, min_similarity=c.threshold, hybrid=c.hybrid)
            self.health["retriever"] = {"ok": True, "detail": f"{c.embed_model}, ambang {c.threshold}"}
            return ret
        except Exception as exc:  # noqa: BLE001 - indeks hilang/rusak tidak boleh menjatuhkan aplikasi
            self._log(f"retriever gagal: {type(exc).__name__}: {exc}")
            reason = f"{type(exc).__name__}. Bangun indeks dengan scripts/build_index (lihat README) atau periksa DUKTEK_PERSIST_DIR."
            self.health["retriever"] = {"ok": False, "detail": reason}
            return UnavailableRetriever(reason)

    def _build_llm(self) -> Any:
        if self._llm is not None:
            self.health["llm"] = {"ok": True, "detail": "disuntikkan"}
            return self._llm
        try:
            llm = GeminiLLM(model=self.config.llm_model, temperature=self.config.temperature, include_thoughts=False,
                            fallback_model=self.config.llm_fallback_model or None)
            extra = f", cadangan: {self.config.llm_fallback_model}" if self.config.llm_fallback_model else ""
            self.health["llm"] = {"ok": True, "detail": f"model diminta: {self.config.llm_model}{extra}"}
            return llm
        except Exception as exc:  # noqa: BLE001
            self._log(f"LLM gagal: {type(exc).__name__}: {exc}")
            self.health["llm"] = {"ok": False, "detail": "GEMINI_API_KEY belum diatur" if "GEMINI_API_KEY" in str(exc) else type(exc).__name__}
            return None

    async def _connect_mcp(self) -> None:
        factory = self._client_factory or self._default_client
        client = factory()
        await client.__aenter__()
        self._client = client
        specs = await ReActAgent(None, client, UnavailableRetriever("")).tool_specs()  # type: ignore[arg-type]
        self.board.register(specs)
        self.board.set_server(True, f"{sum(1 for s in specs if s.name != 'cari_dokumen')} alat terdaftar")
        self.health["mcp"] = {"ok": True, "detail": "terhubung"}

    async def ensure_started(self) -> None:
        if self.started:
            return
        if self._start_lock is None:
            self._start_lock = asyncio.Lock()
            self._sem = asyncio.Semaphore(self.config.max_concurrent_runs)
        async with self._start_lock:
            if self.started:
                return
            retriever = await self._build_retriever()
            llm = self._build_llm()
            try:
                await self._connect_mcp()
            except Exception as exc:  # noqa: BLE001
                self._log(f"MCP gagal: {type(exc).__name__}: {exc}")
                self.health["mcp"] = {"ok": False, "detail": type(exc).__name__}
                self.board.set_server(False, "gagal terhubung")
            if self._client is not None:
                self._agent = ReActAgent(llm, self._client, retriever, max_steps=self.config.max_steps, tool_timeout_s=self.config.tool_timeout_s,
                                         llm_timeout_s=self.config.llm_timeout_s)
                self.board.register(await self._agent.tool_specs())
            self.started = True

    async def _ensure_mcp_connected(self) -> None:
        """Sambungkan ulang sekali bila koneksi MCP terputus di antara dua pesan."""
        if self._client is not None and self._client.is_connected():
            return
        self.board.set_server(False, "terputus, mencoba menyambung ulang")
        try:
            if self._client is not None:
                try:
                    await self._client.__aexit__(None, None, None)
                except Exception:  # noqa: BLE001
                    pass
            await self._connect_mcp()
            self._agent.mcp = self._client  # type: ignore[union-attr]
        except Exception as exc:  # noqa: BLE001
            self._log(f"sambung ulang MCP gagal: {type(exc).__name__}: {exc}")
            self.health["mcp"] = {"ok": False, "detail": type(exc).__name__}
            self.board.set_server(False, "gagal menyambung ulang")

    async def shutdown(self) -> None:
        if self._client is not None:
            try:
                await self._client.__aexit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass
        self.board.set_server(False, "dimatikan")
        self.started = False

    @property
    def ready(self) -> bool:
        return self.started and self.health["llm"]["ok"] and self.health["mcp"]["ok"]

    def status(self) -> dict:
        return {"health": {k: dict(v) for k, v in self.health.items()}, "tools": self.board.snapshot(), "sessions": len(self.sessions)}

    # ------------------------------------------------------------------ persetujuan manusia
    def _approver(self, session: ChatSession) -> Callable[[ApprovalRequest], Awaitable[ApprovalDecision]]:
        async def approver(req: ApprovalRequest) -> ApprovalDecision:
            if not self.config.require_approval:
                return ApprovalDecision("approve")
            # Future didaftarkan lebih dulu oleh chat() saat peristiwa approval_required lewat, supaya klik pengguna
            # yang datang sebelum agen mulai menunggu tidak hilang.
            if session.pending is None or (session.pending.request.step, session.pending.request.name) != (req.step, req.name):
                session.pending = PendingApproval(req, asyncio.get_running_loop().create_future())
            fut = session.pending.future
            try:
                return await asyncio.wait_for(fut, self.config.approval_timeout_s)
            except asyncio.TimeoutError:
                self.board.clear_waiting(req.name)
                return ApprovalDecision("reject", reason="Waktu persetujuan habis; tindakan dibatalkan otomatis.")
            finally:
                session.pending = None
        return approver

    def resolve_approval(self, session_id: str, decision: ApprovalDecision) -> bool:
        """Dipanggil UI saat pengguna menekan setuju, tolak, atau sunting. False bila tidak ada persetujuan yang menunggu."""
        s = self.sessions.get(session_id)
        if s is None or s.pending is None or s.pending.future.done():
            return False
        s.pending.future.set_result(decision)
        return True

    # ------------------------------------------------------------------ percakapan
    def new_session(self) -> str:
        return self.sessions.create().id

    async def chat(self, session_id: str, text: str) -> AsyncIterator[AgentEvent]:
        """Alirkan peristiwa agen untuk satu pesan. Galat apa pun menjadi peristiwa ``error`` (tidak pernah dilempar ke UI)."""
        text = (text or "").strip()
        if not text:
            yield AgentEvent("error", {"kind": "input_kosong", "message": "Pesan kosong. Ketik pertanyaan atau perintah Anda."})
            return
        if len(text) > self.config.max_input_chars:
            yield AgentEvent("error", {"kind": "input_terlalu_panjang", "message": f"Pesan terlalu panjang (maks {self.config.max_input_chars} karakter)."})
            return
        try:
            await self.ensure_started()
        except Exception as exc:  # noqa: BLE001
            self._log(f"start gagal: {type(exc).__name__}: {exc}")
            yield AgentEvent("error", {"kind": "start", "message": "Aplikasi belum siap. Periksa status sistem dan konfigurasi."})
            return
        if self._agent is None or not self.health["llm"]["ok"]:
            detail = self.health["llm"]["detail"] if not self.health["llm"]["ok"] else self.health["mcp"]["detail"]
            yield AgentEvent("error", {"kind": "tidak_siap", "message": f"Komponen belum siap: {detail}."})
            return
        session = self.sessions.get(session_id) or self.sessions.create(session_id)
        if session.lock.locked():
            yield AgentEvent("error", {"kind": "sesi_sibuk", "message": "Pesan sebelumnya masih diproses. Tunggu sampai selesai atau tekan Hentikan."})
            return
        async with session.lock:
            await self._ensure_mcp_connected()
            assert self._sem is not None
            async with self._sem:
                trace: list[dict] = []
                running: list[str] = []     # alat yang sudah mulai tetapi belum selesai (untuk dibersihkan bila dibatalkan)
                waiting: list[str] = []
                try:
                    async for ev in self._agent.run_stream(text, history=session.history_messages(self.config.max_history_turns),
                                                           known_sources=session.known_sources, approver=self._approver(session)):
                        self.board.apply(ev)
                        if ev.type == "approval_required":
                            waiting.append(ev.data["name"])
                            if self.config.require_approval:
                                session.pending = PendingApproval(ApprovalRequest(ev.data["step"], ev.data["name"], ev.data["args"]),
                                                                  asyncio.get_running_loop().create_future())
                        elif ev.type == "tool_start":
                            if ev.data["name"] in waiting:
                                waiting.remove(ev.data["name"])
                            running.append(ev.data["name"])
                        elif ev.type == "tool_end" and ev.data["name"] in running:
                            running.remove(ev.data["name"])
                        entry = trace_entry(ev)
                        if entry is not None:
                            trace.append(entry)
                        if ev.type == "final":
                            res: AgentResult = ev.data["result"]
                            session.commit_turn(TurnRecord(text, res.answer, res.clean_answer or res.answer, list(res.citations), trace,
                                                           res.stopped_reason, res.grounding_ok, res.elapsed_s, list(res.models_used), res.refused))
                        yield ev
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    kind, msg = friendly_error(exc)
                    self._log(f"chat gagal [{kind}]: {type(exc).__name__}: {exc}")
                    yield AgentEvent("error", {"kind": kind, "message": msg})
                finally:   # dibatalkan (Hentikan), galat, atau selesai: papan status tidak boleh tersangkut pada "berjalan"
                    for name in waiting:
                        self.board.clear_waiting(name)
                    for name in running:
                        self.board.abort_running(name)
