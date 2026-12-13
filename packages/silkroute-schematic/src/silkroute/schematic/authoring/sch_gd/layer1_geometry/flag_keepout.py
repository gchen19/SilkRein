"""SR-2434 — the outline a single-pin FLAG will occupy, reserved before the wires are routed.

A net with one pin on the sheet is drawn as a port label at that pin, and on a sub-sheet
of a hierarchy a cross-sheet net's port is a ``global_label`` / ``hierarchical_label``
(``Geometry.hex_label_nets``, SR-1293): a hex outline 3.35 mm longer than the text, drawn
from the pin tip outward. The label is placed AFTER the hop router has run
(``_stage_port_labels``), so the router never saw it, and a neighbouring pin's escape —
one grid off the pin column, then along it — ran straight through the outline. Measured
on the four ``tests/datasets/cross_sheet`` fixtures: ``wire_across_label_flag`` on 4 of
9 sub-sheets (two_sheet_signal_clean sheet_a/b, mixed_local_and_global sheet_a/b), the
flat build of the same spec clean. The port's slide could not repair it either: its stub
to any standoff would cross the same wire, so the flag stayed at the pin.

This module predicts that outline — the port at its pin (``k=0`` of
``_slide_clear_anchor``) and one stub out (``k=1``, the single-pin minimum), text growing
outward as ``_justify_rotation_for_outward`` poses it, sized by the same scorer-faithful
``_port_label_bbox`` the slide clears — and the hop router takes it as an obstacle for
every OTHER net. Only hex nets: a plain port label's text is priced by the pairwise
rule (``label_over_foreign_wire``), and on a single-sheet build ``hex_label_nets`` is
empty, so that emit is byte-identical.
"""
from __future__ import annotations

import math

from .port_label import _PORT_STUB_MM, _justify_rotation_for_outward, _port_label_bbox

_XY = tuple[float, float]
_BBox = tuple[float, float, float, float]

#: Slide steps whose outline is reserved: at the pin, and one port stub out.
_RESERVED_STEPS = (0.0, _PORT_STUB_MM)


def _union(a: _BBox, b: _BBox) -> _BBox:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def single_pin_flag_keepouts(circuit, net_render: dict, hex_nets, pin_xy, pin_outward,
                             ) -> dict[str, _BBox]:
    """``{net: bbox}`` for every net of ``hex_nets`` rendered as a LABEL with exactly one
    resolvable pin on the sheet: the outline its flag will occupy at the pin and one stub
    out. Empty when ``hex_nets`` is (every single-sheet build)."""
    out: dict[str, _BBox] = {}
    hex_nets = frozenset(hex_nets or ())
    if not hex_nets:
        return out
    for net in circuit.nets:
        if net.name not in hex_nets or net_render.get(net.name) != "label":
            continue
        pins = [(r, pad) for r, pad in net.nodes if pin_xy(r, pad) is not None]
        if len(pins) != 1:
            continue
        r, pad = pins[0]
        tip = pin_xy(r, pad)
        outward = pin_outward(r, pad)
        if tip is None or outward is None:
            continue
        justify, rot = _justify_rotation_for_outward(outward)
        bb = None
        for step in _RESERVED_STEPS:
            anchor = (tip[0] + outward[0] * step, tip[1] + outward[1] * step)
            box = _port_label_bbox(net.name, anchor, rot, justify, hex_nets)
            bb = box if bb is None else _union(bb, box)
        out[net.name] = bb
    return out


#: Key prefix of a flag outline when it rides in a ref-keyed body dict.
FLAG_REF_PREFIX = "__flag__"


def with_flag_keepouts(ref_bboxes: dict, geometry) -> dict:
    """``ref_bboxes`` plus ``geometry.flag_keepouts`` under ``__flag__<net>`` keys — for
    the passes that take their obstacles as a ref-keyed body dict. A pseudo-ref is in no
    net's member set, so the outline is foreign to every run. The same dict object when
    there is nothing to add."""
    flags = getattr(geometry, "flag_keepouts", None) or {}
    if not flags:
        return ref_bboxes
    return {**ref_bboxes, **{FLAG_REF_PREFIX + net: bb for net, bb in flags.items()}}


_GRID_MM = 1.27


def flag_escape_lengths(geometry) -> tuple[float, ...]:
    """The pin-escape legs the hygiene reroute tries (``wire_cleanup.reroute_dirty_hops``):
    the one grid step it always tried and, when the sheet has flag outlines, the grid
    multiple that clears the longest of them — a run leaving a pin beside a flag has to
    get past the flag's far end before it can turn, and a one-step escape turns inside
    it. ``(1.27,)`` on a sheet without flags, which is every single-sheet build."""
    flags = getattr(geometry, "flag_keepouts", None) or {}
    if not flags:
        return (_GRID_MM,)
    depth = max(max(bb[2] - bb[0], bb[3] - bb[1]) for bb in flags.values())
    return (_GRID_MM, math.ceil(depth / _GRID_MM - 1e-9) * _GRID_MM)
