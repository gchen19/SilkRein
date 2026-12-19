"""#264 — a via KiCad moves to another net is an error, whatever DRC says.

The first tests are the measurement the check rests on: kicad-cli's own DRC shows
zero errors on a GND via inside another net's stored pour fill, and on one sitting
on another net's track, while the fill case re-saves with the via on the other net.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from silkroute.core import via_net_check
from silkroute.core.cli import CliResult
from silkroute.core.sexpr import insert_before_final_paren
from silkroute.core.via_net_check import attach, check_via_nets

from kicad_mcp.authoring.return_path import add_return_path_vias
from tests.test_return_path_sites_243 import _blocked_plus_x, _board, _seg, _via, _zone

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")
GND_BACK = (("B.Cu", (1, 1, 29, 19)),)


def _filled(layer, box, net=3, name="OTHER") -> str:
    x0, y0, x1, y1 = box
    pts = " ".join(f"(xy {x} {y})" for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)))
    return (_zone(layer, box, net, name)[:-1]
            + f' (filled_polygon (layer "{layer}") (pts {pts})))')


def _in_foreign_fill(path: Path) -> Path:
    return _board(path, [_via(10, 10, 2), _filled("F.Cu", (5, 5, 15, 15))], pours=GND_BACK)


def _on_foreign_track(path: Path) -> Path:
    return _board(path, [_via(10, 10, 2), _seg((5, 10), (20, 10), "F.Cu", 3)], pours=GND_BACK)


def _bare_drc_errors(pcb: Path, *extra: str) -> list[str]:
    """What kicad-cli itself says, without the checks ``run_drc`` merges in."""
    out = pcb.with_suffix(".bare.json")
    subprocess.run(["kicad-cli", "pcb", "drc", str(pcb), "-o", str(out), "--format",
                    "json", "--severity-error", *extra], check=True, capture_output=True)
    return [v["type"] for v in json.loads(out.read_text())["violations"]]


class _Cli:
    """A stand-in kicad-cli whose re-save edits the copy with ``edit``."""

    def __init__(self, edit=None, returncode=0):
        self.edit, self.returncode, self.calls = edit, returncode, 0

    def resave_board(self, pcb):
        self.calls += 1
        if self.edit:
            Path(pcb).write_text(self.edit(Path(pcb).read_text()) + "\n")
        return CliResult(returncode=self.returncode, stdout="", stderr="boom", command=[])


# --- the measurement, and the check on it -----------------------------------------

@needs_cli
@pytest.mark.parametrize("refill", [(), ("--refill-zones",)])
def test_a_via_in_a_foreign_fill_passes_drc_and_fails_the_check(tmp_path, refill):
    pcb = _in_foreign_fill(tmp_path / "fill.kicad_pcb")
    assert _bare_drc_errors(pcb, *refill) == []
    before = pcb.read_bytes()
    got = check_via_nets(pcb)
    assert got["checked"] and not got["ok"] and got["emitted"] == 1
    (row,) = got["renetted"]
    assert (row["at_mm"], row["net"], row["kicad_net"]) == ([10.0, 10.0], "GND", "OTHER")
    assert pcb.read_bytes() == before, "the check re-saves a copy, never the board"


@needs_cli
def test_a_via_on_a_foreign_track_passes_drc_and_fails_the_check(tmp_path):
    pcb = _on_foreign_track(tmp_path / "track.kicad_pcb")
    assert _bare_drc_errors(pcb) == []
    got = check_via_nets(pcb)
    assert got["checked"] and not got["ok"]
    (row,) = got["contacts"]
    assert row["net"] == "GND" and "OTHER" in " ".join(row["touches"])


@needs_cli
@pytest.mark.parametrize("items, pours", [
    ([_via(10, 10, 2)], (("F.Cu", (1, 1, 29, 19)), *GND_BACK)),
    # a foreign pour with no fill takes no via: its first fill is carved round it
    ([_via(10, 10, 2), _zone("F.Cu", (5, 5, 15, 15), 3, "OTHER")], GND_BACK),
])
def test_a_via_kicad_leaves_alone_is_ok(tmp_path, items, pours):
    got = check_via_nets(_board(tmp_path / "ok.kicad_pcb", items, pours=pours))
    assert got["checked"] and got["ok"] and got["emitted"] == got["vias"] == 1


def test_a_one_line_zone_does_not_hide_the_item_after_it(tmp_path):
    """``without_zones`` took the ``)`` line that closes the NEXT item for the zone's
    own, so a via written after a one-line zone was in no short check at all."""
    from silkroute.core.drc_track_shorts import find_track_shorts, without_zones
    from silkroute.layout.authoring.pcb_writer import _emit_via

    pcb = _board(tmp_path / "b.kicad_pcb", [_seg((5, 10), (20, 10), "F.Cu", 3)])
    pcb.write_text(insert_before_final_paren(pcb.read_text(), [_emit_via(2, 10, 10)]))
    cut = without_zones(pcb.read_text())
    assert "(zone" not in cut and "(via" in cut
    assert len(find_track_shorts(pcb)["violations"]) == 1


# --- whose via it is ---------------------------------------------------------------

@needs_cli
def test_a_via_that_was_already_there_is_counted_not_failed(tmp_path):
    base = _in_foreign_fill(tmp_path / "base.kicad_pcb")
    out = tmp_path / "out.kicad_pcb"
    out.write_text(insert_before_final_paren(base.read_text(), [_via(25, 16, 2)]))
    got = check_via_nets(out, baseline=base)
    assert got["ok"] and (got["vias"], got["emitted"]) == (2, 1)
    assert got["preexisting"] == {"renetted": 1, "contacts": 0}


def test_no_emitted_via_needs_no_kicad_cli(tmp_path):
    base = _in_foreign_fill(tmp_path / "base.kicad_pcb")
    cli = _Cli()
    got = check_via_nets(base, baseline=base, cli=cli)
    assert got["checked"] and got["ok"] and got["emitted"] == 0 and cli.calls == 0


def test_expected_nets_catch_a_board_kicad_has_already_changed(tmp_path):
    """A live board read over IPC already says OTHER where GND was asked for."""
    pcb = _board(tmp_path / "live.kicad_pcb", [_via(10, 10, 3), _via(20, 10, 2)])
    same = _Cli(lambda text: text)
    asked = [{"at_mm": (10, 10), "net": "GND"}]
    got = check_via_nets(pcb, expected=asked, cli=same)
    assert not got["ok"] and got["emitted"] == 1
    assert got["renetted"][0]["kicad_net"] == "OTHER"
    assert check_via_nets(pcb, expected=[{"at_mm": (20, 10), "net": "GND"}], cli=same)["ok"]
    gone = check_via_nets(pcb, expected=[{"at_mm": (3, 3), "net": "GND"}], cli=same)
    assert not gone["ok"] and gone["missing"] == [{"at_mm": [3.0, 3.0], "net": "GND"}]


def test_a_via_with_no_uuid_is_matched_by_place(tmp_path):
    bare = '\t(via (at 10 10) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 2))'
    pcb = _board(tmp_path / "bare.kicad_pcb", [bare, _seg((5, 10), (20, 10), "F.Cu", 3)])
    got = check_via_nets(pcb, cli=_Cli(
        lambda t: t.replace("(net 2))", f'(net 3) (uuid "{"0" * 8}-0000-0000-0000-{"1" * 12}"))')))
    assert got["renetted"][0]["kicad_net"] == "OTHER"
    assert len(got["contacts"]) == 1


# --- a check that did not run is not a pass -----------------------------------------

@pytest.mark.parametrize("cli", [_Cli(), _Cli(lambda t: t, returncode=3)])
def test_a_resave_that_did_not_happen_is_not_a_pass(tmp_path, cli):
    got = check_via_nets(_board(tmp_path / "b.kicad_pcb", [_via(10, 10, 2)]), cli=cli)
    assert got["checked"] is False and "re-save" in got["reason"]
    res = attach({"ok": True}, got)
    assert res["ok"] and "not checked" in res["warnings"][0]


def test_attach_makes_the_tool_result_an_error():
    check = {"checked": True, "ok": False, "contacts": [], "missing": [], "renetted": [
        {"at_mm": [1, 2], "net": "GND", "uuid": None, "kicad_net": "+BATT"}]}
    res = attach({"ok": True}, check)
    assert res["ok"] is False and res["error"] == via_net_check.ERROR_KEY
    assert "GND" in res["reason"] and "+BATT" in res["reason"]


# --- the tools ---------------------------------------------------------------------

@needs_cli
def test_return_path_runs_the_check(tmp_path):
    inp, out = _blocked_plus_x(tmp_path / "in.kicad_pcb"), tmp_path / "out.kicad_pcb"
    res = add_return_path_vias(inp, out, ["HS_SIG"])
    assert res["ok"] and res["added"] == 1
    assert res["via_net_check"]["checked"] and res["via_net_check"]["emitted"] == 1


def test_return_path_fails_when_kicad_moves_its_companion(tmp_path):
    inp, out = _blocked_plus_x(tmp_path / "in.kicad_pcb"), tmp_path / "out.kicad_pcb"
    res = add_return_path_vias(inp, out, ["HS_SIG"], cli=_Cli(
        lambda t: t.replace("(net 2)\n\t\t(uuid", "(net 3)\n\t\t(uuid")))
    assert res["ok"] is False and res["error"] == "via_net_changed"
    off = add_return_path_vias(inp, out, ["HS_SIG"], verify_nets=False)
    assert off["ok"] and off["via_net_check"] == {
        "checked": False, "skipped": True, "reason": "verify_nets=False"}


@needs_cli
@pytest.mark.parametrize("tool, kw", [
    ("stitch_planes", {}), ("repair_planes", {}),
    ("route_planes", {"nets": ["GND"], "plane_layers": ["B.Cu"]})])
def test_every_plane_tool_reports_a_via_dropped_in_a_stale_fill(tmp_path, tool, kw):
    """The router's output carries the input's stale OTHER fill and a GND via in it.
    The refill the DRC delta runs on already shows the via on OTHER, with no error."""
    from types import SimpleNamespace

    from kicad_mcp.autorouter import planes
    from kicad_mcp.autorouter.base import AutorouterResult

    pcb = _board(tmp_path / "b.kicad_pcb", [_filled("F.Cu", (5, 5, 15, 15))], pours=GND_BACK)

    def lay(src, dst, **_kw):
        Path(dst).write_text(insert_before_final_paren(Path(src).read_text(), [_via(10, 10, 2)]))
        return AutorouterResult(ok=True, backend="fake", pcb_out=Path(dst), stats={})

    backend = SimpleNamespace(name="fake", available=lambda: (True, ""), **{tool: lay})
    res = getattr(planes, tool)(pcb, backend=backend, **kw)
    assert not [v for v in res["drc_after"]["violations"] if v["severity"] == "error"]
    assert res["ok"] is False and res["error"] == "via_net_changed"
    assert Path(res["pcb_out"]).exists()


@needs_cli
@pytest.mark.parametrize("layers, kw", [
    (2, {}), (4, {"pour_power_planes": True}), (4, {"stitch_style": "targeted"})])
def test_build_pcb_stitching_cannot_meet_the_case(tmp_path, layers, kw):
    """The recorded reason ``build_pcb(generate_stitching=True)`` runs no check: it
    writes pours as outlines, and a via takes the net of a STORED fill only. If the
    build ever ships fills, this fails and the check has to be wired in there."""
    from kicad_mcp.authoring.pcb_writer import build_pcb

    spec = {"parts": [{"ref": f"C{i}", "value": "1u", "footprint": "0603"} for i in (1, 2)],
            "nets": [{"name": "VCC", "nodes": [["C1", "1"], ["C2", "1"]]},
                     {"name": "GND", "nodes": [["C1", "2"], ["C2", "2"]]}],
            "board": {"layers": layers, "size_mm": [30.0, 30.0]}}
    pcb = tmp_path / "b.kicad_pcb"
    res = build_pcb(spec, pcb, place_board=True, generate_pours=True,
                    generate_stitching=True, **kw)
    assert res["ok"] and res["stitching"]["vias"] > 0
    assert "filled_polygon" not in pcb.read_text()
    got = check_via_nets(pcb)
    assert got["checked"] and got["ok"] and got["emitted"] == res["stitching"]["vias"]


@needs_cli
def test_copper_thieving_leaves_every_via_on_its_net(tmp_path):
    """The recorded reason ``add_copper_thieving`` runs no check: it writes zones,
    no vias, and only fills KiCad carved round the vias that were there."""
    from kicad_mcp.copper_thieving import add_copper_thieving

    pcb = _board(tmp_path / "b.kicad_pcb", [_via(10, 10, 2), _via(20, 10, 3)], pours=())
    out = tmp_path / "out.kicad_pcb"
    res = add_copper_thieving(pcb, out)
    assert res["ok"], res
    assert res["zones_added"] and "filled_polygon" in out.read_text()
    got = check_via_nets(out)
    assert got["checked"] and got["ok"] and got["vias"] == 2
