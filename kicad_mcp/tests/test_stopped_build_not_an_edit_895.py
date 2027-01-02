"""#895 — what a stopped build wrote is the build's, and what a person edited is not.

The hashes of the board files are recorded when a build ends. A build that raised or was
killed before that left files the next one took for hand edits: it backed them up with a
warning, or refused to run. The hash of each file is now noted before it is written, so
only bytes a build wrote are recognised, and every other byte is still somebody's edit.
"""
from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from silkrein.authoring.authoring import project_builder, project_builder_stages
from silkrein.authoring.authoring.board_keep import BoardEditedError, record_path
from silkrein.core.authoring import board_record

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.lockfile import extract_part_positions

_MINE = '(rule "mine"\n\t(constraint clearance (min 0.3mm)))\n'
#: Where a build is stopped: before the board is written, right after the rules, after
#: the nets took the sheet's names, and when the record is due.
_STAGES = {"board": (project_builder_stages, "build_pcb"),
           "stamps": (project_builder_stages, "_stamp_recipes_reporting_skips"),
           "pegs": (project_builder_stages, "_merge_own_npth_rules"),
           "record": (project_builder, "settle_and_record")}
_FILES = ("p.kicad_pcb", "p.kicad_dru", "p.kicad_pro")


class _Stopped(Exception):
    pass


def _spec(*keepouts: str, x: float = 130, fab: str = "generic_2layer") -> dict:
    parts = [{"ref": r, "value": "V", "footprint": "PinHeader_1x08",
              "symbol": "Connector_Generic:Conn_01x08", "at_mm": [px, 50],
              "pcb_at_mm": [px, 50]} for r, px in (("J1", 100), ("J2", x))]
    return {"parts": parts,
            "nets": [{"name": n, "nodes": [["J1", str(i)], ["J2", str(i)]]}
                     for i, n in enumerate("AB", 1)],
            "board": {"layers": 2, "fab_profile": fab, "size_mm": [60, 60],
                      "origin_mm": [80, 20], "keepouts": [
                          {"name": k, "rect_mm": [85, 25, 95, 35], "allow_nets": ["A"]}
                          for k in keepouts]}}


def _build(out: Path, spec: dict, **kw) -> dict:
    res = pb.build_project(copy.deepcopy(spec), out, project_name="p", **{
        "schematic": False, "place_board": False, **kw})
    assert res["ok"], res.get("error")
    return res


def _stop(out: Path, spec: dict, stage: str = "record", **kw) -> None:
    def stopped(*_a, **_k):
        raise _Stopped
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(*_STAGES[stage], stopped)
        with pytest.raises(_Stopped):
            _build(out, spec, **kw)


def _said(res: dict) -> list[str]:
    return [w for w in res.get("warnings") or () if "was edited outside this build" in w]


def _baks(out: Path) -> list[str]:
    return sorted(p.name for p in out.glob("*.bak"))


def _edit(path: Path) -> bytes:
    """A small hand edit of any of the files; returns what it holds after."""
    text = path.read_text()
    if path.suffix == ".kicad_dru":
        text += _MINE
    elif path.suffix == ".kicad_pro":
        text = json.dumps({**json.loads(text), "text_variables": {"REV": "B"}}, indent=2)
    else:
        text, n = re.subn(r"\(general", '(general (thickness 1.55)', text, count=1)
        assert n
    path.write_text(text)
    return path.read_bytes()


# --- what the build wrote is the build's --------------------------------------------------

@pytest.mark.parametrize("mode", ["backup", "refuse"])
@pytest.mark.parametrize("stage", _STAGES)
@pytest.mark.parametrize("before", [False, True], ids=["first", "rebuild"])
def test_the_files_of_a_stopped_build_are_not_edits(tmp_path, before, stage, mode):
    if before:
        _build(tmp_path, _spec("OLD"))
    _stop(tmp_path, _spec("ANT", x=125), stage)
    res = _build(tmp_path, _spec("ANT", x=120), on_board_edited=mode)
    assert not _said(res) and "board_preserved" not in res and not _baks(tmp_path)


@pytest.mark.parametrize("mode", ["backup", "refuse"])
def test_with_the_sheets_net_names_too(tmp_path, mode):
    """A full build renames nets in all three files after it wrote them."""
    _build(tmp_path, _spec("OLD"), schematic=True)
    _stop(tmp_path, _spec("ANT"), schematic=True)
    assert "A.NetName != 'A'" not in (tmp_path / "p.kicad_dru").read_text()
    res = _build(tmp_path, _spec("ANT"), schematic=True, on_board_edited=mode)
    assert not _said(res) and not _baks(tmp_path)


def test_builds_stopped_one_after_another(tmp_path):
    _build(tmp_path, _spec("OLD"))
    _stop(tmp_path, _spec("ONE", x=125))
    _stop(tmp_path, _spec("TWO", x=120), "board")       # the board of the first, new rules
    _stop(tmp_path, _spec("TWO", x=120), "stamps")
    _build(tmp_path, _spec("ANT"), on_board_edited="refuse")
    assert set(json.loads(record_path(tmp_path / "p.kicad_pcb").read_text())) == {
        "version", "files", "dru_rules"}


@pytest.mark.parametrize("before_the_write", [True, False])
@pytest.mark.parametrize("name", _FILES)
def test_a_stop_on_either_side_of_a_write(tmp_path, monkeypatch, name, before_the_write):
    _build(tmp_path, _spec("OLD"))
    real = Path.write_bytes

    def dies(self, data):
        if self.name != name:
            return real(self, data)
        if not before_the_write:
            real(self, data)
        raise _Stopped
    with monkeypatch.context() as mp:
        mp.setattr(Path, "write_bytes", dies)
        with pytest.raises(_Stopped):
            _build(tmp_path, _spec("ANT", x=125, fab="jlcpcb_2layer"))
    _build(tmp_path, _spec(), on_board_edited="refuse")


def test_a_killed_build(tmp_path):
    """No exception, no ``finally``: the process is gone."""
    _build(tmp_path, _spec("OLD"))
    code = (
        "import json, os, sys\n"
        "import kicad_mcp\n"
        "from silkrein.authoring.authoring import project_builder as p\n"
        "p.settle_and_record = lambda *a, **k: os._exit(9)\n"
        "p.build_project(json.loads(sys.argv[1]), sys.argv[2], project_name='p',\n"
        "                schematic=False, place_board=False)\n")
    done = subprocess.run([sys.executable, "-c", code, json.dumps(_spec("ANT", x=125)),
                           str(tmp_path)], stdin=subprocess.DEVNULL, check=False,
                          capture_output=True, env={**os.environ})
    assert done.returncode == 9, done.stderr
    assert "ko_ANT" in (tmp_path / "p.kicad_dru").read_text()
    _build(tmp_path, _spec("ANT"), on_board_edited="refuse")


def test_every_write_of_a_build_is_noted(tmp_path, monkeypatch):
    """A new write of a board file that goes round ``board_record`` is found here: at each
    point where a build may stop, what is on disk is what the record says."""
    sys.path.insert(0, str(Path(__file__).parent))
    import max38641_build

    seen = []

    def check(where):
        rec = board_record.read_record(tmp_path / "p.kicad_pcb")
        for name in _FILES:
            if (tmp_path / name).is_file():
                assert board_record.sha256(tmp_path / name) in board_record.pending_hashes(
                    rec, name), (where, name)
        seen.append(where)

    def checked(mod, attr):
        real = getattr(mod, attr)

        def run(*a, **k):
            check(f"before {attr}")
            out = real(*a, **k)
            if attr != "settle_and_record":
                check(f"after {attr}")
            return out
        monkeypatch.setattr(mod, attr, run)
    for mod, attr in (*_STAGES.values(), (project_builder_stages, "_strip_orphan_gnd_vias"),
                      (project_builder_stages, "write_build_rules"),
                      (project_builder_stages, "_parity_sync"),
                      (project_builder_stages, "note_pad_holes"),
                      (project_builder_stages, "note_open_keepouts")):   # #897
        checked(mod, attr)
    res = pb.build_project(
        max38641_build.spec(), tmp_path, project_name="p", schematic=False, place_board=True,
        use_library_recipes=True, return_vias=True, wide_net_vias=True, silk_ladder=True)
    assert res["layout_recipes"]["return_vias_stamped"] and len(seen) >= 13


# --- a hand edit is never lost ------------------------------------------------------------

def _edit_kept(res: dict) -> dict:
    """The one edit the build kept. Since #1299 (owner's decision of 2027-01-01) the rule files
    an edited board was under are kept with it, each marked ``kept_with``. The ``.kicad_pro``
    of these specs is the same after each build, so no copy of it stays."""
    (kept,) = [e for e in res["board_preserved"] if "kept_with" not in e]
    others = {Path(e["file"]).name for e in res["board_preserved"]} - {Path(kept["file"]).name}
    assert others == ({"p.kicad_dru"} if kept["file"].endswith("_pcb") else set())
    assert len(res["board_preserved"]) == len(others) + 1
    return kept


@pytest.mark.parametrize("before", [False, True], ids=["first", "rebuild"])
@pytest.mark.parametrize("name", _FILES)
def test_an_edit_after_the_stop_is_backed_up(tmp_path, name, before):
    if before:
        _build(tmp_path, _spec("OLD"))
    _stop(tmp_path, _spec("ANT", x=125))
    edited = _edit(tmp_path / name)
    res = _build(tmp_path, _spec("ANT", "NEW", x=120))
    kept = _edit_kept(res)
    assert Path(kept["file"]).name == name and Path(kept["backup"]).read_bytes() == edited
    assert len(_said(res)) == 1 and len(_baks(tmp_path)) == len(res["board_preserved"])


@pytest.mark.parametrize("before", [False, True], ids=["first", "rebuild"])
@pytest.mark.parametrize("name", _FILES)
def test_an_edit_after_the_stop_is_refused(tmp_path, name, before):
    if before:
        _build(tmp_path, _spec("OLD"))
    _stop(tmp_path, _spec("ANT", x=125))
    _edit(tmp_path / name)
    was = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
    with pytest.raises(BoardEditedError, match=re.escape(name)) as exc:
        _build(tmp_path, _spec("ANT"), on_board_edited="refuse")
    assert len(exc.value.edited) == 1
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()} == was


@pytest.mark.parametrize("name", _FILES)
def test_an_edit_the_stopped_build_never_reached_is_still_one(tmp_path, monkeypatch, name):
    """Edited before the stopped build, which noted its write and died before it."""
    _build(tmp_path, _spec("OLD"))
    edited, real = _edit(tmp_path / name), Path.write_bytes
    under = {n: (tmp_path / n).read_bytes() for n in _FILES}

    def dies(self, data):
        if self.name == name:
            raise _Stopped
        return real(self, data)
    with monkeypatch.context() as mp:
        mp.setattr(Path, "write_bytes", dies)
        with pytest.raises(_Stopped):
            _build(tmp_path, _spec("ANT", x=125))
    with pytest.raises(BoardEditedError, match=re.escape(name)):
        _build(tmp_path, _spec("ANT"), on_board_edited="refuse")
    res = _build(tmp_path, _spec("ANT"))
    assert Path(_edit_kept(res)["backup"]).read_bytes() == edited
    for e in res["board_preserved"]:                    # not the rules of the stopped build
        assert Path(e["backup"]).read_bytes() == under[Path(e["file"]).name]


@pytest.mark.parametrize("name", _FILES)
def test_an_edit_the_stopped_build_replaced_is_still_reported(tmp_path, name):
    """The build that made the copy never returned, so nobody was told of it."""
    _build(tmp_path, _spec("OLD"))
    edited = _edit(tmp_path / name)
    _stop(tmp_path, _spec("ANT", x=125))
    _stop(tmp_path, _spec("ANT", x=120))                # and once more
    res = _build(tmp_path, _spec("ANT"), on_board_edited="refuse")
    kept = _edit_kept(res)
    (bak,) = [b for b in _baks(tmp_path) if b.startswith(name)]
    assert len(_baks(tmp_path)) == len(res["board_preserved"])
    assert Path(kept["backup"]) == tmp_path / bak and (tmp_path / bak).read_bytes() == edited
    (said,) = _said(res)
    assert bak in said
    assert not _said(_build(tmp_path, _spec("ANT")))    # said once


def test_an_edit_made_while_the_build_ran_is_not_taken_for_the_builds(tmp_path, monkeypatch):
    """Saved between two writes: the second reads it and writes it back with its own."""
    _build(tmp_path, _spec("OLD"))
    pcb, real = tmp_path / "p.kicad_pcb", project_builder_stages._parity_sync

    def edited_first(*a, **k):
        _edit(pcb)
        real(*a, **k)
        raise _Stopped
    with monkeypatch.context() as mp:
        mp.setattr(project_builder_stages, "_parity_sync", edited_first)
        with pytest.raises(_Stopped):
            _build(tmp_path, _spec("ANT", x=125))
    assert "1.55" in pcb.read_text()
    (kept,) = _build(tmp_path, _spec("ANT"))["board_preserved"]
    assert "1.55" in Path(kept["backup"]).read_text()


def test_a_symbol_moved_after_the_stop_stays_moved(tmp_path):
    """The sheet's edits are found through the lock, written right after the sheet and
    long before the board."""
    sch = tmp_path / "p.kicad_sch"

    def apart():
        at = extract_part_positions(sch)
        return at["J2"][0][0] - at["J1"][0][0]
    _stop(tmp_path, _spec("ANT"), schematic=True)
    was = apart()

    def moved(m):
        return f"{m.group(1)}{float(m.group(2)) + 25.4:g}"
    text = sch.read_text()
    (x, _y), _rot = extract_part_positions(sch)["J2"]
    text, n = re.subn(rf"(\(lib_id [^)]*\)\s*\(at )({re.escape(f'{x:g}')}[.0]*)(?=\s)",
                      moved, text)
    assert n == 1
    sch.write_text(text)
    assert apart() == pytest.approx(was + 25.4)
    _build(tmp_path, _spec("ANT"), schematic=True)
    assert apart() == pytest.approx(was + 25.4)


# --- a build that is not stopped ----------------------------------------------------------

def test_a_write_outside_a_build_is_not_noted(tmp_path):
    _build(tmp_path, _spec("ANT"))
    side = record_path(tmp_path / "p.kicad_pcb")
    was = side.read_bytes()
    board_record.write_text(tmp_path / "p.kicad_pcb", "(kicad_pcb)\n")
    assert side.read_bytes() == was
    with pytest.raises(BoardEditedError):
        _build(tmp_path, _spec("ANT"), on_board_edited="refuse")


@pytest.mark.parametrize("text", ["", "a\nb\n", "µ Ω\n"])
def test_the_bytes_are_those_of_path_write_text(tmp_path, text):
    for enc in (None, "utf-8"):
        board_record.write_text(tmp_path / "a", text, encoding=enc)
        (tmp_path / "b").write_text(text, encoding=enc)
        assert (tmp_path / "a").read_bytes() == (tmp_path / "b").read_bytes()
