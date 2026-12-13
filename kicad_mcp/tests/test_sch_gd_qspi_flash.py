"""SR-394 qspi_flash — MCU + external quad-SPI flash block recognizer.

The first motif that deliberately relaxes the family's whole-net strictness
to PER-BRANCH strictness (the CS net legitimately carries a pull-up and the
RP2040 BOOTSEL series arm), and the owner of the shared QSPI_SS node that
SR-387 explicitly deferred here. These tests pin: the quad requirement (a
dual DIN/DOUT port must decline), the per-branch containment, both
directions of the boot_strap co-ownership contract, and the label-bus
emission (labels justified OUTWARD — the SR-192 S0 KiCad justify rule).
"""
from __future__ import annotations

import copy
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.verification import golden

QUAD, BOOTSEL = "qspi_flash_quad", "qspi_flash_bootsel"
ALL = (QUAD, BOOTSEL)
BUS_NETS = {"QSPI_SS", "QSPI_SCLK", "QSPI_SD0", "QSPI_SD1",
            "QSPI_SD2", "QSPI_SD3"}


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
    from kicad_mcp.authoring.sch_gd.layer2_templates.qspi_flash import QspiFlashPrimitive
    return QspiFlashPrimitive().detect(_ctx(spec))


def _emit(fx):
    from kicad_mcp.authoring.sch_gd.layer2_templates.qspi_flash import QspiFlashPrimitive
    prim = QspiFlashPrimitive()
    ctx = _ctx(golden.load_spec(fx))
    (m,) = prim.detect(ctx)
    return m, prim.emit(m, ctx), ctx


@pytest.mark.parametrize("fx", ALL)
def test_fixture_present(fx):
    assert (golden.CORPUS / fx / "spec.json").exists()


# ---------------------------------------------------------------------------
# detection
# ---------------------------------------------------------------------------

def test_detect_quad():
    (m,) = _detect(golden.load_spec(QUAD))
    assert (m.anchor.ref, m.anchor.pin) == ("U1", "3")   # QSPI_SS by role
    assert m.meta["flash_ref"] == "U2"
    assert m.meta["cs_net"] == "QSPI_SS"
    assert m.meta["flash_cs_pad"] == "1"                 # W25Q CS# pad
    assert m.meta["r_pu"]["ref"] == "R1"
    assert m.meta["r_pu"]["far_net"] == "+3V3"
    assert m.meta["r_series"] is None and m.meta["sw"] is None
    assert set(m.member_refs) == {"R1"}
    assert [b[0] for b in m.meta["bus"]] == [
        "QSPI_SCLK", "QSPI_SD0", "QSPI_SD1", "QSPI_SD2", "QSPI_SD3"]


def test_detect_bootsel():
    (m,) = _detect(golden.load_spec(BOOTSEL))
    assert m.meta["r_pu"] is None                        # RP2040: pull-up DNF
    assert m.meta["r_series"]["ref"] == "R1"
    assert m.meta["r_series"]["far_net"] == "BOOTSEL"
    assert m.meta["sw"]["ref"] == "SW1"
    assert m.meta["sw"]["far_net"] == "GND"              # button forces low
    assert set(m.member_refs) == {"R1", "SW1"}


# ---------------------------------------------------------------------------
# emission — the label bus + the CS branch
# ---------------------------------------------------------------------------

def test_emit_quad_label_bus():
    _, local, _ = _emit(QUAD)
    assert local.handled_nets == frozenset(BUS_NETS)
    assert set(local.placed_parts) == {"R1"}
    # 5 strict point-to-point nets get a label at BOTH tips; CS gets the MCU
    # tip label + the run-end label on the flash-side island (without which
    # the netlist would split the CS net in two).
    per_net = {n: 0 for n in BUS_NETS}
    for lab in local.labels:
        per_net[lab.net] += 1
    assert per_net == {n: 2 for n in BUS_NETS}
    assert local.wires and all(w.net == "QSPI_SS" for w in local.wires)


def test_emit_labels_justified_outward():
    """KiCad takes horizontal-label text direction from JUSTIFY, not rot-180
    (SR-192 S0) — a default-justify left-edge label draws INWARD across its
    own pin text. Every emitted label must carry an explicit justify."""
    for fx in ALL:
        _, local, _ = _emit(fx)
        for lab in local.labels:
            if int(lab.rotation) == 180:             # leftward text
                assert lab.justify == "right", (fx, lab)
            else:                                    # rightward: default left
                assert lab.justify == "", (fx, lab)


def test_emit_bootsel_branch():
    _, local, ctx = _emit(BOOTSEL)
    assert local.handled_nets == frozenset(BUS_NETS | {"BOOTSEL"})
    assert set(local.placed_parts) == {"R1", "SW1"}
    assert {w.net for w in local.wires} == {"QSPI_SS", "BOOTSEL"}
    # The branch column rises ABOVE the CS run (sheet Y grows down): run at
    # the flash CS pin row, R above it, button above the R.
    run_y = ctx.pin_world("U2", "1")[1]
    (rx, ry), _ = local.placed_parts["R1"]
    (sx, sy), _ = local.placed_parts["SW1"]
    assert ry < run_y and sy < ry
    assert sx == rx                                  # one column


# ---------------------------------------------------------------------------
# containment — the quad requirement + per-branch strictness
# ---------------------------------------------------------------------------

def test_dont_fire_without_pin_names():
    spec = copy.deepcopy(golden.load_spec(QUAD))
    spec["_lib_symbols"] = {}
    for part in spec["parts"]:
        if part["ref"] == "U1":
            part["symbol"] = "Connector_Generic:Conn_01x10"
        if part["ref"] == "U2":
            part["symbol"] = "Connector_Generic:Conn_01x08"
    assert _detect(spec) == []


def test_declines_dual_spi():
    """A dual DIN/DOUT port (kit's MCF5213 QSPI) is a peripheral bus, not a
    code-storage quad flash — the SR-394 quad requirement declines it."""
    spec = copy.deepcopy(golden.load_spec(QUAD))
    blob = spec["_lib_symbols"]["MCUQ_SYM:MCUQ"]
    blob = blob.replace('"QSPI_SD2"', '"PB2"').replace('"QSPI_SD3"', '"PB3"')
    spec["_lib_symbols"]["MCUQ_SYM:MCUQ"] = blob
    assert _detect(spec) == []


def test_declines_third_consumer_on_data_net():
    spec = copy.deepcopy(golden.load_spec(QUAD))
    spec["parts"].append({
        "ref": "J1", "value": "HDR", "symbol": "Connector_Generic:Conn_01x02",
        "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
        "subsystem": "qspi", "sheet": "main", "at_mm": [100.0, 100.0],
        "purpose": "third consumer on a data net"})
    for net in spec["nets"]:
        if net["name"] == "QSPI_SD0":
            net["nodes"].append(["J1", "1"])
    assert _detect(spec) == []


def test_declines_extra_passive_on_cs():
    """Per-branch strictness: the CS net tolerates the pull-up and the
    BOOTSEL series arm, and NOTHING else — a shunt C declines the match."""
    spec = copy.deepcopy(golden.load_spec(QUAD))
    spec["parts"].append({
        "ref": "C9", "value": "1nF", "symbol": "Device:C",
        "footprint": "Capacitor_SMD:C_0402_1005Metric", "subsystem": "qspi",
        "sheet": "main", "at_mm": [140.0, 100.0], "purpose": "stray shunt"})
    for net in spec["nets"]:
        if net["name"] == "QSPI_SS":
            net["nodes"].append(["C9", "1"])
        if net["name"] == "GND":
            net["nodes"].append(["C9", "2"])
    assert _detect(spec) == []


def test_declines_series_r_into_peripheral():
    """The series arm is a BUTTON arm: series R into anything but a
    momentary switch (Espressif-style series R to a header/peripheral)
    declines — that shape is a signal path, not a strap."""
    spec = copy.deepcopy(golden.load_spec(BOOTSEL))
    for part in spec["parts"]:
        if part["ref"] == "SW1":
            part["symbol"] = "Connector_Generic:Conn_01x02"
    assert _detect(spec) == []


# ---------------------------------------------------------------------------
# co-ownership of the shared QSPI_SS node (SR-387's documented deferral)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fx", ALL)
def test_boot_strap_stays_silent(fx):
    from kicad_mcp.authoring.sch_gd.layer2_templates.boot_strap import BootStrapPrimitive
    assert BootStrapPrimitive().detect(_ctx(golden.load_spec(fx))) == []


def test_dual_role_pin_name_still_owned_here():
    """RP2040 names the pin QSPI_SS/BOOTSEL — it carries BOTH the qspi and
    boot_strap roles. boot_strap must still decline (the flash pin is on
    the net; its whole-net strictness holds) and qspi_flash must still
    fire: ONE owner for the shared node, per SR-387/SR-394."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.boot_strap import BootStrapPrimitive
    spec = copy.deepcopy(golden.load_spec(BOOTSEL))
    spec["_lib_symbols"]["MCUQ_SYM:MCUQ"] = \
        spec["_lib_symbols"]["MCUQ_SYM:MCUQ"].replace(
            '"QSPI_SS"', '"QSPI_SS/BOOTSEL"')
    assert BootStrapPrimitive().detect(_ctx(spec)) == []
    (m,) = _detect(spec)
    assert m.meta["cs_net"] == "QSPI_SS"


def test_coupled_mirror_does_not_claim_the_pair():
    """The label bus is the opposite of coupled_mirror's wire-bus form (E3);
    the CS branch members keep the pair off its strict point-to-point
    trigger. Pin the disjointness in both fixtures."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.layer3_judgment.detectors import (
        _coupled_pair_for_mirror,
    )
    for fx in ALL:
        spec = golden.load_spec(fx)
        circuit = parse_spec(spec, strict=False)
        parts = {p.ref: p for p in circuit.parts}
        assert _coupled_pair_for_mirror(circuit, parts) is None, fx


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
