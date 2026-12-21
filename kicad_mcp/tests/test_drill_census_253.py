"""#253 — ``diff_gerbers_vs_pcb``'s drill check counts every hole and wants
the drill files to carry exactly those holes.

Before: the board-side count was a regex that never matched a multi-line pad,
so it counted vias only (solar_charger: 266 of KiCad's 301 holes; the NE555
through-hole board: 0), and ``gerber_hits > 0`` passed any drill set with one
hit. A through-hole board with its drill folder deleted read ``ok: true``.

Negative controls here are the cases that used to pass: a THT fab bundle with
no drill files, solar_charger with only its NPTH file removed, a drill file
cut to one hit, a missing outline, and an empty manifest.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from silkroute.fab.drill_census import excellon_plating, pcb_hole_census

from kicad_mcp import gerber_inspect as gi

REPO = Path(__file__).resolve().parents[2]
SOLAR_PCB = REPO / "solar_charger" / "solar_charger.kicad_pcb"
SOLAR_GERBER = REPO / "solar_charger" / "Gerber"
NE555 = REPO / "evals" / "fixtures" / "planted_defects" / "ne555_pwm_tht" / "project"


def _require(*paths: Path) -> None:
    for p in paths:
        if not p.exists():
            pytest.skip(f"fixture missing: {p}")


def _drill(res: dict) -> dict:
    return next(c for c in res["checks"] if c["name"] == "drill_count_consistent")


# --------------------------------------------------------------------------- #
# Board-side census
# --------------------------------------------------------------------------- #


def test_solar_census_counts_pads_not_just_vias():
    _require(SOLAR_PCB)
    c = pcb_hole_census(SOLAR_PCB)
    # KiCad 10 `pcb export stats`: 266 through vias, 31 through-hole pads
    # (8 of them slots), 4 NPTH pads.
    assert (c["vias"], c["plated_pads"], c["npth_pads"]) == (266, 31, 4)
    assert c["plated_slots"] == 8
    assert (c["plated"], c["nonplated"], c["total"]) == (297, 4, 301)
    assert gi._pcb_hole_count(SOLAR_PCB) == 301   # was 266, the via count


def test_solar_census_matches_kicad_stats(tmp_path):
    _require(SOLAR_PCB)
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH")
    for p in SOLAR_PCB.parent.glob("solar_charger.kicad_p*"):
        shutil.copy(p, tmp_path / p.name)
    out = tmp_path / "stats.txt"
    subprocess.run(["kicad-cli", "pcb", "export", "stats", "-o", str(out),
                    str(tmp_path / SOLAR_PCB.name)], check=True,
                   capture_output=True, timeout=300)
    txt = out.read_text()

    def stat(label: str) -> int:
        return int(re.search(rf"- {label}: (\d+)", txt).group(1))

    c = pcb_hole_census(SOLAR_PCB)
    assert c["vias"] == stat("Through vias")
    assert c["plated_pads"] == stat("Through hole")
    assert c["npth_pads"] == stat("NPTH")
    # The drill table's rows sum to every hole KiCad drills.
    rows = re.findall(r"^\|\s+(\d+) \|", txt, re.MULTILINE)
    assert c["total"] == sum(int(n) for n in rows)


# --------------------------------------------------------------------------- #
# Drill-file side: plating of a merged (MixedPlating) file
# --------------------------------------------------------------------------- #


_MIXED = """M48
; #@! TF.FileFunction,MixedPlating,1,2
FMAT,2
METRIC
; #@! TA.AperFunction,Plated,PTH,ViaDrill
T1C0.300
; #@! TA.AperFunction,NonPlated,NPTH,ComponentDrill
T2C3.200
; #@! TA.AperFunction,Plated,PTH,ComponentDrill
T3C0.600
%
G90
G05
T1
X10.0Y-10.0
X20.0Y-10.0
T2
X5.0Y-5.0
T3
X30.0Y-10.0G85X31.0Y-10.0
G00X40.0Y-10.0
M15
G01X41.0Y-10.0
M16
G05
M30
"""


def test_excellon_plating_per_tool_and_slots_once(tmp_path):
    p = tmp_path / "board.drl"
    p.write_text(_MIXED)
    pl = excellon_plating(p)
    # 2 vias + 2 plated slots (one G85, one routed) ; 1 NPTH.
    assert pl == {"file": "board.drl", "plated_hits": 4, "nonplated_hits": 1,
                  "unknown_plating_hits": 0}


# --------------------------------------------------------------------------- #
# diff_gerbers_vs_pcb on solar_charger's committed PTH + NPTH bundle
# --------------------------------------------------------------------------- #


@pytest.fixture()
def solar_bundle(tmp_path) -> Path:
    _require(SOLAR_PCB, SOLAR_GERBER)
    d = tmp_path / "Gerber"
    shutil.copytree(SOLAR_GERBER, d)
    return d


def test_solar_bundle_counts_are_exact(solar_bundle):
    res = gi.diff_gerbers_vs_pcb(solar_bundle, SOLAR_PCB).to_dict()
    dc = _drill(res)
    assert dc["ok"], dc
    assert dc["detail"]["gerber_plated_hits"] == 297
    assert dc["detail"]["gerber_nonplated_hits"] == 4
    # The bundle is exported from this board (#393), so no check fails; a stale
    # drill file is tested in test_gerber_inspect.py.
    assert [c["name"] for c in res["checks"] if not c["ok"]] == []


def test_solar_without_npth_file_fails(solar_bundle):
    (solar_bundle / "solar_charger-NPTH.drl").unlink()
    res = gi.diff_gerbers_vs_pcb(solar_bundle, SOLAR_PCB).to_dict()
    dc = _drill(res)
    assert not dc["ok"]
    assert not res["ok"]
    assert any("non-plated" in p for p in dc["detail"]["problems"]), dc


def test_solar_without_pth_file_fails(solar_bundle):
    (solar_bundle / "solar_charger-PTH.drl").unlink()
    res = gi.diff_gerbers_vs_pcb(solar_bundle, SOLAR_PCB).to_dict()
    dc = _drill(res)
    assert not dc["ok"]
    assert any(p.startswith("plated hits 0") for p in dc["detail"]["problems"]), dc


def test_one_hit_for_many_holes_fails(solar_bundle):
    # Keep the header and the first hit of the PTH file: 1 hit for 297 holes
    # used to satisfy `gerber_hits > 0`.
    pth = solar_bundle / "solar_charger-PTH.drl"
    lines = pth.read_text().splitlines()
    first = next(i for i, ln in enumerate(lines) if re.match(r"^X-?[\d.]", ln))
    pth.write_text("\n".join([*lines[:first + 1], "M30", ""]))
    dc = _drill(gi.diff_gerbers_vs_pcb(solar_bundle, SOLAR_PCB).to_dict())
    assert not dc["ok"]
    assert dc["detail"]["gerber_plated_hits"] == 1


def test_missing_outline_is_a_failed_check(solar_bundle, monkeypatch):
    # No Edge.Cuts extent on the board side: the size comparison cannot run,
    # which used to be a warning under an `ok: true` result.
    monkeypatch.setattr(gi, "_pcb_board_bbox", lambda _pcb: None)
    res = gi.diff_gerbers_vs_pcb(solar_bundle, SOLAR_PCB).to_dict()
    oc = next(c for c in res["checks"] if c["name"] == "board_outline_size")
    assert oc["ok"] is False and oc["detail"]["checked"] is False
    assert not res["ok"]


def test_manifest_with_no_fab_entries_is_not_ok(solar_bundle, tmp_path):
    man = tmp_path / "manifest.json"
    man.write_text(json.dumps({"files": [{"path": "bom.csv", "category": "bom",
                                          "sha256": "0"}]}))
    res = gi.diff_gerbers_vs_pcb(solar_bundle, SOLAR_PCB, manifest=man).to_dict()
    mc = next(c for c in res["checks"] if c["name"] == "manifest_sha256")
    assert mc["detail"]["checked"] == 0
    assert mc["ok"] is False
    assert not res["ok"]


# --------------------------------------------------------------------------- #
# A through-hole board's real fab package, drill files deleted
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def ne555_fab(tmp_path_factory):
    _require(NE555)
    try:
        from kicad_mcp.cli import KiCadCli
        cli = KiCadCli()
    except Exception as exc:
        pytest.skip(f"kicad-cli unavailable: {exc}")
    from kicad_mcp import manufacturing

    root = tmp_path_factory.mktemp("ne555")
    for p in NE555.iterdir():
        shutil.copy(p, root / p.name)
    manufacturing.export_fab_package(
        str(root / "ne555_pwm.kicad_pro"), str(root / "fab"),
        bom_variants=["raw"], include_3d=False, cli=cli,
    )
    return root / "ne555_pwm.kicad_pcb", root / "fab"


def test_tht_board_has_holes_without_vias(ne555_fab):
    pcb, _ = ne555_fab
    c = pcb_hole_census(pcb)
    assert c["vias"] == 0
    assert c["plated_pads"] > 0
    assert gi._pcb_hole_count(pcb) == c["total"]   # was 0


def test_tht_fab_package_passes_intact(ne555_fab):
    pcb, fab = ne555_fab
    res = gi.diff_gerbers_vs_pcb(fab, pcb, manifest=fab / "manifest.json").to_dict()
    assert res["ok"], [c for c in res["checks"] if not c["ok"]]


def test_tht_fab_package_without_drill_files_fails(ne555_fab, tmp_path):
    pcb, fab = ne555_fab
    cut = tmp_path / "fab"
    shutil.copytree(fab, cut)
    shutil.rmtree(cut / "drill")
    res = gi.diff_gerbers_vs_pcb(cut, pcb).to_dict()
    dc = _drill(res)
    assert not res["ok"]
    assert not dc["ok"]
    assert any("no drill file" in p for p in dc["detail"]["problems"]), dc
