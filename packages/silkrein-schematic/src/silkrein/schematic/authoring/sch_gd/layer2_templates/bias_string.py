"""bias_string motif — recognize-then-draw (motif-library sprint, Wave 4).

Recognizes a **resistor bias / level-set divider ladder**: a series chain of >=2
``Device:R`` from a fixed supply rail (V+) at the top down to GND at the bottom,
with one or more intermediate TAP nodes feeding the high-impedance bias/threshold
inputs of a comparator/IC. The canonical instances are window-comparator threshold
strings, multi-level voltage detectors, and reference-bias ladders (research note
``design/greenfield/motif_library/research/comparator_reference_bias.md`` §4).

Idiomatic drawing (the textbook bias-string layout): a single VERTICAL resistor
column, the V+ rail glyph at the top, a GND glyph at the bottom, each tap stubbing
horizontally (in pin order) to its IC input pin::

    V+
     |
    [R1]
     +------> IN_HI   (upper tap -> comparator input)
    [R2]
     +------> IN_LO   (lower tap -> comparator input)
    [R3]
     |
    GND

Tier-A Primitive. It overrides the resistor positions into that canonical vertical
column (anchored to the consumer IC's tap pins so the taps stay short wherever the
generic placer put the IC), draws the inter-resistor ladder segments + the tap legs
as wires, and claims ONLY the internal tap nets in ``handled_nets`` — **never GND**
(handed to the power-symbol router, exactly like ``decoupler.py`` / ``rc_lowpass.py``;
claiming GND regresses ERC ``power_pin_not_driven``) and **not the V+ rail** (no
rail glyph is drawn, so the router owns it too).

CRITICAL discriminator vs the existing ``_has_fb_divider`` lever (research note §4):
a feedback divider's tap feeds a regulator **FB** pin and the string's TOP net is
the IC's **own driven output** (the ``regulator_with_fb_and_indicator`` fixture's
Rfb1/Rfb2 sit on ``VOUT``, which carries ``U1``'s output pin and is *not* a named
rail). A bias string's endpoints are a **fixed supply rail** at top and **GND** at
bottom, and the taps feed high-impedance *inputs*. The recognizer therefore requires
the chain's TOP net to be a recognised power rail (``power_symbol_for`` truthy,
non-GND) that carries **no >=3-pin IC pin** — both conditions fail on the fb_divider
topology, so the two motifs are mutually exclusive and this Primitive never steals an
fb_divider fixture.

Recognition is connectivity + role/value heuristics, NOT subgraph isomorphism
(layer2_templates/__init__.py:9). Pins are resolved by **net role**, never by
hardcoded pad numbers (orientation puts each resistor's rail-ward pad up).
"""
from __future__ import annotations

import dataclasses

from .._util import net_ics
from ..ir import LocalLayout, PinRef, WireSeg
from .primitive import Match, Primitive, TemplateContext, register

_GRID_MM = 1.27

_R_SYMS = frozenset({"Device:R", "Device:R_Small", "Device:R_US"})

# Vertical column geometry (multiples of the 1.27mm grid).
_R_PITCH = 10.16   # resistor center-to-center (8 grid): 2.54mm wire between bodies
_GAP = 25.4        # column horizontal offset from the IC tap pins (20 grid)


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


def _is_gnd(net_name: str, power_symbol_for) -> bool:
    return (net_name.strip().upper() == "GND"
            or power_symbol_for(net_name) == "power:GND")


def _is_rail(net_name: str, power_symbol_for) -> bool:
    """A recognised, non-GND supply rail (the bias string's TOP endpoint)."""
    return (power_symbol_for(net_name) is not None
            and not _is_gnd(net_name, power_symbol_for))


class BiasStringPrimitive:
    """Resistor bias / level-set divider ladder drawn as an idiomatic V+ -> GND
    vertical string with horizontal taps to a comparator/IC's bias inputs."""

    name = "bias_string"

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

        def ics_on(net_name: str) -> list[str]:
            # Shared helper (SR-407 step 3). unique=False is REQUIRED here: this
            # counts MEMBERSHIPS, so an IC with two pins on the same net must
            # contribute two entries or the `len(jics) != 1` tap check below
            # silently starts accepting ladders it used to reject.
            return net_ics(net_nodes[net_name], pin_count, parts_by_ref,
                           unique=False)

        def resistors_on(net_name: str) -> list[str]:
            return sorted({r for r, _p in net_nodes[net_name] if is_r(r)})

        out: list[Match] = []

        # Seed from each resistor whose UP pin is a recognised non-GND rail and
        # whose DOWN pin is a plain (non-power) junction node — the top of the
        # ladder. The DISCRIMINATOR vs fb_divider: the rail net must carry NO
        # >=3-pin IC pin (fb_divider's top net is the IC's own output).
        for r_top in sorted(r for r in parts_by_ref if is_r(r)):
            rnets = nets_of(r_top)
            if len(rnets) != 2:
                continue
            rail = next((n for n in rnets if _is_rail(n, power_symbol_for)), None)
            if rail is None:
                continue
            if ics_on(rail):
                continue  # discriminator: a real rail top has no IC pin
            if len(resistors_on(rail)) != 1:
                continue  # ambiguous rail start (shared / multi-string)
            down = next((n for n in rnets if n != rail), None)
            if down is None or power_symbol_for(down) is not None:
                continue

            # Walk the series chain rail -> junctions... -> GND.
            chain = [r_top]              # resistors top->bottom
            junctions = [down]           # net below resistor i
            cur_r = r_top
            cur_down = down
            bottom_net = None
            ok = False
            while True:
                # The junction below cur_r must carry cur_r + exactly one more
                # resistor (a clean series node), plus optional IC tap pins.
                jres = [r for r in resistors_on(cur_down) if r != cur_r]
                if len(jres) != 1:
                    break
                nxt = jres[0]
                if nxt in chain:
                    break  # loop guard
                nnets = nets_of(nxt)
                if len(nnets) != 2:
                    break
                far = next((n for n in nnets if n != cur_down), None)
                if far is None:
                    break
                chain.append(nxt)
                if _is_gnd(far, power_symbol_for):
                    bottom_net = far
                    ok = True
                    break
                if power_symbol_for(far) is not None:
                    break  # hit a rail that isn't GND -> not a clean V+..GND string
                junctions.append(far)
                cur_r, cur_down = nxt, far
                if len(chain) > 24:
                    break  # runaway guard

            if not ok or bottom_net is None or len(chain) < 2:
                continue

            # The internal tap nets are the junction nets (one per inter-resistor
            # node). A bias string taps >=1 of them into a >=3-pin IC INPUT.
            tap_nets = junctions  # len == len(chain) - 1
            taps: list[tuple[str, str, str]] = []  # (net, ic_ref, ic_pad)
            tap_ok = True
            for jn in tap_nets:
                jics = ics_on(jn)
                if not jics:
                    continue
                if len(jics) != 1:
                    tap_ok = False
                    break
                ic = jics[0]
                pad = next((p for r, p in net_nodes[jn] if r == ic), None)
                if pad is None:
                    tap_ok = False
                    break
                taps.append((jn, ic, pad))
            if not tap_ok or not taps:
                continue

            up_nets = [rail] + tap_nets            # net above resistor i
            dn_nets = tap_nets + [bottom_net]      # net below resistor i

            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(taps[0][1], taps[0][2]),
                member_refs=tuple(chain),
                meta={
                    "chain": tuple(chain),
                    "up_nets": tuple(up_nets),
                    "dn_nets": tuple(dn_nets),
                    "tap_nets": tuple(tap_nets),
                    "taps": tuple(taps),     # (net, ic_ref, ic_pad), top->bottom
                    "rail_net": rail,
                    "gnd_net": bottom_net,
                },
            ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        from ...sch.geometry import pin_outward_unit

        m = match.meta
        chain = list(m["chain"])
        taps = list(m["taps"])            # (net, ic_ref, ic_pad), top->bottom
        up_nets = list(m["up_nets"])
        dn_nets = list(m["dn_nets"])
        parts = [ctx.part_at.get(r) for r in chain]
        if any(p is None for p in parts):
            return LocalLayout()

        # Tap pin geometry: every tap pin must point horizontally (the canonical
        # left/right column). Bail (safe no-op) on a vertical-pin consumer.
        pin_xy: dict[str, tuple[float, float]] = {}
        outward_x = None
        for net, ic, pad in taps:
            w = ctx.pin_world(ic, pad)
            if w is None:
                return LocalLayout()
            ic_part = ctx.part_at.get(ic)
            try:
                ox, oy = pin_outward_unit(ic_part, pad, ctx.catalog)
            except Exception:
                return LocalLayout()
            if abs(ox) < abs(oy):
                return LocalLayout()  # vertical pin — not our column shape
            sx = 1.0 if ox >= 0 else -1.0
            if outward_x is None:
                outward_x = sx
            elif sx != outward_x:
                return LocalLayout()  # taps on different edges — bail
            pin_xy[net] = (w[0], w[1])

        if outward_x is None:
            return LocalLayout()

        # Column x = GAP outboard of the tap pins; knee_x halfway for the L-legs.
        pin_ref_x = min(p[0] for p in pin_xy.values()) if outward_x < 0 \
            else max(p[0] for p in pin_xy.values())
        col_x = _snap(pin_ref_x + outward_x * _GAP)
        knee_x = _snap((col_x + pin_ref_x) / 2.0)

        # Vertical placement: center the tapped junctions on the tap pins so the
        # legs stay short. mean(junction y) == mean(tap pin y).
        n = len(chain)
        j_count = n - 1
        avg_pin_y = sum(p[1] for p in pin_xy.values()) / len(pin_xy)
        y0 = _snap(avg_pin_y - _R_PITCH * j_count / 2.0)
        centers = [(col_x, _snap(y0 + i * _R_PITCH)) for i in range(n)]

        # Orient each resistor (rot 0/180) so its UP-net pad sits at the top.
        placed: dict[str, tuple[tuple[float, float], float]] = {}
        up_pad_y: list[float] = []
        dn_pad_y: list[float] = []
        for i, ref in enumerate(chain):
            cx, cy = centers[i]
            rot, up_w, dn_w = self._orient_vertical(
                parts[i], (cx, cy), up_nets[i], dn_nets[i], ctx,
                pad_of=self._pad_on(ctx, ref))
            placed[ref] = ((cx, cy), rot)
            up_pad_y.append(up_w[1])
            dn_pad_y.append(dn_w[1])

        wires: list[WireSeg] = []
        # Inter-resistor ladder segments (each is one tap net): R[i].down -> R[i+1].up.
        for i in range(n - 1):
            net = dn_nets[i]
            wires.append(WireSeg(a=(col_x, dn_pad_y[i]),
                                 b=(col_x, up_pad_y[i + 1]), net=net))

        # Tap legs: junction midpoint -> knee_x -> pin y -> pin tip (pin order).
        handled = set()
        for net, ic, pad in taps:
            px, py = pin_xy[net]
            i = dn_nets.index(net)
            jy = _snap((dn_pad_y[i] + up_pad_y[i + 1]) / 2.0)
            wires.append(WireSeg(a=(col_x, jy), b=(knee_x, jy), net=net))
            wires.append(WireSeg(a=(knee_x, jy), b=(knee_x, _snap(py)), net=net))
            wires.append(WireSeg(a=(knee_x, _snap(py)), b=(_snap(px), _snap(py)), net=net))
            handled.add(net)

        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            handled_nets=frozenset(handled),
        )

    @staticmethod
    def _pad_on(ctx, ref):
        """ref -> {net_name: pad} for the part's pins (by membership)."""
        out = {}
        for net in getattr(ctx.circuit, "nets", []):
            for r, p in net.nodes:
                if r == ref:
                    out[net.name] = p
        return out

    def _orient_vertical(self, part, center, up_net, dn_net, ctx, pad_of):
        """Place ``part`` vertically (rot 0/180) so its ``up_net`` pad is at the
        top. Pins resolved by net role. Returns (rot, up_pad_world, dn_pad_world)."""
        from ...sch.geometry import pin_world_position
        up_pad = pad_of.get(up_net)
        dn_pad = pad_of.get(dn_net)
        best = None
        for rot in (0.0, 180.0):
            trial = dataclasses.replace(part, at_mm=(center[0], center[1]),
                                        rotation_deg=rot)
            try:
                uw = pin_world_position(trial, up_pad, ctx.catalog)
                dw = pin_world_position(trial, dn_pad, ctx.catalog)
            except Exception:
                continue
            score = uw[1] - dw[1]   # negative is good (up pad visually higher)
            if best is None or score < best[0]:
                best = (score, rot, uw, dw)
        if best is None:
            return 0.0, (center[0], center[1] - 3.81), (center[0], center[1] + 3.81)
        return best[1], (best[2][0], best[2][1]), (best[3][0], best[3][1])


_bias_string: Primitive = register(BiasStringPrimitive())
