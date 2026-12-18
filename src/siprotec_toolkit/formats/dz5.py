"""DIGSI 5 project archives (.dz5): read what is readable without DIGSI.

A .dz5 is a zip (entry names may use backslashes). What it holds:

* ``System/PEData.plf`` / ``.idx``: the DIGSI object store (device settings,
  routing, CFC, hardware). Encrypted/compressed, proprietary. Not read here;
  settings still come from a TEA-X export.
* ``*.dp5vNNN``: project stub (XML). The extension is the DIGSI version
  (``dp5v97`` = 9.70, ``dp5v110`` = 11.0).
* ``Logs/<device>.0.log``: DIGSI project workflow log per device.
* ``<IEC station>/<name>.scd``: the IEC 61850 station (read with ``formats.scl``).
* ``UserFiles/<device id>/<guid>/``: fault records copied from the relay, as
  the relay stores them: ``.mti`` (text index), ``.smv`` (sampled values),
  ``.pmv`` (protection values), ``.msg`` (binary signals), plus
  ``GeneralRecords.xml``.

``.smv`` layout, checked against DIGSI's COMTRADE export of the same record
(error within the COMTRADE 16-bit quantisation): one zero byte, big-endian
u32 sample count, then per sample a u32 time stamp and one big-endian
float32 per channel. Primary value = float * the channel factor in the .mti.

``.msg`` layout (binary signals): one zero byte, then per signal a big-endian
u32 entry count and that many (u32 time stamp, u8 state) entries; the first
entry is the state at the reference time. Time stamps in both files are a
32.768 MHz counter that wraps at 2**32. A state change shows from the first
analog sample after it; DIGSI's COMTRADE export shows it one sample (0.5 ms
at 2 kHz) later, and the trigger edge sometimes two.
"""

from __future__ import annotations

import re
import struct
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath

from siprotec_toolkit.formats.comtrade import AnalogChannel, DigitalChannel, Record

SMV_HEADER = 5  # one zero byte + u32 sample count
TICKS_PER_S = 32_768_000
WRAP = 2**32
FLOAT32_MAX = 3.4028234663852886e38  # samples are floats, so the "code range" is the float32 range


def _name(entry: str) -> str:
    return entry.replace("\\", "/")


def _mti_time(date: str, time: str) -> datetime | None:
    date, time = date.strip(), time.strip()
    if not date or not time:
        return None
    hms, _, frac = time.partition(".")
    return datetime.strptime(f"{date} {hms}.{frac[:6].ljust(6, '0')}", "%Y-%m-%d %H:%M:%S.%f")


@dataclass
class MtiSection:
    file: str
    kind: str  # analog / binary
    header: list[str]
    channels: list[list[str]] = field(default_factory=list)


@dataclass
class MtiIndex:
    station: str
    serial: str
    order_code: str
    fw: str
    line_freq: float
    number: int
    rate_hz: float
    trigger: datetime | None
    sections: dict[str, MtiSection]
    trigger_name: str = ""

    def section(self, ext: str) -> MtiSection:
        for name, sec in self.sections.items():
            if name.lower().endswith(ext):
                return sec
        raise KeyError(f"no {ext} section in the record index")


def parse_mti(text: str) -> MtiIndex:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    head = [p.strip() for p in lines[0].split(";")]
    rec = [p.strip() for p in lines[1].split(";")]
    trig = [p.strip() for p in lines[2].split(";")]
    sections: dict[str, MtiSection] = {}
    cur: MtiSection | None = None
    trigger_name = ""
    i = 3
    while i < len(lines):
        if lines[i].startswith("Fault trigger;"):
            trigger_name = lines[i].split(";", 1)[1].strip().strip("/")
            break
        parts = [p.strip() for p in lines[i].split(";")]
        if parts[0].startswith("/"):
            cur = MtiSection(file=parts[0], kind=parts[2], header=[])
            sections[PurePosixPath(parts[0]).name] = cur
            i += 1
            if i < len(lines) and cur.file.lower().endswith(".smv"):
                cur.header = [p.strip() for p in lines[i].split(";")]
                i += 1
            continue
        if cur is not None:
            cur.channels.append(parts)
        i += 1
    return MtiIndex(
        station=head[0], serial=head[1], order_code=head[2], fw=head[4],
        line_freq=float(head[5]), number=int(rec[0]), rate_hz=float(rec[-1]),
        trigger=_mti_time(trig[2], trig[3]), sections=sections, trigger_name=trigger_name,
    )


def read_msg(idx: MtiIndex, msg: bytes) -> list[tuple[str, list[tuple[int, int]]]]:
    """Binary signals as (name, [(tick, state), ...]) from a record's .msg."""
    sec = idx.section(".msg")
    pairs = list(zip(sec.channels[0::2], sec.channels[1::2]))
    out = []
    pos = 1
    for meta, name in pairs:
        (cnt,) = struct.unpack_from(">I", msg, pos)
        if cnt != int(meta[0]):
            raise ValueError(f".msg entry count {cnt} for {name[0]!r} does not match the .mti ({meta[0]})")
        pos += 4
        out.append((name[0], [struct.unpack_from(">IB", msg, pos + 5 * k) for k in range(cnt)]))
        pos += 5 * cnt
    if pos != len(msg):
        raise ValueError(f".msg has {len(msg) - pos} unread bytes")
    return out


def _states_at(events: list[tuple[int, int]], ticks: list[int]) -> list[int]:
    """Step function of the signal sampled at the analog sample ticks."""
    ref = events[0][0]
    rel = sorted(((t - ref) % WRAP, s) for t, s in events)
    out, j, state = [], 0, rel[0][1]
    for t in ticks:
        r = (t - ref) % WRAP
        while j < len(rel) and rel[j][0] < r:
            state = rel[j][1]
            j += 1
        out.append(state)
    return out


def read_smv(mti_text: str, smv: bytes, msg: bytes | None = None) -> Record:
    """Build a Record (primary values) from a record's .mti and .smv."""
    idx = parse_mti(mti_text)
    sec = idx.section(".smv")
    n, nch = int(sec.header[0]), int(sec.header[1])
    if len(sec.channels) != nch:
        raise ValueError(f".mti lists {len(sec.channels)} channels, header says {nch}")
    (count,) = struct.unpack(">I", smv[1:SMV_HEADER])
    width = (nch + 1) * 4
    if count != n or len(smv) != SMV_HEADER + n * width:
        raise ValueError(f".smv size {len(smv)} does not fit {n} samples x {nch} channels")
    fmt = ">I" + "f" * nch
    rows = [struct.unpack_from(fmt, smv, SMV_HEADER + k * width) for k in range(n)]
    analogs = []
    for j, ch in enumerate(sec.channels):
        name, _, ident, factor, primary, secondary, unit = ch[:7]
        analogs.append(AnalogChannel(
            index=j + 1, name=name, phase="", circuit=ident, unit=unit,
            a=float(factor), b=0.0, skew=0.0, min_code=-FLOAT32_MAX, max_code=FLOAT32_MAX,
            primary=float(primary), secondary=float(secondary), ps="P",
            codes=[r[j + 1] for r in rows],
        ))
    digitals = []
    if msg is not None:
        ticks = [r[0] for r in rows]
        for k, (name, events) in enumerate(read_msg(idx, msg)):
            if events:
                digitals.append(DigitalChannel(index=k + 1, name=name, phase="", circuit="", normal=0,
                                               states=_states_at(events, ticks)))
    start = _mti_time(sec.header[4], sec.header[5]) if len(sec.header) > 5 else None
    return Record(
        station=idx.station, device_id=idx.serial, rev_year=0, analogs=analogs, digitals=digitals,
        line_freq=idx.line_freq, rates=[(idx.rate_hz, n)], start=start, trigger=idx.trigger,
        data_format="SMV", time_mult=1.0, sample_numbers=list(range(1, n + 1)),
        timestamps_us=[float(r[0]) for r in rows],
        header={"source": "dz5 .smv", "Fault number": str(idx.number), "Trigger name": idx.trigger_name,
                "order_code": idx.order_code, "fw": idx.fw},
    )


@dataclass
class RecordRef:
    number: int
    stem: str  # archive path without extension
    device_folder: str


@dataclass
class Inventory:
    digsi_version: str
    project: str
    device_logs: list[str]
    scd: list[str]
    records: list[RecordRef]
    has_object_store: bool


class Archive:
    """Read-only view of a .dz5. Never writes into the archive."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._zip = zipfile.ZipFile(self.path)
        self._names = {_name(i.filename): i for i in self._zip.infolist()}

    def close(self) -> None:
        self._zip.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def names(self) -> list[str]:
        return sorted(self._names)

    def read(self, name: str) -> bytes:
        return self._zip.read(self._names[name])

    def inventory(self) -> Inventory:
        names = self.names()
        stub = next((n for n in names if re.search(r"\.dp5v\d+$", n) and "/" not in n), "")
        ver = re.search(r"\.dp5v(\d+)$", stub)
        digsi = ""
        if ver:
            v = ver.group(1)
            digsi = f"{v[:-1]}.{v[-1]}0" if len(v) == 2 else f"{v[:-1]}.{v[-1]}"
        records = []
        for n in names:
            m = re.match(r"(UserFiles/([^/]+)/[^/]+/(\d+)_[^/]*)\.mti$", n)
            if m:
                records.append(RecordRef(number=int(m.group(3)), stem=m.group(1), device_folder=m.group(2)))
        records.sort(key=lambda r: r.number)
        return Inventory(
            digsi_version=digsi,
            project=PurePosixPath(stub).stem if stub else "",
            device_logs=[PurePosixPath(n).name.removesuffix(".0.log") for n in names
                         if n.startswith("Logs/") and n.endswith(".log")],
            scd=[n for n in names if n.lower().endswith(".scd") and "/Commands/" not in n
                 and "LastImportedSCD" not in n],
            records=records,
            has_object_store="System/PEData.plf" in self._names,
        )

    def record_list(self) -> list[dict]:
        """Every record with its trigger time and trigger name, from the .mti indexes only."""
        out = []
        for ref in self.inventory().records:
            try:
                idx = parse_mti(self.read(ref.stem + ".mti").decode("utf-8", "replace"))
                out.append({"number": ref.number, "trigger_time": str(idx.trigger or ""),
                            "trigger": idx.trigger_name, "station": idx.station, "device": idx.serial})
            except Exception as e:  # noqa: BLE001 - list a broken index instead of hiding it
                out.append({"number": ref.number, "trigger_time": "", "trigger": "", "error": str(e)})
        return out

    def logs(self) -> dict[str, list[str]]:
        """DIGSI workflow log lines per device (oldest first)."""
        return {PurePosixPath(n).name.removesuffix(".0.log"):
                [ln for ln in self.read(n).decode("utf-8", "replace").splitlines() if ln.strip()]
                for n in self.names() if n.startswith("Logs/") and n.endswith(".log")}

    def record(self, number: int) -> Record:
        ref = next((r for r in self.inventory().records if r.number == number), None)
        if ref is None:
            raise KeyError(f"record {number} is not in {self.path.name}")
        msg = self.read(ref.stem + ".msg") if ref.stem + ".msg" in self._names else None
        return read_smv(self.read(ref.stem + ".mti").decode("utf-8", "replace"), self.read(ref.stem + ".smv"), msg)
