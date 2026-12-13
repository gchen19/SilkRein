"""Pure-Python AABB validation for STEP files.

STEP AP203/AP214 files are ISO-10303-21 text. Geometric vertices are
stored as ``CARTESIAN_POINT('',(x, y, z))`` lines; the AABB is just
``(min, max)`` of those triples per axis. We don't need to parse topology
or solve BREP — extents alone tell us whether a model fits its footprint.

The courtyard side comes from the ``.kicad_mod`` itself: every footprint
emits ``(fp_line …)`` segments on layer ``F.CrtYd`` that trace the
package's reserved area. AABB of those = courtyard bbox.

Validation succeeds when |Δ_x|, |Δ_y| ≤ ``tolerance_pct``. Z is reported
but never gated — package heights legitimately exceed the 2D courtyard.
A failed check is a *warning*, not a hard refusal: callers still ship the
``(model …)`` block but surface the mismatch for human review.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

DEFAULT_TOLERANCE_PCT = 15.0


@dataclass(frozen=True)
class AabbCheckResult:
    ok: bool
    model_bbox_mm: Optional[tuple[float, float, float]]      # (x, y, z) extents
    courtyard_bbox_mm: Optional[tuple[float, float]]         # (x, y) from .kicad_mod
    delta_pct: Optional[tuple[float, float]] = None          # signed % per axis
    warnings: tuple[str, ...] = ()
    error: Optional[str] = None


@dataclass(frozen=True)
class _Aabb3:
    xmin: float; xmax: float
    ymin: float; ymax: float
    zmin: float; zmax: float

    @property
    def extents(self) -> tuple[float, float, float]:
        return (
            max(0.0, self.xmax - self.xmin),
            max(0.0, self.ymax - self.ymin),
            max(0.0, self.zmax - self.zmin),
        )


@dataclass(frozen=True)
class _Aabb2:
    xmin: float; xmax: float
    ymin: float; ymax: float

    @property
    def extents(self) -> tuple[float, float]:
        return (
            max(0.0, self.xmax - self.xmin),
            max(0.0, self.ymax - self.ymin),
        )


# --- STEP AABB extraction -------------------------------------------------


# `CARTESIAN_POINT('',(1.0, 2.0, 3.0));` — whitespace and sign-flexible.
# We don't anchor to '#NNN=' because some emitters skip the entity number
# space (e.g. linked-product STEPs); the suffix is the distinctive part.
_CARTESIAN_RE = re.compile(
    r"CARTESIAN_POINT\s*\(\s*'[^']*'\s*,\s*\(\s*"
    r"(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*,\s*"
    r"(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*,\s*"
    r"(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*\)\s*\)",
)


def step_aabb(step_path: Path | str) -> Optional[_Aabb3]:
    """Return the AABB of every ``CARTESIAN_POINT`` in ``step_path``.

    Returns ``None`` when the file has no points (corrupt / empty STEP)
    or can't be read.

    Assumes units are millimeters. KiCad's bundled STEPs all declare
    ``LENGTH_UNIT`` = mm; we don't currently parse the unit declaration
    because mismatches haven't surfaced. If they do, add a one-time scan
    for ``LENGTH_UNIT('', .MILLI.)`` vs ``.INCH.`` and apply the right
    multiplier — see step files like ``Resistor_SMD.3dshapes/*.step``
    for the canonical mm declaration.
    """
    try:
        text = Path(step_path).read_text(errors="ignore")
    except OSError:
        return None

    xs: list[float] = []
    ys: list[float] = []
    zs: list[float] = []
    for m in _CARTESIAN_RE.finditer(text):
        xs.append(float(m.group(1)))
        ys.append(float(m.group(2)))
        zs.append(float(m.group(3)))

    if not xs:
        return None

    return _Aabb3(
        xmin=min(xs), xmax=max(xs),
        ymin=min(ys), ymax=max(ys),
        zmin=min(zs), zmax=max(zs),
    )


# --- footprint courtyard AABB --------------------------------------------


_START_END_RE = re.compile(
    r"\(start\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*\)"
    r".*?"
    r"\(end\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*\)",
    re.DOTALL,
)
_LAYER_CRTYD_RE = re.compile(r'\(layer\s+"?F\.CrtYd"?\s*\)')


def _iter_balanced_blocks(text: str, opener: str):
    """Yield substrings for each top-level (with respect to ``opener``)
    occurrence of ``opener…)``. Handles nested parens correctly by
    paren-depth tracking; works across multi-line + attribute-reordered
    formats."""
    i = 0
    while True:
        start = text.find(opener, i)
        if start == -1:
            return
        depth = 0
        j = start
        end = None
        while j < len(text):
            c = text[j]
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    end = j + 1
                    break
            j += 1
        if end is None:
            return
        yield text[start:end]
        i = end


def courtyard_aabb(kicad_mod_path: Path | str) -> Optional[_Aabb2]:
    """Return the AABB of every ``F.CrtYd`` segment in the footprint.

    Returns ``None`` when the footprint has no courtyard layer (some
    handcrafted .kicad_mods omit it). Callers should treat that as
    "skip validation, not enough info" — not an error.

    Robust to attribute ordering inside each ``(fp_line …)`` block:
    layer can come before or after start/end, additional attributes
    like ``(width 0.05)`` between them don't break the match.
    """
    try:
        text = Path(kicad_mod_path).read_text()
    except OSError:
        return None

    xs: list[float] = []
    ys: list[float] = []
    for block in _iter_balanced_blocks(text, "(fp_line"):
        if not _LAYER_CRTYD_RE.search(block):
            continue
        m = _START_END_RE.search(block)
        if not m:
            continue
        x1, y1, x2, y2 = (float(g) for g in m.groups())
        xs.extend([x1, x2])
        ys.extend([y1, y2])

    if not xs:
        return None
    return _Aabb2(xmin=min(xs), xmax=max(xs), ymin=min(ys), ymax=max(ys))


# --- combined check -------------------------------------------------------


def validate_aabb(
    step_path: Path | str,
    kicad_mod_path: Path | str,
    *,
    tolerance_pct: float = DEFAULT_TOLERANCE_PCT,
) -> AabbCheckResult:
    """Compare a STEP's XY extents to a footprint's courtyard extents.

    Returns ``ok=True`` when both extents are present and within
    ``tolerance_pct`` on each horizontal axis; ``ok=False`` otherwise
    with a warning describing the mismatch.

    When EITHER side can't be measured (no courtyard in the footprint;
    no cartesian points in the STEP), returns ``ok=True`` with a warning
    saying validation was skipped. The caller still gets the attached
    block; the warning is for human review.
    """
    warnings: list[str] = []

    model = step_aabb(step_path)
    courtyard = courtyard_aabb(kicad_mod_path)

    if model is None:
        warnings.append(f"STEP has no CARTESIAN_POINT data: {step_path}")
    if courtyard is None:
        warnings.append(f"footprint has no F.CrtYd layer: {kicad_mod_path}")

    if model is None or courtyard is None:
        # Best-effort: ship what we have, mark unchecked.
        return AabbCheckResult(
            ok=True,
            model_bbox_mm=model.extents if model else None,
            courtyard_bbox_mm=courtyard.extents if courtyard else None,
            warnings=tuple(warnings),
        )

    mx, my, mz = model.extents
    cx, cy = courtyard.extents
    dx_pct = _pct_delta(mx, cx)
    dy_pct = _pct_delta(my, cy)

    # Contract: the model body should NOT be much LARGER than the
    # courtyard (overshoot is the wrong-part signal). Smaller is fine
    # and common: bundled passive STEPs are the body only (1.6x0.8mm
    # for 0603), while the courtyard includes pad lands (2.95x1.4mm).
    # An order-of-magnitude undersize gets flagged too — that's the
    # "placeholder STEP" pattern we want to surface.
    overshoot = max(dx_pct, dy_pct, 0.0)
    biggest_undersize = -min(dx_pct, dy_pct, 0.0)
    ok = overshoot <= tolerance_pct and biggest_undersize <= 90.0
    if overshoot > tolerance_pct:
        warnings.append(
            f"model larger than courtyard by >{tolerance_pct:.0f}%: "
            f"model {mx:.2f}x{my:.2f}mm vs courtyard {cx:.2f}x{cy:.2f}mm "
            f"(Δx={dx_pct:+.1f}%, Δy={dy_pct:+.1f}%) — wrong part?"
        )
    elif biggest_undersize > 90.0:
        warnings.append(
            f"model dwarfed by courtyard: "
            f"model {mx:.2f}x{my:.2f}mm vs courtyard {cx:.2f}x{cy:.2f}mm "
            f"(Δx={dx_pct:+.1f}%, Δy={dy_pct:+.1f}%) — placeholder STEP?"
        )

    return AabbCheckResult(
        ok=ok,
        model_bbox_mm=(mx, my, mz),
        courtyard_bbox_mm=(cx, cy),
        delta_pct=(dx_pct, dy_pct),
        warnings=tuple(warnings),
    )


def _pct_delta(actual: float, expected: float) -> float:
    """Signed % difference of ``actual`` vs ``expected``. Returns 0 when
    both are zero; +inf when expected==0 and actual!=0."""
    if expected == 0:
        return 0.0 if actual == 0 else float("inf")
    return (actual - expected) / expected * 100.0


__all__ = [
    "AabbCheckResult",
    "DEFAULT_TOLERANCE_PCT",
    "courtyard_aabb",
    "step_aabb",
    "validate_aabb",
]
