"""Independent transformer differential (87T) calculation from sampled currents.

Recomputes what a SIPROTEC 5 87T I-DIFF stage sees, from the COMTRADE phase
currents and the settings in the TEA-X export, so the relay's own
calculated channels (I diff. / I restr.) can be checked.

Method, per the SIPROTEC 5 manual (7SX82-85 V11, section 8.1):
  * Phasors: one-cycle DFT of each phase current (primary A).
  * Magnitude matching: divide by the side's rated current
    (S / (sqrt(3) * V)), giving I/IrObj.
  * Vector-group matching: every side is brought to vector group 0. The
    positive-sequence part is rotated by +n*30 deg and the negative-sequence
    part by -n*30 deg for vector group numeral n. Zero sequence is removed on
    a grounded-wye side whose neutral current is not measured (I* = I - I0);
    a delta or isolated side has none to remove.
  * Idiff,x = |sum over sides of I*x|    Irest,x = max over sides of |I*x|
  * Operate characteristic, three branches joined at the intersections:
      Irest <= I1:        Threshold
      I1 < Irest <= I2:   Threshold + Slope1 * (Irest - I1)
      Irest > I2:         Threshold + Slope1 * (I2 - I1) + Slope2 * (Irest - I2)
  * I-DIFF fast operates above its own threshold regardless of Irest.

Not modelled: harmonic blocking, add-on stabilization (external-fault
detection), CT saturation and the relay's own filtering. The result is a
check of magnitudes, not a replica of the trip decision.
"""

from __future__ import annotations

import cmath
import math
from dataclasses import dataclass, field

from siprotec_toolkit.core.fault_analysis import phasor
from siprotec_toolkit.formats.comtrade import Record
from siprotec_toolkit.formats.teax import TeaX

A = cmath.exp(2j * math.pi / 3)


@dataclass(frozen=True)
class Side:
    name: str
    channels: tuple[str, str, str]  # name parts of the A, B, C phase-current channels
    rated_current: float  # primary A, = S / (sqrt(3) V)
    vector_group: int = 0  # numeral, 0..11
    eliminate_i0: bool = False


@dataclass(frozen=True)
class Characteristic:
    threshold: float = 0.2
    slope1: float = 0.3
    intersection1: float = 0.67
    slope2: float = 0.7
    intersection2: float = 2.5
    fast_threshold: float = 7.5

    def operate_level(self, irest: float) -> float:
        if irest <= self.intersection1:
            return self.threshold
        if irest <= self.intersection2:
            return self.threshold + self.slope1 * (irest - self.intersection1)
        return (self.threshold + self.slope1 * (self.intersection2 - self.intersection1)
                + self.slope2 * (irest - self.intersection2))


def match(phases: tuple[complex, complex, complex], vector_group: int, eliminate_i0: bool) -> tuple[complex, ...]:
    """Bring three phase phasors (already in I/IrObj) to vector group 0."""
    ia, ib, ic = phases
    i0 = (ia + ib + ic) / 3
    i1 = (ia + A * ib + A * A * ic) / 3
    i2 = (ia + A * A * ib + A * ic) / 3
    rot = cmath.exp(1j * math.radians(30 * vector_group))
    i1, i2 = i1 * rot, i2 / rot
    if eliminate_i0:
        i0 = 0
    return (i0 + i1 + i2, i0 + A * A * i1 + A * i2, i0 + A * i1 + A * A * i2)


@dataclass
class Point:
    t_ms: float
    idiff: tuple[float, float, float]
    irest: tuple[float, float, float]
    side_mags: dict[str, tuple[float, float, float]] = field(default_factory=dict)

    def margin(self, char: Characteristic) -> tuple[float, float, float]:
        """Idiff / operate level per phase; >= 1 means inside the operate region."""
        return tuple(d / char.operate_level(r) for d, r in zip(self.idiff, self.irest))  # type: ignore[return-value]


def evaluate(rec: Record, sides: list[Side], *, step: int = 1, start: int | None = None,
             end: int | None = None) -> list[Point]:
    """Idiff and Irest per phase at every `step` samples (window = one cycle ending at that sample)."""
    rate = rec.rates[0][0]
    f = rec.line_freq or 60.0
    n = round(rate / f)
    cps = f / rate
    data = {s.name: [rec.analog(c).values() for c in s.channels] for s in sides}
    times = rec.times_s()
    t0 = rec.pretrigger_s or 0.0
    out = []
    for k in range(max(n, start or n), (end or rec.n_samples) + 1, step):
        total = [0j, 0j, 0j]
        mags: dict[str, tuple[float, float, float]] = {}
        rest = [0.0, 0.0, 0.0]
        for s in sides:
            ph = tuple(phasor(v, k, n, cps) / s.rated_current for v in data[s.name])
            m = match(ph, s.vector_group, s.eliminate_i0)  # type: ignore[arg-type]
            mags[s.name] = tuple(abs(x) for x in m)  # type: ignore[assignment]
            for i in range(3):
                total[i] += m[i]
                rest[i] = max(rest[i], abs(m[i]))
        out.append(Point(round((times[k - 1] - t0) * 1000, 2), tuple(abs(x) for x in total),  # type: ignore[arg-type]
                         tuple(rest), mags))  # type: ignore[arg-type]
    return out


def _num(doc: TeaX, path_start: str, name: str) -> float:
    for s in doc.settings:
        if s.path.startswith(path_start) and s.name == name and s.values.get(1) not in (None, ""):
            return float(s.values[1])
    raise KeyError(f"{path_start} > {name} not in the export")


def _txt(doc: TeaX, path_start: str, name: str, default: str = "") -> str:
    for s in doc.settings:
        if s.path.startswith(path_start) and s.name == name:
            return s.values.get(1, default)
    return default


def transformer_sides(doc: TeaX) -> list[str]:
    """Function groups with transformer-side ratings ('<group> > General > Rated apparent power')."""
    out = []
    for st in doc.settings:
        fg, _, rest = st.path.partition(" > ")
        if rest.startswith("General") and st.name == "Rated apparent power" and fg not in out:
            out.append(fg)
    return out


def side_from_teax(doc: TeaX, fg: str, measuring_point: str) -> Side:
    """One side's matching data; measuring_point is the COMTRADE channel prefix, e.g. 'CT 52T'."""
    s_rated = _num(doc, f"{fg} > General", "Rated apparent power")
    v_rated = _num(doc, f"{fg} > General", "Rated voltage")
    vg = int(_num(doc, f"{fg} > General", "Vector group numeral"))
    winding = _txt(doc, f"{fg} > General", "Winding configuration", "Y")
    grounded = _txt(doc, f"{fg} > General", "Neutral point") == "grounded"
    side_no = _txt(doc, f"{fg} > General", "Side number", "").replace("Side ", "")
    measured = _txt(doc, "Transformer diff.", f"Meas. gnd. current side {side_no}", "no") == "yes"
    eliminate = winding.upper().startswith(("Y", "Z")) and grounded and not measured
    mp = measuring_point
    return Side(fg, (f"{mp}:I A", f"{mp}:I B", f"{mp}:I C"), s_rated / (math.sqrt(3) * v_rated), vg, eliminate)


def characteristic_from_teax(doc: TeaX) -> Characteristic:
    base = "Transformer diff. > 87T diff. prot. 1"
    return Characteristic(
        threshold=_num(doc, f"{base} > I-DIFF", "Threshold"),
        slope1=_num(doc, f"{base} > I-DIFF", "Slope 1"),
        intersection1=_num(doc, f"{base} > I-DIFF", "Intersection 1 Irest"),
        slope2=_num(doc, f"{base} > I-DIFF", "Slope 2"),
        intersection2=_num(doc, f"{base} > I-DIFF", "Intersection 2 Irest"),
        fast_threshold=_num(doc, f"{base} > I-DIFF fast", "Threshold"),
    )


def from_teax(doc: TeaX, side_channels: dict[str, str]) -> tuple[list[Side], Characteristic]:
    """Sides and characteristic from a 7UT8x export.

    side_channels maps each transformer-side function group to the
    measuring-point name used in the COMTRADE channel names, e.g.
    {"MV side": "CT 52T", "LV side": "CT XFMR"}.
    """
    return [side_from_teax(doc, fg, mp) for fg, mp in side_channels.items()], characteristic_from_teax(doc)


def characteristic_curve(char: Characteristic, irest_max: float, points: int = 60) -> list[tuple[float, float]]:
    """(Irest, operate level) pairs from 0 to irest_max, including both corners, for plotting."""
    xs = sorted({0.0, char.intersection1, char.intersection2, irest_max} |
                {irest_max * i / points for i in range(points + 1)})
    return [(x, char.operate_level(x)) for x in xs if x <= irest_max]


@dataclass(frozen=True)
class Summary:
    record: str
    pre_idiff: tuple[float, float, float]
    pre_irest: tuple[float, float, float]
    max_idiff: tuple[float, float, float]
    max_idiff_t_ms: tuple[float, float, float]
    max_margin: float  # largest Idiff / operate level anywhere in the record
    max_margin_t_ms: float
    operate_points: int  # windows inside the I-DIFF operate region (any phase)
    fast_points: int  # windows above the I-DIFF fast threshold


def summarize(name: str, points: list[Point], char: Characteristic) -> Summary:
    pre = [p for p in points if p.t_ms < -20] or points[:1]
    ref = pre[-1]
    best = [max(points, key=lambda p, i=i: p.idiff[i]) for i in range(3)]
    margins = [(max(p.margin(char)), p.t_ms) for p in points]
    mm = max(margins)
    return Summary(
        name, ref.idiff, ref.irest,
        tuple(b.idiff[i] for i, b in enumerate(best)),  # type: ignore[arg-type]
        tuple(b.t_ms for b in best),  # type: ignore[arg-type]
        mm[0], mm[1],
        sum(1 for m, _ in margins if m >= 1),
        sum(1 for p in points if max(p.idiff) >= char.fast_threshold),
    )
