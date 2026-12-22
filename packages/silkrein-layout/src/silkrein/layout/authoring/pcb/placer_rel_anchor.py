"""E2 ``_apply_relative_anchors`` — place each relative-anchored companion against its
anchor pad.

Split out of :mod:`board_placer` (SR-604); re-exported there.
"""
from __future__ import annotations

import math
import warnings
from dataclasses import replace
from typing import Optional

from . import footprint_geom as geom
from .placer_anchor_geom import (
    _RANK_ROLE_PRIORITY,
    _TUCK_BARE_ROLES,
    _between_pins_decline,
    _between_pins_pose,
    _escape_normal,
    _hinted_escape_normal,
    _octant_name,
    _orient_min_trace,
    _orient_toward,
    _pack_row_bounded,
    _perp_avoid,
    _pin_local_target,
    _separate_along_axis,
    _trace_conns,
)
from .placer_bridge import _lateral_tuck_bridge, _maybe_bridge_to_gnd
from .placer_constraints import _BareHalf, _part_center_half


def _forced_rotations(cfg) -> dict[str, float]:
    """SR-1657 — refs a caller pinned to an explicit angle: the SR-1404 / SR-596 trial
    forces, or a caller pinning a known-good pose. Empty on every default build."""
    return {**(cfg.loop_orient_force or {}), **(cfg.cluster_rot_force or {})}


def _forced_rotation_dropped(a, comp_rot: float, forced: dict) -> str | None:
    """SR-1657 — a note when a between-pins bridge overrides a forced angle.

    A bridge derives its angle from the straddle, so it cannot honour a force. An
    AUTO bridge is skipped for a forced ref (the cap takes the single-pin path,
    which applies it); a RECIPE bridge (``pin2`` declared) keeps its own angle,
    and this says so at the point of the drop, for every caller."""
    if a.ref not in forced:
        return None
    d = (comp_rot - forced[a.ref]) % 360.0
    if min(d, 360.0 - d) <= 1e-6:
        return None
    return (f"{a.ref}: forced rotation {forced[a.ref] % 360.0:g}deg not applied — "
            f"the {a.pin}/{a.pin2} between-pins bridge derives "
            f"{comp_rot % 360.0:g}deg from the straddle")


def _half_entry(bhw: float, bhh: float, inflate: float):
    """The companion's ``half`` entry: the bare box grown by ``inflate``. A
    zero ``inflate`` is a deliberate bare pack, and is marked so (SR-1901)."""
    grown = (bhw + inflate, bhh + inflate)
    return _BareHalf(grown) if inflate == 0.0 else grown


def _net_maps(nets) -> tuple[dict, dict]:
    """``(ref, pad) -> net name`` and ``ref -> {nets}``, for DRC-aware tight
    tucking (a tight cap may abut its SAME-net pin pad but must clear
    DIFFERENT-net IC pins)."""
    net_of: dict[tuple, str] = {}
    nets_of_ref: dict[str, set] = {}
    for n in (nets or ()):
        for (r, pd) in n.nodes:
            net_of[(r, str(pd))] = n.name
            nets_of_ref.setdefault(r, set()).add(n.name)
    return net_of, nets_of_ref


_GND_NETS = {"GND", "PGND", "AGND", "VSS", "DGND", "GNDA", "GNDD"}


class _RelAnchorPass:
    """SR-1836 — the state ``_apply_relative_anchors`` threads through its stages.

    One instance per call. The inputs are kept as given (``positions``, ``rotations``
    and ``half`` are the caller's dicts, mutated in place exactly as before); the
    accumulators are the ones the function used to hold as locals. Each stage method
    opens by binding the state it reads to the local names its body always used, so
    the bodies are the original statements, unmoved line for line.
    """

    def __init__(self, rel, by_ref, positions, rotations, half, cfg, channel_mm,
                 nets, bridge_decaps):
        self.rel, self.by_ref, self.positions = rel, by_ref, positions
        self.rotations, self.half, self.cfg = rotations, half, cfg
        self.channel_mm, self.nets, self.bridge_decaps = channel_mm, nets, bridge_decaps
        self.moved: list[str] = []
        self.frozen: set[str] = set()
        self.targets: dict[str, tuple[str, Optional[str], float]] = {}
        self.tight_ics: set[str] = set()       # ICs whose intent companions pack bare
        self.tight_clean: set[str] = set()     # tight caps that cleared adjacent diff-net pads
        self.auto_bridged: set[str] = set()    # caps _maybe_bridge_to_gnd turned into bridges
        self.between_notes: list[str] = []     # SR-890 between-pins bridges declined as infeasible
        self.gap = cfg.rel_anchor_gap_mm
        self.forced_rot = _forced_rotations(cfg)   # SR-1657: never auto-bridged, see below

        self.net_of, self.nets_of_ref = _net_maps(nets)
        self._is_gnd = lambda nm: (nm or "").upper() in _GND_NETS
        self.edge_groups: dict[tuple, list[dict]] = {}

    def _record(self, a) -> None:
        """Book ``a`` as placed: moved, frozen with its IC when locked, and a
        distance target when it carries a budget and a pin."""
        moved, frozen, targets = self.moved, self.frozen, self.targets
        moved.append(a.ref)
        if a.lock:
            frozen.add(a.ref)
            frozen.add(a.ic_ref)  # pin the pair together so legalize can't split it
        if a.max_dist_mm is not None and a.pin is not None:
            targets[a.ref] = (a.ic_ref, a.pin, a.max_dist_mm)

    def freeze_tight_pairs(self):
        """Freeze each DRC-clean tight pair (see the comment below)."""
        rel, frozen, tight_clean = self.rel, self.frozen, self.tight_clean
        # Freeze each DRC-clean tight pair so the legalizer keeps the tuck (it can't
        # re-open the cap against the IC courtyard the way it does an un-frozen soft
        # anchor). Frozen only AFTER perp-avoidance proved the pose clears adjacent
        # different-net pins — so freezing can't pin in a short.
        for ref in tight_clean:
            frozen.add(ref)
            a_ic = next((a.ic_ref for a in rel if a.ref == ref), None)
            if a_ic is not None:
                frozen.add(a_ic)

    def bare_ic_courtyards(self):
        """Present a bare courtyard for every IC whose companions pack bare."""
        by_ref, rotations, half = self.by_ref, self.rotations, self.half
        tight_ics = self.tight_ics
        # slice 2: an IC whose intent companions pack bare must itself present a bare
        # courtyard to the legalizer, or its routing-channel ring re-opens the gap and
        # the caps can't tuck against it the way the gold board does.
        # SR-1901: marked bare, so a pin-1-origin IC's REAL box is presented bare
        # too (``_placement_boxes`` used to re-inflate it by the channel).
        for ic_ref in tight_ics:
            ic = by_ref.get(ic_ref)
            if ic is not None:
                ic_rot = rotations.get(ic_ref, ic.rotation_deg)
                half[ic_ref] = _BareHalf(geom._half_extents_at(ic, ic_rot))

    def pack_edge(self, gic, gu, caps):
        """Pass 2 for one IC edge: order the row, bound it, pack it, seat each cap."""
        caps.sort(key=lambda c: (c["t_centre"], c["a"].order, c["a"].ref))
        t = [c["t_centre"] for c in caps]
        bounds, rank_of, rank_off = self._edge_bounds(gic, gu, caps)
        t, bounds = self._pack_bounded(gic, gu, caps, t, bounds, rank_of, rank_off)
        if bounds is None:
            self._push_apart(caps, t)
        self._seat_edge_caps(caps, t)

    def _edge_bounds(self, gic, gu, caps):
        """The corner window for a row holding hinted caps, and its radial ranks."""
        cfg, gap = self.cfg, self.gap
        # Session 11 B2 — corner-slide ban. When the row holds hinted caps,
        # their bodies must stay between the IC courtyard's corners on this
        # edge (the un-clamped pack slid groups around corners off their pin's
        # natural side — the EXP-D 56/43 % failure). Unhinted caps stay free:
        # they overflow past the corners first.
        bounds = None
        rank_of = None        # cap-index -> radial rank; None ⇒ single 1-D row
        rank_off = None       # rank -> radial offset from rank 0 (cumulative)
        if any(c["hinted"] for c in caps):
            c0 = caps[0]
            x0, y0, x1, y1 = geom.courtyard_rect_world(
                c0["ic"], at=c0["ic_pos"], rot_deg=c0["ic_rot"])
            perp = (-gu[1], gu[0])
            pa = x0 * perp[0] + y0 * perp[1]
            pb = x1 * perp[0] + y1 * perp[1]
            t_lo, t_hi = min(pa, pb), max(pa, pb)
            span = t_hi - t_lo
            hin = [c for c in caps if c["hinted"]]
            need = sum(2 * c["perp_half"] for c in hin) + gap * (len(hin) - 1)
            # SR-1372 — the board-wide flag OR this IC's own recipe asking for
            # it. `edge_groups` is keyed by IC ref, so a per-companion opt-in is
            # genuinely per-IC: one recipe's choice cannot repack another IC's row.
            _rw = cfg.rank_wrap_overflow or any(
                getattr(c["a"], "rank_wrap", False) for c in hin)
            if need > span and _rw:
                # Item #1 — RANK-WRAPPING (opt-in, ``rank_wrap_overflow``). A
                # 5×5 mm QFN with a whole channel (decap + inductor + output + FB)
                # hinted onto one edge carries more parts than 20 mm of perimeter
                # can hold in a 1-D row: every edge overflows. WRAP the overflow
                # into deeper radial ranks — each rank a sub-row that fits between
                # the true corners, stacked outboard along the escape normal
                # ``u``. Every cap keeps its datasheet edge; the channel grows in
                # DEPTH (a real spoke), not length.
                # Role-aware FIRST-FIT ranking. A blind tangential interleave
                # scatters the FB/COMP divider resistors into outer ranks, away
                # from their signal pins — which BREAKS feedback routing (KRT
                # diagnose: FB1/FB2 fail on the interleaved spoke, 0 fail on the
                # 1-D cram). Instead fill inner ranks by ROLE priority: the
                # routing-critical small parts (FB/COMP resistors, then hot-loop
                # decaps/boot, then pullups) take rank 0 on their pins; the bulky
                # output caps + the inductor spill to OUTER ranks (their nodes are
                # the inductor output / a wide SW track, far less pin-local). Each
                # cap drops into the lowest rank with room for its body (first-fit
                # in the true corner span); ``caps`` stays ``t_centre``-sorted so
                # each rank's sub-row is order-preserving for ``_pack_row_bounded``.
                rank_of = [0] * len(caps)
                hidx = sorted((i for i, c in enumerate(caps) if c["hinted"]),
                              key=lambda i: (_RANK_ROLE_PRIORITY.get(
                                  getattr(caps[i]["a"], "role", None), 2),
                                  caps[i]["t_centre"]))
                rank_used: list[float] = []
                for i in hidx:
                    w = 2 * caps[i]["perp_half"]
                    for k in range(len(rank_used)):
                        add = w + (gap if rank_used[k] > 1e-9 else 0.0)
                        if rank_used[k] + add <= span + 1e-9:
                            rank_of[i] = k
                            rank_used[k] += add
                            break
                    else:
                        rank_of[i] = len(rank_used)
                        rank_used.append(w)
                num_ranks = max(1, len(rank_used))
                # Per-rank radial DEPTH (cumulative): rank k sits just far enough
                # out to clear the body of rank k-1 — ``maxhalf[k-1] + gap +
                # maxhalf[k]`` — NOT a uniform global ``2·max(u_half)``. So a lone
                # inductor in one rank only deepens its own two neighbours, not
                # every rank: a tighter spoke with less Edge.Cuts growth (the board
                # growth is what drove the un-gated single-rail regressions).
                rank_maxhalf = [max((caps[i]["u_half"] for i in range(len(caps))
                                     if rank_of[i] == k), default=0.0)
                                for k in range(num_ranks)]
                rank_off = [0.0] * num_ranks
                for k in range(1, num_ranks):
                    rank_off[k] = (rank_off[k - 1] + rank_maxhalf[k - 1]
                                   + gap + rank_maxhalf[k])
                warnings.warn(
                    f"side_hint row {[c['a'].ref for c in hin]} on {gic} "
                    f"{_octant_name(gu)} edge overflows the courtyard corners by "
                    f"{need - span:.2f} mm — wrapped into {num_ranks} radial ranks")
            elif need > span:
                # Default (rank-wrap OFF): the hinted row genuinely cannot fit
                # between the corners — relax rather than wedging overlapped
                # copper or silently relocating a hinted cap, and report. The
                # relaxed window still covers the whole edge (the group keeps
                # reading as this side) but the overflow is biased toward the
                # hinted caps' own pins, not centred on the edge: the caps nearest
                # their pin keep the exact octant, the far end takes the
                # adjacent-octant cost.
                over = need - span
                m = sum(c["t_centre"] for c in hin) / len(hin)
                a = min(max(m - need / 2.0, t_hi - need), t_lo)
                t_lo, t_hi = a, a + need
                warnings.warn(
                    f"side_hint row {[c['a'].ref for c in hin]} on {gic} "
                    f"{_octant_name(gu)} edge overflows the courtyard corners "
                    f"by {over:.2f} mm — row relaxed toward the pins")
            bounds = (t_lo, t_hi)
        return bounds, rank_of, rank_off

    def _pack_bounded(self, gic, gu, caps, t, bounds, rank_of, rank_off):
        """Bounded pack, one rank at a time; ``bounds`` comes back None on failure."""
        gap = self.gap
        if bounds is not None:
            # Bounded pack, one rank at a time: hinted caps keep their body
            # between the corners; unhinted ones are free (they overflow past the
            # corners first). With a single rank this is the exact legacy
            # single-row pack (byte-identical). ``new_t`` keeps ``t`` untouched
            # until every rank succeeds, mirroring the legacy assign-on-success.
            ranks = rank_of if rank_of is not None else [0] * len(caps)
            new_t = list(t)
            ok = True
            for rk in range(max(ranks) + 1):
                idxs = [i for i in range(len(caps)) if ranks[i] == rk]
                packed = _pack_row_bounded(
                    [t[i] for i in idxs],
                    [bounds[0] + caps[i]["perp_half"] if caps[i]["hinted"]
                     else -math.inf for i in idxs],
                    [bounds[1] - caps[i]["perp_half"] if caps[i]["hinted"]
                     else math.inf for i in idxs],
                    [caps[idxs[k]]["perp_half"] + gap + caps[idxs[k + 1]]["perp_half"]
                     for k in range(len(idxs) - 1)])
                if packed is None:
                    ok = False
                    break
                for j, i in enumerate(idxs):
                    new_t[i] = packed[j]
            if ok:
                t = new_t
                if rank_of is not None:
                    for i, c in enumerate(caps):
                        c["rank_gap"] = gap + rank_off[rank_of[i]]
            else:
                # An unhinted cap wedged between clamped hinted ones — the
                # overlap-free invariant wins over the cosmetic side: fall
                # back to the unclamped legacy pack and report the corner
                # slide we couldn't prevent.
                warnings.warn(
                    f"side_hint corner clamp on {gic} {_octant_name(gu)} edge "
                    f"is infeasible (unhinted cap wedged in the hinted row) — "
                    f"falling back to the unclamped row pack")
                bounds = None
                rank_of = None
        return t, bounds

    def _push_apart(self, caps, t):
        """The unclamped symmetric push-apart; mutates ``t`` in place."""
        gap = self.gap
        for _ in range(4 * len(caps) + 1):
            moved_any = False
            for i in range(len(caps) - 1):
                need = (caps[i]["perp_half"] + gap + caps[i + 1]["perp_half"]) - (t[i + 1] - t[i])
                if need > 1e-9:
                    t[i] -= need / 2.0
                    t[i + 1] += need / 2.0
                    moved_any = True
            if not moved_any:
                break

    def _seat_edge_caps(self, caps, t):
        """Seat each cap of the packed row at its pin-local target."""
        positions, nets, tight_ics = self.positions, self.nets, self.tight_ics
        tight_clean, gap, net_of = self.tight_clean, self.gap, self.net_of
        nets_of_ref, _record = self.nets_of_ref, self._record
        for c, tc in zip(caps, t):
            a = c["a"]
            c_bare = (a.tuck_bare and (not a.tight) and (a.offset is None)
                      and a.role in _TUCK_BARE_ROLES)
            c_tuck = a.tight or c_bare
            # ``rank_gap`` (rank-wrapping) pushes a wrapped cap out along ``u`` by
            # its rank's depth; unwrapped caps keep the plain ``gap`` (byte-id).
            base = _pin_local_target(
                c["ic"], c["ic_pos"], c["ic_rot"], c["comp"], c["comp_rot"],
                c["pad_pos"], a.face_pad, c.get("rank_gap", gap), c["u"],
                lateral=tc - c["t_centre"], ic_pin=a.pin, tight=c_tuck)
            # DRC-aware tight tuck: the pin-local target hugs the same-net pin pad
            # but can land the cap over an ADJACENT different-net pin. Slide it
            # along the edge to clear those pins (the hand's lateral offset); only
            # a TIGHT (gold) cap that clears is frozen, so the legalizer keeps the
            # clean tuck. A ``_bare`` no-gold cap gets the same DRC-aware slide (so
            # its tuck doesn't seed a short) but is left UN-frozen — without a gold
            # to pin against, the legalizer must stay free to resolve overlaps; the
            # bare-courtyard ``half`` (below) already holds it near its pin.
            if c_tuck and nets is not None:
                ic = c["ic"]
                ic_pads2 = geom.pad_world_positions(
                    ic, at=c["ic_pos"], rot_deg=c["ic_rot"])
                cap_nets = nets_of_ref.get(a.ref, set())
                avoid = [r for pin, pc in ic_pads2.items()
                         if net_of.get((ic.ref, pin)) not in cap_nets
                         for r in (geom.pad_rect_world(
                             ic, pin, pc, c["ic_rot"]),) if r is not None]
                perp = (-c["u"][1], c["u"][0])
                # A bare no-gold cap slides only a short way to dodge an adjacent
                # different-net pin: a long lateral slide walks the cap's CENTRE
                # across the IC-centroid octant boundary and fails the side-of-IC
                # check (a weight-2 archetype) for no proximity gain. A gold tight
                # cap keeps the full search (its frozen pose is validated).
                base, cleared = _perp_avoid(
                    c["comp"], c["comp_rot"], base, perp, avoid,
                    geom.COURTYARD_CLEARANCE_MM,
                    **({"max_mm": 1.5} if c_bare and not a.tight else {}))
                if cleared and a.tight:
                    tight_clean.add(a.ref)
            # A bare no-gold companion packs at the bare courtyard like a tight one,
            # but un-frozen: register its IC so the legalizer presents a bare (not
            # channel-inflated) courtyard and keeps the cap tucked at its pin.
            if c_bare:
                tight_ics.add(a.ic_ref)
            positions[a.ref] = base
            _record(a)

    def place(self, a):
        """Pass 1 for one anchor: place it inline, or defer it to its IC edge's row."""
        site = self._resolve(a)
        if site is None:
            return
        ic, ic_pos, ic_rot, ic_pads, pad_pos, comp, comp_rot = site
        # A "bare" anchor = the plain side_hint pin-local path (no datasheet/intent
        # offset, no tight_decaps flag). This is the NO-GOLD companion path: the
        # gold corpus reaches this binder only via offset anchors (intent boards
        # bq/tps25810/tps61235) or via ``tight`` (tight_decaps boards
        # lmr33630/ams1117/lm2662), so every behaviour scoped to ``_bare`` leaves
        # the validated golds byte-identical. ``_tuck`` = pin-tight tucking should
        # apply (tight OR bare) — the no-gold caps deserve the same hug-the-pin /
        # short-loop treatment the gold decaps already get, just seeded (not frozen)
        # so the legalizer can still resolve overlaps without a gold to pin against.
        _bare = (a.tuck_bare and (not a.tight) and (a.offset is None)
                 and a.role in _TUCK_BARE_ROLES)
        _tuck = a.tight or _bare
        a, pad2_pos = self._bridge_step(a, comp, comp_rot, ic, ic_pos, ic_rot,
                                        ic_pads, pad_pos)
        if a.pin2 is not None and a.face_pad2 is not None and pad2_pos is not None:
            self._place_between_pins(a, comp, comp_rot, ic, ic_pos, ic_rot, ic_pads,
                                     pad_pos, pad2_pos, _tuck)
        elif a.offset is not None:
            self._place_offset(a, comp, comp_rot, ic, ic_rot, ic_pads, pad_pos)
        else:
            self._defer_to_edge(a, comp, comp_rot, ic, ic_pos, ic_rot, pad_pos, _tuck)

    def _resolve(self, a):
        """The anchor IC, its pads and the anchor pad, or None when ``a`` is skipped."""
        by_ref, positions, rotations = self.by_ref, self.positions, self.rotations
        # T1c (partial): a ``side="opposite"`` companion (the BTST boot cap) used
        # to be skipped → flung ~19 mm away, stretching the board. It now falls
        # through to the near-side pin-local packing (a legitimate adjacent
        # fallback that pulls it into the IC ring). True backside (flip to B.Cu
        # under SW/BTST + connecting vias, datasheet §11 pt 6) needs emitter
        # pad-layer mirroring + grader backside-awareness and stays deferred.
        ic = by_ref.get(a.ic_ref)
        if ic is None or a.ic_ref not in positions or a.ref not in by_ref:
            return None
        ic_pos = positions[a.ic_ref]
        ic_rot = rotations.get(a.ic_ref, ic.rotation_deg)
        ic_pads = geom.pad_world_positions(ic, at=ic_pos, rot_deg=ic_rot)
        pad_pos = ic_pads.get(a.pin) if a.pin is not None else None
        if pad_pos is None:
            if not ic_pads:
                return None
            pad_pos = (sum(x for x, _ in ic_pads.values()) / len(ic_pads),
                       sum(y for _, y in ic_pads.values()) / len(ic_pads))
        comp = by_ref[a.ref]
        comp_rot = rotations.get(a.ref, comp.rotation_deg)
        return ic, ic_pos, ic_rot, ic_pads, pad_pos, comp, comp_rot

    def _bridge_step(self, a, comp, comp_rot, ic, ic_pos, ic_rot, ic_pads, pad_pos):
        """The auto GND bridge and the SR-890 decline; returns the anchor and pin2's pad."""
        by_ref, positions, rotations = self.by_ref, self.positions, self.rotations
        nets, bridge_decaps, moved = self.nets, self.bridge_decaps, self.moved
        auto_bridged, between_notes, gap = self.auto_bridged, self.between_notes, self.gap
        forced_rot, net_of, _is_gnd = self.forced_rot, self.net_of, self._is_gnd
        # Device-pin tightening: a decap should BRIDGE its power pin and the
        # nearest device GND pin so the decoupling loop (power-pin → cap → GND-pin)
        # is short on BOTH legs — not jam at the power pin with its GND pad flung at
        # the plane (the loop closes through the device, not a plane via). Auto-derive
        # the GND bridge → it flows through the between-pins (T5) placement below.
        # Scoped to ``a.tight`` (the gold tight_decaps path it was tuned on): on the
        # bare no-gold path the bridge over-reaches small LDO/load-switch packages
        # (pulling a cap to a distant GND pin) and regresses side/isolation — there
        # the single-pin pin-tight tuck below already shortens the hot leg.
        if (bridge_decaps and a.tight and a.offset is None and a.pin2 is None
                and a.face_pad is not None and a.pin in ic_pads and nets is not None
                and a.ref not in forced_rot):
            a = _maybe_bridge_to_gnd(a, comp, comp_rot, ic, ic_pos, ic_rot,
                                     ic_pads, net_of, _is_gnd, gap,
                                     positions, by_ref, rotations, set(moved))
            if a.pin2 is not None:    # bridge taken → lateral tuck applies below
                auto_bridged.add(a.ref)
        pad2_pos = ic_pads.get(a.pin2) if a.pin2 is not None else None
        # SR-890 — infeasible-bridge DECLINE. The bridged pose below is built
        # unconditionally; when the cap cannot straddle the pin pair it stands the
        # cap OFF both pins and every loop metric regresses against the plain
        # single-pin anchor (tps61235: loop area +124 %, mounting inductance +65 %).
        # Check first, and when the bridge loses, drop the second pin so the anchor
        # falls through to the single-pin path below — the constraint is accepted
        # and DECLINED, never silently traded (SR-850).
        # Scoped to recipe-compiled bridges: an AUTO-bridged decap
        # (``_maybe_bridge_to_gnd``) already re-seats its pose with the SR-84
        # loop-scored lateral tuck, which measures the same loop this predicate
        # would — so its bridges are chosen on a measurement already, and the
        # tight_decaps golds stay byte-identical.
        if (a.pin2 is not None and a.face_pad2 is not None and pad2_pos is not None
                and a.ref not in auto_bridged):
            _bpos, _brot = _between_pins_pose(comp, ic, ic_pos, ic_rot, pad_pos,
                                              pad2_pos, a.face_pad, a.face_pad2, gap)
            _note = _between_pins_decline(a, comp, comp_rot, ic, ic_pos, ic_rot,
                                          pad_pos, pad2_pos, gap, _bpos, _brot)
            if _note is not None:
                between_notes.append(_note)
                # deliberate rebind of the loop's anchor, exactly as the
                # auto-bridge above rebinds it — the amended (bridge-less) anchor
                # is what the rest of this iteration must place.
                a = replace(a, pin2=None, face_pad2=None)
                pad2_pos = None
        return a, pad2_pos

    def _place_between_pins(self, a, comp, comp_rot, ic, ic_pos, ic_rot, ic_pads, pad_pos, pad2_pos,
            _tuck):
        """T5: seat a cap bridging its two pins."""
        by_ref, positions, rotations = self.by_ref, self.positions, self.rotations
        half, channel_mm, moved = self.half, self.channel_mm, self.moved
        tight_ics, tight_clean = self.tight_ics, self.tight_clean
        auto_bridged, between_notes, gap = self.auto_bridged, self.between_notes, self.gap
        forced_rot, net_of, _record = self.forced_rot, self.net_of, self._record
        # T5 between-pins: anchor the cap at the two pins' MIDPOINT, pushed out
        # *perpendicular to the pin-pair axis* (straight off the IC edge the two
        # pins share — not the diagonal midpoint radial, which lands both pads
        # far from their pins) just past the courtyard, and oriented so face_pad
        # faces pin and face_pad2 faces pin2. The cap bridges the pin pair, so
        # its commutation loop is the bare pin-to-pin gap.
        pos, comp_rot = _between_pins_pose(
            comp, ic, ic_pos, ic_rot, pad_pos, pad2_pos,
            a.face_pad, a.face_pad2, gap)
        # Two caps bridging to the same GND pin converge at the midpoint; slide
        # this one along the pin-pair axis (away from the already-placed one,
        # toward its own power pin) so both keep balanced, short loop legs — a
        # deterministic separation SEED, not left to the legalizer to scatter.
        axx, axy = pad2_pos[0] - pad_pos[0], pad2_pos[1] - pad_pos[1]
        an = math.hypot(axx, axy) or 1.0
        axis = (axx / an, axy / an)
        # SR-84 lateral perp tuck: for an AUTO-bridged decap, replace the
        # first-clear separation slide with a loop-scored lateral search
        # along the same axis, and FREEZE the cleared pose (via
        # ``tight_clean`` — auto-bridging is gated on ``a.tight``) so the
        # legalizer + grid snap can't drift it off the loop-minimal tuck.
        # The search's clearance bounds make freezing safe: every accepted
        # candidate clears different-net pads AND placed-companion
        # courtyards. No feasible candidate → the legacy slide, un-frozen
        # (the legalizer separates residual overlaps as before). Explicit
        # recipe pin2 anchors never enter ``auto_bridged`` ⇒ byte-identical.
        tucked = (_lateral_tuck_bridge(
            a, comp, comp_rot, ic, ic_rot, ic_pads, net_of, pos, axis,
            pad_pos, pad2_pos, gap, positions, by_ref, rotations,
            set(moved))
            if a.ref in auto_bridged else None)
        if tucked is not None:
            pos = tucked
            tight_clean.add(a.ref)
        else:
            pos = _separate_along_axis(a.ref, pos, comp, comp_rot, axis,
                                       positions, by_ref, rotations,
                                       set(moved))
        if (_drop := _forced_rotation_dropped(a, comp_rot, forced_rot)):
            between_notes.append(_drop)
        rotations[a.ref] = comp_rot
        bhw, bhh = geom._half_extents_at(comp, comp_rot)
        # a decap bridge packs at the bare courtyard (a balanced
        # both-legs-short SEED) but is NOT frozen: where two caps bridge toward
        # the same GND pin, or the later output-cap row lands on one, the
        # legalizer must be free to separate them (freezing pins in a short).
        # ``_tuck`` (tight OR bare no-gold) ⇒ bare courtyard; the gold corpus
        # never reaches this auto-bridge except via ``a.tight`` (byte-identical).
        inflate = 0.0 if _tuck else channel_mm
        half[a.ref] = _half_entry(bhw, bhh, inflate)
        if a.tight:
            tight_ics.add(a.ic_ref)
        positions[a.ref] = pos
        _record(a)

    def _place_offset(self, a, comp, comp_rot, ic, ic_rot, ic_pads, pad_pos):
        """An explicit offset in the anchor IC's rotated frame."""
        positions, rotations, half, cfg = self.positions, self.rotations, self.half, self.cfg
        channel_mm, nets, tight_ics = self.channel_mm, self.nets, self.tight_ics
        _record = self._record
        # Explicit offset, rotated into the anchor's frame (pad offsets are
        # footprint-local; KiCad rotates them at R(-frot) in its y-down frame —
        # F1; geom._rotate2 is that convention, same as pad_world_positions, so
        # the offset lands in the IC's *real* rotated frame, not y-mirrored —
        # the SOIC 90/270 pad-rotation lesson).
        ox, oy = a.offset
        dx_off, dy_off = geom._rotate2(ox, oy, ic_rot)
        pos = (pad_pos[0] + dx_off, pad_pos[1] + dy_off)
        positions[a.ref] = pos
        # Phase 19 D1+: trace-length-optimal orientation. The offset places
        # the body; left un-oriented it keeps the spec default, which lands a
        # cap's net pad on the wrong side (a VOUT cap north of the IC with its
        # VOUT pad facing *away* from the VOUT pin — longer loop, off the
        # datasheet). When ``orient`` is set, pick the grid rotation
        # (0/90/180/270) that puts ``face_pad`` closest to the anchor pin.
        if a.orient and a.face_pad is not None and a.pin is not None:
            conns = _trace_conns(a.face_pad, ic, a.ic_ref, a.pin, ic_pads,
                                 ic_rot, a.ref, nets)
            comp_rot = _orient_min_trace(comp, pos, comp_rot, conns,
                                         role=a.role)
            # SR-596: the per-cluster rotation trial overrides the {base,
            # base+180} pick. Forced BEFORE the extents below, so the grown
            # courtyard, the legalizer and the scorer all see the real angle.
            if cfg.cluster_rot_force and a.ref in cfg.cluster_rot_force:
                comp_rot = cfg.cluster_rot_force[a.ref] % 360.0
            rotations[a.ref] = comp_rot
            bhw, bhh = geom._half_extents_at(comp, comp_rot)
            # slice 2: an intent (gold-replay) anchor packs at the BARE
            # courtyard — the gold is a tightly-tucked routed board, so the
            # routing-channel margin would loosen the realized cluster off it.
            inflate = 0.0 if a.tight else channel_mm
            half[a.ref] = _half_entry(bhw, bhh, inflate)
            if a.tight:
                tight_ics.add(a.ic_ref)
        _record(a)

    def _defer_to_edge(self, a, comp, comp_rot, ic, ic_pos, ic_rot, pad_pos, _tuck):
        """T1a: compute the edge-normal geometry and queue the cap on its IC edge."""
        rotations, half, cfg, channel_mm = self.rotations, self.half, self.cfg, self.channel_mm
        tight_ics, edge_groups = self.tight_ics, self.edge_groups
        # T1a edge-normal pin-local anchor. Escape along the IC courtyard-edge
        # normal nearest the pin (axis-aligned ⇒ clean 0/90 orientation). The
        # placement itself is deferred to the per-edge packing pass below.
        # Session 11 B2: a ``side_hint`` re-groups the companion onto the
        # datasheet figure's edge instead of the geometrically nearest one,
        # and marks it for the corner clamp in the packing pass. No hint ⇒
        # byte-identical legacy path.
        u = _escape_normal(ic, ic_pos, ic_rot, pad_pos)
        hinted = False
        if a.side_hint is not None:
            uh = _hinted_escape_normal(a.side_hint, u, ic, ic_pos, ic_rot,
                                       pad_pos)
            if uh is not None:
                u, hinted = uh, True
        if a.orient:
            # E2: rotate the companion so a pad faces the anchor pin (closes the
            # pin→pad budget + shortens the hot-loop trace). Recompute its grown
            # courtyard half at the new angle — the legalizer + scorer key off
            # ``rotation_deg`` / the half map, so a stale extent here mis-pushes
            # neighbours (the D2 reason orientation was deferred).
            comp_rot = _orient_toward(comp, a.face_pad, u[0], u[1])
            # SR-1404: that angle prices ONE leg of a two-leg loop, so a
            # _loop_orient_search trial may override it. Everything below —
            # the grown courtyard half, the row's tangential demand, the
            # pin-local target — is then computed from the forced angle, so a
            # trial placement is a real placement, not a post-hoc rotate.
            if cfg.loop_orient_force and a.ref in cfg.loop_orient_force:
                comp_rot = cfg.loop_orient_force[a.ref] % 360.0
            # SR-596 per-cluster rotation trial — same seam, applied after the
            # SR-1404 force so a board that opts into both gets the cluster
            # choice (the two are measured independently; no shipped recipe
            # enables both).
            if cfg.cluster_rot_force and a.ref in cfg.cluster_rot_force:
                comp_rot = cfg.cluster_rot_force[a.ref] % 360.0
            rotations[a.ref] = comp_rot
            bhw, bhh = geom._half_extents_at(comp, comp_rot)
            # A ``tight`` side_hint anchor (recipe ``tight_decaps``) — and a
            # ``_bare`` no-gold companion — legalizes at the BARE courtyard (no
            # routing-channel inflation), so the legalizer keeps the cap at its
            # bare pin-local target instead of spreading it off the pin (drives
            # M6→0 / proximity↑ toward the hand's tucked gaps). Mirrors the
            # explicit-offset (intent) branch above. The cap→pin pull is along
            # the escape normal, so the channel between neighbours is unaffected.
            # Scoped to ``_tuck`` ⇒ gold corpus (offset/tight anchors) unchanged.
            inflate = 0.0 if _tuck else channel_mm
            half[a.ref] = _half_entry(bhw, bhh, inflate)
            if a.tight:
                tight_ics.add(a.ic_ref)
        perp = (-u[1], u[0])
        # SR-1901: the row packs BODIES — true size, and the body's centre is the
        # footprint origin plus its courtyard offset (zero for a centred part).
        (cox, coy), (chw, chh) = _part_center_half(comp, comp_rot)
        perp_half = abs(perp[0]) * chw + abs(perp[1]) * chh
        # body half-extent along the escape normal ``u`` (radial) — feeds the
        # rank-wrapping depth so a 2nd rank clears the 1st (item #1 spoke).
        u_half = abs(u[0]) * chw + abs(u[1]) * chh
        # tangential (along-edge) coords: the pin, and the cap centre when its
        # face pad sits on the escape line (lateral 0) — the packer separates
        # the *bodies*, so it works off the centre.
        t_pin = pad_pos[0] * perp[0] + pad_pos[1] * perp[1]
        fo = (geom.pad_world_positions(comp, at=(0.0, 0.0), rot_deg=comp_rot)
              .get(str(a.face_pad)) if a.face_pad is not None else None)
        fo_p = (fo[0] * perp[0] + fo[1] * perp[1]) if fo else 0.0
        edge_groups.setdefault((a.ic_ref, u), []).append(dict(
            a=a, ic=ic, ic_pos=ic_pos, ic_rot=ic_rot, comp=comp,
            comp_rot=comp_rot, pad_pos=pad_pos, u=u, perp_half=perp_half,
            u_half=u_half, t_pin=t_pin,
            t_centre=t_pin - fo_p + (cox * perp[0] + coy * perp[1]),
            hinted=hinted))



def _apply_relative_anchors(rel, by_ref, positions, rotations, half, cfg,
                            channel_mm: float = 0.0, nets=None,
                            bridge_decaps: bool = False):
    """Place each relative-anchored companion tight against its anchor part's pad.

    Runs *after* the cascade/global pass, so the anchor part already has a
    position. Mutates ``positions`` and returns ``(moved, frozen, targets)``:

    - ``frozen`` — for each *hard* anchor, **both** the companion and its anchor
      part. The legalizer skips a both-fixed pair, so the tight pose survives;
      neighbours are pushed off the pair instead. (A hot-loop decap must hug its
      IC pin closer than a routing channel allows, so the pair is pinned together
      rather than letting the channel margin force them apart.)
    - ``targets[ref] = (ic_ref, pin, max_dist_mm)`` feeds the scorer's
      ``relative_anchor_violation``.

    ``side="opposite"`` (backside) is deferred in V1. An explicit ``offset`` lands
    in the anchor's rotated frame; otherwise the companion auto-places just beyond
    the pad along the outward radial, its near courtyard edge ``rel_gap_mm`` from
    the pad (the *bare* courtyard — no routing-channel margin — so it sits tight).
    """
    p = _RelAnchorPass(rel, by_ref, positions, rotations, half, cfg, channel_mm, nets,
                       bridge_decaps)

    # T1d: radial pin-local anchors are deferred to a per-IC-edge packing pass
    # (below) so caps on *different* pins of the same edge can't collide — the
    # cross-pin short that made the hard "datasheet mode" DRC-dirty. Each entry in
    # ``edge_groups[(ic_ref, u)]`` (one IC edge) carries the geometry computed
    # here. Between-pins / explicit-offset anchors place inline as before.
    for a in sorted(rel, key=lambda a: (a.ic_ref or "", a.pin or "", a.order, a.ref)):
        p.place(a)

    # Pass 2 — separate each IC edge's caps along the edge (1-D), each kept at its
    # own pin-local radial. Sort by tangential position, then resolve overlaps with
    # a *symmetric* push-apart: an overlapping pair moves half each, so the spread
    # is centred on the cluster and no single cap is flung to the end of a row
    # (the one-directional left-pack did that). After convergence no two caps on
    # the edge overlap, whether or not the pair is frozen — T1d closes the
    # hard-mode cross-pin short while keeping every cap as near its pin as the edge
    # length allows. A cap whose pin is uncrowded never moves (``lateral`` 0).
    for (gic, gu), caps in p.edge_groups.items():
        p.pack_edge(gic, gu, caps)
    p.freeze_tight_pairs()
    p.bare_ic_courtyards()
    return p.moved, frozenset(p.frozen), p.targets, p.between_notes

