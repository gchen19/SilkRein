"""boot_strap motif (SR-387) — recognize-then-draw for MCU boot/mode straps.

Recognizes the pull-up / pull-down / button strap network on an MCU pin whose
SR-385 pin-role is ``boot_strap`` (``BOOT0`` / ``CLKMOD*`` / ``RCON`` /
``JTAG_EN`` / ``TEST`` / ``MODE*`` / ``BOOTSEL`` — ``sch/pin_roles.py``). The
role anchor is MANDATORY; SR-387 calls this motif "unbuildable without it": a
lone resistor to a rail is *also* an I2C pull-up, a reset pull-up, an LED
bias, an address-select strap, and a GPIO default-state pull — only the pin
name separates them. No pin names ⇒ no matches, the SR-385 DON'T-FIRE contract.

STRICT membership (precision over recall, family rule #1): the strap net must
be exactly ``{anchor pin, one 2-pin R}`` or ``{anchor pin, one 2-pin R, one
2-pin SW}`` — anything else (a header pin, a series R into a peripheral, a
second passive) declines the whole match. Espressif explicitly recommends
1k-10k SERIES resistors when a peripheral shares a strap pin; that shape must
never be claimed as a strap, and strictness is what guarantees it. Loosening
(kit's real strap nets carry test points) is follow-up work with its own
fixtures.

The RP2040 BOOTSEL form (1k in SERIES into the shared QSPI_SS bus + button)
is deliberately NOT here — the shared node belongs to the qspi_flash arc
(SR-394), which must own it so the two motifs can't fight (declared in SR-387).

Canonical pose (SR-387 + KLC S4.2): the strap R draws VERTICALLY — rail glyph
above for a pull-up, GND below for a pull-down — off a junction on the strap
net's horizontal run into the MCU pin. The button (which forces the OPPOSITE
boot level, so its far net is the other rail/GND) hangs at its own junction
farther out, on the opposite vertical side of the run from the R. Adjacent
strap pins (``CLKMOD0``/``CLKMOD1`` at 2.54 pitch) get STAGGERED run lengths
(``meta["column_index"]``) so their vertical columns cannot overlap — an R
body spans ~7.6 mm, three times the pin pitch.

Claims only the strap net in ``handled_nets`` — never the rail, never GND
(the decoupler.py rule; claiming GND regresses ERC ``power_pin_not_driven``).
Byte-safety: no corpus fixture carries a boot_strap-role pin name (measured
2026-07-20, same sweep as SR-386), so this recognizer is provably silent on the
whole existing corpus.
"""
from __future__ import annotations

import dataclasses
from typing import Optional

from ..ir import LocalLayout, PinRef, WireSeg
from .por_rc import _C_SYMS, _OTHER_PASSIVE_SYMS, _R_SYMS, _SW_SYMS, _is_gnd, _is_rail
from .primitive import Match, Primitive, TemplateContext, register

_GRID_MM = 1.27


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


def _clear_of_reserved(ctx, nx, ny, ox, sign, a_j):
    """The first junction distance from ``a_j`` outward whose R column (body, captions
    and the glyph at its far end) stands clear of every reserved box (SR-3000: BOOT0 is two
    rows from OSC_IN on an STM32). None within reach, or no boxes: ``a_j`` itself."""
    for k in range(12):
        x = nx + ox * (a_j + k * 2.54)
        side = sorted((x - ox * 8.0, x + ox * 3.0))      # its captions, towards the chip
        col = (side[0], min(ny, ny + sign * 14.0), side[1], max(ny, ny + sign * 14.0))
        if not any(col[0] < b[2] and b[0] < col[2] and col[1] < b[3] and b[1] < col[3]
                   for b in getattr(ctx, "reserved_so_far", ())):
            return a_j + k * 2.54
    return a_j


class BootStrapPrimitive:
    """MCU boot/mode strap: role-anchored R to a rail or GND (+ button)."""

    name = "boot_strap"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        from silkroute.core.authoring.sch.pin_roles import pin_roles as pin_roles_of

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

        def is_2pin(ref: str) -> bool:
            return pin_count.get(ref, 0) == 2

        def nets_of(ref: str) -> list[str]:
            return [n for n, nodes in net_nodes.items()
                    if any(r == ref for r, _ in nodes)]

        out: list[Match] = []
        claimed: set[str] = set()
        # Deterministic anchor scan: parts in ref order, pads in catalog
        # declaration order — input_order-shuffle stable.
        for aref in sorted(parts_by_ref):
            sym = sym_of.get(aref, "")
            if not sym or kind(aref) is not None:
                continue
            try:
                pads = ctx.catalog.pin_numbers(sym)
            except Exception:
                continue
            n_col = 0  # per-anchor column stagger
            for pad in pads:
                if "boot_strap" not in pin_roles_of(ctx.catalog, sym, pad):
                    continue
                strap_net = next(
                    (n for n, nodes in net_nodes.items()
                     if any(r == aref and p == pad for r, p in nodes)), None)
                if strap_net is None or power_symbol_for(strap_net):
                    continue

                rref = sw_ref = None
                ok = True
                for mref, mpad in net_nodes[strap_net]:
                    if mref == aref:
                        # A second pin of the anchor (or another IC pin) on the
                        # strap net — only the anchor pad itself is allowed.
                        ok = ok and (mpad == pad)
                        continue
                    k = kind(mref)
                    if k == "R" and is_2pin(mref) and rref is None:
                        rref = mref
                    elif k == "SW" and is_2pin(mref) and sw_ref is None:
                        sw_ref = mref
                    else:
                        ok = False   # strict: unaccounted member ⇒ decline
                if not ok or rref is None or rref in claimed \
                        or (sw_ref is not None and sw_ref in claimed):
                    continue

                rnets = nets_of(rref)
                if len(rnets) != 2 or strap_net not in rnets:
                    continue
                far = next((n for n in rnets if n != strap_net), None)
                if far is None:
                    continue
                if _is_rail(far, power_symbol_for):
                    direction = "up"       # pull-up: rail glyph above
                elif _is_gnd(far, power_symbol_for):
                    direction = "down"     # pull-down: GND below
                else:
                    continue               # R into a signal ⇒ not a strap

                sw_far = None
                if sw_ref is not None:
                    swnets = nets_of(sw_ref)
                    if len(swnets) != 2 or strap_net not in swnets:
                        continue
                    sw_far = next((n for n in swnets if n != strap_net), None)
                    # The button forces a level: its far side must be GND or a
                    # rail (usually the OPPOSITE of the R's side).
                    if sw_far is None or not (
                            _is_gnd(sw_far, power_symbol_for)
                            or _is_rail(sw_far, power_symbol_for)):
                        continue

                r_strap_pad = next(p for r, p in net_nodes[strap_net] if r == rref)
                r_far_pad = next(p for r, p in net_nodes[far] if r == rref)
                meta = {
                    "strap_net": strap_net, "far_net": far, "direction": direction,
                    "r_ref": rref, "r_strap_pad": r_strap_pad, "r_far_pad": r_far_pad,
                    "sw_ref": sw_ref, "sw_far_net": sw_far,
                    "anchor_ref": aref, "anchor_pad": pad,
                    "column_index": n_col,
                }
                if sw_ref is not None:
                    meta["sw_strap_pad"] = next(
                        p for r, p in net_nodes[strap_net] if r == sw_ref)
                claimed.add(rref)
                if sw_ref is not None:
                    claimed.add(sw_ref)
                n_col += 1
                out.append(Match(
                    primitive_name=self.name,
                    anchor=PinRef(aref, pad),
                    member_refs=tuple(r for r in (rref, sw_ref) if r is not None),
                    meta=meta,
                ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        m = match.meta
        rref, sw_ref = m["r_ref"], m.get("sw_ref")
        rpart = ctx.part_at.get(rref)
        swpart = ctx.part_at.get(sw_ref) if sw_ref is not None else None
        if rpart is None or (sw_ref is not None and swpart is None):
            return LocalLayout()

        aref, apad = m["anchor_ref"], m["anchor_pad"]
        node = ctx.pin_world(aref, apad)
        if node is None:
            return LocalLayout()
        from ...sch.geometry import pin_outward_unit
        cons = ctx.part_at.get(aref)
        try:
            ox, oy = pin_outward_unit(cons, apad, ctx.catalog)
        except Exception:
            ox, oy = -1.0, 0.0
        if abs(ox) < abs(oy):
            return LocalLayout()   # vertical entry pin: generic fallback
        ox = 1.0 if ox >= 0 else -1.0

        nx, ny = _snap(node[0]), _snap(node[1])
        # Staggered junction: adjacent strap pins' vertical columns must not
        # overlap (R body ~7.6 mm vs 2.54 pin pitch).
        a_j = 10.16 + m["column_index"] * 7.62
        sign = -1.0 if m["direction"] == "up" else 1.0   # sheet Y grows down
        a_j = _clear_of_reserved(ctx, nx, ny, ox, sign, a_j)
        jx, jy = _snap(nx + ox * a_j), ny

        r_cx, r_cy = jx, _snap(jy + sign * 5.08)
        r_rot, r_strap_w = self._orient(
            rpart, (r_cx, r_cy), m["r_strap_pad"], (jx, jy), (0.0, 180.0),
            ctx.catalog)

        placed = {rref: ((r_cx, r_cy), r_rot)}
        strap_net = m["strap_net"]
        wires = [WireSeg(a=(jx, jy), b=(nx, ny), net=strap_net)]
        if abs(r_strap_w[0] - jx) > 0.01 or abs(r_strap_w[1] - jy) > 0.01:
            wires.append(WireSeg(a=(jx, jy), b=(r_strap_w[0], r_strap_w[1]),
                                 net=strap_net))

        if sw_ref is not None:
            # Button at its own junction farther out, opposite vertical side.
            sw_jx = _snap(nx + ox * (a_j + 7.62))
            sw_cy = _snap(jy - sign * 5.08)
            sw_rot, sw_strap_w = self._orient(
                swpart, (sw_jx, sw_cy), m["sw_strap_pad"], (sw_jx, jy),
                (90.0, 270.0), ctx.catalog)
            placed[sw_ref] = ((sw_jx, sw_cy), sw_rot)
            wires.append(WireSeg(a=(jx, jy), b=(sw_jx, jy), net=strap_net))
            wires.append(WireSeg(a=(sw_jx, jy),
                                 b=(sw_strap_w[0], sw_strap_w[1]), net=strap_net))

        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            handled_nets=frozenset({strap_net}),
        )

    @staticmethod
    def _orient(part, center, role_pad, target, rotations, catalog):
        """Same role-pad-nearest-target orientation helper as por_rc."""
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


_boot_strap: Primitive = register(BootStrapPrimitive())
