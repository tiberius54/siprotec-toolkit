"""MCP server: exposes the toolkit to any MCP-capable agent (Claude, Codex, Astra).

Run over stdio:  python -m siprotec_toolkit.mcp_server

Safety: no tool talks to a relay. The only write tools create a NEW TEA-X
file (never over the source) and record session steps.
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from siprotec_toolkit.capture.recorder import Recorder
from siprotec_toolkit.core import fault_analysis as fa
from siprotec_toolkit.core import record_health as rh
from siprotec_toolkit.core import scl_checks as sc
from siprotec_toolkit.core import settings_diff as sd
from siprotec_toolkit.formats import comtrade, scl, teax
from siprotec_toolkit.formats.teax_write import edit_file
from siprotec_toolkit.generators import guide

server = MCPServer(
    "siprotec-toolkit",
    instructions=(
        "Offline tools for SIPROTEC 5 / DIGSI 5 files. Never load anything to a relay. "
        "Prefer these file tools over clicking in DIGSI. Edited TEA-X files go to new paths "
        "and are imported into a project COPY by the engineer, who approves every import. "
        "After any import, re-export and call diff_teax to prove only intended settings changed."
    ),
)

_recorders: dict[str, Recorder] = {}


@server.tool()
def analyze_record(cfg_path: str) -> dict:
    """Health check, phase-current phasors and event sequence for a COMTRADE record (.cfg)."""
    rec = comtrade.load(cfg_path)
    phases = [c.name for c in rec.analogs if c.name.endswith((":I A", ":I B", ":I C")) and c.scaling_is_finite]
    return {
        "station": rec.station, "device": rec.device_id, "start": str(rec.start),
        "header": rec.header, "samples": rec.n_samples, "rate_hz": rec.rates[0][0],
        "health": [asdict(f) for f in rh.check_record(rec)],
        "phasors": [asdict(p) for p in fa.phasor_summary(rec, phases)] if phases else [],
        "events": [asdict(e) for e in fa.sequence_of_events(rec)],
    }


@server.tool()
def diff_teax(before_path: str, after_path: str) -> list[dict]:
    """Settings that differ between two TEA-X exports (keyed on DIGSI unique ids)."""
    return [asdict(c) for c in sd.diff(teax.load(before_path), teax.load(after_path))]


@server.tool()
def find_settings(teax_path: str, text: str, limit: int = 50) -> list[dict]:
    """Settings whose name, function path or internal name contains text."""
    return [
        {"uid": s.uid, "path": s.path, "name": s.name, "value": s.display(), "groups": s.values, "read_only": s.read_only}
        for s in teax.load(teax_path).find(text)[:limit]
    ]


@server.tool()
def edit_teax_copy(source_path: str, output_path: str, changes: dict[str, str]) -> list[dict]:
    """Write a NEW TEA-X with setting values changed ({uid: raw value}, group 1).

    Returns the verified diff between source and output. The engineer imports
    the output into a project copy; nothing is sent to a device.
    """
    if Path(output_path).exists():
        raise ValueError("output_path exists; choose a new file name")
    edit_file(source_path, output_path, list(changes.items()))
    return [asdict(c) for c in sd.diff(teax.load(source_path), teax.load(output_path))]


@server.tool()
def check_scl(scl_path: str) -> dict:
    """IEDs, GOOSE/SV control blocks, subscriptions and consistency issues of an SCD/CID/IID."""
    doc = scl.load(scl_path)
    return {
        "header": {"id": doc.header_id, "version": doc.header_version, "revision": doc.header_revision},
        "ieds": [asdict(i) for i in doc.ieds.values()],
        "control_blocks": [
            {"ref": c.ref, "kind": c.kind, "dataset": c.dataset, "items": len(c.fcdas),
             "subscribers": c.subscribers, "address": c.address} for c in doc.control_blocks
        ],
        "subscriptions": [{"subscriber": s, "control_block": cb, "inputs": n} for (s, cb), n in sc.subscriptions(doc).items()],
        "issues": [asdict(i) for i in sc.check(doc)],
    }


@server.tool()
def start_session(sessions_root: str, session_id: str, title: str, device: str = "",
                  watch_teax: str = "", driver: str = "ai") -> dict:
    """Start (or resume) a recorded session. Steps get screenshots; a watched TEA-X adds verified diffs."""
    rec = Recorder(sessions_root, session_id, title, device=device, driver=driver, watch_teax=watch_teax or None)
    _recorders[session_id] = rec
    return {"folder": str(rec.dir), "steps": len(rec.log["steps"])}


@server.tool()
def capture_step(session_id: str, stage: str, action: str, ui_path: str = "", why: str = "") -> dict:
    """Take a screenshot and add a step to a started session."""
    return _recorders[session_id].capture(stage, action, ui_path=ui_path, why=why)


@server.tool()
def build_guide(session_folder: str) -> str:
    """Write guide.md and guide.html (images embedded) for a session folder; returns the HTML path."""
    return str(guide.write(session_folder))


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
