"""The placer's final pad-short guard slides apart any DIFFERENT-net pad overlap
the crowded multi-rail packing leaves behind (a hard DRC short the courtyard
legalizer + 0.5 mm grid snap miss). It is strictly a no-op when no true pad
overlap exists, so short-free boards stay byte-identical.

Root cause: a recipe that fans a whole channel's parts onto one IC edge can
overflow the courtyard corners; the packer relaxes the overflow and a companion
pad lands on an adjacent different-net IC pad (tps65263 L2/U1) or on another
overflowed companion (tps65263 C12/C2, tps59124 C5/R8). See
<repo-root>/design/pad_short_guard_2026-06-28.md.
"""
import math
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import PartSpec, NetSpec, parse_spec, FOOTPRINT_CATALOG
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import (
    _resolve_pad_shorts, _resolve_cluster_clearances)
from kicad_mcp import sexpr

_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def _diff_net_pad_overlap(parts, by_ref, positions, rotations, nets):
    """True iff any two parts have AABB-overlapping pads on different nets."""
    net_of = {(r, str(pd)): n.name for n in nets for (r, pd) in n.nodes}

    def rects(ref):
        p = by_ref[ref]
        rot = rotations.get(ref, p.rotation_deg)
        out = []
        for pad, pc in geom.pad_world_positions(p, at=positions[ref], rot_deg=rot).items():
            r = geom.pad_rect_world(p.footprint, pad, pc, rot)
            if r:
                out.append((net_of.get((ref, str(pad))), r))
        return out

    def ov(a, b):
        return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])

    refs = list(by_ref)
    for i in range(len(refs)):
        for j in range(i + 1, len(refs)):
            for na, ra in rects(refs[i]):
                for nb, rb in rects(refs[j]):
                    if na != nb and ov(ra, rb):
                        return True
    return False


def _two_caps(dx, dy):
    """C1 + C2 (0402), C1 pad1=A/pad2=GND, C2 pad1=B/pad2=GND; C2 offset by (dx,dy)."""
    c1 = PartSpec(ref="C1", value="100n", footprint="0402")
    c2 = PartSpec(ref="C2", value="100n", footprint="0402")
    by_ref = {"C1": c1, "C2": c2}
    positions = {"C1": (0.0, 0.0), "C2": (dx, dy)}
    rotations = {"C1": 0.0, "C2": 0.0}
    nets = [NetSpec(name="A", nodes=[("C1", "1")]),
            NetSpec(name="B", nodes=[("C2", "1")]),
            NetSpec(name="GND", nodes=[("C1", "2"), ("C2", "2")])]
    return [c1, c2], by_ref, positions, rotations, nets


def test_pad_short_guard_separates_different_net_overlap():
    """Two caps dropped on the same spot short pad1[A]/pad1[B]; the guard slides the
    movable cap until every different-net pad clears, leaving GND pads free to abut."""
    parts, by_ref, positions, rotations, nets = _two_caps(0.0, 0.0)
    assert _diff_net_pad_overlap(parts, by_ref, positions, rotations, nets)

    notes = _resolve_pad_shorts(parts, by_ref, positions, rotations, nets,
                                pinned=frozenset({"C1"}))

    assert not _diff_net_pad_overlap(parts, by_ref, positions, rotations, nets)
    assert positions["C1"] == (0.0, 0.0)          # pinned part never moves
    assert positions["C2"] != (0.0, 0.0)          # movable part slid clear
    assert any(n.startswith("resolved") for n in notes)


def test_pad_short_guard_clears_to_courtyard_clearance():
    """After resolution every different-net pad pair clears by COURTYARD_CLEARANCE_MM
    (the move target), not merely 'not overlapping'."""
    parts, by_ref, positions, rotations, nets = _two_caps(0.2, 0.0)
    _resolve_pad_shorts(parts, by_ref, positions, rotations, nets,
                        pinned=frozenset({"C1"}))
    net_of = {(r, str(pd)): n.name for n in nets for (r, pd) in n.nodes}

    def rects(ref):
        p = by_ref[ref]
        return [(net_of.get((ref, str(pad))),
                 geom.pad_rect_world(p.footprint, pad, pc, rotations[ref]))
                for pad, pc in geom.pad_world_positions(
                    p, at=positions[ref], rot_deg=rotations[ref]).items()]
    for na, ra in rects("C1"):
        for nb, rb in rects("C2"):
            if na != nb:
                assert geom.rect_gap(ra, rb) >= geom.COURTYARD_CLEARANCE_MM - 1e-6


def test_pad_short_guard_is_noop_when_clear():
    """No different-net pad overlap ⇒ the guard mutates nothing and returns no
    notes — the byte-identical contract for short-free (gold) boards."""
    parts, by_ref, positions, rotations, nets = _two_caps(5.0, 0.0)
    before = dict(positions)
    assert not _diff_net_pad_overlap(parts, by_ref, positions, rotations, nets)

    notes = _resolve_pad_shorts(parts, by_ref, positions, rotations, nets,
                                pinned=frozenset())

    assert notes == []
    assert positions == before


def test_pad_short_guard_reports_both_pinned_without_warning_flag():
    """When both shorting parts are pinned (anchor IC / frozen hot-loop tuck) the
    guard can't move either — it records a 'pinned pad-overlaps (review)' note but
    NOT an UNRESOLVED note (which is what surfaces a user warning), since a frozen
    pair is a deliberate recipe tuck / catalog-AABB graze, not an actionable short."""
    parts, by_ref, positions, rotations, nets = _two_caps(0.0, 0.0)
    notes = _resolve_pad_shorts(parts, by_ref, positions, rotations, nets,
                                pinned=frozenset({"C1", "C2"}))
    assert any(n.startswith("pinned pad-overlaps") for n in notes)
    assert not any(n.startswith("UNRESOLVED") for n in notes)


# --- cluster-clearance nudge (frozen half-bridge members backed off a graze) ---

def test_cluster_clearance_nudges_movable_member_off_a_graze():
    """A frozen boot-cap/inductor seated a hair (< clearance, but not overlapping)
    from a neighbour pad is nudged clear; only the ``movable`` member moves."""
    parts, by_ref, positions, rotations, nets = _two_caps(1.65, 0.0)  # ~0.05mm graze
    net_of = {(r, str(pd)): n.name for n in nets for (r, pd) in n.nodes}

    def min_gap():
        def rects(ref):
            p = by_ref[ref]
            return [(net_of.get((ref, str(pad))),
                     geom.pad_rect_world(p.footprint, pad, pc, rotations[ref]))
                    for pad, pc in geom.pad_world_positions(
                        p, at=positions[ref], rot_deg=rotations[ref]).items()]
        return min(geom.rect_gap(ra, rb)
                   for na, ra in rects("C1") for nb, rb in rects("C2") if na != nb)

    assert 0 < min_gap() < 0.15                    # grazing, not overlapping
    notes = _resolve_cluster_clearances(parts, by_ref, positions, rotations, nets,
                                        movable=frozenset({"C2"}), clearance=0.15)
    assert positions["C1"] == (0.0, 0.0)           # held member never moves
    assert min_gap() >= 0.15 - 1e-9                 # graze cleared
    assert any(n.startswith("cluster-clearance nudged") for n in notes)


def test_cluster_clearance_noop_when_clear():
    """No member within clearance ⇒ no move, no notes (byte-identical contract for a
    board with no half-bridge / no graze)."""
    parts, by_ref, positions, rotations, nets = _two_caps(5.0, 0.0)
    before = dict(positions)
    notes = _resolve_cluster_clearances(parts, by_ref, positions, rotations, nets,
                                        movable=frozenset({"C2"}), clearance=0.15)
    assert notes == []
    assert positions == before


# --- corpus regression: the real over-crowded multi-rail boards place short-free ---

def _emitted_pad_shorts(pcb_path, circuit, clearance=0.0):
    """Inter-component different-net pad conflicts on an emitted board (catalog-key
    resolved). Returns ``(shorts, grazes)``: ``shorts`` = overlapping pairs (gap≤0),
    ``grazes`` = pairs with ``0 < gap < clearance``."""
    net_of = {(r, str(pd)): n.name for n in circuit.nets for (r, pd) in n.nodes}
    keys = sorted(FOOTPRINT_CATALOG, key=len, reverse=True)

    def catkey(emitted):
        return next((k for k in keys if k in emitted), None)

    parts = {}
    for fp in sexpr.find_all(sexpr.load(pcb_path), "footprint"):
        ref = at = None
        lib = str(fp[1]) if len(fp) > 1 else ""
        for c in fp:
            if sexpr.tag_of(c) == "property" and len(c) > 2 and str(c[1]) == "Reference":
                ref = str(c[2])
            if sexpr.tag_of(c) == "at":
                at = (float(c[1]), float(c[2]), float(c[3]) if len(c) > 3 else 0.0)
        ck = catkey(lib)
        if ref and ck and at:
            parts[ref] = (PartSpec(ref=ref, value="", footprint=ck,
                                   rotation_deg=at[2]), (at[0], at[1]), at[2])

    def rects(ref):
        p, pos, rot = parts[ref]
        out = []
        for pad, pc in geom.pad_world_positions(p, at=pos, rot_deg=rot).items():
            r = geom.pad_rect_world(p.footprint, pad, pc, rot)
            if r:
                out.append((net_of.get((ref, str(pad))), r))
        return out

    refs = list(parts)
    shorts, grazes = [], []
    for i in range(len(refs)):
        for j in range(i + 1, len(refs)):
            for na, ra in rects(refs[i]):
                for nb, rb in rects(refs[j]):
                    if na == nb:
                        continue
                    gap = geom.rect_gap(ra, rb)
                    if gap <= 0.0:
                        shorts.append((refs[i], refs[j]))
                    elif gap < clearance:
                        grazes.append((f"{refs[i]}/{refs[j]}", round(gap, 3)))
    return shorts, grazes


#: SR-1357 — MEASURED per parameter, run in isolation on the CI box:
#:
#:     tps65263    ~47 s
#:     tps59124    ~25 min      <- and the whole file lands in the SMOKE tier
#:
#: `_best_seed` is a seed SEARCH — many full `build_project` placements per part
#: — and on tps59124's frozen half-bridge cluster it does not converge quickly.
#: `.github/ci_affected.py` maps any change under `authoring/pcb/` here, so a
#: placement PR's `smoke` job inherited it: one such job ran 60m30s before being
#: cancelled, holding the single-slot runner ahead of two other PRs.
#:
#: Only the pathological PARAMETER is marked, not the test. tps65263 still
#: exercises the pad-short guard on every PR at ~47 s, so the per-PR protection
#: SR-997 asked for is kept; tps59124 moves to the full tier (`pytest -m slow`,
#: `-m ""`, nightly) where an hour is affordable.
@pytest.mark.parametrize("part", [
    "tps65263",
    pytest.param("tps59124", marks=pytest.mark.slow),
])
def test_overcrowded_multirail_boards_place_short_free(part, tmp_path):
    """tps65263 (L2/U1, C12/C2) and tps59124 (C5/R8) over-stuff a channel onto one
    IC edge and used to relax pads into hard shorts; tps59124's frozen half-bridge
    cluster also grazed (C5/U1, L1/Q2, L2/Q3 < clearance). With the pad-short guard
    + cluster-clearance nudge both place short-free AND inter-component-clearance-
    clean (kicad-cli DRC: tps65263 shorting 2→0; tps59124 shorting 1→0 / clearance 3→0)."""
    import sys
    if str(_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(_SCRIPTS))
    try:
        from render_nogold_placements import PARTS
        from render_nogold_wiring import _best_seed
    except ImportError as exc:
        pytest.skip(f"no-gold build harness unavailable: {exc}")

    name, stem, module, _note = next(p for p in PARTS if p[0] == part)
    spec, rec, lib, seed, _qual, build_kw, _strip = _best_seed(name, stem, module)
    circuit = parse_spec(spec)
    res = build_project(spec, tmp_path / name, project_name=name, place_board=True,
                        layout_recipes=[rec], extra_lib_symbols=lib,
                        refine_seed=seed, signal_taxonomy=True, **build_kw)
    # design-rule clearance (intra-IC synthetic-footprint pads are same-component and
    # excluded from the inter-part scan, so they don't trip this).
    clr = 0.15
    board = getattr(circuit, "board", None)
    if board is not None:
        from kicad_mcp.authoring.board_spec import resolve_design_rules
        clr = resolve_design_rules(board).default_clearance_mm or 0.15
    shorts, grazes = _emitted_pad_shorts(Path(res["files"]["pcb"]), circuit, clearance=clr)
    assert shorts == [], f"{part} still places different-net pad shorts: {shorts}"
    assert grazes == [], f"{part} has inter-component clearance grazes < {clr}: {grazes}"
