"""Dasbor web Gradio (gr.Blocks + gr.Chatbot) di atas CopilotService.

UI tidak memegang keadaan percakapan: ``gr.State`` hanya berisi ID sesi, sedangkan riwayat, sumber, dan persetujuan ada pada
ChatSession di server. Semua handler adalah ``async`` agar berjalan di event loop yang sama dengan klien MCP dan future
persetujuan (handler sinkron dijalankan Gradio di thread lain dan tidak aman untuk future asyncio).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, AsyncIterator, Optional

import gradio as gr

from ..agent.agent_core import AgentEvent, ApprovalDecision
from .config import AppConfig, ConfigError
from .render import (CSS, answer_footer, num, render_answer, render_approval, render_chips, render_sources, render_status, render_trace)
from .service import CopilotService, trace_entry

EXAMPLES = [
    "Bagaimana prosedur penanganan gangguan jaringan lokal menurut dokumen?",
    "Cek status tiket TKT-0003 dan hitung batas SLA-nya.",
    "Siapa teknisi jaringan dengan beban kerja paling ringan saat ini?",
    "Tolong buatkan tiket: Printer lab 3 mati total, kategori perangkat, prioritas sedang, pelapor Budi, deskripsi: printer tidak menyala sejak pagi.",
    "Bagaimana resep rendang dan takaran bumbunya?",
]
PLACEHOLDER = ("### Del-Duktek Copilot\nAsisten dukungan TI Institut Teknologi Del.\n\n"
               "- **Tanya prosedur**: dijawab dari dokumen dengan sitasi `[n]` yang bisa Anda periksa di panel *Sumber*.\n"
               "- **Minta tindakan** pada tiket, teknisi, atau jadwal: tindakan yang mengubah data **menunggu persetujuan Anda**.\n"
               "- Panel *Jejak agen* dan *Status sistem* menunjukkan apa yang dikerjakan agen dan alat mana yang aktif.")


def snap(history: list[dict]) -> list[dict]:
    """Salinan riwayat untuk dikirim ke UI, agar pembaruan yang sudah dikirim tidak ikut berubah saat riwayat diubah lagi."""
    return [dict(m) for m in history]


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

    def _header_html(self) -> str:
        return ('<div class="dd-head"><div><h1>Del-Duktek Copilot</h1><div class="dd-sub">Agen ReAct + MCP + basis pengetahuan hibrida, '
                'Institut Teknologi Del</div></div></div>')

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
        history = [dict(m) for m in (history or [])]
        text = (message or "").strip()
        if not text:
            gr.Warning("Pesan kosong. Ketik pertanyaan atau perintah Anda.")
            return
        if self.svc.sessions.get(sid) is None:
            if history:
                gr.Warning("Sesi sebelumnya sudah kedaluwarsa di server; percakapan dimulai dari awal.")
            history, sid = [], self.svc.new_session()
        session = self.svc.sessions.get(sid)
        assert session is not None
        history += [{"role": "user", "content": text}, {"role": "assistant", "content": "⏳ Memproses…"}]
        busy = {self.sid: sid, self.chatbot: snap(history), self.txt: gr.update(value="", interactive=False), self.send: gr.update(interactive=False),
                self.stop: gr.update(interactive=True), self.approval_box: gr.update(visible=False)}
        yield busy

        draft, status_line = "", "⏳ Menganalisis pertanyaan…"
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
                    status_line = "⏳ Menyusun jawaban dari hasil alat…"
                history[-1]["content"] = compose()
                out = {self.chatbot: snap(history)}
            elif ev.type == "token":
                draft += ev.data["text"]
                history[-1]["content"] = compose()
                out = {self.chatbot: snap(history)}
            elif ev.type == "draft_reset":
                draft = ""
                status_line = "🔧 Memilih alat…"
                history[-1]["content"] = status_line
                out = {self.chatbot: snap(history)}
            elif ev.type in ("approval_required", "tool_start", "tool_end", "grounding_correction"):
                entry = trace_entry(ev)
                if entry:
                    live["trace"].append(entry)
                out = {self.trace_html: render_trace(self._history_view(sid), live=live), self.status_html: self._status_html()}
                if ev.type == "approval_required":
                    status_line = "✋ Menunggu persetujuan Anda untuk tindakan yang mengubah data."
                    history[-1]["content"] = status_line
                    out.update({self.chatbot: snap(history), self.approval_box: gr.update(visible=True),
                                self.approval_info: render_approval(ev.data["name"], tool_desc.get(ev.data["name"], ""), self.cfg.approval_timeout_s),
                                self.args_box: json.dumps(ev.data["args"], ensure_ascii=False, indent=2, default=str),
                                self.reason_box: ""})
                elif ev.type == "tool_start":
                    status_line = f"🔧 Menjalankan alat `{ev.data['name']}`…"
                    history[-1]["content"] = status_line
                    out.update({self.chatbot: snap(history), self.approval_box: gr.update(visible=False)})
                elif ev.type == "tool_end":
                    obs = ev.data.get("observation")
                    if ev.data.get("via") == "rag" and isinstance(obs, dict):
                        live.setdefault("ids", set()).update(r["chunk_id"] for r in obs.get("hasil", []) if isinstance(r, dict) and "chunk_id" in r)
                    status_line = "⏳ Menyusun jawaban dari hasil alat…"
                else:
                    draft = ""
                    status_line = "🔍 Memeriksa sitasi dan memperbaiki jawaban…"
                    history[-1]["content"] = status_line
                    out[self.chatbot] = history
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
                history[-1]["content"] = f"⚠️ {ev.data['message']}"
                out = {self.chatbot: snap(history), self.approval_box: gr.update(visible=False), self.status_html: self._status_html(),
                       self.trace_html: render_trace(self._history_view(sid), live=live if live["trace"] else None)}
            if out:
                yield out
        yield {self.txt: gr.update(interactive=True), self.send: gr.update(interactive=True), self.stop: gr.update(interactive=False),
               self.approval_box: gr.update(visible=False), self.status_html: self._status_html()}

    async def on_stop(self, history: Optional[list], sid: Optional[str]) -> dict:
        history = [dict(m) for m in (history or [])]
        if history and history[-1].get("role") == "assistant" and "⏹" not in str(history[-1].get("content")):
            partial = str(history[-1].get("content") or "")
            partial = "" if partial.startswith(("⏳", "🔧", "🔍", "✋")) else partial + "\n\n"
            history[-1]["content"] = partial + "⏹ _Dihentikan oleh pengguna. Giliran ini tidak masuk ke konteks percakapan._"
        return {self.chatbot: snap(history), self.txt: gr.update(interactive=True), self.send: gr.update(interactive=True),
                self.stop: gr.update(interactive=False), self.approval_box: gr.update(visible=False), self.status_html: self._status_html()}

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
            return {}
        return self._decide(sid, ApprovalDecision("edit", args=args))

    async def on_reject(self, sid: Optional[str], reason: str) -> dict:
        return self._decide(sid, ApprovalDecision("reject", reason=(reason or "").strip() or "Ditolak oleh pengguna."))

    async def on_new_session(self, sid: Optional[str]) -> dict:
        if sid:
            self.svc.sessions.delete(sid)
        new = self.svc.new_session()
        return {self.sid: new, self.chatbot: [], self.sources_html: self._sources_view(new), self.trace_html: render_trace([]),
                self.txt: gr.update(value="", interactive=True), self.send: gr.update(interactive=True), self.stop: gr.update(interactive=False),
                self.approval_box: gr.update(visible=False), self.status_html: self._status_html()}

    # ------------------------------------------------------------------ tata letak
    def build(self) -> gr.Blocks:
        cfg = self.cfg
        with gr.Blocks(title="Del-Duktek Copilot", fill_width=True, analytics_enabled=False) as demo:
            self.sid = gr.State(None)
            gr.HTML(self._header_html())
            self.chips = gr.HTML(render_chips(self.svc.status()["health"]))
            with gr.Row(equal_height=False):
                with gr.Column(scale=3, min_width=360):
                    with gr.Group(visible=False, elem_id="dd-approval") as self.approval_box:
                        self.approval_info = gr.HTML()
                        self.args_box = gr.Textbox(label="Argumen alat (JSON, dapat disunting)", lines=7, max_lines=14, interactive=True)
                        self.reason_box = gr.Textbox(label="Alasan menolak (opsional)", lines=1, interactive=True)
                        with gr.Row():
                            self.btn_approve = gr.Button("✅ Setujui", variant="primary")
                            self.btn_edit = gr.Button("✏️ Setujui dengan argumen yang disunting")
                            self.btn_reject = gr.Button("⛔ Tolak", variant="stop")
                    self.chatbot = gr.Chatbot(label="Percakapan", height=520, placeholder=PLACEHOLDER, layout="bubble", autoscroll=True,
                                              render_markdown=True, sanitize_html=True, buttons=["copy"], elem_id="dd-chat")
                    with gr.Row():
                        self.txt = gr.Textbox(show_label=False, placeholder="Tulis pertanyaan atau perintah, lalu tekan Enter…", lines=1, max_lines=6,
                                              max_length=cfg.max_input_chars, scale=8, container=False, autofocus=True)
                        self.send = gr.Button("Kirim", variant="primary", scale=1, min_width=90)
                        self.stop = gr.Button("Hentikan", variant="stop", scale=1, min_width=90, interactive=False)
                    with gr.Row():
                        self.new_btn = gr.Button("🗑️ Sesi baru", size="sm")
                    gr.Examples(examples=EXAMPLES, inputs=self.txt, label="Contoh pertanyaan", examples_per_page=5)
                with gr.Column(scale=2, min_width=340):
                    with gr.Tabs():
                        with gr.Tab("📚 Sumber"):
                            self.sources_html = gr.HTML(self._sources_view(None))
                        with gr.Tab("🧭 Jejak agen"):
                            with gr.Accordion("Jejak eksekusi agen (alasan, alat, argumen, hasil)", open=True):
                                self.trace_html = gr.HTML(render_trace([]))
                        with gr.Tab("🛠️ Status sistem"):
                            self.status_html = gr.HTML(self._status_html())
                            self.refresh = gr.Button("Segarkan status", size="sm")
            self.timer = gr.Timer(3.0)

            submit_outputs = [self.sid, self.chatbot, self.txt, self.send, self.stop, self.approval_box, self.approval_info, self.args_box, self.reason_box,
                              self.sources_html, self.trace_html, self.status_html]
            ev_submit = self.txt.submit(self.on_submit, [self.txt, self.chatbot, self.sid], submit_outputs, concurrency_limit=None,
                                        show_progress="hidden", api_name="kirim")
            ev_click = self.send.click(self.on_submit, [self.txt, self.chatbot, self.sid], submit_outputs, concurrency_limit=None,
                                       show_progress="hidden", api_name=False)
            ctrl = [self.chatbot, self.txt, self.send, self.stop, self.approval_box, self.status_html]
            self.stop.click(self.on_stop, [self.chatbot, self.sid], ctrl, cancels=[ev_submit, ev_click], show_progress="hidden", api_name=False)
            self.new_btn.click(self.on_new_session, [self.sid], [self.sid, self.chatbot, self.sources_html, self.trace_html, self.txt, self.send, self.stop,
                                                                 self.approval_box, self.status_html],
                               cancels=[ev_submit, ev_click], show_progress="hidden", api_name="sesi_baru")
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


# Font sistem saja: demo langsung tidak boleh bergantung pada akses internet ke layanan font.
THEME = gr.themes.Soft(primary_hue="blue", neutral_hue="slate", font=["ui-sans-serif", "system-ui", "Segoe UI", "sans-serif"])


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
    demo.launch(server_name=a.host, server_port=a.port, theme=THEME, css=CSS, show_error=False, quiet=False)
