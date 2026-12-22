# Peringatan gaya dan positif palsu (event Gradio dibuat dinamis); tidak memengaruhi program.
# pylint: disable=consider-using-dict-items,line-too-long,missing-function-docstring,too-many-arguments,too-many-locals
"""Fungsi penyaji (murni, tanpa Gradio) yang mengubah data agen menjadi teks Markdown dan HTML untuk dasbor.

Semua teks yang berasal dari model, dokumen, atau alat DILOLOS (html.escape) sebelum masuk HTML: isi dokumen atau hasil alat
tidak boleh bisa menyisipkan markup ke halaman. Angka ditampilkan dengan koma desimal (format Indonesia).
"""
from __future__ import annotations

import html
import json
import re
import time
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
        text = text[:w.start()].rstrip() + f"\n\n> **Peringatan sistem:** {w.group(1).strip()}"
    return text.strip()


def answer_footer(*, elapsed_s: float, n_sources: int, refused: bool, grounding_ok: bool, stopped_reason: str, models: Sequence[str]) -> str:
    bits = [f"{num(elapsed_s, 1)} dtk"]
    if refused:
        bits.append("ditolak: di luar basis pengetahuan")
    elif n_sources:
        bits.append(f"{n_sources} sumber" + (", sitasi terverifikasi" if grounding_ok else ", verifikasi sitasi gagal"))
    elif not grounding_ok:
        bits.append("verifikasi jawaban gagal")
    if stopped_reason not in ("selesai", ""):
        bits.append(f"berhenti: {stopped_reason}")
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
            f'<div class="dd-src" id="dd-src-{n}"><div class="dd-ref">[{n}]</div><div class="dd-src-main"><div class="dd-title">{esc(c.get("dokumen"))}</div>'
            f'<div class="dd-meta">hal. {esc(c.get("halaman"))} · <span class="dd-badge {"warn" if warn else "ok"}">sumber: {esc(status)}</span> · '
            f'kemiripan {num(c.get("kemiripan"), 4)}'
            + (f' · skor leksikal {num(c.get("skor_leksikal"), 2)}' if c.get("skor_leksikal") is not None else "") + "</div>"
            + _bar(c.get("kemiripan"), threshold) + body + (f'<div class="dd-meta2">{meta_html}</div>' if meta_html else "")
            + f'<div class="dd-id">chunk_id: <code>{esc(c["chunk_id"])}</code></div></div></div>')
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


_BADGE_RUN = '<span class="dd-badge run">berjalan</span>'
_BADGE_STOPPED = '<span class="dd-badge warn">dihentikan</span>'


def mark_trace_stopped(trace_html: Optional[str]) -> Optional[str]:
    """Saat pengguna menekan Hentikan, panel jejak masih memuat badge \u201cberjalan\u201d dari render terakhir; ubah jadi \u201cdihentikan\u201d."""
    if not trace_html or _BADGE_RUN not in trace_html:
        return None
    return trace_html.replace(_BADGE_RUN, _BADGE_STOPPED)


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
    return '<div class="dd-chips">' + "".join(_chip(names[k], health[k]["ok"], health[k]["detail"]) for k in names if k in health) + "</div>"


def render_status(status: dict) -> str:
    health, board = status["health"], status["tools"]
    srv = board["server"]
    rows = []
    for t in board["tools"]:
        st = t["status"]
        cls = {"berhasil": "ok", "siaga": "idle", "berjalan": "run", "menunggu_persetujuan": "warn", "galat": "err", "ditolak": "warn"}.get(st, "idle")
        rows.append(
            f'<tr><td title="{esc(t["description"])}"><code>{esc(t["name"])}</code>'
            f'<div class="dd-meta2">{esc(clip(t["description"], 110))}</div></td>'
            f'<td>{"RAG" if t["group"] == "rag" else "MCP"}</td><td>{"baca" if t["read_only"] else "tulis"}</td>'
            f'<td><span class="dd-badge {cls}">{esc(_STATUS_LABEL.get(st, st))}</span></td>'
            f'<td class="r">{t["calls"]}</td><td class="r">{t["errors"]}</td><td class="r">{num(t["avg_latency_s"], 2)}</td></tr>')
    failing = [f'{k}: {v["detail"]}' for k, v in health.items() if not v["ok"]]
    alert = f'<div class="dd-alert">Komponen bermasalah — {esc("; ".join(failing))}</div>' if failing else ""
    return (f'<div class="dd-panel">{alert}{render_chips(health)}'
            f'<div class="dd-meta">Server MCP: <b>{"terhubung" if srv["connected"] else "tidak terhubung"}</b> — {esc(srv["detail"])}'
            f' · sambung ulang: {srv["reconnects"]} · sesi aktif: {status["sessions"]}</div>'
            '<table class="dd-table"><thead><tr><th>Alat</th><th>Jalur</th><th>Jenis</th><th>Status</th><th class="r">Panggilan</th><th class="r">Galat</th>'
            f'<th class="r">Rata-rata (dtk)</th></tr></thead><tbody>{"".join(rows) or "<tr><td colspan=7>Belum ada alat terdaftar.</td></tr>"}</tbody></table>'
            '<div class="dd-note">Papan ini bersifat global dan hanya menyimpan nama alat, status, hitungan, dan latensi; isi pesan pengguna tidak disimpan di sini.</div></div>')


def render_approval(name: str, description: str, timeout_s: float, now_s: Optional[float] = None) -> str:
    """Kartu persetujuan. ``data-deadline`` (ms epoch) dibaca skrip halaman untuk hitung mundur hidup; teks statis tetap sebagai cadangan."""
    deadline_ms = int(((time.time() if now_s is None else now_s) + timeout_s) * 1000)
    return (f'<div class="dd-approve"><div class="dd-approve-h">Persetujuan diperlukan</div>'
            f'<div>Agen ingin menjalankan alat yang <b>mengubah data</b>: <code>{esc(name)}</code>.</div>'
            + (f'<div class="dd-meta">{esc(description)}</div>' if description else "")
            + f'<div class="dd-meta">Periksa argumen di bawah. Tindakan dibatalkan otomatis bila tidak dijawab dalam {num(timeout_s, 0)} detik.</div>'
            f'<div class="dd-count" role="timer" data-deadline="{deadline_ms}">Sisa waktu: {num(timeout_s, 0)} dtk</div></div>')


# ----------------------------------------------------------------------------------------------- gaya
# Tema terang permanen, font Poppins, ukuran mengikuti lebar layar.
CSS = """
:root,.dark{color-scheme:light;--bg:#FAF9F6;--card:#fff;--ink:#1c2533;--muted:#5b6573;--line:#e2ded5;--accent:#1f4e8c;--soft:#e8eef7;--font:"Poppins","Segoe UI",system-ui,sans-serif}
html{font-size:clamp(12.5px,.72vw,24px)}
.gradio-container{--text-xs:.75rem;--text-sm:.8rem;--text-md:.86rem;--text-lg:.95rem}
body,gradio-app,.gradio-container{background:var(--bg)!important;color:var(--ink);font-family:var(--font)!important}
.gradio-container{max-width:100%!important;width:100%!important;padding:.8rem 1.5rem!important}
.gradio-container :is(button,input,textarea,table,.prose){font-family:var(--font)!important}
footer{display:none!important}
:focus-visible{outline:2px solid var(--accent)!important;outline-offset:2px}

#dd-top{align-items:center;border-bottom:2px solid var(--accent);padding-bottom:.5rem}
.dd-head h1{margin:0;font-size:1.25rem;font-weight:600;color:var(--accent)}
.dd-sub,.dd-meta,.dd-meta2,.dd-note,.dd-empty,.dd-id{color:var(--muted);font-size:.8rem}
.dd-chips{display:flex;flex-wrap:wrap;gap:.5rem;justify-content:flex-end}
.dd-chip{display:inline-flex;align-items:center;gap:.4rem;padding:.2rem .7rem;border:1px solid var(--line);border-radius:99px;background:var(--card);font-size:.8rem}
.dd-chip i{width:.5rem;height:.5rem;border-radius:50%;background:#1e8449}
.dd-chip.err i{background:#b03a2e}

#dd-main{gap:1rem!important;align-items:stretch}
#dd-conv,#dd-rail{height:calc(100dvh - 7.5rem);min-height:32rem;overflow:auto;flex-wrap:nowrap!important}
#dd-conv{display:flex!important;flex-direction:column;gap:.5rem!important}
#dd-conv>*{flex:0 0 auto!important}
#dd-chat{flex:1 1 0!important;height:auto!important;min-height:12rem;background:var(--card)!important;border:1px solid var(--line)!important;border-radius:10px}
#dd-chat .message-content,#dd-chat .prose,#dd-chat .message-content :is(p,li){font-size:.9rem;line-height:1.6;color:var(--ink)}
#dd-composer textarea{font-size:.9rem!important}
#dd-chat .user.message{background:var(--soft)!important;border-color:var(--soft)!important}
#dd-chat .bot.message{background:var(--bg)!important;border-color:var(--line)!important}
#dd-chat .message-content p:last-child>em:only-child{display:block;font-style:normal;font-size:.75rem;color:var(--muted)}
.dd-cite{color:var(--accent);background:var(--soft);border-radius:4px;padding:0 .2em;font-weight:600;cursor:pointer;text-decoration:none!important}

#dd-composer,.dd-tools{gap:.5rem!important;align-items:stretch}
.gradio-container button{border-radius:8px;font-weight:500;font-size:.82rem!important;min-height:2.3rem}
.dd-tools>button{min-width:0!important}
.gradio-container button.primary{background:var(--accent);color:#fff}
.gradio-container button.secondary,.gradio-container button.stop{background:var(--card);border:1px solid var(--line);color:var(--ink)}
.gradio-container button:disabled{opacity:.45}

#dd-approval{border:2px solid #b7791f!important;border-radius:10px;background:#fff8e8!important;padding:.8rem}
.dd-approve-h{font-weight:600;color:#8a5a0a}
.dd-count{margin-top:.25rem;font-weight:600;color:#8a5a0a;font-size:.85rem}

#dd-rail{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:.5rem .9rem!important}
.dd-panel{font-size:.8rem;line-height:1.55;overflow-x:auto}
#dd-rail .dd-chips,.dd-table .dd-meta2{display:none}
.dd-src .dd-meta2,.dd-src .dd-id{font-size:.72rem;line-height:1.5}
.dd-h,.dd-title{font-weight:600}
.dd-src{display:grid;grid-template-columns:2.4rem 1fr;gap:.4rem;padding:.8rem 0;border-top:1px solid var(--line)}
.dd-src.dd-flash{background:var(--soft)}
.dd-ref,.dd-n{color:var(--accent);font-weight:600;margin-right:.3rem}
.dd-quote{margin:.4rem 0;padding-left:.7rem;border-left:3px solid var(--soft);white-space:normal}
.dd-bar{position:relative;height:4px;background:var(--line);margin:.5rem 0}
.dd-bar-fill,.dd-bar-tick{position:absolute;top:0;bottom:0;background:var(--accent)}
.dd-bar-tick{width:2px;background:var(--ink)}
.dd-badge{display:inline-block;padding:0 .5rem;border-radius:99px;font-size:.75rem;font-weight:500;background:#eeece6;color:var(--muted)}
.dd-badge.ok{background:#e3f2e8;color:#1e6b3a}.dd-badge.warn{background:#fdf0d5;color:#8a5a0a}
.dd-badge.err{background:#fbe5e2;color:#9b2c20}.dd-badge.run{background:var(--soft);color:var(--accent)}
.dd-step{padding:.2rem 0 .2rem .8rem;border-left:2px solid var(--line)}
.dd-row pre{white-space:pre-wrap;word-break:break-word;background:var(--bg);border:1px solid var(--line);padding:.5rem;max-height:15rem;overflow:auto}
.dd-alert{border-left:3px solid #b03a2e;background:#fbe5e2;padding:.4rem .7rem}
.dd-table{width:100%;border:0!important;border-collapse:collapse;font-size:.76rem}
.dd-table th,.dd-table td{padding:.4rem;border:0!important;border-bottom:1px solid var(--line)!important;text-align:left;vertical-align:top}
.dd-table .r{text-align:right}

#dd-chat .top-panel{display:none!important}
#dd-chat :is(.message-buttons-left,.message-buttons-right) *{border-color:transparent!important;background:transparent!important;box-shadow:none!important}
@media (hover:hover){#dd-chat :is(.message-buttons-left,.message-buttons-right){opacity:0;transition:opacity .15s}
#dd-chat .message-row:is(:hover,:focus-within) :is(.message-buttons-left,.message-buttons-right),#dd-chat .message-row:is(:hover,:focus-within)+* {opacity:1}
#dd-chat :is(.message-buttons-left,.message-buttons-right):is(:hover,:focus-within){opacity:1}}
.dd-chips{gap:1rem}
.dd-chip{border:0;background:none;padding:0;color:var(--muted)}
.dd-chip.err{color:#b03a2e;font-weight:600}
@media (max-width:900px){#dd-main{flex-direction:column!important}#dd-main>div{width:100%!important;min-width:0!important}#dd-conv,#dd-rail{height:auto;min-height:0}#dd-chat{flex:none!important;height:60dvh!important}}
"""

# Pembungkus penanda sitasi: "[n]" pada jawaban dijadikan tombol kecil yang membuka tab Sumber dan menyorot entri ke-n. Hanya mengubah teks
# yang tampil; isi percakapan di server dan riwayat yang dikirim balik oleh Gradio tidak berubah. Bila skrip gagal, jawaban tetap terbaca.
JS = r"""
() => {
  const RE = /\[(\d{1,2})\]/;
  let busy = false, queued = false;
  function wrap(root) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode: (n) => !RE.test(n.nodeValue) || n.parentElement.closest('.dd-cite, code, pre, a') ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT });
    const nodes = []; while (walker.nextNode()) nodes.push(walker.currentNode);
    for (const node of nodes) {
      const frag = document.createDocumentFragment();
      node.nodeValue.split(/(\[\d{1,2}\])/).forEach((part) => {
        const m = part.match(/^\[(\d{1,2})\]$/);
        if (!m) { if (part) frag.appendChild(document.createTextNode(part)); return; }
        const a = document.createElement('a');
        a.className = 'dd-cite'; a.dataset.n = m[1]; a.textContent = part; a.setAttribute('role', 'button'); a.tabIndex = 0;
        a.title = 'Lihat sumber ' + part;
        frag.appendChild(a);
      });
      node.replaceWith(frag);
    }
  }
  function run() {
    queued = false; busy = true;
    try { document.querySelectorAll('#dd-chat .bot-row .message-content').forEach(wrap); } catch (e) {}
    busy = false;
  }
  function schedule() { if (!busy && !queued) { queued = true; requestAnimationFrame(run); } }
  const chat = () => document.getElementById('dd-chat');
  new MutationObserver(() => { if (chat()) schedule(); }).observe(document.body, { childList: true, subtree: true, characterData: true });
  function open(el) {
    const tab = [...document.querySelectorAll('#dd-rail [role=tab]')].find((b) => b.textContent.trim() === 'Sumber');
    if (tab) tab.click();
    setTimeout(() => {
      const target = document.getElementById('dd-src-' + el.dataset.n);
      if (!target) return;
      target.scrollIntoView({ block: 'center', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
      target.classList.remove('dd-flash'); void target.offsetWidth; target.classList.add('dd-flash');
    }, 60);
  }
  function countdown() {
    document.querySelectorAll('.dd-count[data-deadline]').forEach((el) => {
      const left = Math.max(0, Math.ceil((Number(el.dataset.deadline) - Date.now()) / 1000));
      el.textContent = left > 0 ? 'Sisa waktu: ' + left + ' dtk' : 'Waktu habis, tindakan dibatalkan otomatis';
    });
  }
  setInterval(countdown, 1000);
  document.addEventListener('click', (e) => { const a = e.target.closest && e.target.closest('.dd-cite'); if (a) open(a); });
  document.addEventListener('keydown', (e) => { if ((e.key === 'Enter' || e.key === ' ') && e.target.classList && e.target.classList.contains('dd-cite')) { e.preventDefault(); open(e.target); } });
}
"""