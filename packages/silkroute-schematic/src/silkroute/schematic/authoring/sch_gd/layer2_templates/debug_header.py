"""debug_header motif (SR-389) — programming/debug connector on MCU debug pins.

One recognizer, N pinout tables. Anchors on SR-385 ``debug``-role pin names
(SWDIO/SWCLK/SWO, TCK/TMS/TDI/TDO, UPDI, DSCLK/DSI/DSO/BKPT — the MCU side
ONLY: connector pins are ``P<n>`` placeholders with no roles, on kit's
BDM_PORT101 exactly as on synthetic fixtures). The connector is whatever
non-passive part shares those nets and looks like a connector by symbol
name — a genuine header, not the ``connector_ic`` lever's ``Conn_01xNN``
placeholder-IC compaction target (disjointness pinned in tests).

Strictness is PER-DEBUG-NET, measured on kit's real BDM port: each debug
net must be exactly ``{MCU debug pin, connector pin}`` plus at most one
2-pin pull R to a rail (kit: R107-R110 pull all four BDM lines to +3.3V).
Everything ELSE on the connector is deliberately unconstrained — a real
debug port also carries trace data (DDATA/PST), reset, clock and aux pins,
and whole-connector strictness would decline every real board.

Pinout tables (identification, not enforcement): ``cortex10`` (2x5, the
position-7 KEY absent from the symbol is the fingerprint), ``updi3`` (1x3;
the single UPDI net IS the interface — the one table that accepts fewer
than 2 debug nets), ``bdm26`` (13x2, kit's shape: debug pads 2/4/8/10).
``generic`` catches any other connector with >=2 debug nets + a rail pad +
a GND pad. DEFERRED, documented: AVR ISP (its programming pins are plain
SPI names — MISO/MOSI/SCK — which the SR-385 table deliberately does NOT
claim, so there is no role anchor; needs its own decision), Tag-Connect
(footprint-only, no connector part to recognize).

Emission (v1, the SR-394 minimal precedent): claim and tip-label only the
CLEAN two-node debug nets — labels at both pin tips with the explicit
outward justify (SR-192 S0). Debug nets carrying a pull-up are left entirely
to the generic router: a canonical pull column would need the SR-393
bottom-nearest/stagger machinery to avoid crossing adjacent runs (kit has
four pulls on pads 2/4/8/10), and that pose is the documented follow-up.
Consequence, measured: kit's four BDM nets are all pulled, so recognizing
kit CHANGES NOTHING in its emission — held-out delta stays zero while the
standard identification lands in the engaged report. Never claims the
rail, never GND, never aux nets.
"""
from __future__ import annotations

import re
from typing import Optional

from ..ir import LabelGlyph, LocalLayout, PinRef
from .por_rc import _C_SYMS, _OTHER_PASSIVE_SYMS, _R_SYMS, _SW_SYMS, _is_rail
from .primitive import Match, Primitive, TemplateContext, register

#: Symbol-name evidence that a part is a connector/header. Matches kit's
#: custom ``BDM_PORT101_SYM:CONN_13X2_BDM_PORT101`` and the stock
#: ``Connector*`` libraries; the strap lint uses the same class boundary.
_CONN_RX = re.compile(r"CONN|HDR|PORT|HEADER|JACK|SOCKET", re.IGNORECASE)


def _is_connector(sym: str, part_obj=None) -> bool:
    lib, _, part = (sym or "").partition(":")
    if lib.startswith(("Connector", "Jumper")) or _CONN_RX.search(part):
        return True
    fp = getattr(part_obj, "footprint", "") or ""
    return fp.startswith(("Connector", "TestPoint"))


#: (name, matcher) — matcher(pads, debug_pads, rail_pads, gnd_pads) -> bool,
#: checked in order, first hit wins; ``generic`` is the fallback.
_TABLES = (
    ("cortex10", lambda pads, dbg, rail, gnd:
        len(pads) == 9 and "7" not in pads
        and dbg <= {"2", "4", "6", "8"} and len(dbg) >= 2
        and "1" in rail and {"3", "5"} <= gnd),
    ("updi3", lambda pads, dbg, rail, gnd:
        len(pads) == 3 and dbg == {"1"} and "3" in rail and "2" in gnd),
    ("bdm26", lambda pads, dbg, rail, gnd:
        len(pads) == 26 and len(dbg & {"2", "4", "8", "10"}) >= 2
        and "9" in rail and {"3", "5"} <= gnd),
)


class DebugHeaderPrimitive:
    """Debug/programming header identified from MCU debug-role pins."""

    name = "debug_header"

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

        def is_passive(ref: str) -> bool:
            s = sym_of.get(ref, "")
            return s in _R_SYMS or s in _C_SYMS or s in _OTHER_PASSIVE_SYMS \
                or s in _SW_SYMS

        def nets_of(ref: str) -> list[str]:
            return [n for n, nodes in net_nodes.items()
                    if any(r == ref for r, _ in nodes)]

        def is_conn(ref: str) -> bool:
            return _is_connector(sym_of.get(ref, ""), parts_by_ref.get(ref))

        out: list[Match] = []
        claimed_conns: set[str] = set()
        for aref in sorted(parts_by_ref):
            sym = sym_of.get(aref, "")
            if not sym or is_passive(aref) or is_conn(aref):
                continue
            try:
                pads = ctx.catalog.pin_numbers(sym)
            except Exception:
                continue

            # MCU debug pins -> their nets.
            debug_nets: dict[str, str] = {}   # net -> mcu pad
            for pad in pads:
                if "debug" not in pin_roles_of(ctx.catalog, sym, pad):
                    continue
                dnet = next((n for n, nodes in net_nodes.items()
                             if any(r == aref and p == pad for r, p in nodes)),
                            None)
                if dnet is not None and not power_symbol_for(dnet) \
                        and dnet not in debug_nets:
                    debug_nets[dnet] = pad
            if not debug_nets:
                continue

            # Group the debug nets by the connector they reach; per-debug-net
            # strictness: {anchor pin, connector pin, <=1 pull R to a rail}.
            per_conn: dict[str, list[dict]] = {}
            for dnet, apad in debug_nets.items():
                jref = jpad = pull = None
                ok = True
                for mref, mpad in net_nodes[dnet]:
                    if mref == aref:
                        ok = ok and (mpad == apad)
                    elif is_conn(mref):
                        ok = ok and (jref is None or jref == mref)
                        jref, jpad = mref, mpad
                    elif sym_of.get(mref, "") in _R_SYMS \
                            and pin_count.get(mref, 0) == 2 and pull is None:
                        rnets = nets_of(mref)
                        far = next((n for n in rnets if n != dnet), None)
                        if len(rnets) == 2 and far is not None \
                                and _is_rail(far, power_symbol_for):
                            pull = mref
                        else:
                            ok = False
                    else:
                        ok = False
                if ok and jref is not None:
                    per_conn.setdefault(jref, []).append({
                        "net": dnet, "mcu_pad": apad, "conn_pad": jpad,
                        "pull": pull,
                    })

            for jref in sorted(per_conn):
                if jref in claimed_conns:
                    continue
                jsym = sym_of.get(jref, "")
                try:
                    jpads = set(ctx.catalog.pin_numbers(jsym))
                except Exception:
                    continue
                lanes = sorted(per_conn[jref], key=lambda d: d["net"])
                dbg_pads = {d["conn_pad"] for d in lanes}
                rail_pads: set[str] = set()
                gnd_pads: set[str] = set()
                for n, nodes in net_nodes.items():
                    for r, p in nodes:
                        if r != jref:
                            continue
                        if _is_rail(n, power_symbol_for):
                            rail_pads.add(p)
                        elif power_symbol_for(n):
                            gnd_pads.add(p)
                # A debug header ties power AND ground; a bare signal
                # connector (level-shifter port, bus breakout) declines.
                if not rail_pads or not gnd_pads:
                    continue
                standard = next(
                    (nm for nm, fits in _TABLES
                     if fits(jpads, dbg_pads, rail_pads, gnd_pads)), None)
                if standard is None and len(lanes) < 2:
                    continue        # generic form needs >=2 debug nets
                claimed_conns.add(jref)
                out.append(Match(
                    primitive_name=self.name,
                    anchor=PinRef(aref, lanes[0]["mcu_pad"]),
                    member_refs=(jref,),
                    meta={
                        "anchor_ref": aref, "conn_ref": jref,
                        "standard": standard or "generic",
                        "lanes": lanes,
                        "rail_pads": sorted(rail_pads),
                        "gnd_pads": sorted(gnd_pads),
                    },
                ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        from ...sch.geometry import pin_outward_unit
        from ..occupancy import justify_for_label_outward, rotation_for_label_outward

        m = match.meta

        def tip_label(ref: str, pad: str, net: str) -> Optional[LabelGlyph]:
            xy = ctx.pin_world(ref, pad)
            if xy is None:
                return None
            part = ctx.part_at.get(ref)
            try:
                ow = pin_outward_unit(part, pad, ctx.catalog)
            except Exception:
                ow = (1.0, 0.0)
            ow = ((1.0 if ow[0] >= 0 else -1.0, 0.0) if abs(ow[0]) >= abs(ow[1])
                  else (0.0, 1.0 if ow[1] >= 0 else -1.0))
            return LabelGlyph(at=(xy[0], xy[1]), net=net,
                              rotation=float(rotation_for_label_outward(ow)),
                              justify=justify_for_label_outward(ow))

        labels: list[LabelGlyph] = []
        handled: set[str] = set()
        for lane in m["lanes"]:
            if lane["pull"] is not None:
                continue    # pulled nets stay generic (v1, see module doc)
            la = tip_label(m["anchor_ref"], lane["mcu_pad"], lane["net"])
            lb = tip_label(m["conn_ref"], lane["conn_pad"], lane["net"])
            if la is None or lb is None:
                continue
            labels.extend((la, lb))
            handled.add(lane["net"])

        return LocalLayout(labels=labels, handled_nets=frozenset(handled))


_debug_header: Primitive = register(DebugHeaderPrimitive())
