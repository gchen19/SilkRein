"""SR-586 — a ``Primitive`` can co-plan its own parts' Reference/Value captions.

``Geometry.annotation_hints`` existed and the serializer honored it, but the only
producers were non-``Primitive`` planners writing ``geometry`` directly (``comb``,
and the ``stat_fanout``/``lane_arbiter`` lever hint dicts spliced in by glue). A
motif pose therefore had no say over where its own captions landed — the
serializer's generic occupancy search placed them, blind to the corridor the pose
had just claimed. That is the measured blocker behind SR-396's deferred pose:
padding ``pose_corridor``'s occupancy pool for captions merely RELOCATES the pose
into a slot where its own power stub pierces its own glyph.

These tests pin the seam itself — the plumbing along
``LocalLayout → TemplateApplication → Geometry`` — plus the two properties that
make it safe to land ahead of any consumer: it is **default-empty** (no
registered motif emits hints, so every corpus emission is byte-identical) and
its **precedence with the lever hint dicts is defined**, not incidental.
"""
from __future__ import annotations

import contextlib

import pytest

from kicad_mcp.authoring.sch_gd.ir import Geometry, LocalLayout, PinRef
from kicad_mcp.authoring.sch_gd.layer2_templates import primitive as prim_mod
from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import (
    Match,
    TemplateApplication,
    TemplateContext,
    apply_templates,
)

# The established hint shape: OFFSETS from the part's at_mm, so a hint survives
# _translate_geometry's page-centering. {ref: ((rdx, rdy, rjust), (vdx, vdy, vjust))}
_HINT = ((-2.54, -1.27, "right"), (-2.54, 1.27, "right"))
_HINT2 = ((3.81, -1.27, "left"), (3.81, 1.27, "left"))


# --- the dataclass fields exist and default to empty ------------------------

def test_local_layout_carries_annotation_hints_defaulting_empty():
    assert LocalLayout().annotation_hints == {}


def test_template_application_carries_annotation_hints_defaulting_empty():
    assert TemplateApplication().annotation_hints == {}


# --- Geometry.merge_local (the direct composition path) ---------------------

def test_geometry_merge_local_folds_annotation_hints():
    g = Geometry()
    g.merge_local(LocalLayout(annotation_hints={"R1": _HINT}))
    assert g.annotation_hints == {"R1": _HINT}


def test_geometry_merge_local_is_a_noop_for_a_hintless_motif():
    """Byte-identity by construction for every motif registered today."""
    g = Geometry()
    g.merge_local(LocalLayout(placed_parts={"R1": ((10.0, 20.0), 0.0)}))
    assert g.annotation_hints == {}


# --- apply_templates (the glue composition path) ----------------------------

class _StubPrimitive:
    """A minimal Primitive that emits nothing but a caption hint."""

    def __init__(self, name: str, ref: str, hint):
        self.name, self._ref, self._hint = name, ref, hint

    def detect(self, ctx):
        return [Match(primitive_name=self.name, anchor=PinRef(self._ref, "1"),
                      member_refs=(self._ref,))]

    def emit(self, match, ctx):
        return LocalLayout(annotation_hints={self._ref: self._hint})


@pytest.fixture
def _empty_ctx():
    return TemplateContext(circuit=None, catalog=None, part_at={},
                           pin_world=lambda r, p: None, symbol_of=lambda r: None)


@pytest.fixture
def _isolated_registry():
    """Swap PRIMITIVES for the duration — never mutate the real registry."""
    saved = list(prim_mod.PRIMITIVES)
    prim_mod.PRIMITIVES.clear()
    try:
        yield prim_mod.PRIMITIVES
    finally:
        prim_mod.PRIMITIVES[:] = saved


def test_apply_templates_merges_a_primitives_annotation_hints(
        _isolated_registry, _empty_ctx):
    _isolated_registry.append(_StubPrimitive("stub", "R1", _HINT))
    app = apply_templates(_empty_ctx)
    assert app.annotation_hints == {"R1": _HINT}


def test_a_later_motif_wins_a_contested_ref(_isolated_registry, _empty_ctx):
    """Same last-writer-wins resolution ``position_overrides`` already uses, so a
    motif that repositions a part can also restate that part's captions."""
    _isolated_registry.append(_StubPrimitive("first", "R1", _HINT))
    _isolated_registry.append(_StubPrimitive("second", "R1", _HINT2))
    app = apply_templates(_empty_ctx)
    assert app.annotation_hints == {"R1": _HINT2}


# --- default-empty across the real registry ---------------------------------

@pytest.mark.parametrize("fx", ["four_sided_chip", "crystal_load_caps", "opamp_inverter"])
def test_no_registered_motif_emits_hints_today(fx):
    """The byte-identity guarantee this change ships on: the real registry, over
    real fixtures (including motif-heavy ones), contributes nothing to
    ``geometry.annotation_hints``. When a pose starts emitting hints (SR-396) this
    test is the deliberate place to record it."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.geometry import pin_world_position
    from kicad_mcp.authoring.sch_gd._util import _assign_extra_units, _catalog_for
    from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec

    spec = load_spec(fx)
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circuit.parts}
    with contextlib.suppress(Exception):
        _assign_extra_units(parts, circuit, catalog)

    def pin_world(ref, pad):
        p = parts.get(ref)
        if p is None:
            return None
        try:
            return pin_world_position(p, pad, catalog)
        except Exception:
            return None

    ctx = TemplateContext(circuit=circuit, catalog=catalog, part_at=parts,
                          pin_world=pin_world,
                          symbol_of=lambda r: parts[r].symbol if r in parts else None)
    app = apply_templates(ctx)
    assert app.recognizers_tried > 0, "registry did not run — the assertion below is vacuous"
    assert app.annotation_hints == {}


# --- the serializer honors a hint that arrives this way ---------------------

def test_a_motif_hint_reaches_the_serializer_override_map():
    """End of the seam: the offsets are reconstructed against the part's at_mm
    into the absolute anchors the annotation placer emits."""
    from kicad_mcp.authoring.sch_gd.serialize import _annotation_overrides

    class _Part:
        at_mm = (100.0, 50.0)
        rotation_deg = 0.0
        ref = "R1"

    g = Geometry()
    g.merge_local(LocalLayout(annotation_hints={"R1": _HINT}))
    overrides = _annotation_overrides({"R1": _Part()}, None, g, [])

    assert "R1" in overrides, "a motif-emitted hint never reached the placer"
    (rx, ry, rj), (vx, vy, vj) = overrides["R1"]
    assert (rx, ry, rj) == (100.0 - 2.54, 50.0 - 1.27, "right")
    assert (vx, vy, vj) == (100.0 - 2.54, 50.0 + 1.27, "right")
