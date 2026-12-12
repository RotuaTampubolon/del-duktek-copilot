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

    def to_json(self) -> dict:
        return asdict(self)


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


class ReActAgent:
    def __init__(self, llm: LLM, mcp_client: Any, retriever: Retriever, *, max_steps: int = 8, max_tool_errors: int = 3,
                 max_repeats: int = 2, max_grounding_retries: int = 1, tool_timeout_s: float = 20.0, k: int = 4,
                 system_prompt: str = g.SYSTEM_PROMPT):
        self.llm, self.mcp, self.retriever = llm, mcp_client, retriever
        self.max_steps, self.max_tool_errors, self.max_repeats = max_steps, max_tool_errors, max_repeats
        self.max_grounding_retries, self.tool_timeout_s, self.k = max_grounding_retries, tool_timeout_s, k
        self.system_prompt = system_prompt

    # ------------------------------------------------------------------ alat
    async def tool_specs(self) -> list[ToolSpec]:
        specs = [CARI_DOKUMEN_SPEC]
        for t in await self.mcp.list_tools():
            schema = getattr(t, "input_schema", None) or getattr(t, "inputSchema", {})
            specs.append(ToolSpec(t.name, t.description or "", schema))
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
    async def _generate(self, history, tools, st: _State, allow_tools: bool = True) -> LLMTurn:
        st.llm_calls += 1
        turn = await self.llm.generate(history, tools, self.system_prompt, allow_tools=allow_tools)
        if turn.model_version and turn.model_version not in st.models:
            st.models.append(turn.model_version)
        return turn

    @staticmethod
    def _thought(turn: LLMTurn) -> str:
        return turn.thoughts or turn.text or "(model tidak mengeluarkan ringkasan pemikiran)"

    def _finish(self, text: str, st: _State, stopped: str, t0: float) -> AgentResult:
        report = g.verify_answer(text, set(st.retrieved), st.rag_called, st.op_used)
        answer = g.strip_marker(text)
        problems = list(report.problems)
        if not report.ok:
            answer += "\n\n[Peringatan sistem: jawaban ini gagal verifikasi sitasi — " + " ".join(report.problems) + "]"
        cites = [{"chunk_id": c, **st.retrieved[c]} for c in report.cited_ids if c in st.retrieved]
        return AgentResult(answer, st.steps, cites, report.refused, report.ok, stopped, st.llm_calls, round(time.time() - t0, 3), problems, list(st.models))

    async def run(self, user_input: str) -> AgentResult:
        t0, st = time.time(), _State()
        tools = await self.tool_specs()
        history = [Message("user", text=user_input)]
        force: Optional[str] = None
        final_text = ""
        while True:
            if st.tool_rounds >= self.max_steps:
                force = "max_steps"
                break
            turn = await self._generate(history, tools, st)
            history.append(Message("model", text=turn.text, tool_calls=turn.tool_calls, raw=turn.raw))
            if turn.tool_calls:
                st.tool_rounds += 1
                for i, tc in enumerate(turn.tool_calls):
                    obs, err, cached = await self._act(tc, st)
                    via = "rag" if tc.name == CARI_DOKUMEN else "mcp"
                    st.steps.append(Step(len(st.steps) + 1, "tool", self._thought(turn) if i == 0 else "(panggilan paralel pada giliran yang sama)",
                                         {"name": tc.name, "args": tc.args, "via": via}, obs, err, cached))
                    history.append(Message("tool", name=tc.name, call_id=tc.id, response={"error": obs["error"]} if err else {"output": obs}))
                    st.consec_errors = st.consec_errors + 1 if err else 0
                if st.repeats >= self.max_repeats:
                    force = "loop_berulang"
                    break
                if st.consec_errors > self.max_tool_errors:
                    force = "galat_alat_beruntun"
                    break
                continue
            if not turn.text:
                return self._finish("Maaf, model tidak menghasilkan jawaban. Silakan coba lagi.", st, "llm_kosong", t0)
            report = g.verify_answer(turn.text, set(st.retrieved), st.rag_called, st.op_used)
            if report.ok or st.grounding_retries >= self.max_grounding_retries:
                final_text = turn.text
                break
            st.grounding_retries += 1
            st.steps.append(Step(len(st.steps) + 1, "koreksi", self._thought(turn), None, report.problems, True))
            history.append(Message("user", text=g.correction_message(report)))
        if force:
            history.append(Message("user", text="Batas penggunaan alat tercapai. Berikan jawaban akhir hanya berdasarkan informasi yang sudah diperoleh; "
                                                "jika belum cukup, katakan apa yang belum diketahui. Pertahankan aturan sitasi."))
            turn = await self._generate(history, tools, st, allow_tools=False)
            final_text = turn.text or "Maaf, batas langkah tercapai sebelum jawaban lengkap diperoleh."
        return self._finish(final_text, st, force or "selesai", t0)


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
