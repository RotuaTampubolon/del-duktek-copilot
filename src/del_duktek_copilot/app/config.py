"""Konfigurasi aplikasi M5 dari variabel lingkungan (awalan DUKTEK_), dengan bawaan yang konsisten dengan keputusan M4.

Bawaan embedding dan ambang sengaja eksplisit di sini, tidak mewarisi bawaan kode M3 (e5-large, 0,8171), karena indeks
yang dibangun dan dikalibrasi pada M4 memakai e5-base dengan ambang 0,8323 (lihat docs/m4).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Mapping


class ConfigError(ValueError):
    """Nilai variabel lingkungan tidak valid."""


@dataclass(frozen=True)
class AppConfig:
    persist_dir: Path = Path("results/chroma-e5-base")
    collection: str = "duktek-corpus"
    chunks_path: Path = Path("data/processed/corpus_chunks.jsonl")
    embed_model: str = "intfloat/multilingual-e5-base"
    threshold: float = 0.8323
    hybrid: bool = True
    llm_model: str = "gemini-3.5-flash-lite"
    llm_fallback_model: str = ""   # kosong = tanpa model cadangan; contoh: DUKTEK_LLM_FALLBACK_MODEL=<nama model yang tersedia di akun Anda>
    temperature: float = 0.2
    llm_timeout_s: float = 90.0
    tool_timeout_s: float = 20.0
    approval_timeout_s: float = 120.0
    max_steps: int = 8
    max_sessions: int = 200
    session_ttl_s: float = 7200.0
    max_history_turns: int = 10
    max_concurrent_runs: int = 4
    max_input_chars: int = 2000
    require_approval: bool = True

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "AppConfig":
        env = os.environ if env is None else env
        kw: dict = {}
        for f in fields(cls):
            raw = env.get("DUKTEK_" + f.name.upper())
            if raw is None or raw == "":
                continue
            kind = f.type if isinstance(f.type, str) else f.type.__name__
            try:
                if kind == "Path":
                    kw[f.name] = Path(raw)
                elif kind == "bool":
                    low = raw.strip().lower()
                    if low not in {"1", "true", "ya", "yes", "0", "false", "tidak", "no"}:
                        raise ValueError(raw)
                    kw[f.name] = low in {"1", "true", "ya", "yes"}
                elif kind == "int":
                    kw[f.name] = int(raw)
                elif kind == "float":
                    kw[f.name] = float(raw)
                else:
                    kw[f.name] = raw
            except ValueError as exc:
                raise ConfigError(f"DUKTEK_{f.name.upper()}={raw!r} tidak valid untuk tipe {kind}.") from exc
        cfg = cls(**kw)
        cfg.validate()
        return cfg

    def validate(self) -> None:
        if not 0.0 < self.threshold < 1.0:
            raise ConfigError("threshold harus di antara 0 dan 1.")
        for name in ("max_steps", "max_sessions", "max_history_turns", "max_concurrent_runs", "max_input_chars"):
            if getattr(self, name) < 1:
                raise ConfigError(f"{name} harus >= 1.")
        for name in ("llm_timeout_s", "tool_timeout_s", "approval_timeout_s", "session_ttl_s"):
            if getattr(self, name) <= 0:
                raise ConfigError(f"{name} harus > 0.")
