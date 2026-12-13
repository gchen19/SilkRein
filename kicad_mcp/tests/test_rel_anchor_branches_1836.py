"""Direct tests for the branches of ``_apply_relative_anchors`` the SR-1836 byte corpus cannot reach.

The corpus (``scratchpad/corpus_1836.json``: 102 board builds, 267 calls) executes 183 of the
function's 192 statements. These pin the rest on hand-checkable inputs, and they run on the
function BEFORE its extraction into stages as well as after — the corpus guards the paths it
reaches, these guard the ones it does not: a companion that must be skipped, the pin-less
anchor that lands on the IC's pad centroid, a pad-less anchor IC, the SR-890 bridge decline, and
the ``_record`` bookkeeping (frozen pairs and distance targets) seen through the return value.

Mutation check on the original (each statement replaced by ``pass``): the two skip
``continue``s and the pad-less ``continue`` are killed. The decline's anchor rebind
(``a = replace(a, pin2=None, face_pad2=None)``) is an EQUIVALENT mutant today — the next
statement's ``pad2_pos = None`` alone routes the anchor to the single-pin path, and nothing
later in the iteration reads the rebound anchor's second pin — so no test can see it; the
extraction keeps it verbatim anyway.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig, _RelAnchor
from kicad_mcp.authoring.pcb.placer_rel_anchor import _apply_relative_anchors
from kicad_mcp.authoring.pcb_writer import parse_spec

FIXTURE = (Path(__file__).parent / "datasets/hand_authored_references"
           / "bq25622_charger/spec.json")


@pytest.fixture(scope="module")
def board():
    spec = json.loads(FIXTURE.read_text())
    spec["board"] = {"layers": 4, "fab_profile": "jlcpcb_4layer"}
    circ = parse_spec(spec)
    by = {p.ref: p for p in circ.parts}
    half = {p.ref: geom.courtyard_half_extents(p) for p in circ.parts}
    return by, half


def _anchor(**kw):
    base = {"ref": "C1", "ic_ref": "U1", "pin": "18", "offset": (3.0, 0.0),
            "max_dist_mm": None, "side": "near", "lock": False}
    base.update(kw)
    return _RelAnchor(**base)


@pytest.mark.parametrize("why, anchor, positions", [
    ("unknown anchor part", {"ic_ref": "U99"}, {"U1": (10.0, 10.0)}),
    ("anchor part not placed yet", {}, {}),
    ("unknown companion", {"ref": "C999"}, {"U1": (10.0, 10.0)}),
])
def test_a_companion_it_cannot_place_is_skipped_untouched(board, why, anchor, positions):
    by, half = board
    before = dict(positions)
    moved, frozen, targets, notes = _apply_relative_anchors(
        [_anchor(lock=True, max_dist_mm=2.0, **anchor)], by, positions,
        {"U1": 0.0, "C1": 0.0}, half, BoardPlacerConfig())
    assert (moved, frozen, targets, notes) == ([], frozenset(), {}, []), why
    assert positions == before, why


@pytest.mark.parametrize("ic_rot", [0.0, 90.0])
def test_a_pin_less_anchor_lands_on_the_pad_centroid_plus_the_rotated_offset(board, ic_rot):
    by, half = board
    positions = {"U1": (10.0, 10.0)}
    _apply_relative_anchors([_anchor(pin=None)], by, positions, {"U1": ic_rot, "C1": 0.0},
                            half, BoardPlacerConfig())
    pads = geom.pad_world_positions(by["U1"], at=(10.0, 10.0), rot_deg=ic_rot)
    cx = sum(x for x, _ in pads.values()) / len(pads)
    cy = sum(y for _, y in pads.values()) / len(pads)
    r = math.radians(-ic_rot)
    assert positions["C1"] == pytest.approx((cx + 3.0 * math.cos(r), cy + 3.0 * math.sin(r)),
                                            abs=1e-6)


def test_record_freezes_a_locked_pair_and_keeps_a_distance_target(board):
    by, half = board
    moved, frozen, targets, _ = _apply_relative_anchors(
        [_anchor(lock=True, max_dist_mm=2.5)], by, {"U1": (10.0, 10.0)},
        {"U1": 0.0, "C1": 0.0}, half, BoardPlacerConfig())
    assert moved == ["C1"]
    assert frozen == frozenset({"C1", "U1"})
    assert targets == {"C1": ("U1", "18", 2.5)}


def test_record_an_unlocked_anchor_without_a_budget_or_pin_leaves_no_trace(board):
    by, half = board
    moved, frozen, targets, _ = _apply_relative_anchors(
        [_anchor(pin=None, max_dist_mm=2.5)], by, {"U1": (10.0, 10.0)},
        {"U1": 0.0, "C1": 0.0}, half, BoardPlacerConfig())
    assert moved == ["C1"]
    assert frozen == frozenset() and targets == {}       # no pin ⇒ no scorer target


def test_an_ic_with_no_pads_leaves_a_pin_less_companion_unplaced(board, monkeypatch):
    by, half = board
    real = geom.pad_world_positions
    monkeypatch.setattr(geom, "pad_world_positions",
                        lambda part, **kw: {} if part.ref == "U1" else real(part, **kw))
    positions = {"U1": (10.0, 10.0)}
    moved, frozen, targets, notes = _apply_relative_anchors(
        [_anchor(pin=None, lock=True, max_dist_mm=2.0)], by, positions,
        {"U1": 0.0, "C1": 0.0}, half, BoardPlacerConfig())
    assert (moved, frozen, targets, notes) == ([], frozenset(), {}, [])
    assert positions == {"U1": (10.0, 10.0)}


def _bridge(pin2):
    return _anchor(offset=None, face_pad="1", pin2=pin2, face_pad2="2")


def _place_one(board, anchor):
    by, half = board
    positions = {"U1": (10.0, 10.0)}
    rotations = {"U1": 0.0, "C1": 0.0}
    *_, notes = _apply_relative_anchors([anchor], by, positions, rotations, half,
                                        BoardPlacerConfig())
    return positions["C1"], rotations["C1"], notes


def test_an_infeasible_bridge_is_declined_and_falls_back_to_the_single_pin_pose(board):
    # pins 18/15 sit on adjacent sides of the QFN: the midpoint is inside the courtyard,
    # so the bridged pose would stand off both pins (SR-890) — decline, and say so
    pos, rot, notes = _place_one(board, _bridge("15"))
    assert len(notes) == 1 and notes[0].startswith("DECLINED between_pins for C1 on U1 pins 18/15")
    single = _place_one(board, _anchor(offset=None, face_pad="1"))
    assert (pos, rot) == single[:2] and single[2] == []


def test_a_straddling_bridge_is_taken_without_a_note(board):
    pos, _, notes = _place_one(board, _bridge("17"))          # pins 0.5 mm apart
    assert notes == []
    assert pos != _place_one(board, _anchor(offset=None, face_pad="1"))[0]
