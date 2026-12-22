"""Phase 19 S2 — the datasheet-placement oracle (quantitative layout-vs-datasheet
match). The kernel of the planned "derive placement from a datasheet" MCP tool:
a reference relative-placement (angle + radius from the IC) + a deviation scorer.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import bind_recipe, library_recipe
from kicad_mcp.authoring.recipes.datasheet_placement import (
    DatasheetRef, DatasheetSlot, grade_datasheet_placement, get_ref,
    datasheet_anchor_offsets, _angle_from_ic, _wrap180)
from tests.conftest import seeded_footprints

sys.path.insert(0, str(Path(__file__).parent))
import test_tps61235_2layer as t2   # noqa: E402


# --- pure-function units (hermetic) ----------------------------------------


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("RWL0009A"):
        yield


def test_angle_convention_y_up():
    # y-down board → North is up (smaller y); _angle_from_ic negates Δy.
    assert abs(_angle_from_ic(0, 0, 1, 0) - 0) < 1e-6      # east
    assert abs(_angle_from_ic(0, 0, 0, -1) - 90) < 1e-6    # north = up
    assert abs(_angle_from_ic(0, 0, -1, 0) - 180) < 1e-6   # west
    assert abs(_angle_from_ic(0, 0, 0, 1) - 270) < 1e-6    # south = down


def test_wrap180():
    assert _wrap180(10) == 10
    assert _wrap180(-10) == 10
    assert _wrap180(350) == 10
    assert _wrap180(190) == 170
    assert _wrap180(180) == 180


def test_ref_registry_has_fig39():
    ref = get_ref("tps61235_fig39")
    assert ref is not None and ref.slots
    assert ref.slot("SW", "inductor") is not None      # the inductor slot
    assert ref.slot("VOUT", "output").angle_deg == 90  # output caps go up


# --- the oracle on the real tps61235 2-layer board -------------------------


def _grade(recipe):
    t2._register()
    circ = parse_spec(t2._spec(), strict=True)
    bound = bind_recipe(circ, library_recipe(recipe))[0]
    # this grades the D1 datasheet_ref angle placement; tps61235_2layer now ships
    # intent_ref + intent_gap_mm (which override placement), so strip them to build
    # the pure datasheet_ref board.
    import json as _json
    rec = _json.loads((Path(__file__).parents[1] / ("../packages/silkroute-layout/src/"
                                                    "silkroute/layout/authoring/recipes")
                       / "library" / f"{recipe}.json").read_text())
    for k in ("intent_ref", "gold_ref", "intent_gap_mm"):
        rec.pop(k, None)
    res = build_project(t2._spec(), Path(tempfile.mkdtemp()) / "p",
                        project_name="t", place_board=True,
                        layout_recipes=[rec], extra_lib_symbols=t2.LIB_SYMBOLS)
    return grade_datasheet_placement(Path(res["files"]["pcb"]), bound, circ,
                                     get_ref("tps61235_fig39"))


def test_tps61235_fig39_match_floor():
    """Lock the datasheet-placement match as a ratchet. Phase 19 **D1** —
    the recipe's ``datasheet_ref: tps61235_fig39`` drives each companion to the
    figure's *precise* angle via centroid-relative offset anchors (the compiler's
    :func:`datasheet_anchor_offsets`), collapsing the mean angular deviation from
    ~22° (octant side_hints, pre-D1) to **~0.9°** (measured 2026-06-13). The
    radius is uniformly scaled out (``base_scale``) so our discrete 0805/1206
    parts clear the small IC — the *angle* is the gated match metric. Guard the
    win from regressing."""
    g = _grade("tps61235_2layer")
    assert g.n_matched >= 8 and g.n_unmatched == 0, g.summary()
    assert g.mean_angle_err_deg <= 3.0, g.summary()       # D1 ratchet (was 25)


def test_anchor_offsets_hit_slot_angles():
    """D1 driver — :func:`datasheet_anchor_offsets` lands every companion on its
    slot's exact angle (the gated metric). The offset is pin-relative but
    *resolves* to the IC pad-centroid + (angle, radius); reconstruct the placed
    position (``pin_local + offset``, IC unrotated) and check its angle from the
    centroid equals the slot angle. Same-slot companions (the 3 VOUT caps) are
    radially stacked so each still sits on the slot ray."""
    import math
    from kicad_mcp.authoring.pcb import footprint_geom as geom
    t2._register()
    circ = parse_spec(t2._spec(), strict=True)
    bound = bind_recipe(circ, library_recipe("tps61235_2layer"))[0]
    ref = get_ref("tps61235_fig39")
    ic = next(p for p in circ.parts if p.ref == bound.ic_ref)
    pads0 = geom.pad_world_positions(ic, at=(0.0, 0.0), rot_deg=0.0)
    cx = sum(x for x, _ in pads0.values()) / len(pads0)
    cy = sum(y for _, y in pads0.values()) / len(pads0)
    offs = datasheet_anchor_offsets(ref, ic, bound.companions)
    assert {bc.ref for bc in bound.companions
            if ref.slot(bc.net_role, bc.role)} == set(offs)
    by_ref = {bc.ref: bc for bc in bound.companions}
    for r, (dx, dy) in offs.items():
        bc = by_ref[r]
        slot = ref.slot(bc.net_role, bc.role)
        px, py = pads0[str(bc.ic_pin)]                     # placed = pin + offset
        wx, wy = (px + dx) - cx, (py + dy) - cy            # delta from centroid
        ang = math.degrees(math.atan2(-wy, wx)) % 360.0    # y-up
        assert _wrap180(ang - slot.angle_deg) < 1e-6, (r, ang, slot.angle_deg)


def test_oracle_distinguishes_datasheet_alignment():
    """The oracle is meaningful: a datasheet-aligned placement scores markedly
    better than a mis-aligned one. We synthesize the mis-aligned case by scoring
    the datasheet board against a 90°-rotated reference — every slot shifts, so
    the mean angular error must jump."""
    import dataclasses
    ref = get_ref("tps61235_fig39")
    rot = dataclasses.replace(ref, name="rot90", slots=[
        dataclasses.replace(s, angle_deg=(s.angle_deg + 90) % 360) for s in ref.slots])
    t2._register()
    circ = parse_spec(t2._spec(), strict=True)
    bound = bind_recipe(circ, library_recipe("tps61235_2layer"))[0]
    res = build_project(t2._spec(), Path(tempfile.mkdtemp()) / "p",
                        project_name="t", place_board=True,
                        layout_recipes=["tps61235_2layer"], extra_lib_symbols=t2.LIB_SYMBOLS)
    pcb = Path(res["files"]["pcb"])
    aligned = grade_datasheet_placement(pcb, bound, circ, ref).mean_angle_err_deg
    skewed = grade_datasheet_placement(pcb, bound, circ, rot).mean_angle_err_deg
    assert skewed > aligned + 25.0, (aligned, skewed)
