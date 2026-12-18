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
from siprotec_toolkit.formats import comtrade, dz5, scl, teax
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


def _record_summary(rec) -> dict:
    phases = [c.name for c in rec.analogs if c.name.endswith((":I A", ":I B", ":I C")) and c.scaling_is_finite]
    return {
        "station": rec.station, "device": rec.device_id, "start": str(rec.start),
        "header": rec.header, "samples": rec.n_samples, "rate_hz": rec.rates[0][0],
        "health": [asdict(f) for f in rh.check_record(rec)],
        "phasors": [asdict(p) for p in fa.phasor_summary(rec, phases)] if phases else [],
        "events": [asdict(e) for e in fa.sequence_of_events(rec)],
    }


@server.tool()
def analyze_record(cfg_path: str) -> dict:
    """Health check, phase-current phasors and event sequence for a COMTRADE record (.cfg)."""
    return _record_summary(comtrade.load(cfg_path))


@server.tool()
def dz5_inventory(archive_path: str) -> dict:
    """What a DIGSI 5 project archive (.dz5) holds, read without DIGSI: DIGSI version, devices,
    IEC 61850 station files and fault records. Device settings are not readable from a .dz5;
    use a TEA-X export for those."""
    with dz5.Archive(archive_path) as arc:
        inv = arc.inventory()
    return {**asdict(inv), "records": [r.number for r in inv.records]}


@server.tool()
def analyze_dz5_record(archive_path: str, record_number: int) -> dict:
    """Health check, phasors and event sequence for a fault record inside a .dz5, decoded
    from the relay's own record files (no DIGSI or COMTRADE export needed)."""
    with dz5.Archive(archive_path) as arc:
        return _record_summary(arc.record(record_number))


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


@server.tool()
def check_supervision(before_path: str, after_path: str) -> list[dict]:
    """Compare two exports (both .scd or both .teax) and report GOOSE/SV supervision references that were
    cleared or changed, subscriptions or control blocks that changed, and subscriptions nothing supervises.
    Run it after every import into a project copy."""
    from siprotec_toolkit.core import supervision as sv

    if before_path.lower().endswith(".teax"):
        found = sv.teax_cleared(teax.load(before_path), teax.load(after_path))
    else:
        found = sv.scd_diff(before_path, after_path)
    return [asdict(f) for f in found]


@server.tool()
def derive_guide(
    teax_path: str,
    out_folder: str,
    baseline_teax: str = "",
    scd_path: str = "",
    manuals_db: str = "",
) -> dict:
    """Derive configuration steps from a finished project's TEA-X and write steplog.json, guide.md and guide.html.

    baseline_teax: export of a blank device with the same product code; with it only real changes become steps.
    scd_path: the IEC 61850 station SCD, for GOOSE/SV publication and subscription steps.
    Every step's changes come from the files. ui_path values are DIGSI menu paths to confirm with screenshots.
    """
    from siprotec_toolkit.capture import steplog
    from siprotec_toolkit.core import derive
    from siprotec_toolkit.formats import teax_model
    from siprotec_toolkit.knowledge import manuals

    dev = teax_model.load(teax_path)
    log = derive.derive(
        teax.load(teax_path), dev,
        baseline=teax.load(baseline_teax) if baseline_teax else None,
        baseline_dev=teax_model.load(baseline_teax) if baseline_teax else None,
        scd=scl.load(scd_path) if scd_path else None,
        refs=manuals.ref_finder(manuals_db or manuals.default_db(), dev.device_type),
    )
    d = Path(out_folder)
    d.mkdir(parents=True, exist_ok=True)
    steplog.save(log, d / "steplog.json")
    return {"steps": len(log["steps"]), "guide": str(guide.write(d)),
            "outline": [f"{s['n']}. [{s['stage']}] {s['action']}" for s in log["steps"]]}


@server.tool()
def search_manuals(query: str, document: str = "", limit: int = 5, manuals_db: str = "") -> list[dict]:
    """Search the indexed SIPROTEC/DIGSI manuals page by page. Returns document, page, section, snippet and link.

    document narrows to titles containing that text (e.g. "7SX8", "6MU8", "DIGSI").
    Index first with: siprotec manuals index <folder of PDFs>. manuals_db defaults to the repo's
    data/manuals.db (or $SIPROTEC_MANUALS_DB), not the client's working folder.
    """
    from siprotec_toolkit.knowledge import manuals

    return [asdict(h) for h in manuals.search_any(query, manuals_db or manuals.default_db(), limit=limit, doc=document)]


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
