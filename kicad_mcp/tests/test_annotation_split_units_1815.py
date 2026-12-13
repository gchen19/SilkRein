"""Direct unit tests for helpers the SR-1815 split of ``sch/annotation_collisions.py`` isolates.

The split is a pure move (four siblings behind a re-exporting façade); 23 of its definitions
were never named by a test. These pin the pure ones on hand-checkable inputs, each imported
from the sibling that OWNS it, which is also what makes a diff there select this file in
``ci_affected``.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch import annotation_collisions as facade
from kicad_mcp.authoring.sch.annotation_model import (
    AnnotationItem,
    _collides_with_any,
    _padded,
    _priority_for,
    _shifted_bbox,
    _sort_key,
)
from kicad_mcp.authoring.sch.annotation_parse import (
    _build_wire_endpoint_index,
    _build_wire_segments_list,
    _classify_textbox,
    _outward_from_wire,
    _outward_from_wire_interior,
    _segment_contains_interior_point,
    _unescape,
)
from kicad_mcp.authoring.sch.annotation_rewrite import _rewrite_wire_endpoint, rewrite_anchor


def _item(kind="label", uuid="u", anchor=(10.0, 20.0), bbox=(9.0, 19.0, 14.0, 21.0),
          pinned=False) -> AnnotationItem:
    return AnnotationItem(kind=kind, name="N", uuid=uuid, anchor=anchor, direction="right",
                          text_bbox=bbox, is_pinned=pinned)


# --- the façade still exposes every moved name ------------------------------------------

@pytest.mark.parametrize("name", ["AnnotationItem", "resolve_annotation_collisions",
                                  "collect_items_from_lines", "dedup_annotations_in_lines",
                                  "rewrite_anchor", "split_all_wires_through_pin_tips",
                                  "_resolve_one_item", "_bboxes_for_label_rotations",
                                  "ANNOTATION_CLEAR_RADIUS_MM", "KNOWN_KINDS"])
def test_the_facade_re_exports_the_moved_names(name):
    assert hasattr(facade, name), name


# --- annotation_model -------------------------------------------------------------------

def test_shifted_bbox_translates_by_the_anchor_delta():
    it = _item(anchor=(10.0, 20.0), bbox=(9.0, 19.0, 14.0, 21.0))
    assert _shifted_bbox(it, (12.5, 17.0)) == (11.5, 16.0, 16.5, 18.0)
    assert _shifted_bbox(it, (10.0, 20.0)) == (9.0, 19.0, 14.0, 21.0)


def test_padded_grows_every_side():
    assert _padded((0.0, 0.0, 2.0, 1.0), 0.5) == (-0.5, -0.5, 2.5, 1.5)


def test_collides_with_any_is_true_only_on_an_actual_overlap():
    obstacles = [(0.0, 0.0, 1.0, 1.0), (5.0, 5.0, 6.0, 6.0)]
    assert _collides_with_any((0.5, 0.5, 2.0, 2.0), obstacles)
    assert not _collides_with_any((2.0, 2.0, 3.0, 3.0), obstacles)
    assert not _collides_with_any((0.5, 0.5, 2.0, 2.0), [])


def test_priority_orders_power_first_and_an_unknown_kind_last():
    assert _priority_for("power_symbol") < _priority_for("hier_label") < _priority_for("label")
    assert _priority_for("global_label") == _priority_for("hier_label")
    assert _priority_for("some_new_kind") > _priority_for("dnp_callout")


def test_sort_key_puts_pinned_first_then_priority_then_uuid_then_index():
    label_a = _item("label", "a")
    label_b = _item("label", "b")
    power = _item("power_symbol", "z")
    pinned_label = _item("label", "zz", pinned=True)
    order = sorted([(0, label_b), (1, power), (2, label_a), (3, pinned_label)],
                   key=lambda p: _sort_key(*p))
    assert [it.uuid for _, it in order] == ["zz", "z", "a", "b"]
    assert _sort_key(0, label_a) < _sort_key(1, label_a)            # index is the last word


# --- annotation_parse -------------------------------------------------------------------

def test_unescape_inverts_the_emitters_escapes():
    assert _unescape(r'say \"hi\"\n\tback\\slash') == 'say "hi"\n\tback\\slash'


def test_classify_textbox_knows_only_the_dnp_callout():
    assert _classify_textbox("DNP") == "dnp_callout"
    assert _classify_textbox("dnp") == "free_text"
    assert _classify_textbox("careful") == "free_text"


_WIRE = "\t(wire\n\t\t(pts (xy 10.0000 20.0000) (xy 30.0000 20.0000))"


def test_wire_index_maps_each_end_to_the_other_and_skips_non_wires():
    blocks = [(4, _WIRE), (5, '\t(label "X"\n\t\t(at 1.0 2.0 0)')]
    idx = _build_wire_endpoint_index(blocks)
    assert idx == {(1000, 2000): (4, (30.0, 20.0)), (3000, 2000): (4, (10.0, 20.0))}
    assert _build_wire_segments_list(blocks) == [(4, (10.0, 20.0), (30.0, 20.0))]


def test_segment_interior_point_excludes_ends_and_off_line_points():
    p1, p2 = (0.0, 0.0), (10.0, 0.0)
    assert _segment_contains_interior_point(p1, p2, (5.0, 0.0))
    assert _segment_contains_interior_point(p1, p2, (5.0, 0.04))        # inside the tolerance
    assert not _segment_contains_interior_point(p1, p2, (5.0, 0.2))
    assert not _segment_contains_interior_point(p1, p2, (0.0, 0.0))      # an endpoint
    assert not _segment_contains_interior_point(p1, p2, (12.0, 0.0))     # beyond the segment
    assert not _segment_contains_interior_point(p1, (0.0, 0.01), (0.0, 0.005))  # degenerate


def test_outward_from_wire_points_from_the_pin_tip_to_the_label():
    idx = _build_wire_endpoint_index([(7, _WIRE)])
    out, wire, length, tip = _outward_from_wire((30.0, 20.0), idx)
    assert out == (1.0, 0.0) and wire == 7 and length == 20.0 and tip == (10.0, 20.0)
    assert _outward_from_wire((99.0, 99.0), idx) == (None, None, 0.0, None)


def test_outward_from_a_wire_interior_is_the_plus_90_perpendicular():
    segs = [(3, (0.0, 0.0), (10.0, 0.0))]
    assert _outward_from_wire_interior((4.0, 0.0), segs) == ((-0.0, 1.0), 3)
    assert _outward_from_wire_interior((4.0, 5.0), segs) == (None, None)


# --- annotation_rewrite -----------------------------------------------------------------

_LABEL = '\t(label "VOUT"\n\t\t(at 10.0000 20.0000 0)\n\t\t(effects\n\t\t\t(at 1.0000 2.0000 0))'


def test_rewrite_anchor_moves_only_the_first_at_and_optionally_the_rotation():
    moved = rewrite_anchor(_LABEL, (12.5, 21.25))
    assert "(at 12.5000 21.2500 0)" in moved and "(at 1.0000 2.0000 0)" in moved
    rotated = rewrite_anchor(_LABEL, (12.5, 21.25), new_rotation=180)
    assert "(at 12.5000 21.2500 180)" in rotated and "(at 1.0000 2.0000 0)" in rotated


def test_rewrite_anchor_leaves_a_second_same_level_at_clause_alone():
    """``count=1``: a block with two ``(at …)`` clauses at the SAME indentation (the form the
    pattern matches) moves only the first — the top-level anchor."""
    block = '\t(text "x"\n\t\t(at 1.0000 2.0000 0)\n\t\t(at 3.0000 4.0000 0)'
    out = rewrite_anchor(block, (9.0, 9.0))
    assert out.count("(at 9.0000 9.0000 0)") == 1 and "(at 3.0000 4.0000 0)" in out


def test_rewrite_wire_endpoint_moves_one_matching_end_only():
    out = _rewrite_wire_endpoint(_WIRE, (30.0, 20.0), (35.0, 20.0))
    assert "(xy 10.0000 20.0000) (xy 35.0000 20.0000)" in out
    assert _rewrite_wire_endpoint(_WIRE, (99.0, 99.0), (1.0, 1.0)) == _WIRE
    zero = "\t(wire\n\t\t(pts (xy 1.0000 1.0000) (xy 1.0000 1.0000))"
    assert _rewrite_wire_endpoint(zero, (1.0, 1.0), (2.0, 2.0)).count("(xy 2.0000 2.0000)") == 1
