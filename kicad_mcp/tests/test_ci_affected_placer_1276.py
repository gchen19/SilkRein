"""#1276 — a change to the board placer selects the tests that have a board placed.

They build through ``build_project`` and import no placer module. #1273 changed
``default_placer.py`` to mend ``test_old_reference_text_1248.py``, and its CI was green
without running that file.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from tests.util.product_tree import product_files

_REPO = Path(__file__).resolve().parents[2]
_MISSED = "tests/test_old_reference_text_1248.py"


@pytest.fixture
def sel():
    path = _REPO / ".github" / "ci_affected.py"
    spec = importlib.util.spec_from_file_location("_ci_affected_under_test_1276", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _path(below_root: str) -> str:
    return product_files()[below_root].resolve().relative_to(_REPO).as_posix()


def _select(sel, monkeypatch, *changed: str) -> set[str]:
    monkeypatch.setattr(sel, "changed_files", lambda _base, _head: list(changed))
    out: list[str] = []
    monkeypatch.setattr(sel.sys, "stdout", type("W", (), {"write": out.append})())
    monkeypatch.setattr(sel.sys, "argv", ["ci_affected.py", "BASE", "HEAD"])
    assert sel.main() == 0
    return set("".join(out).split())


@pytest.mark.parametrize("name", ["default_placer.py", "floorplan/solve.py"])
def test_a_placer_change_selects_the_test_it_missed(sel, monkeypatch, name):
    changed = _path(f"authoring/pcb/{name}")
    got = _select(sel, monkeypatch, changed)
    assert got != {"FULL"}
    assert _MISSED in got
    # and it is this pass that does it, not an import that crept in
    monkeypatch.setattr(sel, "placer_core", lambda _files: set())
    without = _select(sel, monkeypatch, changed)
    assert without < got and _MISSED not in without


def test_the_placer_is_what_its_entry_reaches_beside_it(sel):
    below = ("default_placer", "floorplan/cost", "floorplan/mounting", "placer_cascade",
             "placer_legalize", "outline_fit", "recipe_fallback", "board_emit")
    core = sel.placer_core([_path("authoring/pcb/default_placer.py")])
    assert {_path(f"authoring/pcb/{name}.py") for name in below} <= core
    assert all("/authoring/pcb/" in f and f.startswith("packages/silkrein-layout/") for f in core)
    # a module of that directory that moves no part, and the spec parser of another package
    for other in ("authoring/pcb/schematic_parity_sync.py", "authoring/pcb/spec_parse.py"):
        assert _path(other) not in core


def test_a_change_elsewhere_builds_no_graph_and_selects_no_more(sel, monkeypatch):
    monkeypatch.setattr(sel._product_tree(), "merged", lambda *_a, **_k: pytest.fail("read"))
    assert sel.placer_core(["README.md", _path("authoring/board_spec.py"),
                            "kicad_mcp/tests/test_old_reference_text_1248.py"]) == set()
    assert _MISSED not in _select(sel, monkeypatch, "README.md")


@pytest.mark.parametrize(("text", "builds"), [
    ("build_project(spec, out, schematic=False, place_board=True)", True),
    ("KW = dict(schematic = False,\n          place_board = True)", True),
    ('opts = {"schematic": False, "place_board": True}', True),
    ("plan_board(spec, 'x.kicad_pcb', place_board=True)", True),
    ("plan_placement(spec, out)", True),
    ("place_default(circuit)", True),
    # parts without a position are placed unasked
    ("build_project(spec, out, schematic=False)", True),
    # nothing is placed
    ('part = {"pcb_at_mm": [5, 5]}\nbuild_project(spec, out, schematic=False)', False),
    ('part = {"at_mm": [5, 5]}\nbuild_pcb(spec, out, place_board=False)', False),
    # the schematic is drawn too
    ("build_project(spec, out, place_board=True)", False),
    ("build_project(spec, out, schematic=True, place_board=True)", False),
])
def test_what_counts_as_a_placed_board(sel, text, builds):
    assert sel.places_a_board(text) is builds
