"""#468 — ``design_review``: one sign-off table that runs every check that applies
and lists, with the reason, every check it did not run.

The first half needs no KiCad: the table's rules (a check that cannot run is
``not_assessed`` with a reason, never left out and never a pass; one check's
exception stays in its row) and the fab-package completeness pieces, on files
written here. The second half runs kicad-cli: a package exported from an
emitter-style board whose pads use ``F.Paste`` but whose layer table does not
declare it (so KiCad writes no paste gerber, #105) is a finding, and the table
on solar_charger stays small and agrees with the tools it names.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from silkrein.fab import fab_completeness as fc
from silkrein.server import design_review as dr
from silkrein.server.tool_descriptions import as_sent
from silkrein.server.tools import core, fab

from .util.review_size import table_size

REPO = Path(__file__).resolve().parents[2]
SOLAR = REPO / "solar_charger"
LADDER = Path(__file__).parent / "fixtures/autoroute_2105/decap_ladder.kicad_pcb"
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")


def _fn(tool):
    return tool.fn if hasattr(tool, "fn") else tool


# --- the table's rules, no KiCad ------------------------------------------------------

def test_every_check_is_a_row_and_what_cannot_run_says_why():
    """No schematic, no board: nothing can run, and every row says so."""
    got = dr.run(dr.Review(sch=None, pcb=None))
    assert set(got["checks"]) == set(dr.CHECKS)
    assert got["verdict"] == "incomplete"
    assert got["with_findings"] == got["passed"] == []
    assert set(got["not_assessed"]) == set(dr.CHECKS)
    for name, row in got["checks"].items():
        assert row["status"] == "not_assessed", name
        assert row["reason"], name
        assert "findings" not in row, name       # no zero that could read as a pass
        assert row.get("tool") or row.get("tool_not_served"), name


class _Cli:
    """A kicad-cli whose ERC and DRC are clean."""

    class _Res:
        def __init__(self, report):
            self.report = report

    def erc(self, _sch, report_path=None):
        return self._Res({"sheets": [{"violations": []}]})

    def drc(self, _pcb, report_path=None, rules_from=None):
        return self._Res({"violations": [], "unconnected_items": []})


def _without_stackup(text: str) -> str:
    start = text.index("(stackup")
    depth = 0
    for i in range(start, len(text)):
        depth += {"(": 1, ")": -1}.get(text[i], 0)
        if depth == 0:
            return text[:start] + text[i + 1:]
    return pytest.fail("unbalanced stackup")


def test_two_checks_that_cannot_run_are_not_assessed_with_their_reasons(tmp_path):
    """A board with no fab profile given and no stackup declared: those two rows
    are ``not_assessed``, each naming what it needs, and the verdict is not a pass
    even though nothing that ran found anything."""
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(_without_stackup(LADDER.read_text()))
    review = dr.Review(sch=None, pcb=pcb, cli=_Cli(), impedance_targets={"N1": 50.0})
    got = dr.run(review)
    rows = got["checks"]
    assert rows["fab_profile"]["status"] == "not_assessed"
    assert "fab profile" in rows["fab_profile"]["reason"]
    assert rows["impedance"]["status"] == "not_assessed"
    assert rows["impedance"]["reason"] == "no stackup declared in the board"
    assert got["not_assessed"]["fab_profile"] == rows["fab_profile"]["reason"]
    assert got["not_assessed"]["impedance"] == rows["impedance"]["reason"]
    # clean, but there is no schematic to compare the board with (#847)
    assert rows["drc"]["status"] == "partly_assessed"
    assert rows["drc"]["findings"] == 0 and rows["drc"]["parity"] is None
    assert got["verdict"] in ("incomplete", "findings")
    assert got["verdict"] != "pass"


def test_a_check_that_raises_stays_in_its_row(monkeypatch):
    def boom(_r):
        raise RuntimeError("kaput")
    monkeypatch.setitem(dr.CHECKS, "thermal", ("analyze_thermal_tool", boom))
    got = dr.run(dr.Review(sch=None, pcb=None))
    assert got["checks"]["thermal"]["status"] == "failed"
    assert "kaput" in got["checks"]["thermal"]["error"]
    assert got["failed"] == ["thermal"]
    assert got["checks"]["spice"]["status"] == "not_assessed"     # the rest still ran
    assert got["verdict"] == "incomplete"


def test_findings_win_the_verdict_and_list_only_the_worst(monkeypatch):
    rows = [{"n": i} for i in range(10)]
    monkeypatch.setitem(dr.CHECKS, "spice", ("spice_simulate", lambda _r: dr._row(10, rows)))
    got = dr.run(dr.Review(sch=None, pcb=None))
    assert got["verdict"] == "findings"
    assert got["with_findings"] == ["spice"]
    assert got["checks"]["spice"]["findings"] == 10
    assert len(got["checks"]["spice"]["worst"]) == dr.WORST_ROWS


def test_the_tool_is_registered_with_a_short_docstring():
    assert len(as_sent(_fn(core.design_review).__doc__)) < 2000
    groups = json.loads((REPO / "evals/tool_groups.json").read_text())["groups"]
    assert "design_review" in groups["verification"]["tools"]


def test_a_missing_path_is_refused():
    got = _fn(core.design_review)("/nonexistent/board.kicad_pro")
    assert got["ok"] is False


# --- fab-package completeness, no KiCad --------------------------------------------------

_GERBER = "%TF.FileFunction,{fn}*%\n%FSLAX46Y46*%\n%MOMM*%\nM02*\n"


def _gerbers(d: Path, functions: dict[str, str]) -> None:
    d.mkdir(parents=True, exist_ok=True)
    for name, fn in functions.items():
        (d / name).write_text(_GERBER.format(fn=fn))


def test_layers_the_board_uses_are_read_from_its_items_not_its_table():
    used = fc.board_layers_used(LADDER)
    assert used["F.Paste"] == {"pads": 14}
    assert {"F.Cu", "F.Mask", "Edge.Cuts"} <= set(used)
    assert "B.Paste" not in used


def test_a_package_without_a_layer_the_board_uses_is_a_finding(tmp_path):
    _gerbers(tmp_path / "gerbers", {"b-F_Cu.gbr": "Copper,L1,Top",
                                    "b-B_Cu.gbr": "Copper,L2,Bot",
                                    "b-F_Mask.gbr": "Soldermask,Top",
                                    "b-F_Silkscreen.gbr": "Legend,Top",
                                    "b-Edge_Cuts.gbr": "Profile,NP"})
    got = fc.layer_check(LADDER, tmp_path)
    assert got["ok"] is False
    assert got["missing"] == [{"layer": "F.Paste", "used_by": {"pads": 14},
                               "declared": False}]
    _gerbers(tmp_path / "gerbers", {"b-F_Paste.gbr": "Paste,Top"})
    assert fc.layer_check(LADDER, tmp_path)["ok"] is True


def test_bom_reference_ranges_expand():
    assert fc._expand_refs("TP1-TP3, R7,C2") == ["TP1", "TP2", "TP3", "R7", "C2"]
    assert fc._expand_refs("R1-4") == ["R1", "R2", "R3", "R4"]


def test_pick_and_place_and_bom_must_name_the_same_parts(tmp_path):
    (tmp_path / "pick_and_place.csv").write_text(
        "Ref,Val,Package,PosX,PosY,Rot,Side\n"
        '"R1","10k","R_0402",1,1,0,top\n"R2","10k","R_0402",2,1,0,top\n'
        '"J1","CONN","J",3,1,0,top\n"U9","X","Y",4,1,0,top\n')
    (tmp_path / "bom.csv").write_text(
        '"Refs","Value","Footprint","Qty","DNP"\n'
        '"R1-R3","10k","R_0402","3",""\n"J1","CONN","J","1","DNP"\n')
    got = fc.pnp_bom_check(tmp_path)
    assert got["ok"] is False and got["checked"] is True
    assert got["placed_dnp"] == ["J1"]
    assert got["placed_not_in_bom"] == ["U9"]
    assert got["in_bom_not_placed"] == ["R3"]
    assert (got["placed"], got["bom_populated"], got["bom_dnp"]) == (4, 3, 1)


def test_a_bom_with_no_reference_column_is_not_checked(tmp_path):
    (tmp_path / "pick_and_place.csv").write_text("Ref,Val\n")
    (tmp_path / "bom.csv").write_text('"Value","Qty"\n"10k","3"\n')
    got = fc.pnp_bom_check(tmp_path)
    assert (got["ok"], got["checked"]) == (False, False)
    assert "no reference column" in got["reason"]


def test_a_package_with_no_bom_is_not_a_pass(tmp_path):
    (tmp_path / "pick_and_place.csv").write_text("Ref,Val\n")
    got = fc.pnp_bom_check(tmp_path)
    assert got == {"name": "pnp_vs_bom", "ok": False, "checked": False,
                   "reason": "no BOM CSV in the package"}


# --- through kicad-cli ------------------------------------------------------------------

def _export(pcb: Path, out: Path) -> None:
    from silkrein.core.cli import KiCadCli
    cli = KiCadCli()
    assert cli.export_gerbers(pcb, out / "gerbers").ok
    assert cli.export_drill(pcb, out / "drill").ok


@needs_kicad
def test_an_exported_package_of_an_emitted_board_misses_its_paste_layer(tmp_path):
    """KiCad plots only declared layers: the emitter-style board's paste gerber is
    not written, and the review says so — the #105 symptom, read off a package."""
    _export(LADDER, tmp_path)
    got = fc.check_fab_package(LADDER, tmp_path)
    by = {c["name"]: c for c in got["checks"]}
    assert by["layers"]["ok"] is False
    assert [m["layer"] for m in by["layers"]["missing"]] == ["F.Paste"]
    assert by["layers"]["missing"][0]["declared"] is False
    assert by["copper_layer_set"]["ok"] is True
    row = dr.run(dr.Review(sch=None, pcb=LADDER, fab_dir=tmp_path))["checks"]["fab_package"]
    assert row["status"] == "findings"
    layers = next(w for w in row["worst"] if w["check"] == "layers")
    assert layers["missing"] == [{"layer": "F.Paste", "declared": False}]


@needs_kicad
def test_solar_charger_table_is_small_and_agrees_with_the_tools_it_names():
    got = _fn(core.design_review)(str(SOLAR / "solar_charger.kicad_pro"),
                                  fab_profile="jlcpcb_4layer")
    size = table_size(got, SOLAR)
    assert size < 12_000, size                           # #165: counts, not reports
    rows = got["checks"]
    assert set(rows) == set(dr.CHECKS)
    assert all(r["reason"] for r in rows.values() if r["status"] == "not_assessed")
    dft = _fn(fab.dft_coverage)(str(SOLAR / "solar_charger.kicad_pcb"),
                                fab_profile="jlcpcb_4layer")
    errors = [v for v in dft["violations"] if v["severity"] == "error"]
    assert rows["test_access"]["findings"] == len(dft["must_cover_uncovered"]) + len(errors)
    marks = _fn(fab.audit_assembly_marks)(str(SOLAR / "solar_charger.kicad_pcb"))
    assert rows["orientation_marks"]["findings"] == marks["finding_count"]
    for name in ("thermal", "pdn_drop", "spice", "derating", "fab_package"):
        assert rows[name]["status"] == "not_assessed", name
