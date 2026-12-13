"""SR-3497 — a bandpass's coupled sections are solved under the declared solder mask.

Since SR-3305 every single line of a distributed element is solved under a
declared mask; a bandpass's coupled sections were still solved on bare copper
and only re-read. Now, where a mask is declared (or, since SR-3500, published by
the request's ``fab_profile``) and inside the mask model's range:

* the width + gap Newton (``line_models._solve_pair``) meets Z0e / Z0o on the
  MASKED mode impedances, with the bare solve's floors and refusals;
* the section length is a quarter wave on the masked mode permittivities;
* the verification cascade runs on those masked figures.

With no mask nothing moves: the bare solve's record and the committed
bandpass fixture are what they were.
"""
from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path

import pytest
from silkroute.authoring.authoring import distributed_mask
from silkroute.core.analysis import line_models as lm

from kicad_mcp.authoring.distributed_elements import synthesize_distributed_element

BOARD = (1.53, 0.035, 4.5)                    # JLC-2L-1.6's outer layer
JLC = {"thickness_mm": 0.01524, "epsilon_r": 3.8, "over_laminate_mm": 0.03048}
COAT = (0.01524, 3.8, 0.03048)
FLOORS = {"min_width_mm": 0.127, "min_gap_mm": 0.127}
REQ = {"kind": "edge_coupled_bandpass", "frequency_hz": 2.4e9, "order": 3,
       "fractional_bw": 0.10, "family": "chebyshev", "ripple_db": 0.5, "z0_ohm": 50.0,
       "stackup": {"height_mm": 1.53, "eps_r": 4.5, "copper_mm": 0.035}}
FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "phase_7c_openems"


def _under(mask: dict, **extra) -> dict:
    return synthesize_distributed_element({
        **REQ, **extra, "stackup": {
            **REQ["stackup"], "mask_thickness_mm": mask["thickness_mm"],
            "mask_epsilon_r": mask["epsilon_r"],
            **({"mask_over_laminate_mm": mask["over_laminate_mm"]}
               if "over_laminate_mm" in mask else {})}})


# --- the solve -----------------------------------------------------------------

@pytest.mark.parametrize(("z0e", "z0o"), [(70.604, 39.236), (56.641, 44.769)])
def test_the_pair_solve_meets_both_targets_on_the_masked_impedances(z0e, z0o):
    bare = lm.solve_microstrip_pair(z0e, z0o, *BOARD, **FLOORS)
    got = lm.solve_microstrip_pair(z0e, z0o, *BOARD, **FLOORS, mask=JLC)
    assert got["status"] == bare["status"] == "solved"
    w, s = got["width_mm"], got["gap_mm"]
    # the forward figure the issue names: the bare pair times the mask ratio
    odd, even = lm.microstrip_pair(w, s, *BOARD)
    r_odd, r_even = lm.microstrip_pair_mask_ratio(w, s, *BOARD, *COAT)
    assert got["achieved_z0e_ohm"] == pytest.approx(even * r_even, abs=1e-3)
    assert got["achieved_z0o_ohm"] == pytest.approx(odd * r_odd, abs=1e-3)
    assert abs(got["z0e_error_pct"]) < 0.05 and abs(got["z0o_error_pct"]) < 0.05
    eps_odd, eps_even = lm.microstrip_pair_mask_eps_eff(w, s, *BOARD, *COAT)
    assert got["eps_eff_even"] == pytest.approx(eps_even, abs=1e-4)
    assert got["eps_eff_odd"] == pytest.approx(eps_odd, abs=1e-4)
    # the coat lowers both modes (the odd one more), so the masked section is
    # narrower with a wider gap, and both modes are slower
    assert w < bare["width_mm"] and s > bare["gap_mm"]
    assert got["eps_eff_odd"] > bare["eps_eff_odd"]
    assert got["eps_eff_even"] > bare["eps_eff_even"]
    assert got["model"]["basis"] == "masked"
    assert got["model"]["mask_model"] == lm.MASK_MODEL
    assert bare["model"]["basis"] == "bare_copper" and "mask_model" not in bare["model"]
    # the bare-solved copper misses the same targets under the coat
    was = lm.microstrip_pair_masked_modes(bare["width_mm"], bare["gap_mm"], *BOARD, JLC)
    assert was["z0o_masked_ohm"] < z0o * 0.995


def test_no_mask_is_the_solve_it_was():
    plain = lm.solve_microstrip_pair(70.604, 39.236, *BOARD, **FLOORS)
    assert lm.solve_microstrip_pair(70.604, 39.236, *BOARD, **FLOORS, mask=None) == plain
    assert lm.microstrip_pair_model_block() == plain["model"]
    assert (plain["width_mm"], plain["gap_mm"]) == (2.237, 0.444)


def test_the_floors_and_refusals_are_the_bare_solves():
    thin = (0.0994, 0.035, 4.1)
    bare = lm.solve_microstrip_pair(70.604, 39.236, *thin, **FLOORS)
    got = lm.solve_microstrip_pair(70.604, 39.236, *thin, **FLOORS, mask=JLC)
    assert bare["status"] == got["status"] == "below_clearance_floor"
    assert got["feasible"] is False and got["width_mm"] is None and got["gap_mm"] is None
    assert got["required_gap_mm"] < FLOORS["min_gap_mm"]
    # what the board reaches at the floor is the masked reading there
    floor = got["at_gap_floor"]
    odd, even = lm.microstrip_pair(floor["width_mm"], floor["gap_mm"], *thin)
    r_odd, r_even = lm.microstrip_pair_mask_ratio(floor["width_mm"], floor["gap_mm"],
                                                  *thin, *COAT)
    assert floor["z0e_ohm"] == pytest.approx(even * r_even, abs=0.01)
    assert floor["z0o_ohm"] == pytest.approx(odd * r_odd, abs=0.01)
    wide = lm.solve_microstrip_pair(70.604, 39.236, *BOARD, min_width_mm=3.0,
                                    min_gap_mm=0.127, mask=JLC)
    assert wide["status"] == "below_width_floor"
    assert lm.solve_microstrip_pair(40.0, 50.0, *BOARD, **FLOORS,
                                    mask=JLC)["status"] == "unreachable"
    thick = lm.solve_microstrip_pair(70.604, 39.236, *BOARD, **FLOORS,
                                     mask={"thickness_mm": 0.2, "epsilon_r": 3.8})
    assert thick["status"] == "outside_model_range" and thick["feasible"] is False
    assert any("mask/t" in why for why in thick["reasons"])


# --- the bandpass ----------------------------------------------------------------

def test_each_section_is_the_masked_solve_with_its_length_on_the_masked_modes():
    r = _under(JLC)
    assert r["ok"] and r["coupled_sections_basis"] == "masked"
    su = r["stackup"]
    assert distributed_mask.pair_mask(su) == JLC
    for sec in r["sections"]:
        sol = lm.solve_microstrip_pair(sec["z0e_ohm"], sec["z0o_ohm"], *BOARD,
                                       min_width_mm=r["floors"]["min_track_width_mm"],
                                       min_gap_mm=r["floors"]["min_clearance_mm"], mask=JLC)
        assert (sec["width_mm"], sec["gap_mm"]) == (sol["width_mm"], sol["gap_mm"])
        eps_odd, eps_even = lm.microstrip_pair_mask_eps_eff(
            sec["width_mm"], sec["gap_mm"], *BOARD, *COAT)
        root = 0.5 * (math.sqrt(eps_even) + math.sqrt(eps_odd))
        quarter = 299792458e3 / (4 * 2.4e9 * root)
        assert sec["electrical_length_mm"] == pytest.approx(quarter, rel=1e-4)
        # the open end's ΔL is the masked strip's, as an open stub's is (SR-3305)
        ee = lm.microstrip_mask_eps_eff(sec["width_mm"], *BOARD, *COAT)
        u = sec["width_mm"] / BOARD[0]
        dl = 0.412 * BOARD[0] * (ee + 0.3) * (u + 0.264) / ((ee - 0.258) * (u + 0.8))
        assert sec["open_end_correction_mm"] == pytest.approx(dl, abs=1e-4)
        assert sec["length_mm"] == pytest.approx(quarter - dl, abs=2e-4)


def test_what_jlcpcbs_coat_moves_on_the_standard_fixture_geometry():
    """The record of the change: the SR-3157 fixture's request, bare and under
    JLCPCB's published coat (15.24 um over copper, 30.48 um over laminate,
    dk 3.8) — width / gap / copper length of the end and the inner section."""
    bare = synthesize_distributed_element(REQ)
    jlc = synthesize_distributed_element({**REQ, "fab_profile": "jlcpcb_2layer"})
    assert jlc["solder_mask"] == JLC and jlc["solder_mask_basis"]["source"] == "fab_catalog"

    def dims(r: dict) -> list[tuple]:
        return [(s["width_mm"], s["gap_mm"], s["length_mm"]) for s in r["sections"][:2]]
    assert dims(bare) == [(2.237, 0.444, 16.9648), (2.738, 1.668, 16.5684)]
    assert dims(jlc) == [pytest.approx((2.208, 0.473, 16.7391), abs=2e-3),
                         pytest.approx((2.708, 1.702, 16.4356), abs=2e-3)]
    assert jlc["sections"][::-1] == jlc["sections"]            # symmetric filter


def test_the_cascade_is_graded_on_the_masked_figures():
    bare, jlc = synthesize_distributed_element(REQ), _under(JLC)
    for r in (bare, jlc):
        v = r["verification"]
        assert v["eps_eff_basis"] == "dispersive"
        # sized on the static figures of its own basis, so the quasi-static
        # cascade puts each filter's centre where it was asked for
        assert abs(v["quasi_static"]["passband_centre_err_pct"]) < 1.0
        assert 0.09 < v["quasi_static"]["achieved_fractional_bw_3db"] < 0.13
    # the dispersion law starts from each section's MASKED static value
    for sec, at_f0 in zip(jlc["sections"], jlc["verification"]["dispersion"]["sections"],
                          strict=True):
        assert at_f0["eps_eff_even_at_f0"] > sec["eps_eff_even"]
        assert at_f0["eps_eff_odd_at_f0"] > sec["eps_eff_odd"]
    assert any("solder mask" in item
               for item in jlc["verification"]["dispersion"]["not_modelled"])
    assert any("fitted to a line without a mask" in w for w in jlc["warnings"])


def test_a_mask_outside_the_model_leaves_the_sections_bare_and_says_so():
    bare = synthesize_distributed_element(REQ)
    r = _under({"thickness_mm": 0.2, "epsilon_r": 3.8})
    assert r["impedance_basis"] == "bare_copper" and r["mask_status"] == "outside_model_range"
    assert "coupled_sections_basis" not in r
    assert r["coupled_line_model"]["basis"] == "bare_copper"
    assert distributed_mask.pair_mask(r["stackup"]) is None
    for b, m in zip(bare["sections"], r["sections"], strict=True):
        assert {k: v for k, v in m.items() if "mask" not in k} == b
        assert m["z0e_masked_ohm"] is None and m["mask_status"] == "outside_model_range"


# --- what does not move -----------------------------------------------------------

def test_the_committed_fixture_declares_no_mask_and_is_what_it_was():
    """``make_edge_coupled_bandpass.py`` passes no ``fab_profile`` and no mask:
    its sections are the bare solve's, byte for byte in the committed record."""
    expected = json.loads((FIXTURE / "expected_edge_coupled_bandpass.json").read_text())
    r = synthesize_distributed_element(REQ)
    assert r["impedance_basis"] == "bare_copper" and "coupled_sections_basis" not in r
    assert "solder_mask" not in r["stackup"]
    assert expected["inputs"] == {k: v for k, v in REQ.items() if k != "kind"}
    for sec, was in zip(r["sections"], expected["synthesized"]["sections"], strict=True):
        assert {k: sec[k] for k in was} == was
    assert {k: v for k, v in r["verification"].items()
            if k in ("passband_centre_hz", "achieved_fractional_bw_3db")} == {
        k: expected["analytic_verification"][k]
        for k in ("passband_centre_hz", "achieved_fractional_bw_3db")}
    assert "Mask" not in (FIXTURE / "edge_coupled_bandpass.kicad_pcb").read_text()


def test_the_tool_description_says_it_and_fits():
    from kicad_mcp import server
    tool = {t.name: t for t in asyncio.run(server.mcp.list_tools())}[
        "synthesize_distributed_element"]
    text = " ".join(tool.description.split())
    assert len(tool.description) <= 2000
    assert "Lines and coupled sections are solved under it" in text
    assert "only re-read" not in text
