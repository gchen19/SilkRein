"""Distributed-element synthesis (SR-95) — fast analytic self-checks.

Every structure's ``verification`` block is recomputed by the module from the
*synthesized* dimensions with exact ideal-TEM network math, independent of
the design formulas — these tests pin the closed-form anchors (section
impedances, notch frequency, match quality, prototype g-values) and the
physical invariants (positive realizable gaps, ΔL-shortened stubs, binomial
bandwidth growth), plus the request-validation surface and the deterministic
board emitter.  The FDTD leg lives in ``test_openems_stub_notch.py``.
"""
from __future__ import annotations

import math
from pathlib import Path

import pytest

from kicad_mcp.authoring.distributed_elements import (
    emit_microstrip_board, synthesize_distributed_element,
)

SU = {"height_mm": 0.2, "eps_r": 4.4}
#: The coupled sections need room for their gaps (SR-3119): on 0.2 mm of prepreg
#: a 10 % bandpass wants a 0.085 mm gap and is refused, so the bandpass tests
#: are on a 1.53 mm 2-layer core. So are the 50 -> 100 ohm transformers
#: (SR-3158): a 100 ohm line on 0.2 mm is 0.07 mm wide, under the default floor.
SU_2L = {"height_mm": 1.53, "eps_r": 4.5}


def _syn(**kw):
    return synthesize_distributed_element({"stackup": SU, **kw})


# --- λ/4 transformer ---------------------------------------------------------

def test_quarter_wave_single_section_is_geometric_mean():
    r = _syn(kind="quarter_wave_transformer", frequency_hz=2.5e9,
             source_ohm=50.0, load_ohm=100.0, stackup=SU_2L)
    sec = r["sections"]
    assert len(sec) == 1
    assert sec[0]["z0_ohm"] == pytest.approx(math.sqrt(50 * 100), abs=0.01)
    # Exact real-to-real match at f0: the independent ABCD sweep sees Γ → 0.
    assert r["verification"]["return_loss_db_at_f0"] > 40.0
    # λ/4 at the section's own εeff.
    lam4 = 299792458e3 / (2.5e9 * math.sqrt(sec[0]["eps_eff"])) / 4.0
    assert sec[0]["length_mm"] == pytest.approx(lam4, rel=1e-3)


def test_quarter_wave_binomial_widens_bandwidth():
    r1 = _syn(kind="quarter_wave_transformer", frequency_hz=2.5e9,
              source_ohm=50.0, load_ohm=100.0, stackup=SU_2L)
    r3 = _syn(kind="quarter_wave_transformer", frequency_hz=2.5e9,
              source_ohm=50.0, load_ohm=100.0, n_sections=3, stackup=SU_2L)
    z = [s["z0_ohm"] for s in r3["sections"]]
    assert z == sorted(z)                       # monotone 50 → 100 taper
    # Binomial symmetry: log-impedance steps mirror (1-3-3-1 weights ⇒ the
    # middle section is the single-section geometric mean).
    assert z[1] == pytest.approx(math.sqrt(50 * 100), abs=0.01)
    assert r3["verification"]["return_loss_db_at_f0"] > 40.0
    assert r3["verification"]["fractional_bw_20db_rl"] > \
        2.0 * r1["verification"]["fractional_bw_20db_rl"]


# --- open-stub notch ---------------------------------------------------------

def test_stub_notch_lands_on_f0_and_is_deep():
    r = _syn(kind="open_stub_notch", frequency_hz=2.5e9, z0_ohm=50.0)
    v = r["verification"]
    assert v["notch_freq_err_pct"] < 0.5
    assert v["notch_depth_db"] > 30.0
    assert v["passband_il_db_at_half_f0"] < 0.2
    # The physical stub is SHORTER than the raw λ/4 by the open-end ΔL.
    raw = r["stub"]["quarter_wave_mm"]
    assert 0 < r["stub"]["open_end_correction_mm"] < 0.5
    assert r["stub"]["length_mm"] == pytest.approx(
        raw - r["stub"]["open_end_correction_mm"], abs=1e-3)


# --- single-stub match -------------------------------------------------------

@pytest.mark.parametrize("stub", ["open", "short"])
def test_single_stub_both_roots_match(stub):
    r = _syn(kind="single_stub_match", frequency_hz=2.5e9, z0_ohm=50.0,
             load={"r": 20.0, "x": -30.0}, stub=stub)
    assert len(r["solutions"]) == 2
    for sol in r["solutions"]:
        # Independent Zin sweep from the synthesized physical d + l: matched.
        assert sol["return_loss_db_at_f0"] > 40.0
        # d rotated the load to the g = 1 circle.
        assert sol["conductance_check"] == pytest.approx(1.0, abs=1e-3)
        assert 0.0 <= sol["distance_frac_lambda"] < 0.5
        assert 0.0 <= sol["stub_frac_lambda"] < 0.5


def test_single_stub_open_vs_short_differ():
    ro = _syn(kind="single_stub_match", frequency_hz=2.5e9,
              load={"r": 20.0, "x": -30.0}, stub="open")
    rs = _syn(kind="single_stub_match", frequency_hz=2.5e9,
              load={"r": 20.0, "x": -30.0}, stub="short")
    # Same d roots, complementary stub lengths (tan ↔ −cot ⇒ λ/4 apart).
    # "best" ranks by RL (numerically ~noise between exact roots), so pair
    # the solutions by their d instead.
    so = sorted(ro["solutions"], key=lambda s: s["distance_mm"])
    ss = sorted(rs["solutions"], key=lambda s: s["distance_mm"])
    for a, b in zip(so, ss):
        assert a["distance_mm"] == pytest.approx(b["distance_mm"], abs=1e-3)
        diff = abs(a["stub_frac_lambda"] - b["stub_frac_lambda"])
        assert diff == pytest.approx(0.25, abs=1e-3)



def _stub_rl_from_copper(r: dict, load: complex, f0: float, dl: float) -> float:
    """Return loss at f0 recomputed from the EMITTED traces (SR-3159).

    Reads d and the stub length off ``geometry`` rather than the solution
    block, and puts the open end's ΔL back on the copper, so it sees what the
    field would see whatever the solution block claims.
    """
    tr = {t["role"]: t for t in r["geometry"]["traces"]}
    d = tr["d_line"]["end"][0] - tr["d_line"]["start"][0]
    l_cu = tr["stub"]["end"][1] - tr["stub"]["start"][1]
    z0 = r["line"]["z0_ohm"]
    beta = 2 * math.pi * f0 / 299792458e3 * math.sqrt(r["line"]["eps_eff"])
    t = math.tan(beta * d)
    zd = z0 * (load + 1j * z0 * t) / (z0 + 1j * load * t)
    y_st = 1j * math.tan(beta * (l_cu + dl)) / z0
    zin = 1.0 / (1.0 / zd + y_st)
    return -20.0 * math.log10(abs((zin - z0) / (zin + z0)))


@pytest.mark.parametrize("su", [SU, SU_2L])
@pytest.mark.parametrize("f0", [2.4e9, 5.8e9])
def test_single_open_stub_copper_is_shortened_by_open_end_dl(su, f0):
    """SR-3159: the open stub's copper is ΔL short, like the notch's stub."""
    load = complex(20.0, -30.0)
    r = _syn(kind="single_stub_match", frequency_hz=f0, stackup=su,
             load={"r": load.real, "x": load.imag}, stub="open")
    lam = 4.0 * r["line"]["quarter_wave_mm"]
    for sol in r["solutions"]:
        dl = sol["open_end_correction_mm"]
        assert 0.3 * su["height_mm"] < dl < 0.5 * su["height_mm"]
        assert sol["stub_electrical_length_mm"] == pytest.approx(
            sol["stub_frac_lambda"] * lam, abs=1e-3)
        assert sol["stub_length_mm"] == pytest.approx(
            sol["stub_electrical_length_mm"] - dl, abs=1e-3)
        assert sol["return_loss_db_at_f0"] > 40.0
    tr = {t["role"]: t for t in r["geometry"]["traces"]}
    assert tr["stub"]["end"][1] == pytest.approx(
        r["best"]["stub_length_mm"], abs=1e-3)
    # The copper itself, with ΔL back on it, is matched (21.6 dB on the
    # 1.53 mm board at 2.4 GHz, 13.1 dB at 5.8 GHz, before SR-3159).
    assert _stub_rl_from_copper(
        r, load, f0, r["best"]["open_end_correction_mm"]) > 40.0


def test_single_short_stub_has_no_open_end_correction():
    # On 0.2 mm: the 1.53 mm board refuses a shorted stub at 2.4 GHz (SR-3159,
    # tests/test_short_stub_via_guard_3159.py).
    r = _syn(kind="single_stub_match", frequency_hz=2.4e9, stackup=SU,
             load={"r": 20.0, "x": -30.0}, stub="short")
    for sol in r["solutions"]:
        assert sol["open_end_correction_mm"] == 0.0
        assert sol["stub_length_mm"] == sol["stub_electrical_length_mm"]
    assert any("via" in w for w in r["warnings"])


def test_single_open_stub_shorter_than_dl_wraps_by_half_wave():
    """A stub electrically shorter than ΔL cannot be drawn: add λg/2."""
    r = _syn(kind="single_stub_match", frequency_hz=2.4e9, stackup=SU_2L,
             load={"r": 48.0, "x": 0.0}, stub="open")
    lam = 4.0 * r["line"]["quarter_wave_mm"]
    short = [s for s in r["solutions"]
             if s["stub_frac_lambda"] * lam < s["open_end_correction_mm"]]
    assert short, "fixture no longer exercises the wrap"
    for sol in short:
        assert sol["stub_electrical_length_mm"] == pytest.approx(
            sol["stub_frac_lambda"] * lam + lam / 2.0, abs=1e-3)
        assert sol["stub_length_mm"] > 0.0
        assert sol["return_loss_db_at_f0"] > 40.0


# --- edge-coupled bandpass ---------------------------------------------------

def test_edge_coupled_chebyshev_prototype_and_response():
    r = _syn(kind="edge_coupled_bandpass", frequency_hz=2.5e9, order=3,
             fractional_bw=0.1, family="chebyshev", ripple_db=0.5,
             stackup=SU_2L)
    assert r["ok"] is True
    # Textbook 0.5 dB Chebyshev n=3 g-values (Matthaei/Pozar table).
    assert r["g_values"][1] == pytest.approx(1.5963, abs=2e-3)
    assert r["g_values"][2] == pytest.approx(1.0967, abs=2e-3)
    assert r["g_values"][3] == pytest.approx(1.5963, abs=2e-3)
    secs = r["sections"]
    assert len(secs) == 4                       # n + 1 coupled sections
    # Physical symmetry of the symmetric prototype.
    assert secs[0]["z0e_ohm"] == pytest.approx(secs[-1]["z0e_ohm"], abs=1e-2)
    assert secs[1]["gap_mm"] == pytest.approx(secs[2]["gap_mm"], abs=1e-3)
    for s in secs:
        assert s["z0e_ohm"] > s["z0o_ohm"] > 0
        assert 0.0 < s["gap_mm"] < 5.0 * SU_2L["height_mm"]
    v = r["verification"]
    # The lengths are sized on the static eps_eff, so it is the quasi-static
    # cascade that sits in the ripple band at f0; the reported one is
    # dispersive and its centre is lower (SR-3393).
    assert v["quasi_static"]["il_db_at_f0"] < 0.6
    assert 0.07 < v["achieved_fractional_bw_3db"] < 0.16
    assert v["skirt_db_at_1p5bw_low"] > 20.0
    assert v["skirt_db_at_1p5bw_high"] > 20.0
    # Honesty notes present: no field solve of the response + 2f0 passband.
    assert any("not verified by a field solve" in w for w in r["warnings"])
    assert any("2·f0" in w for w in r["warnings"])


def test_edge_coupled_butterworth_realizes():
    r = _syn(kind="edge_coupled_bandpass", frequency_hz=1.0e9, order=2,
             fractional_bw=0.05, family="butterworth", stackup=SU_2L)
    assert len(r["sections"]) == 3
    assert r["verification"]["il_db_at_f0"] < 0.5


# --- validation + geometry / emitter -----------------------------------------

def test_request_validation():
    with pytest.raises(ValueError, match="frequency_hz"):
        synthesize_distributed_element({"kind": "open_stub_notch",
                                        "stackup": SU})
    with pytest.raises(ValueError, match="kind"):
        _syn(kind="branchline_coupler", frequency_hz=1e9)
    with pytest.raises(ValueError, match="stackup"):
        synthesize_distributed_element(
            {"kind": "open_stub_notch", "frequency_hz": 1e9})
    with pytest.raises(ValueError, match="fractional_bw"):
        _syn(kind="edge_coupled_bandpass", frequency_hz=1e9,
             fractional_bw=0.7)
    with pytest.raises(ValueError, match="load"):
        _syn(kind="single_stub_match", frequency_hz=1e9)


def test_geometry_block_present_for_all_kinds():
    kinds = [
        {"kind": "quarter_wave_transformer", "frequency_hz": 2.5e9,
             "source_ohm": 50.0, "load_ohm": 100.0, "stackup": SU_2L},
        {"kind": "open_stub_notch", "frequency_hz": 2.5e9},
        {"kind": "single_stub_match", "frequency_hz": 2.5e9,
             "load": {"r": 20.0, "x": -30.0}},
        {"kind": "edge_coupled_bandpass", "frequency_hz": 2.5e9, "order": 3,
             "fractional_bw": 0.1, "stackup": SU_2L},
    ]
    for kw in kinds:
        geo = _syn(**kw)["geometry"]
        assert geo["board_l_mm"] > 0 and geo["board_w_mm"] > 0
        assert geo["traces"] and len(geo["ports"]) == 2
        nets = {t["net"] for t in geo["traces"]}
        assert all(t["width"] > 0 for t in geo["traces"])
        # one piece of copper, one net; the bandpass is five pieces (SR-3330)
        assert nets == ({"SIG_IN", "RES1", "RES2", "RES3", "SIG_OUT"}
                        if kw["kind"] == "edge_coupled_bandpass" else {"SIG"})


def test_emitter_is_deterministic_and_parses(tmp_path: Path):
    from kicad_mcp.analysis.impedance import parse_stackup

    r = _syn(kind="open_stub_notch", frequency_hz=2.5e9)
    p1, p2 = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    i1 = emit_microstrip_board(r, p1)
    emit_microstrip_board(r, p2)
    assert p1.read_text() == p2.read_text()     # UUIDv5 ⇒ byte-identical
    su = parse_stackup(p1)
    assert [layer.kind for layer in su] == ["copper", "dielectric", "copper"]
    assert su[1].eps_r == pytest.approx(SU["eps_r"])
    assert len(i1["ports"]) == 2


_ON_BOARD_KINDS = {
    "transformer": {"kind": "quarter_wave_transformer", "frequency_hz": 2.5e9,
                    "source_ohm": 50.0, "load_ohm": 100.0, "stackup": SU_2L},
    "stub_notch": {"kind": "open_stub_notch", "frequency_hz": 2.5e9},
    "single_stub": {"kind": "single_stub_match", "frequency_hz": 2.5e9,
                    "load": {"r": 20.0, "x": -30.0}},
    "bandpass": {"kind": "edge_coupled_bandpass", "frequency_hz": 2.4e9,
                 "order": 3, "fractional_bw": 0.1, "stackup": SU_2L},
    "bandpass_5th": {"kind": "edge_coupled_bandpass", "frequency_hz": 5.8e9,
                     "order": 5, "fractional_bw": 0.2, "ripple_db": 0.1,
                     "stackup": SU_2L},
}


@pytest.mark.parametrize("kind", sorted(_ON_BOARD_KINDS))
def test_every_emitted_strip_and_port_is_on_the_board(kind, tmp_path: Path):
    """SR-3157: the bandpass staircase was placed from the wrong edge, so all but
    its first rows — and port 2 — were drawn outside Edge.Cuts and off the
    ground pour (y down to -8.7 mm on a 25 mm board). Read from the FILE: every
    segment, with its width, lies inside the outline with clearance to it."""
    import re

    r = _syn(**_ON_BOARD_KINDS[kind])
    out = tmp_path / "b.kicad_pcb"
    info = emit_microstrip_board(r, out)
    bl, bw = info["board_l_mm"], info["board_w_mm"]
    segs = re.findall(r"\(segment \(start (\S+) (\S+)\) \(end (\S+) (\S+)\) "
                      r"\(width (\S+)\)", out.read_text())
    assert len(segs) == info["n_traces"] > 0
    for x1, y1, x2, y2, w in segs:
        half = float(w) / 2.0
        for x, y in ((float(x1), float(y1)), (float(x2), float(y2))):
            assert 1.0 <= x <= bl - 1.0, (x, bl)
            assert y - half >= 1.0 and y + half <= bw - 1.0, (y, half, bw)
    for port in info["ports"]:
        assert 1.0 <= port["at"][0] <= bl - 1.0
        assert 1.0 <= port["at"][1] <= bw - 1.0


# --- SR-3157: the coupled sections carry the open-end correction ---------------

def test_coupled_sections_are_shortened_by_the_open_end_correction():
    """Each strip of a coupled section ends open; the drawn section is the
    quarter wave less the Hammerstad ΔL of its strip, as the stub kinds are."""
    r = _syn(kind="edge_coupled_bandpass", frequency_hz=2.4e9, order=3,
             fractional_bw=0.1, family="chebyshev", ripple_db=0.5,
             stackup=SU_2L)
    h = SU_2L["height_mm"]
    by_role = {t["role"]: t for t in r["geometry"]["traces"]}
    for i, sec in enumerate(r["sections"], start=1):
        dl = sec["open_end_correction_mm"]
        # Hammerstad's ΔL is 0.3-0.5 h for these widths on eps_r 4.5.
        assert 0.3 * h < dl < 0.5 * h
        root = 0.5 * (math.sqrt(sec["eps_eff_even"]) + math.sqrt(sec["eps_eff_odd"]))
        assert sec["electrical_length_mm"] == pytest.approx(
            299792458e3 / (4 * 2.4e9 * root), rel=1e-4)
        assert sec["length_mm"] == pytest.approx(
            sec["electrical_length_mm"] - dl, abs=2e-4)
        # the copper is that long between the section's two OPEN ends: its
        # lower strip's start and its upper strip's end. The other two ends
        # are width steps inside a piece, set back from that x by a gap
        # (SR-3343), so a strip alone reads up to a gap longer or shorter.
        up, low = by_role[f"strip_{i}_upper"], by_role[f"strip_{i}_lower"]
        assert up["end"][0] - low["start"][0] == pytest.approx(
            sec["length_mm"], abs=1e-3)
        for t in (up, low):
            assert abs(t["end"][0] - t["start"][0] - sec["length_mm"]) <= max(
                s["gap_mm"] for s in r["sections"]) + 1e-3
    # the wider strip fringes more
    assert (r["sections"][1]["open_end_correction_mm"]
            > r["sections"][0]["open_end_correction_mm"])


def test_bandpass_verification_puts_the_open_end_back():
    """The cascade grades the drawn copper PLUS ΔL (what the field sees: the
    section's ``electrical_length_mm``), so the correction leaves the module's
    own centre where it was — and a section drawn at the full quarter wave,
    electrically ΔL longer again, would read low by about ΔL / length."""
    from kicad_mcp.authoring import distributed_elements as de

    req = {"kind": "edge_coupled_bandpass", "frequency_hz": 2.4e9, "order": 3,
           "fractional_bw": 0.1, "stackup": SU_2L}
    r = synthesize_distributed_element(req)
    v = r["verification"]
    # quasi-static: the basis the lengths are sized on (SR-3393)
    assert abs(v["quasi_static"]["passband_centre_err_pct"]) < 1.0
    long_sections = [{**s, "electrical_length_mm": s["electrical_length_mm"]
                      + s["open_end_correction_mm"]} for s in r["sections"]]
    low = de._bandpass_response(long_sections, 50.0, 2.4e9, 0.1, r["stackup"])
    shift = v["passband_centre_err_pct"] - low["passband_centre_err_pct"]
    assert 2.5 < shift < 4.5                          # ΔL / length is 3.2-3.4 %


# --- SR-3158: a line the board cannot carry is refused, not drawn --------------

#: The issue's stackup: a JLC04161H-7628-class outer prepreg.
SU_THIN = {"height_mm": 0.0994, "eps_r": 4.1}

_XFMR_THIN = {"kind": "quarter_wave_transformer", "frequency_hz": 2.4e9,
                  "source_ohm": 50.0, "load_ohm": 100.0, "stackup": SU_THIN}
_NOTCH_THIN = {"kind": "open_stub_notch", "frequency_hz": 2.4e9, "z0_ohm": 50.0,
                   "stub_z0_ohm": 90.0, "stackup": SU_THIN}
_MATCH_THIN = {"kind": "single_stub_match", "frequency_hz": 2.4e9, "z0_ohm": 75.0,
                   "load": {"r": 20.0, "x": 10.0}, "stackup": SU_THIN}


def _assert_refused(r: dict, error: str, lines: list[str]) -> None:
    assert r["ok"] is False and r["feasible"] is False
    assert r["error"] == error
    assert r["refused_lines"] == lines
    assert r["geometry"] is None and r["verification"] is None
    assert lines[0] in r["reason"]
    # The entry point's own keys still land on a refusal.
    assert r["impedance_basis"] == "bare_copper" and r["stackup"]


@pytest.mark.parametrize("req, lines, line_of", [
    (_XFMR_THIN, ["section_1", "feed_out"], lambda r: r["sections"][0]),
    (_NOTCH_THIN, ["stub"], lambda r: r["stub"]),
    (_MATCH_THIN, ["line"], lambda r: r["line"]),
], ids=["transformer", "stub_notch", "single_stub"])
def test_sub_floor_width_is_refused_for_every_line_kind(req, lines, line_of):
    r = synthesize_distributed_element(req)
    _assert_refused(r, "below_width_floor", lines)
    line = line_of(r)
    assert line["status"] == "below_width_floor" and line["width_mm"] is None
    assert 0.0 < line["required_width_mm"] < r["floors"]["min_track_width_mm"]
    assert r["floors"]["min_track_width_mm"] == pytest.approx(0.15)
    assert r["floors"]["min_track_width_mm_source"] == "fab profile generic_2layer"
    # The highest impedance the floor width reaches is below what was asked.
    assert line["z0_at_floor_ohm"] < line["z0_ohm"]


def test_issue_example_widths_are_named_not_drawn():
    """The issue's numbers: 100 ohm on 0.0994 mm of eps_r 4.1 wants 0.024 mm,
    the 70.7 ohm section 0.081 mm."""
    r = synthesize_distributed_element(_XFMR_THIN)
    assert r["feed_out"]["required_width_mm"] == pytest.approx(0.024, abs=0.002)
    assert r["sections"][0]["required_width_mm"] == pytest.approx(0.081, abs=0.002)
    assert r["sections"][0]["length_mm"] is None
    assert r["feed_in"]["width_mm"] > 0.15          # the 50 ohm feed is fine


def test_floor_comes_from_the_request_then_the_fab_profile():
    # 75 ohm on the thin prepreg is about 0.07 mm.
    need = synthesize_distributed_element(_MATCH_THIN)["line"]["required_width_mm"]
    assert 0.05 < need < 0.1
    ok = synthesize_distributed_element({**_MATCH_THIN, "min_track_width_mm": 0.05})
    assert ok["ok"] is True and ok["geometry"]
    assert ok["line"]["width_mm"] == pytest.approx(need)
    assert ok["floors"]["min_track_width_mm_source"] == "request"
    # A named profile's floor replaces the generic one, and the request's own
    # floor beats the profile's.
    jlc = synthesize_distributed_element({**_MATCH_THIN, "fab_profile": "jlcpcb_2layer"})
    assert jlc["floors"]["min_track_width_mm_source"] == "fab profile jlcpcb_2layer"
    assert jlc["ok"] is (need >= jlc["floors"]["min_track_width_mm"] - 1e-9)
    both = synthesize_distributed_element(
        {**_MATCH_THIN, "fab_profile": "jlcpcb_2layer", "min_track_width_mm": 0.05})
    assert both["ok"] is True
    with pytest.raises(ValueError, match="min_track_width_mm"):
        synthesize_distributed_element({**_MATCH_THIN, "min_track_width_mm": 0.0})
    with pytest.raises(ValueError, match="fab_profile"):
        synthesize_distributed_element({**_MATCH_THIN, "fab_profile": "nope"})


@pytest.mark.parametrize("req, lines", [
    ({"kind": "quarter_wave_transformer", "frequency_hz": 2.4e9, "source_ohm": 50.0,
          "load_ohm": 800.0}, ["section_1", "feed_out"]),
    ({"kind": "open_stub_notch", "frequency_hz": 2.4e9, "stub_z0_ohm": 250.0}, ["stub"]),
    ({"kind": "single_stub_match", "frequency_hz": 2.4e9, "z0_ohm": 250.0,
          "load": {"r": 20.0, "x": 10.0}}, ["line"]),
    ({"kind": "open_stub_notch", "frequency_hz": 2.4e9, "stub_z0_ohm": 5.0}, ["stub"]),
], ids=["transformer", "stub_notch", "single_stub", "too_low"])
def test_width_solve_at_its_bracket_end_is_unreachable_not_a_number(req, lines):
    """No width in the solve's 0.02-10 mm bracket gives these on a 1.53 mm
    core; the solver hands back the bracket end, which used to be drawn."""
    # A floor under the bracket: the refusal is the solve's, not the floor's.
    r = synthesize_distributed_element(
        {"stackup": SU_2L, "min_track_width_mm": 0.01, **req})
    _assert_refused(r, "unreachable", lines)


def test_width_outside_the_model_range_is_refused():
    # 3 ohm on 0.1 mm is about 5.9 mm wide: w/h = 59, past the model's 40.
    r = synthesize_distributed_element(
        {"kind": "open_stub_notch", "frequency_hz": 2.4e9, "stub_z0_ohm": 3.0,
             "stackup": {"height_mm": 0.1, "eps_r": 4.1}})
    _assert_refused(r, "outside_model_range", ["stub"])
    assert r["stub"]["required_width_mm"] / 0.1 > 40.0
    assert any("w/h" in why for why in r["stub"]["reasons"])
    assert r["through_line"]["width_mm"] > 0.15     # the other line is fine


@pytest.mark.parametrize("kw", [
    {"kind": "quarter_wave_transformer", "source_ohm": 50.0, "load_ohm": 60.0},
    {"kind": "open_stub_notch"},
    {"kind": "single_stub_match", "load": {"r": 20.0, "x": 10.0}},
], ids=["transformer", "stub_notch", "single_stub"])
def test_stackup_outside_the_model_range_is_refused(kw):
    # eps_r 11.9 (silicon) is past the 10.2 the model was held to.
    r = synthesize_distributed_element(
        {"frequency_hz": 2.4e9, "stackup": {"height_mm": 0.5, "eps_r": 11.9}, **kw})
    assert r["ok"] is False and r["error"] == "outside_model_range"
    assert r["geometry"] is None and "eps_r" in r["reason"]


def test_refused_structure_is_not_emitted(tmp_path: Path):
    r = synthesize_distributed_element(_XFMR_THIN)
    out = tmp_path / "x.kicad_pcb"
    with pytest.raises(ValueError, match=r"refused.*below the 0\.15 mm floor"):
        emit_microstrip_board(r, out)
    assert not out.exists()


def test_refusal_carries_the_mask_warning():
    r = synthesize_distributed_element(
        {**_XFMR_THIN, "stackup": {**SU_THIN, "mask_thickness_mm": 0.02,
                                   "mask_epsilon_r": 3.8}})
    assert r["ok"] is False and r["solder_mask"]
    # SR-3305: the refused widths were solved under that mask, and the result says so
    assert r["impedance_basis"] == r["solved_for"] == "masked"


def test_bandpass_with_a_refused_feed_is_not_drawn(monkeypatch):
    """The feed goes through the same line check. Every coupled section is
    narrower than the feed, so with real numbers a section is refused first;
    the feed's own refusal is forced here to hold the path."""
    from kicad_mcp.authoring import distributed_elements as de

    real = de._line
    monkeypatch.setattr(de, "_line", lambda z0, f0, su, floors: {
        **real(z0, f0, su, floors), "width_mm": None, "feasible": False,
        "status": "outside_model_range", "reason": "forced"})
    r = synthesize_distributed_element(
        {"kind": "edge_coupled_bandpass", "frequency_hz": 2.5e9, "order": 3,
             "fractional_bw": 0.1, "stackup": SU_2L})
    assert all(s["feasible"] for s in r["sections"])
    assert r["ok"] is False and r["error"] == "outside_model_range"
    assert r["refused_lines"] == ["feed"] and r["refused_sections"] == []
    assert r["geometry"] is None and r["verification"] is None


@pytest.mark.parametrize("kw", [
    {"kind": "quarter_wave_transformer", "source_ohm": 50.0, "load_ohm": 100.0,
         "n_sections": 2, "stackup": SU_2L},
    {"kind": "open_stub_notch", "z0_ohm": 50.0, "stub_z0_ohm": 80.0, "stackup": SU_2L},
    {"kind": "open_stub_notch"},
    {"kind": "single_stub_match", "load": {"r": 20.0, "x": -30.0}, "stub": "short"},
], ids=["transformer", "stub_notch_2l", "stub_notch", "single_stub"])
def test_makeable_structure_is_what_the_solver_gives(kw):
    """A makeable request: ``ok``, no status keys on its lines, each drawn
    width the solver's own for that impedance (so the floor check moved
    nothing), and inside the floor."""
    from kicad_mcp.analysis.impedance import solve_width_for_z0

    r = _syn(frequency_hz=2.5e9, **kw)
    su = r["stackup"]
    assert r["ok"] is True and "error" not in r and "refused_lines" not in r
    lines = (r.get("sections") or []) + [
        r[k] for k in ("through_line", "stub", "line") if k in r]
    assert lines
    for line in lines:
        assert "status" not in line and "feasible" not in line
        want = solve_width_for_z0(line["z0_ohm"], su["height_mm"],
                                  su["copper_mm"], su["eps_r"])
        assert line["width_mm"] == pytest.approx(want, rel=1e-3)
    for t in r["geometry"]["traces"]:
        assert t["width"] >= r["floors"]["min_track_width_mm"]
