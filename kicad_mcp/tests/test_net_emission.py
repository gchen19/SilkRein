"""Seam 2 — per-pin label-stub emission unit tests.

Atomic tests for :func:`emit_per_pin_label_stub` and the
:class:`NetEmitContext` accumulator pattern. These exercise the
deduplicated emission helper in isolation — no ``build_project``,
no ERC, no rendering, no ``.kicad_sch`` on disk.

Before Seam 2, the same ~50-line stub-wire + label sequence was
copy-pasted across the ``hier`` / ``global`` / default ``label``
strategy branches inside ``sch_writer.build_sch``. Each instance
had to track wire_idx / label_idx / iterative-record bookkeeping
by hand. A regression in one branch (forgotten append, wrong
``kind`` field, drifted UUID prefix) would only show up in the
end-to-end audit fixtures that exercise that specific strategy.

These tests pin the contract per strategy kind so a kind-specific
regression trips here in ~ms rather than in a full build_project.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch.net_emission import (
    NetEmitContext,
    emit_per_pin_label_stub,
)
from kicad_mcp.authoring.trace_solver import WireSegment


# --- Test scaffolding -------------------------------------------------------


def _stub_clear_endpoint(
    pin_world, label_text, body_bboxes, *, outward, own_ref_bbox=None,
    text_obstacles=None, existing_wires=None,
    base_stub_length=5.08,
    font_size_mm=1.27, foreign_pin_on_segment=None,
):
    """Test double for ``_label_clear_endpoint``: emit a stub
    exactly ``base_stub_length`` mm along ``outward``. Lets tests
    assert on geometry without depending on the real endpoint
    search heuristic.

    ``foreign_pin_on_segment`` (SR-542) is accepted and ignored: this
    double bypasses the endpoint search entirely, so there is no
    candidate segment to reject. ``None`` mirrors the real
    signature's own default, where it means "no foreign-pin check".
    """
    return (
        pin_world[0] + outward[0] * base_stub_length,
        pin_world[1] + outward[1] * base_stub_length,
    )


def _no_stagger(ref: str, outward: tuple[float, float]) -> float:
    """Test double for ``_stub_stagger_for``: no stagger so the stub
    endpoints land at exactly ``base_stub_length`` along outward."""
    return 0.0


def _make_context(*, use_iterative_emit_refinement: bool = False) -> NetEmitContext:
    """Build a fresh NetEmitContext with empty accumulators + test
    doubles for the two callables. Each test gets its own context;
    accumulator lists are owned by the test."""
    return NetEmitContext(
        wires=[],
        labels=[],
        emitted_label_bboxes=[],
        emitted_label_stub_segments=[],
        iterative_emit_records=[],
        solver_segments=[],
        label_shift_obstacles=[],
        honor_spec_positions=False,
        use_iterative_emit_refinement=use_iterative_emit_refinement,
        pin_stub_length=5.08,
        label_clear_endpoint=_stub_clear_endpoint,
        stub_stagger_for=_no_stagger,
    )


# --- 1. Stub endpoint geometry ----------------------------------------------


def test_label_kind_emits_one_wire_and_one_label():
    """``kind="label"`` appends exactly one entry to each
    accumulator. No iterative record is created when refinement
    is off."""
    ctx = _make_context()
    stub_end = emit_per_pin_label_stub(
        net_name="SIG", ref="R1", pad="1",
        pin_world=(10.0, 20.0),
        outward=(1.0, 0.0), justify="left", rotation_deg=0.0,
        own_ref_bbox=None,
        kind="label", shape=None,
        context=ctx,
    )
    assert stub_end == (15.08, 20.0)
    assert len(ctx.wires) == 1
    assert len(ctx.labels) == 1
    assert len(ctx.emitted_label_stub_segments) == 1
    assert ctx.iterative_emit_records == []


def test_stub_segment_carries_net_name():
    """The registered stub segment must carry the net name so
    later detour calls' :class:`WireSegment` filtering by net
    works."""
    ctx = _make_context()
    emit_per_pin_label_stub(
        net_name="SIG_A", ref="R1", pad="1",
        pin_world=(10.0, 20.0),
        outward=(1.0, 0.0), justify="left", rotation_deg=0.0,
        own_ref_bbox=None,
        kind="label", shape=None,
        context=ctx,
    )
    seg = ctx.emitted_label_stub_segments[0]
    assert isinstance(seg, WireSegment)
    assert seg.net_name == "SIG_A"
    assert seg.a == (10.0, 20.0)
    assert seg.b == (15.08, 20.0)


def test_subsequent_pins_see_earlier_text_bboxes():
    """When ``honor_spec_positions`` is False, each pin's chosen
    text bbox is appended to ``emitted_label_bboxes`` so the NEXT
    pin's clear-endpoint search sees it as an obstacle."""
    ctx = _make_context()
    # First pin.
    emit_per_pin_label_stub(
        net_name="SIG", ref="R1", pad="1",
        pin_world=(10.0, 20.0),
        outward=(1.0, 0.0), justify="left", rotation_deg=0.0,
        own_ref_bbox=None,
        kind="label", shape=None,
        context=ctx,
    )
    bboxes_after_first = list(ctx.emitted_label_bboxes)
    assert len(bboxes_after_first) == 1
    # Second pin.
    emit_per_pin_label_stub(
        net_name="SIG", ref="R2", pad="1",
        pin_world=(30.0, 20.0),
        outward=(1.0, 0.0), justify="left", rotation_deg=0.0,
        own_ref_bbox=None,
        kind="label", shape=None,
        context=ctx,
    )
    assert len(ctx.emitted_label_bboxes) == 2


# --- 2. Strategy kind dispatch ----------------------------------------------


def test_hier_kind_emits_hierarchical_label_sexpr():
    """``kind="hier"`` produces a ``(hierarchical_label …)``
    S-expression — distinguishable from plain ``(label …)`` and
    ``(global_label …)`` by the leading token."""
    ctx = _make_context()
    emit_per_pin_label_stub(
        net_name="SIG_HIER", ref="U1", pad="1",
        pin_world=(10.0, 20.0),
        outward=(1.0, 0.0), justify="left", rotation_deg=90.0,
        own_ref_bbox=None,
        kind="hier", shape="input",
        context=ctx,
    )
    label_text = ctx.labels[0]
    assert label_text.lstrip().startswith("(hierarchical_label"), label_text


def test_global_kind_emits_global_label_sexpr():
    """``kind="global"`` produces ``(global_label …)``."""
    ctx = _make_context()
    emit_per_pin_label_stub(
        net_name="VCC", ref="U1", pad="1",
        pin_world=(10.0, 20.0),
        outward=(1.0, 0.0), justify="left", rotation_deg=0.0,
        own_ref_bbox=None,
        kind="global", shape="bidirectional",
        context=ctx,
    )
    label_text = ctx.labels[0]
    assert label_text.lstrip().startswith("(global_label"), label_text


def test_label_kind_emits_plain_label_sexpr():
    """``kind="label"`` produces plain ``(label …)`` — distinct
    from the cross-sheet variants."""
    ctx = _make_context()
    emit_per_pin_label_stub(
        net_name="SIG", ref="R1", pad="1",
        pin_world=(10.0, 20.0),
        outward=(1.0, 0.0), justify="left", rotation_deg=0.0,
        own_ref_bbox=None,
        kind="label", shape=None,
        context=ctx,
    )
    label_text = ctx.labels[0]
    stripped = label_text.lstrip()
    assert stripped.startswith("(label"), label_text
    assert not stripped.startswith("(hierarchical_label")
    assert not stripped.startswith("(global_label")


def test_uuid_prefix_differs_per_kind():
    """Wire UUIDs are deterministic — derived from
    ``f"wire/{prefix}/{net}/{ref}/{pad}"``. The same net+pin
    emitted as ``label`` vs ``hier`` vs ``global`` must yield
    three distinct UUIDs so a fixture round-trip can't accidentally
    merge them."""
    pins = ("SIG", "R1", "1", (10.0, 20.0))
    uuids: set[str] = set()
    for kind, shape in [
        ("label", None),
        ("hier", "input"),
        ("global", "bidirectional"),
    ]:
        ctx = _make_context()
        emit_per_pin_label_stub(
            net_name=pins[0], ref=pins[1], pad=pins[2],
            pin_world=pins[3],
            outward=(1.0, 0.0), justify="left", rotation_deg=0.0,
            own_ref_bbox=None,
            kind=kind, shape=shape,
            context=ctx,
        )
        wire = ctx.wires[0]
        uuids.add(wire)
    assert len(uuids) == 3, "label/hier/global must produce distinct UUIDs"


# --- 3. Iterative-emit records ----------------------------------------------


def test_iterative_record_omitted_when_refinement_off():
    """The iterative-refinement post-pass is opt-in. When off,
    no record is tracked — keeps the legacy-byte canaries
    byte-identical."""
    ctx = _make_context(use_iterative_emit_refinement=False)
    emit_per_pin_label_stub(
        net_name="SIG", ref="R1", pad="1",
        pin_world=(10.0, 20.0),
        outward=(1.0, 0.0), justify="left", rotation_deg=0.0,
        own_ref_bbox=None,
        kind="label", shape=None,
        context=ctx,
    )
    assert ctx.iterative_emit_records == []


def test_iterative_record_captures_indices_and_kind():
    """When refinement is on, each emission appends a record whose
    ``wire_idx`` / ``label_idx`` point at the just-appended entries
    in ``wires`` / ``labels``. Downstream ``_drc_place_labels``
    uses those indices to re-place the label in place."""
    ctx = _make_context(use_iterative_emit_refinement=True)
    emit_per_pin_label_stub(
        net_name="SIG", ref="R1", pad="1",
        pin_world=(10.0, 20.0),
        outward=(1.0, 0.0), justify="left", rotation_deg=0.0,
        own_ref_bbox=None,
        kind="label", shape=None,
        context=ctx,
    )
    assert len(ctx.iterative_emit_records) == 1
    rec = ctx.iterative_emit_records[0]
    assert rec["net"] == "SIG"
    assert rec["ref"] == "R1"
    assert rec["pad"] == "1"
    assert rec["kind"] == "label"
    assert rec["wire_idx"] == 0
    assert rec["label_idx"] == 0
    assert rec["anchor"] == (15.08, 20.0)
    # plain label kind doesn't carry shape / rotation_deg.
    assert "shape" not in rec


def test_iterative_record_for_hier_includes_shape_and_rotation():
    """Hier / global records carry ``shape`` and ``rotation_deg``
    so the refinement loop can re-emit the label with its original
    cross-sheet directional shape."""
    ctx = _make_context(use_iterative_emit_refinement=True)
    emit_per_pin_label_stub(
        net_name="SIG_HIER", ref="U1", pad="3",
        pin_world=(10.0, 20.0),
        outward=(0.0, 1.0), justify="left", rotation_deg=90.0,
        own_ref_bbox=None,
        kind="hier", shape="output",
        context=ctx,
    )
    rec = ctx.iterative_emit_records[0]
    assert rec["kind"] == "hier"
    assert rec["shape"] == "output"
    assert rec["rotation_deg"] == 90.0


# --- 4. Validation ----------------------------------------------------------


def test_unknown_kind_raises():
    ctx = _make_context()
    with pytest.raises(ValueError, match="kind must be one of"):
        emit_per_pin_label_stub(
            net_name="SIG", ref="R1", pad="1",
            pin_world=(10.0, 20.0),
            outward=(1.0, 0.0), justify="left", rotation_deg=0.0,
            own_ref_bbox=None,
            kind="bogus", shape=None,
            context=ctx,
        )


def test_hier_without_shape_raises():
    ctx = _make_context()
    with pytest.raises(ValueError, match="requires shape"):
        emit_per_pin_label_stub(
            net_name="SIG", ref="R1", pad="1",
            pin_world=(10.0, 20.0),
            outward=(1.0, 0.0), justify="left", rotation_deg=0.0,
            own_ref_bbox=None,
            kind="hier", shape=None,
            context=ctx,
        )


def test_global_without_shape_raises():
    ctx = _make_context()
    with pytest.raises(ValueError, match="requires shape"):
        emit_per_pin_label_stub(
            net_name="VCC", ref="R1", pad="1",
            pin_world=(10.0, 20.0),
            outward=(1.0, 0.0), justify="left", rotation_deg=0.0,
            own_ref_bbox=None,
            kind="global", shape=None,
            context=ctx,
        )
