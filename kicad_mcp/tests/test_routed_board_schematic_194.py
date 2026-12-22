"""#194 — every tool that reads a routed board finds the schematic it was routed
from, including a board routed to a custom ``out_pcb``.

#161 / PR #170 taught ``describe_project`` and PDN discovery that
``<stem>.routed.kicad_pcb`` has its schematic at ``<stem>.kicad_sch``. Four
tools still asked for the same-stem sheet only:

* ``fab.manufacturing._resolve_project`` (``export_fab_package``):
  ``sch not found: <stem>.routed.kicad_sch``;
* ``firmware.pin_map.root_schematic`` (``export_pin_map``): ``root schematic
  not found``;
* ``analysis.simulation.materialize_netlist``: failed on the missing sheet;
* ``server.mcp_app._resolve_sch_pcb`` (verify / export / layout rules):
  ``sch`` was ``None``.

And a route written to a custom ``out_pcb`` (another stem, another directory)
had no way back to its schematic at all; ``autoroute`` now leaves an origin
record (``<out stem>.kicad_mcp.origin.json``) beside such a board.

No router runs here: what ``autoroute`` leaves is a copy of the board and its
project under the routed name (``_as_routed``), and the origin record is the
tool's own ``_record_origin`` applied to that copy.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from silkroute.analysis.simulation import materialize_netlist
from silkroute.core.schematic import (
    origin_record_path,
    origin_schematic,
    parity_schematic,
    record_origin_schematic,
    schematic_candidates,
)
from silkroute.fab.manufacturing import _resolve_project, export_fab_package
from silkroute.firmware.firmware.pin_map import export_pin_map, root_schematic
from silkroute.server.mcp_app import _resolve_sch_pcb
from silkroute.server.tools.routing import _record_origin

from kicad_mcp.authoring.project_builder import build_project
from tests.test_routed_board_origin_schematic_161 import _as_routed, _spec


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    """The built (unrouted) board; module-scoped, never written to by a test."""
    out_dir = tmp_path_factory.mktemp("routed194")
    out = build_project(_spec(), out_dir, project_name="node", sch_gd_levers={})
    assert out.get("ok", True), out
    pcb = out_dir / "node.kicad_pcb"
    assert pcb.with_suffix(".kicad_sch").is_file()
    return pcb


@pytest.fixture
def routed(built) -> Path:
    """A default ``autoroute`` output: ``node.routed.kicad_pcb`` + project."""
    r = _as_routed(built)
    yield r
    for ext in (".kicad_pcb", ".kicad_pro"):
        r.with_suffix(ext).unlink(missing_ok=True)


def _custom_route(built: Path, out_pcb: Path) -> tuple[Path, dict]:
    """A route the server tool wrote to ``out_pcb``: the board, its project,
    and whatever ``autoroute``'s origin step adds."""
    out_pcb.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(built, out_pcb)
    shutil.copy(built.with_suffix(".kicad_pro"), out_pcb.with_suffix(".kicad_pro"))
    res = _record_origin({"ok": True, "pcb_out": str(out_pcb)}, str(built))
    return out_pcb, res


# --- the origin record ------------------------------------------------------

def test_default_route_needs_no_record(built, routed):
    res = _record_origin({"ok": True, "pcb_out": str(routed)}, str(built))
    assert "origin_record" not in res
    assert not origin_record_path(routed).exists()
    assert origin_schematic(routed) == built.with_suffix(".kicad_sch")


@pytest.mark.parametrize("where", ["other_stem", "other_dir"])
def test_custom_out_pcb_records_its_origin(built, tmp_path, where):
    out = (built.with_name("board_v2.kicad_pcb") if where == "other_stem"
           else tmp_path / "fab" / "node.kicad_pcb")
    try:
        board, res = _custom_route(built, out)
        rec = origin_record_path(board)
        assert res["origin_record"] == str(rec)
        named = json.loads(rec.read_text())["schematic"]
        assert not Path(named).is_absolute()          # moves with the pair
        assert origin_schematic(board).resolve() == built.with_suffix(".kicad_sch").resolve()
        assert origin_schematic(board.with_suffix(".kicad_pro")).resolve() == \
            built.with_suffix(".kicad_sch").resolve()
        # A route of that board under the default name follows the record too.
        assert origin_schematic(board.with_name(f"{board.stem}.routed.kicad_pcb")) \
            .resolve() == built.with_suffix(".kicad_sch").resolve()
    finally:
        if where == "other_stem":
            for p in (out, out.with_suffix(".kicad_pro"), origin_record_path(out)):
                p.unlink(missing_ok=True)


def test_no_schematic_to_record_writes_nothing(tmp_path):
    (tmp_path / "a.kicad_pcb").write_text("")
    assert record_origin_schematic(tmp_path / "b.kicad_pcb", tmp_path / "a.kicad_pcb") is None
    assert not origin_record_path(tmp_path / "b.kicad_pcb").exists()


def test_a_broken_record_is_ignored(tmp_path):
    origin_record_path(tmp_path / "a.kicad_pcb").write_text("{not json")
    assert [c.name for c in schematic_candidates(tmp_path / "a.kicad_pcb")] == ["a.kicad_sch"]


def test_moved_board_refuses_with_how_to_name_one(built, tmp_path):
    """No record, no sheet: the message says where to put one."""
    shutil.copy(built, tmp_path / "lost.kicad_pcb")
    shutil.copy(built.with_suffix(".kicad_pro"), tmp_path / "lost.kicad_pro")
    with pytest.raises(FileNotFoundError) as fab:
        _resolve_project(tmp_path / "lost.kicad_pro")
    with pytest.raises(FileNotFoundError) as pins:
        root_schematic(tmp_path / "lost.kicad_pro")
    for exc in (fab.value, pins.value):
        msg = str(exc)
        assert "lost.kicad_sch" in msg
        assert 'lost.kicad_mcp.origin.json as {"schematic": "<path>"}' in msg


# --- the four tools on a default routed board -------------------------------

def test_fab_resolver_reads_the_origin_schematic(built, routed):
    _proj_dir, sch, pcb = _resolve_project(routed.with_suffix(".kicad_pro"))
    assert sch == built.with_suffix(".kicad_sch")
    assert pcb == routed                                   # the board being fabbed
    assert _resolve_project(routed)[1:] == (sch, routed)


def test_pin_map_reads_the_origin_schematic(built, routed):
    want = export_pin_map(built.with_suffix(".kicad_pro"))
    got = export_pin_map(routed.with_suffix(".kicad_pro"))
    assert got["source"] == str(built.with_suffix(".kicad_sch"))
    assert got == want


def test_spice_netlist_reads_the_origin_schematic(built, routed, tmp_path):
    want = materialize_netlist(built.with_suffix(".kicad_pro"), tmp_path / "a")
    got = materialize_netlist(routed.with_suffix(".kicad_pro"), tmp_path / "b")
    assert got == want
    assert "U1" in got[0]


def test_layout_rules_resolver_reads_the_origin_schematic(built, routed):
    sch = built.with_suffix(".kicad_sch")
    assert _resolve_sch_pcb(str(routed.with_suffix(".kicad_pro"))) == (sch, routed)
    assert _resolve_sch_pcb(str(routed)) == (sch, routed)


@pytest.mark.parametrize("where", ["other_stem", "other_dir"])
def test_the_four_tools_follow_a_custom_out_pcb(built, tmp_path, where):
    out = (tmp_path / "board_v2.kicad_pcb" if where == "other_stem"
           else tmp_path / "fab" / "node.kicad_pcb")
    # other_stem in tmp_path, i.e. away from the origin too: the record is all.
    board, _ = _custom_route(built, out)
    pro, sch = board.with_suffix(".kicad_pro"), built.with_suffix(".kicad_sch").resolve()
    assert _resolve_project(pro)[1].resolve() == sch
    assert root_schematic(pro).resolve() == sch
    assert _resolve_sch_pcb(str(pro))[0].resolve() == sch
    want = materialize_netlist(built.with_suffix(".kicad_pro"), tmp_path / "a")
    assert materialize_netlist(pro, tmp_path / "b") == want


# --- fab export: parity really runs, and the bundle keeps the board's stem ---

def test_parity_schematic_stages_and_removes_the_sheet(built, routed):
    staged = routed.with_suffix(".kicad_sch")
    with parity_schematic(routed) as cannot:
        assert cannot is None
        assert staged.read_text() == built.with_suffix(".kicad_sch").read_text()
    assert not staged.exists()
    with parity_schematic(built) as cannot:                 # its own sheet: untouched
        assert cannot is None
    assert built.with_suffix(".kicad_sch").is_file()


def test_parity_refuses_a_hierarchical_sheet_elsewhere(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.kicad_sch").write_text('(kicad_sch (sheet (at 0 0)))')
    board = tmp_path / "out.kicad_pcb"
    board.write_text("")
    assert record_origin_schematic(board, tmp_path / "src" / "a.kicad_sch")
    with parity_schematic(board) as cannot:
        assert "sub-sheets" in cannot
    assert not board.with_suffix(".kicad_sch").exists()


def test_export_fab_package_on_a_routed_board(built, routed, tmp_path):
    pkg = export_fab_package(routed.with_suffix(".kicad_pro"), tmp_path / "fab",
                             include_3d=False)
    manifest = json.loads((tmp_path / "fab" / "manifest.json").read_text())
    assert manifest["project_name"] == "node.routed"       # the board's own stem
    assert manifest["source"]["sch"] == str(built.with_suffix(".kicad_sch").resolve())
    assert manifest["source"]["pcb"] == str(routed.resolve())
    names = {f["path"] for f in manifest["files"]}
    assert {"bom.csv", "schematic.pdf", "gerbers/node.routed-F_Cu.gtl"} <= names
    assert pkg.drc["parity_checked"] is True
    assert "parity_skipped" not in pkg.drc
    assert not routed.with_suffix(".kicad_sch").exists()   # staging cleaned up


def test_fab_parity_on_a_routed_board_sees_a_mismatch(built, routed, tmp_path):
    """The control for ``parity_checked``: kicad-cli given no same-stem sheet
    prints "Failed to fetch schematic netlist" and reports 0 parity issues. With
    the origin staged, a board whose J2 was renamed J9 is caught."""
    from silkroute.core.cli import KiCadCli
    from silkroute.fab.fab_drc import board_drc_record
    text = routed.read_text()
    assert text.count('(property "Reference" "J2"') == 1
    routed.write_text(text.replace('(property "Reference" "J2"', '(property "Reference" "J9"'))
    rec = board_drc_record(KiCadCli(), routed, built.with_suffix(".kicad_sch"),
                           tmp_path / "drc.json")
    assert rec["parity_checked"] is True
    assert rec["parity_by_type"] == {"extra_footprint": 1, "missing_footprint": 1}, rec
    assert not routed.with_suffix(".kicad_sch").exists()


@pytest.mark.freerouting
def test_autoroute_to_a_custom_out_pcb_end_to_end(built, tmp_path):
    """The real tool: Freerouting writes ``custom/v2.kicad_pcb``, and the board
    it leaves reads its schematic with no argument passed."""
    from silkroute.server.tools.routing import autoroute
    src = tmp_path / "node.kicad_pcb"
    for ext in (".kicad_pcb", ".kicad_pro", ".kicad_sch"):
        shutil.copy(built.with_suffix(ext), src.with_suffix(ext))
    out = tmp_path / "custom" / "v2.kicad_pcb"
    out.parent.mkdir()
    res = autoroute(str(src), out_pcb=str(out), timeout_s=180)
    assert res["ok"], res
    assert res["origin_record"] == str(origin_record_path(out))
    assert root_schematic(out.with_suffix(".kicad_pro")) == src.with_suffix(".kicad_sch")
    assert _resolve_sch_pcb(str(out)) == (src.with_suffix(".kicad_sch"), out)
