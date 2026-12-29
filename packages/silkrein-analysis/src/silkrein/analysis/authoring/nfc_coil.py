"""An NFC / HF RFID coil from its outline: inductance, resistance, Q, tuning capacitor.

At 13.56 MHz a wavelength is 22 m, so a card-sized coil is an inductor and not
an antenna to field-solve: its inductance is arithmetic. Two methods that share
nothing are run and must agree:

* **partial inductances** (Greenhouse): the self term of every straight side plus
  the mutual of every parallel pair, on the actual spiral, any aspect ratio;
* **current sheet** (Mohan et al., 1999): one closed form of the turn count,
  mean diameter and fill for a square, scaled to the coil's aspect ratio by the
  textbook formula of a single rectangular loop.

Mohan's *modified Wheeler* is reported beside them and does not vote: it is
fitted to on-chip spirals, and on a hollow coil of a few turns (fill under about
0.1, which is what an NFC tag is) it reads 10-15 % low.

Resistance is copper alone: skin depth on one face of the trace, no crowding from
the neighbouring turn. So Q is an upper bound. A battery, a shield or a PCB
ground plane near the coil lowers L and Q a lot and is not modelled.
"""
from __future__ import annotations

import itertools
import math
import uuid
from pathlib import Path
from typing import Any

from silkrein.core import sexpr

__all__ = ["coil_figures", "design_nfc_coil", "emit_coil_board", "spiral_path"]

MU0 = 4e-7 * math.pi
RHO_CU = 1.724e-8                       # ohm m, annealed copper at 20 C
F_NFC_HZ = 13.56e6
#: The two methods must agree this well or no figure is returned.
MAX_DISAGREE_PCT = 5.0
#: Least open middle, as a fraction of the short side: flux has to get through.
MIN_OPENING_FRAC = 0.2
#: Accepted ranges: outside them a caller has the wrong unit, not an odd coil.
_RANGES = {"f0_hz": (1e6, 30e6, "hertz"), "copper_um": (5.0, 210.0, "micrometres"),
           "chip_cap_pf": (1.0, 2000.0, "picofarads"), "l_uh": (0.01, 100.0, "microhenries"),
           "c_stray_pf": (0.0, 200.0, "picofarads")}
#: Past this much of the wavelength the winding is no longer a lumped inductor.
_LUMPED_FRAC = 0.1
_GENERATOR = "silkrein_nfc_coil"
_EDGE_MM = 0.5
_VIA_PAD_MM, _VIA_DRILL_MM = 0.6, 0.3
_NS = uuid.UUID("7c000000-0000-0000-0000-0000000001fc")


def spiral_path(outer_mm: tuple[float, float], turns: int, trace_mm: float,
                gap_mm: float) -> list[tuple[float, float]]:
    """The centreline, outside in, of a rectangular spiral whose copper fills
    ``outer_mm``. Corner at the origin; ``4 * turns`` straight sides."""
    a, b = outer_mm[0] - trace_mm, outer_mm[1] - trace_mm
    p = trace_mm + gap_mm
    pts = [(0.0, 0.0)]
    for k in range(turns):
        i = k * p
        pts += [(a - i, i), (a - i, b - i), (i, b - i), (i, (k + 1) * p)]
    return pts


def _second_integral(u: float, d: float) -> float:
    return u * math.asinh(u / d) - math.hypot(u, d)


def _along(s: tuple) -> int:
    return 0 if abs(s[1][0] - s[0][0]) >= abs(s[1][1] - s[0][1]) else 1


def _mutual(s: tuple, t: tuple) -> float:
    """Neumann's integral for two parallel straight filaments, signed (H, mm in)."""
    axis, other = _along(s), 1 - _along(s)
    if _along(t) != axis:
        return 0.0
    d = max(abs(s[0][other] - t[0][other]), 1e-9)
    a1, a2, b1, b2 = s[0][axis], s[1][axis], t[0][axis], t[1][axis]
    sign = 1.0 if (a2 - a1) * (b2 - b1) > 0 else -1.0
    a1, a2 = sorted((a1, a2))
    b1, b2 = sorted((b1, b2))
    h = _second_integral
    total = h(b2 - a1, d) + h(b1 - a2, d) - h(b1 - a1, d) - h(b2 - a2, d)
    return sign * MU0 / (4 * math.pi) * total * 1e-3


def _partial_inductance(pts: list, trace_mm: float, copper_mm: float) -> float:
    segs = [s for s in itertools.pairwise(pts) if s[0] != s[1]]
    total = 0.0
    g = trace_mm + copper_mm
    for i, s in enumerate(segs):
        n = math.dist(*s)
        total += MU0 / (2 * math.pi) * n * 1e-3 * (math.log(2 * n / g) + 0.5 + g / (3 * n))
        total += 2 * sum(_mutual(s, t) for t in segs[i + 1:])
    return total


def _loop(a: float, b: float, r: float) -> float:
    """Grover's rectangular loop of round wire, in units of ``mu0 / pi``."""
    d = math.hypot(a, b)
    return (2 * d - 2 * (a + b) - a * math.log((a + d) / b) - b * math.log((b + d) / a)
            + a * math.log(2 * a / r) + b * math.log(2 * b / r))


def _aspect(outer: tuple, band: float) -> float:
    """A rectangle's inductance over that of the square of equal perimeter, the
    winding taken as one conductor of the geometric mean radius of its width."""
    a, b = (s - band for s in outer)
    r = 0.2235 * band
    return _loop(a, b, r) / _loop((a + b) / 2, (a + b) / 2, r)


def coil_figures(outer_mm: tuple[float, float], turns: int, trace_mm: float,
                 gap_mm: float, copper_um: float, f0_hz: float = F_NFC_HZ) -> dict:
    """Every figure of one coil. ``agree`` says whether the two inductance
    methods are within :data:`MAX_DISAGREE_PCT` of each other."""
    pts = spiral_path(outer_mm, turns, trace_mm, gap_mm)
    band = turns * trace_mm + (turns - 1) * gap_mm
    inner = tuple(s - 2 * band for s in outer_mm)
    d_out, d_in = sum(outer_mm) / 2, sum(inner) / 2
    d_avg, fill = (d_out + d_in) / 2, (d_out - d_in) / (d_out + d_in)
    n2d = MU0 * turns ** 2 * d_avg * 1e-3
    partial = _partial_inductance(pts, trace_mm, copper_um * 1e-3)
    sheet = n2d * 1.27 / 2 * (math.log(2.07 / fill) + 0.18 * fill + 0.13 * fill ** 2)
    sheet *= _aspect(outer_mm, band)
    wheeler = 2.34 * n2d / (1 + 2.75 * fill)
    length = sum(math.dist(p, q) for p, q in itertools.pairwise(pts))
    t = copper_um * 1e-6
    r_dc = RHO_CU * length * 1e-3 / (trace_mm * 1e-3 * t)
    delta = math.sqrt(RHO_CU / (math.pi * f0_hz * MU0))
    r_ac = r_dc * t / (delta * (1 - math.exp(-t / delta)))
    diff = 100 * abs(sheet - partial) / partial
    return {"l_uh": round(partial * 1e6, 4), "l_current_sheet_uh": round(sheet * 1e6, 4),
            "l_modified_wheeler_uh": round(wheeler * 1e6, 4),
            "disagree_pct": round(diff, 2), "agree": diff <= MAX_DISAGREE_PCT,
            "turns": turns, "trace_mm": trace_mm, "gap_mm": round(gap_mm, 4),
            "outer_mm": list(outer_mm), "inner_mm": [round(v, 3) for v in inner],
            "fill": round(fill, 4), "wire_mm": round(length, 1),
            "skin_depth_um": round(delta * 1e6, 2), "r_dc_ohm": round(r_dc, 3),
            "r_ac_ohm": round(r_ac, 3),
            "q": round(2 * math.pi * f0_hz * partial / r_ac, 1),
            "c_resonance_pf": round(1e12 / ((2 * math.pi * f0_hz) ** 2 * partial), 2)}


def _open_enough(outer: tuple, turns: int, trace: float, gap: float) -> bool:
    short = min(outer)
    return short - 2 * (turns * trace + (turns - 1) * gap) >= MIN_OPENING_FRAC * short


def _solve_geometry(target_uh: float, outer: tuple, trace: float, gap: float,
                    copper_um: float, f0: float, turns: int | None) -> dict:
    """The coil at or under ``target_uh`` that is nearest it: a coil that is
    short of inductance is finished with a capacitor, one that is over is not.
    Turns first, then the gap is opened to trim."""
    fits = [n for n in ([turns] if turns else range(1, 41)) if _open_enough(outer, n, trace, gap)]
    if not fits:
        msg = "that many turns close the coil's middle; fewer turns or a larger outline"
        raise ValueError(msg)

    def at(n: int, g: float) -> dict:
        return coil_figures(outer, n, trace, g, copper_um, f0)

    over = next((n for n in fits if at(n, gap)["l_uh"] > target_uh), None)
    if over is None:
        return at(fits[-1], gap)
    lo, hi = gap, gap
    while (over > 1 and _open_enough(outer, over, trace, hi * 1.1)
           and at(over, hi)["l_uh"] > target_uh):
        hi *= 1.1
    if at(over, hi)["l_uh"] <= target_uh:
        for _ in range(40):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if at(over, mid)["l_uh"] > target_uh else (lo, mid)
        return at(over, math.ceil(hi * 1e3) / 1e3)
    if over == fits[0]:
        msg = (f"even {over} turn(s) give {at(over, hi)['l_uh']:.3g} uH, over the "
               f"{target_uh:.3g} uH asked for; use a smaller outline or a wider trace")
        raise ValueError(msg)
    return at(over - 1, gap)


def _number(name: str, v: Any, *, zero_ok: bool = False) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        x = float("nan")
    if not math.isfinite(x) or x < 0 or (x == 0 and not zero_ok):
        msg = f"{name} must be a {'non-negative' if zero_ok else 'positive'} number, got {v!r}"
        raise ValueError(msg)
    lo, hi, unit = _RANGES.get(name, (0.0, math.inf, ""))
    if not lo <= x <= hi:
        msg = f"{name} must be {lo:g} to {hi:g} in {unit}, got {v!r}"
        raise ValueError(msg)
    return x


def _target(l_uh: float | None, chip_cap_pf: float | None, stray: float, f0: float,
            turns: int | None) -> float | None:
    if l_uh is not None and chip_cap_pf is not None:
        msg = "give l_uh or chip_cap_pf, not both: the capacitance fixes the inductance"
        raise ValueError(msg)
    if l_uh is not None:
        return _number("l_uh", l_uh)
    if chip_cap_pf is not None:
        c = (_number("chip_cap_pf", chip_cap_pf) + stray) * 1e-12
        return 1e6 / ((2 * math.pi * f0) ** 2 * c)
    if turns is None:
        msg = "give a target (l_uh, or chip_cap_pf from the tag chip's datasheet) or turns"
        raise ValueError(msg)
    return None


def _choose(outer_mm: Any, l_uh: Any, chip_cap_pf: Any, turns: Any, trace_mm: Any,
            gap_mm: Any, copper_um: Any, c_stray_pf: Any, f0_hz: Any) -> tuple:
    """``(coil, target uH or None, stray pF)`` from a caller's raw arguments."""
    if not isinstance(outer_mm, (list, tuple)) or len(outer_mm) != 2:
        msg = "outer_mm is [length, width]"
        raise ValueError(msg)
    outer = (_number("outer_mm[0]", outer_mm[0]), _number("outer_mm[1]", outer_mm[1]))
    trace, gap = _number("trace_mm", trace_mm), _number("gap_mm", gap_mm)
    cu, f0 = _number("copper_um", copper_um), _number("f0_hz", f0_hz)
    stray = _number("c_stray_pf", c_stray_pf, zero_ok=True)
    if turns is not None:
        if isinstance(turns, bool) or _number("turns", turns) != int(turns):
            msg = f"turns must be a whole number >= 1, got {turns!r}"
            raise ValueError(msg)
        turns = int(turns)
    target = _target(l_uh, chip_cap_pf, stray, f0, turns)
    if target is not None:
        return _solve_geometry(target, outer, trace, gap, cu, f0, turns), target, stray
    if not _open_enough(outer, turns, trace, gap):
        msg = f"{turns} turns of {trace} + {gap} mm close the middle of {list(outer)} mm"
        raise ValueError(msg)
    return coil_figures(outer, turns, trace, gap, cu, f0), None, stray


def design_nfc_coil(outer_mm: list, l_uh: float | None = None,
                    chip_cap_pf: float | None = None, turns: int | None = None,
                    trace_mm: float = 0.5, gap_mm: float = 0.5,
                    copper_um: float = 35.0, c_stray_pf: float = 0.0,
                    f0_hz: float = F_NFC_HZ, out_pcb: str | None = None) -> dict:
    """Design an NFC coil that fits this outline and tunes with this chip at 13.56 MHz.

    No solver, instant. ``outer_mm`` = ``[length, width]`` of the copper. Give ONE
    target: ``chip_cap_pf`` (the tag chip's input capacitance, from its datasheet)
    or ``l_uh``; or ``turns`` alone to analyse a coil. The search picks the turns,
    then widens ``gap_mm`` (its minimum) to land on the target from below; what is
    left is ``tuning.external_pf``, a parallel capacitor.

    ``c_stray_pf`` is the coil's own and the layout's capacitance (a few pF;
    measure it): left at 0 the real coil resonates LOW, and ``notes`` says so.

    Returns ``{ok, coil: {l_uh, turns, gap_mm, inner_mm, r_dc_ohm, r_ac_ohm, q,
    c_resonance_pf, ...}, tuning, notes}``. ``l_uh`` sums partial inductances over
    the real spiral; ``l_current_sheet_uh`` is an independent closed form, and a
    coil on which they differ by more than 5 % is refused. ``q`` is copper loss
    only, so an upper bound: tags are usually loaded down to 20-40.

    ``out_pcb`` writes the coil as a 2-layer ``.kicad_pcb``: footprint ``L1``, pad 1
    at the outer end, pad 2 beside it, the inner end bridged under the turns on
    B.Cu. A board of another origin there is not overwritten. Call
    ``ensure_project_file`` before DRC.

    Not covered: metal or ferrite near the coil (a battery or ground plane behind
    it cuts L and range), reader coupling, read range, two-layer windings.
    """
    try:
        if out_pcb:
            _writable(Path(out_pcb))
        coil, target, stray = _choose(outer_mm, l_uh, chip_cap_pf, turns, trace_mm, gap_mm,
                                      copper_um, c_stray_pf, f0_hz)
        if not coil["agree"]:
            return {"ok": False, "coil": coil, "error": (
                f"the two inductance methods differ by {coil['disagree_pct']} % "
                f"({coil['l_uh']} and {coil['l_current_sheet_uh']} uH): this shape is outside "
                "what they are good for (a winding nearly as wide as the coil)")}
        out: dict[str, Any] = {"ok": True, "coil": coil, "f0_hz": float(f0_hz),
                               "tuning": _tuning(coil, target, chip_cap_pf, stray),
                               "notes": _notes(stray, coil, float(f0_hz))}
        out["notes"] += _off_target(out["tuning"], coil)
        if out_pcb:
            out["board"] = emit_coil_board(coil, out_pcb)
            out["next"] = ["ensure_project_file(pcb_path, fab_profile=...) before DRC"]
    except (ValueError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    return out


def _tuning(coil: dict, target: float | None, chip: float | None, stray: float) -> dict:
    ext = coil["c_resonance_pf"] - stray - (float(chip) if chip else 0.0)
    return {"target_l_uh": None if target is None else round(target, 4),
            "off_target_pct": (None if target is None
                               else round(100 * (coil["l_uh"] / target - 1), 2)),
            "c_total_pf": coil["c_resonance_pf"], "c_chip_pf": chip, "c_stray_pf": stray,
            "external_pf": round(ext, 2)}


def _off_target(tuning: dict, coil: dict) -> list[str]:
    """What to know when a parallel capacitor is not a small trim."""
    ext, off = tuning["external_pf"], tuning["off_target_pct"]
    out = []
    if ext < -0.05:
        out.append(f"OVER: chip and stray already exceed c_total_pf by {-ext:.3g} pF, so this "
                   "coil resonates below f0; use fewer turns")
    if off is not None and off < -5:
        out.append(f"SHORT of the target by {-off:.0f} %: {coil['turns']} turn(s) at this trace "
                   f"and gap reach {coil['l_uh']:.3g} uH; it still tunes with external_pf "
                   f"{ext:.3g}, or use a finer trace, more turns or a larger outline")
    return out


def _writable(path: Path) -> None:
    """Refuse a path that is not a board, or that holds somebody else's."""
    if path.suffix != ".kicad_pcb" or not path.parent.is_dir():
        msg = f"out_pcb must end in .kicad_pcb in an existing directory, got {str(path)!r}"
        raise ValueError(msg)
    if path.is_file() and f'(generator "{_GENERATOR}")' not in path.read_text()[:400]:
        msg = f"out_pcb {str(path)!r} is a board this tool did not write; give a new name"
        raise ValueError(msg)


def _notes(stray: float, coil: dict, f0: float) -> list[str]:
    out = ["q is copper loss only; a chip and a deliberate damping resistor lower it"]
    if stray == 0:
        out.append("c_stray_pf is 0: the built coil's own few pF pull the resonance "
                   "below f0; measure one, then pass it")
    lam_mm = 299_792_458e3 / f0
    if coil["wire_mm"] > _LUMPED_FRAC * lam_mm:
        out.append(f"the winding is {coil['wire_mm'] / 1e3:.1f} m, {coil['wire_mm'] / lam_mm:.2f} "
                   "of a wavelength: near its self-resonance l_uh reads low; measure it")
    if coil["trace_mm"] < 0.1 or coil["gap_mm"] < 0.1:
        out.append("trace or gap under 0.1 mm: check the fab's floor")
    return out


# --- the board -------------------------------------------------------------------

def _uid(tag: str) -> str:
    return str(uuid.uuid5(_NS, tag))


def _rect_poly(p: tuple, q: tuple, w: float, layer: str, tag: str) -> str:
    x0, x1 = sorted((p[0], q[0]))
    y0, y1 = sorted((p[1], q[1]))
    h = w / 2
    a, b, c, d = (round(v, 4) for v in (x0 - h, y0 - h, x1 + h, y1 + h))
    return (f'\t\t(fp_poly (pts (xy {a} {b}) (xy {c} {b}) (xy {c} {d}) (xy {a} {d})) '
            f'(stroke (width 0) (type solid)) (fill yes) (layer "{layer}") (uuid "{_uid(tag)}"))')


def emit_coil_board(coil: dict, out_path: Path | str) -> dict:
    """Write ``coil`` (:func:`coil_figures`) as a ``.kicad_pcb`` holding ``L1``.

    The spiral is filled ``fp_poly`` between pad 1 and a plated hole of pad 2 at
    its inner end; a track on ``B.Cu`` runs from there out under the turns to the
    outer pad 2. ``net_tie_pad_groups`` says the copper joining the pads is meant."""
    w, gap = coil["trace_mm"], coil["gap_mm"]
    y_pad = _EDGE_MM + max(1.0, w / 2)               # the lead is as wide as the trace
    o = y_pad + w / 2 + 2.0
    pts = [(x + o, y + o) for x, y in spiral_path(tuple(coil["outer_mm"]), coil["turns"], w, gap)]
    via = max(_VIA_PAD_MM, w)
    # The last side stops one pitch below the turn it would close on; end it
    # there, and let the hole sit clear of that turn, inside the opening.
    end = (pts[-1][0] + (via - w) / 2, pts[-1][1] + (via - w) / 2)
    x2 = end[0]
    apart = max(2.5, w / 2 + 1.0)
    x1 = min(pts[0][0], x2 - apart)
    x_shift = max(0.0, y_pad - x1)
    pts = [(x + x_shift, y) for x, y in pts]
    end, x1, x2 = (end[0] + x_shift, end[1]), x1 + x_shift, x2 + x_shift
    size = [round(pts[0][0] + coil["outer_mm"][0] - w / 2 + _EDGE_MM, 3),
            round(o + coil["outer_mm"][1] - w / 2 + _EDGE_MM, 3)]
    polys = [_rect_poly(p, q, w, "F.Cu", f"turn{i}")
             for i, (p, q) in enumerate(itertools.pairwise(pts))]
    lead = [(x1, y_pad), (x1, pts[0][1]), pts[0]]
    polys += [_rect_poly(p, q, w, "F.Cu", f"lead{i}")
              for i, (p, q) in enumerate(itertools.pairwise(lead)) if p != q]

    def prop(name: str, value: str, y: float, *, hide: bool = True) -> str:
        return (f'\t\t(property {sexpr.quote(name)} {sexpr.quote(value)} (at {size[0] / 2:g} '
                f'{y:g} 0) (layer "F.Fab")' + (" (hide yes)" if hide else "")
                + f' (uuid "{_uid("p/" + name)}") (effects (font (size 1 1) (thickness 0.15))))')

    def hole(x: float, y: float, d: float, tag: str) -> str:
        return (f'\t\t(pad "2" thru_hole circle (at {x:.4f} {y:.4f}) (size {d} {d}) '
                f'(drill {_VIA_DRILL_MM}) (layers "*.Cu" "*.Mask") (net 2 "COIL_B") '
                f'(uuid "{_uid(tag)}"))')

    lines = [
        "(kicad_pcb", "\t(version 20241229)", '\t(generator "' + _GENERATOR + '")',
        "\t(general (thickness 1.6))", '\t(paper "A4")', "\t(layers",
        '\t\t(0 "F.Cu" signal)', '\t\t(2 "B.Cu" signal)', '\t\t(1 "F.Mask" user)',
        '\t\t(3 "B.Mask" user)', '\t\t(25 "Edge.Cuts" user)', '\t\t(35 "F.Fab" user)', "\t)",
        '\t(net 0 "")', '\t(net 1 "COIL_A")', '\t(net 2 "COIL_B")',
        f'\t(footprint "silkrein:NFC_coil_{coil["turns"]}T"', '\t\t(layer "F.Cu")',
        f'\t\t(uuid "{_uid("coil")}")', "\t\t(at 0 0)",
        "\t\t(attr exclude_from_bom allow_missing_courtyard)", '\t\t(net_tie_pad_groups "1,2")',
        prop("Reference", "L1", -1.5, hide=False),
        prop("Value", f"{coil['l_uh']:.3g} uH", -3.0, hide=False),
        prop("Coil_L_uH", f"{coil['l_uh']}", 0), prop("Coil_Turns", f"{coil['turns']}", 0),
        *polys,
        (f'\t\t(pad "1" smd rect (at {x1:.4f} {y_pad}) (size 1.5 1.5) (layers "F.Cu" "F.Mask") '
        f'(net 1 "COIL_A") (uuid "{_uid("pad1")}"))'),
        hole(*end, via, "inner"), hole(x2, y_pad, 1.5, "outer"),
        "\t\t(embedded_fonts no)", "\t)",
        (f'\t(segment (start {end[0]:.4f} {end[1]:.4f}) (end {x2:.4f} {y_pad}) (width {w}) '
        f'(layer "B.Cu") (net 2) (uuid "{_uid("bridge")}"))'),
        (f'\t(gr_rect (start 0 0) (end {size[0]} {size[1]}) (stroke (width 0.1) (type solid)) '
        f'(fill no) (layer "Edge.Cuts") (uuid "{_uid("edge")}"))'), ")"]
    out = Path(out_path)
    out.write_text("\n".join(lines) + "\n")
    return {"path": str(out), "ref": "L1", "board_mm": size}
