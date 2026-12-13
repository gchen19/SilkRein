"""SR-389 debug_header — programming/debug connector on MCU debug-role pins.

One recognizer, N pinout tables. These tests pin: the table fingerprints
(the Cortex position-7 KEY, UPDI's single-net exception, kit's BDM pad
map), per-debug-net strictness ({MCU, connector, <=1 pull R} — measured on
kit's R107-R110), the connector-evidence gate, the v1 emission contract
(clean two-node nets labeled, pulled nets left generic), and the
connector_ic-lever disjointness SR-389 asks to confirm rather than assume.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.verification import golden

CORTEX, UPDI, BDM = ("debug_header_cortex10", "debug_header_updi3",
                     "debug_header_bdm26")
ALL = (CORTEX, UPDI, BDM)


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
    from kicad_mcp.authoring.sch_gd.layer2_templates.debug_header import (
        DebugHeaderPrimitive,
    )
    return DebugHeaderPrimitive().detect(_ctx(spec))


def _emit(fx):
    from kicad_mcp.authoring.sch_gd.layer2_templates.debug_header import (
        DebugHeaderPrimitive,
    )
    prim = DebugHeaderPrimitive()
    ctx = _ctx(golden.load_spec(fx))
    (m,) = prim.detect(ctx)
    return m, prim.emit(m, ctx), ctx


@pytest.mark.parametrize("fx", ALL)
def test_fixture_present(fx):
    assert (golden.CORPUS / fx / "spec.json").exists()


# ---------------------------------------------------------------------------
# table identification
# ---------------------------------------------------------------------------

def test_detect_cortex10():
    (m,) = _detect(golden.load_spec(CORTEX))
    assert m.meta["standard"] == "cortex10"
    assert m.meta["conn_ref"] == "J1"
    lanes = {l["net"]: l for l in m.meta["lanes"]}
    assert set(lanes) == {"SWDIO", "SWCLK", "SWO"}
    assert lanes["SWDIO"]["pull"] == "R1"
    assert lanes["SWCLK"]["pull"] is None
    assert lanes["SWDIO"]["conn_pad"] == "2"


def test_cortex10_key_is_the_fingerprint():
    """Give the connector a pad 7 (no KEY) and the cortex10 table must not
    match — the match degrades to generic, it does not disappear."""
    spec = copy.deepcopy(golden.load_spec(CORTEX))
    blob = spec["_lib_symbols"]["DBG10_SYM:CONN_2X5_CORTEX"]
    # Clone pad 8 into a pad 7 (name + number), restoring the full 2x5.
    spec["_lib_symbols"]["DBG10_SYM:CONN_2X5_CORTEX"] = blob.replace(
        '(name "P8"', '(name "P7"', 1).replace(
        '(number "8"', '(number "7"', 1)
    (m,) = _detect(spec)
    assert m.meta["standard"] == "generic"


def test_detect_updi3_single_net_exception():
    (m,) = _detect(golden.load_spec(UPDI))
    assert m.meta["standard"] == "updi3"
    assert [l["net"] for l in m.meta["lanes"]] == ["UPDI"]


def test_generic_needs_two_debug_nets():
    """A 1-net interface only matches through its own table: rename the
    UPDI header's pads so the updi3 table misses, and the whole match must
    decline (generic requires >=2 debug nets)."""
    spec = copy.deepcopy(golden.load_spec(UPDI))
    for net in spec["nets"]:
        if net["name"] == "GND":
            net["nodes"] = [n if n[0] != "J1" else ["J1", "3"]
                            for n in net["nodes"]]
        if net["name"] == "+3V3":
            net["nodes"] = [n if n[0] != "J1" else ["J1", "2"]
                            for n in net["nodes"]]
    assert _detect(spec) == []


def test_detect_bdm26_kit_shape():
    (m,) = _detect(golden.load_spec(BDM))
    assert m.meta["standard"] == "bdm26"
    lanes = {l["net"]: l for l in m.meta["lanes"]}
    assert set(lanes) == {"BKPT", "DSCLK", "DSI", "DSO"}
    assert {l["conn_pad"] for l in m.meta["lanes"]} == {"2", "4", "8", "10"}
    assert all(l["pull"] for l in m.meta["lanes"])   # kit-style: all pulled


def test_bdm26_tolerates_aux_nets():
    """A real debug port carries trace/aux nets beyond the fingerprint pads
    (kit: DDAT0-3/PST0-3). Adding them must not perturb detection — pinned
    by spec-mutation (the shipped fixture leaves them unconnected: the
    connected form trips the SR-306 rescue-not-in-combo replay gap)."""
    spec = copy.deepcopy(golden.load_spec(BDM))
    spec["nets"].append({"name": "DDATA0",
                         "nodes": [["U1", "7"], ["J1", "19"]]})
    spec["nets"].append({"name": "PST0",
                         "nodes": [["U1", "8"], ["J1", "15"]]})
    (m,) = _detect(spec)
    assert m.meta["standard"] == "bdm26"
    assert {l["net"] for l in m.meta["lanes"]} == {"BKPT", "DSCLK", "DSI",
                                                   "DSO"}


def test_kit_bdm_and_xilinx_jtag_both_identified():
    """The real measured anchors: kit's BDM_PORT101 identifies as bdm26 with
    the R107-R110 pulls, and its Xilinx JTAG port (U301 -> P301) lands as
    generic — two independent debug headers on one board."""
    sp = Path(__file__).parent / "datasets/held_out/kit/spec.json"
    ms = _detect(json.loads(sp.read_text()))
    by_conn = {m.meta["conn_ref"]: m for m in ms}
    assert set(by_conn) == {"BDM_PORT101", "P301"}
    bdm = by_conn["BDM_PORT101"]
    assert bdm.meta["standard"] == "bdm26"
    assert {l["pull"] for l in bdm.meta["lanes"]} \
        == {"R107", "R108", "R109", "R110"}
    assert by_conn["P301"].meta["standard"] == "generic"


# ---------------------------------------------------------------------------
# containment
# ---------------------------------------------------------------------------

def test_dont_fire_without_pin_names():
    spec = copy.deepcopy(golden.load_spec(CORTEX))
    spec["_lib_symbols"] = {}
    for part in spec["parts"]:
        if part["ref"] == "U1":
            part["symbol"] = "Connector_Generic:Conn_01x08"
            part["footprint"] = "Package_QFP:LQFP-48_7x7mm_P0.5mm"
        if part["ref"] == "J1":
            part["symbol"] = "Connector_Generic:Conn_02x05_Odd_Even"
    assert _detect(spec) == []


def test_declines_connector_without_power_and_ground():
    """A bare signal connector (bus breakout) sharing debug nets but tying
    neither rail nor GND is not a debug header."""
    spec = copy.deepcopy(golden.load_spec(CORTEX))
    for net in spec["nets"]:
        if net["name"] in ("+3V3", "GND"):
            net["nodes"] = [n for n in net["nodes"] if n[0] != "J1"]
    assert _detect(spec) == []


def test_declines_third_part_on_debug_net():
    """Per-debug-net strictness: a second IC on SWCLK declines that lane;
    with only SWDIO+SWO left the cortex table still fits (>=2 debug pads),
    so the match survives WITHOUT the dirty lane."""
    spec = copy.deepcopy(golden.load_spec(CORTEX))
    spec["parts"].append({
        "ref": "U9", "value": "BUF", "symbol": "MCUC_SYM:MCUC",
        "footprint": "Package_QFP:LQFP-48_7x7mm_P0.5mm", "subsystem": "debug",
        "sheet": "main", "at_mm": [100.0, 120.0], "purpose": "foreign load"})
    for net in spec["nets"]:
        if net["name"] == "SWCLK":
            net["nodes"].append(["U9", "1"])
    (m,) = _detect(spec)
    assert {l["net"] for l in m.meta["lanes"]} == {"SWDIO", "SWO"}


def test_connector_ic_lever_disjoint():
    """SR-389's scope note: the connector_ic lever compacts Conn_01xNN
    placeholder ICs; genuine debug headers must not trigger it."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.connector_ic import (
        detect_connector_ic,
    )
    for fx in ALL:
        ctx = _ctx(golden.load_spec(fx))
        got = detect_connector_ic(ctx.part_at, ctx.circuit, ctx.catalog)
        assert not got, fx


# ---------------------------------------------------------------------------
# emission — v1 contract
# ---------------------------------------------------------------------------

def test_emit_labels_clean_lanes_only():
    _, local, _ = _emit(CORTEX)
    # SWDIO carries the pull-up -> left generic; SWCLK/SWO tip-labeled.
    assert local.handled_nets == frozenset({"SWCLK", "SWO"})
    assert sorted(l.net for l in local.labels) \
        == ["SWCLK", "SWCLK", "SWO", "SWO"]
    assert not local.wires and not local.placed_parts
    for lab in local.labels:
        if int(lab.rotation) == 180:
            assert lab.justify == "right"     # the SR-192 S0 outward rule
        else:
            assert lab.justify == ""


def test_emit_bdm_all_pulled_is_a_noop():
    """kit consequence, pinned: every BDM lane is pulled, so v1 emission
    changes NOTHING — recognition lands in meta only."""
    _, local, _ = _emit(BDM)
    assert local.handled_nets == frozenset()
    assert not local.labels and not local.wires and not local.placed_parts


# ---------------------------------------------------------------------------
# emitted-artifact quality
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fx", ALL)
def test_fixture_is_clean(fx):
    import tempfile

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
