"""Anchor-relative pose DSL for Layer-2 motif emission (SR-688).

Every Layer-2 pose used to be imperative coordinate math over pin frames,
duplicated per motif: the consumer-anchor resolution, the ``_orient``
rotation search, the grid snapping, and the clear-the-consumer drop were
re-derived in each of 46 files — 46 places for the off-grid and
rotation-sign bug classes to recur (``design/greenfield/RECOMMENDATION.md``
records both: off-grid wires that silently did not bond, and an
inverse-rotation sign bug that swapped VCC/GND). This module owns those
four operations once, so a motif's ``emit`` reads like the docstring's
ASCII art::

    frame = PoseFrame.at_pin(ctx, consumer_ref, consumer_pad, net=mid)
    if frame is None:                    # no consumer / vertical entry pin
        return LocalLayout()
    j = frame.along(A_J)                             # junction on the axis
    r_w = frame.place(rpart, rref, frame.along(A_RC),
                      pad=r_mid_pad, toward=frame.node, rotations=HORIZONTAL)
    c_w = frame.place(cpart, cref, frame.below(j, C_DROP),
                      pad=c_mid_pad, toward=j, rotations=VERTICAL)
    frame.wire(r_w, j); frame.wire(j, frame.node); frame.wire(j, c_w)
    return frame.layout()

Contract, learned the hard way (SR-688's requirement list):

* **Grid-native by construction.** ``at_pin``/``along``/``below`` snap to the
  1.27 mm grid *before* any wire is computed; a pose cannot emit an off-grid
  part or junction through this API.
* **Pin positions queried, never inverse-rotated.** ``place`` trials each
  candidate rotation through ``pin_world_position`` on a throwaway copy of
  the part and keeps the one that puts the role pad nearest its target —
  orientation, not pad number, carries the intent, and no rotation math is
  ever inverted by hand.
* **Mirror/rotate as frame transforms.** The outward direction lives in the
  frame (``along`` walks ±X with the sign chosen at anchor time), so a pose
  written once is correct on both sides of its consumer.
* **Call order is emission order.** ``place``/``wire`` append in call order
  and ``layout()`` returns them verbatim, so a motif ported from imperative
  code can reproduce its old emission **byte-identically** — the acceptance
  bar for every port (SR-688: "if a port shifts the floor, the DSL is wrong").

Occupancy: the frame exposes what it has placed (``placed_parts``) so a
corridor-priced motif can feed ``pose_corridor`` / ``ctx.placed_so_far``;
the first ports (rc_lowpass / rc_highpass / por_rc) predate corridor
pricing and don't use it.
"""
from __future__ import annotations

import dataclasses

from ..ir import LocalLayout, WireSeg

_XY = tuple[float, float]

_GRID_MM = 1.27

#: Candidate rotations for a part lying ALONG the axis (KiCad two-pin
#: passives are vertical at rot 0, so horizontal is 90/270) and for a part
#: hanging BELOW a junction (vertical: 0/180). ``place`` picks whichever
#: member puts the role pad nearest ``toward``.
HORIZONTAL: tuple[float, float] = (90.0, 270.0)
VERTICAL: tuple[float, float] = (0.0, 180.0)


def snap(v: float) -> float:
    """Snap a coordinate to the 1.27 mm schematic grid."""
    return round(v / _GRID_MM) * _GRID_MM


def pad_axis(ctx, ref: str, pads: tuple[str, str]) -> tuple[float, bool]:
    """``(half_span, native_vertical)`` of a 2-pin part: half the pad-to-pad
    distance (3.81 for R/C/L/D, 2.54 for the *_Small family — MEASURED, never
    assumed) and whether the pads lie along Y at rotation 0 (R/C/L: yes;
    D/Crystal: no). A part laid ALONG a horizontal run and one laid ACROSS it
    need different rotations, so the pair offered to ``place`` depends on this
    — offering (90, 270) to a natively-horizontal diode would stand it upright.

    Lives here (the shared pose leaf) because two callers need it: the spec
    ``draw`` surface's series/shunt verbs and the ``cross_coupled_pair``
    recognizer's strips (SR-1251)."""
    from ...sch.geometry import pin_world_position
    part = ctx.part_at.get(ref)
    try:
        trial = dataclasses.replace(part, at_mm=(0.0, 0.0), rotation_deg=0.0)
        a = pin_world_position(trial, pads[0], ctx.catalog)
        b = pin_world_position(trial, pads[1], ctx.catalog)
        dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
        return (max(dx, dy) / 2.0 or 3.81), dy >= dx
    except Exception:
        return 3.81, True


def rotations_for(native_vertical: bool, *, along_axis: bool) -> tuple[float, float]:
    """The rotation pair that lays a part along (series) or across (shunt) a
    horizontal run, given its native pad orientation."""
    if along_axis:
        return HORIZONTAL if native_vertical else VERTICAL
    return VERTICAL if native_vertical else HORIZONTAL


class PoseFrame:
    """A pose under construction, anchored to one consumer pin.

    The frame carries the snapped anchor (``node``), the outward axis sign,
    the net the pose draws, and the parts/wires emitted so far. It is
    single-use: build, emit, ``layout()``.
    """

    def __init__(self, ctx, node: _XY, ox: float, net: str):
        self.ctx = ctx
        self.node = node          # snapped consumer-pin world position
        self.ox = ox              # +1.0 / -1.0: outward along +X / -X
        self.net = net
        #: the pin this frame hangs off, ``(ref, pad)`` — set by ``at_pin``,
        #: so a step that has to reason about foreign geometry knows which
        #: part is the anchor without being handed it again.
        self.anchor: tuple[str, str] | None = None
        self.placed_parts: dict[str, tuple[_XY, float]] = {}
        # SR-1237: schematic mirror flags this pose asks for, ``{ref: "x"|"y"}``
        # — the ANCHOR's (set by ``at_pin``, which reverses the frame's axis
        # with it) and any part ``place`` was asked to flip. Empty ⇒ the
        # emitted ``LocalLayout.placed_mirror`` is empty ⇒ byte-identical.
        self.mirrors: dict[str, str] = {}
        self._wires: list[WireSeg] = []

    # --- anchoring -----------------------------------------------------

    @classmethod
    def at_pin(cls, ctx, ref: str | None, pad: str | None, *,
               net: str, mirror: str | None = None,
               pose: tuple | None = None) -> PoseFrame | None:
        """Anchor a frame at consumer pin ``ref.pad``, axis = the pin's
        outward direction quantized to ±X.

        Returns ``None`` — the pose must decline to the generic pipeline —
        when there is no consumer, the pin has no world position, or its
        outward axis quantizes VERTICAL (the canonical drawings this DSL
        serves need a horizontal entry). A failed outward query falls back
        to −X, matching the historical emitters.

        ``mirror`` (SR-1237) FLIPS the anchor part itself before the frame is
        read, so both the anchor pin's tip AND its outward axis come from the
        mirrored geometry — reversing that axis is the whole point (it is how
        two halves of a cross-coupled pair are made to face each other). The
        flag is recorded in ``mirrors`` and ships through
        ``LocalLayout.placed_mirror``; ``mirror=None`` is the historical path,
        byte for byte.

        ``pose`` (SR-1965) is ``((x, y), rot)`` — where an EARLIER emission of this
        pass stood the anchor part. ``ctx.part_at`` still holds the position the
        solve gave it (a motif's positions land there only after the pass), so
        without it the frame starts from a pin that is no longer there.
        ``pose=None`` reads ``ctx.part_at``, as before.
        """
        if ref is None:
            return None
        cons = ctx.part_at.get(ref)
        if pose is not None and cons is not None:
            cons = dataclasses.replace(cons, at_mm=(pose[0][0], pose[0][1]),
                                       rotation_deg=pose[1])
        if (mirror is not None or pose is not None) and cons is not None:
            from ...sch.geometry import pin_world_position
            if mirror is not None:
                cons = dataclasses.replace(cons, mirror=mirror)
            try:
                node = pin_world_position(cons, pad, ctx.catalog)
            except Exception:
                node = None
        else:
            node = ctx.pin_world(ref, pad)
        outward = (-1.0, 0.0)
        if node is not None and cons is not None:
            from ...sch.geometry import pin_outward_unit
            try:
                ox, oy = pin_outward_unit(cons, pad, ctx.catalog)
            except Exception:
                ox, oy = -1.0, 0.0
            outward = (1.0 if ox >= 0 else -1.0, 0.0) if abs(ox) >= abs(oy) \
                else (0.0, 1.0 if oy >= 0 else -1.0)
        if node is None or abs(outward[0]) < abs(outward[1]):
            return None
        frame = cls(ctx, (snap(node[0]), snap(node[1])), outward[0], net)
        frame.anchor = (ref, pad)
        if mirror is not None:
            frame.mirrors[ref] = mirror
        return frame

    # --- geometry ------------------------------------------------------

    def along(self, dist_mm: float) -> _XY:
        """The axis point ``dist_mm`` outward from the anchor, snapped."""
        return (snap(self.node[0] + self.ox * dist_mm), self.node[1])

    def below(self, at: _XY, drop_mm: float) -> _XY:
        """The point ``drop_mm`` below ``at`` (+Y is down), snapped."""
        return (at[0], snap(at[1] + drop_mm))

    def drop_clearing(self, ref: str | None, *, base: float = 21.59,
                      margin: float = 7.62) -> float:
        """A shunt drop deep enough that its GND glyph clears ``ref``'s
        lowest pin tip by ``margin`` — a shallow drop puts both GND pins at
        the same height and the power router merges them with a wire that
        bisects the glyph (``wire_through_own_power_body``). Falls back to
        ``base`` when the consumer's pins can't be resolved.
        """
        drop = base
        if ref is not None:
            try:
                cons = self.ctx.part_at.get(ref)
                tips = [self.ctx.pin_world(ref, str(p))
                        for p in self.ctx.catalog.pin_numbers(cons.symbol)]
                tips = [t for t in tips if t is not None]
                if tips:
                    lowest = max(t[1] for t in tips)
                    drop = max(drop, (lowest + margin) - self.node[1])
            except Exception:
                pass
        return drop

    # --- emission ------------------------------------------------------

    def place(self, part, ref: str, center: _XY, *, pad: str, toward: _XY,
              rotations: tuple[float, float], mirror: str | None = None,
              far: str | None = None) -> _XY:
        """Place ``part`` at ``center`` with whichever rotation in
        ``rotations`` puts role pad ``pad`` nearest ``toward``; record the
        placement and return that pad's world position (for wiring).

        Pins are resolved by role — the rotation search queries
        ``pin_world_position`` on a trial copy, never inverse-rotates. If no
        rotation resolves, falls back to ``rotations[0]`` with the pad
        world degraded to ``center`` (the historical emitters' behavior).

        ``mirror`` (SR-1237) flips the part in the same trial, so the rotation
        search — and the pad world it returns — see the geometry that will
        actually ship. A flip is not a rotation: on a 2-pin passive it turns
        the graphic around (a diode's cathode bar, a polarized cap's ``+``)
        without moving the pads, which is exactly what a mirrored half of a
        symmetric pair needs.

        ``far`` (SR-1859) names the part's OTHER pad, and makes ``center`` mean
        what every caller's arithmetic assumes it means: the point midway
        between the two pads. Without it ``center`` is where the symbol's
        ORIGIN goes — the same point for the stock ``Device:R`` family, half a
        part away for a symbol whose origin is pin 1 (the Altium import
        convention), which put a shunt's near pad half a part off its run or
        turned the part upside down across it. With it the origin is shifted
        so the pad midpoint lands on ``center``; a centred symbol's shift is
        zero, so its placement is unchanged.
        """
        from ...sch.geometry import pin_world_position
        best = None
        # ``mirror=None`` means "as the part already is" — never an explicit
        # un-mirror, which would silently undo an earlier motif's flip.
        flip = {} if mirror is None else {"mirror": mirror}
        for rot in rotations:
            trial = dataclasses.replace(part, at_mm=(center[0], center[1]),
                                        rotation_deg=rot, **flip)
            try:
                pw = pin_world_position(trial, pad, self.ctx.catalog)
                fw = (pin_world_position(trial, far, self.ctx.catalog)
                      if far is not None else None)
            except Exception:
                continue
            # SR-1859: the origin shift that puts the pad midpoint on ``center``
            sx, sy = ((center[0] - (pw[0] + fw[0]) / 2.0,
                       center[1] - (pw[1] + fw[1]) / 2.0) if fw is not None
                      else (0.0, 0.0))
            pw = (pw[0] + sx, pw[1] + sy)
            d = (pw[0] - toward[0]) ** 2 + (pw[1] - toward[1]) ** 2
            if best is None or d < best[0]:
                best = (d, rot, pw, (center[0] + sx, center[1] + sy))
        if best is None:
            rot, pad_world = rotations[0], center
        else:
            rot, pad_world, center = best[1], (best[2][0], best[2][1]), best[3]
        self.placed_parts[ref] = ((center[0], center[1]), rot)
        if mirror is not None:
            self.mirrors[ref] = mirror
        return pad_world

    def wire(self, a: _XY, b: _XY, *, net: str | None = None) -> None:
        """Draw a wire segment on the frame's net (or ``net`` if given)."""
        self._wires.append(WireSeg(a=(a[0], a[1]), b=(b[0], b[1]),
                                   net=self.net if net is None else net))

    def layout(self, *, handled: frozenset | None = None) -> LocalLayout:
        """The finished ``LocalLayout``: parts and wires in call order,
        claiming the frame's net (or ``handled`` if given)."""
        return LocalLayout(
            placed_parts=self.placed_parts,
            wires=self._wires,
            placed_mirror=dict(self.mirrors),
            handled_nets=frozenset({self.net}) if handled is None else handled,
        )
