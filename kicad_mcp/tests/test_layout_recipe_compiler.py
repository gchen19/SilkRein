"""Phase 17 D3 — recipe→constraints compiler + build_project(layout_recipes=).

The compiler binds each recipe and fans it out to the shipped emitters: companions
→ relative placement anchors, keepout/pours/stitch → the existing emitter flags.
``build_project(layout_recipes=[...])`` is the single opt-in surface that runs
binder → compiler → placement + pours + keep-out, end to end.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig, place_board
from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
from kicad_mcp.authoring.recipes import (
    LayoutRecipe, compile_recipes, library_recipe,
)
from kicad_mcp.cli import KiCadCli
from tests.conftest import seeded_footprints

FIXTURE = (Path(__file__).parent / "datasets/hand_authored_references"
           / "bq25622_charger/spec.json")


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("RWL0009A"):
        yield


def _spec() -> dict:
    spec = json.loads(FIXTURE.read_text())
    spec["board"] = {"layers": 4, "fab_profile": "jlcpcb_4layer"}
    return spec


def _circ():
    return parse_spec(_spec())


def _bq_d1() -> LayoutRecipe:
    """bq25622.json with the shipped intent stripped — the D1/side_hint baseline.
    bq25622 now ships ``intent_ref`` + ``intent_gap_mm`` (the datasheet-faithful
    placement, route-flow fix 2026-06-16). Tests that exercise the SOFT-ANCHOR
    (side_hint) mechanism specifically must opt out of intent, which replaces those
    anchors with centroid-relative offset anchors (the tps25810/tps61235 opt-out)."""
    lib = (Path(__file__).parent.parent
           / ("../packages/silkrein-layout/src/"
              "silkrein/layout/authoring/recipes/library/bq25622.json"))
    rec = json.loads(lib.read_text())
    for k in ("intent_ref", "gold_ref", "intent_gap_mm"):
        rec.pop(k, None)
    return LayoutRecipe.from_dict(rec)


def _near_pad(pl, comp, ic, pin) -> float:
    ip = geom.pad_world_positions(ic, at=pl.positions[ic.ref],
                                  rot_deg=pl.rotations.get(ic.ref, ic.rotation_deg))
    cp = geom.pad_world_positions(comp, at=pl.positions[comp.ref],
                                  rot_deg=pl.rotations.get(comp.ref, comp.rotation_deg))
    pad = ip[pin]
    return min(math.hypot(x - pad[0], y - pad[1]) for x, y in cp.values())


# A switcher spec (SW net + inductor + RESET victim) — the bq25622 fixture has no
# SW net, so this exercises the keepout / wide-net compiler paths.
def _switcher_spec() -> dict:
    return {
        "parts": [
            {"ref": "U1", "value": "buck", "footprint": "SOIC-8"},
            {"ref": "L1", "value": "4.7uH", "footprint": "0805"},
            {"ref": "C1", "value": "10uF", "footprint": "0805"},
            {"ref": "R1", "value": "10k", "footprint": "0402"},
        ],
        "nets": [
            {"name": "SW", "nodes": [["U1", "1"], ["L1", "1"]]},
            {"name": "VOUT", "nodes": [["L1", "2"], ["C1", "1"]]},
            {"name": "RESET", "nodes": [["U1", "4"], ["R1", "1"]]},
            {"name": "GND", "nodes": [["U1", "5"], ["C1", "2"], ["R1", "2"]]},
        ],
        "board": {"layers": 4, "size_mm": [50.0, 40.0]},
    }


SWITCHER_RECIPE = {
    "part_match": {"value_regex": "buck"},
    "pin_map": {"SW": "1", "GND": "5"},
    "companions": [{"net_role": "SW", "role": "inductor", "max_dist_mm": 3.0}],
    "keepout": {"aggressor": "SW", "victims": ["RESET"]},
    "wide_nets": [{"net_role": "SW", "inner_layer": True, "min_vias": 2}],
}


# --- compiler --------------------------------------------------------------


def test_compile_recipes_anchors_and_flags():
    comp = compile_recipes(_circ(), ["bq25622"])
    # C1-C5 decaps + R1/R2 SDA/SCL pull-ups (anchored near their pins so the I2C
    # resistors don't float free across the board).
    assert comp.anchored_refs == ["C1", "C2", "C3", "C4", "C5", "R1", "R2"]
    assert [b.ic_ref for b in comp.bound] == ["U1"]
    # bq25622 fixture: the PGND ground plane is present + gnd_stitch on companions.
    # Route-flow fix 2026-06-16: the power nets (SYS/VBUS/BAT/REGN) are now
    # POST-route local_power_pour islands, not build-time planes, and SW is
    # unresolved (no SW net) — so on this fixture there's no build-time power
    # PLANE (wants_power_plane is False). SW keepout unresolved ⇒ no keepout flag.
    assert comp.wants_pours and comp.wants_stitch
    assert comp.wants_power_plane is False
    assert comp.wants_keepout is False
    # every emitted anchor is relative-to-pin with a resolved IC pin.
    for ref, c in comp.constraints.fixed.items():
        assert c.is_relative and c.relative_to == "U1" and c.relative_pin


def test_compile_recipes_source_resolution():
    lib_json = (Path(__file__).parent.parent
                / ("../packages/silkrein-layout/src/"
                   "silkrein/layout/authoring/recipes/library/bq25622.json"))
    by_name = compile_recipes(_circ(), ["bq25622"])                       # library name
    by_obj = compile_recipes(_circ(), [library_recipe("bq25622")])        # object
    by_dict = compile_recipes(                                            # dict
        _circ(), [LayoutRecipe.from_dict(json.loads(lib_json.read_text()))])
    by_path = compile_recipes(_circ(), [str(lib_json)])                   # file path
    assert (by_name.anchored_refs == by_obj.anchored_refs
            == by_dict.anchored_refs == by_path.anchored_refs)


def test_switcher_recipe_sets_keepout_and_widens_sw():
    comp = compile_recipes(parse_spec(_switcher_spec()), [SWITCHER_RECIPE])
    assert comp.wants_keepout is True            # SW + RESET both resolve
    assert "L1" in comp.anchored_refs            # inductor anchored to U1.1
    # SW widening is realized as a per-net width override (no explicit width_mm
    # here ⇒ the net-class emitter applies the wide default)
    assert "SW" in comp.width_overrides
    # Phase 17 T2: inner_layer/min_vias is now REALIZED, not deferred — SW is
    # poured as an F.Cu + inner-layer island pair + a via-array spec to stitch
    # them (no inner_layer deferral warning anymore).
    assert not any("inner_layer" in w for w in comp.warnings)
    assert comp.wide_via_specs and comp.wide_via_specs[0]["min_vias"] == 2
    sw_island_layers = {ly for p in comp.pour_specs if p["shape"] == "island"
                        and p["net"] == "SW" for ly in p["layers"]}
    assert sw_island_layers == {"F.Cu", "In2.Cu"}


def test_pure_inner_link_wide_net_is_side_effect_free():
    """Session 13: a wide_net entry that ONLY designates ``inner_link`` (no
    width_mm, no inner_layer) must not widen the net (no Wide_<NET> class —
    that would silently change its routed width) nor pour islands. The
    designation is read straight off ``bound.wide_nets`` by
    ``generate_inner_links``; the compiler passes it through untouched."""
    comp = compile_recipes(_circ(), [library_recipe("bq25622_golden")])
    wn = {net: w for b in comp.bound for w, net in b.wide_nets}
    assert wn["VBUS"].inner_link and wn["VBUS"].width_mm is None
    assert "VBUS" not in comp.width_overrides          # no widening side effect
    assert not any(p["net"] == "VBUS" for p in comp.pour_specs)
    # entries that DO carry a width keep their behaviour
    assert comp.width_overrides.get("PMID") == 0.5


def test_inner_links_noop_without_designation(tmp_path):
    """A recipe with no ``inner_link`` wide-nets yields no links (and burns no
    DRC probes — the generator returns before building geometry)."""
    from kicad_mcp.authoring.recipes import (
        LayoutRecipe, bind_recipe, generate_inner_links)

    spec = parse_spec(_switcher_spec())
    bound = bind_recipe(spec, LayoutRecipe.from_dict(SWITCHER_RECIPE))[0]
    assert generate_inner_links(bound, spec, FIXTURE, cli=object()) == ([], [])


def test_compiler_carries_explicit_keepout_specs():
    """Phase 17 session 7: the compiler surfaces each recipe's resolved keep-out
    as ``(aggressor_net, [victim_nets])`` so build_pcb can bar the recipe's
    *explicit* victims from the switch zone — the generic switcher detector keys
    victims off the board-sensitive set (FB/analog/reset), which omits a digital
    bus, so without this the recipe's victims would be silently dropped."""
    comp = compile_recipes(parse_spec(_switcher_spec()), [SWITCHER_RECIPE])
    assert comp.keepout_specs == [("SW", ["RESET"])]
    # and a recipe with no keepout carries none
    no_ko = compile_recipes(parse_spec(_switcher_spec()),
                            [{**SWITCHER_RECIPE, "keepout": None}])
    assert no_ko.keepout_specs == []


# --- placement effect ------------------------------------------------------


def test_compiled_anchors_pull_caps_toward_pins():
    circ = _circ()
    by = {p.ref: p for p in circ.parts}
    # SR-1230: the free baseline is the plain cascade; with inferred decoupling on,
    # the bare board is competitive with the recipe — that is the lever's point, not this test's
    base = place_board(circ, config=BoardPlacerConfig(infer_decouples=False))
    comp = compile_recipes(circ, [_bq_d1()])             # soft anchors (intent stripped)
    res = place_board(circ, constraints=comp.constraints)
    # Soft anchors never overlap, and the well-behaved decaps land far closer to
    # their pins than the generic placer (C3 is the documented loose case — 0603
    # perpendicular pads on a crowded edge — so it is excluded from the tight
    # assertion).
    assert len(res.score.courtyard_overlaps) == 0
    for ref, pin in [("C1", "18"), ("C4", "9"), ("C5", "2")]:
        assert _near_pad(res, by[ref], by["U1"], pin) < _near_pad(base, by[ref], by["U1"], pin) - 2.0


# --- build_project surface -------------------------------------------------


def test_build_project_applies_recipe(tmp_path):
    res = build_project(_spec(), tmp_path / "with", project_name="bq",
                        place_board=True, layout_recipes=["bq25622"])
    assert res["ok"]
    rr = res["layout_recipes"]
    assert rr["anchored_refs"] == ["C1", "C2", "C3", "C4", "C5", "R1", "R2"]
    assert rr["matched_ics"] == ["U1"]
    assert rr["wants"]["pours"] and rr["wants"]["stitch"]


def test_build_project_default_off_byte_identical(tmp_path):
    a = build_project(_spec(), tmp_path / "a", project_name="bq", place_board=True,
                      schematic=False)
    b = build_project(_spec(), tmp_path / "b", project_name="bq", place_board=True,
                      layout_recipes=None, schematic=False)
    assert (Path(a["files"]["pcb"]).read_bytes()
            == Path(b["files"]["pcb"]).read_bytes())
    assert b["layout_recipes"] == {}


def test_build_project_recipe_changes_board(tmp_path):
    # The recipe board must DIFFER from the unconstrained board (anchors applied).
    plain = build_project(_spec(), tmp_path / "p", project_name="bq", place_board=True,
                          schematic=False)
    recip = build_project(_spec(), tmp_path / "r", project_name="bq",
                          place_board=True, layout_recipes=["bq25622"], schematic=False)
    assert (Path(plain["files"]["pcb"]).read_bytes()
            != Path(recip["files"]["pcb"]).read_bytes())


def test_switcher_recipe_emits_keepout_dru(tmp_path):
    res = build_project(_switcher_spec(), tmp_path / "sw", project_name="sw",
                        place_board=True, layout_recipes=[SWITCHER_RECIPE], schematic=False)
    # wants_keepout ⇒ build_project turns on switcher_keepouts + crosstalk_rules,
    # which emit the project .kicad_dru.
    assert res["layout_recipes"]["wants"]["keepout"] is True
    dru = res["files"]["dru"]
    assert dru and Path(dru).exists()
    assert "rule" in Path(dru).read_text()


# --- DRC integration -------------------------------------------------------


def test_build_project_recipe_board_is_drc_clean(tmp_path):
    res = build_project(_spec(), tmp_path / "drc", project_name="bq",
                        place_board=True, layout_recipes=["bq25622"], schematic=False)
    cli = KiCadCli()
    report = cli.drc(Path(res["files"]["pcb"]), report_path=tmp_path / "drc.json",
                     schematic_parity=False)
    # Unrouted board ⇒ unconnected nets + dangling GND stitch vias are expected
    # warnings (they clear once routed and the pours are filled). Assert no
    # ERROR-severity DRC violations — the gate is "no rule errors".
    errors = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errors == [], errors


# --- Phase 19 D1: datasheet_ref → precise-angle offset anchors --------------


def test_datasheet_ref_emits_offset_anchors():
    """A recipe with ``datasheet_ref`` compiles its companions to
    ``relative_offset_mm`` anchors (the D1 precise-angle path) with an explicit
    offset, ``orient=True`` (trace-length-optimal orientation toward the IC pin),
    and ``relative_pin`` set to that pin. Companions with no matching slot keep
    the side_hint anchor."""
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    import test_tps61235_2layer as t2  # noqa: E402

    t2._register()
    circ = parse_spec(t2._spec(), strict=True)
    compiled = compile_recipes(circ, ["tps61235_2layer"])
    fixed = compiled.constraints.fixed
    # the VOUT/SW/VIN companions all match Fig-39 slots → offset anchors
    for ref in ("C2", "C3", "C4", "L1", "C1"):
        c = fixed[ref]
        assert c.relative_offset_mm is not None, ref
        assert c.relative_pin is not None and c.orient, ref
        assert c.relative_to == "U1"
