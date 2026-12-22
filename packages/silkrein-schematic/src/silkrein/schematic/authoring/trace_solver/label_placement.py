"""Phase 4d-trace-4 — Smart net-label placement.

Decides which nets need ``(label …)`` blocks emitted and where each
label anchors. Replaces the per-pin-label convention when
``use_trace_solver=True``.

# Ported from tscircuit/schematic-trace-solver (MIT — see THIRD_PARTY_NOTICES.md)
# Original: lib/solvers/NetLabelPlacementSolver/SingleNetLabelPlacementSolver.ts
#           + anchors.ts + geometry.ts + collisions.ts.
# We port the rule structure (per-net policy + cardinal-direction
# scan) — not the TypeScript code itself, which uses different
# coordinate conventions and a different geometry library.

Rules (in order, first match wins) per the strategy doc § 4d-trace-4:

| Net type | Treatment |
|---|---|
| Cross-sheet | ``PER_PIN_LABEL`` — existing hier/global label per sheet. |
| Net with ``purpose`` / ``criticality`` annotation | ``SINGLE_LABEL`` — author intent always visible. |
| Power net (``GND``, ``+V*``, ``VCC``) | ``POWER_SYMBOLS_ONLY`` if MST routed all pins via a power-symbol Steiner; else ``SINGLE_LABEL``. |
| Single-sheet, ≤ 3 pins, MST drew all edges | ``NO_LABEL`` — wire is the connectivity. |
| Single-sheet, > 3 pins OR MST didn't cover | ``SINGLE_LABEL`` — one label at endpoint farthest from cluster centroid. |
| Skipped net (1 pin, etc.) | ``PER_PIN_LABEL`` — legacy fallback. |

Decision #4 of the strategy doc: drawn-vs-labeled is decided per-net,
not per-pin. The exceptions to the per-net rule are:
- ``purpose`` / ``criticality`` always label (author intent).
- ``PER_PIN_LABEL`` is the legacy (skipped / cross-sheet) fallback.

Decision #6: pure + deterministic. ``decide_labels`` takes its
inputs, returns a list of ``LabelDecision`` in net-name order, no
mutation, no I/O.
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass
from enum import Enum
from typing import Optional

from .mst_pair_solver import _is_power_net
from .types import MstSolution, PinAnchor, WireSegment


class LabelPolicy(Enum):
    """Per-net label-emission policy.

    - ``NO_LABEL``: wire is the connectivity; no ``(label …)`` block.
    - ``SINGLE_LABEL``: emit one ``(label …)`` at ``LabelDecision.anchor``
      facing ``LabelDecision.direction``.
    - ``POWER_SYMBOLS_ONLY``: per-pin power symbols suffice (existing
      emission); no per-net label.
    - ``PER_PIN_LABEL``: legacy fallback — every pin gets its own
      label / hierarchical_label / global_label (cross-sheet, skipped
      nets, etc.).
    """
    NO_LABEL = "no_label"
    SINGLE_LABEL = "single_label"
    POWER_SYMBOLS_ONLY = "power_symbols_only"
    PER_PIN_LABEL = "per_pin_label"


# Cardinal directions for label anchoring. ``"x+"`` means the label
# extends in the +X direction from its anchor (justify-left points
# rightward). Names mirror tscircuit's ``availableFacingDirections``.
_DIRECTIONS: tuple[str, ...] = ("x+", "x-", "y+", "y-")
_DIR_VECTORS: dict[str, tuple[float, float]] = {
    "x+": (1.0, 0.0),
    "x-": (-1.0, 0.0),
    "y+": (0.0, 1.0),
    "y-": (0.0, -1.0),
}

# Estimated rendered text bbox per character. KiCad default font at
# size 1.27mm renders at roughly ``1.0mm`` per character width plus
# 1.5mm height. Rough but conservative — we'd rather over-budget the
# bbox and pick a slightly worse direction than emit a label that
# clips a body.
_LABEL_CHAR_WIDTH_MM = 1.0
_LABEL_HEIGHT_MM = 1.6
_LABEL_PADDING_MM = 0.5  # extra margin around the bbox


@dataclass(frozen=True)
class LabelDecision:
    """Per-net label-emission decision.

    ``anchor`` and ``direction`` are populated when ``policy`` is
    ``SINGLE_LABEL`` (or rarely a ``POWER_SYMBOLS_ONLY`` fallback);
    otherwise ``None``.
    """
    net_name: str
    policy: LabelPolicy
    anchor: Optional[tuple[float, float]] = None
    direction: Optional[str] = None


def _label_bbox(
    anchor: tuple[float, float], direction: str, text_len: int,
) -> tuple[float, float, float, float]:
    """Estimated rendered bounding box for a ``(label "<net>")`` block.

    ``direction`` is the cardinal the text extends along from
    ``anchor``. Anchor is the wire-end the label clips to (justify-
    left convention — the leftmost char of the rendered text sits at
    the anchor when direction is ``"x+"``, rotated 90/180/270 for the
    other cardinals).
    """
    width = max(text_len, 1) * _LABEL_CHAR_WIDTH_MM + _LABEL_PADDING_MM
    height = _LABEL_HEIGHT_MM + _LABEL_PADDING_MM
    ax, ay = anchor
    if direction == "x+":
        return (ax, ay - height / 2, ax + width, ay + height / 2)
    if direction == "x-":
        return (ax - width, ay - height / 2, ax, ay + height / 2)
    if direction == "y+":
        return (ax - height / 2, ay, ax + height / 2, ay + width)
    if direction == "y-":
        return (ax - height / 2, ay - width, ax + height / 2, ay)
    raise ValueError(f"unknown direction {direction!r}")


def _bbox_overlaps(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> bool:
    """Axis-aligned rectangle overlap (inclusive boundaries shrunk
    slightly so a label kissing a body edge isn't flagged)."""
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    eps = 0.01
    return (
        ax0 + eps < bx1 - eps
        and ax1 - eps > bx0 + eps
        and ay0 + eps < by1 - eps
        and ay1 - eps > by0 + eps
    )


def _try_directions(
    anchor: tuple[float, float],
    text_len: int,
    obstacle_bboxes: list[tuple[float, float, float, float]],
    preferred_first: str = "x+",
) -> Optional[str]:
    """Pick the first cardinal direction whose label bbox is clear.

    ``preferred_first`` puts a hint at the head of the candidate list
    (typically the anchor pin's outward direction). Returns ``None``
    when all 4 cardinals collide — caller decides whether to warn /
    fall back.
    """
    seen: set[str] = set()
    ordered: list[str] = []
    for d in (preferred_first, *_DIRECTIONS):
        if d in seen:
            continue
        if d not in _DIR_VECTORS:
            continue
        seen.add(d)
        ordered.append(d)
    for d in ordered:
        bb = _label_bbox(anchor, d, text_len)
        if not any(_bbox_overlaps(bb, ob) for ob in obstacle_bboxes):
            return d
    return None


def _outward_direction_code(outward: tuple[float, float]) -> str:
    """Map a unit-ish outward vector to one of the 4 cardinals.

    Picks the dominant axis. Ties break to ``"x+"`` for stability
    (matches the legacy emitter's "stub goes right" default).
    """
    ox, oy = outward
    if abs(ox) >= abs(oy):
        return "x+" if ox >= 0 else "x-"
    return "y+" if oy >= 0 else "y-"


def _farthest_endpoint_from_centroid(
    segments: list[WireSegment], net_name: str,
) -> Optional[tuple[float, float]]:
    """Return the wire endpoint farthest from the per-net centroid.

    "Endpoint" means an endpoint shared by exactly one segment of
    this net — i.e. a leaf of the wire chain. For a 2-segment L the
    two leaves are the polyline's first and last vertices; for an MST
    with internal junctions the leaves are the chain's actual
    extremities (which is what the strategy doc means by "endpoint
    farthest from cluster centroid").
    """
    net_segs = [s for s in segments if s.net_name == net_name]
    if not net_segs:
        return None

    # Count occurrences of each rounded coord. An endpoint touched by
    # more than one segment is an interior junction; one that's
    # touched only once is a leaf.
    def _q(p: tuple[float, float]) -> tuple[int, int]:
        return (int(round(p[0] * 100)), int(round(p[1] * 100)))

    counts: dict[tuple[int, int], int] = {}
    rep: dict[tuple[int, int], tuple[float, float]] = {}
    for s in net_segs:
        for p in (s.a, s.b):
            k = _q(p)
            counts[k] = counts.get(k, 0) + 1
            rep[k] = p

    leaves = [rep[k] for k, c in counts.items() if c == 1]
    if not leaves:
        # Pure cycle (shouldn't happen for an MST tree, but defensive).
        # Fall back to all unique endpoints.
        leaves = list(rep.values())

    # Centroid over ALL endpoints touched by this net (includes
    # interior junctions — that's the geometric "cluster centroid").
    all_pts = list(rep.values())
    cx = sum(p[0] for p in all_pts) / len(all_pts)
    cy = sum(p[1] for p in all_pts) / len(all_pts)

    # Pick the leaf farthest from centroid; tie-break by
    # (lower-y, lower-x) for deterministic output.
    leaves.sort(key=lambda p: (
        -((p[0] - cx) ** 2 + (p[1] - cy) ** 2),
        p[1], p[0],
    ))
    return leaves[0]


def _net_pin_count_on_sheet(
    net,
    pin_anchors: dict[tuple[str, str], PinAnchor],
) -> int:
    """How many of this net's nodes are resolvable on this sheet?

    A node whose ``(ref, pad)`` isn't in ``pin_anchors`` lives on
    another sheet — don't count it for the "≤ 3 pins" rule.
    """
    count = 0
    for (ref, pad) in net.nodes:
        if (ref, pad) in pin_anchors:
            count += 1
    return count


def _has_explicit_intent(net) -> bool:
    """Author intent annotations that force a label."""
    purpose = getattr(net, "purpose", None)
    if purpose is not None and str(purpose).strip():
        return True
    crit = getattr(net, "criticality", None)
    if crit is not None and str(crit).strip():
        return True
    return False


def _power_symbol_routed(
    net_name: str,
    edges_per_net: dict[str, list],
) -> bool:
    """Did the MST connect at least one ``#PWR_*`` Steiner anchor?

    Power-symbol anchors carry ``ref`` like ``#PWR_<seed>`` (Decision
    #2 of the strategy doc — see ``mst_pair_solver``). When the MST
    used at least one of them, every pin reaches a power symbol via
    the wire chain → ``POWER_SYMBOLS_ONLY``. When the MST didn't
    pull any in (e.g. ``power_symbol_anchors`` was empty for this
    net), some pin must be tagged with a label so the connection
    rejoins KiCad's net-by-name rule.
    """
    edges = edges_per_net.get(net_name, [])
    for e in edges:
        if e.a.ref.startswith("#PWR") or e.b.ref.startswith("#PWR"):
            return True
    return False


def _chain_covers_local_pins(
    net,
    segments_for_net: list[WireSegment],
    pin_anchors: dict[tuple[str, str], PinAnchor],
) -> bool:
    """Return True iff every sheet-resident pin lies in the same wire
    chain connected component.

    Phase 4d-trace-tighten-7: detects "chainless SINGLE_LABEL" — a
    SINGLE_LABEL decision lands at one anchor, but the wire chain
    (after MST → emit → shift → cleanup) doesn't physically bond
    every local pin to that anchor. KiCad ERC then flags
    ``isolated_pin_label`` because the named label is attached to
    only one electrical sub-graph.

    Returns True when:
      - 0 or 1 local pins (trivially "covered" — single label IS
        connectivity for ≤ 1 pin).
      - All local pins lie in the same connected component of the
        wire-segment graph (quantized to 0.0001 mm to absorb float
        drift from earlier emission stages).

    Returns False when:
      - Multi-pin net with zero segments (full chain failure).
      - Multi-pin net where some pin's quantized coord isn't reachable
        from another pin's quantized coord via the wire graph.
    """
    local_pins = [
        pin_anchors[(ref, pad)]
        for (ref, pad) in net.nodes
        if (ref, pad) in pin_anchors
    ]
    if len(local_pins) <= 1:
        return True
    if not segments_for_net:
        return False

    def _q(p: tuple[float, float]) -> tuple[int, int]:
        return (int(round(p[0] * 10000)), int(round(p[1] * 10000)))

    parent: dict[tuple[int, int], tuple[int, int]] = {}

    def _find(x: tuple[int, int]) -> tuple[int, int]:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(x: tuple[int, int], y: tuple[int, int]) -> None:
        rx, ry = _find(x), _find(y)
        if rx != ry:
            parent[ry] = rx

    for s in segments_for_net:
        qa, qb = _q(s.a), _q(s.b)
        parent.setdefault(qa, qa)
        parent.setdefault(qb, qb)
        _union(qa, qb)

    # Pick the root of the first pin and check every other pin shares it.
    first_q = _q(local_pins[0].pos)
    if first_q not in parent:
        return False
    root = _find(first_q)
    for a in local_pins[1:]:
        q = _q(a.pos)
        if q not in parent or _find(q) != root:
            return False
    return True


def _label_anchor_candidate_for_per_pin_endpoint(
    net,
    pin_anchors: dict[tuple[str, str], PinAnchor],
) -> Optional[tuple[tuple[float, float], str]]:
    """Anchor + preferred direction for a net with 0 wire segments.

    Used by the ``SINGLE_LABEL`` branch when MST didn't draw anything
    (skipped net w/ explicit intent, power net with no Steiner). Picks
    the first sheet-resident pin (in spec order) and uses its outward
    direction as the preferred cardinal.
    """
    for (ref, pad) in net.nodes:
        anchor = pin_anchors.get((ref, pad))
        if anchor is None:
            continue
        return (anchor.pos, _outward_direction_code(anchor.outward))
    return None


def decide_labels(
    nets,
    mst: MstSolution,
    segments: list[WireSegment],
    cross_sheet_nets,
    pin_anchors: dict[tuple[str, str], PinAnchor],
    obstacle_bboxes: list[tuple[float, float, float, float]],
) -> list[LabelDecision]:
    """Decide per-net label emission policy.

    Args:
        nets: list of NetSpec.
        mst: output of :func:`solve_mst_pairs`. ``edges_per_net``
            tells us which nets the solver drew; ``skipped_nets``
            are the ones still on the legacy label path.
        segments: output of :func:`emit_wire_segments`. Used to find
            the wire endpoint farthest from cluster centroid.
        cross_sheet_nets: net names handled by hierarchical_label /
            global_label per sheet — they always get
            ``PER_PIN_LABEL`` so the existing emitter does its thing.
        pin_anchors: ``(ref, pad) → PinAnchor`` lookup; pins not in
            this map live on other sheets.
        obstacle_bboxes: every part body bbox in world coords. Used
            for the "pick clear cardinal" subroutine.

    Returns:
        ``LabelDecision`` per input net, in input order.
    """
    cross_sheet_set = (
        cross_sheet_nets if isinstance(cross_sheet_nets, (set, frozenset))
        else set(cross_sheet_nets)
    )
    drawn_nets = set(mst.edges_per_net.keys())
    skipped_set = set(mst.skipped_nets)
    coincident_only_set = set(mst.coincident_only_nets)

    # Phase 4d-trace-tighten-7: per-net segment index. Used by the
    # chainless-coverage check to detect SINGLE_LABEL decisions where
    # the wire chain doesn't bond every local pin to the label anchor.
    segments_by_net: dict[str, list[WireSegment]] = {}
    for s in segments:
        segments_by_net.setdefault(s.net_name, []).append(s)

    out: list[LabelDecision] = []

    for net in nets:
        name = net.name

        # Phase 4d-trace-tighten-1 (+ inline follow-up): coincident-
        # only net → ONE label at the shared coord (was NO_LABEL).
        # Every pin lies at the same world coord (USB-C SHIELD pads,
        # multi-pad lib_symbols exposing several pads at one
        # geometric point). Pre-tighten the legacy path emitted N
        # stacked labels at that coord (visually one but ERC-noisy);
        # bare NO_LABEL left the pads as orphans (pin_not_connected
        # on real powered pins like J2.A4 VBUS on solar_charger).
        # Single label at the shared coord gives ERC the net-name
        # binding it needs while emitting no visible label-stack.
        # Rule placed before cross-sheet so an all-coincident hier
        # net still gets the single anchored label, not a per-pin
        # legacy fallback.
        if name in coincident_only_set:
            shared_anchor: Optional[tuple[float, float]] = None
            for (ref, pin_num) in net.nodes:
                anchor = pin_anchors.get((ref, pin_num))
                if anchor is not None:
                    shared_anchor = anchor.pos
                    break
            if shared_anchor is not None:
                out.append(LabelDecision(
                    net_name=name,
                    policy=LabelPolicy.SINGLE_LABEL,
                    anchor=shared_anchor,
                    direction="x+",
                ))
            else:
                # Defensive: no pin anchor (shouldn't happen for a
                # net with nodes). Fall back to NO_LABEL.
                out.append(LabelDecision(
                    net_name=name, policy=LabelPolicy.NO_LABEL,
                ))
            continue

        # Rule 1: cross-sheet → legacy hierarchical/global label per pin.
        if name in cross_sheet_set:
            out.append(LabelDecision(
                net_name=name, policy=LabelPolicy.PER_PIN_LABEL,
            ))
            continue

        intent = _has_explicit_intent(net)
        is_power = _is_power_net(name)
        local_pin_count = _net_pin_count_on_sheet(net, pin_anchors)

        # Rule 3 (power, before the skipped-set short-circuit so a
        # power net that didn't route through MST still gets the
        # symbol-only treatment — every pin already gets a per-pin
        # power symbol from the legacy emitter, which is the
        # connectivity, regardless of whether MST drew anything).
        if is_power:
            # Convention today: every power-net pin gets a per-pin
            # power symbol via the existing emission path. That IS
            # the connectivity — KiCad binds power-symbol Value text
            # back to the same electrical net by name. We only need
            # a separate ``(label …)`` when the MST routed the net
            # but couldn't reach any of the Steiner power-symbol
            # anchors (forward-looking — Round 1 filters power nets
            # out of MST entirely so this branch is unreachable
            # today, but the policy mirrors the strategy doc).
            if name in drawn_nets and not _power_symbol_routed(
                name, mst.edges_per_net,
            ):
                # MST drew the net but didn't pull in any
                # ``#PWR_*`` Steiner anchor — emit a single label
                # to provide the by-name binding.
                anchor_dir = _label_anchor_candidate_for_per_pin_endpoint(
                    net, pin_anchors,
                )
                if anchor_dir is None:
                    out.append(LabelDecision(
                        net_name=name, policy=LabelPolicy.PER_PIN_LABEL,
                    ))
                    continue
                anchor, preferred = anchor_dir
                chosen = _try_directions(
                    anchor, len(name), obstacle_bboxes,
                    preferred_first=preferred,
                )
                if chosen is None:
                    warnings.warn(
                        f"label for {name} couldn't find clear direction",
                        stacklevel=2,
                    )
                    chosen = preferred
                out.append(LabelDecision(
                    net_name=name, policy=LabelPolicy.SINGLE_LABEL,
                    anchor=anchor, direction=chosen,
                ))
                continue
            # Default power-net path: per-pin power symbols already
            # in the legacy emission cover connectivity. No label.
            out.append(LabelDecision(
                net_name=name, policy=LabelPolicy.POWER_SYMBOLS_ONLY,
            ))
            continue

        # Rule 6 (skipped + no explicit intent → legacy per-pin).
        # If the net was skipped by the MST AND the author didn't
        # mark intent, the legacy per-pin emission is the right
        # behavior (1-pin nets, 0-pin orphans).
        if name in skipped_set and not intent:
            out.append(LabelDecision(
                net_name=name, policy=LabelPolicy.PER_PIN_LABEL,
            ))
            continue

        # Rule 2: explicit purpose/criticality → always SINGLE_LABEL.
        if intent:
            farthest = _farthest_endpoint_from_centroid(segments, name)
            if farthest is None:
                # No wire — anchor at first sheet-resident pin.
                anchor_dir = _label_anchor_candidate_for_per_pin_endpoint(
                    net, pin_anchors,
                )
                if anchor_dir is None:
                    out.append(LabelDecision(
                        net_name=name, policy=LabelPolicy.PER_PIN_LABEL,
                    ))
                    continue
                anchor, preferred = anchor_dir
            else:
                anchor = farthest
                preferred = "x+"
            chosen = _try_directions(
                anchor, len(name), obstacle_bboxes,
                preferred_first=preferred,
            )
            if chosen is None:
                warnings.warn(
                    f"label for {name} couldn't find clear direction",
                    stacklevel=2,
                )
                chosen = preferred
            out.append(LabelDecision(
                net_name=name, policy=LabelPolicy.SINGLE_LABEL,
                anchor=anchor, direction=chosen,
            ))
            continue

        # Rule 4 + 5: signal nets driven by the MST. Decide on pin
        # count; ≤ 3 + drawn = NO_LABEL, otherwise SINGLE_LABEL at
        # the farthest leaf.
        if name in drawn_nets:
            farthest = _farthest_endpoint_from_centroid(segments, name)
            if farthest is None:
                # MST drew the net but ``emit_wire_segments`` dropped
                # every segment as zero-length (e.g. a USB-C connector
                # net where multiple pads share one body point — pins
                # at identical world coords produce zero-length MST
                # edges that get trimmed). Phase 4d-trace-tighten-7:
                # if the net has > 1 local pin, the zero-segment
                # output means no wire bonds them; emit PER_PIN_LABEL
                # so KiCad's by-name binding wires every pin. The
                # legacy "single label at first pin" path produces
                # ``isolated_pin_label`` for the un-bonded pins.
                if local_pin_count > 1:
                    out.append(LabelDecision(
                        net_name=name, policy=LabelPolicy.PER_PIN_LABEL,
                    ))
                    continue
                anchor_dir = _label_anchor_candidate_for_per_pin_endpoint(
                    net, pin_anchors,
                )
                if anchor_dir is None:
                    out.append(LabelDecision(
                        net_name=name, policy=LabelPolicy.PER_PIN_LABEL,
                    ))
                    continue
                anchor, preferred = anchor_dir
                chosen = _try_directions(
                    anchor, len(name), obstacle_bboxes,
                    preferred_first=preferred,
                )
                if chosen is None:
                    warnings.warn(
                        f"label for {name} couldn't find clear direction",
                        stacklevel=2,
                    )
                    chosen = preferred
                out.append(LabelDecision(
                    net_name=name, policy=LabelPolicy.SINGLE_LABEL,
                    anchor=anchor, direction=chosen,
                ))
                continue
            # Phase 4d-trace-tighten-7: chainless coverage guard.
            # NO_LABEL relies on the wire chain to bond every pin; if
            # the chain doesn't reach some pin (e.g. cleanup merged
            # through it, or shift dropped a segment) ERC flags
            # ``pin_not_connected`` on the orphan side. SINGLE_LABEL
            # at the farthest leaf has the same hazard, just
            # downgraded to ``isolated_pin_label``. When the chain
            # doesn't physically cover every local pin, fall back to
            # PER_PIN_LABEL — every pin gets its own named-label stub
            # so the by-name bind in KiCad resolves regardless of
            # whether the drawn wires reach each pin.
            net_segs = segments_by_net.get(name, [])
            chain_complete = _chain_covers_local_pins(
                net, net_segs, pin_anchors,
            )
            if not chain_complete:
                out.append(LabelDecision(
                    net_name=name, policy=LabelPolicy.PER_PIN_LABEL,
                ))
                continue
            if local_pin_count <= 3:
                out.append(LabelDecision(
                    net_name=name, policy=LabelPolicy.NO_LABEL,
                ))
                continue
            # > 3 pins or partial draw: single label at the leaf
            # farthest from cluster centroid.
            chosen = _try_directions(
                farthest, len(name), obstacle_bboxes,
                preferred_first="x+",
            )
            if chosen is None:
                warnings.warn(
                    f"label for {name} couldn't find clear direction",
                    stacklevel=2,
                )
                chosen = "x+"
            out.append(LabelDecision(
                net_name=name, policy=LabelPolicy.SINGLE_LABEL,
                anchor=farthest, direction=chosen,
            ))
            continue

        # Net wasn't drawn AND wasn't skipped (e.g. a 2-pin net the
        # MST handled with 1 edge — drawn_nets covers that). The
        # remaining case is the legacy-only path; defensive fallback.
        out.append(LabelDecision(
            net_name=name, policy=LabelPolicy.PER_PIN_LABEL,
        ))

    return out


__all__ = [
    "LabelDecision",
    "LabelPolicy",
    "decide_labels",
]
