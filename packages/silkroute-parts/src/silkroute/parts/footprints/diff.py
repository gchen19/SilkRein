"""Fidelity diff between a *generated* footprint and a *reference* footprint.

Issue SR-86 session 1: the VLM mechanical-drawing extraction is unreliable and
nothing downstream catches a plausible-but-wrong emit (the RWL0009A lesson —
a synthetic 3×3 stand-in passed every structural check while not matching the
real pinout). :func:`diff_footprint` converts "emit-and-hope" into a measured
emit by diffing the generated ``.kicad_mod`` against a trusted vendor
``.kicad_mod`` (LCSC / kicad_builtin tier, Ultra Librarian export, or a hand
gold) and returning a structured, explainable verdict.

The comparator is deliberately generic over "generated artifact vs vendor
artifact" — SR-93 (STEP bodies) and SR-87 (symbols) are expected to reuse the
same shape of verdict for their own ground-truth checks.

Checks (each yields a :class:`DimensionCheck` with measured vs reference
values and the tolerance applied):

* ``pad_count`` / ``pin_numbers``  — distinct pin numbers on each side, and
  the named set difference (missing / extra pins). A land that is there under
  another number is named as renumbered. **critical**
* ``pitch_x`` / ``pitch_y``        — centre distance of neighbours in one row,
  from rows of three or more lands, row by row. **critical**
* ``row_span``                     — distance between the outermost land centres
  per axis. Two correct land patterns differ here by their toe length, so it is
  **soft**; whether the leads still land is ``land_overlap``'s question (#575).
* ``land_overlap``                 — pin by pin, how much of the smaller land the
  other one covers. **critical** under 0.6, **soft** under 0.9
* ``pin_assignment``               — the killer check: does pin *n* sit where
  the reference puts pin *n*?  Searched over the 8 dihedral transforms so a
  mirrored or rotated pin map is *named* as such, not just "far away".
  **critical**
* ``land_pieces``                 — a number can have several lands apart: a DPAK's
  lead 2 and its tab. Each piece has to lie on a piece of its own number, which the
  box around all of them cannot show. **critical** on another number's land or when
  the tab itself is missing, **soft** when a lead is only missing or extra
* ``land_shift``                   — the tab and its middle lead, each measured from
  the other leads: moved, and not only longer or wider. **soft**
* ``pad_type`` / ``copper_side`` / ``solder_mask`` — SMD against through-hole,
  front against back, a land the mask covers. **critical**
* ``drill``                        — a hole smaller than the reference's: the
  lead may not go in. **critical** beyond the tolerance, larger holes **soft**
* ``mechanical_holes`` / ``solder_paste`` — a locating hole or a signal land's
  paste the reference has and the generated side lacks. **soft**
* ``body_offset``                  — where the drawn body sits against the lands.
  **critical** over 0.5 mm, **soft** over 0.2 mm. Bodies of different size do not
  show the same thing, so their offset is **soft** at most.
* ``thermal_ep``                   — exposed-pad presence. **critical**
* ``pad_size``                     — per-land w×h deltas. **soft**, **critical**
  when a land is under a third of the other one's length
* ``thermal_ep_size``              — EP w×h delta. **soft**
* ``body_extent`` / ``courtyard_extent`` — F.Fab / F.CrtYd graphic extents.
  **soft**; skipped when either side has no graphics on the layer.

Grading: any **critical** mismatch ⇒ ``"mismatch"``; only **soft**
mismatches ⇒ ``"close"``; everything within tolerance ⇒ ``"exact"``.
``skipped`` checks never affect the grade.

Default tolerances (mm) — see :class:`FidelityTolerances`. The land limits were
set on 500 pairs of KiCad footprints for one package each (#575).

Same-numbered pads (split EP, USB-C stacked pads, vias under an exposed pad)
are one land: the box of its copper on the mounting side, without the vias.
"""
from __future__ import annotations

import collections
import functools
import itertools
import math
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Union

from silkroute.core import sexpr
from silkroute.parts.footprints.pad_land import (
    Box,
    copper_sides,
    has_copper,
    is_aperture,
    land_box,
    pads_box,
)
from silkroute.parts.footprints.parse import Footprint, Pad, parse_kicad_mod
from silkroute.parts.footprints.validate import find_unmasked_lands

# --- tolerances --------------------------------------------------------------


@dataclass(frozen=True)
class FidelityTolerances:
    """Numeric slop (mm) allowed per dimension before a mismatch is declared."""

    pitch_mm: float = 0.03          # 0.65 vs 0.635 is one package, 0.65 vs 0.6 is not
    pin_position_mm: float = 0.35
    pad_size_mm: float = 0.15       # density levels differ by about 0.1
    body_mm: float = 0.5            # drawing conventions differ
    ep_size_mm: float = 0.3
    row_span_mm: float = 0.25
    drill_under_mm: float = 0.1     # a hole this much smaller: the lead may not fit
    drill_over_mm: float = 0.25
    body_offset_soft_mm: float = 0.2
    body_offset_mm: float = 0.5


DEFAULT_TOLERANCES = FidelityTolerances()

# Severity vocabulary. Critical mismatches grade the diff "mismatch";
# soft ones only downgrade "exact" to "close".
CRITICAL = "critical"
SOFT = "soft"

# Pads whose centres sit within this of each other (along the clustering
# axis) are considered the same row / column when deriving pitch.
_ROW_CLUSTER_TOL_MM = 0.1
# Same-row gaps within this of each other count as "the same gap" when
# voting for the dominant pitch.
_GAP_CLUSTER_TOL_MM = 0.05
# Two lands facing each other are a row span, not a pitch.
_MIN_ROW = 3
# Exposed-pad heuristic: area ≥ this multiple of the median land area...
_EP_AREA_RATIO = 4.0
# ...AND no dimension smaller than this (excludes long-but-thin power bars).
_EP_MIN_DIM_MM = 1.0
# Share of the smaller land, per axis, that the other side's land has to cover.
_OVERLAP_CRITICAL = 0.6
_OVERLAP_SOFT = 0.9
# A tab is centred on the row of its leads in every density level; across the row, longer
# toes move it a little against them.
_SHIFT_ALONG_MM = 0.2
_SHIFT_AWAY_MM = 0.4
_SHIFT_COVER = 0.85
# An outline smaller than this share of the other one is no outline: EasyEDA draws
# no more than a pin-1 dot on F.Fab.
_IS_OUTLINE = 0.25
# Exchanging an outline's sides has to improve the fit by this much to mean anything.
_ACROSS_MM = 0.3
# On a body of 0.6 x 0.3 mm it cannot; there half of the difference of the sides counts.
_OBLONG = 1.3
# Pads of one number this close are one land.
_TOUCH_MM = 0.02
# A land this much shorter than the other one holds no joint, or is turned.
_SIZE_RATIO_CRITICAL = 1 / 3


# --- structured verdict -------------------------------------------------------


@dataclass(frozen=True)
class DimensionCheck:
    """One compared dimension: measured (generated) vs reference + verdict."""

    dimension: str                     # e.g. "pitch_x", "pin_assignment"
    status: str                        # "match" | "mismatch" | "skipped"
    severity: str                      # "critical" | "soft"
    generated: Optional[object] = None  # measured value on the generated side
    reference: Optional[object] = None  # value on the reference side
    tolerance_mm: Optional[float] = None
    detail: str = ""

    def to_dict(self) -> dict:
        return {
            "dimension": self.dimension,
            "status": self.status,
            "severity": self.severity,
            "generated": self.generated,
            "reference": self.reference,
            "tolerance_mm": self.tolerance_mm,
            "detail": self.detail,
        }

    def short_str(self) -> str:
        base = f"[{self.severity}] {self.dimension}: {self.status}"
        if self.status == "mismatch":
            base += f" — generated={self.generated} vs reference={self.reference}"
            if self.tolerance_mm is not None:
                base += f" (tol ±{self.tolerance_mm} mm)"
        if self.detail:
            base += f" — {self.detail}"
        return base


@dataclass
class FootprintFidelityDiff:
    """Outcome of :func:`diff_footprint`.

    ``fidelity`` grades the whole comparison:

    * ``"exact"``    — every comparable dimension within tolerance.
    * ``"close"``    — critical dimensions match; soft ones (pad size,
      body / courtyard extents, EP size) differ. Typically "same land
      pattern, different IPC density level" — usable but eyeball it.
    * ``"mismatch"`` — at least one critical dimension differs (pad count,
      pitch, pin assignment, EP presence). Do NOT trust the generated
      footprint.
    """

    fidelity: str
    checks: list[DimensionCheck] = field(default_factory=list)
    generated_name: str = ""
    reference_name: str = ""

    def mismatches(self, severity: Optional[str] = None) -> list[DimensionCheck]:
        return [
            c for c in self.checks
            if c.status == "mismatch"
            and (severity is None or c.severity == severity)
        ]

    def check(self, dimension: str) -> Optional[DimensionCheck]:
        for c in self.checks:
            if c.dimension == dimension:
                return c
        return None

    def summary_lines(self) -> list[str]:
        """One line per *mismatch*, criticals first — for warnings[] output."""
        order = {CRITICAL: 0, SOFT: 1}
        return [
            c.short_str()
            for c in sorted(self.mismatches(), key=lambda c: order.get(c.severity, 2))
        ]

    def to_dict(self) -> dict:
        return {
            "fidelity": self.fidelity,
            "generated_name": self.generated_name,
            "reference_name": self.reference_name,
            "checks": [c.to_dict() for c in self.checks],
            "summary": self.summary_lines(),
        }


# --- pad-site helpers ---------------------------------------------------------


def _round4(v: float) -> float:
    return round(float(v), 4)


Point = tuple[float, float]


def _touch(a: Box, b: Box) -> bool:
    return all(a[i] <= b[i + 2] + _TOUCH_MM and b[i] <= a[i + 2] + _TOUCH_MM for i in (0, 1))


def _around(boxes: Iterable[Box]) -> Box:
    x0, y0, x1, y1 = zip(*boxes, strict=True)
    return min(x0), min(y0), max(x1), max(y1)


@dataclass(frozen=True)
class _Land:
    """All same-numbered pads a lead or an exposed pad solders to."""

    number: str
    box: Box
    pads: tuple[Pad, ...]

    @property
    def position(self) -> Point:
        return (self.box[0] + self.box[2]) / 2, (self.box[1] + self.box[3]) / 2

    @property
    def size(self) -> Point:
        return self.box[2] - self.box[0], self.box[3] - self.box[1]

    @property
    def drilled(self) -> bool:
        return self.pads[0].pad_type == "thru_hole"

    @functools.cached_property
    def pieces(self) -> tuple[Box, ...]:
        """The boxes of its separate lands: pads that touch are one."""
        boxes = [land_box(p) for p in self.pads] if len(self.pads) > 1 else [self.box]
        merged: list[Box] = []
        for box in boxes:
            joined = box
            while near := [m for m in merged if _touch(joined, m)]:
                merged = [m for m in merged if m not in near]
                joined = _around([joined, *near])
            merged.append(joined)
        return tuple(merged)


def _lands(pads: list[Pad]) -> dict[str, _Land]:
    """Each number's land. Where a number has an SMD land its plated holes are
    vias in it, and a second one on the other face is where they come out."""
    by_num: dict[str, list[Pad]] = {}
    for p in pads:
        if p.number and p.pad_type != "np_thru_hole" and has_copper(p):
            by_num.setdefault(p.number, []).append(p)
    flat = {n: [p for p in group if p.pad_type != "thru_hole"]
            for n, group in by_num.items()}
    faces = collections.Counter(
        side for group in flat.values() for side in {s for p in group for s in copper_sides(p)})
    mounting = "B" if faces["B"] > faces["F"] else "F"
    lands = {}
    for number, group in by_num.items():
        chosen = [p for p in flat[number] if mounting in copper_sides(p)] or flat[number] or group
        lands[number] = _Land(number, pads_box(chosen), tuple(chosen))
    return lands


def _area(land: _Land) -> float:
    return land.size[0] * land.size[1]


def _exposed(lands: dict[str, _Land]) -> set[str]:
    """Numbers of the exposed pads: SMD lands ≥ ``_EP_AREA_RATIO`` × the median
    land AND ≥ ``_EP_MIN_DIM_MM`` both ways (the latter excludes long-thin power
    bars on HotRod-style packages). At least 2 signal lands must remain."""
    if len(lands) < 3:
        return set()
    areas = sorted(map(_area, lands.values()))
    half = len(areas) // 2
    median = areas[half] if len(areas) % 2 else (areas[half - 1] + areas[half]) / 2.0
    big = {n for n, land in lands.items()
           if not land.drilled and _area(land) >= _EP_AREA_RATIO * median
           and min(land.size) >= _EP_MIN_DIM_MM}
    return big if len(lands) - len(big) >= 2 else set()


def exposed_lands(fp: Footprint) -> set[str]:
    """The numbers of the exposed pads and tabs of ``fp``."""
    return _exposed(_lands(fp.pads))


# --- pitch derivation ---------------------------------------------------------


def _clusters(values: list, tol: float, key: Callable = lambda v: v) -> list[list]:
    """Sorted ``values`` cut where the next one is more than ``tol`` away."""
    out: list[list] = []
    for v in sorted(values, key=key):
        if out and key(v) - key(out[-1][-1]) <= tol:
            out[-1].append(v)
        else:
            out.append([v])
    return out


def _alike(row: list[_Land]) -> list[_Land]:
    """The lands of a line that are one row: about the size of its median land.
    A small exposed pad between two leads is not their neighbour."""
    size = sorted(row, key=_area)[(len(row) - 1) // 2].size
    return [land for land in row if all(
        abs(a - b) <= 0.25 * b for a, b in zip(land.size, size, strict=True))]


def _row_pitches(lands: list[_Land], axis: int) -> list[float]:
    """The pitch along ``axis`` (0=x, 1=y) of every row of ≥ 3 lands, in the
    order the rows lie on the other axis.

    A row's pitch is its most common gap (ties → the smaller one), so one missing
    land, which only makes one doubled gap, does not change it. Facing lands of a
    two-row package share a line too, but two of them are no row: their distance
    was once reported as a "pitch" (#575)."""
    pitches = []
    for row in _clusters(lands, _ROW_CLUSTER_TOL_MM, key=lambda p: p.position[1 - axis]):
        along = sorted(land.position[axis] for land in _alike(row))
        gaps = [b - a for a, b in itertools.pairwise(along) if b - a > 1e-3]
        if len(gaps) >= _MIN_ROW - 1:
            best = max(_clusters(gaps, _GAP_CLUSTER_TOL_MM), key=lambda c: (len(c), -c[0]))
            pitches.append(sum(best) / len(best))
    return pitches


# --- graphic extents (body / courtyard) ---------------------------------------

_GRAPHIC_TAGS = {"fp_line", "fp_rect", "fp_poly", "fp_circle", "fp_arc"}


def _node_layer(node: list) -> Optional[str]:
    layer = sexpr.first(node, "layer")
    if layer is not None and len(layer) >= 2:
        return str(layer[1])
    return None


def _graphic_box(fp: Footprint, layer: str) -> Box | None:
    """The bbox of all graphics on ``layer``, or None."""
    xs: list[float] = []
    ys: list[float] = []

    def _push(x, y) -> None:
        try:
            xs.append(float(x))
            ys.append(float(y))
        except (TypeError, ValueError):
            pass

    for node in fp.raw_body:
        tag = sexpr.tag_of(node)
        if tag not in _GRAPHIC_TAGS or _node_layer(node) != layer:
            continue
        if tag == "fp_poly":
            pts = sexpr.first(node, "pts")
            for xy in (pts[1:] if pts else []):
                if isinstance(xy, list) and sexpr.tag_of(xy) == "xy" and len(xy) >= 3:
                    _push(xy[1], xy[2])
        elif tag == "fp_circle":
            c = sexpr.first(node, "center")
            e = sexpr.first(node, "end")
            if c is not None and e is not None and len(c) >= 3 and len(e) >= 3:
                try:
                    cx, cy = float(c[1]), float(c[2])
                    r = math.hypot(float(e[1]) - cx, float(e[2]) - cy)
                except (TypeError, ValueError):
                    continue
                _push(cx - r, cy - r)
                _push(cx + r, cy + r)
        else:  # fp_line / fp_rect / fp_arc — start / mid / end points
            for key in ("start", "mid", "end"):
                pt = sexpr.first(node, key)
                if pt is not None and len(pt) >= 3:
                    _push(pt[1], pt[2])
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


# --- pin-assignment transforms -------------------------------------------------

# The 8 elements of the dihedral group D4, applied to (x, y). If the pin map
# only matches the reference under a non-identity element, the generated
# footprint is rotated / mirrored relative to the reference — exactly the
# VLM row-orientation failure modes we need to *name*.
_TRANSFORMS: list[tuple[str, Callable[[float, float], tuple[float, float]]]] = [
    ("identity", lambda x, y: (x, y)),
    ("rot90", lambda x, y: (-y, x)),
    ("rot180", lambda x, y: (-x, -y)),
    ("rot270", lambda x, y: (y, -x)),
    ("mirror_x", lambda x, y: (-x, y)),
    ("mirror_y", lambda x, y: (x, -y)),
    ("mirror_diag", lambda x, y: (y, x)),
    ("mirror_antidiag", lambda x, y: (-y, -x)),
]


def _place(lands: dict[str, _Land], numbers: list[str]) -> dict[str, tuple[Point, Point]]:
    """``{number: (centre, size)}`` about the middle of ``numbers``' lands, which
    removes any difference in where the two files put their origin."""
    cx = sum(lands[n].position[0] for n in numbers) / len(numbers)
    cy = sum(lands[n].position[1] for n in numbers) / len(numbers)
    return {n: ((land.position[0] - cx, land.position[1] - cy), land.size)
            for n, land in lands.items()}


def _covered(a: tuple[Point, Point], b: tuple[Point, Point]) -> float:
    """Share of the smaller of two lands the other covers, the worse axis."""
    return min(
        max(0.0, min(a[0][i] + a[1][i] / 2, b[0][i] + b[1][i] / 2)
            - max(a[0][i] - a[1][i] / 2, b[0][i] - b[1][i] / 2)) / min(a[1][i], b[1][i])
        for i in (0, 1))


@dataclass(frozen=True)
class _Sides:
    """Both footprints, read once for every check."""

    gen: Footprint
    ref: Footprint
    g: dict[str, _Land]
    r: dict[str, _Land]
    g_ep: set[str]
    r_ep: set[str]
    shared: list[str]
    g_at: dict[str, tuple[Point, Point]]
    r_at: dict[str, tuple[Point, Point]]
    tol: FidelityTolerances

    def signal(self, which: str) -> list[_Land]:
        lands, ep = (self.g, self.g_ep) if which == "g" else (self.r, self.r_ep)
        return [land for n, land in lands.items() if n not in ep]


def _read(gen: Footprint, ref: Footprint, tol: FidelityTolerances) -> _Sides:
    g, r = _lands(gen.pads), _lands(ref.pads)
    shared = sorted(set(g) & set(r), key=_pin_sort_key)
    g_ep, r_ep = _exposed(g), _exposed(r)
    # A number with a lead and a tab here but only a tab there has another middle.
    # The numbers drawn alike say where the two files' origins are.
    alike = [n for n in shared if len(g[n].pieces) == len(r[n].pieces)]
    anchors = alike if len(alike) >= 2 else shared
    # one side's 0.95 mm exposed pad is the other's 1.05 mm one
    g_ep, r_ep = g_ep | (r_ep & set(g)), r_ep | (g_ep & set(r))
    return _Sides(gen, ref, g, r, g_ep, r_ep, shared,
                  _place(g, anchors) if shared else {}, _place(r, anchors) if shared else {},
                  tol)


# --- the comparator -------------------------------------------------------------


def diff_footprint(
    generated: Union[Footprint, Path, str],
    reference: Union[Footprint, Path, str],
    *,
    tolerances: Optional[FidelityTolerances] = None,
) -> FootprintFidelityDiff:
    """Diff a generated footprint against a trusted reference footprint.

    Accepts parsed :class:`Footprint` objects or paths to ``.kicad_mod``
    files (parsed via the repo's existing S-expr parser). Raises whatever
    :func:`parse_kicad_mod` raises on unparseable input — callers that
    need a soft failure should catch and report.

    Returns a :class:`FootprintFidelityDiff`; see module docstring for the
    check inventory, severities, and default tolerances.
    """
    tol = tolerances or DEFAULT_TOLERANCES
    gen = generated if isinstance(generated, Footprint) else parse_kicad_mod(generated)
    ref = reference if isinstance(reference, Footprint) else parse_kicad_mod(reference)

    sides = _read(gen, ref, tol)
    checks = [
        *_number_checks(sides),
        *_pitch_checks(sides),
        _row_span_check(sides),
        _pin_assignment_check(sides),
        _land_overlap_check(sides),
        _land_pieces_check(sides),
        _land_shift_check(sides),
        _pad_size_check(sides),
        *_copper_checks(sides),
        *_hole_checks(sides),
        *_exposed_pad_checks(sides),
        *_graphic_checks(sides),
    ]

    # --- grade --------------------------------------------------------------
    if any(c.status == "mismatch" and c.severity == CRITICAL for c in checks):
        fidelity = "mismatch"
    elif any(c.status == "mismatch" for c in checks):
        fidelity = "close"
    else:
        fidelity = "exact"

    return FootprintFidelityDiff(
        fidelity=fidelity,
        checks=checks,
        generated_name=gen.name,
        reference_name=ref.name,
    )


@dataclass(frozen=True)
class DrawnPackage:
    """The measures of a footprint that identify its package."""

    pins: int                                   # leads: no exposed pad, but a lead's tab
    lands: int
    pitch_mm: float | None
    row_mm: float | None                        # between the two rows of a dual-row part
    body_mm: tuple[float, float] | None         # F.Fab outline
    ep_size_mm: tuple[float, float] | None
    pitches_mm: tuple[float, ...] = ()          # of every row of three lands or more
    span_mm: tuple[float, float] | None = None  # over all lands but the exposed pads
    courtyard_mm: tuple[float, float] | None = None
    pin1_mm: Point | None = None                # centre of land 1
    pieces: int = 0                             # lands apart: a DPAK's lead 2 and tab are two


def _own_leads(number: str, lands: dict[str, _Land], ep: set[str]) -> list[_Land]:
    """The leads of an exposed land that stand apart from it: a DPAK's lead 2."""
    big = _area(lands[number])
    return [_Land(number, b, lands[number].pads) for b in lands[number].pieces
            if (b[2] - b[0]) * (b[3] - b[1]) * _EP_AREA_RATIO < big
            and not _inside(b, lands, ep - {number})]


def _counts_as_lead(number: str, lands: dict[str, _Land], ep: set[str]) -> bool:
    """An exposed pad has a number of its own past the last lead's. The tab of an
    SOT-89 has one in the middle of the count: it is that lead, widened."""
    others = [int(n) for n in set(lands) - ep if n.isdigit()]
    return number.isdigit() and int(number) > 0 and bool(others) and int(number) < max(others)


def _inside(box: Box, lands: dict[str, _Land], ep: set[str]) -> bool:
    return any(_touch(box, lands[n].box) for n in ep)


def _nearest_gap(lands: list[_Land]) -> float | None:
    """The spacing of a part with four or more leads and no row of three: the
    shortest way from one lead to a like-sized one in its row (SO-4, DIP-4)."""
    if len(lands) < 4:
        return None
    gaps = [math.dist(a.position, b.position) for a, b in itertools.combinations(lands, 2)
            if min(abs(p - q) for p, q in zip(a.position, b.position, strict=True))
            < _ROW_CLUSTER_TOL_MM and len(_alike([a, b])) == 2]
    return min(gaps, default=None)


def measure_package(fp: Footprint) -> DrawnPackage:
    lands = _lands(fp.pads)
    ep = _exposed(lands)
    signal = [land for n, land in lands.items() if n not in ep]
    apart = [lead for n in ep for lead in _own_leads(n, lands, ep)]
    joined = [n for n in ep - {lead.number for lead in apart} if _counts_as_lead(n, lands, ep)]
    pitches = [p for axis in (0, 1) for p in _row_pitches([*signal, *apart], axis)]
    pitch = min(pitches, default=None)
    if pitch is None and not joined:
        pitch = _nearest_gap([*signal, *apart])
    elif pitch is None and len(joined) == 1 and len(signal) == 2:
        # SOT-89, DPAK: the middle lead is inside the tab and leaves a double gap
        pitch = math.dist(signal[0].position, signal[1].position) / 2
    body = _opt_extent(_graphic_box(fp, "F.Fab"))
    courtyard = _opt_extent(_graphic_box(fp, "F.CrtYd"))
    leads = set(lands) - ep
    return DrawnPackage(
        pins=len(signal) + len({lead.number for lead in apart}) + len(joined),
        lands=len(lands), pitch_mm=pitch,
        row_mm=_row_distance(signal),
        body_mm=tuple(body) if body else None,
        ep_size_mm=_combined_extent(lands, ep) if ep else None,
        pitches_mm=tuple(sorted(pitches)),
        span_mm=_combined_extent(lands, leads) if leads else None,
        courtyard_mm=tuple(courtyard) if courtyard else None,
        pin1_mm=lands["1"].position if "1" in leads else None,
        pieces=sum(len(land.pieces) for land in lands.values()))


# --- check builders -------------------------------------------------------------


def _plain(dimension: str, bad: list[str], severity: str, *, ok: str = "",
           generated: object = None, reference: object = None,
           tolerance_mm: float | None = None) -> DimensionCheck:
    """A check that is a list of complaints: none means match."""
    return DimensionCheck(
        dimension=dimension, status="mismatch" if bad else "match", severity=severity,
        generated=generated, reference=reference, tolerance_mm=tolerance_mm,
        detail="; ".join(bad) if bad else ok)


def _skipped(dimension: str, severity: str, detail: str) -> DimensionCheck:
    return DimensionCheck(dimension=dimension, status="skipped", severity=severity,
                          detail=detail)


def _few(numbers: list[str], limit: int = 8) -> str:
    more = f" (+{len(numbers) - limit} more)" if len(numbers) > limit else ""
    return f"{numbers[:limit]}{more}"


def _renumbered(s: _Sides, missing: list[str], extra: list[str]) -> list[str]:
    """``"33 is numbered EP"``: a missing number whose land is there under one
    the reference does not have."""
    if not s.shared:
        return []
    return [f"land {m} is numbered {e}" for m in missing for e in extra
            if _covered(s.g_at[e], s.r_at[m]) >= _OVERLAP_CRITICAL]


def _number_checks(s: _Sides) -> list[DimensionCheck]:
    missing = sorted(set(s.r) - set(s.g), key=_pin_sort_key)
    extra = sorted(set(s.g) - set(s.r), key=_pin_sort_key)
    detail = []
    if missing:
        detail.append(f"missing from generated: {missing}")
    if extra:
        detail.append(f"extra in generated: {extra}")
    return [
        _plain("pad_count", [] if len(s.g) == len(s.r) else [
            f"generated has {len(s.g)} distinct pin numbers, reference has {len(s.r)}"],
            CRITICAL, generated=len(s.g), reference=len(s.r)),
        _plain("pin_numbers", detail + _renumbered(s, missing, extra), CRITICAL,
               generated=sorted(s.g, key=_pin_sort_key),
               reference=sorted(s.r, key=_pin_sort_key)),
    ]


def _pitch_checks(s: _Sides) -> list[DimensionCheck]:
    checks = []
    for name, axis in (("pitch_x", 0), ("pitch_y", 1)):
        gen, ref = _row_pitches(s.signal("g"), axis), _row_pitches(s.signal("r"), axis)
        if not gen or not ref:
            checks.append(_skipped(name, CRITICAL, (
                "a row of three lands on only one side; land_overlap decides"
                if gen or ref else "no row of three lands on either side")))
            continue
        # row by row: one stretched row must not hide behind a good one
        pairs = (list(zip(gen, ref, strict=True)) if len(gen) == len(ref)
                 else [(collections.Counter(map(_round4, gen)).most_common(1)[0][0],
                        collections.Counter(map(_round4, ref)).most_common(1)[0][0])])
        g, r = max(pairs, key=lambda p: abs(p[0] - p[1]))
        off = abs(g - r)
        checks.append(_plain(
            name, [f"pitch differs by {_round4(off)} mm"] if off > s.tol.pitch_mm else [],
            CRITICAL, generated=_round4(g), reference=_round4(r),
            tolerance_mm=s.tol.pitch_mm))
    return checks


def _span(lands: list[_Land]) -> list[float]:
    at = [land.position for land in lands]
    return [_round4(max(p[i] for p in at) - min(p[i] for p in at)) for i in (0, 1)]


def _row_distance(lands: list[_Land]) -> float | None:
    """How far apart the two rows are; None when there are not two. The four pins
    of a DIP-4 make two rows either way: the pitch is the shorter one."""
    span = _span(lands) if len(lands) > 1 else []
    two = [d for i, d in enumerate(span)
           if d and all(min(abs(land.position[i] - end(q.position[i] for q in lands))
                            for end in (min, max)) < 0.05 for land in lands)]
    return max(two, default=None)


def _row_span_check(s: _Sides) -> DimensionCheck:
    gen, ref = s.signal("g"), s.signal("r")
    if len(gen) < 2 or len(ref) < 2:
        return _skipped("row_span", SOFT, "fewer than two lands on a side")
    a, b = _span(gen), _span(ref)
    bad = [f"land centres span {g} mm in {axis}, reference {r} mm"
           for axis, g, r in zip("xy", a, b, strict=True) if abs(g - r) > s.tol.row_span_mm]
    return _plain("row_span", bad, SOFT, generated=a, reference=b,
                  tolerance_mm=s.tol.row_span_mm)


def _turned(at: dict[str, tuple[Point, Point]], numbers: list[str], name: str,
            tf: Callable[[float, float], Point]) -> dict[str, tuple[Point, Point]]:
    swap = name in ("rot90", "rot270", "mirror_diag", "mirror_antidiag")
    return {n: (tf(*at[n][0]), at[n][1][::-1] if swap else at[n][1]) for n in numbers}


def _order_kept(gen: dict[str, tuple[Point, Point]], ref: dict[str, tuple[Point, Point]],
                numbers: list[str]) -> bool:
    """Is every pin next to its own number once both maps are drawn equally
    large? Then the numbering is right and only the size is not."""
    def unit(at: dict[str, tuple[Point, Point]]) -> dict[str, Point]:
        w, h = (max(abs(at[n][0][i]) for n in numbers) or 1.0 for i in (0, 1))
        return {n: (at[n][0][0] / w, at[n][0][1] / h) for n in numbers}
    a, b = unit(gen), unit(ref)
    return all(min(numbers, key=lambda m: math.dist(a[n], b[m])) == n for n in numbers)


def _pin_assignment_check(s: _Sides) -> DimensionCheck:
    """Compare pin-number → position maps.

    Both sides are centred on the middle of the shared lands, then the generated
    map is tried under all 8 dihedral transforms. Identity fitting = match; a
    non-identity transform fitting = the mirrored/rotated failure modes, named;
    nothing fitting = another size, or a wrong pin map with the worst offenders
    listed. A map fits when no pin is further off than the tolerance or every pin
    still covers its own reference land.
    """
    name = "pin_assignment"
    if len(s.shared) < 2:
        return _skipped(name, CRITICAL,
                        f"only {len(s.shared)} shared pin number(s) — nothing to compare")
    # Clamp the position tolerance to 0.4x the finest pitch so an adjacent-pin
    # swap on a fine-pitch part can never hide inside the slop.
    fine = [p for which in "gr" for axis in (0, 1)
            for p in _row_pitches(s.signal(which), axis)]
    pos_tol = min([s.tol.pin_position_mm, *(0.4 * p for p in fine)])
    maps = {t: _turned(s.g_at, s.shared, t, tf) for t, tf in _TRANSFORMS}
    errors = {t: max(math.dist(at[n][0], s.r_at[n][0]) for n in s.shared)
              for t, at in maps.items()}
    fits = [t for t, at in maps.items() if errors[t] <= pos_tol or all(
        _covered(at[n], s.r_at[n]) >= _OVERLAP_CRITICAL for n in s.shared)]
    identity = _round4(errors["identity"])
    values = {"generated": identity, "reference": 0.0, "tolerance_mm": _round4(pos_tol)}
    if "identity" in fits:
        return _plain(name, [], CRITICAL, **values, ok=(
            f"{len(s.shared)} shared pins align (max offset {identity} mm)"))
    if fits:
        best = min(fits, key=errors.__getitem__)
        kind = "MIRRORED" if "mirror" in best else "ROTATED"
        return _plain(name, [
            (f"pin map is {kind} relative to reference — it matches only under the {best} "
            f"transform (max offset {_round4(errors[best])} mm); as-emitted, pins are up "
            f"to {identity} mm from where the reference puts them")], CRITICAL, **values)
    if _order_kept(maps["identity"], s.r_at, s.shared):
        return _plain(name, [
            (f"the pin order is the reference's but the size is not: pins are up to "
            f"{identity} mm from where the reference puts them")], CRITICAL, **values)
    return _plain(name, [_wrong_map(s, maps, errors, pos_tol)], CRITICAL, **values)


def _wrong_map(s: _Sides, maps: dict, errors: dict[str, float], pos_tol: float) -> str:
    turned = next((t for t, at in maps.items() if _order_kept(at, s.r_at, s.shared)), None)
    if turned:
        kind = "MIRRORED" if "mirror" in turned else "ROTATED"
        return (f"pin map is {kind} relative to reference (its order fits only under the "
                f"{turned} transform) and the size differs too")
    best = min(errors, key=errors.__getitem__)
    off = {n: math.dist(s.g_at[n][0], s.r_at[n][0]) for n in s.shared}
    listed = [
        f"pin {n}: generated ({_round4(s.g_at[n][0][0])}, {_round4(s.g_at[n][0][1])}) vs "
        f"reference ({_round4(s.r_at[n][0][0])}, {_round4(s.r_at[n][0][1])}) "
        f"(Δ{_round4(off[n])} mm)"
        for n in sorted(off, key=off.__getitem__, reverse=True)[:8] if off[n] > pos_tol]
    return ("WRONG PIN MAP — no rigid transform reconciles generated and "
            f"reference pin positions (best: {best} leaves max offset "
            f"{_round4(errors[best])} mm). Worst offenders: " + "; ".join(listed))


def _land_overlap_check(s: _Sides) -> DimensionCheck:
    if len(s.shared) < 2:
        return _skipped("land_overlap", CRITICAL, "fewer than two shared pin numbers")
    covered = {n: _covered(s.g_at[n], s.r_at[n]) for n in s.shared}
    worst = min(covered, key=covered.__getitem__)
    limit = _OVERLAP_SOFT if covered[worst] >= _OVERLAP_CRITICAL else _OVERLAP_CRITICAL
    low = [n for n in s.shared if covered[n] < limit]
    bad = [(f"the lands of {len(low)}/{len(covered)} pins meet by less than {limit:.0%} "
           f"of the smaller one; worst pin {worst}: {covered[worst]:.0%}")] if low else []
    return _plain("land_overlap", bad, SOFT if limit == _OVERLAP_SOFT else CRITICAL,
                  generated=round(covered[worst], 3), reference=1.0)


def _pieces_at(lands: dict[str, _Land], at: dict[str, tuple[Point, Point]],
               ) -> dict[str, list[tuple[Point, Point]]]:
    """Every number's separate lands as ``(centre, size)`` in the shared frame."""
    out = {}
    for n, land in lands.items():
        dx, dy = (at[n][0][i] - land.position[i] for i in (0, 1))
        out[n] = [(((b[0] + b[2]) / 2 + dx, (b[1] + b[3]) / 2 + dy), (b[2] - b[0], b[3] - b[1]))
                  for b in land.pieces]
    return out


def _land_pieces_check(s: _Sides) -> DimensionCheck:
    """Is every separate land of a number where the reference has that number?

    A DPAK's lead 2 and its tab share a number. Exchange it with lead 1's, and the
    box around both still covers every lead, so the other checks see nothing."""
    name = "land_pieces"
    split = [n for n in s.shared if max(len(s.g[n].pieces), len(s.r[n].pieces)) > 1]
    if not split or len(s.shared) < 2:
        return _skipped(name, CRITICAL, "no pin has lands apart from each other")
    gen, ref = _pieces_at(s.g, s.g_at), _pieces_at(s.r, s.r_at)

    def on(piece: tuple[Point, Point], lands: list) -> bool:
        return any(_covered(piece, other) >= _OVERLAP_CRITICAL for other in lands)

    wrong, odd = [], []
    for n in split:
        for mine, theirs, whose in ((gen, ref, "generated"), (ref, gen, "reference")):
            for piece in mine[n]:
                if on(piece, theirs[n]):
                    continue
                there = next((m for m in theirs if m != n and on(piece, theirs[m])), None)
                at = f"({_round4(piece[0][0])}, {_round4(piece[0][1])})"
                other = "reference" if whose == "generated" else "generated"
                biggest = max(math.prod(p[1]) for p in mine[n])
                if there is None and whose == "reference" and len(mine[n]) > 1 and (
                        n in s.r_ep and math.prod(piece[1]) > biggest / 2):
                    wrong.append(f"the tab of pin {n} is missing")
                elif there is not None:
                    wrong.append(f"WRONG PIN MAP: the {whose} land of pin {n} at {at} is pin "
                                 f"{there} on the {other} side")
                else:
                    odd.append(f"pin {n} has a further land at {at} on the {whose} side only")
    return _plain(name, wrong or odd, CRITICAL if wrong else SOFT,
                  ok=f"the separate lands of pins {_few(split)} agree")


def _slid(a: tuple[Point, Point], b: tuple[Point, Point], axis: int) -> float:
    """How far land ``a`` was moved along ``axis`` from ``b``. A longer or a shorter land
    moves one of its two edges, or both apart; a moved one takes both along."""
    low, high = ((a[0][axis] + k * a[1][axis] / 2) - (b[0][axis] + k * b[1][axis] / 2)
                 for k in (-1, 1))
    return min(abs(low), abs(high)) if low * high > 0 else 0.0


def _land_opposite(lands: dict[str, _Land], numbers: list[str]) -> str | None:
    """The tab of an SOT-223: one large land, and all of the others in a row."""
    if len(numbers) < 4:
        return None
    first, second = sorted(numbers, key=lambda n: -math.prod(lands[n].size))[:2]
    rest = [lands[n] for n in numbers if n != first]
    large = math.prod(lands[first].size) >= 2 * math.prod(lands[second].size)
    return first if large and min(_span(rest)) <= _ROW_CLUSTER_TOL_MM else None


def _lead_row(lands: dict[str, _Land], ends: list[str], big: list[str]) -> list[float]:
    """How far the leads lie apart in x and in y. A DPAK of two leads, one of them with
    the tab's number, has one other land: then the small land of that number counts too."""
    row = [lands[n] for n in ends]
    if len(row) == 1:
        row += [min((_Land(n, box, lands[n].pads) for box in lands[n].pieces),
                    key=lambda land: math.prod(land.size))
                for n in big if len(lands[n].pieces) > 1]
    return _span(row) if len(row) > 1 else [1.0, 1.0]


def _land_shift_check(s: _Sides) -> DimensionCheck:
    """Is each piece of a lead with its tab, and each tab, where the reference has it?

    The lead and the tab of a DPAK have one number, and the box around both hides that
    one of them moved. A tab is also so large that a shift of a pad's width leaves most
    of it covered, so the shift itself is measured, from the leads with one land."""
    name = "land_shift"
    ends = [n for n in s.shared if n not in s.g_ep | s.r_ep
            and len(s.g[n].pieces) == len(s.r[n].pieces) == 1]
    big = [n for n in s.shared if n in s.r_ep or len(s.r[n].pieces) > 1]
    if not big and (tab := _land_opposite(s.r, ends)):
        big, ends = [tab], [n for n in ends if n != tab]
    spread = _lead_row(s.r, ends, big)
    if not big or not ends or min(spread) > _ROW_CLUSTER_TOL_MM:
        return _skipped(name, SOFT, "no tab beside one row of leads")
    row = spread.index(max(spread))
    gen, ref = (_pieces_at(lands, _place(lands, ends)) for lands in (s.g, s.r))
    bad = []
    for n in big:
        for piece in gen[n]:
            there = max(ref[n], key=lambda other: _covered(piece, other))
            along, away = _slid(piece, there, row), _slid(piece, there, 1 - row)
            if not (along > _SHIFT_ALONG_MM or away > _SHIFT_AWAY_MM
                    or _OVERLAP_CRITICAL <= _covered(piece, there) < _SHIFT_COVER):
                continue
            bad.append(f"the {piece[1][0]:.4g} x {piece[1][1]:.4g} mm land of pin {n} sits "
                       f"{along:.2g} mm along the row and {away:.2g} mm across it from where the "
                       f"reference has it, seen from the other leads")
    return _plain(name, bad, SOFT, ok=f"the lands of pins {_few(big)} are where they belong")


def _pad_size_check(s: _Sides) -> DimensionCheck:
    """Per-pin w×h deltas over the shared signal lands."""
    pins = [n for n in s.shared if n not in s.r_ep]
    tol = s.tol.pad_size_mm
    if not pins:
        return _skipped("pad_size", SOFT, "no shared signal lands to compare")

    def delta(n: str) -> float:
        return max(abs(a - b) for a, b in zip(s.g[n].size, s.r[n].size, strict=True))

    def ratio(n: str) -> float:
        return min(min(a, b) / max(a, b)
                   for a, b in zip(s.g[n].size, s.r[n].size, strict=True))

    offenders = [n for n in pins if delta(n) > tol]
    if not offenders:
        count = f"{len(pins)} pads compared"
        return _plain("pad_size", [], SOFT, generated=count, reference=count,
                      tolerance_mm=tol, ok=f"all {len(pins)} compared pads within ±{tol} mm")
    worst = max(offenders, key=delta)
    tiny = min(offenders, key=ratio)
    critical = ratio(tiny) < _SIZE_RATIO_CRITICAL
    n = tiny if critical else worst
    gen, ref = list(map(_round4, s.g[n].size)), list(map(_round4, s.r[n].size))
    return _plain("pad_size", [
        (f"{len(offenders)}/{len(pins)} pads exceed ±{tol} mm; worst pin {n}: "
        f"{gen[0]}×{gen[1]} vs reference {ref[0]}×{ref[1]} (Δ{_round4(delta(n))} mm)")],
        CRITICAL if critical else SOFT, generated=gen, reference=ref, tolerance_mm=tol)


def _copper_checks(s: _Sides) -> list[DimensionCheck]:
    """What kind of pad, on which face, open to solder."""
    types = [n for n in s.shared if s.g[n].drilled != s.r[n].drilled]

    def faces(land: _Land) -> set[str]:
        return {side for p in land.pads for side in copper_sides(p)}

    def pasted(fp: Footprint, land: _Land) -> bool:
        windows = [land_box(p) for p in fp.pads if is_aperture(p)
                   and any(x.endswith(".Paste") for x in p.layers)]
        x0, y0, x1, y1 = land.box
        return any(x.endswith(".Paste") for p in land.pads for x in p.layers) or any(
            w[0] < x1 and x0 < w[2] and w[1] < y1 and y0 < w[3] for w in windows)

    flipped = [n for n in s.shared if not faces(s.g[n]) & faces(s.r[n])]
    bare_ref = set(find_unmasked_lands(s.ref))
    bare = [n for n in find_unmasked_lands(s.gen) if n not in bare_ref]
    dry = [n for n in s.shared if n not in s.r_ep and not s.g[n].drilled
           and not s.r[n].drilled and not pasted(s.gen, s.g[n]) and pasted(s.ref, s.r[n])]

    def kinds(lands: dict[str, _Land], pins: list[str]) -> str:
        return "through-hole" if lands[pins[0]].drilled else "SMD"

    return [
        _plain("pad_type", [(f"pins {_few(types)} are {kinds(s.g, types)}, "
                            f"{kinds(s.r, types)} in the reference")] if types else [], CRITICAL),
        _plain("copper_side", [(f"pins {_few(flipped)} have their copper on the other face "
                               f"of the board")] if flipped else [], CRITICAL),
        _plain("solder_mask", [(f"the solder mask covers pins {_few(bare)}: nothing can be "
                               f"soldered there")] if bare else [], CRITICAL),
        _plain("solder_paste", [f"no paste on pins {_few(dry)}, the reference has it"]
               if dry else [], SOFT),
    ]


def _hole_size(pad: Pad) -> tuple[float, float]:
    """A hole's (narrow, long) size: a round one is both."""
    a, b = pad.drill_slot_mm or (pad.drill_mm or 0.0, pad.drill_mm or 0.0)
    return min(a, b), max(a, b)


def _hole_checks(s: _Sides) -> list[DimensionCheck]:
    pins = [n for n in s.shared if s.g[n].drilled and s.r[n].drilled]
    out = []
    if pins:
        # (generated - reference) of the tighter direction, smallest and largest
        def slack(n: str) -> float:
            g, r = _hole_size(s.g[n].pads[0]), _hole_size(s.r[n].pads[0])
            return min(a - b for a, b in zip(g, r, strict=True))
        small, large = min(pins, key=slack), max(pins, key=slack)
        under = slack(small) < -s.tol.drill_under_mm - 1e-6
        over = slack(large) > s.tol.drill_over_mm + 1e-6
        n = large if over and not under else small
        g, r = _hole_size(s.g[n].pads[0]), _hole_size(s.r[n].pads[0])
        text = (f"pin {n}'s hole is {g[0]:g} x {g[1]:g} mm, reference {r[0]:g} x {r[1]:g} mm"
                + (": the lead may not go in" if under else ""))
        out.append(_plain("drill", [text] if under or over else [],
                          SOFT if over and not under else CRITICAL,
                          generated=list(g), reference=list(r),
                          tolerance_mm=s.tol.drill_over_mm if over and not under
                          else s.tol.drill_under_mm))
    pegs = [p for p in s.ref.pads if p.pad_type == "np_thru_hole"]
    if pegs and s.shared:
        dx, dy = (s.r[s.shared[0]].position[i] - s.r_at[s.shared[0]][0][i]
                  - s.g[s.shared[0]].position[i] + s.g_at[s.shared[0]][0][i] for i in (0, 1))
        holes = [p for p in s.gen.pads if p.pad_type == "np_thru_hole"]
        lost = [p for p in pegs if not any(
            math.dist((h.position_mm[0] + dx, h.position_mm[1] + dy), p.position_mm)
            <= s.tol.pin_position_mm
            and _hole_size(h)[0] >= _hole_size(p)[0] - s.tol.drill_under_mm for h in holes)]
        out.append(_plain("mechanical_holes", [
            (f"{len(lost)} of the reference's {len(pegs)} unplated holes missing, first at "
            f"{lost[0].position_mm} mm")] if lost else [], SOFT,
            generated=len(holes), reference=len(pegs)))
    return out


def _exposed_pad_checks(s: _Sides) -> list[DimensionCheck]:
    """Presence is judged by place as well as by number: a renumbered exposed pad
    is there, and ``pin_numbers`` says what is wrong with it."""
    def there(ep: set[str], mine: dict, other: dict) -> bool:
        return all(any(_covered(at, other[n]) >= _OVERLAP_CRITICAL
                       and math.prod(at[1]) >= 0.2 * math.prod(other[n][1])
                       for at in mine.values()) for n in ep)

    gen_has = bool(s.g_ep) or (bool(s.r_ep) and bool(s.shared) and there(s.r_ep, s.g_at, s.r_at))
    ref_has = bool(s.r_ep) or (bool(s.g_ep) and bool(s.shared) and there(s.g_ep, s.r_at, s.g_at))
    bad = []
    if gen_has != ref_has:
        bad = [f"reference has an exposed pad ({sorted(s.r_ep)}) but generated does not"
               if ref_has else
               f"generated has an exposed pad ({sorted(s.g_ep)}) but reference does not"]
    out = [_plain("thermal_ep", bad, CRITICAL, generated=gen_has, reference=ref_has,
                  ok=(f"both have an exposed pad (generated pad(s) {sorted(s.g_ep)}, "
                      f"reference pad(s) {sorted(s.r_ep)})") if ref_has else "")]
    if s.g_ep and s.r_ep:
        (gw, gh), (rw, rh) = _combined_extent(s.g, s.g_ep), _combined_extent(s.r, s.r_ep)
        ok = max(abs(gw - rw), abs(gh - rh)) <= s.tol.ep_size_mm
        out.append(_plain("thermal_ep_size", [] if ok else [
            f"EP {gw}×{gh} vs reference {rw}×{rh} mm"], SOFT, generated=[gw, gh],
            reference=[rw, rh], tolerance_mm=s.tol.ep_size_mm))
    return out


def _graphic_checks(s: _Sides) -> list[DimensionCheck]:
    checks = []
    boxes = {}
    for name, layer in (("body_extent", "F.Fab"), ("courtyard_extent", "F.CrtYd")):
        gen, ref = boxes[layer] = _graphic_box(s.gen, layer), _graphic_box(s.ref, layer)
        if gen is None or ref is None:
            absent = [n for n, box in (("generated", gen), ("reference", ref)) if box is None]
            checks.append(DimensionCheck(
                dimension=name, status="skipped", severity=SOFT,
                generated=_opt_extent(gen), reference=_opt_extent(ref),
                detail=f"no {layer} graphics on: {', '.join(absent)}"))
            continue
        (gw, gh), (rw, rh) = _opt_extent(gen), _opt_extent(ref)
        if not _is_outline(gen, ref):
            checks.append(DimensionCheck(
                dimension=name, status="skipped", severity=SOFT, generated=[gw, gh],
                reference=[rw, rh], detail=f"one side draws no outline on {layer}"))
            continue
        ok = max(abs(gw - rw), abs(gh - rh)) <= s.tol.body_mm
        across = lies_across((gw, gh), (rw, rh), s.tol.body_mm)
        checks.append(_plain(name, [] if ok and not across else [
            f"{layer} extent {gw}×{gh} vs reference {rw}×{rh} mm"
            + (": the body lies across its lands" if across else "")], SOFT,
            generated=[gw, gh], reference=[rw, rh], tolerance_mm=s.tol.body_mm))
    checks.append(_body_offset_check(s, boxes))
    return checks


def lies_across(gen: Sequence[float], ref: Sequence[float], tol: float) -> bool:
    """Does an outline fit another one clearly better with its sides exchanged?"""
    exchanged = max(abs(gen[0] - ref[1]), abs(gen[1] - ref[0]))
    straight = max(abs(gen[0] - ref[0]), abs(gen[1] - ref[1]))
    short, long = sorted(ref)
    enough = min(_ACROSS_MM, (long - short) / 2) if long > _OBLONG * short else _ACROSS_MM
    return exchanged <= tol and straight - exchanged > enough


def _is_outline(gen: Box, ref: Box) -> bool:
    """Do both boxes show the outline of a part, and not one of them a mere dot? The
    long side is compared with the long one: a DIP-32's body that lies across is six
    times as wide as it should be, and an outline all the same."""
    return all(min(a, b) > _IS_OUTLINE * max(a, b)
               for a, b in zip(sorted(_opt_extent(gen)), sorted(_opt_extent(ref)), strict=True))


def _body_offset_check(s: _Sides, boxes: dict) -> DimensionCheck:
    """Does the body sit on the lands where the reference has it? All lands may
    agree with each other and still be drawn beside the part (#575).

    Outlines of two sizes (one with the leads, one without) have the same middle on a
    symmetric package. On one with a tab they do not, so their size counts as slack."""
    name = "body_offset"
    def unlike(gen: Box, ref: Box) -> float:
        return max(abs(a - b) for a, b in zip(_opt_extent(gen), _opt_extent(ref), strict=True))

    # a courtyard of another size follows another rule and says nothing of the body
    drawn = [(layer, gen, ref) for layer, (gen, ref) in boxes.items()
             if gen and ref and _is_outline(gen, ref)
             and (layer == "F.Fab" or unlike(gen, ref) <= s.tol.body_mm)]
    if not drawn or not s.shared:
        return _skipped(name, SOFT, "no outline of like size on both sides")

    layer, gen, ref = next((d for d in drawn if unlike(*d[1:]) <= s.tol.body_mm), drawn[0])
    n = s.shared[0]
    off = [((box[i] + box[i + 2]) / 2) - (lands[n].position[i] - at[n][0][i])
           for box, lands, at in ((gen, s.g, s.g_at), (ref, s.r, s.r_at)) for i in (0, 1)]
    away = _round4(math.hypot(off[0] - off[2], off[1] - off[3]))
    same = unlike(gen, ref) <= s.tol.body_mm
    limit = s.tol.body_offset_soft_mm
    if not same:
        around = _around(land.box for land in s.r.values())
        lopsided = any(abs(ref[i] + ref[i + 2] - around[i] - around[i + 2]) > 0.2 for i in (0, 1))
        limit = s.tol.body_offset_mm + (unlike(gen, ref) if lopsided else 0.0)
    return _plain(name, [(f"the {layer} outline sits {away} mm from where the reference "
                          f"has it against the lands")] if away > limit else [],
                  CRITICAL if same and away > s.tol.body_offset_mm else SOFT,
                  generated=[_round4(v) for v in off[:2]],
                  reference=[_round4(v) for v in off[2:]], tolerance_mm=_round4(limit))


# --- small utils -----------------------------------------------------------------


def _combined_extent(lands: dict[str, _Land], numbers: set[str]) -> tuple[float, float]:
    """Bbox (w, h) of a group of lands."""
    boxes = [lands[n].box for n in numbers]
    return (_round4(max(b[2] for b in boxes) - min(b[0] for b in boxes)),
            _round4(max(b[3] for b in boxes) - min(b[1] for b in boxes)))


def _pin_sort_key(num: str) -> tuple:
    """Sort '2' before '10', and 'A2' before 'A10' (BGA)."""
    parts = re.split(r"(\d+)", num)
    # Each token becomes (type_rank, value) so int/str never compare directly
    # (mixed pin vocabularies like "1" vs "A1" would otherwise TypeError).
    return tuple(
        (0, int(p)) if p.isdigit() else (1, p) for p in parts if p != ""
    )


def _opt_extent(box: Box | None) -> list[float] | None:
    return None if box is None else [_round4(box[2] - box[0]), _round4(box[3] - box[1])]


__all__ = [
    "DEFAULT_TOLERANCES",
    "DimensionCheck",
    "DrawnPackage",
    "FidelityTolerances",
    "FootprintFidelityDiff",
    "diff_footprint",
    "exposed_lands",
    "lies_across",
    "measure_package",
]
