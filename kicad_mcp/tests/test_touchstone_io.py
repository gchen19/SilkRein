"""Touchstone 1.x one- and two-port files: the values against hand-written
rows, the round trip in every format, and each thing the reader refuses."""
from __future__ import annotations

import cmath
import math

import numpy as np
import pytest
from silkrein.analysis.authoring.matching_network import synthesize_matching_network
from silkrein.analysis.authoring.touchstone import (
    TouchstoneError,
    format_touchstone,
    parse_touchstone,
    read_touchstone,
    s_to_z,
    write_touchstone,
    z_to_s,
)


def test_the_three_formats_and_units_read_the_same_point():
    """0.5 at −60° is 0.25 − j0.4330 in RI and −6.0206 dB in DB."""
    want = cmath.rect(0.5, -math.pi / 3)
    for text, unit in (("# GHZ S MA R 50\n2.45 0.5 -60\n", 1e9),
                       ("# mhz s ri r 50\n2450 0.25 -0.4330127\n", 1e6),
                       ("! a VNA\n#  S DB HZ R 50 ! any order\n2.45e9 -6.0205999 -60 ! x\n", 1),
                       ("# KHz DB\n2.45e6 -6.0205999 -60\n", 1e3)):
        ts = parse_touchstone(text, 1)
        assert ts["freq_hz"][0] == pytest.approx(2.45e9)
        assert ts["s"][0, 0, 0] == pytest.approx(want, abs=1e-7), (text, unit)
        assert ts["z0_ohm"] == 50.0


def test_an_empty_option_line_takes_the_specs_defaults():
    ts = parse_touchstone("#\n1 0.5 90\n", 1)
    assert (ts["freq_unit"], ts["format"], ts["z0_ohm"]) == ("GHZ", "MA", 50.0)


def test_two_port_columns_are_s11_s21_s12_s22_and_rows_may_wrap():
    text = "# HZ S RI R 75\n! c\n1e9 .11 0 .21 0\n  .12 0 .22 0\n2e9 .1 0 .2 0 .3 0 .4 0\n"
    ts = parse_touchstone(text, 2)
    assert ts["z0_ohm"] == 75.0
    assert ts["s"][0].real.tolist() == [[0.11, 0.12], [0.21, 0.22]]
    assert ts["s"][1].real.tolist() == [[0.1, 0.3], [0.2, 0.4]]
    assert ts["comments"] == ["c"]


@pytest.mark.parametrize("fmt", ["RI", "MA", "DB"])
@pytest.mark.parametrize("unit", ["HZ", "GHZ"])
def test_round_trip(tmp_path, fmt, unit):
    rng = np.random.default_rng(3)
    f = np.linspace(1e9, 6e9, 51)
    s1 = 0.9 * rng.random(51) * np.exp(2j * np.pi * rng.random(51))
    s2 = rng.random((51, 2, 2)) * np.exp(2j * np.pi * rng.random((51, 2, 2)))
    for s, name in ((s1, "a.s1p"), (s2, "a.S2P")):
        write_touchstone(tmp_path / name, f, s, z0_ohm=75, fmt=fmt, unit=unit, comments=["hi"])
        ts = read_touchstone(tmp_path / name)
        np.testing.assert_allclose(ts["freq_hz"], f, rtol=1e-11)
        np.testing.assert_allclose(ts["s"].reshape(s.shape), s, atol=1e-8)
        assert ts["z0_ohm"] == 75.0 and ts["comments"] == ["hi"]


def test_reflection_and_impedance_convert_at_the_files_own_reference():
    assert s_to_z([1 / 3], 75.0)[0] == pytest.approx(150.0)
    assert z_to_s([25.0], 50.0)[0] == pytest.approx(-1 / 3)


@pytest.mark.parametrize(("text", "n", "says"), [
    ("[Version] 2.0\n# GHZ S MA R 50\n1 .5 0\n", 1, r"Touchstone 2 keyword"),
    ("# GHZ Z MA R 50\n1 .5 0\n", 1, "Z-parameters"),
    ("1 .5 0\n", 1, "before any '#' option line"),
    ("# GHZ S MA R\n1 .5 0\n", 1, "no resistance"),
    ("# GHZ S MA R -50\n1 .5 0\n", 1, "not positive"),
    ("# GHZ S MA R 50 75\n1 .5 0\n", 1, "'75' is not Touchstone"),
    ("# GHZ S MA R 50\n2 .5 0\n1 .5 0\n", 1, "does not ascend"),
    ("# GHZ S MA R 50\n1 .5 0 .5 0\n", 1, "5 numbers for one frequency"),
    ("# GHZ S MA R 50\n1 .5 0 .5\n", 2, "4 numbers do not end"),
    ("# GHZ S MA R 50\n1 .5 0 .5 0\n", 2, "5 of 9 numbers"),
    # Three 1-port rows are nine numbers, one 2-port row.
    ("# GHZ S MA R 50\n1 .5 0\n2 .5 0\n3 .5 0\n", 2, "1-port file named .s2p"),
    ("# GHZ S MA R 50\n1 .5 nan\n", 1, "NaN"),
    ("# GHZ S MA R 50\n1 .5 deg\n", 1, "not a data row"),
    ("# GHZ S MA R 50\n", 1, "no S-parameter data"),
    ("# GHZ S MA R 50\n1 1 0 1 0 1 0 1 0\n5 1 0 1 0 1 0 1 0\n1 2 .5 0 .3\n", 2, "noise data"),
])
def test_refusals_name_what_was_found(text, n, says):
    with pytest.raises(TouchstoneError, match=says):
        parse_touchstone(text, n)


def test_a_byte_order_mark_and_a_long_reference_survive(tmp_path):
    path = write_touchstone(tmp_path / "a.s1p", [1e9], [0.5], z0_ohm=50.1234567)
    path.write_text("\ufeff" + path.read_text(), encoding="utf-8")
    assert read_touchstone(path)["z0_ohm"] == 50.1234567


def test_file_level_refusals(tmp_path):
    for name, says in (("a.s3p", "3 ports"), ("a.ts", "Touchstone 2"), ("a.csv", "not .s1p")):
        (tmp_path / name).write_text("# GHZ S MA R 50\n1 .5 0\n")
        with pytest.raises(TouchstoneError, match=says):
            read_touchstone(tmp_path / name)
    with pytest.raises(TouchstoneError, match=r"needs a \.s1p"):
        write_touchstone(tmp_path / "a.s2p", [1e9], [0.5])
    with pytest.raises(TouchstoneError, match="must ascend"):
        format_touchstone([2e9, 1e9], [0.5, 0.5])


# --- the synthesizer's export --------------------------------------------------

_REQ = {"frequency_hz": 1e9, "source": 50, "load": 200, "touchstone": True}


def test_the_synthesizers_s2p_is_the_real_parts_curve_when_parts_were_given():
    """A lossless reciprocal two-port keeps |S11|² + |S21|² = 1 and Q-10 parts
    cannot; with ``components`` the file used to be the ideal curve."""
    def balance(res: dict) -> float:
        ts = parse_touchstone(res["touchstone_s2p"], 2)
        k = int(np.argmin(np.abs(ts["freq_hz"] - 1e9)))
        return float(np.sum(np.abs(ts["s"][k, :, 0]) ** 2))

    ideal = synthesize_matching_network(_REQ)
    lossy = synthesize_matching_network({**_REQ, "components": {"l_q": 10, "c_q": 10}})
    assert balance(ideal) == pytest.approx(1.0, abs=1e-6)
    assert balance(lossy) < 0.9
    # The lossy file against the chain matrix of its own parts, Rs = X/Q.
    ts = parse_touchstone(lossy["touchstone_s2p"], 2)
    for k in (200, 800, 1400):
        w = 2j * math.pi * ts["freq_hz"][k]
        m = np.eye(2, dtype=complex)
        for sec in lossy["best"]["sections"]:
            v = float(sec["value"][:-2]) * (1e-12 if sec["kind"] == "C" else 1e-9)
            z = 1 / (w * v) if sec["kind"] == "C" else w * v
            z += abs(z) / 10
            series = sec["position"] == "series"
            m = m @ np.array([[1, z], [0, 1]] if series else [[1, 0], [1 / z, 1]])
        (a, b), (c, d) = m
        assert ts["s"][k, 1, 0] == pytest.approx(2 / (a + b / 50 + c * 50 + d), rel=1e-5)
    assert "ideal L/C" in ideal["touchstone_s2p"] and "l_q=10" in lossy["touchstone_s2p"]


@pytest.mark.parametrize(("extra", "says"), [
    ({"freqency": 1}, "request: unknown key.*freqency.*did you mean 'frequency_hz'"),
    ({"load": {"r": 20, "im": 5}}, "load: unknown key.*im"),
    ({"components": {"ql": 30}}, "components: unknown key.*ql"),
    ({"e_series": {"C": "E12"}}, "e_series: unknown key.*C"),
])
def test_the_synthesizer_refuses_unknown_keys(extra, says):
    with pytest.raises(ValueError, match=says):
        synthesize_matching_network({**_REQ, **extra})
