"""SR-1995 — an overlap between parts the placer may MOVE says what KiCad makes of it.

``placement.courtyard_overlaps`` (and so ``placement.legal``) is judged on the
placer's SPACING envelope — pads + drawn courtyard, grown 0.25 mm a side —
which is stricter than KiCad's ``courtyards_overlap``. SR-1968 split exactly
that for LOCKED pairs and labelled each note; a movable pair still came back
as one unlabelled count, so a caller could not tell "KiCad will flag this"
from "the margins touch".

The verdict is unchanged — every envelope overlap between movable parts still
counts and still makes ``legal`` false. What is new is the label on each
note, the split, and the sentence in the warning.

SR-2828: the stock 0603's envelope was its drawn courtyard + 0.275 mm a side
(the clearance counted twice); it is now the drawn courtyard itself, so a pair
of stock 0603s has no margin left to overlap — the five ``spacing_only`` pairs
this board had are gone, and KiCad agrees with every remaining note. The
margin verdict is exercised on a footprint whose drawn courtyard hugs its pads
(:mod:`tests._tight_courtyard_footprint`), which keeps one.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

import kicad_mcp.tools.authoring as tools_authoring
import kicad_mcp.tools.placement as tools_placement
from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.authoring.pcb.board_placer import place_board
from kicad_mcp.authoring.pcb.outline_fit import placement_legality
from kicad_mcp.authoring.pcb.placer_types import CASCADE
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from tests._tight_courtyard_footprint import TIGHT_0603_KEY, tight_courtyard_library_0603

_CAP = "Capacitor_SMD:C_0603_1608Metric"
# Six 0603s do not fit 8 x 5 mm: the legalizer keeps them on the board and five
# come back stacked on one point (10 pairs, drawn courtyards overlapping); the
# sixth sits clear of them. (Until SR-2828 it sat 1.99 mm below, drawn courtyard
# 0.53 mm clear but the double-counted margins overlapping: 5 more pairs.)
_STACK = [f"C{a}/C{b}" for a in range(1, 6) for b in range(a + 1, 6)]


@pytest.fixture(scope="module", autouse=True)
def _tight_footprint(tmp_path_factory):
    with tight_courtyard_library_0603(tmp_path_factory.mktemp("tight_1995")):
        yield


def _fn(tool):
    return tool.fn if hasattr(tool, "fn") else tool


def _spec(n=6, size=(8, 5), footprint=_CAP) -> dict:
    refs = [f"C{i + 1}" for i in range(n)]
    spec = {
        "board": {"layers": 2, "size_mm": list(size)},
        "parts": [{"ref": r, "value": "100n", "footprint": footprint} for r in refs],
        "nets": [{"name": "A", "nodes": [[r, "1"] for r in refs]},
                 {"name": "B", "nodes": [[r, "2"] for r in refs]}],
    }
    try:
        parse_spec(spec)
    except Exception as e:                    # KiCad footprint libraries not installed
        pytest.skip(f"library footprints not resolvable here: {e}")
    return spec


def _notes(board_score) -> dict:
    return {"/".join(v["refs"]): v.get("kicad")
            for v in board_score["violations"]["courtyard_overlaps"]}


def _with(notes, label) -> list:
    return sorted(k for k, v in notes.items() if v == label)


def test_each_movable_overlap_note_says_what_kicad_makes_of_it(tmp_path):
    p = build_pcb(_spec(), tmp_path / "b.kicad_pcb", place_board=True, placer=CASCADE)["placement"]
    notes = _notes(p["board_score"])
    assert _with(notes, "courtyards_overlap") == _STACK
    assert _with(notes, "spacing_only") == []
    assert len(notes) == 10


def test_the_split_is_in_the_result(tmp_path):
    p = build_pcb(_spec(), tmp_path / "b.kicad_pcb", place_board=True, placer=CASCADE)["placement"]
    assert p["movable_overlaps"] == {"total": 10, "collisions": 10, "spacing_only": 0,
                                     "unjudged": 0}
    assert p["locked_overlaps"]["total"] == 0


def test_legal_and_the_count_keep_the_envelope_verdict(tmp_path):
    """The label does not change the verdict: every envelope overlap counts,
    exactly as the score has them."""
    p = build_pcb(_spec(), tmp_path / "b.kicad_pcb", place_board=True, placer=CASCADE)["placement"]
    assert p["legal"] is False
    assert p["courtyard_overlaps"] == 10 == p["board_score"]["summary"]["courtyard_overlaps"]


def test_margins_alone_still_make_a_movable_placement_not_legal():
    """The conservative reading, pinned: two movable parts whose 0.25 mm
    margins overlap and whose drawn courtyards do not are NOT legal — where two
    LOCKED parts in the same poses are (SR-1968). On the tight-courtyard 0603
    at 1.30 mm pitch: drawn courtyards 0.15 mm apart, envelopes 0.15 deep."""
    spec = _spec(n=2, size=(20, 20), footprint=TIGHT_0603_KEY)
    for part, y in zip(spec["parts"], (10.0, 11.3), strict=True):
        part["pcb_at_mm"] = [10.0, y]
    circuit = parse_spec(spec)
    from kicad_mcp.authoring.pcb.board_score import score_board
    pos = {p.ref: tuple(p.pcb_at_mm) for p in circuit.parts}
    rot = dict.fromkeys(pos, 0.0)
    movable = score_board(circuit.parts, pos, rot, (0, 0, 20, 20), nets=circuit.nets)
    info, warn = placement_legality(movable, outline_requested=True,
                                    parts=circuit.parts, nets=circuit.nets)
    assert info["legal"] is False and info["courtyard_overlaps"] == 1
    assert info["movable_overlaps"] == {"total": 1, "collisions": 0, "spacing_only": 1,
                                        "unjudged": 0}
    assert "KiCad DRC would report 0" in warn[0] and "1 are the placer's 0.25 mm" in warn[0]
    locked = score_board(circuit.parts, pos, rot, (0, 0, 20, 20), nets=circuit.nets,
                         locked_refs={"C1", "C2"})
    info, warn = placement_legality(locked, outline_requested=True,
                                    parts=circuit.parts, nets=circuit.nets)
    assert info["legal"] is True and warn == []
    assert info["movable_overlaps"]["total"] == 0 and info["locked_overlaps"]["total"] == 1


def test_stock_0603s_whose_drawn_courtyards_clear_do_not_overlap_2828():
    """SR-2828: the pose the test above used on the STOCK 0603 until the margin
    stopped being counted twice — 1.70 mm pitch, drawn courtyards 0.24 mm
    apart — is no overlap at all: the stock envelope is its drawn courtyard."""
    spec = _spec(n=2, size=(20, 20))
    for part, y in zip(spec["parts"], (10.0, 11.7), strict=True):
        part["pcb_at_mm"] = [10.0, y]
    circuit = parse_spec(spec)
    from kicad_mcp.authoring.pcb.board_score import score_board
    pos = {p.ref: tuple(p.pcb_at_mm) for p in circuit.parts}
    score = score_board(circuit.parts, pos, dict.fromkeys(pos, 0.0), (0, 0, 20, 20),
                        nets=circuit.nets)
    assert not score.courtyard_overlaps


def test_the_warning_says_how_many_kicad_would_report(tmp_path):
    res = build_pcb(_spec(), tmp_path / "b.kicad_pcb", place_board=True, placer=CASCADE)
    warn, = [w for w in res["warnings"] if "PLACEMENT IS NOT LEGAL" in w]
    assert "10 courtyard overlap(s)" in warn
    assert "KiCad DRC would report 10" in warn
    assert "0 are the placer's 0.25 mm spacing margins only" in warn
    assert "stricter spacing-envelope verdict" in warn


def test_without_the_placed_parts_nothing_is_labelled():
    """The score alone cannot tell a collision from a margin — no split, and the
    warning makes no claim about KiCad."""
    pl = place_board(parse_spec(_spec()))
    info, warn = placement_legality(pl.score, outline_requested=True)
    assert info == {"legal": False, "courtyard_overlaps": 10, "off_board_parts": 0}
    assert len(warn) == 1 and "would report" not in warn[0]


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
def test_kicad_drc_agrees_pair_for_pair(tmp_path):
    """The pairs labelled ``courtyards_overlap`` are exactly the pairs KiCad
    DRC reports as ``courtyards_overlap`` — and no ``spacing_only`` pair is
    among them."""
    res = build_pcb(_spec(), tmp_path / "b.kicad_pcb", place_board=True, placer=CASCADE)
    rep = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(rep), res["path"]], capture_output=True, check=False)
    viol = json.loads(rep.read_text())["violations"]
    drc = sorted("/".join(sorted(re.search(r"Footprint (\S+)", i["description"]).group(1)
                                 for i in v["items"]))
                 for v in viol if v["type"] == "courtyards_overlap")
    notes = _notes(res["placement"]["board_score"])
    assert drc == _with(notes, "courtyards_overlap") == _STACK
    assert not set(drc) & set(_with(notes, "spacing_only"))
    assert not [v for v in viol if v["type"] == "shorting_items"]
    assert not _with(notes, "pads_short")


def test_mcp_place_board_seam(tmp_path):
    res = _fn(tools_placement.place_board)(
        _spec(), str(tmp_path / "b.kicad_pcb"), placement="cascade")
    assert res["legality"]["legal"] is False
    assert res["legality"]["movable_overlaps"] == {
        "total": 10, "collisions": 10, "spacing_only": 0, "unjudged": 0}
    notes = _notes(res["board_score"])
    assert _with(notes, "courtyards_overlap") == _STACK
    assert _with(notes, "spacing_only") == []
    assert any("KiCad DRC would report 10" in w for w in res["warnings"])


def test_mcp_build_project_seam(tmp_path):
    res = _fn(tools_authoring.build_project)(
        _spec(), str(tmp_path), "p", schematic=False, place_board=True, placement="cascade")
    p = res["placement"]
    assert p["movable_overlaps"]["collisions"] == 10
    assert _with(_notes(p["board_score"]), "spacing_only") == []
    assert any("KiCad DRC would report 10" in w for w in res["warnings"])


def test_the_docstrings_say_which_verdict_legal_is():
    for tool in (tools_placement.place_board, tools_authoring.build_project):
        doc = " ".join((_fn(tool).__doc__ or "").split())
        assert "stricter" in doc and "spacing envelope" in doc and "movable_overlaps" in doc
