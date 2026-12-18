"""Penyimpanan sesi di sisi server. Setiap sesi memiliki riwayat, sumber, dan kunci sendiri; tidak ada keadaan percakapan
yang disimpan pada objek bersama (agen, retriever, klien MCP), sehingga konteks tidak dapat bocor antar-sesi."""
from __future__ import annotations

import asyncio
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from ..agent.llm import Message


@dataclass
class TurnRecord:
    user: str
    answer: str                    # jawaban yang ditampilkan (boleh memuat peringatan sistem)
    clean_answer: str              # jawaban tanpa peringatan; inilah yang masuk riwayat model
    sources: list[dict] = field(default_factory=list)
    trace: list[dict] = field(default_factory=list)
    stopped_reason: str = ""
    grounding_ok: bool = True
    elapsed_s: float = 0.0
    models: list[str] = field(default_factory=list)
    refused: bool = False


@dataclass
class PendingApproval:
    request: Any
    future: "asyncio.Future"


@dataclass
class ChatSession:
    id: str
    created: float
    last_used: float
    turns: list[TurnRecord] = field(default_factory=list)
    known_sources: dict[str, dict] = field(default_factory=dict)
    source_numbers: dict[str, int] = field(default_factory=dict)   # chunk_id -> nomor rujukan [n], stabil sepanjang sesi
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    pending: Optional[PendingApproval] = None
    feedback: dict[int, Optional[bool]] = field(default_factory=dict)   # indeks giliran -> True (suka) / False (tidak suka)

    def number_for(self, chunk_id: str) -> int:
        """Nomor rujukan sumber untuk tampilan. Diberikan saat pertama kali dibutuhkan dan tidak berubah lagi dalam sesi,
        sehingga [1] pada jawaban lama tetap menunjuk sumber yang sama dengan panel sumber."""
        if chunk_id not in self.source_numbers:
            self.source_numbers[chunk_id] = len(self.source_numbers) + 1
        return self.source_numbers[chunk_id]

    def history_messages(self, max_turns: int) -> list[Message]:
        msgs: list[Message] = []
        for t in self.turns[-max_turns:]:
            msgs += [Message("user", text=t.user), Message("model", text=t.clean_answer or t.answer)]
        return msgs

    def commit_turn(self, record: TurnRecord) -> None:
        self.turns.append(record)
        for s in record.sources:
            self.known_sources[s["chunk_id"]] = s

    def drop_last_turn(self) -> Optional[TurnRecord]:
        """Dipakai untuk 'batalkan' dan 'ulangi' (Tahap 4). Sumber dihitung ulang dari giliran yang tersisa."""
        if not self.turns:
            return None
        rec = self.turns.pop()
        self.feedback.pop(len(self.turns), None)
        self.known_sources = {s["chunk_id"]: s for t in self.turns for s in t.sources}
        self.source_numbers = {k: v for k, v in self.source_numbers.items() if k in self.known_sources}
        return rec


class SessionStore:
    """Sesi dibatasi jumlah (LRU) dan umur (TTL) agar memori tidak tumbuh tanpa batas."""

    def __init__(self, max_sessions: int = 200, ttl_s: float = 7200.0, clock: Callable[[], float] = time.monotonic):
        self.max_sessions, self.ttl_s, self._clock = max_sessions, ttl_s, clock
        self._items: "OrderedDict[str, ChatSession]" = OrderedDict()
        self._mu = threading.Lock()

    def _expire(self) -> None:
        now = self._clock()
        for sid in [k for k, s in self._items.items() if now - s.last_used > self.ttl_s and not s.lock.locked()]:
            del self._items[sid]

    def create(self, sid: Optional[str] = None) -> ChatSession:
        with self._mu:
            self._expire()
            sid = sid or uuid.uuid4().hex
            if sid in self._items:
                return self.get(sid, _locked=True)  # type: ignore[return-value]
            while len(self._items) >= self.max_sessions:
                victim = next((k for k, s in self._items.items() if not s.lock.locked()), None)
                if victim is None:
                    break
                del self._items[victim]
            now = self._clock()
            self._items[sid] = ChatSession(sid, now, now)
            return self._items[sid]

    def get(self, sid: Optional[str], _locked: bool = False) -> Optional[ChatSession]:
        if not sid:
            return None
        if not _locked:
            self._mu.acquire()
        try:
            self._expire()
            s = self._items.get(sid)
            if s is not None:
                s.last_used = self._clock()
                self._items.move_to_end(sid)
            return s
        finally:
            if not _locked:
                self._mu.release()

    def delete(self, sid: str) -> bool:
        with self._mu:
            return self._items.pop(sid, None) is not None

    def __len__(self) -> int:
        with self._mu:
            return len(self._items)
