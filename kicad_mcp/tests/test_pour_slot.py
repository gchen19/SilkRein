"""Phase 17 T5a (slot-split) — the single-IC AGND/PGND split via a plane slot.

When the analog (AGND) and power (PGND) grounds are pins on ONE IC, their bbox
islands overlap, so the two-region ``shape="split"`` refuses. ``shape="slot"``
pours ONE plane over the net's pads with a slot cut between the isolated cluster
and the rest, leaving a connecting neck (the single-point tie). The return current
detours around the neck rather than flowing straight under the analog region — a
milder isolation than the two-region split, but it works on the single-IC topology
the datasheet actually shows.

Acceptance: on the single-IC fixture, the slotted plane beats the solid plane on the
DC transfer impedance ``Z_t`` (``grade_ground_coupling``). Reference (= the
star-ground / tie side) is a power-cluster pad.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
from kicad_mcp.authoring.recipes.coupling_grader import (
    compare_coupling, grade_ground_coupling)
from kicad_mcp.authoring.recipes.schema import PourSpec, RecipeSchemaError

import pytest

_SPEC = Path(__file__).parent / "datasets" / "phase17_slot_ground" / "spec.json"
_ISO = ["U1.5", "R1.2", "C3.2"]    # the analog side: AGND pin + sense R/C grounds
_AGG = ("U1", "4")    # PGND — the power-return (aggressor)
_VIC = ("U1", "5")    # AGND — the analog ground (victim)
_REF = ("C2", "2")    # a power-cluster bulk cap = the star/tie reference


def _spec() -> dict:
    return json.loads(_SPEC.read_text())


def _gnd_zone_polys(text: str) -> list[list[tuple[float, float]]]:
    out = []
    for m in re.finditer(
        r'\(zone\s*\n\s*\(net \d+\)\s*\n\s*\(net_name "GND"\)\s*\n\s*'
        r'\(layer "[^"]+".*?\(polygon\s*\n\s*\(pts\s*\n\s*(.*?)\s*\)\s*\n\s*\)\s*\n\s*\)',
        text, re.DOTALL):
        out.append([(float(a), float(b)) for a, b in
                    re.findall(r'\(xy ([-\d.]+) ([-\d.]+)\)', m.group(1))])
    return out


def _slot(tmp: Path) -> Path:
    pcb = tmp / "slot.kicad_pcb"
    build_pcb(parse_spec(_spec(), strict=True), pcb, pour_specs=[
        {"net": "GND", "layers": ["F.Cu"], "shape": "slot",
         "isolate_pads": _ISO, "style": "solid"}])
    return pcb


def _necktie(tmp: Path) -> Path:
    """Necktie-anchored slot: tie_pad declares the star ground, so the plane is fully
    severed into a power half + an analog half joined only by a tie track there."""
    pcb = tmp / "necktie.kicad_pcb"
    build_pcb(parse_spec(_spec(), strict=True), pcb, pour_specs=[
        {"net": "GND", "layers": ["F.Cu"], "shape": "slot",
         "isolate_pads": _ISO, "tie_pad": "C2.2", "style": "solid"}])
    return pcb


def _solid(tmp: Path) -> Path:
    pcb = tmp / "solid.kicad_pcb"
    build_pcb(parse_spec(_spec(), strict=True), pcb, pour_specs=[
        {"net": "GND", "layers": ["F.Cu"], "shape": "island",
         "style": "solid", "margin_mm": 2.0}])
    return pcb


# --- schema ----------------------------------------------------------------


def test_slot_schema():
    s = PourSpec.from_dict({"net_role": "GND", "shape": "slot", "isolate_pads": _ISO})
    assert s.shape == "slot" and s.isolate_pads == _ISO
    with pytest.raises(RecipeSchemaError):           # needs an isolated region
        PourSpec.from_dict({"net_role": "GND", "shape": "slot"})


# --- emitter ---------------------------------------------------------------


def test_slot_emits_one_notched_zone(tmp_path):
    polys = _gnd_zone_polys(_slot(tmp_path).read_text())
    assert len(polys) == 1, f"slot is ONE plane, got {len(polys)} GND zones"
    assert len(polys[0]) > 4, f"slot plane must be notched (>4 verts), got {len(polys[0])}"


# --- coupling acceptance ---------------------------------------------------


def test_slot_beats_solid_plane(tmp_path):
    """The slotted plane couples less power-return current into the analog ground
    than the solid plane — a lower Z_t (milder than the two-region split, but real)."""
    gs = grade_ground_coupling(_slot(tmp_path), return_net="GND",
                               aggressor_pad=_AGG, victim_pad=_VIC, reference_pad=_REF)
    gd = grade_ground_coupling(_solid(tmp_path), return_net="GND",
                               aggressor_pad=_AGG, victim_pad=_VIC, reference_pad=_REF)
    assert gs.reachable and gd.reachable, (gs.note, gd.note)
    cmp = compare_coupling(gs, gd)
    assert cmp.isolation_improved, cmp.to_dict()
    assert cmp.reduction_pct is not None and cmp.reduction_pct > 5.0, cmp.to_dict()


def test_slot_board_is_drc_clean(tmp_path):
    from kicad_mcp.cli import KiCadCli
    pcb = _slot(tmp_path)
    report = KiCadCli().drc(pcb, report_path=tmp_path / "drc.json",
                            schematic_parity=False)
    errors = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errors == [], errors


# --- necktie-anchored slot (strong, tie_pad-declared) ----------------------


def test_necktie_emits_two_halves_and_tie(tmp_path):
    """With tie_pad, the slot fully severs the plane into two half-zones joined by a
    tie segment (not one notched plane)."""
    text = _necktie(tmp_path).read_text()
    assert len(_gnd_zone_polys(text)) == 2, "necktie slot is two half-planes"
    assert "(segment" in text, "necktie slot bridges the halves with a tie track"


def test_necktie_beats_notched_and_solid(tmp_path):
    """The necktie slot fully severs the plane and the power half's pour is kept off
    the tie track (#391), so the analog half meets the power copper only at the star
    pad: a current-free dead branch off the grounded reference, Z_t = 0 against
    0.218 mOhm for the solid plane and 0.158 for the notched slot.

    Before #391 the tie ran over the power half, which joined it all along, so the
    halves met at the slot beside the PGND pad: 0.239 mOhm, worse than no slot. The
    30 % gain once recorded here was the DC solver treating that track as a wire of
    its own, joined to the pour only at its ends (#347)."""
    necktie = grade_ground_coupling(_necktie(tmp_path), return_net="GND",
                                    aggressor_pad=_AGG, victim_pad=_VIC, reference_pad=_REF)
    notch = grade_ground_coupling(_slot(tmp_path), return_net="GND",
                                  aggressor_pad=_AGG, victim_pad=_VIC, reference_pad=_REF)
    solid = grade_ground_coupling(_solid(tmp_path), return_net="GND",
                                  aggressor_pad=_AGG, victim_pad=_VIC, reference_pad=_REF)
    assert necktie.reachable and solid.reachable
    cmp = compare_coupling(necktie, solid)
    assert cmp.isolation_improved, cmp.to_dict()
    assert cmp.reduction_pct is not None and cmp.reduction_pct > 20.0, cmp.to_dict()
    # …and strictly better than the notched neck.
    assert necktie.transfer_impedance_ohm < notch.transfer_impedance_ohm, (
        necktie.transfer_impedance_ohm, notch.transfer_impedance_ohm)


def _zone_outlines(text: str) -> list[list[tuple[float, float]]]:
    """Every GND zone's full outline, in file order."""
    return [[(float(a), float(b)) for a, b in
             re.findall(r'\(xy ([-\d.]+) ([-\d.]+)\)', m.group(1))]
            for m in re.finditer(r'\(net_name "GND"\).*?\(polygon\s*\(pts\s*([^\n]*)',
                                 text, re.DOTALL)]


def _inside(p, poly) -> bool:
    x, y = p
    hit = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1], strict=True):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            hit = not hit
    return hit


def test_necktie_power_pour_stays_off_the_tie(tmp_path):
    """#391: no point of the tie track outside the star pad lies on the power half's
    pour, so the tie joins the power copper at the star pad and nowhere else."""
    text = _necktie(tmp_path).read_text()
    power = _zone_outlines(text)[0]
    segs = [tuple(map(float, m.groups())) for m in re.finditer(
        r'\(segment\s*\(start ([-\d.]+) ([-\d.]+)\)\s*\(end ([-\d.]+) ([-\d.]+)\)', text)]
    assert segs
    from silkroute.layout.authoring.pcb.necktie_channel import pad_boxes_on_layer
    star = pad_boxes_on_layer(parse_spec(_spec(), strict=True), "F.Cu")["C2.2"][1]
    on_power = []
    for x1, y1, x2, y2 in segs:
        for k in range(101):
            p = (x1 + (x2 - x1) * k / 100, y1 + (y2 - y1) * k / 100)
            for dx, dy in ((0.25, 0), (-0.25, 0), (0, 0.25), (0, -0.25), (0, 0)):
                q = (p[0] + dx, p[1] + dy)      # the track's edges, 0.5 mm wide
                if star[0] <= q[0] <= star[2] and star[1] <= q[1] <= star[3]:
                    continue
                if _inside(q, power):
                    on_power.append(q)
    assert on_power == [], on_power[:5]


def test_necktie_refused_when_the_tie_pad_is_on_the_analog_half(tmp_path):
    """A tie pad no channel can isolate is refused out loud: the build pours the
    notched slot instead and says so in ``pour_skipped`` and ``warnings``."""
    pcb = tmp_path / "bad.kicad_pcb"
    res = build_pcb(parse_spec(_spec(), strict=True), pcb, pour_specs=[
        {"net": "GND", "layers": ["F.Cu"], "shape": "slot",
         "isolate_pads": _ISO, "tie_pad": "R1.2", "style": "solid"}])
    skipped = [s for s in res.get("pour_skipped", [])
               if s["reason"] == "slot-tie-not-isolated"]
    assert len(skipped) == 1, skipped
    assert "power half" in skipped[0]["detail"], skipped
    assert any("necktie slot poured as a notched slot" in w
               for w in res.get("warnings", [])), res.get("warnings")
    text = pcb.read_text()
    assert len(_gnd_zone_polys(text)) == 1 and "(segment" not in text


def test_necktie_board_is_drc_clean(tmp_path):
    from kicad_mcp.cli import KiCadCli
    pcb = _necktie(tmp_path)
    report = KiCadCli().drc(pcb, report_path=tmp_path / "drc.json",
                            schematic_parity=False)
    errors = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errors == [], errors


# --- recipe path -----------------------------------------------------------


def test_slot_via_recipe(tmp_path):
    """A recipe PourSpec(shape='slot') with explicit isolate_pads compiles + builds +
    still beats solid."""
    from kicad_mcp.authoring.recipes import compile_recipes
    from kicad_mcp.authoring.recipes.schema import LayoutRecipe, PartMatch
    rec = LayoutRecipe(
        part_match=PartMatch(value_regex="REG"),
        name="slot-ground",
        pours=[PourSpec(net_role="GND", layers=["F.Cu"], shape="slot",
                        isolate_pads=_ISO, style="solid")])
    comp = compile_recipes(parse_spec(_spec(), strict=True), [rec])
    slot = [p for p in comp.pour_specs if p.get("shape") == "slot"]
    assert len(slot) == 1 and slot[0]["isolate_pads"] == _ISO, comp.pour_specs
    pcb = tmp_path / "recipe_slot.kicad_pcb"
    build_pcb(parse_spec(_spec(), strict=True), pcb, pour_specs=comp.pour_specs)
    gs = grade_ground_coupling(pcb, return_net="GND", aggressor_pad=_AGG,
                               victim_pad=_VIC, reference_pad=_REF)
    gd = grade_ground_coupling(_solid(tmp_path), return_net="GND", aggressor_pad=_AGG,
                               victim_pad=_VIC, reference_pad=_REF)
    assert compare_coupling(gs, gd).isolation_improved


def _role_slot_recipe():
    """A slot recipe that names the isolated region by PIN FUNCTION: the analog
    signal net role (OUT, where the sense R/C live here) + the IC's analog-ground PIN
    role (AGND). The binder resolves the AGND *pad* specifically, so the IC's PGND pad
    stays in the main (power) region — the single-IC split the explicit-pad path can't
    express board-agnostically."""
    from kicad_mcp.authoring.recipes.schema import LayoutRecipe, PartMatch
    return LayoutRecipe(
        part_match=PartMatch(value_regex="REG"),     # matches U1
        name="slot-ground-roles",
        pin_map={"AGND": "5", "OUT": "8"},           # U1.5 = AGND, U1.8 = output
        pours=[PourSpec(net_role="GND", layers=["F.Cu"], shape="slot",
                        isolate_signal_roles=["OUT"], isolate_ground_role="AGND",
                        style="solid")])


def test_slot_role_based_isolate_picks_agnd_not_pgnd():
    """isolate_ground_role='AGND' makes the binder pick U1's AGND pad (5) for the
    isolated region and leave the PGND pad (4) in the main region — resolving to the
    same set as the explicit isolate_pads, board-agnostically."""
    from kicad_mcp.authoring.recipes import compile_recipes
    comp = compile_recipes(parse_spec(_spec(), strict=True), [_role_slot_recipe()])
    slot = [p for p in comp.pour_specs if p.get("shape") == "slot"]
    assert len(slot) == 1, comp.pour_specs
    iso = slot[0]["isolate_pads"]
    assert iso == sorted(_ISO), iso             # {U1.5 (AGND), R1.2, C3.2}
    assert "U1.4" not in iso, "PGND pad must stay in the main region"
    assert not comp.warnings, comp.warnings


def test_role_based_slot_beats_solid(tmp_path):
    """End-to-end via the pin-function-keyed single-IC slot recipe: still beats the
    solid plane on Z_t."""
    from kicad_mcp.authoring.recipes import compile_recipes
    comp = compile_recipes(parse_spec(_spec(), strict=True), [_role_slot_recipe()])
    pcb = tmp_path / "role_slot.kicad_pcb"
    build_pcb(parse_spec(_spec(), strict=True), pcb, pour_specs=comp.pour_specs)
    gs = grade_ground_coupling(pcb, return_net="GND", aggressor_pad=_AGG,
                               victim_pad=_VIC, reference_pad=_REF)
    gd = grade_ground_coupling(_solid(tmp_path), return_net="GND", aggressor_pad=_AGG,
                               victim_pad=_VIC, reference_pad=_REF)
    assert compare_coupling(gs, gd).isolation_improved


# --- severance geometry (_slot_outlines: straight / bay / bisector) ---------
# The necktie severance is pad-aware: a straight cut through an empty pad
# corridor when one exists (on either axis), else an edge-anchored BAY around
# the isolate group (side_hint placement can interleave the groups on both
# axes — the 5bb56e0 / test_tps61235_split quarantine), else the legacy
# centroid bisector as a warned last resort.


def _rect_contains(rect, p, m=0.0):
    return (rect[0] + m <= p[0] <= rect[2] - m
            and rect[1] + m <= p[1] <= rect[3] - m)


def test_slot_outlines_straight_cut_lands_in_the_pad_corridor():
    """With a clean corridor the cut goes through its MIDDLE, not the centroid
    bisector (the bisector severed U1.5 on the real tps61235 board)."""
    from kicad_mcp.authoring.pcb_writer import _rect_of, _slot_outlines
    rect = (0.0, 0.0, 20.0, 10.0)
    iso_pts, main_pts = [(16.0, 5.0), (16.5, 6.0)], [(2.0, 5.0), (10.0, 4.0)]
    iso_c, main_c = (16.25, 5.5), (6.0, 4.5)
    mo, io, cut = _slot_outlines(rect, iso_c, main_c, 1.5, iso_pts, main_pts)
    assert cut == "x"
    # corridor [10, 16] → cut at 13; iso copper starts gap/2 past it
    assert _rect_of(io)[0] == pytest.approx(13.0 + 0.75)
    assert all(_rect_contains(_rect_of(io), p) for p in iso_pts)
    assert all(_rect_contains(_rect_of(mo), p) for p in main_pts)


def test_slot_outlines_uses_the_other_axis_when_preferred_interleaves():
    """Centroids prefer x, but the groups interleave on x — the cut must fall
    back to the y corridor instead of bisecting through a pad."""
    from kicad_mcp.authoring.pcb_writer import _rect_of, _slot_outlines
    rect = (0.0, 0.0, 20.0, 12.0)
    iso_pts = [(2.0, 8.0), (18.0, 8.0)]          # iso centroid x = 10
    main_pts = [(1.0, 2.0), (3.0, 2.0)]          # main centroid x = 2 (dx 8 > dy 6)
    mo, io, cut = _slot_outlines(rect, (10.0, 8.0), (2.0, 2.0), 1.5,
                                 iso_pts, main_pts)
    assert cut == "y"
    assert all(_rect_contains(_rect_of(io), p) for p in iso_pts)
    assert all(_rect_contains(_rect_of(mo), p) for p in main_pts)


def test_slot_outlines_bay_fences_a_both_axes_interleaved_group():
    """The tps61235 shape: a main pad inside the isolate x-span (the IC's own
    PGND) AND a main pad inside the isolate y-span (a side_hint-relaxed cap).
    No straight cut exists; the bay anchors at the nearest plane edge and holds
    exactly the isolate pads."""
    from kicad_mcp.authoring.pcb_writer import _rect_of, _slot_outlines
    rect = (0.0, 0.0, 20.0, 12.0)
    iso_pts = [(9.0, 8.0), (10.0, 9.0), (11.0, 9.0)]
    main_pts = [(9.5, 6.0),     # blocks x (inside iso x-span) → inner cut
                (14.0, 8.5),    # blocks y (inside iso y-span) → side cut
                (3.0, 7.0), (16.0, 3.0)]
    gap = 1.5
    mo, io, cut = _slot_outlines(rect, (10.0, 8.67), (10.6, 6.1), gap,
                                 iso_pts, main_pts)
    assert cut == ("bay", "S"), cut
    ir = _rect_of(io)
    assert ir[3] == pytest.approx(rect[3])        # reaches the anchor edge
    assert all(_rect_contains(ir, p) for p in iso_pts)
    void = (ir[0] - gap, ir[1] - gap, ir[2] + gap, ir[3])
    assert not any(_rect_contains(void, p) for p in main_pts)
    assert len(mo) == 8, "main outline is the notched plane"


def test_slot_outlines_warns_and_bisects_when_no_pad_safe_cut_exists():
    """Isolate pad ringed by main pads closer than the gap on every side —
    nothing pad-safe exists; the legacy centroid bisector is the warned last
    resort (never a silent skip: the pour must still emit)."""
    from kicad_mcp.authoring.pcb_writer import _slot_outlines
    rect = (0.0, 0.0, 10.0, 10.0)
    iso_pts = [(5.0, 5.0)]
    main_pts = [(4.0, 5.0), (6.0, 5.0), (5.0, 4.0), (5.0, 6.0)]
    with pytest.warns(UserWarning, match="centroid bisector"):
        mo, io, cut = _slot_outlines(rect, (5.0, 5.0), (5.0, 5.0), 1.5,
                                     iso_pts, main_pts)
    assert cut in ("x", "y")
