"""#1169 — a layout recipe does not put its parts off a board that has room for them.

``use_library_recipes`` froze a buck's inductor 2 mm inside the regulator and its output
capacitors beyond that over the top edge, on every size of board, and the result advised a
larger one. Now the regulator and what the recipe holds to it move onto the board as one
body, and where they do not fit the board is placed without the recipe's seats and says so.
"""
from __future__ import annotations

import json
import math
import shutil
import warnings
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.core.constraints import Constraint, Constraints
from silkrein.core.drc import run_drc
from silkrein.layout.authoring.pcb import footprint_geom as geom
from silkrein.layout.authoring.pcb import recipe_fallback, recipe_group
from silkrein.layout.authoring.pcb.board_placer import BoardPlacerConfig, place_board
from silkrein.layout.authoring.pcb.placement_board import read_placed_board
from silkrein.layout.authoring.recipes.compiler import compile_recipes

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "packages/silkrein-layout/src/silkrein/layout/authoring/recipes/library"
NEAR_MM = 12.0          # 6 with the recipe before, 21 without it


def _buck(size) -> dict:
    """The 17-part LMR33630 buck of #1137 on a board of ``size``."""
    spec = json.loads((REPO / "experiments/mcp_vs_cli_1137/specs/b1_buck.json").read_text())
    if size is not None:
        spec["board"]["size_mm"] = list(size)
        return spec
    del spec["board"]["size_mm"]
    for part in spec["parts"]:          # an edge needs an outline
        if part.pop("edge", None):
            part["role"] = "connector"
    return spec


def _build(spec, tmp_path, **kw):
    res = build_project(spec, tmp_path / "p", project_name="b", schematic=False,
                        place_board=True, **{"use_library_recipes": True, **kw})
    return res, read_placed_board(res["files"]["pcb"])


def _off_board(board, size) -> list[str]:
    return sorted({ref for ref, part in board.parts.items() for pad in part.pads
                   if not (0 <= pad.at[0] <= size[0] and 0 <= pad.at[1] <= size[1])})


def _drc_errors(pcb) -> list[str]:
    got = run_drc(pcb, severity="error", schematic_parity=False, refill_zones=True)
    return [v["type"] for v in got.report["violations"]]


@pytest.mark.parametrize("size", [(45, 30), (60, 45), (80, 60), None])
def test_the_buck_is_on_the_board_and_follows_its_recipe(size, tmp_path):
    res, board = _build(_buck(size), tmp_path)
    placement = res["placement"]
    assert res["ok"] is True and placement["legal"] is True
    assert "recipe_dropped" not in placement
    assert math.dist(board.parts["L1"].at, board.parts["U1"].at) <= NEAR_MM
    if size is not None:
        assert _off_board(board, size) == []
    assert not [w for w in res["warnings"] if "NOT LEGAL" in w or "enlarge" in w]
    if shutil.which("kicad-cli"):
        assert _drc_errors(res["files"]["pcb"]) == []


@pytest.mark.parametrize("size", [(45, 30), (60, 45), None])
def test_the_small_input_capacitor_is_the_one_at_the_pin(size, tmp_path):
    """#1261: the 100 uF one was at VIN and the 220 nF one 8 to 16 mm away. The datasheet
    (SNVSAN3F, 10.1) wants the small one at the pin; ``100uF 35V`` is a value with a rating."""
    res, board = _build(_buck(size), tmp_path)
    vin = next(p.at for p in board.parts["U1"].pads if p.num == "2")
    far = {r: min(math.dist(p.at, vin) for p in board.parts[r].pads if p.net == "VIN")
           for r in ("C1", "C2", "C3")}
    assert far["C3"] < 3.0 and far["C3"] < far["C2"] < far["C1"]
    assert "recipe_dropped" not in res["placement"]


def test_a_recipe_there_is_no_room_for_is_dropped_and_said(tmp_path):
    """42 mm is too narrow for the recipe's parts between the two terminal blocks."""
    res, board = _build(_buck((42, 30)), tmp_path)
    dropped = res["placement"]["recipe_dropped"]
    assert res["ok"] is True and res["placement"]["legal"] is True
    assert "L1" in dropped["refs"] and dropped["why"] == "C1/J1 overlap"
    assert _off_board(board, (42, 30)) == []
    said = [w for w in res["warnings"] if w.startswith("LAYOUT RECIPE DROPPED")]
    assert len(said) == 1 and dropped["why"] in said[0]
    assert not [w for w in res["warnings"] if "enlarge" in w]


def test_exact_anchors_are_not_dropped(tmp_path):
    """``layout_recipes_hard`` asks for the seats as they are: the verdict stands."""
    res, _board = _build(_buck((42, 30)), tmp_path, layout_recipes_hard=True)
    assert "recipe_dropped" not in res["placement"]
    assert res["placement"]["legal"] is False


def _two_bucks(size) -> dict:
    """#1261: the same buck twice on one board: the second has its refs and nets numbered on, but
    for ground, and its regulator is at ``(84, 40)``, where the user put it."""
    spec = json.loads((REPO / "experiments/mcp_vs_cli_1137/specs/b1_buck.json").read_text())
    spec["board"]["size_mm"] = list(size)
    for part in spec["parts"]:
        part.pop("edge", None)
        if part["ref"].startswith("J"):
            part["role"] = "connector"

    def other(ref):
        head = ref.rstrip("0123456789")
        return f"{head}{int(ref[len(head):]) + 20}"
    spec["parts"] += [{**p, "ref": other(p["ref"])} for p in spec["parts"]]
    nets = []
    for net in spec["nets"]:
        twin = [[other(r), pin] for r, pin in net["nodes"]]
        if net["name"] == "GND":
            net["nodes"] += twin
        else:
            nets.append({**net, "name": net["name"] + "_2", "nodes": twin})
    spec["nets"] += nets
    next(p for p in spec["parts"] if p["ref"] == "U21")["pcb_at_mm"] = [84, 40]
    return spec


def test_only_the_regulator_at_the_edge_loses_its_recipe(tmp_path):
    """#1261: U21 was put too near the right edge for the parts its recipe seats there, and it
    may not move. U1 has room, and its recipe was dropped with the other one."""
    size = (90, 60)
    res, board = _build(_two_bucks(size), tmp_path)
    placement = res["placement"]
    assert res["ok"] is True and placement["legal"] is True
    dropped = placement["recipe_dropped"]
    assert (dropped["ics"], dropped["kept"]) == (["U21"], ["U1"])
    assert "L21" in dropped["refs"] and "L1" not in dropped["refs"]
    assert all(int(ref[1:]) > 20 for ref in dropped["refs"])
    assert _off_board(board, size) == []
    assert math.dist(board.parts["L1"].at, board.parts["U1"].at) <= NEAR_MM
    vin = next(p.at for p in board.parts["U1"].pads if p.num == "2")
    assert min(math.dist(p.at, vin) for p in board.parts["C3"].pads if p.net == "VIN") < 3.0
    said = [w for w in res["warnings"] if w.startswith("LAYOUT RECIPE DROPPED")]
    assert len(said) == 1 and "recipe of U21" in said[0] and "round U1 are kept" in said[0]
    if shutil.which("kicad-cli"):
        assert _drc_errors(res["files"]["pcb"]) == []


# --- one body -----------------------------------------------------------------

def _pass(size=(30, 30), locked=(), **at):
    """A cascade pass with a regulator, an inductor and a part that stays."""
    spec = {"parts": [{"ref": "U1", "value": "x", "footprint": "SOIC-8"},
                      {"ref": "L1", "value": "x", "footprint": "1210"},
                      {"ref": "C1", "value": "x", "footprint": "0603"},
                      {"ref": "J9", "value": "x", "footprint": "SOIC-8"}], "nets": []}
    by_ref = {p.ref: p for p in parse_spec(spec).parts}
    return SimpleNamespace(
        by_ref=by_ref, anchored=frozenset(locked), locked_refs=frozenset(locked), connectors=[],
        expl=None if size is None else (0.0, 0.0, *map(float, size)), keepouts=None,
        cfg=BoardPlacerConfig()), at, dict.fromkeys(by_ref, 0.0)


def _rel(*refs):
    return [SimpleNamespace(ref=r, ic_ref="U1") for r in refs]


def _boxes(p, at):
    return {r: geom.courtyard_rect_world(p.by_ref[r], at=xy, rot_deg=0.0) for r, xy in at.items()}


def _fit(p, at, rot, seated=("L1", "C1")):
    before = dict(at)
    moves = recipe_group.fit_groups(p, _rel("L1"), {"U1", "L1"}, set(seated), at, rot)
    return moves, {r: (at[r][0] - before[r][0], at[r][1] - before[r][1]) for r in at}


def test_the_group_moves_as_one_body_by_the_smallest_shift():
    p, at, rot = _pass(U1=(15.0, 5.0), L1=(15.0, -1.0), C1=(21.0, 5.0), J9=(5.0, 25.0))
    top = _boxes(p, at)["L1"][1]
    moves, went = _fit(p, at, rot)
    want = (0.0, pytest.approx(p.cfg.edge_anchor_inset_mm - top))
    assert went == {"U1": want, "L1": want, "C1": want, "J9": (0.0, 0.0)}
    assert moves == {"U1": [0.0, round(went["U1"][1], 3)]}


def test_the_group_goes_round_a_part_the_user_locked():
    p, at, rot = _pass(locked=("J9",), U1=(15.0, 5.0), L1=(15.0, -1.0), C1=(21.0, 5.0),
                       J9=(15.0, 12.0))
    _moves, went = _fit(p, at, rot)
    assert went["U1"] == pytest.approx(went["L1"]) and went["J9"] == (0.0, 0.0)
    assert went["U1"] != (0.0, 0.0)
    boxes = _boxes(p, at)
    assert all(geom.aabb_overlap_area(boxes[r], boxes["J9"]) == 0.0 for r in ("U1", "L1"))
    assert min(boxes["U1"][:2] + boxes["L1"][:2]) >= 0.0
    assert max(boxes["U1"][2:] + boxes["L1"][2:]) <= 30.0


@pytest.mark.parametrize("why, size, locked, l1", [
    ("it is on the board and clear", (30, 30), (), (15.0, 11.0)),
    ("the user placed the regulator", (30, 30), ("U1",), (15.0, -1.0)),
    ("the board is too small for it", (30, 6), (), (15.0, -1.0)),
    ("the board has no outline to be off", None, (), (15.0, -1.0))])
def test_a_group_that_stays(why, size, locked, l1):
    p, at, rot = _pass(size, locked, U1=(15.0, 5.0), L1=l1, C1=(21.0, 5.0), J9=(5.0, 25.0))
    _moves, went = _fit(p, at, rot)
    assert set(went.values()) == {(0.0, 0.0)}, why


def test_a_seated_part_is_kept_clear_when_that_is_asked():
    """C1 is not frozen: the group leaves it on J9, and with ``fit_seated_parts`` it does not,
    but for the gap an unfrozen part has to its chip."""
    at = {"U1": (15.0, 5.0), "L1": (15.0, -1.0), "C1": (21.0, 5.0), "J9": (21.0, 10.0)}
    for clear in (False, True):
        p, pos, rot = _pass(locked=("J9",), **at)
        p.cfg = BoardPlacerConfig(fit_recipe_groups=True, fit_seated_parts=clear)
        _moves, went = _fit(p, pos, rot)
        assert went["U1"] == pytest.approx(went["C1"]) and went["U1"] != (0.0, 0.0)
        boxes = _boxes(p, pos)
        gap = p.cfg.rel_anchor_gap_mm + 1e-6
        x0, y0, x1, y1 = boxes["C1"]
        inner = (x0 + gap, y0 + gap, x1 - gap, y1 - gap)
        assert (geom.aabb_overlap_area(inner, boxes["J9"]) == 0.0) is clear


def test_a_frozen_part_in_its_regulator_steps_straight_out():
    p, at, rot = _pass(U1=(15.0, 15.0), L1=(15.0, 11.5), C1=(15.0, 15.0), J9=(5.0, 25.0))
    recipe_group.clear_of_ic(_rel("L1", "C1"), {"U1", "L1"}, p.by_ref, at, rot)
    boxes = _boxes(p, at)
    assert at["L1"][0] == 15.0 and at["L1"][1] < 11.5
    assert 0.0 < boxes["U1"][1] - boxes["L1"][3] < 0.02
    assert at["C1"] == (15.0, 15.0)          # not frozen: the legalizer's


# --- which board is kept --------------------------------------------------------

def _tries(monkeypatch, *faults, lock=False):
    """``place_with_recipe`` over boards with the given faults; what it did."""
    seat = Constraint(ref="C1", relative_to="U1", relative_pin="1", lock=lock)
    user = Constraint(ref="C2", relative_to="U1", relative_pin="2")
    recipe = Constraints(version=1, path=Path(), fixed={"C1": seat, "C2": Constraint(ref="C2")})
    merged = Constraints(version=1, path=Path(), fixed={"C1": seat, "C2": user})
    calls, left = [], list(faults)

    def place(_circuit, *, config, refine, constraints):
        fit = config and config.fit_recipe_groups
        calls.append(("seated" if fit and config.fit_seated_parts else bool(fit),
                      sorted(constraints.fixed)))
        warnings.warn(f"try {len(calls)}", stacklevel=2)
        return SimpleNamespace(faults=left.pop(0), report={}, positions={})
    monkeypatch.setattr(recipe_fallback, "_faults", lambda got, *_: [
        recipe_fallback.Fault((), text) for text in got.faults])
    with warnings.catch_warnings(record=True) as said:
        warnings.simplefilter("always")
        got = recipe_fallback.place_with_recipe(
            place, SimpleNamespace(placement=None), merged, recipe)
    return calls, got.faults, got.report.get("recipe_dropped"), [str(w.message) for w in said]


AS_IT_IS, AS_A_BODY, WITHOUT = (False, ["C1", "C2"]), (True, ["C1", "C2"]), (False, ["C2"])
ALL_CLEAR = ("seated", ["C1", "C2"])      # the third try: every seated part is kept clear


def test_a_legal_board_is_placed_once(monkeypatch):
    calls, got, dropped, said = _tries(monkeypatch, [])
    assert (calls, got, dropped, said) == ([AS_IT_IS], [], None, ["try 1"])


def test_the_first_legal_board_is_kept(monkeypatch):
    calls, got, dropped, said = _tries(monkeypatch, ["a"], [])
    assert (calls, got, dropped, said) == ([AS_IT_IS, AS_A_BODY], [], None, ["try 2"])
    # the sidecar's own anchor on C2 is the user's: it is not dropped with the recipe's
    calls, got, dropped, said = _tries(monkeypatch, ["a", "b"], ["c"], ["d"], [])
    assert (calls, got, said) == ([AS_IT_IS, AS_A_BODY, ALL_CLEAR, WITHOUT], [], ["try 4"])
    assert dropped == {"refs": ["C1"], "why": "c", "ics": ["U1"], "kept": []}
    # with every seated part clear it is legal: the recipe stays (#1261)
    calls, got, dropped, said = _tries(monkeypatch, ["a"], ["b"], [])
    assert (calls, got, dropped, said) == ([AS_IT_IS, AS_A_BODY, ALL_CLEAR], [], None, ["try 3"])


def test_a_board_that_is_never_legal_keeps_its_recipe(monkeypatch):
    calls, got, dropped, said = _tries(monkeypatch, ["a"], ["b", "c"], ["e", "f"], ["d"])
    assert len(calls) == 4 and (got, dropped, said) == (["a"], None, ["try 1"])


def test_a_hard_anchor_is_never_dropped(monkeypatch):
    calls, got, dropped, _said = _tries(monkeypatch, ["a", "b"], ["c"], ["d", "e"], lock=True)
    assert (calls, got, dropped) == ([AS_IT_IS, AS_A_BODY, ALL_CLEAR], ["c"], None)


# --- #1261: only the regulator at fault loses its recipe --------------------------

def _by_regulator(monkeypatch, judge, ics=("U1", "U2", "U3"), lock=False):
    """``place_with_recipe`` on a board where each of ``ics`` has a recipe that seats one
    capacitor (U1: C1, …). ``judge(seated, fit)`` gives the faults, as texts that name parts."""
    seats = {f"C{ic[1:]}": Constraint(ref=f"C{ic[1:]}", relative_to=ic, relative_pin="1", lock=lock)
             for ic in ics}
    held = Constraints(version=1, path=Path(), fixed=seats)
    calls = []

    def place(_circuit, *, config, refine, constraints):
        fit = bool(config and config.fit_recipe_groups)
        seated = {c.relative_to for c in constraints.fixed.values()}
        calls.append(sorted(seated))
        return SimpleNamespace(faults=judge(seated, fit), report={}, positions={})
    monkeypatch.setattr(recipe_fallback, "_faults", lambda got, *_: [
        recipe_fallback.Fault(tuple(t.split()[0].split("/")), t) for t in got.faults])
    got = recipe_fallback.place_with_recipe(
        place, SimpleNamespace(placement=None), held, held)
    return calls, got.faults, got.report.get("recipe_dropped")


def test_only_the_recipe_at_fault_is_dropped(monkeypatch):
    calls, faults, dropped = _by_regulator(
        monkeypatch, lambda on, _fit: ["C2/J1 overlap"] if "U2" in on else [])
    assert faults == []
    assert dropped == {"refs": ["C2"], "why": "C2/J1 overlap", "ics": ["U2"], "kept": ["U1", "U3"]}
    assert calls == [["U1", "U2", "U3"]] * 3 + [["U1", "U3"]]      # the one named goes first


def test_two_at_fault_are_dropped_and_the_third_stays(monkeypatch):
    def judge(on, _fit):
        return [f"C{ic[1]} is off the board" for ic in ("U1", "U3") if ic in on]
    _calls, faults, dropped = _by_regulator(monkeypatch, judge)
    assert faults == [] and (dropped["ics"], dropped["kept"]) == (["U1", "U3"], ["U2"])


def test_one_that_was_dropped_for_nothing_gets_its_recipe_back(monkeypatch):
    """The faults name U1's part and the recipe of U3 is what pushes it: U1 is back at the end."""
    _calls, faults, dropped = _by_regulator(
        monkeypatch, lambda on, _fit: (["C1/J1 overlap"] if {"U1", "U3"} <= on else
                                       ["C3/J1 overlap"] if "U3" in on else []))
    assert faults == [] and (dropped["ics"], dropped["kept"]) == (["U3"], ["U1", "U2"])


def test_the_others_are_moved_as_a_body_where_they_have_to_be(monkeypatch):
    def judge(on, fit):
        return ["C2/J1 overlap"] if "U2" in on else ([] if fit else ["C1 is off the board"])
    _calls, faults, dropped = _by_regulator(monkeypatch, judge)
    assert faults == [] and dropped["ics"] == ["U2"]


@pytest.mark.parametrize("n", [1, 2, 3, 5])
def test_the_number_of_tries_is_bounded(monkeypatch, n):
    """Four for each regulator, whatever the faults say."""
    ics = tuple(f"U{i}" for i in range(1, n + 1))
    most = 0
    for legal in ([], [set()], *([{ic}] for ic in ics)):
        calls, _faults, _dropped = _by_regulator(
            monkeypatch, lambda on, _fit, ok=legal: [] if on in ok else ["C1/J1 overlap"], ics)
        most = max(most, len(calls))
    assert most <= recipe_fallback.TRIES_PER_REGULATOR * n
    assert n > 1 or most == recipe_fallback.TRIES_PER_REGULATOR


def test_a_board_no_subset_makes_legal_keeps_every_recipe(monkeypatch):
    _calls, faults, dropped = _by_regulator(monkeypatch, lambda *_: ["C1/J1 overlap"])
    assert faults == ["C1/J1 overlap"] and dropped is None


def test_hard_anchors_of_several_regulators_are_never_dropped(monkeypatch):
    calls, _faults, dropped = _by_regulator(
        monkeypatch, lambda on, _fit: ["C2/J1 overlap"] if "U2" in on else [], lock=True)
    assert calls == [["U1", "U2", "U3"]] * 3 and dropped is None


def test_the_warning_names_who_lost_its_recipe_and_who_kept_it():
    said = recipe_fallback.dropped_warnings({"recipe_dropped": {
        "refs": ["C2"], "why": "C2/J1 overlap", "ics": ["U2"], "kept": ["U1", "U3"]}})
    assert len(said) == 1 and said[0].startswith("LAYOUT RECIPE DROPPED")
    assert "U2" in said[0] and "U1, U3" in said[0] and "C2/J1 overlap" in said[0]


def test_a_build_whose_recipe_fits_gives_the_placers_own_board():
    """The LMR33630 reference board is legal with its recipe: nothing is tried again."""
    corpus = Path(__file__).parent / "datasets/hand_authored_references/lmr33630/spec.json"
    circuit = parse_spec(json.loads(corpus.read_text()))
    seats = compile_recipes(circuit, [json.loads((LIB / "lmr33630.json").read_text())]).constraints
    plain = place_board(circuit, constraints=seats)
    got = recipe_fallback.place_with_recipe(place_board, circuit, seats, seats)
    assert not {"recipe_dropped", "recipe_groups"} & got.report.keys()
    assert (got.positions, got.rotations) == (plain.positions, plain.rotations)


def test_a_part_past_an_outline_nobody_asked_for_is_no_fault(tmp_path):
    """Without a board size the outline is drawn round the parts at the end. The TPS546C23
    board, whose capacitors move after the placer's own outline is set, lost its recipe."""
    corpus = Path(__file__).parent / "datasets/hand_authored_references/tps546c23/spec.json"
    recipe = json.loads((LIB / "tps546c23.json").read_text())
    res = build_project(json.loads(corpus.read_text()), tmp_path / "p", project_name="b",
                        schematic=False, place_board=True, layout_recipes=[recipe],
                        refine_seed=0, cluster_output_caps=True)
    # #1261: nor is the board called illegal for it
    placement = res["placement"]
    assert placement["legal"] is True and placement["off_board_parts"] == 0
    assert placement["board_score"]["violations"]["off_board_parts"] == []
    assert not [w for w in res["warnings"] if "NOT LEGAL" in w]
    assert not {"recipe_dropped", "recipe_groups"} & res["placement"].keys()
