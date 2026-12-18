import math
import sys
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from recgen import sine, step, write  # noqa: E402

from siprotec_toolkit.core import calc, history, overlay  # noqa: E402
from siprotec_toolkit.formats import comtrade  # noqa: E402


def test_resample_linear_and_edges():
    t = [0.0, 1.0, 2.0, 3.0]
    y = [0.0, 10.0, None, 30.0]
    assert overlay.resample(t, y, [-1, 0, 0.5, 1, 1.5, 3, 4]) == [None, 0.0, 5.0, 10.0, None, 30.0, None]


def test_offsets(tmp_path):
    a = comtrade.load(write(tmp_path / "a.cfg", {"X:I A": ("A", [0.0] * 10)}, {}))
    b = comtrade.load(write(tmp_path / "b.cfg", {"X:I A": ("A", [0.0] * 10)}, {}))
    b.trigger = a.trigger + timedelta(milliseconds=12.5)
    assert overlay.b_offset_ms(a, b) == 0
    assert overlay.b_offset_ms(a, b, "absolute") == pytest.approx(12.5)
    assert overlay.b_offset_ms(a, b, "absolute", -2.5) == pytest.approx(10)
    with pytest.raises(ValueError):
        overlay.b_offset_ms(a, b, "sideways")


def ctx():
    a, b, c = (sine(400, 100, d) for d in (0, -120, 120))
    return calc.Context({"CT:I A": a, "CT:I B": b, "CT:I C": c, "X": [1.0, 2.0, math.nan] + [4.0] * 397}, 2000, 60)


def test_formula_arithmetic_and_precedence():
    v, used = calc.evaluate("2 + 3 * [X] ^ 2 - -1", ctx())
    assert v[:2] == [6.0, 15.0] and math.isnan(v[2]) and used == ["X"]
    assert calc.evaluate("(2 + 3) * 2", ctx())[0][0] == 10
    assert calc.evaluate("[X] / 0", ctx())[0][0] != calc.evaluate("[X] / 0", ctx())[0][0]  # NaN, no exception


def test_formula_functions():
    c = ctx()
    i0, _ = calc.evaluate("[CT:I A] + [CT:I B] + [CT:I C]", c)
    assert max(abs(x) for x in i0) < 1e-9
    r, _ = calc.evaluate("rms([CT:I A])", c)
    assert r[300] == pytest.approx(100, rel=0.02) and math.isnan(r[0])
    assert calc.evaluate("max([X], 3)", c)[0][:2] == [3.0, 3.0]
    d, _ = calc.evaluate("deriv([X])", c)
    assert d[1] == pytest.approx(2.0)  # 1 per sample at 0.5 ms
    h, _ = calc.evaluate("100 * h2([CT:I A]) / rms([CT:I A])", c)
    assert h[300] < 0.5


@pytest.mark.parametrize("bad, msg", [
    ("", "empty"), ("[nope]", "no channel"), ("[ct:i a]", "Did you mean"), ("foo(1)", "unknown function"),
    ("1 +", "end of formula"), ("abs(1, 2)", "one argument"), ("1 ; 2", "unexpected character"), ("(1", "expected )"),
    ("__import__('os')", "unexpected character"), ("__import__(1)", "unknown function"),
])
def test_formula_errors(bad, msg):
    with pytest.raises(calc.FormulaError, match=msg.replace("(", r"\(").replace(")", r"\)")):
        calc.evaluate(bad, ctx())


def test_history_row(tmp_path):
    n = 800
    load = [sine(n, 100, d) for d in (0, -120, 120)]
    fault = sine(n, 2000, -150, 200, 320)
    an = {"CT X:I A": ("A", load[0]), "CT X:I B": ("A", [x + y for x, y in zip(load[1], fault)]), "CT X:I C": ("A", load[2])}
    rec = comtrade.load(write(tmp_path / "h.cfg", an, {"P:51:Operate:general": step(n, 240)}))
    row = history.record_row("h", rec)
    assert row["fault_type"] == "BG" and row["operated"] == ["P:51"]
    assert row["peak_rms"]["CT X"] == pytest.approx(2087, rel=0.02)  # |100∠-120° + 2000∠-150°|
    assert row["health_critical"] == 0 and row["duration_ms"] == 400.0
    assert history.sort_rows([{"trigger_time": "", "label": "b"}, {"trigger_time": "2026", "label": "a"}])[0]["label"] == "a"
