"""The enclosure spec model and the board-to-cavity geometry: what the
enclosure fit check (fab) and the board placer's height post-pass (layout)
both read.

Moved out of ``kicad_mcp.enclosure`` by SR-3091, so the placer can read an
enclosure without importing fab. ``kicad_mcp.enclosure`` re-exports every name.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Optional

from silkrein.core.inputs import as_number, number, refuse_unknown

_WALLS = ("west", "east", "south", "north")   # x=0, x=X, y=0, y=Y (cavity frame)


# ---------------------------------------------------------------------------
# Spec model
# ---------------------------------------------------------------------------


@dataclass
class HeightZone:
    """A rectangular region of the cavity with a component-height ceiling.

    ``max_height_mm`` is measured from the board surface on ``side``
    ("top" | "bottom" | "both")."""
    name: str
    rect_mm: tuple[float, float, float, float]      # cavity (x0, y0, x1, y1)
    max_height_mm: float
    side: str = "top"


@dataclass
class KeepoutVolume:
    """A solid the enclosure puts inside the cavity (standoff/boss/rib):
    XY footprint + z range, both in cavity frame."""
    name: str
    rect_mm: tuple[float, float, float, float]
    z_mm: tuple[float, float]


@dataclass
class BossPost:
    """A mounting boss/standoff post the enclosure provides for the board to
    screw down onto. ``at_mm`` is the post centre in the cavity frame; the
    board gets a mounting hole there. ``hole_diameter_mm`` is the through-hole
    for the fastener (default M2.5 clearance ≈ 2.7 mm); ``keepout_diameter_mm``
    (default = the hole) is the copper/part keep-out the boss body occupies."""
    at_mm: tuple[float, float]
    hole_diameter_mm: float = 2.7
    keepout_diameter_mm: Optional[float] = None
    name: str = ""


@dataclass
class PortWindow:
    """An opening in a cavity wall a specific connector must line up with.

    ``center_mm`` is along the wall axis (x for south/north walls, y for
    west/east), cavity frame. ``z_mm`` is the opening's vertical extent
    (optional — omitted means the full cavity height). ``max_setback_mm``
    is how far the part's outer face may sit inside the wall and still
    reach the opening."""
    ref: str
    wall: str                                       # west|east|south|north
    center_mm: float
    width_mm: float
    z_mm: Optional[tuple[float, float]] = None
    max_setback_mm: float = 2.0
    name: str = ""


@dataclass
class EnclosureSpec:
    """Serializable enclosure constraint set — see module docstring for the
    frames and the Z stack."""
    internal_size_mm: tuple[float, float, float]    # cavity X, Y, Z
    standoff_height_mm: float = 3.0
    board_offset_mm: Optional[tuple[float, float]] = None   # None → centered
    board_xy_clearance_mm: float = 0.5
    top_clearance_mm: float = 0.5
    bottom_clearance_mm: float = 0.5
    zones: list[HeightZone] = field(default_factory=list)
    keepouts: list[KeepoutVolume] = field(default_factory=list)
    port_windows: list[PortWindow] = field(default_factory=list)
    boss_positions: list[BossPost] = field(default_factory=list)
    name: str = "enclosure"


def _mm(value, what: str, lo: float | None = None, *, above: float | None = None) -> float:
    """A finite length in mm: ``NaN <= 0`` is false, so a cavity of NaN height fitted
    every board (#845)."""
    return number(as_number(value), what, lo, above=above, unit="mm")


def _span(raw, what: str) -> tuple[float, float]:
    """``[low, high]``: one given the wrong way round overlaps nothing."""
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        raise ValueError(f"{what} must be [z0, z1]")
    lo, hi = (_mm(v, what) for v in raw)
    if hi < lo:
        raise ValueError(f"{what} must have z0<=z1, got {raw}")
    return (lo, hi)


def _known(raw: dict, model: type, what: str) -> None:
    refuse_unknown(raw, [f.name for f in fields(model)], what)


def _rect4(raw, what: str) -> tuple[float, float, float, float]:
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        raise ValueError(f"{what} must be [x0, y0, x1, y1]")
    x0, y0, x1, y1 = (_mm(v, what) for v in raw)
    if x1 < x0 or y1 < y0:
        raise ValueError(f"{what} must have x0<=x1 and y0<=y1, got {raw}")
    return (x0, y0, x1, y1)


def parse_enclosure_spec(raw: dict) -> EnclosureSpec:
    """Validate an enclosure dict into an :class:`EnclosureSpec`.

    Raises ``ValueError`` with a field-specific message on structural
    errors, an unknown key, and a figure no enclosure has (NaN, a standoff of
    -10 mm: #845) — a bad enclosure should fail at parse, not mid-check."""
    if not isinstance(raw, dict):
        raise ValueError(f"enclosure must be a dict, got {type(raw).__name__}")

    _known(raw, EnclosureSpec, "enclosure")
    size = raw.get("internal_size_mm")
    if not isinstance(size, (list, tuple)) or len(size) != 3:
        raise ValueError("enclosure.internal_size_mm must be [X, Y, Z]")
    internal = tuple(_mm(v, "enclosure.internal_size_mm") for v in size)
    if any(v <= 0 for v in internal):
        raise ValueError("enclosure.internal_size_mm dimensions must be > 0")

    off_raw = raw.get("board_offset_mm")
    offset: Optional[tuple[float, float]] = None
    if off_raw is not None:
        if not isinstance(off_raw, (list, tuple)) or len(off_raw) != 2:
            raise ValueError("enclosure.board_offset_mm must be [x, y]")
        offset = tuple(_mm(v, "enclosure.board_offset_mm") for v in off_raw)

    zones: list[HeightZone] = []
    for i, z in enumerate(raw.get("zones") or []):
        if not isinstance(z, dict) or "rect_mm" not in z or "max_height_mm" not in z:
            raise ValueError(
                f"enclosure.zones[{i}] needs 'rect_mm' and 'max_height_mm'")
        _known(z, HeightZone, f"enclosure.zones[{i}]")
        side = str(z.get("side", "top"))
        if side not in ("top", "bottom", "both"):
            raise ValueError(
                f"enclosure.zones[{i}].side must be top|bottom|both, got {side!r}")
        zones.append(HeightZone(
            name=str(z.get("name", f"zone{i}")),
            rect_mm=_rect4(z["rect_mm"], f"enclosure.zones[{i}].rect_mm"),
            max_height_mm=_mm(z["max_height_mm"], f"enclosure.zones[{i}].max_height_mm", 0),
            side=side,
        ))

    keepouts: list[KeepoutVolume] = []
    for i, k in enumerate(raw.get("keepouts") or []):
        if not isinstance(k, dict) or "rect_mm" not in k or "z_mm" not in k:
            raise ValueError(
                f"enclosure.keepouts[{i}] needs 'rect_mm' and 'z_mm'")
        _known(k, KeepoutVolume, f"enclosure.keepouts[{i}]")
        keepouts.append(KeepoutVolume(
            name=str(k.get("name", f"keepout{i}")),
            rect_mm=_rect4(k["rect_mm"], f"enclosure.keepouts[{i}].rect_mm"),
            z_mm=_span(k["z_mm"], f"enclosure.keepouts[{i}].z_mm"),
        ))

    windows: list[PortWindow] = []
    for i, w in enumerate(raw.get("port_windows") or []):
        if not isinstance(w, dict):
            raise ValueError(f"enclosure.port_windows[{i}] must be a dict")
        for key in ("ref", "wall", "center_mm", "width_mm"):
            if key not in w:
                raise ValueError(f"enclosure.port_windows[{i}] missing {key!r}")
        where = f"enclosure.port_windows[{i}]"
        _known(w, PortWindow, where)
        wall = str(w["wall"])
        if wall not in _WALLS:
            raise ValueError(
                f"enclosure.port_windows[{i}].wall must be one of {_WALLS}, "
                f"got {wall!r}")
        z_mm = None if w.get("z_mm") is None else _span(w["z_mm"], f"{where}.z_mm")
        windows.append(PortWindow(
            ref=str(w["ref"]),
            wall=wall,
            center_mm=_mm(w["center_mm"], f"{where}.center_mm"),
            width_mm=_mm(w["width_mm"], f"{where}.width_mm", above=0),
            z_mm=z_mm,
            max_setback_mm=_mm(w.get("max_setback_mm", 2.0), f"{where}.max_setback_mm", 0),
            name=str(w.get("name", f"window{i}")),
        ))

    bosses: list[BossPost] = []
    for i, b in enumerate(raw.get("boss_positions") or []):
        if not isinstance(b, dict) or "at_mm" not in b:
            raise ValueError(f"enclosure.boss_positions[{i}] needs 'at_mm'")
        where = f"enclosure.boss_positions[{i}]"
        _known(b, BossPost, where)
        at = b["at_mm"]
        if not isinstance(at, (list, tuple)) or len(at) != 2:
            raise ValueError(
                f"enclosure.boss_positions[{i}].at_mm must be [x, y]")
        ko = b.get("keepout_diameter_mm")
        bosses.append(BossPost(
            at_mm=tuple(_mm(v, f"{where}.at_mm") for v in at),
            hole_diameter_mm=_mm(b.get("hole_diameter_mm", 2.7), f"{where}.hole_diameter_mm",
                                 above=0),
            keepout_diameter_mm=(None if ko is None else
                                 _mm(ko, f"{where}.keepout_diameter_mm", above=0)),
            name=str(b.get("name", f"boss{i}")),
        ))

    return EnclosureSpec(
        internal_size_mm=internal,
        standoff_height_mm=_mm(raw.get("standoff_height_mm", 3.0),
               "enclosure.standoff_height_mm", 0),
        board_offset_mm=offset,
        board_xy_clearance_mm=_mm(raw.get("board_xy_clearance_mm", 0.5),
               "enclosure.board_xy_clearance_mm", 0),
        top_clearance_mm=_mm(raw.get("top_clearance_mm", 0.5),
               "enclosure.top_clearance_mm", 0),
        bottom_clearance_mm=_mm(raw.get("bottom_clearance_mm", 0.5),
               "enclosure.bottom_clearance_mm", 0),
        zones=zones,
        keepouts=keepouts,
        port_windows=windows,
        boss_positions=bosses,
        name=str(raw.get("name", "enclosure")),
    )


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------


def _rect_overlap(a: tuple[float, float, float, float],
                  b: tuple[float, float, float, float],
                  ) -> Optional[tuple[float, float]]:
    """(dx, dy) overlap extents when two rects intersect with area, else None."""
    dx = min(a[2], b[2]) - max(a[0], b[0])
    dy = min(a[3], b[3]) - max(a[1], b[1])
    if dx > 0 and dy > 0:
        return (dx, dy)
    return None


def _span_overlap(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Positive overlap length of two 1-D spans (0 when disjoint/touching)."""
    return max(0.0, min(a[1], b[1]) - max(a[0], b[0]))


class _Frame:
    """Board→cavity transform (see module docstring: y flips)."""

    def __init__(self, outline: tuple[float, float, float, float],
                 offset: tuple[float, float]):
        self.outline = outline
        self.offset = offset

    def to_cavity_rect(self, rect_board: tuple[float, float, float, float],
                       ) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = rect_board
        ox, oy = self.offset
        cx0 = ox + (x0 - self.outline[0])
        cx1 = ox + (x1 - self.outline[0])
        cy0 = oy + (self.outline[3] - y1)     # y flip: board y-down → cavity y-up
        cy1 = oy + (self.outline[3] - y0)
        return (cx0, cy0, cx1, cy1)

    def to_cavity_xy(self, x: float, y: float) -> tuple[float, float]:
        r = self.to_cavity_rect((x, y, x, y))
        return (r[0], r[1])
