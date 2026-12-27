"""#699 — a ``design_review`` row that judged one thing of nine is not a pass, the rows
that were always ``not_assessed`` take what they need, a row nobody can check takes a
recorded waiver, and a clean, fully supplied project reaches ``pass_with_waivers``.

The last part builds a small board with KiCad, routes it by hand, exports its fab
package and runs every row on it: nothing is stubbed.
"""
from __future__ import annotations

import json
import shutil
import sys
from itertools import pairwise

import pytest
from silkrein.core.path_policy import guard_kwargs
from silkrein.server import design_review as dr
from silkrein.server import design_review_rows as rows
from silkrein.server import design_review_table as table
from silkrein.server import review_entry
from silkrein.server.tools import core, fab, signal_integrity
from silkrein.server.tools import spice as spice_tools

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
needs_ngspice = pytest.mark.skipif(shutil.which("ngspice") is None, reason="needs ngspice")


def _fn(tool):
    return getattr(tool, "fn", tool)


def _net(name, *nodes):
    return {"name": name, "nodes": [list(n) for n in nodes]}


def _parts(*parts):
    return {"parts": [{"footprint": "0603", **p} for p in parts],
            "nets": [_net("+5V", *((p["ref"], "1") for p in parts)),
                     _net("GND", *((p["ref"], "2") for p in parts))]}


# --- what was not judged is counted, and is not a pass -----------------------------------

def test_derating_with_unrated_parts_is_partly_assessed_and_counts_why():
    spec = _parts({"ref": "C1", "value": "1uF", "ratings": {"voltage_v": 25, "dielectric": "X7R"}},
                  {"ref": "C2", "value": "1uF"}, {"ref": "C3", "value": "1uF"})
    got = dr.run(dr.Review(sch=None, pcb=None, spec=spec))
    row = got["checks"]["derating"]
    assert (row["status"], row["assessed"], row["unassessed"]) == ("partly_assessed", 2, 2)
    assert [r["count"] for r in row["unassessed_reasons"]] == [2]
    assert row["unassessed_reasons"][0]["of"] == ["C2", "C3"]
    assert "no ratings block" in row["unassessed_reasons"][0]["reason"]
    assert row["reason"].startswith("2 of 4 checks not assessed: 2 x ")
    assert "derating" in got["partly_assessed"]
    assert "derating" not in got["passed"]


def test_derating_findings_stay_findings_and_still_count_the_rest():
    spec = _parts({"ref": "C1", "value": "1uF", "ratings": {"voltage_v": 4, "dielectric": "C0G"}},
                  {"ref": "C2", "value": "1uF"})
    row = rows.derating(dr.Review(sch=None, pcb=None, spec=spec))
    assert (row["status"], row["findings"], row["unassessed"]) == ("findings", 1, 1)


def test_derating_with_every_part_rated_passes_and_with_none_is_not_assessed():
    good = {"value": "1uF", "ratings": {"voltage_v": 25, "dielectric": "X7R"}}
    assert rows.derating(dr.Review(None, None, spec=_parts({"ref": "C1", **good})))[
        "status"] == "pass"
    none = rows.derating(dr.Review(None, None, spec=_parts({"ref": "C1", "value": "1uF"})))
    assert none["status"] == "not_assessed"
    assert "findings" not in none


def test_gap_reasons_are_capped_and_every_gap_is_counted():
    out = table.with_gaps(table.row(0), [(f"R{i}", f"why {i}") for i in range(10)], done=1)
    assert out["unassessed"] == 10 == sum(r["count"] for r in out["unassessed_reasons"])
    assert len(out["unassessed_reasons"]) == 7
    empty = table.with_gaps(table.row(0), [], done=0, nothing="no fuse on the board")
    assert (empty["status"], empty["reason"]) == ("not_assessed", "no fuse on the board")
    assert "findings" not in empty
    assert table.with_gaps(table.row(0), [], done=0)["reason"]
    assert table.with_gaps(table.row(2), [], done=0)["status"] == "findings"
    assert table.with_gaps(table.row(0), [], done=1)["status"] == "pass"


def test_a_sheet_that_was_not_scored_is_not_a_legibility_pass(monkeypatch, tmp_path):
    monkeypatch.setattr(dr.vs, "legibility", lambda _s: {
        "status": "partly_assessed", "lethal": 0, "hard": 0, "sheets_scored": 1,
        "not_scored": {"b.kicad_sch": "larger than 4 MB"}})
    row = dr._legibility(dr.Review(sch=tmp_path / "a.kicad_sch", pcb=None))
    assert (row["status"], row["unassessed"]) == ("partly_assessed", 1)


# --- inputs and waivers ---------------------------------------------------------------

@pytest.mark.parametrize(("inputs", "waivers", "said"), [
    ({"thermals": {}}, {}, "no row 'thermals' takes inputs"),
    ({"thermal": {"power": 1}}, {}, "unknown power"),
    ({"thermal": 3}, {}, "must be a dict"),
    ({}, {"spices": {"by": "A", "reason": "b"}}, "no row 'spices'"),
    ({}, {"spice": "not needed"}, "who gives it and why"),
    ({}, {"spice": {"by": "A"}}, "who gives it and why"),
    ({}, {"spice": {"by": " ", "reason": "b"}}, "who gives it and why"),
    ({}, {"drc": {"by": "A", "reason": "b"}}, "drc cannot be waived"),
    ({}, {"erc": {"by": "A", "reason": "b"}}, "erc cannot be waived"),
    ({"connector_protection": {"waivers": {"J1.A5": "bench use"}}}, {},
     '{"J1.A5": {"by": "<name>", "reason": "<why>"}}'),
])
def test_an_input_or_waiver_that_cannot_be_used_is_refused(inputs, waivers, said):
    got = dr.run(dr.Review(None, None, inputs=inputs, waivers=waivers))
    assert got["ok"] is False
    assert said in got["reason"]
    assert "verdict" not in got


def _stub(monkeypatch, **got):
    """Every row passes, except those named in ``got``."""
    for name, (tool, _check) in list(dr.CHECKS.items()):
        monkeypatch.setitem(dr.CHECKS, name,
                            (tool, lambda _r, n=name: dict(got.get(n, table.row(0)))))


def test_every_row_clean_is_a_pass_with_no_waiver(monkeypatch):
    _stub(monkeypatch)
    got = dr.run(dr.Review(None, None))
    assert got["verdict"] == "pass"
    assert set(got["passed"]) == set(dr.CHECKS)
    assert "waived" not in got


def test_a_waiver_covers_what_was_not_checked_and_is_recorded(monkeypatch):
    _stub(monkeypatch, spice=table.na("no bench"),
          derating=table.with_gaps(table.row(0), [("R1", "unrated")], done=3))
    assert dr.run(dr.Review(None, None))["verdict"] == "incomplete"
    by = {"by": "Reviewer A", "reason": "no analog part"}
    half = dr.run(dr.Review(None, None, waivers={"spice": by}))
    assert half["verdict"] == "incomplete"
    got = dr.run(dr.Review(None, None, waivers={"spice": by, "derating": by}))
    assert got["verdict"] == "pass_with_waivers"
    assert got["waived"] == {"spice": by, "derating": by}
    assert not {"spice", "derating"} & set(got["passed"])
    row = got["checks"]["spice"]
    assert (row["status"], row["waived_status"], row["reason"]) == (
        "waived", "not_assessed", "no bench")


def test_a_waiver_hides_no_finding_and_no_crash(monkeypatch):
    _stub(monkeypatch, spice=table.row(2), thermal=table.crashed("kaput"))
    by = {"by": "Reviewer A", "reason": "fine"}
    got = dr.run(dr.Review(None, None, waivers={"spice": by, "thermal": by, "derating": by}))
    assert got["verdict"] == "findings"
    assert got["with_findings"] == ["spice"]
    assert got["failed"] == ["thermal"]
    assert set(got["unused_waivers"]) == {"spice", "thermal", "derating"}
    assert "waived" not in got


def test_paths_inside_inputs_are_confined(monkeypatch, tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setenv("KICAD_MCP_WORKSPACE_ROOT", str(root))
    review = dr.Review(None, None, inputs={"pin_voltage": {"pin_limits_dir": "/etc"}})
    with pytest.raises(ValueError, match="workspace"):
        review.args("pin_voltage")
    with pytest.raises(ValueError, match="workspace"):
        guard_kwargs({"dissipation": {"U1": {"power_w": 1, "datasheet_pdf": "/etc/x.pdf"}}},
                     "analyze_thermal_tool")
    bench = {"source": "/etc/x.cir", "analysis": {"kind": "op"}}
    row = rows.spice(dr.Review(None, None, inputs={"spice": {"benches": [bench]}}))
    assert row["status"] == "failed"
    assert "workspace" in row["error"]


# --- the numbers a caller gives -----------------------------------------------------------

def _spice(monkeypatch, results, benches):
    left = iter(results)
    monkeypatch.setattr(spice_tools, "spice_simulate", lambda **_k: next(left))
    return rows.spice(dr.Review(None, None, inputs={"spice": {"benches": benches}}))


_TRAN = {"ok": True, "kind": "tran", "measured": {"t_rise": 2e-6},
         "metrics": {"/A.B": {"last": 3.3, "max": {"value": 3.5, "at_s": 1e-3}}}}


def _bench(*limits):
    return {"source": "a.cir", "analysis": {"kind": "tran"}, "limits": list(limits)}


def test_spice_is_judged_by_the_limits_given(monkeypatch):
    fine = _bench({"probe": "/A.B", "figure": "last", "at_least": 3.2, "at_most": 3.4},
                  {"measured": "t_rise", "at_most": 1e-5})
    assert _spice(monkeypatch, [_TRAN], [fine])["status"] == "pass"
    high = _bench({"probe": "/A.B", "figure": "max", "at_most": 3.4})
    over = _spice(monkeypatch, [_TRAN], [high])
    assert (over["status"], over["worst"][0]["value"]) == ("findings", 3.5)


def test_spice_without_a_limit_or_a_value_is_no_pass(monkeypatch):
    assert _spice(monkeypatch, [_TRAN], [_bench()])["status"] == "not_assessed"
    part = _spice(monkeypatch, [_TRAN], [_bench({"measured": "t_rise", "at_most": 1},
                                                {"measured": "t_fall", "at_most": 1})])
    assert part["status"] == "partly_assessed"
    assert "t_fall" in part["reason"]
    assert _spice(monkeypatch, [], [_bench({"probe": "A"})])["status"] == "failed"


def test_a_bench_that_fails_hides_no_other_benchs_finding(monkeypatch):
    low = _bench({"probe": "/A.B", "figure": "last", "at_least": 5})
    dead = {"ok": False, "errors": ["singular matrix"]}
    got = _spice(monkeypatch, [dead, _TRAN], [low, low])
    assert (got["status"], got["benches_failed"]) == ("findings", 1)
    good = _bench({"probe": "/A.B", "figure": "last", "at_least": 1})
    assert _spice(monkeypatch, [dead, _TRAN], [good, good])["status"] == "failed"


def _pdn(monkeypatch, tmp_path, rails, **given):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(segment")
    monkeypatch.setattr(signal_integrity, "analyze_all_power_rails_tool",
                        lambda *_a, **_k: {"ok": True, "rails": rails, "worst": None})
    return rows.pdn_drop(dr.Review(None, pcb, inputs={"pdn_drop": given}))


def test_a_rail_judged_at_an_assumed_voltage_is_not_a_pass(monkeypatch, tmp_path):
    rail = {"ok": True, "net": "VSYS_X", "all_within_budget": True, "worst": None,
            "budget_drop_mv": 165.0, "paths": []}
    loads = {"VSYS_X": [{"ref": "U1", "pad": "1", "current_a": 1}]}
    # the tool itself gives such a rail no verdict (#845); the row takes its word
    guessed = {**rail, "all_within_budget": None, "budget_drop_mv": None,
               "rail_voltage_source": "unknown"}
    got = _pdn(monkeypatch, tmp_path, [guessed], currents=loads)
    assert got["status"] == "not_assessed"
    assert "give rail_voltages" in got["reason"]
    assert _pdn(monkeypatch, tmp_path, [rail], currents=loads,
                rail_voltages={"VSYS_X": 4.2})["status"] == "pass"
    dead = {"ok": False, "net": "+5V", "error": "net is unrouted"}
    part = _pdn(monkeypatch, tmp_path, [rail, dead], currents=loads,
                rail_voltages={"VSYS_X": 4.2})
    assert part["status"] == "partly_assessed"
    assert "unrouted" in part["reason"]


def _ldo_board():
    """A 3.3 V logic part whose input net is pulled to 5 V."""
    def pin(ref, num, name, kind):
        return {"ref": ref, "pin": num, "pinfunction": name, "pintype": kind}
    return {
        "components": [{"ref": "U1", "value": "SOMELOGIC", "lib_id": "x:y"},
                       {"ref": "R1", "value": "10k", "lib_id": "Device:R"},
                       {"ref": "J1", "value": "USB_C", "lib_id": "Connector:USB_C_Receptacle"},
                       {"ref": "J2", "value": "Conn", "lib_id": "Connector:Conn_01x02_Pin"}],
        "nets": [{"name": "+3V3", "nodes": [pin("U1", "1", "VCC", "power_in")]},
                 {"name": "GND", "nodes": [pin("U1", "2", "GND", "power_in"),
                                           pin("J2", "2", "Pin_2", "passive")]},
                 {"name": "+5V", "nodes": [pin("R1", "1", "", "passive")]},
                 {"name": "SENSE", "nodes": [pin("U1", "3", "A", "input"),
                                             pin("R1", "2", "", "passive"),
                                             pin("J1", "A5", "CC1", "bidirectional"),
                                             pin("J2", "1", "Pin_1", "passive")]}]}


def _on_graph(tmp_path, **inputs):
    return dr.Review(tmp_path / "a.kicad_sch", None, describe=lambda _p: _ldo_board(),
                     inputs=inputs)


def test_pin_voltages_guessed_from_the_rail_are_not_a_pass(tmp_path):
    row = rows.pin_voltage(_on_graph(tmp_path))
    assert row["status"] != "pass"
    assert row["unassessed_reasons"][0]["reason"].startswith("no datasheet limit")
    limits = {"U1,1": {"v_max": 3.6, "kind": "power_in"}, "U1,3": {"v_max": 5.5, "kind": "io"}}
    clean = rows.pin_voltage(_on_graph(tmp_path, pin_voltage={"overrides": limits}))
    assert (clean["status"], clean["pins"]) == ("pass", 2)
    limits["U1,3"]["v_max"] = 3.6
    bad = rows.pin_voltage(_on_graph(tmp_path, pin_voltage={"overrides": limits}))
    assert bad["status"] == "findings"
    assert bad["worst"][0]["pin"] == "3"


def test_a_connector_nobody_declared_internal_is_not_assessed(tmp_path):
    row = rows.connector_protection(_on_graph(tmp_path))
    assert (row["status"], row["findings"], row["unassessed"]) == ("findings", 1, 1)
    assert row["worst"][0]["ref"] == "J1"
    waived = {"waivers": {"J1.*": {"by": "A", "reason": "bench use"}}}
    part = rows.connector_protection(_on_graph(tmp_path, connector_protection=waived))
    assert part["status"] == "partly_assessed"
    assert part["unassessed_reasons"][0]["of"] == ["J2"]
    clean = rows.connector_protection(
        _on_graph(tmp_path, connector_protection={**waived, "internal": ["J2"]}))
    assert clean["status"] == "pass"


def test_isolation_topology_reads_the_spec():
    plain = rows.isolation_topology(dr.Review(None, None, spec=_parts({"ref": "R1", "value": "1"})))
    assert plain["status"] == "not_assessed"
    spec = {"parts": [{"ref": "R1", "value": "1k", "footprint": "0603"}],
            "nets": [{**_net("A", ("R1", "1")), "isolation_domain": "MAINS"},
                     {**_net("B", ("R1", "2")), "isolation_domain": "SELV"}],
            "isolation": {"pairs": []}}
    bridged = rows.isolation_topology(dr.Review(None, None, spec=spec))
    assert bridged["status"] == "findings"
    assert bridged["worst"][0]["type"] == "part_bridges_domains"


# --- the whole tool on a real project ------------------------------------------------------

_HEADER = "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"
SPEC = {
    "parts": [
        {"ref": "J1", "symbol": "Connector:Conn_01x02_Pin", "value": "5V_IN",
         "footprint": _HEADER, "pcb_at_mm": [105, 108], "ratings": {"voltage_v": 50}},
        {"ref": "R1", "symbol": "Device:R", "value": "1k",
         "footprint": "Resistor_SMD:R_0805_2012Metric", "pcb_at_mm": [115, 109.27],
         "pcb_rotation_deg": 270, "ratings": {"voltage_v": 50, "power_w": 0.125}},
        {"ref": "C1", "symbol": "Device:C", "value": "1uF",
         "footprint": "Capacitor_SMD:C_0805_2012Metric", "pcb_at_mm": [122, 109.27],
         "pcb_rotation_deg": 270, "ratings": {"voltage_v": 25, "dielectric": "X7R"}}],
    "nets": [_net("+5V", ("J1", "1"), ("R1", "1"), ("C1", "1")),
             _net("GND", ("J1", "2"), ("R1", "2"), ("C1", "2"))],
    "board": {"origin_mm": [100, 100], "size_mm": [30, 20], "layers": 2,
              "fab_profile": "jlcpcb_2layer"},
}
_TRACKS = {1: [(105, 108), (115, 108.3575), (122, 108.32)],
           2: [(105, 110.54), (115, 110.1825), (122, 110.22)]}


@pytest.fixture(scope="module")
def clean_project(tmp_path_factory):
    from silkrein.authoring.authoring.project_builder import build_project
    out = tmp_path_factory.mktemp("clean")
    build_project(SPEC, out, project_name="p", place_board=False)
    pcb = out / "p.kicad_pcb"
    text = pcb.read_text()
    assert '(net 1 "+5V")' in text
    assert '(net 2 "GND")' in text
    tracks = "".join(
        f'\t(segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width 0.5) '
        f'(layer "F.Cu") (net {net}))\n'
        for net, pts in _TRACKS.items() for a, b in pairwise(pts))
    pcb.write_text(text.rstrip()[:-1] + tracks + ")\n")
    package = _fn(fab.export_fab_package)(str(out / "p.kicad_pro"), str(out / "fab"))
    assert package["ok"], package["errors"]
    (out / "load.cir").write_text("load\nV1 in 0 5\nR1 in out 1\nR2 out 0 1k\n.end\n")
    return out


def _inputs(project):
    return {
        "thermal": {"dissipation": {"R1": {"power_w": 0.025, "theta_jc_k_w": 10}},
                    "max_junction_c": 100},
        "pdn_drop": {"currents": {"+5V": [{"ref": "R1", "pad": "1", "current_a": 0.005}]}},
        "spice": {"benches": [{
            "source": str(project / "load.cir"), "analysis": {"kind": "op"}, "probes": ["out"],
            "limits": [{"probe": "out", "at_least": 4.9, "at_most": 5.0}]}]},
        "connector_protection": {"external": ["J1"], "waivers": {
            "J1.*": {"by": "Reviewer A", "reason": "bench supply only"}}},
    }


#: What a board of a header, a resistor and a capacitor has nothing of.
_NOTHING_THERE = {name: {"by": "Reviewer A", "reason": why} for name, why in {
    "bring_up": "no IC", "pin_voltage": "no IC", "length_match": "no differential pair",
    "impedance": "no controlled net", "isolation_topology": "one 5 V domain",
    "isolation_spacing": "one 5 V domain", "decoupling": "no IC", "pinmux": "no MCU"}.items()}


def _review(project, **kw):
    return _fn(core.design_review)(
        str(project / "p.kicad_pro"), fab_profile="jlcpcb_2layer", fab_dir=str(project / "fab"),
        spec=SPEC, **kw)


@needs_kicad
@needs_ngspice
@pytest.mark.skipif(sys.platform == "win32", reason="ngspice deck path")
def test_a_clean_fully_supplied_project_passes(clean_project):
    """Everything the board has is checked for real; what it has nothing of is waived by
    name; without the waivers, or without the inputs, the same board does not pass."""
    got = _review(clean_project, inputs=_inputs(clean_project), waivers=_NOTHING_THERE)
    assert got["verdict"] == "pass_with_waivers", {k: v for k, v in got.items() if k != "checks"}
    assert set(got["passed"]) == set(dr.CHECKS) - set(_NOTHING_THERE)
    assert got["waived"] == _NOTHING_THERE
    assert [(w["by"], w["reason"]) for w in got["waived_items"]["connector_protection"]] \
        == [("Reviewer A", "bench supply only")]
    assert len(json.dumps(got)) < 8000

    no_waiver = _review(clean_project, inputs=_inputs(clean_project))
    assert no_waiver["verdict"] == "incomplete"
    assert set(no_waiver["not_assessed"]) == set(_NOTHING_THERE)
    no_input = _review(clean_project, waivers=_NOTHING_THERE)
    assert no_input["verdict"] == "incomplete"
    assert set(no_input["not_assessed"]) == {
        "thermal", "pdn_drop", "ampacity", "spice", "connector_protection"}


@needs_kicad
def test_the_supplied_numbers_decide_the_rows(clean_project):
    given = _inputs(clean_project)
    # R1 reads 29.7 C now that pad copper is counted (#706): a limit it is clearly over
    given["thermal"]["max_junction_c"] = 27
    given["pdn_drop"]["max_drop_pct"] = 1e-5
    given.pop("spice")
    got = _review(clean_project, inputs=given)["checks"]
    assert got["thermal"]["status"] == "findings"
    assert got["thermal"]["worst"][0]["ref"] == "R1"
    assert got["pdn_drop"]["status"] == "findings"
    assert got["pdn_drop"]["worst"][0]["net"] == "+5V"
    # a pad temperature under the limit is not a junction temperature under it
    given["thermal"] = {"dissipation": {"R1": 0.025}, "max_junction_c": 100}
    assert _review(clean_project, inputs=given)["checks"]["thermal"]["status"] == "not_assessed"


@needs_kicad
def test_a_schematic_that_shorts_two_spec_nets_is_a_finding(clean_project):
    spec = {**SPEC, "nets": [_net("+5V", ("J1", "1"), ("R1", "1")), _net("VB", ("C1", "1")),
                             SPEC["nets"][1]]}
    row = rows.netlist_partition(dr.Review(clean_project / "p.kicad_sch", None, spec=spec))
    assert row["status"] == "findings"
    assert row["worst"][0]["short"] == ["+5V", "VB"]


# --- what keeps the table small -----------------------------------------------------------

def test_a_row_with_findings_counts_its_gaps_and_lists_why_once():
    gaps = [(f"U{i}", "no limit") for i in range(5)]
    found = table.with_gaps(table.row(1, [{"ref": "R1"}]), gaps, done=2, noun="pins")
    assert (found["status"], found["reason"]) == ("findings", "5 of 7 pins not assessed")
    assert found["unassessed_reasons"] == [
        {"reason": "no limit", "count": 5, "of": ["U0", "U1", "U2"]}]
    # the top of the table repeats this one, without the list beside it
    clean = table.with_gaps(table.row(0), gaps, done=2, noun="pins")
    assert clean["reason"] == "5 of 7 pins not assessed: 5 x no limit"


def test_an_unlock_names_the_rails_and_parts_it_does_not_write_out():
    facts = review_entry._Facts(dr.Review(sch=None, pcb=None))
    facts.__dict__.update(_supplies=["+1V", "+2V", "+3V"], regulators=["U1", "U2", "U3", "U4"])
    rails = review_entry.UNLOCK["pdn_drop"](facts)
    assert [r["net_pattern"] for r in rails["args"]["inputs"]["pdn_drop"]["discover"]["rails"]] \
        == ["+1V", "+2V"]
    assert rails["source"].endswith("also: +3V")
    heat = review_entry.UNLOCK["thermal"](facts)
    assert list(heat["args"]["inputs"]["thermal"]["dissipation"]) == ["U1", "U2", "U3"]
    assert heat["source"].endswith("also: U4")
