"""Calculated channels: a small formula language, parsed here, never eval'd.

    formula  := expr
    expr     := term (('+' | '-') term)*
    term     := unary (('*' | '/') unary)*
    unary    := '-' unary | power
    power    := atom ('^' unary)?
    atom     := number | channel | func '(' expr (',' expr)* ')' | '(' expr ')'
    channel  := '[' any text but ']' ']'      e.g. [CT XFMR:I A]
    func     := abs | sqrt | min | max | rms | h2 | h5 | deriv

Arithmetic works sample by sample. rms(x) is the one-cycle fundamental RMS
of x, h2(x) and h5(x) its 2nd and 5th harmonic RMS (core.fault_summary
window), deriv(x) the change per ms. A missing or NaN sample gives NaN.
Examples: [CT 52T:I A] + [CT 52T:I B] + [CT 52T:I C]   (3I0)
          100 * h2([CT XFMR:I A]) / rms([CT XFMR:I A])  (2nd harmonic in %)
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Callable

from siprotec_toolkit.core import fault_analysis as fa
from siprotec_toolkit.core import fault_summary as fsum

_TOKEN = re.compile(r"\s*(?:(\d+\.?\d*(?:[eE][-+]?\d+)?|\.\d+(?:[eE][-+]?\d+)?)|(\[[^\]]*\])|([A-Za-z_]\w*)|(.))")
FUNCS = {"abs", "sqrt", "min", "max", "rms", "h2", "h5", "deriv"}


class FormulaError(ValueError):
    pass


@dataclass
class Context:
    channels: dict[str, list[float]]  # name -> samples
    rate: float
    line_freq: float

    @property
    def n(self) -> int:
        return len(next(iter(self.channels.values()))) if self.channels else 0


def _tokens(text: str) -> list[tuple[str, str]]:
    out = []
    pos = 0
    text = text.strip()
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            break
        num, ch, name, other = m.groups()
        if num is not None:
            out.append(("num", num))
        elif ch is not None:
            out.append(("ch", ch[1:-1].strip()))
        elif name is not None:
            out.append(("name", name))
        elif other is not None and other.strip():
            if other not in "+-*/^(),":
                raise FormulaError(f"unexpected character {other!r}")
            out.append(("op", other))
        pos = m.end()
    return out


class _Parser:
    def __init__(self, text: str, ctx: Context):
        self.t = _tokens(text)
        self.i = 0
        self.ctx = ctx
        self.used: list[str] = []

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else ("end", "")

    def take(self, kind=None, value=None):
        tok = self.peek()
        if (kind and tok[0] != kind) or (value and tok[1] != value):
            want = value or kind
            raise FormulaError(f"expected {want} but found {tok[1] or 'end of formula'}")
        self.i += 1
        return tok

    def parse(self) -> list[float]:
        if not self.t:
            raise FormulaError("the formula is empty")
        v = self.expr()
        if self.peek()[0] != "end":
            raise FormulaError(f"unexpected {self.peek()[1]!r}")
        return v

    def expr(self):
        v = self.term()
        while self.peek() in (("op", "+"), ("op", "-")):
            op = self.take()[1]
            w = self.term()
            v = _bin(v, w, (lambda a, b: a + b) if op == "+" else (lambda a, b: a - b))
        return v

    def term(self):
        v = self.unary()
        while self.peek() in (("op", "*"), ("op", "/")):
            op = self.take()[1]
            w = self.unary()
            v = _bin(v, w, (lambda a, b: a * b) if op == "*" else (lambda a, b: a / b if b != 0 else math.nan))
        return v

    def unary(self):
        if self.peek() == ("op", "-"):
            self.take()
            return [-x for x in self.unary()]
        return self.power()

    def power(self):
        v = self.atom()
        if self.peek() == ("op", "^"):
            self.take()
            w = self.unary()
            v = _bin(v, w, lambda a, b: a ** b if a >= 0 or float(b).is_integer() else math.nan)
        return v

    def atom(self):
        kind, val = self.peek()
        if kind == "num":
            self.take()
            return [float(val)] * self.ctx.n
        if kind == "ch":
            self.take()
            if val not in self.ctx.channels:
                close = [c for c in self.ctx.channels if val.lower() in c.lower()]
                hint = f" Did you mean [{close[0]}]?" if close else ""
                raise FormulaError(f"no channel named [{val}].{hint}")
            self.used.append(val)
            return list(self.ctx.channels[val])
        if kind == "name":
            if val not in FUNCS:
                raise FormulaError(f"unknown function {val}(); use one of {', '.join(sorted(FUNCS))}")
            self.take()
            self.take("op", "(")
            args = [self.expr()]
            while self.peek() == ("op", ","):
                self.take()
                args.append(self.expr())
            self.take("op", ")")
            return self.call(val, args)
        if (kind, val) == ("op", "("):
            self.take()
            v = self.expr()
            self.take("op", ")")
            return v
        raise FormulaError(f"unexpected {val or 'end of formula'}")

    def call(self, fn: str, args: list[list[float]]) -> list[float]:
        one = fn not in ("min", "max")
        if one and len(args) != 1:
            raise FormulaError(f"{fn}() takes one argument")
        if not one and len(args) < 2:
            raise FormulaError(f"{fn}() takes two or more arguments")
        x = args[0]
        if fn == "abs":
            return [abs(v) for v in x]
        if fn == "sqrt":
            return [math.sqrt(v) if v >= 0 else math.nan for v in x]
        if fn in ("min", "max"):
            pick: Callable = min if fn == "min" else max
            return [math.nan if any(math.isnan(v) for v in vs) else pick(vs) for vs in zip(*args)]
        if fn == "deriv":
            dt = 1000 / self.ctx.rate
            return [math.nan] + [(b - a) / dt for a, b in zip(x, x[1:])]
        rate, f = self.ctx.rate, self.ctx.line_freq
        if fn == "rms":
            ser = fa.phasor_series(x, int(round(rate / f)), f / rate)
        else:
            ser = fsum.harmonic_series(x, rate, f, 2 if fn == "h2" else 5)
        return [abs(z) if z is not None else math.nan for z in ser]


def _bin(a: list[float], b: list[float], op) -> list[float]:
    out = []
    for x, y in zip(a, b):
        if math.isnan(x) or math.isnan(y):
            out.append(math.nan)
        else:
            try:
                out.append(op(x, y))
            except (OverflowError, ZeroDivisionError, ValueError):
                out.append(math.nan)
    return out


def evaluate(formula: str, ctx: Context) -> tuple[list[float], list[str]]:
    """Samples of the formula and the channels it used. Raises FormulaError with a readable message."""
    p = _Parser(formula, ctx)
    return p.parse(), p.used
