"""Phase 17 D5 — explicit per-net / per-layer pour specs.

Generalises pour generation from "GND plane + optional power plane" to an
explicit ``pour_specs:[{net, layers, style}]`` list, so the datasheet plane
stack (PGND on In2 + B.Cu, SW island on In3, SYS on F.Cu) is expressible — and
wires the recipe's ``pours`` through it.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
from kicad_mcp.authoring.recipes import compile_recipes

FIXTURE = (Path(__file__).parent / "datasets/hand_authored_references"
           / "bq25622_charger/spec.json")


def _spec(layers: int = 4) -> dict:
    spec = json.loads(FIXTURE.read_text())
    spec["board"] = {"layers": layers, "fab_profile": f"jlcpcb_{layers}layer"}
    return spec


def _zones(pcb_text: str) -> list[tuple[str, str]]:
    """(net_name, layer) for every emitted zone."""
    return [(m.group(2), m.group(3)) for m in re.finditer(
        r'\(zone\s*\n\s*\(net (\d+)\)\s*\n\s*\(net_name "([^"]*)"\)\s*\n\s*\(layer "([^"]+)"',
        pcb_text)]


# --- build_pcb pour_specs --------------------------------------------------


def test_pour_specs_emit_per_net_per_layer(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    build_pcb(parse_spec(_spec()), pcb, place_board=True, pour_specs=[
        {"net": "GND", "layers": ["In2.Cu", "B.Cu"]},
        {"net": "SYS", "layers": ["F.Cu"]},
    ])
    zones = set(_zones(pcb.read_text()))
    assert zones == {("GND", "In2.Cu"), ("GND", "B.Cu"), ("SYS", "F.Cu")}


def test_pour_specs_skip_unknown_net_and_missing_layer(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    res = build_pcb(parse_spec(_spec(4)), pcb, place_board=True, pour_specs=[
        {"net": "GND", "layers": ["In2.Cu"]},
        {"net": "NOSUCH", "layers": ["F.Cu"]},        # net not in circuit
        {"net": "+3V3", "layers": ["In3.Cu"]},        # In3 absent on a 4-layer board
    ])
    zones = _zones(pcb.read_text())
    assert ("GND", "In2.Cu") in zones
    skipped = {(s["net"], s["reason"]) for s in res["pour_skipped"]}
    assert ("NOSUCH", "unknown-net") in skipped
    assert ("+3V3", "layer-not-on-board") in skipped


def test_pour_specs_style_solid_vs_thermal(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    build_pcb(parse_spec(_spec()), pcb, place_board=True, pour_specs=[
        {"net": "GND", "layers": ["B.Cu"], "style": "solid"},
    ])
    # a solid pour ties pads with a direct connect (no thermal spokes).
    t = pcb.read_text()
    assert "(connect_pads" in t


def test_pour_specs_precedence_over_generate_pours(tmp_path):
    # pour_specs wins; the generic GND-plane strategy is not also emitted.
    pcb = tmp_path / "b.kicad_pcb"
    build_pcb(parse_spec(_spec()), pcb, place_board=True,
              generate_pours=True, pour_power_planes=True,
              pour_specs=[{"net": "SYS", "layers": ["F.Cu"]}])
    assert set(_zones(pcb.read_text())) == {("SYS", "F.Cu")}


def test_pour_specs_default_off_byte_identical(tmp_path):
    a = tmp_path / "a.kicad_pcb"
    b = tmp_path / "b.kicad_pcb"
    build_pcb(parse_spec(_spec()), a, place_board=True)
    build_pcb(parse_spec(_spec()), b, place_board=True, pour_specs=None)
    assert a.read_bytes() == b.read_bytes()
    assert "(zone" not in a.read_text()


# --- recipe → pour_specs ---------------------------------------------------


def test_compile_recipes_resolves_pour_specs():
    comp = compile_recipes(parse_spec(_spec()), ["bq25622"])
    by_net = {p["net"]: set(p["layers"]) for p in comp.pour_specs}
    # Route-flow fix 2026-06-16: PGND (ground-alias) → GND on In1 + B.Cu. SYS is
    # now a POST-route local_power_pour island (not a build-time pour_spec); SW
    # unresolved (no SW net on the fixture) ⇒ dropped.
    assert by_net.get("GND") == {"In1.Cu", "B.Cu"}
    assert "SYS" not in by_net
    assert "SW" not in by_net


def test_build_project_realises_datasheet_plane_stack(tmp_path):
    res = build_project(_spec(), tmp_path / "p", project_name="bq",
                        place_board=True, layout_recipes=["bq25622"])
    zones = set(_zones(Path(res["files"]["pcb"]).read_text()))
    # Route-flow fix 2026-06-16: the datasheet stack is PGND on In1 + B.Cu (SYS
    # moved from a build-time F.Cu plane — which walled the IC pad ring — to a
    # post-route local_power_pour island).
    assert ("GND", "In1.Cu") in zones
    assert ("GND", "B.Cu") in zones
    assert ("SYS", "F.Cu") not in zones
    assert res["layout_recipes"]["pour_specs"]
