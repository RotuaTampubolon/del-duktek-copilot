# Peringatan gaya dan positif palsu (event Gradio dibuat dinamis); tidak memengaruhi program.
# pylint: disable=attribute-defined-outside-init,broad-exception-caught,line-too-long,missing-function-docstring,no-member,protected-access,raise-missing-from,superfluous-parens,too-many-branches,too-many-instance-attributes,too-many-locals,too-many-statements,unused-argument,unused-import
"""Dasbor web Gradio (gr.Blocks + gr.Chatbot) di atas CopilotService.

UI tidak memegang keadaan percakapan: ``gr.State`` hanya berisi ID sesi, sedangkan riwayat, sumber, dan persetujuan ada pada
ChatSession di server. Semua handler adalah ``async`` agar berjalan di event loop yang sama dengan klien MCP dan future
persetujuan (handler sinkron dijalankan Gradio di thread lain dan tidak aman untuk future asyncio).
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, AsyncIterator, Optional

import gradio as gr

from ..agent.agent_core import AgentEvent, ApprovalDecision
from .config import AppConfig, ConfigError
from .render import (CSS, JS, answer_footer, num, render_answer, render_approval, render_chips, render_sources, render_status, render_trace, mark_trace_stopped)
from .service import CopilotService, trace_entry

EXAMPLES = [
    "Bagaimana prosedur penanganan gangguan jaringan lokal menurut dokumen?",
    "Cek status tiket TKT-0003 dan hitung batas SLA-nya.",
    "Siapa teknisi jaringan dengan beban kerja paling ringan saat ini?",
    "Tolong buatkan tiket: Printer lab 3 mati total, kategori perangkat, prioritas sedang, pelapor Budi, deskripsi: printer tidak menyala sejak pagi.",
    "Bagaimana resep rendang dan takaran bumbunya?",
]
# Baris status sementara (bukan jawaban) diawali kata kerja ini; dipakai agar tombol Hentikan tidak menyimpannya sebagai sisa jawaban.
STATUS_PREFIXES = ("_Memproses", "_Menganalisis", "_Memilih", "_Menjalankan", "_Menyusun", "_Memeriksa", "_Menunggu")
STOP_NOTE_KEY = "Dihentikan oleh pengguna"

PLACEHOLDER = ("### Tanya prosedur atau minta tindakan\n"
               "Jawaban dari dokumen menyertakan sitasi [n]. Klik angkanya untuk melihat kutipan di panel Sumber.\n\n"
               "Tindakan yang mengubah data pada tiket, teknisi, atau jadwal menunggu persetujuan Anda dulu. "
               "Panel Jejak agen menunjukkan apa yang dikerjakan agen.")


def snap(history: list[dict]) -> list[dict]:
    """Salinan riwayat untuk dikirim ke UI, agar pembaruan yang sudah dikirim tidak ikut berubah saat riwayat diubah lagi."""
    return [dict(m) for m in history]


def content_text(content: Any) -> str:
    """Teks dari isi pesan Chatbot. Gradio 6 mengirim balik isi pesan sebagai daftar blok ``[{"type": "text", "text": ...}]``,
    bukan string, sehingga semua pembacaan riwayat dari UI harus lewat fungsi ini."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        return str(content.get("text") or content.get("value") or "") if content.get("type", "text") == "text" else ""
    if isinstance(content, (list, tuple)):
        return "".join(content_text(c) for c in content)
    return str(content)


def norm_history(history: Optional[list]) -> list[dict]:
    """Riwayat dari UI -> daftar {role, content: str}. Pesan non-teks (berkas, gambar) tidak dipakai di dasbor ini."""
    return [{"role": m.get("role"), "content": content_text(m.get("content"))} for m in (history or []) if isinstance(m, dict)]


def wrote_data(turn) -> list[str]:
    """Nama alat tulis yang BENAR-BENAR dijalankan (hasil ok) pada sebuah giliran. Membatalkan atau mengulang giliran tidak
    membatalkan perubahan data ini, jadi UI harus memberi tahu pengguna (dan menolak 'ulangi' agar tidak menulis dua kali)."""
    read_only = {e["step"]: e.get("read_only") for e in turn.trace if e.get("type") == "tool_start"}
    names = [e["name"] for e in turn.trace if e.get("type") == "tool_end" and e.get("outcome") == "ok" and read_only.get(e.get("step")) is False]
    return list(dict.fromkeys(names))


def trim_last_pair(history: list[dict]) -> list[dict]:
    """Buang pasangan pesan terakhir (jawaban asisten lalu pertanyaan pengguna) dari tampilan."""
    h = norm_history(history)
    while h and h[-1].get("role") == "assistant":
        h.pop()
    if h and h[-1].get("role") == "user":
        h.pop()
    return h


def last_user_text(history: list[dict]) -> str:
    return next((content_text(m.get("content")) for m in reversed(history) if m.get("role") == "user"), "")


class Dashboard:
    """Membangun tata letak dan menyimpan handler sebagai metode agar dapat diuji tanpa server."""

    def __init__(self, service: CopilotService):
        self.svc = service
        self.cfg = service.config
        self.demo: Optional[gr.Blocks] = None

    # ------------------------------------------------------------------ pembantu tampilan
    def _numberer(self, sid: Optional[str]):
        s = self.svc.sessions.get(sid)
        return (s.number_for if s else (lambda cid: 0)), (set(s.known_sources) if s else set())

    def _history_view(self, sid: Optional[str]) -> list[dict]:
        s = self.svc.sessions.get(sid)
        return [{"user": t.user, "trace": t.trace, "elapsed_s": t.elapsed_s} for t in s.turns] if s else []

    def _sources_view(self, sid: Optional[str]) -> str:
        s = self.svc.sessions.get(sid)
        if s is None or not s.turns:
            return render_sources([], lambda c: 0, threshold=self.cfg.threshold, answered=False)
        last = s.turns[-1]
        return render_sources(last.sources, s.number_for, threshold=self.cfg.threshold, title=f"Sumber jawaban terakhir (giliran {len(s.turns)})",
                              refused=last.refused)

    def _status_html(self) -> str:
        return render_status(self.svc.status())

    def _controls(self, *, running: bool, has_chat: bool) -> dict:
        """Status tombol: saat agen berjalan hanya 'Hentikan' yang aktif; Ulangi/Batalkan/Sunting butuh adanya percakapan."""
        free = not running
        return {self.txt: gr.update(interactive=free), self.send: gr.update(interactive=free), self.stop: gr.update(interactive=running),
                self.retry_btn: gr.update(interactive=free and has_chat), self.undo_btn: gr.update(interactive=free and has_chat),
                self.edit_btn: gr.update(interactive=free and has_chat)}

    def _keep(self, history: list[dict]) -> dict:
        """Pembaruan 'tidak ada perubahan' yang EKSPLISIT. Handler yang berakhir tanpa mengirim apa pun membuat Gradio menganggap
        keluaran kosong dan mengosongkan Chatbot di layar (ditemukan pada uji peramban: 'Ulangi' yang ditolak menghapus tampilan chat)."""
        return {self.chatbot: snap(history)}

    def _panels(self, sid: Optional[str]) -> dict:
        return {self.sources_html: self._sources_view(sid), self.trace_html: render_trace(self._history_view(sid)), self.status_html: self._status_html()}

    def _header_html(self) -> str:
        return ('<div class="dd-head"><h1>Del-Duktek Copilot</h1><div class="dd-sub">Asisten dukungan TI Institut Teknologi Del</div></div>')

    # ------------------------------------------------------------------ handler
    async def on_load(self) -> dict:
        sid = self.svc.new_session()
        try:
            await self.svc.ensure_started()
        except Exception as exc:  # noqa: BLE001 - halaman harus tetap terbuka walau komponen gagal
            self.svc._log(f"warmup gagal: {type(exc).__name__}: {exc}")
        return {self.sid: sid, self.status_html: self._status_html(), self.chips: render_chips(self.svc.status()["health"])}

    async def on_tick(self) -> str:
        return self._status_html()

    async def on_submit(self, message: str, history: Optional[list], sid: Optional[str]) -> AsyncIterator[dict]:
        history = norm_history(history)
        text = (message or "").strip()
        if not text:
            gr.Warning("Pesan kosong. Ketik pertanyaan atau perintah Anda.")
            yield self._keep(history)
            return
        limit = self.svc.config.max_input_chars
        if len(text) > limit:
            gr.Warning(f"Pesan {len(text)} karakter, melebihi batas {limit}. Persingkat pesan Anda lalu kirim lagi.")
            yield self._keep(history)
            return
        if self.svc.sessions.get(sid) is None:
            if history:
                gr.Warning("Sesi sebelumnya sudah kedaluwarsa di server; percakapan dimulai dari awal.")
            history, sid = [], self.svc.new_session()
        session = self.svc.sessions.get(sid)
        assert session is not None
        history += [{"role": "user", "content": text}, {"role": "assistant", "content": "_Memproses…_"}]
        busy = {self.sid: sid, self.chatbot: snap(history), **self._controls(running=True, has_chat=True), self.approval_box: gr.update(visible=False)}
        busy[self.txt] = gr.update(value="", interactive=False)
        yield busy

        draft, status_line = "", "_Menganalisis pertanyaan…_"
        live: dict = {"user": text, "trace": [], "elapsed_s": None, "live": True}
        n_llm = 0
        tool_desc = {t["name"]: t["description"] for t in self.svc.status()["tools"]["tools"]}

        def compose() -> str:
            number_for, known = self._numberer(sid)
            body = render_answer(draft, number_for, known | set(live.get("ids", ())), streaming=True)
            return body if body else status_line

        async for ev in self.svc.chat(sid, text):
            out: dict = {}
            if ev.type == "llm_start":
                n_llm += 1
                if n_llm > 1:
                    status_line = "_Menyusun jawaban dari hasil alat…_"
                history[-1]["content"] = compose()
                out = {self.chatbot: snap(history)}
            elif ev.type == "token":
                draft += ev.data["text"]
                history[-1]["content"] = compose()
                out = {self.chatbot: snap(history)}
            elif ev.type == "draft_reset":
                draft = ""
                status_line = "_Memilih alat…_"
                history[-1]["content"] = status_line
                out = {self.chatbot: snap(history)}
            elif ev.type in ("approval_required", "tool_start", "tool_end", "grounding_correction"):
                entry = trace_entry(ev)
                if entry:
                    live["trace"].append(entry)
                out = {self.trace_html: render_trace(self._history_view(sid), live=live), self.status_html: self._status_html()}
                if ev.type == "approval_required":
                    status_line = "_Menunggu persetujuan Anda untuk tindakan yang mengubah data._"
                    history[-1]["content"] = status_line
                    out.update({self.chatbot: snap(history), self.approval_box: gr.update(visible=True),
                                self.approval_info: render_approval(ev.data["name"], tool_desc.get(ev.data["name"], ""), self.cfg.approval_timeout_s),
                                self.args_box: json.dumps(ev.data["args"], ensure_ascii=False, indent=2, default=str),
                                self.reason_box: ""})
                elif ev.type == "tool_start":
                    status_line = f"_Menjalankan alat {ev.data['name']}…_"
                    history[-1]["content"] = status_line
                    out.update({self.chatbot: snap(history), self.approval_box: gr.update(visible=False)})
                elif ev.type == "tool_end":
                    obs = ev.data.get("observation")
                    if ev.data.get("via") == "rag" and isinstance(obs, dict):
                        live.setdefault("ids", set()).update(r["chunk_id"] for r in obs.get("hasil", []) if isinstance(r, dict) and "chunk_id" in r)
                    status_line = "_Menyusun jawaban dari hasil alat…_"
                else:
                    draft = ""
                    status_line = "_Memeriksa sitasi dan memperbaiki jawaban…_"
                    history[-1]["content"] = status_line
                    out[self.chatbot] = snap(history)
            elif ev.type == "final":
                res = ev.data["result"]
                number_for, known = self._numberer(sid)
                for c in res.citations:
                    number_for(c["chunk_id"])
                known = set(session.known_sources) | {c["chunk_id"] for c in res.citations}
                body = render_answer(res.answer, number_for, known)
                foot = answer_footer(elapsed_s=res.elapsed_s, n_sources=len(res.citations), refused=res.refused, grounding_ok=res.grounding_ok,
                                     stopped_reason=res.stopped_reason, models=res.models_used)
                history[-1]["content"] = f"{body}\n\n{foot}"
                out = {self.chatbot: snap(history), self.sources_html: self._sources_view(sid), self.trace_html: render_trace(self._history_view(sid)),
                       self.status_html: self._status_html(), self.approval_box: gr.update(visible=False)}
            elif ev.type == "error":
                history[-1]["content"] = f"**Gagal:** {ev.data['message']}"
                out = {self.chatbot: snap(history), self.approval_box: gr.update(visible=False), self.status_html: self._status_html(),
                       self.trace_html: render_trace(self._history_view(sid), live=live if live["trace"] else None)}
            if out:
                yield out
        yield {**self._controls(running=False, has_chat=True), self.approval_box: gr.update(visible=False), self.status_html: self._status_html()}

    async def on_stop(self, history: Optional[list], sid: Optional[str], trace: Optional[str] = None) -> dict:
        history = norm_history(history)
        if history and history[-1].get("role") == "assistant" and STOP_NOTE_KEY not in history[-1]["content"]:
            partial = history[-1]["content"]
            partial = "" if partial.startswith(STATUS_PREFIXES) else partial + "\n\n"
            history[-1]["content"] = partial + "_Dihentikan oleh pengguna. Giliran ini tidak masuk ke konteks percakapan._"
        out = {self.chatbot: snap(history), **self._controls(running=False, has_chat=bool(history)), self.approval_box: gr.update(visible=False),
               self.status_html: self._status_html()}
        marked = mark_trace_stopped(trace)
        if marked is not None:
            out[self.trace_html] = marked      # badge giliran di Jejak agen tidak lagi tersangkut \u201cberjalan\u201d
        return out

    def _decide(self, sid: Optional[str], decision: ApprovalDecision) -> dict:
        if not (sid and self.svc.resolve_approval(sid, decision)):
            gr.Info("Tidak ada persetujuan yang menunggu (mungkin sudah kedaluwarsa).")
        return {self.approval_box: gr.update(visible=False)}

    async def on_approve(self, sid: Optional[str]) -> dict:
        return self._decide(sid, ApprovalDecision("approve"))

    async def on_approve_edit(self, sid: Optional[str], args_text: str) -> dict:
        try:
            args = json.loads(args_text)
            if not isinstance(args, dict):
                raise ValueError("argumen harus berupa objek JSON")
        except (ValueError, TypeError) as exc:
            gr.Warning(f"Argumen tidak valid: {exc}. Perbaiki JSON lalu coba lagi.")
            return {self.approval_box: gr.update()}          # kartu tetap terbuka
        return self._decide(sid, ApprovalDecision("edit", args=args))

    async def on_reject(self, sid: Optional[str], reason: str) -> dict:
        return self._decide(sid, ApprovalDecision("reject", reason=(reason or "").strip() or "Ditolak oleh pengguna."))

    async def on_new_session(self, sid: Optional[str]) -> dict:
        if sid:
            self.svc.sessions.delete(sid)
        new = self.svc.new_session()
        return {self.sid: new, self.chatbot: [], self.sources_html: self._sources_view(new), self.trace_html: render_trace([]),
                **self._controls(running=False, has_chat=False), self.txt: gr.update(value="", interactive=True),
                self.approval_box: gr.update(visible=False), self.status_html: self._status_html(), self.export_file: gr.update(visible=False, value=None)}

    # ------------------------------------------------------------------ kendali giliran (Tahap 4)
    def _rewind(self, history: Optional[list], sid: Optional[str], *, verb: str) -> Optional[tuple[list[dict], Optional[object]]]:
        """Mundurkan satu giliran terakhir pada tampilan dan (bila sudah tercatat di server) pada sesi. None bila tidak bisa."""
        history = norm_history(history)
        s = self.svc.sessions.get(sid)
        if not history:
            gr.Info("Belum ada percakapan.")
            return None
        if s is not None and s.lock.locked():
            gr.Warning(f"Agen masih bekerja. Hentikan dulu sebelum {verb}.")
            return None
        n_user = sum(1 for m in history if m.get("role") == "user")
        committed = s is not None and n_user <= len(s.turns)      # pasangan terakhir yang gagal/dihentikan tidak pernah dicatat di server
        rec = s.drop_last_turn() if committed else None
        return trim_last_pair(history), rec

    async def on_undo(self, history: Optional[list], sid: Optional[str]) -> dict:
        r = self._rewind(history, sid, verb="membatalkan giliran")
        if r is None:
            return self._keep(norm_history(history))
        new_hist, rec = r
        if rec is not None and (w := wrote_data(rec)):
            gr.Warning("Giliran dibatalkan dari percakapan, tetapi perubahan data yang sudah terjadi TIDAK dibatalkan: " + ", ".join(w) + ".")
        return {self.chatbot: new_hist, **self._panels(sid), **self._controls(running=False, has_chat=bool(new_hist))}

    async def on_edit_last(self, history: Optional[list], sid: Optional[str]) -> dict:
        text = last_user_text(norm_history(history))
        r = self._rewind(history, sid, verb="menyunting pesan")
        if r is None:
            return self._keep(norm_history(history))
        new_hist, rec = r
        if rec is not None and (w := wrote_data(rec)):
            gr.Warning("Pesan dikembalikan ke kotak input, tetapi perubahan data yang sudah terjadi TIDAK dibatalkan: " + ", ".join(w) + ".")
        out = {self.chatbot: new_hist, **self._panels(sid), **self._controls(running=False, has_chat=bool(new_hist))}
        out[self.txt] = gr.update(value=text, interactive=True)          # setelah kendali, agar nilai teks tidak tertimpa
        return out

    async def on_retry(self, history: Optional[list], sid: Optional[str]) -> AsyncIterator[dict]:
        history = norm_history(history)
        s = self.svc.sessions.get(sid)
        text = last_user_text(history)
        if not text:
            gr.Info("Belum ada pesan untuk diulang.")
            yield self._keep(history)
            return
        n_user = sum(1 for m in history if m.get("role") == "user")
        if s is not None and s.turns and n_user <= len(s.turns) and (w := wrote_data(s.turns[-1])):
            gr.Warning("Giliran ini sudah mengubah data (" + ", ".join(w) + ") sehingga tidak diulang otomatis agar tidak menulis dua kali. "
                       "Kirim perintah baru bila memang ingin melakukannya lagi.")
            yield self._keep(history)
            return
        r = self._rewind(history, sid, verb="mengulang")
        if r is None:
            yield self._keep(history)
            return
        async for out in self.on_submit(text, r[0], sid):
            yield out

    async def on_example(self, evt: gr.SelectData) -> dict:
        """Contoh pertanyaan di layar kosong: isi kotak input (tidak langsung dikirim, agar bisa disunting dulu)."""
        v = evt.value
        text = v.get("text") if isinstance(v, dict) else v
        return gr.update(value=str(text or ""))

    async def on_like(self, sid: Optional[str], evt: gr.LikeData) -> None:
        s = self.svc.sessions.get(sid)
        idx = evt.index[0] if isinstance(evt.index, (list, tuple)) else evt.index
        if s is None or not isinstance(idx, int) or not 0 <= idx // 2 < len(s.turns):
            return
        s.feedback[idx // 2] = evt.liked
        gr.Info("Terima kasih atas masukan Anda." if evt.liked is not None else "Masukan dihapus.")

    async def on_export(self, sid: Optional[str]) -> dict:
        s = self.svc.sessions.get(sid)
        if s is None or not s.turns:
            gr.Info("Belum ada giliran untuk diekspor.")
            return {self.export_file: gr.update(visible=False, value=None)}
        cfg = self.cfg
        doc = {"dibuat": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "sesi": s.id,
               "konfigurasi": {"llm_model": cfg.llm_model, "embed_model": cfg.embed_model, "ambang_dense": cfg.threshold, "hibrida": cfg.hybrid,
                               "persetujuan_manusia": cfg.require_approval, "temperature": cfg.temperature},
               "giliran": [{**dataclasses.asdict(t), "nomor": i + 1, "umpan_balik": s.feedback.get(i)} for i, t in enumerate(s.turns)],
               "catatan": "Berisi pertanyaan, jawaban, sumber, dan jejak alat sesi ini. Tidak memuat kunci API."}
        path = Path(tempfile.mkdtemp(prefix="duktek-ekspor-")) / f"sesi-{s.id[:8]}-{time.strftime('%Y%m%d-%H%M%S')}.json"
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        return {self.export_file: gr.update(visible=True, value=str(path))}

    # ------------------------------------------------------------------ tata letak
    def build(self) -> gr.Blocks:
        cfg = self.cfg
        with gr.Blocks(title="Del-Duktek Copilot", fill_width=True, analytics_enabled=False) as demo:
            self.sid = gr.State(None)
            with gr.Row(elem_id="dd-top", equal_height=False):
                gr.HTML(self._header_html())
                self.chips = gr.HTML(render_chips(self.svc.status()["health"]), elem_id="dd-chips")
            with gr.Row(elem_id="dd-main", equal_height=False):
                with gr.Column(scale=3, min_width=360, elem_id="dd-conv"):
                    with gr.Group(visible=False, elem_id="dd-approval") as self.approval_box:
                        self.approval_info = gr.HTML()
                        self.args_box = gr.Textbox(label="Argumen alat (JSON, dapat disunting)", lines=4, max_lines=10, interactive=True)
                        self.reason_box = gr.Textbox(label="Alasan menolak (opsional)", lines=1, interactive=True)
                        with gr.Row():
                            self.btn_approve = gr.Button("Setujui", variant="primary")
                            self.btn_edit = gr.Button("Setujui dengan argumen disunting")
                            self.btn_reject = gr.Button("Tolak", variant="stop")
                    self.chatbot = gr.Chatbot(show_label=False, placeholder=PLACEHOLDER, examples=[{"text": q} for q in EXAMPLES], layout="bubble", autoscroll=True,
                                              render_markdown=True, sanitize_html=True, buttons=["copy"], elem_id="dd-chat")
                    with gr.Row(elem_id="dd-composer", equal_height=False):
                        self.txt = gr.Textbox(show_label=False, placeholder="Tulis pertanyaan atau perintah, lalu tekan Enter", lines=1, max_lines=6,
                                              scale=8, container=False, autofocus=True)
                        self.send = gr.Button("Kirim", variant="primary", scale=0, min_width=90)
                        self.stop = gr.Button("Hentikan", variant="stop", scale=0, min_width=90, interactive=False)
                    with gr.Row(elem_classes="dd-tools"):
                        self.retry_btn = gr.Button("Ulangi jawaban", size="sm", variant="secondary", min_width=90, interactive=False)
                        self.undo_btn = gr.Button("Batalkan giliran", size="sm", variant="secondary", min_width=90, interactive=False)
                        self.edit_btn = gr.Button("Sunting pesan terakhir", size="sm", variant="secondary", min_width=90, interactive=False)
                        self.new_btn = gr.Button("Sesi baru", size="sm", variant="secondary", min_width=90)
                        self.export_btn = gr.Button("Ekspor sesi", size="sm", variant="secondary", min_width=90)
                    self.export_file = gr.File(label="Berkas ekspor sesi (JSON)", visible=False, interactive=False)
                with gr.Column(scale=2, min_width=340, elem_id="dd-rail"):
                    with gr.Tabs():
                        with gr.Tab("Sumber"):
                            self.sources_html = gr.HTML(self._sources_view(None))
                        with gr.Tab("Jejak agen"):
                            self.trace_html = gr.HTML(render_trace([]))
                        with gr.Tab("Status sistem"):
                            self.status_html = gr.HTML(self._status_html())
                            self.refresh = gr.Button("Segarkan status", size="sm", elem_id="dd-refresh")
            self.timer = gr.Timer(3.0)

            ctrl = [self.txt, self.send, self.stop, self.retry_btn, self.undo_btn, self.edit_btn]
            submit_outputs = [self.sid, self.chatbot, *ctrl, self.approval_box, self.approval_info, self.args_box, self.reason_box,
                              self.sources_html, self.trace_html, self.status_html]
            ev_submit = self.txt.submit(self.on_submit, [self.txt, self.chatbot, self.sid], submit_outputs, concurrency_limit=None,
                                        show_progress="hidden", api_name="kirim")
            ev_click = self.send.click(self.on_submit, [self.txt, self.chatbot, self.sid], submit_outputs, concurrency_limit=None,
                                       show_progress="hidden", api_name=False)
            ev_retry = self.retry_btn.click(self.on_retry, [self.chatbot, self.sid], submit_outputs, concurrency_limit=None,
                                            show_progress="hidden", api_name="ulangi")
            running = [ev_submit, ev_click, ev_retry]
            self.stop.click(self.on_stop, [self.chatbot, self.sid, self.trace_html], [self.chatbot, *ctrl, self.approval_box, self.status_html, self.trace_html],
                            cancels=running,
                            show_progress="hidden", api_name=False)
            self.new_btn.click(self.on_new_session, [self.sid], [self.sid, self.chatbot, self.sources_html, self.trace_html, *ctrl, self.approval_box,
                                                                 self.status_html, self.export_file],
                               cancels=running, show_progress="hidden", api_name="sesi_baru")
            rewind_outputs = [self.chatbot, self.txt, self.retry_btn, self.undo_btn, self.edit_btn, self.send, self.stop,
                              self.sources_html, self.trace_html, self.status_html]
            self.undo_btn.click(self.on_undo, [self.chatbot, self.sid], rewind_outputs, show_progress="hidden", api_name="batalkan")
            self.edit_btn.click(self.on_edit_last, [self.chatbot, self.sid], rewind_outputs, show_progress="hidden", api_name="sunting")
            self.chatbot.like(self.on_like, [self.sid], None, show_progress="hidden", api_name=False)
            self.chatbot.example_select(self.on_example, None, [self.txt], show_progress="hidden", api_name=False)
            self.export_btn.click(self.on_export, [self.sid], [self.export_file], show_progress="hidden", api_name="ekspor")
            self.btn_approve.click(self.on_approve, [self.sid], [self.approval_box], concurrency_limit=None, show_progress="hidden", api_name="setujui")
            self.btn_edit.click(self.on_approve_edit, [self.sid, self.args_box], [self.approval_box], concurrency_limit=None, show_progress="hidden",
                                api_name="setujui_sunting")
            self.btn_reject.click(self.on_reject, [self.sid, self.reason_box], [self.approval_box], concurrency_limit=None, show_progress="hidden",
                                  api_name="tolak")
            self.timer.tick(self.on_tick, None, [self.status_html], show_progress="hidden", api_name=False, queue=False)
            self.refresh.click(self.on_tick, None, [self.status_html], show_progress="hidden", api_name=False)
            demo.load(self.on_load, None, [self.sid, self.status_html, self.chips], show_progress="hidden", api_name=False)
        self.demo = demo
        return demo


def build_ui(service: CopilotService) -> gr.Blocks:
    return Dashboard(service).build()


# Tema terang permanen. Poppins diambil dari Google Fonts; tanpa internet memakai font cadangan.
BG, INK, LINE, ACCENT = "#FAF9F6", "#1c2533", "#e2ded5", "#1f4e8c"
THEME = gr.themes.Base(font=[gr.themes.GoogleFont("Poppins"), "Segoe UI", "sans-serif"]).set(
    body_background_fill=BG, background_fill_primary="#ffffff", background_fill_secondary=BG, block_background_fill="#ffffff",
    body_text_color=INK, block_label_text_color=INK, block_title_text_color=INK, border_color_primary=LINE, input_background_fill="#ffffff",
    button_primary_background_fill=ACCENT, button_primary_background_fill_hover="#173b6b", button_primary_text_color="#ffffff",
)
# Samakan semua nilai mode gelap dengan mode terang, sehingga tema laptop tidak berpengaruh.
for _k in [k for k in vars(THEME) if k.endswith("_dark")]:
    if hasattr(THEME, _k[:-5]):
        setattr(THEME, _k, getattr(THEME, _k[:-5]))

# Cadangan: buang kelas "dark" bila Gradio tetap menambahkannya (mis. ?__theme=dark).
LIGHT_HEAD = """<script>
new MutationObserver(() => document.querySelectorAll('.dark').forEach(e => e.classList.remove('dark')))
  .observe(document.documentElement, {subtree: true, childList: true, attributes: true, attributeFilter: ['class']});
</script>"""


def main(argv: Optional[list[str]] = None) -> None:
    ap = argparse.ArgumentParser(description="Del-Duktek Copilot: dasbor web Milestone 5.")
    ap.add_argument("--host", default="127.0.0.1", help="alamat pendengar (bawaan hanya lokal; gunakan 0.0.0.0 bila sengaja dibuka ke jaringan)")
    ap.add_argument("--port", type=int, default=7860)
    a = ap.parse_args(argv)
    try:
        cfg = AppConfig.from_env()
        cfg.validate()
    except ConfigError as exc:
        print(f"Konfigurasi tidak valid: {exc}", file=sys.stderr)
        raise SystemExit(2)
    svc = CopilotService(cfg, root=Path.cwd())
    demo = build_ui(svc)
    demo.queue(default_concurrency_limit=cfg.max_concurrent_runs * 2)
    demo.launch(server_name=a.host, server_port=a.port, theme=THEME, css=CSS, js=JS, head=LIGHT_HEAD, show_error=False, quiet=False)
