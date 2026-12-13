"""SR-2990: tps65263's recipe placement half lost to plain ``infer_decouples`` on
every hot-loop axis.

The cause was the binding, not the placer. TPS65263 has one input rail. VIN (29),
PVIN1 (28), PVIN2 (12), PVIN3 (13) and the three EN pins all sit on the VIN net,
and the recipe declares one input ``decouple`` per channel (PVIN1/2/3). Before
the fix:

* every PVINn spec anchored to the net's FIRST pin, 29, on the top edge. That
  includes CH2's and CH3's, whose pins are on the bottom edge;
* every spec fanned out to all three input caps, and the compiler keeps the
  first spec per part. So C4/C5/C6 were all CH1's caps, at pin 29 with hint
  ``E``, and CH2/CH3 had no input cap;
* the grader measured all three against pin 29, so it never saw this.

A second defect was in the recipe data. PVIN1's hint was ``E`` and PVIN2's was
``W``, but both pins sit on the N/S edges, so the hints pushed the input caps
sideways, away from the PVIN/PGND pin pairs they have to straddle.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.recipes import bind_recipe, library_recipe, load_recipe
from kicad_mcp.authoring.recipes.binder import _ic_pad_geometry, _pin_natural_edge

FX = Path(__file__).parent / "datasets/hand_authored_references/tps65263"


def _spec() -> dict:
    spec = json.loads((FX / "spec.json").read_text())
    spec.setdefault("board", {"layers": 4, "fab_profile": "jlcpcb_4layer"})
    return spec


def _input_caps(bound) -> dict[str, list[tuple[str, str, str | None]]]:
    out: dict[str, list] = {}
    for bc in bound.companions:
        if bc.net == "VIN" and bc.role == "decouple":
            out.setdefault(bc.ref, []).append((bc.net_role, bc.ic_pin, bc.side_hint))
    return out


def test_each_channel_gets_its_own_input_cap_at_its_own_pvin_pin():
    """Gold board: C4 to CH1 (PVIN1 = 28), C5 to CH2 (PVIN2 = 12), C6 to CH3
    (PVIN3 = 13), each bound exactly once. Before SR-2990 each cap was bound
    three times, every time to pin 29."""
    caps = _input_caps(bind_recipe(_spec(), library_recipe("tps65263"))[0])
    assert {ref: [(r, p) for r, p, _h in v] for ref, v in caps.items()} == {
        "C4": [("PVIN1", "28")], "C5": [("PVIN2", "12")], "C6": [("PVIN3", "13")]}


def test_input_cap_hints_face_their_own_pins_edge():
    """Each PVINn cap has to straddle PVINn and PGNDn, which are adjacent pads on
    the same package edge. So its hint must be that edge, not a perpendicular one."""
    from kicad_mcp.authoring.circuit_to_netgraph import circuit_to_netgraph
    from kicad_mcp.authoring.pcb_writer import parse_spec
    circ = parse_spec(_spec())
    geom = _ic_pad_geometry(circuit_to_netgraph(circ), "U1")
    rec = library_recipe("tps65263")
    for c in rec.companions:
        if c.net_role.startswith("PVIN") and c.role == "decouple":
            edge = _pin_natural_edge(geom, rec.pin_map[c.net_role])
            pgnd_edge = _pin_natural_edge(geom, rec.pin_map["PGND" + c.net_role[-1]])
            assert edge == pgnd_edge == c.side_hint, (c.net_role, edge, c.side_hint)


def _two_roles_one_net(extra: list[dict]) -> object:
    return load_recipe({
        "part_match": {"value_regex": "TPS65263"},
        "pin_map": {"PVIN1": "28", "PVIN3": "13"},
        # hinted, so the un-hinted MCU fan-across-pins path stays out of it
        "companions": [{"net_role": "PVIN1", "role": "decouple", "side_hint": "N"},
                       {"net_role": "PVIN3", "role": "decouple", "side_hint": "S"},
                       *extra],
    })


def test_distinct_roles_on_one_net_share_its_parts_round_robin():
    """Two roles on one net with three caps: the roles alternate (C4, C6 and C5),
    and no cap is dropped or bound twice."""
    caps = _input_caps(bind_recipe(_spec(), _two_roles_one_net([]))[0])
    assert caps == {"C4": [("PVIN1", "28", "N")], "C5": [("PVIN3", "13", "S")],
                    "C6": [("PVIN1", "28", "N")]}


def test_a_repeated_role_keeps_the_split_rail_partition():
    """A role that is declared twice stays with the older per-``net_role``
    partition and is left out of the shared-net share. Here PVIN1 has two slots
    and PVIN3 is the only shared-net role, so PVIN3 fans out to every cap as
    before."""
    rec = _two_roles_one_net([{"net_role": "PVIN1", "role": "decouple",
                               "side_hint": "N"}])
    caps = _input_caps(bind_recipe(_spec(), rec)[0])
    assert {ref: sorted(r for r, _p, _h in v) for ref, v in caps.items()} == {
        "C4": ["PVIN1", "PVIN3"], "C5": ["PVIN1", "PVIN3"], "C6": ["PVIN3"]}


@pytest.fixture(scope="module")
def arms(tmp_path_factory):
    """The census's bare and placement arms at member 0, which is the shipped
    config, graded against the bound full recipe, as
    ``scripts/recipe_margin_census.py`` grades them."""
    from kicad_mcp.authoring import build_project
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.recipes import grade_recipe_compliance
    from kicad_mcp.authoring.recipes.halves import split_recipe
    spec = _spec()
    circ = parse_spec(spec)
    rec = library_recipe("tps65263")
    bound = bind_recipe(circ, rec)[0]
    work = tmp_path_factory.mktemp("b2990")
    out = {}
    for arm, r in (("bare", None), ("placement", split_recipe(rec, "placement"))):
        res = build_project(spec, work / arm, project_name="p", schematic=False,
                            place_board=True,
                            layout_recipes=[r] if r is not None else None)
        out[arm] = grade_recipe_compliance(res["files"]["pcb"], bound, circ)
    return out


def test_placement_half_beats_inference_on_the_hot_loop(arms):
    """The SR-2990 row. Before the fix, member 0 measured placement 146.4 nH against
    bare 117.3 nH, and area 28.9 mm² against 23.4 mm². After it, 70.8 nH against
    121.0 nH, and 9.2 mm² against 19.4 mm². The floor asserted here is +20 % on
    both axes, which is well outside the census's ±8 % nuisance band."""
    bare, plc = arms["bare"], arms["placement"]
    assert plc.hot_loop_placement_inductance_nh < 0.8 * bare.hot_loop_placement_inductance_nh
    assert plc.hot_loop_area_mm2 < 0.8 * bare.hot_loop_area_mm2


def test_every_input_cap_lands_near_its_own_pvin_pin(arms):
    """Before the fix, C4/C5/C6 landed 8.8 / 6.9 / 5.2 mm from their anchor.
    After it they land 1.9 / 4.1 / 3.1 mm away. The bottom edge holds CH2 and
    CH3 together, so it is crowded."""
    dist = {cg.ref: cg.pin_to_cap_mm for cg in arms["placement"].companions
            if cg.on_hot_loop}
    assert set(dist) == {"C4", "C5", "C6"}
    assert max(dist.values()) < 5.0, dist
