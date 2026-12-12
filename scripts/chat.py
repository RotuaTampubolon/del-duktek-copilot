"""Agen interaktif sederhana (untuk demo): uv run python scripts/chat.py --persist-dir results/chroma-e5-large --collection duktek-corpus"""
import argparse
import asyncio
import os
import sys
from pathlib import Path

ROOT = Path.cwd()  # jalankan dari akar repositori

from fastmcp import Client
from fastmcp.client.transports import StdioTransport

from del_duktek_copilot.agent.agent_core import ReActAgent, format_trace
from del_duktek_copilot.agent.factory import build_retriever
from del_duktek_copilot.agent.llm import GeminiLLM


async def main(a):
    retriever = build_retriever(Path(a.persist_dir), chunks_path=Path(a.chunks), model_name=a.embed_model, collection_name=a.collection, min_similarity=a.threshold)
    transport = StdioTransport(sys.executable, ["-m", "del_duktek_copilot.agent.mcp_server"], env={**os.environ}, cwd=str(ROOT))
    async with Client(transport) as client:
        agent = ReActAgent(GeminiLLM(), client, retriever)
        while (q := input("Anda> ").strip()) not in {"", "keluar"}:
            print(format_trace(await agent.run(q)), "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--persist-dir", required=True)
    p.add_argument("--collection", required=True)
    p.add_argument("--embed-model", default="intfloat/multilingual-e5-large")
    p.add_argument("--threshold", type=float, default=0.8171)
    p.add_argument("--chunks", default="data/processed/corpus_chunks.jsonl")
    asyncio.run(main(p.parse_args()))
