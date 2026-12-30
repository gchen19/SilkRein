"""#953 — the placement-feedback loop's DRC guard runs, under the board's own rules, and a
move it did not check is not taken.

The loop checks each move on a copy of the board in a work folder. The copy had no
``.kicad_pro`` and was named as its own source of rules, so DRC refused it (SR-2410), the guard
switched itself off, and every move that pleased the router was kept.

The router is a stand-in here (one boxed net, then none), KiCad's DRC is the real one; the last
test asks the real router.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from silkrein.core.authoring.board_record import sha256
from silkrein.core.cli import KiCadCli
from silkrein.layout.authoring.pcb import route_feedback as rf
from silkrein.layout.authoring.pcb_writer import parse_spec

from kicad_mcp.authoring import build_project
from tests.conftest import require_krt

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")


def _spec(r1=(20.0, 15.0), others=()) -> dict:
    """R1 with room round it, a far J1, and whatever ``others`` puts near R1."""
    at = {"J1": (6.0, 15.0), "R1": r1, **dict(others)}
    nets = {"SIG": ["J1.1", "R1.1"], "GND": ["J1.2", "R1.2"]}
    nets |= {f"N{r}": [f"{r}.1", f"{r}.2"] for r, _ in others}
    return {"board": {"layers": 2, "size_mm": [30, 30]},
            "parts": [{"ref": r, "value": "V", "footprint": "0402", "pcb_at_mm": list(xy)}
                      for r, xy in at.items()],
            "nets": [{"name": n, "nodes": [p.split(".") for p in pads]}
                     for n, pads in nets.items()]}


def _board(folder: Path, spec: dict):
    res = build_project(spec, folder, project_name="b", place_board=False, schematic=False)
    return Path(res["files"]["pcb"]), parse_spec(spec, strict=True)


@pytest.fixture
def router(monkeypatch):
    """SIG is boxed in on the input and free after any move; R1 is the part to move."""
    asked = []

    def census(*_a, **_k):
        asked.append(1)
        boxed = int(len(asked) == 1)
        return {"ok": True, "placement_bound": ["SIG"] * boxed,
                "summary": {"placement_bound_nets": boxed, "pads_total": 2,
                            "pads_connected": 2 - boxed},
                "failed": [{"net": "SIG", "failed_pads": [{"component": "R1"}],
                            "blockers": []}] * boxed}
    monkeypatch.setattr(rf.KiCadRoutingToolsBackend, "available", lambda _self: (True, None))
    monkeypatch.setattr(rf, "diagnose_routability", census)
    return asked


def _only_move(monkeypatch, *to) -> None:
    """The loop's candidates, whatever its own overlap test would say of them."""
    monkeypatch.setattr(rf, "_candidate_moves", lambda ref, *_a: list(to) if ref == "R1" else [])
    monkeypatch.setattr(rf, "_introduces_overlap", lambda *_a: False)


@needs_cli
def test_the_probe_copy_is_checked_under_the_boards_own_rules(tmp_path, router, monkeypatch):
    pcb, circuit = _board(tmp_path / "p", _spec())
    seen, real = [], KiCadCli.drc

    def drc(self, board, **kw):
        res = real(self, board, **kw)
        seen.append((Path(board).name, res.design_rules["builtin_rules"]))
        return res
    monkeypatch.setattr(KiCadCli, "drc", drc)
    before = {f.name: sha256(f) for f in pcb.parent.iterdir()}
    work = tmp_path / "work"
    work.mkdir()
    res = rf.refine_pcb_by_routability(pcb, circuit, max_iters=4, work_dir=work)
    assert seen == [("iter0.kicad_pcb", False), ("iter1.kicad_pcb", False)]
    assert res.accepted and res.reason is None and res.stopped_because == "converged"
    assert {n: sha256(pcb.parent / n) for n in before} == before        # the input is untouched
    assert not list(work.glob("*.kicad_pro"))        # what the router's probe reads is as before


@needs_cli
def test_a_move_that_adds_a_drc_error_is_rejected(tmp_path, router, monkeypatch):
    """The router likes both places; at the first one R1 lies on C1."""
    pcb, circuit = _board(tmp_path / "p", _spec(others=[("C1", (24.0, 15.0))]))
    _only_move(monkeypatch, (24.0, 15.3))
    res = rf.refine_pcb_by_routability(pcb, circuit, max_iters=4, steps_mm=(1.0,))
    assert not res.accepted and res.moves == [] and res.drc_rejected == 1
    assert res.drc_unchecked == 0 and res.reason is None and res.out_pcb is None

    router.clear()
    _only_move(monkeypatch, (24.0, 15.3), (20.0, 18.0))
    res = rf.refine_pcb_by_routability(pcb, circuit, max_iters=4, steps_mm=(1.0,))
    assert res.drc_rejected == 1 and [m["to"] for m in res.moves] == [[20.0, 18.0]]


@needs_cli
def test_an_error_traded_for_another_is_an_added_error(tmp_path, router, monkeypatch):
    """R1 lies on C1 and the move lays it on C2 in the same way: as many errors as before."""
    pcb, circuit = _board(tmp_path / "p", _spec(
        r1=(20.0, 15.3), others=[("C1", (20.0, 15.0)), ("C2", (24.0, 15.0))]))
    _only_move(monkeypatch, (24.0, 15.3))
    res = rf.refine_pcb_by_routability(pcb, circuit, max_iters=4, steps_mm=(1.0,))
    assert not res.accepted and res.drc_rejected == 1


@needs_cli
@pytest.mark.parametrize("boxed", [True, False])
def test_a_board_without_a_project_takes_no_move_and_says_why(tmp_path, router, boxed):
    pcb, circuit = _board(tmp_path / "p", _spec())
    pcb.with_suffix(".kicad_pro").unlink()
    if not boxed:
        router.append(1)
    res = rf.refine_pcb_by_routability(pcb, circuit, max_iters=4).to_dict()
    assert not res["accepted"] and res["moves"] == [] and res["out_pcb"] is None
    assert res["stopped_because"] == ("drc_unchecked" if boxed else "converged")
    assert res["reason"].startswith("the DRC guard did not run, so no move was taken")
    assert "no design rules" in res["reason"] and "ensure_project_file" in res["reason"]
    assert res["before"] == res["after"] == [int(boxed), int(boxed)]
    assert len(router) == 1 + (not boxed)              # no probe of a move nobody can check


def test_without_kicad_no_move_is_taken_unless_the_guard_is_off(tmp_path, router, monkeypatch):
    pcb, circuit = _board(tmp_path / "p", _spec())

    def missing(_self, *_a, **_k):
        raise FileNotFoundError("kicad-cli")
    monkeypatch.setattr(KiCadCli, "__init__", missing)
    res = rf.refine_pcb_by_routability(pcb, circuit, max_iters=4)
    assert not res.accepted and res.stopped_because == "drc_unchecked"
    assert res.reason.endswith("no move was taken: kicad-cli")
    router.clear()
    assert rf.refine_pcb_by_routability(pcb, circuit, max_iters=4, drc_guard=False).accepted


@pytest.mark.krt
@needs_cli
def test_with_the_real_router_every_move_taken_was_checked(tmp_path, monkeypatch):
    require_krt()
    from tests.test_route_feedback_dead_probe_1584 import _boxed_spec
    pcb, circuit = _board(tmp_path / "p", _boxed_spec())
    checked, real = [], rf._hard_drc

    def hard(*a):
        checked.append(real(*a))
        return checked[-1]
    monkeypatch.setattr(rf, "_hard_drc", hard)
    res = rf.refine_pcb_by_routability(pcb, circuit, max_iters=16)
    assert res.accepted and res.reason is None and None not in checked
    assert len(checked) == 1 + len(res.moves) + res.drc_rejected
    assert len(checked[-1]) <= len(checked[0])
