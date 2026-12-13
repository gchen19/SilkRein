"""Phase 17 C4 — TPS25810 USB Type-C source-controller recipe (library breadth).

A THIRD recipe with a topology unlike the BQ25622 buck-boost and the TPS61235
boost: a power SWITCH with no inductor / no SW node. The internal switch connects
IN1 -> OUT, so the critical loop is the INPUT bypass cap (IN1 <-> GND), not an
output/switch loop — exercising that the recipe format + binder generalise to a
different class of part. Transcribed from the datasheet (SLVSCR1C) section 10 +
Figure 29.

⭐ It is also the part the C0 review wanted for the **between-pins (T5b)** lever: the
100-kΩ current-set resistor bridges **REF (pin 10) and REF_RTN (pin 9) — two
genuinely ADJACENT bottom-edge pins** ("trace routing between REF and REF_RTN
should be as short as possible"), the clean edge-collinear showcase the real
RWL0009A lacks (its VIN/PGND are diagonal).
"""
from __future__ import annotations

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe, compile_recipes, library_recipe, library_recipes,
)

# TPS25810 RVC 20-pin WQFN, U1 pins by datasheet number:
# FAULT=1 IN1=2,3 IN2=4 AUX=5 EN=6 CHG=7 CHG_HI=8 REF_RTN=9 REF=10
# CC1=11 GND=12 CC2=13 OUT=14,15 DEBUG=16 AUDIO=17 POL=18 UFP=19 LD_DET=20.
_SPEC = {
    "parts": [
        {"ref": "U1", "value": "TPS25810RVC", "footprint": "WQFN-20"},
        {"ref": "C1", "value": "120uF", "footprint": "1210"},   # IN1 bulk
        {"ref": "C2", "value": "10uF", "footprint": "0805"},    # IN1 decouple
        {"ref": "C3", "value": "10uF", "footprint": "0805"},    # OUT (near receptacle)
        {"ref": "R1", "value": "100k", "footprint": "0402"},    # REF current-set
        {"ref": "R2", "value": "100k", "footprint": "0402"},    # FAULT pull-up
    ],
    "nets": [
        {"name": "IN1", "nodes": [["U1", "2"], ["U1", "3"], ["C1", "1"], ["C2", "1"]]},
        {"name": "OUT", "nodes": [["U1", "14"], ["U1", "15"], ["C3", "1"]]},
        {"name": "REF", "nodes": [["U1", "10"], ["R1", "1"]]},
        {"name": "REF_RTN", "nodes": [["U1", "9"], ["R1", "2"]]},
        {"name": "FAULT", "nodes": [["U1", "1"], ["R2", "1"]]},
        {"name": "VPU", "nodes": [["U1", "5"], ["R2", "2"]]},   # pull-up to the AUX rail
        {"name": "GND", "nodes": [["U1", "12"], ["C1", "2"], ["C2", "2"], ["C3", "2"]]},
    ],
}


def _circ():
    return parse_spec(_SPEC, strict=False)   # WQFN-20 not in the minimal catalog


def _bound():
    return bind_recipe(_circ(), library_recipe("tps25810"))[0]


def test_recipe_in_library():
    names = {r.name for r in library_recipes()}
    assert any("TPS25810" in n for n in names)
    r = library_recipe("tps25810")
    assert r.part_match.value_regex == "TPS25810"
    assert r.hot_loop == ["IN1", "GND"]              # input bypass loop (a switch)


def test_binds_switch_companions():
    b = _bound()
    assert b.ic_ref == "U1" and "TPS25810" in b.ic_value
    by: dict[str, set] = {}
    for c in b.companions:
        by.setdefault(c.net_role, set()).add(c.ref)
    assert by["IN1"] == {"C1", "C2"}                 # input bulk + decouple (hot loop)
    assert by["OUT"] == {"C3"}                        # output cap near the receptacle
    assert by["REF"] == {"R1"}                        # current-set resistor (R prefix)
    assert by["FAULT"] == {"R2"}                      # open-drain pull-up (R prefix)
    assert not b.unresolved                           # every role resolves on this part


def test_hot_loop_is_input_loop():
    """A power switch's critical loop is the INPUT bypass cap (IN1<->GND), not an
    output loop — the recipe captures the different topology."""
    assert _bound().hot_loop_nets == ["IN1", "GND"]   # GND via the ground-alias


def test_ref_resistor_bridges_adjacent_pins():
    """The headline T5b showcase: the current-set resistor is anchored BETWEEN two
    truly edge-adjacent pins — REF (10) and REF_RTN (9) — the clean between-pins
    case the diagonal RWL0009A could not provide."""
    b = _bound()
    r1 = next(c for c in b.companions if c.ref == "R1")
    assert r1.ic_pin == "10"                          # REF
    assert r1.between_pin == "9"                      # REF_RTN (pin_map authoritative)
    assert r1.between_net == "REF_RTN"
    # 9 and 10 are consecutive WQFN pins on the same (bottom) edge → adjacent.
    assert abs(int(r1.ic_pin) - int(r1.between_pin)) == 1


def test_resistor_role_prefix_picks_R_not_C():
    """``role: resistor`` / ``pullup`` filter to an R-prefix part — so the REF
    companion binds the resistor R1, never a cap that happens to share the net."""
    from kicad_mcp.authoring.recipes.schema import COMPANION_ROLE_PREFIX
    assert COMPANION_ROLE_PREFIX["resistor"] == "R"
    assert COMPANION_ROLE_PREFIX["pullup"] == "R"


def test_pours_ground_plane():
    b = _bound()
    poured = {ps.net_role: net for ps, net in b.pours}
    assert poured["GND"] == "GND"                     # the bottom GND plane
    gnd = next(ps for ps, _net in b.pours if ps.net_role == "GND")
    assert gnd.layers == ["B.Cu"]


def test_compiler_anchors_and_widens():
    comp = compile_recipes(_circ(), ["tps25810"])
    assert set(comp.anchored_refs) >= {"C1", "C2", "C3", "R1"}
    # the VBUS power paths (IN1 / OUT) widen to 0.6 mm (the datasheet "wide traces").
    assert comp.width_overrides == {"IN1": 0.6, "OUT": 0.6}
