"""Calculated land patterns for extractions that carry a package drawing only.

When a datasheet prints no recommended land pattern, the extractor leaves
``pads`` empty and fills :class:`~.models.PackageDrawing` with the drawing's
min / max dimensions. :func:`apply_package_drawing` calculates the lands per
IPC-7351 (:mod:`silkroute.parts.footprints.ipc7351`) and writes them into the
extraction's ``pads`` in the layout each family's dispatcher already reads, so
the existing generators build the footprint unchanged (issue #463). The
returned report records every input, the density level and each fillet the
rounded lands achieve.

Covered: chip two-terminal (0201-1210), dual-row gull-wing (SOIC / SOP /
TSSOP / SSOP / MSOP), 3-pin SOT-23, quad gull-wing (LQFP / TQFP / PQFP), quad
no-lead (QFN family) and dual-row no-lead (DFN, built on the dual-row
generator, see :data:`DUAL_ROW_NO_LEAD`).
"""
from __future__ import annotations

from typing import Any

from silkroute.parts.extraction.models import (
    BodyDimensions,
    FootprintExtraction,
    Pad,
    Toleranced,
)
from silkroute.parts.footprints.ipc7351 import (
    DENSITY_NAMES,
    Dim,
    LandPattern,
    calculate_land_pattern,
    normalize_density,
)

#: Prefixes whose pads sit in two rows on ±X although the QFN dispatcher
#: matches them; a calculated one is built with the dual-row generator.
DUAL_ROW_NO_LEAD = frozenset({"DFN"})


class LandPatternError(ValueError):
    """The drawing cannot be turned into lands for this family."""


def _dim(t: Toleranced | None, what: str) -> Dim | None:
    if t is None:
        return None
    lo = t.min if t.min is not None else t.nom
    hi = t.max if t.max is not None else t.nom
    if lo is None or hi is None:
        msg = f"package_drawing.{what} needs min and max (or nom)"
        raise LandPatternError(msg)
    return Dim(float(lo), float(hi), None if t.nom is None else float(t.nom))


def _layout_for(fam: str) -> tuple[str, str]:
    """(layout, default lead form) for a canonical family, or raise."""
    from silkroute.parts.extraction import generate as g

    prefix = g._family_prefix(fam)
    if fam in g._TWOPAD_FAMILIES:
        return "two_terminal", "chip"
    if fam in g._SOT23_FAMILIES:
        return "sot23", "gull_wing"
    if prefix in g._SOIC_PREFIXES:
        return "dual_row", "gull_wing"
    if prefix in DUAL_ROW_NO_LEAD:
        return "dual_row", "no_lead"
    if prefix in g._LQFP_PREFIXES:
        return "quad", "gull_wing"
    if prefix in g._QFN_PREFIXES:
        return "quad", "no_lead"
    msg = (
        f"no calculated land pattern for {fam!r}: covered are chip, SOIC/SOP/"
        f"TSSOP/SSOP/MSOP, SOT-23, LQFP/TQFP/PQFP, QFN and DFN"
    )
    raise LandPatternError(msg)


def _axis(drawing: Any, lead_form: str, span: Dim, *, pitch: float | None,
          ep: float | None) -> LandPattern:
    return calculate_land_pattern(
        lead_form,
        lead_span=span,
        terminal_width=_dim(drawing.terminal_width_mm, "terminal_width_mm"),
        terminal_length=_dim(drawing.terminal_length_mm, "terminal_length_mm"),
        inner_span=_dim(drawing.inner_span_mm, "inner_span_mm"),
        pull_back=_dim(drawing.pull_back_mm, "pull_back_mm"),
        pitch_mm=pitch,
        density=drawing.density,
        exposed_pad_mm=ep,
    )


def _pad(n: int, x: float, y: float, sx: float, sy: float, shape: str) -> Pad:
    return Pad(number=str(n), position_mm=[round(x, 6), round(y, 6)],
               size_mm=[sx, sy], shape=shape)


def _row(n0: int, count: int, pitch: float, *, x: float | None = None,
         y: float | None = None, reverse: bool, size: tuple[float, float],
         shape: str) -> list[Pad]:
    half = (count - 1) * pitch / 2
    out = []
    for k in range(count):
        off = (half - k * pitch) if reverse else (-half + k * pitch)
        px, py = (x, off) if x is not None else (off, y)
        out.append(_pad(n0 + k, px, py, size[0], size[1], shape))
    return out


def _pads(layout: str, pins: int, pitch: float | None, lx: LandPattern,
          ly: LandPattern | None) -> list[Pad]:
    hx, ln, wd = lx.pad_span_mm / 2, lx.pad_length_mm, lx.pad_width_mm
    if layout == "two_terminal":
        return [_pad(1, -hx, 0, ln, wd, "roundrect"), _pad(2, hx, 0, ln, wd, "roundrect")]
    if pitch is None:
        msg = f"a calculated {layout} land pattern needs pitch_mm"
        raise LandPatternError(msg)
    if layout == "sot23":
        # The SOT-23 dispatcher's canonical frame: pins 1, 2 on -Y, pin 3 on +Y.
        return [_pad(1, -pitch, -hx, wd, ln, "roundrect"),
                _pad(2, pitch, -hx, wd, ln, "roundrect"),
                _pad(3, 0.0, hx, wd, ln, "roundrect")]
    if layout == "dual_row":
        n = pins // 2
        return (_row(1, n, pitch, x=-hx, reverse=False, size=(ln, wd), shape="roundrect")
                + _row(n + 1, n, pitch, x=hx, reverse=True, size=(ln, wd), shape="roundrect"))
    ly = ly or lx
    hy, lny, wdy = ly.pad_span_mm / 2, ly.pad_length_mm, ly.pad_width_mm
    n = pins // 4
    return (_row(1, n, pitch, x=-hx, reverse=False, size=(ln, wd), shape="roundrect")
            + _row(n + 1, n, pitch, y=hy, reverse=False, size=(wdy, lny), shape="roundrect")
            + _row(2 * n + 1, n, pitch, x=hx, reverse=True, size=(ln, wd), shape="roundrect")
            + _row(3 * n + 1, n, pitch, y=-hy, reverse=True, size=(wdy, lny), shape="roundrect"))


def apply_package_drawing(
    extraction: FootprintExtraction, fam: str,
) -> tuple[FootprintExtraction, dict | None]:
    """Calculate lands from ``extraction.package_drawing`` when ``pads`` is
    empty. Returns ``(extraction, None)`` untouched when there is nothing to
    calculate, else ``(copy with pads filled, report)``. Raises
    :class:`LandPatternError` when the drawing does not fit the family."""
    drawing = extraction.package_drawing
    if drawing is None or extraction.pads or extraction.ball_grid is not None:
        return extraction, None
    from silkroute.parts.extraction import generate as g

    layout, default_form = _layout_for(fam)
    lead_form = drawing.lead_form or default_form
    try:
        normalize_density(drawing.density)
        span_x = _dim(drawing.lead_span_mm, "lead_span_mm")
        span_y = _dim(drawing.lead_span_y_mm, "lead_span_y_mm") or span_x
        pins = g._parse_pincount(fam, fallback=extraction.pin_count)
        ep = extraction.exposed_pad.size_mm if extraction.exposed_pad else None
        pitch = extraction.pitch_mm
        lx = _axis(drawing, lead_form, span_x, pitch=pitch, ep=ep[0] if ep else None)
        ly = None
        if layout == "quad":
            if pins % 4:
                msg = f"quad package pin count {pins} is not a multiple of 4"
                raise LandPatternError(msg)
            ly = _axis(drawing, lead_form, span_y, pitch=pitch, ep=ep[-1] if ep else None)
        elif layout == "dual_row" and pins % 2:
            msg = f"dual-row package pin count {pins} is odd"
            raise LandPatternError(msg)
        pads = _pads(layout, pins, pitch, lx, ly)
    except ValueError as exc:
        raise LandPatternError(str(exc)) from exc

    update: dict[str, Any] = {"pads": pads}
    if extraction.body_mm is None and lead_form in ("chip", "no_lead"):
        # The lead span IS the body for these; the dispatchers need a body.
        if lead_form == "chip":
            update["body_mm"] = BodyDimensions(
                length=span_x.nominal, width=_dim(drawing.terminal_width_mm, "w").nominal)
        else:
            update["body_mm"] = BodyDimensions(
                length=max(span_x.nominal, span_y.nominal),
                width=min(span_x.nominal, span_y.nominal))
    axes = {"x": lx.to_dict()}
    if ly is not None:
        axes["y"] = ly.to_dict()
    report = {
        "calculated": True,
        "standard": "IPC-7351B",
        "density": lx.density,
        "density_name": DENSITY_NAMES[lx.density],
        "lead_form": lead_form,
        "layout": layout,
        "family": fam,
        "pin_count": pins,
        "axes": axes,
        "warnings": sorted({w for a in (lx, ly) if a for w in a.warnings}),
    }
    return extraction.model_copy(update=update), report


def summary_line(report: dict) -> str:
    """The one line a result's ``warnings`` carries for a calculated pattern."""
    x = report["axes"]["x"]
    return (
        f"land pattern calculated from the package drawing (no land pattern in "
        f"the datasheet): IPC-7351B density {report['density']} "
        f"({report['density_name']}), {x['goal_class']} goals; pads "
        f"{x['pad_length_mm']:g} x {x['pad_width_mm']:g} mm at "
        f"{x['pad_span_mm']:g} mm centre spacing — review before fab"
    )
