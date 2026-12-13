"""The emitter's final ref-des silk de-overlap pass nudges only those silk
Reference designators that would otherwise collide on a tightly-packed board —
the silk analogue of the placer's pad-short / cluster-clearance manufacturability
guards. It is strictly a no-op when no designator overlaps (every clean board
keeps the literal ``(at 0 -1.5 0)`` default), so a board whose designators
already clear is byte-identical.

Root cause: silk designators are emitted at a fixed (0, -1.5) offset above the
body; the text box is wider than the 0402/0603 body it labels, so when a recipe
fans a whole channel's companions onto one IC edge their courtyards clear (the
pad-short + cluster-clearance guards see to that) but the designator TEXT
collides, tripping KiCad's ``silk_overlap`` DRC (measured: tps65263 = 15
ref-vs-ref overlaps). See <repo-root>/design/ref_silk_deoverlap_2026-06-28.md.
"""
import tempfile
from pathlib import Path

from kicad_mcp.authoring import build_pcb
from kicad_mcp.authoring.pcb_writer import (
    PartSpec, NetSpec, CircuitSpec,
    _resolve_ref_silk_offsets, _ref_text_box, _aabb_overlap,
    _REF_DEFAULT_OFFSET, _REF_CANDIDATE_OFFSETS, _effective_pose,
)


def _part(ref, x, y, rot=0.0, fp="0402"):
    return PartSpec(ref=ref, value="100n", footprint=fp,
                    pcb_at_mm=(x, y), pcb_rotation_deg=rot)


def _boxes_clear(parts, offsets):
    """No two designators' boxes overlap once each takes its assigned offset."""
    boxed = []
    for p in parts:
        bx, by, brot = _effective_pose(p)
        off = offsets.get(p.ref, _REF_DEFAULT_OFFSET)
        boxed.append(_ref_text_box(p.ref, bx, by, brot, off))
    for i in range(len(boxed)):
        for j in range(i + 1, len(boxed)):
            if _aabb_overlap(boxed[i], boxed[j]):
                return False
    return True


# --- the pure pass ----------------------------------------------------------

def test_clean_board_returns_no_offsets():
    """Designators that already clear ⇒ empty dict ⇒ literal default kept."""
    parts = [_part("C1", 0, 0), _part("C2", 20, 0), _part("R1", 0, 20)]
    assert _resolve_ref_silk_offsets(parts) == {}


def test_colliding_designators_are_nudged_apart():
    """Two parts stacked at the same centre collide their default designators;
    the pass moves at least one and the resulting boxes clear."""
    parts = [_part("C1", 10, 10), _part("C2", 10, 10)]
    offsets = _resolve_ref_silk_offsets(parts)
    assert offsets, "expected a nudge for stacked designators"
    assert _boxes_clear(parts, offsets)


def test_first_part_keeps_default_greedy():
    """Default-first greedy: the first part in spec order keeps the default;
    only the later collider moves (so a clean prefix stays byte-identical)."""
    parts = [_part("C1", 10, 10), _part("C2", 10, 10)]
    offsets = _resolve_ref_silk_offsets(parts)
    assert "C1" not in offsets            # first keeps (0, -1.5)
    assert "C2" in offsets


def test_dense_cluster_fully_resolves():
    """A tight 3-designator cluster (the tps65263 S-edge shape) resolves with no
    residual overlap — the expanding candidate ladder reaches a clear slot."""
    parts = [_part("R5", 0.0, 0.0, rot=90), _part("R9", 1.5, 0.0, rot=270),
             _part("C10", -1.5, -0.5, rot=90)]
    offsets = _resolve_ref_silk_offsets(parts)
    assert _boxes_clear(parts, offsets)


def test_deterministic():
    parts = [_part(f"C{i}", (i % 4) * 1.0, (i // 4) * 1.0) for i in range(12)]
    assert _resolve_ref_silk_offsets(parts) == _resolve_ref_silk_offsets(parts)


def test_back_side_designator_independent_of_front():
    """KiCad's silk_overlap is per-layer: a back-side designator can't overlap a
    front one. Stacking a back part on a front part must nudge NEITHER."""
    front = _part("C1", 10, 10)
    back = PartSpec(ref="C2", value="100n", footprint="0402",
                    pcb_at_mm=(10, 10), pcb_rotation_deg=0.0, layer="B.Cu")
    assert _resolve_ref_silk_offsets([front, back]) == {}


def test_candidate_offsets_have_no_negative_zero():
    """Emitted offsets must read ``0`` not ``-0`` (cos/sin of 90/270° round to
    IEEE -0.0; the generator collapses it)."""
    import math
    for dx, dy in _REF_CANDIDATE_OFFSETS:
        assert not (dx == 0 and math.copysign(1.0, dx) < 0), f"-0.0 in {(dx, dy)}"
        assert not (dy == 0 and math.copysign(1.0, dy) < 0), f"-0.0 in {(dx, dy)}"


# --- emission gating --------------------------------------------------------

def _spec(parts, nets=None):
    return CircuitSpec(parts=parts, nets=nets or [])


def test_place_board_off_keeps_literal_default(tmp_path: Path):
    """The pass is a placement-derived pass: with ``place_board=False`` the
    hand-emission path is untouched, so even stacked designators stay at the
    literal default (the user placed them; we don't reflow their silk)."""
    spec = _spec([_part("C1", 10, 10), _part("C2", 10, 10)])
    out = tmp_path / "a.kicad_pcb"
    build_pcb(spec, out, place_board=False)
    assert out.read_text().count("(at 0 -1.5 0)") == 2


def test_clean_placed_board_byte_identical_across_runs(tmp_path: Path):
    """Deterministic + no-op-when-clean: a sparse placed board is byte-identical
    across builds and keeps every designator at the literal default."""
    spec = _spec([_part("C1", 0, 0), _part("C2", 20, 0)])
    a, b = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    build_pcb(spec, a, place_board=True)
    build_pcb(spec, b, place_board=True)
    assert a.read_bytes() == b.read_bytes()
