"""DIGSI 5 archive reader, on a synthetic archive (no customer data)."""

import math
import struct
import zipfile

import pytest

from siprotec_toolkit.core import fault_analysis as fa
from siprotec_toolkit.core import record_health as rh
from siprotec_toolkit.formats import dz5

RATE = 2000
N = 400
TICK = dz5.TICKS_PER_S // RATE  # 16384 counter ticks per sample
T0 = 2**32 - 100 * TICK  # start near the wrap so the counter rolls over mid-record

MTI = """Station X; SN0001; 7UT85-TEST; 2013; V01.00.00.00; 60.000000; 3; 1; 1
7; 2026-01-02;03:04:05.300000000;+00:00; 123; 2000
0; 0; 2026-01-02;03:04:05.150000000;+00:00; 0; 2026-01-02;03:04:05.150000000;+00:00; 0; 7
/dynfs/hd2/rcd/rcda/FRA00007.smv; 1; analog; 0
{n}; 2; 1; 2; 2026-01-02;03:04:05.100000000;+00:00
CT 1:I A; ; 1; 6.000000; 600.000000; 5.000000; A; 1/1
VT 1:V A; ; 5; 0.138000; 13800.000000; 120.000000; kV; 1/2
/dynfs/hd2/rcd/rcda/FRA00007.msg; 2; binary; 0
3; 1; {ref}; 0; 2026-01-02;03:04:05.000000000;+00:00
Prot:50 1:Pickup:general; ; 1 1:1; 1; 1
1; 1; {ref}; 0; 2026-01-02;03:04:05.000000000;+00:00
Prot:Spare; ; 2 1:1; 1; 2
Fault trigger;Prot/50 1/
UTC+00:00
"""


def _ticks(k: int) -> int:
    return (T0 + k * TICK) % 2**32


def _files():
    ref = (T0 - 50 * TICK) % 2**32
    mti = MTI.format(n=N, ref=ref)
    smv = bytearray(b"\x00" + struct.pack(">I", N))
    for k in range(N):
        i = (10.0 if k < 100 else 50.0) * math.sqrt(2) * math.sin(2 * math.pi * 60 * k / RATE)
        smv += struct.pack(">Iff", _ticks(k), i, 50.0 * math.sin(2 * math.pi * 60 * k / RATE))
    on, off = (T0 + 100 * TICK + 8000) % 2**32, (T0 + 300 * TICK + 8000) % 2**32
    msg = bytearray(b"\x00")
    msg += struct.pack(">I", 3) + struct.pack(">IB", ref, 0) + struct.pack(">IB", on, 1) + struct.pack(">IB", off, 0)
    msg += struct.pack(">I", 1) + struct.pack(">IB", ref, 0)
    return mti, bytes(smv), bytes(msg)


@pytest.fixture
def archive(tmp_path):
    mti, smv, msg = _files()
    p = tmp_path / "Test project.dz5"
    folder = "UserFiles\\7344242-1\\0000-guid\\"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("Test project.dp5v110", "<Data/>")
        z.writestr("System\\PEData.plf", b"\x40\x00")
        z.writestr("Logs\\Bay 1.0.log", "")
        z.writestr("IEC station 1\\IEC station 1.scd", "<SCL/>")
        z.writestr("IEC station 1\\Commands\\IEC station 1.scd.bkp", "<SCL/>")
        z.writestr(folder + "7_2026_FRA00007.mti", mti)
        z.writestr(folder + "7_2026_FRA00007.smv", smv)
        z.writestr(folder + "7_2026_FRA00007.msg", msg)
    return p


def test_inventory(archive):
    with dz5.Archive(archive) as a:
        inv = a.inventory()
    assert inv.digsi_version == "11.0"
    assert inv.project == "Test project"
    assert inv.device_logs == ["Bay 1"]
    assert inv.scd == ["IEC station 1/IEC station 1.scd"]
    assert [r.number for r in inv.records] == [7]
    assert inv.has_object_store


def test_record_values_and_scaling(archive):
    with dz5.Archive(archive) as a:
        rec = a.record(7)
    assert rec.n_samples == N and rec.rates == [(2000.0, N)]
    assert rec.header["Trigger name"] == "Prot/50 1"
    ia = rec.analog("CT 1:I A")
    assert ia.unit == "A" and ia.primary == 600.0
    # primary = stored float * factor 6
    assert ia.values()[5] == pytest.approx(6 * 10.0 * math.sqrt(2) * math.sin(2 * math.pi * 60 * 5 / RATE), rel=1e-6)
    assert rh.check_record(rec) == []
    s = fa.phasor_summary(rec, ["CT 1:I A"])[0]
    assert s.pre_fault == pytest.approx(60.0, rel=0.02)
    assert s.peak == pytest.approx(300.0, rel=0.02)


def test_binary_signals_follow_the_counter_across_wrap(archive):
    with dz5.Archive(archive) as a:
        rec = a.record(7)
    pickup = next(d for d in rec.digitals if d.name == "Prot:50 1:Pickup:general")
    edges = [k for k in range(1, N) if pickup.states[k] != pickup.states[k - 1]]
    assert edges == [101, 301]  # first sample after each change
    assert all(s == 0 for s in next(d for d in rec.digitals if d.name == "Prot:Spare").states)


def test_size_mismatch_is_an_error():
    mti, smv, _ = _files()
    with pytest.raises(ValueError):
        dz5.read_smv(mti, smv[:-4])


def test_unknown_record(archive):
    with dz5.Archive(archive) as a, pytest.raises(KeyError):
        a.record(99)
