"""led_indicator motif (SR-390) — LED + current-limit chains, drawn as BANKS.

SR-390's audit rule: single-chain indicator machinery already exists
(``detectors._detect_indicator_motif``, the ``stat_fanout`` Scope-B lever,
``lane_arbiter._series_indicator_groups``) — promote, don't rebuild. What
was missing is the BANK: N identical (R, LED) chains sharing a rail, drawn
as an evenly-pitched row of identical vertical chains. "The repetition
alignment IS the aesthetic requirement — a scattered set of LED/R pairs
reads as noise even when every individual pair is locally clean."

So this Primitive DETECTS every chain (source and sink polarity, recorded
in meta) but EMITS only for banks — ≥2 chains sharing the same rail net and
the same driver part. Single chains stay exactly where they are today (the
stat_fanout lever / generic pipeline own them; ``Match``es for them carry
``meta["bank"]=False`` and produce empty emissions). This bank gate is also
the byte-safety argument: every LED-carrying corpus fixture
(``indicator_not_anchored``, ``regulator_with_fb_and_indicator``,
``mosfet_gate_drive``, ``bq25622_charger``) has exactly ONE ``Device:LED``
(measured 2026-07-21), so the drawer is provably silent corpus-wide.

Chain recognition (no pin-role anchor needed — ``Device:LED`` is a
distinctive symbol, the one SR-390 exception in the family):

  source form:  GPIO -> R -> LED.A ; LED.K -> GND        (MCU sources)
  sink form:    RAIL -> R -> LED.A ; LED.K -> GPIO       (MCU sinks)

both generalized to either element order (R and LED may swap positions in
the chain); the chain is {2-pin R} + {2-pin Device:LED} in series between a
driver-pin net and a rail/GND net, with the mid node carrying EXACTLY the
two chain elements (strict).

Canonical bank pose (SR-390): identical vertical chains on an even 7.62 mm
pitch — R above LED, LED triangle pointing down (current flows down the
page), cathode stub down to the power router's GND glyph — hung below a
horizontal run from the driver's pin band. The shared-rail case IS the
alignment: same drop depths, same pitch, one row. Claims the GPIO nets and
mid nets of the drawn bank — never the rail, never GND.
"""
from __future__ import annotations

import dataclasses
from typing import Optional

from ..ir import LocalLayout, PinRef, WireSeg
from .por_rc import _C_SYMS, _OTHER_PASSIVE_SYMS, _R_SYMS, _SW_SYMS, _is_gnd, _is_rail
from .primitive import Match, Primitive, TemplateContext, register

_GRID_MM = 1.27

_LED_SYMS = frozenset({"Device:LED", "Device:LED_Small"})


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


class LedIndicatorPrimitive:
    """LED+R chain recognizer; drawer for ≥2-chain banks on one rail."""

    name = "led_indicator"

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
            if s in _LED_SYMS:
                return "LED"
            if s in _R_SYMS:
                return "R"
            if s in _C_SYMS or s in _OTHER_PASSIVE_SYMS or s in _SW_SYMS:
                return "P"
            return None

        def is_2pin(ref: str) -> bool:
            return pin_count.get(ref, 0) == 2

        def nets_of(ref: str) -> list[str]:
            return [n for n, nodes in net_nodes.items()
                    if any(r == ref for r, _ in nodes)]

        def sym_pins(ref: str) -> int:
            try:
                return len(ctx.catalog.pin_numbers(sym_of.get(ref, "")))
            except Exception:
                return pin_count.get(ref, 0)

        def _railish(n: str) -> bool:
            return _is_gnd(n, power_symbol_for) or _is_rail(n, power_symbol_for)

        # Walk each LED: its two nets are the mid node (shared with exactly
        # one 2-pin R) and an end net; the R's far net is the other end. One
        # end must be rail/GND, the other a driver-pin net (a >2-sym-pin
        # part's pin, non-rail). Chain polarity from which side is the rail.
        chains = []
        for lref in sorted(parts_by_ref):
            if kind(lref) != "LED" or not is_2pin(lref):
                continue
            lnets = nets_of(lref)
            if len(lnets) != 2:
                continue
            for mid in lnets:
                mid_members = net_nodes[mid]
                rs = [r for r, _ in mid_members
                      if r != lref and kind(r) == "R" and is_2pin(r)]
                if len({r for r, _ in mid_members}) != 2 or len(set(rs)) != 1:
                    continue    # strict mid node: exactly {LED, R}
                rref = rs[0]
                led_end = next(n for n in lnets if n != mid)
                rnets = nets_of(rref)
                if len(rnets) != 2 or mid not in rnets:
                    continue
                r_end = next((n for n in rnets if n != mid), None)
                if r_end is None:
                    continue
                ends = {"led": led_end, "r": r_end}
                rail_side = next((s for s, n in ends.items() if _railish(n)), None)
                drive_side = "r" if rail_side == "led" else "led"
                if rail_side is None or _railish(ends[drive_side]):
                    continue    # exactly one rail end
                drive_net = ends[drive_side]
                drivers = [(r, p) for r, p in net_nodes[drive_net]
                           if r not in (lref, rref) and kind(r) is None
                           and sym_pins(r) > 2]
                if len(drivers) != 1:
                    continue
                if len({r for r, _ in net_nodes[drive_net]}) != 2:
                    continue    # drive net: exactly {driver, chain element}
                # Source form: driver -> ... -> rail is GND-ish; sink form:
                # the rail end is a supply and the driver sinks.
                variant = ("source" if _is_gnd(ends[rail_side], power_symbol_for)
                           else "sink")
                chains.append({
                    "led": lref, "r": rref, "mid": mid,
                    "rail_net": ends[rail_side], "drive_net": drive_net,
                    "driver": drivers[0][0], "driver_pad": drivers[0][1],
                    "variant": variant,
                })
                break

        # Bank grouping: same driver part + same rail net.
        groups: dict[tuple, list[dict]] = {}
        for ch in chains:
            groups.setdefault((ch["driver"], ch["rail_net"]), []).append(ch)

        out: list[Match] = []
        for (driver, rail), grp in sorted(groups.items()):
            grp = sorted(grp, key=lambda c: (c["driver_pad"], c["led"]))
            bank = len(grp) >= 2
            for ch in grp:
                out.append(Match(
                    primitive_name=self.name,
                    anchor=PinRef(ch["driver"], ch["driver_pad"]),
                    member_refs=(ch["r"], ch["led"]),
                    meta={**ch, "bank": bank,
                          "bank_size": len(grp),
                          "bank_index": grp.index(ch)},
                ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        m = match.meta
        if not m.get("bank"):
            return LocalLayout()    # singles: stat_fanout / generic territory

        node = ctx.pin_world(m["driver"], m["driver_pad"])
        if node is None:
            return LocalLayout()
        from ...sch.geometry import pin_outward_unit, pin_world_position
        cons = ctx.part_at.get(m["driver"])
        try:
            ox, oy = pin_outward_unit(cons, m["driver_pad"], ctx.catalog)
        except Exception:
            ox, oy = -1.0, 0.0
        if abs(ox) < abs(oy):
            return LocalLayout()
        ox = 1.0 if ox >= 0 else -1.0

        nx, ny = _snap(node[0]), _snap(node[1])
        drop = 15.24
        try:
            tips = [ctx.pin_world(m["driver"], str(p))
                    for p in ctx.catalog.pin_numbers(cons.symbol)]
            tips = [t for t in tips if t is not None]
            if tips:
                drop = max(drop, (max(t[1] for t in tips) + 7.62) - ny)
        except Exception:
            pass

        # Even pitch: chain i hangs at column base + i*7.62 (bottom-nearest
        # by bank_index — driver pads sort top-to-bottom, so reverse like
        # SR-393 to keep drops clear of lower runs). Odd columns drop one pitch
        # deeper — the SR-393-measured zigzag: a flat row of ≥4 GND glyphs at
        # 7.62 pitch chains into a dense_anchor_cluster HARD (re-measured on
        # led_bank4: (0,3,0,13) flat). The horizontal pitch stays even; the
        # two-row offset is the price of legible glyph anchors.
        col = m["bank_size"] - 1 - m["bank_index"]
        jx = _snap(nx + ox * (7.62 + col * 7.62))
        drop += (col % 2) * 7.62

        rpart = ctx.part_at.get(m["r"])
        lpart = ctx.part_at.get(m["led"])
        if rpart is None or lpart is None:
            return LocalLayout()

        def _orient(part, center, role_pad, target):
            """Vertical-axis placement: try all four rotations but accept only
            those where the part's pin axis is vertical (both pads on the
            column) — Device:R defaults vertical, Device:LED horizontal, so a
            fixed rotation pair can't serve both (measured: (0,180) left the
            LEDs sideways with L-jog mid wires). Among vertical placements,
            the role pad lands nearest its target."""
            sym = getattr(part, "symbol", "") or ""
            try:
                pads = ctx.catalog.pin_numbers(sym)
            except Exception:
                return None
            best = None
            for rot in (0.0, 90.0, 180.0, 270.0):
                trial = dataclasses.replace(part, at_mm=center, rotation_deg=rot)
                try:
                    pws = [pin_world_position(trial, p, ctx.catalog) for p in pads]
                    pw = pin_world_position(trial, role_pad, ctx.catalog)
                except Exception:
                    continue
                if any(abs(w[0] - center[0]) > 0.01 for w in pws):
                    continue    # not a vertical pin axis
                d = (pw[0] - target[0]) ** 2 + (pw[1] - target[1]) ** 2
                if best is None or d < best[0]:
                    best = (d, rot, pw)
            return best

        # Vertical chain below the run: R at drop, LED below it (R above LED,
        # triangle down, cathode stub to the router's GND / rail glyph). The
        # 12.7 mm center gap leaves 5.08 mm of mid wire between the touching
        # pads — measured: at 7.62 the pads touch, the mid wire is
        # zero-length, and the net label lands on the R's value text
        # (label_over_annotation HARD ×2 on led_bank4).
        r_cy = _snap(ny + drop)
        l_cy = _snap(r_cy + 12.7)

        # Which chain element faces the run: whichever touches the drive net
        # sits on top of the column (R for the source form drawn per SR-390;
        # LED-first when the netlist orders the chain the other way).
        r_on_drive = any(r == m["r"] for r, _ in
                         self._nodes_of(ctx, m["drive_net"]))
        if r_on_drive:
            top_part, top_ref, bot_part, bot_ref = rpart, m["r"], lpart, m["led"]
        else:
            top_part, top_ref, bot_part, bot_ref = lpart, m["led"], rpart, m["r"]

        top_drive_pad = next(p for r, p in self._nodes_of(ctx, m["drive_net"])
                             if r == top_ref)
        top_mid_pad = next(p for r, p in self._nodes_of(ctx, m["mid"])
                           if r == top_ref)
        bot_mid_pad = next(p for r, p in self._nodes_of(ctx, m["mid"])
                           if r == bot_ref)

        best_top = _orient(top_part, (jx, r_cy), top_drive_pad, (jx, ny))
        best_bot = _orient(bot_part, (jx, l_cy), bot_mid_pad,
                           (jx, (r_cy + l_cy) / 2))
        if best_top is None or best_bot is None:
            return LocalLayout()

        placed = {top_ref: ((jx, r_cy), best_top[1]),
                  bot_ref: ((jx, l_cy), best_bot[1])}
        wires = [
            WireSeg(a=(nx, ny), b=(jx, ny), net=m["drive_net"]),
            WireSeg(a=(jx, ny), b=(best_top[2][0], best_top[2][1]),
                    net=m["drive_net"]),
        ]
        # Mid-node link between the two chain elements.
        trial_top_mid = dataclasses.replace(
            top_part, at_mm=(jx, r_cy), rotation_deg=best_top[1])
        try:
            top_mid_w = pin_world_position(trial_top_mid, top_mid_pad, ctx.catalog)
            wires.append(WireSeg(a=(top_mid_w[0], top_mid_w[1]),
                                 b=(best_bot[2][0], best_bot[2][1]), net=m["mid"]))
        except Exception:
            return LocalLayout()

        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            handled_nets=frozenset({m["drive_net"], m["mid"]}),
        )

    @staticmethod
    def _nodes_of(ctx, net_name):
        for net in getattr(ctx.circuit, "nets", []) or []:
            if net.name == net_name:
                return list(net.nodes)
        return []


_led_indicator: Primitive = register(LedIndicatorPrimitive())
