"""opamp_mfb motif — recognize-then-draw (#198).

Multiple-feedback (MFB, Rauch) 2nd-order active filter: one op-amp, +IN tied to
GROUND, and a five-element network around the inverting input::

    IN → Z1 → A        the input element into node A
    A  → Z2 → GND      the shunt
    A  → Z3 → OUT      the outer feedback element
    A  → Z4 → −IN      the series element into the virtual ground
    −IN → Z5 → OUT     the inner feedback element

The element KINDS decide the response — low-pass is ``Z1, Z3, Z4 = R`` and
``Z2, Z5 = C``; band-pass is ``Z1, Z2, Z5 = R`` and ``Z3, Z4 = C``; high-pass is
the low-pass with R and C swapped — and the drawing is the same for all three,
so the recognizer takes any R/C in each slot and records the response in
``meta["response"]``.

Discrimination. Seen from −IN alone, ``{Z4, Z5}`` is a series element plus one
feedback element — the inverting amp's, integrator's or differentiator's shape.
Those three decline when the series element's far node also feeds back to OUT
(``opamp_inverting._mfb_second_feedback``), which is THIS motif's signature, so
the four are disjoint and registration order is not load-bearing. A Sallen-Key
needs ``OUT ≡ −IN`` (a follower); an MFB needs them distinct, so the two never
meet. ``rc_lowpass`` / ``rc_highpass`` decline node A (it carries more than one
series element), and the ``decoupler``'s claim on a shunt C (the low-pass Z2)
is retracted when this motif re-poses that part.

Drawing (no vertical mirror — KiCad draws +IN up / −IN down, and every sibling
inverting motif routes its feedback UNDER the body): the IN → Z1 → A → Z4 → −IN
signal path runs left to right along the −IN row; Z2 drops from a junction on
that row to a GND glyph; the inner feedback Z5 rides a row under the body
between the −IN leg and the OUT leg (the differentiator's geometry, leg on Z4's
−IN-side pad column), and the outer feedback Z3 rides one row deeper, from a
leg on node A to the same OUT leg. Nothing crosses: the A leg sits left of the
−IN leg, and the Z3 row is below where the −IN leg ends.

Owns A, −IN, OUT and the input net in ``handled_nets``. An external input (Z1
alone on it) gets a PWR_FLAG like the siblings'; an OUT or input shared with
another stage gets a net label at its pin instead, so a cascade connects by
name rather than by a wire across the sheet (#198, measured: the wire crossed
the next stage five times on ``mfb_bp_10k``). GND and
the V± rails are left to the power-symbol router; V± are flagged rail-aware,
exactly as in ``opamp_integrator``. Pin roles come from the catalog's pin names
and types, and passive pad roles from net membership — never pad numbers.
"""
from __future__ import annotations

import contextlib

from ...sch.geometry import body_world_bbox, pin_outward_unit, pin_world_position
from .._util import _lib_id
from ..ir import LabelGlyph, LocalLayout, PinRef, PowerSym, WireSeg
from .opamp_buffer import _gate_roles, _supply_pads
from .opamp_inverting import _is_ground, _is_resistor, _pad_on_net
from .primitive import Match, Primitive, TemplateContext, register

_C_SYMS = frozenset({"Device:C", "Device:C_Small", "Device:C_Polarized"})

_FB_DEPTH = 22.86      # inner feedback row below the body (the differentiator's)
_ROW = 10.16           # outer feedback row: clears the inner row's value text
_SHUNT_GAP = 10.16     # Z2's drop column, left of the A leg (clears Z2's text)


def _kind(part) -> str | None:
    lib = _lib_id(part) or ""
    if _is_resistor(part):
        return "R"
    if lib in _C_SYMS or lib.endswith((":C", ":C_Small")):
        return "C"
    return None


_RESPONSE = {
    ("R", "C", "R", "R", "C"): "lowpass",
    ("R", "R", "C", "C", "R"): "bandpass",
    ("C", "R", "C", "C", "R"): "highpass",
}


class OpampMfbPrimitive:
    """MFB low-/band-/high-pass: five R/C elements around a grounded-+IN op-amp."""

    name = "opamp_mfb"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        nets = list(getattr(ctx.circuit, "nets", []) or [])
        net_of: dict[tuple[str, str], str] = {}
        nodes_of: dict[str, list[tuple[str, str]]] = {}
        nets_of_ref: dict[str, list[str]] = {}
        for net in nets:
            nodes_of[net.name] = [(r, str(p)) for (r, p) in net.nodes]
            for (r, p) in net.nodes:
                net_of[(r, str(p))] = net.name
                nets_of_ref.setdefault(r, []).append(net.name)

        def two_terminal_far(ref: str, near: str) -> str | None:
            """The far net of a 2-pin R/C ``ref``; None for anything else."""
            part = ctx.part_at.get(ref)
            got = nets_of_ref.get(ref, [])
            if part is None or _kind(part) is None or len(got) != 2 or near not in got:
                return None
            return next(n for n in got if n != near) if got[0] != got[1] else None

        out: list[Match] = []
        for ref, part in ctx.part_at.items():
            lib_id = _lib_id(part)
            roles = _gate_roles(ctx.catalog, lib_id, int(getattr(part, "unit", 1) or 1))
            if not all(k in roles for k in ("in-", "in+", "out")):
                continue
            out_net = net_of.get((ref, roles["out"]))
            inn_net = net_of.get((ref, roles["in-"]))
            inp_net = net_of.get((ref, roles["in+"]))
            if None in (out_net, inn_net, inp_net) or out_net == inn_net:
                continue
            if not _is_ground(inp_net):
                continue
            slots = self._slots(ref, out_net, inn_net, inp_net, nodes_of, two_terminal_far)
            if slots is None:
                continue
            z, a_net, in_net = slots
            kinds = tuple(_kind(ctx.part_at[r]) for r in z)
            supply = _supply_pads(ctx.catalog, lib_id)
            meta = {
                "out_pad": roles["out"], "inn_pad": roles["in-"], "inp_pad": roles["in+"],
                "out_net": out_net, "inn_net": inn_net, "inp_net": inp_net,
                "a_net": a_net, "in_net": in_net,
                "in_external": [r for (r, _p) in nodes_of.get(in_net, [])] == [z[0]],
                "out_shared": any(r not in (ref, z[2], z[4])
                                  for (r, _p) in nodes_of.get(out_net, [])),
                "response": _RESPONSE.get(kinds, "other"),
                "vpos_pad": supply.get("vpos"), "vneg_pad": supply.get("vneg"),
                "vpos_net": net_of.get((ref, supply.get("vpos") or "")),
                "vneg_net": net_of.get((ref, supply.get("vneg") or "")),
            }
            # z1..z5 and the pad on each side, by NET role.
            sides = ((in_net, a_net), (a_net, None), (a_net, out_net),
                     (a_net, inn_net), (inn_net, out_net))
            for i, (zref, (n0, n1)) in enumerate(zip(z, sides, strict=True), start=1):
                meta[f"z{i}_ref"] = zref
                meta[f"z{i}_a"] = _pad_on_net(zref, n0, nodes_of)
                if n1 is not None:
                    meta[f"z{i}_b"] = _pad_on_net(zref, n1, nodes_of)
            out.append(Match(primitive_name=self.name, anchor=PinRef(ref, roles["out"]),
                             member_refs=(ref, *z), meta=meta))
        return out

    @staticmethod
    def _inner(ref, out_net, inn_net, inp_net, nodes_of, far):
        """``(z4, z5, a_net)`` — the −IN node is exactly a series element from a
        non-ground node A plus one feedback element to OUT — else None."""
        inn = [r for (r, _p) in nodes_of.get(inn_net, []) if r != ref]
        z5 = [r for r in inn if far(r, inn_net) == out_net]
        z4 = [r for r in inn if far(r, inn_net) not in (None, out_net, inp_net)]
        if len(inn) != 2 or len(z5) != 1 or len(z4) != 1:
            return None
        a_net = far(z4[0], inn_net)
        if a_net is None or _is_ground(a_net):
            return None
        return z4[0], z5[0], a_net

    @classmethod
    def _slots(cls, ref, out_net, inn_net, inp_net, nodes_of, far):
        """``((z1..z5), a_net, in_net)`` for an MFB network around ``ref``, else None."""
        inner = cls._inner(ref, out_net, inn_net, inp_net, nodes_of, far)
        if inner is None:
            return None
        z4, z5, a_net = inner
        a = [r for (r, _p) in nodes_of.get(a_net, []) if r != z4]
        z3 = [r for r in a if far(r, a_net) == out_net]
        z2 = [r for r in a if (f := far(r, a_net)) is not None and _is_ground(f)]
        z1 = [r for r in a if far(r, a_net) not in (None, out_net, inn_net, inp_net)
              and not _is_ground(far(r, a_net))]
        if len(a) != 3 or not (len(z1) == len(z2) == len(z3) == 1):
            return None
        zs = (z1[0], z2[0], z3[0], z4, z5)
        if len(set(zs)) != 5:
            return None
        return zs, a_net, far(z1[0], a_net)

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        ref = match.member_refs[0]
        part = ctx.part_at.get(ref)
        if part is None:
            return LocalLayout()
        m = match.meta
        catalog = ctx.catalog

        def pw(p: str) -> tuple[float, float] | None:
            try:
                xy = pin_world_position(part, p, catalog)
                return (xy[0], xy[1])
            except Exception:
                return None

        out_xy, inn_xy = pw(m["out_pad"]), pw(m["inn_pad"])
        if out_xy is None or inn_xy is None:
            return LocalLayout()
        try:
            by1 = body_world_bbox(part, _lib_id(part), catalog)[3]
        except Exception:
            by1 = part.at_mm[1] + 5.08
        ox, oy = out_xy
        ix, iy = inn_xy
        out_net = m["out_net"]

        placed: dict[str, tuple[tuple[float, float], float]] = {
            ref: (part.at_mm, part.rotation_deg)
        }
        wires, z1_l = self._draw(m, placed, (ix, iy), (ox, oy), by1)

        power_symbols = self._flags(m, part, pw, catalog, (z1_l, iy))
        # A net shared with another stage (this OUT feeding the next stage's Z1, or
        # this input fed by the previous OUT) is claimed too, and carries a label
        # at its pin so the two stages connect by name — never a long wire across
        # the sheet, which the cascade's placement would route over its neighbour.
        labels: list[LabelGlyph] = []
        if m["out_shared"]:
            labels.append(LabelGlyph(at=(ox, oy), net=out_net))
        if not m["in_external"]:
            labels.append(LabelGlyph(at=(z1_l, iy), net=m["in_net"],
                                     rotation=180.0, justify="right"))
        return LocalLayout(placed_parts=placed, wires=wires, labels=labels,
                           power_symbols=power_symbols,
                           handled_nets=frozenset({out_net, m["inn_net"], m["a_net"],
                                                   m["in_net"]}))

    @staticmethod
    def _draw(m, placed, inn_xy, out_xy, by1):
        """Place Z1..Z5 into ``placed`` and return ``(wires, Z1's input pad x)``."""
        ix, iy = inn_xy
        ox, oy = out_xy
        out_net, inn_net, a_net = m["out_net"], m["inn_net"], m["a_net"]
        wires: list[WireSeg] = []

        def horizontal(zi: int, cx: float, cy: float) -> tuple[float, float]:
            """Place z<zi> horizontally, its ``_a`` pad LEFT; return (left x, right x).
            Rot 90 puts pin 1 left, rot 270 pin 1 right."""
            rot = 90.0 if m[f"z{zi}_a"] == "1" else 270.0
            placed[m[f"z{zi}_ref"]] = ((cx, cy), rot)
            return cx - 3.81, cx + 3.81

        # --- Signal path along the −IN row: IN → Z1 → (J) → A → Z4 → −IN. ------
        leg_x = ix - 7.62                     # Z4's −IN pad: the −IN leg column
        z4_l, _ = horizontal(4, ix - 11.43, iy)
        wires.append(WireSeg(a=(leg_x, iy), b=(ix, iy), net=inn_net))
        a_x = z4_l - 5.08                     # node A: the outer feedback leg
        j_x = a_x - _SHUNT_GAP                # Z2's drop junction
        wires.append(WireSeg(a=(z4_l, iy), b=(a_x, iy), net=a_net))
        wires.append(WireSeg(a=(a_x, iy), b=(j_x, iy), net=a_net))
        z1_l, z1_r = horizontal(1, j_x - 7.62, iy)
        wires.append(WireSeg(a=(z1_r, iy), b=(j_x, iy), net=a_net))

        # --- Z2: drops from J to GND, A-side pad on top (rot 0 → pin 1 top). ----
        z2_rot = 0.0 if m["z2_a"] == "1" else 180.0
        placed[m["z2_ref"]] = ((j_x, iy + 3.81), z2_rot)   # top pad lands on J

        # --- Feedback rows under the body: Z5 (−IN↔OUT), then Z3 (A↔OUT). ------
        y5 = by1 + _FB_DEPTH
        y3 = y5 + _ROW
        _, z5_r = horizontal(5, (leg_x + ox) / 2.0, y5)
        z5_l = z5_r - 7.62
        wires.append(WireSeg(a=(leg_x, iy), b=(leg_x, y5), net=inn_net))
        wires.append(WireSeg(a=(leg_x, y5), b=(z5_l, y5), net=inn_net))
        z3_l, z3_r = horizontal(3, (a_x + ox) / 2.0, y3)
        wires.append(WireSeg(a=(a_x, iy), b=(a_x, y3), net=a_net))
        wires.append(WireSeg(a=(a_x, y3), b=(z3_l, y3), net=a_net))
        wires.append(WireSeg(a=(ox, oy), b=(ox, y5), net=out_net))
        wires.append(WireSeg(a=(ox, y5), b=(ox, y3), net=out_net))
        wires.append(WireSeg(a=(z5_r, y5), b=(ox, y5), net=out_net))
        wires.append(WireSeg(a=(z3_r, y3), b=(ox, y3), net=out_net))
        return wires, z1_l

    @staticmethod
    def _flags(m, part, pw, catalog, in_tip) -> list[PowerSym]:
        """PWR_FLAGs: V+ always, V− only on a dedicated negative rail, and the
        input when it is external (no on-sheet driver)."""
        with contextlib.suppress(Exception):
            catalog.ensure("power:PWR_FLAG")
        flags: list[PowerSym] = []
        for pad_key, net_key in (("vpos_pad", "vpos_net"), ("vneg_pad", "vneg_net")):
            pad, net = m.get(pad_key), m.get(net_key)
            if not pad or not net or (net_key == "vneg_net" and _is_ground(net)):
                continue
            tip = pw(pad)
            if tip is None:
                continue
            try:
                ow = pin_outward_unit(part, pad, catalog)
            except Exception:
                ow = (0.0, 1.0)
            flags.append(PowerSym(at=tip, net=net, outward=ow, lib="power:PWR_FLAG"))
        if m["in_external"]:
            flags.append(PowerSym(at=in_tip, net=m["in_net"], outward=(-1.0, 0.0),
                                  lib="power:PWR_FLAG"))
        return flags


_opamp_mfb: Primitive = register(OpampMfbPrimitive())
