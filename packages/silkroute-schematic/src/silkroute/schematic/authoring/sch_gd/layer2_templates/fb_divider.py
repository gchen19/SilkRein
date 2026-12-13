"""fb_divider motif — recognize-then-draw (switching-regulator family, SR-401).

Recognizes the regulator **feedback divider**: a two-resistor column from the
regulator's own output down to GND, tapped at the ``FB`` pin. This is the
best-evidenced gap in the library — the scorer already carries a dedicated
counter for its absence (``divider_as_floaters``, the second most common defect
kind corpus-wide at 12 occurrences, 100% of them on regulator fixtures).

Idiomatic drawing: a vertical column to the RIGHT of and slightly below the
regulator's output, ``R_top`` above ``R_bot``, the FB tap taken horizontally
LEFTWARD back to the FB pin, GND under ``R_bot``. The optional feedforward cap
draws parallel to and left of ``R_top``::

        VOUT ---+
                |
               [ ] R_top      (C_ff ‖ R_top, drawn left)
                |
      FB  <-----+
                |
               [ ] R_bot
                |
               GND

Tier-A Primitive, shipped OPT-IN behind the rank-16 lever (see
``TemplateContext.use_fb_divider``). Like ``bootstrap_cap`` (SR-404, forced-only
since SR-2842) it REPOSITIONS parts inside an already-solved layout, which is
globally cascade-prone rather
than locally contained, so it earns its place per fixture through the registry's
strict-improvement accept instead of firing by default.

It claims only the ``FB`` node in ``handled_nets`` — **never GND** (the
power-symbol router's, and claiming it regresses ERC ``power_pin_not_driven``)
and **never VOUT**, which also carries the output inductor and bulk caps and is
Layer-1's to route.

Anchored on NET names, not symbols
----------------------------------
Same measured constraint as ``bootstrap_cap``: every switching-regulator fixture
carries an empty ``_lib_symbols``, so ``PartSpec.symbol`` is ``None`` and the
``Device:R`` allow-list idiom used by the analog motifs cannot classify these
parts at all. Parts are classified here by ref prefix + net-membership degree
(the ``layer3_judgment/detectors.py`` idiom), with the symbol allow-list used
only as confirmation when a symbol IS present.

FB-pin name alphabet observed in the corpus: ``FB``, ``VFB``, ``VSNS``, and the
numbered per-channel forms ``FB1``..``FB5`` / ``VFB1``..``VFB2``.

Variants and the shapes that must NOT match
-------------------------------------------
Carried as flags:
  * **feedforward cap** ``C_ff`` across ``R_top`` — very common on current-mode
    bucks (corpus: ``lt8640``/``lt8640s`` C8 4.7pF).

Rejected outright, all present in the corpus as live negatives:
  * **fixed-output** — FB tied straight to VOUT with no bottom leg
    (``tps546c23``: R1 to VOUT only). Must not misfire.
  * **set-resistor, not a divider** — a single resistor from the pin to GND with
    no top leg (``lt3045`` SET, ``ltm4644`` FB1-4). ``SET`` is deliberately NOT in
    the pin alphabet for this reason.
  * **``bias_string``** (``bias_string.py:84``) — a rail->GND ladder tapping
    high-Z inputs. Its docstring already documents the discriminator in the
    opposite direction ("a feedback divider's top net is the IC's *own driven
    output* … and is *not* a named rail"), so the reciprocal negative test is
    enforced here: the top net must NOT be a recognized power rail.
  * **``tl431_shunt_ref``** (``tl431_shunt_ref.py:93``) — already claims a
    setpoint divider around a TL431, whose top net is the TL431's own output.
    ``tl431_shunt_ref``'s FB net IS a structural top/bottom divider, so this is a
    real collision, not a theoretical one: bail when a TL431 is on the sheet.
"""
from __future__ import annotations

import dataclasses
import re
from typing import Optional

from .._util import is_two_pin, net_ics
from ..ir import LocalLayout, PinRef, WireSeg
from . import fb_lane, pose_corridor
from .primitive import Match, Primitive, TemplateContext, register

_GRID_MM = 1.27

# Feedback-pin net stems. `SET` is intentionally absent (see module docstring):
# lt3045's SET net is a single set-resistor to GND, not a divider.
_FB_STEM = re.compile(r"^(?:FB|VFB|VSNS|FBVOUT)(\d*)$", re.IGNORECASE)

_R_SYMS = frozenset({"Device:R", "Device:R_Small", "Device:R_US"})
_C_SYMS = frozenset({"Device:C", "Device:C_Small", "Device:C_Polarized"})

_GND_NAMES = frozenset({"GND", "GND0", "VSS", "AGND", "DGND", "GNDA", "GNDD",
                        "PGND"})


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


def _is_gnd(net_name: str, power_symbol_for) -> bool:
    n = net_name.strip().upper()
    return (n in _GND_NAMES or n.startswith("PGND")
            or power_symbol_for(net_name) == "power:GND")


class FbDividerPrimitive:
    """Regulator feedback divider posed as a column attached to the FB pin."""

    name = "fb_divider"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        from ...sch.power_symbols import power_symbol_for

        # OPT-IN / selector-gated — see TemplateContext.use_fb_divider.
        if not getattr(ctx, "use_fb_divider", False):
            return []

        circuit = ctx.circuit
        nets = list(getattr(circuit, "nets", []) or [])
        parts_by_ref = {p.ref: p for p in getattr(circuit, "parts", [])}
        if not nets or not parts_by_ref:
            return []

        sym_of = {r: (ctx.symbol_of(r) or "") for r in parts_by_ref}

        # tl431_shunt_ref already owns the setpoint divider around a TL431, and
        # its FB net is structurally identical to ours. Disjointness by anchor
        # part, checked once for the whole sheet.
        for r, p in parts_by_ref.items():
            blob = f"{sym_of.get(r, '')} {getattr(p, 'value', '') or ''}".upper()
            if "TL431" in blob or "TLV431" in blob:
                return []

        net_nodes: dict[str, list[tuple[str, str]]] = {}
        pin_count: dict[str, int] = {}
        for net in nets:
            net_nodes[net.name] = list(net.nodes)
            for ref, _pad in net.nodes:
                pin_count[ref] = pin_count.get(ref, 0) + 1

        def nets_of(ref: str) -> list[str]:
            return [n for n, nodes in net_nodes.items()
                    if any(r == ref for r, _ in nodes)]

        def _classify(ref: str, prefix: str, syms: frozenset) -> bool:
            # Shared classifier (SR-407 reason 2) — was a verbatim copy of
            # bootstrap_cap's. ``syms`` kept so call sites read unchanged.
            return is_two_pin(ref, sym_of.get(ref), pin_count.get(ref, 0), prefix)

        out: list[Match] = []
        claimed: set[str] = set()

        for net in nets:
            fbnet = net.name
            m = _FB_STEM.match(fbnet.strip())
            if m is None:
                continue
            if power_symbol_for(fbnet):
                continue

            members = net_nodes.get(fbnet, [])
            refs = {r for r, _ in members}

            ics = net_ics(members, pin_count, parts_by_ref)   # shared (SR-407 step 3)
            if len(ics) != 1:
                continue
            ic_ref = ics[0]
            ic_pad = next((p for r, p in members if r == ic_ref), None)
            if ic_pad is None:
                continue

            top = bot = None            # (ref, far_net)
            extra_r = False
            for rref in sorted(refs):
                if rref == ic_ref or rref in claimed:
                    continue
                if not _classify(rref, "R", _R_SYMS):
                    continue
                others = [n for n in nets_of(rref) if n != fbnet]
                if len(others) != 1:
                    continue
                far = others[0]
                if _is_gnd(far, power_symbol_for):
                    if bot is None:
                        bot = (rref, far)
                    else:
                        extra_r = True
                elif not power_symbol_for(far):
                    # Top leg: the IC's OWN driven output, NOT a named rail —
                    # this is the reciprocal of bias_string's discriminator.
                    if top is None:
                        top = (rref, far)
                    else:
                        extra_r = True

            # Both legs required: a lone bottom leg is a set-resistor (lt3045
            # SET, ltm4644 FB1-4) and a lone top leg is a fixed-output tie
            # (tps546c23) — neither is a divider.
            if top is None or bot is None or extra_r:
                continue

            vout_net = top[1]
            # NOTE: do NOT require the regulator IC to sit on the top net. On a
            # BUCK the output node is downstream of the output inductor
            # (SW -> L -> VOUT), so the IC is not on VOUT at all — that check
            # matched only adp5052's FB5 (its LDO channel, where VOUT5 does touch
            # U1) and missed FB1-FB4, lmr33630 and tps7h4012 entirely. The
            # non-rail test above is the discriminator that actually matters: it
            # is the reciprocal of bias_string's ("a feedback divider's top net
            # ... is NOT a named rail"), and it is what keeps the two disjoint.

            # Optional feedforward cap ACROSS R_top (FB <-> VOUT).
            cff = None
            for cref in sorted(refs):
                if cref in (ic_ref, top[0], bot[0]) or cref in claimed:
                    continue
                if not _classify(cref, "C", _C_SYMS):
                    continue
                others = [n for n in nets_of(cref) if n != fbnet]
                if len(others) == 1 and others[0] == vout_net:
                    cff = cref
                    break

            claimed.update({top[0], bot[0]} | ({cff} if cff else set()))
            members_t = (top[0], bot[0]) + ((cff,) if cff else ())
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(ic_ref, str(ic_pad)),
                member_refs=members_t,
                meta={
                    "fb_net": fbnet,
                    "vout_net": vout_net,
                    "gnd_net": bot[1],
                    "channel": m.group(1),
                    "ic_ref": ic_ref,
                    "ic_pad": str(ic_pad),
                    "r_top": top[0],
                    "r_bot": bot[0],
                    "c_ff": cff,
                },
            ))
        # MULTI-CHANNEL: a PMIC with >1 feedback divider (adp5052 has five,
        # tps65263 three) gets N columns posed independently, and the combined
        # perturbation is what regresses it — measured (0,2,11,36) -> (4,5,17,67)
        # with all posed, versus a cleared LETHAL on single-channel lmr33630 /
        # tps7h4012. Congruent multi-channel posing is SR-402's job
        # (multi_channel_repeat delegates to the per-channel motifs); until it
        # exists, decline rather than pose N columns that each look locally fine
        # and collectively do not. Mirrors compensation_network's guard exactly.
        if len(out) > 1:
            for mm in out:
                mm.meta["multi_channel"] = True
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        from ...sch.geometry import pin_outward_unit

        m = match.meta
        rt, rb = m["r_top"], m["r_bot"]
        rtp, rbp = ctx.part_at.get(rt), ctx.part_at.get(rb)
        ic_ref, ic_pad = m["ic_ref"], m["ic_pad"]
        icpart = ctx.part_at.get(ic_ref)
        if rtp is None or rbp is None or icpart is None:
            return LocalLayout()

        # See detect(): N independent columns on a multi-channel PMIC regress.
        # Congruent per-channel posing is SR-402 (multi_channel_repeat); until it
        # exists, decline and stay byte-identical.
        if m.get("multi_channel"):
            return LocalLayout()

        node = ctx.pin_world(ic_ref, ic_pad)
        if node is None:
            return LocalLayout()
        try:
            ox, oy = pin_outward_unit(icpart, ic_pad, ctx.catalog)
        except Exception:
            return LocalLayout()
        # The canonical pose is a VERTICAL column reached by a HORIZONTAL tap, so
        # it only makes sense off a horizontal FB pin. A vertical FB pin would
        # need a different drawing; bail rather than draw a wrong one.
        if abs(ox) < abs(oy):
            return LocalLayout()
        ux = 1.0 if ox >= 0 else -1.0

        nx, ny = _snap(node[0]), _snap(node[1])
        fb_net = m["fb_net"]

        # --- lane arrangement (SR-3138; the corridor choice of SR-401 / SR-419) ------
        # The pose is CHOSEN against the occupancy pool: bodies + foreign pin
        # tips + a ray for each not-yet-routed stub, with our own resistors
        # (+ C_ff) and the anchor IC's BODY exempt but every OTHER IC pin kept —
        # VOUT/GND/SW stubs are exactly what the column must avoid. It is the
        # LEAST-occupied candidate, not the first clear one: a two-body column
        # on a crowded FB pin often has no clear corridor, and declining there
        # loses the divider_as_floaters clearance; if even the best pose
        # regresses the emitted lex the registry declines the whole lever.
        #
        # Since SR-3138 ``fb_lane`` does the choosing: the pin's row neighbours
        # are seated in line on their own rows first, the tap family reaches
        # outward past them, and the pool is live (``placed_so_far``).
        got = fb_lane.arrange(self, m, ctx, (nx, ny), ux)
        if got is None:
            return LocalLayout()

        # Drop degenerate segments (coincident pads are already connected).
        wires = [w for w in got["wires"]
                 if abs(w.a[0] - w.b[0]) > 1e-6 or abs(w.a[1] - w.b[1]) > 1e-6]
        return LocalLayout(
            placed_parts=got["placed"],
            wires=wires,
            # FB, and each seated neighbour's point-to-point net. VOUT carries
            # the output inductor + bulk caps (Layer-1's), GND is the
            # power-symbol router's.
            handled_nets=frozenset({fb_net} | got["nets"]),
            # A seated bypass cap's pad is on its pin's wire; the pin's label
            # names both.
            handled_pins=got["pins"],
            annotation_hints=got["captions"],
        )

    def _plan(self, cand, m, ctx, rtp, rbp):
        """Concrete divider geometry for one corridor candidate, or None.

        A feedback divider is drawn VERTICALLY (VOUT above, GND below), tapped
        at the FB row, so only a vertical ``col_dir`` is usable — the corridor
        search's outward-axis fallback (horizontal column) is declined here.
        ``col_dir`` points toward GND (R_bot); R_top sits on the opposite side."""
        (nx, ny) = cand["node"]
        ux, _uy = cand["tap_dir"]
        cx, cy = cand["col_dir"]
        if cy == 0.0:
            return None                     # divider must be vertical

        rt, rb = m["r_top"], m["r_bot"]
        cff = m.get("c_ff")
        fb_net = m["fb_net"]

        col_x = _snap(nx + ux * cand["tap_len"])
        bot_y = _snap(ny + cy * 7.62)       # R_bot on the GND (col_dir) side
        top_y = _snap(ny - cy * 7.62)       # R_top opposite, toward VOUT

        fb_pad_t = self._pad_on(ctx, rt, fb_net)
        fb_pad_b = self._pad_on(ctx, rb, fb_net)
        if fb_pad_t is None or fb_pad_b is None:
            return None

        rt_rot, rt_fb_w = pose_corridor.orient(rtp, (col_x, top_y), fb_pad_t,
                                               (col_x, ny), (0.0, 180.0),
                                               ctx.catalog)
        rb_rot, rb_fb_w = pose_corridor.orient(rbp, (col_x, bot_y), fb_pad_b,
                                               (col_x, ny), (0.0, 180.0),
                                               ctx.catalog)

        placed = {rt: ((col_x, top_y), rt_rot), rb: ((col_x, bot_y), rb_rot)}
        wires = [
            WireSeg(a=(nx, ny), b=(col_x, ny), net=fb_net),          # the tap
            WireSeg(a=(col_x, ny), b=(rt_fb_w[0], rt_fb_w[1]), net=fb_net),
            WireSeg(a=(col_x, ny), b=(rb_fb_w[0], rb_fb_w[1]), net=fb_net),
        ]
        boxes = []
        bb = self._body(rtp, (col_x, top_y), rt_rot, ctx)
        if bb is None:
            return None
        boxes.append(bb)
        bb = self._body(rbp, (col_x, bot_y), rb_rot, ctx)
        if bb is None:
            return None
        boxes.append(bb)

        # Feedforward cap parallel to and left of R_top; both its legs are on
        # nets we do not fully own (FB and VOUT), so only its FB leg is drawn.
        if cff and ctx.part_at.get(cff) is not None:
            cpart = ctx.part_at[cff]
            c_fb_pad = self._pad_on(ctx, cff, fb_net)
            if c_fb_pad is not None:
                # OUTBOARD of the column (further along the pin's outward axis,
                # away from the IC) so C_ff clears the regulator's own pins —
                # `col_x - ux*5.08` put it toward the IC on a left-facing FB pin.
                c_x = _snap(col_x + ux * 5.08)
                c_rot, c_fb_w = pose_corridor.orient(cpart, (c_x, top_y),
                                                     c_fb_pad, (c_x, ny),
                                                     (0.0, 180.0), ctx.catalog)
                placed[cff] = ((c_x, top_y), c_rot)
                wires.append(WireSeg(a=(col_x, ny), b=(c_fb_w[0], c_fb_w[1]),
                                     net=fb_net))
                bb = self._body(cpart, (c_x, top_y), c_rot, ctx)
                if bb is not None:
                    boxes.append(bb)

        return {"placed": placed, "wires": wires, "boxes": boxes}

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

    @staticmethod
    def _pad_on(ctx, ref: str, net_name: str) -> Optional[str]:
        """Resolve a pad by NET ROLE, never by pad number."""
        for net in getattr(ctx.circuit, "nets", []) or []:
            if net.name != net_name:
                continue
            for r, pad in net.nodes:
                if r == ref:
                    return str(pad)
        return None


_fb_divider: Primitive = register(FbDividerPrimitive())


def inboard_column_reach_mm(ctx, consumer: str, edge_sign: int,
                            edge_pin_x: float, band_y: tuple) -> float:
    """SR-2142: how far OUTWARD of ``edge_pin_x`` the divider column this motif
    is about to stand on ``consumer``'s ``edge_sign`` side reaches, its
    captions included — 0.0 when no column will stand beside ``band_y``.

    ``bypass_rail`` poses first and starts its row 11.43 mm past the pin tips;
    this motif then stands its column at the shortest tap, 6.35 mm past them,
    which is INBOARD of the row's first cap. The column's inboard side is the
    IC and the VOUT run, so its Reference and Value go outboard — into the
    2 mm between it and that cap, across the cap's own below/beside slots.
    tps61235's C2 was left the slot above for its Reference and ``22uF`` fell
    back onto C2's plates (SR-2142, SR-2574). A row asks this before it starts so
    its first body stands past the column's caption slot instead.

    The reach is the column body at the corridor search's first tap (the
    outboard C_ff too, when there is one), ``PROP_CLEARANCE``, and the widest
    member caption. The search may still pick a longer tap on a crowded pin;
    the row is not told, and that case keeps today's behaviour.
    """
    from ...sch.geometry import pin_outward_unit
    from ...sch.text_layout import PROP_CLEARANCE
    if not getattr(ctx, "use_fb_divider", False):
        return 0.0
    reach = 0.0
    for match in _fb_divider.detect(ctx):
        m = match.meta
        if m["ic_ref"] != consumer or m.get("multi_channel"):
            continue
        node = ctx.pin_world(consumer, m["ic_pad"])
        icpart = ctx.part_at.get(consumer)
        if node is None or icpart is None:
            continue
        try:
            ox, oy = pin_outward_unit(icpart, m["ic_pad"], ctx.catalog)
        except Exception:
            continue
        if abs(ox) < abs(oy) or (1 if ox >= 0 else -1) != edge_sign:
            continue                        # emit() declines / other edge
        # Column extent: R centres one span either side of the FB row, body
        # half-height and pin on top of that.
        span = 7.62 + 3.81
        if node[1] + span < band_y[0] or node[1] - span > band_y[1]:
            continue
        members = [m["r_top"], m["r_bot"]] + ([m["c_ff"]] if m.get("c_ff") else [])
        body = pose_corridor._TAP_LENGTHS[0]
        outer = m.get("c_ff") or m["r_top"]
        if m.get("c_ff"):
            body += 5.08                    # _plan: C_ff one column outboard
        part = ctx.part_at.get(outer)
        bb = None if part is None else FbDividerPrimitive._body(
            part, (0.0, 0.0), 0.0, ctx)
        body += (bb[2] - bb[0]) / 2.0 if bb is not None else 1.016
        chars = max(len(str(t)) for r in members for t in (
            r, getattr(ctx.part_at.get(r), "value", "") or ""))
        text_w = chars * 1.27 * 0.85 + 0.3  # scorer text box, as _row_start_mm
        tip = _snap(node[0])
        reach = max(reach, edge_sign * (tip - edge_pin_x)
                    + body + PROP_CLEARANCE + text_w)
    return reach
