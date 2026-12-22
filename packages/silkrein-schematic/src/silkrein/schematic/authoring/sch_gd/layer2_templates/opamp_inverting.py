"""opamp_inverting motif — recognize-then-draw (motif-library sprint).

Inverting op-amp amplifier (research note
``design/greenfield/motif_library/research/opamp_circuits.md`` Rank 2 — "the W1
anchor case"). An op-amp gate whose INVERTING input is the virtual-ground node of
a two-resistor network: ``Rin`` carries a signal into ``−IN`` and ``Rf`` feeds
the OUTPUT back to that same ``−IN`` node, while ``+IN`` is tied to a ground
reference. Gain ``= −Rf/Rin``.

Idiomatic drawing: KiCad's default gate orientation puts +IN on top and −IN on
the bottom, and this motif KEEPS that orientation (no mirror) — it draws the
feedback ``Rf`` as a ``⊔`` of WIRES sitting BELOW the body (OUT down, across
through Rf, back up to −IN). This matches the user's hand-authored reference
``tests/datasets/hand_authored_references/opamp_inverting/good_placement.kicad_sch``,
which — despite issue SR-122's framing — draws Rf BELOW the body (Rf at y≈129.5,
body centre y≈104.1; not mirrored). The feedback-OVER-THE-TOP convention that SR-122
asks for is only used by the hand ref for the DIFFERENCE amp (two −IN-side inputs
force a mirror + over-top ⊓); that motif's emitter already implements it cleanly,
proving the mirror + over-top pattern is *feasible*. The single-input inverting
amp's ref deliberately chooses the below ``⊔`` because it reads cleaner with only
one input resistor, so this emitter stays faithful to the ref and routes below.
See ``MOTIF_SPRINT_LOG.md`` (2026-07-01 aesthetics-feedback-over-top) for the
per-motif emit-vs-ref measurement behind this refutation.

That feedback loop — the ``OUT`` and ``−IN`` (``NINV``) nets — is the repo's W1
wire-vs-label problem; this motif OWNS both via ``handled_nets`` so Layer 1 never
label-routes them. ``Rin`` flows left→right into the −IN row; its far (signal) net
is left as an external label (with a PWR_FLAG so ERC is satisfied). ``+IN``'s
ground reference, the V± rails and the bypass caps are LEFT to the power-symbol
router / decoupler — this motif never claims GND or V±.

Pin ROLES are resolved from the catalog's ``pin_name``/``pin_type`` — NEVER from
pad numbers (they differ per package). Disambiguation guards keep this motif from
firing on the buffer (OUT≡−IN, no feedback passive — owned by ``opamp_buffer``) or
the non-inverting amp (signal on +IN, divider-to-GND on −IN).
"""
from __future__ import annotations

from typing import Optional

from ...sch.geometry import body_world_bbox, pin_outward_unit, pin_world_position

# _GND_NAMES/_is_ground moved VERBATIM to .._util for SR-106 (opamp_buffer needs
# them, and this module imports FROM opamp_buffer, so the shared leaf is the
# only cycle-free home). Re-exported here so every existing
# ``from .opamp_inverting import _is_ground`` consumer (summing / integrator /
# …) keeps working unchanged.
from .._util import _GND_NAMES, _is_ground, _lib_id  # noqa: F401  (re-export)
from ..ir import LocalLayout, PinRef, PowerSym, WireSeg
from .opamp_buffer import _gate_roles, _supply_pads
from .primitive import Match, Primitive, TemplateContext, register


def _is_resistor(part) -> bool:
    lib = _lib_id(part) or ""
    return lib == "Device:R" or lib.endswith(":R")


def _far_net(ref: str, near_net: str, nodes_of: dict) -> Optional[str]:
    """The net on ``ref``'s OTHER pad (a 2-pin part), given the near pad's net."""
    for nm, members in nodes_of.items():
        if nm == near_net:
            continue
        for (r, _p) in members:
            if r == ref:
                return nm
    return None


def _pad_on_net(ref: str, net: str, nodes_of: dict) -> Optional[str]:
    for (r, p) in nodes_of.get(net, []):
        if r == ref:
            return p
    return None


def _mfb_second_feedback(in_net: str, series_ref: str, out_net: str,
                         nodes_of: dict) -> bool:
    """True when ``in_net`` — the far node of the series element into −IN —
    carries ANOTHER two-terminal part whose other pad is on ``out_net`` (#198).

    That second OUT path is the multiple-feedback (MFB) filter signature: the
    textbook MFB stage is ``IN → Z1 → A``, ``A → Z2 → GND``, ``A → Z3 → OUT``,
    ``A → Z4 → −IN``, ``−IN → Z5 → OUT``. Seen from −IN alone, ``{Z4, Z5}`` is a
    series element plus one feedback element — exactly an inverting amp,
    integrator or differentiator — so those recognizers must look one node
    further out and decline when ``A`` also feeds back to OUT.
    """
    pads_of: dict[str, list[str]] = {}
    for nm, members in nodes_of.items():
        for (r, _p) in members:
            pads_of.setdefault(r, []).append(nm)
    for (r, _p) in nodes_of.get(in_net, []):
        if r == series_ref:
            continue
        nets = pads_of.get(r, [])
        if len(nets) == 2 and out_net in nets and in_net in nets:
            return True
    return False


class OpampInvertingPrimitive:
    """Inverting amp: Rin→−IN virtual ground, Rf feedback OUT→−IN drawn over the top."""

    name = "opamp_inverting"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        circuit = ctx.circuit
        nets = list(getattr(circuit, "nets", []) or [])
        net_of: dict[tuple[str, str], str] = {}
        nodes_of: dict[str, list[tuple[str, str]]] = {}
        for net in nets:
            nm = net.name
            nodes_of[nm] = [(r, str(p)) for (r, p) in net.nodes]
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
            if out_net is None or inn_net is None or inp_net is None:
                continue
            # NOT a buffer: OUT and −IN must be DISTINCT nets (a passive sits in the
            # feedback slot). The buffer (OUT≡−IN) is owned by opamp_buffer.
            if out_net == inn_net:
                continue
            # +IN must be at a GROUND reference. This is the load-bearing guard vs the
            # NON-inverting amp (where +IN carries the SIGNAL and −IN has Rg→GND): a
            # non-inverting −IN node also looks like {Rf, R} but its +IN is not GND.
            if not _is_ground(inp_net):
                continue
            # The virtual-ground −IN node must be EXACTLY {U.−IN, Rf, Rin} — two
            # resistors and nothing else (n==1 input; n≥2 would be a summing amp).
            non_u = [(r, p) for (r, p) in nodes_of.get(inn_net, []) if r != ref]
            if len(non_u) != 2:
                continue
            # Identify Rf (other pad on OUT's net) and Rin (other pad on a distinct,
            # non-ground SIGNAL net). Both members must be plain resistors.
            rf_ref = rf_out_pad = rf_inn_pad = None
            rin_ref = rin_inn_pad = rin_in_pad = in_net = None
            ok = True
            for (r, p) in non_u:
                rp = ctx.part_at.get(r)
                if rp is None or not _is_resistor(rp):
                    ok = False
                    break
                far = _far_net(r, inn_net, nodes_of)
                if far == out_net:
                    rf_ref, rf_inn_pad = r, p
                    rf_out_pad = _pad_on_net(r, out_net, nodes_of)
                elif far is not None and far not in (out_net, inn_net, inp_net) \
                        and not _is_ground(far):
                    rin_ref, rin_inn_pad = r, p
                    rin_in_pad = _pad_on_net(r, far, nodes_of)
                    in_net = far
            if not ok or not (rf_ref and rin_ref) or rf_ref == rin_ref:
                continue
            # #198: Rin's far node feeding back to OUT a second time is an MFB stage.
            if _mfb_second_feedback(in_net, rin_ref, out_net, nodes_of):
                continue
            supply = _supply_pads(ctx.catalog, lib_id)
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(ref, out_pad),
                member_refs=(ref, rin_ref, rf_ref),
                meta={
                    "out_pad": out_pad, "inn_pad": inn_pad, "inp_pad": inp_pad,
                    "out_net": out_net, "inn_net": inn_net, "inp_net": inp_net,
                    "rf_ref": rf_ref, "rf_out_pad": rf_out_pad, "rf_inn_pad": rf_inn_pad,
                    "rin_ref": rin_ref, "rin_inn_pad": rin_inn_pad,
                    "rin_in_pad": rin_in_pad, "in_net": in_net,
                    "vpos_pad": supply.get("vpos"), "vneg_pad": supply.get("vneg"),
                    "vpos_net": net_of.get((ref, supply.get("vpos", "")), None),
                    "vneg_net": net_of.get((ref, supply.get("vneg", "")), None),
                },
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

        # NO vertical mirror. KiCad draws +IN-up / −IN-down, so −IN is the LOWER input
        # — and the feedback ⊔ is routed UNDER the body to it (the proven opamp_buffer
        # pattern). This is FAITHFUL to the hand ref (good_placement.kicad_sch), which
        # draws Rf below the un-mirrored body. Mirror + over-the-top ⊓ IS feasible —
        # opamp_difference does exactly that cleanly (0 lethal / 0 HARD), routing the
        # ⊓ at ~body-top − 16.5 mm, well above the V− bypass cap the DecouplerPrimitive
        # snaps straight up off the now-top V− pin — so the earlier "mirroring always
        # collides → lethal" rationale was overstated. The single-input inverting ref
        # simply prefers the below ⊔ (it reads cleaner with one input resistor), and
        # this emitter matches it. Legs ride the far OUT/−IN columns, the cross-run runs
        # well past the V− cap → the caps keep their clean top/bottom snap.
        def pw(p: str) -> Optional[tuple[float, float]]:
            try:
                return pin_world_position(part, p, catalog)
            except Exception:
                return None

        out_xy = pw(m["out_pad"])
        inn_xy = pw(m["inn_pad"])
        if out_xy is None or inn_xy is None:
            return LocalLayout()
        try:
            bx0, by0, bx1, by1 = body_world_bbox(part, lib_id, catalog)
        except Exception:
            gx, gy = part.at_mm
            bx0, by0, bx1, by1 = gx - 5.08, gy - 5.08, gx + 5.08, gy + 5.08

        ox, oy = out_xy
        ix, iy = inn_xy

        placed: dict[str, tuple[tuple[float, float], float]] = {
            ref: (part.at_mm, part.rotation_deg)
        }
        wires: list[WireSeg] = []

        # --- Feedback Rf, drawn as a ⊔ UNDER the body --------------------------
        # The ⊔ rides a horizontal run well below the body bottom (clear of the V−
        # bypass cap the decoupler snaps onto the downward V− stub). Rf sits on that
        # run, oriented so its OUT-side pad is on the RIGHT (toward OUT) and its
        # −IN-side pad on the LEFT (toward −IN), so neither leg crosses the other.
        # The legs ride EXACTLY on the OUT/−IN pin x (the gate sits off the 1.27 grid,
        # so snapping x would tilt them into diagonals → crossings).
        bot_y = by1 + 22.86                       # 18 grid below the body bottom
        right_x = ox                              # vertical below OUT (exact)
        left_x = ix                               # vertical below −IN (exact)
        rf_x = (left_x + right_x) / 2.0           # Rf centered on the run
        # Vertical Device:R at rot 0 is pin1-top/pin2-bottom; rot 90 → pin1 LEFT /
        # pin2 RIGHT, rot 270 → pin1 RIGHT / pin2 LEFT. Orient so OUT-pad is RIGHT.
        rf_rot = 90.0 if m["rf_out_pad"] == "2" else 270.0
        placed[m["rf_ref"]] = ((rf_x, bot_y), rf_rot)
        rf_out_x = rf_x + 3.81                     # OUT pad world x (right)
        rf_inn_x = rf_x - 3.81                     # −IN pad world x (left)
        # OUT net: OUT pin down to the run, across to Rf's OUT pad.
        wires.append(WireSeg(a=(ox, oy), b=(right_x, bot_y), net=m["out_net"]))
        wires.append(WireSeg(a=(right_x, bot_y), b=(rf_out_x, bot_y), net=m["out_net"]))
        # NINV (−IN) net: Rf's −IN pad across to the left leg, up to −IN from below.
        wires.append(WireSeg(a=(rf_inn_x, bot_y), b=(left_x, bot_y), net=m["inn_net"]))
        wires.append(WireSeg(a=(left_x, bot_y), b=(ix, iy), net=m["inn_net"]))

        # --- Input Rin, inline into the −IN row from the LEFT ------------------
        # Rin sits on the −IN row (exactly at −IN's y so the stub is horizontal), its
        # −IN-side pad on the RIGHT (toward −IN), its signal pad on the LEFT (toward
        # V_IN). The Rin stub joins −IN from the left while the feedback leg climbs in
        # from below — they meet AT the −IN pin (a junction, not an overlap).
        rin_y = iy
        rin_x = ix - 11.43                         # 3 grid clear left of −IN
        rin_rot = 270.0 if m["rin_inn_pad"] == "1" else 90.0
        placed[m["rin_ref"]] = ((rin_x, rin_y), rin_rot)
        rin_inn_x = rin_x + 3.81                   # −IN-side pad world x (right)
        rin_in_x = rin_x - 3.81                    # signal pad world x (left)
        wires.append(WireSeg(a=(rin_inn_x, rin_y), b=(ix, iy), net=m["inn_net"]))

        # --- PWR_FLAGs: V± supply pins + the external signal input ------------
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
                ow = pin_outward_unit(part, pad, catalog)
            except Exception:
                ow = (0.0, 1.0)
            power_symbols.append(PowerSym(at=tip, net=net, outward=ow,
                                          lib="power:PWR_FLAG"))
        # V_IN signal input flag, at Rin's signal pad tip (no on-sheet driver).
        if m.get("in_net"):
            power_symbols.append(PowerSym(at=(rin_in_x, rin_y), net=m["in_net"],
                                          outward=(-1.0, 0.0), lib="power:PWR_FLAG"))

        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            power_symbols=power_symbols,
            handled_nets=frozenset({m["out_net"], m["inn_net"]}),
        )


_opamp_inverting: Primitive = register(OpampInvertingPrimitive())
