"""Structure-driven decoupler orientation + the explicit ``decouples`` field.

A decoupling cap should sit PERPENDICULAR to its connection wire — the
bypassed pin's outward axis IS that wire's direction, so a pin on a
left/right chip edge wants a VERTICAL cap and a pin on a top/bottom edge
wants a HORIZONTAL cap, GND pin down (matches the hand-wired four_sided
reference). Which pin a cap bypasses is ambiguous from structure alone
(VCC is a global rail), so ``PartSpec.decouples`` lets a spec name the
target explicitly; the orientation pass binds straight to it.
"""
import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.sch.placement.decoupler_snap import (
    _parallel_gnd_outward_rotation,
    _perpendicular_cap_rotation,
)
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog

_FIX = Path(__file__).parent / "datasets" / "hand_authored_references" / "four_sided_chip"


def _spec():
    return json.loads((_FIX / "spec.json").read_text())


def _catalog(spec):
    return SymbolCatalog(preloaded=spec.get("_lib_symbols", {}))


def test_perpendicular_rule_axis():
    # Device:C pins are collinear; perpendicular to a horizontal wire is a
    # VERTICAL cap (rot 0/180), perpendicular to a vertical wire is a
    # HORIZONTAL cap (rot 90/270).
    spec = _spec()
    cat = _catalog(spec)
    pads = cat.pin_numbers("Device:C")
    gnd, sig = str(pads[0]), str(pads[1])
    horiz = _perpendicular_cap_rotation("Device:C", gnd, sig, 1.0, 0.0, cat)
    vert = _perpendicular_cap_rotation("Device:C", gnd, sig, 0.0, 1.0, cat)
    assert horiz in (0.0, 180.0)
    assert vert in (90.0, 270.0)


def test_parallel_gnd_outward_is_the_mirrored_gate_shape():
    """SR-128 — the x-mirrored-gate override: PARALLEL to the stub, GND OUTWARD.

    On the mirrored op-amp gate the perpendicular rule lays the V± bypass cap
    ACROSS a top/bottom-exiting supply pin, which crowds its caption against the
    over-top feedback resistor's. The override instead routes the cap along the
    stub so GND continues straight out — the hand reference's shape. Parallel to
    a VERTICAL wire is a vertical cap (rot 0/180), i.e. exactly the rotations the
    perpendicular rule REFUSES for that axis, so the two rules are disjoint.
    """
    spec = _spec()
    cat = _catalog(spec)
    pads = cat.pin_numbers("Device:C")
    gnd, sig = str(pads[0]), str(pads[1])

    up = _parallel_gnd_outward_rotation("Device:C", gnd, sig, 0.0, -1.0, cat)
    down = _parallel_gnd_outward_rotation("Device:C", gnd, sig, 0.0, 1.0, cat)
    assert up in (0.0, 180.0)
    assert down in (0.0, 180.0)
    # GND outward ⇒ the two senses pick OPPOSITE rotations (the cap flips so its
    # GND pin always points away from the consumer).
    assert up != down
    # Disjoint from the perpendicular rule on the same axis.
    assert _perpendicular_cap_rotation(
        "Device:C", gnd, sig, 0.0, 1.0, cat) in (90.0, 270.0)


def test_decouples_parses_and_validates():
    spec = _spec()
    for p in spec["parts"]:
        if p["ref"] == "C1":
            p["decouples"] = "U1.15"
    circuit = pcb_writer.parse_spec(spec, strict=False)
    c1 = next(p for p in circuit.parts if p.ref == "C1")
    assert c1.decouples == "U1.15"

    bad = _spec()
    for p in bad["parts"]:
        if p["ref"] == "C2":
            p["decouples"] = "U99"
    with pytest.raises(ValueError, match="U99"):
        pcb_writer.parse_spec(bad, strict=False)


