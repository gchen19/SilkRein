"""Phase 17 E4 — TPS61235P/TPS61236P boost recipe (recipe library generalisation).

Transcribed from the datasheet (SLVSCK4A) §11 + Figure 39. A second recipe with a
*different* topology than BQ25622 (boost, not buck-boost charger) — different hot
loop (output caps VOUT↔PGND, not VBUS↔PMID), the inductor as a companion, and the
VQFN-HR pinout — exercises that the recipe format + binder generalise rather than
fitting one part.

The bind target is the TPS61235P circuit from the in-tree phase-11 ground truth
(``tests/datasets/phase_11/tier_b_switchers/tps61235p_qfn/ground_truth.json``),
with U1 pins addressed by their VQFN-HR numbers (so the recipe ``pin_map`` binds).
"""
from __future__ import annotations

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe, compile_recipes, library_recipe, library_recipes,
)

# TPS61235P boost (phase-11 ground truth), U1 pins by VQFN-HR number:
# PGND=1 SW=2 VIN=3 CC=4 AGND=5 FB=6 EN=7 INACT=8 VOUT=9.
_SPEC = {
    "parts": [
        {"ref": "U1", "value": "TPS61235P", "footprint": "VQFN-HR"},
        {"ref": "L1", "value": "2.2uH", "footprint": "L_0806"},
        {"ref": "C1", "value": "10uF", "footprint": "0603"},
        {"ref": "C2", "value": "22uF", "footprint": "0805"},
        {"ref": "C3", "value": "22uF", "footprint": "0805"},
        {"ref": "C4", "value": "22uF", "footprint": "0805"},
        {"ref": "R1", "value": "100k", "footprint": "0402"},
        {"ref": "C5", "value": "100pF", "footprint": "0402"},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["U1", "3"], ["U1", "7"], ["C1", "1"], ["L1", "1"]]},
        {"name": "SW", "nodes": [["U1", "2"], ["L1", "2"]]},
        {"name": "VOUT", "nodes": [["U1", "9"], ["U1", "6"],
                                   ["C2", "1"], ["C3", "1"], ["C4", "1"]]},
        {"name": "CC", "nodes": [["U1", "4"], ["R1", "1"], ["C5", "1"]]},
        {"name": "GND", "nodes": [["U1", "1"], ["U1", "5"], ["C1", "2"], ["C2", "2"],
                                  ["C3", "2"], ["C4", "2"], ["R1", "2"], ["C5", "2"]]},
    ],
}


def _circ():
    return parse_spec(_SPEC, strict=False)   # VQFN-HR not in the minimal catalog


def _bound():
    return bind_recipe(_circ(), library_recipe("tps61235"))[0]


def test_recipe_in_library():
    names = {r.name for r in library_recipes()}
    assert any("TPS61235" in n for n in names)
    r = library_recipe("tps61235")
    assert r.part_match.value_regex == "TPS6123[56]"
    assert r.hot_loop == ["VOUT", "PGND"]            # the boost output loop


def test_binds_boost_companions():
    b = _bound()
    assert b.ic_ref == "U1" and "TPS61235" in b.ic_value
    by = {}
    for c in b.companions:
        by.setdefault(c.net_role, set()).add(c.ref)
    assert by["VOUT"] == {"C2", "C3", "C4"}          # output caps = hot-loop caps
    assert by["VIN"] == {"C1"}                        # input decap
    assert by["SW"] == {"L1"}                         # the inductor (role=inductor → L*)
    # compensation cap + CC resistor (2026-06-09: the recipe anchors the CC
    # RC network near the IC — datasheet Fig 39 keeps FB/CC beside the IC,
    # away from the SW node)
    assert by["CC"] == {"C5", "R1"}
    assert not b.unresolved                           # every role resolves on this part


def test_hot_loop_is_output_loop():
    b = _bound()
    # the datasheet's critical boost loop: output caps between VOUT and PGND.
    assert b.hot_loop_nets == ["VOUT", "GND"]         # PGND → GND (ground-alias)


def test_keepout_and_pours():
    b = _bound()
    agg, victims = b.keepout_nets
    assert agg == "SW"
    assert "CC" in victims                            # control net kept off the switch node
    poured = {ps.net_role: net for ps, net in b.pours}
    assert poured["PGND"] == "GND"
    # Phase 17 T1: VOUT is poured as a local F.Cu *island* (Fig 39 output island),
    # not a board-wide plane — current-spreading copper hugging the output caps.
    vout = next(ps for ps, _net in b.pours if ps.net_role == "VOUT")
    assert vout.shape == "island" and vout.layers == ["F.Cu"] and vout.style == "solid"


def test_companion_anchor_pins_are_vqfn_numbers():
    # the SW/VOUT companions carry the IC's VQFN pad number (the D2 anchor target).
    b = _bound()
    sw = next(c for c in b.companions if c.net_role == "SW")
    vout = next(c for c in b.companions if c.net_role == "VOUT")
    assert sw.ic_pin == "2" and vout.ic_pin == "9"


def test_compiler_emits_continuity_correct_pour_stack():
    comp = compile_recipes(_circ(), ["tps61235"])
    assert set(comp.anchored_refs) >= {"C1", "C2", "C3", "C4", "C5", "L1"}
    assert comp.wants_keepout and comp.wants_pours
    by_net = {p["net"]: set(p["layers"]) for p in comp.pour_specs}
    # GND poured on In1 (adjacent to the F.Cu signal layer) + B.Cu (datasheet
    # bottom GND) — the continuity-correct 4-layer realization.
    assert by_net.get("GND") == {"In1.Cu", "B.Cu"}
    # SW/VOUT widening is now realized as per-net width overrides (the datasheet
    # "wide trace") — SW 0.4 mm, VOUT 0.6 mm.
    assert comp.width_overrides == {"SW": 0.4, "VOUT": 0.6}
