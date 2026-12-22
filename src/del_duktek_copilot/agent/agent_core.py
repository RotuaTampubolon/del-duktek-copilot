"""Modul agen ReAct untuk Del-Duktek Copilot.

Siklus: Thought -> Action -> Observation, diulang sampai model menjawab tanpa memanggil alat.
Alat yang tersedia bagi model:
  - cari_dokumen  : RAG atas indeks ChromaDB (lokal, dijalankan agen)
  - alat MCP      : dimuat dinamis dari server FastMCP (cek_status_tiket, dst.)
Pengaman:
  - batas langkah (max_steps) dan pemutus loop (panggilan identik berulang)
  - koreksi diri: galat alat dikembalikan ke model sebagai observasi agar argumen diperbaiki
  - verifikasi sitasi + penolakan aman (lihat grounding.py), dengan satu kesempatan koreksi
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

from ..knowledge_base.hybrid_search import Retriever
from . import grounding as g
from .llm import LLM, LLMTurn, Message, ToolCall, ToolSpec

CARI_DOKUMEN = "cari_dokumen"
CARI_DOKUMEN_SPEC = ToolSpec(
    name=CARI_DOKUMEN,
    description=(
        "Cari potongan dokumen prosedur/SOP yang relevan di basis pengetahuan. Gunakan untuk pertanyaan tentang cara, "
        "prosedur, atau aturan. Hasil memuat chunk_id yang wajib dikutip."
    ),
    schema={
        "type": "object",
        "properties": {
            "kueri": {"type": "string", "minLength": 3, "maxLength": 300, "description": "Kalimat pencarian dalam bahasa Indonesia."},
            "jumlah": {"type": "integer", "minimum": 1, "maximum": 8, "description": "Jumlah potongan maksimum (default 4)."},
        },
        "required": ["kueri"],
        "additionalProperties": False,
    },
)
_PYDANTIC_URL = re.compile(r"\n?\s*For further information visit \S+")


@dataclass
class Step:
    index: int
    kind: str                      # "tool" | "koreksi"
    thought: str
    action: Optional[dict] = None  # {"name", "args", "via": "mcp"|"rag"}
    observation: Any = None
    is_error: bool = False
    cached: bool = False


@dataclass
class AgentResult:
    answer: str
    steps: list[Step]
    citations: list[dict]
    refused: bool
    grounding_ok: bool
    stopped_reason: str            # selesai | max_steps | loop_berulang | galat_alat_beruntun | llm_kosong
    n_llm_calls: int
    elapsed_s: float
    problems: list[str] = field(default_factory=list)
    models_used: list[str] = field(default_factory=list)   # model_version yang dilaporkan API
    clean_answer: str = ""                                  # jawaban tanpa peringatan sistem; dipakai sebagai riwayat multi-turn

    def to_json(self) -> dict:
        d = asdict(self)
        d.pop("clean_answer", None)   # duplikat ``answer``; tidak ikut transkrip
        return d


@dataclass
class AgentEvent:
    """Peristiwa yang dialirkan ``ReActAgent.run_stream`` (Milestone 5).

    type:
      llm_start            {call}                          panggilan LLM dimulai
      token                {text}                          potongan teks SEMENTARA (draf) dari model
      draft_reset          {rationale}                     draf ternyata alasan sebelum memanggil alat: kosongkan draf
      tool_start           {step, name, args, via, rationale, read_only}
      approval_required    {step, name, args}              agen menunggu keputusan manusia (hanya alat yang mengubah data)
      tool_end             {step, name, via, outcome, ok, cached, latency_s, observation}
                           outcome: ok | galat | cache | ditolak_pengguna
      grounding_correction {problems}                      jawaban gagal verifikasi sitasi; draf dibuang, model diminta memperbaiki
      final                {result: AgentResult}
    ``rationale`` hanya berisi teks yang memang ditulis model untuk pengguna (satu kalimat alasan pemilihan alat),
    BUKAN ringkasan pemikiran internal (``LLMTurn.thoughts``).
    """
    type: str
    data: dict = field(default_factory=dict)


@dataclass
class ApprovalRequest:
    step: int
    name: str
    args: dict


@dataclass
class ApprovalDecision:
    action: str = "approve"          # approve | reject | edit
    args: Optional[dict] = None      # argumen pengganti bila action == "edit"
    reason: str = ""                 # catatan pengguna (diteruskan ke model bila ditolak)


Approver = Callable[[ApprovalRequest], Awaitable[ApprovalDecision]]


class LLMTimeoutError(TimeoutError):
    """LLM tidak mengirim potongan respons dalam batas waktu."""


@dataclass
class _State:
    steps: list[Step] = field(default_factory=list)
    retrieved: dict[str, dict] = field(default_factory=dict)
    seen: dict[str, Any] = field(default_factory=dict)
    rag_called: bool = False
    op_used: bool = False
    tool_rounds: int = 0
    repeats: int = 0
    consec_errors: int = 0
    grounding_retries: int = 0
    llm_calls: int = 0
    models: list[str] = field(default_factory=list)
    texts: dict[str, str] = field(default_factory=dict)        # chunk_id -> teks (untuk panel sumber)
    meta: dict[str, dict] = field(default_factory=dict)        # chunk_id -> metadata tambahan dokumen
    prior: dict[str, dict] = field(default_factory=dict)       # sumber dari giliran sebelumnya pada sesi yang sama
    read_only: dict[str, bool] = field(default_factory=dict)


class ReActAgent:
    def __init__(self, llm: LLM, mcp_client: Any, retriever: Retriever, *, max_steps: int = 8, max_tool_errors: int = 3,
                 max_repeats: int = 2, max_grounding_retries: int = 1, tool_timeout_s: float = 20.0, k: int = 4,
                 system_prompt: str = g.SYSTEM_PROMPT, llm_timeout_s: float = 90.0):
        self.llm, self.mcp, self.retriever = llm, mcp_client, retriever
        self.max_steps, self.max_tool_errors, self.max_repeats = max_steps, max_tool_errors, max_repeats
        self.max_grounding_retries, self.tool_timeout_s, self.k = max_grounding_retries, tool_timeout_s, k
        self.system_prompt, self.llm_timeout_s = system_prompt, llm_timeout_s

    # ------------------------------------------------------------------ alat
    async def tool_specs(self) -> list[ToolSpec]:
        specs = [CARI_DOKUMEN_SPEC]
        for t in await self.mcp.list_tools():
            schema = getattr(t, "input_schema", None) or getattr(t, "inputSchema", {})
            ann = getattr(t, "annotations", None)
            ro = getattr(ann, "read_only_hint", None)
            if ro is None:  # SDK lama memakai camelCase
                ro = getattr(ann, "readOnlyHint", False)
            specs.append(ToolSpec(t.name, t.description or "", schema, read_only=bool(ro)))
        return specs

    async def _call_mcp(self, name: str, args: dict) -> tuple[Any, bool]:
        try:
            res = await asyncio.wait_for(self.mcp.call_tool(name, args, raise_on_error=False), self.tool_timeout_s)
        except asyncio.TimeoutError:
            return {"error": f"Alat {name} melewati batas waktu {self.tool_timeout_s:.0f} detik."}, True
        except Exception as exc:  # alat tak dikenal, koneksi putus, dsb.
            return {"error": f"{type(exc).__name__}: {str(exc)[:300]}"}, True
        text = " ".join(getattr(c, "text", "") for c in res.content).strip()
        if res.is_error:
            return {"error": _PYDANTIC_URL.sub("", text)[:600]}, True
        return (res.structured_content if res.structured_content is not None else {"teks": text}), False

    async def _cari_dokumen(self, args: dict, st: _State) -> tuple[Any, bool]:
        st.rag_called = True
        kueri, jumlah = args.get("kueri"), args.get("jumlah", self.k)
        extra = set(args) - {"kueri", "jumlah"}
        if extra:
            return {"error": f"Argumen tidak dikenal: {sorted(extra)}. Hanya 'kueri' dan 'jumlah'."}, True
        if not isinstance(kueri, str) or not 3 <= len(kueri.strip()) <= 300:
            return {"error": "Argumen 'kueri' wajib berupa teks 3-300 karakter."}, True
        if isinstance(jumlah, bool) or not isinstance(jumlah, int) or not 1 <= jumlah <= 8:
            return {"error": "Argumen 'jumlah' harus bilangan bulat 1-8."}, True
        try:
            outcome = await asyncio.wait_for(asyncio.to_thread(self.retriever.search, kueri.strip(), jumlah), self.tool_timeout_s * 3)
        except Exception as exc:  # noqa: BLE001
            return {"error": f"Pencarian dokumen gagal: {type(exc).__name__}: {str(exc)[:200]}"}, True
        gate = {"kemiripan_tertinggi": round(outcome.top_similarity, 4), "skor_leksikal_tertinggi": outcome.lexical_max,
                "keputusan_gerbang": outcome.reason}
        if not outcome.accepted or not outcome.hits:
            return {"ditemukan": False, **gate,
                    "pesan": "Tidak ada dokumen yang cukup relevan di basis pengetahuan.",
                    "saran": "Bila pertanyaan memang tentang TI, coba SATU kali lagi dengan istilah teknis berbeda; bila tetap tidak ditemukan, tolak."}, False
        rows = []
        for h in outcome.hits:
            row = {"chunk_id": h.chunk_id, "dokumen": h.document_title, "halaman": h.page_number,
                   "status_sumber": h.status_sumber, "kemiripan": h.similarity, "skor_leksikal": h.lexical_score, "teks": h.text}
            st.retrieved[h.chunk_id] = {k2: v for k2, v in row.items() if k2 != "teks"}
            st.texts[h.chunk_id], st.meta[h.chunk_id] = h.text, dict(getattr(h, "extra", None) or {})
            rows.append(row)
        return {"ditemukan": True, **gate, "hasil": rows}, False

    async def _act(self, tc: ToolCall, st: _State) -> tuple[Any, bool, bool]:
        key = tc.name + json.dumps(tc.args, sort_keys=True, ensure_ascii=False, default=str)
        if key in st.seen:  # pemutus loop + perlindungan tindakan tulis ganda
            st.repeats += 1
            return {"catatan": "Panggilan identik sudah dilakukan; gunakan hasil sebelumnya, jangan ulangi.",
                    "hasil_sebelumnya": st.seen[key]}, False, True
        if tc.name == CARI_DOKUMEN:
            obs, err = await self._cari_dokumen(tc.args, st)
        else:
            obs, err = await self._call_mcp(tc.name, tc.args)
            st.op_used = st.op_used or not err
        st.seen[key] = obs
        return obs, err, False

    # ------------------------------------------------------------------ loop
    @staticmethod
    def _thought(turn: LLMTurn) -> str:
        return turn.thoughts or turn.text or "(model tidak mengeluarkan ringkasan pemikiran)"

    def _finish(self, text: str, st: _State, stopped: str, t0: float) -> AgentResult:
        report = g.verify_answer(text, set(st.retrieved), st.rag_called, st.op_used, prior_ids=set(st.prior))
        clean = g.strip_marker(text)
        answer = clean
        problems = list(report.problems)
        if not report.ok:
            answer += "\n\n[Peringatan sistem: jawaban ini gagal verifikasi sitasi — " + " ".join(report.problems) + "]"
        cites = []
        for c in report.cited_ids:
            if c in st.retrieved:
                cites.append({"chunk_id": c, **st.retrieved[c], "teks": st.texts.get(c, ""), "meta": st.meta.get(c, {})})
            elif c in st.prior:
                cites.append({"chunk_id": c, **st.prior[c]})
        return AgentResult(answer, st.steps, cites, report.refused, report.ok, stopped, st.llm_calls, round(time.time() - t0, 3),
                           problems, list(st.models), clean)

    # ------------------------------------------------------------------ streaming LLM
    async def _turn_stream(self, history, tools, st: _State, allow_tools: bool = True) -> AsyncIterator[tuple[str, Any]]:
        """Alirkan ("delta", teks) lalu ("turn", LLMTurn). Memakai ``generate_stream`` bila LLM menyediakannya."""
        st.llm_calls += 1
        gen = getattr(self.llm, "generate_stream", None)
        if gen is None:
            try:
                turn = await asyncio.wait_for(self.llm.generate(history, tools, self.system_prompt, allow_tools=allow_tools), self.llm_timeout_s)
            except asyncio.TimeoutError as exc:
                raise LLMTimeoutError(f"LLM tidak merespons dalam {self.llm_timeout_s:.0f} detik.") from exc
            if turn.text and not turn.tool_calls:
                yield "delta", turn.text
        else:
            it = gen(history, tools, self.system_prompt, allow_tools=allow_tools).__aiter__()
            turn = None
            try:
                while True:
                    try:
                        kind, payload = await asyncio.wait_for(it.__anext__(), self.llm_timeout_s)
                    except StopAsyncIteration:
                        break
                    except asyncio.TimeoutError as exc:
                        raise LLMTimeoutError(f"LLM tidak mengirim respons dalam {self.llm_timeout_s:.0f} detik.") from exc
                    if kind == "delta":
                        yield "delta", payload
                    else:
                        turn = payload
            finally:
                aclose = getattr(it, "aclose", None)
                if aclose is not None:
                    try:
                        await aclose()
                    except Exception:  # noqa: BLE001 - penutupan generator tidak boleh menutupi galat asli
                        pass
            if turn is None:
                raise RuntimeError("Aliran LLM berakhir tanpa giliran akhir.")
        if turn.model_version and turn.model_version not in st.models:
            st.models.append(turn.model_version)
        yield "turn", turn

    # ------------------------------------------------------------------ loop
    async def run_stream(self, user_input: str, *, history: Optional[Sequence[Message]] = None,
                         known_sources: Optional[Mapping[str, dict]] = None,
                         approver: Optional[Approver] = None) -> AsyncIterator[AgentEvent]:
        """Jalankan satu giliran percakapan dan alirkan peristiwa (lihat ``AgentEvent``).

        ``history``       : pesan giliran-giliran sebelumnya pada SESI YANG SAMA (user/model teks). Tidak diubah.
        ``known_sources`` : sumber yang diambil pada giliran sebelumnya (chunk_id -> entri); sah untuk dikutip lagi.
        ``approver``      : bila diberikan, alat yang mengubah data baru dijalankan setelah manusia menyetujui.
        Peristiwa terakhir selalu ``final``. Galat LLM tidak ditangkap di sini (dipropagasikan ke pemanggil).
        """
        t0, st = time.time(), _State(prior={k2: dict(v) for k2, v in (known_sources or {}).items()})
        tools = await self.tool_specs()
        st.read_only = {t.name: t.read_only for t in tools}
        messages = [*(history or []), Message("user", text=user_input)]
        force: Optional[str] = None
        final_text = ""
        while True:
            if st.tool_rounds >= self.max_steps:
                force = "max_steps"
                break
            yield AgentEvent("llm_start", {"call": st.llm_calls + 1})
            turn: Optional[LLMTurn] = None
            streamed = False
            async for kind, payload in self._turn_stream(messages, tools, st):
                if kind == "delta":
                    streamed = True
                    yield AgentEvent("token", {"text": payload})
                else:
                    turn = payload
            assert turn is not None
            messages.append(Message("model", text=turn.text, tool_calls=turn.tool_calls, raw=turn.raw))
            if turn.tool_calls:
                if streamed:
                    yield AgentEvent("draft_reset", {"rationale": turn.text})
                st.tool_rounds += 1
                for i, tc in enumerate(turn.tool_calls):
                    step_no = len(st.steps) + 1
                    via = "rag" if tc.name == CARI_DOKUMEN else "mcp"
                    read_only = st.read_only.get(tc.name, via == "rag")
                    rationale = turn.text if i == 0 and turn.text else "(model tidak menuliskan alasan)"
                    thought = self._thought(turn) if i == 0 else "(panggilan paralel pada giliran yang sama)"
                    args, outcome_override, user_note = tc.args, None, ""
                    key = tc.name + json.dumps(tc.args, sort_keys=True, ensure_ascii=False, default=str)
                    if approver is not None and not read_only and key not in st.seen:
                        yield AgentEvent("approval_required", {"step": step_no, "name": tc.name, "args": tc.args})
                        decision = await approver(ApprovalRequest(step_no, tc.name, tc.args))
                        if decision.action == "reject":
                            outcome_override, user_note = "ditolak_pengguna", decision.reason
                        elif decision.action == "edit" and decision.args is not None:
                            args = decision.args
                    yield AgentEvent("tool_start", {"step": step_no, "name": tc.name, "args": args, "via": via,
                                                    "rationale": rationale, "read_only": read_only})
                    t1 = time.time()
                    if outcome_override == "ditolak_pengguna":
                        obs, err, cached = {"dibatalkan_pengguna": True, "alasan_pengguna": user_note or "(tanpa alasan)",
                                            "pesan": "PENGGUNA sendiri yang menolak tindakan ini (bukan sistem, bukan aturan bisnis), dan tidak ada data yang diubah. "
                                                     "Sampaikan persis itu, jangan menambah klaim status atau aturan yang tidak ada di hasil alat. "
                                                     "Jangan ulangi tindakan yang sama; tanyakan apa yang ingin diubah pengguna."}, False, False
                    else:
                        obs, err, cached = await self._act(ToolCall(tc.name, args, tc.id), st)
                    latency = round(time.time() - t1, 3)
                    outcome = outcome_override or ("galat" if err else ("cache" if cached else "ok"))
                    st.steps.append(Step(step_no, "tool", thought, {"name": tc.name, "args": args, "via": via}, obs, err, cached))
                    response = {"error": obs["error"]} if err else {"output": obs}
                    if args != tc.args and outcome_override is None:
                        # Pengguna menyunting argumen sebelum menyetujui. Riwayat model masih memuat panggilan ASLI, jadi tanpa catatan ini
                        # model menulis jawaban dari argumen usulannya sendiri (S7: judul asli, bukan hasil sunting).
                        response = {**response, "disunting_pengguna": True, "argumen_yang_dijalankan": args,
                                    "pesan": "Pengguna menyunting argumen sebelum menyetujui. Alat dijalankan dengan 'argumen_yang_dijalankan', "
                                             "BUKAN dengan argumen yang Anda usulkan. Gunakan nilai itu saat menjawab."}
                    messages.append(Message("tool", name=tc.name, call_id=tc.id, response=response))
                    st.consec_errors = st.consec_errors + 1 if err else 0
                    yield AgentEvent("tool_end", {"step": step_no, "name": tc.name, "via": via, "outcome": outcome, "ok": not err,
                                                  "cached": cached, "latency_s": latency, "observation": obs})
                if st.repeats >= self.max_repeats:
                    force = "loop_berulang"
                    break
                if st.consec_errors > self.max_tool_errors:
                    force = "galat_alat_beruntun"
                    break
                continue
            if not turn.text:
                final_text, force = "Maaf, model tidak menghasilkan jawaban. Silakan coba lagi.", "llm_kosong"
                break
            report = g.verify_answer(turn.text, set(st.retrieved), st.rag_called, st.op_used, prior_ids=set(st.prior))
            if report.ok or st.grounding_retries >= self.max_grounding_retries:
                final_text = turn.text
                break
            st.grounding_retries += 1
            st.steps.append(Step(len(st.steps) + 1, "koreksi", self._thought(turn), None, report.problems, True))
            yield AgentEvent("grounding_correction", {"problems": list(report.problems)})
            messages.append(Message("user", text=g.correction_message(report)))
        if force == "llm_kosong":
            yield AgentEvent("final", {"result": self._finish(final_text, st, "llm_kosong", t0)})
            return
        if force:
            messages.append(Message("user", text="Batas penggunaan alat tercapai. Berikan jawaban akhir hanya berdasarkan informasi yang sudah diperoleh; "
                                                 "jika belum cukup, katakan apa yang belum diketahui. Pertahankan aturan sitasi."))
            yield AgentEvent("llm_start", {"call": st.llm_calls + 1})
            turn = None
            async for kind, payload in self._turn_stream(messages, tools, st, allow_tools=False):
                if kind == "delta":
                    yield AgentEvent("token", {"text": payload})
                else:
                    turn = payload
            final_text = (turn.text if turn else "") or "Maaf, batas langkah tercapai sebelum jawaban lengkap diperoleh."
        yield AgentEvent("final", {"result": self._finish(final_text, st, force or "selesai", t0)})

    async def run(self, user_input: str, *, history: Optional[Sequence[Message]] = None,
                  known_sources: Optional[Mapping[str, dict]] = None) -> AgentResult:
        """Versi tanpa streaming (Milestone 4): habiskan aliran peristiwa dan kembalikan hasil akhir."""
        result: Optional[AgentResult] = None
        async for ev in self.run_stream(user_input, history=history, known_sources=known_sources):
            if ev.type == "final":
                result = ev.data["result"]
        assert result is not None
        return result


def turn_messages(user_input: str, result: AgentResult) -> list[Message]:
    """Pasangan pesan yang disimpan sebagai riwayat sesi setelah satu giliran selesai (teks saja, tanpa panggilan alat)."""
    return [Message("user", text=user_input), Message("model", text=result.clean_answer or result.answer)]


def format_trace(result: AgentResult, max_obs_chars: int = 700) -> str:
    """Jejak Thought/Action/Observation dalam teks, untuk laporan transkrip."""
    lines: list[str] = []
    for s in result.steps:
        if s.kind == "koreksi":
            lines.append(f"[Langkah {s.index}] KOREKSI GROUNDING — Thought: {s.thought}\n    Verifikasi: {'; '.join(s.observation)}")
            continue
        obs = json.dumps(s.observation, ensure_ascii=False)
        obs = obs if len(obs) <= max_obs_chars else obs[:max_obs_chars] + " …(dipotong)"
        flag = " [GALAT]" if s.is_error else (" [CACHE: panggilan identik]" if s.cached else "")
        lines.append(f"[Langkah {s.index}] Thought: {s.thought}\n    Action: {s.action['name']}({json.dumps(s.action['args'], ensure_ascii=False)}) via {s.action['via']}\n    Observation{flag}: {obs}")
    lines.append(f"[Final] ({result.stopped_reason}; grounding_ok={result.grounding_ok}; refused={result.refused}; {result.n_llm_calls} panggilan LLM; model={','.join(result.models_used) or 'tidak dilaporkan'})\n    {result.answer}")
    if result.citations:
        lines.append("    Sumber terverifikasi: " + "; ".join(f"{c['chunk_id']} ({c['dokumen']}, hal. {c['halaman']})" for c in result.citations))
    return "\n".join(lines)
