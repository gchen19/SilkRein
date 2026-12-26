"""#839 — on a fully pinned sheet the lever search ships what it scored
(``sch_gd/pinned_sheet.py``).

``lane_arbiter``, ``pin_pose`` and ``open_lanes`` moved pinned parts after the placer had
put them on their pins. The search scored that sheet; the bridge then re-posed the parts
and dragged their wires, so a sheet picked with 0 LETHAL shipped with 6 (the regulator,
through ``lane_arbiter``) or 15 (lmr33630, through ``pin_pose``).
"""
from __future__ import annotations

import copy
import shutil
import warnings

import pytest
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.schematic.authoring.sch.boundary_score import score_schematic
from silkrein.schematic.authoring.sch.unit_pins import emitted_poses
from silkrein.schematic.authoring.sch_gd import open_lanes, pinned_sheet
from silkrein.schematic.authoring.sch_gd.glue_options import _RunOptions
from silkrein.schematic.authoring.sch_gd.verification.golden import load_spec

from kicad_mcp.authoring.project_builder import build_project

_KICAD = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli")
_MOVERS = {"lane_arbiter": True, "pin_pose": "U1.8=series.L1:10.16",
           "open_lanes": "C1:0,2.54"}


def _build(spec, out, **kw) -> tuple[dict, int]:
    """The build's result and how many LETHAL the shipped sheet carries."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = build_project(copy.deepcopy(spec), out_dir=out, project_name="t",
                            preserve_edits=False, sheet_layout="search", **kw)
    sheet = score_schematic(out / "t.kicad_sch", spec=parse_spec(spec, strict=False))
    return res, len(sheet.lethal)


def _pinned(name: str, out) -> dict:
    """The fixture with every part pinned where one default pass of the engine puts it."""
    spec = load_spec(name)
    _build(spec, out, sch_gd_levers={"decap_anchor": False})
    poses = emitted_poses(out / "t.kicad_sch", frozenset())
    for p in spec["parts"]:
        (x, y), rot = poses[p["ref"]]
        p.pop("at_mm", None)
        p.pop("rotation_deg", None)
        p["sch_at_mm"], p["sch_rotation_deg"] = [round(x, 2), round(y, 2)], rot
    return spec


def _held_by_the_search(name: str, tmp_path) -> None:
    spec = _pinned(name, tmp_path / "seed")
    _, one_pass = _build(spec, tmp_path / "one", sch_gd_levers={"decap_anchor": False})
    res, searched = _build(spec, tmp_path / "search")
    assert res["lever_selection"]["ran"]
    assert searched <= one_pass == 0
    moved = [r["ref"] for r in res["schematic_pins"]["parts"]
             if r["pipeline_drift_mm"] or r["pipeline_turned"] or r["reposed"]]
    assert moved == []                      # the sheet scored is the sheet shipped


@_KICAD
def test_the_search_ships_no_lethal_the_first_pass_did_not_have(tmp_path):
    _held_by_the_search("regulator_with_fb_and_indicator", tmp_path)


@_KICAD
@pytest.mark.slow
def test_lmr33630_every_part_pinned(tmp_path):
    _held_by_the_search("lmr33630", tmp_path)


# -- who is held -----------------------------------------------------------------------

def _spec(pinned: int, total: int = 3) -> dict:
    return {"parts": [{"ref": f"R{i}", **({"sch_at_mm": [12.7 * i, 0]} if i < pinned else {})}
                      for i in range(total)]}


def test_a_fully_pinned_sheet_is_built_without_the_movers():
    opts = pinned_sheet.hold(_spec(3), _RunOptions(**_MOVERS, port_labels=True))
    assert (opts.lane_arbiter, opts.pin_pose, opts.open_lanes) == (
        False, None, open_lanes.NONE_KEPT)
    assert opts.port_labels                 # a lever that places nothing is kept
    assert pinned_sheet.hold(_spec(3), _RunOptions()) == _RunOptions()


@pytest.mark.parametrize("pinned", [0, 1, 2])
def test_any_other_spec_gets_its_own_options_back(pinned):
    opts = _RunOptions(**_MOVERS)
    assert pinned_sheet.hold(_spec(pinned), opts) is opts
    assert not pinned_sheet.all_pinned(_spec(pinned))


def test_a_spec_with_no_parts_or_no_dict_is_not_pinned():
    assert not pinned_sheet.all_pinned({"parts": []})
    assert not pinned_sheet.all_pinned(None)


def test_a_declared_lane_arbiter_keeps_deciding():
    spec = {**_spec(3), "clusters": [{"name": "c", "motif": "lane_arbiter"}]}
    assert pinned_sheet.hold(spec, _RunOptions(**_MOVERS)).lane_arbiter


def test_the_lane_search_is_not_run_on_a_fully_pinned_sheet(monkeypatch):
    asked = []
    monkeypatch.setattr(open_lanes, "shipped", lambda *a: asked.append(a))
    combo = {"port_labels": True}
    assert open_lanes.search(_spec(3), None, combo) is combo and not asked
    assert open_lanes.search(_spec(2), None, combo) is combo and asked
