"""Del-Duktek Copilot: asisten AI untuk laporan Dukungan Teknis IT Del."""

_BANTUAN = """Del-Duktek Copilot
  Milestone 1  uv run python -m del_duktek_copilot.search.baseline_search
  Milestone 2  uv run python -m del_duktek_copilot.solver.solver
  Milestone 3  uv run python -m del_duktek_copilot.embedding.index_corpus --help
  Milestone 4  uv run python scripts/chat.py --help   (agen ReAct + server MCP)
  Pengujian    uv run pytest"""


def main() -> None:
    print(_BANTUAN)
