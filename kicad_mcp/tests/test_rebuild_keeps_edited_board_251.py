"""#251 — a rebuild must not destroy a hand-placed or routed board silently.

``build_project`` kept a human's schematic edits through the lock, but wrote the
``.kicad_pcb`` from the spec unconditionally: a board routed in KiCad and saved under the
project's own name came back unrouted, with ``ok: true``. Now every build records the
hashes of the board files it leaves (``<project>.kicad_mcp.board.json``), and the next one
backs up (default), refuses, or overwrites-with-a-warning a file that no longer matches.
"""
from __future__ import annotations

import inspect
import json
import re
from pathlib import Path

import pytest
from silkroute.authoring.authoring.board_keep import (
    BoardEditedError,
    guard_edited_board,
    record_path,
)

import kicad_mcp.tools.authoring as tools_authoring
from kicad_mcp.authoring import project_builder as pb

_mcp_build_project = getattr(tools_authoring.build_project, "fn", tools_authoring.build_project)

SPEC = {
    "parts": [{"ref": "R1", "value": "10k", "footprint": "0402", "at_mm": [100, 50]},
              {"ref": "R2", "value": "10k", "footprint": "0402", "at_mm": [110, 50]}],
    "nets": [{"name": "N1", "nodes": [["R1", "1"], ["R2", "1"]]},
             {"name": "GND", "nodes": [["R1", "2"], ["R2", "2"]]}],
}
# A hand-routed track, as KiCad saves one.
_TRACK = ('\t(segment (start 100.5 50) (end 109.5 50) (width 0.25) (layer "F.Cu") '
          '(net 1) (uuid "0b2f5e7a-2510-4d2b-9a51-000000000251"))\n')


def _baks(d: Path) -> list[Path]:
    return sorted(Path(d).glob("*.bak"))


def _hand_route(pcb: Path) -> str:
    """Add a track before the board's closing paren, as a KiCad save would; return it."""
    text = pcb.read_text().rstrip()
    assert text.endswith(")")
    edited = text[:-1] + _TRACK + ")\n"
    pcb.write_text(edited)
    return edited


def _move_footprint(pcb: Path) -> str:
    """Move R1's footprint by 3 mm, as a hand placement would; return the edited board."""
    text = pcb.read_text()
    pat = re.compile(r'(\(footprint "[^"]+"\s*\(layer "[^"]+"\)\s*(?:\(uuid [^)]+\)\s*)?'
                     r'\(at )([-\d.]+)')
    m = pat.search(text)
    assert m, "no footprint origin found"
    edited = text[:m.start(2)] + f"{float(m.group(2)) + 3:g}" + text[m.end(2):]
    assert edited != text
    pcb.write_text(edited)
    return edited


def _board_warnings(r: dict) -> list[str]:
    return [w for w in r.get("warnings", []) if "was edited outside this build" in w]


# --- the knob ------------------------------------------------------------------------------

def test_the_knob_is_on_the_library_and_the_mcp_tool_defaulting_to_backup():
    for fn in (pb.build_project, _mcp_build_project):
        params = inspect.signature(fn).parameters
        assert params["on_board_edited"].default == "backup", fn


def test_an_unknown_mode_refuses(tmp_path):
    with pytest.raises(ValueError, match="on_board_edited"):
        guard_edited_board("keep", tmp_path / "p.kicad_pcb", tmp_path / "p.kicad_pro")


# --- untouched builds behave as before ----------------------------------------------------

@pytest.mark.parametrize("schematic", [False, True])
def test_first_build_and_untouched_rebuild_warn_nothing_and_back_up_nothing(tmp_path, schematic):
    r1 = pb.build_project(SPEC, tmp_path, project_name="p", schematic=schematic)
    pcb = tmp_path / "p.kicad_pcb"
    first = pcb.read_text()
    rec = json.loads(record_path(pcb).read_text())
    assert set(rec["files"]) >= {"p.kicad_pcb", "p.kicad_pro"}
    r2 = pb.build_project(SPEC, tmp_path, project_name="p", schematic=schematic)
    for r in (r1, r2):
        assert r["ok"] is True
        assert "board_preserved" not in r
        assert not _board_warnings(r), _board_warnings(r)
    assert _baks(tmp_path) == []
    assert pcb.read_text() == first, "an untouched rebuild wrote a different board"


# --- an edited board is kept ----------------------------------------------------------------

@pytest.mark.parametrize("edit", [_hand_route, _move_footprint], ids=["track", "move"])
def test_an_edited_board_is_backed_up_and_warned(tmp_path, edit):
    pb.build_project(SPEC, tmp_path, project_name="p", schematic=False)
    pcb = tmp_path / "p.kicad_pcb"
    fresh = pcb.read_text()
    edited = edit(pcb)
    r = pb.build_project(SPEC, tmp_path, project_name="p", schematic=False)
    assert r["ok"] is True
    kept = r["board_preserved"]
    assert [Path(k["file"]).name for k in kept] == ["p.kicad_pcb"]
    bak = Path(kept[0]["backup"])
    assert bak.parent == tmp_path and bak.name.startswith("p.kicad_pcb.")
    assert bak.read_text() == edited, "the backup is not the edited board"
    assert _baks(tmp_path) == [bak]
    assert pcb.read_text() == fresh, "the rebuild is not the board a fresh build writes"
    (w,) = _board_warnings(r)
    assert str(bak) in w and "p.kicad_pcb" in w
    # The edit is now behind us: a further rebuild is untouched again.
    r3 = pb.build_project(SPEC, tmp_path, project_name="p", schematic=False)
    assert "board_preserved" not in r3 and not _board_warnings(r3)
    assert _baks(tmp_path) == [bak]


def test_a_full_build_keeps_the_routed_board_too(tmp_path):
    pb.build_project(SPEC, tmp_path, project_name="p")
    edited = _hand_route(tmp_path / "p.kicad_pcb")
    r = pb.build_project(SPEC, tmp_path, project_name="p")
    assert r["ok"] is True
    (kept,) = r["board_preserved"]
    assert Path(kept["backup"]).read_text() == edited
    assert _board_warnings(r)


def test_an_edited_project_file_is_backed_up_too(tmp_path):
    pb.build_project(SPEC, tmp_path, project_name="p", schematic=False)
    pro = tmp_path / "p.kicad_pro"
    data = json.loads(pro.read_text())
    data["text_variables"] = {**data.get("text_variables", {}), "REV": "B"}   # a hand edit
    pro.write_text(json.dumps(data, indent=2))
    edited = pro.read_text()
    r = pb.build_project(SPEC, tmp_path, project_name="p", schematic=False)
    (kept,) = r["board_preserved"]
    assert Path(kept["file"]) == pro and Path(kept["backup"]).read_text() == edited


def test_a_hand_made_rules_file_the_build_does_not_write_is_left_alone(tmp_path):
    pb.build_project(SPEC, tmp_path, project_name="p", schematic=False)
    dru = tmp_path / "p.kicad_dru"
    dru.write_text('(version 1)\n(rule "mine" (constraint clearance (min 0.3mm)))\n')
    r = pb.build_project(SPEC, tmp_path, project_name="p", schematic=False)
    assert "board_preserved" not in r and not _board_warnings(r)
    assert _baks(tmp_path) == []
    assert "mine" in dru.read_text()


def test_refuse_writes_nothing(tmp_path):
    pb.build_project(SPEC, tmp_path, project_name="p")
    pcb = tmp_path / "p.kicad_pcb"
    edited = _hand_route(pcb)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
    with pytest.raises(BoardEditedError, match=r"p\.kicad_pcb"):
        pb.build_project(SPEC, tmp_path, project_name="p", on_board_edited="refuse")
    after = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
    assert after == before and pcb.read_text() == edited


def test_overwrite_replaces_but_still_warns(tmp_path):
    pb.build_project(SPEC, tmp_path, project_name="p", schematic=False)
    pcb = tmp_path / "p.kicad_pcb"
    fresh = pcb.read_text()
    _hand_route(pcb)
    r = pb.build_project(SPEC, tmp_path, project_name="p", schematic=False,
                         on_board_edited="overwrite")
    (kept,) = r["board_preserved"]
    assert kept["backup"] is None and _baks(tmp_path) == []
    assert pcb.read_text() == fresh
    (w,) = _board_warnings(r)
    assert "overwritten" in w


def test_no_record_a_routed_board_still_counts_as_edited(tmp_path):
    """A project built before #251 (or a deleted sidecar): a board with tracks is kept."""
    pb.build_project(SPEC, tmp_path, project_name="p", schematic=False)
    edited = _hand_route(tmp_path / "p.kicad_pcb")
    record_path(tmp_path / "p.kicad_pcb").unlink()
    r = pb.build_project(SPEC, tmp_path, project_name="p", schematic=False)
    (kept,) = r["board_preserved"]
    assert "no build record" in kept["reason"]
    assert Path(kept["backup"]).read_text() == edited


def test_no_record_an_unrouted_board_is_rebuilt_quietly(tmp_path):
    pb.build_project(SPEC, tmp_path, project_name="p", schematic=False)
    record_path(tmp_path / "p.kicad_pcb").unlink()
    r = pb.build_project(SPEC, tmp_path, project_name="p", schematic=False)
    assert "board_preserved" not in r and _baks(tmp_path) == []
