"""SR-3119 — the edge-coupled bandpass sizes each section's width AND gap for its
Z0e / Z0o on the SR-3037 coupled-microstrip model, or refuses.

It used to take the width from ``sqrt(Z0e Z0o)`` on a single line and the gap
from the IPC-2141A coupling exponential ``k = 0.48 exp(-0.96 s/h)``. Re-read in
the 2-D finite-difference oracle, the sections that drew missed their even-mode
impedance by up to 17 % and their odd-mode by up to 24 %
(:func:`test_the_exponential_this_replaced_misses_in_the_oracle`).

**Pass rule (fixed before any result).** For each coupled section the synthesis
emits, on a 1.6 mm 2-layer board and on every catalog 4-layer outer layer, for a
3rd-order 0.5 dB Chebyshev at 2.4 GHz with 5 %, 10 % and 20 % bandwidth: Z0e and
Z0o of the emitted width / gap, re-read through ``tests/_fd_line_oracle.py``, are
each within 3 % of what the filter design requires, or the section is a
structured refusal; every emitted width is at or above the track floor and every
gap at or above the clearance floor.

The oracle shares no code with the model (a volume mesh and scipy's sparse
solver against a boundary-element solve). Its ``mode="even"`` option is new with
this issue: the same mesh with the centre plane left as a symmetry plane.

SR-3497: a section solved under a solder mask (a declared one, or since SR-3500 the
published coat of the request's ``fab_profile``) is re-read in the oracle UNDER
that coat — the same rule and the same 3 %, on the figure the section was
solved for.
"""
from __future__ import annotations

import asyncio
import json
import math

import pytest

pytest.importorskip("scipy", reason="the oracle is a sparse finite-difference solve")

from kicad_mcp.analysis.impedance import microstrip_z0, solve_width_for_z0
from kicad_mcp.authoring import coupled_line_synthesis as cls
from kicad_mcp.authoring.board_spec_fabs import get_fab_profile
from kicad_mcp.authoring.distributed_elements import (
    emit_microstrip_board,
    synthesize_distributed_element,
)
from kicad_mcp.authoring.fab_stackup_catalog import load_catalog
from tests._fd_line_oracle import fd_z0

TOLERANCE_PCT = 3.0
REFUSALS = {"below_clearance_floor", "below_width_floor", "outside_model_range",
            "unreachable"}

#: catalog stackup -> the fab profile whose floors a board on it has to clear.
_PROFILE = {"JLC": {2: "jlcpcb_2layer", 4: "jlcpcb_4layer"},
            "OSH": {2: "oshpark_2layer", 4: "oshpark_4layer"}}
BOARDS = sorted(n for n, e in load_catalog().items() if e.layers in (2, 4))
BANDWIDTHS = (0.05, 0.1, 0.2)


def _outer(name: str) -> dict:
    """F.Cu over its first dielectric, as the synthesis' ``stackup``."""
    copper, dielectric = load_catalog()[name].to_layers()[:2]
    return {"height_mm": dielectric.thickness_mm, "eps_r": dielectric.epsilon_r,
            "copper_mm": copper.thickness_mm}


def _profile(name: str) -> str:
    return _PROFILE[name[:3]][load_catalog()[name].layers]


def _bandpass(su: dict, fbw: float, **kw) -> dict:
    return synthesize_distributed_element({
        "kind": "edge_coupled_bandpass", "frequency_hz": 2.4e9, "order": 3,
        "fractional_bw": fbw, "family": "chebyshev", "ripple_db": 0.5,
        "stackup": su, **kw})


def _oracle(width: float, gap: float, su: dict, er: float | None = None,
            mask: dict | None = None) -> tuple[float, float]:
    """``(Z0e, Z0o)`` of the pair in the finite-difference solver; under
    ``mask`` (a result's ``solder_mask``) when the section was solved there."""
    args = ("microstrip", width, su["height_mm"], su["copper_mm"],
            su["eps_r"] if er is None else er)
    coat = {} if mask is None else {
        "mask": (mask["thickness_mm"], mask["epsilon_r"]),
        "mask_base": mask.get("over_laminate_mm")}
    return (fd_z0(*args, gap=gap, mode="even", **coat),
            fd_z0(*args, gap=gap, **coat))


def _solved_under(r: dict) -> dict | None:
    """The mask the sections of ``r`` were solved under (SR-3497), else None."""
    return r["solder_mask"] if r.get("coupled_sections_basis") == "masked" else None


def _pct(got: float, want: float) -> float:
    return 100.0 * (got / want - 1.0)


# --- the pass rule -------------------------------------------------------------

def test_the_boards_are_the_2_layer_and_every_catalog_4_layer():
    assert "JLC-2L-1.6" in BOARDS
    four = [n for n in BOARDS if load_catalog()[n].layers == 4]
    assert len(four) >= 5 and "OSHPark-4L-FR408HR" in four


@pytest.mark.parametrize("fbw", BANDWIDTHS)
@pytest.mark.parametrize("board", BOARDS)
def test_every_emitted_section_reads_its_z0e_and_z0o_in_the_oracle(board, fbw):
    su = _outer(board)
    profile = get_fab_profile(_profile(board))
    r = _bandpass(su, fbw, fab_profile=profile.key)
    assert r["floors"]["min_clearance_mm"] == profile.min_clearance_mm
    assert r["floors"]["min_track_width_mm"] == profile.min_track_width_mm
    mask = _solved_under(r)
    assert (mask is not None) is (r["impedance_basis"] == "masked")
    seen = {}
    for sec in r["sections"]:
        if not sec["feasible"]:
            assert sec["status"] in REFUSALS and sec["reason"]
            assert sec["width_mm"] is None and sec["gap_mm"] is None
            continue
        assert sec["status"] == "solved"
        w, s = sec["width_mm"], sec["gap_mm"]
        assert w >= profile.min_track_width_mm and s >= profile.min_clearance_mm
        if (w, s) not in seen:
            seen[w, s] = _oracle(w, s, su, mask=mask)
        z0e, z0o = seen[w, s]
        assert abs(_pct(z0e, sec["z0e_ohm"])) < TOLERANCE_PCT, (board, fbw, sec, z0e)
        assert abs(_pct(z0o, sec["z0o_ohm"])) < TOLERANCE_PCT, (board, fbw, sec, z0o)
    refused = [i + 1 for i, sec in enumerate(r["sections"]) if not sec["feasible"]]
    assert r["ok"] is (not refused)
    if refused:
        assert r["refused_sections"] == refused
        assert r["error"] in REFUSALS and r["reason"]
        assert r["geometry"] is None and r["verification"] is None
    else:
        for t in r["geometry"]["traces"]:
            assert t["width"] >= profile.min_track_width_mm


def test_the_rule_is_not_met_by_refusing_everything():
    """The 2-layer boards draw all three filters; a thin 4-layer prepreg draws
    none (its end sections want gaps under the 0.127 mm floor)."""
    for board in ("JLC-2L-1.6", "OSHPark-2L"):
        for fbw in BANDWIDTHS:
            assert _bandpass(_outer(board), fbw, fab_profile=_profile(board))["ok"]
    thin = _bandpass(_outer("JLC04161H-3313"), 0.05, fab_profile="jlcpcb_4layer")
    assert thin["ok"] is False and thin["error"] == "below_clearance_floor"
    assert thin["refused_sections"] == [1, 4]


def test_the_exponential_this_replaced_misses_in_the_oracle():
    """What ``main`` drew for the 10 % filter's end section on the 2-layer
    board, by its own two formulas, against what the section needs — so the
    oracle is shown to see the defect, not only the fix."""
    su = _outer("JLC-2L-1.6")
    # bare copper, stated: both formulas were bare, and so is this comparison
    sec = _bandpass({**su, "solder_mask": False}, 0.1,
                    fab_profile="jlcpcb_2layer")["sections"][0]
    z0e, z0o = sec["z0e_ohm"], sec["z0o_ohm"]
    k = (z0e - z0o) / (z0e + z0o)
    old_gap = -su["height_mm"] / 0.96 * math.log(k / 0.48)
    old_width = solve_width_for_z0(math.sqrt(z0e * z0o), su["height_mm"],
                                   su["copper_mm"], su["eps_r"])
    assert (old_width, old_gap) == pytest.approx((2.5946, 0.8275), abs=2e-3)
    was_e, was_o = _oracle(old_width, old_gap, su)
    assert _pct(was_e, z0e) < -10.0                 # -12.6 %
    assert _pct(was_o, z0o) > 3.0                   # +4.8 %
    now_e, now_o = _oracle(sec["width_mm"], sec["gap_mm"], su)
    assert abs(_pct(now_e, z0e)) < 1.0 and abs(_pct(now_o, z0o)) < 1.0
    assert sec["gap_mm"] == pytest.approx(0.444, abs=0.003)


# --- the pieces ----------------------------------------------------------------

def test_the_oracles_even_mode_brackets_the_single_line_with_the_odd():
    su = _outer("JLC04161H-7628")
    w = 0.3
    single = fd_z0("microstrip", w, su["height_mm"], su["copper_mm"], su["eps_r"])
    tight_e, tight_o = _oracle(w, 0.1, su)
    wide_e, wide_o = _oracle(w, 2.0, su)
    assert tight_o < wide_o < single < wide_e < tight_e
    assert wide_e == pytest.approx(single, rel=0.01)
    assert wide_o == pytest.approx(single, rel=0.01)
    with pytest.raises(ValueError, match="mode"):
        fd_z0("microstrip", w, 0.2, 0.035, 4.4, gap=0.1, mode="common")


@pytest.mark.parametrize(("board", "width", "gap"), [
    ("JLC-2L-1.6", 2.237, 0.444), ("JLC-2L-1.6", 2.811, 3.14),
    ("JLC04161H-7628", 0.326, 0.136), ("JLC04161H-3313", 0.168, 0.149),
    ("OSHPark-4L-FR408HR", 0.389, 0.266)])
def test_each_modes_permittivity_agrees_with_the_oracle(board, width, gap):
    """The section's length is a quarter wave at the mean of the two modes'
    velocities, so both permittivities are held too: eps_eff = (Z_air / Z)^2
    in the model and in the oracle."""
    su = _outer(board)
    got = cls.pair_modes(width, gap, su["height_mm"], su["copper_mm"], su["eps_r"])
    z0e, z0o = _oracle(width, gap, su)
    air_e, air_o = _oracle(width, gap, su, er=1.0)
    assert got["eps_eff_even"] == pytest.approx((air_e / z0e) ** 2, rel=0.02)
    assert got["eps_eff_odd"] == pytest.approx((air_o / z0o) ** 2, rel=0.02)
    assert got["eps_eff_even"] > got["eps_eff_odd"]
    assert got["z0e_ohm"] == pytest.approx(z0e, rel=0.025)
    assert got["z0o_ohm"] == pytest.approx(z0o, rel=0.025)


def test_a_wide_gap_is_two_single_lines():
    h, t, er = 1.53, 0.035, 4.5
    single = microstrip_z0(2.8, h, t, er)
    r = cls.solve_pair(single * 1.002, single * 0.998, h, t, er,
                       min_width_mm=0.15, min_gap_mm=0.15)
    assert r["status"] == "solved"
    assert r["width_mm"] == pytest.approx(2.8, abs=0.02) and r["gap_mm"] > 5 * h


def test_the_solve_repeats_and_reports_what_it_reached():
    args = (70.6, 39.24, 1.53, 0.035, 4.5)
    a = cls.solve_pair(*args, min_width_mm=0.127, min_gap_mm=0.127)
    b = cls.solve_pair(*args, min_width_mm=0.127, min_gap_mm=0.127)
    assert a == b
    assert abs(a["z0e_error_pct"]) < 0.2 and abs(a["z0o_error_pct"]) < 0.2
    assert a["achieved_z0e_ohm"] == pytest.approx(70.6, rel=2e-3)
    assert a["model"]["basis"] == "bare_copper"
    assert a["model"]["name"] == cls.MODEL


# --- refusals ------------------------------------------------------------------

def test_a_gap_under_the_clearance_floor_is_refused_with_what_the_floor_reaches():
    r = cls.solve_pair(70.6, 39.24, 0.2, 0.035, 4.4, min_width_mm=0.15, min_gap_mm=0.15)
    assert r["feasible"] is False and r["status"] == "below_clearance_floor"
    assert r["width_mm"] is None and r["gap_mm"] is None
    assert r["required_gap_mm"] == pytest.approx(0.085, abs=0.004)
    floor = r["at_gap_floor"]
    assert floor["gap_mm"] == 0.15
    assert floor["coupling_k"] < (70.6 - 39.24) / (70.6 + 39.24)
    assert "0.15 mm clearance floor" in r["reason"]
    # The same section with a floor it clears is drawn at the required gap.
    ok = cls.solve_pair(70.6, 39.24, 0.2, 0.035, 4.4, min_width_mm=0.15, min_gap_mm=0.08)
    assert ok["status"] == "solved" and ok["gap_mm"] == r["required_gap_mm"]


def test_a_width_under_the_track_floor_is_refused():
    r = cls.solve_pair(110.0, 85.0, 0.1, 0.035, 4.1, min_width_mm=0.15, min_gap_mm=0.02)
    assert r["status"] == "below_width_floor" and r["width_mm"] is None
    assert r["required_width_mm"] < 0.15 <= r["width_floor_mm"]
    assert "track floor" in r["reason"]


@pytest.mark.parametrize(("kw", "word"), [
    ({"eps_r": 11.5}, "eps_r"),                     # laminate beyond the model
    ({"height_mm": 0.03}, "t/h"),                   # copper thicker than the dielectric
])
def test_a_board_outside_the_models_range_is_refused(kw, word):
    geo = {"height_mm": 1.53, "thickness_mm": 0.035, "eps_r": 4.5, **kw}
    r = cls.solve_pair(70.6, 39.24, **geo, min_width_mm=0.01, min_gap_mm=0.01)
    assert r["status"] == "outside_model_range" and r["width_mm"] is None
    assert any(word in reason for reason in r["reasons"])


def test_a_section_the_solve_lands_outside_the_range_is_refused():
    """Wide traces, a hair of a gap: s/w under the 0.1 the pair model was
    validated to. The floors would let it through; the range does not."""
    r = cls.solve_pair(40.0, 14.0, 1.53, 0.035, 4.5, min_width_mm=0.1, min_gap_mm=0.01)
    assert r["status"] == "outside_model_range", r
    assert any("s/w" in reason or "s/h" in reason for reason in r["reasons"])
    assert r["width_mm"] is None and r["required_width_mm"] > 0


def test_impedances_no_pair_has_are_refused():
    r = cls.solve_pair(40.0, 60.0, 1.53, 0.035, 4.5, min_width_mm=0.1, min_gap_mm=0.1)
    assert r["status"] == "unreachable" and r["feasible"] is False


def test_a_refused_bandpass_draws_no_copper(tmp_path):
    r = _bandpass({"height_mm": 0.2, "eps_r": 4.4}, 0.1)
    assert r["ok"] is False and r["error"] == "below_clearance_floor"
    assert r["floors"]["min_clearance_mm_source"] == "fab profile generic_2layer"
    assert r["geometry"] is None and r["refused_sections"] == [1, 4]
    assert r["sections"][1]["status"] == "solved"   # the inner ones would fit
    assert "Reduce fractional_bw" in r["reason"]
    with pytest.raises(ValueError, match="refused"):
        emit_microstrip_board(r, tmp_path / "x.kicad_pcb")
    # Named floors win over the profile's.
    r = _bandpass({"height_mm": 0.2, "eps_r": 4.4}, 0.1, min_clearance_mm=0.08)
    assert r["ok"] is True and r["floors"]["min_clearance_mm_source"] == "request"


def test_the_feed_is_the_widest_trace_so_the_sections_floor_covers_it():
    r = _bandpass({"height_mm": 1.53, "eps_r": 4.5}, 0.05, min_track_width_mm=2.6)
    assert r["ok"] is False and r["error"] == "below_width_floor"
    assert r["refused_sections"] == [1, 4]
    r = _bandpass({"height_mm": 1.53, "eps_r": 4.5}, 0.05)
    feed = next(t for t in r["geometry"]["traces"] if t["role"] == "feed_in")
    assert feed["width"] > max(s["width_mm"] for s in r["sections"])


def test_bad_floors_and_profiles_are_rejected():
    su = {"height_mm": 1.53, "eps_r": 4.5}
    with pytest.raises(ValueError, match="min_clearance_mm"):
        _bandpass(su, 0.1, min_clearance_mm=0)
    with pytest.raises(ValueError, match="fab_profile"):
        _bandpass(su, 0.1, fab_profile="nobody")


# --- the copper ----------------------------------------------------------------

def test_every_drawn_gap_and_width_is_the_sections_own():
    """Each resonator is two halves on one centreline, each at its section's
    width. One trace at the first half's width over both (as it was drawn)
    narrowed the next section's gap wherever the widths differ.

    A section runs from its LOWER strip's start to its UPPER strip's end —
    the two open ends. The other two ends are where a piece carries on into
    the next strip, and that width step is set back from the junction by a
    gap (SR-3343, held in ``test_distributed_drc_3330.py``)."""
    r = _bandpass(_outer("JLC-2L-1.6"), 0.2, fab_profile="jlcpcb_2layer")
    assert r["ok"] is True
    by_role = {t["role"]: t for t in r["geometry"]["traces"]}
    widths = {s["width_mm"] for s in r["sections"]}
    assert len(widths) == 2                         # end and inner sections differ
    x = None
    for i, sec in enumerate(r["sections"], start=1):
        up, low = by_role[f"strip_{i}_upper"], by_role[f"strip_{i}_lower"]
        assert up["width"] == low["width"] == sec["width_mm"]
        gap = abs(up["start"][1] - low["start"][1]) - sec["width_mm"]
        assert gap == pytest.approx(sec["gap_mm"], abs=1e-6)
        assert up["end"][0] - low["start"][0] == pytest.approx(sec["length_mm"], abs=1e-3)
        assert abs(up["start"][0] - low["start"][0]) in (0.0, pytest.approx(
            r["sections"][max(i - 2, 0)]["gap_mm"], abs=1e-4), pytest.approx(
            sec["gap_mm"], abs=1e-4))               # the step's set-back
        if x is not None:                           # abuts the previous section,
            assert low["start"][0] == pytest.approx(x, abs=1e-6)
            prev = by_role[f"strip_{i - 1}_lower"]  # on its lower strip's line
            assert up["start"][1] == prev["start"][1]
        x = up["end"][0]
    assert not [role for role in by_role if role.startswith("resonator")]


def test_the_response_is_graded_on_the_emitted_sections():
    r = _bandpass(_outer("JLC-2L-1.6"), 0.1, fab_profile="jlcpcb_2layer")
    # quasi-static: the basis the sections are sized on; the top-level
    # figures are dispersive since SR-3393 and their centre is lower
    v = r["verification"]["quasi_static"]
    assert abs(v["passband_centre_err_pct"]) < 1.0
    assert 0.09 < v["achieved_fractional_bw_3db"] < 0.13
    assert v["il_db_at_f0"] < 0.6 and v["min_il_db"] < 0.05
    for sec in r["sections"]:
        # a quarter wave at the mean of the two modes' velocities; the drawn
        # copper is that less the open end's ΔL (SR-3157)
        root = 0.5 * (math.sqrt(sec["eps_eff_even"]) + math.sqrt(sec["eps_eff_odd"]))
        quarter = 299792458e3 / (4 * 2.4e9 * root)
        assert sec["electrical_length_mm"] == pytest.approx(quarter, rel=1e-4)
        assert sec["length_mm"] == pytest.approx(
            quarter - sec["open_end_correction_mm"], abs=2e-4)
    assert any("not verified by a field solve" in w for w in r["warnings"])
    assert not any("width-blind" in w or "IPC-2141A" in w for w in r["warnings"])


# --- solder mask ---------------------------------------------------------------

_JLC_MASK = {"mask_thickness_mm": 0.01524, "mask_epsilon_r": 3.8,
             "mask_over_laminate_mm": 0.03048}


def test_a_declared_mask_is_named_and_solved_for():
    """The COUPLED SECTIONS are solved under a declared mask (SR-3497), as the
    feed lines are since SR-3305: ``coupled_sections_basis`` says so, and the
    copper is not the bare-copper copper."""
    # SR-3500: under a named fab's profile the mask is that fab's published
    # coat by default, so bare copper is now something the request states.
    bare = _bandpass({**_outer("JLC-2L-1.6"), "solder_mask": False}, 0.1,
                     fab_profile="jlcpcb_2layer")
    masked = _bandpass({**_outer("JLC-2L-1.6"), **_JLC_MASK}, 0.1,
                       fab_profile="jlcpcb_2layer")
    default = _bandpass(_outer("JLC-2L-1.6"), 0.1, fab_profile="jlcpcb_2layer")
    assert {k: v for k, v in default.items() if k != "solder_mask_basis"} == {
        k: v for k, v in masked.items() if k != "solder_mask_basis"}
    assert default["solder_mask_basis"]["source"] == "fab_catalog"
    assert masked["solder_mask_basis"]["source"] == "caller"
    assert bare["impedance_basis"] == "bare_copper"
    assert masked["impedance_basis"] == "masked"
    assert masked["coupled_sections_basis"] == "masked"
    assert "coupled_sections_basis" not in bare
    assert "solder_mask" not in bare and "solder_mask" not in bare["stackup"]
    assert masked["solder_mask"] == {"thickness_mm": 0.01524, "epsilon_r": 3.8,
                                     "over_laminate_mm": 0.03048}
    assert bare["coupled_line_model"]["basis"] == "bare_copper"
    assert masked["coupled_line_model"]["basis"] == "masked"
    assert any("solved under the declared solder mask" in w for w in masked["warnings"])
    assert not any("bare copper" in w for w in masked["warnings"])
    assert not any("solder mask" in w for w in bare["warnings"])
    for b, m in zip(bare["sections"], masked["sections"], strict=True):
        assert "z0e_masked_ohm" not in b
        # each section meets ITS targets under the coat, as the bare one does bare …
        for sec in (b, m):
            assert sec["achieved_z0e_ohm"] == pytest.approx(sec["z0e_ohm"], rel=5e-4)
            assert sec["achieved_z0o_ohm"] == pytest.approx(sec["z0o_ohm"], rel=5e-4)
        assert (m["z0e_masked_ohm"], m["z0o_masked_ohm"]) == (
            m["achieved_z0e_ohm"], m["achieved_z0o_ohm"])
        # … on narrower strips, a wider gap and a shorter section: the coat
        # adds capacitance (most of all across the gap) and slows both modes.
        assert m["width_mm"] < b["width_mm"] and m["gap_mm"] > b["gap_mm"]
        assert m["length_mm"] < b["length_mm"]
        assert m["eps_eff_odd"] > b["eps_eff_odd"] and m["eps_eff_even"] > b["eps_eff_even"]
        # the bare-copper copper under the coat read both modes low, the odd
        # one by more (what this replaced)
        was = cls.masked_modes(b["width_mm"], b["gap_mm"], 1.53, 0.035, 4.5,
                               masked["solder_mask"])
        drop_e = 1.0 - was["z0e_masked_ohm"] / b["achieved_z0e_ohm"]
        drop_o = 1.0 - was["z0o_masked_ohm"] / b["achieved_z0o_ohm"]
        assert 0.0 < drop_e < drop_o < 0.08


def test_the_masked_solve_agrees_with_the_oracle():
    """The section solved under the coat reads its two TARGETS in the
    finite-difference oracle under that coat."""
    su = _outer("JLC-2L-1.6")
    sec = _bandpass({**su, **_JLC_MASK}, 0.1, fab_profile="jlcpcb_2layer")["sections"][0]
    args = ("microstrip", sec["width_mm"], su["height_mm"], su["copper_mm"], su["eps_r"])
    coat = {"gap": sec["gap_mm"], "mask": (0.01524, 3.8), "mask_base": 0.03048}
    assert sec["z0o_masked_ohm"] == pytest.approx(fd_z0(*args, **coat), rel=0.03)
    assert sec["z0e_masked_ohm"] == pytest.approx(fd_z0(*args, **coat, mode="even"),
                                                  rel=0.03)
    assert sec["z0o_ohm"] == pytest.approx(fd_z0(*args, **coat), rel=0.03)
    assert sec["z0e_ohm"] == pytest.approx(fd_z0(*args, **coat, mode="even"), rel=0.03)


def test_a_mask_outside_the_mask_models_range_is_said_not_guessed():
    su = {**_outer("JLC-2L-1.6"), "mask_thickness_mm": 0.2, "mask_epsilon_r": 3.8}
    sec = _bandpass(su, 0.1, fab_profile="jlcpcb_2layer")["sections"][0]
    assert sec["z0e_masked_ohm"] is None and sec["z0o_masked_ohm"] is None
    assert sec["mask_status"] == "outside_model_range" and "mask/t" in sec["mask_reason"]
    assert sec["status"] == "solved"                # the bare-copper section stands
    bare = _bandpass({**_outer("JLC-2L-1.6"), "solder_mask": False}, 0.1,
                     fab_profile="jlcpcb_2layer")["sections"][0]
    assert (sec["width_mm"], sec["gap_mm"], sec["length_mm"]) == (
        bare["width_mm"], bare["gap_mm"], bare["length_mm"])


def test_the_other_structures_say_the_same_about_a_mask():
    r = synthesize_distributed_element({
        "kind": "open_stub_notch", "frequency_hz": 2.4e9,
        "stackup": {"height_mm": 0.2, "eps_r": 4.4, **_JLC_MASK}})
    # SR-3305: a structure of single lines is solved under the declared mask
    assert r["impedance_basis"] == r["solved_for"] == "masked" and r["solder_mask"]
    assert not any("solder mask" in w for w in r["warnings"])
    with pytest.raises(ValueError, match="mask"):
        synthesize_distributed_element({
            "kind": "open_stub_notch", "frequency_hz": 2.4e9,
            "stackup": {"height_mm": 0.2, "eps_r": 4.4, "mask_thickness_mm": -1,
                        "mask_epsilon_r": 3.8}})


# --- the MCP seam --------------------------------------------------------------

def test_the_tool_returns_the_refusal_and_its_description_says_so():
    from kicad_mcp import server
    tool = {t.name: t for t in asyncio.run(server.mcp.list_tools())}[
        "synthesize_distributed_element"]
    assert len(tool.description) <= 2000            # the client cuts at 2048 (SR-2196)
    for word in ("below_clearance_floor", "BARE COPPER", "min_clearance_mm",
                 "not\n    verified by a field solve"):
        assert " ".join(word.split()) in " ".join(tool.description.split())
    assert "IPC coupling exponential" not in tool.description
    refused = server.synthesize_distributed_element({
        "kind": "edge_coupled_bandpass", "frequency_hz": 2.4e9, "order": 3,
        "fractional_bw": 0.2, "stackup": {"height_mm": 0.0994, "eps_r": 4.1},
        "fab_profile": "jlcpcb_4layer"})
    assert refused["ok"] is False and refused["refused_sections"] == [1, 2, 3, 4]
    drawn = server.synthesize_distributed_element({
        "kind": "edge_coupled_bandpass", "frequency_hz": 2.4e9, "order": 3,
        "fractional_bw": 0.2, "stackup": {"height_mm": 1.53, "eps_r": 4.5},
        "fab_profile": "jlcpcb_2layer"})
    assert drawn["ok"] is True and drawn["geometry"]["traces"]
    for result in (refused, drawn):
        assert json.loads(json.dumps(result)) == result
