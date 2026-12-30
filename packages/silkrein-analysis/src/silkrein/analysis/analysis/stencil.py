"""Stencil / solder-paste review + tombstoning risk (issue SR-763, epic SR-758).

The fab surface already answers "will the fab etch this bare board". This
module answers a question nobody was asking: **will the assembly house be
able to print paste on it, and will the small passives survive reflow?**

Four families of finding, all read straight off a written ``.kicad_pcb``
(no KiCad, no IPC — same offline contract as
:func:`kicad_mcp.authoring.board_spec._scan_routed_board`):

* **Mask coverage.** A pad that no solder-mask opening lies over is coated and cannot
  be soldered. KiCad's DRC does not report it. An ERROR; what counts as an opening is
  in :mod:`.solder_openings`.

* **Paste coverage.** An SMD pad with no ``*.Paste`` opening over it emits a board that
  *cannot be stencilled* — the assembler gets copper with no aperture over it.
  That is an ERROR. Beyond presence, each aperture is graded against IPC-7525B
  stencil-design practice: the **area ratio** ``opening / wall`` must clear
  0.66 and the **aspect ratio** ``min(L,W) / foil_thickness`` must clear 1.5,
  or the paste brick stays in the aperture instead of releasing onto the pad.
  Positive paste expansion (printing past the land) is flagged with the same
  vocabulary the footprint-library check already uses
  (:func:`kicad_mcp.footprints.validate.find_mask_paste_issues`) so a finding
  reads the same whether it was caught in the library or on the board.

* **Window-paning.** A large exposed/thermal pad printed as one big aperture
  deposits far more paste than the joint needs: the part floats, tilts, and
  voids. IPC-7525B's answer is to break the aperture into a grid of smaller
  ones targeting 50-80 % coverage. We emit the *actual segment geometry* —
  world centres + sizes + per-segment area ratio — so the suggestion is
  something an agent can apply, not advice.

* **Tombstoning.** A chip passive reflows in two stages: whichever end wets
  first pulls the part upright. The classic cause is a **thermal imbalance** —
  one termination tied solid into a plane (a heatsink: it lags), the other on
  a hair-thin trace (it wets immediately). This is exactly the asymmetry the
  thermal-relief work (SR-495) exists to remove, so the check reads the same
  pour model: a pad inside a same-net pour whose ``connect_pads`` mode is
  *solid* is a heatsink; the same pour with thermal relief is not, and adding
  the relief clears the finding.

Everything here is advisory-by-default in the sense that only the
"cannot be stencilled" and "aperture closed" findings are errors; the rest are
warnings. Thresholds that a fab/assembler actually owns (foil thickness, the
area-ratio floor, the window-pane trigger, the tombstone package cut-off) hang
off :class:`kicad_mcp.authoring.board_spec.FabProfile` per epic SR-758's shape,
not on new global config.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from silkrein.analysis.analysis import solder_openings, stencil_custom
from silkrein.core import sexpr
from silkrein.core.analysis.mask_openings import (
    MaskOpenings,
    read_mask_openings,
    read_paste_openings,
)
from silkrein.core.pad_copper import (
    PadCopper,
    copper_box,
    is_custom_pad,
    pad_node_copper,
)
from silkrein.core.pad_outline import copper_polygons, union_area_perimeter
from silkrein.core.pad_rect import pad_shape_offset

if TYPE_CHECKING:  # pragma: no cover - typing only
    from silkrein.core.authoring.board_spec import FabProfile


# --- pad / zone / track model ----------------------------------------------
#
# Deliberately a private, self-contained parse rather than a reuse of
# ``analysis.pdn._parse_pcb``: that one drops every non-copper pad layer (it
# only cares about conduction) and pulls in networkx + numpy. Stencil review
# is a pre-flight — it must stay import-light. The *conventions* are shared,
# most importantly the rotation sign: KiCad's board frame is y-DOWN, so a
# footprint ``(at … frot)`` rotates its pads CLOCKWISE and the world offset is
# ``R(-frot)·(px, py)``, NOT ``R(+frot)`` (see the CLAUDE.md pad-rotation note
# and ``pdn._parse_pads``).

# KiCad pad ``(zone_connect N)`` override.
_ZONE_CONNECT = {0: "none", 1: "thermal", 2: "solid", 3: "thru_hole_only"}


@dataclass
class _Pad:
    ref: str
    number: str
    pad_type: str                       # smd | thru_hole | np_thru_hole
    shape: str
    world_at: tuple[float, float]
    size_mm: tuple[float, float]
    rot_deg: float
    layers: tuple[str, ...]             # EVERY declared layer, paste + mask included
    net_id: int | None
    paste_margin_mm: float | None
    paste_margin_ratio: float | None
    zone_connect: str | None            # the pad's own, or its footprint's
    # SR-3531: the pad's drill ``(offset dx dy)``, in the pad's own frame. The
    # copper — and the paste aperture cut over it — sits that far from
    # ``world_at``, which stays the pad's position (its hole).
    shape_offset_mm: tuple[float, float] = (0.0, 0.0)
    # #311: a ``custom`` pad's copper (anchor ∪ primitives). Its ``(size …)``
    # is only the anchor, so for such a pad ``size_mm`` is the box round the
    # copper at ``rot_deg`` (for the readers that take a box) and the aperture
    # checks read the shape (:mod:`.stencil_custom`).
    copper: PadCopper | None = None

    @property
    def copper_at(self) -> tuple[float, float]:
        """Centre of the pad's SHAPE on the board: ``world_at`` moved by the
        drill offset turned by the pad's (absolute) angle — the centre
        :func:`silkrein.core.pad_rect.file_pad_rect` gives (SR-3503). A custom
        pad's is the centre of its copper's box."""
        if self.copper is not None:
            box = copper_box(self.copper)
            return (box.cx, box.cy)
        ox, oy = self.shape_offset_mm
        if not (ox or oy):
            return self.world_at
        dx, dy = _rotate_board(ox, oy, self.rot_deg)
        return (self.world_at[0] + dx, self.world_at[1] + dy)

    @property
    def copper_layers(self) -> tuple[str, ...]:
        """The copper layer names; ``*.Cu`` stays. ``F&B.Cu`` is the two outer
        layers, or all of them on a pad with a hole, as KiCad fills it (#1141)."""
        both = ("*.Cu",) if "thru_hole" in self.pad_type else ("F.Cu", "B.Cu")
        return tuple(ly for name in self.layers if name.endswith(".Cu")
                     for ly in (both if name == "F&B.Cu" else (name,)))

    @property
    def paste_layers(self) -> tuple[str, ...]:
        return tuple(name for name in self.layers if name.endswith(".Paste"))

    @property
    def area_mm2(self) -> float:
        if self.copper is not None:
            return union_area_perimeter(copper_polygons(self.copper))[0]
        return self.size_mm[0] * self.size_mm[1]


@dataclass
class _Zone:
    net_id: int
    layers: tuple[str, ...]
    outline: list[tuple[float, float]]
    connect_mode: str                   # solid | thermal | none | thru_hole_only


@dataclass
class _Track:
    start: tuple[float, float]
    end: tuple[float, float]
    width_mm: float
    layer: str
    net_id: int | None


@dataclass
class _Footprint:
    ref: str
    layer: str
    lib_id: str = ""
    attrs: tuple[str, ...] = ()
    net_tie: bool = False
    pads: list[_Pad] = field(default_factory=list)

    @property
    def unplaced(self) -> bool:
        """True when the assembler never places this footprint.

        ``exclude_from_pos_files`` / ``board_only`` are KiCad's own markers for
        "not in the pick-and-place data": test points, fiducials, mounting
        holes, board-only artwork. Those lands are *deliberately* paste-free
        (a test point with paste on it is a probe that won't probe), so every
        stencil check skips them rather than reporting the whole test-point
        net as unstencillable. Measured on ``solar_charger``: without this,
        8 of the 10 "no paste" errors were its TP1-TP8 test points.
        """
        return bool({"exclude_from_pos_files", "board_only"} & set(self.attrs))


@dataclass
class _Board:
    footprints: list[_Footprint]
    zones: list[_Zone]
    tracks: list[_Track]
    net_names: dict[int, str]
    copper_layers: list[str]
    #: Set when the board has pads and none resolves to a named net (SR-1905):
    #: every net-dependent check below would then pass by reading nothing.
    nets_unreadable: str | None = None
    #: What opens the solder mask and the stencil, pads and graphics alike (#859).
    mask: MaskOpenings = field(default_factory=MaskOpenings)
    paste: MaskOpenings = field(default_factory=lambda: MaskOpenings(kind="Paste"))


@dataclass(frozen=True)
class StencilFinding:
    """One stencil/paste/tombstone finding.

    ``severity`` is ``"error"`` (the board cannot be assembled as drawn) or
    ``"warning"`` (a real DFM risk the assembler will work around or call
    back about). ``detail`` carries the numbers — ratios, areas, widths,
    window-pane segment geometry — so nothing has to be re-derived from the
    prose.
    """
    kind: str
    severity: str
    ref: str
    pads: tuple[str, ...]
    message: str
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["pads"] = list(self.pads)
        return d


def _num(v) -> float:
    if isinstance(v, (int, float)):
        return float(v)
    return float(str(v))


def _rotate_board(dx: float, dy: float, rot_deg: float) -> tuple[float, float]:
    """Rotate a footprint-local offset into the board frame (y-DOWN ⇒ R(-rot))."""
    r = math.radians(-(rot_deg or 0.0))
    c, s = math.cos(r), math.sin(r)
    return (dx * c - dy * s, dx * s + dy * c)


def _at(node: list) -> tuple[float, float, float]:
    a = sexpr.first(node, "at")
    if a is None or len(a) < 3:
        return (0.0, 0.0, 0.0)
    return (_num(a[1]), _num(a[2]), _num(a[3]) if len(a) >= 4 else 0.0)


def _net_id(node: list, name_to_id: dict[str, int]) -> int | None:
    ref = sexpr.first(node, "net")
    if ref is None or len(ref) < 2:
        return None
    val = ref[1]
    if isinstance(val, (int, float)):
        return int(val)
    return name_to_id.get(str(val))


def _ref_of(fp: list) -> str | None:
    for prop in sexpr.find_all(fp, "property"):
        if len(prop) >= 3 and str(prop[1]) == "Reference":
            return str(prop[2])
    return None


def _connect_mode(zone: list) -> str:
    """Resolve a zone's pad-connection mode.

    KiCad writes ``(connect_pads (clearance X))`` with **no mode token** for
    thermal relief — the emitter's ``thermal=True`` branch — ``(connect_pads
    yes …)`` for a solid tie, ``(connect_pads no …)`` for none, and
    ``(connect_pads thru_hole_only …)`` for relief on plated holes only: every
    other pad is tied solid (#1139). A zone with no block at all is KiCad's
    default, thermal relief (#1141).
    """
    for tok in (sexpr.first(zone, "connect_pads") or [])[1:]:
        if isinstance(tok, list):
            continue
        s = sexpr._sym(tok) or str(tok)
        if s in ("yes", "solid"):
            return "solid"
        if s in ("no", "none"):
            return "none"
        if s == "thru_hole_only":
            return "thru_hole_only"
    return "thermal"


def _parse_pad(pad: list, fp: list, ref: str, fx: float, fy: float, frot: float,
               name_to_id: dict[str, int]) -> _Pad | None:
    if len(pad) < 3:
        return None
    px, py, prot = _at(pad)
    wx, wy = _rotate_board(px, py, frot)
    layer_spec = sexpr.first(pad, "layers")
    layers: list[str] = []
    if layer_spec is not None:
        for raw in layer_spec[1:]:
            s = str(raw).strip('"')
            layers.append(s)
    size_spec = sexpr.first(pad, "size")
    size = ((_num(size_spec[1]), _num(size_spec[2]))
            if size_spec is not None and len(size_spec) >= 3 else (0.0, 0.0))
    # the pad's own, else its footprint's (#1141), as ``pdn_parse._pad_connection``
    zc_raw = next((n for node in (pad, fp)
                   if (n := sexpr.value_of(node, "zone_connect")) is not None), None)
    copper = pad_node_copper((fx, fy, frot), pad) if is_custom_pad(pad) else None
    if copper is not None:
        box = copper_box(copper)
        size = (box.w, box.h)
    return _Pad(
        ref=ref,
        number=str(pad[1]),
        pad_type=sexpr._sym(pad[2]) or str(pad[2]),
        shape=(sexpr._sym(pad[3]) or str(pad[3])) if len(pad) > 3 else "rect",
        world_at=(fx + wx, fy + wy),
        size_mm=size,
        rot_deg=prot,
        layers=tuple(layers),
        net_id=_net_id(pad, name_to_id),
        paste_margin_mm=(None if sexpr.value_of(pad, "solder_paste_margin") is None
                         else _num(sexpr.value_of(pad, "solder_paste_margin"))),
        paste_margin_ratio=(
            None if sexpr.value_of(pad, "solder_paste_margin_ratio") is None
            else _num(sexpr.value_of(pad, "solder_paste_margin_ratio"))),
        zone_connect=(None if zc_raw is None
                      else _ZONE_CONNECT.get(int(_num(zc_raw)))),
        shape_offset_mm=pad_shape_offset(pad),
        copper=copper,
    )


def _copper_layer_names(doc: list) -> list[str]:
    layers_block = sexpr.first(doc, "layers") or []
    out: list[str] = []
    for layer in layers_block[1:]:
        if not isinstance(layer, list) or len(layer) < 3:
            continue
        if sexpr._sym(layer[2]) in ("signal", "power", "mixed"):
            out.append(str(layer[1]))
    return out


def _parse_zone(z: list, name_to_id: dict[str, int],
                copper_layers: list[str]) -> _Zone | None:
    if sexpr.first(z, "keepout") is not None:
        return None             # a rule area is not a pour (SR-662)
    net_id = _net_id(z, name_to_id)
    if net_id is None:
        return None
    # holes, arcs and ``F&B.Cu`` as every other reader of pours takes them (#1069)
    from silkrein.core.analysis.pdn_parse import _zone_layers, _zone_outline
    expanded, outline = _zone_layers(z, copper_layers), _zone_outline(z)
    if not expanded or len(outline) < 3:
        return None
    return _Zone(net_id=net_id, layers=tuple(expanded), outline=outline,
                 connect_mode=_connect_mode(z))


def _parse_board(pcb_path: Path | str) -> _Board:
    """Read the pads (all layers), pours, and tracks a stencil review needs."""
    from silkrein.core.analysis.pdn_parse import _net_tables  # both net dialects (SR-1885 / SR-1905)

    doc = sexpr.load(pcb_path)
    net_names, name_to_id = _net_tables(doc)
    copper_layers = _copper_layer_names(doc)

    footprints: list[_Footprint] = []
    for fp in sexpr.find_all(doc, "footprint"):
        ref = _ref_of(fp)
        if ref is None:
            continue
        fx, fy, frot = _at(fp)
        attr_node = sexpr.first(fp, "attr")
        attrs = tuple((sexpr._sym(a) or str(a)) for a in (attr_node or [])[1:]
                      if not isinstance(a, list))
        entry = _Footprint(
            ref=ref, layer=str(sexpr.value_of(fp, "layer", "F.Cu")),
            lib_id=str(fp[1]) if len(fp) > 1 and not isinstance(fp[1], list) else "",
            attrs=attrs, net_tie=sexpr.first(fp, "net_tie_pad_groups") is not None)
        for pad in fp:
            if isinstance(pad, list) and sexpr.tag_of(pad) == "pad":
                parsed = _parse_pad(pad, fp, ref, fx, fy, frot, name_to_id)
                if parsed is not None:
                    entry.pads.append(parsed)
        footprints.append(entry)

    zones = [z for z in (_parse_zone(z, name_to_id, copper_layers)
                         for z in sexpr.find_all(doc, "zone")) if z is not None]

    tracks: list[_Track] = []
    for tag in ("segment", "arc"):
        for seg in sexpr.find_all(doc, tag):
            start, end = sexpr.first(seg, "start"), sexpr.first(seg, "end")
            if not (start and end):
                continue
            tracks.append(_Track(
                start=(_num(start[1]), _num(start[2])),
                end=(_num(end[1]), _num(end[2])),
                width_mm=_num(sexpr.value_of(seg, "width", 0.2)),
                layer=str(sexpr.value_of(seg, "layer", "F.Cu")),
                net_id=_net_id(seg, name_to_id),
            ))

    pads = [p for fp in footprints for p in fp.pads if p.number]
    unreadable = None
    if pads and not any(net_names.get(p.net_id or 0, "") for p in pads):
        unreadable = (f"{len(pads)} pads but none resolves to a named net — "
                      "the board's nets could not be read, so the thermal-"
                      "asymmetry (tombstone) checks saw no pours and no tracks")
    return _Board(footprints=footprints, zones=zones, tracks=tracks,
                  net_names=net_names, copper_layers=copper_layers,
                  nets_unreadable=unreadable,
                  mask=read_mask_openings(doc, name_to_id),
                  paste=read_paste_openings(doc, name_to_id))


# --- IPC-7525B stencil arithmetic ------------------------------------------
#
# Area ratio  AR = aperture opening area / aperture wall area
#                = (L·W) / (2·(L+W)·t)      for a rectangular aperture
# Aspect ratio     = min(L, W) / t
#
# Below AR 0.66 (IPC-7525B) the paste brick's adhesion to the aperture walls
# beats its adhesion to the pad and the print starves. The aspect-ratio rule
# (>= 1.5) is the same physics stated for a narrow slot. Both scale with the
# stencil FOIL THICKNESS, which is an assembler knob — hence FabProfile.


def aperture_area_ratio(length_mm: float, width_mm: float,
                        thickness_mm: float) -> float:
    """IPC-7525B area ratio of a rectangular aperture. 0.0 for degenerate input."""
    if length_mm <= 0 or width_mm <= 0 or thickness_mm <= 0:
        return 0.0
    return (length_mm * width_mm) / (2.0 * (length_mm + width_mm) * thickness_mm)


def aperture_aspect_ratio(length_mm: float, width_mm: float,
                          thickness_mm: float) -> float:
    """IPC-7525B aspect ratio (narrow dimension over foil thickness)."""
    if length_mm <= 0 or width_mm <= 0 or thickness_mm <= 0:
        return 0.0
    return min(length_mm, width_mm) / thickness_mm


def effective_aperture(pad: _Pad, profile: FabProfile | None
                       ) -> tuple[float, float]:
    """The paste opening a stencil house would cut for ``pad``, in mm.

    KiCad resolves an aperture as ``pad_size + 2·margin + size·ratio`` (the
    ratio is a fraction of the pad dimension, the margin a per-side offset).
    Only the pad-level overrides are visible in a board file; a board-level
    default would be applied on top and is not reconstructible here, so a pad
    with no override is graded 1:1 — the same "grade what the file states"
    stance as the footprint-library check.
    """
    del profile  # board-level defaults are not recoverable from the file
    w, h = pad.size_mm
    ratio = pad.paste_margin_ratio or 0.0
    margin = pad.paste_margin_mm or 0.0
    return (max(0.0, w + 2.0 * margin + w * ratio),
            max(0.0, h + 2.0 * margin + h * ratio))


def window_pane_segments(width_mm: float, height_mm: float, *,
                         max_aperture_mm: float, coverage: float,
                         centre: tuple[float, float] = (0.0, 0.0),
                         rot_deg: float = 0.0,
                         thickness_mm: float = 0.0) -> list[dict]:
    """Split one big aperture into an IPC-7525B window-pane grid.

    Returns one dict per segment: ``dx``/``dy`` (offset from the pad centre in
    the pad's own frame), ``x``/``y`` (board-frame centre, rotation applied
    y-DOWN like every other pad coordinate in this repo), ``w``/``h``, and the
    segment's own ``area_ratio``. The grid is the smallest ``n_x × n_y`` whose
    cells are at or under ``max_aperture_mm``; each segment is shrunk by
    ``sqrt(coverage)`` in both axes so the printed area is exactly
    ``coverage × pad area``.
    """
    if width_mm <= 0 or height_mm <= 0 or max_aperture_mm <= 0:
        return []
    coverage = min(max(coverage, 0.05), 1.0)
    n_x = max(1, math.ceil(width_mm / max_aperture_mm - 1e-9))
    n_y = max(1, math.ceil(height_mm / max_aperture_mm - 1e-9))
    cell_w, cell_h = width_mm / n_x, height_mm / n_y
    shrink = math.sqrt(coverage)
    seg_w, seg_h = cell_w * shrink, cell_h * shrink
    out: list[dict] = []
    for iy in range(n_y):
        for ix in range(n_x):
            dx = -width_mm / 2.0 + (ix + 0.5) * cell_w
            dy = -height_mm / 2.0 + (iy + 0.5) * cell_h
            wx, wy = _rotate_board(dx, dy, rot_deg)
            out.append({
                "dx": round(dx, 4), "dy": round(dy, 4),
                "x": round(centre[0] + wx, 4), "y": round(centre[1] + wy, 4),
                "w": round(seg_w, 4), "h": round(seg_h, 4),
                "area_ratio": round(
                    aperture_area_ratio(seg_w, seg_h, thickness_mm), 3),
            })
    return out


# --- copper-attachment model (the tombstoning input) -----------------------


def _point_in_polygon(polygon: list[tuple[float, float]],
                      x: float, y: float) -> bool:
    inside, n = False, len(polygon)
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _point_in_pad(pad: _Pad, x: float, y: float, tol_mm: float = 0.01) -> bool:
    """Is ``(x, y)`` inside the pad's (possibly rotated) rectangle — or, for a
    custom pad, on its copper?"""
    if pad.copper is not None:
        return pad.copper.distance(x, y) <= tol_mm
    cx, cy = pad.copper_at
    # Undo the pad's own board-frame rotation to test axis-aligned.
    dx, dy = _rotate_board(x - cx, y - cy, -pad.rot_deg)
    w, h = pad.size_mm
    return abs(dx) <= w / 2.0 + tol_mm and abs(dy) <= h / 2.0 + tol_mm


_PAD_TIE_RANK = {"none": 0, "thermal": 1, "solid": 2}


def _zone_tie(pad: _Pad, board: _Board) -> tuple[str | None, _Zone | None]:
    """Strongest same-net pour tie for ``pad``: ``("solid"|"thermal", zone)``.

    A ``(zone_connect N)`` on the pad, else on its footprint, wins over the
    zone's own mode — that is KiCad's own precedence, and it is how a single
    pad opts out of a solid plane tie without changing the pour.
    ``thru_hole_only``, from any of them, is thermal on a plated hole and solid
    on any other pad, whatever layers it lists (#1139, measured on KiCad 10
    fills).
    """
    best_mode: str | None = None
    best_zone: _Zone | None = None
    pad_copper = set(pad.copper_layers)
    tht = "*.Cu" in pad_copper
    for zone in board.zones:
        if pad.net_id is None or zone.net_id != pad.net_id:
            continue
        if not tht and not (pad_copper & set(zone.layers)):
            continue
        if not _point_in_polygon(zone.outline, *pad.copper_at):
            continue
        mode = zone.connect_mode if pad.zone_connect is None else pad.zone_connect
        if mode == "thru_hole_only":
            mode = "thermal" if pad.pad_type == "thru_hole" else "solid"
        if best_mode is None or _PAD_TIE_RANK[mode] > _PAD_TIE_RANK[best_mode]:
            best_mode, best_zone = mode, zone
    if best_mode in (None, "none"):
        return (None, None)
    return (best_mode, best_zone)


def _max_track_width(pad: _Pad, board: _Board) -> float:
    """Widest track landing on ``pad`` (0.0 when nothing is routed to it)."""
    widest = 0.0
    pad_copper = set(pad.copper_layers)
    tht = "*.Cu" in pad_copper
    for track in board.tracks:
        if pad.net_id is not None and track.net_id is not None \
                and track.net_id != pad.net_id:
            continue
        if not tht and track.layer not in pad_copper:
            continue
        if _point_in_pad(pad, *track.start) or _point_in_pad(pad, *track.end):
            widest = max(widest, track.width_mm)
    return widest


@dataclass(frozen=True)
class _PadThermal:
    """How much heat a pad's copper attachment will sink during reflow."""
    tie: str            # "plane_solid" | "plane_thermal" | "track" | "isolated"
    track_mm: float
    zone_net: str | None


def _pad_thermal(pad: _Pad, board: _Board) -> _PadThermal:
    mode, zone = _zone_tie(pad, board)
    width = _max_track_width(pad, board)
    net = board.net_names.get(zone.net_id) if zone is not None else None
    if mode == "solid":
        return _PadThermal("plane_solid", width, net)
    if mode == "thermal":
        return _PadThermal("plane_thermal", width, net)
    if width > 0:
        return _PadThermal("track", width, None)
    return _PadThermal("isolated", 0.0, None)


# --- package classification ------------------------------------------------
#
# The tombstone check is only meaningful on two-terminal chip passives, and
# only the small ones — a 1206 has enough termination mass and wetting force
# that the imbalance rarely lifts it. We classify from the pads' own geometry
# (land SPAN across the two pads) against the emitter's land-pattern table, so
# a library footprint that isn't one of ours still lands in a family.

_SPAN_TOLERANCE = 0.35      # ±35 % of the family's nominal span


def _family_spans() -> list[tuple[str, float]]:
    """``[(package, land span mm)]`` ascending, from the emitter's catalog."""
    from silkrein.core.authoring.passive_lands import PASSIVE_FAMILIES
    return [(name, pitch + pw) for name, (pw, _ph, pitch)
            in PASSIVE_FAMILIES.items()]


def classify_chip_package(pads: list[_Pad]) -> tuple[str | None, float]:
    """Nearest chip-passive family for a two-pad SMD footprint.

    Returns ``(package, span_mm)``; ``package`` is ``None`` when the span is
    not within :data:`_SPAN_TOLERANCE` of any family (a connector, a crystal,
    a two-pad LED land — not something the tombstone model describes).
    """
    if len(pads) != 2 or any(p.pad_type != "smd" for p in pads):
        return (None, 0.0)
    (ax, ay), (bx, by) = pads[0].copper_at, pads[1].copper_at
    centre_span = math.hypot(bx - ax, by - ay)
    span = centre_span + max(min(p.size_mm) for p in pads)
    best, best_err = None, None
    for name, nominal in _family_spans():
        err = abs(span - nominal) / nominal
        if err <= _SPAN_TOLERANCE and (best_err is None or err < best_err):
            best, best_err = name, err
    return (best, round(span, 4))


def _package_order() -> tuple[str, ...]:
    from silkrein.core.authoring.board_spec import _PASSIVE_SIZE_ORDER  # lazy: cycle-safe
    return _PASSIVE_SIZE_ORDER


def _at_or_below(package: str, limit: str) -> bool:
    order = _package_order()
    if package not in order or limit not in order:
        return False
    return order.index(package) >= order.index(limit)


# --- the checks ------------------------------------------------------------


def _check_mask_opening(fp: _Footprint, board: _Board) -> list[StencilFinding]:
    """ERROR: a pad under the solder mask cannot be soldered (#859).

    Only a component with a net on some pad is judged: a net tie is meant to stay
    covered, and a part with no net at all is hardware.
    """
    if fp.net_tie or not any(board.net_names.get(p.net_id or 0) for p in fp.pads):
        return []
    covered, total = solder_openings.covered_numbers(fp.pads, board.mask)
    if not covered:
        return []
    side = "B" if fp.layer.startswith("B.") else "F"
    return [StencilFinding(
        kind="pad_without_mask_opening", severity="error", ref=fp.ref, pads=tuple(covered),
        message=(
            f"{fp.ref}: {len(covered)} of {total} pads have no {side}.Mask opening "
            f"({', '.join(covered[:6])}{', …' if len(covered) > 6 else ''}). Solder mask "
            f"will cover them and they cannot be soldered. Add {side}.Mask to the pads' "
            "layers"),
        detail={"pads_covered": covered, "pad_count": total},
    )]


def _check_paste_presence(fp: _Footprint, board: _Board) -> list[StencilFinding]:
    """ERROR: an SMD pad with copper and no ``*.Paste`` opening over it (its own, an
    aperture pad's or a graphic's) cannot be stencilled.

    Blank-numbered pads are skipped for the same reason
    :func:`footprints.validate.find_mask_paste_issues` skips them — they are
    mechanical/fiducial lands, deliberately paste-free.
    """
    missing = solder_openings.pads_without_paste(
        fp.pads, board.mask, board.paste, side=fp.layer[:1])
    if not missing:
        return []
    return [StencilFinding(
        kind="paste_layer_missing", severity="error", ref=fp.ref,
        pads=tuple(missing),
        message=(
            f"{fp.ref}: {len(missing)} SMD pad(s) {missing} carry copper but "
            f"no *.Paste layer — the stencil has no aperture over them, so "
            f"the assembler cannot print solder on this footprint at all "
            f"(SMD pads emit as \"F.Cu\" \"F.Paste\" \"F.Mask\")"),
        detail={"pads_missing_paste": missing, "pad_count": len(fp.pads)},
    )]


def _check_aperture(pad: _Pad, profile: FabProfile) -> list[StencilFinding]:
    """Grade one pad's paste aperture: expansion band + IPC-7525B ratios."""
    out: list[StencilFinding] = []
    if pad.pad_type != "smd" or not pad.number or not pad.paste_layers:
        return out
    if pad.copper is not None:
        return _check_custom_aperture(pad, profile)
    w, h = pad.size_mm
    if w <= 0 or h <= 0:
        return out
    ap_w, ap_h = effective_aperture(pad, profile)
    ratio = pad.paste_margin_ratio or 0.0
    margin = pad.paste_margin_mm or 0.0
    t = profile.stencil_thickness_mm

    if ap_w <= 0 or ap_h <= 0:
        out.append(StencilFinding(
            kind="paste_aperture_closed", severity="error", ref=pad.ref,
            pads=(pad.number,),
            message=(
                f"{pad.ref}.{pad.number}: solder-paste margin {margin} mm / "
                f"ratio {ratio} closes the aperture entirely "
                f"({w}x{h} mm pad) — no paste would be printed on the joint"),
            detail={"pad_w_mm": w, "pad_h_mm": h, "margin_mm": margin,
                    "ratio": ratio},
        ))
        return out

    if margin > profile.max_paste_expansion_mm + 1e-9 or ratio > 1e-9:
        out.append(StencilFinding(
            kind="paste_expansion_positive", severity="warning", ref=pad.ref,
            pads=(pad.number,),
            message=(
                f"{pad.ref}.{pad.number}: POSITIVE solder-paste expansion "
                f"(margin {margin} mm, ratio {ratio}) prints paste past the "
                f"land onto mask/laminate — balling and bridging risk; "
                f"IPC-7525 practice is 1:1 down to "
                f"{profile.min_paste_reduction_ratio:+.0%}, never positive"),
            detail={"margin_mm": margin, "ratio": ratio,
                    "aperture_w_mm": round(ap_w, 4),
                    "aperture_h_mm": round(ap_h, 4)},
        ))
    elif ratio < profile.min_paste_reduction_ratio - 1e-9:
        out.append(StencilFinding(
            kind="paste_aperture_starved", severity="warning", ref=pad.ref,
            pads=(pad.number,),
            message=(
                f"{pad.ref}.{pad.number}: solder-paste ratio {ratio:+.0%} "
                f"reduces the aperture below the IPC-7525 band "
                f"(1:1 down to {profile.min_paste_reduction_ratio:+.0%}) — "
                f"a starved joint on a {w}x{h} mm land"),
            detail={"ratio": ratio, "aperture_w_mm": round(ap_w, 4),
                    "aperture_h_mm": round(ap_h, 4)},
        ))

    area_ratio = aperture_area_ratio(ap_w, ap_h, t)
    aspect = aperture_aspect_ratio(ap_w, ap_h, t)
    if area_ratio < profile.min_stencil_area_ratio - 1e-9:
        out.append(StencilFinding(
            kind="stencil_area_ratio_low", severity="warning", ref=pad.ref,
            pads=(pad.number,),
            message=(
                f"{pad.ref}.{pad.number}: aperture {ap_w:.3f}x{ap_h:.3f} mm on "
                f"a {t} mm foil has IPC-7525B area ratio {area_ratio:.2f} < "
                f"{profile.min_stencil_area_ratio} — paste will stick in the "
                f"aperture instead of releasing; thin the stencil to "
                f"<= {_foil_for_area_ratio(ap_w, ap_h, profile.min_stencil_area_ratio):.3f} mm "
                f"or step it down locally"),
            detail={"area_ratio": round(area_ratio, 3),
                    "min_area_ratio": profile.min_stencil_area_ratio,
                    "aperture_w_mm": round(ap_w, 4),
                    "aperture_h_mm": round(ap_h, 4),
                    "stencil_thickness_mm": t,
                    "max_foil_mm": round(_foil_for_area_ratio(
                        ap_w, ap_h, profile.min_stencil_area_ratio), 4)},
        ))
    if aspect < profile.min_stencil_aspect_ratio - 1e-9:
        out.append(StencilFinding(
            kind="stencil_aspect_ratio_low", severity="warning", ref=pad.ref,
            pads=(pad.number,),
            message=(
                f"{pad.ref}.{pad.number}: aperture narrow dimension "
                f"{min(ap_w, ap_h):.3f} mm on a {t} mm foil gives aspect ratio "
                f"{aspect:.2f} < {profile.min_stencil_aspect_ratio} "
                f"(IPC-7525B) — the paste brick will not release"),
            detail={"aspect_ratio": round(aspect, 3),
                    "min_aspect_ratio": profile.min_stencil_aspect_ratio,
                    "narrow_mm": round(min(ap_w, ap_h), 4),
                    "stencil_thickness_mm": t},
        ))
    return out


def _check_custom_aperture(pad: _Pad, profile: FabProfile) -> list[StencilFinding]:
    """:func:`_check_aperture` for a ``custom`` pad (#311): the area ratio is
    the opening's real area over its perimeter × foil, the aspect ratio its
    largest inscribed disc over the foil (:mod:`.stencil_custom`)."""
    ap = stencil_custom.custom_aperture(pad.copper, pad.paste_margin_mm,
                                        pad.paste_margin_ratio)
    name = f"{pad.ref}.{pad.number}"
    ratio = pad.paste_margin_ratio or 0.0
    margin = pad.paste_margin_mm or 0.0
    t = profile.stencil_thickness_mm
    detail = ap.detail()
    if ap.closed or ap.area_mm2 <= 0:
        return [StencilFinding(
            kind="paste_aperture_closed", severity="error", ref=pad.ref,
            pads=(pad.number,),
            message=(f"{name}: solder-paste margin {margin} mm / ratio {ratio} "
                     f"closes the {stencil_custom.describe(ap)} — no paste would be "
                     f"printed on the joint"),
            detail={**detail, "ratio": ratio})]
    out: list[StencilFinding] = []
    if margin > profile.max_paste_expansion_mm + 1e-9 or ratio > 1e-9:
        out.append(StencilFinding(
            kind="paste_expansion_positive", severity="warning", ref=pad.ref,
            pads=(pad.number,),
            message=(f"{name}: POSITIVE solder-paste expansion (margin {margin} mm, "
                     f"ratio {ratio}) prints paste past the land onto mask/laminate "
                     f"— balling and bridging risk ({stencil_custom.describe(ap)})"),
            detail={**detail, "ratio": ratio}))
    elif ratio < profile.min_paste_reduction_ratio - 1e-9:
        out.append(StencilFinding(
            kind="paste_aperture_starved", severity="warning", ref=pad.ref,
            pads=(pad.number,),
            message=(f"{name}: solder-paste ratio {ratio:+.0%} reduces the aperture "
                     f"below the IPC-7525 band (1:1 down to "
                     f"{profile.min_paste_reduction_ratio:+.0%}) on a custom land"),
            detail={**detail, "ratio": ratio}))
    area_ratio = ap.area_ratio(t)
    if area_ratio < profile.min_stencil_area_ratio - 1e-9:
        foil = ap.max_foil(profile.min_stencil_area_ratio)
        out.append(StencilFinding(
            kind="stencil_area_ratio_low", severity="warning", ref=pad.ref,
            pads=(pad.number,),
            message=(f"{name}: {stencil_custom.describe(ap)} on a {t} mm foil has "
                     f"IPC-7525B area ratio {area_ratio:.2f} < "
                     f"{profile.min_stencil_area_ratio} — paste will stick in the "
                     f"aperture instead of releasing; thin the stencil to "
                     f"<= {foil:.3f} mm or step it down locally"),
            detail={**detail, "area_ratio": round(area_ratio, 3),
                    "min_area_ratio": profile.min_stencil_area_ratio,
                    "stencil_thickness_mm": t, "max_foil_mm": round(foil, 4)}))
    aspect = ap.narrow_mm / t if t > 0 else 0.0
    if aspect < profile.min_stencil_aspect_ratio - 1e-9:
        out.append(StencilFinding(
            kind="stencil_aspect_ratio_low", severity="warning", ref=pad.ref,
            pads=(pad.number,),
            message=(f"{name}: the widest disc inside the custom aperture is "
                     f"{ap.narrow_mm:.3f} mm on a {t} mm foil — aspect ratio "
                     f"{aspect:.2f} < {profile.min_stencil_aspect_ratio} "
                     f"(IPC-7525B); the paste brick will not release"),
            detail={**detail, "aspect_ratio": round(aspect, 3),
                    "min_aspect_ratio": profile.min_stencil_aspect_ratio,
                    "stencil_thickness_mm": t}))
    return out


def _foil_for_area_ratio(w: float, h: float, target: float) -> float:
    """Thickest foil at which a ``w × h`` aperture still clears ``target``."""
    if w <= 0 or h <= 0 or target <= 0:
        return 0.0
    return (w * h) / (2.0 * (w + h) * target)


def _check_window_pane(pad: _Pad, profile: FabProfile) -> list[StencilFinding]:
    """Suggest a window-pane grid (with geometry) for a large exposed pad."""
    if pad.pad_type != "smd" or not pad.paste_layers:
        return []
    custom = (stencil_custom.custom_aperture(pad.copper, pad.paste_margin_mm,
                                             pad.paste_margin_ratio)
              if pad.copper is not None else None)
    if custom is not None:
        # #311: the real opening's area triggers it; the grid is laid over
        # its box and keeps only the segments that land on the copper
        ap_w, ap_h, area = custom.box_w_mm, custom.box_h_mm, custom.area_mm2
        centre = custom.box_centre
    else:
        ap_w, ap_h = effective_aperture(pad, profile)
        area = ap_w * ap_h
        centre = pad.copper_at
    if area < profile.window_pane_min_area_mm2 - 1e-9:
        return []
    segments = window_pane_segments(
        ap_w, ap_h,
        max_aperture_mm=profile.window_pane_max_aperture_mm,
        coverage=profile.window_pane_coverage,
        centre=centre, rot_deg=pad.rot_deg,
        thickness_mm=profile.stencil_thickness_mm)
    if custom is not None:
        segments = stencil_custom.keep_inside(segments, custom, pad.rot_deg, _rotate_board)
    if len(segments) <= 1:
        return []
    n_x = len({s["dx"] for s in segments})
    n_y = len({s["dy"] for s in segments})
    printed = sum(s["w"] * s["h"] for s in segments)
    return [StencilFinding(
        kind="window_pane_suggested", severity="warning", ref=pad.ref,
        pads=(pad.number,),
        message=(
            f"{pad.ref}.{pad.number}: exposed pad aperture {ap_w:.2f}x{ap_h:.2f} mm "
            f"({area:.2f} mm2) exceeds the {profile.window_pane_min_area_mm2} mm2 "
            f"window-pane threshold — a single aperture this size deposits far "
            f"more paste than the joint needs (part float, tilt, voiding). "
            f"Window-pane it into {n_x}x{n_y} = {len(segments)} apertures of "
            f"{segments[0]['w']:.3f}x{segments[0]['h']:.3f} mm for "
            f"{printed / area:.0%} coverage (IPC-7525B 50-80 %)"),
        detail={
            "aperture_w_mm": round(ap_w, 4), "aperture_h_mm": round(ap_h, 4),
            "aperture_area_mm2": round(area, 4),
            "threshold_mm2": profile.window_pane_min_area_mm2,
            "grid": [n_x, n_y],
            "target_coverage": profile.window_pane_coverage,
            "achieved_coverage": round(printed / area, 4),
            "printed_area_mm2": round(printed, 4),
            "segments": segments,
        },
    )]


def _tombstone_message(fp: _Footprint, package: str, heavy: _Pad, light: _Pad,
                       heavy_t: _PadThermal, light_t: _PadThermal,
                       profile: FabProfile) -> str:
    net = heavy_t.zone_net or "a plane"
    return (
        f"{fp.ref} ({package}): pad {heavy.number} is tied SOLID into the "
        f"{net} pour while pad {light.number} sits on a "
        f"{light_t.track_mm:.2f} mm trace (< {profile.tombstone_thin_copper_mm} mm) "
        f"— the plane end lags in reflow, the trace end wets first, and the "
        f"part is pulled upright (tombstone). Fix: give the pour thermal-relief "
        f"ties (pour_thermal=True / KiCad connect_pads thermal), "
        f"set (zone_connect 1) on pad {heavy.number}, or widen pad "
        f"{light.number}'s trace to match")


def _aperture_area(pad: _Pad, profile: FabProfile) -> float:
    """The paste opening's area: a custom pad's real one (#311)."""
    if pad.copper is not None:
        return stencil_custom.custom_aperture(
            pad.copper, pad.paste_margin_mm, pad.paste_margin_ratio).area_mm2
    w, h = effective_aperture(pad, profile)
    return w * h


def _check_tombstoning(fp: _Footprint, board: _Board,
                       profile: FabProfile) -> list[StencilFinding]:
    """Thermal + paste asymmetry across a small chip passive's two lands."""
    smd = [p for p in fp.pads if p.pad_type == "smd" and p.number]
    package, span = classify_chip_package(smd)
    if package is None or not _at_or_below(package, profile.tombstone_max_package):
        return []
    a, b = smd
    ta, tb = _pad_thermal(a, board), _pad_thermal(b, board)
    out: list[StencilFinding] = []

    pairs = ((a, ta, b, tb), (b, tb, a, ta))
    for heavy, heavy_t, light, light_t in pairs:
        if heavy_t.tie != "plane_solid" or light_t.tie != "track":
            continue
        if light_t.track_mm >= profile.tombstone_thin_copper_mm - 1e-9:
            continue
        out.append(StencilFinding(
            kind="tombstone_thermal_imbalance", severity="warning", ref=fp.ref,
            pads=(heavy.number, light.number),
            message=_tombstone_message(fp, package, heavy, light,
                                       heavy_t, light_t, profile),
            detail={
                "package": package, "land_span_mm": span,
                "heavy_pad": heavy.number, "heavy_tie": heavy_t.tie,
                "heavy_zone_net": heavy_t.zone_net,
                "light_pad": light.number, "light_tie": light_t.tie,
                "light_track_mm": round(light_t.track_mm, 4),
                "thin_copper_threshold_mm": profile.tombstone_thin_copper_mm,
            },
        ))
        break

    area_a, area_b = _aperture_area(a, profile), _aperture_area(b, profile)
    if min(area_a, area_b) > 0:
        skew = abs(area_a - area_b) / max(area_a, area_b)
        if skew > profile.tombstone_max_paste_skew + 1e-9:
            out.append(StencilFinding(
                kind="tombstone_paste_asymmetry", severity="warning", ref=fp.ref,
                pads=(a.number, b.number),
                message=(
                    f"{fp.ref} ({package}): paste apertures differ by "
                    f"{skew:.0%} (pad {a.number} {area_a:.4f} mm2 vs pad "
                    f"{b.number} {area_b:.4f} mm2, limit "
                    f"{profile.tombstone_max_paste_skew:.0%}) — unequal solder "
                    f"volume wets one end first and tombstones the part"),
                detail={"package": package, "skew": round(skew, 4),
                        "limit": profile.tombstone_max_paste_skew,
                        "pad_a": a.number, "area_a_mm2": round(area_a, 5),
                        "pad_b": b.number, "area_b_mm2": round(area_b, 5)},
            ))
    return out


def review_stencil_paste(pcb_path: Path | str, *,
                         profile: FabProfile | None = None) -> dict:
    """Full stencil / paste / tombstoning review of a written ``.kicad_pcb``.

    Returns ``{ok, profile, pcb, footprints, smd_pads, counts, findings}``.
    ``findings`` is the FULL list (repo rule: young subsystems return counts
    AND lists, not summaries); ``counts`` is ``{kind: n}`` plus
    ``errors``/``warnings`` totals. ``ok`` is ``True`` when no finding has
    severity ``"error"``.
    """
    from silkrein.core.authoring.board_spec import get_fab_profile  # lazy: cycle-safe
    prof = profile if profile is not None else get_fab_profile(None)
    board = _parse_board(pcb_path)

    findings: list[StencilFinding] = []
    if board.nets_unreadable:
        # SR-1905 — "pads present, zero nets resolved" is an ERROR, not a clean
        # review. The net-independent aperture checks below still run.
        findings.append(StencilFinding(
            kind="board_nets_unreadable", severity="error", ref="", pads=(),
            message=f"{pcb_path}: {board.nets_unreadable}"))
    smd_pads = 0
    skipped: list[str] = []
    for fp in board.footprints:
        if fp.unplaced:
            skipped.append(fp.ref)
            continue
        findings.extend(_check_mask_opening(fp, board))
        findings.extend(_check_paste_presence(fp, board))
        findings.extend(_check_tombstoning(fp, board, prof))
        for pad in fp.pads:
            if pad.pad_type == "smd" and pad.number:
                smd_pads += 1
            findings.extend(_check_aperture(pad, prof))
            findings.extend(_check_window_pane(pad, prof))

    counts: dict[str, int] = {}
    for f in findings:
        counts[f.kind] = counts.get(f.kind, 0) + 1
    counts["errors"] = sum(1 for f in findings if f.severity == "error")
    counts["warnings"] = sum(1 for f in findings if f.severity == "warning")
    return {
        "ok": counts["errors"] == 0,
        "profile": prof.key,
        "pcb": str(pcb_path),
        "footprints": len(board.footprints),
        "smd_pads": smd_pads,
        "skipped_unplaced": skipped,
        "nets_unreadable": board.nets_unreadable,
        "counts": counts,
        "findings": [f.to_dict() for f in findings],
    }
