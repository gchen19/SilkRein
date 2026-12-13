"""compensation_network motif — recognize-then-draw (switching-regulator family, SR-405).

Recognizes the **type-II loop compensation** network hanging off an externally
compensated regulator's ``COMP``/``ITH``/``VC`` pin: a series resistor into a
dangling node that terminates in a capacitor to ground, optionally with a small
high-frequency cap straight from the COMP pin to ground::

        COMP  o--+--[ Rc ]--+
                 |          |
                === Chf    === Cc          (Chf optional; Cc required)
                 |          |
                GND        GND

Type I (``Cc`` alone, no ``Rc``) is a real, shippable degenerate — not a
malformed type II — and is recognized as a variant flag.

Idiomatic drawing: a vertical R-then-C column below the COMP pin with the tap
taken horizontally, GND under the cap. It belongs with the other small-signal
control passives (SS, RT), visually separated from the power stage (input caps /
inductor / output caps) — keeping control and power distinct is the whole
readability point of a power schematic.

WHY THIS MOTIF EXISTS BEFORE THE SEAM MOVES (SR-407)
---------------------------------------------------
The shape ``series R -> node -> C -> GND`` is **structurally identical** to
``rc_lowpass``, one of the library's oldest and most broadly-firing motifs. That
collision is measured, not hypothetical: routing ``ctx.symbol_of`` through
``_lib_id`` (the "cheap fix" SR-407 considers) wakes ``rc_lowpass`` on this corpus
and it takes **5 of the 6** COMP networks — ``tps61088``, ``tps65263`` x3,
``tps7h4012``. So this motif has to own ``COMP``/``ITH``/``VC`` *before* SR-407
step 4, or the seam moves and the wrong motif poses them.

The discriminator is NOT primarily the net name. Per SR-405's follow-up research,
the sharp test is the **dangling internal node**::

    degree(mid) == 2      # Rc's far node holds ONLY Rc and Cc, and goes nowhere
    degree(comp) in {2,3} # the regulator pin, Rc, and at most one Chf

In an ``rc_lowpass`` the R's far node has degree >= 3, because the filtered
signal continues on to whatever it drives. That is structural and survives a
fixture with no helpful net names. Both signals are used: the name anchors,
the degree decides.

Anchored on NET NAMES, not pin names
------------------------------------
Same as the rest of this family (see ``bootstrap_cap.py``): the regulator
fixtures carry no ``_lib_symbols``, so ``PartSpec.symbol`` is ``None`` and the
``Device:R``/``Device:C`` allow-list idiom never fires. Parts are classed by
``_util.two_pin_class`` (symbol when present, ref prefix otherwise) and roles come
from ``sch.net_roles.rail_role`` — the shared stem table, so this motif does not
grow its own COMP regex.

MEASURED — 5 type-II instances across 4 fixtures
------------------------------------------------
Every COMP-role net in the corpus, with the mid-node degree that decides it::

    tps61088    COMP   -> [U1.18, R3]   COMP_RC  -> [R3, C6]    deg(mid)=2  OK
    tps65263    COMP1  -> [U1.23, R7]   N_COMP1  -> [R7, C14]   deg(mid)=2  OK
                COMP2  -> [U1.7,  R8]   N_COMP2  -> [R8, C15]   deg(mid)=2  OK
                COMP3  -> [U1.18, R9]   N_COMP3  -> [R9, C16]   deg(mid)=2  OK
    tps7h4012   COMP   -> [U1.43, R3]   COMP_RC  -> [R3, C8]    deg(mid)=2  OK
    tps546c23   COMP   -> [U1.37, R2]   R2 far net = GND, no cap    DECLINED

``tps546c23`` is listed in SR-405's table as an instance but is measurably NOT a
compensation network: its ``COMP`` net has only ``U1.37`` and ``R2``, and ``R2``'s
far end is ``GND`` directly — there is no capacitor anywhere on the path. A
resistor from COMP to ground is not a type-I or type-II network and there is
nothing to pose, so the recognizer declines it rather than inventing a shape.
(SR-405's "8 instances" is a component tally; the network count is 6, of which 5
are genuine.)

The corpus names the internal node consistently (``COMP_RC``, ``N_COMP<n>``) and
``rail_role`` maps those to ``comp_mid`` — used as a CORROBORATING signal, never
required, since it is a convention of these fixtures and not of the format.

Internally-compensated parts have no COMP pin at all — ``lmr33630``, ``lt8640``,
``lt8640s``, ``adp5052``, ``tps546c25``, ``tps59124``, ``max38641``. The
recognizer simply never fires there and those fixtures stay byte-identical, which
is the primary negative test.

False-trigger guards
--------------------
  (a) the COMP net must carry exactly one **>=3-pin IC** pin — the regulator;
  (b) the mid node must have **degree exactly 2** ({Rc, Cc}) — the dangling-node
      test that separates this from ``rc_lowpass``;
  (c) the COMP net degree must be in {2, 3} — pin + Rc, plus at most one Chf;
  (d) ``Cc``'s far leg must be ground;
  (e) the COMP net must not itself be a recognized power rail.

``rc_lowpass`` carries the reciprocal guard (it declines when its input net has a
``comp`` role), so the two are disjoint by construction rather than by
registration order — SR-405 is explicit that the order-dependent "fix" used for the
``rc_lowpass``/``opamp_sallen_key`` coupling must not be repeated here, and the
test asserts independence under swapped registration order.

STATUS: the RECOGNIZER is done; the POSE is not
------------------------------------------------
What is proven here is **ownership** — the 5 real networks are recognized, nothing
else in the 70-fixture corpus is, and ``rc_lowpass`` provably declines them. That
is what SR-405 needs to land before SR-407 step 4 moves the seam.

The ``emit`` pose below is a FIRST-ORDER column and does **not** yet earn its
lever. Measured with the dev gate::

    tps61088               default (0,4,3,14) -> lever on (1,3,2,16)
    compensation_network   default (0,0,1,2)  -> lever on (1,0,0,5)

Both trade a HARD for a LETHAL ``inter_net_wire_crossing``: the lateral tap runs
straight across the nets of the pins adjacent to COMP. Shortening the tap to one
grid step is worse still ((1,5,2,18) on tps61088), so this is not a constant to
tune — the pose needs to know what is already occupying the space it is dropping
into, which the other cascade-prone levers in this family solve by consulting
occupancy rather than by picking a better offset.

This is SAFE to carry meanwhile: the rank-17 lever accepts only on strictly fewer
serialized (lethal, HARD), so a pose that regresses is DECLINED on every fixture
and every build stays byte-identical. The lever row exists so the next pose
iteration has a measurement harness to be judged by, not because it currently
wins anything.
"""
from __future__ import annotations

import dataclasses
from typing import Optional

from silkroute.core.authoring.sch.net_roles import is_ground_net, rail_role

from .._util import _snap_grid, is_two_pin, net_ics
from ..ir import LocalLayout, PinRef, WireSeg
from . import pose_corridor
from .primitive import Match, Primitive, TemplateContext, register

_GRID_MM = 1.27
_PIN_SPAN = 6.35        # one pin-span; the stub length used across this family
_COL_PITCH = 7.62       # tap -> first body in the column
# R -> C gets ONE extra grid step. At a flat _COL_PITCH the two 0402 bodies'
# facing pads land on exactly the same point: electrically fine (coincident pads
# are connected) but it emits a zero-length WireSeg and the column reads as one
# blob. The extra step buys a visible 1.27 mm segment between them.
_COL_PITCH_RC = _COL_PITCH + _GRID_MM


class CompensationNetworkPrimitive:
    """Type-II loop compensation (COMP/ITH/VC -> Rc -> Cc -> GND) as a tidy column."""

    name = "compensation_network"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        # OPT-IN / selector-gated, exactly like ``fb_divider``: this motif
        # REPOSITIONS parts in an already-solved layout, so it is cascade-prone
        # and must earn its place per-fixture through the registry's
        # strict-improvement accept rather than firing by default. It also gives
        # byte-identical-when-untriggered for free.
        if not getattr(ctx, "use_compensation_network", False):
            return []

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

        def nets_of(ref: str) -> list[str]:
            return [n for n, nodes in net_nodes.items()
                    if any(r == ref for r, _ in nodes)]

        def is_cls(ref: str, cls: str) -> bool:
            return is_two_pin(ref, sym_of.get(ref), pin_count.get(ref, 0), cls)

        out: list[Match] = []
        claimed: set[str] = set()

        for net in nets:
            cnet = net.name
            role, channel = rail_role(cnet)
            if role != "comp":
                continue
            # (e) a COMP pin is a control node, never a rail.
            if is_ground_net(cnet):
                continue

            members = net_nodes.get(cnet, [])
            refs = {r for r, _ in members}

            # (a) exactly one regulator IC on the COMP net.
            ics = net_ics(members, pin_count, parts_by_ref)   # shared (SR-407 step 3)
            if len(ics) != 1:
                continue
            ic_ref = ics[0]
            ic_pad = next((p for r, p in members if r == ic_ref), None)
            if ic_pad is None:
                continue

            # (c) pin + Rc, plus at most one Chf.
            if not (2 <= len(members) <= 3):
                continue

            # Split the COMP net's passives into the series R and any HF cap
            # sitting directly across to ground.
            r_refs, hf_refs = [], []
            malformed = False
            for ref in sorted(refs):
                if ref == ic_ref or ref in claimed:
                    continue
                if is_cls(ref, "R"):
                    r_refs.append(ref)
                elif is_cls(ref, "C"):
                    far = [n for n in nets_of(ref) if n != cnet]
                    if len(far) == 1 and is_ground_net(far[0]):
                        hf_refs.append(ref)
                    else:
                        malformed = True   # a cap going somewhere unmodelled
                else:
                    malformed = True       # an L, a diode, a second IC...
            if malformed or len(r_refs) > 1 or len(hf_refs) > 1:
                continue

            rc_ref = r_refs[0] if r_refs else None
            hf_ref = hf_refs[0] if hf_refs else None

            if rc_ref is None:
                # --- Type I: Cc straight from COMP to ground, no series R -----
                if hf_ref is None:
                    continue
                cc_ref, mid_net = hf_ref, None
                hf_ref = None
                gnd_net = next(n for n in nets_of(cc_ref) if n != cnet)
                kind = "type_i"
            else:
                # --- Type II: COMP -> Rc -> mid -> Cc -> GND ------------------
                far = [n for n in nets_of(rc_ref) if n != cnet]
                if len(far) != 1:
                    continue
                mid_net = far[0]
                mid_members = net_nodes.get(mid_net, [])
                # (b) THE discriminator: the mid node is dangling — Rc and Cc and
                # nothing else. An rc_lowpass's mid node has degree >= 3 because
                # the filtered signal continues onward.
                if len(mid_members) != 2:
                    continue
                cc_candidates = [r for r, _ in mid_members
                                 if r != rc_ref and is_cls(r, "C")]
                if len(cc_candidates) != 1:
                    continue
                cc_ref = cc_candidates[0]
                if cc_ref in claimed:
                    continue
                # (d) the cap's far leg is ground.
                cc_far = [n for n in nets_of(cc_ref) if n != mid_net]
                if len(cc_far) != 1 or not is_ground_net(cc_far[0]):
                    continue
                gnd_net = cc_far[0]
                kind = "type_ii"

            # Pads resolved by NET ROLE, never by pad number.
            def pad_on(ref: str, net_name: str) -> Optional[str]:
                return next((str(p) for r, p in net_nodes.get(net_name, [])
                             if r == ref), None)

            rc_comp_pad = pad_on(rc_ref, cnet) if rc_ref else None
            rc_mid_pad = pad_on(rc_ref, mid_net) if rc_ref else None
            cc_top_pad = pad_on(cc_ref, mid_net or cnet)
            cc_gnd_pad = pad_on(cc_ref, gnd_net)
            if cc_top_pad is None or cc_gnd_pad is None:
                continue
            if rc_ref is not None and (rc_comp_pad is None or rc_mid_pad is None):
                continue

            members_out = tuple(r for r in (rc_ref, cc_ref, hf_ref) if r)
            claimed.update(members_out)
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(ic_ref, str(ic_pad)),
                member_refs=members_out,
                meta={
                    "kind": kind,
                    "comp_net": cnet,
                    "mid_net": mid_net,
                    "gnd_net": gnd_net,
                    "channel": channel,
                    "ic_ref": ic_ref, "ic_pad": str(ic_pad),
                    "rc_ref": rc_ref,
                    "rc_comp_pad": rc_comp_pad, "rc_mid_pad": rc_mid_pad,
                    "cc_ref": cc_ref,
                    "cc_top_pad": cc_top_pad, "cc_gnd_pad": cc_gnd_pad,
                    "hf_ref": hf_ref,
                    # Corroboration only — the corpus names the internal node
                    # COMP_RC / N_COMP<n>, but the degree test is what decides.
                    "mid_name_corroborates": (
                        rail_role(mid_net)[0] == "comp_mid" if mid_net else False),
                },
            ))
        # MULTI-CHANNEL: a PMIC with >1 compensation network (tps65263 has three)
        # gets N columns posed independently, and the combined perturbation is
        # what regresses it — measured (0,3,8,30) -> (1,6,10,30) with all three
        # posed, versus a cleared LETHAL on the single-channel tps7h4012. Congruent
        # multi-channel posing is SR-402's job (multi_channel_repeat delegates to the
        # per-channel motifs); until it exists, decline rather than pose N columns
        # that each look locally fine and collectively do not.
        if len(out) > 1:
            for mm in out:
                mm.meta["multi_channel"] = True
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        from ...sch.geometry import pin_outward_unit

        m = match.meta
        ic_ref, ic_pad = m["ic_ref"], m["ic_pad"]
        icpart = ctx.part_at.get(ic_ref)
        cc_ref = m["cc_ref"]
        ccpart = ctx.part_at.get(cc_ref)
        if icpart is None or ccpart is None:
            return LocalLayout()

        rc_ref = m.get("rc_ref")
        rcpart = ctx.part_at.get(rc_ref) if rc_ref else None
        if rc_ref is not None and rcpart is None:
            return LocalLayout()

        # A parallel HF cap puts a second element on the COMP node that this
        # first-order column does not model — hand the whole instance back to the
        # generic placer rather than draw a wrong wire.
        if m.get("hf_ref"):
            return LocalLayout()

        # See detect(): N independent columns on a multi-channel PMIC regress.
        if m.get("multi_channel"):
            return LocalLayout()

        node = ctx.pin_world(ic_ref, ic_pad)
        if node is None:
            return LocalLayout()
        try:
            ox, oy = pin_outward_unit(icpart, ic_pad, ctx.catalog)
        except Exception:
            return LocalLayout()
        if abs(ox) >= abs(oy):
            ux, uy = (1.0 if ox >= 0 else -1.0), 0.0
        else:
            ux, uy = 0.0, (1.0 if oy >= 0 else -1.0)

        nx, ny = _snap_grid(node[0]), _snap_grid(node[1])
        comp_net, mid_net, gnd_net = m["comp_net"], m["mid_net"], m["gnd_net"]

        # --- occupancy-aware corridor choice (SR-419) -------------------------
        # Templates run AFTER placement but BEFORE routing, so the wires this
        # column used to collide with DO NOT EXIST yet — there is nothing to
        # query for them. What IS final is every part body and every pin, and a
        # foreign pin is a reliable proxy for the stub Layer-1 will route out of
        # it. So the pool is bodies + foreign pin tips, and the pose is CHOSEN
        # against it rather than computed from the pin's outward axis alone.
        #
        # The previous fixed pose (one pin-span out, column straight down) put
        # the tap straight through the nets of the pins adjacent to COMP:
        #     tps61088  (0,4,3,14) -> (1,3,2,16)   a HARD traded for a LETHAL
        # and shortening the tap to one grid step was worse ((1,5,2,18)), which
        # is what established this is a corridor-choice problem, not a constant.
        # Bodies: exempt our own two passives AND the anchor IC (the tap must be
        # allowed to start at its edge). PINS: exempt only our own two passives
        # and the anchor PIN — every OTHER pin of the anchor IC stays in the pool.
        # Getting this wrong is why the first cut of this fix measured as a no-op:
        # excluding the whole IC dropped U1's VIN pin, and VIN's stub is exactly
        # what the column was crossing.
        pool = pose_corridor.build_occupancy(
            ctx,
            exclude_bodies={rc_ref, cc_ref, ic_ref} - {None},
            exclude_pins={rc_ref, cc_ref} - {None},
            own_pin=(ic_ref, ic_pad))

        # Pick the LEAST-occupied corridor, not the first fully-clear one
        # (SR-419, the same lesson fb_divider measured on SR-401): on a dense
        # regulator the COMP pin's neighbours often leave NO fully-clear
        # corridor, so first-clear-or-decline declines every real carrier and
        # the lever never earns its keep. Ranking by plan_cost keeps the best
        # available pose; a clear corridor still scores 0.0 and wins, and a
        # pose that regresses the emitted lex is declined by the registry's
        # strict-improvement accept — worst case byte-identical, never worse.
        best, best_cost = None, None
        for cand in pose_corridor.candidates((nx, ny), (ux, uy)):
            plan = self._plan(cand, m, ctx, rcpart, ccpart)
            if plan is None:
                continue
            cost = pose_corridor.plan_cost(plan, pool, comp_net, (ic_ref, ic_pad))
            if best_cost is None or cost < best_cost:
                best, best_cost = plan, cost
                if cost == 0.0:
                    break                   # a fully-clear corridor; take it
        if best is None:
            return LocalLayout()

        placed, wires = best["placed"], best["wires"]

        # handled_nets: the COMP net and (type II) the internal mid node are fully
        # drawn here. GND is NEVER claimed — it goes to the power-symbol router,
        # exactly as decoupler/bootstrap_cap do; claiming a rail regresses ERC
        # ``power_pin_not_driven``.
        handled = {comp_net}
        if mid_net:
            handled.add(mid_net)
        # Drop degenerate segments. Coincident pads are electrically connected,
        # so a zero-length wire carries no information and only gives the wire
        # hygiene / overlap detectors something to trip on.
        wires = [w for w in wires
                 if abs(w.a[0] - w.b[0]) > 1e-6 or abs(w.a[1] - w.b[1]) > 1e-6]
        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            handled_nets=frozenset(handled),
        )

    def _plan(self, cand, m, ctx, rcpart, ccpart):
        """Concrete geometry for one candidate, or None if a pad won't resolve."""
        (nx, ny) = cand["node"]
        ux, uy = cand["tap_dir"]
        cx, cy = cand["col_dir"]
        tap_x = _snap_grid(nx + ux * cand["tap_len"])
        tap_y = _snap_grid(ny + uy * cand["tap_len"])
        rots = (0.0, 180.0) if cy != 0.0 else (90.0, 270.0)

        placed, wires, boxes = {}, [], []
        if (tap_x, tap_y) != (nx, ny):
            wires.append(WireSeg(a=(nx, ny), b=(tap_x, tap_y), net=m["comp_net"]))

        def body(part, centre, rot):
            from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

            from ...sch.geometry import body_world_bbox
            lib = getattr(part, "symbol", None) or default_symbol_for(
                part.ref, getattr(part, "footprint", ""))
            trial = dataclasses.replace(part, at_mm=centre, rotation_deg=rot)
            try:
                return body_world_bbox(trial, lib, ctx.catalog)
            except Exception:
                return None

        rc_ref, cc_ref = m.get("rc_ref"), m["cc_ref"]
        if rc_ref is not None:
            rc_c = (_snap_grid(tap_x + cx * _COL_PITCH),
                    _snap_grid(tap_y + cy * _COL_PITCH))
            rc_rot, rc_top_w = pose_corridor.orient(rcpart, rc_c, m["rc_comp_pad"],
                                            (tap_x, tap_y), rots, ctx.catalog)
            placed[rc_ref] = (rc_c, rc_rot)
            wires.append(WireSeg(a=(tap_x, tap_y), b=rc_top_w, net=m["comp_net"]))
            bb = body(rcpart, rc_c, rc_rot)
            if bb is None:
                return None
            boxes.append(bb)

            rc_mid_w = pose_corridor.pad_world(rcpart, rc_c, rc_rot, m["rc_mid_pad"],
                                       ctx.catalog)
            cc_c = (_snap_grid(rc_c[0] + cx * _COL_PITCH_RC),
                    _snap_grid(rc_c[1] + cy * _COL_PITCH_RC))
            cc_rot, cc_top_w = pose_corridor.orient(ccpart, cc_c, m["cc_top_pad"],
                                            rc_mid_w or rc_c, rots, ctx.catalog)
            placed[cc_ref] = (cc_c, cc_rot)
            if rc_mid_w is not None:
                wires.append(WireSeg(a=rc_mid_w, b=cc_top_w, net=m["mid_net"]))
        else:
            cc_c = (_snap_grid(tap_x + cx * _COL_PITCH),
                    _snap_grid(tap_y + cy * _COL_PITCH))
            cc_rot, cc_top_w = pose_corridor.orient(ccpart, cc_c, m["cc_top_pad"],
                                            (tap_x, tap_y), rots, ctx.catalog)
            placed[cc_ref] = (cc_c, cc_rot)
            wires.append(WireSeg(a=(tap_x, tap_y), b=cc_top_w, net=m["comp_net"]))
        bb = body(ccpart, cc_c, cc_rot)
        if bb is None:
            return None
        boxes.append(bb)
        return {"placed": placed, "wires": wires, "boxes": boxes}


_compensation_network: Primitive = register(CompensationNetworkPrimitive())
