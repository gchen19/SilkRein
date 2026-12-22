"""hysteresis_comparator motif — recognize-then-draw (motif-library sprint).

Comparator with positive feedback = a Schmitt trigger (research note
``design/greenfield/motif_library/research/comparator_reference_bias.md`` motif
#2). A comparator gate (a multi-unit ``Comparator:*`` such as ``LM393`` — gate
unit ``{OUT, −IN, +IN}`` + a shared V± supply unit) wired in the *inverting*
hysteresis configuration: the sensed signal enters ``−IN``, the ``+IN`` is a
threshold node fed by an input/reference divider (``R1`` from a supply rail,
``R2`` to GND) AND a positive-feedback resistor ``Rf`` from ``OUT`` back to
``+IN``. That ``OUT → +IN`` bridge — feedback to the NON-inverting input, **not**
``−IN`` like an op-amp gain stage — is the hysteresis signature and the load-
bearing discriminator from every op-amp motif (whose feedback lands on ``−IN`` or
shorts ``OUT≡−IN``). The open-drain (``open_collector``) output usually carries a
mandatory pull-up ``Rpu`` from ``OUT`` to a supply rail; it is claimed when
present.

Idiomatic drawing: KiCad draws the gate ``+IN``-up / ``−IN``-down by default, so
NO mirror is needed — the divider hangs as a vertical column to the LEFT of the
upper ``+IN`` pin (R1 up to VCC, R2 down to GND, tap stubbed into ``+IN``), the
sensed signal flags off ``−IN`` to the left, the pull-up ``Rpu`` stands vertically
above/right of ``OUT`` to VCC, and the ``Rf`` hysteresis feedback is a drawn ⊔
routed UNDER the body from ``OUT`` back up the far-left column to the ``+IN``
threshold node. The internal ``OUT`` + ``+IN`` (threshold) nets are claimed in
``handled_nets`` so Layer 1 never label-routes them (the repo's W1 wire-vs-label
fix); the sensed-signal net is also claimed (its driver is the flag this motif
stubs out). GND and the V+/VCC rails are LEFT to the power-symbol router — never
claimed — so ``power_pin_not_driven`` stays the router's job.

Pin ROLES are resolved from the catalog's ``pin_name`` / ``pin_type`` — NEVER
hardcoded pad numbers (they differ per package: LM393 OUT=1, LM311 OUT=7, LM339
OUT=2/1/13/14). The comparator output carries the KiCad electrical type
``open_collector`` (not ``output``), so this motif uses a comparator-aware role
resolver rather than reusing ``opamp_buffer._opamp_role``.
"""
from __future__ import annotations

import dataclasses
from typing import Optional

from ...sch.geometry import body_world_bbox, pin_outward_unit, pin_world_position
from .._util import _lib_id
from ..ir import LocalLayout, PinRef, PowerSym, WireSeg
from .primitive import Match, Primitive, TemplateContext, register

_GRID = 1.27
_R_SYMS = frozenset({"Device:R", "Device:R_Small", "Device:R_US"})
_GND_NAMES = {"GND", "GNDA", "AGND", "DGND", "GNDD", "GNDPWR", "GNDREF", "VSS",
              "VSSA", "0", "EARTH"}


def _snap(v: float) -> float:
    return round(v / _GRID) * _GRID


def _is_gnd(name: Optional[str]) -> bool:
    if not name:
        return False
    u = name.strip().upper()
    return u in _GND_NAMES or u.startswith("GND")


def _cmp_role(catalog, lib_id: str, pad: str) -> Optional[str]:
    """Resolve a comparator pin's role from name+type — ``in-``/``in+``/``out``/
    ``vpos``/``vneg``/``nc`` or ``None``. Identical to the op-amp resolver EXCEPT
    a comparator OUTPUT carries type ``open_collector`` (open-drain), not
    ``output`` — so accept the open-collector/open-emitter/tri-state families."""
    try:
        name = (catalog.pin_name(lib_id, pad) or "").strip()
        typ = catalog.pin_type(lib_id, pad)
    except Exception:
        return None
    if typ == "no_connect":
        return "nc"
    if typ in ("output", "open_collector", "open_emitter", "tri_state"):
        return "out"
    if typ == "power_in":
        return "vpos" if "+" in name else "vneg"
    if typ == "input":
        if name == "-":
            return "in-"
        if name == "+":
            return "in+"
    return None


def _gate_roles(catalog, lib_id: str, unit: int) -> dict[str, str]:
    """``{role: pad}`` for the comparator gate UNIT (the in-/in+/out triplet)."""
    roles: dict[str, str] = {}
    try:
        pads = catalog.pin_numbers(lib_id, unit)
    except Exception:
        return roles
    for pad in pads:
        r = _cmp_role(catalog, lib_id, pad)
        if r in ("in-", "in+", "out") and r not in roles:
            roles[r] = pad
    return roles


def _supply_pads(catalog, lib_id: str) -> dict[str, str]:
    """``{vpos: pad, vneg: pad}`` across ALL units (the shared supply unit)."""
    out: dict[str, str] = {}
    try:
        pads = catalog.pin_numbers(lib_id)
    except Exception:
        return out
    for pad in pads:
        r = _cmp_role(catalog, lib_id, pad)
        if r in ("vpos", "vneg") and r not in out:
            out[r] = pad
    return out


class HysteresisComparatorPrimitive:
    """Inverting Schmitt trigger: divider + Rf(OUT→+IN) hysteresis + open-drain pull-up."""

    name = "hysteresis_comparator"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        from ...sch.power_symbols import power_symbol_for

        nets = list(getattr(ctx.circuit, "nets", []) or [])
        if not nets:
            return []
        net_of: dict[tuple[str, str], str] = {}
        nodes_of: dict[str, list[tuple[str, str]]] = {}
        part_pads: dict[str, dict[str, str]] = {}   # ref -> {pad: net}
        for net in nets:
            nm = net.name
            nodes_of[nm] = [(r, str(p)) for (r, p) in net.nodes]
            for (r, p) in net.nodes:
                net_of[(r, str(p))] = nm
                part_pads.setdefault(r, {})[str(p)] = nm

        def is_r(ref: str) -> bool:
            sym = (ctx.symbol_of(ref) if ctx.symbol_of else None) or ""
            return sym in _R_SYMS and len(part_pads.get(ref, {})) == 2

        def other_pad(ref: str, pad: str) -> Optional[str]:
            for p in part_pads.get(ref, {}):
                if p != pad:
                    return p
            return None

        def is_power(net: Optional[str]) -> bool:
            return bool(net) and power_symbol_for(net) is not None

        out: list[Match] = []
        for ref, part in ctx.part_at.items():
            lib_id = _lib_id(part)
            unit = int(getattr(part, "unit", 1) or 1)
            roles = _gate_roles(ctx.catalog, lib_id, unit)
            if not all(k in roles for k in ("in-", "in+", "out")):
                continue                      # not a comparator/op-amp gate
            out_pad, inn_pad, inp_pad = roles["out"], roles["in-"], roles["in+"]
            out_net = net_of.get((ref, out_pad))
            inn_net = net_of.get((ref, inn_pad))
            inp_net = net_of.get((ref, inp_pad))
            if out_net is None or inn_net is None or inp_net is None:
                continue
            if len({out_net, inn_net, inp_net}) != 3:
                continue                      # degenerate (a buffer/short)

            # --- +IN threshold node: must carry Rf(→OUT) + a 2-R divider --------
            inp_members = [(r, p) for (r, p) in nodes_of.get(inp_net, []) if r != ref]
            if not inp_members or not all(is_r(r) for (r, _p) in inp_members):
                continue
            rf = r_top = r_bot = None
            for (r, p) in inp_members:
                fp = other_pad(r, p)
                fn = part_pads.get(r, {}).get(fp) if fp else None
                if fn == out_net:
                    rf = (r, p, fp, fn)         # the hysteresis feedback resistor
                elif _is_gnd(fn):
                    r_bot = (r, p, fp, fn)      # lower divider leg → GND
                elif fn is not None and fn != inp_net:
                    r_top = (r, p, fp, fn)      # upper divider leg → rail/reference
            # The hysteresis signature: Rf(OUT→+IN) AND an input divider on +IN.
            if rf is None or r_top is None or r_bot is None:
                continue

            # --- −IN: the sensed signal (NOT a feedback/divider node) -----------
            # Guard vs an op-amp gain stage: −IN must not host the feedback path.
            inn_members = [(r, p) for (r, p) in nodes_of.get(inn_net, []) if r != ref]
            if any(r == rf[0] for (r, _p) in inn_members):
                continue

            # --- pull-up (open-drain): a resistor OUT → a non-GND supply rail ----
            rpu = None
            for (r, p) in nodes_of.get(out_net, []):
                if r == ref or r == rf[0] or not is_r(r):
                    continue
                fp = other_pad(r, p)
                fn = part_pads.get(r, {}).get(fp) if fp else None
                if fn is not None and is_power(fn) and not _is_gnd(fn):
                    rpu = (r, p, fp, fn)
                    break

            supply = _supply_pads(ctx.catalog, lib_id)
            members = [ref, r_top[0], r_bot[0], rf[0]]
            if rpu is not None:
                members.append(rpu[0])
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(ref, out_pad),
                member_refs=tuple(members),
                meta={
                    "out_pad": out_pad, "inn_pad": inn_pad, "inp_pad": inp_pad,
                    "out_net": out_net, "inn_net": inn_net, "inp_net": inp_net,
                    # each leg: (ref, node_pad, far_pad, far_net)
                    "r_top": r_top, "r_bot": r_bot, "rf": rf, "rpu": rpu,
                    "vpos_pad": supply.get("vpos"), "vneg_pad": supply.get("vneg"),
                    "vpos_net": net_of.get((ref, supply.get("vpos", "")), None),
                    "vneg_net": net_of.get((ref, supply.get("vneg", "")), None),
                },
            ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        ref = match.member_refs[0]
        gate = ctx.part_at.get(ref)
        if gate is None:
            return LocalLayout()
        m = match.meta
        catalog = ctx.catalog
        lib_id = _lib_id(gate)

        def pw(p: str) -> Optional[tuple[float, float]]:
            try:
                return pin_world_position(gate, p, catalog)
            except Exception:
                return None

        inp_xy = pw(m["inp_pad"])   # +IN tip (upper-left, default orientation)
        inn_xy = pw(m["inn_pad"])   # −IN tip (lower-left)
        out_xy = pw(m["out_pad"])   # OUT tip (right)
        if inp_xy is None or inn_xy is None or out_xy is None:
            return LocalLayout()
        try:
            bx0, by0, bx1, by1 = body_world_bbox(gate, lib_id, catalog)
        except Exception:
            ax, ay = gate.at_mm
            bx0, by0, bx1, by1 = ax - 5.08, ay - 5.08, ax + 5.08, ay + 5.08

        ipx, ipy = inp_xy
        inx, iny = inn_xy
        ox, oy = out_xy
        inp_net, out_net, inn_net = m["inp_net"], m["out_net"], m["inn_net"]

        placed: dict[str, tuple[tuple[float, float], float]] = {
            ref: (gate.at_mm, gate.rotation_deg),
        }
        wires: list[WireSeg] = []
        power_symbols: list[PowerSym] = []

        # --- input/reference divider: a vertical column LEFT of +IN ------------
        # The tap (R1↔R2 junction) sits on the +IN row and stubs straight into the
        # +IN pin. The column is pushed far enough left that R1's VCC pad and R2's
        # GND pad each clear U1's V±-pin rail pads by >18 mm (``_RAIL_MERGE_MM``),
        # so the power router gives each its own per-pin glyph (no rail bus snaking
        # across a stub — the documented lethal-crossing trap).
        cx_div = _snap(ipx - 13.97)
        tap_y = _snap(ipy)
        r_top = m["r_top"]
        r_bot = m["r_bot"]
        rt_rot, (rt_node_x, rt_node_y) = self._orient(
            ctx.part_at[r_top[0]], (cx_div, _snap(tap_y - 6.35)), r_top[1],
            (cx_div, tap_y), (0.0, 180.0), catalog)
        placed[r_top[0]] = ((cx_div, _snap(tap_y - 6.35)), rt_rot)
        rb_rot, (rb_node_x, rb_node_y) = self._orient(
            ctx.part_at[r_bot[0]], (cx_div, _snap(tap_y + 6.35)), r_bot[1],
            (cx_div, tap_y), (0.0, 180.0), catalog)
        placed[r_bot[0]] = ((cx_div, _snap(tap_y + 6.35)), rb_rot)
        # tap column + stub into +IN (all THR / inp_net)
        wires.append(WireSeg(a=(rt_node_x, rt_node_y), b=(cx_div, tap_y), net=inp_net))
        wires.append(WireSeg(a=(cx_div, tap_y), b=(rb_node_x, rb_node_y), net=inp_net))
        wires.append(WireSeg(a=(cx_div, tap_y), b=(ipx, ipy), net=inp_net))

        # --- Rf hysteresis feedback: a ⊔ UNDER the body, OUT → +IN node ---------
        # OUT drops to a floor well below the body, Rf rides the floor (OUT pad
        # right, +IN pad left), then the left bracket climbs the FAR-left column
        # (clear of the R2 divider leg) up to the tap row and into the threshold
        # node. This keeps the positive-feedback bridge a drawn wire (owned) and
        # away from the crowded top (pull-up + V+ stub). The floor rides just below
        # the body's lowest pin — the compact ⊔ of the hand-authored reference
        # (SR-124 motif compactness); a deeper floor only stretched the bracket legs.
        bot_y = _snap(by1 + 12.70)
        left_x = _snap(cx_div - 7.62)        # left of the divider column
        rf = m["rf"]
        rf_cx = _snap((left_x + ox) / 2.0)
        rf_rot, (rf_node_x, rf_node_y) = self._orient(
            ctx.part_at[rf[0]], (rf_cx, bot_y), rf[1],
            (left_x, bot_y), (90.0, 270.0), catalog)
        placed[rf[0]] = ((rf_cx, bot_y), rf_rot)
        rf_far = self._pin_at(ctx.part_at[rf[0]], (rf_cx, bot_y), rf_rot, rf[2], catalog)
        # OUT pin → down to floor → across to Rf's OUT pad
        wires.append(WireSeg(a=(ox, oy), b=(ox, bot_y), net=out_net))
        wires.append(WireSeg(a=(ox, bot_y), b=(rf_far[0], rf_far[1]), net=out_net))
        # Rf's +IN pad → left bracket → up the far-left column → into the tap
        wires.append(WireSeg(a=(rf_node_x, rf_node_y), b=(left_x, bot_y), net=inp_net))
        wires.append(WireSeg(a=(left_x, bot_y), b=(left_x, tap_y), net=inp_net))
        wires.append(WireSeg(a=(left_x, tap_y), b=(cx_div, tap_y), net=inp_net))

        # --- pull-up Rpu: vertical, up-and-right of OUT, to VCC -----------------
        # Offset to the right so its VCC pad clears U1's V+ rail pad by >18 mm
        # (separate rail-router group → its own VCC glyph, no merge bus).
        rpu = m["rpu"]
        if rpu is not None:
            pu_x = _snap(ox + 7.62)
            pu_cy = _snap(oy - 8.89)
            pu_rot, (pu_node_x, pu_node_y) = self._orient(
                ctx.part_at[rpu[0]], (pu_x, pu_cy), rpu[1],
                (pu_x, oy), (0.0, 180.0), catalog)
            placed[rpu[0]] = ((pu_x, pu_cy), pu_rot)
            # OUT pin → right → up into Rpu's OUT-side pad
            wires.append(WireSeg(a=(ox, oy), b=(pu_x, oy), net=out_net))
            wires.append(WireSeg(a=(pu_x, oy), b=(pu_node_x, pu_node_y), net=out_net))
            # Rpu's far pad (VCC) is LEFT to the power-symbol router.

        # --- PWR_FLAGs ----------------------------------------------------------
        try:
            catalog.ensure("power:PWR_FLAG")
        except Exception:
            pass
        # V± supply pins that have NO rail glyph of their own (e.g. a bare "V+"/"V-"
        # net) need a PWR_FLAG so ERC's power_pin_not_driven is satisfied. A net that
        # already resolves to a power glyph (VCC/GND) is the router's job — skip it.
        from ...sch.power_symbols import power_symbol_for
        for pad_key, net_key in (("vpos_pad", "vpos_net"), ("vneg_pad", "vneg_net")):
            pad = m.get(pad_key)
            net = m.get(net_key)
            if not pad or not net or power_symbol_for(net) is not None:
                continue
            tip = pw(pad)
            if tip is None:
                continue
            try:
                ow = pin_outward_unit(gate, pad, catalog)
            except Exception:
                ow = (0.0, 1.0)
            power_symbols.append(PowerSym(at=tip, net=net, outward=ow,
                                          lib="power:PWR_FLAG"))
        # Sensed signal on −IN: stub it out left, then flag it (no on-sheet driver),
        # and claim the net so Layer 1 doesn't drop a second label on the "−" pin.
        try:
            ow = pin_outward_unit(gate, m["inn_pad"], catalog)
        except Exception:
            ow = (-1.0, 0.0)
        stub = (_snap(inx + ow[0] * 3.81), _snap(iny + ow[1] * 3.81))
        wires.append(WireSeg(a=(inx, iny), b=stub, net=inn_net))
        power_symbols.append(PowerSym(at=stub, net=inn_net, outward=ow,
                                      lib="power:PWR_FLAG"))

        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            power_symbols=power_symbols,
            handled_nets=frozenset({inp_net, out_net, inn_net}),
        )

    @staticmethod
    def _pin_at(part, center, rot, pad, catalog) -> tuple[float, float]:
        trial = dataclasses.replace(part, at_mm=(center[0], center[1]),
                                    rotation_deg=rot, mirror=None)
        try:
            p = pin_world_position(trial, pad, catalog)
            return (p[0], p[1])
        except Exception:
            return center

    @staticmethod
    def _orient(part, center, role_pad, target, rotations, catalog):
        """Place ``part`` at ``center`` with whichever rotation in ``rotations``
        puts ``role_pad`` nearest ``target``. Returns (rotation, role_pad_world).
        Intent carried by orientation, never pad number."""
        best = None
        for rot in rotations:
            trial = dataclasses.replace(part, at_mm=(center[0], center[1]),
                                        rotation_deg=rot, mirror=None)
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


_hysteresis_comparator: Primitive = register(HysteresisComparatorPrimitive())
