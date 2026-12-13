"""SR-3304 — a grounded coplanar trace under a declared solder mask.

Before: ``coplanar_gaps`` switched a net to the grounded-coplanar closed form,
which has no mask term, so on a board whose stackup declares a mask the net was
reported ``impedance_basis: "bare_copper"``.

Measured first, with ``tests/_fd_line_oracle.py`` extended by ``coplanar=``
(grounded copper beside the trace, under the same conformal coat). On the nine
distinct catalog outer layers, 0.09-3 mm wide, slots from the fab's clearance
floor to 4 h:

* the catalog masks lower Z0 by 0.5-12.6 % and raise eps_eff by 1.1-31 %; the
  10-40 um x dk 3.3-4.2 sweep by 0.3-20 % and 0.5-56 %. At the clearance floor
  that is 1.5-2.4 times the effect on a microstrip of the same width on the
  multilayer prepregs and 2.5-4.6 times on the 2-layer boards; with slots of
  2 h or more it is the microstrip's;
* the bare closed form of the time was itself -16..+30 % (Z0) and -70..+11 %
  (eps_eff) from the bare oracle — so the masked figure is read from the
  boundary-element solve of the coated section, not as a ratio on that form.
  (SR-3331 moved the bare figure to the same solve:
  ``test_coplanar_bare_3331.py``.)

The pass rule, fixed in the brief before any result was seen: masked Z0 and
masked eps_eff within 3 % of the oracle over the swept grid. This file holds
it on each catalog outer layer with its fab's own mask (the mask sweep and the
corner boards are in ``test_coplanar_mask_sweep_3304.py`` and
``test_coplanar_mask_corners_3304.py``), and holds the readers.

Cost: about 17 s on one core (about 150 oracle solves; the readers are
milliseconds).
"""
from __future__ import annotations

import asyncio

import pytest
from silkroute.core.analysis import coplanar_mask as cm
from silkroute.core.analysis.tline import coplanar_mask_out_of_range, coplanar_reading

from kicad_mcp.analysis.ibis_link import line_from_board
from kicad_mcp.analysis.impedance import (
    BASIS_BARE,
    BASIS_MASKED,
    SolderMask,
    _z0_for,
    analyze_impedance,
    analyze_length_match,
    coplanar_eps_eff,
    coplanar_z0,
    delay_reading,
    impedance_basis,
    layer_geometry,
    line_reading,
    parse_stackup,
    propagation_delay_ps_per_mm,
    solve_coplanar_width_for_z0,
    stack_layers,
)
from kicad_mcp.authoring.fab_stackup_catalog import load_catalog
from tests._fd_line_oracle import fd_line
from tests.test_mask_openings_3150 import W, _board, _net, _rect, _seg

Z_TOL = cm.ACCURACY_PCT["z0"] / 100
E_TOL = cm.ACCURACY_PCT["eps_eff"] / 100


def _outer(name: str, mask: SolderMask | None = None) -> dict:
    entry = load_catalog()[name]
    return layer_geometry(stack_layers(entry.to_layers(), mask or entry.mask()), "F.Cu")


def _distinct() -> list[str]:
    """One catalog entry per distinct outer-layer cross-section (9 of them)."""
    seen: dict[tuple, str] = {}
    for name in sorted(load_catalog()):
        geo = _outer(name)
        seen.setdefault((geo["height_mm"], geo["copper_thickness_mm"], geo["eps_r"],
                         str(geo["mask"])), name)
    return sorted(seen.values())


DISTINCT = _distinct()


def floor_mm(name: str, geo: dict) -> float:
    """The fab's copper-clearance floor for that board (``board_spec_fabs``)."""
    two_layer = geo["height_mm"] > 1.0
    if name.startswith("OSH"):
        return 0.1524 if two_layer else 0.127
    return 0.127 if two_layer else 0.09


def oracle(geo: dict, w: float, s: float, mask: SolderMask | None, n: int = 6):
    kw = {} if mask is None else {"mask": (mask.thickness_mm, mask.eps_r),
                                  "mask_base": mask.over_laminate_mm}
    return fd_line("microstrip", w, geo["height_mm"], geo["copper_thickness_mm"],
                   geo["eps_r"], coplanar=s, n=n, **kw)


def solve(geo: dict, w: float, s: float, mask: SolderMask):
    return cm.coplanar_masked(w, s, geo["height_mm"], geo["copper_thickness_mm"],
                              geo["eps_r"], mask.thickness_mm, mask.eps_r,
                              mask.over_laminate_mm)


# --- the oracle ------------------------------------------------------------------

def test_the_oracle_without_coplanar_copper_is_the_committed_oracle():
    """``coplanar=None`` is the mesh of before (the committed pins of
    ``test_solder_mask_3120.py`` are unchanged), and copper 30 h away is the
    microstrip again."""
    args = ("microstrip", 0.15, 0.0994, 0.035, 4.1)
    assert fd_line(*args) == fd_line(*args, coplanar=None)
    assert fd_line("microstrip", 0.09, 0.0764, 0.035, 3.91)[0] == pytest.approx(
        60.129214, abs=1e-5)
    far = fd_line(*args, coplanar=3.0)
    assert far[0] == pytest.approx(fd_line(*args)[0], rel=2e-3)
    assert far[1] == pytest.approx(fd_line(*args)[1], rel=2e-3)
    near = fd_line(*args, coplanar=0.1)
    assert near[0] < 0.93 * far[0] and near[1] < far[1]     # 48.7 against 53.7 ohm


def test_the_oracle_takes_coplanar_copper_beside_one_surface_trace_only():
    with pytest.raises(ValueError, match="one surface trace"):
        fd_line("microstrip", 0.15, 0.1, 0.035, 4.1, gap=0.1, coplanar=0.1)
    with pytest.raises(ValueError, match="one surface trace"):
        fd_line("stripline", 0.15, 0.1, 0.035, 4.1, 0.1, 4.1, coplanar=0.1)


def test_a_coat_of_air_in_the_oracle_is_the_bare_line_and_a_filled_slot_is_continuous():
    args = ("microstrip", 0.15, 0.0994, 0.035, 4.1)
    bare = fd_line(*args, coplanar=0.1)[0]
    assert fd_line(*args, coplanar=0.1, mask=(0.02, 1.0))[0] == pytest.approx(bare, rel=5e-3)
    # the slot fills at 2 x the coat: no step in the figure across it
    below = fd_line(*args, coplanar=0.0795, mask=(0.04, 3.8))[0]
    above = fd_line(*args, coplanar=0.0805, mask=(0.04, 3.8))[0]
    assert below == pytest.approx(above, rel=0.01) and below < above


def test_the_oracle_and_the_solve_close_on_each_other_as_the_oracle_refines():
    """Two independent methods: the finite-difference oracle moves TOWARD the
    boundary-element figure when its cells are halved (measured: +0.82 % ->
    +0.43 % and +0.80 % -> +0.50 %)."""
    for name, w, s in (("JLC04161H-3313", 0.09, 0.09), ("JLC-2L-1.6", 0.09, 0.127)):
        geo = _outer(name)
        mask = load_catalog()[name].mask()
        got = solve(geo, w, s, mask)[0]
        coarse, fine = oracle(geo, w, s, mask)[0], oracle(geo, w, s, mask, n=12)[0]
        assert 0.0 < got / fine - 1 < got / coarse - 1 < 0.01


# --- the measurement: how large the mask is on this line -------------------------

def test_the_mask_moves_a_coplanar_line_more_than_a_microstrip_of_the_same_width():
    """In the oracle alone. JLC 7628, 0.09 mm trace, 0.09 mm slots, the fab's
    mask: Z0 -11.9 %, eps_eff +29 %; the same trace as a microstrip: -6.5 %
    (1.8 x). JLC 2-layer, 1.2 mm trace, 0.127 mm slots: -5.4 % against -1.2 %."""
    geo = _outer("JLC04161H-7628")
    mask = load_catalog()["JLC04161H-7628"].mask()
    (zm, em), (zb, eb) = oracle(geo, 0.09, 0.09, mask), oracle(geo, 0.09, 0.09, None)
    assert 0.10 < 1 - zm / zb < 0.14 and 0.26 < em / eb - 1 < 0.33
    strip = ("microstrip", 0.09, geo["height_mm"], geo["copper_thickness_mm"], geo["eps_r"])
    micro = 1 - fd_line(*strip, mask=(mask.thickness_mm, mask.eps_r),
                        mask_base=mask.over_laminate_mm)[0] / fd_line(*strip)[0]
    assert 0.055 < micro < 0.075 and 1.6 * micro < (1 - zm / zb) < 2.0 * micro
    two = _outer("JLC-2L-1.6")
    feed = ("microstrip", 1.2, two["height_mm"], two["copper_thickness_mm"], two["eps_r"])
    coat = {"mask": (mask.thickness_mm, mask.eps_r), "mask_base": mask.over_laminate_mm}
    micro = 1 - fd_line(*feed, **coat)[0] / fd_line(*feed)[0]
    cpw = 1 - oracle(two, 1.2, 0.127, mask)[0] / oracle(two, 1.2, 0.127, None)[0]
    assert 0.045 < cpw < 0.065 and 4.0 * micro < cpw < 5.0 * micro
    # a wide feed with slots of several h: under 1 %, the microstrip's own
    wide = oracle(two, 3.0, 6.12, mask)[0] / oracle(two, 3.0, 6.12, None)[0]
    assert 0.004 < 1 - wide < 0.01


# --- the pass rule: each catalog outer layer under its fab's own mask ------------

@pytest.mark.parametrize("name", DISTINCT)
def test_the_fabs_own_mask_reads_within_the_stated_accuracy_of_the_2d_solver(name):
    """Through the reader (``coplanar_reading``): widths 0.09 mm to an RF feed,
    slots from the clearance floor to 2 h. Worst measured over the whole grid
    (384 such points): Z0 +0.89 %, eps_eff +0.38 %."""
    geo = _outer(name)
    mask = load_catalog()[name].mask()
    h = geo["height_mm"]
    lo = floor_mm(name, geo)
    widths = (0.09, 0.15, 0.5, 1.2) + ((3.0,) if h > 1.0 else ())
    for w in widths:
        for s in (lo, 0.2, max(2 * h, 0.5)):
            r = coplanar_reading(geo, w, s)
            z, e = oracle(geo, w, s, mask)
            assert r["impedance_basis"] == r["delay_basis"] == BASIS_MASKED, (name, w, s)
            assert r["z0_masked_ohm"] == pytest.approx(z, rel=Z_TOL), (name, w, s)
            assert r["eps_eff_masked"] == pytest.approx(e, rel=E_TOL), (name, w, s)
            assert r["line_ohm"] == r["z0_masked_ohm"]
            assert r["line_eps_eff"] == r["eps_eff_masked"]
            # the bare figure beside it is the bare line's own solve (SR-3331)
            assert r["z0_ohm"] == coplanar_z0(w, s, h, geo["copper_thickness_mm"],
                                              geo["eps_r"])
            assert r["z0_ohm"] > r["z0_masked_ohm"] and r["eps_eff"] < r["eps_eff_masked"]


def test_the_solve_with_the_coat_set_to_air_is_the_bare_line():
    """What the masked figure tends to: within 1.5 % of the BARE oracle, and
    within 1 % of the bare figure the readers report (the bare line on panels
    no coat sizes, SR-3331; the closed form before it was 6-9 % off here)."""
    for name, w, s in (("JLC04161H-7628", 0.15, 0.09), ("JLC-2L-1.6", 0.8, 0.15),
                       ("OSHPark-4L-FR408HR", 0.25, 0.127)):
        geo = _outer(name)
        mask = load_catalog()[name].mask()
        t = geo["copper_thickness_mm"]
        z, e = cm.coplanar_bare_solve(w, s, geo["height_mm"], t, geo["eps_r"],
                                      mask.thickness_mm, mask.over_laminate_mm)
        zo, eo = oracle(geo, w, s, None)
        assert z == pytest.approx(zo, rel=0.015) and e == pytest.approx(eo, rel=0.015)
        zm, em = solve(geo, w, s, mask)
        assert zm < z and em > e
        zb, eb = cm.coplanar_bare(w, s, geo["height_mm"], t, geo["eps_r"])
        assert zb == pytest.approx(z, rel=0.01) and eb == pytest.approx(e, rel=0.01)
        assert zm < zb and em > eb


# --- the model -------------------------------------------------------------------

ARGS = (0.15, 0.1, 0.0994, 0.035, 4.1)          # w, s, h, t, eps_r


def test_the_figure_is_repeatable_and_orders_with_the_coat():
    first = cm.coplanar_masked(*ARGS, 0.01524, 3.8, 0.03048)
    cm._capacitance.cache_clear()
    assert cm.coplanar_masked(*ARGS, 0.01524, 3.8, 0.03048) == first   # one process
    assert first[0] == pytest.approx(44.94, abs=0.05) and first[1] == pytest.approx(
        3.127, abs=0.005)
    thin, low_dk = cm.coplanar_masked(*ARGS, 0.01, 3.8), cm.coplanar_masked(*ARGS, 0.01, 3.3)
    thick = cm.coplanar_masked(*ARGS, 0.04, 3.8)
    assert thick[0] < thin[0] < low_dk[0] and thick[1] > thin[1] > low_dk[1]
    # the slot fills at twice the coat: the figure is continuous there
    below, above = cm.coplanar_masked(0.15, 0.0795, *ARGS[2:], 0.04, 3.8), cm.coplanar_masked(
        0.15, 0.0805, *ARGS[2:], 0.04, 3.8)
    assert below[0] == pytest.approx(above[0], rel=0.01)


def test_what_is_outside_the_swept_range_is_named_not_solved():
    assert cm.out_of_range(*ARGS, 0.01524, 3.8, 0.03048) == []
    assert cm.out_of_range(0.3, 30.0, 0.2, 0.035, 4.4, 0.02, 3.8) == [
        "s/h = 150 is outside 0.02..100", "s/w = 100 is outside 0.025..80",
        "t/s = 0.00117 is outside 0.0025..1"]
    assert cm.out_of_range(0.3, 0.02, 0.2, 0.035, 4.4, 0.04, 3.8) == [
        "t/s = 1.75 is outside 0.0025..1", "s/mask = 0.5 is outside 0.7..inf"]
    # the coat's own limits are part of it
    assert cm.out_of_range(*ARGS, 0.06, 3.8) == ["mask/t = 1.71 is outside 0.1..1.5"]
    assert cm.out_of_range(*ARGS, 0.02, 0.0) == [
        "a dimension or dielectric constant is not positive"]
    with pytest.raises(ValueError, match="lower than the mask over the copper"):
        cm.coplanar_masked(*ARGS, 0.01, 3.8, 0.05)


def test_the_width_solve_hits_the_masked_target_or_says_none():
    rest = (0.2, 1.53, 0.035, 4.5, 0.01524, 3.8, 0.03048)
    w = cm.solve_masked_width(50.0, *rest)
    assert w == pytest.approx(0.868, abs=0.002)
    assert cm.coplanar_masked(w, *rest)[0] == pytest.approx(50.0, rel=1e-4)
    assert cm.solve_masked_width(500.0, *rest) is None          # beyond the widths
    assert cm.solve_masked_width(50.0, 0.2, 1.53, 0.035, 4.5, 0.2, 3.8) is None   # the coat


def test_the_basis_of_a_coplanar_trace_follows_the_declared_mask():
    masked, bare = _outer("JLC04161H-3313"), _outer("JLC04161H-3313")
    bare.pop("mask")
    assert impedance_basis(masked, 0.2, 0.155) == BASIS_MASKED
    assert impedance_basis(bare, 0.2, 0.155) == BASIS_BARE
    assert impedance_basis(masked, 0.2) == BASIS_BARE           # no width: no figure
    assert coplanar_mask_out_of_range(bare, 0.155, 0.2) == []
    r = coplanar_reading(bare, 0.155, 0.2)
    z0, eps = _z0_for(bare, 0.155, 0.2)
    assert r == {"z0_ohm": z0, "line_ohm": z0, "eps_eff": eps, "line_eps_eff": eps,
                 "impedance_basis": BASIS_BARE, "delay_basis": BASIS_BARE}
    assert delay_reading(bare, 0.155, eps, 0.2) == {"line_eps_eff": eps,
                                                    "delay_basis": BASIS_BARE}
    # a microstrip row is what it was: the coplanar path adds nothing to it
    assert "mask_model" not in line_reading(masked, 0.155)


# --- the readers -------------------------------------------------------------------

GAP = 0.15
_LINES = _seg(10, 10, 30, 10) + _seg(10, 20, 30, 20, net=3)


def _write(tmp_path, name: str, items: str, **kw):
    path = tmp_path / f"{name}.kicad_pcb"
    path.write_text(_board(items, **kw))
    return path


def _figures(pcb) -> dict:
    return coplanar_reading(layer_geometry(parse_stackup(pcb), "F.Cu"), W, GAP)


def test_analyze_impedance_reads_a_masked_coplanar_net_on_the_masked_figure(tmp_path):
    pcb = _write(tmp_path, "cpw", _LINES)
    fig = _figures(pcb)
    plain = analyze_impedance(pcb, tolerance_pct=0.5)
    rep = analyze_impedance(pcb, tolerance_pct=0.5, coplanar_gaps={"SIG": GAP})
    row, ref = _net(rep), _net(rep, "REF")
    assert ref == _net(plain, "REF")                    # the other net is untouched
    assert row["kind"] == "coplanar" and row["impedance_basis"] == BASIS_MASKED
    assert row["mask_model"] == cm.COPLANAR_MASK_MODEL
    assert row["mask"] == {"thickness_mm": 0.02, "eps_r": 3.8}
    assert row["z0_ohm"] == round(coplanar_z0(W, GAP, 0.2, 0.035, 4.4), 2)
    assert row["z0_masked_ohm"] == round(fig["z0_masked_ohm"], 2)
    assert row["deviation_pct"] == round((fig["z0_masked_ohm"] - 50.0) / 50.0 * 100.0, 1)
    assert row["eps_eff"] == round(coplanar_eps_eff(W, GAP, 0.2, 4.4, 0.035), 3)
    assert row["delay_basis"] == BASIS_MASKED
    assert row["eps_eff_masked"] == round(fig["eps_eff_masked"], 3)
    per_mm = propagation_delay_ps_per_mm(fig["eps_eff_masked"])
    assert row["delay_masked_ps"] == round(20.0 * per_mm, 2) > row["delay_ps"]
    # the figure is the 2-D solver's
    z, e = fd_line("microstrip", W, 0.2, 0.035, 4.4, coplanar=GAP, mask=(0.02, 3.8))
    assert fig["z0_masked_ohm"] == pytest.approx(z, rel=Z_TOL)
    assert fig["eps_eff_masked"] == pytest.approx(e, rel=E_TOL)
    # the suggested width is the one whose MASKED impedance is the target
    assert not row["within_tolerance"]
    sw = row["suggested_width_mm"]
    assert cm.coplanar_masked(sw, GAP, 0.2, 0.035, 4.4, 0.02, 3.8)[0] == pytest.approx(
        50.0, rel=5e-3)
    assert sw != round(solve_coplanar_width_for_z0(50.0, GAP, 0.2, 0.035, 4.4), 3)
    assert "grounded-coplanar net" in rep["impedance_basis_note"]
    # SR-3331: both figures are the solve's, so the row no longer warns that its
    # bare figure cannot be compared with its masked one
    assert "SR-3331" not in rep["impedance_basis_note"]
    assert "not comparable" not in rep["impedance_basis_note"]
    assert row["z0_masked_ohm"] < row["z0_ohm"] and row["eps_eff_masked"] > row["eps_eff"]


def test_a_coplanar_net_on_a_board_without_a_mask_is_what_it_was(tmp_path):
    pcb = _write(tmp_path, "nomask", _LINES, mask="")
    rep = analyze_impedance(pcb, tolerance_pct=0.5, coplanar_gaps={"SIG": GAP})
    row = _net(rep)
    z0, eps = coplanar_z0(W, GAP, 0.2, 0.035, 4.4), coplanar_eps_eff(W, GAP, 0.2, 4.4, 0.035)
    assert rep["solder_mask"] is None and "grounded-coplanar" not in rep["impedance_basis_note"]
    assert row["impedance_basis"] == row["delay_basis"] == BASIS_BARE
    assert not {"mask", "mask_model", "z0_masked_ohm", "eps_eff_masked",
                "delay_masked_ps"} & set(row)
    assert row["z0_ohm"] == round(z0, 2) and row["eps_eff"] == round(eps, 3)
    assert row["deviation_pct"] == round((z0 - 50.0) / 50.0 * 100.0, 1)
    assert row["suggested_width_mm"] == round(
        solve_coplanar_width_for_z0(50.0, GAP, 0.2, 0.035, 4.4), 3)
    legs = analyze_length_match(pcb, {"g": ["SIG", "REF"]},
                                coplanar_gaps={"SIG": GAP})["groups"][0]["legs"]
    assert legs[0]["delay_ps"] == row["delay_ps"] and "delay_masked_ps" not in legs[0]


def test_a_coated_section_outside_the_solves_range_stays_bare_and_says_why(tmp_path):
    """A coat the coated solve was not compared on (1.7 x the copper), over a
    section the bare solve reads. (Until SR-3331 this used a 30 mm slot, which
    the bare closed form gave a figure for; the bare solve refuses that slot
    too — ``test_coplanar_bare_3331.py``.)"""
    pcb = _write(tmp_path, "thick", _LINES,
                 mask='(thickness 0.06) (material "solder mask") (epsilon_r 3.8)')
    row = _net(analyze_impedance(pcb, tolerance_pct=0.5, coplanar_gaps={"SIG": GAP}))
    assert row["impedance_basis"] == row["delay_basis"] == BASIS_BARE
    assert row["z0_masked_ohm"] is None and row["mask_status"] == "outside_model_range"
    assert row["mask_reason"] == "mask/t = 1.71 is outside 0.1..1.5"
    assert "eps_eff_masked" not in row and "mask_model" not in row
    assert row["z0_ohm"] == round(coplanar_z0(W, GAP, 0.2, 0.035, 4.4), 2)
    assert row["deviation_pct"] == round((row["z0_ohm"] - 50.0) / 50.0 * 100.0, 1)
    # the remedy follows the row's basis: the bare solve
    assert row["suggested_width_mm"] == round(
        solve_coplanar_width_for_z0(50.0, GAP, 0.2, 0.035, 4.4), 3)


@pytest.mark.parametrize(("x1", "leads"), [(18.0, BASIS_MASKED), (22.0, BASIS_BARE)])
def test_a_coplanar_net_under_a_mask_opening_is_two_sections(tmp_path, x1, leads):
    """The split of SR-3150, on a coplanar net: ``x1 - 10`` mm open (the bare
    solve), the rest under the mask (the coated solve); the longer leads."""
    pcb = _write(tmp_path, "half", _LINES + _rect(5, 9, x1, 11))
    fig = _figures(pcb)
    bare, masked = fig["z0_ohm"], fig["z0_masked_ohm"]
    bare_ps = propagation_delay_ps_per_mm(fig["eps_eff"])
    masked_ps = propagation_delay_ps_per_mm(fig["eps_eff_masked"])
    open_mm, rest = x1 - 10.0, 30.0 - x1
    rep = analyze_impedance(pcb, tolerance_pct=0.5, coplanar_gaps={"SIG": GAP})
    row = _net(rep)
    assert row["kind"] == "coplanar" and row["mask_coverage"] == "mixed"
    assert row["mask_open_length_mm"] == pytest.approx(open_mm, abs=1e-3)
    assert row["z0_ohm"] == round(bare, 2) and row["z0_masked_ohm"] == round(masked, 2)
    assert row["impedance_basis"] == leads
    lead_z, other_z = (masked, bare) if leads == BASIS_MASKED else (bare, masked)
    assert row["deviation_pct"] == round((lead_z - 50.0) / 50.0 * 100.0, 1)
    assert row["other_section"]["basis"] == (BASIS_BARE if leads == BASIS_MASKED
                                             else BASIS_MASKED)
    assert row["other_section"]["z0_ohm"] == round(other_z, 2)
    assert row["delay_basis"] == "mixed"
    assert row["delay_line_ps"] == pytest.approx(open_mm * bare_ps + rest * masked_ps,
                                                 abs=0.012)
    # the suggested width solves the leading section's figure
    sw = row["suggested_width_mm"]
    if leads == BASIS_BARE:
        assert sw == round(solve_coplanar_width_for_z0(50.0, GAP, 0.2, 0.035, 4.4), 3)
    else:
        assert cm.coplanar_masked(sw, GAP, 0.2, 0.035, 4.4, 0.02, 3.8)[0] == pytest.approx(
            50.0, rel=5e-3)
    line = line_from_board(str(pcb), "SIG", coplanar_gaps={"SIG": GAP})
    assert line["kind"] == "coplanar" and line["impedance_basis"] == leads
    assert line["z0_ohm"] == round(lead_z, 2) and line["delay_ps"] == row["delay_line_ps"]


def test_the_length_match_and_the_ibis_line_take_the_coplanar_lines_delay(tmp_path):
    pcb = _write(tmp_path, "cpw", _LINES)
    row = _net(analyze_impedance(pcb, coplanar_gaps={"SIG": GAP}))
    without = analyze_length_match(pcb, {"g": ["SIG", "REF"]})
    assert without == analyze_length_match(pcb, {"g": ["SIG", "REF"]}, coplanar_gaps={})
    assert without["groups"][0]["skew_ps"] == 0.0        # two equal microstrips
    group = analyze_length_match(pcb, {"g": ["SIG", "REF"]},
                                 coplanar_gaps={"SIG": GAP})["groups"][0]
    sig, ref = group["legs"]
    assert ref == without["groups"][0]["legs"][1]
    assert sig["delay_ps"] == row["delay_ps"] and sig["delay_basis"] == BASIS_MASKED
    assert sig["delay_masked_ps"] == row["delay_masked_ps"]
    assert group["skew_ps"] == round(abs(sig["delay_masked_ps"] - ref["delay_masked_ps"]), 2)
    assert group["skew_ps"] > 0.5

    line = line_from_board(str(pcb), "SIG", coplanar_gaps={"SIG": GAP})
    assert line["kind"] == "coplanar"
    assert line["impedance_basis"] == line["delay_basis"] == BASIS_MASKED
    assert line["z0_ohm"] == row["z0_masked_ohm"] and line["z0_bare_ohm"] == row["z0_ohm"]
    assert line["delay_ps"] == row["delay_masked_ps"]
    assert line["delay_bare_ps"] == row["delay_ps"]
    assert line["eps_eff"] == row["eps_eff_masked"] and line["eps_eff_bare"] == row["eps_eff"]


def test_the_mcp_tools_take_coplanar_gaps(tmp_path):
    from kicad_mcp import server

    pcb = _write(tmp_path, "cpw", _LINES)
    tools = {t.name: t for t in asyncio.run(server.mcp.list_tools())}
    for name in ("analyze_impedance_tool", "analyze_length_match_tool"):
        assert "coplanar_gaps" in tools[name].inputSchema["properties"]
        assert "coplanar_gaps" in tools[name].description
        assert len(tools[name].description) <= 2048          # undedented, the client's cut
    row = _net(server.analyze_impedance_tool(str(pcb), coplanar_gaps={"SIG": GAP}))
    assert row == _net(analyze_impedance(pcb, coplanar_gaps={"SIG": GAP}))
    assert row["impedance_basis"] == BASIS_MASKED and row["kind"] == "coplanar"
    legs = server.analyze_length_match_tool(
        str(pcb), {"g": ["SIG", "REF"]}, coplanar_gaps={"SIG": GAP})["groups"][0]["legs"]
    assert legs[0]["delay_masked_ps"] == row["delay_masked_ps"]
