"""SR-349 wheatstone_bridge — the 4-resistor sensor bridge.

Pins: the degree-2 TAP anchor (and the deliberate asymmetry that leaves the
excitation nets unconstrained), the closed-4-cycle requirement, the
orientation ladder and its DON'T-FIRE tail, the mandated negatives (divider
string, ladder, filtered tap), and the SR-349-review acceptance criteria — the
signal-excited variant improves and the rail-excited variant stays
BYTE-IDENTICAL to what ``lane_arbiter`` emits today.
"""
from __future__ import annotations

import copy
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.verification import golden

FX, FX_RAIL = "wheatstone_bridge", "wheatstone_bridge_rail"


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


def _prim():
    from kicad_mcp.authoring.sch_gd.layer2_templates.wheatstone_bridge import (
        WheatstoneBridgePrimitive,
    )
    return WheatstoneBridgePrimitive()


def _detect(spec):
    return _prim().detect(_ctx(spec))


def _recorded_combo(fixture: str) -> dict:
    """The combo the fixture actually SHIPS under. ``wheatstone_bridge_rail``'s
    is ``label_outward_justify`` — applied by the SR-102 legibility rescue rung
    inside ``_auto_select_levers``, which ``select_lever_combo_registry`` does
    NOT report (the pre- vs post-rescue combo gap; SR-306's root cause). Scoring
    the DEFAULT combo here would measure an artifact nobody ships."""
    import json
    p = golden.GOLDEN_DIR / f"{fixture}.combo.json"
    return json.loads(p.read_text())["combo"] if p.exists() else {}


def _emit_text(fixture: str) -> str:
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    combo = _recorded_combo(fixture)
    res = cached_run_once(golden.load_spec(fixture), combo or None)
    return serialize(res.geometry, res.parts, res.catalog, **golden.SERIALIZE_KW)


def _lex(fixture: str) -> tuple:
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    spec = golden.load_spec(fixture)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "c.kicad_sch"
        p.write_text(_emit_text(fixture))
        return tuple(diagnose(p, parse_spec(spec, strict=False))["lex"])


def test_fixtures_present():
    for fx in (FX, FX_RAIL):
        assert (golden.CORPUS / fx / "spec.json").exists()


# ---------------------------------------------------------------------------
# detection
# ---------------------------------------------------------------------------

def test_detect_signal_excited():
    """SR-349's repro topology: EXC name stem orients the pose, '+' goes on top."""
    (m,) = _detect(golden.load_spec(FX))
    assert m.meta["excited_from"] == "signal"
    assert (m.meta["exc_top"], m.meta["exc_bot"]) == ("EXC+", "EXC-")
    assert (m.meta["tap_left"], m.meta["tap_right"]) == ("BR+", "BR-")
    assert set(m.member_refs) == {"Rw1", "Rw2", "Rw3", "Rw4"}
    assert m.meta["legs"] == [
        {"tap_net": "BR+", "upper": "Rw1", "lower": "Rw2"},
        {"tap_net": "BR-", "upper": "Rw3", "lower": "Rw4"},
    ]


def test_detect_rail_excited_and_gnd_is_the_bottom_rail():
    (m,) = _detect(golden.load_spec(FX_RAIL))
    assert m.meta["excited_from"] == "rail"
    assert (m.meta["exc_top"], m.meta["exc_bot"]) == ("+3V3", "GND")


def test_value_symmetry_is_not_gated():
    """The rail fixture already ships an unbalanced arm (1k05) — a single-gauge
    quarter bridge is the point, so equality must never be required."""
    (m,) = _detect(golden.load_spec(FX_RAIL))
    assert set(m.member_refs) == {"Rw1", "Rw2", "Rw3", "Rw4"}


def test_excitation_nets_may_be_busy():
    """The documented asymmetry: taps are strict, excitation nets are not. Hang
    a decoupling cap on the rail — on a real board GND carries the world."""
    spec = copy.deepcopy(golden.load_spec(FX_RAIL))
    spec["parts"].append({
        "ref": "C1", "value": "100nF", "symbol": "Device:C",
        "footprint": "Capacitor_SMD:C_0402_1005Metric", "subsystem": "bridge",
        "sheet": "main", "purpose": "excitation decap"})
    for net in spec["nets"]:
        if net["name"] == "+3V3":
            net["nodes"].append(["C1", "1"])
        if net["name"] == "GND":
            net["nodes"].append(["C1", "2"])
    (m,) = _detect(spec)
    assert set(m.member_refs) == {"Rw1", "Rw2", "Rw3", "Rw4"}


# ---------------------------------------------------------------------------
# containment
# ---------------------------------------------------------------------------

def test_declines_a_filtered_tap():
    """A shunt cap on a tap makes it a filtered node — a different network."""
    spec = copy.deepcopy(golden.load_spec(FX))
    spec["parts"].append({
        "ref": "C1", "value": "100nF", "symbol": "Device:C",
        "footprint": "Capacitor_SMD:C_0402_1005Metric", "subsystem": "bridge",
        "sheet": "main", "purpose": "tap filter"})
    spec["nets"].append({"name": "TAPGND", "nodes": [["C1", "2"]]})
    for net in spec["nets"]:
        if net["name"] == "BR+":
            net["nodes"].append(["C1", "1"])
    assert _detect(spec) == []


def test_declines_a_divider_string():
    """Break the cycle open: a chain's end nets have R-degree 1."""
    spec = copy.deepcopy(golden.load_spec(FX))
    for net in spec["nets"]:
        if net["name"] == "EXC-":
            net["nodes"] = [n for n in net["nodes"] if n[0] != "Rw4"]
    spec["nets"].append({"name": "DANGLE", "nodes": [["Rw4", "2"]]})
    assert _detect(spec) == []


def test_declines_a_five_arm_mesh():
    """A fifth arm across the taps gives both taps R-degree 3 — a mesh, not a
    bridge. (This is also the classic bridge-with-balance-pot shape, which the
    half/quarter-bridge follow-ons will have to model explicitly.)"""
    spec = copy.deepcopy(golden.load_spec(FX))
    spec["parts"].append({
        "ref": "Rw5", "value": "100R", "symbol": "Device:R",
        "footprint": "Resistor_SMD:R_0402_1005Metric", "subsystem": "bridge",
        "sheet": "main", "purpose": "balance arm across the taps"})
    for net in spec["nets"]:
        if net["name"] == "BR+":
            net["nodes"].append(["Rw5", "1"])
        if net["name"] == "BR-":
            net["nodes"].append(["Rw5", "2"])
    assert _detect(spec) == []


def test_declines_two_unrelated_dividers_across_one_rail_pair():
    """THE false-positive class: an EN/UVLO divider and a feedback divider from
    VIN to GND are the same GRAPH as a rail-excited bridge. They must decline —
    they carry no differential output names and no shared differential reader."""
    spec = {
        "parts": [
            {"ref": ref, "value": "10k", "symbol": "Device:R",
             "footprint": "Resistor_SMD:R_0402_1005Metric",
             "subsystem": "reg", "sheet": "main", "purpose": "divider arm"}
            for ref in ("R1", "R2", "R3", "R4")
        ] + [
            {"ref": "U1", "value": "BUCK", "symbol": "Connector_Generic:Conn_01x04",
             "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
             "subsystem": "reg", "sheet": "main", "purpose": "regulator"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["R1", "1"], ["R3", "1"], ["U1", "1"]]},
            {"name": "GND", "nodes": [["R2", "2"], ["R4", "2"]]},
            {"name": "EN", "nodes": [["R1", "2"], ["R2", "1"], ["U1", "2"]]},
            {"name": "FB", "nodes": [["R3", "2"], ["R4", "1"], ["U1", "3"]]},
        ],
    }
    assert _detect(spec) == []


def test_declines_three_parallel_dividers():
    """Three degree-2 nodes on one pair is a divider BANK — picking two of them
    as 'the bridge' would be arbitrary, so the partner must be unique."""
    spec = copy.deepcopy(golden.load_spec(FX))
    for ref in ("Rw5", "Rw6"):
        spec["parts"].append({
            "ref": ref, "value": "1k", "symbol": "Device:R",
            "footprint": "Resistor_SMD:R_0402_1005Metric",
            "subsystem": "bridge", "sheet": "main", "purpose": "third leg"})
    # SR-582: J3.3 is BR+'s pad (a pad is on exactly ONE net) — widen the
    # shared header by one pin so the third mid is read by the SAME
    # reader, which is what makes this a divider BANK.
    for p in spec["parts"]:
        if p["ref"] == "J3":
            p["symbol"] = "Connector_Generic:Conn_01x05"
            p["footprint"] = (
                "Connector_PinHeader_2.54mm:PinHeader_1x05_P2.54mm_Vertical")
    spec["nets"].append({"name": "BR_MID",
                         "nodes": [["Rw5", "2"], ["Rw6", "1"], ["J3", "5"]]})
    for net in spec["nets"]:
        if net["name"] == "EXC+":
            net["nodes"].append(["Rw5", "1"])
        if net["name"] == "EXC-":
            net["nodes"].append(["Rw6", "2"])
    assert _detect(spec) == []


def test_declines_without_a_shared_differential_reader():
    """A bridge exists to be read differentially. Split the header so each tap
    lands on its own part and the evidence is gone."""
    spec = copy.deepcopy(golden.load_spec(FX))
    spec["parts"].append({
        "ref": "J4", "value": "TAP2", "symbol": "Connector_Generic:Conn_01x01",
        "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x01_P2.54mm_Vertical",
        "subsystem": "bridge", "sheet": "main", "purpose": "separate tap header"})
    for net in spec["nets"]:
        if net["name"] == "BR-":
            net["nodes"] = [n for n in net["nodes"] if n[0] != "J3"]
            net["nodes"].append(["J4", "1"])
    assert _detect(spec) == []


def test_rail_excited_requires_differential_tap_names():
    """Ladder step 1's extra requirement: a rail pair alone is the ambiguous
    case, so the taps must carry OUTPUT stems."""
    spec = copy.deepcopy(golden.load_spec(FX_RAIL))
    rename = {"BR+": "ADC_CH1", "BR-": "ADC_CH2"}
    for net in spec["nets"]:
        net["name"] = rename.get(net["name"], net["name"])
    assert _detect(spec) == []


def test_declines_when_nothing_orients_the_pose():
    """The DON'T-FIRE tail of the orientation ladder: no rail and no name stem
    on either pair means there is no basis for the canonical drawing, and a
    bridge posed on the wrong axis is worse than the generic fallback."""
    spec = copy.deepcopy(golden.load_spec(FX))
    rename = {"EXC+": "NODE_A", "EXC-": "NODE_B", "BR+": "NODE_C",
              "BR-": "NODE_D"}
    for net in spec["nets"]:
        net["name"] = rename[net["name"]]
    assert _detect(spec) == []


def test_output_stems_orient_when_excitation_stems_are_absent():
    """Ladder step 3: only the OUTPUT pair is named, so the other pair is the
    excitation by elimination."""
    spec = copy.deepcopy(golden.load_spec(FX))
    rename = {"EXC+": "DRIVE_A", "EXC-": "DRIVE_B"}
    for net in spec["nets"]:
        net["name"] = rename.get(net["name"], net["name"])
    (m,) = _detect(spec)
    assert (m.meta["tap_left"], m.meta["tap_right"]) == ("BR+", "BR-")
    assert {m.meta["exc_top"], m.meta["exc_bot"]} == {"DRIVE_A", "DRIVE_B"}


@pytest.mark.parametrize("board", ["kit", "tigard", "interf_u", "sonde_u",
                                   "esp_prog", "bq25622_planes"])
def test_silent_on_the_held_out_boards(board):
    """The containment evidence that matters: six REAL designs, including a
    160-part MCU eval kit, all full of two-resistor dividers. Zero matches."""
    import json
    p = Path(__file__).parent / "datasets/held_out" / board / "spec.json"
    if not p.exists():
        pytest.skip(f"held-out board {board} not present")
    assert _detect(json.loads(p.read_text())) == []


def test_silent_on_the_pre_existing_corpus():
    """Byte-safety: no committed fixture other than this motif's own carries a
    closed 4-cycle of degree-2-tapped resistors."""
    for fx in golden.list_fixtures():
        if fx.startswith("wheatstone"):
            continue
        assert _detect(golden.load_spec(fx)) == [], \
            f"{fx}: wheatstone_bridge fired on a pre-existing fixture"


# ---------------------------------------------------------------------------
# emission — the SR-349 review's acceptance criteria
# ---------------------------------------------------------------------------

def test_signal_excited_emission_is_clean_and_owned():
    """The posed variant: no lethal, no HARD, and the motif owns exactly the
    four bridge nets and the four arms (never the header)."""
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    res = cached_run_once(golden.load_spec(FX), _recorded_combo(FX) or None)
    engaged = [e for e in res.layer2["engaged"]
               if e["template"] == "wheatstone_bridge"]
    assert len(engaged) == 1
    assert set(engaged[0]["owns_nets"]) == {"EXC+", "EXC-", "BR+", "BR-"}
    assert set(engaged[0]["owns_refs"]) == {"Rw1", "Rw2", "Rw3", "Rw4"}
    assert _lex(FX)[:2] == (0, 0)


def test_rail_excited_emission_is_a_no_op():
    """The review's criterion: the rail-excited variant is already clean via the
    lane_arbiter lever, so this motif must NOT take it over. Asserted on the
    engagement report — detection fires, ownership is empty."""
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    res = cached_run_once(golden.load_spec(FX_RAIL),
                          _recorded_combo(FX_RAIL) or None)
    engaged = [e for e in res.layer2["engaged"]
               if e["template"] == "wheatstone_bridge"]
    assert len(engaged) == 1, "the recognizer must still fire (meta ships)"
    assert engaged[0]["owns_nets"] == []
    assert engaged[0]["owns_refs"] == []


@pytest.mark.parametrize("fx", [FX, FX_RAIL])
def test_no_lethal(fx):
    assert _lex(fx)[0] == 0, f"{fx}: ships a LETHAL — {_lex(fx)}"


def test_rail_excited_is_byte_identical_with_the_motif_disabled():
    """The strongest form of the review's criterion — the serialized artifact,
    not a score summary."""
    from kicad_mcp.authoring.sch_gd.layer2_templates import wheatstone_bridge as wb
    from kicad_mcp.authoring.sch_gd.verification import emit_cache

    real = wb.WheatstoneBridgePrimitive.detect
    try:
        wb.WheatstoneBridgePrimitive.detect = lambda self, ctx: []
        emit_cache._RUN_CACHE.clear()
        off = _emit_text(FX_RAIL)
    finally:
        wb.WheatstoneBridgePrimitive.detect = real
        emit_cache._RUN_CACHE.clear()
    on = _emit_text(FX_RAIL)
    assert on == off, "rail-excited emission MOVED — lane_arbiter's result must stand"
