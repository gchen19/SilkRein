"""Per-pin label-stub emission — shared helper across strategies.

The ``hier``, ``global``, and default ``label`` strategies inside
``sch_writer.build_sch`` all repeat the same five-step ritual for
each pin on the net:

1. Compute the stub endpoint via ``_label_clear_endpoint`` so the
   rendered label text bbox doesn't crash into a body.
2. Register the chosen text bbox into the running
   ``emitted_label_bboxes`` list so the NEXT pin's clear-endpoint
   call sees it as an obstacle.
3. Register the stub wire segment into ``emitted_label_stub_segments``
   so later detour searches dodge it.
4. Append a wire S-expression (pin → stub_end) and a label
   S-expression (anchored at stub_end).
5. If iterative refinement is on, record a dict so the post-pass
   refinement loop can re-place crowded labels.

That's ~50 lines per strategy × 3 strategies = ~150 duplicated lines.
This module collapses them into one helper. The kind-specific bit —
which label S-expression to emit, what UUID prefix to use, what
``kind`` to record — is selected by the ``kind`` parameter.

What this module deliberately does NOT own:

- ``_label_clear_endpoint``. The endpoint-search heuristic lives in
  ``sch_writer`` and is passed in as a callable. Moving it to a
  module would be a much larger surgery (~300 lines + collateral
  helpers) and isn't required for the deduplication win here.
- The ``drawn`` strategy's PER_PIN_LABEL fallback. It uses the same
  pattern but with a NoConnect special case for 1-pin auto-named
  nets; refactoring it through this helper is the next step.
- The ``power`` strategy. Power symbols + L-detour routing have
  enough strategy-specific machinery (PWR_FLAG candidate search,
  rail conventions, ``pwr_flag_deferred`` post-loop pass) that
  collapsing them into this helper would obscure more than it
  shares.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from silkroute.core.authoring.pcb.spec_model import PartSpec

from ..trace_solver import WireSegment
from .emit import (
    emit_global_label as _emit_global_label,
)
from .emit import (
    emit_hierarchical_label as _emit_hierarchical_label,
)
from .emit import (
    emit_label as _emit_label,
)
from .emit import (
    emit_wire_segment as _emit_wire_segment,
)
from .label_direction import (
    label_orientation_from_outward as _label_orientation_from_outward,
)
from .text_layout import annotation_text_bbox as _annotation_text_bbox
from .uuids import deterministic_uuid as _deterministic_uuid


def _unit_cardinal(v: tuple[float, float]) -> tuple[float, float]:
    """Snap a vector to the dominant cardinal unit vector."""
    vx, vy = v
    if abs(vx) >= abs(vy):
        return (1.0 if vx >= 0 else -1.0, 0.0)
    return (0.0, 1.0 if vy >= 0 else -1.0)


# UUID prefix per label kind. Stable across the refactor — the
# legacy code embedded these literals inside f-strings; we
# preserve them so emitted UUIDs are byte-identical.
_UUID_PREFIX_BY_KIND: dict[str, str] = {
    "label": "label",
    "hier": "hlabel",
    "global": "glabel",
}


@dataclass
class NetEmitContext:
    """Loop-invariant state threaded through every per-pin emission.

    Fields fall into three groups:

    - **Mutable accumulators** (``wires``, ``labels``,
      ``emitted_label_bboxes``, ``emitted_label_stub_segments``,
      ``iterative_emit_records``): lists owned by ``build_sch`` that
      this helper appends to in place. Same instance threaded across
      every pin so later pins see earlier pins' choices.
    - **Read-only inputs** (``solver_segments``, ``label_shift_obstacles``,
      ``honor_spec_positions``, ``use_iterative_emit_refinement``,
      ``pin_stub_length``): values that don't change between pins on
      the same sheet.
    - **Callables** (``label_clear_endpoint``, ``stub_stagger_for``):
      bound to ``build_sch`` closures. Passing them through the
      context keeps :func:`emit_per_pin_label_stub` free of import
      cycles back into ``sch_writer``.
    """
    # Mutable accumulators — appended in place.
    wires: list[str]
    labels: list[str]
    emitted_label_bboxes: list[tuple[float, float, float, float]]
    emitted_label_stub_segments: list[WireSegment]
    iterative_emit_records: list[dict[str, Any]]

    # Read-only inputs.
    solver_segments: list[WireSegment]
    label_shift_obstacles: list[tuple[float, float, float, float]]
    honor_spec_positions: Any  # True | False | "anchors_only"
    use_iterative_emit_refinement: bool
    pin_stub_length: float

    # Callables bound to build_sch state.
    label_clear_endpoint: Callable[..., tuple[float, float]]
    stub_stagger_for: Callable[[str, tuple[float, float]], float]

    # SR-542 net-merge guard: ``(a, b, net_name) -> bool``, true when the
    # segment would touch a pin tip on some other net. ``None`` (the
    # default, for callers that predate the guard) disables the check.
    foreign_pin_on_segment: Optional[
        Callable[[tuple[float, float], tuple[float, float], str], bool]
    ] = None


def _text_obstacles_for_clear_endpoint(
    context: NetEmitContext,
) -> Optional[list[tuple[float, float, float, float]]]:
    """Match the inline ``text_obstacles`` argument logic from
    ``build_sch``: pass the running ``emitted_label_bboxes`` list
    whenever spec positions aren't honored; otherwise pass None
    (legacy off-path)."""
    if context.honor_spec_positions is not True:
        return context.emitted_label_bboxes
    return None


def emit_per_pin_label_stub(
    *,
    net_name: str,
    ref: str,
    pad: str,
    pin_world: tuple[float, float],
    outward: tuple[float, float],
    justify: str,
    rotation_deg: float,
    own_ref_bbox: Optional[tuple[float, float, float, float]],
    kind: str,
    shape: Optional[str],
    context: NetEmitContext,
) -> tuple[float, float]:
    """Emit one stub-wire + label pair for ``(ref, pad)`` on ``net_name``.

    Mutates ``context.wires``, ``context.labels``,
    ``context.emitted_label_bboxes``,
    ``context.emitted_label_stub_segments``, and (when iterative
    refinement is enabled) ``context.iterative_emit_records``.

    Args:
        net_name: the net the wire + label carry.
        ref, pad: the pin being emitted on.
        pin_world: world ``(x, y)`` of the pin tip.
        outward: unit vector from the pin tip away from the body.
            Determines the default stub direction and feeds the
            iterative-emit record.
        justify: label justify (``"left"`` or ``"right"``).
        rotation_deg: rotation passed to ``hier`` and ``global``
            label emitters; ignored for plain ``label`` (KiCad
            renders ``(label …)`` at rot=0 always).
        own_ref_bbox: body bbox of ``ref``; passed to the clear-
            endpoint search as the "self" exclusion so the wire
            stub naturally touches its own pin without penalty.
        kind: one of ``"label"`` / ``"hier"`` / ``"global"``.
            Selects emit function, UUID prefix, and iterative-
            record ``kind`` field.
        shape: shape passed to hier / global label emitters
            (``"input"``, ``"output"``, ``"bidirectional"``, etc.).
            Required for ``hier`` / ``global``; ignored for
            ``"label"``.
        context: loop-invariant state.

    Returns:
        ``stub_end`` — the chosen ``(x, y)`` for the label anchor.
        Callers that need to do further geometric work (PWR_FLAG
        candidate search, e.g.) can read it; most callers ignore
        the return.
    """
    if kind not in _UUID_PREFIX_BY_KIND:
        raise ValueError(
            f"emit_per_pin_label_stub: kind must be one of "
            f"{sorted(_UUID_PREFIX_BY_KIND)}; got {kind!r}"
        )
    if kind in ("hier", "global") and shape is None:
        raise ValueError(
            f"emit_per_pin_label_stub: kind={kind!r} requires shape"
        )

    stub_end = context.label_clear_endpoint(
        pin_world, net_name, context.label_shift_obstacles,
        outward=outward,
        own_ref_bbox=own_ref_bbox,
        text_obstacles=_text_obstacles_for_clear_endpoint(context),
        existing_wires=(
            context.solver_segments + context.emitted_label_stub_segments
        ),
        base_stub_length=(
            context.pin_stub_length + context.stub_stagger_for(ref, outward)
        ),
        foreign_pin_on_segment=context.foreign_pin_on_segment,
    )

    # SR-542: the endpoint search may have switched the stub off the
    # requested axis to escape a net merge. The label's justify /
    # rotation were derived from the REQUESTED outward, so text on a
    # rescued stub would read back over the body it just escaped.
    # Re-derive both from the direction actually realized. No-op when
    # the search stayed on axis, which is every pre-SR-542 case.
    realized = (stub_end[0] - pin_world[0], stub_end[1] - pin_world[1])
    if (realized[0] * outward[0] + realized[1] * outward[1]) <= 0 and (
            abs(realized[0]) > 1e-9 or abs(realized[1]) > 1e-9):
        outward = _unit_cardinal(realized)
        justify, rotation_deg = _label_orientation_from_outward(outward)

    # Register the chosen text bbox so the NEXT pin's clear-endpoint
    # search sees it as an obstacle. Skip when spec positions are
    # honored (the legacy off-path) to preserve byte-equivalence.
    if context.honor_spec_positions is not True:
        context.emitted_label_bboxes.append(_annotation_text_bbox(
            net_name, stub_end, font_size_mm=1.27,
        ))

    # Phase 4d-trace-tighten-13: register this stub so any later
    # _label_clear_endpoint call (any branch) can dodge it via the
    # same _stub_crosses_wire predicate that already handles
    # solver_segments.
    context.emitted_label_stub_segments.append(WireSegment(
        a=pin_world, b=stub_end, net_name=net_name,
    ))

    uuid_prefix = _UUID_PREFIX_BY_KIND[kind]
    wire_uuid = _deterministic_uuid(
        f"wire/{uuid_prefix}/{net_name}/{ref}/{pad}",
    )
    label_uuid = _deterministic_uuid(
        f"{uuid_prefix}/{net_name}/{ref}/{pad}",
    )

    wire_idx = len(context.wires)
    context.wires.append(_emit_wire_segment(pin_world, stub_end, wire_uuid))

    label_idx = len(context.labels)
    if kind == "label":
        context.labels.append(_emit_label(
            net_name, stub_end, label_uuid, justify=justify,
        ))
    elif kind == "hier":
        context.labels.append(_emit_hierarchical_label(
            net_name, stub_end, label_uuid,
            shape=shape, rotation_deg=rotation_deg, justify=justify,
        ))
    else:  # global
        context.labels.append(_emit_global_label(
            net_name, stub_end, label_uuid,
            shape=shape, rotation_deg=rotation_deg, justify=justify,
        ))

    if context.use_iterative_emit_refinement:
        record: dict[str, Any] = {
            "net": net_name, "ref": ref, "pad": pad,
            "pin_world": pin_world, "outward": outward,
            "wire_idx": wire_idx, "label_idx": label_idx,
            "anchor": stub_end, "justify": justify,
            "kind": kind,
            "wire_uuid": wire_uuid,
            "label_uuid": label_uuid,
        }
        if kind in ("hier", "global"):
            record["shape"] = shape
            record["rotation_deg"] = rotation_deg
        context.iterative_emit_records.append(record)

    return stub_end
