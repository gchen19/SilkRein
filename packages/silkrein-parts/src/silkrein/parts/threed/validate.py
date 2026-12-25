"""Does a 3D model sit on its footprint? A check on boxes, in pure Python.

The model's box comes from the STEP file (:mod:`.heights`: in the file's own
length unit, kernel-measured when the ``[solids]`` extra is installed, else from
its ``CARTESIAN_POINT`` lines) and is moved by the ``(model …)`` block's offset,
rotation and scale. The footprint's side comes from :mod:`.footprint_outline`.

Four things are compared, each a *warning*, never a refusal:

* **size** — the model is not much larger than the courtyard (wrong part), nor
  a tenth of it (placeholder). Smaller is normal: a stock passive's model is the
  body, its courtyard also holds the lands.
* **place** — the model's centre is over the courtyard (or the drawn package,
  which on an edge connector can hang out of it).
* **turn** — the model does not fit the package's outline clearly better when
  turned a quarter.
* **seat** — the model's lowest point is at the board, not floating over it or
  sunk into it. Pins of a through-hole part go below it.

A check that could not be made is ``status == "unchecked"`` with ``ok`` False:
"nothing was compared" is not "it fits".

Not seen: a half turn (pin 1 at the wrong end), a mirrored model, a shift that
keeps the centre over the courtyard, and a quarter turn of a square package.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

from silkrein.parts.threed.footprint_outline import (
    Box2,
    FootprintOutline,
    courtyard_box,
    read_outline,
)
from silkrein.parts.threed.heights import (
    Bbox3,
    ModelRef,
    model_bbox_on_board,
    step_bbox_mm,
    step_bbox_mm_exact,
)

DEFAULT_TOLERANCE_PCT = 15.0

STATUS_OK = "ok"
STATUS_MISMATCH = "mismatch"
STATUS_UNCHECKED = "unchecked"

SEAT_TOLERANCE_MM = 0.5
"""How far from the board a model's lowest point may be. Leads and standoffs
of stock parts are within about 0.2 mm."""

LONGEST_PIN_MM = 10.0
"""How far below the board a through-hole part's pins may reach."""

_TURN_MARGIN = 0.2
"""How much better (sum of the two log size ratios) the model must fit when
turned a quarter: a package 1.1 times as long as wide reaches it."""

Vec3 = tuple[float, float, float]


@dataclass(frozen=True)
class AabbCheckResult:
    ok: bool
    model_bbox_mm: tuple[float, float, float] | None      # (x, y, z) extents, as placed
    courtyard_bbox_mm: tuple[float, float] | None         # (x, y) from .kicad_mod
    delta_pct: tuple[float, float] | None = None          # signed % per axis
    warnings: tuple[str, ...] = ()
    error: str | None = None
    checked: bool = True
    length_unit: str | None = None                        # as the STEP declares it

    @property
    def status(self) -> str:
        if not self.checked:
            return STATUS_UNCHECKED
        return STATUS_OK if self.ok else STATUS_MISMATCH


def step_aabb(step_path: Path | str) -> Bbox3 | None:
    """The box, in mm, of every ``CARTESIAN_POINT`` in ``step_path``, or None
    when the file has none or cannot be read. The file's declared length unit
    is applied."""
    return step_bbox_mm(step_path)[0]


def courtyard_aabb(kicad_mod_path: Path | str) -> Box2 | None:
    """The box of the footprint's F.CrtYd graphics (lines, rectangles,
    polygons, circles, arcs and curves), or None when it draws none or cannot
    be read. Footprint frame: +y is down."""
    try:
        return courtyard_box(kicad_mod_path)
    except (OSError, ValueError):
        return None


# --- the four comparisons -------------------------------------------------


def _size_warning(model: Bbox3, courtyard: Box2, tolerance_pct: float) -> str | None:
    mx, my, _mz = model.extents
    cx, cy = courtyard.extents
    dx, dy = _pct_delta(mx, cx), _pct_delta(my, cy)
    sizes = (f"model {mx:.2f}x{my:.2f}mm vs courtyard {cx:.2f}x{cy:.2f}mm "
             f"(Δx={dx:+.1f}%, Δy={dy:+.1f}%)")
    if max(dx, dy) > tolerance_pct:
        return (f"model larger than courtyard by >{tolerance_pct:.0f}%: {sizes} "
                "— wrong part?")
    if min(dx, dy) < -90.0:
        return f"model dwarfed by courtyard: {sizes} — placeholder STEP?"
    return None


def _place_warning(model: Bbox3, courtyard: Box2, outline: FootprintOutline) -> str | None:
    x, y = (model.xmin + model.xmax) / 2, (model.ymin + model.ymax) / 2
    c = courtyard.in_model_frame()
    # An edge connector's body may hang out of its courtyard, as it is drawn.
    if any(box.in_model_frame().holds(x, y) for box in (courtyard, *outline.package)):
        return None
    dx, dy = (c.xmin + c.xmax) / 2 - x, (c.ymin + c.ymax) / 2 - y
    return (f"model centre ({x:.2f}, {y:.2f}) mm is outside the courtyard "
            f"(x {c.xmin:.2f}..{c.xmax:.2f}, y {c.ymin:.2f}..{c.ymax:.2f}, +y up): "
            f"the model is displaced; moving it by ({dx:.2f}, {dy:.2f}) mm "
            "would centre it")


def _misfit(size: tuple[float, float], boxes: tuple[Box2, ...]) -> float:
    return min(sum(abs(math.log(a / b)) for a, b in zip(size, box.extents, strict=True))
               for box in boxes)


def _turn_warning(model: Bbox3, outline: FootprintOutline) -> str | None:
    boxes = tuple(b for b in outline.package or (outline.courtyard,)
                  if b is not None and min(b.extents) > 0)
    mx, my, _mz = model.extents
    if not boxes or min(mx, my) <= 0:
        return None
    if _misfit((mx, my), boxes) - _misfit((my, mx), boxes) <= _TURN_MARGIN:
        return None
    bx, by = min(boxes, key=lambda b: _misfit((my, mx), (b,))).extents
    return (f"model is {mx:.2f}x{my:.2f}mm where the footprint draws "
            f"{bx:.2f}x{by:.2f}mm: its long axis is a quarter turn off — "
            "rotate it by 90° about z?")


def _seat_warning(model: Bbox3, *, through_board: bool) -> str | None:
    low, high = model.zmin, model.zmax
    span = f"z {low:.2f}..{high:.2f}mm, board at 0"
    if low > SEAT_TOLERANCE_MM:
        return f"model floats {low:.2f}mm above the board ({span})"
    if high <= 0:
        return f"model is entirely below the board surface ({span})"
    if low < -(LONGEST_PIN_MM if through_board else SEAT_TOLERANCE_MM):
        kind = "through-hole" if through_board else "surface-mount"
        return (f"model reaches {-low:.2f}mm below the board surface on a "
                f"{kind} footprint ({span})")
    return None


# --- combined check -------------------------------------------------------


_ENTITY_RE = re.compile(r"(#\d+)\s*=\s*([A-Z0-9_]+)\s*\((.*?)\)\s*;", re.DOTALL)
_REF_RE = re.compile(r"#\d+")
_PLACEMENT_ENTITIES = frozenset({
    "ITEM_DEFINED_TRANSFORMATION", "AXIS2_PLACEMENT_3D", "CARTESIAN_POINT", "DIRECTION"})
_UNAPPLIED = ("the STEP moves its parts by placements that only the [solids] extra "
              "applies, so where the model sits is not known: look at it in the 3D viewer")


def _moves_its_parts(step_text: str) -> bool:
    """Whether an assembly placement in the file moves anything. The point scan
    reads a part's own coordinates, so it is exact only when none does."""
    if "MAPPED_ITEM" in step_text:
        return True
    if "ITEM_DEFINED_TRANSFORMATION" not in step_text:
        return False
    entities = {m[1]: (m[2], m[3]) for m in _ENTITY_RE.finditer(step_text)
                if m[2] in _PLACEMENT_ENTITIES}

    def axes(ref: str) -> list[list[float]]:
        """An AXIS2_PLACEMENT_3D's origin and directions, as numbers."""
        parts = (entities.get(r, ("", ""))[1] for r in _REF_RE.findall(entities[ref][1]))
        return [[float(n) for n in part[part.index("(") + 1:].rstrip(" )").split(",")]
                for part in parts]

    for kind, body in entities.values():
        if kind != "ITEM_DEFINED_TRANSFORMATION":
            continue
        try:
            source, target = _REF_RE.findall(body)
            if axes(source) != axes(target):
                return True
        except (KeyError, ValueError):    # not the shape read here: not provably still
            return True
    return False


def _placements_unapplied(step_path: Path | str) -> bool:
    from silkrein.parts.threed.solids import solids_available

    if solids_available():
        return False
    try:
        return _moves_its_parts(Path(step_path).read_text(errors="ignore"))
    except OSError:
        return False


def _unchecked(warnings: list[str], model: Bbox3 | None, courtyard: Box2 | None,
               unit: str | None) -> AabbCheckResult:
    return AabbCheckResult(
        ok=False,
        checked=False,
        model_bbox_mm=model.extents if model else None,
        courtyard_bbox_mm=courtyard.extents if courtyard else None,
        warnings=tuple(f"not checked: {w}" for w in warnings),
        length_unit=unit,
    )


def validate_aabb(
    step_path: Path | str,
    kicad_mod_path: Path | str,
    *,
    tolerance_pct: float = DEFAULT_TOLERANCE_PCT,
    offset_xyz: Vec3 = (0.0, 0.0, 0.0),
    rotate_xyz: Vec3 = (0.0, 0.0, 0.0),
    scale_xyz: Vec3 = (1.0, 1.0, 1.0),
) -> AabbCheckResult:
    """Compare a STEP, placed as the ``(model …)`` block places it, with the
    footprint it is attached to (see the module docstring).

    ``status`` is ``"ok"``, ``"mismatch"`` (``warnings`` says what), or
    ``"unchecked"`` when either side could not be measured, or the file moves
    its parts by placements the point scan does not apply; ``ok`` is True for
    the first only. A turn that is not a multiple of 90° is measured by the
    box round the turned box, which is larger than the model.
    """
    missing: list[str] = []
    model, unit = step_bbox_mm_exact(step_path)
    if model is None:
        missing.append(f"the model cannot be measured ({unit}): {step_path}")
    outline = FootprintOutline(courtyard=None)
    try:
        outline = read_outline(kicad_mod_path)
    except (OSError, ValueError) as exc:
        missing.append(f"the footprint cannot be read ({exc}): {kicad_mod_path}")
    else:
        if outline.courtyard is None:
            missing.append(f"footprint draws no F.CrtYd courtyard: {kicad_mod_path}")
    courtyard = outline.courtyard
    if model is None or courtyard is None:
        return _unchecked(missing, model, courtyard, unit if model else None)

    placed = model_bbox_on_board(model, ModelRef(
        path_raw="", offset_mm=offset_xyz, rotate_deg=rotate_xyz, scale=scale_xyz))
    problems = [w for w in (
        _size_warning(placed, courtyard, tolerance_pct),
        _turn_warning(placed, outline),
        _place_warning(placed, courtyard, outline),
        _seat_warning(placed, through_board=outline.through_board)) if w]
    unapplied = _placements_unapplied(step_path)
    if unapplied:
        # The box is not the model's, so neither is a verdict on it.
        problems = [f"not checked: {_UNAPPLIED}",
                    *(f"read without those placements: {w}" for w in problems)]
    notes = []
    if unit == "assumed_mm":
        notes.append("the STEP declares no length unit this check knows; read as mm")

    (mx, my, _mz), (cx, cy) = placed.extents, courtyard.extents
    return AabbCheckResult(
        ok=not problems,
        checked=not unapplied,
        model_bbox_mm=placed.extents,
        courtyard_bbox_mm=(cx, cy),
        delta_pct=(_pct_delta(mx, cx), _pct_delta(my, cy)),
        warnings=tuple(problems + notes),
        length_unit=unit,
    )


def _pct_delta(actual: float, expected: float) -> float:
    """Signed % difference of ``actual`` vs ``expected``. Returns 0 when
    both are zero; +inf when expected==0 and actual!=0."""
    if expected == 0:
        return 0.0 if actual == 0 else float("inf")
    return (actual - expected) / expected * 100.0


__all__ = [
    "DEFAULT_TOLERANCE_PCT",
    "AabbCheckResult",
    "courtyard_aabb",
    "step_aabb",
    "validate_aabb",
]
