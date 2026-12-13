"""SR-391 i2c_pullup_pair — the equal-valued SDA/SCL pull-up pair, shipped
RECOGNIZER-ONLY (its candidate pose measured-declined; numbers in the
module docstring). These tests pin: the role+segment anchor, reachability
(peripheral pins on the bus are fine), the value-equality/same-rail
discriminators, the mandatory negatives (SR-391: straps, SPI pulls), the
lever boundary (nameless i2c_bidir_ports stays pullup_column's), and the
no-op emission contract.
"""
from __future__ import annotations

import copy

import pytest

from kicad_mcp.authoring.sch_gd.verification import golden

FX = "i2c_pullup_pair"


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
    from kicad_mcp.authoring.sch_gd.layer2_templates.i2c_pullup_pair import (
        I2cPullupPairPrimitive,
    )
    return I2cPullupPairPrimitive().detect(_ctx(spec))


def test_fixture_present():
    assert (golden.CORPUS / FX / "spec.json").exists()


# ---------------------------------------------------------------------------
# detection — reachability form + the live carrier
# ---------------------------------------------------------------------------

def test_detect_reachability_form():
    """The pull-ups share the bus with the peripheral J1 — recognized by
    reachability to the role pins, not adjacency (SR-391's constraint)."""
    (m,) = _detect(golden.load_spec(FX))
    assert (m.anchor.ref, m.anchor.pin) == ("U1", "3")
    assert set(m.member_refs) == {"R1", "R2"}
    assert m.meta["rail"] == "+3V3"
    assert m.meta["sda"]["net"] == "SDA" and m.meta["scl"]["net"] == "SCL"


def test_detect_bq25622_charger():
    """The live role-anchored carrier: vendor pin names, equal 10K pair."""
    (m,) = _detect(golden.load_spec("bq25622_charger"))
    assert m.meta["rail"] == "+3V3"
    assert {m.meta["sda"]["r_ref"], m.meta["scl"]["r_ref"]} == {"R1", "R2"}


def test_value_equality_across_spellings():
    """4k7 == 4.7k through parse_quantity — spelling must not split a pair."""
    spec = copy.deepcopy(golden.load_spec(FX))
    for p in spec["parts"]:
        if p["ref"] == "R2":
            p["value"] = "4.7k"
    (m,) = _detect(spec)
    assert set(m.member_refs) == {"R1", "R2"}


# ---------------------------------------------------------------------------
# containment — the SR-391-mandated negatives
# ---------------------------------------------------------------------------

def test_dont_fire_without_pin_names():
    spec = copy.deepcopy(golden.load_spec(FX))
    spec["_lib_symbols"] = {}
    for part in spec["parts"]:
        if part["ref"] == "U1":
            part["symbol"] = "Connector_Generic:Conn_01x07"
    assert _detect(spec) == []


def test_i2c_bidir_ports_stays_with_the_lever():
    """The nameless fixture (net names only) is pullup_column's — the
    deliberately-declined net-name fallback (SR-104 precedent)."""
    assert _detect(golden.load_spec("i2c_bidir_ports")) == []


def test_declines_spi_pulls():
    """Same two-Rs-to-a-rail shape on MISO/SCK named pins — no i2c role,
    no match (the SR-391-mandated SPI negative)."""
    spec = copy.deepcopy(golden.load_spec(FX))
    blob = spec["_lib_symbols"]["MCUI_SYM:MCUI"]
    spec["_lib_symbols"]["MCUI_SYM:MCUI"] = \
        blob.replace('"SDA"', '"MISO"').replace('"SCL"', '"SCK"')
    assert _detect(spec) == []


def test_declines_strap_pair():
    """Equal pulls on strap-role pins are SR-387's territory, not a pair
    (the SR-391-mandated strap negative)."""
    spec = copy.deepcopy(golden.load_spec(FX))
    blob = spec["_lib_symbols"]["MCUI_SYM:MCUI"]
    spec["_lib_symbols"]["MCUI_SYM:MCUI"] = \
        blob.replace('"SDA"', '"BOOT0"').replace('"SCL"', '"BOOT1"')
    assert _detect(spec) == []


def test_declines_unequal_values():
    spec = copy.deepcopy(golden.load_spec(FX))
    for p in spec["parts"]:
        if p["ref"] == "R2":
            p["value"] = "10k"
    assert _detect(spec) == []


def test_declines_split_rails():
    spec = copy.deepcopy(golden.load_spec(FX))
    spec["nets"].append({"name": "+1V8", "nodes": [["R2", "1"]]})
    for n in spec["nets"]:
        if n["name"] == "+3V3":
            n["nodes"] = [x for x in n["nodes"] if x != ["R2", "1"]]
    assert _detect(spec) == []


def test_declines_second_r_on_bus():
    """A second R on SDA (series into another domain / divider) changes
    the network — per-lane strictness declines."""
    spec = copy.deepcopy(golden.load_spec(FX))
    spec["parts"].append({
        "ref": "R9", "value": "100R", "symbol": "Device:R",
        "footprint": "Resistor_SMD:R_0402_1005Metric", "subsystem": "i2c",
        "sheet": "main", "at_mm": [126.0, 104.0], "purpose": "series R"})
    for n in spec["nets"]:
        if n["name"] == "SDA":
            n["nodes"].append(["R9", "1"])
    spec["nets"].append({"name": "SDA_ISO", "nodes": [["R9", "2"]]})
    assert _detect(spec) == []


# ---------------------------------------------------------------------------
# the recognizer-only contract
# ---------------------------------------------------------------------------

def test_emit_is_a_noop_everywhere():
    """The pose measured-declined (module docstring) — emission must stay
    empty so every fixture is byte-identical to pre-SR-391."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.i2c_pullup_pair import (
        I2cPullupPairPrimitive,
    )
    prim = I2cPullupPairPrimitive()
    for fx in (FX, "bq25622_charger"):
        ctx = _ctx(golden.load_spec(fx))
        for m in prim.detect(ctx):
            local = prim.emit(m, ctx)
            assert not local.placed_parts and not local.wires \
                and not local.labels and not local.handled_nets, fx


@pytest.mark.parametrize("fx", [FX])
def test_fixture_is_clean(fx):
    import tempfile
    from pathlib import Path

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
        d = diagnose(p, parse_spec(spec, strict=False))
    lex = tuple(d["lex"])
    assert (lex[0], lex[1]) == (0, 0), f"{fx} carries lethal/HARD: {lex}"
