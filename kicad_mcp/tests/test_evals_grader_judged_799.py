"""#799 — "no violations" passes only when the check had something to judge.

Each gate is tried both ways: on a subject it can judge, and on one where the
count is zero because there was nothing to look at.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
EVALS = REPO_ROOT / "evals"
sys.path.insert(0, str(EVALS))

import grade  # noqa: E402 — evals/ is not a package; imported off sys.path
import judged  # noqa: E402 — same

SOLAR = REPO_ROOT / "solar_charger" / "solar_charger.kicad_pro"
NETLISTS = json.loads((EVALS / "fixtures/intent_roles/netlists.json").read_text())
SYSTEM_CAPS = {"max_strap_conflicts": 0, "max_voltage_mismatches": 0, "max_floating_pins": 0,
               "max_critical_power_cycles": 0, "boot_sequence_valid": True}
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")


def _described(nets: dict[str, str], values: dict | None = None) -> dict:
    """``describe_project``'s shape from ``{net: "U1.2|EN|input R1.1"}``."""
    rows, refs = [], set()
    for i, (name, nodes) in enumerate(nets.items()):
        out = []
        for node in nodes.split():
            pin, _, rest = node.partition("|")
            func, _, kind = rest.partition("|")
            ref, num = pin.split(".")
            refs.add(ref)
            out.append({"ref": ref, "pin": num, "pinfunction": func, "pintype": kind or "passive"})
        rows.append({"code": str(i), "name": name, "nodes": out})
    return {"nets": rows, "components": [
        {"ref": r, "value": (values or {}).get(r, r)} for r in sorted(refs)]}


def _system(monkeypatch, nets: dict, rubric: dict, values: dict | None = None) -> dict:
    import kicad_mcp.schematic as schematic
    monkeypatch.setattr(schematic, "describe_project", lambda _p: _described(nets, values))
    return grade.grade_system(Path("b.kicad_sch"), rubric)


def _rows(got: dict) -> dict[str, dict]:
    return {c.get("check") or c["name"]: c for c in got["checks"]}


# --- pin voltage ------------------------------------------------------------------

#: Two powered parts and a non-empty overlay, but every limit is a rail's own.
UNRATED = {"+24V": "U1.14|VCC|power_in", "GND": "U1.7|GND|power_in", "SIG": "U1.1|A|input"}
#: U1's input has its part's 1.8 V supply as limit and a pull-up to ``{rail}``.
PULLED = {"{rail}": "R1.1", "+1V8": "U1.1|VDD|power_in", "ALERT": "R1.2 U1.2|A|input"}


def test_a_result_that_compared_no_pin_fails(monkeypatch):
    """The issue: no violation and a non-empty overlay, and no pin compared."""
    got = _system(monkeypatch, UNRATED,
                  {"max_pin_voltage_violations": 0, "require_pin_overlay": True})
    counts = got["counts"]
    assert counts["pin_voltage_overlay"] > 0
    assert (counts["pin_voltage_violations"], counts["pins_compared"]) == (0, 0)
    assert not got["pass"]
    rows = _rows(got)
    assert rows["pin voltage tolerance"]["pass"]
    assert not rows["pin voltages compared"]["pass"]
    assert rows["pin voltages compared"]["actual"]["not_compared"]["limit_from_own_rail"] == 1


@pytest.mark.parametrize(("rail", "stated", "ok"), [
    ("+1V8", None, True),     # one pin compared, within its limit
    ("+1V8", 1, True),
    ("+1V8", 2, False),       # the scenario asked for more than was compared
    ("+5V", None, False),     # compared, and over the limit
])
def test_the_stated_minimum_is_what_counts(monkeypatch, rail, stated, ok):
    nets = {}
    for name, nodes in PULLED.items():
        net = name.format(rail=rail)
        nets[net] = " ".join(filter(None, (nets.get(net), nodes)))
    rubric = {"max_pin_voltage_violations": 0}
    if stated is not None:
        rubric["min_pins_compared"] = stated
    got = _system(monkeypatch, nets, rubric)
    assert got["counts"]["pins_compared"] == 1
    assert got["pass"] is ok, got["checks"]


def test_a_minimum_of_zero_does_not_bring_the_empty_pass_back(monkeypatch):
    assert not _system(monkeypatch, UNRATED, {
        "max_pin_voltage_violations": 0, "min_pins_compared": 0})["pass"]


@needs_cli
def test_solar_charger_says_how_few_pins_were_compared():
    got = grade.grade_system(SOLAR, {"max_pin_voltage_violations": 0})
    assert got["pass"], got["checks"]
    assert 0 < got["counts"]["pins_compared"] < got["counts"]["pins_not_compared"]


# --- the other system gates -------------------------------------------------------

@pytest.mark.parametrize("gate", sorted(SYSTEM_CAPS))
def test_a_system_gate_with_nothing_to_judge_fails(monkeypatch, gate):
    got = _system(monkeypatch, {"A": "R1.1 R2.1", "B": "R1.2 R2.2"}, {gate: SYSTEM_CAPS[gate]})
    failed = [c for c in got["checks"] if not c["pass"]]
    assert [c["check"] for c in failed] == [f"{judged.SYSTEM_GATES[gate]} judged"]
    assert failed[0]["actual"]["status"] == "not_assessed" and failed[0]["actual"]["reason"]


def test_a_real_bringup_board_gives_every_system_gate_something(monkeypatch):
    """The netlist of a real run of the one scenario that states these gates. The
    fixture keeps no values; a regulator is recognised by its value or library."""
    got = _system(monkeypatch, NETLISTS["soc_bringup_straps"], SYSTEM_CAPS,
                  {"U1": "ESP32-S3-WROOM-1", "U3": "AP2112K-3.3", "U4": "AP2112K-1.8",
                   "U5": "USBLC6-2SC6"})
    assert got["pass"], got["checks"]
    assert all(judged.was_judged(c) for c in got["coverage"].values()), got["coverage"]


# --- ERC, DRC and legibility --------------------------------------------------------

def _project(root: Path, *, part: bool, footprint: bool, net: bool = False) -> tuple[Path, Path]:
    root.mkdir(parents=True, exist_ok=True)
    sch, pcb = root / "b.kicad_sch", root / "b.kicad_pcb"
    symbol = '(symbol (at 0 0 0) (property "Reference" "R1"))' if part else ""
    # A power symbol is no part.
    sch.write_text('(kicad_sch (version 20250114) (symbol (at 0 0 0) '
                   f'(property "Reference" "#PWR01")) {symbol})\n')
    pads = '(pad "1" smd rect (net 1 "A")) (pad "2" smd rect (net 1 "A"))' if net else ""
    pcb.write_text("(kicad_pcb (version 20241229) "
                   + (f'(footprint "R_0603" (at 0 0) {pads})' if footprint else "") + ")\n")
    return sch, pcb


@pytest.mark.parametrize(("have", "options", "gaps"), [
    ({"part": True, "footprint": True}, {"routed": False}, 0),
    ({"part": False, "footprint": True}, {"routed": False}, 1),
    ({"part": False, "footprint": True}, {"routed": False, "board_only": True}, 0),
    ({"part": True, "footprint": False}, {"routed": False}, 1),
    ({"part": True, "footprint": True}, {"routed": True}, 1),
    ({"part": True, "footprint": True, "net": True}, {"routed": True}, 0),
    ({"part": False, "footprint": False}, {"routed": True, "board_only": True}, 2),
])
def test_what_erc_and_drc_had_to_judge(tmp_path, have, options, gaps):
    assert len(judged.electrical_gaps(*_project(tmp_path, **have), **options)[1]) == gaps


def test_parts_on_sub_sheets_count_for_erc_once_per_file(tmp_path):
    sheet = '(sheet (property "Sheetfile" "sub.kicad_sch"))'
    root = tmp_path / "root.kicad_sch"
    root.write_text(f"(kicad_sch (version 20250114) {sheet} {sheet})\n")
    (tmp_path / "sub.kicad_sch").write_text(
        '(kicad_sch (symbol (property "Reference" "U1"))'
        ' (sheet (property "Sheetfile" "root.kicad_sch")))\n')
    assert (judged.parts_in_schematic(root), judged.parts_on_sheet(root)) == (1, 0)


EMPTY_SCH = ('(kicad_sch (version 20250114) (generator "eeschema") (paper "A4") (lib_symbols)'
             ' (sheet_instances (path "/" (page "1"))))\n')
EMPTY_PCB = """(kicad_pcb (version 20241229) (generator "pcbnew") (general (thickness 1.6))
 (paper "A4") (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
 (setup) (net 0 "") (gr_rect (start 0 0) (end 20 20) (stroke (width 0.1) (type solid))
 (fill no) (layer "Edge.Cuts")))
"""


@needs_cli
def test_an_empty_project_passes_no_layer(tmp_path):
    """Zero findings from KiCad itself, and from every ruler: no pass."""
    sch, pcb = tmp_path / "b.kicad_sch", tmp_path / "b.kicad_pcb"
    sch.write_text(EMPTY_SCH)
    pcb.write_text(EMPTY_PCB)
    (tmp_path / "b.kicad_pro").write_text("{}\n")
    electrical = grade.grade_electrical(sch, pcb, {}, tmp_path)
    assert (electrical["erc"]["errors"], electrical["drc"]["violations"]) == (0, 0)
    legibility = grade.grade_legibility(sch, {})
    assert legibility["lex"] == [0, 0, 0, 0]
    mech = grade.grade_mech(pcb, {"max_heuristic_heights": 0, "enclosure": {
        "internal_size_mm": [60.0, 60.0, 20.0], "standoff_height_mm": 3.0}})
    assert mech["fit"]["fits"]
    mount = grade.grade_mount_agreement(sch, {})
    assert mount["mount_mismatch_count"] == 0
    for got in (electrical, legibility, mech, mount, grade.grade_system(sch, SYSTEM_CAPS)):
        assert not got["pass"], got


def test_only_a_scenario_with_a_blank_seed_schematic_is_board_only():
    found = set()
    for path in sorted((EVALS / "scenarios").glob("*.json")):
        scenario = json.loads(path.read_text())
        electrical = scenario["rubric"].get("electrical")
        if electrical is None:
            continue
        seed = scenario.get("seed")
        sheets = list((EVALS / seed["from"]).glob("*.kicad_sch")) if seed else []
        blank = bool(sheets) and not any(judged.parts_on_sheet(s) for s in sheets)
        assert bool(electrical.get("board_only")) is blank, path.name
        found |= {path.stem} if blank else set()
    assert len(found) == 6 and all(name.startswith("antenna_ifa_") for name in found)


# --- repair, fab, respin ------------------------------------------------------------

@pytest.mark.parametrize("report", [None, "{", "[]", "{}"])
def test_repair_without_a_readable_drc_report_is_not_clean(tmp_path, report):
    if report is not None:
        (tmp_path / "drc.json").write_text(report)
    got = grade.grade_repair(tmp_path / "b.kicad_pcb", {"no_new_violation_classes": True}, tmp_path)
    assert not got["pass"] and "no readable" in got["checks"][0]["actual"]


@pytest.mark.parametrize("rubric", [{"footprints_preserved": True}, {"max_nets_ripped": 0}])
def test_repair_without_a_baseline_board_compares_nothing(tmp_path, rubric):
    assert not grade.grade_repair(tmp_path / "b.kicad_pcb", rubric, tmp_path)["pass"]


def test_fab_hashes_of_an_empty_manifest_and_an_unrouted_board(tmp_path):
    bundle = tmp_path / "fab"
    bundle.mkdir()
    (bundle / "manifest.json").write_text(json.dumps({"project_name": "b", "files": []}))
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(EMPTY_PCB)
    got = grade.grade_fab(tmp_path, pcb, {"profile": "jlcpcb_2layer"}, tmp_path)
    assert got["fab_validation"]["ok"]
    rows = _rows(got)
    assert not rows["manifest_hashes"]["pass"]
    assert not rows["validate_against_fab:jlcpcb_2layer"]["pass"]


def _placed(path: Path, *refs: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("(kicad_sch " + " ".join(
        f'(symbol (at 1 1 0) (property "Reference" "{r}"))' for r in refs) + ")\n")
    return path


@pytest.mark.parametrize(("after", "ok"), [("R1", True), ("R7", False)])
def test_respin_churn_needs_a_part_of_the_first_turn(tmp_path, after, ok):
    """A design whose parts were all replaced has a median displacement of 0."""
    _placed(tmp_path / "snapshots/turn_0/b.kicad_sch", "R1")
    sch = _placed(tmp_path / "workdir/b.kicad_sch", after)
    got = grade.grade_respin(tmp_path, sch.parent, {"sch": str(sch)},
                             {"max_position_churn_mm": 5.0})
    assert got["sch_churn"]["median_mm"] == 0.0
    assert got["pass"] is ok


def test_respin_with_no_lock_file_to_keep_fails(tmp_path):
    (tmp_path / "snapshots/turn_0").mkdir(parents=True)
    (tmp_path / "workdir").mkdir()
    assert not grade.grade_respin(tmp_path, tmp_path / "workdir", {},
                                  {"lock_file_survived": True})["pass"]
