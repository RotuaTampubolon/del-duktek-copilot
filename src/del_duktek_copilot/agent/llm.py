"""Lapisan LLM: antarmuka netral + adapter Google Gemini (SDK resmi google-genai, model bawaan gemini-3.5-flash-lite)."""
from __future__ import annotations
import asyncio
import os
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Optional, Protocol

# gemini-2.5-flash dipensiunkan Google (API 404: "no longer available to new users"); penggantinya gemini-3.5-flash-lite.
# Ganti lewat variabel lingkungan DUKTEK_LLM_MODEL (sama dengan dasbor M5) tanpa mengubah kode.
DEFAULT_MODEL = os.environ.get("DUKTEK_LLM_MODEL", "gemini-3.5-flash-lite")
RETRYABLE_CODES = {429, 500, 503, 504}

@dataclass
class ToolSpec:
    name: str
    description: str
    schema: dict  # JSON Schema parameter (dari server MCP atau definisi lokal)
    read_only: bool = True  # False = alat yang mengubah data (dipakai gerbang persetujuan manusia, Milestone 5)


@dataclass
class ToolCall:
    name: str
    args: dict
    id: Optional[str] = None


@dataclass
class Message:
    role: str  # "user" | "model" | "tool"
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    name: str = ""          # untuk role "tool"
    response: Any = None    # untuk role "tool"
    call_id: Optional[str] = None
    raw: Any = None         # konten asli model (menjaga thought signature Gemini)


@dataclass
class LLMTurn:
    text: str = ""
    thoughts: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    raw: Any = None
    finish_reason: str = ""
    model_version: str = ""   # model yang BENAR-BENAR melayani (bisa berbeda dari yang diminta bila ada alias/rute otomatis)


class LLM(Protocol):
    async def generate(self, history: list[Message], tools: list[ToolSpec], system: str, allow_tools: bool = True) -> LLMTurn: ...

    # Opsional (Milestone 5). Bila ada, agen memakainya untuk streaming: mengalirkan ("delta", teks) berulang kali,
    # lalu tepat satu ("turn", LLMTurn). Bila tidak ada, agen jatuh kembali ke ``generate``.
    # async def generate_stream(self, history, tools, system, allow_tools=True) -> AsyncIterator[tuple[str, Any]]: ...


class GeminiLLM:
    def __init__(self, model: str = DEFAULT_MODEL, api_key: Optional[str] = None, client: Any = None,
                 max_retries: int = 3, backoff_s: float = 2.0, temperature: float = 0.2, include_thoughts: bool = True, seed: Optional[int] = None,
                 fallback_model: Optional[str] = None):
        if client is None:
            from google import genai
            key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
            if not key:
                raise RuntimeError("Set GEMINI_API_KEY (atau GOOGLE_API_KEY) sebelum memakai GeminiLLM.")
            client = genai.Client(api_key=key)
        self.client, self.model = client, model
        self.max_retries, self.backoff_s = max_retries, backoff_s
        self.temperature, self.include_thoughts, self.seed = temperature, include_thoughts, seed
        # Model cadangan (opsional). Dipakai hanya setelah semua percobaan ulang model utama gagal dengan galat sementara (429/5xx).
        self.fallback_model = fallback_model if fallback_model and fallback_model != model else None

    def _models(self) -> list[str]:
        return [self.model] + ([self.fallback_model] if self.fallback_model else [])

    # ---- konversi ----
    @staticmethod
    def to_contents(history: list[Message]) -> list:
        from google.genai import types

        contents: list = []
        pending_tool_parts: list = []

        def flush():
            nonlocal pending_tool_parts
            if pending_tool_parts:
                contents.append(types.Content(role="user", parts=pending_tool_parts))
                pending_tool_parts = []

        for m in history:
            if m.role == "tool":
                resp = m.response
                payload = resp if isinstance(resp, dict) and ("error" in resp or "output" in resp) else {"output": resp}
                pending_tool_parts.append(types.Part.from_function_response(name=m.name, response=payload))
                continue
            flush()
            if m.role == "user":
                contents.append(types.Content(role="user", parts=[types.Part(text=m.text)]))
            elif m.raw is not None:
                contents.append(m.raw)  # pertahankan konten asli (thought signature)
            else:
                parts = [types.Part(text=m.text)] if m.text else []
                parts += [types.Part.from_function_call(name=c.name, args=c.args) for c in m.tool_calls]
                contents.append(types.Content(role="model", parts=parts))
        flush()
        return contents

    @staticmethod
    def parse_response(resp: Any) -> LLMTurn:
        turn = LLMTurn(model_version=str(getattr(resp, "model_version", None) or ""))
        cands = getattr(resp, "candidates", None) or []
        if not cands or cands[0].content is None:
            fr = getattr(cands[0], "finish_reason", None) if cands else None
            turn.finish_reason = f"kosong:{fr}" if cands else "tanpa_kandidat"
            return turn
        cand = cands[0]
        turn.raw, turn.finish_reason = cand.content, str(cand.finish_reason or "")
        GeminiLLM._fill_from_parts(turn, cand.content.parts or [])
        return turn

    @staticmethod
    def _fill_from_parts(turn: LLMTurn, parts: list) -> None:
        """Isi teks, ringkasan pemikiran, dan panggilan alat pada ``turn`` dari daftar part konten model."""
        texts, thoughts = [], []
        for part in parts:
            if getattr(part, "function_call", None):
                fc = part.function_call
                turn.tool_calls.append(ToolCall(name=fc.name, args=dict(fc.args or {}), id=getattr(fc, "id", None)))
            elif getattr(part, "text", None):
                (thoughts if getattr(part, "thought", False) else texts).append(part.text)
        turn.text, turn.thoughts = "".join(texts).strip(), "\n".join(thoughts).strip()

    @staticmethod
    def _merge_parts(parts: list) -> list:
        """Gabungkan part teks polos yang berurutan (tanpa thought, tanda tangan, atau panggilan alat) agar riwayat ringkas."""
        merged: list = []
        for p in parts:
            plain = (getattr(p, "text", None) and not getattr(p, "thought", False) and not getattr(p, "function_call", None)
                     and not getattr(p, "thought_signature", None))
            prev = merged[-1] if merged else None
            prev_plain = (prev is not None and getattr(prev, "text", None) and not getattr(prev, "thought", False)
                          and not getattr(prev, "function_call", None) and not getattr(prev, "thought_signature", None))
            if plain and prev_plain:
                from google.genai import types
                merged[-1] = types.Part(text=prev.text + p.text)
            else:
                merged.append(p)
        return merged

    def _config(self, tools: list[ToolSpec], system: str, allow_tools: bool):
        from google.genai import types

        kwargs: dict = dict(
            system_instruction=system,
            temperature=self.temperature,
            thinking_config=types.ThinkingConfig(include_thoughts=self.include_thoughts),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),  # loop dikendalikan agen
        )

        if self.seed is not None:
            kwargs["seed"] = self.seed

        if tools:
            kwargs["tools"] = [types.Tool(function_declarations=[
                types.FunctionDeclaration(name=t.name, description=t.description, parameters_json_schema=t.schema) for t in tools
            ])]
            if not allow_tools:
                kwargs["tool_config"] = types.ToolConfig(function_calling_config=types.FunctionCallingConfig(mode="NONE"))
        return types.GenerateContentConfig(**kwargs)

    async def generate(self, history, tools, system, allow_tools=True) -> LLMTurn:
        contents, config = self.to_contents(history), self._config(tools, system, allow_tools)
        models = self._models()
        for mi, model in enumerate(models):
            for attempt in range(self.max_retries + 1):
                try:
                    resp = await self.client.aio.models.generate_content(model=model, contents=contents, config=config)
                    return self.parse_response(resp)
                except Exception as exc:  # noqa: BLE001
                    code = getattr(exc, "code", None)
                    if code in RETRYABLE_CODES and attempt < self.max_retries:
                        await asyncio.sleep(self.backoff_s * (2 ** attempt))
                        continue
                    if code in RETRYABLE_CODES and mi < len(models) - 1:
                        break  # percobaan ulang model utama habis: beralih ke model cadangan
                    raise
        raise AssertionError("tidak tercapai")

    async def generate_stream(self, history, tools, system, allow_tools=True) -> AsyncIterator[tuple[str, Any]]:
        """Streaming token. Mengalirkan ("delta", teks) lalu ("turn", LLMTurn).

        Ringkasan pemikiran model (part ``thought``) TIDAK pernah dialirkan ke pemanggil sebagai delta.
        Percobaan ulang dan peralihan ke model cadangan (429/5xx) hanya dilakukan sebelum ada teks yang dialirkan, agar pengguna tidak melihat teks ganda.
        """
        from google.genai import types

        contents, config = self.to_contents(history), self._config(tools, system, allow_tools)
        models = self._models()
        for mi, model in enumerate(models):
            for attempt in range(self.max_retries + 1):
                streamed = False
                try:
                    stream = await self.client.aio.models.generate_content_stream(model=model, contents=contents, config=config)
                    parts: list = []
                    model_version, finish = "", ""
                    async for chunk in stream:
                        model_version = model_version or str(getattr(chunk, "model_version", None) or "")
                        cands = getattr(chunk, "candidates", None) or []
                        if not cands:
                            continue
                        cand = cands[0]
                        finish = str(cand.finish_reason or finish)
                        if cand.content is None:
                            continue
                        for part in cand.content.parts or []:
                            parts.append(part)
                            if getattr(part, "text", None) and not getattr(part, "thought", False) and not getattr(part, "function_call", None):
                                streamed = True
                                yield "delta", part.text
                    turn = LLMTurn(model_version=model_version, finish_reason=finish)
                    merged = self._merge_parts(parts)
                    if not merged:
                        turn.finish_reason = f"kosong:{finish}" if finish else "tanpa_kandidat"
                    else:
                        turn.raw = types.Content(role="model", parts=merged)
                        self._fill_from_parts(turn, merged)
                    yield "turn", turn
                    return
                except Exception as exc:  # noqa: BLE001
                    code = getattr(exc, "code", None)
                    if code in RETRYABLE_CODES and attempt < self.max_retries and not streamed:
                        await asyncio.sleep(self.backoff_s * (2 ** attempt))
                        continue
                    if code in RETRYABLE_CODES and mi < len(models) - 1 and not streamed:
                        break  # model utama habis percobaan dan belum ada teks yang tampil: beralih ke model cadangan
                    raise


class ScriptedLLM:
    """LLM palsu untuk menguji alur kontrol agen secara deterministik. BUKAN bukti kualitas model."""

    def __init__(self, turns: list, stream_chunk: int = 0):
        """``stream_chunk`` > 0 mengaktifkan ``generate_stream`` (teks dipecah per N karakter) untuk menguji jalur streaming."""
        self._turns = list(turns)
        self.calls: list[dict] = []
        if stream_chunk > 0:
            self._stream_chunk = stream_chunk
            self.generate_stream = self._generate_stream

    async def generate(self, history, tools, system, allow_tools=True) -> LLMTurn:
        self.calls.append({"n_history": len(history), "tools": [t.name for t in tools], "allow_tools": allow_tools,
                           "last": history[-1] if history else None})
        if not self._turns:
            raise AssertionError("ScriptedLLM kehabisan giliran")
        t = self._turns.pop(0)
        return t(history) if callable(t) else t

    async def _generate_stream(self, history, tools, system, allow_tools=True):
        turn = await self.generate(history, tools, system, allow_tools)
        for i in range(0, len(turn.text), self._stream_chunk):
            await asyncio.sleep(0)
            yield "delta", turn.text[i:i + self._stream_chunk]
        yield "turn", turn
