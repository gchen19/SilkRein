"""#803: GND stitch vias keep off what is written on a board without a courtyard.

The grid is laid between part courtyards, and fiducials have none: a via landed on the
dot. The other features a build or a tool adds are held to the same board here.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path

import pytest
from silkrein.core import sexpr
from silkrein.layout.authoring.pcb import clearance_rules
from silkrein.layout.authoring.pcb.dft import insert_test_points

from kicad_mcp.authoring.pcb_writer import build_pcb

KICAD = shutil.which("kicad-cli")
needs_kicad = pytest.mark.skipif(KICAD is None, reason="kicad-cli not installed")

VIA_R = 0.3
#: a 2 mm mask opening and the 0.5 mm clear ring round it, to the via's copper.
FIDUCIAL_ROOM = 2.0 / 2 + 0.5 + VIA_R


def _spec(r1_x: float = 17, **board) -> dict:
    return {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [r1_x, 15]},
            {"ref": "R2", "value": "10k", "footprint": "0603", "at_mm": [25, 18]}],
        "nets": [{"name": "VIN", "nodes": [["R1", "1"]]},
                 {"name": "OUT", "nodes": [["R1", "2"], ["R2", "1"]]},
                 {"name": "GND", "nodes": [["R2", "2"]]}],
        "board": {"size_mm": [40, 30], **board}}


def _build(spec: dict, pcb: Path, pitch: float, style: str = "grid", **kw) -> dict:
    return build_pcb(spec, pcb, generate_pours=True, generate_stitching=True,
                     stitch_pitch_mm=pitch, stitch_style=style, emit_project=True, **kw)


def _vias(pcb: Path) -> list[tuple[float, float]]:
    return [tuple(map(float, sexpr.first(v, "at")[1:3]))
            for v in sexpr.find_all(sexpr.load(pcb), "via")]


def _nearest(vias, at) -> float:
    return min(math.dist(v, at) for v in vias)


def _drc_errors(pcb: Path) -> list[str]:
    out = pcb.with_suffix(".drc.json")
    subprocess.run([KICAD, "pcb", "drc", "--refill-zones", "--format", "json", "--severity-error",
                    "-o", str(out), str(pcb)], check=True, capture_output=True,
                   stdin=subprocess.DEVNULL)
    return [v["type"] for v in json.loads(out.read_text())["violations"]]


# 2 mm puts a grid point on each dot; 2.5 mm puts one beside it, clear of the dot and
# inside its mask opening.
@pytest.mark.parametrize("pitch", [2.0, 2.5])
def test_the_grid_keeps_off_the_auto_placed_fiducials(tmp_path, pitch):
    pcb = tmp_path / "b.kicad_pcb"
    res = _build(_spec(), pcb, pitch, fiducials=True)
    sites = [f["at_mm"] for f in res["fiducials"]["sites"]]
    vias = _vias(pcb)
    assert len(sites) == 3 and len(vias) > 100
    assert min(_nearest(vias, at) for at in sites) >= FIDUCIAL_ROOM - 1e-6
    if KICAD:
        assert _drc_errors(pcb) == []


@pytest.mark.parametrize("style", ["grid", "targeted"])
def test_both_styles_keep_off_a_declared_fiducial(tmp_path, style):
    pcb = tmp_path / "b.kicad_pcb"
    _build(_spec(fiducials=[{"at_mm": [10, 24], "mask_dia_mm": 3.0}]), pcb, 2.0, style)
    vias = _vias(pcb)
    assert len(vias) > 50
    assert _nearest(vias, (10, 24)) >= FIDUCIAL_ROOM + 0.5 - 1e-6


def test_without_a_fiducial_the_grid_is_whole(tmp_path):
    """The dots cost the vias on them and no other."""
    bare, dotted = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    _build(_spec(), bare, 2.0)
    res = _build(_spec(), dotted, 2.0, fiducials=True)
    sites = [f["at_mm"] for f in res["fiducials"]["sites"]]
    lost = set(_vias(bare)) - set(_vias(dotted))
    assert lost and not set(_vias(dotted)) - set(_vias(bare))
    assert all(min(math.dist(v, at) for at in sites) < FIDUCIAL_ROOM for v in lost)


@needs_kicad
@pytest.mark.parametrize("style", ["grid", "targeted"])
@pytest.mark.parametrize("board", [
    {"mounting_holes": [{"at_mm": [8, 8], "diameter_mm": 3.2}]},
    {"mounting_holes": [{"at_mm": [8, 8], "diameter_mm": 3.2, "plated": True,
                         "pad_diameter_mm": 6}]},
    {"mounting_holes": [{"at_mm": [8, 8], "diameter_mm": 3.2, "keepout_diameter_mm": 7}]},
    {"corner_radius_mm": 4, "cutouts": [{"rect_mm": [5, 20, 14, 26]},
                                        {"at_mm": [30, 22], "diameter_mm": 5}]},
    {"keepouts": [{"name": "ANT", "rect_mm": [28, 2, 38, 12]}]},
], ids=["bare hole", "plated hole", "screw head", "arcs and cutouts", "keep-out"])
def test_kicad_finds_no_error_round_the_other_features(tmp_path, board, style):
    # 1.5 mm: a via came 0.236 mm from the bare hole's drill, whose rule is 0.25
    pcb = tmp_path / "b.kicad_pcb"
    _build(_spec(**board), pcb, 1.5, style, fiducials=True)
    assert len(_vias(pcb)) > 100
    assert _drc_errors(pcb) == []


@pytest.mark.parametrize(("style", "pitch"), [("grid", 1.2), ("grid", 1.4), ("targeted", 1.8)])
def test_an_inserted_test_point_keeps_off_other_nets_vias(tmp_path, style, pitch):
    """Not a DRC test: KiCad moves the via under the pad to the pad's net and passes."""
    pcb, out = tmp_path / "b.kicad_pcb", tmp_path / "tp.kicad_pcb"
    _build(_spec(), pcb, pitch, style)
    plan = insert_test_points(pcb, out, nets=["VIN", "OUT"], side="F")
    assert plan["inserted"] == 2
    rules = clearance_rules.for_board(pcb)
    for p in plan["proposals"]:
        gap = _nearest(_vias(out), p["at_mm"]) - VIA_R - p["diameter_mm"] / 2
        assert gap >= rules.between(p["net"], "GND") - 1e-4
