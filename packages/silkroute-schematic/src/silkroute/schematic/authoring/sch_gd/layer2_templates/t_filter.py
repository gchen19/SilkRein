"""t_filter motif — recognize-then-draw (motif-library sprint).

Recognizes a **T filter** (T-network EMI filter / attenuator): the three-element
**series-shunt-series** ladder — two series elements with a single shunt element
to GND at their shared midpoint. It is the topological DUAL of the ferrite-bead
pi (``ferrite_bead_pi.py``, which is *shunt-series-shunt* = C-L-C). Canonical
forms are **L-C-L** (the EMI low-pass, primary) and **R-C-R** (the RC
attenuator); the recognizer accepts either series kind (research note
``design/greenfield/motif_library/research/rc_rlc_filters.md`` §7, ranked #7).

Idiomatic drawing (the textbook "T"): the two series elements in line on the
horizontal L->R signal path, the shunt element hanging vertically from the
midpoint node down to a GND power symbol::

    IN --[ L1 ]--+--[ L2 ]-- OUT -> (consumer)
                 |
                === C1
                 |
                GND

Tier-A Primitive. It overrides the two series + shunt positions to that
canonical arrangement (anchored to the downstream consumer's OUT pin so it stays
idiomatic wherever the generic placer put the consumer), draws the two series
legs + the shunt leg as wires, and claims only the internal ``MID`` + ``OUT``
signal nodes in ``handled_nets`` — **never GND** (handed to the power-symbol
router exactly like ``decoupler.py``; claiming GND regresses ERC
``power_pin_not_driven``) and **never** the single-node ``IN`` interface port
(left to the generic router, which stubs it as an interface label).

Recognition is connectivity + role/value heuristics, NOT subgraph isomorphism
(layer2_templates/__init__.py:9). Pins are resolved by **net role**, never by
hardcoded pad numbers (each series element's "MID pad" is whichever pad lands on
the shared midpoint; orientation is chosen so that pad faces the junction).

**Disjoint from ferrite_bead_pi (the critical anti-collision guard).** The pi
keys on a FERRITE-BEAD-family series element (``_FB_SYMS``) with a shunt cap on
EACH side; the T's series elements are plain ``Device:L``/``Device:R`` (FB is
explicitly excluded here) and there is a shunt on ONLY the middle node. Neither
recognizer can steal the other's match regardless of registration order.

False-trigger guards (research note §7 "Not-false-trigger"):
  (a) ``MID`` must carry EXACTLY two 2-pin series passives and the one shunt cap
      and **NOTHING else** — a consumer IC pin on ``MID`` means it's two cascaded
      first-order sections feeding a load, not a clean T, so bail;
  (b) the shunt cap's far net must be GND and ``MID`` must be a plain (non-power)
      signal net — a shunt whose top net is a rail is a supply decap, not a T;
  (c) both series elements' outer nets (``IN`` and ``OUT``) must be non-GND
      signal nets (a series-to-GND outer end is a snubber-style leg, §4, not a T)
      and distinct (two series bridging ``MID`` to the *same* net is a parallel
      pair, not a T);
  (d) the series elements are ``Device:R``/``Device:L`` (never a ferrite bead —
      that is ferrite_bead_pi's exclusive territory, guard against collision).
  (f) ``IN`` holds only the input series element's pad and ``OUT`` only the
      output series element's pad plus the one consumer pin — the motif claims
      both outer nets, so any other member (a twin-T's second tee, #231) would
      be left unwired.
"""
from __future__ import annotations

import dataclasses
from typing import Optional

from silkroute.core.authoring.sch.net_roles import rail_role as _rail_role

from .._util import dominant_consumer
from ..ir import LabelGlyph, LocalLayout, PinRef, WireSeg
from .primitive import Match, Primitive, TemplateContext, register

_GRID_MM = 1.27

_R_SYMS = frozenset({"Device:R", "Device:R_Small", "Device:R_US"})
_L_SYMS = frozenset({"Device:L", "Device:L_Small"})  # NOT a ferrite bead — see guard (d)
_SERIES_SYMS = _R_SYMS | _L_SYMS
_C_SYMS = frozenset({"Device:C", "Device:C_Small", "Device:C_Polarized"})


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


def _is_gnd(net_name: str, power_symbol_for) -> bool:
    return (net_name.strip().upper() == "GND"
            or power_symbol_for(net_name) == "power:GND")


def _is_power(net_name: str, power_symbol_for) -> bool:
    return power_symbol_for(net_name) is not None


def _only_members(nodes, drawn: set) -> bool:
    """True when every ``(ref, pad)`` on a net is one the motif draws."""
    return {(str(r), str(p)) for r, p in nodes} <= {(str(r), str(p)) for r, p in drawn}


class TFilterPrimitive:
    """T filter (series-shunt-series: two series elements + one shunt to GND)."""

    name = "t_filter"

    def detect(self, ctx: TemplateContext) -> list[Match]:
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

        def kind(ref: str) -> Optional[str]:
            s = sym_of.get(ref, "")
            if s in _R_SYMS:
                return "R"
            if s in _L_SYMS:
                return "L"
            if s in _C_SYMS:
                return "C"
            return None

        def is_series(ref: str) -> bool:
            return sym_of.get(ref, "") in _SERIES_SYMS

        def is_2pin(ref: str) -> bool:
            return pin_count.get(ref, 0) == 2

        def nets_of(ref: str) -> list[str]:
            return [n for n, nodes in net_nodes.items()
                    if any(r == ref for r, _ in nodes)]

        out: list[Match] = []
        claimed: set[str] = set()

        # Drive off each shunt-cap candidate: a 2-pin Device:C with one pin on GND
        # and the other on a non-power midpoint node MID.
        for cref, cpart in parts_by_ref.items():
            if kind(cref) != "C" or not is_2pin(cref) or cref in claimed:
                continue
            cnets = nets_of(cref)
            if len(cnets) != 2:
                continue
            gnd_candidates = [n for n in cnets if _is_gnd(n, power_symbol_for)]
            mid_candidates = [n for n in cnets if not _is_power(n, power_symbol_for)]
            if len(gnd_candidates) != 1 or len(mid_candidates) != 1:
                continue  # guard (b): far net GND, MID a plain signal net
            gnd_net = gnd_candidates[0]
            mid_net = mid_candidates[0]
            if gnd_net == mid_net:
                continue

            # guard (a): MID = EXACTLY two 2-pin series passives + this shunt cap,
            # and nothing else. Any other member (a consumer IC pin, a third
            # passive, a non-2-pin part) means it is not a clean T.
            series_refs: list[str] = []
            bad = False
            for mref, _mpad in net_nodes[mid_net]:
                if mref == cref:
                    continue
                if is_series(mref) and is_2pin(mref):
                    series_refs.append(mref)
                else:
                    bad = True  # consumer / non-series / non-2-pin on MID -> not a T
                    break
            if bad or len(set(series_refs)) != 2:
                continue
            x1, x2 = series_refs
            if x1 in claimed or x2 in claimed:
                continue

            # Each series element: 2-pin, one pin on MID, its OTHER net non-GND.
            def outer_net(sref: str) -> Optional[str]:
                sn = nets_of(sref)
                if len(sn) != 2 or mid_net not in sn:
                    return None
                return next((n for n in sn if n != mid_net), None)

            n1, n2 = outer_net(x1), outer_net(x2)
            if n1 is None or n2 is None:
                continue
            # guard (c): outer ends are non-GND signal nets and distinct.
            if _is_gnd(n1, power_symbol_for) or _is_gnd(n2, power_symbol_for):
                continue
            if n1 == n2:
                continue

            # Pick the OUTPUT side = the outer net carrying a non-passive consumer
            # (the IC the filter feeds); the other is the INPUT side. Resolve by
            # role (a non-passive member), never pad numbers.
            def consumer_on(net: str) -> Optional[tuple[str, str]]:
                # Shared helper (SR-407 step 3) — was one of three identical copies.
                return dominant_consumer(
                    net_nodes[net], pin_count, exclude=(x1, x2, cref),
                    is_passive=lambda r: kind(r) is not None and is_2pin(r))

            # guard (e) — THE REGULATOR GUARD (SR-407 step 4). `lc_output_filter`
            # has this (its guard (c), `_REG_PIN_MIN`); t_filter never did, and
            # the omission is measurable: with the recognizer seam widened this
            # claims all four adp5052 channels as T-filters —
            #   L(SW->VOUT) + R(VOUT->FB) + C(VOUT->GND), in_net=FB<n>
            # i.e. the buck output inductor plus the feedback divider's top leg.
            # That subsystem belongs to the regulator placement (and to
            # fb_divider / multi_channel_repeat), never to a passive filter.
            if any(_rail_role(nn)[0] in ("switch", "feedback")
                   for nn in (n1, n2)):
                continue

            cons1, cons2 = consumer_on(n1), consumer_on(n2)
            if cons1 is not None and cons2 is None:
                in_net, out_net = n2, n1
                out_series, in_series = x1, x2
                cons = cons1
            elif cons2 is not None and cons1 is None:
                in_net, out_net = n1, n2
                out_series, in_series = x2, x1
                cons = cons2
            elif cons1 is not None and cons2 is not None:
                # both ends have a consumer (unusual) — larger fanout = OUTPUT.
                if pin_count.get(cons1[0], 0) >= pin_count.get(cons2[0], 0):
                    in_net, out_net, out_series, in_series, cons = n2, n1, x1, x2, cons1
                else:
                    in_net, out_net, out_series, in_series, cons = n1, n2, x2, x1, cons2
            else:
                # No consumer either side (a pure 2-port T). Keep a stable order;
                # emit falls back to a no-op without a horizontal consumer anchor.
                in_net, out_net, out_series, in_series, cons = n2, n1, x1, x2, None

            # Resolve pins by NET ROLE (never pad numbers).
            def pad_on(ref: str, net: str) -> Optional[str]:
                return next((pad for r, pad in net_nodes[net] if r == ref), None)

            outs_mid_pad = pad_on(out_series, mid_net)
            outs_out_pad = pad_on(out_series, out_net)
            ins_mid_pad = pad_on(in_series, mid_net)
            ins_in_pad = pad_on(in_series, in_net)
            c_mid_pad = pad_on(cref, mid_net)
            c_gnd_pad = pad_on(cref, gnd_net)
            if None in (outs_mid_pad, outs_out_pad, ins_mid_pad, ins_in_pad,
                        c_mid_pad, c_gnd_pad):
                continue

            consumer_ref = cons[0] if cons else None
            consumer_pad = cons[1] if cons else None

            # guard (f) (#231): emit claims BOTH outer nets but draws only its own
            # series pads, the consumer pin on OUT and a label on IN; Layer 1 skips
            # a claimed net, so any other member would be left open (a twin-T's
            # C-R-C tee on NOTCH_IN / NOTCH_OUT, a CAN split termination). Decline
            # unless IN is the input series pad alone and OUT is the output series
            # pad plus that one consumer pin.
            if not _only_members(net_nodes[in_net], {(in_series, ins_in_pad)}):
                continue
            out_drawn = {(out_series, outs_out_pad)}
            if cons is not None:
                out_drawn.add((consumer_ref, consumer_pad))
            if not _only_members(net_nodes[out_net], out_drawn):
                continue

            claimed.update({x1, x2, cref})
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(consumer_ref or out_series, consumer_pad or outs_out_pad),
                member_refs=(out_series, in_series, cref),
                meta={
                    "out_series": out_series, "in_series": in_series, "c_ref": cref,
                    "outs_mid_pad": outs_mid_pad, "outs_out_pad": outs_out_pad,
                    "ins_mid_pad": ins_mid_pad, "ins_in_pad": ins_in_pad,
                    "c_mid_pad": c_mid_pad, "c_gnd_pad": c_gnd_pad,
                    "mid_net": mid_net, "in_net": in_net, "out_net": out_net,
                    "gnd_net": gnd_net,
                    "consumer_ref": consumer_ref, "consumer_pad": consumer_pad,
                },
            ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        from ...sch.geometry import pin_outward_unit

        m = match.meta
        os_ref, is_ref, cref = m["out_series"], m["in_series"], m["c_ref"]
        os_part = ctx.part_at.get(os_ref)
        is_part = ctx.part_at.get(is_ref)
        cpart = ctx.part_at.get(cref)
        if os_part is None or is_part is None or cpart is None:
            return LocalLayout()

        consumer_ref, consumer_pad = m["consumer_ref"], m["consumer_pad"]
        # The consumer-anchored canonical drawing needs a horizontal entry pin.
        node = None
        outward = (-1.0, 0.0)
        if consumer_ref is not None:
            node = ctx.pin_world(consumer_ref, consumer_pad)
            cons = ctx.part_at.get(consumer_ref)
            if node is not None and cons is not None:
                try:
                    ox0, oy0 = pin_outward_unit(cons, consumer_pad, ctx.catalog)
                except Exception:
                    ox0, oy0 = -1.0, 0.0
                outward = (1.0 if ox0 >= 0 else -1.0, 0.0) if abs(ox0) >= abs(oy0) \
                    else (0.0, 1.0 if oy0 >= 0 else -1.0)
        if node is None or abs(outward[0]) < abs(outward[1]):
            # No consumer, or a vertical entry pin: fall back to the generic
            # placement (no override, nothing claimed) — a safe no-op.
            return LocalLayout()

        nx, ny = _snap(node[0]), _snap(node[1])
        ox = outward[0]  # +/-1, horizontal — points from consumer toward IN

        # Lay the T along the outward axis, on the consumer's pin row:
        #   node(0) .. OUT_series(a_os) .. MID junction(a_mid) .. IN_series(a_is)
        # Keep the junction well clear of the consumer's pin field so the shunt
        # cap's GND symbol doesn't crowd the consumer's own GND pin glyph.
        a_os = 12.70          # OUTPUT-side series center (clear of consumer)
        a_mid = 19.05         # MID junction — where the shunt drops (>15.24 clear)
        a_is = 25.40          # INPUT-side series center (one span past the junction)

        jx, jy = _snap(nx + ox * a_mid), ny
        os_cx, os_cy = _snap(nx + ox * a_os), ny
        is_cx, is_cy = _snap(nx + ox * a_is), ny

        # Both series horizontal (rot 90/270): orient each so its MID pad faces the
        # junction; the other pad then faces outward (consumer / IN) automatically.
        os_rot, os_mid_w = self._orient(os_part, (os_cx, os_cy), m["outs_mid_pad"],
                                        (jx, jy), (90.0, 270.0), ctx.catalog)
        os_out_w = self._pin_at(os_part, (os_cx, os_cy), os_rot, m["outs_out_pad"],
                                ctx.catalog) or (os_cx, os_cy)
        is_rot, is_mid_w = self._orient(is_part, (is_cx, is_cy), m["ins_mid_pad"],
                                        (jx, jy), (90.0, 270.0), ctx.catalog)
        is_in_w = self._pin_at(is_part, (is_cx, is_cy), is_rot, m["ins_in_pad"],
                               ctx.catalog) or (is_cx, is_cy)

        # Shunt C: drop DOWN (+Y) from the junction to GND. Choose rotation
        # (vertical: 0 or 180) so its MID pad sits at the TOP, toward the junction.
        c_cx, c_cy = jx, _snap(jy + 6.35)
        c_rot, c_mid_w = self._orient(cpart, (c_cx, c_cy), m["c_mid_pad"],
                                      (jx, jy), (0.0, 180.0), ctx.catalog)

        mid_net, out_net = m["mid_net"], m["out_net"]
        wires = [
            # OUTPUT leg: OUT_series.out -> consumer pin (both on the ny row).
            WireSeg(a=(os_out_w[0], os_out_w[1]), b=(nx, ny), net=out_net),
            # MID node: both series inner pads + the shunt top all meet the junction.
            WireSeg(a=(os_mid_w[0], os_mid_w[1]), b=(jx, jy), net=mid_net),
            WireSeg(a=(is_mid_w[0], is_mid_w[1]), b=(jx, jy), net=mid_net),
            WireSeg(a=(jx, jy), b=(c_mid_w[0], c_mid_w[1]), net=mid_net),
        ]
        # IN net (in_series.in pad) is a single-node interface port. Emit its
        # naming label OURSELVES at the input series element's IN pin so the text
        # grows OUTWARD (rotation 180 + justify right → leftward, away from the
        # series body). Left to the generic router it lands at rotation 0 with its
        # text running straight over the series-element body (the eyeball defect).
        # Anchor stays coincident with the pin (ERC-clean, no stub); claiming
        # in_net stops the generic router from stubbing a second label there. GND
        # is never claimed either (the power-symbol router drops the shunt's GND).
        in_net = m["in_net"]
        labels = [LabelGlyph(at=(is_in_w[0], is_in_w[1]), net=in_net,
                             rotation=180.0, justify="right", is_port=True)]
        return LocalLayout(
            placed_parts={
                os_ref: ((os_cx, os_cy), os_rot),
                is_ref: ((is_cx, is_cy), is_rot),
                cref: ((c_cx, c_cy), c_rot),
            },
            wires=wires,
            labels=labels,
            handled_nets=frozenset({mid_net, out_net, in_net}),
        )

    @staticmethod
    def _pin_at(part, center, rot, pad, catalog):
        from ...sch.geometry import pin_world_position
        trial = dataclasses.replace(part, at_mm=(center[0], center[1]),
                                    rotation_deg=rot)
        try:
            return pin_world_position(trial, pad, catalog)
        except Exception:
            return None

    @staticmethod
    def _orient(part, center, role_pad, target, rotations, catalog):
        """Place ``part`` at ``center`` with whichever rotation in ``rotations``
        puts ``role_pad`` nearest ``target``. Returns (rotation, role_pad_world).
        Pins resolved by role — orientation, not pad number, carries the intent."""
        from ...sch.geometry import pin_world_position
        best = None
        for rot in rotations:
            trial = dataclasses.replace(part, at_mm=(center[0], center[1]),
                                        rotation_deg=rot)
            try:
                pw = pin_world_position(trial, role_pad, catalog)
            except Exception:
                continue
            d = (pw[0] - target[0]) ** 2 + (pw[1] - target[1]) ** 2
            if best is None or d < best[0]:
                best = (d, rot, pw)
        if best is None:
            return rotations[0], center
        return best[1], (best[2][0], best[2][1])


_t_filter: Primitive = register(TFilterPrimitive())
