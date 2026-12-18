"""CSV and COMTRADE-subset export of a record."""

import csv
import io

from siprotec_toolkit.core import fault_analysis as fa
from siprotec_toolkit.formats import comtrade
from siprotec_toolkit.formats.comtrade_write import to_comtrade, to_csv

from recgen import add, sine, step, write

N = 600


def _rec(tmp_path):
    ia = add(sine(N, 100, 0), sine(N, 900, -80, start=300))
    ib = sine(N, 100, -120)
    va = sine(N, 7967, 0)
    trip = step(N, 330)
    p = write(tmp_path / "r.cfg", {"IA": ("A", ia), "IB": ("A", ib), "VA": ("V", va)}, {"TRIP": trip, "IDLE": [0] * N})
    return comtrade.load(p)


def test_comtrade_round_trip_window_and_subset(tmp_path):
    rec = _rec(tmp_path)
    cfg, dat = to_comtrade(rec, ["IA", "VA"], from_ms=-20, to_ms=60, station="S", device="D")
    out = tmp_path / "out.cfg"
    out.write_text(cfg)
    out.with_suffix(".dat").write_text(dat)
    new = comtrade.load(out)
    assert (new.station, new.device_id) == ("S", "D")
    assert [c.name for c in new.analogs] == ["IA", "VA"]
    assert [d.name for d in new.digitals] == ["TRIP"]  # only digitals that change
    assert new.n_samples == 161  # -20..+60 ms at 2 kHz
    # trigger kept at the same place relative to the samples
    i0 = fa.trigger_index(new)
    t_new = new.times_s()
    assert abs((t_new[i0] - t_new[0]) * 1000 - 20) < 0.6
    src = rec.analog("IA").values()
    k0 = fa.trigger_index(rec) - 40
    for k, v in enumerate(new.analog("IA").values()):
        assert abs(v - src[k0 + k]) < 1e-3 * max(1.0, abs(src[k0 + k]))
    assert new.digitals[0].states == rec.digitals[0].states[k0:k0 + 161]


def test_csv_primary_and_secondary(tmp_path):
    rec = _rec(tmp_path)
    rows = list(csv.reader(io.StringIO(to_csv(rec, ["IA"], from_ms=0, to_ms=1))))
    assert rows[0] == ["time_ms", "IA [A]", "TRIP"]
    assert len(rows) == 1 + 3  # 0, 0.5, 1.0 ms
    assert rows[1][0] == "0.0000"
    sec = list(csv.reader(io.StringIO(to_csv(rec, ["IA"], from_ms=0, to_ms=0, primary=False, digitals=False))))
    assert sec[0] == ["time_ms", "IA [A sec]"]
    assert abs(float(sec[1][1]) - float(rows[1][1]) * 5 / 600) < 1e-3


def test_export_rejects_bad_input(tmp_path):
    import pytest

    rec = _rec(tmp_path)
    with pytest.raises(ValueError):
        to_csv(rec, ["NOPE"])
    with pytest.raises(ValueError):
        to_comtrade(rec, None, from_ms=900, to_ms=950)
