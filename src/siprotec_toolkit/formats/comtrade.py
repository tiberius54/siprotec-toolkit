"""COMTRADE reader (IEEE C37.111 1991/1999/2013), ASCII and BINARY data.

Tolerant by design: SIPROTEC/DIGSI exports can contain scaling factors such
as ``inf`` or ``-nan(ind)`` and samples outside the declared code range.
The reader keeps those values as they are so ``core.record_health`` can
report them, instead of failing or silently "fixing" them.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

MISSING_16 = -32768  # 0x8000 marks a missing sample in BINARY files


def _float(text: str) -> float:
    """Parse a CFG number, accepting C runtime spellings of inf/nan."""
    t = text.strip().lower()
    if not t:
        return 0.0
    if "nan" in t:
        return math.nan
    if "inf" in t:
        return -math.inf if t.startswith("-") else math.inf
    return float(t)


def _int(text: str, default: int = 0) -> int:
    t = text.strip()
    return int(float(t)) if t else default


def _timestamp(line: str) -> datetime | None:
    date, _, time = line.strip().partition(",")
    if not date or not time:
        return None
    if "." in time:  # keep microseconds only
        hms, frac = time.split(".", 1)
        time = f"{hms}.{frac[:6].ljust(6, '0')}"
    else:
        time += ".000000"
    for fmt in ("%d/%m/%Y,%H:%M:%S.%f", "%m/%d/%Y,%H:%M:%S.%f", "%d/%m/%y,%H:%M:%S.%f"):
        try:
            return datetime.strptime(f"{date},{time}", fmt)
        except ValueError:
            continue
    return None


@dataclass
class AnalogChannel:
    index: int
    name: str
    phase: str
    circuit: str
    unit: str
    a: float
    b: float
    skew: float
    min_code: int
    max_code: int
    primary: float
    secondary: float
    ps: str
    codes: list[float] = field(default_factory=list, repr=False)

    @property
    def scaling_is_finite(self) -> bool:
        return math.isfinite(self.a) and math.isfinite(self.b)

    def values(self) -> list[float]:
        """Scaled values a*x+b. Non-finite scaling gives NaN, never an exception."""
        if not self.scaling_is_finite:
            return [math.nan] * len(self.codes)
        return [math.nan if math.isnan(x) else self.a * x + self.b for x in self.codes]


@dataclass
class DigitalChannel:
    index: int
    name: str
    phase: str
    circuit: str
    normal: int
    states: list[int] = field(default_factory=list, repr=False)


@dataclass
class Record:
    station: str
    device_id: str
    rev_year: int
    analogs: list[AnalogChannel]
    digitals: list[DigitalChannel]
    line_freq: float
    rates: list[tuple[float, int]]
    start: datetime | None
    trigger: datetime | None
    data_format: str
    time_mult: float
    sample_numbers: list[int] = field(default_factory=list, repr=False)
    timestamps_us: list[float] = field(default_factory=list, repr=False)
    header: dict[str, str] = field(default_factory=dict)

    @property
    def n_samples(self) -> int:
        return len(self.sample_numbers)

    def times_s(self) -> list[float]:
        """Sample times in seconds from record start, from the sample rate table."""
        times: list[float] = []
        t = 0.0
        n_done = 0
        for rate, end in self.rates:
            if rate <= 0:
                break
            for _ in range(n_done, end):
                times.append(t)
                t += 1.0 / rate
            n_done = end
        if len(times) < self.n_samples:  # fall back to timestamps
            return [ts * self.time_mult / 1e6 for ts in self.timestamps_us]
        return times[: self.n_samples]

    @property
    def pretrigger_s(self) -> float | None:
        if self.start and self.trigger:
            return (self.trigger - self.start).total_seconds()
        return None

    def analog(self, name_part: str) -> AnalogChannel:
        hits = [c for c in self.analogs if name_part in c.name]
        if len(hits) != 1:
            raise KeyError(f"{name_part!r} matched {len(hits)} analog channels")
        return hits[0]


def _split(line: str) -> list[str]:
    return [p.strip() for p in line.rstrip("\r\n").split(",")]


def read_cfg(path: str | Path) -> Record:
    lines = Path(path).read_text(encoding="utf-8-sig", errors="replace").splitlines()
    it = iter(lines)
    first = _split(next(it))
    station, device_id = first[0], first[1] if len(first) > 1 else ""
    rev_year = _int(first[2], 1991) if len(first) > 2 else 1991

    counts = _split(next(it))
    n_a = _int(counts[1].rstrip("Aa"))
    n_d = _int(counts[2].rstrip("Dd"))

    analogs = []
    for _ in range(n_a):
        p = _split(next(it)) + [""] * 13
        analogs.append(
            AnalogChannel(
                index=_int(p[0]), name=p[1], phase=p[2], circuit=p[3], unit=p[4],
                a=_float(p[5]), b=_float(p[6]), skew=_float(p[7]),
                min_code=_int(p[8]), max_code=_int(p[9]),
                primary=_float(p[10]) if p[10] else 1.0,
                secondary=_float(p[11]) if p[11] else 1.0,
                ps=(p[12] or "P").upper(),
            )
        )
    digitals = []
    for _ in range(n_d):
        p = _split(next(it)) + [""] * 5
        digitals.append(DigitalChannel(index=_int(p[0]), name=p[1], phase=p[2], circuit=p[3], normal=_int(p[4])))

    line_freq = _float(next(it))
    nrates = _int(next(it))
    rates = []
    for _ in range(max(nrates, 1)):
        p = _split(next(it))
        rates.append((_float(p[0]), _int(p[1])))
    start = _timestamp(next(it))
    trigger = _timestamp(next(it))
    data_format = next(it).strip().upper()
    time_mult = 1.0
    rest = list(it)
    if rest and rest[0].strip():
        time_mult = _float(rest[0]) or 1.0

    return Record(
        station=station, device_id=device_id, rev_year=rev_year,
        analogs=analogs, digitals=digitals, line_freq=line_freq, rates=rates,
        start=start, trigger=trigger, data_format=data_format, time_mult=time_mult,
    )


def _read_ascii(rec: Record, path: Path) -> None:
    n_a = len(rec.analogs)
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        if not line.strip():
            continue
        p = line.strip().rstrip(",").split(",")
        rec.sample_numbers.append(int(p[0]))
        rec.timestamps_us.append(_float(p[1]) if p[1].strip() else math.nan)
        for ch, v in zip(rec.analogs, p[2 : 2 + n_a]):
            v = v.strip()
            ch.codes.append(float(v) if v else math.nan)  # blank = missing (1999+)
        for ch, v in zip(rec.digitals, p[2 + n_a :]):
            ch.states.append(int(v) if v.strip() else 0)


def _read_binary(rec: Record, path: Path, fmt: str) -> None:
    n_a, n_d = len(rec.analogs), len(rec.digitals)
    n_words = (n_d + 15) // 16
    afmt = {"BINARY": "h", "BINARY32": "i", "FLOAT32": "f"}[fmt]
    s = struct.Struct(f"<II{n_a}{afmt}{n_words}H")
    data = path.read_bytes()
    for off in range(0, len(data) - s.size + 1, s.size):
        vals = s.unpack_from(data, off)
        rec.sample_numbers.append(vals[0])
        rec.timestamps_us.append(float(vals[1]))
        for ch, v in zip(rec.analogs, vals[2 : 2 + n_a]):
            ch.codes.append(math.nan if fmt == "BINARY" and v == MISSING_16 else float(v))
        words = vals[2 + n_a :]
        for k, ch in enumerate(rec.digitals):
            ch.states.append((words[k // 16] >> (k % 16)) & 1)


def read_hdr(path: str | Path) -> dict[str, str]:
    """Parse a SIPROTEC .HDR file into key/value pairs (English key part)."""
    out = {}
    for line in Path(path).read_text(encoding="utf-8-sig", errors="replace").splitlines():
        key, sep, value = line.partition(":")
        if sep:
            out[key.split("/")[0].strip()] = value.strip()
    return out


def load(cfg_path: str | Path) -> Record:
    """Load a record from its .CFG; the .DAT (and .HDR if present) sit beside it."""
    cfg_path = Path(cfg_path)
    rec = read_cfg(cfg_path)
    dat = _sibling(cfg_path, ".dat")
    if rec.data_format == "ASCII":
        _read_ascii(rec, dat)
    elif rec.data_format in ("BINARY", "BINARY32", "FLOAT32"):
        _read_binary(rec, dat, rec.data_format)
    else:
        raise ValueError(f"unsupported data format {rec.data_format!r}")
    hdr = _sibling(cfg_path, ".hdr", required=False)
    if hdr:
        rec.header = read_hdr(hdr)
    return rec


def _sibling(path: Path, ext: str, required: bool = True) -> Path | None:
    for cand in (path.with_suffix(ext), path.with_suffix(ext.upper())):
        if cand.exists():
            return cand
    if required:
        raise FileNotFoundError(f"no {ext} file next to {path}")
    return None
