"""bootstrap_cap motif — recognize-then-draw (switching-regulator family, SR-404).

Recognizes the high-side gate-drive **bootstrap capacitor**: the small cap that
spans a buck regulator's ``BST``/``BOOT`` pin and its switch node. It is the
lowest-false-positive-risk shape in the library — the boot net has degree 2 and
one of its two members is the switch node.

Idiomatic drawing: the cap drawn vertically (or along the pin's outward axis)
*immediately adjacent* to the BST pin, bridging to the switch node — short,
visually obvious, and clearly not part of the output filter::

        BST  o--+
                |
               === C_boot
                |
        SW   o--+---[ L1 ]--- VOUT

Tier-A Primitive. It overrides the cap's position to sit tight against the BST
pin, draws the one-segment BST leg, and claims only the BST net in
``handled_nets`` — **never the switch node** (which also carries the output
inductor and is routed by Layer-1) and **never GND**, which it hands to the
power-symbol router exactly like ``decoupler.py`` (claiming a rail would regress
ERC ``power_pin_not_driven``).

Retired from the lever registry (SR-2842)
---------------------------------------
Until 2026-11-30 the registry offered this at rank 15. No fold accepted it on
any of the 10 carriers and no recorded combo carried it, so no automatic path
builds it now. The template stays and is reachable only by forcing it,
``sch_gd_levers={"bootstrap_cap": True}``.

Anchored on NET NAMES, not pin names
------------------------------------
Unlike the analog motifs, this family cannot key off symbol lib_ids: every
switching-regulator fixture in the corpus carries an EMPTY ``_lib_symbols``, so
``PartSpec.symbol`` is ``None`` and the ``Device:R``/``Device:C`` allow-list
idiom used by ``rc_lowpass``/``t_filter``/etc. never fires. Measured: across
``lmr33630``, ``lt8640``, ``lt8640s``, ``tps61088``, ``tps546c23``, ``tps546c25``,
``tps56a37``, ``tps59124``, ``tps65263``, ``adp5052``, ``tps7h4012`` and
``lt3045``, the ONLY Primitive that fires today is ``decoupler`` (which
classifies by ``role``, not symbol). So parts are classified here by **ref
prefix + net-membership degree** — the ``layer3_judgment/detectors.py`` idiom
(cf. ``_has_fb_divider``) — with the symbol allow-list used only as a
confirmation when a symbol IS present.

Name alphabet (verified against 14 datasheets + the corpus)
-----------------------------------------------------------
Boot side: ``BOOT`` (TPS54360/TPS54331/TPS54620/LMR33630/RT8299A),
``BST`` (LM5145/LM5017/AOZ1284PI/MP2315), ``VBST`` (TPS53355), ``HB`` (LM5116),
``BOOST<n>`` (LTC3892), ``BS`` (AP3502).
Switch side: ``SW``, ``PH``, ``PHASE`` (TPS546C25 — a naive ``PH`` match misses
it), ``LX``, ``LL`` (TPS53355). All five appear in this corpus.

Deliberately NOT gated on capacitance: verified counterexamples span 10 nF
(AP3502), 0.01 µF (LM5017), 47 nF (TPS65263), 0.1 µF, and 1 µF (LM5116 driver).
The LTC389x family specifies CB = 100 x top-FET Ciss with no fixed value.

False-trigger guards
--------------------
  (a) the boot net must carry a **>=3-pin IC** pin — the regulator itself;
  (b) the spanning member must be a **capacitor**, and its far net must be a
      switch-node name. This is what rejects ``mcu_quad_decoupling``'s ``BOOT0``
      net, which is an MCU boot-STRAP net whose second member is a resistor to a
      rail — a real near-miss the naive ``BOOT|BST`` regex fires on;
  (c) exactly ONE spanning cap per boot net (a second cap means something the
      first-order recognizer does not model — bail rather than mis-claim);
  (d) the boot net must not itself be a recognized power rail.

Variants carried as ``meta`` flags rather than rejected: an **external bootstrap
diode** on the boot net (vendors conditionally recommend one — e.g. MPS MP2315
when VOUT is 3.3 V/5 V and the duty cycle exceeds 65%), and a **series boot
resistor** for ringing control. Both mean the boot net's degree exceeds 2, so
degree-2 is the TYPICAL case, not a hard requirement.
"""
from __future__ import annotations

import dataclasses
import re
from typing import Optional

from .._util import is_two_pin, net_ics
from ..ir import LocalLayout, PinRef, WireSeg
from .primitive import Match, Primitive, TemplateContext, register

_GRID_MM = 1.27

# Boot-side and switch-side net-name stems (see module docstring for the
# datasheet provenance of each). ``BS`` is last so ``BST``/``BOOST`` win the
# alternation; the trailing ``\d*`` carries the channel index (BST1, LX1, ...).
_BOOT_STEM = re.compile(r"^(?:BOOT|BST|VBST|BOOST|HB|BS)(\d*)$", re.IGNORECASE)
_SWITCH_STEM = re.compile(r"^(?:SW|PHASE|PH|LX|LL)(\d*)$", re.IGNORECASE)

_C_SYMS = frozenset({"Device:C", "Device:C_Small", "Device:C_Polarized"})
_R_SYMS = frozenset({"Device:R", "Device:R_Small", "Device:R_US"})
_D_SYMS = frozenset({"Device:D", "Device:D_Small", "Device:D_Schottky",
                     "Device:D_Schottky_Small"})


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


def _boot_index(net_name: str) -> Optional[str]:
    m = _BOOT_STEM.match(net_name.strip())
    return m.group(1) if m else None


def _is_switch_net(net_name: str) -> bool:
    return _SWITCH_STEM.match(net_name.strip()) is not None


class BootstrapCapPrimitive:
    """Buck bootstrap cap (BST/BOOT -> switch node) drawn tight against the pin."""

    name = "bootstrap_cap"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        from ...sch.power_symbols import power_symbol_for

        # FORCED-ONLY (see TemplateContext.use_bootstrap_cap and the module
        # docstring): this motif REPOSITIONS a part in an already-solved layout,
        # so it is cascade-prone, and nothing turns it on by default.
        if not getattr(ctx, "use_bootstrap_cap", False):
            return []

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

        def nets_of(ref: str) -> list[str]:
            return [n for n, nodes in net_nodes.items()
                    if any(r == ref for r, _ in nodes)]

        def _classify(ref: str, prefix: str, syms: frozenset) -> bool:
            """Two-pin passive of a given class — delegates to the shared
            classifier (SR-407 reason 2: this used to be a verbatim copy of
            fb_divider's). ``syms`` is retained in the signature so the call
            sites read unchanged; the shared helper owns the symbol sets."""
            return is_two_pin(ref, sym_of.get(ref), pin_count.get(ref, 0), prefix)

        out: list[Match] = []
        claimed: set[str] = set()

        for net in nets:
            bnet = net.name
            idx = _boot_index(bnet)
            if idx is None:
                continue
            # (d) a boot net is a signal node, never a recognized rail.
            if power_symbol_for(bnet):
                continue

            members = net_nodes.get(bnet, [])
            refs = {r for r, _ in members}

            # (a) the regulator itself must be on the boot net.
            ics = net_ics(members, pin_count, parts_by_ref)   # shared (SR-407 step 3)
            if len(ics) != 1:
                continue
            ic_ref = ics[0]
            ic_pad = next((p for r, p in members if r == ic_ref), None)
            if ic_pad is None:
                continue

            # (b) find the capacitor(s) that SPAN boot -> switch node.
            spanning: list[tuple[str, str, str]] = []  # (cref, boot_pad, sw_net)
            for cref in sorted(refs):
                if cref == ic_ref or cref in claimed:
                    continue
                if not _classify(cref, "C", _C_SYMS):
                    continue
                others = [n for n in nets_of(cref) if n != bnet]
                if len(others) != 1 or not _is_switch_net(others[0]):
                    continue
                cpad = next((p for r, p in members if r == cref), None)
                if cpad is None:
                    continue
                spanning.append((cref, cpad, others[0]))

            # (c) exactly one — zero means this is a boot-STRAP net (the
            # mcu_quad_decoupling BOOT0 case), two means an unmodelled shape.
            if len(spanning) != 1:
                continue
            cref, c_boot_pad, sw_net = spanning[0]

            # Variants recorded as flags, never as rejections.
            has_series_r = any(_classify(r, "R", _R_SYMS)
                               for r in refs if r not in (ic_ref, cref))
            has_boot_diode = any(_classify(r, "D", _D_SYMS)
                                 for r in refs if r not in (ic_ref, cref))

            claimed.add(cref)
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(ic_ref, str(ic_pad)),
                member_refs=(cref,),
                meta={
                    "boot_net": bnet,
                    "sw_net": sw_net,
                    "channel": idx,
                    "ic_ref": ic_ref,
                    "ic_pad": str(ic_pad),
                    "c_ref": cref,
                    "c_boot_pad": str(c_boot_pad),
                    "has_series_r": has_series_r,
                    "has_boot_diode": has_boot_diode,
                },
            ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        from ...sch.geometry import pin_outward_unit

        m = match.meta
        cref = m["c_ref"]
        cpart = ctx.part_at.get(cref)
        ic_ref, ic_pad = m["ic_ref"], m["ic_pad"]
        icpart = ctx.part_at.get(ic_ref)
        if cpart is None or icpart is None:
            return LocalLayout()

        # A series boot resistor or an external boot diode puts parts between the
        # pin and the cap that this first-order pose does not model — leave the
        # whole instance to the generic placer rather than draw a wrong wire.
        if m.get("has_series_r") or m.get("has_boot_diode"):
            return LocalLayout()

        node = ctx.pin_world(ic_ref, ic_pad)
        if node is None:
            return LocalLayout()
        try:
            ox, oy = pin_outward_unit(icpart, ic_pad, ctx.catalog)
        except Exception:
            return LocalLayout()
        # Snap the outward direction to the dominant axis.
        if abs(ox) >= abs(oy):
            ux, uy = (1.0 if ox >= 0 else -1.0), 0.0
            rots = (90.0, 270.0)
        else:
            ux, uy = 0.0, (1.0 if oy >= 0 else -1.0)
            rots = (0.0, 180.0)

        nx, ny = _snap(node[0]), _snap(node[1])
        # Tight against the pin: one pin-span out, so the leg reads as a stub and
        # can never be mistaken for part of the output filter.
        a_c = 6.35
        c_cx, c_cy = _snap(nx + ux * a_c), _snap(ny + uy * a_c)

        c_boot_pad = m["c_boot_pad"]
        c_rot, c_boot_w = self._orient(cpart, (c_cx, c_cy), c_boot_pad,
                                       (nx, ny), rots, ctx.catalog)

        boot_net = m["boot_net"]
        wires = [WireSeg(a=(nx, ny), b=(c_boot_w[0], c_boot_w[1]), net=boot_net)]
        return LocalLayout(
            placed_parts={cref: ((c_cx, c_cy), c_rot)},
            wires=wires,
            # Only the boot net. The switch node also carries the output
            # inductor and is Layer-1's to route; GND is the power router's.
            handled_nets=frozenset({boot_net}),
        )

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


_bootstrap_cap: Primitive = register(BootstrapCapPrimitive())
