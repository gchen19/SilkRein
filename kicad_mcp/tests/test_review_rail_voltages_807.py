"""#807 — a review judges a rail at the voltage somebody stated, and a row that judged
nothing is not a pass.

Before: ``design_review`` took no ``rail_voltages``, so a 2S pack on ``VBAT`` was judged
at 3.7 V and a 5 V pin on it passed; a spec with no part passed derating; a rail whose
``voltage_v`` the spec declares was still listed as guessed; and one misspelt rail name
made ``analyze_power_tree`` raise instead of returning the tree.
"""
from __future__ import annotations

import json
import shutil
from itertools import pairwise
from pathlib import Path

import pytest
from silkrein.analysis.analysis import NetGraph, annotate
from silkrein.authoring.authoring.rail_budget import check_rail_budget
from silkrein.server import design_review as dr
from silkrein.server import design_review_rows as rows
from silkrein.server.tools import analysis, core, signal_integrity

import kicad_mcp  # noqa: F401  (puts packages/*/src on sys.path)

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
SCH = Path("a.kicad_sch")
FIVE_VOLT_PIN = {"pin_voltage": {"overrides": {"U1,1": {"v_max": 5.0, "kind": "power_in"}}}}


def _fn(tool):
    return getattr(tool, "fn", tool)


def _pin(ref, num, name, kind):
    return {"ref": ref, "pin": num, "pinfunction": name, "pintype": kind}


def _pack(rail="VBAT"):
    """A part with a 5 V supply pin on a battery rail, and a 3.3 V part it drives."""
    return {
        "components": [{"ref": "U1", "value": "X", "lib_id": "x:y"},
                       {"ref": "U2", "value": "Y", "lib_id": "x:z"},
                       *({"ref": c, "value": "1uF", "lib_id": "Device:C"} for c in ("C1", "C2")),
                       {"ref": "J1", "value": "PACK", "lib_id": "Connector:Conn_01x02_Pin"}],
        "nets": [{"name": rail, "nodes": [_pin("U1", "1", "VCC", "power_in"),
                                          _pin("C1", "1", None, "passive"),
                                          _pin("J1", "1", "Pin_1", "passive")]},
                 {"name": "+3V3", "nodes": [_pin("U2", "1", "VCC", "power_in"),
                                           _pin("C2", "1", None, "passive")]},
                 {"name": "SIG", "nodes": [_pin("U1", "3", "TX", "output"),
                                           _pin("U2", "3", "RX", "input")]},
                 {"name": "GND", "nodes": [_pin("U1", "2", "GND", "power_in"),
                                           _pin("U2", "2", "GND", "power_in"),
                                           _pin("C1", "2", None, "passive"),
                                           _pin("C2", "2", None, "passive"),
                                           _pin("J1", "2", "Pin_2", "passive")]}]}


def _review(described=None, **kw):
    return dr.Review(SCH, None, describe=lambda _p: described or _pack(), **kw)


# --- the caller's voltages reach the rows ---------------------------------------------

@pytest.mark.parametrize("given", [{"VBAT": 8.4}, {"VBAT": [6.0, 8.4]}])
def test_a_2s_pack_flags_a_5v_pin_in_the_review_as_in_the_tool(monkeypatch, given):
    monkeypatch.setattr(analysis, "describe_project", lambda *_a, **_k: _pack("/pwr/VBAT"))
    tool = _fn(analysis.check_pin_voltage_tolerance_tool)(
        "a.kicad_pro", rail_voltages=given, **FIVE_VOLT_PIN["pin_voltage"])
    seen = _review(_pack("/pwr/VBAT"), inputs=FIVE_VOLT_PIN, rail_voltages=given)
    row = rows.pin_voltage(seen)
    assert row["status"] == "findings"
    assert row["findings"] == tool["violation_count"] == 1
    worst = {k: tool["violations"][0][k] for k in row["worst"][0]}
    assert row["worst"] == [worst]
    assert worst["driving_v"] == 8.4
    # by name alone the pack is one cell
    assert not rows.pin_voltage(_review(_pack("/pwr/VBAT"), inputs=FIVE_VOLT_PIN))["findings"]


def test_the_bring_up_row_compares_parts_at_the_stated_voltage():
    assert dr._bring_up(_review())["status"] != "findings"          # 3.7 V against 3.3 V
    row = dr._bring_up(_review(rail_voltages={"VBAT": 8.4}))
    assert (row["status"], row["worst"][0]["check"]) == ("findings", "voltage_mismatches")


def test_the_connector_row_rates_a_clamp_at_the_stated_voltage():
    board = _pack()
    board["components"].append({"ref": "D1", "value": "SMBJ6.0A", "lib_id": "Device:D_TVS"})
    board["nets"][0]["nodes"].append(_pin("D1", "1", "K", "passive"))
    board["nets"][3]["nodes"].append(_pin("D1", "2", "A", "passive"))
    ext = {"connector_protection": {"external": ["J1"]}}
    plain = rows.connector_protection(_review(board, inputs=ext))
    assert "voltage is not known" in plain["reason"]
    row = rows.connector_protection(_review(board, inputs=ext, rail_voltages={"VBAT": 8.4}))
    assert (row["status"], row["worst"][0]["verdict"]) == ("findings", "below_line")


@pytest.mark.parametrize("name", ["VBAT", "/VBAT"])
def test_the_derating_row_takes_the_stated_voltage_and_leaves_the_spec_alone(name):
    spec = {"parts": [{"ref": "C1", "value": "1uF", "footprint": "0603",
                       "ratings": {"voltage_v": 6.3, "dielectric": "C0G"}}],
            "nets": [{"name": "VBAT", "nodes": [["C1", "1"]]},
                     {"name": "GND", "nodes": [["C1", "2"]]}]}
    before = json.dumps(spec)
    assert rows.derating(dr.Review(None, None, spec=spec))["status"] == "pass"
    over = rows.derating(dr.Review(None, None, spec=spec, rail_voltages={name: 8.4}))
    assert (over["status"], over["worst"][0]["ref"]) == ("findings", "C1")
    assert json.dumps(spec) == before
    alone = dr.run(dr.Review(None, None, spec=spec, rail_voltages={"VBAT": 8.4}))
    assert alone["rail_voltages"] == {"applied": {"VBAT": 8.4}, "unmatched": []}


def test_the_drop_row_gets_the_lowest_voltage_under_the_boards_net_names(monkeypatch, tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(segment")
    seen = {}

    def tool(_pcb, **given):
        seen.update(given)
        return {"ok": True, "rails": [], "worst": None}
    monkeypatch.setattr(signal_integrity, "analyze_all_power_rails_tool", tool)
    monkeypatch.setattr(dr.Review, "board_nets", lambda _s: ["/pwr/VBAT", "VNEG", "VSYS"])
    rows.pdn_drop(dr.Review(
        None, pcb, rail_voltages={"VBAT": [6.0, 8.4], "VNEG": -12, "VSYS": 4},
        inputs={"pdn_drop": {"currents": {"VSYS": []}, "rail_voltages": {"VSYS": 3.5}}}))
    assert seen["rail_voltages"] == {"/pwr/VBAT": 6.0, "VNEG": 12.0, "VSYS": 3.5}


# --- what is wrong with them is said ---------------------------------------------------

def test_a_misspelt_rail_is_listed_and_its_row_is_no_pass():
    board = _pack()
    board["components"].pop(1)                    # U1's rated supply pin is all there is
    board["nets"] = [{**n, "nodes": [p for p in n["nodes"] if p["ref"] != "U2"]}
                     for n in board["nets"] if n["name"] != "SIG"]
    assert rows.pin_voltage(_review(board, inputs=FIVE_VOLT_PIN))["status"] == "pass"
    got = dr.run(_review(board, inputs=FIVE_VOLT_PIN,
                         rail_voltages={"VBATT": 8.4, "+3V3": 3.3}))
    assert got["rail_voltages"] == {"applied": {"+3V3": 3.3}, "unmatched": ["VBATT"]}
    row = got["checks"]["pin_voltage"]
    assert row["status"] == "partly_assessed"
    assert row["unassessed_reasons"][0]["of"] == ["VBATT"]
    assert "rail_voltages" not in dr.run(_review())


@pytest.mark.parametrize(("volts", "said"), [
    ([8.4], "must be a dict"), ({"VBAT": "8.4 V"}, "must be a number of volts"),
    ({"VBAT": float("nan")}, "must be a number of volts"),
    ({"VBAT": [1, 2, 3]}, "must be a number of volts")])
def test_voltages_that_cannot_be_used_are_refused(volts, said):
    got = dr.run(_review(rail_voltages=volts))
    assert got["ok"] is False
    assert said in got["reason"]


def test_a_row_input_of_that_name_is_pointed_at_the_argument():
    got = dr.run(_review(inputs={"pin_voltage": {"rail_voltages": {"VBAT": 8.4}}}))
    assert got["ok"] is False
    assert "argument of the review itself" in got["reason"]


# --- a row with nothing to judge -------------------------------------------------------

def test_each_row_with_nothing_to_judge_says_what_it_did_not_find(monkeypatch):
    from silkrein.core.authoring import netlist_partition
    from silkrein.server.tools import fab
    monkeypatch.setattr(netlist_partition, "check_netlist_partition", lambda *_a: {
        "checked": True, "merged": [], "split": [], "unverified_pins": 0, "spec_nets": 0})
    monkeypatch.setattr(fab, "dft_coverage", lambda *_a, **_k: {"counts": {"nets": 0}})
    empty = {"parts": [], "nets": []}
    blank = {"components": [], "nets": []}
    seen = {
        "no part": rows.derating(dr.Review(None, None, spec=empty)),
        "no net with a pin": rows.netlist_partition(dr.Review(SCH, None, spec=empty)),
        "no net to give a test point": dr._dft(dr.Review(None, Path("a.kicad_pcb"))),
        "no IC pin": rows.pin_voltage(_review(blank)),
        "no external connector": rows.connector_protection(_review(blank))}
    for said, row in seen.items():
        assert row["status"] == "not_assessed", said
        assert said in row["reason"]
        assert "findings" not in row


# --- a voltage the spec declares ---------------------------------------------------------

_HEADER = "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"


def _routed(out: Path, **net) -> Path:
    """A header feeding a resistor from ``VSYS_X``, routed by hand."""
    from silkrein.authoring.authoring.project_builder import build_project
    spec = {"parts": [
        {"ref": "J1", "symbol": "Connector:Conn_01x02_Pin", "value": "IN",
         "footprint": _HEADER, "pcb_at_mm": [105, 108]},
        {"ref": "R1", "symbol": "Device:R", "value": "1k", "pcb_rotation_deg": 270,
         "footprint": "Resistor_SMD:R_0805_2012Metric", "pcb_at_mm": [115, 109.27]}],
        "nets": [{"name": "VSYS_X", "nodes": [["J1", "1"], ["R1", "1"]], **net},
                 {"name": "GND", "nodes": [["J1", "2"], ["R1", "2"]]}],
        "board": {"origin_mm": [100, 100], "size_mm": [30, 20], "layers": 2,
                  "fab_profile": "jlcpcb_2layer"}}
    build_project(spec, out, project_name="p", place_board=False)
    pcb = out / "p.kicad_pcb"
    track = "".join(f'\t(segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width 0.5) '
                    f'(layer "F.Cu") (net 1))\n'
                    for a, b in pairwise([(105, 108), (115, 108.3575)]))
    pcb.write_text(pcb.read_text().rstrip()[:-1] + track + ")\n")
    return pcb


@needs_kicad
def test_a_declared_voltage_is_not_a_guess(tmp_path):
    def drop(pcb, **kw):
        net = next(n for n in dr.Review(None, pcb).board_nets() if n.endswith("VSYS_X"))
        spec = {"net_pattern": net, "total_current_a": 0.005,
                "source": {"ref": "J1", "pad": "1"}, "strategy": "worst_case_pad"}
        return rows.pdn_drop(dr.Review(None, pcb, inputs={"pdn_drop": {"discover": spec}}, **kw))
    guessed = drop(_routed(tmp_path / "a"))
    assert guessed["status"] == "not_assessed"
    assert "give rail_voltages" in guessed["reason"]
    assert drop(_routed(tmp_path / "b", voltage_v=8.4))["status"] == "pass"
    assert drop(tmp_path / "a" / "p.kicad_pcb", rail_voltages={"VSYS_X": 8.4})["status"] == "pass"


# --- the rail budget ---------------------------------------------------------------------

def test_a_misspelt_rail_leaves_the_power_tree_standing(monkeypatch):
    monkeypatch.setattr(analysis, "describe_project", lambda *_a, **_k: _pack())
    got = _fn(analysis.analyze_power_tree)("a.kicad_pro", rail_voltages={"VBATT": 8.4, "VBAT": 7})
    assert {r["name"]: r["voltage_nominal_v"] for r in got["rails"]}["VBAT"] == 7.0
    assert got["rail_voltages"] == {"applied": {"VBAT": 7.0}, "unmatched": ["VBATT"]}
    assert got["rail_budget"]["unmatched_rail_voltages"] == ["VBATT"]


def test_a_budget_reports_a_misspelt_rail_only_when_there_is_one():
    graph = NetGraph.from_describe(_pack())
    annotate(graph)
    assert check_rail_budget(graph, rail_voltages={"NOPE": 5})["unmatched_rail_voltages"] == [
        "NOPE"]
    assert "unmatched_rail_voltages" not in check_rail_budget(graph, rail_voltages={"VBAT": 8})


def test_the_tool_passes_its_argument_on(monkeypatch, tmp_path):
    seen = {}
    (tmp_path / "p.kicad_sch").write_text("(kicad_sch)")
    monkeypatch.setattr(dr, "run", lambda r: seen.update(v=r.rail_voltages) or {"ok": False})
    _fn(core.design_review)(str(tmp_path / "p.kicad_sch"), rail_voltages={"VBAT": 8.4})
    assert seen["v"] == {"VBAT": 8.4}
