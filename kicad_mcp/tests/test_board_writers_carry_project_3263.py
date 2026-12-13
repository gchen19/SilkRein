"""Issue SR-3263 — a tool that writes a new board carries its input's project.

``generate_antenna_keepout`` wrote ``<stem>.keepout.kicad_pcb`` with no
``.kicad_pro`` beside it, so ``generate_rf_fence`` on that output raised
``DetachedBoardError`` (SR-2410) until the agent called ``ensure_project_file``
by hand — in both models' rf_layout_rules runs of the SR-3220/SR-3234 panel.

The chain test is the issue's own reproduction and needs kicad-cli (the fence's
verification is a real DRC). The per-tool tests are pure file checks: every
board writer that saves a new ``.kicad_pcb`` away from its input must leave the
input's project beside it, byte for byte, and must not overwrite a sidecar it
wrote itself.
"""
from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring.antenna_keepout import generate_antenna_keepout
from kicad_mcp.authoring.rf_fence import generate_rf_fence
from kicad_mcp.drc import DetachedBoardError, carry_project
from kicad_mcp.project_file import ensure_project_file

from .test_antenna_rules import _board


def _kicad_cli():
    from kicad_mcp.cli import find_kicad_cli
    try:
        return find_kicad_cli()
    except FileNotFoundError:
        return None


_OUTLINE = """
	(gr_rect (start 0 0) (end 40 30) (stroke (width 0.1) (type solid))
		(fill no) (layer "Edge.Cuts") (uuid "e1"))"""


def _project_board(tmp_path: Path, **kw) -> Path:
    """The antenna fixture board with a real project beside it."""
    src = tmp_path / "src"
    src.mkdir()
    pcb = _board(src, **kw)
    made = ensure_project_file(pcb, fab_profile="generic_2layer")
    assert made["ok"], made
    return pcb


def _out_dir(tmp_path: Path) -> Path:
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    return out


def _keepout(pcb: Path, **kw) -> dict:
    kw.setdefault("drc", False)
    kw.setdefault("refill", False)
    return generate_antenna_keepout(pcb, antenna_ref="AE1", **kw)


def _fence(pcb: Path, **kw) -> dict:
    return generate_rf_fence(pcb, f_max_hz=2.45e9, region=(5.0, 5.0, 15.0, 9.0),
                             dielectric_eps_r=4.3, **kw)


def _same_project(src: Path, out: Path) -> None:
    pro = out.with_suffix(".kicad_pro")
    assert pro.is_file(), f"no project beside {out.name}"
    assert pro.read_bytes() == src.with_suffix(".kicad_pro").read_bytes()


# --- the issue's chain ------------------------------------------------------

def test_keepout_then_rf_fence_is_not_refused_as_detached(tmp_path):
    if _kicad_cli() is None:
        pytest.skip("kicad-cli not found — the fence's verification is a real DRC")
    pcb = _project_board(tmp_path)
    ko = _keepout(pcb)
    assert ko["ok"], ko
    keepout = Path(ko["pcb_out"])
    assert ko["pro_out"] == str(keepout.with_suffix(".kicad_pro"))

    fenced = _fence(keepout, verify=True)           # raised before SR-3263
    assert fenced["ok"], fenced
    assert "drc_delta" in fenced
    assert fenced["drc_before"] is not None and fenced["drc_after"] is not None
    _same_project(pcb, Path(fenced["pcb_out"]))


def test_control_the_chain_is_refused_without_the_carried_project(tmp_path):
    """The gate above means something: the same keep-out output with its
    project taken away is exactly what SR-3263 reported."""
    if _kicad_cli() is None:
        pytest.skip("kicad-cli not found — the fence's verification is a real DRC")
    pcb = _project_board(tmp_path)
    keepout = Path(_keepout(pcb)["pcb_out"])
    keepout.with_suffix(".kicad_pro").unlink()
    with pytest.raises(DetachedBoardError):
        _fence(keepout, verify=True)


# --- the same chain through the MCP server ----------------------------------

def _call(name: str, args: dict) -> dict:
    import kicad_mcp.server as S
    return asyncio.run(S.mcp._tool_manager.call_tool(name, args))


_FENCE_ARGS = {"f_max_hz": 2.45e9, "region": [5.0, 5.0, 15.0, 9.0],
               "dielectric_eps_r": 4.3}


def test_mcp_keepout_then_rf_fence_is_not_refused_as_detached(tmp_path):
    """The reported failure, at the seam the panel agents used: the keep-out
    tool's output goes straight into ``generate_rf_fence`` with every default
    (``verify`` on), and the answer is a fenced board, not ``detached_board``."""
    if _kicad_cli() is None:
        pytest.skip("kicad-cli not found — the fence's verification is a real DRC")
    pcb = _project_board(tmp_path)
    ko = _call("generate_antenna_keepout",
               {"pcb_path": str(pcb), "antenna_ref": "AE1"})
    assert ko["ok"], ko
    keepout = Path(ko["pcb_out"])
    assert ko["pro_out"] == str(keepout.with_suffix(".kicad_pro"))
    _same_project(pcb, keepout)

    fenced = _call("generate_rf_fence", {"pcb_path": str(keepout), **_FENCE_ARGS})
    assert fenced.get("error") != "detached_board", fenced
    assert fenced["ok"], fenced
    assert "drc_delta" in fenced
    _same_project(pcb, Path(fenced["pcb_out"]))


def test_mcp_control_the_seam_refuses_the_output_without_its_project(tmp_path):
    """What the agents saw before SR-3263, so the test above is not vacuous."""
    if _kicad_cli() is None:
        pytest.skip("kicad-cli not found — the fence's verification is a real DRC")
    pcb = _project_board(tmp_path)
    ko = _call("generate_antenna_keepout",
               {"pcb_path": str(pcb), "antenna_ref": "AE1"})
    Path(ko["pcb_out"]).with_suffix(".kicad_pro").unlink()
    fenced = _call("generate_rf_fence", {"pcb_path": ko["pcb_out"], **_FENCE_ARGS})
    assert fenced["ok"] is False and fenced["error"] == "detached_board"


# --- each board writer ------------------------------------------------------

def test_keepout_carries_project_and_keeps_its_own_dru(tmp_path):
    pcb = _project_board(tmp_path)
    out = _out_dir(tmp_path) / "ko.kicad_pcb"
    res = _keepout(pcb, out_pcb=out)
    assert res["ok"], res
    _same_project(pcb, out)
    # The output's .kicad_dru is the one this call wrote (the keep-out rule),
    # not a copy of the input's.
    assert "insideArea('ANTENNA_KEEPOUT')" in out.with_suffix(".kicad_dru").read_text()


def test_keepout_default_sibling_output_carries_project(tmp_path):
    pcb = _project_board(tmp_path)
    res = _keepout(pcb)
    assert Path(res["pcb_out"]).name == "b.keepout.kicad_pcb"
    _same_project(pcb, Path(res["pcb_out"]))


def test_keepout_on_a_board_with_no_project_says_so(tmp_path):
    pcb = _board(tmp_path)                          # no .kicad_pro anywhere
    res = _keepout(pcb)
    assert res["ok"], res
    assert res["pro_out"] is None
    assert any("has no .kicad_pro" in w for w in res["warnings"])
    # ensure_project_file leaves no lone sidecar it copied — the keep-out's
    # own .kicad_dru is still there.
    assert Path(res["pcb_out"]).with_suffix(".kicad_dru").is_file()


def test_rf_fence_carries_project_without_verify(tmp_path):
    pcb = _project_board(tmp_path)
    out = _out_dir(tmp_path) / "fenced.kicad_pcb"
    res = _fence(pcb, out_pcb=out, verify=False)
    assert res["ok"], res
    assert res["pro_out"] == str(out.with_suffix(".kicad_pro"))
    _same_project(pcb, out)


def test_strip_tracks_and_vias_carries_project(tmp_path):
    from kicad_mcp.autorouter.tools import strip_tracks_and_vias
    pcb = _project_board(tmp_path)
    out = _out_dir(tmp_path) / "stripped.kicad_pcb"
    res = strip_tracks_and_vias(pcb, out)
    assert res["ok"] and res["pro_out"] == str(out.with_suffix(".kicad_pro"))
    _same_project(pcb, out)


def test_delete_tracks_carries_project_without_verify(tmp_path):
    from kicad_mcp.autorouter.tools import delete_tracks
    pcb = _project_board(tmp_path)
    out = _out_dir(tmp_path) / "repaired.kicad_pcb"
    res = delete_tracks(pcb, out, region_mm=[0, 0, 1, 1], verify=False)
    assert res["ok"], res
    _same_project(pcb, out)


def test_insert_test_points_carries_project(tmp_path):
    from kicad_mcp.authoring.pcb.dft import insert_test_points
    pcb = _project_board(tmp_path, extra_items=_OUTLINE)
    out = _out_dir(tmp_path) / "tp.kicad_pcb"
    res = insert_test_points(pcb, out)
    assert res["out_pcb"] == str(out)
    _same_project(pcb, out)


def test_carry_project_never_overwrites_and_skips_in_place(tmp_path):
    pcb = _project_board(tmp_path)
    out = _out_dir(tmp_path) / "x.kicad_pcb"
    shutil.copy(pcb, out)
    out.with_suffix(".kicad_dru").write_text("(version 1)\n")
    got = carry_project(out, pcb)
    assert got["project"] == str(out.with_suffix(".kicad_pro"))
    assert got["written"] == [str(out.with_suffix(".kicad_pro"))]
    assert out.with_suffix(".kicad_dru").read_text() == "(version 1)\n"
    # Written over its own input: nothing to copy, nothing touched.
    assert carry_project(pcb, pcb)["written"] == []


# --- a project already at the destination, in place, and no project at all ---

_OTHER_PRO = '{"meta": {"filename": "someone_elses.kicad_pro", "version": 3}}\n'


def test_a_project_already_at_the_destination_is_never_overwritten(tmp_path):
    """Both carriers: ``ensure_project_file(out, rules_from=…)`` (keep-out,
    fence) and ``carry_project`` (the layout / route writers)."""
    from kicad_mcp.autorouter.tools import strip_tracks_and_vias
    pcb = _project_board(tmp_path)
    writers = {
        "ko": lambda out: _keepout(pcb, out_pcb=out),
        "fenced": lambda out: _fence(pcb, out_pcb=out, verify=False),
        "stripped": lambda out: strip_tracks_and_vias(pcb, out),
    }
    for stem, write in writers.items():
        out = _out_dir(tmp_path) / f"{stem}.kicad_pcb"
        theirs = out.with_suffix(".kicad_pro")
        theirs.write_text(_OTHER_PRO)
        res = write(out)
        assert res["ok"], (stem, res)
        assert res["pro_out"] == str(theirs), stem
        assert theirs.read_text() == _OTHER_PRO, f"{stem} overwrote the project"
        assert not any(".kicad_pro" in w for w in res.get("warnings", [])), stem


def test_writing_over_the_input_leaves_its_project_alone(tmp_path):
    from kicad_mcp.autorouter.tools import strip_tracks_and_vias
    pcb = _project_board(tmp_path)
    pro = pcb.with_suffix(".kicad_pro")
    before = pro.read_bytes()
    for write in (lambda: _keepout(pcb, out_pcb=pcb, write_dru=False),
                  lambda: _fence(pcb, out_pcb=pcb, verify=False),
                  lambda: strip_tracks_and_vias(pcb, pcb)):
        res = write()
        assert res["ok"], res
        assert res["pro_out"] == str(pro)
        assert pro.read_bytes() == before
        assert not any(".kicad_pro" in w for w in res.get("warnings", []))
    # Nothing but the board and the one project it started with.
    assert sorted(p.suffix for p in pcb.parent.iterdir()) == [".kicad_pcb", ".kicad_pro"]


def test_an_input_with_no_project_gives_none_and_leaves_no_stray_file(tmp_path):
    from kicad_mcp.autorouter.tools import strip_tracks_and_vias
    pcb = _board(tmp_path)                          # no .kicad_pro anywhere
    out = _out_dir(tmp_path)

    fenced = _fence(pcb, out_pcb=out / "fenced.kicad_pcb", verify=False)
    assert fenced["ok"], fenced
    assert fenced["pro_out"] is None
    assert any("has no .kicad_pro" in w for w in fenced["warnings"])

    stripped = strip_tracks_and_vias(pcb, out / "stripped.kicad_pcb")
    assert stripped["ok"] and stripped["pro_out"] is None

    assert carry_project(out / "stripped.kicad_pcb", pcb) == {
        "project": None, "written": []}
    assert sorted(p.name for p in out.iterdir()) == [
        "fenced.kicad_pcb", "stripped.kicad_pcb"]
