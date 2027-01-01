"""#366 — the read-only spec checker (``silkrein.authoring.authoring.spec_check``).

* every corpus spec is checked without raising (the hand-authored references in the
  default tier; every git-tracked spec JSON under ``slow``), wall time printed;
* one seeded defect per rule: the defect yields the finding, the repaired spec does not;
* the ``check_spec`` MCP tool returns what the library call returns;
* forecast vs build (``slow``): the net plan against the labels on the emitted sheets,
  the motif forecast against ``layer2.engaged`` — every disagreement printed.
"""
from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest
from silkrein.authoring.authoring import spec_check_motifs
from silkrein.authoring.authoring.spec_check import RULES, check_spec
from silkrein.authoring.authoring.wiring_checks import WIRING_RULES
from silkrein.schematic.authoring.part_identity import RULES as SYMBOL_RULES

from tests._spec_faults_854 import FAULTS
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)

HERE = Path(__file__).parent
REPO = HERE.parent.parent
REFS = HERE / "datasets" / "hand_authored_references"
CROSS = HERE / "datasets" / "cross_sheet"


def _corpus(paths_from_git: bool) -> list[Path]:
    if not paths_from_git:
        return sorted(REFS.glob("*/spec.json")) + sorted(CROSS.glob("*.spec.json"))
    out = subprocess.run(["git", "ls-files", "*.json"], capture_output=True, text=True,
                         cwd=REPO, check=True).stdout.split()
    specs = []
    for rel in out:
        try:
            data = json.loads((REPO / rel).read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        if isinstance(data, dict) and isinstance(data.get("parts"), list) \
                and isinstance(data.get("nets"), list):
            specs.append(REPO / rel)
    return specs


def _run_corpus(paths: list[Path]) -> dict:
    by_rule: dict = {}
    t0 = time.perf_counter()
    slowest = (0.0, "")
    for path in paths:
        res = check_spec(json.loads(path.read_text(encoding="utf-8")))
        assert set(res["counts"]["by_severity"]) == {"error", "warning", "info"}
        for f in res["findings"]:
            assert f["rule"] in RULES and f["severity"] == RULES[f["rule"]]
            keys = {"rule", "severity", "refs", "nets", "sheet", "message"}
            assert keys <= set(f) <= keys | {"code", "detail", "hint"}      # #403: a refusal
            by_rule[f["rule"]] = by_rule.get(f["rule"], 0) + 1
        slowest = max(slowest, (res["seconds"], str(path.relative_to(REPO))))
    wall = time.perf_counter() - t0
    print(f"\n#366 corpus: {len(paths)} specs, {wall:.1f} s wall, slowest {slowest}")
    print(json.dumps(dict(sorted(by_rule.items())), indent=1))
    return {"wall": wall, "by_rule": by_rule}


def test_runs_on_the_hand_authored_corpus():
    paths = _corpus(paths_from_git=False)
    assert len(paths) > 100
    _run_corpus(paths)


@pytest.mark.slow
def test_runs_on_every_git_tracked_spec():
    paths = _corpus(paths_from_git=True)
    assert len(paths) > 400
    _run_corpus(paths)


# --- seeded defects -------------------------------------------------------------

def _r(ref, **kw):
    return {"ref": ref, "value": "10k", "footprint": "0603", **kw}


def _c(ref, **kw):
    return {"ref": ref, "value": "100n", "footprint": "0603", **kw}


def _chain(sheets=("a", "b")) -> dict:
    """R1-R2 on sheet a, R3-R4 on sheet b, joined by SIG; every net two pins or a rail."""
    a, b = sheets
    return {"parts": [_r("R1", sheet=a), _r("R2", sheet=a), _r("R3", sheet=b), _r("R4", sheet=b)],
            "nets": [{"name": "N1", "nodes": [["R1", "2"], ["R2", "1"]]},
                     {"name": "SIG", "nodes": [["R2", "2"], ["R3", "1"]]},
                     {"name": "N2", "nodes": [["R3", "2"], ["R4", "1"]]},
                     {"name": "GND", "nodes": [["R1", "1"], ["R4", "2"]]}]}


def _flat() -> dict:
    spec = _chain()
    for p in spec["parts"]:
        del p["sheet"]
    return spec


def _with(spec: dict, fn) -> dict:
    spec = copy.deepcopy(spec)
    fn(spec)
    return spec


def _net(spec, name):
    return next(n for n in spec["nets"] if n["name"] == name)


def _part(spec, ref):
    return next(p for p in spec["parts"] if p["ref"] == ref)


def _many(n: int, sheet=None) -> dict:
    parts = [_r(f"R{i}", **({"sheet": sheet(i)} if sheet else {})) for i in range(1, n + 1)]
    nets = [{"name": f"N{i}", "nodes": [[f"R{i}", "2"], [f"R{i + 1}", "1"]]} for i in range(1, n)]
    nets.append({"name": "GND", "nodes": [["R1", "1"], [f"R{n}", "2"]]})
    return {"parts": parts, "nets": nets}


def _poses(**extra) -> dict:
    spec = _flat()
    for i, p in enumerate(spec["parts"]):
        p["at_mm"] = [50.0 + 30.0 * i, 50.0]
    return _with(spec, lambda s: [_part(s, r).update(v) for r, v in extra.items()])


def _decap_only() -> dict:
    return {"parts": [_c("C1", role="decoupling")],
            "nets": [{"name": "+3V3", "nodes": [["C1", "1"]]},
                     {"name": "GND", "nodes": [["C1", "2"]]}]}


def _mcu_net(pin: str) -> dict:
    """R1-R2 with SIG on a STM32G031K8Tx pin: 21 is typed ``no_connect``, 23 is not."""
    return _with(_flat(), lambda s: s["parts"].append(
        {"ref": "U1", "value": "STM32G031K8", "symbol": "MCU_ST_STM32G0:STM32G031K8Tx",
         "footprint": "Package_QFP:LQFP-32_7x7mm_P0.8mm"})
        or _net(s, "SIG")["nodes"].append(["U1", pin]))


def _dual_amp(target: str) -> dict:
    """Both halves of a dual op-amp listed once, its capacitor for ``target``."""
    return {"parts": [{"ref": "U1", "value": "LM358", "symbol": "Amplifier_Operational:LM358",
                       "footprint": "SOIC-8"},
                      {"ref": "C1", "value": "100nF", "symbol": "Device:C", "footprint": "0402",
                       "decouples": target}],
            "nets": [{"name": "+5V", "nodes": [["U1", "8"], ["C1", "1"]]},
                     {"name": "GND", "nodes": [["U1", "4"], ["C1", "2"]]},
                     {"name": "A", "nodes": [["U1", "1"], ["U1", "2"], ["U1", "5"]]},
                     {"name": "B", "nodes": [["U1", "7"], ["U1", "6"]]}]}


SEEDED = {
    "structure.parse_error": (
        _with(_flat(), lambda s: s["nets"].append({"name": "N1", "nodes": [["R1", "9"]]})),
        _flat()),
    "structure.misspelled_key": (
        _with(_flat(), lambda s: _part(s, "R1").update(DNP=True)),
        _with(_flat(), lambda s: _part(s, "R1").update(dnp=True))),
    "structure.unknown_key": (
        _with(_flat(), lambda s: _part(s, "R1").update(tolerance="1%")),
        _with(_flat(), lambda s: _part(s, "R1").update(properties={"Tolerance": "1%"}))),
    "structure.pad_on_two_nets": (
        _with(_flat(), lambda s: _net(s, "N2")["nodes"].append(["R1", "2"])), _flat()),
    "structure.no_connect_pin": (_mcu_net("21"), _mcu_net("23")),
    "structure.multi_unit_sheet_conflict": (
        _with(_chain(), lambda s: s["parts"].extend([
            {"ref": "U1", "value": "LM358", "symbol": "Amplifier_Operational:LM358",
             "footprint": "SOIC-8", "unit": 1, "sheet": "a"},
            {"ref": "U1", "value": "LM358", "symbol": "Amplifier_Operational:LM358",
             "footprint": "SOIC-8", "unit": 2, "sheet": "b"}])
              or _net(s, "N1")["nodes"].append(["U1", "1"])
              or _net(s, "N2")["nodes"].append(["U1", "7"])),
        _with(_chain(), lambda s: s["parts"].extend([
            {"ref": "U1", "value": "LM358", "symbol": "Amplifier_Operational:LM358",
             "footprint": "SOIC-8", "unit": 1, "sheet": "a"},
            {"ref": "U1", "value": "LM358", "symbol": "Amplifier_Operational:LM358",
             "footprint": "SOIC-8", "unit": 2, "sheet": "a"}])
              or _net(s, "N1")["nodes"].append(["U1", "1"])
              or _net(s, "N2")["nodes"].append(["U1", "7"]))),
    "structure.multi_unit_decouples_no_pin": (_dual_amp("U1"), _dual_amp("U1.8")),
    "structure.empty_net": (
        _with(_flat(), lambda s: s["nets"].append({"name": "SPARE", "nodes": []})), _flat()),
    "structure.single_node_net": (
        _with(_flat(), lambda s: s["parts"].append(_r("R9"))
              or s["nets"].append({"name": "STUB", "nodes": [["R9", "1"]]})
              or _net(s, "GND")["nodes"].append(["R9", "2"])),
        _with(_flat(), lambda s: s["parts"].append(_r("R9"))
              or s["nets"].append({"name": "STUB", "nodes": [["R9", "1"]],
                                   "driven_external": True})
              or _net(s, "GND")["nodes"].append(["R9", "2"]))),
    "structure.part_in_no_net": (
        _with(_flat(), lambda s: s["parts"].append(_r("R9"))), _flat()),
    "structure.unwired_part_in_net": (                                          # #1301
        _with(_flat(), lambda s: _part(s, "R1").update(unwired="a spare")),
        _with(_flat(), lambda s: s["parts"].append({**_r("R9"), "unwired": "a spare"}))),
    "parts.power_role_ignored": (                                               # #1298
        _with(_flat(), lambda s: _part(s, "R1").update(power_role="input")),
        _with(_flat(), lambda s: _part(s, "R1").update(power_role="input", role="connector"))),
    "sheets.mixed_sheet_assignment": (
        _with(_chain(), lambda s: _part(s, "R4").pop("sheet")), _chain()),
    "sheets.tiny_sheet": (
        _with(_chain(), lambda s: _part(s, "R3").update(sheet="a")),
        _with(_chain(), lambda s: s["parts"].extend([_r("R5", sheet="b")])
              or _net(s, "N2")["nodes"].append(["R5", "1"])
              or _net(s, "GND")["nodes"].append(["R5", "2"])
              or s["parts"].append(_r("R6", sheet="a"))
              or _net(s, "N1")["nodes"].append(["R6", "1"])
              or _net(s, "GND")["nodes"].append(["R6", "2"]))),
    "sheets.over_capacity": (
        _many(30), _many(30, sheet=lambda i: "a" if i <= 15 else "b")),
    "sheets.subsystem_split": (
        _with(_chain(), lambda s: [_part(s, r).update(subsystem="filt") for r in ("R2", "R3")]),
        _with(_chain(), lambda s: [_part(s, r).update(subsystem="filt") for r in ("R1", "R2")])),
    "sheets.partitioned": (
        _with(_flat(), lambda s: [_part(s, r).update(subsystem="in" if r < "R3" else "out")
                                  for r in ("R1", "R2", "R3", "R4")]),
        _with(_chain(), lambda s: [_part(s, r).update(subsystem="in" if r < "R3" else "out")
                                   for r in ("R1", "R2", "R3", "R4")])),
    "netplan.direction_unknown_sheet": (
        _with(_chain(), lambda s: _net(s, "SIG").update(net_style="hierarchical",
                                                        direction={"a": "out", "zz": "in"})),
        _with(_chain(), lambda s: _net(s, "SIG").update(net_style="hierarchical",
                                                        direction={"a": "out", "b": "in"}))),
    "netplan.local_spans_sheets": (
        _with(_chain(), lambda s: _net(s, "SIG").update(net_style="local")), _chain()),
    "netplan.direction_conflicts_driver": (
        _with(_chain(), lambda s: _net(s, "SIG").update(net_style="hierarchical",
                                                        driver="R2/2", direction="in")),
        _with(_chain(), lambda s: _net(s, "SIG").update(net_style="hierarchical",
                                                        driver="R2/2"))),
    "netplan.hier_no_direction": (
        _with(_chain(), lambda s: _net(s, "SIG").update(net_style="hierarchical")),
        _with(_chain(), lambda s: _net(s, "SIG").update(net_style="hierarchical",
                                                        driver="R2/2"))),
    "netplan.power_name_no_symbol": (
        _with(_flat(), lambda s: _net(s, "GND").update(name="VCC_IO")),
        _with(_flat(), lambda s: _net(s, "GND").update(name="+3V3"))),
    "poses.stacked": (_poses(R2={"at_mm": [50.0, 50.0]}), _poses()),
    "poses.body_overlap": (_poses(R2={"at_mm": [51.0, 50.0]}), _poses()),
    "poses.rotation_not_board": (
        _poses(R1={"pcb_at_mm": [10, 10], "rotation_deg": 90}),
        _poses(R1={"pcb_at_mm": [10, 10], "rotation_deg": 90, "pcb_rotation_deg": 90})),
    "poses.no_at_mm": (_flat(), _poses()),
    "poses.symbol_unresolved": (
        _poses(R1={"symbol": "NoSuchLib:NoSuchPart"}), _poses()),
    "motif.unclaimed": (
        _with(_decap_only(), lambda s: s["parts"].append(_r("R1"))
              or _net(s, "+3V3")["nodes"].append(["R1", "1"])
              or _net(s, "GND")["nodes"].append(["R1", "2"])),
        _decap_only()),
}

#: The two rules a hand-written spec cannot seed: ``sheets.auto_split`` needs a sheet
#: the real-estate planner splits (seeded from a corpus spec below) and
#: ``motif.not_forecast`` a placement-dependent recognizer (seeded with a fake one).
#: The polarity and pinout rules are seeded in ``test_build_checks_spec_rules``, the
#: symbol rules in ``test_part_identity_366``, #854's in ``test_spec_check_supply_854``, the
#: wiring rules in ``test_wiring_checks_868``, #403's (``schematic.*``) in
#: ``test_spec_check_refusals_403``, #1250's in ``test_old_form_footprint_names_1203``.
SEEDED_ELSEWHERE = {"sheets.auto_split", "motif.not_forecast",
                    "parts.polarity_suspect", "parts.pinout_mismatch",
                    "parts.footprint_kicad_5", *SYMBOL_RULES,
                    *FAULTS, *WIRING_RULES,
                    *(r for r in RULES if r.startswith("schematic."))}


def test_every_rule_has_a_seeded_defect():
    assert set(SEEDED) | SEEDED_ELSEWHERE == set(RULES)


def _rules(spec) -> set[str]:
    return {f["rule"] for f in check_spec(spec)["findings"]}


@pytest.mark.parametrize("rule", sorted(SEEDED))
def test_seeded_defect_yields_the_finding_and_the_repair_clears_it(rule):
    defect, repaired = SEEDED[rule]
    got = check_spec(defect)
    hits = [f for f in got["findings"] if f["rule"] == rule]
    assert hits, f"{rule} not reported: {got['counts']['by_rule']}"
    assert all(f["message"] and f["severity"] == RULES[rule] for f in hits)
    assert got["ok"] is (RULES[rule] != "error" and not got["counts"]["by_severity"]["error"])
    assert rule not in _rules(repaired)


def _auto_split_spec() -> dict:
    for path in sorted(REFS.glob("*/spec.json")):
        spec = json.loads(path.read_text(encoding="utf-8"))
        if "sheets.auto_split" in _rules(spec):
            return spec
    pytest.skip("no hand-authored spec is auto-split by the planner")
    return {}


def test_seeded_auto_split_and_its_repair():
    spec = _auto_split_spec()
    pages = check_spec(spec)["auto_split"]["pages"]
    sheet_of = {ref: p["sheet"] for p in pages for ref in p["refs"]}
    # The repair: assign the planner's own pages as the author's sheets.
    repaired = _with(spec, lambda s: [p.update(sheet=sheet_of[p["ref"]]) for p in s["parts"]])
    assert "sheets.auto_split" not in _rules(repaired)


class _PlacementPicky:
    """A recognizer whose match depends on where R1 sits."""

    name = "placement_picky"

    def detect(self, ctx):
        from silkrein.schematic.authoring.sch_gd.ir import PinRef
        from silkrein.schematic.authoring.sch_gd.layer2_templates import Match
        part = ctx.part_at.get("R1")
        if part is None or part.at_mm[0] > 300:
            return []
        return [Match(primitive_name=self.name, anchor=PinRef("R1", "1"), member_refs=("R1",))]


class _NetlistOnly(_PlacementPicky):
    name = "netlist_only"

    def detect(self, ctx):
        from silkrein.schematic.authoring.sch_gd.ir import PinRef
        from silkrein.schematic.authoring.sch_gd.layer2_templates import Match
        return [Match(primitive_name=self.name, anchor=PinRef("R1", "1"), member_refs=("R1",))]


@pytest.mark.parametrize(("prim", "expect"), [(_PlacementPicky(), True), (_NetlistOnly(), False)])
def test_seeded_not_forecast(monkeypatch, prim, expect):
    from silkrein.schematic.authoring.sch_gd import layer2_templates
    monkeypatch.setattr(layer2_templates, "iter_primitives", lambda: (prim,))
    res = check_spec(_flat())
    row = res["motif_forecast"]["<root>"]
    assert ("motif.not_forecast" in {f["rule"] for f in res["findings"]}) is expect
    assert ([r["template"] for r in row["not_forecast"]] == [prim.name]) is expect
    assert (prim.name in row["templates_anchored"]) is (not expect)


def test_decoupler_forecast_is_stable_and_names_its_cap():
    row = spec_check_motifs.forecast_sheet(_decap_only())
    assert row["templates_anchored"] == ["decoupler"]
    assert row["matches"][0]["member_refs"] == ["C1"]
    assert row["matches"][0]["geometry"] == "read, stable"


def test_net_plan_reports_each_kind():
    spec = _with(_chain(), lambda s: _net(s, "SIG").update(net_style="hierarchical",
                                                           driver="R2/2"))
    plan = check_spec(spec)["net_plan"]
    assert plan["GND"]["kind"] == "power" and plan["GND"]["power_symbol"] == "power:GND"
    assert plan["SIG"]["kind"] == "hierarchical" and plan["SIG"]["sheets"] == ["a", "b"]
    assert plan["SIG"]["direction"] == {"a": "output", "b": "input"}
    assert plan["N1"]["kind"] == "local" and plan["N1"]["label"] == "one_global_label"
    assert check_spec(_chain())["net_plan"]["SIG"]["kind"] == "global"


@pytest.mark.parametrize(("change", "engine", "why"), [
    ({}, "rule", ""),
    ({"draw": {"rows": 1}}, "search", "'draw' block"),
    ({"pose": True}, "search", "places C1 on the sheet"),
])
def test_says_which_engine_draws_the_sheet(change, engine, why, tmp_path):
    from kicad_mcp.authoring import build_project

    spec = json.loads((REFS / "rc_lowpass" / "spec.json").read_text(encoding="utf-8"))
    if change.pop("pose", None):
        next(p for p in spec["parts"] if p["ref"] == "C1")["sch_at_mm"] = [120.65, 101.6]
    said = check_spec({**spec, **change})["sheet_layout"]
    assert said["drawn_by"] == engine
    assert why in said["why"]
    if not change:
        built = build_project(spec, tmp_path, project_name="p")["sheet_layout"]
        assert built["drawn_by"] == engine


def test_a_large_sheet_is_the_search_engines():
    spec = json.loads((REFS / "tps65263" / "spec.json").read_text(encoding="utf-8"))
    said = check_spec(spec)["sheet_layout"]
    assert said["drawn_by"] == "search"
    assert "parts" in said["why"]


def test_writes_no_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    check_spec(json.loads((CROSS / "two_sheet_signal_clean.spec.json").read_text()))
    assert list(tmp_path.iterdir()) == []


def test_cli_prints_the_library_result():
    path = CROSS / "two_sheet_signal_clean.spec.json"
    script = HERE.parent / "scripts" / "check_spec.py"
    out = subprocess.run([sys.executable, str(script), str(path)],
                         capture_output=True, text=True, check=False, cwd=HERE.parent)
    assert out.returncode == 0, out.stderr[-2000:]
    got = json.loads(out.stdout)
    want = check_spec(json.loads(path.read_text()))
    for res in (got, want):
        res.pop("seconds")
    got.pop("path")
    assert got == want


def test_mcp_tool_returns_the_library_result():
    import asyncio

    from kicad_mcp.server import mcp

    spec = json.loads((CROSS / "two_sheet_signal_clean.spec.json").read_text())
    res = asyncio.run(mcp.call_tool("check_spec", {"spec": spec}))
    got = res[1] if isinstance(res, tuple) else json.loads(res[0].text)
    want = check_spec(spec)
    for one in (got, want):
        one.pop("seconds")
        one.pop("server_staleness", None)
    # the server adds how much was judged (#846)
    assert got.pop("assessment") == {"verdict": "clean", "judged": 4, "not_judged": 0,
                                     "unit": "parts"}
    assert got == want
    tool = next(t for t in asyncio.run(mcp.list_tools()) if t.name == "check_spec")
    assert len(tool.description) <= 2000


# --- forecast vs build ----------------------------------------------------------

FORECAST_SPECS = [
    REFS / "ams1117" / "spec.json",
    REFS / "rc_lowpass" / "spec.json",
    REFS / "led_single_sink" / "spec.json",
    REFS / "bias_string" / "spec.json",
    REFS / "ferrite_bead_pi" / "spec.json",
    REFS / "boot_strap_pullup" / "spec.json",
    CROSS / "two_sheet_signal_clean.spec.json",
    CROSS / "mixed_local_and_global.spec.json",
    CROSS / "multi_sheet_power_rail.spec.json",
]

_LABEL = re.compile(r'\((global_label|hierarchical_label|label) "((?:[^"\\]|\\.)*)"')
_POWER = re.compile(r'\(lib_id "(power:[^"]+)"\)')


def _emitted(sch: Path) -> dict:
    text = sch.read_text(encoding="utf-8")
    out: dict = {"global_label": set(), "hierarchical_label": set(), "label": set(),
                 "power": set(_POWER.findall(text))}
    for kind, name in _LABEL.findall(text):
        out[kind].add(name.replace('\\"', '"'))
    return out


def plan_vs_sheets(plan: dict, sheets: dict) -> list[str]:
    """Every net whose planned drawing the emitted sheets do not carry."""
    bad = []
    for net, row in plan.items():
        for sheet in row["sheets"]:
            got = sheets[sheet]
            glob, hier = net in got["global_label"], net in got["hierarchical_label"]
            want = {"power": (not glob and not hier),
                    "global": glob and not hier,
                    "hierarchical": hier,
                    "local": not hier and (glob if row.get("label") == "one_global_label"
                                           else not glob)}[row["kind"]]
            if row["kind"] == "power":
                want = want and row["power_symbol"] in set().union(
                    *(sheets[s]["power"] for s in row["sheets"]))
            if not want:
                bad.append(f"{net}@{sheet}: planned {row['kind']}/{row.get('label')}, emitted "
                           f"global={glob} hier={hier} local={net in got['label']}")
    return bad


def motifs_vs_engaged(forecast: dict, engaged: list[dict]) -> dict:
    fc = {(m["template"], m["anchor_ref"]) for m in forecast["matches"]}
    en = {(e["template"], str(e.get("anchor_ref") or "").split("#", 1)[0]) for e in engaged}
    return {"agree": sorted(fc & en), "forecast_only": sorted(fc - en),
            "engaged_only": sorted(en - fc)}


@pytest.mark.slow
@pytest.mark.parametrize("path", FORECAST_SPECS,
                         ids=lambda p: p.parent.name if p.name == "spec.json"
                         else p.name.split(".")[0])
def test_forecast_vs_build(path, tmp_path):
    from kicad_mcp.authoring import build_project

    spec = json.loads(path.read_text(encoding="utf-8"))
    check = check_spec(spec)
    # the plan is the search engine's; the rule layout names nets its own way
    res = build_project(spec, tmp_path, project_name="p", sheet_layout="search")
    sheets = {("<root>" if f.stem == "p" else f.stem): _emitted(f)
              for f in tmp_path.glob("*.kicad_sch")}
    bad = plan_vs_sheets(check["net_plan"], sheets)
    report = {"spec": path.name if path.name != "spec.json" else path.parent.name,
              "nets": len(check["net_plan"]), "net_disagreements": bad}
    if "layer2" in res:
        report["motifs"] = motifs_vs_engaged(check["motif_forecast"]["<root>"],
                                             res["layer2"]["engaged"])
    else:
        report["motifs"] = "multi-sheet build: no per-sheet layer2 in the result"
    print("\n#366 forecast-vs-build " + json.dumps(report))
    assert not bad, bad
