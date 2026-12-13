"""SR-3393 (option 2) — the bandpass ``verification`` cascade uses a dispersive
effective permittivity; the copper does not.

Three things are held here:

* **the model**, against references that are not this module: the single-line
  law against Kobayashi's independent closed form, the pair's two laws against
  their wide-gap limit (the single line) and Getsinger's coupled-line model,
  and the figures SR-3393 quotes for the 2.4 GHz fixture;
* **the copper**: every section and the emitted board are the same bytes
  whatever the dispersion model returns, and the quasi-static cascade still
  reads what it read before SR-3393;
* **the range guard**: outside the fit's stated range the model raises, and the
  bandpass reports quasi-static figures, flagged, never extrapolated ones.

Sources: Kirschning & Jansen, Electron. Lett. 18 (6), 1982, pp. 272-273
(single line); Kirschning & Jansen, IEEE Trans. MTT-32 (1), 1984, pp. 83-90,
corrections MTT-33 (3), 1985, p. 288 (pair); M. Kobayashi, "A dispersion
formula satisfying recent requirements in microstrip CAD", IEEE Trans. MTT-36
(8), 1988, pp. 1246-1250; W. J. Getsinger, "Microstrip dispersion model", IEEE
Trans. MTT-21 (1), 1973, pp. 34-39, and "Dispersion of parallel-coupled
microstrip", IEEE Trans. MTT-21 (3), 1973, pp. 144-145.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest
from silkroute.analysis.analysis.impedance import microstrip_eps_eff
from silkroute.authoring.authoring import coupled_line_dispersion as cld
from silkroute.authoring.authoring import distributed_elements as de

REPO = Path(__file__).resolve().parents[2]
EX = REPO / "kicad_mcp" / "examples" / "phase_7c_openems"
BOARD = EX / "edge_coupled_bandpass.kicad_pcb"
EXPECTED = EX / "expected_edge_coupled_bandpass.json"

#: The SR-3157 fixture: 3rd-order 0.5 dB Chebyshev, 2.4 GHz, 10 %, 1.53 mm of
#: eps_r 4.5.
H, ER, F0 = 1.53, 4.5, 2.4e9
FIXTURE = {"kind": "edge_coupled_bandpass", "frequency_hz": F0, "order": 3,
           "fractional_bw": 0.1, "family": "chebyshev", "ripple_db": 0.5,
           "stackup": {"height_mm": H, "eps_r": ER}}

#: What the fixture's cascade reported before SR-3393 (the committed
#: ``analytic_verification`` at 28fb94f32), which is now ``quasi_static``.
QUASI_STATIC_BEFORE = {
    "il_db_at_f0": 0.311, "min_il_db": 0.0,
    "passband_centre_hz": 2389200503.8, "passband_centre_err_pct": -0.45,
    "achieved_fractional_bw_3db": 0.114,
    "skirt_db_at_1p5bw_low": 33.11, "skirt_db_at_1p5bw_high": 28.65,
}


# --- references that are not the module under test ---------------------------

def kobayashi_eps_eff(eps0: float, f_hz: float, w: float, h: float,
                      er: float) -> float:
    """Kobayashi 1988, eqs. (1)-(6): ``eps(f) = er − (er − eps0) / (1 +
    (f / f50)^m)``."""
    u = w / h
    f_tm0 = (299792458.0 * math.atan(er * math.sqrt((eps0 - 1) / (er - eps0)))
             / (2 * math.pi * h * 1e-3 * math.sqrt(er - eps0)))
    f50 = f_tm0 / (0.75 + (0.75 - 0.332 / er ** 1.73) * u)
    m0 = 1 + 1 / (1 + math.sqrt(u)) + 0.32 * (1 / (1 + math.sqrt(u))) ** 3
    mc = (1 + 1.4 / (1 + u) * (0.15 - 0.235 * math.exp(-0.45 * f_hz / f50))
          if u <= 0.7 else 1.0)
    return er - (er - eps0) / (1 + (f_hz / f50) ** min(m0 * mc, 2.32))


def getsinger_eps_eff(eps0: float, f_hz: float, z_ohm: float, h: float,
                      er: float) -> float:
    """Getsinger 1973: ``eps(f) = er − (er − eps0) / (1 + G (f / fp)^2)``,
    ``fp = Z / (2 mu0 h)``, ``G = 0.6 + 0.009 Z``. For a coupled pair
    (Getsinger's second 1973 paper) ``Z`` is ``Z0e / 2`` for the even mode and
    ``2 Z0o`` for the odd."""
    fp = z_ohm / (2 * 4e-7 * math.pi * h * 1e-3)
    return er - (er - eps0) / (1 + (0.6 + 0.009 * z_ohm) * (f_hz / fp) ** 2)


# --- the model ----------------------------------------------------------------

@pytest.mark.parametrize("w, h, er, f_hz", [
    (2.8345, 1.53, 4.5, 2.4e9),      # the fixture's 50 ohm feed
    (0.6, 0.635, 9.8, 10e9),         # alumina
    (0.6, 0.635, 9.8, 20e9),
    (0.75, 0.254, 2.2, 20e9),        # PTFE
    (1.2, 1.27, 10.2, 5e9),
    (3.0, 1.53, 4.5, 6e9),
    (0.3, 0.635, 9.8, 30e9),
])
def test_single_line_agrees_with_kobayashi(w, h, er, f_hz):
    """Two closed forms fitted independently to full-wave data, each quoted
    by its authors as accurate to under 1 %. Measured here: within 0.54 % of
    each other on every row."""
    eps0 = microstrip_eps_eff(w, h, er)
    kj = float(cld.single_eps_eff(eps0, f_hz, w, h, er))
    assert eps0 < kj < er
    assert kj == pytest.approx(kobayashi_eps_eff(eps0, f_hz, w, h, er),
                               rel=0.006)


def test_pair_becomes_the_single_line_as_the_gap_opens():
    """Both mode laws reduce to the 1982 single-line law (P7 → 1, P15 → 1)."""
    w = 2.0
    eps0 = microstrip_eps_eff(w, H, ER)
    single = float(cld.single_eps_eff(eps0, F0, w, H, ER))
    even, odd = cld.pair_eps_eff(eps0, eps0, F0, w, 10.0 * H, H, ER)
    assert float(even) == pytest.approx(single, rel=1e-9)
    assert float(odd) == pytest.approx(single, rel=1e-5)


def test_pair_against_getsingers_coupled_model():
    """The fixture's end section, against Getsinger's coupled-line model — an
    earlier and coarser published model (it has no gap term), so the band is
    1 %: measured 0.58 % on the even mode and 0.91 % on the odd. Both put the
    even mode's shift well above the odd mode's."""
    w, gap = 2.237, 0.444
    e0, o0, z0e, z0o = 3.5413, 2.8229, 70.601, 39.23
    even, odd = (float(v) for v in cld.pair_eps_eff(e0, o0, F0, w, gap, H, ER))
    assert even == pytest.approx(
        getsinger_eps_eff(e0, F0, z0e / 2.0, H, ER), rel=0.01)
    assert odd == pytest.approx(
        getsinger_eps_eff(o0, F0, 2.0 * z0o, H, ER), rel=0.01)
    assert even - e0 > odd - o0 > 0.0


@pytest.mark.parametrize("w, gap, e0, o0, even_pct, odd_pct", [
    (2.237, 0.444, 3.5413, 2.8229, 2.18, 0.14),
    (2.738, 1.668, 3.5997, 3.0371, 1.95, 0.85),
])
def test_fixture_sections_read_what_3393_quotes(w, gap, e0, o0, even_pct,
                                                odd_pct):
    """The issue's table (computed there in a scratch script, before this
    module existed): the change of each mode's eps_eff at 2.4 GHz."""
    even, odd = (float(v) for v in cld.pair_eps_eff(e0, o0, F0, w, gap, H, ER))
    assert 100.0 * (even / e0 - 1.0) == pytest.approx(even_pct, abs=0.01)
    assert 100.0 * (odd / o0 - 1.0) == pytest.approx(odd_pct, abs=0.01)


def test_the_laws_start_static_rise_and_stay_under_eps_r():
    w, gap, e0, o0 = 2.237, 0.444, 3.5413, 2.8229
    f = np.linspace(0.0, 25.0e9 / H, 400)          # the whole stated range
    even, odd = cld.pair_eps_eff(e0, o0, f, w, gap, H, ER)
    single = cld.single_eps_eff(e0, f, w, H, ER)
    for curve, static in ((even, e0), (odd, o0), (single, e0)):
        assert curve[0] == pytest.approx(static, abs=1e-12)
        assert np.all(curve >= static) and curve[-1] < ER
    assert np.all(np.diff(even) > 0.0) and np.all(np.diff(single) > 0.0)
    # The odd-mode fit has a ripple of 1e-7 below f·h = 0.5 GHz·mm (its P15
    # is an absolute value that passes through zero there); it never goes
    # under the static value, and it rises from there on.
    assert np.all(np.diff(odd) > -1e-6)
    assert np.all(np.diff(odd[f * H / 1e9 > 1.0]) > 0.0)


# --- the range guard ----------------------------------------------------------

def test_the_stated_range_is_carried():
    assert cld.LIMITS[cld.PAIR_MODEL] == {
        "u": (0.1, 10.0), "g": (0.1, 10.0), "eps_r": (1.0, 18.0),
        "fn_ghz_mm": (0.0, 25.0)}
    assert cld.LIMITS[cld.SINGLE_MODEL] == {
        "u": (0.1, 100.0), "eps_r": (1.0, 20.0), "fn_ghz_mm": (0.0, 39.0)}
    block = cld.model_block()
    assert block["model"] == cld.PAIR_MODEL
    assert block["validated_range"]["s/h"] == [0.1, 10.0]
    assert any("Z0e" in line for line in block["not_modelled"])


@pytest.mark.parametrize("kwargs, names", [
    ({"width_mm": 0.1}, "w/h"),
    ({"width_mm": 16.0}, "w/h"),
    ({"gap_mm": 0.1}, "s/h"),
    ({"gap_mm": 16.0}, "s/h"),
    ({"eps_r": 20.0}, "eps_r"),
    ({"f_hz": 17.0e9}, "f·h"),                    # 26 GHz·mm
    ({"height_mm": 0.0}, "not positive"),
    ({"eps_static_even": 5.0}, "static eps_eff"),  # above eps_r
    ({"eps_static_odd": 0.9}, "static eps_eff"),
])
def test_pair_refuses_outside_its_range(kwargs, names):
    base = {"eps_static_even": 3.54, "eps_static_odd": 2.82, "f_hz": F0,
            "width_mm": 2.237, "gap_mm": 0.444, "height_mm": H, "eps_r": ER}
    assert cld.pair_out_of_range(2.237, 0.444, H, ER, F0) == []
    with pytest.raises(cld.DispersionRangeError, match=names):
        cld.pair_eps_eff(**{**base, **kwargs})


def test_a_sweep_is_refused_on_its_highest_frequency():
    f = np.linspace(1e9, 17.0e9, 50)
    with pytest.raises(cld.DispersionRangeError, match="f·h"):
        cld.pair_eps_eff(3.54, 2.82, f, 2.237, 0.444, H, ER)
    with pytest.raises(cld.DispersionRangeError, match="f·h"):
        cld.single_eps_eff(3.4, 26.0e9, 2.8, H, ER)     # 39.8 GHz·mm
    with pytest.raises(cld.DispersionRangeError, match="w/h"):
        cld.single_eps_eff(3.4, F0, 0.1, H, ER)
    assert cld.single_out_of_range(2.8, H, ER, F0) == []


# --- the cascade ----------------------------------------------------------------

@pytest.fixture(scope="module")
def fixture_result():
    return de.synthesize_distributed_element(dict(FIXTURE))


def test_the_fixture_reports_the_dispersive_centre(fixture_result):
    """SR-3393: quasi-static −0.45 %, dispersive −1.17 %. Same sections, same
    lengths; the 0.72 points are what the frequency law costs."""
    v = fixture_result["verification"]
    assert v["eps_eff_basis"] == "dispersive"
    assert v["passband_centre_err_pct"] == pytest.approx(-1.17, abs=0.03)
    assert v["quasi_static"] == QUASI_STATIC_BEFORE
    disp = v["dispersion"]
    assert disp["applied"] is True and disp["model"] == cld.PAIR_MODEL
    assert disp["swept_to_hz"] == pytest.approx(1.6 * F0)
    assert len(disp["sections"]) == len(fixture_result["sections"])
    for sec, at_f0 in zip(fixture_result["sections"], disp["sections"],
                          strict=True):
        assert at_f0["eps_eff_even_at_f0"] > sec["eps_eff_even"]
        assert at_f0["eps_eff_odd_at_f0"] > sec["eps_eff_odd"]
    assert any("SR-3393" not in w and "quasi_static" in w
               for w in fixture_result["warnings"])
    assert not any("QUASI-STATIC" in w for w in fixture_result["warnings"])


def test_the_recorded_expectations_are_the_fresh_ones(fixture_result):
    expected = json.loads(EXPECTED.read_text())
    assert expected["analytic_verification"] == fixture_result["verification"]


def test_a_filter_outside_the_range_is_flagged_not_extrapolated():
    """10.3 GHz on 1.53 mm: the sweep tops out at 25.2 GHz·mm. The filter is
    still drawn (its copper never depended on the dispersion model); the
    report is the quasi-static one and says so three ways."""
    r = de.synthesize_distributed_element({**FIXTURE, "frequency_hz": 10.3e9})
    assert r["ok"] is True and r["geometry"] is not None
    v = r["verification"]
    assert v["eps_eff_basis"] == "quasi_static"
    disp = v["dispersion"]
    assert disp["applied"] is False
    assert disp["status"] == "outside_model_range"
    assert disp["reasons"] == [
        "sections 1, 2, 3, 4: f·h (GHz·mm) = 25.2 is outside 0..25"]
    assert "sections" not in disp
    assert {k: v[k] for k in v["quasi_static"]} == v["quasi_static"]
    assert any("QUASI-STATIC" in w and "nothing is extrapolated" in w
               for w in r["warnings"])


def test_one_section_outside_the_range_flags_the_whole_report(fixture_result):
    """A gap under 0.1 h on one section: no figure of the block is dispersive,
    and the reason names the section."""
    sections = [dict(s) for s in fixture_result["sections"]]
    sections[1]["gap_mm"] = 0.1                       # s/h = 0.065
    v = de._bandpass_response(sections, 50.0, F0, 0.1,
                              fixture_result["stackup"])
    assert v["eps_eff_basis"] == "quasi_static"
    assert v["dispersion"]["reasons"] == [
        "section 2: s/h = 0.0654 is outside 0.1..10"]
    assert {k: v[k] for k in v["quasi_static"]} == v["quasi_static"]


def test_other_kinds_carry_no_dispersion_block():
    """Option 2 is the bandpass cascade; the stub and transformer reports are
    not widened."""
    r = de.synthesize_distributed_element({
        "kind": "open_stub_notch", "frequency_hz": F0,
        "stackup": {"height_mm": H, "eps_r": ER}})
    assert "dispersion" not in r["verification"]
    assert "eps_eff_basis" not in r["verification"]


# --- the copper -----------------------------------------------------------------

def _copper(result: dict, path: Path) -> tuple:
    de.emit_microstrip_board(result, path)
    return (json.dumps(result["sections"], sort_keys=True),
            json.dumps(result["geometry"], sort_keys=True), path.read_bytes())


@pytest.mark.parametrize("request_", [
    FIXTURE,
    {**FIXTURE, "frequency_hz": 1.0e9, "order": 2, "fractional_bw": 0.05,
     "family": "butterworth"},
    {**FIXTURE, "frequency_hz": 5.8e9, "fractional_bw": 0.15,
     "stackup": {"height_mm": 0.635, "eps_r": 9.8}},
], ids=["fixture", "butterworth_1g", "alumina_5g8"])
def test_no_dispersion_model_can_move_the_copper(request_, tmp_path,
                                                 monkeypatch):
    """The sections, the copper plan and the emitted board are the same bytes
    with the real model, with one that returns nonsense, and with one that
    refuses everything — only ``verification`` differs."""
    real = de.synthesize_distributed_element(dict(request_))
    assert real["ok"] is True
    assert real["verification"]["eps_eff_basis"] == "dispersive"
    want = _copper(real, tmp_path / "real.kicad_pcb")

    monkeypatch.setattr(
        cld, "pair_eps_eff",
        lambda e, o, f, *a: (1.5 * e + 0.0 * np.asarray(f, dtype=float),
                             1.5 * o + 0.0 * np.asarray(f, dtype=float)))
    wild = de.synthesize_distributed_element(dict(request_))
    assert (wild["verification"]["passband_centre_err_pct"]
            < real["verification"]["passband_centre_err_pct"] - 10.0)
    assert _copper(wild, tmp_path / "real.kicad_pcb") == want

    monkeypatch.setattr(cld, "pair_out_of_range", lambda *a: ["refused"])
    flagged = de.synthesize_distributed_element(dict(request_))
    assert flagged["verification"]["eps_eff_basis"] == "quasi_static"
    assert _copper(flagged, tmp_path / "real.kicad_pcb") == want
    assert (flagged["verification"]["quasi_static"]
            == real["verification"]["quasi_static"])


def test_the_committed_board_is_still_the_emitted_one(tmp_path):
    """The fixture board on disk predates SR-3393 and is not regenerated by it."""
    expected = json.loads(EXPECTED.read_text())
    r = de.synthesize_distributed_element(
        {"kind": "edge_coupled_bandpass", **expected["inputs"]})
    out = tmp_path / BOARD.name
    de.emit_microstrip_board(r, out)
    assert out.read_bytes() == BOARD.read_bytes()
    keep = expected["synthesized"]["sections"]
    assert [{k: s[k] for k in keep[i]} for i, s in enumerate(r["sections"])] == keep
