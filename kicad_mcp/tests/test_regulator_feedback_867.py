"""#867: a buck is judged on the rail behind its inductor, not on its internal VCC, and
its feedback divider is compared with the rail.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from silkrein.analysis.analysis.annotate import annotate
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.authoring.authoring.rail_budget import check_rail_budget

BUCK = (Path(__file__).resolve().parents[2]
        / "evals/fixtures/planted_defects/buck_5v_2a/project/buck_5v.kicad_sch")
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")


def _graph(parts: dict, nets: dict) -> NetGraph:
    """``parts``: {ref: "Lib:Symbol value"}; ``nets``: {name: "U1.4:FB:input R1.2"}."""
    split = {n: [x.split(".") for x in text.split()] for n, text in nets.items()}
    g = NetGraph.from_describe({
        "components": [{"ref": r, "lib_id": v.split(" ")[0], "value": v.split(" ", 1)[1],
                        "properties": {}} for r, v in parts.items()],
        "nets": [{"name": n, "code": i, "nodes": [
            {"ref": ref, "pin": pin.split(":")[0],
             "pinfunction": (pin.split(":") + [None] * 2)[1],
             "pintype": (pin.split(":") + [None] * 2)[2] or "passive"}
            for ref, pin in nodes]} for i, (n, nodes) in enumerate(split.items())]})
    annotate(g)
    return g


PARTS = {"J1": "Connector_Generic:Conn_01x02 12V", "U1": "Regulator_Switching:TPS562200 TPS562200",
         "L1": "Device:L 2.2uH", "C3": "Device:C 22uF", "R1": "Device:R 33.2k",
         "R2": "Device:R 10k", "C9": "Device:C 10pF"}
NETS = {"+12V": "J1.1 U1.3:VIN:power_in", "GND": "J1.2 U1.1:GND:power_in C3.2 R2.2",
        "+3V3": "L1.2 C3.1 R1.1 C9.1", "SW": "U1.2:SW:output L1.1",
        "FB": "U1.4:VFB:input R1.2 R2.1 C9.2"}
FULL = {"loads": {"+3V3": 0.5}, "rail_voltages": {"+12V": [11, 13]},
        "regulators": {"U1": {"i_out_max_a": 2, "efficiency": 0.9, "theta_ja_c_per_w": 90,
                              "v_ref": 0.765}}}


def _move(nets: dict, node: str, to: str | None) -> dict:
    out = {n: " ".join(x for x in t.split() if x.split(":")[0] != node) for n, t in nets.items()}
    whole = next(x for t in nets.values() for x in t.split() if x.split(":")[0] == node)
    if to:
        out[to] = f"{out.get(to, '')} {whole}".strip()
    return {n: t for n, t in out.items() if t}


def _run(parts=None, nets=None, *, v_ref: float | None = 0.765, **over) -> dict:
    kw = json.loads(json.dumps({**FULL, **over}))
    kw["regulators"]["U1"].pop("v_ref")
    if v_ref:
        kw["regulators"]["U1"]["v_ref"] = v_ref
    return check_rail_budget(_graph({**PARTS, **(parts or {})}, nets or NETS), **kw)


def _fb(rep: dict) -> dict:
    return rep["regulators"][0]["feedback"]


# --- SCH-09: the divider --------------------------------------------------------------

def test_the_right_divider_passes_and_says_what_it_gives():
    rep = _run()
    assert rep["status"] == "no_findings", rep["not_assessed"]
    assert _fb(rep)["output_v"] == pytest.approx(0.765 * (1 + 3.32), abs=1e-3)
    assert rep["regulators"][0]["output_v"] == 3.3
    assert rep["regulators"][0]["output_v_source"] == "rail name"


@pytest.mark.parametrize(("r1", "r2", "volts"), [
    ("52.3k", "10k", 4.77), ("10k", "33.2k", 0.995)], ids=["wrong_value", "exchanged"])
def test_a_divider_for_another_voltage(r1, r2, volts):
    rep = _run({"R1": f"Device:R {r1}", "R2": f"Device:R {r2}"})
    finding, = rep["findings"]
    assert (finding["check"], finding["severity"], finding["ref"]) == ("feedback", "error", "U1")
    assert _fb(rep)["output_v"] == pytest.approx(volts, abs=0.01)
    assert "0.765 V" in finding["message"] and "+3V3" in finding["message"]
    unread = _run({"R1": f"Device:R {r1}", "R2": f"Device:R {r2}"}, v_ref=None)
    assert unread["status"] == "partly_assessed" and not unread["findings"]
    gap, = unread["not_assessed"]
    assert gap["check"] == "feedback" and gap["needs"] == ["regulators.U1.v_ref"]


@pytest.mark.parametrize("v_ref", [None, 0.765])
@pytest.mark.parametrize(("nets", "says"), [
    (_move(NETS, "R1.1", "+12V"), "+12V"),
    (_move(_move(NETS, "R2.1", None), "R2.2", None), "ground"),
    (_move(NETS, "U1.4", "unconnected-(U1-VFB-Pad4)"), "not connected"),
    (_move(NETS, "R1.1", "SW"), "SW"),
    (_move(_move(NETS, "R1.1", None), "R1.2", None), "no resistor"),
], ids=["top_on_input", "no_bottom", "fb_open", "top_on_switch_node", "no_top"])
def test_a_broken_divider_needs_no_reference(nets, says, v_ref):
    rep = _run(nets=nets, v_ref=v_ref)
    finding, = rep["findings"]
    assert (finding["check"], finding["severity"]) == ("feedback", "error")
    assert says in finding["message"]


def test_no_bottom_resistor_is_right_for_an_output_at_the_reference():
    nets = _move(_move(NETS, "R2.1", None), "R2.2", None)
    rep = _run(nets=nets, rail_voltages={"+12V": [11, 13], "+3V3": 0.765})
    assert _fb(rep)["status"] == "no_findings"
    assert rep["regulators"][0]["output_v_source"] == "stated"


def test_split_legs_a_link_and_an_unpopulated_option_are_solved():
    parts = {"R1": "Device:R 30k", "R3": "Device:R 3.2k", "R4": "Device:R DNP",
             "R5": "Device:R 1k", "TP1": "Connector:TestPoint TP"}
    nets = {**NETS, "+3V3": "L1.2 C3.1 R1.1 C9.1 R4.1", "MID": "R1.2 R3.1",
            "GND": NETS["GND"] + " R4.2",
            "DIV": "R3.2 R2.1 R5.1 C9.2 TP1.1", "FB": "R5.2 U1.4:VFB:input"}
    assert _fb(_run(parts, nets))["output_v"] == pytest.approx(0.765 * 4.32, abs=1e-3)


def test_what_cannot_be_solved_is_not_a_pass_and_not_a_finding():
    trim = {**NETS, "FB": NETS["FB"] + " R9.1", "DAC": "R9.2 U5.1:DAC1:output"}
    more = {"R9": "Device:R 100k", "U5": "MCU:X MCU"}
    assert "DAC" in _fb(_run(more, trim))["reason"]
    on_net = {**NETS, "FB": NETS["FB"] + " U5.1"}
    assert "U5" in _fb(_run(more, on_net))["reason"]
    unread = _fb(_run({"R1": "Device:R see_note"}))
    assert unread["status"] == "not_assessed" and "R1" in unread["needs"][0]
    # sensed behind a diode in series with the output: a wanted arrangement
    diode = {**_move(NETS, "R1.1", "+3V0"), "+3V0": "R1.1 D1.1"}
    diode["+3V3"] += " D1.2"
    assert _fb(_run({"D1": "Device:D SS14"}, diode))["status"] == "not_assessed"


def test_a_feedback_pin_on_the_output_itself():
    nets = {**_move(_move(_move(_move(NETS, "R2.1", None), "R2.2", None), "R1.1", None),
                    "R1.2", None)}
    nets = _move(_move(nets, "C9.2", None), "U1.4", "+3V3")
    asked = _fb(_run(nets=nets, v_ref=None))
    assert asked["status"] == "not_assessed" and asked["needs"] == ["regulators.U1.v_ref"]
    assert _fb(_run(nets=nets))["status"] == "findings"             # regulates at 0.765 V
    assert _fb(_run(nets=nets, v_ref=3.3))["status"] == "no_findings"


def test_a_floating_regulator_has_its_reference_above_adj():
    """LM317: 1.25 V between OUT and ADJ, so 1.25 (1 + 390/240)."""
    parts = {"U1": "Regulator_Linear:LM317_TO-220 LM317", "R1": "Device:R 240",
             "R2": "Device:R 390"}
    nets = {"+5V": "J1.1 U1.3:VI:power_in", "GND": "J1.2 C3.2 R2.2",
            "+3V3": "U1.2:VO:power_out C3.1 R1.1", "FB": "U1.1:ADJ:input R1.2 R2.1"}
    rep = check_rail_budget(_graph({**PARTS, **parts}, nets),
                            regulators={"U1": {"v_ref": 1.25}})
    assert _fb(rep)["status"] == "no_findings"
    assert _fb(rep)["output_v"] == pytest.approx(1.25 * (1 + 390 / 240), abs=1e-3)


def test_a_part_without_a_feedback_pin():
    fixed = _move(NETS, "U1.4", None)
    assert _fb(_run(nets=fixed, v_ref=None))["status"] == "not_applicable"
    assert _fb(_run(nets=fixed))["status"] == "not_assessed"        # v_ref was used by nothing
    other = {**NETS, "FB": NETS["FB"].replace("VFB", "SENSE")}
    assert "SENSE" in _fb(_run(nets=other, v_ref=None))["reason"]


def test_a_rail_whose_name_gives_no_voltage_takes_the_dividers():
    nets = {("VOUT" if n == "+3V3" else n): t for n, t in NETS.items()}
    rep = _run(nets=nets, loads={"VOUT": 0.5})
    row = rep["regulators"][0]
    assert (row["output_v"], row["output_v_source"]) == (pytest.approx(3.305, abs=1e-3), "divider")
    assert row["dissipation"]["status"] == "no_findings"
    assert row["feedback"]["needs"] == ["rail_voltages.VOUT"]       # nothing to compare it with
    blind = _run(nets=nets, loads={"VOUT": 0.5}, v_ref=None)["regulators"][0]
    assert blind["output_v"] is None and blind["output_v_source"] is None


def test_the_reference_comes_from_the_saved_datasheet_table(tmp_path):
    (tmp_path / "t.electrical_characteristics.json").write_text(json.dumps({
        "format": "kicad_mcp.electrical_characteristics/1", "mpn": "TPS562200", "parameters": [
            {"quantity": "feedback_voltage", "parameter": "Feedback voltage", "symbol": "VFB",
             "min": 0.749, "typ": 0.765, "max": 0.781, "unit": "V", "conditions": None,
             "page": 5}]}))
    rep = _run(v_ref=None, electrical_characteristics_dir=str(tmp_path))
    assert not rep["table_problems"]
    assert _fb(rep)["status"] == "no_findings"
    assert "TPS562200" in _fb(rep)["v_ref"]["source"]
    wrong = _run({"R1": "Device:R 52.3k"}, v_ref=None,
                 electrical_characteristics_dir=str(tmp_path))
    assert _fb(wrong)["status"] == "findings"


# --- SCH-08: the internal VCC ---------------------------------------------------------

LMR = {**{k: PARTS[k] for k in ("J1", "L1", "C3", "R1", "R2", "C9")}, "C4": "Device:C 1uF",
       "U1": "Regulator_Switching:LMR33630ADDA LMR33630ADDA"}
LMR_NETS = {**NETS, "VCC": "U1.6:VCC:power_out C4.1", "GND": NETS["GND"] + " C4.2"}


@needs_kicad
def test_ten_amps_from_the_three_amp_buck_of_the_fixture():
    from silkrein.core.schematic import describe_project
    g = NetGraph.from_describe(describe_project(str(BUCK)))
    volts = {"VIN": 12, "VOUT": 5}
    annotate(g, volts)

    def run(amps, **reg):
        return check_rail_budget(g, loads={"VOUT": amps}, rail_voltages=volts, regulators={
            "U1": {"i_out_max_a": 3, "efficiency": 0.9, "theta_ja_c_per_w": 40, **reg}})
    over = run(10)
    assert [r["output_rail"] for r in over["regulators"]] == ["VOUT"]
    assert over["regulators"][0]["internal_supplies"] == ["VCC"]
    finding = next(f for f in over["findings"] if f["check"] == "output_current")
    assert finding["severity"] == "error"
    assert "10 A" in finding["message"] and "3 A" in finding["message"]
    clean = run(2, v_ref=1.0)
    assert clean["status"] == "no_findings", (clean["findings"], clean["not_assessed"])
    assert "unused_loads" not in clean


def test_a_load_that_no_row_used_is_listed():
    kw = {"loads": {"VCC": 0.005, "+12V": 1.5, "+3V3": 0.5}}
    rep = check_rail_budget(_graph(LMR, LMR_NETS), **kw)
    assert [(u["load"], u["amps"]) for u in rep["unused_loads"]] == [("VCC", 0.005), ("+12V", 1.5)]
    assert "no regulator" in rep["unused_loads"][1]["reason"]


def test_a_part_load_no_row_used_is_listed_by_part_and_rail():
    g = _graph({**LMR, "K1": "Relay:X RELAY"}, {**LMR_NETS, "+12V": NETS["+12V"] + " K1.1"})
    rep = check_rail_budget(g, loads={"K1": 0.1, "+3V3": 0.5})
    assert [(u["load"], u["rail"]) for u in rep["unused_loads"]] == [("K1", "+12V")]


def test_an_internal_supply_that_feeds_a_part_stays_an_output():
    fed = {**LMR_NETS, "VCC": LMR_NETS["VCC"] + " U2.1:VDD:power_in"}
    g = _graph({**LMR, "U2": "MCU:X MCU"}, fed)
    assert {r["output_rail"] for r in check_rail_budget(g)["regulators"]} == {"VCC", "+3V3"}


def test_a_boosts_inductor_does_not_make_its_input_an_output():
    g = _graph({"U1": "Regulator_Switching:X BOOSTER", "L1": "Device:L 1uH", "R7": "Device:R 10",
                "J1": "Connector:X IN"},
               {"+BATT": "J1.1 L1.1 R7.1", "VF": "R7.2 U1.1:VIN:power_in",
                "SW": "L1.2 U1.2:SW:output", "+5V": "U1.3:VOUT:power_out"})
    assert [r["output_rail"] for r in check_rail_budget(g)["regulators"]] == ["+5V"]
