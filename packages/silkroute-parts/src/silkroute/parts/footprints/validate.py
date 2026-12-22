"""Post-construction validation for ``.kicad_mod`` files.

KiCad's footprint editor checks for pad overlaps visually but won't refuse
to save a bad footprint, and there's no ``kicad-cli`` subcommand for
footprint-only DRC. This module does the most common structural check —
"do any two pads of different pin numbers overlap?" — from each pad's real
outline (:mod:`.pad_land`): turned pads, rounded shapes and custom primitives
included (#575). It used to compare unrotated bounding boxes, which reported
KiCad's own footprints as shorted and passed pads turned into each other.

Two failure modes this catches in practice:
  * Round THT pads larger than pin pitch (the canonical TO-92 + DIP
    footprint trap when copying the datasheet's max pad dimension).
  * SOIC / TSSOP pad rows that the dispatcher rotated wrong, ending up
    with the same X coords for opposite-side pads.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Union

from silkroute.core import sexpr
from silkroute.parts.footprints.pad_land import (
    copper_sides,
    drawn_mask_boxes,
    has_copper,
    is_aperture,
    land_box,
    land_overlap_mm,
    mask_sides,
    net_tie_groups,
)
from silkroute.parts.footprints.parse import Footprint, Pad, parse_kicad_mod
from silkroute.parts.footprints.shared_pads import may_coincide, pad_signals
from silkroute.parts.footprints.silk_geometry import (
    PadShape,
    SilkInk,
    ink_reaches_pad,
    pad_shape,
    silk_ink,
)


@dataclass(frozen=True)
class PadOverlap:
    """One reported overlap between two pads with different pin numbers."""
    pad_a: str
    pad_b: str
    overlap_x_mm: float
    overlap_y_mm: float

    @property
    def area_mm2(self) -> float:
        return self.overlap_x_mm * self.overlap_y_mm

    def short_str(self) -> str:
        return (
            f"pads {self.pad_a} ↔ {self.pad_b} overlap "
            f"{self.overlap_x_mm:.3f} × {self.overlap_y_mm:.3f} mm "
            f"({self.area_mm2:.3f} mm²)"
        )


def find_pad_overlaps(
    footprint: Footprint, *, tolerance_mm: float = 1e-6,
    coincident_tolerance_mm: float = 0.01,
) -> list[PadOverlap]:
    """Return every pair of pads (with different numbers) whose copper overlaps.

    Excluded from the report:
      - **Same-number pads** — share a net by definition (e.g. an SOIC's
        exposed pad numbered the same as a corner pin).
      - **Exactly 2 coincident pads that may share the place** — different
        numbers, identical position (within ``coincident_tolerance_mm``), and
        either one net by standard (:mod:`.shared_pads`: USB-C A1 + B12 is one
        GND land) or on opposite copper (a card edge). Two coincident pads of
        different signals are a short and are reported (SR-3051).
        Three or more pads at the same coord stays flagged — that's the
        extractor-crash signature (no real connector has 3+ stacked pads).
      - **Pads with no copper in common** — a front and a back contact, or a
        paste / mask window (#575).
      - **Declared net ties** — ``(net_tie_pad_groups ...)`` says they touch.

    ``tolerance_mm`` is the slop allowed before an edge-touch counts as an
    overlap; the default treats sub-micrometer numerical dust as a non-overlap.
    """
    overlaps: list[PadOverlap] = []
    pads = [p for p in footprint.pads
            if p.number and p.pad_type != "np_thru_hole" and has_copper(p)]
    boxes = [land_box(p) for p in pads]
    ties = net_tie_groups(footprint)

    # Count how many pads share each rounded position. The USB-C exemption
    # only fires for groups of EXACTLY 2 pads — 3+ at the same coord is the
    # extractor-crash pattern that the stacked-at-origin check also flags.
    def _coord_key(p) -> tuple[float, float]:
        return (
            round(p.position_mm[0] / coincident_tolerance_mm) * coincident_tolerance_mm,
            round(p.position_mm[1] / coincident_tolerance_mm) * coincident_tolerance_mm,
        )

    signals = pad_signals(footprint)
    coord_counts: dict[tuple[float, float], int] = {}
    for p in pads:
        coord_counts[_coord_key(p)] = coord_counts.get(_coord_key(p), 0) + 1

    for i, a in enumerate(pads):
        for j in range(i + 1, len(pads)):
            b, ba, bb = pads[j], boxes[i], boxes[j]
            overlap_x = min(ba[2], bb[2]) - max(ba[0], bb[0])
            overlap_y = min(ba[3], bb[3]) - max(ba[1], bb[1])
            if (a.number == b.number or overlap_x <= tolerance_mm
                    or overlap_y <= tolerance_mm):
                continue
            if any(a.number in tie and b.number in tie for tie in ties):
                continue
            if not copper_sides(a) & copper_sides(b):
                continue
            # 2-pad coincident overlap of ONE signal (USB-C A/B power pairs), or
            # on opposite copper, is intentional. 3+ pads at same coord stays an error.
            if (
                _coord_key(a) == _coord_key(b)
                and coord_counts[_coord_key(a)] == 2
                and may_coincide(signals, a, b)
            ):
                continue
            # The boxes meet; the outlines decide (#575).
            if land_overlap_mm(a, b) > tolerance_mm:
                overlaps.append(PadOverlap(
                    pad_a=a.number, pad_b=b.number,
                    overlap_x_mm=overlap_x, overlap_y_mm=overlap_y,
                ))
    return overlaps


# --- graphics-layer geometry (courtyard presence + silk-over-pad) ----------
#
# ``find_pad_overlaps`` reasons about pad *copper* only. The presence /
# manufacturability checks below reason about the graphics layers that the
# parser preserves verbatim in ``Footprint.raw_body`` — F.CrtYd (courtyard)
# and F.SilkS (silkscreen). The silk checks test the printed strokes against
# the real pad shape (:mod:`.silk_geometry`, SR-2766), not bboxes.

_GRAPHIC_TAGS = {"fp_line", "fp_rect", "fp_poly", "fp_circle", "fp_arc"}
_SILK_LAYERS = {"F.SilkS", "B.SilkS"}
_COURTYARD_LAYERS = {"F.CrtYd", "B.CrtYd"}


def _node_layer(node: list) -> Optional[str]:
    layer = sexpr.first(node, "layer")
    if layer is not None and len(layer) >= 2:
        return str(layer[1])
    return None


def silk_obstacle_name(pad: Pad) -> str:
    """The report key of a pad in :func:`find_silk_over_pads`: its number, or
    ``"<unnumbered@x,y>"`` for an unnumbered copper pad (a mount / shield tab)
    and ``"<npth@x,y>"`` for a non-plated hole (SR-2742)."""
    x, y = pad.position_mm
    if pad.pad_type == "np_thru_hole":
        return f"<npth@{x:g},{y:g}>"
    return pad.number or f"<unnumbered@{x:g},{y:g}>"


def _silk_copper_obstacles(footprint: Footprint) -> list[tuple[str, PadShape]]:
    """Every copper land silk must stay off: numbered pins AND unnumbered
    mount / shield tabs (SR-2742). NPTH holes are :func:`_silk_hole_obstacles`."""
    return [
        (silk_obstacle_name(p), pad_shape(p))
        for p in footprint.pads
        if p.pad_type != "np_thru_hole" and has_copper(p)
    ]


def _silk_hole_obstacles(footprint: Footprint) -> list[tuple[str, PadShape]]:
    """Every NPTH hole, as its pad outline grown to at least the drill
    diameter. Silk over a hole is drilled away, so a pin-1 mark there vanishes
    on the fab (SR-2742)."""
    return [
        (silk_obstacle_name(p), pad_shape(p, min_size_mm=p.drill_mm or 0.0))
        for p in footprint.pads if p.pad_type == "np_thru_hole"
    ]


def _silk_inks(footprint: Footprint) -> list[SilkInk]:
    """The printed ink of every silkscreen graphic that carries coordinates."""
    out = []
    for node in footprint.raw_body:
        if sexpr.tag_of(node) not in _GRAPHIC_TAGS:
            continue
        layer = _node_layer(node)
        if layer not in _SILK_LAYERS:
            continue
        ink = silk_ink(node, layer)
        if ink is not None:
            out.append(ink)
    return out


def _silk_hits(
    footprint: Footprint, obstacles: list[tuple[str, PadShape, float]],
    tolerance_mm: float,
) -> list[tuple[str, str]]:
    """``(obstacle_name, silk_layer)`` pairs where a silk stroke, ring or fill
    comes within the obstacle's clearance of its shape by more than
    ``tolerance_mm`` (SR-2766), deduplicated, in first-seen order."""
    seen: set[tuple[str, str]] = set()
    hits: list[tuple[str, str]] = []
    for ink in _silk_inks(footprint):
        for name, shape, clearance in obstacles:
            key = (name, ink.layer)
            if key in seen:
                continue
            if ink_reaches_pad(ink, shape, clearance_mm=clearance,
                               tolerance_mm=tolerance_mm):
                seen.add(key)
                hits.append(key)
    return hits


def find_silk_over_holes(
    footprint: Footprint, *, tolerance_mm: float = 1e-6,
    clearance_mm: float = 0.0,
) -> list[tuple[str, str]]:
    """Return ``("<npth@x,y>", silk_layer)`` pairs where a silkscreen
    graphic's ink comes within ``clearance_mm`` of an NPTH hole: the
    hole-clearance sibling of :func:`find_silk_over_pads` (SR-2742)."""
    holes = [(n, h, clearance_mm) for n, h in _silk_hole_obstacles(footprint)]
    return _silk_hits(footprint, holes, tolerance_mm)


def find_silk_over_pads(
    footprint: Footprint, *, tolerance_mm: float = 1e-6,
    include_holes: bool = True, hole_clearance_mm: float = 0.0,
) -> list[tuple[str, str]]:
    """Return ``(pad_name, silk_layer)`` pairs where an F.SilkS / B.SilkS
    graphic's ink lands on a copper pad, or (``include_holes``, the default)
    comes within ``hole_clearance_mm`` of an NPTH hole.

    Silkscreen printed over exposed pad copper is a real fabrication defect
    (silk won't adhere to bare/HASL copper and smears into the joint), and the
    fab clips it, which can remove a pin-1 mark without anyone noticing.

    The test is geometric (SR-2766): each stroke is a segment with half its
    width, each pad a rounded rectangle in its own rotated frame, and ink hits
    when the distance between them is below that half-width. A straight
    stroke across a pad is therefore seen (its bbox has zero height, so the
    old bbox test missed it), and an outline that merely encloses a pad is
    not reported. Filled polygons and circles count their interior; an
    unfilled circle counts only its ring. Deduplicated per (pad, layer).

    Every copper pad counts, numbered or not (SR-2742): an unnumbered mount /
    shield tab is named ``"<unnumbered@x,y>"`` and an NPTH hole
    ``"<npth@x,y>"`` (:func:`silk_obstacle_name`)."""
    obstacles = [(n, s, 0.0) for n, s in _silk_copper_obstacles(footprint)]
    if include_holes:
        obstacles += [(n, h, hole_clearance_mm)
                      for n, h in _silk_hole_obstacles(footprint)]
    return _silk_hits(footprint, obstacles, tolerance_mm)


def has_courtyard(footprint: Footprint) -> bool:
    """True when the footprint draws any graphic on an F.CrtYd / B.CrtYd
    layer. A footprint with no courtyard can't be placement-checked by
    KiCad's DRC (overlapping-courtyard rule) and is flagged by
    :func:`validate_footprint`."""
    for node in footprint.raw_body:
        if sexpr.tag_of(node) in _GRAPHIC_TAGS and _node_layer(node) in _COURTYARD_LAYERS:
            return True
    return False


# --- solder mask / paste expansion sanity (issue SR-86 stretch) --------------
#
# KiCad resolves a pad's mask/paste aperture from the pad-level override,
# else the footprint-level default, else the board default. We can only
# grade what the .kicad_mod itself specifies — pads with no explicit values
# inherit board settings we can't see, so they're skipped, not assumed.
#
# Nominal ranges (cited so the magic numbers have a source):
#
# * Solder MASK expansion: IPC-7351 land-pattern practice is 0–0.1 mm per
#   side with 0.05 mm the common nominal (KiCad's own default board setting
#   ships 0). We flag > 0.127 mm (5 mil): at a 0.5 mm-pitch package the
#   pad-to-pad air gap is ~0.25 mm, so two 0.127 mm expansions leave zero
#   mask web — below any fab's minimum sliver width (~0.1 mm).
# * Solder PASTE aperture: IPC-7525 stencil-design practice is a 1:1
#   aperture down to ~10% linear reduction (0 to -10%). A POSITIVE margin /
#   ratio prints paste past the land onto mask/laminate — solder balling
#   and bridging risk — and is flagged; there is no legitimate positive
#   nominal.
# * A mask margin at or below -min(pad_dim)/2 closes the aperture entirely:
#   the pad is buried under mask and unsolderable. That's an error, not a
#   style warning.
_MASK_EXPANSION_MAX_MM = 0.127
_MASK_PASTE_PAD_LIMIT = 5  # sample size in issue descriptions
# KiCad writes a footprint-level margin of 1e-6 to say "not the board's".
_PASTE_ROUNDING_MM = 1e-3
_BALL_PASTE_OVERPRINT_MM = 0.06


def _is_ball_grid(pads: list[Pad]) -> bool:
    """Every land square or round and numbered like a ball (A1, AB12)."""
    return len(pads) >= 4 and all(
        re.fullmatch(r"[A-Z]{1,2}\d{1,2}", p.number)
        and abs(p.size_mm[0] - p.size_mm[1]) < 1e-6 for p in pads)


def _sample_of(numbers: list[str]) -> str:
    """The first few of ``numbers``, and how many more there are."""
    shown = numbers[:_MASK_PASTE_PAD_LIMIT]
    more = f" (+{len(numbers) - len(shown)} more)" if len(numbers) > len(shown) else ""
    return f"{shown}{more}"


def find_unmasked_lands(footprint: Footprint) -> list[str]:
    """Numbers of the lands no solder-mask opening reaches (#575).

    The fab covers such a land with mask, so nothing can be soldered to it. A
    number is fine when any of its pads opens the mask on a face its copper is
    on, or when a mask window (an aperture pad, or a shape drawn on ``*.Mask``,
    KiCad's way to define an exposed pad by its mask) lies on it. A net tie is
    covered on purpose."""
    if net_tie_groups(footprint):
        return []
    windows = drawn_mask_boxes(footprint) + [
        (side, land_box(p)) for p in footprint.pads if is_aperture(p)
        for side in mask_sides(p)]

    def opened(pad: Pad) -> bool:
        sides = copper_sides(pad)
        if sides & mask_sides(pad):
            return True
        x0, y0, x1, y1 = land_box(pad)
        return any(side in sides and wx0 < x1 and x0 < wx1 and wy0 < y1 and y0 < wy1
                   for side, (wx0, wy0, wx1, wy1) in windows)

    lands: dict[str, list[Pad]] = {}
    for pad in footprint.pads:
        if pad.number and pad.pad_type != "np_thru_hole" and has_copper(pad):
            lands.setdefault(pad.number, []).append(pad)
    return [number for number, pads in lands.items() if not any(map(opened, pads))]


def _unmasked_issues(footprint: Footprint) -> list[FootprintValidationIssue]:
    bare = find_unmasked_lands(footprint)
    if not bare:
        return []
    return [FootprintValidationIssue(
        severity="error", kind="pad_no_mask_opening",
        description=(
            f"{len(bare)} numbered pad(s) have copper but no solder-mask "
            f"opening ({_sample_of(bare)}) — the mask covers them and nothing "
            f"can be soldered there"
        ),
        pad_a=bare[0],
    )]


def _copperless_numbers(pads: list[Pad]) -> list[str]:
    """SMD pads that should be a land and have no copper. A paste / mask window
    is not one when it is unnumbered, or when its number has copper elsewhere:
    KiCad and the vendors split an exposed pad's paste that way (#575)."""
    with_copper = {p.number for p in pads if p.number and has_copper(p)}
    return [
        p.number or "<unnumbered>" for p in pads
        if p.pad_type == "smd" and not has_copper(p)
        and not (is_aperture(p) and (not p.number or p.number in with_copper))
    ]


def _lands_at_origin(pads: list[Pad]) -> int:
    """Different lands centred on the origin. An exposed pad's thermal vias and
    paste windows sit there too, under one number, and are not a pile-up."""
    here = [p for p in pads if max(map(abs, p.position_mm)) <= _STACKED_AT_ORIGIN_TOLERANCE_MM]
    return (len({p.number for p in here if p.number})
            + sum(1 for p in here if not p.number))


def find_mask_paste_issues(footprint: Footprint) -> list["FootprintValidationIssue"]:
    """Grade explicit solder-mask / solder-paste expansions on SMD pads.

    Returns a list of :class:`FootprintValidationIssue` (empty when nothing
    is specified or everything is in range). Aggregated per issue kind so a
    64-pad part with a bad footprint-level default yields one finding, not
    64.
    """
    smd = [p for p in footprint.pads if p.pad_type == "smd" and p.number]
    # A ball land prints a little over its copper on purpose (#575): KiCad's own
    # BGA / CSP footprints do, up to 0.053 mm a side.
    paste_max = (_BALL_PASTE_OVERPRINT_MM if _is_ball_grid(smd)
                 else _PASTE_ROUNDING_MM)

    buried: list[str] = []       # mask aperture closed — error
    excessive: list[str] = []    # mask expansion beyond the sliver limit
    paste_pos: list[str] = []    # paste aperture larger than the land

    for p in smd:
        mask = (
            p.solder_mask_margin_mm
            if p.solder_mask_margin_mm is not None
            else footprint.solder_mask_margin_mm
        )
        if mask is not None and any(l.endswith("Mask") for l in p.layers):
            if mask <= -min(p.size_mm) / 2:
                buried.append(p.number)
            elif mask > _MASK_EXPANSION_MAX_MM:
                excessive.append(p.number)

        paste = (
            p.solder_paste_margin_mm
            if p.solder_paste_margin_mm is not None
            else footprint.solder_paste_margin_mm
        )
        ratio = (
            p.solder_paste_margin_ratio
            if p.solder_paste_margin_ratio is not None
            else footprint.solder_paste_ratio
        )
        if any(l.endswith("Paste") for l in p.layers) and (
            (paste is not None and paste > paste_max)
            or (ratio is not None and ratio > 0)
        ):
            paste_pos.append(p.number)

    issues: list[FootprintValidationIssue] = []
    if buried:
        issues.append(FootprintValidationIssue(
            severity="error", kind="mask_covers_pad",
            description=(
                f"{len(buried)} pad(s) have a solder-mask margin at or below "
                f"-half the pad size ({_sample_of(buried)}) — the mask aperture "
                f"closes entirely and the pad is unsolderable"
            ),
            pad_a=buried[0],
        ))
    if excessive:
        issues.append(FootprintValidationIssue(
            severity="warning", kind="mask_expansion_excessive",
            description=(
                f"{len(excessive)} pad(s) specify solder-mask expansion > "
                f"{_MASK_EXPANSION_MAX_MM} mm ({_sample_of(excessive)}) — "
                f"IPC-7351 practice is 0-0.1 mm per side (nominal 0.05); "
                f"beyond {_MASK_EXPANSION_MAX_MM} mm the mask web between "
                f"fine-pitch pads drops below the ~0.1 mm fab minimum"
            ),
            pad_a=excessive[0],
        ))
    if paste_pos:
        issues.append(FootprintValidationIssue(
            severity="warning", kind="paste_expansion_positive",
            description=(
                f"{len(paste_pos)} pad(s) specify a POSITIVE solder-paste "
                f"margin/ratio ({_sample_of(paste_pos)}) — paste would print "
                f"past the land onto mask/laminate (balling + bridging "
                f"risk); IPC-7525 stencil practice is 1:1 down to ~-10%, "
                f"never positive"
            ),
            pad_a=paste_pos[0],
        ))
    return issues


def check_kicad_mod(
    target: Union[Footprint, Path, str], *, tolerance_mm: float = 1e-6,
) -> list[PadOverlap]:
    """Convenience: accept either a parsed ``Footprint`` or a path to a
    ``.kicad_mod`` file and run :func:`find_pad_overlaps`."""
    fp = target if isinstance(target, Footprint) else parse_kicad_mod(target)
    return find_pad_overlaps(fp, tolerance_mm=tolerance_mm)


# --- broader structural validation ----------------------------------------
#
# ``find_pad_overlaps`` is the strict-correctness check — two pads on
# different nets that would short. Real-world LCSC / Ultra Librarian
# bundles bring a wider class of issues we want to surface BEFORE handing
# the file to KiCad: malformed-but-parseable S-expr, fiducial pads with
# blank numbers (cosmetic but spammy in netlists), pads all stacked at the
# origin (the canonical "extraction crashed mid-way" signal). Returning a
# structured report lets the caller decide what's a soft warning vs a
# hard refusal.


@dataclass(frozen=True)
class FootprintValidationIssue:
    """One finding from :func:`validate_footprint`.

    ``severity`` semantics:

    * ``"error"`` — the file is unusable: pad overlap that would short
      nets, no pads at all, unparseable S-expression. Caller should
      refuse to ship the part or at least loudly warn the user.
    * ``"warning"`` — likely a real problem but the file may still be
      usable. Stacked-at-origin pads, missing pad numbers, missing
      reference designator.
    * ``"info"`` — diagnostic only. Layer summary, pad-count summary —
      not currently emitted but reserved for future debug output.
    """
    severity: str
    kind: str
    description: str
    pad_a: Optional[str] = None
    pad_b: Optional[str] = None


@dataclass(frozen=True)
class FootprintValidationReport:
    """Outcome of :func:`validate_footprint`.

    ``ok`` is True when no ``"error"``-severity issues were found — the
    file is structurally usable. Warnings can still be present.
    """
    ok: bool
    path: str
    pad_count: int
    issues: tuple[FootprintValidationIssue, ...]
    parse_error: Optional[str] = None

    def errors(self) -> list[FootprintValidationIssue]:
        return [i for i in self.issues if i.severity == "error"]

    def warnings(self) -> list[FootprintValidationIssue]:
        return [i for i in self.issues if i.severity == "warning"]

    def summary_lines(self) -> list[str]:
        """Human-friendly one-line-per-issue list for log output / agent
        warnings[]. Errors come first so they're not buried under noise."""
        return [
            f"[{i.severity}] {i.kind}: {i.description}"
            for i in sorted(
                self.issues,
                key=lambda j: {"error": 0, "warning": 1, "info": 2}.get(j.severity, 3),
            )
        ]


# Heuristic for "everything piled at the origin" — the canonical bug
# signature when an extractor or converter dropped pad coordinates. We
# consider it triggered when 3+ pads have centers within 0.1 mm of (0, 0).
_STACKED_AT_ORIGIN_TOLERANCE_MM = 0.1
_STACKED_AT_ORIGIN_MIN_PADS = 3


def _silk_issues(
    fp: Footprint, tolerance_mm: float,
) -> list[FootprintValidationIssue]:
    """``silk_over_pad`` (copper, numbered or not) and ``silk_over_hole``
    (NPTH) warnings for :func:`validate_footprint` (SR-86, SR-2742)."""
    issues = []
    for pad_num, layer in find_silk_over_pads(
            fp, tolerance_mm=tolerance_mm, include_holes=False):
        issues.append(FootprintValidationIssue(
            severity="warning", kind="silk_over_pad",
            description=(
                f"{layer} graphic overlaps copper pad {pad_num} — "
                f"silkscreen printed over an exposed land is a "
                f"fabrication defect (won't adhere, smears into the joint)"
            ),
            pad_a=pad_num,
        ))
    for hole, layer in find_silk_over_holes(fp, tolerance_mm=tolerance_mm):
        issues.append(FootprintValidationIssue(
            severity="warning", kind="silk_over_hole",
            description=(
                f"{layer} graphic reaches non-plated hole {hole} — the fab "
                f"drills it away, so whatever it marks is lost"
            ),
            pad_a=hole,
        ))
    return issues


def validate_footprint(
    target: Union[Footprint, Path, str],
    *,
    expected_pad_count: Optional[int] = None,
    tolerance_mm: float = 1e-6,
    include_graphics_checks: bool = False,
    include_mask_paste_checks: bool = False,
) -> FootprintValidationReport:
    """Run a battery of structural checks on a footprint.

    Used by the tier-4 (LCSC) and tier-5 (DigiKey + UL) fetch paths to
    catch quality issues in third-party CAD before handing files to the
    agent. ``find_pad_overlaps`` is the strict-correctness piece; the
    rest catch the looser "this bundle looks wrong" cases.

    ``expected_pad_count`` (optional) lets the caller assert against a
    ground-truth count from the manufacturer's datasheet — useful when
    LCSC's free conversion lost pads, common on TQFP / QFN parts. Thermal vias
    share their land's number, so the count of distinct numbers may answer it.

    Errors: no pads, pads of different numbers that touch, a numbered pad
    without copper, and a land the solder mask covers
    (:func:`find_unmasked_lands`, #575). Unnumbered paste / mask windows are
    not pads here.

    ``include_graphics_checks`` (default False, preserving the copper-only
    behaviour the fetch-path callers rely on) additionally inspects the
    graphics layers and emits two datasheet-fidelity issue kinds (issue SR-86):

    * ``courtyard_missing`` (warning) — no F.CrtYd / B.CrtYd geometry, so
      KiCad's placement DRC can't reason about the part's keep-out.
    * ``silk_over_pad`` (warning) — an F.SilkS / B.SilkS stroke lands on
      a copper pad (numbered or not), a real fabrication defect.
    * ``silk_over_hole`` (warning) — a silk graphic reaches an NPTH hole,
      which the fab drills away (SR-2742).

    ``include_mask_paste_checks`` (default False, same reasoning) runs
    :func:`find_mask_paste_issues` — solder-mask / solder-paste expansion
    sanity against IPC-7351 / IPC-7525 nominal ranges (issue SR-86 stretch):

    * ``mask_covers_pad`` (error) — a mask margin that closes the aperture.
    * ``mask_expansion_excessive`` (warning) — expansion > 0.127 mm/side.
    * ``paste_expansion_positive`` (warning) — paste printed past the land.

    The compliance verdict on a generated part turns both flags on; the
    third-party-CAD fetch validators leave them off (their courtyards and
    silk aren't ours to grade).

    Returns a :class:`FootprintValidationReport`. Never raises on
    malformed input — parse errors come back as a report with
    ``parse_error`` set and ``ok=False``.
    """
    path_str = str(target) if not isinstance(target, Footprint) else "<in-memory>"
    issues: list[FootprintValidationIssue] = []

    if isinstance(target, Footprint):
        fp = target
    else:
        try:
            fp = parse_kicad_mod(target)
        except Exception as exc:  # noqa: BLE001 — surface as a structured error
            return FootprintValidationReport(
                ok=False, path=path_str, pad_count=0,
                issues=(FootprintValidationIssue(
                    severity="error", kind="unparseable",
                    description=f"could not parse .kicad_mod: {exc}",
                ),),
                parse_error=str(exc),
            )

    # Paste / mask windows are not pads a part solders to: they neither count
    # nor need a number (#575).
    pads = [p for p in fp.pads if not (is_aperture(p) and not p.number)]
    pad_count = len(pads)

    # --- error: no pads at all ----------------------------------------------
    if pad_count == 0:
        issues.append(FootprintValidationIssue(
            severity="error", kind="no_pads",
            description="footprint has zero pads — unusable as a copper part",
        ))

    # --- error: pad overlaps (existing strict check) ------------------------
    for ov in find_pad_overlaps(fp, tolerance_mm=tolerance_mm):
        issues.append(FootprintValidationIssue(
            severity="error", kind="pad_overlap",
            description=ov.short_str(),
            pad_a=ov.pad_a, pad_b=ov.pad_b,
        ))

    # --- warning: stacked at origin ----------------------------------------
    if pad_count >= _STACKED_AT_ORIGIN_MIN_PADS:
        at_origin = _lands_at_origin(pads)
        if at_origin >= _STACKED_AT_ORIGIN_MIN_PADS:
            issues.append(FootprintValidationIssue(
                severity="warning", kind="stacked_at_origin",
                description=(
                    f"{at_origin} of {pad_count} pads are within "
                    f"{_STACKED_AT_ORIGIN_TOLERANCE_MM} mm of the origin — "
                    f"likely an extraction/conversion error that lost pad "
                    f"coordinates"
                ),
            ))

    # --- warning: pads with blank / missing numbers ------------------------
    # Some Ultra Librarian footprints emit unnumbered pads for fiducials or
    # alignment marks — KiCad accepts them but ERC will spam "unconnected"
    # warnings unless they're flagged as no-net. Surface so the caller can
    # decide whether to clean them up.
    blank_count = sum(1 for p in pads if not p.number)
    if blank_count > 0:
        issues.append(FootprintValidationIssue(
            severity="warning", kind="blank_pad_numbers",
            description=(
                f"{blank_count} pad(s) with blank number — often fiducials or "
                f"alignment marks. KiCad will treat them as unconnected; mark "
                f"them as connect / no-net pads to suppress ERC noise"
            ),
        ))

    # --- warning: expected vs actual pad count -----------------------------
    # Same-number pads repeat (an exposed pad and its vias, split lands), so the
    # count of distinct numbers may answer the expectation too.
    distinct = len({p.number for p in pads if p.number})
    if expected_pad_count is not None and expected_pad_count not in (pad_count, distinct):
        issues.append(FootprintValidationIssue(
            severity="warning", kind="pad_count_mismatch",
            description=(
                f"expected {expected_pad_count} pads; found {pad_count} "
                f"({distinct} distinct numbers). Check whether converter "
                f"dropped pads or whether exposed-pad numbering inflated the "
                f"count"
            ),
        ))

    # --- warning: copper pads missing a copper layer -----------------------
    # The classic broken-fp signature: a pad with type=smd but no F.Cu /
    # B.Cu in its layer list. Real KiCad shows this as "pad with no copper"
    # and silently excludes it from the netlist.
    bad_copper = _copperless_numbers(pads)
    if bad_copper:
        issues.append(FootprintValidationIssue(
            severity="error", kind="smd_pad_no_copper_layer",
            description=(
                f"{len(bad_copper)} SMD pad(s) have no copper layer "
                f"({_sample_of(bad_copper)}) — KiCad will silently exclude these "
                f"from the netlist"
            ),
        ))

    # --- error: a land the solder mask covers (#575) ------------------------
    issues.extend(_unmasked_issues(fp))

    # --- graphics-layer fidelity checks (opt-in, issue SR-86) -----------------
    # Only evaluated when the caller asks (the compliance verdict does; the
    # copper-only fetch validators don't). Both are warnings — they don't
    # make the file unusable, but a manufacturing/placement reviewer wants
    # them surfaced.
    if include_graphics_checks and pad_count > 0:
        if not has_courtyard(fp):
            issues.append(FootprintValidationIssue(
                severity="warning", kind="courtyard_missing",
                description=(
                    "no F.CrtYd / B.CrtYd geometry — KiCad's placement DRC "
                    "(overlapping-courtyard rule) can't reason about this "
                    "part's keep-out"
                ),
            ))
        issues.extend(_silk_issues(fp, tolerance_mm))

    # --- mask / paste expansion sanity (opt-in, issue SR-86 stretch) ----------
    if include_mask_paste_checks and pad_count > 0:
        issues.extend(find_mask_paste_issues(fp))

    has_errors = any(i.severity == "error" for i in issues)
    return FootprintValidationReport(
        ok=not has_errors,
        path=path_str,
        pad_count=pad_count,
        issues=tuple(issues),
    )
