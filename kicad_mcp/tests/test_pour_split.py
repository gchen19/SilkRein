"""Phase 17 T5a (C2 slice b) — the split-copper pour: two same-net regions joined
at a single-point tie.

The datasheet's AGND/PGND split keeps the high-di/dt power-return current out of
the quiet analog-ground copper. It is split *copper*, not split *nets* (AGND and
PGND are one ``GND`` net), so the emitter realizes it as two island zones on one
net plus a single tie track bridging them — and *refuses* (reports skipped) when
the two regions would overlap, because an overlap re-merges the copper and
destroys the isolation.

These tests pin the emitter at controlled geometry (parts at fixed ``pcb_at_mm``,
``place_board=False``); the grader-backed "split beats solid plane" acceptance is
in the C2 d slice.
"""
from __future__ import annotations

import re

import pytest

from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
from kicad_mcp.authoring.recipes.schema import PourSpec, RecipeSchemaError


def _spec():
    """A power cluster (C1,C2) ~22 mm from an analog cluster (R1,C3); all GND on
    pad 2. The two clusters' bounding boxes are disjoint so a split is realizable."""
    return {
        "board": {"layers": 2, "fab_profile": "jlcpcb_2layer"},
        "parts": [
            {"ref": "C1", "value": "10uF", "footprint": "0805", "pcb_at_mm": [108.0, 50.0]},
            {"ref": "C2", "value": "10uF", "footprint": "0805", "pcb_at_mm": [112.0, 50.0]},
            {"ref": "R1", "value": "100k", "footprint": "0402", "pcb_at_mm": [138.0, 50.0]},
            {"ref": "C3", "value": "100pF", "footprint": "0402", "pcb_at_mm": [142.0, 50.0]},
        ],
        "nets": [
            {"name": "VCC", "nodes": [["C1", "1"], ["C2", "1"], ["R1", "1"], ["C3", "1"]]},
            {"name": "GND", "nodes": [["C1", "2"], ["C2", "2"], ["R1", "2"], ["C3", "2"]]},
        ],
    }


def _zones(text):
    """[(net, layer, [(x,y)…])] for every copper zone."""
    out = []
    for m in re.finditer(
        r'\(zone\s*\n\s*\(net (\d+)\)\s*\n\s*\(net_name "([^"]+)"\)\s*\n\s*'
        r'\(layer "([^"]+)".*?\(polygon\s*\n\s*\(pts\s*\n\s*(.*?)\s*\)\s*\n\s*\)\s*\n\s*\)',
        text, re.DOTALL):
        pts = [(float(a), float(b)) for a, b in
               re.findall(r'\(xy ([-\d.]+) ([-\d.]+)\)', m.group(4))]
        out.append((m.group(2), m.group(3), pts))
    return out


def _segments(text):
    """[(net_id, layer, (x1,y1), (x2,y2))] for every track segment."""
    out = []
    for m in re.finditer(
        r'\(segment\s*\n\s*\(start ([-\d.]+) ([-\d.]+)\)\s*\n\s*'
        r'\(end ([-\d.]+) ([-\d.]+)\)\s*\n\s*\(width [\d.]+\)\s*\n\s*'
        r'\(layer "([^"]+)"\)', text):
        out.append((m.group(5), (float(m.group(1)), float(m.group(2))),
                    (float(m.group(3)), float(m.group(4)))))
    return out


def _bbox(pts):
    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def _overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _inside(pt, bb):
    return bb[0] <= pt[0] <= bb[2] and bb[1] <= pt[1] <= bb[3]


# --- schema ----------------------------------------------------------------


def test_pourspec_split_schema():
    s = PourSpec.from_dict({"net_role": "GND", "shape": "split",
                            "isolate_pads": ["U1.5", "C5.2"], "tie_width_mm": 0.4})
    assert s.shape == "split"
    assert s.isolate_pads == ["U1.5", "C5.2"]
    assert s.tie_width_mm == 0.4
    # the isolated region may instead be declared by pin-function net roles
    r = PourSpec.from_dict({"net_role": "GND", "shape": "split",
                            "isolate_signal_roles": ["FB", "CC"]})
    assert r.isolate_signal_roles == ["FB", "CC"]
    # a split with NEITHER an isolated region nor roles is meaningless → rejected
    with pytest.raises(RecipeSchemaError):
        PourSpec.from_dict({"net_role": "GND", "shape": "split"})


# --- emitter ---------------------------------------------------------------


def test_split_emits_two_disjoint_zones_and_one_tie(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    build_pcb(parse_spec(_spec(), strict=True), pcb, pour_specs=[
        {"net": "GND", "layers": ["F.Cu"], "shape": "split",
         "isolate_pads": ["R1.2", "C3.2"]},
    ])
    text = pcb.read_text()
    gnd = [(ly, pts) for n, ly, pts in _zones(text) if n == "GND"]
    assert len(gnd) == 2, f"expected two GND regions, got {len(gnd)}"
    bb_a, bb_b = _bbox(gnd[0][1]), _bbox(gnd[1][1])
    assert not _overlap(bb_a, bb_b), "split regions must not overlap (would re-merge)"

    ties = [s for s in _segments(text) if s[0] == "F.Cu"]
    assert len(ties) == 1, f"expected exactly one tie segment, got {len(ties)}"
    _, a, b = ties[0]
    # the tie bridges the two regions: one endpoint in each
    assert (_inside(a, bb_a) and _inside(b, bb_b)) or \
           (_inside(a, bb_b) and _inside(b, bb_a)), "tie must connect the two regions"


def test_split_partitions_pads_into_power_and_analog(tmp_path):
    """The isolated region hugs the analog pads (R1/C3 ~x140); the main region the
    power pads (C1/C2 ~x110)."""
    pcb = tmp_path / "b.kicad_pcb"
    build_pcb(parse_spec(_spec(), strict=True), pcb, pour_specs=[
        {"net": "GND", "layers": ["F.Cu"], "shape": "split",
         "isolate_pads": ["R1.2", "C3.2"]},
    ])
    bbs = sorted((_bbox(pts) for n, ly, pts in _zones(pcb.read_text()) if n == "GND"),
                 key=lambda b: b[0])
    power, analog = bbs[0], bbs[1]      # leftmost = power cluster (~x110)
    assert power[2] < 120 and analog[0] > 130


def test_split_regions_overlap_is_skipped(tmp_path):
    """Isolating one pad from each cluster makes both bboxes span the whole board →
    they overlap → the emitter refuses (no isolation possible) and reports it."""
    pcb = tmp_path / "b.kicad_pcb"
    res = build_pcb(parse_spec(_spec(), strict=True), pcb, pour_specs=[
        {"net": "GND", "layers": ["F.Cu"], "shape": "split",
         "isolate_pads": ["C1.2", "C3.2"]},     # one power + one analog → spans both
    ])
    assert not _zones(pcb.read_text())
    skipped = {(s["net"], s["reason"]) for s in res.get("pour_skipped", [])}
    assert ("GND", "split-regions-overlap") in skipped


def test_split_tie_pad_anchors_tie(tmp_path):
    """``tie_pad`` anchors the tie's main-side endpoint at a declared star pad
    (C2.2) instead of the auto edge point."""
    pcb = tmp_path / "b.kicad_pcb"
    build_pcb(parse_spec(_spec(), strict=True), pcb, pour_specs=[
        {"net": "GND", "layers": ["F.Cu"], "shape": "split",
         "isolate_pads": ["R1.2", "C3.2"], "tie_pad": "C2.2"},
    ])
    from kicad_mcp.authoring.pcb_writer import _one_pad_world
    c2 = _one_pad_world(parse_spec(_spec(), strict=True), "C2.2")
    ties = [s for s in _segments(pcb.read_text()) if s[0] == "F.Cu"]
    assert len(ties) == 1
    _, a, b = ties[0]
    main_end = a if abs(a[0] - c2[0]) < abs(b[0] - c2[0]) else b
    assert abs(main_end[0] - c2[0]) < 0.2 and abs(main_end[1] - c2[1]) < 0.2


def test_split_default_off_byte_identical(tmp_path):
    """No pour_specs ⇒ no zones / no tie ⇒ byte-identical (the split path is opt-in)."""
    circ = parse_spec(_spec(), strict=True)
    a, b = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    build_pcb(circ, a)
    build_pcb(circ, b, pour_specs=None)
    assert a.read_bytes() == b.read_bytes()
    assert "(zone" not in a.read_text()
    assert "(segment" not in a.read_text()
