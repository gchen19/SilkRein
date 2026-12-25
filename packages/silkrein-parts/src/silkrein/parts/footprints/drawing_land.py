"""From a package drawing to the dimensions a generator takes (#712).

:func:`land_from_drawing` runs the IPC-7351 calculator (:mod:`.ipc7351`) on the
min / max figures of a drawing and answers with the ``dimensions`` that
:func:`.package_land.draw_package` draws, the pads they give and the fillets they
leave. :mod:`silkrein.parts.extraction.land_pattern_calc` does the same for an
extracted datasheet.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, NoReturn

from silkrein.parts.footprints.checked_land import check_land
from silkrein.parts.footprints.ipc7351 import (
    DEFAULT_FAB_TOL_MM,
    DEFAULT_PLACE_TOL_MM,
    LEAD_FORMS,
    Dim,
    LandPattern,
    calculate_land_pattern,
)
from silkrein.parts.footprints.package_land import (
    copper_rows,
    draw_package,
    package_kind,
    quad_sides,
)

#: The packages with fillet goals, and the lead form of each unless one is given.
LEAD_FORM = {"chip": "chip", "sod": "gull_wing", "sot23": "gull_wing", "soic": "gull_wing",
             "dfn": "no_lead", "qfn": "no_lead", "lqfp": "gull_wing"}
#: No SOT-23 has a larger lead pitch: 1.9 mm is e1, from pin 1 to pin 2.
SOT23_MAX_PITCH_MM = 1.3
_TWO_TERMINAL = ("chip", "sod")
_QUADS = ("qfn", "lqfp")


def _refuse(why: str) -> NoReturn:
    raise ValueError(why)


@dataclass(frozen=True)
class Drawing:
    """A package drawing in mm. A toleranced figure is ``[min, max]``,
    ``[min, nominal, max]`` or one number."""
    package: str
    lead_span_mm: Any
    terminal_width_mm: Any
    terminal_length_mm: Any = None
    inner_span_mm: Any = None
    pincount: int | None = None
    pitch_mm: float | None = None
    body_mm: Any = None
    lead_span_y_mm: Any = None
    pull_back_mm: Any = None
    ep_mm: Any = None
    pins_x: int | None = None
    lead_form: str | None = None


def _dim(name: str, value: Any) -> Dim | None:
    if value is None:
        return None
    try:
        dim = Dim.of(value)
    except (TypeError, ValueError) as exc:
        msg = f"{name}: give [min, max] in mm, got {value!r} ({exc})"
        raise ValueError(msg) from exc
    if not 0 <= dim.min <= dim.nominal <= dim.max < float("inf"):
        _refuse(f"{name}: give [min, max] in mm, both positive, got {value!r}")
    if dim.max == 0 and name != "pull_back_mm":
        _refuse(f"{name} is 0")
    return dim


def _xy(name: str, value: Any) -> tuple[float, float] | None:
    """``[x, y]``, or one number for a square."""
    if value is None:
        return None
    pair = [value, value] if isinstance(value, (int, float)) else list(value)
    if len(pair) != 2 or not all(isinstance(v, (int, float)) and v > 0 for v in pair):
        _refuse(f"{name}: give [x, y] in mm, got {value!r}")
    return float(pair[0]), float(pair[1])


def _kind_of(drawing: Drawing) -> tuple[str, str]:
    """``(package, lead form)``, or why there are no goals for it."""
    kind = package_kind(drawing.package)
    if kind not in LEAD_FORM:
        _refuse(f"there are no fillet goals for {drawing.package!r} here; covered are "
                f"{', '.join(LEAD_FORM)}. Take the pads from the maker's recommended land "
                f"pattern, or a stock footprint")
    form = drawing.lead_form or LEAD_FORM[kind]
    if form not in LEAD_FORMS:
        _refuse(f"unknown lead_form {form!r}; use one of {', '.join(LEAD_FORMS)}")
    if form == "j_lead" and kind != "soic":
        _refuse("a j_lead land is drawn for two rows only (soic, for an SOJ): a PLCC counts its "
                "pins from the middle of a side")
    return kind, form


def _body_of(drawing: Drawing, form: str, spans: tuple[Dim, Dim | None],
             width: Dim) -> tuple[float, float]:
    """The body, which for a chip or a square no-lead part the lead span is."""
    if body := _xy("body_mm", drawing.body_mm):
        return body
    kind = package_kind(drawing.package)
    x, y = spans
    if form == "chip" and kind in _TWO_TERMINAL:
        return x.nominal, width.nominal
    if form == "no_lead" and kind in _QUADS:
        return x.nominal, (y or x).nominal
    _refuse(f"body_mm is needed for a {kind}: [x, y], x across the pad rows")


def _dimensions(kind: str, drawing: Drawing, x: LandPattern, y: LandPattern | None,
                body: tuple[float, float]) -> dict[str, Any]:
    """What :func:`.package_land.draw_package` takes for ``kind``."""
    out: dict[str, Any] = {
        "pad_length_mm": x.pad_length_mm, "pad_width_mm": x.pad_width_mm,
        "pad_span_mm": x.pad_span_mm, "body_x_mm": body[0], "body_y_mm": body[1]}
    if kind in _TWO_TERMINAL:
        return out
    if kind == "sot23":
        return {"pin12_span_mm": round(2 * drawing.pitch_mm, 6), **out}
    out = {"pincount": drawing.pincount, "pitch_mm": drawing.pitch_mm, **out}
    if y is not None:
        if drawing.pins_x is not None:
            out["pins_x"] = drawing.pins_x
        if y.pad_span_mm != x.pad_span_mm:
            out["pad_span_y_mm"] = y.pad_span_mm
        if y.pad_length_mm != x.pad_length_mm:
            out["pad_length_y_mm"] = y.pad_length_mm
    if ep := _xy("ep_mm", drawing.ep_mm):
        out |= {"ep_x_mm": ep[0], "ep_y_mm": ep[1]}
    return out


def _check_rows(kind: str, drawing: Drawing) -> None:
    """The pin count and the pitch, for a package that has them."""
    if kind in _TWO_TERMINAL:
        return
    if drawing.pitch_mm is None or not drawing.pitch_mm > 0:
        _refuse(f"pitch_mm is needed for a {kind}")
    if kind == "sot23":
        if drawing.pitch_mm > SOT23_MAX_PITCH_MM:
            _refuse(f"pitch_mm {drawing.pitch_mm:g} is the distance from pin 1 to pin 2 (e1); "
                    f"give the lead pitch e, 0.95 mm for a SOT-23")
        if drawing.pincount not in (None, 3):
            _refuse("sot23 is the three-pin package; for a SOT-23-6 or -8 use soic, for a "
                    "SOT-23-5 a stock footprint")
        return
    if drawing.pincount is None:
        _refuse(f"pincount is needed for a {kind}")
    if kind in _QUADS:
        quad_sides(drawing.pincount, drawing.pins_x)


def _unused(kind: str, drawing: Drawing) -> list[str]:
    """Figures that were given and do not belong to the package."""
    out = []
    if kind not in _QUADS:
        out += [n for n in ("lead_span_y_mm", "pins_x") if getattr(drawing, n) is not None]
    if kind in (*_TWO_TERMINAL, "sot23") and drawing.ep_mm is not None:
        out.append("ep_mm")
    return out


def land_from_drawing(drawing: Drawing, *, density: str = "B",
                      fab_tol_mm: float = DEFAULT_FAB_TOL_MM,
                      place_tol_mm: float = DEFAULT_PLACE_TOL_MM) -> dict[str, Any]:
    """The answer of the ``calculate_land_pattern`` tool; ``ValueError`` when the
    drawing gives no land."""
    kind, form = _kind_of(drawing)
    _check_rows(kind, drawing)
    if unused := _unused(kind, drawing):
        _refuse(f"{', '.join(unused)}: a {kind} has none")
    width = _dim("terminal_width_mm", drawing.terminal_width_mm)
    span = _dim("lead_span_mm", drawing.lead_span_mm)
    span_y = _dim("lead_span_y_mm", drawing.lead_span_y_mm)
    ep = _xy("ep_mm", drawing.ep_mm)

    def axis(across: Dim, exposed: float | None) -> LandPattern:
        return calculate_land_pattern(
            form, lead_span=across, terminal_width=width,
            terminal_length=_dim("terminal_length_mm", drawing.terminal_length_mm),
            inner_span=_dim("inner_span_mm", drawing.inner_span_mm),
            pull_back=_dim("pull_back_mm", drawing.pull_back_mm),
            pitch_mm=drawing.pitch_mm, density=density, exposed_pad_mm=exposed,
            fab_tol_mm=fab_tol_mm, place_tol_mm=place_tol_mm)

    x = axis(span, ep[0] if ep else None)
    y = axis(span_y or span, ep[1] if ep else None) if kind in _QUADS else None
    body = _body_of(drawing, form, (span, span_y), width)
    dimensions = _dimensions(kind, drawing, x, y, body)
    drawn = draw_package(kind, dimensions, name="calculated")
    found = check_land(drawn.footprint, drawn.body)
    axes = {"x": x, **({"y": y} if y is not None else {})}
    shorts = [e.description for e in found.errors]
    answer = {
        "ok": not shorts, "package": kind, "dimensions": dimensions,
        "pads": copper_rows(drawn.footprint),
        "pads_columns": ["number", "x_mm", "y_mm", "size_x_mm", "size_y_mm"],
        "fillets": {name: _report(land) for name, land in axes.items()},
        "standard": "IPC-7351B", "density": x.density, "goal_class": x.goal_class,
        "goals_source": x.source,
        "warnings": [*dict.fromkeys(w for land in axes.values() for w in land.warnings),
                     *found.warnings, *drawn.warnings],
    }
    if shorts:
        answer["error"] = f"the calculated land cannot work: {'; '.join(shorts[:3])}"
    return answer


def _report(land: LandPattern) -> dict[str, Any]:
    """One axis: the outlines, and each fillet asked for, achieved, and its range
    from the largest to the smallest part."""
    return {"z_max_mm": land.z_max_mm, "g_min_mm": land.g_min_mm, "x_max_mm": land.x_max_mm,
            "goals_mm": land.goals, "achieved_mm": land.achieved,
            "range_mm": land.fillet_range}


__all__ = ["LEAD_FORM", "Drawing", "land_from_drawing"]
