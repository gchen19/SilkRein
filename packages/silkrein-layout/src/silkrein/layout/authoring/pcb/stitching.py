"""Via stitching, wide-net vias and switcher keepout zones.

Moved verbatim out of :mod:`kicad_mcp.authoring.pcb_writer` (SR-604); the
original module re-exports every name defined here.
"""
from __future__ import annotations

import math
import re

from silkrein.core.authoring.pcb.spec_model import CircuitSpec
from silkrein.parts.authoring.pcb.footprint_catalog import FOOTPRINT_CATALOG

from .board_shape import edge_keep
from .emit_geom import _effective_pose
from .pad_apertures import lead_apertures
from .pad_hole_room import HoleRoomLedger
from .sexpr_emit import _deterministic_uuid
from .stitch_exclusions import board_feature_discs, hole_room_mm, part_hole_discs
from .zones import (
    _emit_keepout_zone,
    _inset_rect,
    _net_pad_world_positions,
    _pour_nets,
)

# --- Phase 16 B′.3: via stitching -------------------------------------------

# Standard stitch-via geometry when the board carries no design rules.
_STITCH_VIA_SIZE_MM = 0.6
_STITCH_VIA_DRILL_MM = 0.3


def _emit_via(
    net_id: int, x: float, y: float, *,
    size_mm: float = _STITCH_VIA_SIZE_MM,
    drill_mm: float = _STITCH_VIA_DRILL_MM,
    layer_pair: tuple[str, str] = ("F.Cu", "B.Cu"),
) -> str:
    """One through ``(via …)`` at ``(x, y)`` on ``net_id`` spanning ``layer_pair``
    (default the full F.Cu↔B.Cu stack, so it ties every copper layer between)."""
    x, y = round(x, 4), round(y, 4)
    uuid = _deterministic_uuid(f"via/{net_id}/{x}/{y}/{layer_pair[0]}/{layer_pair[1]}")
    return (
        f"\t(via\n"
        f"\t\t(at {x:.4f} {y:.4f})\n"
        f"\t\t(size {size_mm:g})\n"
        f"\t\t(drill {drill_mm:g})\n"
        f'\t\t(layers "{layer_pair[0]}" "{layer_pair[1]}")\n'
        f"\t\t(net {net_id})\n"
        f'\t\t(uuid "{uuid}")\n'
        f"\t)"
    )


_ZONE_NET_RE = re.compile(r"\t\(zone\n\t\t\(net (\d+)\)\n")
_ZONE_LAYER_RE = re.compile(r'\(layer "([^"]+)"\)')
_ZONE_XY_RE = re.compile(r"\(xy (-?[\d.]+) (-?[\d.]+)\)")
_ZONE_PRIORITY_RE = re.compile(r"\(priority (\d+)\)")
_ZONE_UUID_RE = re.compile(r'\(uuid "([^"]+)"\)')


def _net_pour_outlines(
    emitted: list[str], net_id: int,
) -> dict[str, list[list[tuple[float, float]]]]:
    """``{layer: [outline, …]}`` of the copper-pour zones on ``net_id`` among the
    ``emitted`` board items (SR-1796) — read back from the ``(zone …)`` blocks
    :func:`zones._emit_zone` wrote, so it is what the board *carries*, not what a
    recipe asked for (a pour whose layer isn't on this stack is simply absent).
    Keep-out rule areas are net 0 and never match."""
    out: dict[str, list[list[tuple[float, float]]]] = {}
    for item in emitted:
        m = _ZONE_NET_RE.match(item)
        if m is None or int(m.group(1)) != net_id:
            continue
        layer = _ZONE_LAYER_RE.search(item)
        poly = item.find("(polygon")
        if layer is None or poly < 0:
            continue
        pts = [(float(x), float(y)) for x, y in
               _ZONE_XY_RE.findall(item, poly, _block_end(item, poly))]
        if len(pts) >= 3:
            out.setdefault(layer.group(1), []).append(pts)
    return out


def _fill_rank(item: str) -> tuple[int, str]:
    """Which of two zones with one outline KiCad fills: the higher priority, then the
    higher uuid (measured with KiCad 10 on 12 pairs of ground planes, two layers each)."""
    priority, uuid = _ZONE_PRIORITY_RE.search(item), _ZONE_UUID_RE.search(item)
    return int(priority.group(1)) if priority else 0, uuid.group(1) if uuid else ""


def _filled_ground_pours(
    emitted: list[str], ids: dict[str, int],
) -> tuple[dict[str, dict], dict[str, dict[str, str]]]:
    """``(pours, lost)`` of the ground nets ``ids`` (#1337). ``pours[net]`` is
    :func:`_net_pour_outlines` without the zones that stay empty because another
    ground's zone with the same outline on that layer is filled first;
    ``lost[net]`` is ``{layer: the net that is filled there}``."""
    zones = [(net, _fill_rank(item), layer, pts)
             for net, nid in ids.items() for item in emitted
             for layer, outlines in _net_pour_outlines([item], nid).items()
             for pts in outlines]
    first: dict[tuple, tuple] = {}
    for net, rank, layer, pts in zones:
        key = (layer, tuple(pts))
        first[key] = max(first.get(key, (rank, net)), (rank, net))
    pours: dict[str, dict] = {net: {} for net in ids}
    lost: dict[str, dict[str, str]] = {net: {} for net in ids}
    for net, _rank, layer, pts in zones:
        filled = first[layer, tuple(pts)][1]
        if filled == net:
            pours[net].setdefault(layer, []).append(pts)
        else:
            lost[net][layer] = filled
    return pours, lost


def _outline_area(pts: list[tuple[float, float]]) -> float:
    return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1)
                   in zip(pts, pts[1:] + pts[:1], strict=True))) / 2.0


def _net_to_stitch(
    grounds: list[str], name_to_id: dict[str, int], emitted: list[str] | None,
    report: dict,
) -> tuple[str, dict | None]:
    """``(net, its pour outlines)``: the ground to stitch is the one that has the pour
    (#1337). One poured on two layers comes before one that is not, since a via joins
    two fills; then the larger poured area counts, then the order of ``grounds``."""
    if emitted is None:
        return grounds[0], None
    pours, lost = _filled_ground_pours(emitted, {n: name_to_id[n] for n in grounds})
    net = max(grounds, key=lambda n: (
        len(pours[n]) >= 2,
        sum(_outline_area(o) for outlines in pours[n].values() for o in outlines)))
    if lost[net]:
        report["filled_by_another_ground"] = lost[net]
    return net, pours[net]


def _block_end(text: str, start: int) -> int:
    """Index just past the S-expression that opens at ``text[start]`` (``len``
    when it never closes). SR-2608: the pour outline is the zone's OWN
    ``(polygon …)`` — reading every ``(xy …)`` to the end of the item took in
    whatever followed it (a footprint's ``*.Fab`` ``fp_poly`` once a caller
    handed in a chunk that ran past the zone), and grew the island."""
    depth = 0
    in_str = False
    i = start
    while i < len(text):
        c = text[i]
        if in_str:
            if c == "\\":
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(text)


def _point_in_outline(px: float, py: float,
                      outline: list[tuple[float, float]]) -> bool:
    """Even-odd point-in-polygon; a point on the boundary counts as outside
    (copper that only grazes a via centre is not a join)."""
    inside = False
    j = len(outline) - 1
    for i in range(len(outline)):
        xi, yi = outline[i]
        xj, yj = outline[j]
        if (yi > py) != (yj > py) and px < (xj - xi) * (py - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _joins_two_pours(pour_outlines: dict | None, px: float, py: float) -> bool:
    """Whether a through via at ``(px, py)`` lands inside the net's pour on at
    least two copper layers (SR-1796). ``None`` = no pours to consult ⇒ keep."""
    if pour_outlines is None:
        return True
    hit = sum(1 for outlines in pour_outlines.values()
              if any(_point_in_outline(px, py, o) for o in outlines))
    return hit >= 2


def _stitch_report(net: str | None, pour_outlines: dict | None,
                   candidates: int, kept: int) -> dict:
    """What the stitch grid did (SR-1796): the net, the layers its pour is on, the
    courtyard-clear grid points considered, the vias laid, the ones not laid —
    and, when any were dropped, the reason in words."""
    pour_layers = sorted(pour_outlines or ())
    dropped = candidates - kept
    report: dict = {"net": net, "pour_layers": pour_layers,
                    "candidates": candidates, "vias": kept,
                    "skipped_not_joining_two_pours": dropped}
    if dropped:
        if not pour_layers:
            where = f"{net} is not poured on any copper layer of this board"
        elif len(pour_layers) == 1:
            where = (f"{net} is poured on only one copper layer "
                     f"({pour_layers[0]})")
        else:
            where = (f"the {net} pours on {', '.join(pour_layers)} do not "
                     f"overlap at those grid points")
        report["reason"] = (
            f"{where}: a stitch via there would join one fill to nothing "
            f"(via_dangling after refill), so {dropped} of {candidates} "
            f"grid vias were not emitted")
    return report


def _check_stitch_style(style: str, report: dict) -> None:
    """Refuse an unknown ``stitch_style`` (SR-1902) and note a non-default one in
    ``report`` — the default ``"grid"`` leaves the report exactly as it was."""
    from .stitch_placement import STITCH_STYLES
    if style not in STITCH_STYLES:
        msg = f"stitch_style {style!r} is not one of {', '.join(STITCH_STYLES)}"
        raise ValueError(msg)
    if style != "grid":
        report["style"] = style


def _targeted_stitch_vias(circuit, net, gid, pour_outlines, report, *, rect,
                          pitch_mm, via_size_mm, via_drill_mm, keepout_mm,
                          via_pitch_mm, grid_clear, drilled, keepouts,
                          priority_refs, on_board, room) -> list[str]:
    """The ``"targeted"`` branch of :func:`_generate_stitch_vias` (SR-1902): pick
    the points (:func:`.stitch_placement.targeted_stitch_points`), fill
    ``report`` and emit the vias. A pad via sits inside its own part's
    courtyard, so it is vetted against the drills and the via keep-outs alone
    (``barred``) plus real pad copper — not against ``grid_clear``'s courtyards."""
    from .stitch_placement import targeted_stitch_points
    via_reach = via_size_mm / 2.0 + keepout_mm
    ko_rects = [(ko.rect_mm[0] - via_reach, ko.rect_mm[1] - via_reach,
                 ko.rect_mm[2] + via_reach, ko.rect_mm[3] + via_reach)
                for ko in (keepouts or ()) if ko.vias == "not_allowed"]

    def _barred(px: float, py: float) -> bool:
        return (not on_board(px, py)
                or any((px - hx) ** 2 + (py - hy) ** 2 < r * r for (hx, hy, r) in drilled)
                or any(bx0 <= px <= bx1 and by0 <= py <= by1
                       for (bx0, by0, bx1, by1) in ko_rects))

    points, placed = targeted_stitch_points(
        circuit, net, rect=rect, pitch_mm=pitch_mm, via_size_mm=via_size_mm,
        pad_clearance_mm=keepout_mm,
        via_pitch_mm=via_pitch_mm or via_size_mm + keepout_mm,
        grid_clear=grid_clear, barred=_barred,
        joins=lambda px, py: _joins_two_pours(pour_outlines, px, py),
        priority_refs=priority_refs, has_room=room.takes)
    report.update(_stitch_report(net, pour_outlines,
                                 placed.pop("candidates"), len(points)), **placed)
    room.report(report)
    return [_emit_via(gid, px, py, size_mm=via_size_mm, drill_mm=via_drill_mm)
            for px, py in points]


def _generate_stitch_vias(
    circuit: CircuitSpec,
    name_to_id: dict[str, int],
    edge_rect: tuple[float, float, float, float],
    *,
    pitch_mm: float,
    clearance_mm: float,
    keepout_mm: float,
    via_size_mm: float,
    via_drill_mm: float,
    keepouts: "list | None" = None,
    mounting_holes: "list | None" = None,
    emitted: list[str] | None = None,
    report_out: dict | None = None,
    style: str = "grid",
    priority_refs: list | None = None,
    via_pitch_mm: float | None = None,
    board=None,
    fiducials: list | None = None,
) -> list[str]:
    """A ground stitch-via grid (Phase 16 B′.3, plane-to-plane flavour).

    ``style`` (SR-1902) is ``"grid"`` (the default — the uniform grid described
    below, byte-identical to before) or ``"targeted"``: vias beside each
    capacitor / IC ground pad (``priority_refs`` — the recipe's hot-loop caps —
    first), then along the pour perimeter, then a sparse fill grid; see
    :mod:`.stitch_placement`. Both styles obey the two-pour rule and the same
    edge / drill / keep-out exclusions, and the report then also carries
    ``style`` and (targeted) ``by_category`` / ``pad_targets`` /
    ``pad_targets_unplaced``. ``via_pitch_mm`` is the closest two targeted vias
    may sit (``None`` ⇒ the via diameter plus ``keepout_mm``).

    ``emitted`` (SR-1796) is the board's items emitted so far — the pours included.
    Of several ground nets the one that has the pour is stitched (#1337,
    :func:`_net_to_stitch`). Its pour outlines are read back from it per layer
    (:func:`_net_pour_outlines`), so the grid follows the pours the board
    actually carries rather than the ones that were requested. A stitch
    via does work only where it joins **two** same-net fills, so a grid point is
    kept only when it lies inside that net's pour on at least two copper layers;
    one that would land in a single fill (or none) is dead copper — a drill hit
    DRC reports as ``via_dangling`` after refill — and is not emitted. The
    measured case: a recipe whose GND plane stack is ``In1.Cu`` + ``B.Cu`` built
    on a 2-layer board keeps only the ``B.Cu`` pour, and the whole 40-via grid
    dangled. ``None`` keeps the unfiltered grid (a direct caller with no pours
    to consult). ``report_out``, when given, is filled with what was done:
    ``net``, ``pour_layers``, ``candidates``, ``vias``,
    ``skipped_not_joining_two_pours`` and, when anything was dropped, ``reason``;
    ``refused_for_hole_room`` (#904) lists the points given up beside a pad's hole or
    a mounting hole, each with the rule, its distance and the one there;
    ``filled_by_another_ground`` (#1337) names the layers where the net's zone stays
    empty because another ground's identical zone is filled.

    Drops a regular grid of GND through-vias at ``pitch_mm`` across the board,
    skipping any point whose via pad (``via_size_mm`` + ``keepout_mm``) would
    touch a part courtyard — so a stitch never lands on a pad. The vias tie every
    GND copper layer into one node; the PDN mesh
    (:func:`analysis.pdn.analyze_pdn`) grades the density directly (more/closer
    stitches → lower modeled plane resistance). Empty when there is no ground net
    or the board is too small.

    The grid is inset ``clearance_mm + via radius`` from the edge so the via
    *copper* (not its centre) keeps ``clearance_mm`` of board-edge clearance — a
    bare ``clearance_mm`` inset lands the via pad ``via_size_mm/2`` past it and
    trips ``copper_edge_clearance`` on a tight board (the grid centring used to
    hide this when the board happened to leave a margin).

    ``mounting_holes`` (SR-495) are ``board.mounting_holes`` — mechanical holes
    that are emitted straight onto the board rather than as parts, so they have
    no courtyard for the loop above to see. Without them a stitch drops right
    into a standoff hole and DRC reports ``hole_clearance`` (actual 0.0000 mm)
    plus ``hole_to_hole``. Drilled features on the *parts* (through-hole pads)
    are excluded on the same radius test, so "no stitch inside a hole" holds for
    every drill on the board, not just the mechanical ones.

    ``board`` (#705, #825) is the ``BoardSpec``: on one that is not a plain rectangle a
    via also keeps the edge inset from the outline as drawn and from every cutout.

    ``fiducials`` (#803) are the sites this board gets, declared and auto-placed: a via
    keeps out of each one's mask opening and the clear ring round it.
    """
    from .footprint_geom import (  # lazy: avoids import cycle
        courtyard_rect_world,
        pad_world_positions,
    )
    report = report_out if report_out is not None else {}
    _check_stitch_style(style, report)
    gnd_nets = [n for n in _pour_nets(circuit)[0] if n in name_to_id]
    if not gnd_nets:
        report.update(_stitch_report(None, None, 0, 0),
                      reason="no ground net on this board")
        return []
    net, pour_outlines = _net_to_stitch(gnd_nets, name_to_id, emitted, report)
    gid = name_to_id[net]
    pts = _inset_rect(edge_rect, clearance_mm + via_size_mm / 2.0)
    if pts is None:
        report.update(_stitch_report(net, pour_outlines, 0, 0),
                      reason="board too small for a stitch grid")
        return []
    x0, y0 = pts[0]
    x1, y1 = pts[2]
    # Part courtyards (inflated by the via half-pad + keepout) to avoid pads.
    via_reach = via_size_mm / 2.0 + keepout_mm
    blocked: list[tuple[float, float, float, float]] = []
    # Drilled features, as (centre_x, centre_y, exclusion_radius) circles: a via
    # centre inside one would put the two drills on top of each other.
    drilled: list[tuple[float, float, float]] = []
    for p in circuit.parts:
        bx, by, brot = _effective_pose(p)
        cx0, cy0, cx1, cy1 = courtyard_rect_world(p, at=(bx, by), rot_deg=brot)
        blocked.append((cx0 - via_reach, cy0 - via_reach,
                        cx1 + via_reach, cy1 + via_reach))
        pad_meta = (FOOTPRINT_CATALOG.get(p.footprint) or {}).get("pad_meta") or {}
        if not pad_meta:
            continue
        centres = pad_world_positions(p, at=(bx, by), rot_deg=brot)
        for num, meta in pad_meta.items():
            drill = meta.get("drill_mm")
            centre = centres.get(num)
            if drill and centre:
                drilled.append((centre[0], centre[1], (drill + via_size_mm) / 2.0
                                + hole_room_mm(board, keepout_mm)))
    # A plated hole's annular pad is copper the via must also clear, and its
    # keep-out bars vias. A fiducial is no drill, but the test is the same: a disc no
    # via centre may be in, in either style.
    drilled += board_feature_discs(mounting_holes, fiducials, board,
                                   via_r=via_size_mm / 2.0, clearance_mm=keepout_mm)
    drilled += part_hole_discs(circuit.parts, board, via_r=via_size_mm / 2.0,
                               clearance_mm=keepout_mm)
    # SR-496: a declared keep-out that bars vias must also bar STITCHING vias —
    # otherwise the generator drops a grid straight through the antenna it was
    # told to keep clear, and DRC reports items_not_allowed against the rule
    # area we just emitted.
    for ko in (keepouts or ()):
        if ko.vias != "not_allowed":
            continue
        kx0, ky0, kx1, ky1 = ko.rect_mm
        blocked.append((kx0 - via_reach, ky0 - via_reach,
                        kx1 + via_reach, ky1 + via_reach))

    on_board = edge_keep(board, clearance_mm + via_size_mm / 2.0)

    def _clear(px: float, py: float) -> bool:
        if not on_board(px, py) or any(bx0 <= px <= bx1 and by0 <= py <= by1
               for (bx0, by0, bx1, by1) in blocked):
            return False
        return not any((px - hx) ** 2 + (py - hy) ** 2 < r * r
                       for (hx, hy, r) in drilled)

    room = HoleRoomLedger(circuit, board, net=net, size_mm=via_size_mm,
                          drill_mm=via_drill_mm, mounting_holes=mounting_holes)
    if style == "targeted":
        return _targeted_stitch_vias(
            circuit, net, gid, pour_outlines, report,
            rect=(x0, y0, x1, y1), pitch_mm=pitch_mm, via_size_mm=via_size_mm,
            via_drill_mm=via_drill_mm, keepout_mm=keepout_mm,
            via_pitch_mm=via_pitch_mm, grid_clear=_clear, drilled=drilled,
            keepouts=keepouts, priority_refs=priority_refs, on_board=on_board, room=room)

    points, candidates = _grid_points((x0, y0, x1, y1), pitch_mm, _clear, pour_outlines, room)
    report.update(_stitch_report(net, pour_outlines, candidates, len(points)))
    room.report(report)
    return [_emit_via(gid, px, py, size_mm=via_size_mm, drill_mm=via_drill_mm)
            for px, py in points]


def _grid_points(rect, pitch_mm: float, clear, pour_outlines, room: HoleRoomLedger
                 ) -> tuple[list[tuple[float, float]], int]:
    """``(points, candidates)`` of the ``"grid"`` style, centred in ``rect`` so it is
    deterministic and symmetric. A point refused beside a hole is no candidate: it is in
    ``room``'s own list."""
    x0, y0, x1, y1 = rect
    points: list[tuple[float, float]] = []
    candidates = 0
    nx = max(1, int((x1 - x0) / pitch_mm) + 1)
    ny = max(1, int((y1 - y0) / pitch_mm) + 1)
    ox = x0 + ((x1 - x0) - (nx - 1) * pitch_mm) / 2.0
    oy = y0 + ((y1 - y0) - (ny - 1) * pitch_mm) / 2.0
    for i in range(nx):
        for j in range(ny):
            px, py = ox + i * pitch_mm, oy + j * pitch_mm
            if not clear(px, py):
                continue
            joins = _joins_two_pours(pour_outlines, px, py)
            if joins and not room.takes(px, py):
                continue
            candidates += 1
            if joins:
                points.append((px, py))
    return points, candidates



def _circuit_pad_boxes(circuit: CircuitSpec) -> list[tuple]:
    """``(x0, y0, x1, y1, net, "REF.PAD")`` for every aperture of every placed
    pad, read from the circuit the way the emitter places it (SR-3419). A pad on no
    net carries ``None`` — foreign to every via, as in ``_pad_short_filter``.

    A library pad drawn at an angle that is not a quarter turn keeps its size
    un-swapped in ``pads`` and its angle in the entry's ``pad_angles``; its box
    is the bounding box of that turned rectangle (SR-3460), as
    :func:`.pad_clash.pad_shapes_world` turns it. For a back-side part both
    come from ``catalog_entry(part)`` in the stored frame (SR-3506): the centre
    with ``y`` negated and the angle negated, so ``brot + own`` is the angle
    the emitter writes on either side. A pad with a drill ``(offset …)`` is
    boxed where its copper is, not at its hole (SR-3531). A ``custom`` pad is
    the bounding box of its anchor and primitives, already in footprint axes
    (#192, :func:`.pad_offsets.copper_pads`): a box, as this rule takes one."""
    from silkrein.parts.authoring.pcb.pad_offsets import copper_pads, pad_angle

    from .footprint_geom import _rect_aabb, _rotate2, catalog_entry
    net_of = {(ref, str(pad)): n.name for n in circuit.nets for (ref, pad) in n.nodes}
    boxes: list[tuple] = []
    for part in circuit.parts:
        if not FOOTPRINT_CATALOG.get(part.footprint):
            continue
        # catalog_entry, not the subscript: a back-side part's pads are stored
        # mirrored (SR-3506), and this box has to be where the emitter puts it.
        cat = catalog_entry(part)
        bx, by, brot = _effective_pose(part)
        for num, (px, py), (pw, ph) in copper_pads(cat):
            rx, ry = _rotate2(px, py, brot)
            own = pad_angle(cat, num)
            boxes.append((*_rect_aabb(bx + rx, by + ry, pw, ph, brot + own),
                          net_of.get((part.ref, str(num))), f"{part.ref}.{num}"))
    return boxes


def _wide_via_conflicts(boxes, net: str, x: float, y: float, *,
                        via_size_mm: float, clearance_mm: float) -> list[dict]:
    """The other-net pads a via of ``net`` at ``(x, y)`` would touch or crowd —
    the rule of :func:`recipes.hot_loop_drc._pad_short_filter` (the via centre
    within ring radius + clearance of the pad box, edge or corner), applied
    before the board file exists. ``gap_mm``
    is ring edge to pad edge; 0 or below is copper contact."""
    reach = via_size_mm / 2.0 + max(clearance_mm, 0.0)
    out: dict[str, dict] = {}
    for x0, y0, x1, y1, pnet, name in boxes:
        if pnet == net or not (x0 - reach <= x <= x1 + reach
                               and y0 - reach <= y <= y1 + reach):
            continue
        ex, ey = max(x0 - x, x - x1, 0.0), max(y0 - y, y - y1, 0.0)
        dist = math.hypot(ex, ey)
        if ex > 0.0 and ey > 0.0 and dist > reach:
            continue      # off a corner and clear of it (SR-3442: the filter's rule)
        gap = round(dist - via_size_mm / 2.0, 4) + 0.0
        if name not in out or gap < out[name]["gap_mm"]:
            out[name] = {"pad": name, "net": pnet, "gap_mm": gap}
    return sorted(out.values(), key=lambda c: (c["gap_mm"], c["pad"]))


def _emit_wide_net_vias(
    circuit: CircuitSpec,
    name_to_id: dict[str, int],
    wide_via_specs: list,
    *,
    via_size_mm: float = _STITCH_VIA_SIZE_MM,
    via_drill_mm: float = _STITCH_VIA_DRILL_MM,
    clearance_mm: float = 0.2,
    declined: list | None = None,
    board=None,
) -> list[str]:
    """Phase 17 F2 — emit the bridging vias for each ``inner_layer`` wide net,
    in the same one-call ``build_pcb`` pass that pours the F.Cu + inner islands.

    Mirrors :func:`recipes.hot_loop.generate_wide_net_vias` geometry-for-geometry
    (one through via per net pad via :func:`_via_array_positions`, so a same-net
    via-in-pad ties that pad's F.Cu island fragment straight down to the inner
    island) but reads the *placed* pad positions from ``circuit`` instead of a
    re-parsed file — so the shipped guide board has the In2 island already
    stitched, no separate ``generate_wide_net_vias`` + ``stamp_fixed_wiring``
    step. Through vias (F.Cu↔B.Cu) match the post-build stamp path that produced
    the DRC-clean committed fixtures. No DRC filter; a caller that needs one keeps
    using ``generate_wide_net_vias(cli=…)``.

    SR-3419: a via on its own net's pad is NOT clean by construction. This emitter
    put a 0.6 mm via on the bq25622 WQFN-HR SW pad (0.2 mm wide, 0.4 mm pitch) and
    its ring met both neighbouring pads at 0 mm. Each candidate is now checked
    against every other net's pad (ring + ``clearance_mm``); the first ``min_vias``
    that clear are emitted, in pad order, and one that does not is never shrunk —
    it is left out and recorded in ``declined`` (net, position, the pads in the
    way and the copper gap to each). One too near a pad's hole for the rules of
    ``board`` (#904) is left out too, with the rule under ``hole_room``.
    """
    from ..recipes.hot_loop import _via_array_positions  # lazy: avoids import cycle
    vias: list[str] = []
    boxes = _circuit_pad_boxes(circuit)
    for spec in wide_via_specs:
        net = spec["net"]
        nid = name_to_id.get(net)
        if nid is None:
            continue
        pts = _net_pad_world_positions(circuit, net)
        want, placed = int(spec.get("min_vias") or 2), 0
        room = HoleRoomLedger(circuit, board, net=net, size_mm=via_size_mm,
                              drill_mm=via_drill_mm,
                              mounting_holes=board.mounting_holes if board else None)
        for (x, y) in _via_array_positions(pts, max(want, len(pts))):
            if placed >= want:
                break
            conflicts = _wide_via_conflicts(boxes, net, x, y, via_size_mm=via_size_mm,
                                            clearance_mm=clearance_mm)
            bad = None if conflicts else room.misfit(x, y)
            if conflicts or bad:
                why = ({"reason": "pad_clearance", "clearance_mm": clearance_mm,
                        "conflicts": conflicts} if conflicts
                       else {"reason": "hole_room", "hole_room": bad})
                if declined is not None:
                    declined.append({"net": net, "at_mm": [round(x, 4), round(y, 4)],
                                     "via_size_mm": via_size_mm, **why})
                continue
            placed += 1
            vias.append(_emit_via(nid, x, y, size_mm=via_size_mm,
                                  drill_mm=via_drill_mm))
    return vias


def _point_in_poly(pt, poly) -> bool:
    x, y = pt
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > y) != (yj > y)) and (
                x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _point_poly_min_dist(pt, poly) -> float:
    """Min distance from ``pt`` to any edge of ``poly`` (unsigned)."""
    import math as _m
    x, y = pt
    best = float("inf")
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        dx, dy = x2 - x1, y2 - y1
        t = ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy + 1e-12)
        t = max(0.0, min(1.0, t))
        best = min(best, _m.hypot(x - (x1 + t * dx), y - (y1 + t * dy)))
    return best


def _aggressor_ic_rect(
        ko, circuit: CircuitSpec, positions: dict, by_ref: dict,
) -> tuple[float, float, float, float] | None:
    """Courtyard AABB (grown 0.3 mm) of the IC on the switch net — the part
    whose pad ring the quiet zone must never cover (2026-06-09: the old
    loop-centroid circle swallowed the IC, walling off every pin)."""
    from . import footprint_geom as _geom
    nets = {n for n in ko.switch_nets}
    ic_ref, ic_pads = None, 0
    for part in circuit.parts:
        if part.ref in ko.inductors or part.ref not in positions:
            continue
        on_net = any(net.name in nets
                     for net in circuit.nets for r, _p in net.nodes
                     if r == part.ref)
        if not on_net:
            continue
        try:
            npads = len(_geom.catalog_entry(part)["pads"])
        except Exception:
            continue
        if npads > ic_pads:
            ic_ref, ic_pads = part.ref, npads
    if ic_ref is None or ic_pads < 5:        # two-terminal parts: no clip
        return None
    try:
        x0, y0, x1, y1 = _geom.courtyard_rect_world(
            by_ref[ic_ref], at=positions[ic_ref])
    except Exception:
        return None
    m = 0.3                                   # track-attach breathing room
    return (x0 - m, y0 - m, x1 + m, y1 + m)


def _pad_half_along(entry: dict, sizes: dict, num, idx: int, rot_deg: float) -> float:
    """Half of pad ``num``'s extent along WORLD axis ``idx`` (0 = x, 1 = y) with its
    part placed at ``rot_deg``.

    ``sizes`` is ``{number: (w, h)}`` of the unturned land (#333): on a part
    placed at 90 or 270 degrees the pad's width lies along y. Any other angle
    reads the half-extent of the turned pad's bounding box, which no copper of the
    pad is outside of. A pad's own angle in the footprint adds to the part's."""
    from silkrein.parts.authoring.pcb.pad_offsets import pad_angle

    from .footprint_geom import _rect_aabb
    w, h = sizes.get(str(num), (0.0, 0.0))
    box = _rect_aabb(0.0, 0.0, w, h, rot_deg + pad_angle(entry, num))
    return round((box[idx + 2] - box[idx]) / 2, 9)


def _inductor_escape_clips(
        ko, circuit: CircuitSpec, positions: dict, by_ref: dict,
) -> list[tuple[int, float, int]]:
    """Half-plane keeps freeing each placed inductor's NON-switch pads'
    escape corridors (session 13 L3). FR over-honours keep-outs as
    all-net walls, so the zone centred on the inductor walled its own
    input pin (the measured t6 VIN refusal: removing the zone went 2→1).
    For each inductor pad not on the switch net: clip the zone at the
    pad's inner edge (toward the part centre, 0.3 mm breathing room),
    keeping the switch side.

    The pad positions are computed at the inductor's **placed** rotation
    (``_effective_pose``'s ``pcb_rotation_deg``), not the schematic
    ``part.rotation_deg``. The placer can orient the inductor at any angle
    (180° / 270° on the corpus parts); a clip computed at the unrotated pose
    frees the WRONG side and walls the real output pad in (measured on
    max38641: schematic 0° vs placed 180° → the VOUT pad sat at the rotated
    position the clip never freed → the lone net no plane via could close).
    The switch pad stays covered here; the ``_free_trapped_pads`` corrective
    below frees it on the rare board where the quiet circle still reaches
    past it (the IC-courtyard exclude_rect doesn't span the gap)."""
    from . import footprint_geom as _geom
    clips: list[tuple[int, float, int]] = []
    sw_nets = set(ko.switch_nets)
    for ref in ko.inductors:
        part = by_ref.get(ref)
        if part is None or ref not in positions:
            continue
        pad_nets = {str(p): n.name for n in circuit.nets
                    for r, p in n.nodes if r == ref}
        try:
            rot = _effective_pose(part)[2]
            pads = _geom.pad_world_positions(part, at=positions[ref], rot_deg=rot)
            entry = _geom.catalog_entry(part)
        except Exception:
            continue
        sizes = {n: wh for n, (_at, wh) in lead_apertures(entry["pads"]).items()}   # SR-2826
        cx_, cy_ = positions[ref]
        for num, (px, py) in pads.items():
            if pad_nets.get(str(num)) in sw_nets:
                continue                       # the SW pad stays covered
            dx, dy = px - cx_, py - cy_
            if abs(dx) < 1e-6 and abs(dy) < 1e-6:
                continue
            idx = 0 if abs(dx) >= abs(dy) else 1
            sign = -1 if (dx if idx == 0 else dy) > 0 else +1
            half = _pad_half_along(entry, sizes, num, idx, rot)
            edge = ((px, py)[idx]
                    - (-sign) * (half + 0.3))  # inner pad edge + room
            clips.append((idx, edge, sign))
    return clips


def _bootcap_escape_clips(
        ko, circuit: CircuitSpec, positions: dict, by_ref: dict,
) -> list[tuple[int, float, int]]:
    """Half-plane keeps freeing a boot/bootstrap capacitor's CROSS-keepout
    corridor to the regulator's BST/SW pins (tps546c23 C5).

    A boot cap placed datasheet-south (``role=boot``, ``side_hint=S`` — CBOOT
    near the inductor) can land ON the switcher keep-out's boundary, on the
    *wrong side* of it from the IC's BST/SW pins. FR over-honours the keep-out
    as an all-net wall, so neither the BOOT nor the SW net can cross it (the
    measured BOOT/SW each ``missing=1`` cooperative residual). Unlike
    ``_inductor_escape_clips`` (which frees ONE pad's radial corridor), the
    boot cap's corridor must reach a pin on the **far** side of the zone — so
    the clip is pushed past the *IC pin*, not just the cap pad. Freeing the cap
    pad alone is a no-op: the IC pin stays walled (a naive ``_free_trapped_pads``
    extension was, and was reverted).

    Three gates isolate the dragged-boot-cap signature so this is a no-op on
    every other corpus switcher (the calibrated golds stay byte-identical):

    1. ``ko.inductors`` non-empty — a genuine inductor-bearing switcher, not a
       recipe/LDO-synthesized keep-out (excludes lt3045's VIN/GND input cap,
       whose zone has no inductor).
    2. the cap bridges the switch node — a pad on ``ko.switch_nets`` (a true
       BST↔SW boot cap, not an unrelated 2-pin part in the loop).
    3. the cap pad sits **just outside** the keep-out (``inside`` False, within
       0.6 mm) — the dragged-onto-the-boundary signature. A boot cap placed
       normally *inside* its quiet zone (adp5052's C3/C7/C10/C13) is left
       alone: those route via the inductor-escape corridors and must not have
       their golds perturbed."""
    from silkrein.analysis.analysis.layout_rules import switcher_keepout_geometry

    from . import footprint_geom as _geom
    if not ko.inductors:                   # gate 1: real switcher only
        return []
    switch_nets = set(ko.switch_nets)
    # The regulator IC = the most-pad loop component (>= 5 pads).
    ic_ref, ic_pads = None, 0
    for ref in ko.loop_components:
        part = by_ref.get(ref)
        if part is None:
            continue
        try:
            npads = len(_geom.catalog_entry(part)["pads"])
        except Exception:
            continue
        if npads > ic_pads:
            ic_ref, ic_pads = ref, npads
    if ic_ref is None or ic_pads < 5 or ic_ref not in positions:
        return []
    ic_pad_nets = {str(p): n.name for n in circuit.nets
                   for r, p in n.nodes if r == ic_ref}
    try:
        ic_xy = _geom.pad_world_positions(
            by_ref[ic_ref], at=positions[ic_ref],
            rot_deg=_effective_pose(by_ref[ic_ref])[2])
    except Exception:
        return []
    ic_xy = {str(k): v for k, v in ic_xy.items()}
    # Gate polygon + centre: the inductor-clipped quiet zone (pre-bootcap).
    gate = switcher_keepout_geometry(
        ko, positions,
        exclude_rect=_aggressor_ic_rect(ko, circuit, positions, by_ref),
        escape_clips=_inductor_escape_clips(ko, circuit, positions, by_ref))
    if gate is None:
        return []
    poly, (cx_, cy_) = gate.polygon, gate.center
    clips: list[tuple[int, float, int]] = []
    for ref in ko.loop_components:
        if ref == ic_ref or ref.startswith("L"):
            continue
        part = by_ref.get(ref)
        if part is None or ref not in positions:
            continue
        try:
            cat = _geom.catalog_entry(part)["pads"]
        except Exception:
            continue
        if len(cat) != 2:                  # boot caps are 2-terminal
            continue
        pad_nets = {str(p): n.name for n in circuit.nets
                    for r, p in n.nodes if r == ref}
        # gate 2: a genuine boot cap bridges the switch node.
        if not any(nm in switch_nets for nm in pad_nets.values()):
            continue
        try:
            pads = _geom.pad_world_positions(
                part, at=positions[ref], rot_deg=_effective_pose(part)[2])
        except Exception:
            continue
        for num, (px, py) in pads.items():
            # gate 3: cap pad just OUTSIDE the zone (dragged onto the
            # boundary). Inside-the-zone boot caps are left untouched.
            if (_point_in_poly((px, py), poly)
                    or _point_poly_min_dist((px, py), poly) >= 0.6):
                continue
            net = pad_nets.get(str(num))
            ic_pts = [ic_xy[k] for k, nm in ic_pad_nets.items()
                      if nm == net and k in ic_xy]
            if not ic_pts:
                continue
            # nearest IC pin on this net = the corridor's far end
            qx, qy = min(ic_pts, key=lambda q: (q[0] - px) ** 2
                         + (q[1] - py) ** 2)
            dx, dy = qx - px, qy - py
            pidx = 0 if abs(dy) >= abs(dx) else 1   # axis ⟂ to corridor
            e_cap = (px, py)[pidx]
            e_ic = (qx, qy)[pidx]
            c = (cx_, cy_)[pidx]
            lo, hi = min(e_cap, e_ic), max(e_cap, e_ic)
            m = 0.4                         # track + clearance breathing room
            if c < lo:                      # zone on the low side: free above
                clips.append((pidx, lo - m, -1))
            elif c > hi:                    # zone on the high side: free below
                clips.append((pidx, hi + m, +1))
            # c between lo/hi: corridor straddles the zone centre — a single
            # half-plane would halve the zone; leave it (not seen on corpus).
    return clips


def _free_trapped_pads(
        ko, poly, circuit: CircuitSpec, positions: dict, by_ref: dict,
        inner_escape_nets: set,
) -> list:
    """Clip ``poly`` so no GENUINELY-trapped inductor pad — at its *placed*
    rotation — stays inside the quiet zone.

    ``_inductor_escape_clips`` frees the inductor's NON-switch pad corridors
    and deliberately keeps the switch side covered, but the SWITCH pad still
    carries a mandatory short hop to the IC's SW pin. When the quiet circle
    reaches past that pad toward the IC and the IC-courtyard exclude_rect
    doesn't span the gap, the switch pad is walled in — no track AND no via
    can escape it (measured on max38641: the switch pad sat 0.65 mm inside the
    zone → SW net unroutable).

    A pad is "trapped" only when its net has **no inner-layer plane escape**.
    ``inner_escape_nets`` lists the nets the recipe vias straight down to an
    inner copper plane (its ``inner_layer`` wide-nets — e.g. the bq25622 /
    tps61235 SW node stitched to an In2 plane *under* the keep-out, which
    ``copperpour allowed`` permits): those pads reach copper without crossing
    the quiet-zone boundary, so the keep-out doesn't wall them and freeing
    them would needlessly shrink it. Pads on such a net are skipped — keeping
    the calibrated switcher golds' keep-outs intact — while a net with no
    plane drop (max38641's SW/VOUT) is freed. For each remaining trapped pad,
    clip the half-plane on its own (connection) side, keeping the zone over
    the inductor body. A no-op on any board whose pads are already outside the
    resolved zone or all reach an inner plane."""
    from silkrein.analysis.analysis.layout_rules import _clip_half_plane

    from . import footprint_geom as _geom
    for ref in ko.inductors:
        part = by_ref.get(ref)
        if part is None or ref not in positions:
            continue
        cx, cy = positions[ref]          # the inductor's own centre
        pad_nets = {str(p): n.name for n in circuit.nets
                    for r, p in n.nodes if r == ref}
        try:
            rot = _effective_pose(part)[2]
            pads = _geom.pad_world_positions(part, at=positions[ref], rot_deg=rot)
            entry = _geom.catalog_entry(part)
        except Exception:
            continue
        sizes = {n: wh for n, (_at, wh) in lead_apertures(entry["pads"]).items()}   # SR-2826
        for num, (px, py) in pads.items():
            if pad_nets.get(str(num)) in inner_escape_nets:
                continue                 # vias down to an inner plane, not walled
            if not _point_in_poly((px, py), poly):
                continue
            dx, dy = px - cx, py - cy
            if abs(dx) < 1e-6 and abs(dy) < 1e-6:
                continue
            idx = 0 if abs(dx) >= abs(dy) else 1
            half = _pad_half_along(entry, sizes, num, idx, rot)
            if (dx if idx == 0 else dy) > 0:          # pad on + side
                edge, sign = px if idx == 0 else py, -1
                edge -= (half + 0.3)                  # keep p[idx] <= edge
            else:                                      # pad on - side
                edge = (px if idx == 0 else py) + half + 0.3
                sign = +1                              # keep p[idx] >= edge
            clipped = _clip_half_plane(poly, idx, edge, sign)
            if len(clipped) >= 3:
                poly = clipped
    return poly


def _detect_switcher_keepouts(
        circuit: CircuitSpec, recipe_keepouts: list | None,
) -> list:
    """The board's switcher keep-outs, before any geometry.

    Pin-function detection, then name detection for the switch nets it missed,
    then the recipe's ``[(aggressor_net, [victim_nets])]``: an entry whose
    aggressor is a detected switch net adds its victims to that keep-out, and
    any other entry with a part on its aggressor net makes a keep-out of its
    own. Reads the netlist only; no part position is used."""
    from dataclasses import replace as _dc_replace

    from silkrein.analysis.analysis.annotate import legacy_emit_annotate
    from silkrein.analysis.analysis.layout_rules import (
        _KEEPOUT_RADIUS_MM,
        SwitcherKeepout,
        derive_switcher_keepouts,
        switcher_keepouts_by_name,
    )
    from silkrein.analysis.authoring.circuit_to_netgraph import circuit_to_netgraph
    graph = circuit_to_netgraph(circuit)
    legacy_emit_annotate(graph)
    # Pin-function detection (extractor specs) + name-based (authored specs,
    # which carry no pin functions), deduped by switch net.
    keepouts = list(derive_switcher_keepouts(graph))
    seen = {frozenset(ko.switch_nets) for ko in keepouts}
    for ko in switcher_keepouts_by_name(graph):
        key = frozenset(ko.switch_nets)
        if key not in seen:
            keepouts.append(ko)
            seen.add(key)

    # Recipe-declared keep-outs: override a matching switcher's victims, or
    # synthesize one when the aggressor net wasn't structurally detected.
    for agg_net, victims in (recipe_keepouts or []):
        victims = [v for v in victims if v]
        if not victims:
            continue
        matched = False
        for i, ko in enumerate(keepouts):
            if agg_net in ko.switch_nets:
                merged = list(dict.fromkeys([*ko.sensitive_nets, *victims]))
                keepouts[i] = _dc_replace(ko, sensitive_nets=merged)
                matched = True
        if matched:
            continue
        refs = sorted({n.get("ref", "") for n in graph.nodes_on(agg_net)
                       if n.get("ref")})
        if not refs:
            continue
        keepouts.append(SwitcherKeepout(
            ref=refs[0], value="", kind="unknown", switch_nets=[agg_net],
            inductors=[r for r in refs if r.startswith("L")],
            loop_components=refs, bootstrap_nets=[],
            keepout_radius_mm=_KEEPOUT_RADIUS_MM["unknown"],
            sensitive_nets=victims,
            rationale=f"recipe keep-out: route {victims} away from {agg_net!r}"))
    return keepouts


def _generate_switcher_keepout_zones(
    circuit: CircuitSpec, *, layers: tuple[str, ...],
    recipe_keepouts: "list | None" = None,
    inner_escape_nets: "set | None" = None,
) -> tuple[list[str], list[dict]]:
    """Geometric switcher keep-out rule areas (Phase 16 Thread C).

    Detects switching regulators (``derive_switcher_keepouts``), resolves each
    quiet zone to a polygon from the *placed* loop components
    (``switcher_keepout_geometry``), and emits a named keep-out rule-area. Returns
    ``(zone_strings, area_dicts)`` — the dicts carry the area name + sensitive
    nets so the caller can write the ``.kicad_dru`` ``insideArea`` rules. Empty
    when there is no switcher (lazy-imports the analysis stack).

    Phase 17 session 7: ``recipe_keepouts`` — ``[(aggressor_net, [victim_nets])]``
    from a datasheet recipe's ``keepout`` — supplies the **explicit** victims for
    a matching switch node. The generic detector keys victims off the board-wide
    sensitive set (FB / analog / reset), which omits a digital I2C bus, so a
    recipe's "route SDA/SCL away from SW" would otherwise emit no zone. When a
    recipe aggressor matches a detected switch net we set its sensitive_nets to
    the recipe victims; when no switcher is detected for that aggressor (e.g. it
    has no series inductor) we synthesize a keep-out from the net's components."""
    from silkrein.analysis.analysis.layout_rules import switcher_keepout_geometry

    inner_escape_nets = set(inner_escape_nets or ())
    keepouts = _detect_switcher_keepouts(circuit, recipe_keepouts)
    if not keepouts:
        return [], []
    positions = {p.ref: _effective_pose(p)[:2] for p in circuit.parts}
    by_ref = {p.ref: p for p in circuit.parts}

    zones: list[str] = []
    areas: list[dict] = []
    for ko in keepouts:
        area = switcher_keepout_geometry(
            ko, positions,
            exclude_rect=_aggressor_ic_rect(ko, circuit, positions, by_ref),
            escape_clips=(_inductor_escape_clips(ko, circuit, positions, by_ref)
                          + _bootcap_escape_clips(ko, circuit, positions, by_ref)))
        if area is None:
            continue
        poly = _free_trapped_pads(
            ko, area.polygon, circuit, positions, by_ref, inner_escape_nets)
        if len(poly) >= 3 and poly != area.polygon:
            from dataclasses import replace as _dc_replace
            area = _dc_replace(area, polygon=poly)
        # SR-769 — vias ALLOWED. The zone's job is to keep *victim* nets away
        # from the switch node, and that is expressed net-scoped by the
        # .kicad_dru `insideArea` rule (see keepout_dru_rules). A KiCad zone
        # keepout flag is net-BLIND, so `vias not_allowed` also outlaws the
        # switcher's OWN commutation-loop vias — the SW inner-drop and the
        # PGND return field that the datasheet layout requires *inside* this
        # very region. Those are the aggressor's own copper, not victims.
        #
        # It read as harmless only because kicad-cli 10.0.0 does not enforce
        # zone keepout flags at all (measured: same board, 10.0.0 → 0
        # violations, 10.0.4 → 3 `items_not_allowed`, all of them our own
        # deliberately-placed vias). Our via generators use `kicad-cli pcb drc`
        # as their ACCEPTANCE ORACLE, so on a CLI that does enforce it they
        # silently stop stamping the required vias (SW inner-drop 2 → 1).
        # Emitting a rule the design itself contradicts is the bug; the DRU
        # rule is and remains the enforced, net-scoped constraint.
        zones.append(_emit_keepout_zone(area.name, area.polygon, layers,
                                        vias="allowed"))
        areas.append(area.to_dict())
    return zones, areas


