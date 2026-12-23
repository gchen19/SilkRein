"""opamp_buffer motif — recognize-then-draw (motif-library sprint).

Voltage follower / unity-gain buffer (research note
``design/greenfield/motif_library/research/opamp_circuits.md`` Rank 1 — the
strongest op-amp recognizer). An op-amp gate whose OUTPUT is shorted straight to
its INVERTING input (``net(OUT) == net(−IN)`` with no passive in the feedback
slot) and whose signal drives the NON-inverting input.

Idiomatic drawing: KiCad's default gate orientation puts +IN on top (the signal
input) and −IN on the bottom, so the feedback short is a DRAWN WIRE — a ⊔ routed
UNDER the body from OUT back to −IN (the repo's W1 wire-vs-label problem — owned
here via ``handled_nets`` so Layer 1 never label-routes it). Routing below keeps
clear of the crowded top (subsystem title + upper bypass cap) and leaves the
decoupler snapping the V± caps on the un-mirrored gate. Pin ROLES are resolved
from the catalog's ``pin_name``/``pin_type`` — NEVER hardcoded pad numbers (they
differ per package: LM358 OUT=1, MCP6001 OUT=1 vs LM741 OUT=6).

The op-amp's shared V± supply unit is emitted coincident with the gate (handled
by ``PartSpec.extra_units`` in the pipeline); this motif drops a ``PWR_FLAG`` on
each of V+, V- and the +IN signal net so ERC's ``power_pin_not_driven`` /
``pin_not_driven`` are satisfied. GND and the V± rails themselves are LEFT to the
power-symbol router (never claimed in ``handled_nets``); only the internal
feedback net is this motif's to wire.
"""
from __future__ import annotations

from typing import Optional

from ...sch.geometry import body_world_bbox, pin_outward_unit, pin_world_position
from .._util import _is_ground, _lib_id
from ..ir import LocalLayout, PinRef, PowerSym, WireSeg
from .primitive import Match, Primitive, TemplateContext, register

_GRID = 1.27


def _snap(v: float) -> float:
    return round(v / _GRID) * _GRID


def _opamp_role(catalog, lib_id: str, pad: str) -> Optional[str]:
    """Resolve a pin's op-amp role from name+type — ``in-``/``in+``/``out``/
    ``vpos``/``vneg``/``nc`` or ``None``. Uniform across every stock op-amp
    package (the pin NUMBERS differ, the names/types don't)."""
    try:
        name = (catalog.pin_name(lib_id, pad) or "").strip()
        typ = catalog.pin_type(lib_id, pad)
    except Exception:
        return None
    if typ == "no_connect":
        return "nc"
    if typ == "output":
        return "out"
    if typ == "power_in":
        return "vpos" if "+" in name else "vneg"
    if typ == "input":
        # A genuine ±input is named exactly "-"/"+"; a blank-named input pin is
        # an offset-null (LM741 #1/#5) → not a signal input.
        if name == "-":
            return "in-"
        if name == "+":
            return "in+"
    return None


def _gate_roles(catalog, lib_id: str, unit: int) -> dict[str, str]:
    """``{role: pad}`` for the op-amp gate UNIT (the in-/in+/out triplet)."""
    roles: dict[str, str] = {}
    try:
        pads = catalog.pin_numbers(lib_id, unit)
    except Exception:
        return roles
    for pad in pads:
        r = _opamp_role(catalog, lib_id, pad)
        if r in ("in-", "in+", "out") and r not in roles:
            roles[r] = pad
    return roles


def _supply_pads(catalog, lib_id: str) -> dict[str, str]:
    """``{vpos: pad, vneg: pad}`` across ALL units (the shared supply)."""
    out: dict[str, str] = {}
    try:
        pads = catalog.pin_numbers(lib_id)
    except Exception:
        return out
    for pad in pads:
        r = _opamp_role(catalog, lib_id, pad)
        if r in ("vpos", "vneg") and r not in out:
            out[r] = pad
    return out


class OpampBufferPrimitive:
    """Op-amp voltage follower: OUT shorted to −IN, drawn as an over-the-top wire."""

    name = "opamp_buffer"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        circuit = ctx.circuit
        nets = list(getattr(circuit, "nets", []) or [])
        # (ref, pad) -> net name, and net name -> nodes
        net_of: dict[tuple[str, str], str] = {}
        nodes_of: dict[str, list[tuple[str, str]]] = {}
        for net in nets:
            nm = net.name
            nodes_of[nm] = list(net.nodes)
            for (r, p) in net.nodes:
                net_of[(r, str(p))] = nm

        out: list[Match] = []
        for ref, part in ctx.part_at.items():
            lib_id = _lib_id(part)
            unit = int(getattr(part, "unit", 1) or 1)
            roles = _gate_roles(ctx.catalog, lib_id, unit)
            if not all(k in roles for k in ("in-", "in+", "out")):
                continue   # not an op-amp gate
            out_pad, inn_pad, inp_pad = roles["out"], roles["in-"], roles["in+"]
            out_net = net_of.get((ref, out_pad))
            inn_net = net_of.get((ref, inn_pad))
            inp_net = net_of.get((ref, inp_pad))
            if out_net is None or inn_net is None:
                continue
            # BUFFER signature: OUT and −IN on the SAME net (the direct short) …
            if out_net != inn_net:
                continue
            # … and that net carries NO other part — a Sallen-Key / inverting amp
            # would put a passive (R/C) in the feedback slot (research §2.1 guard).
            others = {r for (r, _p) in nodes_of.get(out_net, []) if r != ref}
            if others:
                continue
            # … and +IN is actually driven by a signal net (not floating).
            if inp_net is None:
                continue
            supply = _supply_pads(ctx.catalog, lib_id)
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(ref, out_pad),
                member_refs=(ref,),
                meta={"out_pad": out_pad, "inn_pad": inn_pad, "inp_pad": inp_pad,
                      "fb_net": out_net, "in_net": inp_net,
                      "vpos_pad": supply.get("vpos"), "vneg_pad": supply.get("vneg"),
                      "vpos_net": net_of.get((ref, supply.get("vpos", "")), None),
                      "vneg_net": net_of.get((ref, supply.get("vneg", "")), None)},
            ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        ref = match.member_refs[0]
        part = ctx.part_at.get(ref)
        if part is None:
            return LocalLayout()
        m = match.meta
        catalog = ctx.catalog
        lib_id = _lib_id(part)

        # NO vertical mirror: KiCad's default draws +IN on top / −IN on the bottom,
        # so the signal enters the upper input and the feedback returns to the LOWER
        # input. This keeps the decoupler's bypass-cap snapping on the un-mirrored
        # gate (mirroring mis-snaps the V± caps), and routes the feedback UNDER the
        # body into the title-free space below (the top is crowded by the subsystem
        # title + the upper bypass cap).
        def pw(pad: str) -> Optional[tuple[float, float]]:
            try:
                return pin_world_position(part, pad, catalog)
            except Exception:
                return None

        out_xy = pw(m["out_pad"])
        inn_xy = pw(m["inn_pad"])
        if out_xy is None or inn_xy is None:
            return LocalLayout()
        try:
            bx0, by0, bx1, by1 = body_world_bbox(part, lib_id, catalog)
        except Exception:
            ax, ay = part.at_mm
            bx0, by0, bx1, by1 = ax - 5.08, ay - 5.08, ax + 5.08, ay + 5.08

        # Feedback wire OUT → −IN as a drawn ⊔ UNDER the body. −IN points outward-
        # left, so the wire approaches it from the left (x < −IN tip). The bottom run
        # clears the lower supply pin (~7.6 mm past the body) + its bypass cap + GND
        # glyph (~14 mm more) — route a worst-case reach below the body bottom (the
        # decoupler places that cap AFTER this motif, so its exact extent is unknown).
        ix, iy = inn_xy
        ox, oy = out_xy
        bot_y = _snap(by1 + 22.86)          # 18 grid below body bottom
        left_x = _snap(min(ix, bx0) - 6.35) # 5 grid left of −IN tip / body
        right_x = _snap(ox)
        wires = [
            WireSeg(a=(ox, oy), b=(right_x, bot_y), net=m["fb_net"]),
            WireSeg(a=(right_x, bot_y), b=(left_x, bot_y), net=m["fb_net"]),
            WireSeg(a=(left_x, bot_y), b=(left_x, iy), net=m["fb_net"]),
            WireSeg(a=(left_x, iy), b=(ix, iy), net=m["fb_net"]),
        ]
        mpart = part

        # PWR_FLAGs: the V± supply pins are power_in with no rail glyph, and the
        # +IN signal is an external input with no on-sheet driver — flag each so
        # ERC's power_pin_not_driven / pin_not_driven are satisfied. GND and the
        # rails are NOT claimed; only the feedback net is handled.
        try:
            catalog.ensure("power:PWR_FLAG")
        except Exception:
            pass
        power_symbols = []
        for pad_key, net_key in (("vpos_pad", "vpos_net"),
                                  ("vneg_pad", "vneg_net")):
            pad = m.get(pad_key)
            net = m.get(net_key)
            if not pad or not net:
                continue
            if _is_ground(net):
                # SINGLE-RAIL (SR-106): a GND-tied V- is a normal ground
                # connection — the power-symbol router drops its GND glyph;
                # a PWR_FLAG here would double-claim the net. Mirrors the
                # rail-aware sprint motifs (opamp_summing et al.).
                continue
            tip = pw(pad)
            if tip is None:
                continue
            try:
                ow = pin_outward_unit(mpart, pad, catalog)
            except Exception:
                ow = (0.0, 1.0)
            power_symbols.append(PowerSym(at=tip, net=net, outward=ow,
                                          lib="power:PWR_FLAG"))
        # +IN signal input flag, at the +IN pin tip.
        inp_tip = pw(m["inp_pad"])
        if inp_tip is not None and m.get("in_net"):
            try:
                ow = pin_outward_unit(mpart, m["inp_pad"], catalog)
            except Exception:
                ow = (-1.0, 0.0)
            power_symbols.append(PowerSym(at=inp_tip, net=m["in_net"], outward=ow,
                                          lib="power:PWR_FLAG"))

        return LocalLayout(
            placed_parts={ref: (part.at_mm, part.rotation_deg)},
            wires=wires,
            power_symbols=power_symbols,
            handled_nets=frozenset({m["fb_net"]}),
        )


_opamp_buffer: Primitive = register(OpampBufferPrimitive())
