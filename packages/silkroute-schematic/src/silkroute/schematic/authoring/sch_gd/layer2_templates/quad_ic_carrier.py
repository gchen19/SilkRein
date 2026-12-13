"""quad_ic_carrier motif (SR-396) — per-side companion assignment for a multi-side IC.

SR-396's finding: **no Layer-2 motif poses a large multi-side IC's companions by
side.** Everything that hangs off a big IC is arranged by whichever mechanism
happens to fire — ``decoupler`` snaps bypass caps to their own Vcc pins,
``comb`` builds per-side teeth for supply pins, ``bypass_rail`` does cap rows
on the right edge only, ``lane_arbiter`` lanes a SINGLE-edge IC's groups — and
the leftovers (a GPIO pull-up, a strap, a series resistor) fall to the generic
force-directed placer, which has no notion of "this pin is on the bottom edge,
so its resistor belongs below the chip".

Measured on ``four_sided_chip`` (a 16-pin QFN, 4 pins/side): both GPIO pull-ups
anchor on pins 1 and 4, i.e. the **bottom** side, and the generic placer drops
them wide with long L-shaped ``IO1``/``IO2`` runs wrapping around the body.
That is SR-396's "there is no single owner of 'this IC has pins on four sides;
here is where each companion group goes'", concretely.

WHAT THIS OWNS, AND WHAT IT DELIBERATELY DOES NOT
-------------------------------------------------
Owns: **2-pin non-capacitor companions** whose anchor net is strictly
``{IC pin, companion pin}`` and whose far side is a rail or GND — pull-ups,
pull-downs, series terminators. Each is posed in its own anchor pin's outward
corridor, so the companion lands on the side its pin lives on.

Does NOT own:

* **capacitors** — ``decoupler`` (positions, per-Vcc-pin) and ``comb``
  (per-side teeth) already own those, and SR-396 is explicit that promoting
  ``comb``'s per-side ``oa``/``ca``/``rotset`` math is lower-risk than
  replacing it. Touching caps here would fight rank-2 ``comb`` on its own
  fixtures.
* **the IC itself** — no shipped motif repositions a multi-pin IC, and moving
  it would strand every cap ``decoupler`` already snapped to its old pin
  positions (the SR-394 argument).
* **single-edge ICs** — ``lane_arbiter`` explicitly handles that case (SR-396
  notes the asymmetry). This requires connected pins on **≥3** axis-quantized
  sides, which is exactly the gap.

POSE DEFERRED — MEASURED, and the blocker is structural
-------------------------------------------------------
This arc ships the FOUNDATION (recognizer + per-side assignment + the
occupancy-aware pose + the ``placed_so_far`` seam) and DEFERS turning the
pose on. It is NOT registered in ``registry.LEVERS``, so the selector can
never pick it; it is reachable only via the explicit
``_run_once(quad_ic_carrier=True)`` kwarg, for the follow-up. Same shape as
SR-402's "foundation shipped, pose deferred".

Two measured facts about SR-396's acceptance criterion, both worth reading
before picking this up:

1. **Only ONE corpus fixture actually exercises a four-sided carrier.**
   SR-396 requires ``four_sided_chip`` *and* ``mcu_quad_decoupling`` to
   improve, but ``mcu_quad_decoupling`` models its 32-pin chip as
   ``Conn_01x33`` — a SINGLE-edge placeholder. The ≥3-side gate correctly
   declines it, and ``mcu_decoupling_congestion`` / ``mcu_dec_bank`` too
   (all byte-identical). ``four_sided_chip``'s ``QFN16_SYM:QFN16`` is the
   only genuine multi-side symbol in the corpus.
2. **``four_sided_chip``'s single HARD is out of this motif's reach.** It is
   ``power_symbol 'VCC' overlaps annotation '[Value] 100nF'`` — a DECAP-side
   caption/glyph collision on the right edge, i.e. ``decoupler``/``comb``
   territory, which SR-396 itself says to promote rather than replace. No
   amount of companion posing moves that number.

What the pose DOES achieve geometrically is exactly what SR-396 asked: R1/R2
stop being flung wide with L-shaped ``IO1``/``IO2`` runs wrapping the body
and tuck under the bottom edge with short stubs. It loses on ANNOTATIONS:

    off (baseline)                     (0, 1, 0, 3)
    pose, pool from part_at            (0, 1, 2, 5)   +2 annotation_over_annotation
    pose + placed_so_far pool patch    (0, 1, 2, 5)   (same)
    pose + a caption allowance         (0, 3, 0, 4)   +2 wire_through_own_power_body

ROOT CAUSE, and the concrete unblocker: **the occupancy pool models bodies,
foreign pin tips and stub rays — but NOT Reference/Value captions**, which
the serializer places later. A 1.5 mm resistor body carries a ~5 mm caption
pair, so a body-clear corridor is routinely caption-hostile; and padding the
collision box to reserve caption room just relocates the pose into slots
where its own power-glyph stub pierces its own glyph body. The fix is for a
pose to place its own captions instead of leaving them to the generic
placer: ``Geometry.annotation_hints`` already exists and the comb planner
already uses it, but ``LocalLayout`` has no such field, so a Primitive
cannot emit hints today. Threading ``annotation_hints`` through
``LocalLayout`` → ``glue`` is the next step for this arc.

WHY IT IS A SELECTOR-GATED LEVER, NOT A DEFAULT POSE
----------------------------------------------------
It repositions parts inside an already-solved layout, which is the same
cascade class as ``bootstrap_cap`` (SR-404; retired from the registry by SR-2842,
as no fold ever accepted it), ``fb_divider`` (SR-401) and
``compensation_network`` (SR-405) — all three measured 3-better/7-worse
default-on and 3-better/0-worse selector-gated. SR-396's own acceptance criterion
says the same thing ("if shipped as a lever: byte-identical when not
triggered"). ``ctx.use_quad_ic_carrier`` defaults False ⇒ ``detect`` returns
``[]`` ⇒ every emission is byte-identical to pre-SR-396.

The pose is chosen with the shared occupancy corridor search
(``pose_corridor``, extracted for SR-401/SR-419), not computed from the anchor
pin's outward axis alone. That distinction is the whole reason SR-401 won where
its naive predecessor regressed: at template time no wires exist yet, so the
pool is bodies + foreign pin tips + a ray standing in for each stub Layer-1
will route. Companions are posed SEQUENTIALLY against ONE shared pool (the
SR-402 pattern) so two companions on the same side cannot claim the same
corridor.
"""
from __future__ import annotations

import dataclasses
from typing import Optional

from ..ir import LocalLayout, PinRef, WireSeg
from . import pose_corridor
from .por_rc import _C_SYMS, _OTHER_PASSIVE_SYMS, _R_SYMS, _SW_SYMS, _is_gnd, _is_rail
from .primitive import Match, Primitive, TemplateContext, register

_GRID_MM = 1.27

#: A "large multi-side IC" — below this pin count a 3-sided part is a
#: transistor/regulator whose companions the analog motifs already own.
_MIN_IC_PINS = 8

#: Tap lengths tried outward from the anchor pin, short first (a short leg is
#: less to collide with — ``pose_corridor``'s own preference order).
_TAP_LENGTHS = (5.08, 7.62, 10.16, 12.7, 15.24)
#: Lateral offsets along the IC edge, tried centre-out. Same-side companions
#: need somewhere to go when the straight-out corridor is taken.
_LATERAL = (0.0, 2.54, -2.54, 5.08, -5.08, 7.62, -7.62)


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


def _side_of(outward) -> Optional[tuple[float, float]]:
    """Axis-quantized side of a pin, or ``None`` for a degenerate outward."""
    ox, oy = outward
    if abs(ox) >= abs(oy):
        return (1.0 if ox > 0 else -1.0, 0.0) if ox != 0.0 else None
    return (0.0, 1.0 if oy > 0 else -1.0)


class QuadIcCarrierPrimitive:
    """Per-side pose for a multi-side IC's 2-pin companions (SR-396)."""

    name = "quad_ic_carrier"

    # -- detection -----------------------------------------------------------

    def detect(self, ctx: TemplateContext) -> list[Match]:
        if not getattr(ctx, "use_quad_ic_carrier", False):
            return []                      # OPT-IN: byte-identical when off
        from ...sch.geometry import pin_outward_unit
        from ...sch.power_symbols import power_symbol_for

        circuit = ctx.circuit
        nets = list(getattr(circuit, "nets", []) or [])
        parts_by_ref = {p.ref: p for p in getattr(circuit, "parts", [])}
        if not nets or not parts_by_ref:
            return []

        sym_of = {r: (ctx.symbol_of(r) or "") for r in parts_by_ref}
        net_nodes: dict[str, list[tuple[str, str]]] = {}
        pin_count: dict[str, int] = {}
        for net in nets:
            net_nodes[net.name] = list(net.nodes)
            for ref, _pad in net.nodes:
                pin_count[ref] = pin_count.get(ref, 0) + 1

        def is_passive(ref: str) -> bool:
            return sym_of.get(ref, "") in (
                _R_SYMS | _C_SYMS | _OTHER_PASSIVE_SYMS | _SW_SYMS)

        def nets_of(ref: str) -> list[str]:
            return [n for n, nodes in net_nodes.items()
                    if any(r == ref for r, _ in nodes)]

        def side_of_pin(ref: str, pad: str):
            part = ctx.part_at.get(ref)
            if part is None:
                return None
            try:
                return _side_of(pin_outward_unit(part, pad, ctx.catalog))
            except Exception:
                return None

        out: list[Match] = []
        claimed: set[str] = set()
        for ic in sorted(parts_by_ref):
            if is_passive(ic) or pin_count.get(ic, 0) < _MIN_IC_PINS:
                continue
            # SR-396's gate: connected pins on >=3 axis-quantized sides. A
            # single-edge IC is lane_arbiter's, by that lever's own design.
            pin_sides = {}
            for net_name, nodes in net_nodes.items():
                for ref, pad in nodes:
                    if ref != ic:
                        continue
                    s = side_of_pin(ic, pad)
                    if s is not None:
                        pin_sides[pad] = s
            if len({s for s in pin_sides.values()}) < 3:
                continue

            # 2-pin non-cap companions on a STRICT two-node net with the IC.
            companions: list[dict] = []
            for net_name, nodes in net_nodes.items():
                if len(nodes) != 2 or power_symbol_for(net_name):
                    continue
                ic_hits = [(r, p) for r, p in nodes if r == ic]
                others = [(r, p) for r, p in nodes if r != ic]
                if len(ic_hits) != 1 or len(others) != 1:
                    continue
                cref, cpad = others[0]
                if cref in claimed or pin_count.get(cref, 0) != 2:
                    continue
                csym = sym_of.get(cref, "")
                if csym not in _R_SYMS:
                    continue         # caps are decoupler/comb's; L/SW out of scope
                cnets = nets_of(cref)
                far = next((n for n in cnets if n != net_name), None)
                if len(cnets) != 2 or far is None:
                    continue
                if not (_is_rail(far, power_symbol_for)
                        or _is_gnd(far, power_symbol_for)):
                    continue         # a signal-to-signal series R is not ours
                ic_pad = ic_hits[0][1]
                side = pin_sides.get(ic_pad)
                if side is None:
                    continue
                companions.append({
                    "ref": cref, "sig_pad": cpad, "net": net_name,
                    "ic_pad": ic_pad, "side": side, "far_net": far,
                })
            if not companions:
                continue

            # Deterministic order: by side, then along the edge, then ref.
            def _key(c):
                w = ctx.pin_world(ic, c["ic_pad"]) or (0.0, 0.0)
                return (c["side"], w[0], w[1], c["ref"])
            companions.sort(key=_key)
            claimed.update(c["ref"] for c in companions)
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(ic, companions[0]["ic_pad"]),
                member_refs=tuple(c["ref"] for c in companions),
                meta={"ic_ref": ic, "companions": companions,
                      "sides": sorted({c["side"] for c in companions})},
            ))
        return out

    # -- emission ------------------------------------------------------------

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        from ...sch.geometry import pin_outward_unit

        m = match.meta
        ic = m["ic_ref"]
        comps = m["companions"]
        if any(ctx.part_at.get(c["ref"]) is None for c in comps):
            return LocalLayout()

        own = {c["ref"] for c in comps}
        # The pool must see where EARLIER motifs put their parts, not where the
        # generic placer left them. The decoupler has already snapped the bypass
        # caps to their own Vcc pins by the time this runs, and on a four-sided
        # chip one of those caps sits in exactly the corridor a bottom-edge
        # companion wants — measured as annotation_over_annotation before this
        # patch. ``ctx.part_at`` still holds the caps' pre-decoupler seeds, so
        # build the pool against a patched copy (SR-396's enabling change).
        pool_ctx = self._patched_ctx(ctx)
        # Exempt our own companions' bodies+pins and the IC's BODY (a tap must
        # start at its edge) — but KEEP every other IC pin: their not-yet-routed
        # stubs are exactly what a companion must not sit on (SR-419's lesson).
        pool = pose_corridor.build_occupancy(
            pool_ctx, exclude_bodies=own | {ic}, exclude_pins=own,
            own_pin=(ic, comps[0]["ic_pad"]))

        placed: dict = {}
        wires: list[WireSeg] = []
        handled: set[str] = set()
        for c in comps:
            node = ctx.pin_world(ic, c["ic_pad"])
            part = ctx.part_at[c["ref"]]
            if node is None:
                return LocalLayout()
            try:
                ow = _side_of(pin_outward_unit(ctx.part_at[ic], c["ic_pad"],
                                               ctx.catalog))
            except Exception:
                ow = None
            if ow is None:
                continue
            best = best_cost = None
            for plan in self._plans(node, ow, c, part, ctx):
                cost = pose_corridor.plan_cost(plan, pool, c["net"],
                                               (ic, c["ic_pad"]))
                # MIN-select, not first-clear: a fully-clear plan scores 0.0, so
                # this reproduces first-clear when one exists and degrades
                # gracefully when none does (SR-401's recorded trap).
                if best_cost is None or cost < best_cost:
                    best, best_cost = plan, cost
                    if cost == 0.0:
                        break
            if best is None:
                continue
            placed.update(best["placed"])
            wires.extend(w for w in best["wires"]
                         if abs(w.a[0] - w.b[0]) > 1e-6
                         or abs(w.a[1] - w.b[1]) > 1e-6)
            handled.add(c["net"])
            # Sequential against ONE pool (SR-402): a posed companion becomes an
            # obstacle — body AND its drawn legs — so the next companion on the
            # same side can neither take its slot nor cross its run.
            for bb in best["boxes"]:
                pool.add(bb, net=c["net"], key=(c["ref"], "body"), kind="body")
            for w in best["wires"]:
                pool.add_segment(w.a, w.b, net=c["net"],
                                 key=(c["ref"], "leg"), kind="wire")

        if not placed:
            return LocalLayout()
        return LocalLayout(placed_parts=placed, wires=wires,
                           handled_nets=frozenset(handled))

    def _plans(self, node, ow, c, part, ctx):
        """Candidate poses for one companion: body along the pin's outward axis
        (signal pad inboard, rail pad outboard — the idiomatic pull-up), tried
        short-tap-first and centre-out laterally."""
        nx, ny = _snap(node[0]), _snap(node[1])
        ox, oy = ow
        # Lateral axis is the IC edge direction (perpendicular to outward).
        lx, ly = (0.0, 1.0) if ox != 0.0 else (1.0, 0.0)
        rotations = (90.0, 270.0) if ox != 0.0 else (0.0, 180.0)
        for tap in _TAP_LENGTHS:
            for lat in _LATERAL:
                cxy = (_snap(nx + ox * tap + lx * lat),
                       _snap(ny + oy * tap + ly * lat))
                rot, sig_w = pose_corridor.orient(
                    part, cxy, c["sig_pad"], (nx, ny), rotations, ctx.catalog)
                bb = self._body(part, cxy, rot, ctx)
                if bb is None:
                    continue
                wires = [WireSeg(a=(nx, ny), b=(sig_w[0], sig_w[1]),
                                 net=c["net"])]
                if lat != 0.0:
                    # Dogleg: straight out, then along the edge to the body.
                    knee = (_snap(nx + ox * tap), _snap(ny + oy * tap))
                    wires = [WireSeg(a=(nx, ny), b=knee, net=c["net"]),
                             WireSeg(a=knee, b=(sig_w[0], sig_w[1]),
                                     net=c["net"])]
                yield {"placed": {c["ref"]: (cxy, rot)}, "wires": wires,
                       "boxes": [bb]}

    @staticmethod
    def _patched_ctx(ctx):
        """``ctx`` with ``part_at`` updated to the positions motifs earlier in
        this pass already chose (``ctx.placed_so_far``). Returns ``ctx`` itself
        when nothing has moved, so the pool is unchanged in that case."""
        moved = getattr(ctx, "placed_so_far", None) or {}
        if not moved:
            return ctx
        patched = dict(ctx.part_at)
        for ref, pose in moved.items():
            part = patched.get(ref)
            if part is None:
                continue
            try:
                (px, py), rot = pose
            except Exception:
                continue
            patched[ref] = dataclasses.replace(
                part, at_mm=(px, py), rotation_deg=rot)
        return dataclasses.replace(ctx, part_at=patched)

    @staticmethod
    def _body(part, centre, rot, ctx):
        from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

        from ...sch.geometry import body_world_bbox
        lib = getattr(part, "symbol", None) or default_symbol_for(
            part.ref, getattr(part, "footprint", ""))
        trial = dataclasses.replace(part, at_mm=centre, rotation_deg=rot)
        try:
            return body_world_bbox(trial, lib, ctx.catalog)
        except Exception:
            return None


_quad_ic_carrier: Primitive = register(QuadIcCarrierPrimitive())
