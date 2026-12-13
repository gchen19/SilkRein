"""tl431_shunt_ref motif — recognize-then-draw (motif-library sprint).

Recognizes a TL431 (or TLV431) programmable shunt voltage reference plus its
setpoint divider: a 3-pin shunt reference whose cathode ``K`` sits on the
regulated/output node, anode ``A`` on GND, and ``REF`` on the midpoint of a
``Vout -> R_top -> REF -> R_bot -> GND`` divider, fed from a supply rail through
a series bias resistor ``Rs`` into the cathode node. The canonical instances are
adjustable-output flybacks, cheap precision rails, and bench supplies (research
note ``design/greenfield/motif_library/research/comparator_reference_bias.md``
§1, ranked #1).

Idiomatic KiCad drawing (the universal TL431 layout, TI fig. + every app note):
cathode **up** to the bias ``Rs`` and the supply rail, anode **down** to GND, the
setpoint divider drawn as a vertical column to the **right** with its midpoint
tapping back into ``REF``::

        +5V (rail glyph, router-owned)
         |
        [Rs]            series bias resistor (rail -> cathode node)
         |
    K +--+----------------+----  VREF (cathode / output node)
      |                  [R1]    upper divider leg
    TL431 REF >----+      |
      |            +------+----  FB  (REF tap = divider midpoint)
    A +--+         |     [R2]    lower divider leg
         |         |      |
        GND       GND    GND    (anode + divider bottom, router-owned)

Tier-A Primitive. It owns a fixed local arrangement of >=4 parts with internal
wiring (cathode node + REF tap), so it re-places ``{TL431, Rs, R1, R2}`` in the
canonical pose and draws the cathode / REF-tap legs as wires. It claims ONLY the
internal SIGNAL nodes (the cathode node + the REF tap) in ``handled_nets`` —
**never GND** (the power-symbol router owns GND, exactly like ``decoupler.py`` /
``rc_lowpass.py``; claiming it regresses ERC ``power_pin_not_driven``).

Recognition is connectivity + role/value heuristics, NOT subgraph isomorphism
(layer2_templates/__init__.py:9). Pins are resolved by **pin NAME / net role**,
never by hardcoded pad numbers (TL431 variants share the K/REF/A naming; the
divider/bias resistor role pads are resolved by which net each pad lands on).

**Discriminator vs the existing ``_has_fb_divider`` lever** (research note §1 +
the brief): a naive divider read could trip on the TL431's REF string (one >=3-pin
part + two series R, one bleeding to a rail). The decisive difference is that
``fb_divider``'s divider top-net is a regulator IC's **own OUTPUT pin**, whereas
the TL431 ref divider's top-net (the cathode/VREF node) is an **undriven node set
BY the TL431** — there is no foreign IC output on it. This primitive therefore
keys on an **identified shunt reference** (lib_id prefix ``Reference_Voltage:TL431``
/ ``TLV431`` or ``tl431``/``tlv431`` value/purpose text); it never fires on a
generic regulator fixture (e.g. ``regulator_with_fb_and_indicator``, whose
"regulator" is a placeholder connector with no TL431 identity), and it claims its
parts so the rank-4 ``pin_anchor_fb`` lever has nothing left to fight over.
"""
from __future__ import annotations

import dataclasses
from typing import Optional

from ..ir import LocalLayout, PinRef, WireSeg
from .primitive import Match, Primitive, TemplateContext, register

_GRID_MM = 1.27

_R_SYMS = frozenset({"Device:R", "Device:R_Small", "Device:R_US"})

# Shunt-reference lib_id prefixes (TL431 / TLV431 are package-suffixed only — there
# is NO bare ``Reference_Voltage:TL431`` symbol, so match a PREFIX, never an exact id).
_REF_LIB_PREFIXES = ("Reference_Voltage:TL431", "Reference_Voltage:TLV431")
_REF_VALUE_TOKENS = ("tl431", "tlv431")

# Divider column offset (cathode body -> divider column), in mm. Kept > the
# rail-merge threshold (_RAIL_MERGE_MM = 18mm) so the anode's GND pin and the
# lower-leg resistor's GND pin are spaced far enough that the GND rail router gives
# each its own glyph instead of merging them into a bus that crosses a stub.
_DIV_OFFSET_MM = 20.32


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


def _is_gnd(net_name: str, power_symbol_for) -> bool:
    return (net_name.strip().upper() == "GND"
            or power_symbol_for(net_name) == "power:GND")


def _is_power(net_name: str, power_symbol_for) -> bool:
    return power_symbol_for(net_name) is not None


class Tl431ShuntRefPrimitive:
    """TL431/TLV431 shunt voltage reference + setpoint divider, drawn cathode-up."""

    name = "tl431_shunt_ref"

    def _is_ref_part(self, ref: str, ctx: TemplateContext) -> bool:
        lib = (ctx.symbol_of(ref) or "")
        if any(lib.startswith(p) for p in _REF_LIB_PREFIXES):
            return True
        p = ctx.part_at.get(ref)
        text = " ".join(str(getattr(p, a, "") or "") for a in ("value", "purpose")).lower()
        return any(tok in text for tok in _REF_VALUE_TOKENS)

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

        def is_r(ref: str) -> bool:
            return sym_of.get(ref, "") in _R_SYMS and pin_count.get(ref, 0) == 2

        def nets_of(ref: str) -> list[str]:
            return [n for n, nodes in net_nodes.items()
                    if any(r == ref for r, _ in nodes)]

        def pad_on(ref: str, net: str) -> Optional[str]:
            return next((pad for r, pad in net_nodes[net] if r == ref), None)

        out: list[Match] = []
        claimed: set[str] = set()

        for uref in sorted(parts_by_ref):
            if uref in claimed or not self._is_ref_part(uref, ctx):
                continue
            unets = nets_of(uref)
            if len(unets) != 3:
                continue  # TL431 is a 3-pin K/REF/A part

            # ``{pad: net}`` for this part, and the pad's symbol pin NAME.
            net_of_pad: dict[str, str] = {}
            for n in unets:
                for r, pad in net_nodes[n]:
                    if r == uref:
                        net_of_pad[pad] = n
            if len(net_of_pad) != 3:
                continue

            # Resolve K / REF / A by pin NAME (the shunt-ref electrical role),
            # never by pad number. Fall back to topology (anode = the GND pin)
            # when names don't resolve (placeholder-symbol safety net).
            lib = sym_of.get(uref, "")
            name_of: dict[str, str] = {}
            for pad in net_of_pad:
                try:
                    name_of[pad] = (ctx.catalog.pin_name(lib, pad) or "").strip().upper()
                except Exception:
                    name_of[pad] = ""

            def pad_named(*names) -> Optional[str]:
                for pad, nm in name_of.items():
                    if nm in names:
                        return pad
                return None

            k_pad = pad_named("K", "C", "CATHODE")
            ref_pad = pad_named("REF", "R")
            a_pad = pad_named("A", "ANODE")

            # Topology fallback: anode is the pin on GND; of the remaining two, the
            # REF pin is the one whose net carries the lower divider leg to GND, and
            # the cathode is the one fed by the rail bias resistor.
            if a_pad is None:
                a_pad = next((pad for pad, n in net_of_pad.items()
                              if _is_gnd(n, power_symbol_for)), None)
            if a_pad is None:
                continue
            gnd_net = net_of_pad.get(a_pad)
            if gnd_net is None or not _is_gnd(gnd_net, power_symbol_for):
                continue
            others = [pad for pad in net_of_pad if pad != a_pad]
            if len(others) != 2:
                continue
            if k_pad is None or ref_pad is None or k_pad == ref_pad \
                    or k_pad not in others or ref_pad not in others:
                # Reassign from topology below once nets are classified.
                k_pad = ref_pad = None

            # Identify the two non-GND nets and classify them by their resistor roles.
            cand_nets = [net_of_pad[p] for p in others]
            if len(set(cand_nets)) != 2:
                continue

            def classify(net_a: str, net_b: str):
                """Return (vref_net, fb_net, Rs, R1, R2) or None.

                vref_net (cathode/output): carries a bias R to a NON-GND rail + the
                upper divider R shared with fb_net. fb_net (REF tap): carries that
                shared upper R + a lower divider R whose far net is GND."""
                a_rs = a_top = None
                for r, _pad in net_nodes[net_a]:
                    if r == uref or not is_r(r):
                        continue
                    far = next((n for n in nets_of(r) if n != net_a), None)
                    if far is None:
                        continue
                    if far == net_b:
                        a_top = r            # upper divider leg (net_a <-> net_b)
                    elif _is_power(far, power_symbol_for) and not _is_gnd(far, power_symbol_for):
                        a_rs = r             # bias resistor to a supply rail
                b_low = None
                for r, _pad in net_nodes[net_b]:
                    if r == uref or not is_r(r) or r == a_top:
                        continue
                    far = next((n for n in nets_of(r) if n != net_b), None)
                    if far is not None and _is_gnd(far, power_symbol_for):
                        b_low = r            # lower divider leg (net_b <-> GND)
                if a_rs and a_top and b_low and a_top != b_low:
                    return (net_a, net_b, a_rs, a_top, b_low)
                return None

            res = classify(cand_nets[0], cand_nets[1]) or classify(cand_nets[1], cand_nets[0])
            if res is None:
                continue
            vref_net, fb_net, rs_ref, r1_ref, r2_ref = res
            if any(x in claimed for x in (rs_ref, r1_ref, r2_ref)):
                continue

            # Re-resolve K/REF pads from the classified nets (net role is authoritative).
            k_pad = pad_on(uref, vref_net)
            ref_pad = pad_on(uref, fb_net)
            if k_pad is None or ref_pad is None:
                continue

            rs_vref_pad = pad_on(rs_ref, vref_net)
            rs_rail_net = next((n for n in nets_of(rs_ref) if n != vref_net), None)
            r1_vref_pad = pad_on(r1_ref, vref_net)
            r1_fb_pad = pad_on(r1_ref, fb_net)
            r2_fb_pad = pad_on(r2_ref, fb_net)
            r2_gnd_net = next((n for n in nets_of(r2_ref) if n != fb_net), None)
            if None in (rs_vref_pad, r1_vref_pad, r1_fb_pad, r2_fb_pad,
                        rs_rail_net, r2_gnd_net):
                continue

            claimed.update({uref, rs_ref, r1_ref, r2_ref})
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(uref, k_pad),
                member_refs=(uref, rs_ref, r1_ref, r2_ref),
                meta={
                    "u_ref": uref, "k_pad": k_pad, "ref_pad": ref_pad, "a_pad": a_pad,
                    "rs_ref": rs_ref, "rs_vref_pad": rs_vref_pad,
                    "r1_ref": r1_ref, "r1_vref_pad": r1_vref_pad, "r1_fb_pad": r1_fb_pad,
                    "r2_ref": r2_ref, "r2_fb_pad": r2_fb_pad,
                    "vref_net": vref_net, "fb_net": fb_net,
                    "rail_net": rs_rail_net, "gnd_net": gnd_net,
                },
            ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        from ...sch.geometry import pin_world_position

        m = match.meta
        uref = m["u_ref"]
        upart = ctx.part_at.get(uref)
        rs = ctx.part_at.get(m["rs_ref"])
        r1 = ctx.part_at.get(m["r1_ref"])
        r2 = ctx.part_at.get(m["r2_ref"])
        if None in (upart, rs, r1, r2):
            return LocalLayout()

        # Anchor on the TL431's current placed center so the block stays wherever
        # the cluster placer put it.
        X, Y = _snap(upart.at_mm[0]), _snap(upart.at_mm[1])

        # Pose the TL431 cathode-up: K up (toward Rs/rail), A down (toward GND),
        # REF to the right (toward the divider). rot=90 + mirror x is the canonical
        # cathode-up pose (verified against pin_world for this symbol family).
        u_rot, u_mir = self._cathode_up_pose(upart, (X, Y), m["k_pad"], m["a_pad"],
                                             m["ref_pad"], ctx.catalog)
        placed_u = dataclasses.replace(upart, at_mm=(X, Y), rotation_deg=u_rot, mirror=u_mir)
        k_w = pin_world_position(placed_u, m["k_pad"], ctx.catalog)
        ref_w = pin_world_position(placed_u, m["ref_pad"], ctx.catalog)

        bus_y = _snap(Y - 10.16)          # VREF horizontal bus (= Rs bottom = R1 top)
        div_x = _snap(X + _DIV_OFFSET_MM)  # divider column x

        # Bias Rs: vertical above the cathode, its VREF pad facing DOWN to the bus,
        # its rail pad up (router drops the +5V glyph there).
        rs_cx, rs_cy = X, _snap(bus_y - 3.81)
        rs_rot, rs_pads = self._place_vertical(rs, (rs_cx, rs_cy), m["rs_vref_pad"],
                                               (X, bus_y), ctx.catalog)
        rs_vref_w = rs_pads[m["rs_vref_pad"]]

        # Upper divider leg R1: vertical, VREF pad UP (to the bus), FB pad DOWN.
        r1_cx, r1_cy = div_x, _snap(Y - 6.35)
        r1_rot, r1_pads = self._place_vertical(r1, (r1_cx, r1_cy), m["r1_vref_pad"],
                                               (div_x, bus_y), ctx.catalog)
        r1_vref_w = r1_pads[m["r1_vref_pad"]]
        r1_fb_w = r1_pads[m["r1_fb_pad"]]

        # Lower divider leg R2: vertical, FB pad UP (to the tap), GND pad DOWN.
        r2_cx, r2_cy = div_x, _snap(Y + 6.35)
        r2_rot, r2_pads = self._place_vertical(r2, (r2_cx, r2_cy), m["r2_fb_pad"],
                                               (div_x, _snap(Y + 2.54)), ctx.catalog)
        r2_fb_w = r2_pads[m["r2_fb_pad"]]

        jf = (div_x, _snap(Y))            # REF-tap junction (level with REF pin)

        vref_net, fb_net = m["vref_net"], m["fb_net"]
        wires = [
            # VREF cathode node: K up to the bus, bus across to the divider top.
            WireSeg(a=(k_w[0], k_w[1]), b=(k_w[0], bus_y), net=vref_net),
            WireSeg(a=(rs_vref_w[0], bus_y), b=(r1_vref_w[0], bus_y), net=vref_net),
            # FB REF-tap: divider midpoint legs + the REF stub, meeting at jf.
            WireSeg(a=(r1_fb_w[0], r1_fb_w[1]), b=jf, net=fb_net),
            WireSeg(a=(r2_fb_w[0], r2_fb_w[1]), b=jf, net=fb_net),
            WireSeg(a=(ref_w[0], ref_w[1]), b=jf, net=fb_net),
        ]
        return LocalLayout(
            placed_parts={
                uref: ((X, Y), u_rot),
                m["rs_ref"]: ((rs_cx, rs_cy), rs_rot),
                m["r1_ref"]: ((r1_cx, r1_cy), r1_rot),
                m["r2_ref"]: ((r2_cx, r2_cy), r2_rot),
            },
            wires=wires,
            placed_mirror=({uref: u_mir} if u_mir else {}),
            handled_nets=frozenset({vref_net, fb_net}),
        )

    @staticmethod
    def _cathode_up_pose(part, center, k_pad, a_pad, ref_pad, catalog):
        """Choose (rotation, mirror) putting K above center, A below, REF to the
        right — the universal cathode-up TL431 drawing. Resolves by querying pin
        world positions (role, not pad number)."""
        from ...sch.geometry import pin_world_position
        cx, cy = center
        best = None
        for rot in (0.0, 90.0, 180.0, 270.0):
            for mir in (None, "x", "y"):
                trial = dataclasses.replace(part, at_mm=center, rotation_deg=rot, mirror=mir)
                try:
                    k = pin_world_position(trial, k_pad, catalog)
                    a = pin_world_position(trial, a_pad, catalog)
                    r = pin_world_position(trial, ref_pad, catalog)
                except Exception:
                    continue
                # K strictly up, A strictly down (both ~vertical), REF to the right.
                score = (k[1] - cy) - (a[1] - cy) - (r[0] - cx) \
                    + abs(k[0] - cx) + abs(a[0] - cx)
                ok = (k[1] < cy and a[1] > cy and r[0] > cx)
                key = (0 if ok else 1, score)
                if best is None or key < best[0]:
                    best = (key, rot, mir)
        if best is None:
            return 90.0, "x"
        return best[1], best[2]

    @staticmethod
    def _place_vertical(part, center, role_pad, target, catalog):
        """Place ``part`` vertically (rotation 0/180) so ``role_pad`` lands nearest
        ``target``. Returns (rotation, {pad: world}). Orientation, not pad number,
        carries the intent (pins resolved by role)."""
        from ...sch.geometry import pin_world_position
        best = None
        for rot in (0.0, 180.0):
            trial = dataclasses.replace(part, at_mm=center, rotation_deg=rot)
            try:
                pads = {pad: pin_world_position(trial, pad, catalog)
                        for pad in catalog.pin_numbers(trial.symbol)}
            except Exception:
                continue
            pw = pads.get(role_pad)
            if pw is None:
                continue
            d = (pw[0] - target[0]) ** 2 + (pw[1] - target[1]) ** 2
            if best is None or d < best[0]:
                best = (d, rot, pads)
        if best is None:
            return 0.0, {}
        return best[1], best[2]


_tl431_shunt_ref: Primitive = register(Tl431ShuntRefPrimitive())
