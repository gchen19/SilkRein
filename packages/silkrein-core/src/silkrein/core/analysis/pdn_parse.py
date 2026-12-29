"""``.kicad_pcb`` parsing: tracks, vias, pads, zones, keepouts, netless copper graphics.

Split out of :mod:`pdn` (SR-1666); re-exported there.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .. import sexpr
from ..pad_copper import PadCopper, copper_box, file_pad_copper, is_custom_pad
from ..pad_rect import (
    PadRect,
    file_pad_rect,
    pad_rect_delta,
    pad_shape_offset,
    parse_at,
    trapezoid_bound,
)
from .pdn_constants import (
    _DEFAULT_BOARD_THICKNESS_MM,
)
from .pdn_graphics import GRAPHIC_KINDS, outline_points, shape_outlines

# --- .kicad_pcb parsing helpers -------------------------------------------


@dataclass
class _Track:
    start: tuple[float, float]   # mm
    end: tuple[float, float]     # mm
    width_mm: float
    layer: str
    net_id: int
    # #265: a track ARC's mid point; ``None`` on a straight segment. ``start`` /
    # ``end`` stay the arc's ends, so a reader that takes them as a segment has the
    # chord: good enough for a DC resistance, too far from the copper for a
    # clearance, which reads :meth:`path`.
    mid: tuple[float, float] | None = None

    def path(self, max_err_mm: float = 0.002) -> list[tuple[float, float]]:
        """The centreline as points: the two ends of a segment, an arc as chords
        within ``max_err_mm`` of it."""
        if self.mid is None:
            return [self.start, self.end]
        from ..copper_raster import arc_points
        return arc_points(self.start, self.mid, self.end, max_err_mm)


@dataclass
class _Via:
    at: tuple[float, float]      # mm
    layers: list[str]
    net_id: int
    size_mm: float = 0.0         # annular pad diameter; 0 if the board omits it
    drill_mm: float = 0.0        # hole diameter; 0 if the board omits it
    # #1048: as for a pad, below
    drops_unused_lands: bool = False
    keeps_end_lands: bool = False


@dataclass
class _Pad:
    ref: str
    number: str
    world_at: tuple[float, float]  # mm, with footprint rotation applied
    layers: list[str]              # for SMD pads → single layer; THT → all copper
    # Optional extras (issue SR-91 pad-anchored ports). ``net_id`` is only
    # resolved when the caller hands _parse_pads the net table; ``size_mm`` is
    # the pad's (w, h) BEFORE footprint rotation — (0, 0) when the file omits
    # it. Defaults keep every existing _parse_pads(doc) call site unchanged.
    net_id: Optional[int] = None
    size_mm: tuple[float, float] = (0.0, 0.0)
    rot_deg: float = 0.0           # the file's pad angle (absolute in KiCad
                                   # saves: footprint rot already folded in)
    # SR-3503: the pad's drill ``(offset dx dy)`` — how far its SHAPE sits off
    # ``world_at`` (which stays the pad's position: the hole, the node a net
    # lands on), in the pad's own frame. :func:`pad_rect_of` applies it.
    shape_offset_mm: tuple[float, float] = (0.0, 0.0)
    # SR-3531: a ``trapezoid`` pad's ``(rect_delta dx dy)`` — one pair of its
    # sides is that much longer than ``size_mm`` says. :func:`pad_rect_of`
    # returns the rectangle that holds it; ``size_mm`` stays the file's.
    rect_delta_mm: tuple[float, float] = (0.0, 0.0)
    kind: str = ""                 # the file's pad type: smd | thru_hole |
                                   # np_thru_hole | connect ("" = not read)
    # #310: a ``custom`` pad's copper — anchor ∪ primitives, board mm
    # (:class:`~silkrein.core.pad_copper.PadCopper`); ``None`` for any other
    # shape. Its ``(size …)`` is only the anchor, often a few µm, so for such a
    # pad ``size_mm`` / ``shape_offset_mm`` are NOT the file's: they are the
    # smallest rectangle at ``rot_deg`` that holds the copper (its centre's
    # offset from ``world_at`` and its size, always together), so
    # :func:`pad_rect_of` and every box reader see the land. A box holds a comb
    # pad's notches too: a reader that can take the shape reads ``copper``.
    copper: PadCopper | None = None
    # #271: what the PDN solve needs to model how a pad meets a pour and how
    # its barrel joins the layers. All are "not stated" by default.
    shape: str = ""                # circle | rect | roundrect | oval | ...
    corner_ratio: float = 0.0      # a roundrect's ``(roundrect_rratio …)``
    drill_mm: tuple[float, float] = (0.0, 0.0)  # (w, h); equal = round hole
    zone_connect: int | None = None  # KiCad ``(zone_connect N)``, pad's own or
                                   # its footprint's: 0 none, 1 thermal,
                                   # 2 solid, 3 thermal on through-hole only
    thermal_gap_mm: float | None = None           # override of the zone's
    thermal_bridge_width_mm: float | None = None  # override of the zone's
    # #659: ``(remove_unused_layers yes)`` — no land on a layer where nothing of its net
    # meets the pad; ``(keep_end_layers yes)`` spares the outer two.
    drops_unused_lands: bool = False
    keeps_end_lands: bool = False
    # #659: a roundrect's ``(chamfer_ratio …)`` and the corners ``(chamfer …)`` names.
    chamfer: tuple[float, tuple[str, ...]] = (0.0, ())
    # #659: a pad stack's lands off the front layer: ``(layer, {field: value})`` with the
    # fields of this class that differ there; ``Inner`` stands for every inner layer.
    stack: tuple[tuple[str, dict], ...] = ()
    # #833: which footprint of the file the pad is on (its index). Two footprints may
    # share a reference; -1 = not read.
    part: int = -1


def copper_layers_on(names, modelled) -> tuple[str, ...]:
    """The layers of ``modelled`` a file's layer names stand for (#659): ``*.Cu`` is
    every copper layer, ``F&B.Cu`` the two outer ones."""
    out: list[str] = []
    for name in (str(n).strip('"') for n in names):
        out += {"*.Cu": list(modelled), "F&B.Cu": ["F.Cu", "B.Cu"]}.get(name, [name])
    return tuple(ly for ly in modelled if ly in out)


def pad_rect_of(pad) -> PadRect:
    """A parsed pad's ``(size w h)`` rectangle as it lies on the board (SR-3460).

    ``size_mm`` alone is the pad at 0°: every box built from it without
    ``rot_deg`` has width and height exchanged on a quarter-turned pad. Takes
    any pad-shaped object (``world_at``, ``size_mm``, optional ``rot_deg`` —
    this module's :class:`_Pad`, ``analysis.stencil``'s, a test double); a pad
    with no size is a zero-size rectangle at its centre.

    The rectangle is centred on the pad's SHAPE: a pad carrying a
    ``shape_offset_mm`` (its drill ``(offset …)``, SR-3503) has its copper that
    far from ``world_at``, turned by the pad's angle. A trapezoid (a pad
    carrying a ``rect_delta_mm``, SR-3531) reads as the smallest rectangle at its
    angle that holds it — ``(size w h)`` alone leaves ``delta / 2`` of copper
    outside at each corner of the wide side."""
    w, h = getattr(pad, "size_mm", None) or (0.0, 0.0)
    delta = getattr(pad, "rect_delta_mm", None) or (0.0, 0.0)
    if delta[0] or delta[1]:
        w, h = trapezoid_bound((w, h), delta)
    x, y = pad.world_at
    rot_deg = float(getattr(pad, "rot_deg", 0.0) or 0.0)
    off = getattr(pad, "shape_offset_mm", None) or (0.0, 0.0)
    if off[0] or off[1]:
        return file_pad_rect((float(x), float(y), 0.0), (0.0, 0.0, rot_deg),
                             (float(w), float(h)), (float(off[0]), float(off[1])))
    return PadRect(float(x), float(y), float(w), float(h), rot_deg)


@dataclass
class _Zone:
    """A copper pour. ``outline`` is the user-drawn zone boundary polygon
    (``(polygon (pts …))``) in world mm; ``layers`` is every copper layer the
    pour fills. The PDN analyzers mesh :func:`zone_copper_polygons` — the
    fills when present, this outline only as a fallback (#238).
    ``clearance_mm`` is the zone's own copper clearance (``(connect_pads
    (clearance …))`` — where KiCad stores the zone-properties "Clearance");
    0.0 when the board omits it. The openEMS exporter uses it to size honest
    via anti-pads; note the *effective* KiCad clearance is
    ``max(zone, netclass, item-local)`` and the netclass/local parts aren't in
    this parse.

    ``fills`` is what the filler actually produced: ``{layer: [polygon, …]}``
    (issue SR-712). It is **per layer** — a multi-layer zone fills each layer
    separately — and a **list**, because islands are the normal case, not an
    edge case (measured: 12 islands on solar_charger's In2.Cu plane, 15 on the
    router-comparison fixture). Empty when the board carries no
    ``filled_polygon`` — 5 of the 26 zone-bearing boards in-tree — in which
    case consumers fall back to ``outline`` and inherit its upper-bound
    caveat. Prefer :func:`zone_copper_polygons` over touching either field."""
    net_id: int
    layers: list[str]
    outline: list[tuple[float, float]]
    clearance_mm: float = 0.0
    fills: dict[str, list[list[tuple[float, float]]]] = field(default_factory=dict)
    # #271: how the zone joins its pads: "thermal" (KiCad's default), "solid",
    # "none" or "thru_hole_only" (thermal on plated holes, solid on SMD), and
    # the relief's gap and spoke width. KiCad's defaults when unstated.
    connect_mode: str = "thermal"
    thermal_gap_mm: float = 0.5
    thermal_bridge_width_mm: float = 0.5
    # #659: where zones overlap, the one of higher ``(priority N)`` is filled.
    priority: int = 0
    # #688: ``(attr (teardrop …))`` — a fillet at a pad or via, not a pour.
    teardrop: bool = False
    # #1049: the fill's ``(radius …)``: how far its corners are cut or rounded.
    smoothing_mm: float = 0.0


@dataclass
class _KeepoutArea:
    """A rule area that bars copper (issue SR-662).

    KiCad writes these as a ``(zone …)`` with a ``(keepout …)`` block and no
    net. They are how a PCB antenna gets the ground clearance it needs to
    radiate at all, and they are *not* reconstructible from the pour outline:
    the outline still spans the whole board, and only the ``filled_polygon``
    (or the rule area) records that the copper stops short.

    ``outline`` is the rule area's polygon in world mm; ``layers`` every copper
    layer it applies to. The three flags mirror the file's
    ``(copperpour|tracks|vias not_allowed)`` tokens."""
    layers: list[str]
    outline: list[tuple[float, float]]
    name: str = ""
    blocks_copperpour: bool = False
    blocks_tracks: bool = False
    blocks_vias: bool = False


@dataclass
class _GraphicPoly:
    """Copper drawn as *graphics* rather than as a track/pad/pour (issue SR-651).

    ``fp_poly`` / ``fp_line`` inside a footprint, or a board-level ``gr_poly``,
    on a copper layer. The file format gives these **no net** — and that is not
    an omission to repair by inference: an inverted-F antenna's radiator is
    deliberately one continuous piece of copper from the feed pad to the
    shorting pad, so attributing it by pad overlap would report the antenna as
    a feed-to-ground short. ``net_id`` stays ``None``; consumers draw it as its
    own metal region.

    ``outline`` is world mm with the enclosing footprint's ``(at fx fy frot)``
    already applied. ``source`` is the s-expression tag it came from and
    ``owner`` the footprint reference (``None`` for board-level graphics) — both
    carried so a caller can say *which* copper it is looking at.
    """
    layers: list[str]
    outline: list[tuple[float, float]]
    source: str = "fp_poly"
    owner: str | None = None
    net_id: int | None = None
    #: Stroke width (mm) for an unfilled outline / a ``*_line``; 0.0 for a
    #: ``(fill yes)`` polygon, which is solid copper inside ``outline``.
    width_mm: float = 0.0


def _num(v) -> float:
    if isinstance(v, (int, float)):
        return float(v)
    return float(str(v))


def _extract_net_id(node: list, name_to_id: dict[str, int]) -> Optional[int]:
    """Read a ``(net …)`` child and normalize to an integer net id.

    KiCad's native PCB save writes ``(net 1)`` (integer id). Freerouting's
    SES writeback uses ``(net "STAGE1")`` (string name). We accept either.
    """
    net_ref = sexpr.first(node, "net")
    if net_ref is None or len(net_ref) < 2:
        return None
    val = net_ref[1]
    if isinstance(val, (int, float)):
        return int(val)
    name = str(val)
    return name_to_id.get(name)


# Every item that can carry a ``(net …)`` child. ``zone`` is here because a pour
# on a net no pad or track names would otherwise be dropped on a name-only board.
_NET_BEARING_TAGS = ("segment", "arc", "via", "pad", "zone")


def _declared_nets(doc: list) -> dict[int, str]:
    """``id → name`` exactly as the board WRITES it: the top-level
    ``(net N "name")`` table (and any pad carrying the same ``(net N "name")``
    pair). Empty on a board KiCad 10 saved — that is what tells a writer which
    dialect to emit new copper in (:func:`_net_ref_tokens`)."""
    declared: dict[int, str] = {}
    for net in sexpr.find_all(doc, "net"):
        if len(net) == 3 and isinstance(net[1], (int, float)):
            declared[int(_num(net[1]))] = str(net[2])
    return declared


def _net_tables(doc: list) -> tuple[dict[int, str], dict[str, int]]:
    """``(id → name, name → id)`` for a board in EITHER net dialect (SR-1885).

    * Our emitter and KiCad ≤ 9 write a top-level ``(net N "name")`` table and
      refer to it by id — ``(net N)`` / ``(net N "name")``.
    * **KiCad 10's own save** (and Freerouting's SES writeback) writes **no
      table**: every pad, track, via and zone carries ``(net "name")`` only.

    The table is read as written, so a board that has one keeps its ids
    exactly. Any name a net-bearing item uses that the table does not know is
    then interned to a fresh synthetic id (``max + 1``, in document order), so
    :func:`_extract_net_id` resolves it instead of returning a silent ``None``.
    An empty name is "no net" and is never interned.

    The fresh ids start above every number the board uses, declared or not
    (#1062): a bare ``(net 17)`` with no such declared net is a net of its own
    with no name here, never the net that was given the id 17.
    """
    net_names = _declared_nets(doc)
    name_to_id: dict[str, int] = {name: nid for nid, name in net_names.items()}
    used = [nref[1] for tag in _NET_BEARING_TAGS for node in sexpr.find_all(doc, tag)
            if (nref := sexpr.first(node, "net")) is not None and len(nref) > 1]
    numbers = [int(net) for net in used if isinstance(net, (int, float))]
    next_id = max([0, *net_names, *numbers]) + 1
    for net in used:
        if isinstance(net, (int, float)):
            continue
        name = str(net)
        if name and name not in name_to_id:
            net_names[next_id] = name
            name_to_id[name] = next_id
            next_id += 1
    return net_names, name_to_id


class NetsNotReadable(ValueError):
    """A board has pads, and not one of them resolves to a named net (SR-1905).

    Every reader that maps copper to nets answers "nothing" for such a board —
    no probe points, no pad centres, no pours — and "nothing" reads as a clean
    result. It is the same failure as SR-1885's ``BoardNotReadable`` one layer
    down: raise, so the caller reports an unreadable board instead of an empty
    success.
    """


def _net_name_of(node: list, id_to_name: dict[int, str]) -> str:
    """The NAME on ``node``'s ``(net …)`` child in either dialect — ``(net N)``,
    ``(net N "name")`` or ``(net "name")``. ``""`` when there is none."""
    nref = sexpr.first(node, "net")
    if nref is None or len(nref) < 2:
        return ""
    val = nref[1]
    if isinstance(val, (int, float)):
        if len(nref) >= 3:
            return str(nref[2])
        return id_to_name.get(int(val), "")
    return str(val)


def _require_named_pad_nets(n_pads: int, n_named: int, who: str) -> None:
    """Raise :class:`NetsNotReadable` for "pads present, zero nets resolved"."""
    if n_pads and not n_named:
        msg = (f"{who}: {n_pads} pads but none resolves to a named net — the "
               "board's nets could not be read, so an empty answer would be "
               "meaningless")
        raise NetsNotReadable(msg)


def _loads_board_text(text: str) -> list:
    """Parse board TEXT for the net helpers above. Wrapped in one outer list so
    a caller holding a fragment (several top-level forms — the shape the
    text-surgery writers are unit-tested on) parses the same as a whole
    ``(kicad_pcb …)``; every helper here searches recursively."""
    return sexpr.loads("(_ " + text + "\n)")


_quote_net = sexpr.quote        # the shared KiCad string writer (SR-3518)


def _net_ref_tokens(doc: list) -> dict[str, str]:
    """``name → payload`` to write inside ``(net …)`` for NEW copper on that
    net, in the dialect the board already uses (SR-1905).

    A net the board declares by id gets the id (``"3"``); a net it only ever
    names gets the quoted name (``'"GND"'``). Writing a bare ``(net 57)`` onto
    a KiCad-10-saved board is not an error KiCad reports: with no table, the id
    is read against KiCad's own internal numbering, so the copper loads on **no
    net** — or, for a small id, on an unrelated one (measured, KiCad 10.0.0).
    A net the board does not carry at all is absent from the map.
    """
    id_to_name, _ = _net_tables(doc)
    declared = _declared_nets(doc)
    tokens: dict[str, str] = {}
    for nid, name in id_to_name.items():
        if name:
            tokens[name] = str(nid) if declared.get(nid) == name else _quote_net(name)
    return tokens


def _rotate(dx: float, dy: float, rot_deg: float) -> tuple[float, float]:
    r = math.radians(rot_deg or 0.0)
    c, s = math.cos(r), math.sin(r)
    return (dx * c - dy * s, dx * s + dy * c)


def _parse_at(node: list) -> tuple[float, float, float]:
    """``(at X Y [ROT])`` → (x, y, rot_deg)."""
    at = sexpr.first(node, "at")
    if at is None or len(at) < 3:
        return (0.0, 0.0, 0.0)
    rot = _num(at[3]) if len(at) >= 4 else 0.0
    return (_num(at[1]), _num(at[2]), rot)


def _track_layer(node: list) -> str:
    """The copper layer of a ``segment`` / ``arc``. A track that opens the
    solder mask over itself (KiCad 9+) is written ``(layers "B.Cu" "B.Mask")``
    instead of ``(layer "B.Cu")`` (SR-3150); it used to read as ``F.Cu``."""
    layer = sexpr.value_of(node, "layer")
    if layer is not None:
        return str(layer)
    spec = sexpr.first(node, "layers") or []
    return next((str(x) for x in spec[1:] if str(x).endswith(".Cu")), "F.Cu")


def _arc_mid(node: list) -> tuple[float, float] | None:
    mid = sexpr.first(node, "mid")
    return (_num(mid[1]), _num(mid[2])) if mid is not None and len(mid) >= 3 else None


def _parse_pcb(pcb_path: Path | str) -> dict:
    """Extract the minimum we need for PDN analysis from ``.kicad_pcb``.

    Returns dict with:
      * ``net_names``: ``{net_id: name}``
      * ``tracks``: list[_Track]
      * ``vias``: list[_Via]
      * ``pads``: ``{(ref, pad_number): _Pad}``
      * ``copper_layers``: sorted list of enabled copper layer names
    """
    doc = sexpr.load(pcb_path)
    net_names, name_to_id = _net_tables(doc)

    # Layer declarations are direct children of the top-level `layers` block.
    # Each entry is ``(N "Name" type [alias])`` — e.g. ``(0 "F.Cu" power)``,
    # ``(5 "F.SilkS" user "F.Silkscreen")``. Copper layers use signal / power /
    # mixed as their type keyword; everything else (user, jumper) is non-copper.
    layers_block = sexpr.first(doc, "layers") or []
    copper_layers: list[str] = []
    for layer in layers_block[1:]:
        if not isinstance(layer, list) or len(layer) < 3:
            continue
        layer_type = sexpr._sym(layer[2])
        if layer_type in ("signal", "power", "mixed"):
            copper_layers.append(str(layer[1]))

    tracks: list[_Track] = []
    for seg in sexpr.find_all(doc, "segment"):
        start = sexpr.first(seg, "start")
        end = sexpr.first(seg, "end")
        if not (start and end):
            continue
        net_id = _extract_net_id(seg, name_to_id)
        if net_id is None:
            continue
        tracks.append(_Track(
            start=(_num(start[1]), _num(start[2])),
            end=(_num(end[1]), _num(end[2])),
            width_mm=_num(sexpr.value_of(seg, "width", 0.2)),
            layer=_track_layer(seg),
            net_id=net_id,
        ))

    # Arcs — ``start`` / ``end`` make a chord-length track: real arc length differs
    # by a small percent, inside the noise of a DC-only analysis. ``mid`` keeps the
    # bulge for the readers that measure a distance (#265, ``_Track.path``).
    for arc in sexpr.find_all(doc, "arc"):
        start = sexpr.first(arc, "start")
        end = sexpr.first(arc, "end")
        if not (start and end):
            continue
        net_id = _extract_net_id(arc, name_to_id)
        if net_id is None:
            continue
        tracks.append(_Track(
            start=(_num(start[1]), _num(start[2])),
            end=(_num(end[1]), _num(end[2])),
            width_mm=_num(sexpr.value_of(arc, "width", 0.2)),
            layer=_track_layer(arc),
            net_id=net_id,
            mid=_arc_mid(arc),
        ))

    vias: list[_Via] = []
    for via in sexpr.find_all(doc, "via"):
        at = sexpr.first(via, "at")
        layer_spec = sexpr.first(via, "layers")
        if not (at and layer_spec):
            continue
        net_id = _extract_net_id(via, name_to_id)
        if net_id is None:
            continue
        layer_names = [str(x) for x in layer_spec[1:]]
        # Through vias are declared as "F.Cu" "B.Cu" — expand to every copper
        # layer between them so an inner plane sees the via too.
        if len(layer_names) == 2 and layer_names == ["F.Cu", "B.Cu"]:
            layer_names = list(copper_layers)
        size_spec = sexpr.first(via, "size")
        drill_spec = sexpr.first(via, "drill")
        vias.append(_Via(
            at=(_num(at[1]), _num(at[2])),
            layers=layer_names,
            net_id=net_id,
            size_mm=_num(size_spec[1]) if size_spec and len(size_spec) > 1 else 0.0,
            drill_mm=_num(drill_spec[1]) if drill_spec and len(drill_spec) > 1 else 0.0,
            **_unused_lands(via),
        ))

    all_pads = list(_iter_pads(doc, name_to_id))
    # A repeated pad number keeps its LAST aperture, as :func:`_parse_pads`.
    pads = {(p.ref, p.number): p for p in all_pads}
    zones = _parse_zones(doc, name_to_id, copper_layers)
    graphic_polys = _parse_graphic_polys(doc, copper_layers)
    keepouts = keepouts_with_rules(_parse_keepouts(doc, copper_layers), pcb_path)

    # Overall board thickness — the via barrel length for a through via. Read
    # from (general (thickness …)); fall back to the common 1.6 mm 4-layer stack.
    general = sexpr.first(doc, "general")
    thick = sexpr.first(general, "thickness") if general else None
    board_thickness_mm = (_num(thick[1]) if thick and len(thick) > 1
                          else _DEFAULT_BOARD_THICKNESS_MM)

    return {
        "net_names": net_names,
        "tracks": tracks,
        "vias": vias,
        "pads": pads,
        # #271 — additive: every aperture, repeated pad numbers included.
        "all_pads": all_pads,
        "zones": zones,
        # Issue SR-651 — additive. Netless copper graphics; every existing
        # consumer (PDN, impedance, route grading) ignores this key, so their
        # results are unchanged. Only the openEMS exporter draws it.
        "graphic_polys": graphic_polys,
        # Issue SR-662 — additive, same contract as graphic_polys above.
        "keepouts": keepouts,
        "copper_layers": copper_layers,
        "board_thickness_mm": board_thickness_mm,
    }


def _barred(ko: list, token: str) -> bool:
    """True when a ``(keepout …)`` block bars *token* outright."""
    node = sexpr.first(ko, token)
    return (node is not None and len(node) > 1
            and sexpr._sym(node[1]) == "not_allowed")


def _parse_keepouts(doc: list, copper_layers: list[str]) -> list[_KeepoutArea]:
    """Rule areas that bar copper (issue SR-662).

    A keepout is a ``(zone …)`` carrying a ``(keepout …)`` block; it has no net,
    so :func:`_parse_zones` yields it with an unresolvable net and every
    consumer drops it. Read separately here, keeping only areas that touch a
    copper layer.
    """
    out: list[_KeepoutArea] = []
    for z in sexpr.find_all(doc, "zone"):
        ko = sexpr.first(z, "keepout")
        if ko is None:
            continue
        layers: list[str] = []
        single, multi = sexpr.first(z, "layer"), sexpr.first(z, "layers")
        raw = ([str(x).strip('"') for x in multi[1:]] if multi is not None
               else [str(single[1]).strip('"')]
               if single is not None and len(single) >= 2 else [])
        for ly in raw:
            if ly == "*.Cu":
                layers.extend(copper_layers)
            elif ly in copper_layers:
                layers.append(ly)
        if not layers:
            continue
        polygon = sexpr.first(z, "polygon")
        pts = sexpr.first(polygon, "pts") if polygon is not None else None
        if pts is None:
            continue
        outline = [(_num(p[1]), _num(p[2])) for p in pts[1:]
                   if isinstance(p, list) and sexpr.tag_of(p) == "xy"
                   and len(p) >= 3]
        if len(outline) < 3:
            continue

        name_node = sexpr.first(z, "name")
        out.append(_KeepoutArea(
            layers=layers, outline=outline,
            name=(str(name_node[1]).strip('"')
                  if name_node is not None and len(name_node) > 1 else ""),
            blocks_copperpour=_barred(ko, "copperpour"),
            blocks_tracks=_barred(ko, "tracks"),
            blocks_vias=_barred(ko, "vias"),
        ))
    return out


def keepouts_with_rules(areas: list[_KeepoutArea], pcb_path: Path | str) -> list[_KeepoutArea]:
    """``areas`` of ``pcb_path``, those that let some nets in (``allow_nets``) marked as
    barring what the ``.kicad_dru`` bars to every other net: the zone's own flags are
    open there (:mod:`silkrein.core.keepout_zone_flags`)."""
    from ..keepout_zone_flags import bars_by_rule
    barred = bars_by_rule(pcb_path) if areas else {}
    for area in areas:
        flags = barred.get(area.name, ())
        area.blocks_tracks |= "tracks" in flags
        area.blocks_vias |= "vias" in flags
    return areas


def _parse_graphic_polys(doc: list, copper_layers: list[str],
                         *, layers: tuple[str, ...] | None = None,
                         ) -> list[_GraphicPoly]:
    """Copper-layer graphics: ``fp_poly`` / ``fp_line`` in footprints and
    board-level ``gr_poly`` / ``gr_line`` (issue SR-651), and the arcs, circles
    and rectangles beside them as chords (:mod:`.pdn_graphics`).

    ``layers`` overrides the copper-only filter with an explicit layer list —
    used by the SR-583 slice C antenna rules to read a footprint's **own
    recommended keepout**, which vendors ship on ``Dwgs.User``. It is a
    parameter rather than a second parser on purpose: the footprint rotation
    below is the part that is easy to get wrong (see the pad-rotation gotcha in
    CLAUDE.md), and a divergent copy of it would drift.

    This is how library antenna footprints ship their radiator — KiCad's
    ``RF_Antenna:Texas_SWRA117D_2.4GHz_Left`` is one 53-point ``fp_poly`` on
    ``F.Cu`` plus two small pads — so a model built only from tracks/pads/pours
    contains no antenna at all.

    Footprint-local points are rotated by the enclosing ``(at fx fy frot)``
    using the same clockwise convention as :func:`_parse_pads` (KiCad's board
    frame is y-down, so a footprint angle rotates its children *clockwise*).
    The same on both sides: a back-side footprint's graphics are stored already
    mirrored — the flip is in the file — so nothing is negated here. This
    used to mirror them a second time (SR-3506): a back-side antenna's radiator
    read 5 mm from where ``kicad-cli pcb export gerbers`` plots it.

    Non-copper layers (silk, fab, courtyard, user) are skipped, so the usual
    footprint decoration costs nothing.
    """
    out: list[_GraphicPoly] = []

    wanted = tuple(layers) if layers is not None else tuple(copper_layers)

    def _layers_of(node: list) -> list[str]:
        got: list[str] = []
        single = sexpr.first(node, "layer")
        multi = sexpr.first(node, "layers")
        raw = ([str(x).strip('"') for x in multi[1:]] if multi is not None
               else [str(single[1]).strip('"')]
               if single is not None and len(single) >= 2 else [])
        for ly in raw:
            if ly == "*.Cu" and layers is None:
                got.extend(copper_layers)
            elif ly in wanted:
                got.append(ly)
        return got

    def _width_of(node: list) -> float:
        stroke = sexpr.first(node, "stroke")
        if stroke is not None:
            w = sexpr.first(stroke, "width")
            if w is not None and len(w) > 1:
                return _num(w[1])
        w = sexpr.first(node, "width")
        return _num(w[1]) if w is not None and len(w) > 1 else 0.0

    def _collect(container: list, tags: tuple[str, ...], *,
                 owner: str | None, fx: float, fy: float, frot: float) -> None:
        for node in container:
            if not isinstance(node, list) or sexpr.tag_of(node) not in tags:
                continue
            layers = _layers_of(node)
            if not layers:
                continue
            for local in shape_outlines(node):
                if len(local) < 2:
                    continue
                world: list[tuple[float, float]] = []
                for px, py in local:
                    wx, wy = _rotate(px, py, -frot)
                    world.append((fx + wx, fy + wy))
                out.append(_GraphicPoly(
                    layers=layers, outline=world,
                    source=str(sexpr.tag_of(node)), owner=owner,
                    width_mm=_width_of(node),
                ))

    for fp in sexpr.find_all(doc, "footprint"):
        fx, fy, frot = _parse_at(fp)
        _collect(fp, tuple(f"fp_{k}" for k in GRAPHIC_KINDS), owner=_footprint_ref(fp),
                 fx=fx, fy=fy, frot=frot)

    _collect(doc, tuple(f"gr_{k}" for k in GRAPHIC_KINDS), owner=None,
             fx=0.0, fy=0.0, frot=0.0)
    return out


def _parse_zones(
    doc: list, name_to_id: dict[str, int], copper_layers: list[str],
) -> list[_Zone]:
    """Extract copper pours: net id, filled copper layers, outline, and fills.

    A zone declares its layer(s) two ways — ``(layer "F.Cu")`` (single) or
    ``(layers "In1.Cu" "In2.Cu")`` (multi). We read whichever is present and
    keep only copper layers. The outline is the first ``(polygon (pts …))``;
    zones without one (rare — a keepout, or a rule area) are skipped.

    Issue SR-712: every ``(filled_polygon (layer L) (pts …))`` is collected into
    ``_Zone.fills[L]`` as well. The outline is what someone drew; the filled
    polygon is what the copper *is* — on solar_charger the planes fill to
    63-76 % of their outline area, so an outline-based coverage number
    overstates the real return path by a third. A zone can have several fills
    per layer (islands), and a board can have none at all (never filled, or
    fill disabled), which is why this is additive: ``outline`` stays exactly
    as it was and every existing consumer is unchanged until it opts in.
    """
    zones: list[_Zone] = []
    for z in sexpr.find_all(doc, "zone"):
        # A rule area is not a pour (issue SR-662). It reaches here with net 0,
        # and consumers that ask "is this point inside a FOREIGN pour?" —
        # the track carve, via anti-pads, the crop stitch ring — would answer
        # yes and carve clearance against copper that does not exist.
        if sexpr.first(z, "keepout") is not None:
            continue
        net_id = _extract_net_id(z, name_to_id)
        if net_id is None:
            continue
        layers: list[str] = []
        single = sexpr.first(z, "layer")
        multi = sexpr.first(z, "layers")
        if multi is not None:
            layers = [str(x).strip('"') for x in multi[1:]]
        elif single is not None and len(single) >= 2:
            layers = [str(single[1]).strip('"')]
        # Expand "*.Cu" / keep only real copper layers.
        expanded: list[str] = []
        for ly in layers:
            if ly == "*.Cu":
                expanded.extend(copper_layers)
            elif ly in copper_layers:
                expanded.append(ly)
        if not expanded:
            continue
        polygon = sexpr.first(z, "polygon")
        if polygon is None:
            continue
        pts = sexpr.first(polygon, "pts")
        if pts is None:
            continue
        outline = outline_points(pts)
        if len(outline) < 3:
            continue
        # Zone clearance lives inside (connect_pads (clearance X)) — that's
        # where KiCad stores the zone-properties "Clearance" value.
        clearance_mm = 0.0
        connect_pads = sexpr.first(z, "connect_pads")
        if connect_pads is not None:
            clr = sexpr.first(connect_pads, "clearance")
            if clr is not None and len(clr) > 1:
                clearance_mm = _num(clr[1])
        # What the filler produced (SR-712). Keyed by the fill's own (layer …);
        # a fill naming a layer this zone does not claim is ignored rather
        # than trusted — the zone's layer list is the authority on where it
        # is allowed to be copper.
        fills: dict[str, list[list[tuple[float, float]]]] = {}
        for fp in sexpr.find_all(z, "filled_polygon"):
            fl = sexpr.first(fp, "layer")
            layer = str(fl[1]).strip('"') if fl is not None and len(fl) > 1 else None
            if layer is None and len(expanded) == 1:
                layer = expanded[0]           # single-layer zone: unambiguous
            if layer not in expanded:
                continue
            fpts = sexpr.first(fp, "pts")
            if fpts is None:
                continue
            poly = outline_points(fpts)
            if len(poly) >= 3:
                fills.setdefault(layer, []).append(poly)
        zones.append(_Zone(net_id=net_id, layers=expanded, outline=outline,
                           clearance_mm=clearance_mm, fills=fills,
                           teardrop=bool(sexpr.find_all(sexpr.first(z, "attr"), "teardrop")),
                           **_zone_thermal(z, connect_pads)))
    return zones


_CONNECT_MODES = {"yes": "solid", "no": "none", "thru_hole_only": "thru_hole_only"}


def _zone_thermal(zone: list, connect_pads: list | None) -> dict:
    """A zone's pad-connection settings (#271): ``(connect_pads [yes | no |
    thru_hole_only] …)`` — no keyword is thermal relief — and the ``(fill …)``
    block's ``thermal_gap`` / ``thermal_bridge_width`` / ``radius``."""
    out: dict = {}
    if connect_pads is not None and len(connect_pads) > 1:
        word = str(sexpr._sym(connect_pads[1]) or "")
        if word in _CONNECT_MODES:
            out["connect_mode"] = _CONNECT_MODES[word]
    out["priority"] = int(_num(sexpr.value_of(zone, "priority", 0)))
    fill = sexpr.first(zone, "fill")
    if fill is not None:
        for key, name in (("thermal_gap", "thermal_gap_mm"), ("radius", "smoothing_mm"),
                          ("thermal_bridge_width", "thermal_bridge_width_mm")):
            val = sexpr.value_of(fill, key)
            if val is not None:
                out[name] = _num(val)
    return out


def zone_copper_polygons(
    zone: _Zone, layer: str,
) -> tuple[list[list[tuple[float, float]]], str]:
    """The polygons that are actually copper for ``zone`` on ``layer``.

    Returns ``(polygons, source)`` where ``source`` is ``"fill"`` when the
    board carried ``filled_polygon`` geometry for this layer and ``"outline"``
    when it did not. **Read the source** — an outline-sourced answer is an
    upper bound (it spans thermal reliefs, clearance carve-outs, rule areas and
    unfilled islands as if they were solid copper), a fill-sourced one is
    exact. Issue SR-712.

    Returns ``([], "fill")`` for a layer the zone claims but the filler left
    empty — an entirely voided plane layer is a real answer, not a missing one,
    and must not silently fall back to the outline.
    """
    if zone.fills:
        return list(zone.fills.get(layer, [])), "fill"
    return ([list(zone.outline)] if len(zone.outline) >= 3 else []), "outline"


def _parse_pads(doc: list,
                name_to_id: Optional[dict[str, int]] = None,
                ) -> dict[tuple[str, str], _Pad]:
    """Extract ``(ref, pad_number) → _Pad`` with world coordinates + layers.

    Pad-local ``(at px py [rot])`` is rotated by the enclosing footprint's
    own ``(at fx fy frot)`` to produce world coordinates (see CLAUDE.md — the
    emitter deliberately leaves pad-local coords unrotated for this reason).

    Pass ``name_to_id`` (net name → id) to also resolve each pad's ``net_id``
    (needed by SR-91 pad-anchored ports); without it ``net_id`` stays ``None``.
    """
    # A pad number with several apertures (the SOT-223 tab is a second pad
    # "2") keeps the LAST one here; :func:`_parse_pad_apertures` keeps them all.
    return {(p.ref, p.number): p for p in _iter_pads(doc, name_to_id)}


def _parse_pad_apertures(doc: list) -> dict[tuple[str, str], list[_Pad]]:
    """``(ref, pad_number) → every aperture of that pad``, in file order (SR-2826).

    :func:`_parse_pads` keeps one aperture per number, the last in the file, so
    a measure that should not depend on file order (the nearest copper of a pin
    whose tab or exposed pad shares its number) reads this instead."""
    out: dict[tuple[str, str], list[_Pad]] = {}
    for p in _iter_pads(doc, None):
        out.setdefault((p.ref, p.number), []).append(p)
    return out


def _iter_pads(doc: list, name_to_id: dict[str, int] | None):
    """Every pad of every footprint as a world-frame :class:`_Pad`."""
    for part, fp in enumerate(sexpr.find_all(doc, "footprint")):
        fx, fy, frot = _parse_at(fp)
        ref = _footprint_ref(fp)
        if ref is None:
            continue
        for pad in fp:
            if not isinstance(pad, list) or sexpr.tag_of(pad) != "pad":
                continue
            if len(pad) < 2:
                continue
            pad_num = str(pad[1])
            pad_type = sexpr._sym(pad[2]) if len(pad) >= 3 else None
            px, py, prot = _parse_at(pad)
            # KiCad's board frame is y-DOWN, so a footprint ``(at … frot)`` rotates
            # its pads CLOCKWISE — i.e. world offset = R(-frot)·(px,py), not the
            # CCW ``R(frot)``. (Verified pad-for-pad against pcbnew GetPosition on a
            # rotated 0805; the CCW form mirrored each pad's y, which only surfaced
            # once the orientation lever started rotating companions.)
            wx, wy = _rotate(px, py, -frot)
            world = (fx + wx, fy + wy)
            layer_spec = sexpr.first(pad, "layers")
            layers: list[str] = []
            if layer_spec is not None:
                for layer in layer_spec[1:]:
                    s = str(layer).strip('"')
                    if s == "*.Cu":
                        # THT / plated hole — all copper layers.
                        layers.append("*.Cu")
                    elif s.endswith(".Cu"):
                        layers.append(s)
            size_spec = sexpr.first(pad, "size")
            size = ((_num(size_spec[1]), _num(size_spec[2]))
                    if size_spec is not None and len(size_spec) >= 3
                    else (0.0, 0.0))
            net_id = (_extract_net_id(pad, name_to_id)
                      if name_to_id is not None else None)
            offset, copper = pad_shape_offset(pad), None
            if is_custom_pad(pad):
                size, offset, copper = _custom_pad_box(
                    (fx, fy, frot), pad, world, prot, size, offset)
            yield _Pad(
                ref=ref, number=pad_num, world_at=world, layers=layers,
                net_id=net_id, size_mm=size, rot_deg=prot,
                shape_offset_mm=offset,
                rect_delta_mm=pad_rect_delta(pad),
                kind=pad_type or "", copper=copper, part=part,
                stack=_pad_stack((fx, fy, frot), pad, world, prot),
                **_pad_connection(fp, pad),
            )


def _pad_connection(fp: list, pad: list) -> dict:
    """The :class:`_Pad` fields about shape, hole and pour connection (#271).
    A footprint's own ``(zone_connect N)`` covers the pads that state none."""
    out: dict = {"shape": (str(sexpr._sym(pad[3]) or pad[3]) if len(pad) > 3 else ""),
                 **_pad_corners(pad)}
    drill = sexpr.first(pad, "drill")
    dims = [_num(v) for v in (drill or [])[1:] if isinstance(v, (int, float))]
    if dims:
        out["drill_mm"] = (dims[0], dims[1] if len(dims) > 1 else dims[0])
    connect = next((c for c in (*pad, *fp) if isinstance(c, list)
                    and sexpr.tag_of(c) == "zone_connect" and len(c) > 1), None)
    if connect is not None:
        out["zone_connect"] = int(_num(connect[1]))
    out |= _unused_lands(pad)
    for key in ("thermal_gap", "thermal_bridge_width"):
        val = sexpr.value_of(pad, key)
        if val is not None:
            out[f"{key}_mm"] = _num(val)
    return out


def _unused_lands(node: list) -> dict:
    """Whether a pad or a via loses its land on the layers where nothing meets it."""
    out: dict = {}
    for key, name in (("remove_unused_layers", "drops_unused_lands"),
                      ("keep_end_layers", "keeps_end_lands")):
        said = sexpr.first(node, key)         # KiCad 7 wrote the bare token
        if said is not None:
            out[name] = len(said) == 1 or str(sexpr._sym(said[1]) or said[1]) == "yes"
    return out


def _pad_corners(node: list) -> dict:
    """The corner fields of a pad, or of one layer of its stack."""
    out: dict = {}
    ratio = sexpr.value_of(node, "roundrect_rratio")
    if ratio is not None:
        out["corner_ratio"] = _num(ratio)
    cut, names = sexpr.value_of(node, "chamfer_ratio"), sexpr.first(node, "chamfer")
    if cut is not None and names is not None:
        out["chamfer"] = (_num(cut), tuple(str(sexpr._sym(n) or n) for n in names[1:]))
    return out


def _pad_stack(fp_at, pad: list, world, prot) -> tuple:
    """``(padstack … (layer NAME (shape …) (size w h) …))`` as :attr:`_Pad.stack`."""
    rows = []
    for node in sexpr.first(pad, "padstack") or ():
        if not isinstance(node, list) or sexpr.tag_of(node) != "layer" or len(node) < 2:
            continue
        shape, size, off, delta = (sexpr.first(node, k)
                                   for k in ("shape", "size", "offset", "rect_delta"))
        own = _pad_corners(node)
        if delta is not None and len(delta) > 2:
            own["rect_delta_mm"] = (_num(delta[1]), _num(delta[2]))
        if shape is not None:
            own["shape"] = str(sexpr._sym(shape[1]) or shape[1])
        if size is not None and len(size) > 2:
            own["size_mm"] = (_num(size[1]), _num(size[2]))
        own["shape_offset_mm"] = (_num(off[1]), _num(off[2])) if off is not None else (0.0, 0.0)
        if own.get("shape") == "custom" and "size_mm" in own:
            # the layer's anchor and primitives, read as those of a pad at the same place
            # (a pad has its offset in the drill node, and so the reader looks for it there)
            alone = [*pad[:3], "custom", sexpr.first(pad, "at") or ["at", 0, 0], *node[2:],
                     [*sexpr.loads("(drill 0)"), *([off] if off is not None else [])]]
            own["size_mm"], own["shape_offset_mm"], own["copper"] = _custom_pad_box(
                fp_at, alone, world, prot, own["size_mm"], own["shape_offset_mm"])
        rows.append((str(node[1]).strip('"'), own))
    return tuple(rows)


def _custom_pad_box(fp_at, pad, world, prot, size, offset):
    """``(size_mm, shape_offset_mm, copper)`` of a ``custom`` pad (#310): the
    copper read by :mod:`silkrein.core.pad_copper` and the box at the pad's
    angle that holds it — size and centre from the SAME box, the centre given
    as its offset from ``world`` in the pad's frame (what :func:`pad_rect_of`
    turns back)."""
    rect = file_pad_rect(fp_at, (*parse_at(pad)[:2], prot), size, offset)
    copper = file_pad_copper(fp_at, pad, rect)
    box = copper_box(copper)
    off = PadRect(world[0], world[1], 0.0, 0.0, prot).to_local(box.cx, box.cy)
    return (box.w, box.h), off, copper


def _footprint_ref(fp: list) -> Optional[str]:
    """A footprint's reference: a property since KiCad 8, an ``fp_text`` before (#1062)."""
    for tag, field_name in (("property", "Reference"), ("fp_text", "reference")):
        for node in sexpr.find_all(fp, tag):
            if len(node) >= 3 and str(sexpr._sym(node[1]) or node[1]) == field_name:
                return str(sexpr._sym(node[2]) or node[2])
    return None
