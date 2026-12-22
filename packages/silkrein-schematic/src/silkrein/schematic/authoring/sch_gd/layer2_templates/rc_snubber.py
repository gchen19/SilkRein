"""rc_snubber motif — recognize-then-draw (motif-library sprint).

Recognizes an RC snubber: a series ``Device:R`` + ``Device:C`` pair placed
**across** a switching node to GND, damping the ring on a FET drain / inductor /
regulator switch node (research note
``design/greenfield/motif_library/research/rc_rlc_filters.md`` §4). The defining
shape is a **private 2-member junction**: the R and the C share an interior node
``J`` whose ONLY members are ``{R, C}``; one outer free end is GND, the other is a
**switch node** (a net that also touches a transistor / inductor / regulator SW
pin — a high-di/dt node).

Idiomatic drawing (the textbook compact damping leg): a vertical leg dropping from
the switch node to GND, SW-side element on top, GND-side element (the cap) at the
bottom to a GND power symbol::

    SW o  (FET drain / regulator SW pin)
       |
     [ R1 ]
       |
      === C1
       |
      GND

Tier-A Primitive. It overrides the R/C positions into that vertical stack
(anchored beside the switch device's SW pin so it stays local wherever the generic
placer put the device), draws the short internal ``J`` wire, and claims only the
private ``J`` node in ``handled_nets`` — **never GND** (handed to the power-symbol
router exactly like ``decoupler.py``; claiming GND regresses ERC
``power_pin_not_driven``) and **never SW** (shared with the transistor/inductor,
so the generic router owns it).

Recognition is connectivity + role/value heuristics, NOT subgraph isomorphism
(layer2_templates/__init__.py:9). Pins are resolved by **net role**, never by
hardcoded pad numbers (the FET's pads are letters D/G/S; the R/C "J pad" is
whichever pad lands on the private junction).

False-trigger guards (research note §4 "Not-false-trigger"):
  (a) the junction ``J`` must be PRIVATE — exactly two members, one 2-pin R and
      one 2-pin C, nothing else. A series R+C with anything else on the middle
      node is a real filter chain, not a snubber.
  (b) distinguishes from rc_lowpass / rc_highpass: those carry a downstream
      CONSUMER on the shared R-C node (it is the output node), so that node is
      never private — guard (a) already excludes them.
  (c) one outer net must be GND **and** the other must be a switch node (touches a
      transistor / inductor / regulator-SW pin, or is named SW/LX/PHASE/…). A
      decap's C far-net is a plain rail, not a private junction into a switch node
      — the switch-node requirement excludes it.
"""
from __future__ import annotations

import dataclasses
from typing import Optional

from .._util import _is_transistor_ref
from ..ir import LocalLayout, PinRef, WireSeg
from .primitive import Match, Primitive, TemplateContext, register

_GRID_MM = 1.27

_R_SYMS = frozenset({"Device:R", "Device:R_Small", "Device:R_US"})
_C_SYMS = frozenset({"Device:C", "Device:C_Small", "Device:C_Polarized"})
_L_SYMS = frozenset({
    "Device:L", "Device:L_Small", "Device:L_Ferrite", "Device:FerriteBead",
    "Device:Ferrite_Bead", "Device:FerriteBead_Small", "Device:Ferrite_Bead_Small",
})
# Net-name tokens that, on a non-GND outer net, strongly imply a switching node.
_SW_NAME_TOKENS = ("SW", "LX", "PHASE", "SWITCH", "DRAIN")


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


def _is_gnd(net_name: str, power_symbol_for) -> bool:
    return (net_name.strip().upper() == "GND"
            or power_symbol_for(net_name) == "power:GND")


def _name_is_switchy(net_name: str) -> bool:
    up = net_name.strip().upper()
    return any(tok in up for tok in _SW_NAME_TOKENS)


class RcSnubberPrimitive:
    """Series R+C snubber across a switch node, drawn as a vertical leg to GND."""

    name = "rc_snubber"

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
            if s in _C_SYMS:
                return "C"
            if s in _L_SYMS:
                return "L"
            return None

        def is_2pin(ref: str) -> bool:
            return pin_count.get(ref, 0) == 2

        def nets_of(ref: str) -> list[str]:
            return [n for n, nodes in net_nodes.items()
                    if any(r == ref for r, _ in nodes)]

        def is_switch_node(net_name: str, exclude: set[str]) -> bool:
            # A high-di/dt node: touches a transistor or a power inductor, or its
            # name reads switchy (buck SW/LX). Connectivity first, name as a hint.
            for ref, _pad in net_nodes.get(net_name, []):
                if ref in exclude:
                    continue
                if _is_transistor_ref(ref, parts_by_ref):
                    return True
                if kind(ref) == "L" and is_2pin(ref):
                    return True
            return _name_is_switchy(net_name)

        out: list[Match] = []
        claimed: set[str] = set()

        # Drive off each PRIVATE junction net J: exactly two members, one 2-pin R
        # and one 2-pin C (guard (a)/(b) — a non-private shared node => filter).
        for jnet, members in net_nodes.items():
            if len(members) != 2:
                continue
            (ref_a, _pa), (ref_b, _pb) = members[0], members[1]
            if ref_a == ref_b or ref_a in claimed or ref_b in claimed:
                continue
            if not (is_2pin(ref_a) and is_2pin(ref_b)):
                continue
            ka, kb = kind(ref_a), kind(ref_b)
            if {ka, kb} != {"R", "C"}:
                continue
            rref = ref_a if ka == "R" else ref_b
            cref = ref_a if ka == "C" else ref_b

            # Free (outer) net of each element.
            r_free = next((n for n in nets_of(rref) if n != jnet), None)
            c_free = next((n for n in nets_of(cref) if n != jnet), None)
            if r_free is None or c_free is None or r_free == c_free:
                continue

            r_gnd = _is_gnd(r_free, power_symbol_for)
            c_gnd = _is_gnd(c_free, power_symbol_for)
            # guard (c): exactly one outer net is GND; the other is the switch node.
            if r_gnd == c_gnd:
                continue
            sw_net = c_free if r_gnd else r_free
            gnd_net = r_free if r_gnd else c_free
            if _is_gnd(sw_net, power_symbol_for):
                continue
            if not is_switch_node(sw_net, {rref, cref}):
                continue

            # The element whose free end is on SW sits on TOP of the leg; the
            # GND-side element at the bottom (idiomatic: live node up, GND down).
            sw_elem = rref if not r_gnd else cref     # element on the switch node
            gnd_elem = cref if not r_gnd else rref    # element on GND

            # Resolve pads by NET ROLE (never pad numbers).
            def pad_on(ref: str, net_name: str) -> Optional[str]:
                return next((pad for r, pad in net_nodes[net_name] if r == ref), None)

            sw_elem_sw_pad = pad_on(sw_elem, sw_net)
            sw_elem_j_pad = pad_on(sw_elem, jnet)
            gnd_elem_j_pad = pad_on(gnd_elem, jnet)
            gnd_elem_gnd_pad = pad_on(gnd_elem, gnd_net)
            if None in (sw_elem_sw_pad, sw_elem_j_pad,
                        gnd_elem_j_pad, gnd_elem_gnd_pad):
                continue

            # Anchor: a switch-device pin on SW (transistor pad preferred, else the
            # inductor), used to place the leg local to the switching node.
            anchor_ref = anchor_pad = None
            for ref, pad in net_nodes[sw_net]:
                if ref in (rref, cref):
                    continue
                if _is_transistor_ref(ref, parts_by_ref):
                    anchor_ref, anchor_pad = ref, pad
                    break
            if anchor_ref is None:
                for ref, pad in net_nodes[sw_net]:
                    if ref in (rref, cref):
                        continue
                    if kind(ref) == "L" and is_2pin(ref):
                        anchor_ref, anchor_pad = ref, pad
                        break

            claimed.update({rref, cref})
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(anchor_ref or sw_elem, anchor_pad or sw_elem_sw_pad),
                member_refs=(sw_elem, gnd_elem),
                meta={
                    "sw_elem": sw_elem, "gnd_elem": gnd_elem,
                    "sw_elem_sw_pad": sw_elem_sw_pad, "sw_elem_j_pad": sw_elem_j_pad,
                    "gnd_elem_j_pad": gnd_elem_j_pad, "gnd_elem_gnd_pad": gnd_elem_gnd_pad,
                    "j_net": jnet, "sw_net": sw_net, "gnd_net": gnd_net,
                    "anchor_ref": anchor_ref, "anchor_pad": anchor_pad,
                },
            ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        m = match.meta
        sw_ref, gnd_ref = m["sw_elem"], m["gnd_elem"]
        sw_part = ctx.part_at.get(sw_ref)
        gnd_part = ctx.part_at.get(gnd_ref)
        if sw_part is None or gnd_part is None:
            return LocalLayout()

        # Anchor the leg beside the switch device's SW pin. If no anchor geometry
        # is available, fall back to the snubber R's current position (still a
        # valid local stack); never crash on a missing pin.
        anchor_ref, anchor_pad = m["anchor_ref"], m["anchor_pad"]
        node = None
        if anchor_ref is not None and anchor_pad is not None:
            node = ctx.pin_world(anchor_ref, anchor_pad)
        if node is None:
            node = (sw_part.at_mm[0], sw_part.at_mm[1])

        # Place the leg to the RIGHT of the switch node, top-aligned with its pin,
        # so the generic SW router draws a short stub into it and the leg drops
        # cleanly down to GND clear of the device body.
        leg_x = _snap(node[0] + 11.43)
        top_y = _snap(node[1])

        # SW-side element on TOP: center one R-span below the tie point; orient
        # (vertical 0/180) so its SW pad faces UP toward the tie point.
        sw_cy = _snap(top_y + 7.62)
        sw_rot, _sw_sw_w = self._orient(
            sw_part, (leg_x, sw_cy), m["sw_elem_sw_pad"], (leg_x, top_y),
            (0.0, 180.0), ctx.catalog)
        sw_j_w = self._pin_world(sw_part, (leg_x, sw_cy), sw_rot,
                                 m["sw_elem_j_pad"], ctx.catalog)

        # GND-side element BELOW it: center far enough down that its J pad sits
        # below the SW element's J pad (a short straight J wire) and its GND pad
        # leaves room for the GND power symbol below.
        gnd_cy = _snap(sw_j_w[1] + 11.43)
        gnd_rot, gnd_j_w = self._orient(
            gnd_part, (leg_x, gnd_cy), m["gnd_elem_j_pad"], (leg_x, sw_j_w[1]),
            (0.0, 180.0), ctx.catalog)

        j_net = m["j_net"]
        wires = [
            WireSeg(a=(sw_j_w[0], sw_j_w[1]), b=(gnd_j_w[0], gnd_j_w[1]), net=j_net),
        ]
        return LocalLayout(
            placed_parts={
                sw_ref: ((leg_x, sw_cy), sw_rot),
                gnd_ref: ((leg_x, gnd_cy), gnd_rot),
            },
            wires=wires,
            handled_nets=frozenset({j_net}),
        )

    @staticmethod
    def _pin_world(part, center, rot, pad, catalog):
        from ...sch.geometry import pin_world_position
        trial = dataclasses.replace(part, at_mm=(center[0], center[1]),
                                    rotation_deg=rot)
        try:
            return pin_world_position(trial, pad, catalog)
        except Exception:
            return center

    @classmethod
    def _orient(cls, part, center, role_pad, target, rotations, catalog):
        """Place ``part`` at ``center`` with whichever rotation in ``rotations``
        puts ``role_pad`` nearest ``target``. Returns (rotation, role_pad_world).
        Pins resolved by role — orientation, not pad number, carries the intent."""
        best = None
        for rot in rotations:
            pw = cls._pin_world(part, center, rot, role_pad, catalog)
            d = (pw[0] - target[0]) ** 2 + (pw[1] - target[1]) ** 2
            if best is None or d < best[0]:
                best = (d, rot, pw)
        if best is None:
            return rotations[0], center
        return best[1], (best[2][0], best[2][1])


_rc_snubber: Primitive = register(RcSnubberPrimitive())
