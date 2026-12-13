"""Region-reservation bookkeeping for the constructive placer (Slice 1).

`auto_build` places a cluster as a sequence of independent passes. Three of them — the
cut-SW buck output-cap fan, the remote rail-anode indicator lane, and K1's free lane — each
want "the open band below the cluster", and each used to recompute `ymax` of whatever is
placed *so far*, independently. That ad-hoc `ymax`-chain only stays collision-free if every
consumer (a) runs in a fixed order and (b) derives its Y from the live `ymax`, never a fixed
offset — the buck fan's `body_bottom + 7.62` violated (b) and landed inside the indicator
lane (4 shorts).

`Canvas` formalises that chain into ONE shared reservation. `free_band` returns the band
immediately below the lowest occupied/reserved box and RESERVES it, so the next caller gets
the band below *that* — regardless of call order or whether a caller used a fixed offset.

Scope (Slice 1): just enough to make the three below-cluster consumers disjoint. No edge-lane
`is_free` (Slice 2), no up-front demand reservation (Slice 3). Pure geometry, geom-local mm,
no KiCad calls. See `design/greenfield/region_reservation/SPEC_2026-06-22.md`.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch.geometry import body_world_bbox
from kicad_mcp.authoring.sch_gd._util import _lib_id

from motifs import _snap

# Box = (x0, y0, x1, y1) in geom-local mm; y grows DOWNWARD (so a box's BOTTOM is y1 = box[3]).

# Slice 3a up-front demand reservations are tagged with this owner-prefix so they are
# DISTINGUISHABLE from the Slice-1 below-band reservations (buck fan / remote indicator / K1).
# `is_free`/`first_free` SKIP Phase-1 reservations by default — so every pre-existing Slice-2
# consumer (label slide-out, buck dogleg) is byte-identical — while the future fan placer
# (Slice 3b/3c) opts into seeing them with `include_phase1=True` (or via `reservations_except`).
# `_lowest_bottom`/`free_band` keep counting ALL reservations (the Slice-1 below-band contract).
PHASE1 = "p1:"


def is_phase1(owner):
    return isinstance(owner, str) and owner.startswith(PHASE1)


class Canvas:
    """Shared occupancy + reservation model for one build. Threaded alongside ``geom``."""

    def __init__(self):
        self.occupied = []   # (box, kind, owner)  kind in {body, wire, glyph, label}
        self.reserved = []   # (box, owner)         claimed up front, before the region is drawn

    # --- registration -------------------------------------------------------------------
    def occupy(self, box, kind="body", owner=None):
        self.occupied.append((tuple(box), kind, owner))

    def reserve(self, box, owner=None):
        self.reserved.append((tuple(box), owner))

    def sync_from_geom(self, geom, parts, cat, *, exclude=()):
        """Rebuild ``occupied`` from the live geom — part bodies (minus ``exclude``), wire
        segment boxes, power-symbol + label points. Reservations PERSIST (a reserved band is
        claimed but not yet drawn, so re-syncing geom must not forget it). ``exclude`` mirrors
        K1's body scan, which skips the not-yet-relocated unhandled parts (still at board pose).
        """
        self.occupied = []
        exclude = set(exclude)
        for r in geom.part_poses:
            if r in exclude:
                continue
            try:
                bb = body_world_bbox(parts[r], _lib_id(parts[r]), cat)
            except Exception:
                pos = geom.part_poses[r][0]
                bb = (pos[0], pos[1], pos[0], pos[1])
            self.occupy(bb, "body", r)
        for w in geom.wires:
            self.occupy((min(w.a[0], w.b[0]), min(w.a[1], w.b[1]),
                         max(w.a[0], w.b[0]), max(w.a[1], w.b[1])), "wire", w.net)
        for ps in geom.power_symbols:
            self.occupy((ps.at[0], ps.at[1], ps.at[0], ps.at[1]), "glyph", ps.net)
        for lb in geom.labels:
            self.occupy((lb.at[0], lb.at[1], lb.at[0], lb.at[1]), "label", lb.net)

    # --- queries (Slice 2 / Slice 3) ----------------------------------------------------
    def reservations_except(self, owner):
        """The reserved boxes NOT owned by ``owner`` — i.e. the regions a placer must treat as
        occupied while it places its OWN region (Slice 3a). Query-only, no state change. A placer
        owning ``edgefan:<o>`` calls ``reservations_except("edgefan:<o>")`` to get the buck band /
        bootstrap / indicator reservations it must route around. Returns ``[(box, owner), ...]``."""
        return [(box, o) for box, o in self.reserved if o != owner]

    def is_free(self, box, *, ignore=None, kinds=None, pad=0.0, include_phase1=False):
        """True if ``box`` overlaps no occupied (optionally only of ``kinds``) or reserved box,
        excluding any owned by ``ignore``. ``pad`` inflates the test (clearance / point boxes).
        Axis-aligned overlap: boxes touch iff each axis' intervals overlap.

        Slice 3a: Phase-1 demand reservations (owner-tagged ``p1:``) are SKIPPED by default so the
        pre-existing Slice-2 consumers stay byte-identical; the fan placer (3b/3c) sets
        ``include_phase1=True`` to honour them (or queries ``reservations_except``)."""
        x0, y0, x1, y1 = box
        def hits(bx):
            return (x0 < bx[2] + pad and x1 > bx[0] - pad
                    and y0 < bx[3] + pad and y1 > bx[1] - pad)
        for bx, kind, owner in self.occupied:
            if owner == ignore or (kinds is not None and kind not in kinds):
                continue
            if hits(bx):
                return False
        for bx, owner in self.reserved:
            if owner == ignore or (not include_phase1 and is_phase1(owner)):
                continue
            if hits(bx):
                return False
        return True

    def clear_shift(self, box, direction, owner, *, step=2.54, max_steps=12, pad=0.0):
        """SLICE 3b — reservation de-confliction for the motif placers (buck/bootstrap/indicator).

        ``box`` is a placer's INTENDED body box (geom-local mm); ``owner`` is its own Phase-1
        reservation tag so it ignores itself. Returns the outward shift ``(sx, sy)`` (a multiple
        of ``step`` along unit ``direction``) that moves ``box`` clear of every OTHER motif's
        reservation, or ``(0, 0)`` when the default box already clears them all.

        Only the OTHER motifs' Phase-1 reservations are considered (``reservations_except(owner)``)
        — NOT live occupied bodies, so this is purely reservation de-confliction layered ON TOP of
        each placer's own collision logic. On a corpus where the motifs already land in their own
        reserved zones (the clamped 3a estimates sized to where things go) this is a NO-OP and the
        build is byte-identical. A genuine collision (a future packed edge where the fan's
        reservation overlaps a motif's default spot) steps the motif OUT along ``direction`` to the
        first clear offset. The caller applies the returned shift to its body + connection geometry."""
        others = [bx for bx, _o in self.reservations_except(owner)]
        if not others:
            return (0.0, 0.0)

        def hits(b):
            for bx in others:
                if (b[0] < bx[2] + pad and b[2] > bx[0] - pad
                        and b[1] < bx[3] + pad and b[3] > bx[1] - pad):
                    return True
            return False

        dx, dy = direction
        for k in range(max_steps + 1):
            sx, sy = dx * step * k, dy * step * k
            shifted = (box[0] + sx, box[1] + sy, box[2] + sx, box[3] + sy)
            if not hits(shifted):
                return (sx, sy)
        return (0.0, 0.0)

    def first_free(self, anchor, size, direction, *, step=2.54, max_steps=24,
                   ignore=None, kinds=None, pad=0.0, include_phase1=False):
        """Scan a ray from ``anchor`` along unit ``direction`` in ``step`` increments; return the
        first centre XY where a ``size`` (w, h) box is ``is_free``, or None if none within
        ``max_steps``. The caller keeps its own fallback when None (no optimisation — see SPEC §8)."""
        ax, ay = anchor
        dx, dy = direction
        w, h = size
        for k in range(max_steps):
            cx, cy = ax + dx * step * k, ay + dy * step * k
            box = (cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0)
            if self.is_free(box, ignore=ignore, kinds=kinds, pad=pad,
                            include_phase1=include_phase1):
                return (cx, cy)
        return None

    # --- allocation ---------------------------------------------------------------------
    def _lowest_bottom(self, kinds=None):
        """The largest (lowest on the sheet) bottom-y over occupied boxes of ``kinds`` (None =
        all) PLUS every reservation. None if nothing qualifies."""
        ys = [box[3] for box, kind, _o in self.occupied if kinds is None or kind in kinds]
        ys += [box[3] for box, _o in self.reserved]
        return max(ys) if ys else None

    def free_band(self, *, below_y, gap, height=0.0, x_span=None, owner=None, kinds=None):
        """Allocate the next horizontal band below everything occupied/reserved and RESERVE it.

        The band's top is ``gap`` below ``max(below_y, lowest occupied/reserved bottom)`` — the
        order-independent generalisation of today's ``ymax + offset``. Call ``sync_from_geom``
        first so ``occupied`` reflects the live geom; reservations made by earlier ``free_band``
        callers are always counted, so this caller drops below them (the collision fix).

        ``kinds`` filters which occupied kinds set the base (e.g. ``{"body"}`` to reproduce the
        remote-anchor's bodies-only ``ymax``); reservations always count regardless. Returns the
        Box; ``band[1]`` is the lane top the caller stacks its row from.
        """
        base = self._lowest_bottom(kinds)
        base = below_y if base is None else max(below_y, base)
        top = _snap(base + gap)
        x0, x1 = (x_span if x_span is not None else (0.0, 0.0))
        band = (x0, top, x1, _snap(top + height))
        self.reserve(band, owner)
        return band
