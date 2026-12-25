"""One entry to the parametric generators: a package word and its dimensions.

:func:`draw_package` takes a package (:data:`PACKAGES`) and a dict of dimensions
in mm with the same names for every package, and gives the footprint. X runs left
to right on the board and Y down it, so a body is ``body_x_mm`` by ``body_y_mm``
whatever the generator behind it calls length and width. ``pad_length_mm`` is
along the lead, ``pad_width_mm`` across it, a span is centre to centre.

A name that is not one of the package's, a missing one, or a value of the wrong
type is refused with the names that belong there: a dimension that is silently
ignored gives a wrong land.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NoReturn

from silkrein.parts.footprints.checked_land import (
    CHIP,
    GULL_WING,
    NO_LEAD,
    Rows,
    body_pose_warnings,
    refuse_bad_dimensions,
    save_checked,
)
from silkrein.parts.footprints.exposed_pad_paste import add_exposed_pad
from silkrein.parts.footprints.generators import (
    PadSite,
    do214,
    land_pattern,
    lqfp,
    qfn,
    sod,
    soic,
    sot23,
    to92,
    to220,
    to252,
    twopad,
)
from silkrein.parts.footprints.writer import Footprint, Pad

Dims = dict[str, Any]


def _refuse(why: str) -> NoReturn:
    raise ValueError(why)


@dataclass
class Drawn:
    """A footprint, its Fab body (X, Y) in mm, and what is odd about the pose."""
    footprint: Footprint
    body: tuple[float, float]
    warnings: list[str] = field(default_factory=list)

    @property
    def pad_count(self) -> int:
        """Pads with a number of their own."""
        return len({p.number for p in self.footprint.of(Pad) if p.number})


def _body(d: Dims) -> tuple[float, float]:
    return d["body_x_mm"], d["body_y_mm"]


def _exposed(d: Dims) -> dict[str, Any]:
    """The exposed pad as the generators take it."""
    if "ep_x_mm" not in d:
        extra = sorted({"ep_y_mm", "ep_number", "ep_offset_mm"} & d.keys())
        if extra or d.get("thermal_vias"):
            _refuse(f"{', '.join(extra) or 'thermal_vias'} describes an exposed pad: "
                    f"pass ep_x_mm too")
        return {}
    return {"ep_size_mm": d["ep_x_mm"], "ep_size_y_mm": d.get("ep_y_mm"),
            "ep_number": d.get("ep_number"), "thermal_vias": d.get("thermal_vias", False),
            "ep_offset_mm": tuple(d.get("ep_offset_mm", (0.0, 0.0)))}


def _column_pose(d: Dims, per_row: int, leads: str) -> list[str]:
    """The body against the left and the right row."""
    return body_pose_warnings(Rows(
        span=d["pad_span_mm"], pad_across=d["pad_length_mm"],
        row_extent=(per_row - 1) * d.get("pitch_mm", 0.0) + d["pad_width_mm"],
        body_across=d["body_x_mm"], body_along=d["body_y_mm"],
        across="body_x_mm", along="body_y_mm"), leads)


# --- one builder per package ----------------------------------------------------

def _two_terminal(generator: Callable[..., Footprint]) -> Callable[..., Drawn]:
    def build(d: Dims, **text: str) -> Drawn:
        more = {"cathode_pin_number": d["cathode_pin"]} if "cathode_pin" in d else {}
        if generator is twopad:
            more["pad_shape"] = Pad.SHAPE_ROUNDRECT
        fp = generator(
            body_length_mm=d["body_x_mm"], body_width_mm=d["body_y_mm"],
            pad_length_mm=d["pad_length_mm"], pad_width_mm=d["pad_width_mm"],
            pad_pitch_mm=d["pad_span_mm"], **more, **text)
        # A diode's leads end under its body or beyond it, so no pose is odd there.
        return Drawn(fp, _body(d), _column_pose(d, 1, CHIP) if generator is twopad else [])
    return build


def _sot23(d: Dims, **text: str) -> Drawn:
    fp = sot23(
        pin12_span_mm=d["pin12_span_mm"], row_span_mm=d["pad_span_mm"],
        pad_length_mm=d["pad_length_mm"], pad_width_mm=d["pad_width_mm"],
        body_length_mm=d["body_y_mm"], body_width_mm=d["body_x_mm"],
        pad_shape=Pad.SHAPE_ROUNDRECT, **text)
    return Drawn(fp, _body(d), _column_pose({**d, "pitch_mm": d["pin12_span_mm"]}, 2, GULL_WING))


def _dual(leads: str) -> Callable[..., Drawn]:
    def build(d: Dims, **text: str) -> Drawn:
        n = d["pincount"]
        if leads == NO_LEAD:
            text["tags"] = text["tags"] or f"DFN SON {n}"
            text["description"] = text["description"] or (
                f"DFN-{n}, {d['pitch_mm']}mm pitch, {d['body_x_mm']}x{d['body_y_mm']}mm body")
        fp = soic(
            pincount=n, pitch_mm=d["pitch_mm"], pad_length_mm=d["pad_length_mm"],
            pad_width_mm=d["pad_width_mm"], pad_span_mm=d["pad_span_mm"],
            body_length_mm=d["body_x_mm"], body_width_mm=d["body_y_mm"],
            pad_shape=Pad.SHAPE_ROUNDRECT, **_exposed(d), **text)
        return Drawn(fp, _body(d), _column_pose(d, n // 2, leads))
    return build


def _quad_sites(d: Dims, across: int, down: int) -> list[PadSite]:
    """The pads of a quad whose sides differ: ``down`` on the left and the right,
    ``across`` on the bottom and the top, counter-clockwise from the upper left."""
    pitch, wide = d["pitch_mm"], d["pad_width_mm"]
    long_x, long_y = d["pad_length_mm"], d.get("pad_length_y_mm", d["pad_length_mm"])
    x, y = d["pad_span_mm"] / 2, d.get("pad_span_y_mm", d["pad_span_mm"]) / 2
    along_x = [(k - (across - 1) / 2) * pitch for k in range(across)]
    along_y = [(k - (down - 1) / 2) * pitch for k in range(down)]
    places = [*((-x, v, long_x, wide) for v in along_y), *((v, y, wide, long_y) for v in along_x),
              *((x, -v, long_x, wide) for v in along_y),
              *((-v, -y, wide, long_y) for v in along_x)]
    return [PadSite(str(n), round(px, 6), round(py, 6), sx, sy, Pad.SHAPE_ROUNDRECT)
            for n, (px, py, sx, sy) in enumerate(places, 1)]


def quad_sides(pincount: int, pins_x: int | None) -> tuple[int, int]:
    """``(pads on the top and on the bottom, pads on the left and on the right)``."""
    if pins_x is None:
        if pincount < 4 or pincount % 4:
            _refuse(f"{pincount} pads cannot be split evenly over 4 sides: pass pins_x, the "
                       f"number of pads on the top edge (the bottom has as many)")
        return pincount // 4, pincount // 4
    down = pincount / 2 - pins_x
    if pins_x < 1 or down < 1 or down != int(down):
        _refuse(f"pins_x = {pins_x} on the top and on the bottom leaves "
                   f"{pincount - 2 * pins_x} of {pincount} pads for the left and the right")
    return pins_x, int(down)


def _quad(kind: str, leads: str) -> Callable[..., Drawn]:
    def build(d: Dims, **text: str) -> Drawn:
        n = d["pincount"]
        across, down = quad_sides(n, d.get("pins_x"))
        size = {"pincount": n, "pitch_mm": d["pitch_mm"], "pad_length_mm": d["pad_length_mm"],
                "pad_width_mm": d["pad_width_mm"], "pad_span_mm": d["pad_span_mm"]}
        span_y = d.get("pad_span_y_mm", d["pad_span_mm"])
        long_y = d.get("pad_length_y_mm", d["pad_length_mm"])
        if across == down and long_y == d["pad_length_mm"]:
            draw = lqfp if leads == GULL_WING else qfn
            more = {"pad_shape": Pad.SHAPE_ROUNDRECT} if leads == GULL_WING else {}
            fp = draw(**size, body_size_mm=d["body_x_mm"], body_width_mm=d["body_y_mm"],
                      pad_span_y_mm=span_y, **more, **_exposed(d), **text)
        else:
            text["tags"] = text["tags"] or f"{kind} {n}"
            text["description"] = text["description"] or (
                f"{kind}-{n}, {d['pitch_mm']}mm pitch, {d['body_x_mm']}x{d['body_y_mm']}mm body")
            fp = land_pattern(pad_sites=_quad_sites(d, across, down),
                              body_length_mm=d["body_x_mm"], body_width_mm=d["body_y_mm"], **text)
            if ep := _exposed(d):
                add_exposed_pad(
                    fp, ep["ep_number"] or n + 1, *ep["ep_offset_mm"], ep["ep_size_mm"],
                    ep["ep_size_y_mm"] or ep["ep_size_mm"], thermal_vias=ep["thermal_vias"])
        pose = _column_pose(d, down, leads) + body_pose_warnings(Rows(
            span=span_y, pad_across=long_y,
            row_extent=(across - 1) * d["pitch_mm"] + d["pad_width_mm"],
            body_across=d["body_y_mm"], body_along=d["body_x_mm"],
            across="body_y_mm", along="body_x_mm"), leads)
        return Drawn(fp, _body(d), pose)
    return build


def _to92(d: Dims, **text: str) -> Drawn:
    fp = to92(pitch_mm=d["pitch_mm"], pad_diameter_mm=d["pad_diameter_mm"],
              drill_diameter_mm=d["drill_mm"], body_length_mm=d["body_x_mm"],
              body_width_mm=d["body_y_mm"], **text)
    return Drawn(fp, _body(d))


def _to220(d: Dims, **text: str) -> Drawn:
    hole = {"mounting_hole_drill_mm", "mounting_hole_offset_y_mm"} & d.keys()
    if len(hole) == 1:
        _refuse("a mounting hole needs both mounting_hole_drill_mm and mounting_hole_offset_y_mm")
    fp = to220(pitch_mm=d["pitch_mm"], pad_diameter_mm=d["pad_diameter_mm"],
               drill_diameter_mm=d["drill_mm"], body_length_mm=d["body_x_mm"],
               body_width_mm=d["body_y_mm"], pincount=d.get("pincount", 3),
               **{k: d[k] for k in hole}, **text)
    return Drawn(fp, _body(d))


def _to252(d: Dims, **text: str) -> Drawn:
    fp = to252(
        lead_pincount=d["pincount"], lead_pitch_mm=d["pitch_mm"],
        lead_pad_length_mm=d["pad_width_mm"], lead_pad_width_mm=d["pad_length_mm"],
        tab_pad_length_mm=d["tab_x_mm"], tab_pad_width_mm=d["tab_y_mm"],
        tab_to_lead_span_mm=d["tab_to_lead_mm"], lead_y_mm=d.get("lead_y_mm"),
        tab_pin_number=d.get("tab_number", "2"), lead_numbers=d.get("lead_numbers"),
        body_length_mm=d["body_x_mm"], body_width_mm=d["body_y_mm"], **text)
    return Drawn(fp, _body(d))


_SITE_KEYS = {"number", "x_mm", "y_mm", "size_x_mm", "size_y_mm"}
_SITE_SHAPES = (Pad.SHAPE_RECT, Pad.SHAPE_ROUNDRECT, Pad.SHAPE_CIRCLE, Pad.SHAPE_OVAL)


def _site(k: int, row: Any) -> PadSite:
    if not isinstance(row, dict) or not _SITE_KEYS <= row.keys() <= _SITE_KEYS | {"shape"}:
        _refuse(f"pads[{k}] must be an object with {', '.join(sorted(_SITE_KEYS))} and maybe shape")
    shape = row.get("shape", Pad.SHAPE_RECT)
    if shape not in _SITE_SHAPES:
        _refuse(f"pads[{k}].shape is {shape!r}; use one of {', '.join(_SITE_SHAPES)}")
    at = [_number(f"pads[{k}].{key}", row[key]) for key in ("x_mm", "y_mm")]
    size = [_number(f"pads[{k}].{key}", row[key]) for key in ("size_x_mm", "size_y_mm")]
    refuse_bad_dimensions(**{f"pads[{k}].size_x_mm": size[0], f"pads[{k}].size_y_mm": size[1]})
    return PadSite(str(row["number"]), *at, *size, shape)


def _explicit(d: Dims, **text: str) -> Drawn:
    if not isinstance(d["pads"], list):
        _refuse("pads must be a list of pad objects")
    fp = land_pattern(
        pad_sites=[_site(k, row) for k, row in enumerate(d["pads"])],
        body_length_mm=d["body_x_mm"], body_width_mm=d["body_y_mm"],
        pin1_marker_xy_mm=d.get("pin1_marker_mm"), **text)
    return Drawn(fp, _body(d))


# --- what each package takes ------------------------------------------------------

_BODY = ("body_x_mm", "body_y_mm")
_PADS = ("pad_length_mm", "pad_width_mm", "pad_span_mm")
_EP = ("ep_x_mm", "ep_y_mm", "ep_number", "ep_offset_mm", "thermal_vias")
_QUAD = ("pins_x", "pad_span_y_mm", "pad_length_y_mm", *_EP)
_ROW = ("pincount", "pitch_mm")


@dataclass(frozen=True)
class PackageKind:
    """The dimensions a package needs, those it may have, and what draws it."""
    build: Callable[..., Drawn]
    needs: tuple[str, ...]
    takes: tuple[str, ...] = ()


PACKAGES: dict[str, PackageKind] = {
    "chip": PackageKind(_two_terminal(twopad), (*_PADS, *_BODY)),
    "sod": PackageKind(_two_terminal(sod), (*_PADS, *_BODY), ("cathode_pin",)),
    "do214": PackageKind(_two_terminal(do214), (*_PADS, *_BODY), ("cathode_pin",)),
    "sot23": PackageKind(_sot23, ("pin12_span_mm", *_PADS, *_BODY)),
    "soic": PackageKind(_dual(GULL_WING), (*_ROW, *_PADS, *_BODY), _EP),
    "dfn": PackageKind(_dual(NO_LEAD), (*_ROW, *_PADS, *_BODY), _EP),
    "qfn": PackageKind(_quad("QFN", NO_LEAD), (*_ROW, *_PADS, *_BODY), _QUAD),
    "lqfp": PackageKind(_quad("LQFP", GULL_WING), (*_ROW, *_PADS, *_BODY), _QUAD),
    "to92": PackageKind(_to92, ("pitch_mm", "pad_diameter_mm", "drill_mm", *_BODY)),
    "to220": PackageKind(
        _to220, ("pitch_mm", "pad_diameter_mm", "drill_mm", *_BODY),
        ("pincount", "mounting_hole_drill_mm", "mounting_hole_offset_y_mm")),
    "to252": PackageKind(
        _to252, (*_ROW, "pad_length_mm", "pad_width_mm", "tab_x_mm", "tab_y_mm",
                 "tab_to_lead_mm", *_BODY),
        ("tab_number", "lead_numbers", "lead_y_mm")),
    "land_pattern": PackageKind(_explicit, ("pads", *_BODY), ("pin1_marker_mm",)),
}

#: Other words for a package, and packages that have a tool of their own.
_ALIASES = {
    **dict.fromkeys(("twopad", "passive"), "chip"),
    **dict.fromkeys(("sma", "smb", "smc"), "do214"),
    **dict.fromkeys(("so", "sop", "ssop", "tssop", "msop", "htssop", "hsop", "hsoic"), "soic"),
    "son": "dfn", **dict.fromkeys(("tqfp", "pqfp", "qfp", "htqfp"), "lqfp"),
    "to247": "to220", **dict.fromkeys(("to263", "dpak", "d2pak"), "to252"),
}
_OWN_TOOL = {"bga": "generate_footprint_bga", "wlcsp": "generate_footprint_bga",
             "dip": "generate_footprint_dip", "pdip": "generate_footprint_dip"}


def package_kind(package: str) -> str:
    """The key of :data:`PACKAGES` that ``package`` means."""
    word = str(package).strip().lower()
    if word in PACKAGES:
        return word
    key = word.replace("-", "").replace("_", "").replace(" ", "")
    key = _ALIASES.get(key, key)
    if key in PACKAGES:
        return key
    if key in _OWN_TOOL:
        _refuse(f"{package!r} has a tool of its own: {_OWN_TOOL[key]}")
    _refuse(f"unknown package {package!r}; use one of {', '.join(PACKAGES)}, without a lead "
               f"count. land_pattern takes any other package pad by pad")


def _number(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _refuse(f"{name} must be a number in mm, got {value!r}")
    return float(value)


def _pair(name: str, value: Any) -> tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        _refuse(f"{name} must be [x, y] in mm, got {value!r}")
    return _number(name, value[0]), _number(name, value[1])


def _whole(name: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value):
        _refuse(f"{name} must be a whole number, got {value!r}")
    return int(value)


def _flag(name: str, value: Any) -> bool:
    if not isinstance(value, bool):
        _refuse(f"{name} must be true or false, got {value!r}")
    return value


def _cathode(name: str, value: Any) -> str:
    if str(value) not in ("1", "2"):
        _refuse(f"{name} must be \"1\" or \"2\", got {value!r}")
    return str(value)


def _numbers(name: str, value: Any) -> list[str | None]:
    if not isinstance(value, (list, tuple)):
        _refuse(f"{name} must be a list, null for a lead that is cut off, got {value!r}")
    return [None if v is None else str(v) for v in value]


def _length(name: str, value: Any) -> float:
    refuse_bad_dimensions(**{name: _number(name, value)})
    return float(value)


#: How a value is read that is not a length above 0.
_READERS: dict[str, Callable[[str, Any], Any]] = {
    "pincount": _whole, "pins_x": _whole, "thermal_vias": _flag, "cathode_pin": _cathode,
    "ep_number": lambda _name, value: str(value), "tab_number": lambda _name, value: str(value),
    "lead_numbers": _numbers, "ep_offset_mm": _pair, "pin1_marker_mm": _pair,
    "lead_y_mm": _number, "pads": lambda _name, value: value,
}


def _checked(package: str, dimensions: Dims) -> Dims:
    kind = PACKAGES[package]
    given = {k: v for k, v in dimensions.items() if v is not None}
    unknown = sorted(given.keys() - {*kind.needs, *kind.takes})
    missing = [k for k in kind.needs if k not in given]
    if unknown or missing:
        said = [f"missing {', '.join(missing)}"] if missing else []
        said += [f"unknown {', '.join(unknown)}"] if unknown else []
        takes = f"; it may have {', '.join(kind.takes)}" if kind.takes else ""
        _refuse(f"dimensions of {package}: {'; '.join(said)}. "
                f"It needs {', '.join(kind.needs)}{takes}")
    return {k: _READERS.get(k, _length)(k, v) for k, v in given.items()}


def draw_package(package: str, dimensions: Dims, *, name: str, description: str = "",
                 tags: str = "") -> Drawn:
    """The footprint of ``package`` with ``dimensions``; ``ValueError`` when they do
    not describe one. Nothing is written or checked for shorts here."""
    key = package_kind(package)
    return PACKAGES[key].build(
        _checked(key, dimensions), name=name, description=description, tags=tags)


def generate_package(package: str, name: str, dimensions: Dims, out_dir: Path | str, *,
                     description: str = "", tags: str = "") -> dict:
    """Draw, check and write a footprint: the answer of ``generate_footprint``."""
    drawn = draw_package(package, dimensions, name=name, description=description, tags=tags)
    saved = save_checked(drawn.footprint, out_dir, body=drawn.body)
    if saved.errors:
        return saved.refusal()
    return {"ok": True, "path": str(saved.path), "package": package_kind(package),
            "pad_count": drawn.pad_count, "warnings": saved.warnings + drawn.warnings}


def copper_rows(fp: Footprint) -> list[list]:
    """``[number, x, y, size x, size y]`` of every numbered pad, in mm."""
    return [[p.number, *(round(v, 4) for v in (p.at.x, p.at.y, p.size.x, p.size.y))]
            for p in fp.of(Pad) if p.number]


__all__ = ["PACKAGES", "Drawn", "PackageKind", "copper_rows", "draw_package",
           "generate_package", "package_kind", "quad_sides"]
