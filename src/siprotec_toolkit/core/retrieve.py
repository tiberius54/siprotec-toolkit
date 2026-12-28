"""What SIPROTEC Tools collected from devices ("Retrieve configuration and logs"), read from disk.

SIPROTEC Tools (V2.60) writes, under ``Downloads\\SIPROTEC Tools``::

    <start time>_Devicedata/            one per tool start
      <device name>_<IP>/               one per device
        <time>_<device>.tcf             configuration
        <time>_<device>_COMFEDE_English.xml / .html   all device logs
        <time>_HardwareInfo.json        modules (newer tool versions)
        Records/                        COMTRADE files and PQ data
        Diagnostics/<time>_ DevDiagnosis.log

Any part can be missing: the engineer can deselect it, or the device refuses
it. A device folder is recognised by what it holds, so a session folder, a
folder of sessions, one device folder or a zip of any of them can be opened.

This module only reads. ``save_copy`` copies folders into the toolkit's
git-ignored data folder. Nothing here talks to a device.
"""

from __future__ import annotations

import json
import re
import shutil
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from siprotec_toolkit.formats import comfede, tcf

DEFAULT_COPY_ROOT = Path("data/retrieves")
MAX_UNZIPPED = 4 * 1024**3
MAX_DEPTH = 5
# A clock this far off can't be a time-zone difference.
CLOCK_ERROR = timedelta(hours=26)
CLOCK_NOTE = timedelta(minutes=5)
OFF = {"", "off", "false", "0", "none"}

_STAMP = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d-\d\d-\d\d)_")
_NAME_IP = re.compile(r"^(?P<name>.+)_(?P<ip>\d{1,3}(?:\.\d{1,3}){3})$")
_DIAG_ID = re.compile(rb"([67][A-Z]{2}\d{2}-[A-Z0-9-]{20,}).{1,12}?([A-Z]{2}\d{10})", re.S)
_PQ = re.compile(r"^SIP_[A-Z]{2}|_SIP_[A-Z]{2}", re.I)


@dataclass
class Finding:
    severity: str  # error / warning / info
    rule: str
    detail: str


@dataclass
class Retrieve:
    """One device as it was retrieved at one time."""

    folder: Path
    session: str
    time: datetime | None  # PC time of the retrieve
    name: str
    ip: str
    serial: str = ""
    product_code: str = ""
    firmware: str = ""
    config: tcf.Tcf | None = None
    logs: comfede.DeviceLogs | None = None
    modules: list[dict] = field(default_factory=list)
    records: list[Path] = field(default_factory=list)  # COMTRADE .cfg
    unsupported_records: list[Path] = field(default_factory=list)  # COMTRADE .cff
    pq_files: list[Path] = field(default_factory=list)
    diagnostics: Path | None = None
    errors: list[str] = field(default_factory=list)

    @property
    def device_type(self) -> str:
        return self.product_code.split("-", 1)[0]

    @property
    def key(self) -> str:
        """The same relay across retrieves: serial number, else name (a device can be renamed)."""
        return self.serial or f"name:{self.name}"


# ---- reading ---------------------------------------------------------------------

def default_folder() -> Path:
    return Path.home() / "Downloads" / "SIPROTEC Tools"


def _is_device_folder(files: list[Path], folder: Path) -> bool:
    if any(f.suffix.lower() == ".tcf" or "_comfede_" in f.name.lower() or f.name.lower().endswith("hardwareinfo.json")
           for f in files):
        return True
    # a retrieve can come back with nothing in it, or with diagnostics or records only
    return bool(_NAME_IP.match(folder.name)) and not any(
        d.is_dir() and d.name.lower() not in ("records", "diagnostics") for d in folder.iterdir())


def device_folders(root: Path) -> list[Path]:
    out: list[Path] = []

    def walk(d: Path, depth: int) -> None:
        kids = sorted(d.iterdir())
        if _is_device_folder([k for k in kids if k.is_file()], d):
            out.append(d)
        elif depth < MAX_DEPTH:
            for k in kids:
                if k.is_dir() and not k.is_symlink():
                    walk(k, depth + 1)

    walk(root, 0)
    return out


def _stamp(name: str) -> datetime | None:
    m = _STAMP.match(name)
    try:
        return datetime.strptime(m.group(1), "%Y-%m-%dT%H-%M-%S") if m else None
    except ValueError:
        return None


def _modules(path: Path) -> tuple[dict, list[dict]]:
    j = json.loads(path.read_text(encoding="utf-8-sig"))
    return j, [{"slot": m.get("Slot", ""), "type": m.get("Type", ""), "serial": m.get("SerialNumber", ""),
                "order": m.get("OrderNumber", ""), "fpga": m.get("FpgaVersion", ""), "version": m.get("Version", "")}
               for m in j.get("HardwareModules") or []]


def read_device(folder: Path) -> Retrieve:
    """Read one device folder. A damaged part is reported in ``errors``; the rest is still read."""
    m = _NAME_IP.match(folder.name)
    r = Retrieve(folder=folder, session=folder.parent.name, time=None,
                 name=m["name"] if m else folder.name, ip=m["ip"] if m else "")
    files = sorted(p for p in folder.rglob("*") if p.is_file())
    top = [p for p in files if p.parent == folder]
    r.time = min((t for t in (_stamp(p.name) for p in top) if t), default=None) or min(
        (t for t in (_stamp(p.name) for p in files if p.parent.name.lower() == "diagnostics") if t),
        default=None) or _stamp(folder.parent.name + "_")

    def part(p: Path, read):
        try:
            return read(p)
        except Exception as e:  # noqa: BLE001 - one damaged file must not hide the others
            r.errors.append(f"{p.name}: {type(e).__name__}: {e}")
            return None

    tcfs = [p for p in top if p.suffix.lower() == ".tcf"]
    if tcfs:
        r.config = part(tcfs[-1], tcf.load)
    xml = [p for p in top if p.suffix.lower() == ".xml" and "_comfede_" in p.name.lower()]
    if xml:
        r.logs = part(next((p for p in xml if "english" in p.name.lower()), xml[0]), comfede.load)
    hw_json = next((p for p in top if p.name.lower().endswith("hardwareinfo.json")), None)
    hw = part(hw_json, _modules) if hw_json else None
    r.diagnostics = next((p for p in files if p.parent.name.lower() == "diagnostics" and p.suffix.lower() == ".log"), None)
    for p in files:
        ext = p.suffix.lower()
        if _PQ.search(p.name):
            r.pq_files.append(p)
        elif ext == ".cfg":
            r.records.append(p)
        elif ext == ".cff":
            r.unsupported_records.append(p)

    if hw:
        r.serial, r.modules = hw[0].get("SerialNumber", "") or "", hw[1]
    if r.config:
        r.product_code, r.firmware = r.config.product_code, r.config.config_version
        r.name = r.config.device_name or r.name
    if r.logs:
        r.serial = r.serial or r.logs.serial
        r.product_code = r.product_code or r.logs.product_code
        r.firmware = r.firmware or r.logs.firmware
    if r.diagnostics and not (r.serial and r.product_code):
        with open(r.diagnostics, "rb") as f:
            d = _DIAG_ID.search(f.read(2048))
        if d:
            r.product_code = r.product_code or d[1].decode()
            r.serial = r.serial or d[2].decode()
    return r


def unzip(path: Path, dest: Path) -> Path:
    with zipfile.ZipFile(path) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED:
            raise ValueError(f"{path.name} unpacks to more than 4 GB")
        z.extractall(dest)  # zipfile drops absolute paths and '..'
    return dest


def _without_copies(folders: list[Path]) -> list[Path]:
    """Drop copies of a download (an unpacked zip beside the original): same folder name, same files and sizes.
    File names carry the retrieve time, so two different downloads never look the same. The shallowest one is kept."""
    seen, out = set(), []
    for d in sorted(folders, key=lambda f: len(f.parts)):
        files = tuple(sorted((f.relative_to(d).as_posix(), f.stat().st_size) for f in d.rglob("*") if f.is_file()))
        if files and (d.name, files) in seen:
            continue
        seen.add((d.name, files))
        out.append(d)
    return out


def scan(path: str | Path, workdir: Path | None = None) -> list[Retrieve]:
    """Every device retrieve under a folder (or in a zip, unpacked into workdir), oldest first."""
    p = Path(str(path).strip().strip('"')).expanduser()
    if p.is_file() and p.suffix.lower() == ".zip":
        if workdir is None:
            raise ValueError("a zip needs a work folder to unpack into")
        p = unzip(p, workdir / p.stem)
    if not p.is_dir():
        raise ValueError(f"no such folder: {p}")
    found = [read_device(f) for f in _without_copies(device_folders(p))]
    if not found:
        raise ValueError(f"no SIPROTEC Tools device data under {p} (expected folders with a .tcf or COMFEDE log)")
    return sorted(found, key=lambda r: (r.time or datetime.min, r.name))


def save_copy(retrieves: list[Retrieve], root: Path = DEFAULT_COPY_ROOT) -> tuple[list[Path], list[Path]]:
    """Copy device folders to root/<session>/<device>. Existing copies are left alone. Returns (new, already there)."""
    new, there = [], []
    for r in retrieves:
        session = r.session if _stamp(r.session) else (f"{r.time:%Y-%m-%dT%H-%M-%S}_Devicedata" if r.time else "undated")
        dest = Path(root) / session / r.folder.name
        if dest.exists():
            there.append(dest)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        partial = dest.with_name(dest.name + ".partial")
        shutil.rmtree(partial, ignore_errors=True)  # left over from an interrupted copy
        shutil.copytree(r.folder, partial)
        partial.rename(dest)
        new.append(dest)
    return new, there


# ---- faults ----------------------------------------------------------------------

def faults(r: Retrieve) -> list[dict]:
    """One row per fault-log entry: when, how long, what picked up and operated."""
    log = r.logs.log("fault log") if r.logs else None
    out = []
    for e in log.entries if log else []:
        on = [ev for ev in e.events if ev.value.lower() not in OFF]
        def names(*ends: str) -> list[str]:
            return list(dict.fromkeys(ev.signal for ev in on if ev.signal.lower().endswith(ends)))
        times = [ev.time for ev in e.events if ev.time]
        out.append({
            "entry": e.id, "time": e.time, "events": len(e.events),
            "duration_ms": round((max(times) - min(times)).total_seconds() * 1000, 1) if times else None,
            "picked_up": names(": pickup"), "operated": names(": operate"),
            "tripped": names(": trip/open cmd.", ": trip"),
        })
    return out


# ---- checks ----------------------------------------------------------------------

def _clock(r: Retrieve) -> list[Finding]:
    # Log order, not time order: after a restart without time sync the clock starts again in the past.
    log = r.logs.log("operational") if r.logs else None
    events = [e for e in log.events if e.time] if log else []
    if not events:
        return []
    out = []
    last = events[-1]
    if r.time:
        diff = r.time - last.time
        # Connecting logs "DIGSI active = on", so when that is the last entry its time is the device clock.
        connected = last.signal.lower().endswith("digsi active") and last.value.lower() == "on"
        at = f"device log {last.time:%Y-%m-%d %H:%M}, PC {r.time:%Y-%m-%d %H:%M}"
        if diff < -CLOCK_ERROR or (connected and diff > CLOCK_ERROR):
            out.append(Finding("warning", "clock_wrong", f"Device clock was wrong at the retrieve ({at}). "
                               "Log and record times are not real times."))
        elif connected and abs(diff) > CLOCK_NOTE:
            out.append(Finding("info", "clock_offset",
                               f"Device clock and PC differ by {abs(diff)} ({at}): time zone or clock error."))
    back = sum(1 for x, y in zip(events, events[1:]) if x.time - y.time > CLOCK_NOTE)
    if back:
        out.append(Finding("info", "clock_jumped_back", f"The device clock jumped back {back} time(s) in the operational "
                           "log (set, or restarted without time sync). Follow the entry numbers, not the times."))
    return out


def check(r: Retrieve) -> list[Finding]:
    out = [Finding("error", "unreadable_file", e) for e in r.errors]
    if r.config:
        for f in r.config.files:
            if f.state in ("missing", "changed"):
                out.append(Finding("error", "tcf_damaged", f"{f.name} is "
                                   + ("missing from the TCF" if f.state == "missing"
                                      else "not the file the TCF manifest describes (SHA-256 differs)")))
    elif not any(".tcf" in e.lower() for e in r.errors):
        out.append(Finding("warning", "no_configuration", "No TCF configuration in this retrieve."))
    if r.logs is None and not any("comfede" in e.lower() for e in r.errors):
        out.append(Finding("warning", "no_logs", "No device logs in this retrieve (not selected, or the download failed)."))
    out += _clock(r)
    fl = faults(r)
    if fl and not (r.records or r.unsupported_records):
        out.append(Finding("warning", "no_records", f"The fault log lists {len(fl)} fault(s) but no fault records were retrieved."))
    if r.unsupported_records:
        out.append(Finding("info", "cff_records", f"{len(r.unsupported_records)} single-file COMTRADE record(s) (.cff) "
                                                  "can't be opened yet; open them in SIGRA."))
    if r.logs:
        last: dict[str, comfede.Event] = {}
        for g in r.logs.logs:
            for e in g.events:
                if e.signal.lower().endswith("diagnosis error"):
                    last[e.signal] = e
        for e in last.values():
            if e.value.lower() not in OFF | {"no error", "ok"}:
                out.append(Finding("warning", "supervision_error", f"{e.signal}: last logged as \"{e.value}\"."))
        bad = [e for g in r.logs.logs for e in g.events if e.validity.lower().startswith(("invalid", "questionable"))]
        if bad:
            names = list(dict.fromkeys(e.signal for e in bad))
            out.append(Finding("info", "quality_not_good", f"{len(bad)} log entries with quality not good, e.g. {names[0]}."))
    return out


# ---- comparing retrieves of one relay --------------------------------------------

@dataclass
class Change:
    what: str
    before: str
    after: str


def compare(a: Retrieve, b: Retrieve) -> list[Change]:
    """What changed on one relay between two retrieves, from identity and checksums (not setting by setting)."""
    out: list[Change] = []

    def put(what: str, x, y) -> None:
        if x and y and x != y:
            out.append(Change(what, str(x), str(y)))

    put("Device name", a.name, b.name)
    put("Product code", a.product_code, b.product_code)
    if a.config and b.config:
        put("Configuration version", a.config.config_version, b.config.config_version)
        put("Communication version", a.config.com_version, b.config.com_version)
        put("Used function points", a.config.function_points, b.config.function_points)
        ia, ib = ({i["name"]: i["ip"] for i in c.interfaces} for c in (a.config, b.config))
        for n in dict.fromkeys([*ia, *ib]):
            if ia.get(n) != ib.get(n):
                out.append(Change(f"IP address {n}", ia.get(n, "none"), ib.get(n, "none")))
        fa, fb = ({(f.component, f.position, f.name): f for f in c.files} for c in (a.config, b.config))
        for k in dict.fromkeys([*fa, *fb]):
            label = {"DCF": "Device configuration (settings, routing, CFC)", "HDF": "Hardware configuration", "TRF": "Texts",
                     "CID": "IEC 61850 configuration", "CCF": "Communication module configuration",
                     "SCF": "Security configuration"}.get(k[0], k[0])
            x, y = fa.get(k), fb.get(k)
            if "ProductCode" in k[2]:
                continue  # reported above
            if not x or not y:
                out.append(Change(f"{label}, {k[1]}", "present" if x else "none", "present" if y else "none"))
            elif x.value_checksum and y.value_checksum:
                if x.value_checksum != y.value_checksum:
                    out.append(Change(label, f"checksum {x.value_checksum[:8]}", f"checksum {y.value_checksum[:8]}"))
            elif x.sha256 != y.sha256 and k[0] not in ("HDF", "TRF"):
                # hardware and text files differ on every rebuild and carry no value checksum
                out.append(Change(f"{label}, {k[1]}", "file differs", "file differs"))
    if a.modules and b.modules:
        ma, mb = ({m["slot"]: f"{m['type']} {m['serial']}" for m in x.modules} for x in (a, b))
        for s in dict.fromkeys([*ma, *mb]):
            if ma.get(s) != mb.get(s):
                out.append(Change(f"Module {s}", ma.get(s, "none"), mb.get(s, "none")))
    return out


def history(retrieves: list[Retrieve]) -> list[dict]:
    """Relays retrieved more than once, with the changes between consecutive retrieves."""
    by_key: dict[str, list[Retrieve]] = {}
    for r in retrieves:
        by_key.setdefault(r.key, []).append(r)
    out = []
    for key, rs in by_key.items():
        if len(rs) < 2:
            continue
        out.append({"key": key, "serial": rs[-1].serial, "names": list(dict.fromkeys(r.name for r in rs)),
                    "steps": [{"from": a.time, "to": b.time, "comparable": bool(a.config and b.config),
                               "changes": [asdict(c) for c in compare(a, b)]} for a, b in zip(rs, rs[1:])]})
    return out


# ---- plain-data views for the CLI, web UI and AI tools ---------------------------

def summary(r: Retrieve) -> dict:
    return {
        "name": r.name, "ip": r.ip, "folder": str(r.folder), "session": r.session,
        "time": str(r.time or ""), "serial": r.serial, "device_type": r.device_type,
        "product_code": r.product_code, "firmware": r.firmware,
        "communication_version": r.config.com_version if r.config else "",
        "function_points": r.config.function_points if r.config else "",
        "interfaces": r.config.interfaces if r.config else [],
        "configuration": None if not r.config else {
            "intact": r.config.intact, "unlisted": r.config.unlisted,
            "files": [asdict(f) for f in r.config.files]},
        "modules": r.modules,
        "logs": [{"name": g.name, "entries": len(g.entries), "events": len(g.events)} for g in r.logs.logs] if r.logs else [],
        "faults": [{**f, "time": f["time"].isoformat(sep=" ", timespec="milliseconds") if f["time"] else ""}
                   for f in faults(r)],
        "records": [str(p) for p in r.records], "pq_files": [str(p) for p in r.pq_files],
        "diagnostics": str(r.diagnostics or ""),
        "findings": [asdict(f) for f in check(r)],
    }


def log_events(r: Retrieve, log: str = "", words: str = "", limit: int = 500) -> dict:
    """Log events that contain every word, newest first within each log."""
    want = words.lower().split()
    rows = [{"log": g.name, "entry": e.entry, "time": e.time.isoformat(sep=" ", timespec="milliseconds") if e.time else "",
             "signal": e.signal, "value": e.value, "quality": e.validity}
            for g in (r.logs.logs if r.logs else []) if not log or g.name == log
            for e in reversed(g.events) if all(w in f"{e.signal} {e.value}".lower() for w in want)]
    return {"total": len(rows), "events": rows[:limit]}
