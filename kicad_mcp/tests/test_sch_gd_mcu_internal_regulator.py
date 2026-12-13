"""SR-393 mcu_internal_regulator — externals on int_reg-role pins.

Pins the family contract: role-anchored strict detection (STM32 VCAP pair,
Nordic DEC bank), per-net ownership (never GND, never a rail), the
bottom-nearest column ordering + two-row zigzag (both MEASURED: naive scan
order crossed sibling runs — an inter-net LETHAL; a flat glyph row chained
into a dense_anchor_cluster HARD), the decoupler arbitration (later-registered
motif wins — final pipeline positions are the motif's, not the snap's), and
the SR-385 DON'T-FIRE contract.
"""
from __future__ import annotations

import copy
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.verification import golden

VCAP, DEC = "mcu_vcap", "mcu_dec_bank"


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
    from kicad_mcp.authoring.sch_gd.layer2_templates.mcu_internal_regulator import (
        McuInternalRegulatorPrimitive)
    return McuInternalRegulatorPrimitive().detect(_ctx(spec))


@pytest.mark.parametrize("fx", [VCAP, DEC])
def test_fixture_present(fx):
    assert (golden.CORPUS / fx / "spec.json").exists()


# ---------------------------------------------------------------------------
# detection
# ---------------------------------------------------------------------------

def test_vcap_two_anchors():
    ms = _detect(golden.load_spec(VCAP))
    got = {(m.meta["net"], m.anchor.pin, m.member_refs) for m in ms}
    assert got == {("VCAP1", "3", ("C1",)), ("VCAP2", "4", ("C2",))}
    assert all(m.meta["l"] is None for m in ms)


def test_dec_bank_four_anchors():
    ms = _detect(golden.load_spec(DEC))
    assert {(m.meta["net"], m.member_refs[0]) for m in ms} == {
        ("DEC1", "C1"), ("DEC2", "C2"), ("DEC3", "C3"), ("DEC4", "C4")}


def test_columns_bottom_nearest():
    """MEASURED ordering rule: every drop from a higher pin's run must sit
    farther out than every run below it, or it crosses them (the naive scan
    order shipped an inter-net LETHAL on this very fixture). Bottom pin →
    column 0."""
    ms = {m.meta["net"]: m.meta["column_index"] for m in _detect(golden.load_spec(DEC))}
    # MCUDEC pins 1..4 top→bottom carry DEC1..DEC4 ⇒ DEC4 (bottom) nearest.
    assert ms == {"DEC4": 0, "DEC3": 1, "DEC2": 2, "DEC1": 3}


def test_dont_fire_without_pin_names():
    spec = copy.deepcopy(golden.load_spec(VCAP))
    spec["_lib_symbols"] = {}
    for part in spec["parts"]:
        if part["ref"] == "U1":
            part["symbol"] = "Connector_Generic:Conn_01x08"
    assert _detect(spec) == []


def test_declines_non_shunt_member():
    """STRICT: a resistor on a VCAP net (nothing real looks like that, but a
    netlist error might) declines the whole match rather than claiming the
    caps around it."""
    spec = copy.deepcopy(golden.load_spec(VCAP))
    spec["parts"].append({
        "ref": "R1", "value": "10k", "symbol": "Device:R",
        "footprint": "Resistor_SMD:R_0402_1005Metric", "subsystem": "int_reg",
        "sheet": "main", "at_mm": [104.0, 96.0], "purpose": "stray member"})
    for n in spec["nets"]:
        if n["name"] == "VCAP1":
            n["nodes"].append(["R1", "1"])
        if n["name"] == "GND":
            n["nodes"].append(["R1", "2"])
    ms = _detect(spec)
    assert {m.meta["net"] for m in ms} == {"VCAP2"}   # VCAP1 declined


def test_declines_cap_not_to_gnd():
    spec = copy.deepcopy(golden.load_spec(VCAP))
    for n in spec["nets"]:
        if n["name"] == "GND":
            n["nodes"] = [nd for nd in n["nodes"] if nd[0] != "C1"]
        if n["name"] == "+3V3":
            n["nodes"].append(["C1", "2"])   # cap to a rail, not GND
    ms = _detect(spec)
    assert {m.meta["net"] for m in ms} == {"VCAP2"}


# ---------------------------------------------------------------------------
# emission + arbitration
# ---------------------------------------------------------------------------

def test_emit_claims_only_int_reg_nets():
    from kicad_mcp.authoring.sch_gd.layer2_templates.mcu_internal_regulator import (
        McuInternalRegulatorPrimitive)
    prim = McuInternalRegulatorPrimitive()
    ctx = _ctx(golden.load_spec(DEC))
    handled = set()
    for m in prim.detect(ctx):
        loc = prim.emit(m, ctx)
        handled |= set(loc.handled_nets)
        assert all(w.net == m.meta["net"] for w in loc.wires)
    assert handled == {"DEC1", "DEC2", "DEC3", "DEC4"}
    assert "GND" not in handled and "+3V3" not in handled


def test_pipeline_positions_are_the_motifs_not_the_decoupler_snap():
    """SR-393's arbitration requirement: `_looks_like_decoupler` claims any
    GND-side cap, and the decoupler primitive fires FIRST (registration
    order) — the int_reg motif's overrides must win the merge (the
    oscillator's later-wins precedent). Verified end-to-end: the final
    pipeline positions equal the motif's emission mapped to the final chip
    placement — a zigzag row, columns bottom-nearest."""
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec

    res = run_on_spec(golden.load_spec(DEC))
    parts = {p.ref: p for p in (res.parts.values() if isinstance(res.parts, dict)
                                else res.parts)}
    u = parts["U1"].at_mm
    rel = {r: (round(parts[r].at_mm[0] - u[0], 2), round(parts[r].at_mm[1] - u[1], 2))
           for r in ("C1", "C2", "C3", "C4")}
    xs = {r: rel[r][0] for r in rel}
    # bottom-nearest: C4 (DEC4, bottom pin) nearest the chip; C1 farthest.
    assert xs["C4"] > xs["C3"] > xs["C2"] > xs["C1"]
    # two-row zigzag: odd columns one pitch deeper.
    ys = sorted({rel[r][1] for r in rel})
    assert len(ys) == 2 and abs(ys[1] - ys[0] - 7.62) < 0.01


@pytest.mark.parametrize("fx", ["mcu_reset_pullup", "boot_strap_pulldown"])
def test_silent_on_sibling_motif_fixtures(fx):
    """Role disjointness: reset/boot_strap-role pins never carry int_reg."""
    assert _detect(golden.load_spec(fx)) == []


# ---------------------------------------------------------------------------
# emitted-artifact quality
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fx", [VCAP, DEC])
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
