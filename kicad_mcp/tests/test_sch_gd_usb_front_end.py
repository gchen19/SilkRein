"""SR-392 usb_front_end — the USB connector-to-MCU block.

Pins: the two-sided ``usb`` role anchor, the sub-block independence (a
micro-B port fires the data pair with no CC lanes), the receptacle
discriminator (VBUS pin, not "whichever part looks like a connector"), the
strict per-net membership, the tolerated-not-claimed ESD array, the
value-equality / exact-5.1k gates, the SR-385 DON'T-FIRE fallback, and the
deferred-sub-block negatives SR-392 demands — a VBUS sense divider (d) and a
DP pull-up (b) must NOT be claimed by this motif.
"""
from __future__ import annotations

import copy

import pytest

from kicad_mcp.authoring.sch_gd.verification import golden

FX_C, FX_MICRO = "usb_front_end_c", "usb_front_end_micro"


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
    from kicad_mcp.authoring.sch_gd.layer2_templates.usb_front_end import (
        UsbFrontEndPrimitive,
    )
    return UsbFrontEndPrimitive()


def _detect(spec):
    return _prim().detect(_ctx(spec))


def _by_variant(spec):
    return {m.meta["variant"]: m for m in _detect(spec)}


def test_fixtures_present():
    for fx in (FX_C, FX_MICRO):
        assert (golden.CORPUS / fx / "spec.json").exists()


# ---------------------------------------------------------------------------
# detection — the two shipped sub-blocks
# ---------------------------------------------------------------------------

def test_usb_c_fires_both_sub_blocks():
    got = _by_variant(golden.load_spec(FX_C))
    assert set(got) == {"data_pair", "cc_pulldowns"}

    dp = got["data_pair"]
    assert (dp.anchor.ref, dp.anchor.pin) == ("U1", "44")
    assert set(dp.member_refs) == {"R1", "R2"}
    assert dp.meta["conn_ref"] == "J1"
    assert dp.meta["esd_ref"] == "U2"
    assert [lane["mcu_net"] for lane in dp.meta["lanes"]] == ["USB_DP", "USB_DM"]
    assert [lane["conn_net"] for lane in dp.meta["lanes"]] == \
        ["USB_DP_CONN", "USB_DM_CONN"]
    # The receptacle breaks D+ out on BOTH A6 and B6 — the connector side is
    # deliberately many-pin, and both pins must be carried.
    assert sorted(dp.meta["lanes"][0]["conn_pads"]) == ["A6", "B6"]

    cc = got["cc_pulldowns"]
    assert cc.anchor.ref == "J1"
    assert set(cc.member_refs) == {"R3", "R4"}
    assert {lane["net"] for lane in cc.meta["lanes"]} == {"USB_CC1", "USB_CC2"}
    assert all(lane["gnd_net"] == "GND" for lane in cc.meta["lanes"])


def test_micro_b_fires_the_data_pair_alone():
    """Sub-block independence: no CC pins, no ESD array, still a match."""
    got = _by_variant(golden.load_spec(FX_MICRO))
    assert set(got) == {"data_pair"}
    dp = got["data_pair"]
    assert set(dp.member_refs) == {"R1", "R2"}
    assert dp.meta["esd_ref"] is None
    assert dp.meta["lanes"][0]["conn_pads"] == ["3"]      # strict two-node side


def test_lane_polarity_is_by_name_not_by_order():
    """DP must reach DP. Swapping which R lands on which MCU pin — without
    renaming anything — has to break the match, not silently cross the pair."""
    spec = copy.deepcopy(golden.load_spec(FX_MICRO))
    for net in spec["nets"]:
        if net["name"] == "USB_DP":
            net["nodes"] = [["R2", "2"], ["U1", "44"]]
        elif net["name"] == "USB_DM":
            net["nodes"] = [["R1", "2"], ["U1", "45"]]
    # R1 now bridges USB_DP_CONN → USB_DM, i.e. D+ into the DM pin.
    assert "data_pair" not in _by_variant(spec)


# ---------------------------------------------------------------------------
# containment — the anchor contract
# ---------------------------------------------------------------------------

def test_dont_fire_without_pin_names():
    """SR-385's DON'T-FIRE fallback: strip the role names on BOTH ends and the
    whole motif goes silent, connector-side structure notwithstanding."""
    spec = copy.deepcopy(golden.load_spec(FX_C))
    spec["_lib_symbols"] = {}
    for part in spec["parts"]:
        if part["ref"] == "U1":
            part["symbol"] = "Connector_Generic:Conn_01x06"
        if part["ref"] == "J1":
            part["symbol"] = "Connector_Generic:Conn_01x17"
    assert _detect(spec) == []


def test_needs_an_identifiable_receptacle():
    """Both ends carry the role, so the receptacle is identified by its VBUS
    pin. Take VBUS away and there is no side to call the connector."""
    spec = copy.deepcopy(golden.load_spec(FX_MICRO))
    blob = spec["_lib_symbols"]["MCUU_SYM:MCUU"]
    spec["_lib_symbols"]["MCUU_SYM:MCUU"] = blob   # untouched; J1 is stock
    for part in spec["parts"]:
        if part["ref"] == "J1":
            # A bare 4-pin header: D+/D- named by NET only, no pin names.
            part["symbol"] = "Connector_Generic:Conn_01x04"
    for net in spec["nets"]:
        net["nodes"] = [n for n in net["nodes"]
                        if not (n[0] == "J1" and n[1] == "SH")]
        for node in net["nodes"]:
            if node[0] == "J1":
                node[1] = {"1": "1", "3": "2", "2": "3", "5": "4"}[node[1]]
    assert _detect(spec) == []


def test_value_equality_is_required_on_the_data_pair():
    spec = copy.deepcopy(golden.load_spec(FX_MICRO))
    for p in spec["parts"]:
        if p["ref"] == "R2":
            p["value"] = "33R"
    assert "data_pair" not in _by_variant(spec)


def test_zero_ohm_links_still_pair():
    """Magnitude is NOT gated on the data pair (the vdda 0R rule) — a 0R
    series link is structurally invisible and legitimate."""
    spec = copy.deepcopy(golden.load_spec(FX_MICRO))
    for p in spec["parts"]:
        if p["ref"] in ("R1", "R2"):
            p["value"] = "0R"
    assert "data_pair" in _by_variant(spec)


def test_cc_gate_is_exactly_5k1():
    """The CC twin's magnitude IS gated — 10k pulldowns on CC are not a sink
    advertisement, so the lane declines while the data pair still fires."""
    spec = copy.deepcopy(golden.load_spec(FX_C))
    for p in spec["parts"]:
        if p["ref"] in ("R3", "R4"):
            p["value"] = "10k"
    got = _by_variant(spec)
    assert set(got) == {"data_pair"}


def test_cc_value_spelling_is_normalized():
    """5k1 == 5.1k == 5100 — spelling must not split the twin."""
    spec = copy.deepcopy(golden.load_spec(FX_C))
    for p in spec["parts"]:
        if p["ref"] == "R3":
            p["value"] = "5k1"
        if p["ref"] == "R4":
            p["value"] = "5100"
    assert "cc_pulldowns" in _by_variant(spec)


def test_mcu_side_net_is_strict_two_node():
    """A third pin on the MCU-side data net is sub-block (b)/(d) territory —
    the deferral is enforced by declining, not by guessing."""
    spec = copy.deepcopy(golden.load_spec(FX_MICRO))
    spec["parts"].append({
        "ref": "R9", "value": "1.5k", "symbol": "Device:R",
        "footprint": "Resistor_SMD:R_0402_1005Metric", "subsystem": "usb",
        "sheet": "main", "at_mm": [136.0, 100.0], "purpose": "DP pull-up (b)"})
    for net in spec["nets"]:
        if net["name"] == "USB_DP":
            net["nodes"].append(["R9", "1"])
        if net["name"] == "+3V3":
            net["nodes"].append(["R9", "2"])
    assert "data_pair" not in _by_variant(spec)


def test_connector_side_rejects_a_second_two_pin_passive():
    """A cap on the connector-side data net changes the network (a filter, a
    common-mode choke leg) — decline rather than mis-pose it."""
    spec = copy.deepcopy(golden.load_spec(FX_MICRO))
    spec["parts"].append({
        "ref": "C9", "value": "10pF", "symbol": "Device:C",
        "footprint": "Capacitor_SMD:C_0402_1005Metric", "subsystem": "usb",
        "sheet": "main", "at_mm": [120.0, 116.0], "purpose": "D+ shunt"})
    for net in spec["nets"]:
        if net["name"] == "USB_DP_CONN":
            net["nodes"].append(["C9", "1"])
        if net["name"] == "GND":
            net["nodes"].append(["C9", "2"])
    assert "data_pair" not in _by_variant(spec)


def test_esd_array_must_span_both_lines():
    """A multi-pin part on ONE data line only is not an ESD array — the
    shared-across-both-plus-ground shape is the whole evidence."""
    spec = copy.deepcopy(golden.load_spec(FX_C))
    for net in spec["nets"]:
        if net["name"] == "USB_DM_CONN":
            net["nodes"] = [n for n in net["nodes"] if n[0] != "U2"]
    assert "data_pair" not in _by_variant(spec)


# ---------------------------------------------------------------------------
# the SR-392-mandated deferred-sub-block negatives
# ---------------------------------------------------------------------------

def test_vbus_sense_divider_is_not_claimed():
    """Sub-block (d) is DEFERRED (SR-392: "the highest FP risk in the entire
    family"). A VBUS divider into an MCU pin must be left to whoever owns
    that shape today — this motif claims neither resistor."""
    spec = copy.deepcopy(golden.load_spec(FX_MICRO))
    for ref, value, pos in (("R7", "4.7k", [120.0, 90.0]),
                            ("R8", "10k", [120.0, 96.0])):
        spec["parts"].append({
            "ref": ref, "value": value, "symbol": "Device:R",
            "footprint": "Resistor_SMD:R_0402_1005Metric", "subsystem": "usb",
            "sheet": "main", "at_mm": pos, "purpose": "VBUS sense divider"})
    spec["nets"].append({"name": "VBUS_SENSE",
                         "nodes": [["R7", "2"], ["R8", "1"], ["U1", "46"]]})
    for net in spec["nets"]:
        if net["name"] == "VBUS":
            net["nodes"].append(["R7", "1"])
        if net["name"] == "GND":
            net["nodes"].append(["R8", "2"])
    claimed = {r for m in _detect(spec) for r in m.member_refs}
    assert claimed == {"R1", "R2"}, f"divider leaked into the match: {claimed}"


def test_dp_pullup_is_not_claimed_as_a_cc_lane():
    """Sub-block (b) is deferred too, and a 1.5k pull-up to a RAIL is not a
    CC pulldown even on a CC-role pin: the far side must be GND."""
    spec = copy.deepcopy(golden.load_spec(FX_C))
    for net in spec["nets"]:
        if net["name"] == "GND":
            net["nodes"] = [n for n in net["nodes"] if n[0] != "R3"]
        if net["name"] == "+3V3":
            net["nodes"].append(["R3", "2"])
    assert "cc_pulldowns" not in _by_variant(spec)


# ---------------------------------------------------------------------------
# emission
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fx", [FX_C, FX_MICRO])
def test_emission_owns_the_expected_nets(fx):
    """The engagement report is the contract: this motif claims the four data
    nets (+ the CC nets where they exist) and NEVER a rail or GND."""
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    res = cached_run_once(golden.load_spec(fx), None)
    owned: set[str] = set()
    owned_refs: set[str] = set()
    for entry in res.layer2["engaged"]:
        if entry["template"] == "usb_front_end":
            owned |= set(entry["owns_nets"])
            owned_refs |= set(entry["owns_refs"])
    expected = {"USB_DP", "USB_DM", "USB_DP_CONN", "USB_DM_CONN"}
    if fx == FX_C:
        expected |= {"USB_CC1", "USB_CC2"}
    assert owned == expected
    assert not owned & {"GND", "VBUS", "+3V3"}
    # The ESD array and the receptacle are never repositioned.
    assert not owned_refs & {"J1", "U2", "U1"}


@pytest.mark.parametrize("fx", [FX_C, FX_MICRO])
def test_fixture_carries_no_lethal(fx):
    """Motif-fixture bar: the shipped emit must be free of lethal defects."""
    import tempfile
    from pathlib import Path

    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once

    spec = golden.load_spec(fx)
    res = cached_run_once(spec, None)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "c.kicad_sch"
        p.write_text(serialize(res.geometry, res.parts, res.catalog,
                               **golden.SERIALIZE_KW))
        lex = tuple(diagnose(p, parse_spec(spec, strict=False))["lex"])
    assert lex[0] == 0, f"{fx}: motif fixture ships a LETHAL — {lex}"


@pytest.mark.parametrize("board", ["kit", "tigard", "interf_u", "sonde_u",
                                   "esp_prog", "bq25622_planes"])
def test_silent_on_the_held_out_boards(board):
    """The measured base of the DON'T-FIRE claim: the whole held-out corpus
    resolves ZERO ``usb``-role pins — ``tigard`` carries a real USB front end
    but its ``pcb_to_spec`` symbol has numeric pin names, and ``esp_prog`` has
    no ``_lib_symbols`` at all. SR-392 says that is expected, not a bug."""
    import json
    from pathlib import Path
    p = Path(__file__).parent / "datasets/held_out" / board / "spec.json"
    if not p.exists():
        pytest.skip(f"held-out board {board} not present")
    assert _detect(json.loads(p.read_text())) == []


def test_corpus_is_byte_identical_without_usb_role_pins():
    """Byte-safety: the recognizer is silent on every pre-existing fixture,
    because none of them carries a ``usb``-role pin name. Asserted directly
    (a cheap, exact statement) rather than by re-emitting the corpus."""
    for fx in golden.list_fixtures():
        if fx.startswith("usb_front_end"):
            continue
        assert _detect(golden.load_spec(fx)) == [], \
            f"{fx}: usb_front_end fired on a pre-existing fixture"
