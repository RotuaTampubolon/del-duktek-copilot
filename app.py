"""Titik masuk dasbor web Del-Duktek Copilot (Milestone 5).

Jalankan dari akar repositori:  uv run python app.py
Konfigurasi lewat variabel lingkungan GEMINI_API_KEY dan DUKTEK_* (lihat README).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from del_duktek_copilot.app.ui import main  # noqa: E402

if __name__ == "__main__":
    main()
