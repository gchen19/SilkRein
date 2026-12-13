"""SR-387 boot_strap — role-anchored MCU boot/mode strap recognizer.

The highest-FP-risk motif in the MCU family: a lone resistor to a rail is
also an I2C pull-up, a reset pull-up, an LED bias, and an address strap.
These tests pin the containment: the SR-385 ``boot_strap`` pin-role is the
MANDATORY anchor, membership is strict, and the cross-exclusions against
por_rc/mcu_reset and rc_lowpass hold in BOTH directions.
"""
from __future__ import annotations

import copy
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.verification import golden

PD, PU, BTN = "boot_strap_pulldown", "boot_strap_pullup", "boot_strap_button"
ALL = (PD, PU, BTN)


def _ctx(spec: dict):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.geometry import pin_world_position
    from kicad_mcp.authoring.sch_gd._util import _assign_extra_units, _catalog_for
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext

    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circuit.parts}
    try:
        _assign_extra_units(parts, circuit, catalog)
    except Exception:
        pass

    def pin_world(ref, pad):
        p = parts.get(ref)
        if p is None:
            return None
        try:
            return pin_world_position(p, pad, catalog)
        except Exception:
            return None

    return TemplateContext(
        circuit=circuit, catalog=catalog, part_at=parts, pin_world=pin_world,
        symbol_of=lambda r: parts[r].symbol if r in parts else None)


def _detect(spec):
    from kicad_mcp.authoring.sch_gd.layer2_templates.boot_strap import BootStrapPrimitive
    return BootStrapPrimitive().detect(_ctx(spec))


@pytest.mark.parametrize("fx", ALL)
def test_fixture_present(fx):
    assert (golden.CORPUS / fx / "spec.json").exists()


# ---------------------------------------------------------------------------
# detection
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fx,direction,members,far", [
    (PD, "down", {"R1"}, "GND"),
    (PU, "up", {"R1"}, "+3V3"),
    (BTN, "down", {"R1", "SW1"}, "GND"),
])
def test_detect(fx, direction, members, far):
    (m,) = _detect(golden.load_spec(fx))
    assert m.meta["direction"] == direction
    assert set(m.member_refs) == members
    assert m.meta["far_net"] == far
    assert (m.anchor.ref, m.anchor.pin) == ("U1", "2")   # BOOT0 by role
    assert m.meta["strap_net"] == "BOOT0"


def test_button_forces_opposite_level():
    (m,) = _detect(golden.load_spec(BTN))
    assert m.meta["sw_ref"] == "SW1"
    assert m.meta["sw_far_net"] == "+3V3"   # pull-down strap, button to rail


# ---------------------------------------------------------------------------
# emission
# ---------------------------------------------------------------------------

def _emit(fx):
    from kicad_mcp.authoring.sch_gd.layer2_templates.boot_strap import BootStrapPrimitive
    prim = BootStrapPrimitive()
    ctx = _ctx(golden.load_spec(fx))
    (m,) = prim.detect(ctx)
    return m, prim.emit(m, ctx), ctx


@pytest.mark.parametrize("fx,placed", [(PD, {"R1"}), (PU, {"R1"}),
                                       (BTN, {"R1", "SW1"})])
def test_emit_claims_only_strap_net(fx, placed):
    _, local, _ = _emit(fx)
    assert local.handled_nets == frozenset({"BOOT0"})
    assert set(local.placed_parts) == placed
    assert local.wires and all(w.net == "BOOT0" for w in local.wires)


def test_emit_direction_updown():
    """Pull-down R sits BELOW the strap run (GND under it); pull-up R sits
    ABOVE (rail glyph on top). Sheet Y grows downward."""
    _, down, ctx_d = _emit(PD)
    node_y = ctx_d.pin_world("U1", "2")[1]
    assert down.placed_parts["R1"][0][1] > node_y
    _, up, _ = _emit(PU)
    assert up.placed_parts["R1"][0][1] < node_y


def test_emit_button_opposite_side_of_r():
    _, local, _ = _emit(BTN)
    (rx, ry), _ = local.placed_parts["R1"]
    (sx, sy), _ = local.placed_parts["SW1"]
    run_y = (ry + sy) / 2  # R below, SW above => run between them
    assert ry > run_y > sy
    assert sx != rx        # its own junction, staggered outward


# ---------------------------------------------------------------------------
# containment — the reason this motif is role-gated
# ---------------------------------------------------------------------------

def test_dont_fire_without_pin_names():
    spec = copy.deepcopy(golden.load_spec(PD))
    spec["_lib_symbols"] = {}
    for part in spec["parts"]:
        if part["ref"] == "U1":
            part["symbol"] = "Connector_Generic:Conn_01x08"
    assert _detect(spec) == []


def test_declines_i2c_pullup():
    """A pull-up on a pin whose role is i2c (SDA), not boot_strap — the
    single most-confusable shape. Role gate must decline."""
    spec = copy.deepcopy(golden.load_spec(PU))
    # Rename the strap pin: BOOT0 -> SDA in the symbol blob and the nets.
    spec["_lib_symbols"]["MCU8_SYM:MCU8"] = \
        spec["_lib_symbols"]["MCU8_SYM:MCU8"].replace('"BOOT0"', '"SDA"')
    assert _detect(spec) == []


def test_declines_reset_pullup():
    """NRST pull-ups belong to mcu_reset/por_rc — cross-exclusion, direction 1."""
    assert _detect(golden.load_spec("mcu_reset_pullup")) == []
    assert _detect(golden.load_spec("mcu_reset_button")) == []


def test_por_rc_declines_strap_fixtures():
    """Cross-exclusion, direction 2: por_rc must not claim a strap net (no
    shunt C to GND on it; the strap R is not a POR network)."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.por_rc import PorRcPrimitive
    for fx in ALL:
        assert PorRcPrimitive().detect(_ctx(golden.load_spec(fx))) == [], fx


def test_declines_series_peripheral_on_strap_net():
    """Espressif-style series R into a peripheral sharing the strap pin: the
    strap net carries an extra IC pin => strict membership declines. This is
    the shape SR-387 warns 'will look like a strap when it is a signal path'."""
    spec = copy.deepcopy(golden.load_spec(PD))
    spec["parts"].append({
        "ref": "J1", "value": "HDR", "symbol": "Connector_Generic:Conn_01x02",
        "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
        "subsystem": "boot_strap", "sheet": "main", "at_mm": [100.0, 100.0],
        "purpose": "peripheral/header sharing the strap net"})
    for net in spec["nets"]:
        if net["name"] == "BOOT0":
            net["nodes"].append(["J1", "1"])
    assert _detect(spec) == []


def test_declines_divider_strap():
    """Two Rs on the strap net (a level-setting divider) is a different
    network — strict membership declines rather than claiming half of it."""
    spec = copy.deepcopy(golden.load_spec(PD))
    spec["parts"].append({
        "ref": "R2", "value": "10k", "symbol": "Device:R",
        "footprint": "Resistor_SMD:R_0402_1005Metric", "subsystem": "boot_strap",
        "sheet": "main", "at_mm": [108.0, 84.0], "purpose": "divider top"})
    for net in spec["nets"]:
        if net["name"] == "BOOT0":
            net["nodes"].append(["R2", "1"])
        if net["name"] == "+3V3":
            net["nodes"].append(["R2", "2"])
    assert _detect(spec) == []


# ---------------------------------------------------------------------------
# emitted-artifact quality
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fx", ALL)
def test_fixture_is_clean(fx):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose

    spec = golden.load_spec(fx)
    res = run_on_spec(spec)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "c.kicad_sch"
        p.write_text(serialize(res.geometry, res.parts, res.catalog,
                               **golden.SERIALIZE_KW))
        lex = tuple(diagnose(p, parse_spec(spec, strict=False))["lex"])
    assert lex[:2] == (0, 0), f"{fx} carries lethal/HARD: {lex}"
