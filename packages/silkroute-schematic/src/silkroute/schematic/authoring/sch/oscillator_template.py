"""Literal-copy template emitter for the crystal-oscillator motif.

The general autoplacer + per-net router cannot reproduce the hand-wired
oscillator (crystal bridging two MCU OSC pins, a load cap on each leg to
GND): the two legs must route disjoint past the decoupler, and per-net
MST routing over the canonical ~27 mm crystal distance rakes the pin
field. So we don't route it — we LITERALLY COPY the geometry of the
hand-authored ``crystal_load_caps`` reference: the crystal + two load
caps go at fixed positions and the XTAL_IN / XTAL_OUT nets are emitted as
the reference's exact wire segments + junctions. The reference is
rake-free and ERC-clean by construction, so the copy is too.

The group is RIGID; the only freedom is the group's orientation. Every
canonical coordinate is expressed in a frame ``(outward,
toward_XTAL_IN)`` and reconstructed in the chip's actual OSC-pin frame —
which may be a reflection as well as a rotation. To stay correct under a
reflection, each part is placed by SOLVING for the (origin, rotation)
that lands its two pins on their mapped target coords, rather than by
adding a rotation angle. KiCad rotations are proper, but a 2-pin part's
pin pair is collinear, so a reflected target is still reachable by a
plain rotation.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from silkroute.core.authoring.pcb.spec_model import CircuitSpec, PartSpec
from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for
from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog

from .crystal_predicate import is_crystal
from .geometry import pin_outward_unit, rotate_2d

# ---- reference geometries (literal copies of hand_wired layouts) ----
# Two arrangements, selected by how the chip's OSC pins are separated:
#   * CANONICAL (crystal_load_caps) — OSC pins separated VERTICALLY (pins
#     on a left/right chip edge): crystal vertical, load caps beside the
#     legs toward the chip.
#   * ROTATED (crystal_rotated) — OSC pins separated HORIZONTALLY (pins on
#     a top/bottom edge): crystal horizontal, load caps hang BELOW it with
#     GND pointing down.
# Each is expressed in its own ``(u=outward, w=toward-XTAL_IN)`` frame and
# reconstructed in the chip's actual OSC-pin frame by :func:`emit_oscillator`.
# A single frame-rotation can't cover both because the caps sit on opposite
# sides of the crystal relative to outward (toward-chip vs away-from-chip),
# so we keep both literal copies and pick the matching one.


@dataclass(frozen=True)
class _OscRef:
    mp: tuple[float, float]              # OSC-pin midpoint
    u: tuple[float, float]               # outward (chip → oscillator)
    w: tuple[float, float]               # toward-XTAL_IN pin
    crystal_in: tuple[float, float]
    crystal_out: tuple[float, float]
    cap_in_sig: tuple[float, float]
    cap_in_gnd: tuple[float, float]
    cap_out_sig: tuple[float, float]
    cap_out_gnd: tuple[float, float]
    xtal_in_wires: tuple
    xtal_out_wires: tuple
    junctions: tuple


_CANONICAL = _OscRef(
    mp=(124.46, 93.98),
    u=(-1.0, 0.0),       # outward = -X
    w=(0.0, -1.0),       # toward XTAL_IN = -Y (U1.5 is the -Y pin)
    # Crystal sits 10.16 mm (8 grid units) outward from the OSC-pin midpoint —
    # within the 12 mm critical_attach_far threshold. Load caps are on the far
    # (outer) side of the crystal, not between the crystal and the MCU, so the
    # crystal can sit adjacent to the pin column without the caps blocking it.
    crystal_in=(114.30, 90.17),
    crystal_out=(114.30, 97.79),
    cap_in_sig=(111.76, 90.17),
    cap_in_gnd=(104.14, 90.17),
    cap_out_sig=(111.76, 97.79),
    cap_out_gnd=(104.14, 97.79),
    # F1 (Phase B): each XTAL leg leaves its OSC pin AT THAT PIN'S OWN ROW, runs
    # outward to a free column (121.92, two grid steps left of the pin column at
    # 124.46 and clear of the crystal body at 114.30), and only THEN jogs the one
    # grid step to the crystal row. The earlier 3-segment form jogged vertically
    # ON the pin column (124.46) from the OSC pin to the crystal row — which is the
    # ADJACENT pin's row (a no-connect: U1.4 above XTAL_IN, U1.7 below XTAL_OUT),
    # so the leg's corner landed on an NC pin → KiCad ``no_connect_connected`` ERC.
    # Escaping at the pin's own row first keeps the leg off the pin-tip column.
    xtal_in_wires=(
        ((124.46, 92.71), (121.92, 92.71)),
        ((121.92, 92.71), (121.92, 90.17)),
        ((121.92, 90.17), (114.30, 90.17)),
        ((114.30, 90.17), (111.76, 90.17)),
    ),
    xtal_out_wires=(
        ((124.46, 95.25), (121.92, 95.25)),
        ((121.92, 95.25), (121.92, 97.79)),
        ((121.92, 97.79), (114.30, 97.79)),
        ((114.30, 97.79), (111.76, 97.79)),
    ),
    junctions=((111.76, 90.17), (111.76, 97.79)),
)

# crystal_rotated/hand_wired: chip rotated 90°, OSC pins (U1.5/U1.6) on the
# bottom edge, crystal horizontal below, load caps below it, GND down.
#
# EXP-3 tighter motif: the crystal sits 10.16 mm (8 grid units) outward
# from the OSC-pin tips — INSIDE the 12 mm critical_attach_far threshold —
# instead of the old 13.97 mm (which left both XTAL legs ~14 mm from the
# pin and tripped 2 oscillator HARDs). The wire bus that fans the two
# legs out to the load caps is correspondingly lifted from u=7.62 to
# u=3.81 below the pin tips, keeping the rake-free disjoint-leg routing.
# The OSC pin tips are at u=0; the chip body is ABOVE them (negative u),
# so a u=3.81 bus stays well clear of the body. Load caps stay outboard
# (away from the crystal) so they don't crowd the now-closer crystal.
_ROTATED = _OscRef(
    mp=(110.49, 106.68),
    u=(0.0, 1.0),        # outward = +Y (oscillator below the chip)
    w=(-1.0, 0.0),       # toward XTAL_IN = -X (U1.5 is the -X pin)
    # Crystal shifted toward the XTAL_OUT side so the XTAL_IN crystal pin
    # sits directly under its OSC pin: the XTAL_IN leg then drops STRAIGHT
    # DOWN with no leftward horizontal run that would cross the chip's GND
    # power-symbol landing band (which bumps the Cvcc GND up into a dense
    # cluster). crystal_in is at the XTAL_IN OSC-pin column (u-offset 0);
    # crystal_out is 7.62 mm to the XTAL_OUT side (one short horizontal).
    crystal_in=(109.22, 116.84),
    crystal_out=(116.84, 116.84),
    # Load caps hang STRAIGHT DOWN from the crystal pins (not splayed
    # outboard). Cap sig pin sits 5.08 mm below its crystal pin; GND below.
    cap_in_sig=(109.22, 121.92),
    cap_in_gnd=(109.22, 129.54),
    cap_out_sig=(116.84, 121.92),
    cap_out_gnd=(116.84, 129.54),
    # Scope A (2026-06-08): the XTAL_OUT leg must JOG ABOVE the crystal body, not
    # at its pin row. The OSC pins are 2.54 mm apart (pin5 @109.22, pin6 @111.76) but
    # the crystal pins are 7.62 mm apart (crystal_out @116.84), so the XTAL_OUT leg
    # needs one horizontal run to splay out to the crystal_out column. Routing that
    # run at the crystal ROW (y=116.84) — or even one grid above (y=114.30, the body's
    # top EDGE) — drove it THROUGH / ALONG Y1's body (a wire_through_own_body that the
    # wire-hygiene reroute then detoured into a box crossing the chip's GND power-stub
    # — the crystal_rotated lethal-wire residual). The crystal body spans the pin row
    # ±2.54 mm (y 114.30..119.38), so the jog must clear y=114.30. Jog at y=111.76
    # (u=5.08, two grid below the pin row): ABOVE the crystal body top (114.30) and
    # BELOW the chip's GND escape band (which lands ~y=109.22 just under the pins) —
    # clear of both. Then drop STRAIGHT DOWN the crystal_out column (x=116.84, at the
    # crystal's outer pin tip, outside the body) through crystal_out to cap_out.
    # XTAL_IN is already straight-down (pin5 column == crystal_in column) — no jog.
    xtal_in_wires=(
        ((109.22, 106.68), (109.22, 116.84)),
        ((109.22, 116.84), (109.22, 121.92)),
    ),
    xtal_out_wires=(
        ((111.76, 106.68), (111.76, 111.76)),   # pin6 down to the jog band
        ((111.76, 111.76), (116.84, 111.76)),   # jog RIGHT, ABOVE the crystal body
        # The drop down the crystal_out column must be SPLIT at the crystal
        # pin tip (116.84, 116.84) — exactly like xtal_in_wires — so the wire
        # ENDS at the pin (a connection) instead of passing through it
        # mid-segment, which the boundary scorer counts as a LETHAL
        # wire_through_foreign_pin (caught by test_rotated_osc_drawn_not_
        # labeled after Scope A's 54e1945 rewrote this leg unsplit).
        ((116.84, 111.76), (116.84, 116.84)),   # down to the crystal_out pin tip
        ((116.84, 116.84), (116.84, 121.92)),   # pin tip down to cap_out
    ),
    junctions=((109.22, 116.84), (116.84, 116.84)),
)


@dataclass(frozen=True)
class OscillatorMotif:
    chip_ref: str
    xtal_in_pin: str
    xtal_out_pin: str
    xtal_in_net: str
    xtal_out_net: str
    crystal_ref: str
    crystal_in_pad: str
    crystal_out_pad: str
    cap_in_ref: str
    cap_in_sig_pad: str
    cap_in_gnd_pad: str
    cap_out_ref: str
    cap_out_sig_pad: str
    cap_out_gnd_pad: str
    # --- SR-395 variants (defaults keep every pre-SR-395 construction site valid) ---
    # Series damping R in the XTAL_OUT leg (RP2040-style 1k): the chip's OSC_OUT
    # pin sits on ``damp_chip_net``; ``xtal_out_net`` stays the CRYSTAL-side net
    # (detection is crystal-driven). All four fields set together or not at all.
    damp_r_ref: Optional[str] = None
    damp_r_chip_pad: Optional[str] = None
    damp_r_xtal_pad: Optional[str] = None
    damp_chip_net: Optional[str] = None
    # 32.768 kHz LSE pair, tagged when the chip's osc pin NAMES are the 32 kHz
    # family (OSC32_IN/XIN32/XL1/…). Metadata only — the drawing is identical;
    # future consumers (per-domain lint, HSE-vs-LSE arbitration) key on it.
    lse: bool = False


@dataclass(frozen=True)
class OscillatorEmission:
    positions: dict[str, tuple[tuple[float, float], float]]
    wires: list[tuple[tuple[float, float], tuple[float, float]]]
    junctions: list[tuple[float, float]]
    handled_nets: set[str]


def _passive_lib_id(part: PartSpec) -> str:
    """The lib_id a two-pin passive will actually be EMITTED with (SR-492).

    ``PartSpec.symbol`` is ``Optional[str]`` and defaults to ``None`` — the
    schematic writer resolves the real symbol from the ref + footprint at emit
    time (``C3`` on an 0402 becomes ``Device:C``). Feeding the raw ``None``
    into the symbol catalog raised ``TypeError: argument of type 'NoneType' is
    not iterable``, so ANY spec with an unsymboled load cap on a crystal net
    crashed the whole build. Resolve the same default the writer will, so the
    recognizer reasons about the symbol that actually gets emitted.

    Only for the two-pin passives in a leg. The CHIP-side helpers below keep
    their deliberate DON'T-FIRE posture on a missing symbol: a placeholder
    connector symbol has no meaningful pin names to match roles against.
    """
    return part.symbol or default_symbol_for(part.ref, part.footprint)


def _pin_count(part: Optional[PartSpec], catalog: SymbolCatalog) -> int:
    if part is None or not part.symbol:
        return 0
    try:
        return len(catalog.pin_numbers(part.symbol))
    except Exception:
        return 0


def _is_crystal(ref: str, part: Optional[PartSpec]) -> bool:
    if part is None:
        return False
    return is_crystal(ref, part.symbol, part.value)


def _is_gnd(name: str) -> bool:
    return (name or "").upper() in ("GND", "GNDA", "AGND", "VSS")


#: The 32.768 kHz (LSE) osc-pin spellings — SR-385's vocabulary lists them under
#: the one ``osc`` role; the 32 kHz *distinction* lives here because it is an
#: oscillator-family concern (HSE-vs-LSE tagging), not a role.
_LSE_PIN_NAMES = frozenset({
    "OSC32_IN", "OSC32_OUT", "XIN32", "XOUT32", "XL1", "XL2",
})


def _is_lse_pin_pair(chip: Optional[PartSpec], pin_a: str, pin_b: str,
                     catalog: SymbolCatalog) -> bool:
    """True when BOTH chip osc-pin NAMES are 32 kHz-family spellings.

    Uses the SR-385 shared normalizer (overbar + slash handling) so a
    multiplexed ``XL1/GPIO0`` still tags. Placeholder symbols without pin
    names never tag — same DON'T-FIRE posture as the role table."""
    if chip is None or not chip.symbol:
        return False
    from silkroute.core.authoring.sch.pin_roles import normalize_pin_segments
    try:
        names_a = normalize_pin_segments(catalog.pin_name(chip.symbol, pin_a))
        names_b = normalize_pin_segments(catalog.pin_name(chip.symbol, pin_b))
    except Exception:
        return False
    return (any(n in _LSE_PIN_NAMES for n in names_a)
            and any(n in _LSE_PIN_NAMES for n in names_b))


def _signal_pads(pad_nets, gnd_nets) -> list[str]:
    """The crystal's resonator pads: every pad that is not a grounded case pad.

    A four-pad can (``Device:Crystal_GND24``) bonds two pads to its lid (SR-3000).
    A third pad on any other net is not a case pad, so the caller sees three
    signal pads and declines; an unconnected case pad is dropped too."""
    if len(pad_nets) == 2:
        return [pad for pad, _net in pad_nets]
    return [pad for pad, net in pad_nets if net is not None and net not in gnd_nets]


def detect_oscillator_motifs(
    circuit: CircuitSpec, catalog: SymbolCatalog,
) -> list[OscillatorMotif]:
    """Find crystal oscillators: a crystal with two signal pins (any further
    pin is a grounded case pad, SR-3000), each on a
    net shared with a multi-pin chip pin AND a 2-pin cap whose other pin
    is GND; both legs reach the same chip."""
    parts_by_ref = {p.ref: p for p in circuit.parts}
    nodes_by_net = {n.name: list(n.nodes) for n in circuit.nets}
    gnd_nets = {n.name for n in circuit.nets if _is_gnd(n.name)}

    def _net_of(ref: str, pad: str) -> Optional[str]:
        for n in circuit.nets:
            if (ref, pad) in n.nodes:
                return n.name
        return None

    out: list[OscillatorMotif] = []
    for p in circuit.parts:
        if not _is_crystal(p.ref, p):
            continue
        try:
            pads = catalog.pin_numbers(p.symbol)
        except Exception:
            continue
        pads = _signal_pads([(pad, _net_of(p.ref, pad)) for pad in pads], gnd_nets)
        if len(pads) != 2:
            continue
        pa, pb = pads[0], pads[1]
        na, nb = _net_of(p.ref, pa), _net_of(p.ref, pb)
        if na is None or nb is None or na == nb:
            continue

        def _leg(net_name):
            chip = cap_ref = cap_sig = cap_gnd = None
            for (r, pad) in nodes_by_net.get(net_name, []):
                if r == p.ref:
                    continue
                part = parts_by_ref.get(r)
                if part is None:
                    continue
                if _pin_count(part, catalog) >= 3:
                    chip = (r, pad)
                elif r[:1] in ("C", "c"):
                    try:
                        pins = catalog.pin_numbers(_passive_lib_id(part))
                    except Exception:
                        continue
                    others = [pp for pp in pins if pp != pad]
                    if others and _net_of(r, others[0]) in gnd_nets:
                        cap_ref, cap_sig, cap_gnd = r, pad, others[0]
            return chip, cap_ref, cap_sig, cap_gnd

        def _leg_through_r(net_name):
            """SR-395 damping-R: no chip on the crystal-side net — exactly ONE
            2-pin R whose OTHER net carries the chip pin (RP2040's 1k in the
            XTAL_OUT leg). Returns ``(chip, r_info)`` where ``r_info`` is
            ``(r_ref, r_xtal_pad, r_chip_pad, chip_net)``, or ``(None, None)``.
            Two Rs, an R into a non-chip net, or an R sharing the crystal's
            OTHER net (a 1M feedback R — parallels the crystal, not in series)
            all decline the through-R reading."""
            rs = []
            for (r, pad) in nodes_by_net.get(net_name, []):
                part = parts_by_ref.get(r)
                if r == p.ref or part is None:
                    continue
                if r[:1] in ("R", "r") and _pin_count(part, catalog) == 2:
                    rs.append((r, pad, part))
            if len(rs) != 1:
                return None, None
            r_ref, r_xtal_pad, part = rs[0]
            others = [pp for pp in catalog.pin_numbers(part.symbol)
                      if pp != r_xtal_pad]
            if len(others) != 1:
                return None, None
            far_net = _net_of(r_ref, others[0])
            if far_net is None or far_net in (na, nb) or far_net in gnd_nets:
                return None, None
            chip = None
            for (r, pad) in nodes_by_net.get(far_net, []):
                if _pin_count(parts_by_ref.get(r), catalog) >= 3:
                    chip = (r, pad)
            if chip is None:
                return None, None
            return chip, (r_ref, r_xtal_pad, others[0], far_net)

        chip_a, capr_a, sig_a, gnd_a = _leg(na)
        chip_b, capr_b, sig_b, gnd_b = _leg(nb)
        if not (capr_a and capr_b):
            continue

        damp = None
        damp_on_a = False
        if chip_a and not chip_b:
            chip_b, damp = _leg_through_r(nb)   # R in the B leg
        elif chip_b and not chip_a:
            chip_a, damp = _leg_through_r(na)   # R in the A leg
            damp_on_a = damp is not None
        if not (chip_a and chip_b):
            continue
        if chip_a[0] != chip_b[0]:
            continue

        # leg A == XTAL_IN (crystal pad pa on net na). The damping R, when
        # present, defines XTAL_OUT (the MCU drives the crystal through it:
        # R sits MCU-side of XOUT) — swap so the R leg is always leg B.
        if damp_on_a:
            (chip_a, capr_a, sig_a, gnd_a, na, pa), (chip_b, capr_b, sig_b, gnd_b, nb, pb) = \
                (chip_b, capr_b, sig_b, gnd_b, nb, pb), (chip_a, capr_a, sig_a, gnd_a, na, pa)

        lse = _is_lse_pin_pair(parts_by_ref.get(chip_a[0]), chip_a[1],
                               chip_b[1], catalog)
        out.append(OscillatorMotif(
            chip_ref=chip_a[0],
            xtal_in_pin=chip_a[1], xtal_out_pin=chip_b[1],
            xtal_in_net=na, xtal_out_net=nb,
            crystal_ref=p.ref, crystal_in_pad=pa, crystal_out_pad=pb,
            cap_in_ref=capr_a, cap_in_sig_pad=sig_a, cap_in_gnd_pad=gnd_a,
            cap_out_ref=capr_b, cap_out_sig_pad=sig_b, cap_out_gnd_pad=gnd_b,
            damp_r_ref=damp[0] if damp else None,
            damp_r_xtal_pad=damp[1] if damp else None,
            damp_r_chip_pad=damp[2] if damp else None,
            damp_chip_net=damp[3] if damp else None,
            lse=lse,
        ))
    return out


def _quantize_outward(ox: float, oy: float) -> tuple[float, float]:
    if abs(ox) >= abs(oy):
        return (1.0 if ox >= 0 else -1.0, 0.0)
    return (0.0, 1.0 if oy >= 0 else -1.0)


def _place_part_from_pins(
    symbol: str, catalog: SymbolCatalog,
    pad_a: str, target_a: tuple[float, float],
    pad_b: str, target_b: tuple[float, float],
) -> Optional[tuple[tuple[float, float], float]]:
    """Solve (origin, rotation∈{0,90,180,270}) so the part's ``pad_a``
    lands on ``target_a`` and ``pad_b`` on ``target_b``. World pin =
    origin + rotate_2d(lx, -ly, rot) (matching _pin_world_position), so
    the A→B vector fixes the rotation and pad_a then fixes the origin.
    Robust to a reflected target frame: a 2-pin part's pins are
    collinear, so the reflected pair is still a plain rotation."""
    try:
        la = catalog.pin_local(symbol, pad_a)
        lb = catalog.pin_local(symbol, pad_b)
    except Exception:
        return None
    # Try each proper rotation; place pad_a exactly on target_a, then keep
    # the one where pad_b also lands on target_b. Trying all four avoids
    # any sign/convention assumption about rotate_2d (computing the angle
    # analytically got it 180 deg wrong because rotate_2d's sense differs
    # from atan2's). A 2-pin part's pins are collinear, so a reflected
    # target frame is still reachable by one of the four rotations.
    for rot in (0.0, 90.0, 180.0, 270.0):
        rax, ray = rotate_2d(la[0], -la[1], rot)
        origin = (target_a[0] - rax, target_a[1] - ray)
        rbx, rby = rotate_2d(lb[0], -lb[1], rot)
        pb = (origin[0] + rbx, origin[1] + rby)
        if abs(pb[0] - target_b[0]) < 0.05 and abs(pb[1] - target_b[1]) < 0.05:
            return (origin, rot)
    return None


def _leg_from_pin(ref: _OscRef, leg, pin, mt):
    """``leg`` in world coordinates, its first point on the chip's ``pin``.

    The references were drawn for OSC pins one pin pitch (2.54 mm) apart. Pins
    further apart (RP2040 XIN / XOUT, 10.16 mm) would leave the leg starting at
    a point with no pin on it, so the CANONICAL leg escapes along the pin's own
    row and takes its jog from there (SR-3000). ROTATED has no free row to jog on:
    ``None`` (decline) when its pins do not fit."""
    wires = [(mt(a), mt(b)) for (a, b) in leg]
    (a, b), jog = wires[0], wires[1]
    # On the grid the frame's own midpoint was snapped to; a chip still off it
    # (the sheet is snapped before this runs) keeps the reference's leg.
    pin = (round(pin[0] / 1.27) * 1.27, round(pin[1] / 1.27) * 1.27)
    if abs(a[0] - pin[0]) < 0.05 and abs(a[1] - pin[1]) < 0.05:
        return wires
    if ref is _ROTATED:
        return None
    # ``b`` shifted onto the pin's row: same outward distance, the pin's row.
    if abs(a[1] - b[1]) < 1e-6:
        if abs(a[0] - pin[0]) >= 0.05:
            return None
        knee = (b[0], pin[1])
    else:
        if abs(a[1] - pin[1]) >= 0.05:
            return None
        knee = (pin[0], b[1])
    if knee == jog[1]:                        # the pin is on the crystal's row
        return [(pin, knee), *wires[2:]]
    return [(pin, knee), (knee, jog[1]), *wires[2:]]


def _case_pad_on_wire(motif, symbol, crystal, catalog, wires) -> bool:
    """True when a grounded case pad's tip lands on one of the XTAL legs (the
    ROTATED frame with the case pads turned towards the chip): the drawing would
    short that leg to GND, so the template declines (SR-3000)."""
    (ox, oy), rot = crystal
    for pad in catalog.pin_numbers(symbol):
        if pad in (motif.crystal_in_pad, motif.crystal_out_pad):
            continue
        lx, ly = catalog.pin_local(symbol, pad)
        dx, dy = rotate_2d(lx, -ly, rot)
        x, y = ox + dx, oy + dy
        for (ax, ay), (bx, by) in wires:
            if (min(ax, bx) - 0.05 <= x <= max(ax, bx) + 0.05
                    and min(ay, by) - 0.05 <= y <= max(ay, by) + 0.05):
                return True
    return False


def emit_oscillator(
    motif: OscillatorMotif,
    chip_part: PartSpec,
    catalog: SymbolCatalog,
    pin_world: Callable[[str, str], Optional[tuple[float, float]]],
    symbol_of: Callable[[str], Optional[str]],
) -> Optional[OscillatorEmission]:
    """Place the crystal + load caps and emit the XTAL net wires as a
    rigid copy of the reference, mapped into the chip's actual OSC-pin
    frame. ``symbol_of(ref)`` resolves a part's lib symbol. Returns
    ``None`` if the OSC pins or part symbols can't be resolved."""
    p_in = pin_world(motif.chip_ref, motif.xtal_in_pin)
    p_out = pin_world(motif.chip_ref, motif.xtal_out_pin)
    if p_in is None or p_out is None:
        return None
    try:
        ox, oy = pin_outward_unit(chip_part, motif.xtal_in_pin, catalog)
    except Exception:
        ox, oy = (-1.0, 0.0)
    out_dir = _quantize_outward(ox, oy)
    # Pick the reference whose crystal axis matches the OSC-pin separation:
    # outward HORIZONTAL (pins on a left/right edge, separated vertically) →
    # CANONICAL (crystal vertical); outward VERTICAL (pins on a top/bottom
    # edge, separated horizontally) → ROTATED (crystal horizontal, caps
    # below, GND down). The two can't share one frame-rotation because their
    # caps sit on opposite sides of the crystal relative to outward.
    ref = _ROTATED if abs(out_dir[1]) > abs(out_dir[0]) else _CANONICAL

    # Snap the OSC-pin midpoint to the 1.27 grid. Reference coords are all
    # on the 1.27 grid at integer (u, w) offsets from ref.mp, so with an
    # on-grid mp and EXACT unit-axis frame vectors, _mt lands every coord
    # back on the grid with the spacing preserved EXACTLY — no per-coord
    # snap (which would independently round the two crystal pins and break
    # their 7.62 mm pitch, leaving a pin off its wire).
    mp = (round((p_in[0] + p_out[0]) / 2.0 / 1.27) * 1.27,
          round((p_in[1] + p_out[1]) / 2.0 / 1.27) * 1.27)
    # toward XTAL_IN pin — quantized to an EXACT unit axis (the two OSC pins
    # are separated perpendicular to outward, so this is ±a unit axis;
    # quantizing removes float noise that would shear _mt).
    in_dir = _quantize_outward(p_in[0] - mp[0], p_in[1] - mp[1])

    def _mt(c: tuple[float, float]) -> tuple[float, float]:
        """Reference world coord → actual world coord via the (outward,
        toward-IN) frame (rotation and/or reflection). Exact, on-grid —
        single source of truth for BOTH part pin targets and wire
        endpoints so a part's pins land exactly on its wires."""
        dx, dy = (c[0] - ref.mp[0], c[1] - ref.mp[1])
        u = dx * ref.u[0] + dy * ref.u[1]
        w = dx * ref.w[0] + dy * ref.w[1]
        return (mp[0] + u * out_dir[0] + w * in_dir[0],
                mp[1] + u * out_dir[1] + w * in_dir[1])

    sym_y = symbol_of(motif.crystal_ref)
    sym_ci = symbol_of(motif.cap_in_ref)
    sym_co = symbol_of(motif.cap_out_ref)
    if not (sym_y and sym_ci and sym_co):
        return None

    # SR-395 damping R: supported in the CANONICAL frame only — its XTAL_OUT
    # leg has an exactly-7.62 mm straight run ((121.92,97.79)→(114.30,97.79))
    # that the R body replaces, pads landing on both run ends. The ROTATED
    # frame has no 7.62 mm straight section on that leg (5.08 mm drops and
    # jogs), so a rotated chip with a damping R falls back to the generic
    # pipeline — honest decline, not a squeezed drawing.
    if motif.damp_r_ref is not None and ref is _ROTATED:
        return None

    # Place each part by solving for the (origin, rotation) that lands
    # its two pins on their (snapped) target coords — correct under a
    # reflected frame, which a fixed rotation angle would get wrong.
    crystal = _place_part_from_pins(
        sym_y, catalog,
        motif.crystal_in_pad, _mt(ref.crystal_in),
        motif.crystal_out_pad, _mt(ref.crystal_out))
    cap_in = _place_part_from_pins(
        sym_ci, catalog,
        motif.cap_in_sig_pad, _mt(ref.cap_in_sig),
        motif.cap_in_gnd_pad, _mt(ref.cap_in_gnd))
    cap_out = _place_part_from_pins(
        sym_co, catalog,
        motif.cap_out_sig_pad, _mt(ref.cap_out_sig),
        motif.cap_out_gnd_pad, _mt(ref.cap_out_gnd))
    if crystal is None or cap_in is None or cap_out is None:
        return None

    in_wires = _leg_from_pin(ref, ref.xtal_in_wires, p_in, _mt)
    out_wires = _leg_from_pin(ref, ref.xtal_out_wires, p_out, _mt)
    if in_wires is None or out_wires is None:
        return None

    positions = {
        motif.crystal_ref: crystal,
        motif.cap_in_ref: cap_in,
        motif.cap_out_ref: cap_out,
    }
    handled = {motif.xtal_in_net, motif.xtal_out_net}

    if motif.damp_r_ref is not None:
        # The R replaces the leg's 7.62 mm horizontal run: chip pad at the
        # run's chip end, crystal pad at the crystal_out pin tip (pin-tip
        # meeting — KiCad connects touching pin ends; netlist-equiv gates it).
        sym_r = symbol_of(motif.damp_r_ref)
        if not sym_r:
            return None
        r_chip_t = _mt((121.92, 97.79))
        r_xtal_t = _mt((114.30, 97.79))
        damp_r = _place_part_from_pins(
            sym_r, catalog,
            motif.damp_r_chip_pad, r_chip_t,
            motif.damp_r_xtal_pad, r_xtal_t)
        if damp_r is None:
            return None
        positions[motif.damp_r_ref] = damp_r
        # Drop the run segment the R body now occupies; keep the rest.
        out_wires = [w for w in out_wires if w != (r_chip_t, r_xtal_t)]
        handled.add(motif.damp_chip_net)

    wires = in_wires + out_wires
    if _case_pad_on_wire(motif, sym_y, crystal, catalog, wires):
        return None
    junctions = [_mt(j) for j in ref.junctions]
    return OscillatorEmission(
        positions=positions,
        wires=wires,
        junctions=junctions,
        handled_nets=handled,
    )
