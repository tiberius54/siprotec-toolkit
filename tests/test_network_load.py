import pytest

from siprotec_toolkit.core import network_load as nl


@pytest.mark.parametrize("rate,asdus,mbps,s60,s80", [
    (4000, 1, 5.248, 11, 15),
    (4000, 2, 4.24, 14, 18),
    (4800, 1, 6.2976, 9, 12),
    (4800, 2, 5.088, 11, 15),
    (12800, 8, 11.1488, 5, 7),
    (14400, 6, 12.8448, 4, 6),
    (15360, 8, 13.37856, 4, 5),
])
def test_reference_table_8_channels(rate, asdus, mbps, s60, s80):
    m = nl.sv_mbps(rate, asdus, 8)
    assert m == pytest.approx(mbps, abs=1e-6)
    assert nl.streams_per_link(m, 100, 0.6) == s60
    assert nl.streams_per_link(m, 100, 0.8) == s80


def test_frame_sizes():
    assert nl.sv_frame_bytes(8, 1) == 164
    assert nl.sv_frame_bytes(8, 2) == 265
    assert nl.sv_frame_bytes(8, 8) == 871
    assert nl.sv_frame_bytes(8, 1, vlan=False, prp=False) == 154


@pytest.mark.parametrize("stype,svid,mbps", [
    ("F4800S2I12U3", "SMV_MU1_Stream1", 7.4304),
    ("F14400S6I3U5", "SMV_MU1_Stream2", 13.4208),
    ("F4800S2I8U0", "SMV_MU2_Stream1", 5.28),
    ("F4800S2I4U0", "SMV_MU3_Stream1", 4.0512),
    ("F4800S2I8U3", "SMV_MU4_Stream1", 6.2016),
])
def test_flexible_streams_with_svid(stype, svid, mbps):
    rate, asdus, i, u = nl.parse_stream_type(stype)
    s = nl.SvStream("x", rate, asdus, i, u, svid=svid)
    assert nl.stream_mbps(s) == pytest.approx(mbps, abs=1e-6)


def test_breaker_and_half_61869_saves_about_40_percent():
    le = 2 * nl.sv_mbps(4800, 1, 8, svid_len=15)
    flex = nl.sv_mbps(4800, 1, 12, svid_len=15)
    assert le == pytest.approx(12.98, abs=0.01)
    assert flex == pytest.approx(7.72, abs=0.01)
    assert 1 - flex / le == pytest.approx(0.41, abs=0.01)
    assert 2 * nl.sv_mbps(12800, 8, 8, svid_len=15) == pytest.approx(23.32, abs=0.01)
    assert nl.sv_mbps(12800, 8, 12, svid_len=15) == pytest.approx(14.94, abs=0.01)


def test_goose_peak():
    assert nl.goose_peak_mbps(208, 1) == pytest.approx(1.856)
    assert nl.goose_peak_mbps(208, 4) == pytest.approx(0.464)
    with pytest.raises(ValueError):
        nl.goose_peak_mbps(208, 0)


def test_port_load():
    rates = {"a": 7.4304, "b": 6.2016, "c": 50.0}
    p = nl.port_load("2/1", rates, ["a", "b"])
    assert p.mbps == pytest.approx(13.632) and p.ok
    assert not nl.port_load("x", rates, ["a", "c", "b"]).ok
    with pytest.raises(KeyError):
        nl.port_load("x", rates, ["zz"])


def test_parse_errors():
    with pytest.raises(ValueError):
        nl.parse_stream_type("9-2LE")
    assert nl.table()[2]["streams_60"] == 9
