"""The checks a hand-dimensioned land passes before it is written.

The generators in :mod:`.generators` draw what they are told: a row spacing
smaller than the pads gives a land whose pads are all one short. The
``generate_footprint_*`` tools go through here, so such a land comes back as an
error and no file is written.

* :func:`refuse_bad_dimensions`: a length that is not a positive number.
* :func:`body_pose_warnings`: a Fab body that does not fit between its pad rows,
  which is what exchanged length and width look like.
* :func:`save_checked`: the structural validator, pads that touch, and a
  courtyard that leaves something out; then the file.
* :func:`no_lead`: a QFN or a DFN. Which of the two it is, is never guessed from
  the pin count.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from pathlib import Path

from silkrein.parts.footprints.generators import qfn, soic
from silkrein.parts.footprints.klc_marks import courtyard_box
from silkrein.parts.footprints.library import save_current_format
from silkrein.parts.footprints.parse import Footprint as ParsedFootprint
from silkrein.parts.footprints.parse import parse_kicad_mod
from silkrein.parts.footprints.validate import (
    FootprintValidationIssue,
    find_pad_overlaps,
    validate_footprint,
)
from silkrein.parts.footprints.writer import Footprint, Line, Pad
from silkrein.parts.package_family import family_classes, find_packages

#: Two pads closer than this are one piece of copper.
TOUCH_MM = 0.002
#: How far a body may miss its pads before it is reported. KiCad's stock parts
#: stay inside it, but for a few pulled-back and unequal-sided ones.
BODY_SLACK_MM = 0.1
#: A shorted row reports every pair of its pads; ``issue_count`` has the total.
MAX_ISSUES = 40

GULL_WING, NO_LEAD, CHIP, THROUGH_HOLE = "gull_wing", "no_lead", "chip", "through_hole"


def refuse_bad_dimensions(**mm: float | None) -> None:
    """``ValueError`` naming every given length that is not a finite number above 0."""
    bad = [f"{name} = {value}" for name, value in mm.items()
           if value is not None and not (math.isfinite(value) and value > 0)]
    if bad:
        msg = f"not a positive length: {', '.join(bad)}"
        raise ValueError(msg)


@dataclass(frozen=True)
class Rows:
    """A pair of pad rows and the body that belongs between them, in mm.

    ``body_across`` is measured from row to row, ``body_along`` down a row;
    ``across`` and ``along`` name them for the reader of a warning."""
    span: float
    pad_across: float
    row_extent: float
    body_across: float
    body_along: float
    across: str
    along: str


def body_pose_warnings(rows: Rows, leads: str) -> list[str]:
    """What is odd about where the body lies between the two pad rows.

    A gull-wing or through-hole body ends before the middle of its pads (a J-lead
    part or a socket may not). A no-lead or chip body ends on them. Neither is
    shorter than its own row of pads, except that a chip's pads may be wider."""
    half, centre = rows.body_across / 2, rows.span / 2
    inner, toe = centre - rows.pad_across / 2, centre + rows.pad_across / 2
    said = []
    if leads in (GULL_WING, THROUGH_HOLE):
        if half > centre + 1e-6:
            said.append(f"it reaches past the centre of the pads ({rows.span:g} mm apart)")
    elif half < inner - 1e-6:
        said.append(f"it ends before the pads begin ({2 * inner:g} mm apart)")
    elif half > toe + BODY_SLACK_MM:
        said.append(f"it reaches past the outer ends of the pads ({2 * toe:g} mm)")
    if leads != CHIP and rows.body_along < rows.row_extent - 2 * BODY_SLACK_MM:
        said.append(f"it is shorter than its row of pads ({rows.row_extent:g} mm)")
    if not said:
        return []
    text = (f"body {rows.body_across:g} mm across the pad rows ({rows.across}) x "
            f"{rows.body_along:g} mm along them ({rows.along}) does not sit between the "
            f"rows: {'; '.join(said)}. Check that the two are not exchanged")
    return [text]


@dataclass
class SavedLand:
    """What :func:`save_checked` did. With ``errors`` nothing was written."""
    path: Path | None = None
    warnings: list[str] = field(default_factory=list)
    errors: list[FootprintValidationIssue] = field(default_factory=list)

    def refusal(self) -> dict:
        """The tool answer for a land that was not written."""
        shown = "; ".join(e.description for e in self.errors[:3])
        more = f" (and {len(self.errors) - 3} more)" if len(self.errors) > 3 else ""
        return {
            "ok": False, "path": None, "pad_count": 0, "warnings": self.warnings,
            "error": f"not written: {shown}{more}",
            "issue_count": len(self.errors),
            "issues": [{"kind": e.kind, "detail": e.description, "pad_a": e.pad_a,
                        "pad_b": e.pad_b} for e in self.errors[:MAX_ISSUES]],
        }


def refused(exc: Exception) -> dict:
    """The tool answer for input no land can be drawn from."""
    return {"ok": False, "error": str(exc), "path": None, "pad_count": 0, "warnings": []}


def _touching(fp: ParsedFootprint) -> list[FootprintValidationIssue]:
    """Pads with no gap: the overlap check lets an edge that only touches pass."""
    grown = replace(fp, pads=[
        replace(p, size_mm=tuple(s + TOUCH_MM for s in p.size_mm)) for p in fp.pads])
    return [FootprintValidationIssue(
        severity="error", kind="pads_touch", pad_a=o.pad_a, pad_b=o.pad_b,
        description=f"pads {o.pad_a} \u2194 {o.pad_b} touch: there is no gap between them",
    ) for o in find_pad_overlaps(grown)]


def _courtyard_warnings(fp: Footprint, body: tuple[float, float]) -> list[str]:
    """The courtyard has to hold the pads and the body."""
    pts = [(p.x, p.y) for n in fp.of(Line) if n.layer == "F.CrtYd" for p in (n.start, n.end)]
    if not pts:
        return []                                   # ``courtyard_missing`` says it
    x, y = body[0] / 2, body[1] / 2
    need = courtyard_box(fp, (-x, -y, x, y), 0.0)
    have = (min(p[0] for p in pts), min(p[1] for p in pts),
            max(p[0] for p in pts), max(p[1] for p in pts))
    short = max(have[0] - need[0], have[1] - need[1], need[2] - have[2], need[3] - have[3])
    if short <= 1e-6:
        return []
    text = (f"the courtyard leaves out {short:.3g} mm of the pads or the body: KiCad would let "
            f"another part be placed there")
    return [text]


def check_land(fp: Footprint, body: tuple[float, float]) -> SavedLand:
    """What is wrong with ``fp`` and what is odd about it; nothing is written."""
    parsed = parse_kicad_mod(fp.name, text=fp.text())
    report = validate_footprint(parsed, include_graphics_checks=True,
                                include_mask_paste_checks=True)
    warnings = [i.description for i in report.warnings()] + _courtyard_warnings(fp, body)
    errors = report.errors()
    if not any(e.kind == "pad_overlap" for e in errors):
        errors += _touching(parsed)
    return SavedLand(warnings=warnings, errors=errors)


def save_checked(fp: Footprint, out_dir: Path | str, *, body: tuple[float, float]) -> SavedLand:
    """Check ``fp`` and, if it is sound, write it to the ``out_dir`` library.

    ``body`` is the Fab body's (X, Y) size in mm. An error leaves the library as
    it was, a footprint of the same name included."""
    found = check_land(fp, body)
    if found.errors:
        return SavedLand(warnings=[*fp.notes, *found.warnings], errors=found.errors)
    path, notes = save_current_format(fp, out_dir)
    return SavedLand(path=path, warnings=notes + found.warnings)


# --- two or four sides -------------------------------------------------------

#: Up to this many pads a "QFN" may have two rows: KiCad's stock AMS_QFN-4 and
#: QFN-8-1EP_6x5mm do.
SMALL_QFN = 8

_SIDES = {"dfn": 2, "qfn": 4, "lcc": 4, "lga": 4}


def _sides_in(text: str) -> set[int]:
    """How many sides the package names in ``text`` have pads on. LFCSP, MLF and
    LLP are sold as both, and say nothing."""
    found = set()
    for package in find_packages(text):
        classes = family_classes(package.family)
        if len(classes) == 1:
            found |= {_SIDES[c] for c in classes if c in _SIDES}
    return found


def no_lead_sides(sides: int | None, pincount: int, name: str,
                  description: str = "") -> tuple[int, list[str]]:
    """``(2 or 4, warnings)``: ``sides`` if given, else what ``name``, then
    ``description``, calls the package, else 4 with a warning."""
    named = _sides_in(name) or _sides_in(description)
    warnings = []
    if sides is not None:
        if sides not in (2, 4):
            msg = f"sides must be 2 (DFN, SON) or 4 (QFN), got {sides}"
            raise ValueError(msg)
        if named and sides not in named:
            warnings.append(f"sides={sides} was used, but the name or description calls the "
                            f"package a {'DFN / SON' if sides == 4 else 'QFN'}")
    elif len(named) > 1:
        msg = "the name says both QFN and DFN: pass sides=2 or sides=4"
        raise ValueError(msg)
    elif named:
        (sides,) = named
        if sides == 4 and pincount <= SMALL_QFN:
            warnings.append(f"some {pincount}-pad packages sold as QFN have only two rows of "
                            f"pads; four sides were drawn, pass sides=2 if the drawing shows two")
    else:
        sides = 4
        warnings.append("neither sides nor a package name was given, so the pads are on four "
                        "sides; pass sides=2 for a DFN or SON")
    if pincount < sides or pincount % sides:
        hint = (" Pass sides=2 for a DFN or SON; a quad with unequal sides is not covered."
                if sides == 4 else "")
        msg = f"{pincount} pads cannot be split evenly over {sides} sides.{hint}"
        raise ValueError(msg)
    return sides, warnings


@dataclass(frozen=True)
class NoLead:
    """Dimensions of a QFN or DFN in mm: X from side to side, Y down pin 1's row."""
    pincount: int
    pitch: float
    pad_length: float
    pad_width: float
    pad_span: float
    body_x: float
    body_y: float
    ep_x: float | None = None
    ep_y: float | None = None
    thermal_vias: bool = False


def no_lead(d: NoLead, sides: int, *, name: str, description: str = "",
            tags: str = "") -> tuple[Footprint, list[str]]:
    """The land of ``d`` with pads on ``sides`` sides, and what is odd about it.

    Two-sided pads are numbered as KiCad's stock DFNs are: pin 1 upper left, down
    the left row, up the right one, the exposed pad last."""
    if d.ep_x is None and (d.ep_y is not None or d.thermal_vias):
        msg = "ep_size_y_mm and thermal_vias describe an exposed pad: pass ep_size_mm too"
        raise ValueError(msg)
    if sides == 4 and d.body_x != d.body_y:
        msg = ("a four-sided package here is square, with one pad_span_mm for both directions; "
               "body_size_y_mm is for sides=2")
        raise ValueError(msg)
    lead = {"name": name, "pincount": d.pincount, "pitch_mm": d.pitch, "tags": tags,
            "pad_length_mm": d.pad_length, "pad_width_mm": d.pad_width,
            "pad_span_mm": d.pad_span, "ep_size_mm": d.ep_x, "ep_size_y_mm": d.ep_y,
            "thermal_vias": d.thermal_vias}
    if sides == 4:
        fp = qfn(**lead, body_size_mm=d.body_x, description=description)
    else:
        lead["tags"] = tags or f"DFN SON {d.pincount}"
        fp = soic(**lead, body_length_mm=d.body_x, body_width_mm=d.body_y,
                  pad_shape=Pad.SHAPE_ROUNDRECT, description=description or (
                      f"DFN-{d.pincount}, {d.pitch}mm pitch, {d.body_x}x{d.body_y}mm body"))
    rows = Rows(
        span=d.pad_span, pad_across=d.pad_length,
        row_extent=(d.pincount // sides - 1) * d.pitch + d.pad_width,
        body_across=d.body_x, body_along=d.body_y,
        across="body_size_mm, X", along="body_size_y_mm, Y" if sides == 2 else "body_size_mm, Y")
    return fp, body_pose_warnings(rows, NO_LEAD)


__all__ = [
    "BODY_SLACK_MM", "CHIP", "GULL_WING", "NO_LEAD", "THROUGH_HOLE", "TOUCH_MM", "NoLead",
    "Rows", "SavedLand", "body_pose_warnings", "check_land", "no_lead", "no_lead_sides",
    "refuse_bad_dimensions", "refused", "save_checked",
]
