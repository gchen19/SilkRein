"""What the model is asked to return, and its conversion to the models we use (#576).

Structured outputs compile the request's JSON schema into a grammar, and limit it
to 24 optional parameters and 16 union-typed ones for the whole schema; a grammar
that is too complex is a 400. :class:`FootprintExtraction` has grown past both, so
it is never sent. These request models have no optional field and no union: a value
the datasheet does not give is an empty list or an empty string.

Every dimension is one entry of ``dimensions`` with the text it was read from and
the page, so a number can be traced to its source (:mod:`.evidence` does that).
"""
from __future__ import annotations

import itertools
import math
import re
from collections.abc import Iterable
from typing import Any, Literal

from pydantic import BaseModel, Field
from silkrein.parts.extraction.dimension_check import dimension_doubts
from silkrein.parts.extraction.models import (
    BallGrid,
    BodyDimensions,
    ExposedPad,
    FootprintExtraction,
    Keepout,
    MechanicalHole,
    PackageDrawing,
    Pad,
    Pin,
    Toleranced,
)

#: Limits of the structured-output documentation (Claude 5.5 and earlier). Being inside
#: them is not enough there: the compiled size has a limit too, and Opus 5.5 refuses
#: :class:`WireExtraction` for it (#680). They keep the schema simple for later models.
MAX_OPTIONAL_PARAMETERS = 24
MAX_UNION_PARAMETERS = 16

#: Two lands with the same centre are one land listed twice.
_SAME_SPOT_MM = 0.05
#: Two readings of one dimension this close are one value, rounded twice.
_SAME_VALUE_MM = 0.02
#: A net or pin name, not a sentence about one.
_NAME = re.compile(r"[A-Za-z][\w+/-]{0,15}")

Quantity = Literal[
    "body_width", "body_length", "body_height", "pitch",
    "land_length", "land_width", "land_span",
    "exposed_pad_x", "exposed_pad_y", "mask_opening_x", "mask_opening_y", "drill",
    "lead_span", "lead_span_y", "terminal_length", "terminal_width",
    "inner_span", "pull_back", "ball_pitch", "ball_diameter", "other",
]
PadShape = Literal["rect", "roundrect", "oval", "circle", "custom"]
Confidence = Literal["high", "low"]
LeadForm = Literal["gull_wing", "j_lead", "no_lead", "chip", "not_stated"]
PinFunction = Literal[
    "power_in", "power_out", "ground", "digital_in", "digital_out", "digital_io",
    "open_drain", "open_emitter", "tri_state", "analog_in", "analog_out", "analog_io",
    "passive", "clock_in", "clock_out", "reset_in", "reset_out", "enable",
    "exposed_pad", "reserved", "nc", "unclassified",
]


class WireDimension(BaseModel):
    """One printed dimension."""
    quantity: Quantity
    min: list[float] = Field(description="[minimum] in mm, or [].")
    nom: list[float] = Field(description="[nominal] in mm, or [].")
    max: list[float] = Field(description="[maximum] in mm, or [].")
    printed_text: str = Field(description="The value exactly as printed, in its own unit.")
    page: int = Field(description="Page of the attached file it is printed on.")

    def nominal(self) -> float | None:
        """The nominal value, else the middle of the range, else its one end."""
        if self.nom:
            return self.nom[0]
        ends = [*self.min[:1], *self.max[:1]]
        return round(sum(ends) / len(ends), 4) if ends else None

    def toleranced(self) -> Toleranced:
        return Toleranced(**{k: v[0] for k in ("min", "nom", "max") if (v := getattr(self, k))})


class WirePad(BaseModel):
    """One land."""
    number: str
    x: float = Field(description="Centre, mm, +X right.")
    y: float = Field(description="Centre, mm, +Y DOWN.")
    w: float = Field(description="Size along X, mm.")
    h: float = Field(description="Size along Y, mm.")
    shape: PadShape
    drill: list[float] = Field(
        description="[hole diameter] of a through-hole pad, [x size, y size] of a slot, or [].")


class WireExposedPad(BaseModel):
    """One thermal land."""
    x: float
    y: float
    w: float = Field(description="Copper size along X, mm, also where solder mask covers it.")
    h: float = Field(description="Copper size along Y, mm.")
    mask_opening: list[float] = Field(
        description="[x size, y size] of a solder mask opening smaller than the copper, or [].")
    number: str = Field(description="Its pad number as printed, or ''.")
    connects_to: str = Field(description="What the datasheet says it connects to, or ''.")
    thermal_vias: Literal["yes", "no", "not_stated"]


class WireBallGrid(BaseModel):
    """BGA / WLCSP ball matrix; pitch and ball diameter are dimensions."""
    rows: str = Field(description='Row letters, e.g. "A-P".')
    cols: str = Field(description='Columns, e.g. "1-16".')
    depopulated_balls: list[str]


class WireCorner(BaseModel):
    x: float
    y: float


class WireKeepout(BaseModel):
    """An area to keep clear."""
    name: str
    polygon: list[WireCorner] = Field(description="At least 3 corners, in order, mm.")
    layers: list[str] = Field(description="['*.Cu'] for all copper, or e.g. ['F.Cu'].")
    forbids: list[Literal["tracks", "vias", "pads", "copper_pour", "footprints"]]
    max_height: list[float] = Field(description="[component height limit] in mm, or [].")
    page: int


class WireHole(BaseModel):
    """A hole that is not a pin."""
    x: float
    y: float
    drill: list[float] = Field(description="[diameter], or [x size, y size] of a slot.")
    plated: bool
    copper: list[float] = Field(description="[x size, y size] of its copper ring, or [].")
    number: str = Field(description="Pad number, or ''.")


class WirePin(BaseModel):
    """One pin."""
    number: str
    name: str = Field(description="As printed, or '' when only numbers are shown.")
    function: PinFunction
    confidence: Confidence


class WireGeometry(BaseModel):
    """The land pattern and the dimensions it was read from."""
    dimensions: list[WireDimension]
    pads: list[WirePad]
    exposed_pad: list[WireExposedPad] = Field(
        description="One entry per separate thermal land, or [].")
    ball_grid: list[WireBallGrid] = Field(description="One entry for a BGA / WLCSP, else [].")


class WireExtraction(BaseModel):
    """The footprint pass's reply."""
    part_number: str
    package_family: str = Field(description="e.g. 'SOIC-8', 'QFN-20-1EP', 'TO-252-3'.")
    drawing_code: str = Field(description="Code printed on the drawing, e.g. 'D0008A', or ''.")
    pin_count: int = Field(description="Leads, without the exposed pad.")
    geometry: WireGeometry
    lead_form: LeadForm
    density: Literal["A", "B", "C"]
    keepouts: list[WireKeepout]
    mechanical_holes: list[WireHole]
    pins: list[WirePin]
    source_page: int = Field(description="Page of the attached file with the land pattern.")
    overall_confidence: Confidence
    notes: str


class WireCorrection(BaseModel):
    """One value the check pass changed."""
    field: str = Field(description='Path, e.g. "pitch_mm", "pads[1].size_mm".')
    old_value: str
    new_value: str
    reason: str = Field(description="One line naming the page or table.")


class WireLandPatternCheck(BaseModel):
    """The check pass's reply."""
    corrected: WireGeometry
    changes: list[WireCorrection]
    notes: str


# --- conversion ---------------------------------------------------------------


def _first(items: list) -> Any:
    return items[0] if items else None


def _dimension(geometry: WireGeometry, quantity: str) -> WireDimension | None:
    return next((d for d in geometry.dimensions
                 if d.quantity == quantity and d.nominal() is not None), None)


def _value(geometry: WireGeometry, quantity: str) -> float | None:
    dim = _dimension(geometry, quantity)
    return dim.nominal() if dim else None


def _pad(pad: WirePad, notes: list[str]) -> Pad:
    if len(pad.drill) > 1 and pad.drill[0] != pad.drill[1]:
        notes.append(f"pad {pad.number} has a slot of {pad.drill[0]:g} x {pad.drill[1]:g} mm; "
                     f"it was given a round hole of {max(pad.drill):g} mm")
    return Pad(number=pad.number, position_mm=[pad.x, pad.y], size_mm=[pad.w, pad.h],
               shape=pad.shape, drill_mm=max(pad.drill, default=None))


def _mask_opening(ep: WireExposedPad, notes: list[str]) -> list[float] | None:
    """The opening of a solder-mask-defined pad; None when all its copper is open (#736)."""
    if not ep.mask_opening:
        return None
    given = " x ".join(f"{v:g}" for v in ep.mask_opening)
    if len(ep.mask_opening) == 2 and min(ep.mask_opening) > 0:
        over = [o - c for o, c in zip(ep.mask_opening, (ep.w, ep.h), strict=True)]
        if min(over) >= -_SAME_VALUE_MM:            # as large as the copper, or around it
            return None
        if max(over) <= _SAME_VALUE_MM:
            return [min(o, c) for o, c in zip(ep.mask_opening, (ep.w, ep.h), strict=True)]
    notes.append(f"the solder mask opening of the exposed pad, {given} mm, does not lie inside its "
                 f"{ep.w:g} x {ep.h:g} mm copper and was dropped")
    return None


def _exposed_pad(ep: WireExposedPad, notes: list[str]) -> ExposedPad:
    vias = {"yes": True, "no": False}.get(ep.thermal_vias)
    return ExposedPad(size_mm=[ep.w, ep.h], position_mm=[ep.x, ep.y],
                      mask_opening_mm=_mask_opening(ep, notes),
                      thermal_via_recommended=vias, number=ep.number.strip() or None,
                      net_hint=ep.connects_to.strip() or None)


def _no_vias(number: str) -> str:
    """Only the first exposed pad is drawn with vias and split paste; the rest are lands."""
    return (f"exposed pad {number}: the datasheet asks for thermal vias and none were drawn; "
            "add them, and divide its solder paste")


def _all_open(ep: WireExposedPad, number: str) -> list[str]:
    """A further exposed pad is an ordinary land, which has no mask opening of its own."""
    opening = _mask_opening(ep, [])
    return [] if opening is None else [
        (f"exposed pad {number}: the datasheet limits its solder mask opening to {opening[0]:g} x "
         f"{opening[1]:g} mm and the whole land was left open; cover the rest")]


def _exposed_pads(geometry: WireGeometry, pins: Iterable[WirePin | Pin], pin_count: int,
                  notes: list[str]) -> tuple[ExposedPad | None, list[Pad]]:
    """The first exposed pad, and every further one as an ordinary land (#576).

    Each needs its own number. The datasheet's is used; without one, that of an
    exposed-pad pin no other land has, and that guess is a reason for a review.
    """
    first, *others = geometry.exposed_pad or [None]
    listed = {(p.x, p.y): p.number for p in geometry.pads}
    placed = [next((n for at, n in listed.items()
                    if math.dist((ep.x, ep.y), at) < _SAME_SPOT_MM), None) for ep in others]
    further = [ep for ep, number in zip(others, placed, strict=True) if number is None]
    notes += [_no_vias(number) for ep, number in zip(others, placed, strict=True)
              if number is not None and ep.thermal_vias == "yes"]
    for ep, number in zip(others, placed, strict=True):
        notes += _all_open(ep, number) if number is not None else []
    if not further:
        return (_exposed_pad(first, notes) if first else None), []
    leads = {p.number.strip() for p in geometry.pads}
    taken = leads | {ep.number.strip() for ep in geometry.exposed_pad}
    named = [n for p in pins
             if p.function == "exposed_pad" and (n := p.number.strip()) and n not in taken]
    top = max([pin_count, *(int(n) for n in {*taken, *named} if n.isdigit())])
    free = itertools.chain(dict.fromkeys(named), map(str, itertools.count(top + 1)))
    numbered = [ep if ep.number.strip() else ep.model_copy(update={"number": next(free)})
                for ep in (first, *further)]
    guessed = [new.number for old, new in zip((first, *further), numbered, strict=True)
               if new is not old]
    if guessed:
        notes.append(f"{len(numbered)} exposed pads, and the datasheet reading gave no number "
                     f"for {len(guessed)}: check that {', '.join(guessed)} are the right way round")
    notes += [_no_vias(ep.number.strip()) for ep in numbered[1:] if ep.thermal_vias == "yes"]
    for ep in numbered[1:]:
        notes += _all_open(ep, ep.number.strip())
    return _exposed_pad(numbered[0], notes), [
        Pad(number=ep.number.strip(), position_mm=[ep.x, ep.y], size_mm=[ep.w, ep.h],
            shape="rect") for ep in numbered[1:]]


def _add_exposed_pins(pins: list[Pin], geometry: WireGeometry, extra: list[Pad]) -> list[Pin]:
    """``pins`` with one for every further exposed pad that has none: a land
    without a pin is on no net, and no check says so."""
    known = {p.number for p in pins}
    nets = {ep.number.strip(): ep.connects_to.strip() for ep in geometry.exposed_pad}
    return pins + [
        Pin(number=n, name=net if _NAME.fullmatch(net := nets.get(n, "")) else None,
            function="exposed_pad", confidence="low")
        for n in dict.fromkeys(p.number for p in extra) if n not in known]


def _disagreements(geometry: WireGeometry, lands_given: bool) -> list[str]:
    """Dimensions that were given twice with two values, where a land or a ball
    is computed from them. The first is used; nothing says it is the right one."""
    used = ["ball_pitch", "ball_diameter"] if geometry.ball_grid else []
    if not lands_given:
        used += ["pitch", "lead_span", "lead_span_y", "terminal_length", "terminal_width",
                 "inner_span", "pull_back"]
    out = []
    for quantity in used:
        values = sorted({v for d in geometry.dimensions
                         if d.quantity == quantity and (v := d.nominal()) is not None})
        if values and values[-1] - values[0] > _SAME_VALUE_MM:
            out.append(f"the reading gives {quantity.replace('_', ' ')} more than once, as "
                       + " and ".join(f"{v:g}" for v in values) + " mm")
    return out


def _ball_grid(geometry: WireGeometry, notes: list[str]) -> BallGrid | None:
    grid = _first(geometry.ball_grid)
    if grid is None:
        return None
    if len(geometry.ball_grid) > 1:
        notes.append(f"the reading gave {len(geometry.ball_grid)} ball grids; "
                     f"only {grid.rows} x {grid.cols} was used")
    pitch = _value(geometry, "ball_pitch") or _value(geometry, "pitch")
    ball = _value(geometry, "ball_diameter")
    if not pitch or not ball:
        notes.append("the ball grid came without its ball pitch or ball diameter and was dropped")
        return None
    return BallGrid(rows=grid.rows, cols=grid.cols, pitch_mm=pitch, ball_diameter_mm=ball,
                    depopulated_balls=grid.depopulated_balls)


def geometry_fields(geometry: WireGeometry, pins: Iterable[WirePin | Pin] = (),
                    pin_count: int = 0) -> tuple[dict[str, Any], list[str]]:
    """The :class:`FootprintExtraction` geometry fields a reply gives, and what
    could not be converted. A dimension the reply left out has no key.

    ``pins`` and ``pin_count`` number a second exposed pad that came without one."""
    notes: list[str] = []
    exposed, further = _exposed_pads(geometry, pins, pin_count, notes)
    notes += _disagreements(geometry, bool(geometry.pads or geometry.ball_grid))
    notes += dimension_doubts(geometry)
    out: dict[str, Any] = {
        "pads": [_pad(p, notes) for p in geometry.pads] + further,
        "exposed_pad": exposed,
        "ball_grid": _ball_grid(geometry, notes),
    }
    body = {k: v for k in ("width", "length", "height")
            if (v := _value(geometry, f"body_{k}")) is not None}
    if body:
        out["body_mm"] = body
    if (pitch := _value(geometry, "pitch")) is not None and out["ball_grid"] is None:
        out["pitch_mm"] = pitch
    return out, notes


def drawing_dimensions(geometry: WireGeometry) -> dict[str, Toleranced]:
    """The :class:`PackageDrawing` dimensions a reply gives, by field name."""
    return {f"{q}_mm": d.toleranced()
            for q in ("lead_span", "lead_span_y", "terminal_length", "terminal_width",
                      "inner_span", "pull_back") if (d := _dimension(geometry, q))}


def _package_drawing(wire: WireExtraction, notes: list[str]) -> PackageDrawing | None:
    """The mechanical drawing, only when there is no land pattern to use instead."""
    if wire.geometry.pads or wire.geometry.ball_grid:
        return None
    dims = drawing_dimensions(wire.geometry)
    missing = [q for q in ("lead_span", "terminal_width") if f"{q}_mm" not in dims]
    if missing:
        notes.append("no land pattern, and the package drawing gave no "
                     + " or ".join(m.replace("_", " ") for m in missing))
        return None
    form = None if wire.lead_form == "not_stated" else wire.lead_form
    return PackageDrawing(lead_form=form, density=wire.density, **dims)


def _keepout(area: WireKeepout) -> Keepout:
    forbids = set(area.forbids)
    return Keepout(
        name=area.name, polygon_mm=[[c.x, c.y] for c in area.polygon],
        layers=area.layers or ["*.Cu"], no_tracks="tracks" in forbids, no_vias="vias" in forbids,
        no_pads="pads" in forbids, no_copperpour="copper_pour" in forbids,
        no_footprints="footprints" in forbids, max_height_mm=_first(area.max_height),
        source_page=area.page if area.page > 0 else None)


def _areas(wire: WireExtraction, notes: list[str]) -> list[Keepout]:
    good = [k for k in wire.keepouts if len(k.polygon) >= 3]
    if len(good) < len(wire.keepouts):
        notes.append("a keepout came with fewer than 3 corners and was dropped")
    return [_keepout(k) for k in good]


def _holes(wire: WireExtraction, notes: list[str]) -> list[MechanicalHole]:
    good = [h for h in wire.mechanical_holes if 1 <= len(h.drill) <= 2]
    if len(good) < len(wire.mechanical_holes):
        notes.append("a mounting hole came without a drill size and was dropped")
    return [MechanicalHole(position_mm=[h.x, h.y], drill_mm=h.drill, plated=h.plated,
                           pad_size_mm=h.copper if len(h.copper) == 2 else None,
                           number=h.number) for h in good]


def to_extraction(wire: WireExtraction) -> tuple[FootprintExtraction, list[str]]:
    """The reply as a :class:`FootprintExtraction`, plus what was dropped and why."""
    fields, notes = geometry_fields(wire.geometry, wire.pins, wire.pin_count)
    further = fields["pads"][len(wire.geometry.pads):]
    body = fields.pop("body_mm", None)
    extraction = FootprintExtraction(
        part_number=wire.part_number, package_family=wire.package_family,
        pin_count=wire.pin_count, body_mm=BodyDimensions(**body) if body else None,
        package_drawing=_package_drawing(wire, notes),
        keepouts=_areas(wire, notes), mechanical_holes=_holes(wire, notes),
        pins=_add_exposed_pins(
            [Pin(number=p.number, name=p.name or None, function=p.function,
                 confidence=p.confidence) for p in wire.pins], wire.geometry, further),
        source_page=wire.source_page if wire.source_page > 0 else None,
        overall_confidence=wire.overall_confidence, notes=wire.notes or None, **fields)
    return extraction, notes


def citations(geometry: WireGeometry) -> list[dict[str, Any]]:
    """Each dimension with the text and page it was read from."""
    return [{"quantity": d.quantity, "min": _first(d.min), "nom": _first(d.nom),
             "max": _first(d.max), "printed_text": d.printed_text, "page": d.page}
            for d in geometry.dimensions]


# --- the limits ----------------------------------------------------------------


def schema_parameters(model: type[BaseModel]) -> tuple[int, int]:
    """``(optional, union-typed)`` parameters of a request schema, each ``$ref``
    counted every time it is used, because the grammar expands it."""
    schema = model.model_json_schema()
    defs = schema.get("$defs", {})

    def walk(node: Any) -> tuple[int, int]:
        if isinstance(node, list):
            counts = [walk(x) for x in node]
            return sum(c[0] for c in counts), sum(c[1] for c in counts)
        if not isinstance(node, dict):
            return 0, 0
        if "$ref" in node:
            return walk(defs[node["$ref"].rsplit("/", 1)[-1]])
        properties = node.get("properties", {})
        optional = len(set(properties) - set(node.get("required", [])))
        unions = int("anyOf" in node or "oneOf" in node or isinstance(node.get("type"), list))
        inner = walk([*properties.values(),
                      *(v for k, v in node.items() if k in ("items", "anyOf", "oneOf", "allOf"))])
        return optional + inner[0], unions + inner[1]

    return walk(schema)


__all__ = [
    "MAX_OPTIONAL_PARAMETERS",
    "MAX_UNION_PARAMETERS",
    "WireExtraction",
    "WireGeometry",
    "WireLandPatternCheck",
    "citations",
    "drawing_dimensions",
    "geometry_fields",
    "schema_parameters",
    "to_extraction",
]
