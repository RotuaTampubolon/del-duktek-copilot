"""Fungsi penyaji (murni, tanpa Gradio) yang mengubah data agen menjadi teks Markdown dan HTML untuk dasbor.

Semua teks yang berasal dari model, dokumen, atau alat DILOLOS (html.escape) sebelum masuk HTML: isi dokumen atau hasil alat
tidak boleh bisa menyisipkan markup ke halaman. Angka ditampilkan dengan koma desimal (format Indonesia).
"""
from __future__ import annotations

import html
import json
import re
from typing import Any, Callable, Iterable, Optional, Sequence

from ..agent.grounding import REFUSAL_MARKER

_CITE_RE = re.compile(r"\[sumber:\s*([^\]]+)\]", re.IGNORECASE)
_WARN_RE = re.compile(r"\[Peringatan sistem:\s*(.*?)\]\s*$", re.DOTALL)
_STATUS_LABEL = {"siaga": "siaga", "berjalan": "berjalan", "menunggu_persetujuan": "menunggu persetujuan", "berhasil": "berhasil",
                 "galat": "galat", "ditolak": "ditolak"}
_OUTCOME = {"ok": ("ok", "berhasil"), "cache": ("ok", "dari cache"), "galat": ("err", "galat"), "ditolak_pengguna": ("warn", "ditolak pengguna")}


def esc(x: Any) -> str:
    return html.escape("" if x is None else str(x), quote=True)


def num(x: Optional[float], nd: int = 2) -> str:
    """Bilangan dengan koma desimal, mis. 0,8323."""
    return "-" if x is None else f"{x:.{nd}f}".replace(".", ",")


def clip(text: str, n: int) -> str:
    text = text or ""
    return text if len(text) <= n else text[:n].rstrip() + "…"


def pretty_json(obj: Any, limit: int = 1200) -> str:
    try:
        s = json.dumps(obj, ensure_ascii=False, indent=2, default=str)
    except (TypeError, ValueError):
        s = str(obj)
    return clip(s, limit)


# ----------------------------------------------------------------------------------------------- jawaban di chatbot
def _cut_partial_tail(text: str) -> str:
    """Saat streaming, sembunyikan awalan penanda yang belum lengkap (``[sumb``, ``[sumber: net``, ``[TIDAK_DITE``)."""
    i = text.rfind("[")
    if i == -1 or "]" in text[i:]:
        return text
    frag = text[i:].lower()
    if "[sumber:".startswith(frag) or frag.startswith("[sumber:") or REFUSAL_MARKER.lower().startswith(frag):
        return text[:i].rstrip(" ")
    return text


def render_answer(text: str, number_for: Callable[[str], int], known_ids: Iterable[str], *, streaming: bool = False) -> str:
    """Teks jawaban -> Markdown untuk chatbot: ``[sumber: id]`` menjadi ``[n]`` sesuai panel sumber, penanda penolakan
    disembunyikan, dan peringatan sistem dijadikan blok kutipan. ``known_ids`` = sumber yang sah pada sesi ini."""
    known = set(known_ids)
    text = text or ""
    if streaming:
        text = _cut_partial_tail(text)
    text = text.replace(REFUSAL_MARKER, "").lstrip()

    def sub(m: re.Match) -> str:
        ids = [p.strip() for p in m.group(1).split(",") if p.strip()]
        return "".join(f"[{number_for(i)}]" if i in known else "[?]" for i in ids)

    text = _CITE_RE.sub(sub, text)
    text = re.sub(r"\](?=\[)", "] ", text)          # "[1][2]" -> "[1] [2]" agar tidak menempel
    text = re.sub(r"[ \t]+([.,;:])", r"\1", text)   # spasi sisa sebelum tanda baca
    w = _WARN_RE.search(text)
    if w:
        text = text[:w.start()].rstrip() + f"\n\n> ⚠️ **Peringatan sistem:** {w.group(1).strip()}"
    return text.strip()


def answer_footer(*, elapsed_s: float, n_sources: int, refused: bool, grounding_ok: bool, stopped_reason: str, models: Sequence[str]) -> str:
    bits = [f"⏱ {num(elapsed_s, 1)} dtk"]
    if refused:
        bits.append("🚫 ditolak: di luar basis pengetahuan")
    elif n_sources:
        bits.append(f"📚 {n_sources} sumber" + (" · ✅ sitasi terverifikasi" if grounding_ok else " · ⚠️ verifikasi sitasi gagal"))
    elif not grounding_ok:
        bits.append("⚠️ verifikasi jawaban gagal")
    if stopped_reason not in ("selesai", ""):
        bits.append(f"⛔ berhenti: {stopped_reason}")
    if models:
        bits.append(f"model {models[0]}")
    return "_" + " · ".join(bits) + "_"


# ----------------------------------------------------------------------------------------------- panel sumber
def _bar(sim: Optional[float], threshold: float) -> str:
    lo, hi = 0.70, 0.95
    if sim is None:
        return ""
    pct = max(0.0, min(1.0, (sim - lo) / (hi - lo))) * 100
    tick = max(0.0, min(1.0, (threshold - lo) / (hi - lo))) * 100
    near = (sim - threshold) < 0.02
    return (f'<div class="dd-bar" title="Skala 0,70–0,95. Garis tegak = ambang {num(threshold, 4)}">'
            f'<span class="dd-bar-fill{" dd-near" if near else ""}" style="width:{pct:.0f}%"></span><span class="dd-bar-tick" style="left:{tick:.0f}%"></span></div>'
            + ('<div class="dd-note">Dekat ambang: kecocokan topik belum tentu kuat, periksa kutipan.</div>' if near else ""))


def render_sources(citations: Sequence[dict], number_for: Callable[[str], int], *, threshold: float, title: str = "",
                   refused: bool = False, answered: bool = True) -> str:
    head = f'<div class="dd-h">{esc(title)}</div>' if title else ""
    if not citations:
        if not answered:
            msg = "Belum ada jawaban. Sumber dokumen yang dikutip akan muncul di sini."
        elif refused:
            msg = "Jawaban ditolak: tidak ada dokumen yang cukup relevan. Tidak ada sumber yang dikutip."
        else:
            msg = "Jawaban terakhir tidak mengutip dokumen (mis. data tiket dari alat operasional atau percakapan biasa)."
        return f'<div class="dd-panel">{head}<div class="dd-empty">{esc(msg)}</div></div>'
    cards = []
    for c in citations:
        n = number_for(c["chunk_id"])
        quote = c.get("teks") or ""
        meta = c.get("meta") or {}
        meta_html = "".join(f"<div><b>{esc(k)}:</b> {esc(clip(str(v), 140))}</div>" for k, v in list(meta.items())[:4] if v not in (None, "", []))
        status = c.get("status_sumber") or "tidak diketahui"
        warn = status.lower() not in {"layak", "resmi"}
        body = ""
        if quote:
            short = clip(quote, 360)
            body = f'<blockquote class="dd-quote">{esc(short)}</blockquote>'
            if len(quote) > len(short):
                body += f'<details><summary>Teks lengkap potongan</summary><blockquote class="dd-quote">{esc(quote)}</blockquote></details>'
        cards.append(
            f'<div class="dd-card"><div class="dd-card-top"><span class="dd-ref">[{n}]</span><span class="dd-title">{esc(c.get("dokumen"))}</span></div>'
            f'<div class="dd-meta">hal. {esc(c.get("halaman"))} · <span class="dd-badge {"warn" if warn else "ok"}">sumber: {esc(status)}</span> · '
            f'kemiripan {num(c.get("kemiripan"), 4)}'
            + (f' · skor leksikal {num(c.get("skor_leksikal"), 2)}' if c.get("skor_leksikal") is not None else "") + "</div>"
            + _bar(c.get("kemiripan"), threshold) + body + (f'<div class="dd-meta2">{meta_html}</div>' if meta_html else "")
            + f'<div class="dd-id">chunk_id: <code>{esc(c["chunk_id"])}</code></div></div>')
    return f'<div class="dd-panel">{head}{"".join(cards)}</div>'


# ----------------------------------------------------------------------------------------------- jejak eksekusi
def _group_steps(entries: Sequence[dict]) -> list[dict]:
    """Gabungkan peristiwa mentah menjadi langkah: {step, name, args, rationale, via, read_only, approval, outcome, latency, preview}."""
    steps: dict[int, dict] = {}
    order: list[Any] = []
    for e in entries:
        t = e.get("type")
        if t in ("approval_required", "tool_start", "tool_end"):
            s = steps.setdefault(e["step"], {"kind": "tool", "step": e["step"]})
            if e["step"] not in order:
                order.append(e["step"])
            if t == "approval_required":
                s.update(name=e["name"], args=e["args"], approval="menunggu")
            elif t == "tool_start":
                s.update(name=e["name"], args=e["args"], rationale=e.get("rationale"), via=e.get("via"), read_only=e.get("read_only"))
            else:
                s.update(outcome=e.get("outcome"), latency=e.get("latency_s"), preview=e.get("preview"), via=e.get("via"))
        elif t == "grounding_correction":
            key = ("koreksi", len(order))
            steps[key] = {"kind": "koreksi", "problems": e.get("problems", [])}
            order.append(key)
    out = [steps[k] for k in order]
    for s in out:
        if s["kind"] == "tool" and s.get("approval") == "menunggu" and s.get("outcome"):
            s["approval"] = "ditolak" if s["outcome"] == "ditolak_pengguna" else "disetujui"
    return out


def _render_step(s: dict, idx: int, open_: bool) -> str:
    if s["kind"] == "koreksi":
        probs = "".join(f"<li>{esc(p)}</li>" for p in s["problems"])
        return (f'<details class="dd-step" {"open" if open_ else ""}><summary><span class="dd-badge warn">koreksi</span> Verifikasi sitasi gagal; agen diminta memperbaiki jawaban</summary>'
                f'<div class="dd-body"><ul>{probs}</ul></div></details>')
    cls, label = _OUTCOME.get(s.get("outcome") or "", ("run", "berjalan" if "outcome" not in s else "?"))
    if not s.get("outcome") and s.get("approval") == "menunggu":
        cls, label = "warn", "menunggu persetujuan"
    lat = f" · {num(s.get('latency'), 2)} dtk" if s.get("latency") is not None else ""
    via = {"rag": "RAG", "mcp": "MCP"}.get(s.get("via") or "", "")
    rw = "" if s.get("read_only") is None else ('<span class="dd-badge ok">baca</span>' if s["read_only"] else '<span class="dd-badge warn">tulis</span>')
    appr = ""
    if s.get("approval"):
        appr = f'<div class="dd-row"><b>Persetujuan manusia:</b> {esc(s["approval"])}</div>'
    rows = []
    if s.get("rationale"):
        rows.append(f'<div class="dd-row"><b>Alasan pemilihan alat (dari model):</b> {esc(s["rationale"])}</div>')
    elif "via" in s:
        rows.append('<div class="dd-row"><b>Alasan pemilihan alat (dari model):</b> (model tidak menuliskan alasan)</div>')
    if via or rw:
        rows.append(f'<div class="dd-row"><b>Jalur:</b> {esc(via)} {rw}</div>')
    rows += [appr, f'<div class="dd-row"><b>Argumen:</b><pre>{esc(pretty_json(s.get("args")))}</pre></div>']
    if s.get("preview"):
        rows.append(f'<div class="dd-row"><b>Hasil (dipotong):</b><pre>{esc(s["preview"])}</pre></div>')
    return (f'<details class="dd-step" {"open" if open_ else ""}><summary><span class="dd-n">{idx}</span> <code>{esc(s.get("name"))}</code> '
            f'<span class="dd-badge {cls}">{esc(label)}</span>{esc(lat)}</summary><div class="dd-body">{"".join(rows)}</div></details>')


def render_trace(turns: Sequence[dict], *, live: Optional[dict] = None) -> str:
    """``turns`` = [{"user", "trace", "elapsed_s"}] untuk giliran yang sudah selesai; ``live`` = giliran yang sedang berjalan."""
    note = ('<div class="dd-note">Jejak memperlihatkan tindakan nyata agen: alasan pemilihan alat yang ditulis model, alat yang dipanggil, argumen, '
            'dan hasil. Ringkasan pemikiran internal model tidak ditampilkan.</div>')
    items = list(turns) + ([live] if live else [])
    if not items:
        return f'<div class="dd-panel">{note}<div class="dd-empty">Belum ada eksekusi. Kirim pesan untuk melihat langkah agen.</div></div>'
    blocks = []
    for i, t in enumerate(items):
        is_last = i == len(items) - 1
        steps = _group_steps(t.get("trace") or [])
        head = f'Giliran {i + 1} · “{esc(clip(t.get("user", ""), 60))}”'
        if t.get("live"):
            head += ' · <span class="dd-badge run">berjalan</span>'
        elif t.get("elapsed_s") is not None:
            head += f' · {len(steps)} langkah · {num(t["elapsed_s"], 1)} dtk'
        body = "".join(_render_step(s, j + 1, open_=(is_last and j == len(steps) - 1)) for j, s in enumerate(steps)) \
            or '<div class="dd-empty">Dijawab langsung oleh model tanpa memanggil alat.</div>'
        blocks.append(f'<details class="dd-turn" {"open" if is_last else ""}><summary>{head}</summary>{body}</details>')
    return f'<div class="dd-panel">{note}{"".join(blocks)}</div>'


# ----------------------------------------------------------------------------------------------- status sistem
def _chip(label: str, ok: bool, detail: str) -> str:
    return f'<span class="dd-chip {"ok" if ok else "err"}" title="{esc(detail)}"><i></i>{esc(label)}</span>'


def render_chips(health: dict) -> str:
    names = {"llm": "Model bahasa", "retriever": "Basis pengetahuan", "mcp": "Server MCP"}
    return "".join(_chip(names[k], health[k]["ok"], health[k]["detail"]) for k in names if k in health)


def render_status(status: dict) -> str:
    health, board = status["health"], status["tools"]
    srv = board["server"]
    rows = []
    for t in board["tools"]:
        st = t["status"]
        cls = {"berhasil": "ok", "siaga": "idle", "berjalan": "run", "menunggu_persetujuan": "warn", "galat": "err", "ditolak": "warn"}.get(st, "idle")
        rows.append(
            f'<tr><td><code>{esc(t["name"])}</code><div class="dd-meta2">{esc(clip(t["description"], 110))}</div></td>'
            f'<td>{"RAG" if t["group"] == "rag" else "MCP"}</td><td>{"baca" if t["read_only"] else "tulis ✋"}</td>'
            f'<td><span class="dd-badge {cls}">{esc(_STATUS_LABEL.get(st, st))}</span></td>'
            f'<td class="r">{t["calls"]}</td><td class="r">{t["errors"]}</td><td class="r">{num(t["avg_latency_s"], 2)}</td></tr>')
    failing = [f'{k}: {v["detail"]}' for k, v in health.items() if not v["ok"]]
    alert = f'<div class="dd-alert">Komponen bermasalah — {esc("; ".join(failing))}</div>' if failing else ""
    return (f'<div class="dd-panel">{alert}<div class="dd-chips">{render_chips(health)}</div>'
            f'<div class="dd-meta">Server MCP: <b>{"terhubung" if srv["connected"] else "tidak terhubung"}</b> — {esc(srv["detail"])}'
            f' · sambung ulang: {srv["reconnects"]} · sesi aktif: {status["sessions"]}</div>'
            '<table class="dd-table"><thead><tr><th>Alat</th><th>Jalur</th><th>Jenis</th><th>Status</th><th class="r">Panggilan</th><th class="r">Galat</th>'
            f'<th class="r">Rata-rata (dtk)</th></tr></thead><tbody>{"".join(rows) or "<tr><td colspan=7>Belum ada alat terdaftar.</td></tr>"}</tbody></table>'
            '<div class="dd-note">Papan ini bersifat global dan hanya menyimpan nama alat, status, hitungan, dan latensi; isi pesan pengguna tidak disimpan di sini.</div></div>')


def render_approval(name: str, description: str, timeout_s: float) -> str:
    return (f'<div class="dd-approve"><div class="dd-approve-h">✋ Persetujuan diperlukan</div>'
            f'<div>Agen ingin menjalankan alat yang <b>mengubah data</b>: <code>{esc(name)}</code>.</div>'
            + (f'<div class="dd-meta">{esc(description)}</div>' if description else "")
            + f'<div class="dd-meta">Periksa argumen di bawah. Tindakan dibatalkan otomatis bila tidak dijawab dalam {num(timeout_s, 0)} detik.</div></div>')


# ----------------------------------------------------------------------------------------------- gaya
CSS = """
.dd-panel{font-size:.92rem;line-height:1.45;color:var(--body-text-color)}
.dd-h{font-weight:600;margin-bottom:.5rem}
.dd-empty{color:var(--body-text-color-subdued);padding:.75rem;border:1px dashed var(--border-color-primary);border-radius:8px}
.dd-note{color:var(--body-text-color-subdued);font-size:.82rem;margin:.4rem 0}
.dd-alert{background:color-mix(in srgb,#dc2626 14%,transparent);border:1px solid #dc2626;border-radius:8px;padding:.5rem .7rem;margin-bottom:.6rem}
.dd-card{border:1px solid var(--border-color-primary);border-radius:10px;padding:.65rem .8rem;margin-bottom:.6rem;background:var(--background-fill-secondary)}
.dd-card-top{display:flex;gap:.5rem;align-items:baseline}
.dd-ref{font-weight:700;color:var(--color-accent)}
.dd-title{font-weight:600}
.dd-meta{color:var(--body-text-color-subdued);font-size:.84rem;margin:.2rem 0}
.dd-meta2{color:var(--body-text-color-subdued);font-size:.78rem}
.dd-id{font-size:.75rem;color:var(--body-text-color-subdued);margin-top:.3rem;word-break:break-all}
.dd-quote{margin:.4rem 0;padding:.4rem .7rem;border-left:3px solid var(--color-accent);background:var(--background-fill-primary);border-radius:0 6px 6px 0;font-size:.85rem;white-space:pre-wrap}
.dd-bar{position:relative;height:6px;border-radius:4px;background:var(--border-color-primary);margin:.35rem 0}
.dd-bar-fill{position:absolute;left:0;top:0;bottom:0;border-radius:4px;background:#16a34a}
.dd-bar-fill.dd-near{background:#d97706}
.dd-bar-tick{position:absolute;top:-3px;bottom:-3px;width:2px;background:var(--body-text-color)}
.dd-badge{display:inline-block;padding:0 .45rem;border-radius:999px;font-size:.74rem;font-weight:600;border:1px solid transparent}
.dd-badge.ok{background:color-mix(in srgb,#16a34a 16%,transparent);color:#15803d;border-color:color-mix(in srgb,#16a34a 40%,transparent)}
.dd-badge.warn{background:color-mix(in srgb,#d97706 16%,transparent);color:#b45309;border-color:color-mix(in srgb,#d97706 40%,transparent)}
.dd-badge.err{background:color-mix(in srgb,#dc2626 16%,transparent);color:#b91c1c;border-color:color-mix(in srgb,#dc2626 40%,transparent)}
.dd-badge.run{background:color-mix(in srgb,#2563eb 16%,transparent);color:#1d4ed8;border-color:color-mix(in srgb,#2563eb 40%,transparent)}
.dd-badge.idle{background:var(--background-fill-secondary);color:var(--body-text-color-subdued);border-color:var(--border-color-primary)}
@media (prefers-color-scheme:dark){.dd-badge.ok{color:#4ade80}.dd-badge.warn{color:#fbbf24}.dd-badge.err{color:#f87171}.dd-badge.run{color:#60a5fa}}
.dark .dd-badge.ok{color:#4ade80}.dark .dd-badge.warn{color:#fbbf24}.dark .dd-badge.err{color:#f87171}.dark .dd-badge.run{color:#60a5fa}
.dd-turn,.dd-step{border:1px solid var(--border-color-primary);border-radius:8px;margin:.4rem 0;padding:.3rem .6rem;background:var(--background-fill-secondary)}
.dd-turn>summary,.dd-step>summary{cursor:pointer;font-weight:600}
.dd-step{background:var(--background-fill-primary)}
.dd-body{padding:.3rem 0 .2rem}
.dd-row{margin:.3rem 0}
.dd-row pre{margin:.2rem 0;padding:.5rem;border-radius:6px;background:var(--background-fill-secondary);overflow:auto;max-height:240px;font-size:.78rem;white-space:pre-wrap;word-break:break-word}
.dd-n{display:inline-block;min-width:1.4rem;text-align:center;border-radius:999px;background:var(--color-accent);color:#fff;font-size:.75rem}
.dd-chips{display:flex;flex-wrap:wrap;gap:.4rem;margin-bottom:.5rem}
.dd-chip{display:inline-flex;align-items:center;gap:.35rem;padding:.15rem .6rem;border-radius:999px;font-size:.8rem;border:1px solid var(--border-color-primary);background:var(--background-fill-secondary)}
.dd-chip i{width:.55rem;height:.55rem;border-radius:50%;background:#16a34a;display:inline-block}
.dd-chip.err i{background:#dc2626}
.dd-table{width:100%;border-collapse:collapse;font-size:.82rem;margin-top:.5rem}
.dd-table th,.dd-table td{padding:.35rem .4rem;border-bottom:1px solid var(--border-color-primary);text-align:left;vertical-align:top}
.dd-table .r{text-align:right}
.dd-approve{border:2px solid #d97706;border-radius:10px;padding:.7rem .9rem;background:color-mix(in srgb,#d97706 14%,var(--background-fill-primary))}
.dd-approve-h{font-weight:700;margin-bottom:.3rem}
.dd-head{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:.5rem}
.dd-head h1{margin:0;font-size:1.35rem}
.dd-sub{color:var(--body-text-color-subdued);font-size:.88rem}
"""
