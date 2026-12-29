"""Assembly-orientation silkscreen audit (SR-762, epic SR-758).

The marks a human or an AOI camera needs to catch a backwards part: the pin-1
dot, the cathode bar, the ``+`` on an electrolytic, a connector's keying
outline. A board can be DRC-clean, routed and fabbed and still come back with
every diode reversed, because nothing in the DRC world knows what "backwards"
means.

Four failure classes, and keeping them apart is the point — they have
different owners:

* ``no_mark_in_footprint`` — the library footprint has no orientation feature
  at all. **The fix is the footprint**, not the placement.
* ``obscured`` — the mark exists but a neighbour's courtyard covers it, so
  nobody can read it once the board is populated. The fix is the placement.
* ``mark_at_wrong_end`` — the mark is at the end away from pin 1 or the cathode, so
  the part is fitted turned by 180 degrees. **The fix is the footprint** (#859).
* ``silk_over_pad`` — the mark is printed across a solder-mask opening, so the
  fab clips it and it silently vanishes from the finished board. Also a
  placement/footprint fix, but it is invisible on screen, which is what makes
  it worth a check.

## How a mark is detected

Not by name. Footprint names lie, and the issue explicitly rules out guessing
from them. Instead: **an orientation mark is, by definition, the thing that
makes a footprint's silkscreen asymmetric.** A part whose silk is invariant
under a 180° rotation about its own origin cannot communicate its orientation
— that is what "no mark" *means*, geometrically.

So the detector rotates the silk point set by 180° and asks whether it maps
onto itself. The points that have no rotated counterpart ARE the mark, which
conveniently also gives us its location for the obscuration checks.

That says there IS a mark, not that it is in the right place. Where it is, and which
parts that can and cannot be judged on, is :mod:`.orientation_position`.

Validated against the stock KiCad libraries: ``LED_0805``, ``D_SOD-123``,
``CP_Elec_5x5.3``, ``LQFP-32`` and ``SOIC-8`` all report a mark; plain
``R_0805`` and ``C_0805`` — which are genuinely unpolarized and need none —
report no mark and are never asked for one.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

# Two silk points count as the same feature when this close, in mm.
#
# This is NOT a floating-point epsilon, and treating it as one gets the answer
# wrong. The question a mark detector actually asks is "is the asymmetry big
# enough for a human or an AOI camera to READ?", so the threshold has to be a
# legibility floor, not a measurement one.
#
# 0.15 mm is the repo's existing ``FabProfile.min_silk_stroke_mm`` — the
# thinnest silk a fab will reliably print. An asymmetry narrower than a single
# printable stroke cannot be a readable orientation mark by construction, so
# reusing that number ties this threshold to a justified constant instead of a
# guess.
#
# The case that forced this: solar_charger's ``BQ25622RYKR:WQFN-HR18`` draws
# two side brackets whose widths differ by exactly 0.05 mm. At a 0.05 mm
# epsilon that lands ON the boundary — flip it a hair tighter and the
# footprint is credited with a "pin-1 mark" that is a 0.05 mm sliver nobody
# could see. At the legibility floor it is correctly reported as having no
# mark at all.
_SYMMETRY_TOL_MM = 0.15

# Silk layers we read. A back-side part carries its marks on B.SilkS.
_SILK_LAYERS = ("F.SilkS", "B.SilkS")

# Reference-designator prefixes whose parts are keyed or polarized and so MUST
# carry an orientation mark. Derived from symbol/pin semantics at the call
# site where possible; this is the fallback when a spec omits ``type``.
#   D  — diodes and LEDs (cathode)
#   U  — ICs (pin 1)
#   J/P — connectors (keying / pin 1)
#   Q  — transistors (pinout is not rotationally symmetric)
_POLARIZED_REF_PREFIXES = frozenset({"D", "U", "J", "P", "Q"})

# Pin names that are direct evidence of polarity, whatever the symbol says.
# This is the "cathode pin names" half of the issue's requirement. ``C`` is
# deliberately ABSENT — it is a BJT collector as often as it is a cathode, and
# a signal that fires on half the transistors in a design is not a signal.
_POLARITY_PIN_NAMES = frozenset({"A", "K", "+", "-", "ANODE", "CATHODE"})

# Part ``type`` values that are polarized regardless of ref prefix. Two-pin
# types only — ``ic``/``connector`` are handled by pad count below, because a
# 2-pad "IC" is not really one.
_POLARIZED_TYPES = frozenset({
    "diode", "led", "capacitor_polarized", "electrolytic", "tantalum",
    "transistor", "mosfet", "bjt",
})
# Types that are keyed (pin-1 marked) rather than two-terminal polarized.
_KEYED_TYPES = frozenset({"connector", "ic"})


@dataclass
class PartMarkReport:
    """One part's orientation-mark verdict."""
    ref: str
    footprint: str
    status: str          # ok | no_mark_in_footprint | mark_at_wrong_end | obscured | silk_over_pad
    detail: str = ""
    mark_bbox_mm: tuple[float, float, float, float] | None = None
    obscured_by: str | None = None


@dataclass
class OrientationAudit:
    """Full audit result. Counts AND lists — SR-762 is a young subsystem."""
    checked: list[str] = field(default_factory=list)
    findings: list[PartMarkReport] = field(default_factory=list)
    skipped_unpolarized: list[str] = field(default_factory=list)
    #: Where the mark is (#859). Neither a pass nor a finding: ``{ref: why}``.
    position_unclear: dict[str, str] = field(default_factory=dict)
    position_not_judged: dict[str, str] = field(default_factory=dict)
    #: Parts whose pads take them one way round only, so no mark can turn them.
    fits_one_way: list[str] = field(default_factory=list)
    #: A polarised capacitor's mark may be at + or -: which pad it is at.
    capacitor_marks: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.findings

    def to_dict(self) -> dict:
        by_status: dict[str, int] = {}
        for f in self.findings:
            by_status[f.status] = by_status.get(f.status, 0) + 1
        return {
            "ok": self.ok,
            "checked_count": len(self.checked),
            "checked": sorted(self.checked),
            "finding_count": len(self.findings),
            "by_status": by_status,
            "findings": [
                {"ref": f.ref, "footprint": f.footprint, "status": f.status,
                 "detail": f.detail,
                 "mark_bbox_mm": list(f.mark_bbox_mm) if f.mark_bbox_mm else None,
                 "obscured_by": f.obscured_by}
                for f in self.findings
            ],
            "mark_position_unclear": dict(sorted(self.position_unclear.items())),
            "mark_position_not_judged": dict(sorted(self.position_not_judged.items())),
            "fits_one_way": sorted(self.fits_one_way),
            "capacitor_marks": dict(sorted(self.capacitor_marks.items())),
            "skipped_unpolarized_count": len(self.skipped_unpolarized),
            "skipped_unpolarized": sorted(self.skipped_unpolarized),
        }


def is_polarized(*, ref: str, part_type: str | None = None,
                 pin_names: set[str] | None = None,
                 pad_count: int = 0) -> bool:
    """Whether a part needs an orientation mark, from symbol/pin semantics.

    Deliberately NOT from the footprint name. Evidence, in order of strength:

    1. **Pin names** — a part with an ``A``/``K`` (anode/cathode) or ``+``/``-``
       pin is polarized no matter what else it claims. This is the issue's
       "cathode pin names" requirement and the most direct signal there is.
    2. **Declared type** — ``diode``/``led``/``capacitor_polarized``/… .
    3. **Ref prefix** — ``D``/``U``/``J``/``P``/``Q``, the fallback when a
       hand-authored spec omits ``type``.

    A two-pin part with a plain ``R``/``C``/``L`` prefix and no polarity pin
    names is unpolarized and is never asked for a mark — that is what keeps an
    all-passives board reporting an empty list instead of noise.
    """
    names = {str(n).strip().upper() for n in (pin_names or set())}
    if names & _POLARITY_PIN_NAMES:
        return True
    ptype = str(part_type or "").strip().lower()
    if ptype in _POLARIZED_TYPES:
        return True
    if ptype in _KEYED_TYPES:
        # A 2-pad "IC" is a mislabelled passive; a 2-pin connector is still
        # keyed, so only the IC case needs the pad-count guard.
        return ptype != "ic" or pad_count > 2
    if ptype:
        # A type was declared and it is not a polarized one — trust it over the
        # ref prefix, which is only ever a fallback for specs that omit type.
        return False
    prefix = (ref[:1] or "").upper()
    if prefix in _POLARIZED_REF_PREFIXES:
        return prefix != "U" or pad_count > 2
    return False


def _rot(x: float, y: float, deg: float) -> tuple[float, float]:
    """Rotate a footprint-local offset into the board frame.

    KiCad's board frame is y-DOWN, so a footprint's ``(at … rot)`` turns its
    children CLOCKWISE — world offset is ``R(-rot)·(x, y)``. Same convention as
    ``analysis/pdn._parse_pads``, which was verified against pcbnew.
    """
    r = math.radians(-deg)
    c, s = math.cos(r), math.sin(r)
    return (x * c - y * s, x * s + y * c)


def asymmetric_points(pts: list[tuple[float, float]],
                      tol: float = _SYMMETRY_TOL_MM) -> list[tuple[float, float]]:
    """The silk points with no 180°-rotated counterpart — i.e. the mark itself.

    Empty when the silk is rotationally symmetric, which is exactly the
    "footprint carries no orientation feature" case.
    """
    out: list[tuple[float, float]] = []
    for (x, y) in pts:
        if not any(abs(-x - u) <= tol and abs(-y - v) <= tol for (u, v) in pts):
            out.append((x, y))
    return out


def has_orientation_mark(pts: list[tuple[float, float]]) -> bool:
    """True when the silk breaks 180° rotational symmetry."""
    return bool(pts) and bool(asymmetric_points(pts))


def _bbox(pts: list[tuple[float, float]]
          ) -> tuple[float, float, float, float] | None:
    if not pts:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def mark_bbox_world(pts: list[tuple[float, float]], *, at: tuple[float, float],
                    rot_deg: float) -> tuple[float, float, float, float] | None:
    """World AABB of a footprint's orientation mark."""
    marks = asymmetric_points(pts)
    if not marks:
        return None
    world = [(at[0] + dx, at[1] + dy)
             for (dx, dy) in (_rot(x, y, rot_deg) for (x, y) in marks)]
    return _bbox(world)


def rects_overlap(a: tuple[float, float, float, float],
                  b: tuple[float, float, float, float]) -> bool:
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


Segment = tuple[tuple[float, float], tuple[float, float]]


def segment_hits_rect(seg: Segment,
                      rect: tuple[float, float, float, float]) -> bool:
    """Does a silk stroke actually cross a rectangle?

    Bounding boxes are not good enough here and the difference is not
    academic. A stock ``LED_0805`` draws its silk as a three-sided bracket open
    toward the anode; the bbox of that bracket necessarily encloses BOTH pads,
    so a bbox test reports "silk over pad" on a footprint whose strokes clear
    the pads by 0.26 mm. Testing the strokes themselves is the only way to tell
    a real mask-opening collision from a shape that merely surrounds one.

    Liang–Barsky segment/AABB clipping.
    """
    (x0, y0), (x1, y1) = seg
    rx0, ry0, rx1, ry1 = rect
    dx, dy = x1 - x0, y1 - y0
    # Degenerate stroke (a dot): a point-in-rect test.
    if dx == 0.0 and dy == 0.0:
        return rx0 <= x0 <= rx1 and ry0 <= y0 <= ry1
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - rx0), (dx, rx1 - x0),
                 (-dy, y0 - ry0), (dy, ry1 - y0)):
        if p == 0.0:
            if q < 0.0:
                return False   # parallel to this edge and outside it
            continue
        r = q / p
        if p < 0.0:
            if r > t1:
                return False
            t0 = max(t0, r)
        else:
            if r < t0:
                return False
            t1 = min(t1, r)
    return t0 <= t1


def segments_bbox(segs: list[Segment]
                  ) -> tuple[float, float, float, float] | None:
    pts = [p for seg in segs for p in seg]
    return _bbox(pts)


def rotate_segments(segs: list[Segment], *, at: tuple[float, float],
                    rot_deg: float) -> list[Segment]:
    """Footprint-local segments → world mm."""
    out: list[Segment] = []
    for (a, b) in segs:
        ax, ay = _rot(a[0], a[1], rot_deg)
        bx, by = _rot(b[0], b[1], rot_deg)
        out.append(((at[0] + ax, at[1] + ay), (at[0] + bx, at[1] + by)))
    return out


def silk_layers_for(layer: str) -> str:
    """The silk layer a footprint on ``layer`` prints its marks on."""
    return "B.SilkS" if str(layer).startswith("B.") else "F.SilkS"


__all__ = [
    "_SILK_LAYERS",
    "OrientationAudit",
    "PartMarkReport",
    "Segment",
    "asymmetric_points",
    "has_orientation_mark",
    "is_polarized",
    "mark_bbox_world",
    "rects_overlap",
    "rotate_segments",
    "segment_hits_rect",
    "segments_bbox",
    "silk_layers_for",
]
