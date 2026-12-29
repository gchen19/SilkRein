"""#120 — no copper nearer a requested outline than the board's copper-to-edge rule.

The fixture is the issue's: a SOIC-8 with a 0603 anchored hard to one of its pins
(``max_dist_mm`` 2.0) and three loose 0603s on a 40 x 30 mm board. With U1 packed
against the outline the companion was seated past the edge (its pad at y = -0.6 on
pin 8) and stayed there, listed in ``off_board_parts``; and a refined board left R1's
courtyard inside the outline with its pad 0.475 mm from it, where KiCad asks for 0.5.
KiCad reported it on 26 of the 48 rows (no enclosure / low parts / tall U1, refined or not,
eight pins).
"""
from __future__ import annotations

import json
import math
import shutil
from pathlib import Path

import pytest
from silkrein.authoring.project_file import ensure_project_file
from silkrein.core.constraints import Constraint, Constraints
from silkrein.core.drc import run_drc
from silkrein.layout.authoring.pcb import placer_cascade
from silkrein.layout.authoring.pcb import placer_edge_guard as peg

from kicad_mcp.authoring.board_spec_fabs import FAB_PROFILES
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig, place_board
from kicad_mcp.authoring.pcb.emit_geom import _rotate2
from kicad_mcp.authoring.pcb.footprint_registry import catalog_entry
from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
from tests.test_backside_scoring_3513 import _ENCLOSURE, LIB, _emit, _spec
from tests.test_enclosure_side_first_3519 import TALL_U1

RULE_MM = 0.5       # KiCad's own default; no project this repo writes states another
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
ROWS = [(tall, refine, pin) for tall in (False, True) for refine in (False, True)
        for pin in ("1", "4", "5", "8")]


@pytest.fixture(autouse=True)
def _own_library(monkeypatch):
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(LIB))


def _circuit(**board):
    spec = _spec("SOT-23-6", 6)
    spec["board"].update(board)
    return parse_spec(spec, strict=False)


def _cons(**fixed) -> Constraints:
    return Constraints(version=1, path=Path("x"), fixed={
        ref: Constraint(ref=ref, **kw) for ref, kw in fixed.items()})


def _near(pin: str) -> dict:
    return {"relative_to": "U1", "relative_pin": pin, "side": "near", "max_dist_mm": 2.0,
            "orient": True, "face_pad": "1"}


def _place(circuit, constraints, *, tall=False, refine=False):
    return place_board(circuit, constraints=constraints, config=BoardPlacerConfig(refine=refine),
                       **({"enclosure": _ENCLOSURE, "part_heights": TALL_U1} if tall else {}))


def _edge_gap(placed, outline=(0.0, 0.0, 40.0, 30.0)) -> dict[str, float]:
    """``{ref: mm}`` from the part's nearest pad to the outline's box, not read with the
    guard's own code."""
    out = {}
    for part in placed.parts:
        x, y = part.pcb_at_mm
        for _num, (px, py), (w, h) in catalog_entry(part)["pads"]:
            for sx in (-0.5, 0.5):
                for sy in (-0.5, 0.5):
                    dx, dy = _rotate2(px + sx * w, py + sy * h, part.pcb_rotation_deg or 0.0)
                    gap = min(x + dx - outline[0], y + dy - outline[1],
                              outline[2] - x - dx, outline[3] - y - dy)
                    out[part.ref] = min(out.get(part.ref, math.inf), gap)
    return out


def _unguarded(monkeypatch):
    monkeypatch.setattr(placer_cascade, "clear_the_edge", lambda p: None)


# ---- the issue's board -------------------------------------------------------------

@pytest.mark.parametrize(("tall", "refine", "pin"), ROWS)
def test_no_pad_is_nearer_the_edge_than_the_rule(tall, refine, pin):
    circuit = _circuit()
    got = _place(circuit, _cons(C1=_near(pin)), tall=tall, refine=refine)
    gaps = _edge_gap(got.apply_to(circuit))
    assert min(gaps.values()) >= RULE_MM - 1e-4, gaps
    assert got.score.off_board_parts == []
    # the companion is still where its anchor wants it
    assert got.score.constraint_violations == [] and got.score.courtyard_overlaps == []
    assert got.report.get("edge_clearance", {"unresolved": []})["unresolved"] == []


@needs_cli
@pytest.mark.parametrize(("tall", "refine", "pin"), [
    (False, False, "8"), (False, True, "5"), (True, False, "4"), (True, True, "5")])
def test_kicad_reports_no_copper_at_the_edge(tall, refine, pin, tmp_path, monkeypatch):
    def edge_errors(name):
        out = tmp_path / name
        out.mkdir()
        circuit = _circuit()
        pcb, _placed = _emit(_place(circuit, _cons(C1=_near(pin)), tall=tall, refine=refine),
                             circuit, out)
        pcb.with_suffix(".kicad_pro").unlink()      # the fab's rules, not the plain ones
        assert ensure_project_file(pcb, fab_profile="jlcpcb_2layer")["source"] == "fab_profile"
        report = run_drc(pcb, schematic_parity=False).report
        return [v for v in report["violations"] if v["type"] == "copper_edge_clearance"]
    assert edge_errors("guarded") == []
    _unguarded(monkeypatch)
    assert edge_errors("bare") != []        # the row is one that failed


def test_the_whole_layout_moves_together_when_nothing_is_pinned(monkeypatch):
    circuit, cons = _circuit(), _cons(C1=_near("8"))
    got = _place(circuit, cons)
    _unguarded(monkeypatch)
    bare = _place(circuit, cons)
    assert min(_edge_gap(bare.apply_to(circuit)).values()) < 0       # C1 was off the board
    moves = {(round(got.positions[r][0] - bare.positions[r][0], 6),
              round(got.positions[r][1] - bare.positions[r][1], 6)) for r in got.positions}
    assert len(moves) == 1
    assert got.score.hpwl == pytest.approx(bare.score.hpwl)
    assert got.report["edge_clearance"]["cleared"] == ["C1"]


# ---- what is left alone ------------------------------------------------------------

def test_a_board_with_nothing_at_the_edge_does_not_move(monkeypatch):
    circuit, cons = _circuit(), _cons(C1=_near("4"))
    got = _place(circuit, cons)
    assert "edge_clearance" not in got.report
    _unguarded(monkeypatch)
    bare = _place(circuit, cons)
    assert got.positions == bare.positions and got.outline_bbox == bare.outline_bbox


def test_a_fitted_outline_is_not_guarded(monkeypatch):
    spec = _spec("SOT-23-6", 6)
    del spec["board"]
    circuit = parse_spec(spec, strict=False)
    got = place_board(circuit)
    assert "edge_clearance" not in got.report
    _unguarded(monkeypatch)
    assert got.positions == place_board(circuit).positions


def test_a_locked_part_stays_and_is_named():
    circuit = _circuit()
    got = _place(circuit, _cons(R1={"x_mm": 20.0, "y_mm": 0.6, "rotation_deg": 0.0}))
    assert got.positions["R1"] == (20.0, 0.6)
    rows = got.report["edge_clearance"]["unresolved"]
    assert [(r["ref"], r["why"]) for r in rows] == [("R1", "locked")]
    assert 0 < rows[0]["copper_to_edge_mm"] < RULE_MM
    warning, = peg.edge_warnings(got.report)
    assert "R1 (copper" in warning and "locked in place" in warning


def test_a_companion_of_a_locked_ic_moves_without_it():
    """U1 held at the top edge: only C1 may move, and only as far as its anchor allows."""
    circuit = _circuit()
    got = _place(circuit, _cons(U1={"x_mm": 20.0, "y_mm": 3.3, "rotation_deg": 0.0},
                                C1={**_near("8"), "max_dist_mm": 4.0}))
    assert got.positions["U1"] == (20.0, 3.3)
    assert min(_edge_gap(got.apply_to(circuit)).values()) >= RULE_MM - 1e-4
    assert got.score.constraint_violations == [] and got.score.courtyard_overlaps == []


def test_a_board_with_no_room_says_which_part_it_left(tmp_path):
    """A SOIC-8 is wider than 5 mm: the build says so, part by part."""
    circuit = _circuit(size_mm=[5.0, 5.0])
    result = build_pcb(circuit, tmp_path / "b.kicad_pcb", place_board=True)
    left = [r["ref"] for r in result["placement"]["edge_clearance"]["unresolved"]]
    assert left
    said = [w for w in result["warnings"] if w.startswith("copper to board edge: UNRESOLVED")]
    assert len(said) == 1 and all(ref in said[0] for ref in left)


# ---- an outline that is not a rectangle ---------------------------------------------

def test_a_notch_and_a_cutout_are_edges_too():
    """The guard's measure on a pad beside a notch, over it, and beside a cutout."""
    notch = [[0, 0], [15, 0], [15, 10], [25, 10], [25, 0], [40, 0], [40, 30], [0, 30]]
    circuit = _circuit(outline_polygon=notch, cutouts=[
        {"name": "slot", "polygon": [[5, 20], [15, 20], [15, 25], [5, 25]]}])
    p = placer_cascade._CascadePass(circuit, BoardPlacerConfig(), None, None, None, None, 1.6)
    p.setup()
    p.positions = {q.ref: (32.0, 3.0 + 4.0 * i) for i, q in enumerate(p.parts)}
    p.outline = p.expl
    half = max(abs(px) + w / 2 for _n, (px, _py), (w, _h)
               in catalog_entry(p.by_ref["R1"])["pads"])
    guard = peg._EdgeGuard(p)
    for at, gap in (((25.0 + half + 0.3, 5.0), 0.3), ((15.0 + half + 0.2, 22.0), 0.2)):
        p.positions["R1"] = at
        assert guard.gap("R1") == pytest.approx(gap, abs=1e-6)
    for at in ((20.0, 5.0), (10.0, 22.0)):
        p.positions["R1"] = at
        assert guard.gap("R1") < 0


@pytest.mark.parametrize("profile", sorted(FAB_PROFILES))
def test_the_rule_is_the_one_kicad_holds_our_projects_to(profile, tmp_path):
    """A project that starts to state its own edge rule needs the guard to read it."""
    from silkrein.route.rule_view import _RULES
    pcb = tmp_path / "b.kicad_pcb"
    build_pcb(_circuit(layers=min(FAB_PROFILES[profile].supported_layers)), pcb, emit_project=False)
    project = ensure_project_file(pcb, fab_profile=profile)
    assert project["ok"], project
    rules = json.loads(Path(project["project"]).read_text())["board"]["design_settings"]["rules"]
    assert rules.get("min_copper_edge_clearance", _RULES["min_copper_edge_clearance"]) \
        == peg.RULE_MM
