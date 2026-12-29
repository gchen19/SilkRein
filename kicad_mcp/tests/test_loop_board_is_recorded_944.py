"""#944 with #895 — the placement loop's board, and the project file of a hierarchy, are
writes of the build, and a stop after either is not a hand edit.

The loop runs by itself on a placed board with an external half-bridge. It wrote the board
without noting it, and every later write of that board in the build then went unnoted too.
A hierarchical build wrote its ``.kicad_pro`` with the sheets, before the record was open.

The loop asks KiCadRoutingTools which nets cannot be routed. Here a stand-in answers (one
boxed net, then none), so the loop's own accept path runs on every machine; one test asks
the real router.
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest
from silkrein.authoring.authoring import project_builder, project_builder_stages
from silkrein.core.authoring import board_record
from silkrein.layout.authoring.pcb import route_feedback

from tests.conftest import require_krt
from tests.test_stopped_build_not_an_edit_895 import (
    _FILES,
    _STAGES,
    _baks,
    _build,
    _edit,
    _said,
    _spec,
    _stop,
    _Stopped,
)

_LOOP = {"place_board": True}
_AFTER_THE_LOOP = {**{k: _STAGES[k] for k in ("pegs", "record")},
                   "sync": (project_builder_stages, "_parity_sync")}


def _bridge(width: float = 55) -> dict:
    """A half-bridge a header drives, and three caps the real probe finds boxed in."""
    parts = [("U1", "PinHeader_1x08", [6, 8]), ("Q1", "SOT-23-6", [16, 8]),
             ("Q2", "SOT-23-6", [16, 16]), ("C20", "0805", [22, 8]), ("L1", "1206", [22, 16]),
             ("J1", "0402", [30, 15]), ("R1", "0402", [45, 15]), ("C1", "0402", [45, 13.8]),
             ("C2", "0402", [45, 16.2]), ("C3", "0402", [43.8, 15])]
    nets = {"SW": "U1.1 Q1.1 Q2.3 L1.1", "DRVH": "U1.2 Q1.2", "DRVL": "U1.3 Q2.2",
            "PGND": "U1.4 Q2.1", "VIN": "Q1.3 C20.1", "GND": "U1.5 C20.2 J1.2 R1.2",
            "VOUT": "L1.2 U1.6", "SIG": "J1.1 R1.1", "B1": "C1.1 C1.2", "B2": "C2.1 C2.2",
            "B3": "C3.1 C3.2"}
    return {"parts": [{"ref": r, "value": "V", "footprint": f, "pcb_at_mm": at}
                      for r, f, at in parts],
            "nets": [{"name": n, "nodes": [p.split(".") for p in pads.split()]}
                     for n, pads in nets.items()],
            "board": {"layers": 2, "size_mm": [width, 30]}}


@pytest.fixture
def moved(monkeypatch) -> list[str]:
    """The stand-in router. Returns the parts the loop moved, over all builds."""
    class Router:
        def available(self):
            return True, None

    asked, refs, real = [], [], route_feedback.refine_pcb_by_routability

    def census(*_a, **_k):
        asked.append(1)
        boxed = len(asked) % 2                    # each build asks twice
        return {"ok": True, "placement_bound": ["SIG"] * boxed,
                "summary": {"placement_bound_nets": boxed, "pads_total": 2,
                            "pads_connected": 2 - boxed},
                "failed": [{"net": "SIG", "failed_pads": [{"component": "R1"}],
                            "blockers": []}] * boxed}

    def loop(*a, **k):
        res = real(*a, **k)
        refs.extend(m["ref"] for m in res.moves)
        return res
    monkeypatch.setattr(route_feedback, "KiCadRoutingToolsBackend", Router)
    monkeypatch.setattr(route_feedback, "diagnose_routability", census)
    monkeypatch.setattr(route_feedback, "refine_pcb_by_routability", loop)
    return refs


def _stop_at(at, out: Path, spec: dict, **kw) -> None:
    def stopped(*_a, **_k):
        raise _Stopped
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(*at, stopped)
        with pytest.raises(_Stopped):
            _build(out, spec, **kw)


# --- the loop -----------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["backup", "refuse"])
@pytest.mark.parametrize("stage", _AFTER_THE_LOOP)
@pytest.mark.parametrize("before", [False, True], ids=["first", "rebuild"])
def test_a_build_stopped_after_the_loop_is_not_an_edit(tmp_path, moved, before, stage, mode):
    if before:
        _build(tmp_path, _bridge(60), **_LOOP)
    _stop_at(_AFTER_THE_LOOP[stage], tmp_path, _bridge(), **_LOOP)
    assert moved == ["R1"] * (1 + before)        # and the loop did write the board
    # another spec: the same one writes the same bytes, which settles the entry anyway
    res = _build(tmp_path, _bridge(57), on_board_edited=mode, **_LOOP)
    assert not _said(res) and "board_preserved" not in res and not _baks(tmp_path)


@pytest.mark.parametrize("name", ["p.kicad_pcb", "p.kicad_pro"])
def test_an_edit_after_that_stop_is_kept(tmp_path, moved, name):
    _stop(tmp_path, _bridge(), **_LOOP)
    edited = _edit(tmp_path / name)
    res = _build(tmp_path, _bridge(57), **_LOOP)
    (kept,) = res["board_preserved"]
    assert Path(kept["file"]).name == name and Path(kept["backup"]).read_bytes() == edited
    assert len(_said(res)) == 1 and moved == ["R1", "R1"]


def test_a_save_while_the_loop_ran_leaves_the_board_reported(tmp_path, moved, monkeypatch):
    """The loop writes back the board it read at its start, so a save in between is gone
    from the file (as before #944). The record at least does not call the file the
    build's own after that: the next build backs it up and says so."""
    real = route_feedback._probe_text

    def saved_meanwhile(*a, **k):
        if not (tmp_path / "seen").exists():
            (tmp_path / "seen").touch()
            _edit(tmp_path / "p.kicad_pcb")
        return real(*a, **k)
    monkeypatch.setattr(route_feedback, "_probe_text", saved_meanwhile)
    _stop(tmp_path, _bridge(), **_LOOP)
    res = _build(tmp_path, _bridge(57), **_LOOP)
    assert len(_said(res)) == 1 and len(_baks(tmp_path)) == 1


def _watched(monkeypatch, out: Path) -> list[str]:
    """At every write of a board file, and when the record is due, what is on disk must be
    what the record says: a write that went round it is found by the next one."""
    seen: list[str] = []
    note, settle = board_record._note, project_builder.settle_and_record

    def check(where):
        rec = board_record.read_record(out / "p.kicad_pcb")
        for name in _FILES:
            if (out / name).is_file():
                assert board_record.sha256(out / name) in board_record.pending_hashes(
                    rec, name), (where, name)
        seen.append(where)

    def noted(path, data):
        if Path(path).parent == out and Path(path).name in _FILES:
            check(Path(path).name)
        note(path, data)

    def settled(*a, **k):
        check("settle")
        return settle(*a, **k)
    monkeypatch.setattr(board_record, "_note", noted)
    monkeypatch.setattr(project_builder, "settle_and_record", settled)
    return seen


def test_every_write_of_a_build_with_the_loop_on_is_noted(tmp_path, moved, monkeypatch):
    seen = _watched(monkeypatch, tmp_path)
    _build(tmp_path, _bridge(), silk_ladder=True, **_LOOP)
    assert moved == ["R1"] and seen[-1] == "settle" and seen.count("p.kicad_pcb") >= 3


@pytest.mark.krt
def test_every_write_is_noted_with_the_real_router(tmp_path, monkeypatch):
    require_krt()
    seen = _watched(monkeypatch, tmp_path)
    res = _build(tmp_path, _bridge(), **_LOOP)
    assert res["layout_recipes"]["route_feedback"]["accepted"]
    assert seen[-1] == "settle"


# --- the project file of a hierarchy ------------------------------------------------------

_SHEETS = {"schematic": True}
_CAPTIONS = (project_builder, "settle_captions")       # after the sheets, before the board


def _two_sheets(x: float = 130) -> dict:
    spec = copy.deepcopy(_spec(x=x))
    spec["parts"] += [{"ref": r, "value": "1k", "footprint": "0402", "symbol": "Device:R",
                       "pcb_at_mm": [px, 70]} for r, px in (("R1", 104), ("R2", 108))]
    spec["nets"] += [{"name": "C", "nodes": [["R1", "1"], ["J1", "3"]]},
                     {"name": "D", "nodes": [["R1", "2"], ["R2", "1"], ["J2", "3"]]},
                     {"name": "E", "nodes": [["R2", "2"], ["J2", "4"]]}]
    for p in spec["parts"]:
        p["sheet"] = "one" if p["ref"] in ("J1", "R1") else "two"
    return spec


@pytest.mark.parametrize("mode", ["backup", "refuse"])
def test_a_hierarchy_stopped_before_its_board_is_not_an_edit(tmp_path, mode):
    _build(tmp_path, _two_sheets(125), **_SHEETS)
    was = (tmp_path / "p.kicad_pro").read_bytes()
    _stop_at(_CAPTIONS, tmp_path, _two_sheets(), **_SHEETS)
    assert (tmp_path / "p.kicad_pro").read_bytes() != was     # the sheets came with one
    res = _build(tmp_path, _two_sheets(120), on_board_edited=mode, **_SHEETS)
    assert not _said(res) and "board_preserved" not in res and not _baks(tmp_path)


@pytest.mark.parametrize("when", ["before", "after"])
def test_an_edit_around_that_stop_is_kept(tmp_path, when):
    _build(tmp_path, _two_sheets(125), **_SHEETS)
    edited = _edit(tmp_path / "p.kicad_pro") if when == "before" else None
    _stop_at(_CAPTIONS, tmp_path, _two_sheets(), **_SHEETS)
    edited = edited or _edit(tmp_path / "p.kicad_pro")
    res = _build(tmp_path, _two_sheets(120), **_SHEETS)
    (kept,) = res["board_preserved"]
    assert Path(kept["backup"]).read_bytes() == edited
    assert len(_said(res)) == 1 and len(_baks(tmp_path)) == 1
