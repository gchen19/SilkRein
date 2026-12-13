"""mcu_internal_regulator motif (SR-393) — externals on an MCU's on-die
regulator / decoupling-only pins.

Recognizes the shunt caps (and optionally one series inductor) on a net whose
IC pin carries the SR-385 ``int_reg`` role: STM32 ``VCAP1/VCAP2``, RP2040
``VREG_VIN/VREG_VOUT``, Nordic ``DCC``/``DEC1..DEC4``/``DECUSB``, ESP32
``VDD_SDIO``. SR-393 calls this the most underrated item in the family: ~50%
universality with **near-zero pin-role ambiguity** — these pins are not
supply inputs and not GPIO, so nothing else in a netlist looks like them.

WHY A DEDICATED RECOGNIZER (not the decoupler)
----------------------------------------------
``decoupler_snap._looks_like_decoupler`` treats ANY 2-pin C with one pin on
GND as a decoupler — so today a VCAP cap is claimed as a bypass cap for a
"supply" that is actually an internal LDO output. That mis-scores anything
reasoning about rail decoupling (Nordic's DEC bank looks like a decoupled
rail with no source and no bulk), and the snap fights any canonical motif.
This Primitive registers AFTER ``decoupler`` — its position overrides win in
``apply_templates``'s merge, the same later-wins pattern the oscillator's
load caps rely on.

Recognition per anchor pin (STRICT, like the rest of the SR-384 family):
every member of the pin's net must classify as {the anchor pin, 1..N 2-pin
shunt caps to GND, at most one 2-pin series L whose far net is a rail or
another int_reg-role pin's net (the nRF52 DC-DC arm)} — anything else
declines the whole match. No pin names ⇒ no role ⇒ silent (SR-385 DON'T-FIRE).

Canonical pose (SR-393): each cap hangs vertically below a junction on its
pin's horizontal run — the decoupling-class "adjacent to the IC, never
parked in a corner" rule — with its GND stub left to the power-symbol
router. A series L draws in line on the run. Claims only the int_reg net(s),
never GND, never a rail. Vertical entry pins decline to generic.

Byte-safety: no corpus fixture carries an ``int_reg``-role pin name
(measured 2026-07-20/21 — only ``bq25622_charger`` [SDA/SCL] and
``four_sided_chip`` [no roled names] have ``_lib_symbols`` at all), so this
recognizer is provably silent on the whole existing corpus.
"""
from __future__ import annotations

from typing import Optional

from ..ir import LocalLayout, PinRef, WireSeg
from .por_rc import _C_SYMS, _OTHER_PASSIVE_SYMS, _R_SYMS, _SW_SYMS, _is_gnd, _is_rail
from .primitive import Match, Primitive, TemplateContext, register

_GRID_MM = 1.27

#: Series-inductor symbols for the DC-DC arm (nRF52 L2/L3). Plain inductors
#: only — ferrite beads are a supply-filter part (SR-388's vdda territory).
_L_SYMS = frozenset({"Device:L", "Device:L_Small"})


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


class McuInternalRegulatorPrimitive:
    """Externals on int_reg-role pins: shunt caps (+ optional series L)."""

    name = "mcu_internal_regulator"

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
            if s in _C_SYMS:
                return "C"
            if s in _L_SYMS:
                return "L"
            if s in _R_SYMS:
                return "R"
            if s in _OTHER_PASSIVE_SYMS:
                return "FB"
            if s in _SW_SYMS:
                return "SW"
            return None

        def is_2pin(ref: str) -> bool:
            return pin_count.get(ref, 0) == 2

        def nets_of(ref: str) -> list[str]:
            return [n for n, nodes in net_nodes.items()
                    if any(r == ref for r, _ in nodes)]

        # Pre-index every (ref, pad) carrying the int_reg role — the L's far
        # side may legitimately land on ANOTHER int_reg pin's net (nRF52 DCC).
        int_reg_pins: set[tuple[str, str]] = set()
        int_reg_nets: set[str] = set()
        for aref in sorted(parts_by_ref):
            sym = sym_of.get(aref, "")
            if not sym or kind(aref) is not None:
                continue
            try:
                pads = ctx.catalog.pin_numbers(sym)
            except Exception:
                continue
            for pad in pads:
                if "int_reg" in pin_roles_of(ctx.catalog, sym, pad):
                    int_reg_pins.add((aref, pad))
                    for n, nodes in net_nodes.items():
                        if any(r == aref and p == pad for r, p in nodes):
                            int_reg_nets.add(n)

        out: list[Match] = []
        claimed: set[str] = set()
        n_col: dict[str, int] = {}   # per-anchor-part column stagger (SR-387 rule)
        for aref, pad in sorted(int_reg_pins):
            snet = next((n for n, nodes in net_nodes.items()
                         if any(r == aref and p == pad for r, p in nodes)), None)
            if snet is None or power_symbol_for(snet):
                continue

            caps: list[str] = []
            l_ref = None
            ok = True
            for mref, mpad in net_nodes[snet]:
                if mref == aref:
                    ok = ok and (mpad == pad)   # only the anchor pad itself
                    continue
                k = kind(mref)
                if k == "C" and is_2pin(mref):
                    caps.append(mref)
                elif k == "L" and is_2pin(mref) and l_ref is None:
                    l_ref = mref
                elif (mref, mpad) in int_reg_pins:
                    # The L's far side handled from ITS anchor; a second
                    # int_reg pin directly on this net is fine only when it
                    # is the same part's paired pin (VREG path) — decline
                    # otherwise to stay strict.
                    ok = ok and (mref == aref)
                else:
                    ok = False
            caps = sorted(set(caps))
            if not ok or not caps or any(c in claimed for c in caps) \
                    or (l_ref is not None and l_ref in claimed):
                continue

            cap_meta = []
            for cref in caps:
                cnets = nets_of(cref)
                if len(cnets) != 2 or snet not in cnets:
                    ok = False
                    break
                far = next((n for n in cnets if n != snet), None)
                if far is None or not _is_gnd(far, power_symbol_for):
                    ok = False               # every cap must be a shunt to GND
                    break
                cap_meta.append({
                    "ref": cref,
                    "sig_pad": next(p for r, p in net_nodes[snet] if r == cref),
                    "gnd_pad": next(p for r, p in net_nodes[far] if r == cref),
                })
            if not ok:
                continue

            l_meta = None
            if l_ref is not None:
                lnets = nets_of(l_ref)
                if len(lnets) != 2 or snet not in lnets:
                    continue
                lfar = next((n for n in lnets if n != snet), None)
                # DC-DC arm: the inductor feeds a rail or another int_reg
                # pin's net (nRF52 DCC → VDD via L). Anything else declines.
                if lfar is None or not (_is_rail(lfar, power_symbol_for)
                                        or lfar in int_reg_nets):
                    continue
                l_meta = {
                    "ref": l_ref,
                    "sig_pad": next(p for r, p in net_nodes[snet] if r == l_ref),
                    "far_pad": next(p for r, p in net_nodes[lfar] if r == l_ref),
                    "far_net": lfar,
                }

            claimed.update(caps)
            if l_ref is not None:
                claimed.add(l_ref)
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(aref, pad),
                member_refs=tuple(caps) + ((l_ref,) if l_ref else ()),
                meta={
                    "net": snet, "caps": cap_meta, "l": l_meta,
                    "anchor_ref": aref, "anchor_pad": pad,
                },
            ))

        # Column stagger per anchor part (SR-387 rule) with the BOTTOM-NEAREST
        # ordering: every match's cap drops to the same clamped depth, so a
        # drop from a HIGHER pin's run must sit FARTHER out than every run
        # below it or it crosses them (measured on the DEC bank: the naive
        # scan order put pin 1's column nearest and its drop crossed pins
        # 2-4's runs — an inter-net LETHAL). Sorting each anchor's matches by
        # pin world-y DESCENDING (bottom pin first → column 0, nearest) makes
        # drops and runs nest without crossings on either chip side.
        per_anchor: dict[str, list[Match]] = {}
        for match in out:
            per_anchor.setdefault(match.meta["anchor_ref"], []).append(match)
        for aref, group in per_anchor.items():
            def _pin_y(mt: Match) -> tuple:
                w = ctx.pin_world(mt.meta["anchor_ref"], mt.meta["anchor_pad"])
                return ((-w[1]) if w is not None else 0.0, mt.meta["anchor_pad"])
            for col, mt in enumerate(sorted(group, key=_pin_y)):
                mt.meta["column_index"] = col
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        import dataclasses
        m = match.meta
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
            return LocalLayout()     # vertical entry pin: generic fallback
        ox = 1.0 if ox >= 0 else -1.0

        nx, ny = _snap(node[0]), _snap(node[1])

        # Drop each cap below its own junction on the horizontal run; clear
        # the anchor IC's lowest pin so the cap's GND glyph doesn't crowd the
        # IC's own GND pin glyph (the por_rc c_drop rule).
        c_drop = 15.24
        try:
            tips = [ctx.pin_world(aref, str(p))
                    for p in ctx.catalog.pin_numbers(cons.symbol)]
            tips = [t for t in tips if t is not None]
            if tips:
                c_drop = max(c_drop, (max(t[1] for t in tips) + 7.62) - ny)
        except Exception:
            pass

        placed: dict = {}
        wires: list[WireSeg] = []
        snet = m["net"]
        # Column stagger: each match on the same anchor part starts its run
        # one column further out so sibling caps sit side by side instead of
        # stacking. Odd columns additionally drop one pitch DEEPER — a 4-cap
        # bank in one flat row chains its GND glyphs into a
        # dense_anchor_cluster HARD (measured on mcu_dec_bank); the two-row
        # zigzag breaks the chain while keeping the bank visually grouped.
        col = m.get("column_index", 0)
        a = 7.62 + col * 7.62
        c_drop += (col % 2) * 7.62
        last_j = (nx, ny)
        for cm in m["caps"]:
            cpart = ctx.part_at.get(cm["ref"])
            if cpart is None:
                return LocalLayout()
            jx = _snap(nx + ox * a)
            c_cy = _snap(ny + c_drop)
            best = None
            for rot in (0.0, 180.0):
                trial = dataclasses.replace(cpart, at_mm=(jx, c_cy),
                                            rotation_deg=rot)
                try:
                    from ...sch.geometry import pin_world_position
                    pw = pin_world_position(trial, cm["sig_pad"], ctx.catalog)
                except Exception:
                    continue
                d = (pw[0] - jx) ** 2 + (pw[1] - ny) ** 2
                if best is None or d < best[0]:
                    best = (d, rot, pw)
            if best is None:
                return LocalLayout()
            placed[cm["ref"]] = ((jx, c_cy), best[1])
            wires.append(WireSeg(a=last_j, b=(jx, ny), net=snet))
            wires.append(WireSeg(a=(jx, ny), b=(best[2][0], best[2][1]), net=snet))
            last_j = (jx, ny)
            a += 7.62

        if m.get("l"):
            lm = m["l"]
            lpart = ctx.part_at.get(lm["ref"])
            if lpart is None:
                return LocalLayout()
            # Series L in line at the end of the run (pin span 7.62).
            l_sig_x = _snap(nx + ox * a)
            l_cx = _snap(nx + ox * (a + 3.81))
            best = None
            for rot in (90.0, 270.0):
                trial = dataclasses.replace(lpart, at_mm=(l_cx, ny),
                                            rotation_deg=rot)
                try:
                    from ...sch.geometry import pin_world_position
                    pw = pin_world_position(trial, lm["sig_pad"], ctx.catalog)
                except Exception:
                    continue
                d = (pw[0] - l_sig_x) ** 2 + (pw[1] - ny) ** 2
                if best is None or d < best[0]:
                    best = (d, rot, pw)
            if best is None:
                return LocalLayout()
            placed[lm["ref"]] = ((l_cx, ny), best[1])
            wires.append(WireSeg(a=last_j, b=(best[2][0], best[2][1]), net=snet))

        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            handled_nets=frozenset({snet}),
        )


_mcu_internal_regulator: Primitive = register(McuInternalRegulatorPrimitive())
