"""#854 — a forgotten supply pin, a rail with no source and a part that cannot be built.

The sheet writer marks a pin the spec leaves out no-connect and flags a rail nothing
drives, so ERC is silent about both; ``check_spec``, the build result and ``verify`` say it.
"""
from __future__ import annotations

import json
import shutil

import pytest
from silkrein.analysis.analysis import NetGraph, check_open_supply_pins
from silkrein.authoring.authoring.spec_check import RULES, check_spec
from silkrein.core.authoring.sch.supply_pins import DOUBTFUL, NEEDED, judge_open_pin
from silkrein.core.sch_build_error import SchematicBuildError
from silkrein.server.verify_summary import bring_up

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.schematic import describe_project
from tests._spec_faults_854 import (
    C0603,
    FAULTS,
    HEADER,
    R0603,
    cut,
    join,
    net,
    put,
    sensor,
)

needs_kicad = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


def _check(spec: dict) -> dict:
    return check_spec(spec, forecast=False)


def _found(spec: dict) -> dict[str, list[str]]:
    """``{rule: [message]}`` of the rules of this file."""
    out: dict[str, list[str]] = {}
    for f in _check(spec)["findings"]:
        if f["rule"] in FAULTS:
            out.setdefault(f["rule"], []).append(f["message"])
    return out


def test_the_board_without_a_fault_has_no_finding():
    got = _check(sensor())
    assert got["ok"] is True and _found(sensor()) == {} and got["pins_not_in_spec"] == {}


@pytest.mark.parametrize("rule", sorted(FAULTS))
def test_each_fault_is_named(rule):
    spec, words = FAULTS[rule]
    said = " | ".join(_found(spec).get(rule, ()))
    assert said and all(w in said for w in words), said
    if RULES[rule] == "error":
        assert _check(spec)["ok"] is False


# --- supply pins ------------------------------------------------------------------------

def test_the_finding_carries_the_code_the_build_refuses_with():
    rows = [f for f in _check(sensor(cut("U1", "1", "7")))["findings"]
            if f["rule"] == "structure.supply_pin_unwired"]
    assert rows and all(f.get("code") == "supply_pin_unwired" for f in rows)


def test_plan_placement_answers_the_refusal_instead_of_raising(tmp_path):
    """With ``build_project_options`` the plan runs the build's own gates."""
    from silkrein.server.tools import placement_plan
    plan = getattr(placement_plan.plan_placement, "fn", placement_plan.plan_placement)
    res = plan(sensor(cut("U1", "8")), str(tmp_path / "p.plan.json"), build_project_options={})
    assert res["refused"] is True and res["ok"] is False
    assert res["error"]["code"] == "supply_pin_unwired"
    assert res["error"]["detail"] == {"pins": {"U1": ["8"]}}
    assert list(tmp_path.iterdir()) == []


def test_a_part_in_no_net_at_all_is_warned_of_and_not_refused(tmp_path):
    """The gate's rows are of parts the spec wires somewhere. A chip listed with nothing on
    it builds, and the result says it has no supply."""
    spec = sensor()
    for row in spec["nets"]:
        row["nodes"] = [n for n in row["nodes"] if n[0] != "U1"]
    found = _check(spec)
    assert found["ok"] is True
    assert "structure.part_in_no_net" in {f["rule"] for f in found["findings"]}
    assert "structure.supply_pin_unwired" not in {f["rule"] for f in found["findings"]}
    res = build_project(spec, tmp_path, project_name="p")
    assert res["ok"] is True
    assert any(w.startswith("U1 has no supply:") for w in res["warnings"])


def test_every_ground_left_out_is_named():
    rows = _found(sensor(cut("U1", "1", "7")))["structure.supply_pin_unwired"]
    assert len(rows) == 2 and "U1.1 (GND)" in rows[0] and "U1.7 (GND)" in rows[1]


@pytest.mark.parametrize("said", [{"8": "fed through the sensor's own pad"}, ["8"]])
def test_a_pin_the_spec_declares_open_is_no_finding(said):
    got = _check(sensor(cut("U1", "8"), put("U1", no_connect=said)))
    assert got["ok"] is True and got["pins_not_in_spec"] == {}


def test_a_declared_pin_that_is_wired_is_refused():
    with pytest.raises(ValueError, match=r"no_connect lists pin 8.*'\+3V3'"):
        parse_spec(sensor(put("U1", no_connect=["8"])))
    with pytest.raises(ValueError, match="dict of pin"):
        parse_spec(sensor(put("U1", no_connect="8")))


def _esp32(*ground: str) -> dict:
    return {"parts": [{"ref": "U1", "value": "ESP32", "symbol": "RF_Module:ESP32-WROOM-32",
                       "footprint": "RF_Module:ESP32-WROOM-32"},
                      {"ref": "J1", "value": "IN", "symbol": "Connector_Generic:Conn_01x02",
                       "footprint": HEADER.format(2)}],
            "nets": [{"name": "+3V3", "nodes": [["J1", "1"], ["U1", "2"]]},
                     {"name": "GND", "nodes": [["J1", "2"], *(["U1", g] for g in ground)]}]}


def test_hidden_ground_pins_stacked_on_a_wired_one_are_no_finding():
    got = _check(_esp32("1"))
    assert not _found(_esp32("1")) and got["ok"] is True
    assert not {"15", "38", "39"} & set(got["pins_not_in_spec"]["U1"])
    assert "structure.supply_pin_unwired" in _found(_esp32())


@pytest.mark.parametrize(("name", "kind", "connector", "grounded", "said"), [
    ("VDD", "power_in", False, True, NEEDED), ("GND", "power_in", False, False, NEEDED),
    ("EP", "power_in", False, True, DOUBTFUL), ("EP", "power_in", False, False, NEEDED),
    ("-12V", "power_in", True, True, DOUBTFUL), ("V_{SS}", "passive", False, False, DOUBTFUL),
    ("NC", "power_in", False, True, None), ("PA3", "bidirectional", False, True, None),
    ("VDD", "no_connect", False, True, None), ("VDD_EN", "input", False, True, None)])
def test_what_an_open_pin_means(name, kind, connector, grounded, said):
    assert judge_open_pin(name, kind, connector=connector, grounded=grounded) == said


# --- rails ------------------------------------------------------------------------------

def _source(symbol: str, value: str, footprint: str, *nodes) -> dict:
    """The sensor board whose 3.3 V comes from part ``X9`` and no longer from J1."""
    return sensor(cut("J1", "1"),
                  lambda s: s["parts"].append({"ref": "X9", "symbol": symbol, "value": value,
                                               "footprint": footprint}),
                  *(join(name, ("X9", pin)) for name, pin in nodes),
                  *(join(name, ("J1", "1")) for name, _pin in nodes if name == "VIN"))


@pytest.mark.parametrize("spec", [
    _source("Regulator_Linear:AP2112K-3.3", "AP2112K", "Package_TO_SOT_SMD:SOT-23-5",
            ("VIN", "1"), ("VIN", "3"), ("GND", "2"), ("+3V3", "5")),
    _source("Device:L", "10uH", "Inductor_SMD:L_0805_2012Metric", ("VIN", "1"), ("+3V3", "2")),
    _source("Device:R", "0R", R0603, ("VIN", "1"), ("+3V3", "2")),
    sensor(lambda s: net(s, "+3V3").update(name="VBUS")),
    sensor(cut("J1", "1"), lambda s: net(s, "+3V3").update(driven_external=True)),
], ids=["regulator", "inductor", "0R", "connector", "driven_external"])
def test_a_fed_rail_is_no_finding(spec):
    assert not [r for r in _found(spec) if r.startswith("netplan.rail")]


def test_a_pull_up_and_a_capacitor_feed_nothing():
    dead = sensor(cut("J1", "1"))              # R1, R2 (4.7k) and C1 stay on the rail
    assert "U1.8 (VDD)" in _found(dead)["netplan.rail_without_source"][0]


def test_the_verdict_does_not_hang_on_the_name_of_the_net():
    for name in ("+3.3V", "N7", "3V3_EN"):
        spec = sensor(join(name, ("U1", "8"), ("U1", "6"), ("C1", "1")))
        assert "netplan.rail_without_source" in _found(spec), name


def test_the_capacitor_pin_of_a_regulator_inside_a_fed_chip_is_a_warning():
    spec = sensor(join("VCORE", ("U1", "6"), ("C1", "1")))
    rows = _found(spec)
    assert "U1.6 (VDDIO)" in rows["netplan.rail_source_unknown"][0]
    assert "netplan.rail_without_source" not in rows and _check(spec)["ok"] is True


@pytest.mark.parametrize("other", ["+3V3A", "3V3_EN", "+5V", "VDD_3V3"])
def test_other_rails_are_not_two_spellings_of_one(other):
    rows = _found(sensor(join(other, ("R1", "1"), ("R2", "1"))))
    assert "netplan.rail_spelled_twice" not in rows


# --- values -----------------------------------------------------------------------------

@pytest.mark.parametrize("value", ["4K7", "4.7 k", "4.7kΩ", "4,7k", "0R", "4.7k 1%", "DNP",
                                   "RC0603FR-074K7L", "4.7k/0.1W"])
def test_a_value_people_write_is_no_finding(value):
    assert _found(sensor(put("R1", value=value))) == {}


@pytest.mark.parametrize(("ref", "value"), [("R1", "-4.7k"), ("C1", "100MF"), ("C1", "0")])
def test_a_value_that_cannot_be(ref, value):
    assert "parts.value_unreadable" in _found(sensor(put(ref, value=value)))


def test_a_connector_drawn_as_a_resistor_has_no_value_to_read():
    spec = sensor(lambda s: s["parts"].append(
        {"ref": "J2", "symbol": "Device:R", "value": "12V_IN", "footprint": HEADER.format(2)}),
        join("+3V3", ("J2", "1")), join("GND", ("J2", "2")))
    assert _found(spec) == {}


def test_a_footprint_with_too_few_pads_has_the_message_of_the_build(tmp_path):
    spec = sensor(put("U1", footprint="Package_TO_SOT_SMD:SOT-23"))
    (said,) = _found(spec)["structure.node_without_pad"]
    with pytest.raises(ValueError, match="has no pad for") as refused:
        build_project(spec, tmp_path, project_name="t")
    assert said.partition(" The build refuses")[0].rstrip(".") in str(refused.value)


# --- the build and verify -----------------------------------------------------------------

@needs_kicad
def test_the_build_names_what_it_hides_and_verify_finds_the_open_pin(tmp_path):
    spec = sensor(cut("U1", "8"), join("+3.3V", ("U1", "6"), ("U1", "2")))
    res = build_project(spec, tmp_path, project_name="t", strict_supply_pins=False)
    assert res["ok"] is True and res["schematic_erc"]["errors"] == 0      # what ERC sees
    assert {r["net"]: r["external_pin"] for r in res["pwr_flags"]} == {
        "+3.3V": None, "+3V3": "J1.1", "GND": "J1.2"}
    assert (tmp_path / "t.kicad_sch").read_text().count('(lib_id "power:PWR_FLAG")') == 3
    assert res["spec_check"]["pins_not_in_spec"] == {"U1": ["8"]}
    said = " | ".join(res["warnings"])
    assert "supply pin U1.8 (VDD)" in said and "net '+3.3V' feeds" in said
    row = bring_up(tmp_path / "t.kicad_sch", describe_project)["checks"]["open_supply_pins"]
    assert row["status"] == "findings" and row["findings"] == 1
    assert (row["worst"][0]["ref"], row["worst"][0]["pin"]) == ("U1", "8")


def test_an_open_supply_pin_is_refused_before_the_search(tmp_path, monkeypatch):
    from silkrein.authoring.authoring import project_builder
    from silkrein.authoring.authoring.sch_refusals import refusal_result
    monkeypatch.setattr(project_builder, "_emit_all", lambda *_a, **_k: pytest.fail("searched"))
    with pytest.raises(SchematicBuildError) as info:
        build_project(sensor(cut("U1", "1", "7")), tmp_path, project_name="t")
    exc = info.value
    assert exc.code == "supply_pin_unwired" and exc.parts == ("U1",)
    assert exc.detail == {"pins": {"U1": ["1", "7"]}} and "no_connect" in exc.hint
    assert "U1.1 (GND)" in str(exc) and "U1.7 (GND)" in str(exc)
    assert list(tmp_path.iterdir()) == []                  # no file written
    json.dumps(refusal_result(exc))


def _short(monkeypatch) -> None:
    """KiCad's netlist of the sheet with nets SDA and SCL as one."""
    from silkrein.core.authoring import netlist_partition
    real = netlist_partition._export_netlist

    def bonded(sch):
        nets = dict(real(sch))
        both = [n for n, nodes in nets.items() if {("U1", "3"), ("U1", "4")} & set(nodes)]
        assert len(both) == 2, nets
        nets[both[0]] = set(nets[both[0]]) | set(nets.pop(both[1]))
        return nets
    monkeypatch.setattr(netlist_partition, "_export_netlist", bonded)


def test_each_refusal_has_its_own_switch(tmp_path):
    """#1187: the net-merge switch does not let an open supply pin through, and the message
    offers the declaration, not that switch."""
    with pytest.raises(SchematicBuildError) as info:
        build_project(sensor(cut("U1", "8")), tmp_path, project_name="t",
                      strict_net_merge=False)
    exc = info.value
    assert exc.code == "supply_pin_unwired" and "strict_net_merge" not in str(exc) + exc.hint
    assert str(exc).index("no_connect") < str(exc).index("strict_supply_pins")


@needs_kicad
def test_an_open_supply_pin_let_through_leaves_the_merged_net_refusal_on(tmp_path, monkeypatch):
    """#1187. The mark stays on the pin (ERC is silent), so the finding has to say it."""
    spec = sensor(cut("U1", "8"))
    res = build_project(spec, tmp_path / "a", project_name="t", strict_supply_pins=False)
    assert res["ok"] is True and res["strict_defaults"]["strict_net_merge"] is True
    assert res["netlist_partition"]["ok"] is True
    assert res["spec_check"]["counts"]["by_severity"]["error"] == 1
    assert any("supply_pin_unwired" in w for w in res["warnings"])
    assert "(no_connect" in (tmp_path / "a" / "t.kicad_sch").read_text()
    assert res["schematic_erc"]["errors"] == 0
    _short(monkeypatch)
    with pytest.raises(ValueError, match="merge"):
        build_project(spec, tmp_path / "b", project_name="t", strict_supply_pins=False)


def test_a_chip_in_no_net_at_all_is_a_warning_and_not_refused():
    """#1187, the owner's decision of 31 Dec 2026: it stays a warning."""
    from types import SimpleNamespace

    from silkrein.authoring.authoring.supply_pin_gate import check_supply_pins
    spec = sensor(cut("U1", *map(str, range(1, 9))))
    rows = {f["rule"]: f["severity"] for f in _check(spec)["findings"]}
    assert rows["structure.part_in_no_net"] == "warning"
    assert "structure.supply_pin_unwired" not in rows
    check_supply_pins(SimpleNamespace(strict_supply_pins=True, reuse_schematic="auto",
                                      stock_library_root=None), parse_spec(spec), None)


@pytest.mark.parametrize("spec", [
    sensor(cut("U1", "8"), put("U1", no_connect={"8": "fed by the other pin"})),
    FAULTS["netplan.rail_without_source"][0], FAULTS["structure.supply_pin_doubtful"][0],
    _esp32("1")], ids=["declared", "rail", "doubtful", "stacked"])
def test_what_is_not_refused(spec):
    from types import SimpleNamespace

    from silkrein.authoring.authoring.supply_pin_gate import check_supply_pins
    opts = SimpleNamespace(strict_supply_pins=True, reuse_schematic="auto",
                           stock_library_root=None)
    check_supply_pins(opts, parse_spec(spec), None)


def test_a_board_only_build_warns_of_the_open_pin(tmp_path):
    res = build_project(sensor(cut("U1", "8")), tmp_path, project_name="t", schematic=False)
    assert any("supply_pin_unwired" in w for w in res["warnings"])


@needs_kicad
def test_a_hierarchical_build_lists_the_flags_of_its_sub_sheets(tmp_path):
    spec = sensor(*(put(r, sheet="sense") for r in ("U1", "C1")),
                  *(put(r, sheet="io") for r in ("J1", "R1", "R2")))
    res = build_project(spec, tmp_path, project_name="t")
    assert [r["net"] for r in res["pwr_flags"]] == ["+3V3", "GND"]


def _graph(*nodes: tuple[str, str, str, str]) -> NetGraph:
    nets: dict[str, list[dict]] = {}
    for name, pin, function, kind in nodes:
        nets.setdefault(name, []).append(
            {"ref": "U1", "pin": pin, "pinfunction": function, "pintype": kind})
    return NetGraph.from_describe({
        "components": [{"ref": "U1", "value": "X", "lib_id": "MCU:X", "footprint": C0603}],
        "nets": [{"name": n, "code": i, "nodes": of} for i, (n, of) in enumerate(nets.items())]})


def test_verify_reads_the_pin_and_not_the_net():
    rep = check_open_supply_pins(_graph(
        ("GND", "1", "VSS", "power_in"), ("+3V3", "2", "VDD", "power_in"),
        ("unconnected-(U1-VDDA-Pad3)", "3", "VDDA", "power_in+no_connect"),
        ("unconnected-(U1-EP-Pad4)", "4", "EP", "power_in+no_connect"),
        ("unconnected-(U1-PA0-Pad5)", "5", "PA0", "bidirectional+no_connect"),
        ("/sub/unconnected-(U1-VBAT-Pad6)", "6", "VBAT", "power_in")))
    assert [v["pin"] for v in rep["violations"]] == ["3", "6"]
    assert [v["pin"] for v in rep["undecided"]] == ["4"] and rep["supply_pins"] == 5
