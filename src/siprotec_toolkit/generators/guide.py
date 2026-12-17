"""Turn a step log into a step-by-step engineering guide.

Writes guide.md (images linked) and guide.html (images embedded, one file
to share or print to PDF) into the session folder.
"""

from __future__ import annotations

import base64
import html
from itertools import groupby
from pathlib import Path

from siprotec_toolkit.capture import steplog


def _stages(log: dict):
    return [(stage, list(steps)) for stage, steps in groupby(log["steps"], key=lambda s: s["stage"])]


def _ref_text(r: dict) -> str:
    t = r["doc"] + (f", p. {r['page']}" if r.get("page") else "") + (f", {r['section']}" if r.get("section") else "")
    return f"[{t}]({r['url']})" if r.get("url") else t


def markdown(log: dict) -> str:
    s = log["session"]
    out = [f"# {s['title']}", ""]
    meta = [s.get("device"), s.get("tool"), s.get("tool_version"), s.get("started", "")[:10]]
    out += [" · ".join(m for m in meta if m), ""]
    if s.get("origin") == "derived":
        out += ["> Steps derived from a finished project, verified by settings diff.", ""]
    for i, (stage, steps) in enumerate(_stages(log), 1):
        out += [f"## {i}. {stage}", ""]
        for st in steps:
            out.append(f"**Step {st['n']}. {st['action']}**")
            out.append("")
            if st.get("ui_path"):
                out += [f"Where: `{st['ui_path']}`", ""]
            if st.get("why"):
                out += [st["why"], ""]
            if st.get("verified_changes"):
                out += ["| Setting | From | To |", "| --- | --- | --- |"]
                for c in st["verified_changes"]:
                    out.append(f"| {c['param']} | {c.get('from') or ''} | {c.get('to') or ''} |")
                out.append("")
            if st.get("screens", {}).get("after"):
                out += [f"![Step {st['n']}]({st['screens']['after']})", ""]
            if st.get("manual_refs"):
                out += ["Reference: " + "; ".join(_ref_text(r) for r in st["manual_refs"]), ""]
            if st.get("notes"):
                out += [f"> {st['notes']}", ""]
    return "\n".join(out).rstrip() + "\n"


def to_html(log: dict, base: Path) -> str:
    s = log["session"]
    e = html.escape
    parts = [
        "<!DOCTYPE html><html><head><meta charset='utf-8'>",
        f"<title>{e(s['title'])}</title>",
        "<style>body{font:15px/1.5 Segoe UI,Arial,sans-serif;max-width:960px;margin:2em auto;padding:0 1em;color:#222}"
        "h1{font-size:1.6em}h2{margin-top:2em;border-bottom:1px solid #ddd}"
        ".step{margin:1.2em 0 2em}.where{font-family:Consolas,monospace;background:#f4f4f4;padding:2px 6px}"
        "img{max-width:100%;border:1px solid #ccc;margin-top:.5em}table{border-collapse:collapse;margin:.5em 0}"
        "td,th{border:1px solid #ccc;padding:4px 8px;text-align:left}.ref{color:#555;font-size:.9em}"
        "@media print{.step{page-break-inside:avoid}}</style></head><body>",
        f"<h1>{e(s['title'])}</h1>",
        f"<p>{e(' · '.join(m for m in [s.get('device'), s.get('tool'), s.get('started', '')[:10]] if m))}</p>",
    ]
    for i, (stage, steps) in enumerate(_stages(log), 1):
        parts.append(f"<h2>{i}. {e(stage)}</h2>")
        for st in steps:
            parts.append(f"<div class='step'><p><b>Step {st['n']}. {e(st['action'])}</b></p>")
            if st.get("ui_path"):
                parts.append(f"<p>Where: <span class='where'>{e(st['ui_path'])}</span></p>")
            if st.get("why"):
                parts.append(f"<p>{e(st['why'])}</p>")
            if st.get("verified_changes"):
                parts.append("<table><tr><th>Setting</th><th>From</th><th>To</th></tr>")
                for c in st["verified_changes"]:
                    parts.append(f"<tr><td>{e(c['param'])}</td><td>{e(str(c.get('from') or ''))}</td>"
                                 f"<td>{e(str(c.get('to') or ''))}</td></tr>")
                parts.append("</table>")
            img = st.get("screens", {}).get("after")
            if img and (base / img).exists():
                b64 = base64.b64encode((base / img).read_bytes()).decode()
                parts.append(f"<img alt='Step {st['n']}' src='data:image/png;base64,{b64}'>")
            if st.get("manual_refs"):
                parts.append("<p class='ref'>Reference: " + "; ".join(e(_ref_text(r)) for r in st["manual_refs"]) + "</p>")
            if st.get("notes"):
                parts.append(f"<p class='ref'>{e(st['notes'])}</p>")
            parts.append("</div>")
    parts.append("</body></html>")
    return "\n".join(parts)


def write(session_dir: str | Path) -> Path:
    """Write guide.md and guide.html for a session folder; returns the HTML path."""
    d = Path(session_dir)
    log = steplog.load(d / "steplog.json")
    (d / "guide.md").write_text(markdown(log), encoding="utf-8")
    out = d / "guide.html"
    out.write_text(to_html(log, d), encoding="utf-8")
    return out
