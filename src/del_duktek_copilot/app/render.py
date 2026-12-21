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
            f'<div class="dd-meta2">{"RAG" if t["group"] == "rag" else "MCP"} · {"baca" if t["read_only"] else "tulis"}</div></td>'
            f'<td><span class="dd-badge {cls}">{esc(_STATUS_LABEL.get(st, st))}</span></td>'
            f'<td class="r">{t["calls"]}</td><td class="r">{t["errors"]}</td><td class="r">{num(t["avg_latency_s"], 2)}</td></tr>')
    failing = [f'{k}: {v["detail"]}' for k, v in health.items() if not v["ok"]]
    alert = f'<div class="dd-alert">Komponen bermasalah — {esc("; ".join(failing))}</div>' if failing else ""
    return (f'<div class="dd-panel">{alert}'
            f'<div class="dd-meta">Server MCP: <b>{"terhubung" if srv["connected"] else "tidak terhubung"}</b> — {esc(srv["detail"])}'
            f' · sambung ulang: {srv["reconnects"]} · sesi aktif: {status["sessions"]}</div>'
            '<table class="dd-table"><thead><tr><th>Alat</th><th>Status</th><th class="r">Panggilan</th><th class="r">Galat</th>'
            f'<th class="r">Rata-rata (dtk)</th></tr></thead><tbody>{"".join(rows) or "<tr><td colspan=5>Belum ada alat terdaftar.</td></tr>"}</tbody></table>'
            '<div class="dd-note">Papan ini bersifat global dan hanya menyimpan nama alat, status, hitungan, dan latensi; isi pesan pengguna tidak disimpan di sini.</div></div>')


def render_approval(name: str, description: str, timeout_s: float) -> str:
    return (f'<div class="dd-approve"><div class="dd-approve-h">Persetujuan diperlukan</div>'
            f'<div>Agen ingin menjalankan alat yang <b>mengubah data</b>: <code>{esc(name)}</code>.</div>'
            + (f'<div class="dd-meta">{esc(description)}</div>' if description else "")
            + f'<div class="dd-meta">Periksa argumen di bawah. Tindakan dibatalkan otomatis bila tidak dijawab dalam {num(timeout_s, 0)} detik.</div></div>')


# ----------------------------------------------------------------------------------------------- gaya
# Arah desain: ruang kerja datar tanpa kartu. Percakapan berupa teks biasa di kiri; bukti (sumber, jejak, status) berupa buku catatan
# di rel kanan. Penanda sitasi [n] pada jawaban menjadi tautan yang melompat ke entri sumbernya. Bahnschrift (bawaan Windows) dipakai
# untuk judul dan angka, Segoe UI Variable untuk teks; tidak ada font yang diunduh, jadi demo tetap jalan tanpa internet.
CSS = """
:root{--dd-canvas:#f1f3f6;--dd-paper:#ffffff;--dd-ink:#1f2933;--dd-muted:#5d6975;--dd-line:#dbe0e6;--dd-soft:#e7ebf0;
--dd-accent:#4a6a8a;--dd-accent-ink:#ffffff;--dd-accent-soft:#e3eaf2;
--dd-ok:#4a6a8a;--dd-warn:#4a6a8a;--dd-err:#4a6a8a;--dd-run:#5d6975;--dd-ok-fill:#4a6a8a;--dd-warn-fill:#9db2c7;--dd-err-fill:#4a6a8a;
--dd-display:"Bahnschrift","DIN Alternate","Segoe UI Variable Display","Segoe UI",system-ui,sans-serif;
--dd-mono:"Cascadia Mono",ui-monospace,Consolas,monospace}
.dark{--dd-canvas:#14181d;--dd-paper:#1b2027;--dd-ink:#e4e8ed;--dd-muted:#98a2ae;--dd-line:#2b333c;--dd-soft:#232a32;
--dd-accent:#8fb0d3;--dd-accent-ink:#10202f;--dd-accent-soft:#22303f;
--dd-ok:#8fb0d3;--dd-warn:#8fb0d3;--dd-err:#8fb0d3;--dd-run:#98a2ae;--dd-ok-fill:#8fb0d3;--dd-warn-fill:#5f7b99;--dd-err-fill:#8fb0d3}
.gradio-container{width:100%!important;max-width:1320px!important;margin:0 auto!important;background:var(--dd-canvas)!important;font-feature-settings:"tnum" 1}
:focus-visible{outline:2px solid var(--dd-accent)!important;outline-offset:2px}
footer{display:none!important}

/* kepala: nama di kiri, status komponen di kanan, tanpa kotak */
#dd-top,#dd-top>*,#dd-top .html-container{background:none!important;border:0!important;box-shadow:none!important;padding:0!important}
#dd-top{align-items:center!important;gap:1rem;margin:.5rem 0 1.5rem}
.dd-head h1{margin:0;font-family:var(--dd-display);font-weight:600;font-size:1.6rem;line-height:1.1;letter-spacing:-.012em;font-variation-settings:"wdth" 90;color:var(--dd-ink)}
.dd-sub{color:var(--dd-muted);font-size:.93rem;margin-top:.3rem}
.dd-chips{display:flex;flex-wrap:wrap;gap:.35rem 1.2rem;justify-content:flex-end}
.dd-chip{display:inline-flex;align-items:center;gap:.45rem;font-size:.85rem;color:var(--dd-muted)}
.dd-chip i{display:none}
.dd-chip:not(.err){display:none}
.dd-chip.err{padding:.1rem .55rem;border-radius:4px;background:var(--dd-accent);color:var(--dd-accent-ink);font-weight:600}

/* dua zona: percakapan | rel bukti. Kolom percakapan setinggi layar: daftar pesan menyusut bila kartu persetujuan muncul. */
#dd-main{gap:2.2rem!important}
#dd-rail{border-left:1px solid var(--dd-line)!important;padding-left:1.6rem!important;align-self:stretch;max-height:calc(100dvh - 150px);overflow-y:auto}
#dd-rail,#dd-conv{background:none!important;box-shadow:none!important}
#dd-conv{display:flex!important;flex-direction:column;flex-wrap:nowrap!important;height:calc(100dvh - 150px);min-height:540px;gap:.5rem!important}
#dd-conv>*{flex:0 0 auto}

/* percakapan datar: jawaban asisten = teks di kanvas, pesan pengguna = blok bertinta di kanan */
#dd-chat{flex:1 1 0!important;height:auto!important;min-height:110px;border:0!important;background:transparent!important;box-shadow:none!important;overflow:hidden}
#dd-chat>.wrapper{height:100%;min-height:0;background:transparent!important}
#dd-chat .panel-wrap,#dd-chat .message-wrap{background:transparent!important}
#dd-chat .top-panel{display:none!important}
#dd-chat .user.message,#dd-chat .bot.message{background:transparent!important;border:0!important;padding:0!important}
#dd-chat .message-row.panel,#dd-chat .message-row.panel.user-row,#dd-chat .message-row.panel.bot-row{background:transparent!important;border:0!important;padding:.35rem 0!important}
#dd-chat .message-wrap{gap:.6rem}
#dd-chat .message-buttons-left,#dd-chat .message-buttons-right{opacity:.5;transition:opacity .15s}
#dd-chat .message-row:hover .message-buttons-left{opacity:1}
#dd-chat .message-content,#dd-chat .prose{font-size:1.02rem;line-height:1.68;color:var(--dd-ink)}
#dd-chat .message-content{max-width:72ch}
#dd-chat .message-content p{margin:.1rem 0 .7rem}
#dd-chat .user-row .message-buttons-right{display:none!important}
#dd-chat .user-row .message.panel-full-width{display:flex;justify-content:flex-end;width:100%}
#dd-chat .user-row .message.panel-full-width>div{flex:0 1 auto!important;width:auto!important;max-width:80%}
#dd-chat .user-row .message-content{background:var(--dd-accent-soft);padding:.6rem .95rem;border-radius:12px 12px 3px 12px;max-width:none}
#dd-chat .user-row .message-content p{margin:0}
#dd-chat .message-content blockquote{margin:.6rem 0;padding:.45rem .9rem;border-left:3px solid var(--dd-warn-fill);background:color-mix(in srgb,var(--dd-warn-fill) 14%,transparent);border-radius:0 6px 6px 0}
#dd-chat .message-content blockquote p{margin:0}
#dd-chat .message-content code{font-family:var(--dd-mono);font-size:.88em;background:var(--dd-soft);padding:.05em .35em;border-radius:4px}
#dd-chat .message-content p:last-child>em:only-child{display:block;font-style:normal;font-size:.82rem;color:var(--dd-muted);margin-top:.2rem}
#dd-chat .placeholder{color:var(--dd-muted);text-align:left;align-items:flex-start;max-width:50ch;margin:0;font-size:1rem;line-height:1.65}
#dd-chat .placeholder h3{font-family:var(--dd-display);font-weight:600;font-size:1.4rem;color:var(--dd-ink);margin:0 0 .5rem}
#dd-chat .icon-button-wrapper{background:transparent!important;border:0!important}
#dd-chat .examples,#dd-chat .example-container{text-align:left}
#dd-chat .examples-holder,#dd-chat .examples{display:flex!important;flex-direction:column!important;gap:0!important;width:100%;max-width:560px}
#dd-chat .example{width:100%!important}
#dd-chat .example:first-child{margin-top:1.1rem!important}
#dd-chat .examples,#dd-chat .examples-holder,#dd-chat .example-container{padding:0!important;margin:0!important}
#dd-chat .example{background:transparent!important;border:0!important;border-top:1px solid var(--dd-soft)!important;border-radius:0!important;box-shadow:none!important;color:var(--dd-muted)!important;text-align:left;padding:.65rem .1rem!important;font-size:.92rem;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
#dd-chat .example:hover{color:var(--dd-accent)!important;background:transparent!important}
.dd-cite{display:inline-block;min-width:1.25em;padding:0 .2em;margin:0 .02em 0 .08em;border-radius:4px;background:var(--dd-accent-soft);color:var(--dd-accent);font-family:var(--dd-display);font-size:.84em;font-weight:600;line-height:1.45;text-align:center;cursor:pointer;text-decoration:none}
.dd-cite:hover{background:var(--dd-accent);color:var(--dd-accent-ink)}

/* penyusun pesan: satu kotak, satu tombol aksi (Kirim atau Hentikan, yang tidak aktif disembunyikan) */
#dd-composer{align-items:flex-end!important;gap:.5rem!important;background:var(--dd-paper)!important;border:1px solid var(--dd-line)!important;border-radius:14px!important;padding:.35rem .4rem .35rem .5rem!important;margin-top:.4rem}
#dd-composer:focus-within{border-color:var(--dd-accent)!important;box-shadow:0 0 0 3px color-mix(in srgb,var(--dd-accent) 18%,transparent)!important}
#dd-composer>*{background:none!important;border:0!important;box-shadow:none!important}
#dd-composer textarea{font-size:1rem!important;line-height:1.5!important;border:0!important;box-shadow:none!important;background:transparent!important;padding:.45rem .4rem!important}
#dd-composer textarea:focus{outline:none!important;box-shadow:none!important}
#dd-composer button{min-width:6.2rem!important;max-width:6.2rem;height:2.5rem;border-radius:10px!important;font-family:var(--dd-display);font-size:.98rem!important;font-weight:600!important;letter-spacing:.01em}
#dd-composer button.primary{background:var(--dd-accent)!important;color:var(--dd-accent-ink)!important;border:0!important}
#dd-composer button.primary:hover:not(:disabled){filter:brightness(1.08)}
#dd-composer button.stop{background:transparent!important;color:var(--dd-err)!important;border:1.5px solid var(--dd-err-fill)!important}
#dd-composer button:disabled{display:none!important}

/* kendali giliran: teks polos, bukan deretan tombol */
.dd-tools{gap:.2rem 1.1rem!important;margin-top:.2rem;flex-wrap:wrap!important;align-items:center!important;background:none!important;border:0!important}
.dd-tools>button{flex:0 0 auto!important;min-width:0!important;width:auto!important;padding:.2rem .1rem!important;border:0!important;background:transparent!important;box-shadow:none!important;color:var(--dd-muted)!important;font-size:.86rem!important;font-weight:500!important;white-space:nowrap}
.dd-tools>button:hover:not(:disabled){color:var(--dd-accent)!important;text-decoration:underline;text-underline-offset:3px}
.dd-tools>button:disabled{opacity:.4}
.dd-tools>button:nth-child(4){margin-left:auto}

/* kartu persetujuan: satu-satunya blok bertekanan, karena menyangkut perubahan data */
#dd-approval{background:transparent!important;border:0!important;border-top:2px solid var(--dd-ink)!important;border-bottom:1px solid var(--dd-line)!important;border-radius:0!important;box-shadow:none!important;gap:.5rem!important;padding:.75rem 0 .85rem!important;margin:.4rem 0 .5rem;overflow:visible}
#dd-approval>*,#dd-approval .block,#dd-approval .form,#dd-approval .html-container{background:none!important;border:0!important;box-shadow:none!important;padding:0!important}
#dd-approval label>span{font-size:.82rem!important;color:var(--dd-muted)!important}
#dd-approval textarea{font-family:var(--dd-mono)!important;font-size:.84rem!important;background:var(--dd-paper)!important;border:1px solid var(--dd-line)!important;border-radius:2px!important}
#dd-approval .form{gap:.6rem!important}
#dd-approval .row{gap:1.2rem!important;justify-content:flex-end!important;align-items:center!important;flex-wrap:wrap!important;margin-top:.2rem}
#dd-approval button{flex:0 0 auto!important;min-width:0!important;width:auto!important;white-space:nowrap;font-size:.9rem!important;box-shadow:none!important}
#dd-approval button.primary{order:3;background:var(--dd-accent)!important;color:var(--dd-accent-ink)!important;border:0!important;border-radius:4px!important;padding:.5rem 1.4rem!important;font-weight:600!important}
#dd-approval button.secondary{order:2;background:transparent!important;border:0!important;color:var(--dd-accent)!important;font-weight:500!important;padding:.3rem 0!important;text-decoration:underline;text-underline-offset:3px}
#dd-approval button.stop{order:1;background:transparent!important;border:0!important;color:var(--dd-muted)!important;font-weight:500!important;padding:.3rem 0!important;text-decoration:underline;text-underline-offset:3px}
#dd-approval button.stop:hover,#dd-approval button.secondary:hover{color:var(--dd-ink)!important}
.dd-approve{padding:0}
.dd-approve-h{font-family:var(--dd-display);font-weight:600;font-size:1.1rem;margin-bottom:.3rem;color:var(--dd-ink)}

/* rel kanan: tab bergaris bawah */
#dd-rail .tab-wrapper{border:0!important;border-bottom:1px solid var(--dd-line)!important}
#dd-rail .tab-container{border:0!important;gap:1.3rem}
#dd-rail .tab-container::after{display:none!important}
#dd-rail .tab-container button{font-family:var(--dd-display);font-size:1rem!important;font-weight:500!important;color:var(--dd-muted)!important;background:none!important;border:0!important;padding:.5rem 0!important;margin-bottom:-1px}
#dd-rail .tab-container button.selected{color:var(--dd-ink)!important;box-shadow:inset 0 -2px 0 var(--dd-accent)!important}
#dd-rail .tabitem,#dd-rail .block{background:none!important;border:0!important;box-shadow:none!important;padding-left:0!important;padding-right:0!important}
#dd-refresh{align-self:flex-start!important;width:auto!important;min-width:0!important;flex:0 0 auto!important;margin-top:.4rem;border:0!important;background:none!important;color:var(--dd-muted)!important;padding:0!important;font-size:.85rem!important;box-shadow:none!important}

/* isi panel */
.dd-panel{font-size:.93rem;line-height:1.55;color:var(--dd-ink);overflow-x:auto}
.dd-h{font-family:var(--dd-display);font-weight:600;font-size:1.05rem;margin:.2rem 0 .5rem}
.dd-empty{color:var(--dd-muted);padding:.4rem 0;max-width:46ch}
.dd-note{color:var(--dd-muted);font-size:.83rem;margin:.5rem 0}
.dd-alert{border-left:3px solid var(--dd-err-fill);padding:.4rem .75rem;margin-bottom:.9rem;background:color-mix(in srgb,var(--dd-err-fill) 14%,transparent);border-radius:0 6px 6px 0}
.dd-src{display:grid;grid-template-columns:2.4rem 1fr;gap:.4rem;padding:1rem 0;border-top:1px solid var(--dd-line);scroll-margin-top:1rem}
.dd-h+.dd-src{border-top:0;padding-top:.3rem}
.dd-src.dd-flash{animation:dd-flash 1.6s ease-out}
@keyframes dd-flash{0%{background:var(--dd-accent-soft)}100%{background:transparent}}
.dd-ref{font-family:var(--dd-display);font-weight:600;font-size:1.3rem;line-height:1.2;color:var(--dd-accent)}
.dd-title{font-weight:600;line-height:1.35}
.dd-meta{color:var(--dd-muted);font-size:.85rem;margin:.25rem 0}
.dd-meta2{color:var(--dd-muted);font-size:.8rem}
.dd-meta2 b{font-weight:600;color:var(--dd-ink)}
.dd-id{font-size:.76rem;color:var(--dd-muted);margin-top:.4rem;word-break:break-all}
.dd-id code,.dd-panel code{font-family:var(--dd-mono);font-size:.9em;background:none;padding:0}
.dd-quote{margin:.55rem 0;padding:.15rem 0 .15rem .85rem;border-left:3px solid var(--dd-accent-soft);font-size:.88rem;white-space:pre-wrap;color:var(--dd-ink)}
.dd-src details>summary{cursor:pointer;color:var(--dd-accent);font-size:.85rem}
.dd-bar{position:relative;height:4px;border-radius:2px;background:var(--dd-soft);margin:.6rem 0}
.dd-bar-fill{position:absolute;left:0;top:0;bottom:0;border-radius:2px;background:var(--dd-ok-fill)}
.dd-bar-fill.dd-near{background:var(--dd-warn-fill)}
.dd-bar-tick{position:absolute;top:-4px;bottom:-4px;width:2px;background:var(--dd-ink)}
.dd-badge{display:inline-block;padding:.02rem .45rem;border-radius:4px;font-size:.76rem;font-weight:600;line-height:1.5;color:var(--dd-muted);background:color-mix(in srgb,currentColor 12%,transparent)}
.dd-badge.ok{color:var(--dd-accent)}.dd-badge.warn{color:var(--dd-accent);background:transparent;box-shadow:inset 0 0 0 1px var(--dd-accent)}
.dd-badge.err{color:var(--dd-accent-ink);background:var(--dd-accent)}.dd-badge.run,.dd-badge.idle{color:var(--dd-muted)}
.dd-badge.idle{color:var(--dd-muted)}
.dd-turn{margin:.2rem 0 1.1rem}
.dd-turn>summary{cursor:pointer;font-weight:600;padding:.3rem 0}
.dd-step{margin:0 0 0 .6rem;padding:.25rem 0 .25rem 1rem;border-left:2px solid var(--dd-line)}
.dd-step>summary{cursor:pointer;font-weight:500;padding:.15rem 0}
.dd-body{padding:.3rem 0 .5rem}
.dd-row{margin:.4rem 0}
.dd-row pre{margin:.3rem 0;padding:.6rem .75rem;border-radius:8px;background:var(--dd-canvas);border:1px solid var(--dd-line);overflow:auto;max-height:240px;font-family:var(--dd-mono);font-size:.78rem;white-space:pre-wrap;word-break:break-word}
.dd-n{display:inline-block;min-width:1.4rem;text-align:center;border-radius:999px;background:var(--dd-accent);color:var(--dd-accent-ink);font-family:var(--dd-display);font-size:.76rem;font-weight:600;margin-right:.3rem}
.dd-table{width:100%;border:0!important;border-collapse:collapse;font-size:.84rem;margin-top:.7rem;table-layout:auto}
.dd-table tr,.dd-table thead,.dd-table tbody{border:0!important;background:none!important}
.dd-table th{font-weight:600;color:var(--dd-muted)}
.dd-table th,.dd-table td{padding:.5rem .4rem;border:0!important;border-bottom:1px solid var(--dd-line)!important;text-align:left;vertical-align:top;background:none!important}
.dd-table .r{text-align:right;font-variant-numeric:tabular-nums}

@media (max-width:900px){#dd-main{flex-direction:column!important}#dd-rail{border-left:0!important;padding-left:0!important;border-top:1px solid var(--dd-line);padding-top:1rem!important;max-height:none;overflow:visible}
#dd-conv{height:auto;min-height:0}#dd-chat{flex:none!important;height:56dvh!important}.dd-chips{justify-content:flex-start}#dd-top{flex-direction:column;align-items:flex-start!important}
.dd-tools>button:nth-child(4){margin-left:0}}
@media (prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important}}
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
  document.addEventListener('click', (e) => { const a = e.target.closest && e.target.closest('.dd-cite'); if (a) open(a); });
  document.addEventListener('keydown', (e) => { if ((e.key === 'Enter' || e.key === ' ') && e.target.classList && e.target.classList.contains('dd-cite')) { e.preventDefault(); open(e.target); } });
}
"""
