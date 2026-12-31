"""The SR-67 post-route silk ladder: shrink → reposition → omit under the fab
profile's silk floors, judged by kicad-cli DRC itself.

Contract under test:
* detection is ``kicad-cli pcb drc`` — a board KiCad calls silk-clean is
  returned byte-identical (no-op fast path, ``_resolve_pad_shorts`` discipline);
* colliding texts escalate shrink → move (radial ring vs the FINAL obstacle
  set: other silk texts + silk graphics + mask openings + Edge.Cuts) → omit;
* the shrink rungs never cross ``FabProfile.min_silk_text_height_mm``;
* omissions are counted and reported, never silent;
* the pass is deterministic (sorted iteration, no hash-order dependence).
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_pcb
from kicad_mcp.authoring.board_spec import (
    FAB_PROFILES,
    BoardSpec,
    get_fab_profile,
    list_fab_profiles,
)
from kicad_mcp.authoring.pcb_writer import CircuitSpec, PartSpec
from kicad_mcp.authoring.silk_ladder import (
    _find_slot, _parse_board, _rungs, resolve_silk_overlaps,
)

_HAS_KICAD = shutil.which("kicad-cli") is not None
needs_kicad = pytest.mark.skipif(not _HAS_KICAD, reason="kicad-cli not on PATH")


def _part(ref, x, y, rot=0.0, fp="0402"):
    return PartSpec(ref=ref, value="100n", footprint=fp,
                    pcb_at_mm=(x, y), pcb_rotation_deg=rot)


def _emit(tmp_path: Path, parts, name="a", **kw) -> Path:
    out = tmp_path / f"{name}.kicad_pcb"
    # the library's places: a build that arranges the references leaves nothing to resolve (#1153)
    board = BoardSpec(silk_references="library")
    build_pcb(CircuitSpec(parts=parts, nets=[], board=board), out, **kw)
    return out


# --- fab-profile silk floors --------------------------------------------------

def test_profiles_carry_silk_floors():
    """Every fab profile exposes the three silk constraints the ladder reads."""
    for p in FAB_PROFILES.values():
        assert p.min_silk_text_height_mm > 0
        assert p.min_silk_stroke_mm > 0
        assert p.min_silk_clearance_mm >= 0
    for row in list_fab_profiles():
        assert "min_silk_text_height_mm" in row
        assert "min_silk_stroke_mm" in row
        assert "min_silk_clearance_mm" in row


def test_rungs_never_cross_the_floor():
    """Shrink rungs step toward the profile floor and stop AT it; a profile
    whose floor equals the emitted size gets no shrink rungs at all."""
    p = get_fab_profile("generic_2layer")
    rungs = _rungs(p, 1.0)
    shrink_sizes = [v for k, v in rungs if k == "shrink"]
    assert shrink_sizes, "expected shrink headroom above the 0.8 floor"
    assert min(shrink_sizes) == pytest.approx(p.min_silk_text_height_mm)
    assert all(v >= p.min_silk_text_height_mm - 1e-9 for v in shrink_sizes)
    # ladder order: every shrink before any move, omit terminal
    kinds = [k for k, _ in rungs]
    assert kinds == ["shrink"] * len(shrink_sizes) + ["move", "move", "omit"]
    # floor == emitted size ⇒ no shrink, no floor-size move — straight to
    # move-at-size then omit. That is JLCPCB (#832).
    tight = get_fab_profile("jlcpcb_2layer")
    assert tight.min_silk_text_height_mm == 1.0
    assert [k for k, _ in _rungs(tight, 1.0)] == ["move", "omit"]


# --- parser -------------------------------------------------------------------

def test_parse_board_reads_texts_pads_and_edge(tmp_path):
    pcb = _emit(tmp_path, [_part("C1", 10, 10), _part("R10", 20, 10, rot=90)],
                place_board=False)
    b = _parse_board(pcb.read_text())
    assert set(b.refs) == {"C1", "R10"}
    t = b.refs["C1"]
    assert t.side == "F" and t.off == (0.0, -1.5) and t.size == 1.0
    assert not t.hidden
    # rotated body swaps the text box's w/h
    box_r = b.refs["R10"].box()
    assert (box_r[3] - box_r[1]) > (box_r[2] - box_r[0])
    # pads land as mask openings on the F side; Edge.Cuts bbox parsed
    assert b.mask["F"]
    assert b.edge_bbox is not None


def test_find_slot_respects_mask_and_edge(tmp_path):
    """A candidate slot never sits on a mask opening and stays on the board."""
    pcb = _emit(tmp_path, [_part("C1", 10, 10), _part("C2", 10, 10)],
                place_board=False)
    b = _parse_board(pcb.read_text())
    t = b.refs["C2"]
    slot = _find_slot(b, t, 1.0, margin=0.4)
    assert slot is not None and slot != t.off
    from kicad_mcp.authoring.silk_ladder import _aabb_overlap, _grow, _inside
    box = t.box(off=slot)
    assert all(not _aabb_overlap(box, m) for m in b.mask["F"])
    assert _inside(box, b.edge_bbox)


# --- the ladder against real kicad-cli DRC ------------------------------------

@needs_kicad
def test_noop_fast_path_is_byte_identical(tmp_path):
    """DRC-silk-clean board in ⇒ untouched file out (changed=False)."""
    pcb = _emit(tmp_path, [_part("C1", 0, 0), _part("C2", 20, 0)],
                place_board=True)
    before = pcb.read_bytes()
    rep = resolve_silk_overlaps(pcb, fab_profile="jlcpcb_2layer")
    assert rep.before_overlaps == 0 and rep.after_overlaps == 0
    assert rep.changed is False and rep.actions == []
    assert pcb.read_bytes() == before


@needs_kicad
def test_colliding_pair_resolves_to_zero(tmp_path):
    """Two designators KiCad flags (place-time pass off) come out DRC-clean;
    the untouched partner keeps its literal default (default-first greedy)."""
    pcb = _emit(tmp_path, [_part("C1", 10, 10), _part("C2", 10.8, 10)],
                place_board=False)
    rep = resolve_silk_overlaps(pcb, fab_profile="jlcpcb_2layer")
    assert rep.before_overlaps >= 1
    assert rep.after_overlaps == 0
    assert rep.changed is True
    by_ref = {a["ref"]: a for a in rep.actions}
    assert by_ref["C2"]["action"] in ("shrunk", "moved", "shrunk+moved")
    assert "C1" not in by_ref or by_ref["C1"]["action"] == "kept"
    assert "(at 0 -1.5 0)" in pcb.read_text()      # C1's literal default intact
    # the report's actions carry the shipped geometry
    assert rep.omitted == []


@needs_kicad
def test_boxed_in_texts_are_omitted_and_reported(tmp_path):
    """A stack too dense for shrink+move (tiny outline margin boxes the ring
    candidates out) escalates to omission — counted, never silent — and the
    board still reaches silk_overlap == 0."""
    parts = [_part(f"C{i}", 10, 10) for i in range(1, 8)]
    pcb = _emit(tmp_path, parts, place_board=False, outline_margin_mm=1.5)
    rep = resolve_silk_overlaps(pcb, fab_profile="jlcpcb_2layer")
    assert rep.after_overlaps == 0
    assert rep.omitted, "expected at least one omission on a boxed-in stack"
    assert len(rep.omitted) == rep.to_dict()["omitted_count"]
    omitted_actions = [a for a in rep.actions if a["action"] == "omitted"]
    assert sorted(a["ref"] for a in omitted_actions) == sorted(rep.omitted)
    # hidden fields really are hidden in the shipped file
    text = pcb.read_text()
    for ref in rep.omitted:
        i = text.index(f'(property "Reference" "{ref}"')
        assert "(hide yes)" in text[i:i + 400]


@needs_kicad
def test_deterministic_across_runs(tmp_path):
    """Same input board ⇒ identical output bytes + identical report."""
    parts = [_part("C1", 10, 10), _part("C2", 10.8, 10), _part("R1", 10, 11)]
    a = _emit(tmp_path, parts, name="a", place_board=False)
    b = _emit(tmp_path, parts, name="b", place_board=False)
    ra = resolve_silk_overlaps(a, fab_profile="jlcpcb_2layer")
    rb = resolve_silk_overlaps(b, fab_profile="jlcpcb_2layer")
    assert a.read_bytes() == b.read_bytes()
    assert ra.to_dict() == rb.to_dict()


@needs_kicad
def test_shrink_never_below_profile_floor(tmp_path):
    """Every shipped size stays at or above the profile's text-height floor,
    whatever rung the ladder ended on."""
    parts = [_part(f"C{i}", 10 + 0.9 * i, 10) for i in range(1, 5)]
    pcb = _emit(tmp_path, parts, place_board=False)
    profile = get_fab_profile("jlcpcb_2layer")
    rep = resolve_silk_overlaps(pcb, fab_profile=profile)
    assert rep.after_overlaps == 0
    for a in rep.actions:
        if not a["hidden"]:
            assert a["size_mm"] >= profile.min_silk_text_height_mm - 1e-9


@needs_kicad
def test_build_project_opt_in_hook(tmp_path):
    """``build_project(silk_ladder=True)`` runs the pass on the emitted PCB and
    attaches the structured report; default-off leaves no report key."""
    from kicad_mcp.authoring import build_project
    spec = {
        "parts": [
            {"ref": "C1", "value": "100n", "footprint": "0402"},
            {"ref": "C2", "value": "100n", "footprint": "0402"},
        ],
        "nets": [{"name": "N1", "nodes": [["C1", "1"], ["C2", "1"]]}],
        "board": {"silk_references": "library"},
    }
    res = build_project(spec, tmp_path / "on", project_name="p",
                        place_board=True, silk_ladder=True)
    rep = res["layout_recipes"]["silk_ladder"]
    assert rep["ok"] is True
    assert rep["after_overlaps"] == 0
    res_off = build_project(spec, tmp_path / "off", project_name="p",
                            place_board=True)
    assert "silk_ladder" not in res_off["layout_recipes"]
