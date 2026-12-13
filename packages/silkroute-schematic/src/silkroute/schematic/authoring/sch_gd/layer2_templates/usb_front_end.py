"""usb_front_end motif (SR-392) — the USB connector-to-MCU block.

ONE motif, composable SUB-BLOCKS (SR-392's explicit framing — five separate
``Primitive``s would explode the arbitration surface). Two emit per match
kind, and the pair is independent: a micro-B port fires ``data_pair``
alone, a USB-C sink fires both.

* **(a) ``data_pair``** — the matched series-R pair between a USB
  receptacle's ``D+``/``D-`` and an MCU's ``USB_DP``/``USB_DM``, the
  anchor case. Recognized on the SR-385 ``usb`` role at **BOTH** ends: the
  receptacle's stock pin names carry it and so does the MCU's
  multi-function ``PA12/USB_DP``. That two-sided anchor is the whole FP
  defence — a matched 2-R pair between two ICs is also a SPI series pair,
  a CAN pair, and an LVDS series pair, and only the pin names separate
  them. Value EQUALITY is required; magnitude is NOT gated (0 Ω link
  variants are structurally invisible, the ``vdda_supply_filter`` rule).
* **(e) ``cc_pulldowns``** — the USB-C CC1/CC2 5.1 k twin. Here the
  magnitude IS gated exactly, because the 5.1 k twin *is* the signature
  (onsemi AN-5086: 5.1 k per CC line advertises a sink); two unqualified
  pulldowns are a strap pair (SR-387) or a bias pair.
* **(c) ESD array** — TOLERATED, not posed. A pass-through TVS
  (``USBLC6-2``, ``PRTR5V0U2X``) sits on the connector-side data nets on
  every real front end, so declining on it would make (a) unfirable in
  practice. It is required to be the SAME multi-pin part on both data
  nets with a pin on GND (that shared-across-both-lines-plus-ground shape
  is what an ESD array is), it is recorded in ``meta``, and it is covered
  by the connector-side label bus — never claimed, never repositioned.

DEFERRED sub-blocks, per SR-392's own sequencing: **(d) VBUS sense
divider** — "the highest FP risk in the entire family", competing with
``bias_string`` and the fb-divider detector for the most ambiguous
topology in electronics; a negative test pins that this motif leaves a
VBUS divider alone. **(b) the 1.5 kΩ DP pull-up** — low value (most MCUs
embed it) and it would widen the strict data-net membership that does the
FP work here.

WHICH SIDE IS THE CONNECTOR (both ends carry the role, so this has to be
decided, not assumed): the receptacle is the part that ALSO carries a
``VBUS``-segment pin. True of every stock USB receptacle symbol
(``USB_A``, ``USB_B_Micro``, ``USB_C_Receptacle_*``) and false of an MCU.
No identifiable receptacle ⇒ decline.

STRICT membership, per lane:

* MCU-side data net: exactly ``{MCU role pin, series R pin}`` — two
  nodes. A pull-up, a test point, or a second consumer declines (that is
  sub-block (b)/(d) territory, and this is where the deferral bites).
* Connector-side data net: ``{1..N receptacle role pins, exactly one
  2-pin series R, 0..N pins of the one shared ESD array}``. The N is
  load-bearing, not laxity — ``USB_C_Receptacle_USB2.0_16P`` breaks
  ``D+`` out on BOTH A6 and B6, and a pass-through TVS adds two more.
* CC net: exactly ``{receptacle CC pin, one 2-pin 5.1 k R}``, R's far
  side GND.

Canonical pose (SR-392 + the SR-394 label-bus precedent): the series pair is
posed against the **MCU** pins — the receiving end — as horizontal
resistors on the runs out of ``USB_DP``/``USB_DM``, so DP-above-DM falls
out of the symbol's own pin order rather than being imposed. The MCU-side
nets are fully wired and claimed. The connector side is a LABEL BUS (a
tip label at every pin on the net, the ``qspi_flash`` recipe) rather than
long wires: the receptacle and the ESD array are placed by the generic
solver, and drawing wires to wherever they landed is how a motif rakes a
whole sheet. CC pulldowns draw as vertical resistors under a short run
off each CC pin, dropped clear of the receptacle body, GND far sides left
to the power router. Never claims VBUS, never claims GND.

Byte-safety: no other fixture in the corpus carries a ``usb``-role pin
name (measured — the whole held-out corpus resolves ZERO ``usb`` pins,
including ``tigard``, whose ``pcb_to_spec`` symbol has numeric pin names),
so the recognizer is provably silent outside its own fixtures.
"""
from __future__ import annotations

import dataclasses
from typing import Optional

from ..ir import LabelGlyph, LocalLayout, PinRef, WireSeg
from .i2c_pullup_pair import _norm_value
from .por_rc import _C_SYMS, _OTHER_PASSIVE_SYMS, _R_SYMS, _SW_SYMS, _is_gnd
from .primitive import Match, Primitive, TemplateContext, register

_GRID_MM = 1.27

#: Name segments that identify each half of the differential pair. Subsets of
#: the ``usb`` role's alias rows (pin_roles.py) — the role says "this is a USB
#: pin", these say WHICH line, so a lane can't be wired DP-to-DM.
_DP_SEGS = frozenset({"USB_DP", "DP", "D+", "USBDP"})
_DM_SEGS = frozenset({"USB_DM", "DM", "D-", "USBDM"})
_CC_SEGS = frozenset({"CC1", "CC2"})

#: The 5.1 k CC sink advertisement, in ohms (onsemi AN-5086). Compared through
#: ``_norm_value`` so ``5k1`` == ``5.1k`` == ``5100``.
_CC_OHMS = 5100.0


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


class UsbFrontEndPrimitive:
    """USB front end: matched data-pair series Rs + the USB-C CC 5.1k twin."""

    name = "usb_front_end"

    # -- detection -----------------------------------------------------------

    def detect(self, ctx: TemplateContext) -> list[Match]:
        from silkroute.core.authoring.sch.pin_roles import (
            normalize_pin_segments, pin_roles as pin_roles_of)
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
            if s in _C_SYMS:
                return "C"
            if s in _OTHER_PASSIVE_SYMS:
                return "L"
            if s in _SW_SYMS:
                return "SW"
            return None

        def nets_of(ref: str) -> list[str]:
            return [n for n, nodes in net_nodes.items()
                    if any(r == ref for r, _ in nodes)]

        def net_of_pin(ref: str, pad: str) -> Optional[str]:
            return next((n for n, nodes in net_nodes.items()
                         if any(r == ref and p == pad for r, p in nodes)), None)

        def role_pads(ref: str) -> Optional[dict]:
            """``usb``-role pads of ``ref``, split by line, plus whether the
            part carries a VBUS pin (the receptacle discriminator). ``None``
            for a passive or a part the catalog can't resolve."""
            sym = sym_of.get(ref, "")
            if not sym or kind(ref) is not None:
                return None
            try:
                pads = list(ctx.catalog.pin_numbers(sym))
            except Exception:
                return None
            dp: list[str] = []
            dm: list[str] = []
            cc: list[str] = []
            has_vbus = False
            for pad in pads:
                try:
                    segs = set(normalize_pin_segments(ctx.catalog.pin_name(sym, pad)))
                except Exception:
                    continue
                if "VBUS" in segs:
                    has_vbus = True
                if "usb" not in pin_roles_of(ctx.catalog, sym, pad):
                    continue
                if segs & _DP_SEGS:
                    dp.append(pad)
                elif segs & _DM_SEGS:
                    dm.append(pad)
                elif segs & _CC_SEGS:
                    cc.append(pad)
            if not (dp or dm or cc):
                return None
            return {"dp": dp, "dm": dm, "cc": cc, "vbus": has_vbus}

        roles = {r: role_pads(r) for r in sorted(parts_by_ref)}
        roles = {r: v for r, v in roles.items() if v is not None}
        # The receptacle: a USB-role part that also carries VBUS.
        conns = [r for r, v in roles.items() if v["vbus"]]
        if not conns:
            return []          # no identifiable receptacle: DON'T FIRE

        def one_net(ref: str, pads: list[str]) -> Optional[str]:
            """The single non-power net all of ``pads`` sit on (``None`` if the
            pads are split across nets, unconnected, or land on a rail)."""
            if not pads:
                return None
            found = {net_of_pin(ref, p) for p in pads}
            if len(found) != 1:
                return None
            net = found.pop()
            if net is None or power_symbol_for(net):
                return None
            return net

        out: list[Match] = []
        claimed: set[str] = set()
        for jref in conns:
            jr = roles[jref]

            # -- sub-block (e): the CC 5.1k twin ---------------------------
            if len(jr["cc"]) == 2:
                lanes = []
                for cpad in jr["cc"]:
                    lanes.append(self._cc_lane(
                        jref, cpad, net_nodes, nets_of, net_of_pin, kind,
                        pin_count, parts_by_ref, claimed, power_symbol_for))
                if all(lane is not None for lane in lanes) \
                        and lanes[0]["r_ref"] != lanes[1]["r_ref"]:
                    vals = [_norm_value(getattr(parts_by_ref[lane["r_ref"]],
                                                "value", None))
                            for lane in lanes]
                    # Equal AND exactly 5.1k — the sink advertisement is the
                    # signature, so unlike the data pair the magnitude is gated.
                    if vals[0] == vals[1] == ("ohm", _CC_OHMS):
                        claimed.update(lane["r_ref"] for lane in lanes)
                        out.append(Match(
                            primitive_name=self.name,
                            anchor=PinRef(jref, jr["cc"][0]),
                            member_refs=tuple(lane["r_ref"] for lane in lanes),
                            meta={"variant": "cc_pulldowns",
                                  "conn_ref": jref, "lanes": lanes},
                        ))

            # -- sub-block (a): the matched data-pair series Rs -------------
            cdp = one_net(jref, jr["dp"])
            cdm = one_net(jref, jr["dm"])
            if cdp is None or cdm is None or cdp == cdm:
                continue
            for uref in sorted(roles):
                if uref == jref or roles[uref]["vbus"]:
                    continue        # the far end must NOT be a receptacle
                ur = roles[uref]
                if len(ur["dp"]) != 1 or len(ur["dm"]) != 1:
                    continue
                mdp = one_net(uref, ur["dp"])
                mdm = one_net(uref, ur["dm"])
                if mdp is None or mdm is None or mdp == mdm:
                    continue
                if {mdp, mdm} & {cdp, cdm}:
                    continue        # directly wired: no series pair to pose

                esd: dict = {}
                lanes = []
                for cnet, mnet, jpads, upad in (
                        (cdp, mdp, jr["dp"], ur["dp"][0]),
                        (cdm, mdm, jr["dm"], ur["dm"][0])):
                    lane = self._data_lane(
                        jref, jpads, cnet, uref, upad, mnet, esd,
                        net_nodes, nets_of, kind, pin_count, claimed)
                    lanes.append(lane)
                if any(lane is None for lane in lanes):
                    continue
                if lanes[0]["r_ref"] == lanes[1]["r_ref"]:
                    continue
                v0 = _norm_value(getattr(parts_by_ref[lanes[0]["r_ref"]],
                                         "value", None))
                v1 = _norm_value(getattr(parts_by_ref[lanes[1]["r_ref"]],
                                         "value", None))
                if v0 != v1:
                    continue        # value equality is REQUIRED (matched pair)
                # The ESD array, if any, must be ONE part seen on BOTH data
                # nets with a pin on GND — that is what a pass-through TVS is.
                esd_ref = None
                if esd:
                    if len(esd) != 1:
                        continue
                    esd_ref, esd_nets = next(iter(esd.items()))
                    if len(esd_nets) != 2 or pin_count.get(esd_ref, 0) < 3:
                        continue
                    if not any(_is_gnd(n, power_symbol_for)
                               for n in nets_of(esd_ref)):
                        continue

                claimed.update(lane["r_ref"] for lane in lanes)
                out.append(Match(
                    primitive_name=self.name,
                    anchor=PinRef(uref, ur["dp"][0]),
                    member_refs=tuple(lane["r_ref"] for lane in lanes),
                    meta={"variant": "data_pair", "conn_ref": jref,
                          "anchor_ref": uref, "esd_ref": esd_ref,
                          "lanes": lanes},
                ))
                break               # one data pair per receptacle
        return out

    @staticmethod
    def _cc_lane(jref, cpad, net_nodes, nets_of, net_of_pin, kind, pin_count,
                 parts_by_ref, claimed, power_symbol_for) -> Optional[dict]:
        """One CC lane: ``{receptacle CC pin, one 2-pin R}``, R far side GND."""
        cnet = net_of_pin(jref, cpad)
        if cnet is None or power_symbol_for(cnet):
            return None
        rref = None
        for mref, mpad in net_nodes[cnet]:
            if mref == jref:
                if mpad != cpad:
                    return None          # both CC lines on one net: not a pair
                continue
            if kind(mref) != "R" or pin_count.get(mref, 0) != 2 \
                    or rref is not None or mref in claimed:
                return None
            rnets = nets_of(mref)
            far = next((n for n in rnets if n != cnet), None)
            if len(rnets) != 2 or far is None \
                    or not _is_gnd(far, power_symbol_for):
                return None
            rref, gnd_net = mref, far
        if rref is None:
            return None
        return {"net": cnet, "cc_pad": cpad, "r_ref": rref, "gnd_net": gnd_net,
                "r_sig_pad": next(p for r, p in net_nodes[cnet] if r == rref),
                "r_gnd_pad": next(p for r, p in net_nodes[gnd_net]
                                  if r == rref)}

    @staticmethod
    def _data_lane(jref, jpads, cnet, uref, upad, mnet, esd, net_nodes,
                   nets_of, kind, pin_count, claimed) -> Optional[dict]:
        """One data lane: receptacle pins → series R → MCU pin.

        Fills ``esd`` (``{ref: {nets}}``) with any multi-pin part found on the
        connector-side net, for the caller's cross-lane check.
        """
        # MCU side: STRICT two nodes — {MCU role pin, R pin}.
        mnodes = net_nodes.get(mnet, [])
        others = [(r, p) for r, p in mnodes if not (r == uref and p == upad)]
        if len(mnodes) != 2 or len(others) != 1:
            return None
        rref, r_mcu_pad = others[0]
        if kind(rref) != "R" or pin_count.get(rref, 0) != 2 or rref in claimed:
            return None
        rnets = nets_of(rref)
        if len(rnets) != 2 or cnet not in rnets or mnet not in rnets:
            return None

        # Connector side: receptacle role pins + this one R + the ESD array.
        jpad_set = set(jpads)
        for mref, mpad in net_nodes.get(cnet, []):
            if mref == jref:
                if mpad not in jpad_set:
                    return None      # a non-role receptacle pin on the data net
                continue
            if mref == rref:
                continue
            if kind(mref) is not None or pin_count.get(mref, 0) < 3 \
                    or mref in claimed:
                return None          # a 2-pin passive here is (b)/(d) territory
            esd.setdefault(mref, set()).add(cnet)
        return {"conn_net": cnet, "conn_pads": list(jpads), "mcu_net": mnet,
                "mcu_pad": upad, "r_ref": rref, "r_mcu_pad": r_mcu_pad,
                "r_conn_pad": next(p for r, p in net_nodes[cnet]
                                   if r == rref)}

    # -- emission ------------------------------------------------------------

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        if match.meta.get("variant") == "cc_pulldowns":
            return self._emit_cc(match, ctx)
        return self._emit_data_pair(match, ctx)

    def _emit_data_pair(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        from ...sch.geometry import pin_outward_unit

        m = match.meta
        uref = m["anchor_ref"]
        upart = ctx.part_at.get(uref)
        if upart is None:
            return LocalLayout()

        # Both USB pins must leave the MCU on the SAME horizontal edge — the
        # pose is two parallel runs, and a split-edge pair has no such frame.
        outs = []
        for lane in m["lanes"]:
            node = ctx.pin_world(uref, lane["mcu_pad"])
            if node is None:
                return LocalLayout()
            try:
                ox, oy = pin_outward_unit(upart, lane["mcu_pad"], ctx.catalog)
            except Exception:
                return LocalLayout()
            if abs(ox) < abs(oy):
                return LocalLayout()      # vertical entry: generic fallback
            outs.append((1.0 if ox >= 0 else -1.0, node))
        if outs[0][0] != outs[1][0]:
            return LocalLayout()
        ox = outs[0][0]

        # The connector-side labels all land on ONE outer column, past the
        # outermost staggered resistor. Labelling each R's own far pin instead
        # puts the inner lane's ~15 mm-wide net-name text straight through the
        # outer lane's resistor body (measured label_over_annotation HARD) —
        # the label bus and the x-stagger only coexist if the text starts
        # beyond every body it could cross.
        n_lanes = len(m["lanes"])
        lab_reach = 6.35 + (n_lanes - 1) * 5.08 + 6.35
        # ...and the column FANS. A differential pair arrives at the symbol's
        # 2.54 pitch, but a net-name glyph is taller than 2.54, so two labels
        # on one column at pin pitch overlap each other (measured
        # inter_net_label_overlap). Each lane doglegs to its own row, the pair
        # splitting symmetrically about the run midpoint — 7.62 apart, one
        # text height of clearance. Lanes fan AWAY from the midpoint, so the
        # upper lane's jog never reaches the lower lane's run and vice versa
        # (the same nesting argument as the CC columns).
        ys = [_snap(node[1]) for _o, node in outs]
        mid = sum(ys) / len(ys)
        fan: dict[int, float] = {}
        for rank, lane_i in enumerate(sorted(range(len(ys)), key=lambda k: ys[k])):
            fan[lane_i] = _snap(mid + (rank - (len(ys) - 1) / 2.0) * 7.62)

        placed: dict = {}
        wires: list[WireSeg] = []
        labels: list[LabelGlyph] = []
        handled: set[str] = set()
        for i, (lane, (_o, node)) in enumerate(zip(m["lanes"], outs)):
            rpart = ctx.part_at.get(lane["r_ref"])
            if rpart is None:
                return LocalLayout()
            nx, ny = _snap(node[0]), _snap(node[1])
            # The series R sits on the run, its MCU-side pin one grid step out
            # so the wire stub is visible rather than pin-to-pin abutted. The
            # two lanes STAGGER outward (the SR-387 rule): a differential pair
            # arrives on adjacent pins at the 2.54 symbol pitch, and two
            # resistors at the same x there have no room for their own
            # Reference/Value captions, let alone the connector-side labels —
            # measured as label_over_annotation HARDs before the stagger.
            r_cx = _snap(nx + ox * (6.35 + i * 5.08))
            rot, sig_w = self._orient(rpart, (r_cx, ny), lane["r_mcu_pad"],
                                      (_snap(nx + ox * 2.54), ny),
                                      (90.0, 270.0), ctx.catalog)
            placed[lane["r_ref"]] = ((r_cx, ny), rot)
            wires.append(WireSeg(a=(nx, ny), b=(sig_w[0], sig_w[1]),
                                 net=lane["mcu_net"]))
            handled.add(lane["mcu_net"])

            # Connector side: a label bus. Every pin on the net gets a tip
            # label — the R's far pin (geometry we just fixed), the
            # receptacle's role pins, and any ESD-array pins. Missing one
            # would strand an island on an auto-generated net name.
            far_w = self._pin_world_at(rpart, (r_cx, ny), rot,
                                       lane["r_conn_pad"], ctx.catalog)
            if far_w is None:
                return LocalLayout()
            lab_x = _snap(nx + ox * lab_reach)
            jog_x = _snap(nx + ox * (lab_reach - 2.54))
            lab_y = fan[i]
            if abs(jog_x - far_w[0]) > 0.01:
                wires.append(WireSeg(a=(far_w[0], far_w[1]), b=(jog_x, ny),
                                     net=lane["conn_net"]))
            if abs(lab_y - ny) > 0.01:
                wires.append(WireSeg(a=(jog_x, ny), b=(jog_x, lab_y),
                                     net=lane["conn_net"]))
            wires.append(WireSeg(a=(jog_x, lab_y), b=(lab_x, lab_y),
                                 net=lane["conn_net"]))
            labels.append(self._tip_label_at((lab_x, lab_y), (ox, 0.0),
                                             lane["conn_net"]))
            for ref, pads in self._conn_side_pins(lane, m, ctx):
                for pad in pads:
                    tl = self._tip_label(ref, pad, lane["conn_net"], ctx)
                    if tl is None:
                        return LocalLayout()
                    labels.append(tl)
            handled.add(lane["conn_net"])

        return LocalLayout(placed_parts=placed, wires=wires, labels=labels,
                           handled_nets=frozenset(handled))

    @staticmethod
    def _conn_side_pins(lane, m, ctx):
        """(ref, pads) pairs to label on the connector-side net: the
        receptacle's role pins plus the ESD array's pins on this net."""
        yield m["conn_ref"], lane["conn_pads"]
        esd_ref = m.get("esd_ref")
        if esd_ref:
            nets = list(getattr(ctx.circuit, "nets", []) or [])
            pads = [p for net in nets if net.name == lane["conn_net"]
                    for r, p in net.nodes if r == esd_ref]
            yield esd_ref, pads

    def _emit_cc(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        from ...sch.geometry import pin_outward_unit

        m = match.meta
        jref = m["conn_ref"]
        jpart = ctx.part_at.get(jref)
        if jpart is None:
            return LocalLayout()

        # Drop the pulldown row clear of the whole receptacle body: the CC
        # pins sit mid-band on a 16-pin part, so a short local drop would put
        # a resistor on top of the pins below it.
        drop = 15.24
        try:
            tips = [ctx.pin_world(jref, str(p))
                    for p in ctx.catalog.pin_numbers(jpart.symbol)]
            tips = [t for t in tips if t is not None]
        except Exception:
            tips = []

        # Column NESTING, not registration order: each lane runs horizontally
        # at its own pin's y and then drops, so lane j's run crosses lane i's
        # column whenever x_j > x_i and y_j > y_i. Giving the LOWER pin the
        # NEARER column makes that impossible — without it, CC1's drop cut
        # straight through CC2's run (a measured inter_net_wire_crossing
        # LETHAL, and its run also reached under a neighbouring GND glyph).
        lanes = list(m["lanes"])
        order = sorted(range(len(lanes)), key=lambda i: (
            -(ctx.pin_world(jref, lanes[i]["cc_pad"]) or (0.0, 0.0))[1],
            lanes[i]["cc_pad"]))

        placed: dict = {}
        wires: list[WireSeg] = []
        handled: set[str] = set()
        for i, li in enumerate(order):
            lane = lanes[li]
            rpart = ctx.part_at.get(lane["r_ref"])
            node = ctx.pin_world(jref, lane["cc_pad"])
            if rpart is None or node is None:
                return LocalLayout()
            try:
                ox, oy = pin_outward_unit(jpart, lane["cc_pad"], ctx.catalog)
            except Exception:
                return LocalLayout()
            if abs(ox) < abs(oy):
                return LocalLayout()      # vertical CC pin: generic fallback
            ox = 1.0 if ox >= 0 else -1.0
            nx, ny = _snap(node[0]), _snap(node[1])
            lane_drop = drop
            if tips:
                lane_drop = max(lane_drop, (max(t[1] for t in tips) + 7.62) - ny)
            # Mirrored-pair pitch: the two columns step outward so their GND
            # glyphs and captions don't stack (the SR-387 stagger rule).
            jx = _snap(nx + ox * (5.08 + i * 5.08))
            r_cy = _snap(ny + lane_drop)
            rot, sig_w = self._orient(rpart, (jx, r_cy), lane["r_sig_pad"],
                                      (jx, ny), (0.0, 180.0), ctx.catalog)
            placed[lane["r_ref"]] = ((jx, r_cy), rot)
            wires.append(WireSeg(a=(nx, ny), b=(jx, ny), net=lane["net"]))
            wires.append(WireSeg(a=(jx, ny), b=(sig_w[0], sig_w[1]),
                                 net=lane["net"]))
            handled.add(lane["net"])
        return LocalLayout(placed_parts=placed, wires=wires,
                           handled_nets=frozenset(handled))

    # -- shared geometry helpers (the por_rc/qspi_flash pair) ----------------

    def _tip_label(self, ref: str, pad: str, net: str,
                   ctx: TemplateContext) -> Optional[LabelGlyph]:
        from ...sch.geometry import pin_outward_unit
        xy = ctx.pin_world(ref, pad)
        if xy is None:
            return None
        part = ctx.part_at.get(ref)
        try:
            ow = pin_outward_unit(part, pad, ctx.catalog)
        except Exception:
            ow = (1.0, 0.0)
        return self._tip_label_at(xy, ow, net)

    @staticmethod
    def _tip_label_at(xy, ow, net: str) -> LabelGlyph:
        """The Layer-1 label recipe (``qspi_flash``): AT the tip, axis-
        quantized outward direction, justify set EXPLICITLY so the text grows
        away from the body (KiCad ignores rot-180 on horizontal labels, SR-192)."""
        from ..occupancy import justify_for_label_outward, rotation_for_label_outward
        ow = ((1.0 if ow[0] >= 0 else -1.0, 0.0) if abs(ow[0]) >= abs(ow[1])
              else (0.0, 1.0 if ow[1] >= 0 else -1.0))
        return LabelGlyph(at=(xy[0], xy[1]), net=net,
                          rotation=float(rotation_for_label_outward(ow)),
                          justify=justify_for_label_outward(ow))

    @staticmethod
    def _orient(part, center, role_pad, target, rotations, catalog):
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

    @staticmethod
    def _pin_world_at(part, center, rot, pad, catalog):
        from ...sch.geometry import pin_world_position
        trial = dataclasses.replace(part, at_mm=(center[0], center[1]),
                                    rotation_deg=rot)
        try:
            return pin_world_position(trial, pad, catalog)
        except Exception:
            return None


_usb_front_end: Primitive = register(UsbFrontEndPrimitive())
