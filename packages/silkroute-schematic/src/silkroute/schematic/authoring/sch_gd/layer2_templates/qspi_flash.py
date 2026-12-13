"""qspi_flash motif (SR-394) — MCU + external quad-SPI flash block.

Recognizes an MCU's QSPI bus (all six signals on SR-385 ``qspi``-role pins:
``QSPI_SS``/``QSPI_CS0-3``, ``QSPI_SCLK``/``QSPI_CLK``, ``QSPI_SD0-3``)
reaching one 8-pin flash, plus the CS branch network. The role anchor is
MANDATORY (SR-385 DON'T-FIRE): six point-to-point nets between two ICs are
also a parallel port, a debug bus, and an LCD interface — only the pin
names separate them. The QUAD requirement (all four SD0-3 data lines) is
what distinguishes a code-storage flash from a plain SPI EEPROM/FRAM
(SR-394): a dual DIN/DOUT peripheral bus (kit's MCF5213 QSPI port) declines.

PER-BRANCH strictness — the deliberate first relaxation of the family's
whole-net rule (SR-384 rule #1, relaxed exactly where SR-394 documents it):

* CLK + SD0-3: strict two-node nets, ``{MCU role pin, flash pin}`` only.
* CS: ``{MCU role pin, flash pin}`` plus at most one pull-up R (2-pin, far
  side a rail — keeps the flash deselected at POR; RP2040 marks it DNF) and
  at most one SERIES R into the boot button (2-pin; its far net is exactly
  ``{R, SW}`` with the switch's far side GND or a rail). That series form is
  the RP2040 BOOTSEL branch SR-387 explicitly deferred here: the shared
  QSPI_SS node needs ONE owner, and it is this motif — ``boot_strap``'s
  whole-net strictness declines the same node (pinned in both directions in
  the tests). Anything else on any branch declines the whole match.

Canonical pose (SR-394): the six-signal group draws as a LABEL BUS, not six
wires — a net label at each MCU pin tip and each flash pin tip (the
Layer-1 label recipe: label AT the tip, rotation from
``rotation_for_label_outward``). The flash IC itself is NOT repositioned:
no shipped motif places a multi-pin IC, the label bus makes the block
legible wherever the solver puts the flash, and leaving the flash alone
keeps the decoupler's snap of its 100 nF valid (repositioning the flash
after the decoupler ran would strand the cap against the OLD position —
the SR-393 later-wins pattern covers positions, not another motif's
attribution). The right-of-MCU pose from SR-394 is a measured A/B follow-up.
The CS branch draws off the FLASH's CS pin (where a datasheet puts it): a
vertical pull-up at a junction on the run, then the series R + button
inline outward, GND/rail far sides left to the power router. Claims the
six bus nets (+ the button node) — never a rail, never GND.

Byte-safety: no corpus fixture other than this motif's own carries a
``qspi``-role pin name (same measured base as SR-386-SR-393), so the
recognizer is provably silent on the pre-existing corpus.
"""
from __future__ import annotations

import dataclasses
import re
from typing import Optional

from ..ir import LabelGlyph, LocalLayout, PinRef, WireSeg
from .por_rc import _C_SYMS, _OTHER_PASSIVE_SYMS, _R_SYMS, _SW_SYMS, _is_gnd, _is_rail
from .primitive import Match, Primitive, TemplateContext, register

_GRID_MM = 1.27

#: Function classification WITHIN the qspi role — anchored on the same
#: normalized segments pin_roles matches, so a multi-function slash name
#: (``QSPI_CS0/SDA/CTS1/PQS3``) classifies by its qspi segment alone.
_CS_RX = re.compile(r"QSPI_SS|QSPI_CS[0-3]")
_CLK_RX = re.compile(r"QSPI_S?CLK")
_IO_RX = re.compile(r"QSPI_SD([0-3])")


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


class QspiFlashPrimitive:
    """MCU QSPI bus to an 8-pin flash: label bus + CS branch (+ BOOTSEL)."""

    name = "qspi_flash"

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

        def is_2pin(ref: str) -> bool:
            return pin_count.get(ref, 0) == 2

        def nets_of(ref: str) -> list[str]:
            return [n for n, nodes in net_nodes.items()
                    if any(r == ref for r, _ in nodes)]

        def net_of_pin(ref: str, pad: str) -> Optional[str]:
            return next((n for n, nodes in net_nodes.items()
                         if any(r == ref and p == pad for r, p in nodes)), None)

        out: list[Match] = []
        claimed: set[str] = set()
        for aref in sorted(parts_by_ref):
            sym = sym_of.get(aref, "")
            if not sym or kind(aref) is not None:
                continue
            try:
                pads = ctx.catalog.pin_numbers(sym)
            except Exception:
                continue

            # Classify the anchor's qspi-role pads by function segment.
            cs_pads: list[str] = []
            clk_pads: list[str] = []
            io_pads: dict[int, str] = {}
            for pad in pads:
                if "qspi" not in pin_roles_of(ctx.catalog, sym, pad):
                    continue
                try:
                    segs = normalize_pin_segments(ctx.catalog.pin_name(sym, pad))
                except Exception:
                    continue
                for seg in segs:
                    if _CS_RX.fullmatch(seg):
                        cs_pads.append(pad)
                    elif _CLK_RX.fullmatch(seg):
                        clk_pads.append(pad)
                    else:
                        m = _IO_RX.fullmatch(seg)
                        if m and int(m.group(1)) not in io_pads:
                            io_pads[int(m.group(1))] = pad
            # QUAD requirement: one clock + all four data lines by name. A
            # dual DIN/DOUT port (kit) or a partial pin set declines.
            if len(clk_pads) != 1 or sorted(io_pads) != [0, 1, 2, 3]:
                continue

            # CLK + SD0-3 nets: strict two-node, all reaching the SAME part.
            bus: list[tuple[str, str, str]] = []   # (net, mcu_pad, flash_pad)
            flash_ref: Optional[str] = None
            ok = True
            for mpad in [clk_pads[0]] + [io_pads[i] for i in range(4)]:
                bnet = net_of_pin(aref, mpad)
                if bnet is None or power_symbol_for(bnet):
                    ok = False
                    break
                nodes = net_nodes[bnet]
                other = [(r, p) for r, p in nodes if r != aref]
                if len(nodes) != 2 or len(other) != 1:
                    ok = False
                    break
                fref, fpad = other[0]
                if flash_ref is None:
                    flash_ref = fref
                if fref != flash_ref:
                    ok = False
                    break
                bus.append((bnet, mpad, fpad))
            if not ok or flash_ref is None or flash_ref in claimed:
                continue

            # The flash: a non-passive 8-pin package (SOIC/USON serial NOR).
            fsym = sym_of.get(flash_ref, "")
            if not fsym or kind(flash_ref) is not None:
                continue
            try:
                fpads = list(ctx.catalog.pin_numbers(fsym))
            except Exception:
                continue
            if len(fpads) != 8:
                continue

            # CS: exactly one CS-role pad whose net carries the flash.
            cs_hits = [(pad, net_of_pin(aref, pad)) for pad in cs_pads]
            cs_hits = [(pad, n) for pad, n in cs_hits
                       if n is not None and not power_symbol_for(n)
                       and any(r == flash_ref for r, _ in net_nodes[n])]
            if len(cs_hits) != 1:
                continue
            cs_pad, cs_net = cs_hits[0]

            # Per-branch strictness on the CS net.
            flash_cs_pad = None
            r_pu = r_series = sw_meta = None
            ok = True
            for mref, mpad in net_nodes[cs_net]:
                if mref == aref:
                    ok = ok and (mpad == cs_pad)
                    continue
                if mref == flash_ref:
                    ok = ok and (flash_cs_pad is None)
                    flash_cs_pad = mpad
                    continue
                if kind(mref) != "R" or not is_2pin(mref) or mref in claimed:
                    ok = False
                    continue
                rnets = nets_of(mref)
                if len(rnets) != 2 or cs_net not in rnets:
                    ok = False
                    continue
                far = next((n for n in rnets if n != cs_net), None)
                if far is None:
                    ok = False
                elif _is_rail(far, power_symbol_for) and r_pu is None:
                    r_pu = {"ref": mref, "far_net": far,
                            "cs_pad": next(p for r, p in net_nodes[cs_net]
                                           if r == mref),
                            "far_pad": next(p for r, p in net_nodes[far]
                                            if r == mref)}
                elif not power_symbol_for(far) and r_series is None:
                    # Candidate BOOTSEL series arm: far node exactly {R, SW},
                    # switch far side GND or a rail (the forced boot level).
                    fnodes = net_nodes.get(far, [])
                    others = [(r, p) for r, p in fnodes if r != mref]
                    if len(fnodes) != 2 or len(others) != 1:
                        ok = False
                        continue
                    swref, sw_pad = others[0]
                    if kind(swref) != "SW" or not is_2pin(swref) \
                            or swref in claimed:
                        ok = False
                        continue
                    swnets = nets_of(swref)
                    if len(swnets) != 2 or far not in swnets:
                        ok = False
                        continue
                    sw_far = next((n for n in swnets if n != far), None)
                    if sw_far is None or not (
                            _is_gnd(sw_far, power_symbol_for)
                            or _is_rail(sw_far, power_symbol_for)):
                        ok = False
                        continue
                    r_series = {"ref": mref, "far_net": far,
                                "cs_pad": next(p for r, p in net_nodes[cs_net]
                                               if r == mref),
                                "far_pad": next(p for r, p in fnodes
                                                if r == mref)}
                    sw_meta = {"ref": swref, "node_pad": sw_pad,
                               "far_net": sw_far,
                               "far_pad": next(p for r, p in net_nodes[sw_far]
                                               if r == swref)}
                else:
                    ok = False
            if not ok or flash_cs_pad is None:
                continue

            # The flash's two non-bus pads must be its supply pair.
            bus_fpads = {fp for _n, _mp, fp in bus} | {flash_cs_pad}
            rest = [p for p in fpads if p not in bus_fpads]
            if len(rest) != 2:
                continue
            rest_nets = [net_of_pin(flash_ref, p) for p in rest]
            if any(n is None for n in rest_nets):
                continue
            if not (any(_is_rail(n, power_symbol_for) for n in rest_nets)
                    and any(_is_gnd(n, power_symbol_for) for n in rest_nets)):
                continue

            members = [r["ref"] for r in (r_pu, r_series) if r is not None]
            if sw_meta is not None:
                members.append(sw_meta["ref"])
            claimed.add(flash_ref)
            claimed.update(members)
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(aref, cs_pad),
                member_refs=tuple(members),
                meta={
                    "anchor_ref": aref, "cs_pad": cs_pad, "cs_net": cs_net,
                    "flash_ref": flash_ref, "flash_cs_pad": flash_cs_pad,
                    "bus": bus, "r_pu": r_pu, "r_series": r_series,
                    "sw": sw_meta,
                },
            ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        from ...sch.geometry import pin_outward_unit
        from ..occupancy import justify_for_label_outward, rotation_for_label_outward

        m = match.meta
        aref, flash_ref = m["anchor_ref"], m["flash_ref"]
        cs_net = m["cs_net"]
        for req in (m["r_pu"], m["r_series"], m["sw"]):
            if req is not None and ctx.part_at.get(req["ref"]) is None:
                return LocalLayout()

        def tip_label(ref: str, pad: str, net: str) -> Optional[LabelGlyph]:
            xy = ctx.pin_world(ref, pad)
            if xy is None:
                return None
            part = ctx.part_at.get(ref)
            try:
                ow = pin_outward_unit(part, pad, ctx.catalog)
            except Exception:
                ow = (1.0, 0.0)
            # Axis-quantize, then the Layer-1 label recipe: at the tip. The
            # justify is set EXPLICITLY (not the serializer default): KiCad
            # ignores rot-180 on horizontal labels and takes text direction
            # from justify alone (SR-192 S0), so a left-edge label with the
            # default justify would grow INTO the body it hangs off.
            ow = ((1.0 if ow[0] >= 0 else -1.0, 0.0) if abs(ow[0]) >= abs(ow[1])
                  else (0.0, 1.0 if ow[1] >= 0 else -1.0))
            return LabelGlyph(at=(xy[0], xy[1]), net=net,
                              rotation=float(rotation_for_label_outward(ow)),
                              justify=justify_for_label_outward(ow))

        labels: list[LabelGlyph] = []
        handled: set[str] = set()
        # The five strict point-to-point signals: a label at both tips.
        for bnet, mpad, fpad in m["bus"]:
            la, lb = tip_label(aref, mpad, bnet), tip_label(flash_ref, fpad, bnet)
            if la is None or lb is None:
                return LocalLayout()
            labels.extend((la, lb))
            handled.add(bnet)

        # CS: label at the MCU tip; the flash side carries the drawn branch.
        cs_mcu = tip_label(aref, m["cs_pad"], cs_net)
        if cs_mcu is None:
            return LocalLayout()
        labels.append(cs_mcu)
        handled.add(cs_net)

        node = ctx.pin_world(flash_ref, m["flash_cs_pad"])
        fpart = ctx.part_at.get(flash_ref)
        if node is None or fpart is None:
            return LocalLayout()
        try:
            ox, oy = pin_outward_unit(fpart, m["flash_cs_pad"], ctx.catalog)
        except Exception:
            ox, oy = -1.0, 0.0
        if abs(ox) < abs(oy):
            return LocalLayout()   # vertical CS entry: generic fallback
        ox = 1.0 if ox >= 0 else -1.0
        nx, ny = _snap(node[0]), _snap(node[1])

        placed: dict = {}
        wires: list[WireSeg] = []

        if m["r_pu"] is None and m["r_series"] is None:
            # Bare CS (no branch parts): label the flash tip like the rest.
            cs_flash = tip_label(flash_ref, m["flash_cs_pad"], cs_net)
            if cs_flash is None:
                return LocalLayout()
            labels.append(cs_flash)
            return LocalLayout(labels=labels, handled_nets=frozenset(handled))

        # Branch columns rise UPWARD from junctions on a short run off the
        # flash CS pin: CS is drawn at the top of the flash's bus bank, so
        # above the run is the one reliably clear region — below it sit the
        # five bus-label rows, and the corridor toward the MCU belongs to
        # label text. Adjacent columns stagger outward (SR-387 rule).
        run_x = nx
        for arm, rotations, dy in (("r_pu", (0.0, 180.0), -5.08),
                                   ("r_series", (0.0, 180.0), -5.08)):
            am = m[arm]
            if am is None:
                continue
            apart = ctx.part_at[am["ref"]]
            jx = _snap(run_x + ox * (5.08 if run_x == nx else 7.62))
            r_cy = _snap(ny + dy)
            rot, sig_w = self._orient(apart, (jx, r_cy), am["cs_pad"],
                                      (jx, ny), rotations, ctx.catalog)
            placed[am["ref"]] = ((jx, r_cy), rot)
            wires.append(WireSeg(a=(run_x, ny), b=(jx, ny), net=cs_net))
            if abs(sig_w[0] - jx) > 0.01 or abs(sig_w[1] - ny) > 0.01:
                wires.append(WireSeg(a=(jx, ny), b=(sig_w[0], sig_w[1]),
                                     net=cs_net))
            run_x = jx
            if arm == "r_series":
                # RP2040 BOOTSEL: the button continues the column upward;
                # its forced-level far side (GND/rail glyph) is left to the
                # power router at the switch's far pin.
                rs, sw = am, m["sw"]
                swpart = ctx.part_at[sw["ref"]]
                far_w = self._pin_world_at(apart, (jx, r_cy), rot,
                                           rs["far_pad"], ctx.catalog)
                if far_w is None:
                    return LocalLayout()
                sw_cy = _snap(far_w[1] - 6.35)
                sw_rot, sw_sig_w = self._orient(
                    swpart, (jx, sw_cy), sw["node_pad"], (far_w[0], far_w[1]),
                    (90.0, 270.0), ctx.catalog)
                placed[sw["ref"]] = ((jx, sw_cy), sw_rot)
                wires.append(WireSeg(a=(far_w[0], far_w[1]),
                                     b=(sw_sig_w[0], sw_sig_w[1]),
                                     net=rs["far_net"]))
                handled.add(rs["far_net"])

        # The run ends one grid past the last column; the flash-side island's
        # CS label sits at that endpoint (without it the island would carry
        # an auto net name and the netlist would split the CS net in two).
        j_end = _snap(run_x + ox * 7.62)
        wires.append(WireSeg(a=(run_x, ny), b=(j_end, ny), net=cs_net))
        labels.append(LabelGlyph(
            at=(j_end, ny), net=cs_net,
            rotation=float(rotation_for_label_outward((ox, 0.0))),
            justify=justify_for_label_outward((ox, 0.0))))

        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            labels=labels,
            handled_nets=frozenset(handled),
        )

    @staticmethod
    def _orient(part, center, role_pad, target, rotations, catalog):
        """role-pad-nearest-target orientation (por_rc/boot_strap helper)."""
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


_qspi_flash: Primitive = register(QspiFlashPrimitive())
