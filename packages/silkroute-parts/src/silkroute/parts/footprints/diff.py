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
  the named set difference (missing / extra pins). **critical**
* ``pitch_x`` / ``pitch_y``        — grid pitch derived robustly from pad
  positions (mode of same-row / same-column centre gaps; handles two-row
  SOIC/TSSOP, quad QFN/QFP, and BGA grids). **critical**
* ``pin_assignment``               — the killer check: does pin *n* sit where
  the reference puts pin *n*?  Searched over the 8 dihedral transforms so a
  mirrored or rotated pin map is *named* as such, not just "far away".
  **critical**
* ``thermal_ep``                   — exposed-pad presence. **critical**
* ``pad_size``                     — per-pad w×h deltas (rotation-normalized).
  **soft**
* ``thermal_ep_size``              — EP w×h delta. **soft**
* ``body_extent`` / ``courtyard_extent`` — F.Fab / F.CrtYd graphic extents.
  **soft**; skipped when either side has no graphics on the layer (the
  minimal emitter may not draw them — presence gating is session-3 scope).

Grading: any **critical** mismatch ⇒ ``"mismatch"``; only **soft**
mismatches ⇒ ``"close"``; everything within tolerance ⇒ ``"exact"``.
``skipped`` checks never affect the grade.

Default tolerances (mm) — see :class:`FidelityTolerances`:

* pitch ±0.05 — real VLM pitch misreads are ≥0.1 (0.5 vs 0.65 etc.).
* pin position ±0.35, clamped to 0.4× the derived pitch so an
  adjacent-pin swap on a 0.4 mm QFN is still caught.
* pad size ±0.15 — vendor land patterns legitimately differ from IPC
  nominals by ~0.1 mm across density levels; beyond that is "close".
* body / courtyard extents ±0.5 — drawing conventions differ.
* EP size ±0.3.

Same-numbered pads (split EP, USB-C stacked pads, paste-window sub-pads)
are collapsed to their centroid — a "pin site" — before pitch and
assignment analysis, so vendor paste-splitting doesn't false-alarm.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Union

from silkroute.core import sexpr
from silkroute.parts.footprints.parse import Footprint, Pad, parse_kicad_mod

# --- tolerances --------------------------------------------------------------


@dataclass(frozen=True)
class FidelityTolerances:
    """Numeric slop (mm) allowed per dimension before a mismatch is declared."""

    pitch_mm: float = 0.05
    pin_position_mm: float = 0.35
    pad_size_mm: float = 0.15
    body_mm: float = 0.5
    ep_size_mm: float = 0.3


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
# Exposed-pad heuristic: area ≥ this multiple of the median pad area...
_EP_AREA_RATIO = 4.0
# ...AND no dimension smaller than this (excludes long-but-thin power bars).
_EP_MIN_DIM_MM = 1.0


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


def _pad_area(p: Pad) -> float:
    return p.size_mm[0] * p.size_mm[1]


def _oriented_size(p: Pad) -> tuple[float, float]:
    """Pad size with the pad's own rotation folded in (90/270 swaps w↔h),
    so a QFN side pad expressed as rotated (0.25 0.6 @90°) compares equal
    to one expressed as (0.6 0.25 @0°)."""
    w, h = p.size_mm
    if abs(p.rotation_deg % 180.0 - 90.0) < 1e-6:
        return (h, w)
    return (w, h)


@dataclass(frozen=True)
class _PinSite:
    """All same-numbered pads collapsed to one logical pin location."""

    number: str
    position: tuple[float, float]      # centroid of the pads
    size: Optional[tuple[float, float]]  # oriented size; None when multi-pad
    pad_count: int


def _pin_sites(pads: list[Pad]) -> dict[str, _PinSite]:
    by_num: dict[str, list[Pad]] = {}
    for p in pads:
        if p.number:
            by_num.setdefault(p.number, []).append(p)
    sites: dict[str, _PinSite] = {}
    for num, group in by_num.items():
        cx = sum(p.position_mm[0] for p in group) / len(group)
        cy = sum(p.position_mm[1] for p in group) / len(group)
        size = _oriented_size(group[0]) if len(group) == 1 else None
        sites[num] = _PinSite(
            number=num, position=(cx, cy), size=size, pad_count=len(group),
        )
    return sites


def _split_thermal_ep(pads: list[Pad]) -> tuple[list[Pad], list[Pad]]:
    """Partition numbered pads into (signal pads, exposed-pad pads).

    Heuristic: an EP is an SMD pad whose area is ≥ ``_EP_AREA_RATIO`` × the
    median pad area AND whose smallest dimension is ≥ ``_EP_MIN_DIM_MM``
    (the latter excludes long-thin power bars on HotRod-style packages).
    At least 2 signal pads must remain or nothing is classified as EP.
    """
    numbered = [p for p in pads if p.number]
    if len(numbered) < 3:
        return numbered, []
    areas = sorted(_pad_area(p) for p in numbered)
    n = len(areas)
    median = (
        areas[n // 2] if n % 2 == 1 else (areas[n // 2 - 1] + areas[n // 2]) / 2.0
    )
    ep = [
        p for p in numbered
        if p.pad_type == "smd"
        and _pad_area(p) >= _EP_AREA_RATIO * median
        and min(p.size_mm) >= _EP_MIN_DIM_MM
    ]
    if len(numbered) - len(ep) < 2:
        return numbered, []
    ep_ids = {id(p) for p in ep}
    signal = [p for p in numbered if id(p) not in ep_ids]
    return signal, ep


# --- pitch derivation ---------------------------------------------------------


def _cluster_1d(values: list[float], tol: float) -> list[list[float]]:
    if not values:
        return []
    ordered = sorted(values)
    clusters: list[list[float]] = [[ordered[0]]]
    for v in ordered[1:]:
        if v - clusters[-1][-1] <= tol:
            clusters[-1].append(v)
        else:
            clusters.append([v])
    return clusters


def _axis_pitch(points: list[tuple[float, float]], axis: int) -> Optional[float]:
    """Dominant centre-to-centre gap along ``axis`` (0=x, 1=y) among pads
    that share a row/column on the *other* axis.

    Robust by construction: gaps are clustered (±0.05 mm) and the most
    populated cluster wins (ties → the smaller gap, since lead-span gaps on
    quad packages are always larger than the pitch). A single missing pad
    only contributes one doubled gap, which loses the vote; a wrong pitch
    shifts *every* gap and therefore shifts the winner.

    Returns ``None`` when no two pads share a row/column — e.g. ``pitch_y``
    of a single-row chip part.
    """
    other = 1 - axis
    ordered = sorted(points, key=lambda s: s[other])
    if not ordered:
        return None
    rows: list[list[tuple[float, float]]] = [[ordered[0]]]
    for s in ordered[1:]:
        if s[other] - rows[-1][-1][other] <= _ROW_CLUSTER_TOL_MM:
            rows[-1].append(s)
        else:
            rows.append([s])
    gaps: list[float] = []
    for row in rows:
        vs = sorted(s[axis] for s in row)
        gaps.extend(b - a for a, b in zip(vs, vs[1:]) if b - a > 1e-3)
    if not gaps:
        return None
    clusters = _cluster_1d(gaps, _GAP_CLUSTER_TOL_MM)
    clusters.sort(key=lambda c: (-len(c), c[0]))
    best = clusters[0]
    return sum(best) / len(best)


# --- graphic extents (body / courtyard) ---------------------------------------

_GRAPHIC_TAGS = {"fp_line", "fp_rect", "fp_poly", "fp_circle", "fp_arc"}


def _node_layer(node: list) -> Optional[str]:
    layer = sexpr.first(node, "layer")
    if layer is not None and len(layer) >= 2:
        return str(layer[1])
    return None


def _graphic_extent(fp: Footprint, layer: str) -> Optional[tuple[float, float]]:
    """(width, height) of the bbox of all graphics on ``layer``, or None."""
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
    return (max(xs) - min(xs), max(ys) - min(ys))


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


def _centered(sites: dict[str, _PinSite], numbers: list[str]) -> dict[str, tuple[float, float]]:
    cx = sum(sites[n].position[0] for n in numbers) / len(numbers)
    cy = sum(sites[n].position[1] for n in numbers) / len(numbers)
    return {n: (sites[n].position[0] - cx, sites[n].position[1] - cy) for n in numbers}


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

    checks: list[DimensionCheck] = []

    gen_signal, gen_ep = _split_thermal_ep(gen.pads)
    ref_signal, ref_ep = _split_thermal_ep(ref.pads)
    gen_sites = _pin_sites([p for p in gen.pads if p.number])
    ref_sites = _pin_sites([p for p in ref.pads if p.number])

    # --- pad_count (distinct pin numbers) --------------------------------
    gen_count, ref_count = len(gen_sites), len(ref_sites)
    checks.append(DimensionCheck(
        dimension="pad_count",
        status="match" if gen_count == ref_count else "mismatch",
        severity=CRITICAL,
        generated=gen_count, reference=ref_count,
        detail=(
            "" if gen_count == ref_count
            else f"generated has {gen_count} distinct pin numbers, reference has {ref_count}"
        ),
    ))

    # --- pin_numbers (named set difference) -------------------------------
    missing = sorted(set(ref_sites) - set(gen_sites), key=_pin_sort_key)
    extra = sorted(set(gen_sites) - set(ref_sites), key=_pin_sort_key)
    detail_parts = []
    if missing:
        detail_parts.append(f"missing from generated: {missing}")
    if extra:
        detail_parts.append(f"extra in generated: {extra}")
    checks.append(DimensionCheck(
        dimension="pin_numbers",
        status="match" if not (missing or extra) else "mismatch",
        severity=CRITICAL,
        generated=sorted(gen_sites, key=_pin_sort_key),
        reference=sorted(ref_sites, key=_pin_sort_key),
        detail="; ".join(detail_parts),
    ))

    # --- pitch (x and y, signal pads only, per-number sites) --------------
    gen_sig_sites = _pin_sites(gen_signal)
    ref_sig_sites = _pin_sites(ref_signal)
    gen_pts = [s.position for s in gen_sig_sites.values()]
    ref_pts = [s.position for s in ref_sig_sites.values()]
    pitches: dict[str, tuple[Optional[float], Optional[float]]] = {}
    for name, axis in (("pitch_x", 0), ("pitch_y", 1)):
        gp = _axis_pitch(gen_pts, axis)
        rp = _axis_pitch(ref_pts, axis)
        pitches[name] = (gp, rp)
        if gp is None and rp is None:
            checks.append(DimensionCheck(
                dimension=name, status="skipped", severity=CRITICAL,
                detail="no two pads share a row/column on either side",
            ))
        elif gp is None or rp is None:
            checks.append(DimensionCheck(
                dimension=name, status="mismatch", severity=CRITICAL,
                generated=_opt_round(gp), reference=_opt_round(rp),
                tolerance_mm=tol.pitch_mm,
                detail=(
                    "pitch derivable on only one side — pad rows collapsed "
                    "or grid structure differs"
                ),
            ))
        else:
            ok = abs(gp - rp) <= tol.pitch_mm
            checks.append(DimensionCheck(
                dimension=name,
                status="match" if ok else "mismatch",
                severity=CRITICAL,
                generated=_round4(gp), reference=_round4(rp),
                tolerance_mm=tol.pitch_mm,
                detail="" if ok else f"pitch differs by {_round4(abs(gp - rp))} mm",
            ))

    # --- pin assignment (the killer check) --------------------------------
    checks.append(_pin_assignment_check(gen_sites, ref_sites, pitches, tol))

    # --- pad size (per shared signal pin, single-pad numbers only) --------
    checks.append(_pad_size_check(gen_sig_sites, ref_sig_sites, tol))

    # --- thermal EP presence + size ---------------------------------------
    gen_has_ep, ref_has_ep = bool(gen_ep), bool(ref_ep)
    if gen_has_ep == ref_has_ep:
        checks.append(DimensionCheck(
            dimension="thermal_ep", status="match", severity=CRITICAL,
            generated=gen_has_ep, reference=ref_has_ep,
            detail="" if not ref_has_ep else (
                f"both have an exposed pad "
                f"(generated pad(s) {sorted({p.number for p in gen_ep})}, "
                f"reference pad(s) {sorted({p.number for p in ref_ep})})"
            ),
        ))
    else:
        checks.append(DimensionCheck(
            dimension="thermal_ep", status="mismatch", severity=CRITICAL,
            generated=gen_has_ep, reference=ref_has_ep,
            detail=(
                "reference has an exposed pad "
                f"({sorted({p.number for p in ref_ep})}) but generated does not"
                if ref_has_ep else
                "generated has an exposed pad "
                f"({sorted({p.number for p in gen_ep})}) but reference does not"
            ),
        ))
    if gen_has_ep and ref_has_ep:
        gw, gh = _combined_extent(gen_ep)
        rw, rh = _combined_extent(ref_ep)
        ok = abs(gw - rw) <= tol.ep_size_mm and abs(gh - rh) <= tol.ep_size_mm
        checks.append(DimensionCheck(
            dimension="thermal_ep_size",
            status="match" if ok else "mismatch",
            severity=SOFT,
            generated=[_round4(gw), _round4(gh)],
            reference=[_round4(rw), _round4(rh)],
            tolerance_mm=tol.ep_size_mm,
            detail="" if ok else (
                f"EP {_round4(gw)}×{_round4(gh)} vs reference {_round4(rw)}×{_round4(rh)} mm"
            ),
        ))

    # --- body / courtyard extents ------------------------------------------
    for name, layer in (("body_extent", "F.Fab"), ("courtyard_extent", "F.CrtYd")):
        ge = _graphic_extent(gen, layer)
        re_ = _graphic_extent(ref, layer)
        if ge is None or re_ is None:
            side = []
            if ge is None:
                side.append("generated")
            if re_ is None:
                side.append("reference")
            checks.append(DimensionCheck(
                dimension=name, status="skipped", severity=SOFT,
                generated=_opt_pair(ge), reference=_opt_pair(re_),
                detail=f"no {layer} graphics on: {', '.join(side)}",
            ))
            continue
        ok = abs(ge[0] - re_[0]) <= tol.body_mm and abs(ge[1] - re_[1]) <= tol.body_mm
        checks.append(DimensionCheck(
            dimension=name,
            status="match" if ok else "mismatch",
            severity=SOFT,
            generated=[_round4(ge[0]), _round4(ge[1])],
            reference=[_round4(re_[0]), _round4(re_[1])],
            tolerance_mm=tol.body_mm,
            detail="" if ok else (
                f"{layer} extent {_round4(ge[0])}×{_round4(ge[1])} vs "
                f"reference {_round4(re_[0])}×{_round4(re_[1])} mm"
            ),
        ))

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


# --- check builders -------------------------------------------------------------


def _pin_assignment_check(
    gen_sites: dict[str, _PinSite],
    ref_sites: dict[str, _PinSite],
    pitches: dict[str, tuple[Optional[float], Optional[float]]],
    tol: FidelityTolerances,
) -> DimensionCheck:
    """Compare pin-number → position maps.

    Both sides are centred on the centroid of the shared pins (removes
    origin-convention offsets), then the generated map is tested under all
    8 dihedral transforms. Identity within tolerance = match; a non-identity
    transform matching = the mirrored/rotated failure modes, named; nothing
    matching = a wrong pin map, with the worst offenders listed.
    """
    shared = sorted(set(gen_sites) & set(ref_sites), key=_pin_sort_key)
    if len(shared) < 2:
        return DimensionCheck(
            dimension="pin_assignment", status="skipped", severity=CRITICAL,
            detail=f"only {len(shared)} shared pin number(s) — nothing to compare",
        )

    # Clamp the position tolerance to 0.4× the finest derived pitch so an
    # adjacent-pin swap on a fine-pitch part can never hide inside the slop.
    known_pitches = [
        p for pair in pitches.values() for p in pair if p is not None and p > 0
    ]
    pos_tol = tol.pin_position_mm
    if known_pitches:
        pos_tol = min(pos_tol, 0.4 * min(known_pitches))

    gen_c = _centered(gen_sites, shared)
    ref_c = _centered(ref_sites, shared)

    def _max_err(tf: Callable[[float, float], tuple[float, float]]) -> float:
        worst = 0.0
        for n in shared:
            tx, ty = tf(*gen_c[n])
            rx, ry = ref_c[n]
            worst = max(worst, math.hypot(tx - rx, ty - ry))
        return worst

    errors = {name: _max_err(tf) for name, tf in _TRANSFORMS}
    identity_err = errors["identity"]

    if identity_err <= pos_tol:
        return DimensionCheck(
            dimension="pin_assignment", status="match", severity=CRITICAL,
            generated=_round4(identity_err), reference=0.0,
            tolerance_mm=_round4(pos_tol),
            detail=(
                f"{len(shared)} shared pins align "
                f"(max offset {_round4(identity_err)} mm)"
            ),
        )

    best_name = min(errors, key=lambda k: errors[k])
    best_err = errors[best_name]
    if best_name != "identity" and best_err <= pos_tol:
        kind = "MIRRORED" if "mirror" in best_name else "ROTATED"
        return DimensionCheck(
            dimension="pin_assignment", status="mismatch", severity=CRITICAL,
            generated=_round4(identity_err), reference=0.0,
            tolerance_mm=_round4(pos_tol),
            detail=(
                f"pin map is {kind} relative to reference — it matches only "
                f"under the {best_name} transform (max offset "
                f"{_round4(best_err)} mm); as-emitted, pins are up to "
                f"{_round4(identity_err)} mm from where the reference puts them"
            ),
        )

    # No rigid transform reconciles the maps: a genuinely wrong pin map.
    offenders = sorted(
        (
            (n, math.hypot(gen_c[n][0] - ref_c[n][0], gen_c[n][1] - ref_c[n][1]))
            for n in shared
        ),
        key=lambda t: -t[1],
    )
    listed = [
        (
            f"pin {n}: generated ({_round4(gen_c[n][0])}, {_round4(gen_c[n][1])}) "
            f"vs reference ({_round4(ref_c[n][0])}, {_round4(ref_c[n][1])}) "
            f"(Δ{_round4(d)} mm)"
        )
        for n, d in offenders[:8]
        if d > pos_tol
    ]
    return DimensionCheck(
        dimension="pin_assignment", status="mismatch", severity=CRITICAL,
        generated=_round4(identity_err), reference=0.0,
        tolerance_mm=_round4(pos_tol),
        detail=(
            "WRONG PIN MAP — no rigid transform reconciles generated and "
            f"reference pin positions (best: {best_name} leaves max offset "
            f"{_round4(best_err)} mm). Worst offenders: " + "; ".join(listed)
        ),
    )


def _pad_size_check(
    gen_sites: dict[str, _PinSite],
    ref_sites: dict[str, _PinSite],
    tol: FidelityTolerances,
) -> DimensionCheck:
    """Per-pin w×h deltas over shared single-pad pin numbers (soft)."""
    comparable = [
        n for n in sorted(set(gen_sites) & set(ref_sites), key=_pin_sort_key)
        if gen_sites[n].size is not None and ref_sites[n].size is not None
    ]
    if not comparable:
        return DimensionCheck(
            dimension="pad_size", status="skipped", severity=SOFT,
            detail="no shared single-pad pin numbers to compare",
        )
    offenders: list[tuple[str, float]] = []
    for n in comparable:
        gw, gh = gen_sites[n].size  # type: ignore[misc]
        rw, rh = ref_sites[n].size  # type: ignore[misc]
        delta = max(abs(gw - rw), abs(gh - rh))
        if delta > tol.pad_size_mm:
            offenders.append((n, delta))
    if not offenders:
        return DimensionCheck(
            dimension="pad_size", status="match", severity=SOFT,
            generated=f"{len(comparable)} pads compared",
            reference=f"{len(comparable)} pads compared",
            tolerance_mm=tol.pad_size_mm,
            detail=f"all {len(comparable)} compared pads within ±{tol.pad_size_mm} mm",
        )
    offenders.sort(key=lambda t: -t[1])
    worst_n, worst_d = offenders[0]
    gw, gh = gen_sites[worst_n].size  # type: ignore[misc]
    rw, rh = ref_sites[worst_n].size  # type: ignore[misc]
    return DimensionCheck(
        dimension="pad_size", status="mismatch", severity=SOFT,
        generated=[_round4(gw), _round4(gh)],
        reference=[_round4(rw), _round4(rh)],
        tolerance_mm=tol.pad_size_mm,
        detail=(
            f"{len(offenders)}/{len(comparable)} pads exceed ±{tol.pad_size_mm} mm; "
            f"worst pin {worst_n}: {_round4(gw)}×{_round4(gh)} vs reference "
            f"{_round4(rw)}×{_round4(rh)} (Δ{_round4(worst_d)} mm)"
        ),
    )


# --- small utils -----------------------------------------------------------------


def _combined_extent(pads: list[Pad]) -> tuple[float, float]:
    """Bbox (w, h) of a group of pads including their sizes."""
    x_min = min(p.position_mm[0] - _oriented_size(p)[0] / 2 for p in pads)
    x_max = max(p.position_mm[0] + _oriented_size(p)[0] / 2 for p in pads)
    y_min = min(p.position_mm[1] - _oriented_size(p)[1] / 2 for p in pads)
    y_max = max(p.position_mm[1] + _oriented_size(p)[1] / 2 for p in pads)
    return (x_max - x_min, y_max - y_min)


def _pin_sort_key(num: str) -> tuple:
    """Sort '2' before '10', and 'A2' before 'A10' (BGA)."""
    parts = re.split(r"(\d+)", num)
    # Each token becomes (type_rank, value) so int/str never compare directly
    # (mixed pin vocabularies like "1" vs "A1" would otherwise TypeError).
    return tuple(
        (0, int(p)) if p.isdigit() else (1, p) for p in parts if p != ""
    )


def _opt_round(v: Optional[float]) -> Optional[float]:
    return None if v is None else _round4(v)


def _opt_pair(v: Optional[tuple[float, float]]) -> Optional[list[float]]:
    return None if v is None else [_round4(v[0]), _round4(v[1])]


__all__ = [
    "DEFAULT_TOLERANCES",
    "DimensionCheck",
    "FidelityTolerances",
    "FootprintFidelityDiff",
    "diff_footprint",
]
