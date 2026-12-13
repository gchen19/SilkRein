"""SR-2505 / SR-2461 — the refine pass charges a plain label whose text a foreign wire runs
across.

tps546c23 shipped PMB_DATA horizontal across R4's VIN lead after SR-2375: the
area-weighted cost priced the crossing as a 0.18 mm² graze, so the label turned
along its own wire cost the same (206.28 vs 206.29) and the descent kept the
crossing. ``power_glyph_refine.LABEL_TEXT_CROSSING_COST`` charges each such pair
(``wire_across_flag.plain_label_crossings``) when the descent weighs a LABEL's
rotation; the sheet itself is pinned by its golden and the corpus floor row.

The sheet below is that corner reduced to its wires: PMB_DATA's own run ends at
(40, 20); a VIN wire runs down x = 44, through where the label's text lies when
it reads to the right."""
from __future__ import annotations

from kicad_mcp.authoring.sch import wire_across_flag as WAF
from kicad_mcp.authoring.sch.emit import emit_global_label, emit_label, emit_wire_segment
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch_gd.layer1_geometry import power_glyph_refine as PGR

ANCHOR = (40.0, 20.0)


def _sheet(tmp_path, *blocks):
    sch = tmp_path / "s.kicad_sch"
    sch.write_text("(kicad_sch\n" + "".join(b + "\n" for b in blocks) + ")\n")
    return build_pool_from_sch(sch)


def _wires(*segs):
    return [emit_wire_segment(a, b, f"00000000-0000-4000-8000-{i:012d}")
            for i, (a, b) in enumerate(segs, 1)]


def _corner(rotation, *, vin_named="VIN"):
    """PMB_DATA's own run comes UP to the anchor; VIN's wire runs down x = 44."""
    return [*_wires((ANCHOR, (40.0, 30.0)), ((44.0, 10.0), (44.0, 30.0))),
            emit_label(vin_named, (44.0, 30.0), "00000000-0000-4000-8000-000000000800"),
            emit_label("PMB_DATA", ANCHOR, "00000000-0000-4000-8000-000000000801",
                       rotation_deg=rotation)]


def test_a_label_reading_across_a_foreign_wire_is_a_crossing(tmp_path):
    xs = WAF.plain_label_crossings(_sheet(tmp_path, *_corner(0)))
    assert [(lb.name, names) for lb, _w, names in xs] == [("PMB_DATA", ["VIN"])]


def test_the_same_label_along_its_own_wire_is_clean(tmp_path):
    assert WAF.plain_label_crossings(_sheet(tmp_path, *_corner(90))) == []


def test_a_wire_of_the_labels_own_net_is_not_foreign(tmp_path):
    assert WAF.plain_label_crossings(
        _sheet(tmp_path, *_corner(0, vin_named="PMB_DATA"))) == []


def test_the_flag_reporter_still_ignores_a_plain_label(tmp_path):
    """SR-2036's SOFT stays flag-only: the plain label is the refine pass's charge,
    not a scorer kind."""
    assert WAF.detect_wires_across_flags(_sheet(tmp_path, *_corner(0))) == []


def test_flags_are_not_counted_as_plain_labels(tmp_path):
    blocks = [*_wires((ANCHOR, (40.0, 30.0)), ((44.0, 10.0), (44.0, 30.0))),
              emit_global_label("PMB_DATA", ANCHOR, "00000000-0000-4000-8000-000000000900",
                                rotation_deg=0, justify="left")]
    assert WAF.plain_label_crossings(_sheet(tmp_path, *blocks)) == []


def test_the_refine_cost_charges_each_crossing(tmp_path, monkeypatch):
    pool = _sheet(tmp_path, *_corner(0))
    assert PGR._label_crossing_cost(pool) == PGR.LABEL_TEXT_CROSSING_COST > 0
    assert PGR._label_crossing_cost(_sheet(tmp_path, *_corner(90))) == 0.0
    monkeypatch.setattr(PGR, "LABEL_TEXT_CROSSING_COST", 0.0)
    assert PGR._label_crossing_cost(pool) == 0.0
