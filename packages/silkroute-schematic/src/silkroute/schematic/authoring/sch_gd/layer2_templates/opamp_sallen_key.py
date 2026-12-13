"""opamp_sallen_key motif — recognize-then-draw (motif-library sprint).

Sallen-Key 2nd-order **unity-gain low-pass** active filter (research note
``design/greenfield/motif_library/research/opamp_circuits.md`` Rank 8 — the
hardest op-amp recognizer in the family). A single op-amp wired as a unity
buffer (OUT shorted to −IN) whose NON-inverting input is driven by a 2R/2C
ladder:

  * ``R1`` carries the signal ``V_IN`` into an internal node ``MID``;
  * ``R2`` continues from ``MID`` into ``+IN``;
  * ``C2`` shunts the ``+IN`` node to GND (the second filter cap);
  * ``C1`` **bootstraps** ``MID`` back to ``OUT`` (the positive feedback that
    makes the section 2nd-order — the Sallen-Key signature).

The op-amp is a unity follower: ``net(OUT) == net(−IN)``.

Discrimination (the recognizer is STRICT so it never steals an adjacent motif):
  * vs ``opamp_buffer`` — a bare follower's OUT≡−IN net carries NO other part.
    Here ``C1`` sits on the OUT net (the bootstrap), so opamp_buffer's
    "no-other-part" guard already makes it yield; we additionally require the
    full 2R/2C ladder before firing.
  * vs ``opamp_inverting`` / ``opamp_noninverting`` — both require OUT≠−IN (a
    passive in the feedback slot). The unity short OUT≡−IN excludes them.
  * vs ``rc_lowpass`` — the R2/C2 pair on +IN looks like a standalone series-R +
    shunt-C filter, and ``apply_templates`` has no cross-primitive arbitration
    (every registered primitive runs). rc_lowpass's op-amp-BOOTSTRAP guard (its
    false-trigger guard (e), #111a) declines that match — the far-node C1
    returning to the op-amp OUT is the discriminating signature — so THIS motif
    places R2/C2, wires the +IN node (rc_lowpass's exact junction geometry), and
    OWNS the +IN net. The two primitives are registration-order-independent;
    the old registered-after / defer-to-rc_lowpass workaround is gone.

Idiomatic drawing (NO vertical mirror — KiCad draws +IN-up / −IN-down by default,
and mirroring would flip the shared V± supply unit so the decoupler mis-snaps the
bypass caps, exactly as opamp_buffer/opamp_noninverting document):
  * R1 → R2 run left→right along the +IN (upper) row into +IN;
  * C2 drops from the +IN node DOWN to a GND glyph (left of the −IN column);
  * C1 bridges MID UP-and-OVER the top of the body to OUT (the bootstrap wire);
  * the OUT≡−IN unity short is a ⊔ of wire routed UNDER the body up the −IN
    column (the proven opamp_buffer pattern).

The motif OWNS the internal nets it draws — ``OUT`` (the short + the bootstrap
return), ``MID`` (R1/R2/C1 junction), the ``+IN`` node, and the input net — in
``handled_nets`` so Layer 1 never label-routes them (the repo's W1 wire-vs-label
fix). GND and the V± rails are LEFT to the power-symbol router (never claimed).

Supply handling is RAIL-AWARE (user-mandated). V+ always gets a PWR_FLAG. V− gets
one ONLY when it is a dedicated negative rail; when V− is tied to GND (single-rail
supply) the V− pin is left to the power-symbol router as plain GND.

Pin ROLES are resolved from the catalog's ``pin_name``/``pin_type`` and from net
membership — NEVER from hardcoded pad numbers (they differ per package).
"""
from __future__ import annotations

import dataclasses
from typing import Optional

from ...sch.geometry import body_world_bbox, pin_outward_unit, pin_world_position
from .._util import _lib_id
from ..ir import LocalLayout, PinRef, PowerSym, WireSeg
from .opamp_buffer import _gate_roles, _supply_pads
from .opamp_inverting import _is_ground
from .primitive import Match, Primitive, TemplateContext, register

_GRID = 1.27
_R_SYMS = frozenset({"Device:R", "Device:R_Small", "Device:R_US"})
_C_SYMS = frozenset({"Device:C", "Device:C_Small", "Device:C_Polarized"})


def _snap(v: float) -> float:
    return round(v / _GRID) * _GRID


def _is_r(part) -> bool:
    return _lib_id(part) in _R_SYMS


def _is_c(part) -> bool:
    return _lib_id(part) in _C_SYMS


class OpampSallenKeyPrimitive:
    """Unity-gain Sallen-Key low-pass: 2R/2C ladder on +IN, C1 bootstrap to OUT."""

    name = "opamp_sallen_key"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        circuit = ctx.circuit
        nets = list(getattr(circuit, "nets", []) or [])
        if not nets:
            return []
        net_of: dict[tuple[str, str], str] = {}
        nodes_of: dict[str, list[tuple[str, str]]] = {}
        for net in nets:
            nodes_of[net.name] = [(r, str(p)) for (r, p) in net.nodes]
            for (r, p) in net.nodes:
                net_of[(r, str(p))] = net.name

        def pad_on(ref: str, net: str) -> Optional[str]:
            for (r, p) in nodes_of.get(net, []):
                if r == ref:
                    return p
            return None

        def far_net(ref: str, near: str) -> Optional[str]:
            """The OTHER net of a 2-pin part ``ref`` (given its near-side net)."""
            seen = [nm for nm, mem in nodes_of.items()
                    if nm != near and any(r == ref for (r, _p) in mem)]
            return seen[0] if len(seen) == 1 else None

        out: list[Match] = []
        for ref, part in ctx.part_at.items():
            lib_id = _lib_id(part)
            unit = int(getattr(part, "unit", 1) or 1)
            roles = _gate_roles(ctx.catalog, lib_id, unit)
            if not all(k in roles for k in ("in-", "in+", "out")):
                continue  # not an op-amp gate
            out_pad, inn_pad, inp_pad = roles["out"], roles["in-"], roles["in+"]
            out_net = net_of.get((ref, out_pad))
            inn_net = net_of.get((ref, inn_pad))
            inp_net = net_of.get((ref, inp_pad))
            if out_net is None or inp_net is None or inn_net is None:
                continue
            # UNITY short: OUT and −IN on the SAME net (the buffer-like follower).
            if out_net != inn_net:
                continue

            # --- +IN node carries EXACTLY one R (R2) + one C (C2), nothing else. --
            inp_members = [(r, p) for (r, p) in nodes_of.get(inp_net, []) if r != ref]
            if len(inp_members) != 2:
                continue
            r2_ref = c2_ref = None
            for (r, _p) in inp_members:
                rp = ctx.part_at.get(r)
                if rp is None:
                    r2_ref = c2_ref = None
                    break
                if _is_r(rp) and r2_ref is None:
                    r2_ref = r
                elif _is_c(rp) and c2_ref is None:
                    c2_ref = r
            if not (r2_ref and c2_ref):
                continue
            # C2 shunts +IN to GROUND (the second filter cap, not a bias node).
            c2_gnd_net = far_net(c2_ref, inp_net)
            if c2_gnd_net is None or not _is_ground(c2_gnd_net):
                continue
            # R2 continues to the internal MID node (non-ground, distinct).
            mid_net = far_net(r2_ref, inp_net)
            if mid_net is None or mid_net in (out_net, inp_net) or _is_ground(mid_net):
                continue

            # --- MID node carries EXACTLY R1 (→ signal) + C1 (→ OUT), nothing else.
            mid_members = [(r, p) for (r, p) in nodes_of.get(mid_net, []) if r != r2_ref]
            if len(mid_members) != 2:
                continue
            r1_ref = c1_ref = None
            for (r, _p) in mid_members:
                rp = ctx.part_at.get(r)
                if rp is None:
                    r1_ref = c1_ref = None
                    break
                if _is_r(rp) and r1_ref is None:
                    r1_ref = r
                elif _is_c(rp) and c1_ref is None:
                    c1_ref = r
            if not (r1_ref and c1_ref):
                continue
            # C1 BOOTSTRAP: its far pad lands on the OUT net (the Sallen-Key signature).
            if far_net(c1_ref, mid_net) != out_net:
                continue
            # R1 carries the input signal (non-ground, non-internal).
            in_net = far_net(r1_ref, mid_net)
            if in_net is None or in_net in (out_net, inp_net, mid_net) or _is_ground(in_net):
                continue

            # Distinct passives, all 2-pin (a shared ref would be a malformed spec).
            if len({r1_ref, r2_ref, c1_ref, c2_ref}) != 4:
                continue

            supply = _supply_pads(ctx.catalog, lib_id)
            vpos_pad, vneg_pad = supply.get("vpos"), supply.get("vneg")
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(ref, out_pad),
                member_refs=(ref, r1_ref, r2_ref, c1_ref, c2_ref),
                meta={
                    "out_pad": out_pad, "inn_pad": inn_pad, "inp_pad": inp_pad,
                    "out_net": out_net, "inp_net": inp_net, "mid_net": mid_net,
                    "in_net": in_net,
                    "r1_ref": r1_ref, "r1_mid_pad": pad_on(r1_ref, mid_net),
                    "r1_in_pad": pad_on(r1_ref, in_net),
                    "r2_ref": r2_ref, "r2_mid_pad": pad_on(r2_ref, mid_net),
                    "r2_inp_pad": pad_on(r2_ref, inp_net),
                    "c1_ref": c1_ref, "c1_mid_pad": pad_on(c1_ref, mid_net),
                    "c1_out_pad": pad_on(c1_ref, out_net),
                    "c2_ref": c2_ref, "c2_inp_pad": pad_on(c2_ref, inp_net),
                    "c2_gnd_pad": pad_on(c2_ref, c2_gnd_net),
                    "vpos_pad": vpos_pad, "vneg_pad": vneg_pad,
                    "vpos_net": net_of.get((ref, vpos_pad or ""), None),
                    "vneg_net": net_of.get((ref, vneg_pad or ""), None),
                },
            ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        ref = match.member_refs[0]
        gate = ctx.part_at.get(ref)
        m = match.meta
        r1 = ctx.part_at.get(m["r1_ref"])
        r2 = ctx.part_at.get(m["r2_ref"])
        c1 = ctx.part_at.get(m["c1_ref"])
        c2 = ctx.part_at.get(m["c2_ref"])
        if None in (gate, r1, r2, c1, c2):
            return LocalLayout()
        catalog = ctx.catalog
        lib_id = _lib_id(gate)

        def pw(pad: str) -> Optional[tuple[float, float]]:
            try:
                return pin_world_position(gate, pad, catalog)
            except Exception:
                return None

        out_xy = pw(m["out_pad"])
        inp_xy = pw(m["inp_pad"])
        inn_xy = pw(m["inn_pad"])
        if out_xy is None or inp_xy is None or inn_xy is None:
            return LocalLayout()
        try:
            bx0, by0, bx1, by1 = body_world_bbox(gate, lib_id, catalog)
        except Exception:
            ax, ay = gate.at_mm
            bx0, by0, bx1, by1 = ax - 5.08, ay - 5.08, ax + 5.08, ay + 5.08

        ox, oy = out_xy
        px, py = inp_xy          # +IN tip (upper-left, default orientation)
        ix, iy = inn_xy          # −IN tip (lower-left)
        out_net, mid_net = m["out_net"], m["mid_net"]

        # This motif OWNS the +IN R2/C2 sub-network (rc_lowpass's bootstrap
        # guard (e) declines it — #111a). The junction/R2/C2 geometry below is
        # rc_lowpass's exact canonical drawing (J at 15.24 mm out of +IN, R2
        # centered at 25.4 mm, C2 pulled up tight so its +IN pad lands on the
        # junction row), so the emitted frame is canon-identical to what the
        # old defer-to-rc_lowpass split produced.
        try:
            ow_inp = pin_outward_unit(gate, m["inp_pad"], catalog)
        except Exception:
            ow_inp = (-1.0, 0.0)
        xdir = -1.0 if ow_inp[0] < 0 else 1.0   # +IN points outward horizontally
        nx, ny = _snap(px), _snap(py)

        placed: dict[str, tuple[tuple[float, float], float]] = {
            ref: (gate.at_mm, gate.rotation_deg)
        }
        wires: list[WireSeg] = []

        # --- R2 (rc_lowpass's canonical geometry): R center one 25.4mm step out.
        r2_cx, r2_cy = _snap(nx + xdir * 25.4), ny
        r2_rot, r2_inp_w = self._orient(
            r2, (r2_cx, r2_cy), m["r2_inp_pad"], (nx, ny), (90.0, 270.0), catalog)
        r2_mid_w = self._pin_at(r2, (r2_cx, r2_cy), r2_rot, m["r2_mid_pad"], catalog)
        midx = r2_mid_w[0]                       # MID node x (R2's far pad)
        placed[m["r2_ref"]] = ((r2_cx, r2_cy), r2_rot)

        # --- +IN network: junction J 15.24mm out of the +IN pin; C2 pulled up
        # tight so its +IN pad lands ON the junction row (the zero-stub tap —
        # its J→pad wire is zero-length and drops out of the emit, exactly as
        # rc_lowpass's drawing did). C2's GND pad is LEFT to the power router.
        inp_net = m["inp_net"]
        jx = _snap(nx + xdir * 15.24)
        c2_cx, c2_cy = jx, _snap(ny + 3.81)
        c2_rot, c2_inp_w = self._orient(
            c2, (c2_cx, c2_cy), m["c2_inp_pad"], (jx, ny), (0.0, 180.0), catalog)
        placed[m["c2_ref"]] = ((c2_cx, c2_cy), c2_rot)
        wires.append(WireSeg(a=(r2_inp_w[0], r2_inp_w[1]), b=(jx, ny), net=inp_net))
        wires.append(WireSeg(a=(jx, ny), b=(nx, ny), net=inp_net))
        wires.append(WireSeg(a=(jx, ny), b=(c2_inp_w[0], c2_inp_w[1]), net=inp_net))

        # --- R1: horizontal on the +IN row, one R-step beyond R2's MID pad. -----
        r1_cx = _snap(midx + xdir * 7.62)
        r1_rot, r1_mid_w = self._orient(
            r1, (r1_cx, r2_cy), m["r1_mid_pad"], (midx, r2_cy), (90.0, 270.0), catalog)
        r1_in_w = self._pin_at(r1, (r1_cx, r2_cy), r1_rot, m["r1_in_pad"], catalog)
        placed[m["r1_ref"]] = ((r1_cx, r2_cy), r1_rot)
        # MID wire: R1's MID pad across to R2's MID pad.
        wires.append(WireSeg(a=(r1_mid_w[0], r2_cy), b=(midx, r2_cy), net=mid_net))

        # The whole OUT net (the unity short OUT≡−IN AND C1's bootstrap return)
        # rides a single DEEP rail below the body. Routing it deep — below every
        # ground glyph in the lower region (rc_lowpass drops C2 ~24mm down with its
        # GND glyph deeper still; the decoupler hangs Cvn + GND under the body) — is
        # what keeps the crossing-aware reroute from pulling an OUT leg sideways
        # into rc_lowpass's C2-drop column (the inter-net overlap we are avoiding).
        # The rail crosses rc's junction column jx=nx−15.24 and the V± column ONLY
        # at that deep y, where nothing else lives.
        try:
            tips = [pw(p) for p in catalog.pin_numbers(gate.symbol)]
            lowest = max(t[1] for t in tips if t is not None)
        except Exception:
            lowest = by1
        c_drop = max(21.59, (lowest + 7.62) - ny)        # rc_lowpass's C2 depth
        rail_y = _snap(ny + c_drop + 15.24)              # below C2 + its GND glyph

        # --- C1: bootstrap. Placed BELOW the MID row, OUT pad facing DOWN so its
        # return drops straight to the deep rail on the MID column (LEFT of jx).
        c1_x = _snap(midx)                      # MID column (R2's far pad)
        c1_cy = _snap(ny + 7.62)                # one R-span below the +IN row
        c1_rot, c1_mid_w = self._orient(
            c1, (c1_x, c1_cy), m["c1_mid_pad"], (c1_x, ny), (0.0, 180.0), catalog)
        c1_out_w = self._pin_at(c1, (c1_x, c1_cy), c1_rot, m["c1_out_pad"], catalog)
        placed[m["c1_ref"]] = ((c1_x, c1_cy), c1_rot)
        # MID: R2's MID pad down into C1's (upper) MID pad.
        wires.append(WireSeg(a=(c1_x, r2_cy), b=(c1_mid_w[0], c1_mid_w[1]), net=mid_net))

        # --- OUT deep rail: OUT pin, −IN and C1's OUT pad all drop to rail_y. ----
        wires.append(WireSeg(a=(ox, oy), b=(ox, rail_y), net=out_net))          # OUT
        wires.append(WireSeg(a=(ix, iy), b=(ix, rail_y), net=out_net))          # −IN
        wires.append(WireSeg(a=(c1_out_w[0], c1_out_w[1]), b=(c1_x, rail_y), net=out_net))
        left_x = min(ox, ix, c1_x)
        right_x = max(ox, ix, c1_x)
        wires.append(WireSeg(a=(left_x, rail_y), b=(right_x, rail_y), net=out_net))

        # --- PWR_FLAGs: V+ always; V− only when it's a dedicated negative rail. --
        # SINGLE-RAIL (V− tied to GND): leave V− to the power-symbol router as plain
        # GND — never PWR_FLAG it. DUAL-RAIL: flag V− too.
        try:
            catalog.ensure("power:PWR_FLAG")
        except Exception:
            pass
        power_symbols: list[PowerSym] = []
        for pad_key, net_key in (("vpos_pad", "vpos_net"), ("vneg_pad", "vneg_net")):
            pad = m.get(pad_key)
            net = m.get(net_key)
            if not pad or not net:
                continue
            if net_key == "vneg_net" and _is_ground(net):
                continue   # single-rail: V− is GND → router owns it
            tip = pw(pad)
            if tip is None:
                continue
            try:
                ow = pin_outward_unit(gate, pad, catalog)
            except Exception:
                ow = (0.0, 1.0)
            power_symbols.append(PowerSym(at=tip, net=net, outward=ow,
                                          lib="power:PWR_FLAG"))
        # V_IN external signal input flag (no on-sheet driver), at R1's signal pad.
        in_net = m.get("in_net")
        if in_net:
            power_symbols.append(PowerSym(at=(r1_in_w[0], r1_in_w[1]), net=in_net,
                                          outward=(-1.0, 0.0), lib="power:PWR_FLAG"))

        # Own OUT (the unity short + bootstrap return), MID (R1/R2/C1 junction),
        # the +IN node (R2/C2 placed + wired above — rc_lowpass declines it via
        # its bootstrap guard (e)) and the input net. GND is never claimed.
        handled = {out_net, mid_net, inp_net}
        if in_net:
            handled.add(in_net)
        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            power_symbols=power_symbols,
            handled_nets=frozenset(handled),
        )

    @staticmethod
    def _pin_at(part, center, rot, pad, catalog) -> tuple[float, float]:
        trial = dataclasses.replace(part, at_mm=(center[0], center[1]),
                                    rotation_deg=rot)
        try:
            p = pin_world_position(trial, pad, catalog)
            return (p[0], p[1])
        except Exception:
            return center

    @staticmethod
    def _orient(part, center, role_pad, target, rotations, catalog):
        """Place ``part`` at ``center`` with whichever rotation in ``rotations``
        puts ``role_pad`` nearest ``target``. Intent carried by orientation, not
        pad number (the rc_lowpass / opamp_noninverting pattern)."""
        best = None
        for rot in rotations:
            trial = dataclasses.replace(part, at_mm=(center[0], center[1]),
                                        rotation_deg=rot)
            try:
                p = pin_world_position(trial, role_pad, catalog)
            except Exception:
                continue
            d = (p[0] - target[0]) ** 2 + (p[1] - target[1]) ** 2
            if best is None or d < best[0]:
                best = (d, rot, (p[0], p[1]))
        if best is None:
            return rotations[0], center
        return best[1], best[2]


_opamp_sallen_key: Primitive = register(OpampSallenKeyPrimitive())
