"""SR-2590 — connector ESD/EMC coverage: every pin of an external connector is
protected (TVS / ESD array / clamp) or carries a recorded waiver.

The fixture is the ``usb_front_end_c`` hand-authored reference: a stock USB-C
receptacle, a USBLC6-2SC6 array across D+/D- (with its VBUS clamp pin), 27 R
series pair into the MCU, and the 5.1 k CC pulldown twin.
"""
from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path

import pytest

from kicad_mcp.analysis.connector_protection import (
    check_connector_protection,
    parse_waiver_property,
)
from kicad_mcp.analysis.graph import NetGraph
from kicad_mcp.authoring.connector_graph import graph_from_spec

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
FIXTURE = HERE / "datasets/hand_authored_references/usb_front_end_c/spec.json"
SOLAR = REPO / "solar_charger" / "solar_charger.kicad_pro"


@pytest.fixture(scope="module")
def base_spec() -> dict:
    return json.loads(FIXTURE.read_text())


def _without(spec: dict, *refs: str) -> dict:
    out = copy.deepcopy(spec)
    out["parts"] = [p for p in out["parts"] if p["ref"] not in refs]
    for net in out["nets"]:
        net["nodes"] = [n for n in net["nodes"] if n[0] not in refs]
    return out


def _add(spec: dict, parts: list[dict], nets: dict[str, list]) -> dict:
    out = copy.deepcopy(spec)
    for p in parts:
        out["parts"].append({"footprint": "0402", **p})
    by_name = {n["name"]: n for n in out["nets"]}
    for name, nodes in nets.items():
        if name in by_name:
            by_name[name]["nodes"] += nodes
        else:
            out["nets"].append({"name": name, "nodes": list(nodes)})
    return out


def _run(spec: dict, **kw) -> dict:
    return check_connector_protection(graph_from_spec(spec), **kw)


def _pins(rep: dict, ref: str) -> dict[str, dict]:
    conn = next(c for c in rep["connectors"] if c["ref"] == ref)
    return {p["pin"]: p for p in conn["pins"]}


def _credited(pin: dict) -> list[dict]:
    """The pin's protection without the clamp ratings (#252 tests those)."""
    return [{k: v for k, v in p.items() if k != "rating"} for p in pin["protection"]]


def _flagged(rep: dict) -> set[tuple[str, str]]:
    return {(u["ref"], u["pin"]) for u in rep["unprotected"]}


# --- acceptance 1: the fixture, with and without its array ------------------

def test_fixture_with_its_esd_array_is_clean(base_spec):
    rep = _run(base_spec)
    assert rep["ok"] and rep["error_count"] == 0 and rep["warning_count"] == 0
    assert rep["unprotected"] == []
    j1 = next(c for c in rep["connectors"] if c["ref"] == "J1")
    assert (j1["basis"], j1["reason"]) == ("inferred", "USB port")
    pins = _pins(rep, "J1")
    for pin in ("A6", "B6", "A7", "B7", "A4", "B9"):
        assert pins[pin]["status"] == "protected"
        assert _credited(pins[pin]) == [
            {"ref": "U2", "kind": "esd_array", "hops": 0, "via": [],
             "net": pins[pin]["net"]}]
    assert pins["A6"]["name"] == "D+" and pins["A7"]["name"] == "D-"
    assert pins["A1"]["class"] == "ground" and pins["A1"]["status"] == "not_required"
    assert rep["protection_parts"] == [{
        "ref": "U2", "value": "USBLC6-2SC6", "kind": "esd_array",
        "recognised_by": "library", "shunts": True, "return": "ground", "dnp": False,
        "nets": ["GND", "USB_DM_CONN", "USB_DP_CONN", "VBUS"]}]


def test_cc_into_a_pulldown_has_no_victim_and_is_listed_not_counted(base_spec):
    """CC1/CC2 end in 5.1 k to ground: no semiconductor to protect. That is
    reported under its own heading — it is neither a pass nor a finding."""
    rep = _run(base_spec)
    assert [(p["pin"], p["name"], p["net"]) for p in rep["no_victim"]] == [
        ("A5", "CC1", "USB_CC1"), ("B5", "CC2", "USB_CC2")]
    assert _pins(rep, "J1")["A5"]["status"] == "no_victim"


def test_array_removed_reports_dp_dm_by_name(base_spec):
    rep = _run(_without(base_spec, "U2"))
    errors = [u for u in rep["unprotected"] if u["severity"] == "error"]
    assert [(u["ref"], u["pin"], u["name"], u["net"]) for u in errors] == [
        ("J1", "A6", "D+", "USB_DP_CONN"), ("J1", "A7", "D-", "USB_DM_CONN"),
        ("J1", "B6", "D+", "USB_DP_CONN"), ("J1", "B7", "D-", "USB_DM_CONN")]
    assert rep["error_count"] == 4
    assert all(u["victims"] == ["U1"] and u["class"] == "signal" for u in errors)
    assert "J1 pin A6 (D+) on net 'USB_DP_CONN'" in errors[0]["detail"]
    # VBUS lost its clamp too — a warning, classified apart from the signals.
    warns = [u for u in rep["unprotected"] if u["severity"] == "warning"]
    assert {u["pin"] for u in warns} == {"A4", "A9", "B4", "B9"}
    assert all(u["class"] == "power" for u in warns)
    assert rep["warning_count"] == 4 and rep["protection_parts"] == []


# --- acceptance 2: waivers --------------------------------------------------

def _by(reason: str) -> dict:
    return {"by": "Reviewer A", "reason": reason}


def test_a_waiver_silences_exactly_the_waived_pin(base_spec):
    bare = _without(base_spec, "U2")
    before = _flagged(_run(bare))
    rep = _run(bare, waivers={"J1.A6": _by("bench fixture, never leaves the lab")})
    assert before - _flagged(rep) == {("J1", "A6")}
    assert rep["error_count"] == 3 and rep["waived_count"] == 1
    assert rep["waived"] == [{
        "ref": "J1", "pin": "A6", "name": "D+", "net": "USB_DP_CONN",
        "class": "signal", "by": "Reviewer A", "reason": "bench fixture, never leaves the lab",
        "source": "argument", "key": "J1.A6"}]
    assert _pins(rep, "J1")["A6"]["status"] == "waived"
    assert _pins(rep, "J1")["B6"]["status"] == "unprotected"   # same net


def test_waiver_by_pin_name_by_net_and_by_connector(base_spec):
    bare = _without(base_spec, "U2")
    by_name = _run(bare, waivers={"J1.D+": _by("r")})
    assert {w["pin"] for w in by_name["waived"]} == {"A6", "B6"}
    by_net = _run(bare, waivers={"net:USB_DM_CONN": _by("r")})
    assert {w["pin"] for w in by_net["waived"]} == {"A7", "B7"}
    whole = _run(bare, waivers={"J1.*": _by("r")})
    assert whole["error_count"] == 0 and whole["warning_count"] == 0
    assert whole["waived_count"] == 8
    # ... and still nothing is waived that had nothing to waive.
    assert _pins(whole, "J1")["A5"]["status"] == "no_victim"


def test_waiver_from_the_part_property(base_spec):
    bare = _without(base_spec, "U2")
    j1 = next(p for p in bare["parts"] if p["ref"] == "J1")
    j1["properties"] = {"ESD_Waiver": "A6,B6=host-side clamps | by Reviewer A; oops; A7=no name"}
    rep = _run(bare)
    assert {w["pin"] for w in rep["waived"]} == {"A6", "B6"}
    assert rep["waived"][0]["source"] == "`ESD_Waiver` property"
    assert (rep["waived"][0]["by"], rep["waived"][0]["reason"]) == (
        "Reviewer A", "host-side clamps")
    said = "waives nothing: expected `pins=reason | by name`"
    assert rep["malformed_waivers"] == [
        {"ref": "J1", "entry": e, "detail": said} for e in ("oops", "A7=no name")]
    assert rep["error_count"] == 2


def test_a_waiver_that_silenced_nothing_is_reported(base_spec):
    rep = _run(base_spec, waivers={"J1.A6": _by("already protected"),
                                   "J1.Z9": _by("no such pin"),
                                   "J1.A5": _by("nothing to protect")})
    assert rep["waived"] == []
    assert [u["key"] for u in rep["unused_waivers"]] == ["J1.A5", "J1.A6", "J1.Z9"]


@pytest.mark.parametrize("waiver", [
    "  ", "a reason and no name", {"reason": "r"}, {"by": "A"}, {"by": " ", "reason": "r"}, None])
def test_a_waiver_without_a_name_or_a_reason_is_refused(base_spec, waiver):
    rep = _run(base_spec, waivers={"J1.A6": waiver})
    assert rep["ok"] is False
    assert '{"J1.A6": {"by": "<name>", "reason": "<why>"}}' in rep["error"]


@pytest.mark.parametrize("entry", [
    "A5=", "A5=why", "A5=| by A", "A5=why | by", "A5=why | by ", "=why | by A",
    "A5=protected by the TVS on the host", "A5=host: why", "A5=why | A. Lee"])
def test_a_property_entry_without_a_name_or_a_reason_waives_nothing(entry):
    assert parse_waiver_property(entry) == ({}, [entry.strip()])


def test_the_property_says_who_after_the_last_bar():
    said, bad = parse_waiver_property("A5, B5 = 5.1 k | R=0 only | by A. Lee ; *=x|by B")
    assert bad == []
    lee = {"by": "A. Lee", "reason": "5.1 k | R=0 only"}
    assert said == {"A5": lee, "B5": lee, "*": {"by": "B", "reason": "x"}}


# --- acceptance 3: internal connectors --------------------------------------

def _with_headers(spec: dict) -> dict:
    return _add(
        _without(spec, "U2"),
        [{"ref": "J2", "value": "SWD", "symbol": "Connector:Conn_ARM_JTAG_SWD_10",
          "footprint": "Connector_PinHeader_1.27mm:PinHeader_2x05_P1.27mm_Vertical"},
         {"ref": "J3", "value": "Conn_01x04", "symbol": "Connector_Generic:Conn_01x04",
          "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"}],
        {"SWDIO": [["J2", "2"], ["U1", "46"]],
         "SENSE": [["J3", "1"], ["U1", "58"]],
         "GND": [["J2", "3"], ["J3", "4"]]})


def test_internal_headers_are_not_flagged_and_are_listed(base_spec):
    rep = _run(_with_headers(base_spec))
    assert {u["ref"] for u in rep["unprotected"]} == {"J1"}
    assert [(c["ref"], c["basis"], c["reason"]) for c in rep["internal"]] == [
        ("J2", "inferred", "debug / programming header"),
        ("J3", "inferred", "generic pin header / socket")]
    assert rep["internal_count"] == 2 and rep["external_count"] == 1


def test_declaring_a_header_external_checks_it(base_spec):
    spec = _with_headers(base_spec)
    rep = _run(spec, external=["J3"])
    j3 = next(c for c in rep["connectors"] if c["ref"] == "J3")
    assert (j3["basis"], j3["reason"]) == ("declared", "`external` argument")
    assert ("J3", "1") in _flagged(rep) and ("J3", "4") not in _flagged(rep)
    assert [c["ref"] for c in rep["internal"]] == ["J2"]
    # The same through the part property.
    next(p for p in spec["parts"] if p["ref"] == "J3")["properties"] = {
        "Interface": "External"}
    rep = _run(spec)
    j3 = next(c for c in rep["connectors"] if c["ref"] == "J3")
    assert (j3["basis"], j3["reason"]) == ("declared", "`Interface` property")


def test_declaring_a_usb_port_internal_stops_checking_it(base_spec):
    rep = _run(_without(base_spec, "U2"), internal=["J1"])
    assert rep["unprotected"] == [] and rep["external_count"] == 0
    assert rep["internal"][0]["reason"] == "`internal` argument"


def test_bad_declarations_are_named(base_spec):
    assert _run(base_spec, external=["J1"], internal=["J1"])["ok"] is False
    assert _run(base_spec, external=["J99"])["unknown_refs"] == ["J99"]
    assert _run(base_spec, max_series_hops=9)["ok"] is False


# --- the walk ---------------------------------------------------------------

def _array_on_mcu_side(spec: dict, r_value: str = "27R") -> dict:
    out = copy.deepcopy(spec)
    for p in out["parts"]:
        if p["ref"] in ("R1", "R2"):
            p["value"] = r_value
    for net in out["nets"]:
        net["nodes"] = [n for n in net["nodes"]
                        if not (n[0] == "U2" and net["name"].endswith("_CONN"))]
        if net["name"] == "USB_DP":
            net["nodes"] += [["U2", "1"], ["U2", "6"]]
        if net["name"] == "USB_DM":
            net["nodes"] += [["U2", "3"], ["U2", "4"]]
    return out


def test_protection_behind_a_series_resistor_counts_and_says_so(base_spec):
    rep = _run(_array_on_mcu_side(base_spec))
    assert rep["error_count"] == 0
    assert _credited(_pins(rep, "J1")["A6"]) == [
        {"ref": "U2", "kind": "esd_array", "hops": 1, "via": ["R1"],
         "net": "USB_DP"}]
    assert rep["walk"]["max_series_hops"] == 2


def test_hop_limit_zero_wants_protection_on_the_pins_own_net(base_spec):
    rep = _run(_array_on_mcu_side(base_spec), max_series_hops=0)
    assert {u["pin"] for u in rep["unprotected"] if u["severity"] == "error"} \
        == {"A6", "A7", "B6", "B7"}


def test_a_large_or_unreadable_series_resistor_is_not_crossed(base_spec):
    for value in ("10k", "R_SERIES"):
        rep = _run(_array_on_mcu_side(base_spec, value))
        assert rep["error_count"] == 4, value
        # ... but the IC behind it is still the victim.
        assert next(u for u in rep["unprotected"]
                    if u["pin"] == "A6")["victims"] == ["U1"]


def test_walks_through_a_ferrite_and_a_common_mode_choke(base_spec):
    spec = _without(base_spec, "U2", "R1", "R2")
    spec = _add(
        spec,
        [{"ref": "L1", "value": "90R@100MHz", "symbol": "Device:Filter_EMI_CommonMode"},
         {"ref": "FB1", "value": "600R@100MHz", "symbol": "Device:FerriteBead"},
         {"ref": "D1", "value": "PESD5V0", "symbol": "Device:D_TVS"},
         {"ref": "D2", "value": "PESD5V0", "symbol": "Device:D_TVS"}],
        {"USB_DP_CONN": [["L1", "1"]], "USB_DM_CONN": [["L1", "4"]],
         "DP_F": [["L1", "2"], ["FB1", "1"]],
         "USB_DP": [["FB1", "2"], ["D1", "1"]],
         "USB_DM": [["L1", "3"], ["D2", "1"]],
         "GND": [["D1", "2"], ["D2", "2"]]})
    rep = _run(spec)
    assert rep["error_count"] == 0
    pins = _pins(rep, "J1")
    assert {"ref": "D1", "kind": "tvs", "hops": 2, "via": ["L1", "FB1"],
            "net": "USB_DP"} in _credited(pins["A6"])
    assert {"ref": "D2", "kind": "tvs", "hops": 1, "via": ["L1"],
            "net": "USB_DM"} in _credited(pins["A7"])


def test_a_fuse_protects_a_power_pin_not_a_signal(base_spec):
    spec = _without(base_spec, "U2")
    for net in spec["nets"]:
        if net["name"] == "VBUS":
            net["nodes"] = [n for n in net["nodes"] if n[0] == "J1"] + [["F1", "1"]]
    spec = _add(spec, [{"ref": "F1", "value": "500mA", "symbol": "Device:Polyfuse"}],
                {"+5V": [["F1", "2"], ["C2", "1"]]})
    rep = _run(spec)
    assert rep["warning_count"] == 0
    assert _pins(rep, "J1")["A4"]["protection"][0]["kind"] == "fuse"
    assert rep["error_count"] == 4


# --- recognition ------------------------------------------------------------

def _clamp_variant(base_spec, part: dict, gnd: bool = True) -> dict:
    spec = _without(base_spec, "U2")
    nets = {"USB_DP_CONN": [["DX", "1"]], "USB_DM_CONN": [["DX", "3"]]}
    nets["GND" if gnd else "FLOAT"] = [["DX", "2"]]
    return _run(_add(spec, [{"ref": "DX", **part}], nets))


@pytest.mark.parametrize("part, by", [
    ({"value": "X", "role": "protection"}, "role"),
    ({"value": "X", "symbol": "Power_Protection:SP0504BAHT"}, "library"),
    ({"value": "PRTR5V0U2X"}, "value"),
])
def test_protection_recognised_by(base_spec, part, by):
    rep = _clamp_variant(base_spec, part)
    assert rep["error_count"] == 0
    assert rep["protection_parts"][0]["recognised_by"] == by


def test_a_clamp_that_shunts_to_nothing_is_not_counted(base_spec):
    rep = _clamp_variant(base_spec, {"value": "PRTR5V0U2X"}, gnd=False)
    assert rep["error_count"] == 4
    assert rep["protection_parts"][0]["shunts"] is False


def test_a_dnp_clamp_is_not_counted(base_spec):
    rep = _clamp_variant(base_spec, {"value": "PRTR5V0U2X",
                                     "properties": {"dnp": "yes"}})
    assert rep["error_count"] == 4 and rep["protection_parts"][0]["dnp"] is True


def test_prose_does_not_make_a_part_a_clamp():
    """A netlist description that merely mentions ESD — a transceiver that is
    "ESD-protected", a resistor "ahead of the ESD array" — is not a clamp."""
    describe = {
        "components": [
            {"ref": "J1", "value": "USB_B", "lib_id": "Connector:USB_B",
             "description": "USB Type B connector"},
            {"ref": "U1", "value": "MAX3485", "lib_id": "Interface_UART:MAX3485",
             "description": "RS-485 transceiver, ±15kV ESD-protected"},
            {"ref": "R1", "value": "27R", "lib_id": "Device:R",
             "description": "series R ahead of the ESD array, TVS side"}],
        "nets": [
            {"code": "1", "name": "/usb/D+", "nodes": [
                {"ref": "J1", "pin": "3", "pinfunction": "D+", "pintype": "bidirectional"},
                {"ref": "R1", "pin": "1", "pinfunction": None, "pintype": "passive"}]},
            {"code": "2", "name": "DP_MCU", "nodes": [
                {"ref": "R1", "pin": "2", "pinfunction": None, "pintype": "passive"},
                {"ref": "U1", "pin": "6", "pinfunction": "A", "pintype": "bidirectional"}]},
            {"code": "3", "name": "GND", "nodes": [
                {"ref": "J1", "pin": "4", "pinfunction": "GND", "pintype": "passive"},
                {"ref": "U1", "pin": "5", "pinfunction": "GND", "pintype": "power_in"}]}]}
    rep = check_connector_protection(NetGraph.from_describe(describe))
    assert rep["protection_parts"] == []
    assert [(u["pin"], u["victims"]) for u in rep["unprotected"]] == [("3", ["U1"])]


# --- the MCP seam -----------------------------------------------------------

def _call(args: dict) -> dict:
    import kicad_mcp.server as server
    out = asyncio.run(server.mcp._tool_manager.call_tool(
        "check_connector_protection", args))
    return out if isinstance(out, dict) else out[1]


def test_mcp_seam_spec_path(base_spec):
    clean = _call({"spec": base_spec})
    assert clean["source"] == "spec" and clean["error_count"] == 0
    bare = _call({"spec": _without(base_spec, "U2"),
                  "waivers": {"J1.A6": _by("lab only")}})
    assert bare["error_count"] == 3 and bare["waived"][0]["pin"] == "A6"


def test_mcp_seam_wants_exactly_one_input(base_spec):
    assert _call({})["ok"] is False
    assert _call({"spec": base_spec, "project_path": "x.kicad_pro"})["ok"] is False


def test_tool_is_registered_and_grouped():
    import kicad_mcp.server as server
    assert "check_connector_protection" in {
        t.name for t in server.mcp._tool_manager.list_tools()}
    groups = json.loads((REPO / "evals" / "tool_groups.json").read_text())["groups"]
    assert "check_connector_protection" in {
        t for g in groups.values() for t in g["tools"]}


# --- solar_charger (the real board; kicad-cli netlist) ----------------------

@pytest.fixture(scope="module")
def solar(tmp_path_factory) -> dict:
    if not SOLAR.exists():
        pytest.skip("solar_charger project not found")
    import shutil
    work = tmp_path_factory.mktemp("solar_2590")
    for f in SOLAR.parent.iterdir():
        if f.suffix in (".kicad_sch", ".kicad_pro") or f.name == "sym-lib-table":
            shutil.copy(f, work / f.name)
    try:
        return _call({"project_path": str(work / SOLAR.name)})
    except Exception as exc:                       # no kicad-cli on this box
        pytest.skip(f"netlist export unavailable: {exc}")


def test_solar_charger_baseline(solar):
    """Measured 2026-11-10: the board carries no protection part at all. J2
    (the USB-C source port) runs D+/D- straight into the TPS2514A and CC1/CC2
    into the TPS25810; J1 (the input port) leaves D+/D- on the receptacle and
    CC on 5.1 k, so only its VBUS is exposed."""
    assert solar["source"] == "project" and solar["protection_parts"] == []
    assert solar["clamp_ratings"] == [] and solar["ratings_unchecked"] == 0
    assert [c["ref"] for c in solar["connectors"]] == ["J1", "J2"]
    assert all(c["basis"] == "inferred" for c in solar["connectors"])
    errors = {(u["ref"], u["pin"], u["name"]) for u in solar["unprotected"]
              if u["severity"] == "error"}
    assert errors == {("J2", "A5", "CC1"), ("J2", "B5", "CC2"),
                      ("J2", "A6", "D+"), ("J2", "B6", "D+"),
                      ("J2", "A7", "D-"), ("J2", "B7", "D-")}
    assert solar["warning_count"] == 8          # VBUS x4 on each port
    assert {(p["ref"], p["name"]) for p in solar["no_victim"]} == {
        ("J1", "CC1"), ("J1", "CC2"), ("J1", "D+"), ("J1", "D-")}


def test_solar_charger_lists_what_it_treated_as_internal(solar):
    assert {c["ref"]: c["reason"] for c in solar["internal"]} == {
        "J3": "generic pin header / socket",
        "J4": "debug / programming header",
        "J5": "generic pin header / socket",
        "J6": "generic pin header / socket",
        "J7": "generic pin header / socket",
        "J8": "generic pin header / socket"}
    assert solar["test_points_ignored"] == 8
