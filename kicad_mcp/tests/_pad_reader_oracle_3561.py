"""SR-3561 — how far each MODEL pad reader is from the emitted FILE.

The file is read with :func:`silkroute.core.pad_rect.file_pad_rect` (the SR-3530
oracle, DRC-measured in SR-3503): a pad's box is the rectangle of its ``(size)``
— a trapezoid's bound — at its absolute angle, centred on its SHAPE (the drill
offset applied). Every function here returns the worst distance (mm) between
what one reader says and that box, over one footprint built on both sides at
:data:`ROTATIONS`; ``tests/test_model_pad_readers_3561.py`` asserts on them,
and the SR-3561 measurement ran them over the 30 stock footprints that have a
numbered pad with a drill offset.

Two things a catalog entry does not carry are kept out of the comparison, by
name, so a number here is about the drill offset and nothing else:

* a pad's own off-axis angle (``pad_angles``): the model boxes such a pad
  axis-aligned in the footprint frame. ``model_box`` is that box round the
  copper's centre; only :func:`err_pad_rect_world_oblique` compares against the
  turned rectangle;
* a ``custom`` pad's own shape: since #192 the model reads it as the box of
  its anchor and primitives in the footprint frame (``copper_pads``), so its
  file box here is that box too (:func:`custom_rect`, the primitives read by
  :func:`silkroute.core.pad_copper.file_pad_copper`), at the footprint's angle.
"""
from __future__ import annotations

from dataclasses import dataclass

from silkroute.core import sexpr
from silkroute.core.copper_raster import rot as _rot
from silkroute.core.pad_copper import file_pad_copper
from silkroute.core.pad_rect import (
    PadRect,
    file_pad_rect,
    pad_rect_delta,
    pad_shape_offset,
    parse_at,
    trapezoid_bound,
)

from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec

ROTATIONS = (0, 90, 180, 270, 30)
Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class FilePad:
    num: str
    hole: tuple[float, float]        # the pad's position on the board
    rect: PadRect                    # its copper box, at its absolute angle
    model_box: Box                   # that box with the pad's own angle left out
    oblique: bool                    # the pad is off-axis inside its footprint
    trapezoid: bool                  # it has a ``rect_delta``: the box is its bound
    custom: bool = False             # a custom pad: ``rect`` is its land's box (#192)

    @property
    def box(self) -> Box:
        return self.rect.aabb()

    @property
    def moved(self) -> bool:
        return not self.custom and (abs(self.rect.cx - self.hole[0]) > 1e-9
                                    or abs(self.rect.cy - self.hole[1]) > 1e-9)


@dataclass
class Row:
    side: str
    part: object                     # the parsed PartSpec
    pads: list[FilePad]
    pcb: object                      # Path of the emitted board

    @property
    def at(self) -> tuple[float, float]:
        return tuple(self.part.at_mm)

    @property
    def rot(self) -> float:
        return self.part.rotation_deg

    def where(self) -> tuple:
        return (self.side, self.part.ref, self.rot)


def pad_numbers(fp_id: str) -> list[str]:
    """The numbered pads of a library footprint, in file order, once each."""
    from silkroute.parts.footprints.parse import parse_kicad_mod

    from kicad_mcp.authoring import library_footprint as lf
    path = lf.resolve_library_footprint_path(fp_id)[0]
    return list(dict.fromkeys(p.number for p in parse_kicad_mod(path).pads if p.number))


def spec_for(fp_id: str, side: str) -> dict:
    """Five parts of one footprint, one per rotation, every pad on a net of its
    own number (so the board reader accepts the board and a pin label has a
    name to print)."""
    refs = [f"U{i + 1}" for i in range(len(ROTATIONS))]
    parts = [{"ref": ref, "value": "X", "footprint": fp_id,
              "layer": "B.Cu" if side == "back" else "F.Cu",
              "at_mm": [100 + i * 120, 100], "rotation_deg": rot}
             for i, (ref, rot) in enumerate(zip(refs, ROTATIONS, strict=True))]
    nets = [{"name": f"P{num}", "nodes": [[ref, num] for ref in refs]}
            for num in pad_numbers(fp_id)]
    return {"nets": nets, "parts": parts}


def _ref_of(fp) -> str:
    return next(str(pr[2]) for pr in sexpr.find_all(fp, "property")
                if len(pr) >= 3 and str(pr[1]) == "Reference")


def custom_rect(fp_at, pad, rect: PadRect) -> PadRect | None:
    """A ``custom`` pad's copper as the model boxes it (#192): the box of its
    anchor and primitives in the FOOTPRINT frame, at the footprint's angle;
    ``None`` for any other pad. ``rect`` is its anchor (:func:`file_pad_rect`)."""
    copper = file_pad_copper(fp_at, pad, rect)
    if not copper.is_custom:
        return None
    fx, fy, frot = fp_at
    if copper.anchor_circle:
        pts = [(rect.cx, rect.cy, rect.w / 2.0)]
    else:
        pts = []
        for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            du, dv = _rot(sx * rect.w / 2.0, sy * rect.h / 2.0, -rect.angle_deg)
            pts.append((rect.cx + du, rect.cy + dv, 0.0))
    for shape in copper.primitives:
        if shape.op == "circle":
            pts.append((shape.args[0], shape.args[1], shape.args[2]))
        elif shape.op == "capsule":
            a, b, width = shape.args
            pts += [(a[0], a[1], width / 2.0), (b[0], b[1], width / 2.0)]
        else:
            pts += [(x, y, 0.0) for x, y in shape.args[0]]
    # into the footprint frame (board = f + _rot(u, -frot)), where the model boxes it
    local = [(*_rot(x - fx, y - fy, frot), r) for x, y, r in pts]
    x0 = min(u - r for u, _v, r in local)
    x1 = max(u + r for u, _v, r in local)
    y0 = min(v - r for _u, v, r in local)
    y1 = max(v + r for _u, v, r in local)
    cx, cy = _rot((x0 + x1) / 2.0, (y0 + y1) / 2.0, -frot)
    return PadRect(fx + cx, fy + cy, x1 - x0, y1 - y0, frot)


def read_file_pads(pcb) -> dict[str, list[FilePad]]:
    """ref → every numbered pad of the emitted board with a positive size."""
    out: dict[str, list[FilePad]] = {}
    for fp in sexpr.find_all(sexpr.load(pcb), "footprint"):
        fp_at = parse_at(fp)
        rows = out.setdefault(_ref_of(fp), [])
        for pad in fp:
            if not (isinstance(pad, list) and pad and sexpr.tag_of(pad) == "pad"):
                continue
            size = sexpr.first(pad, "size")
            if not str(pad[1]) or size is None or len(size) < 3:
                continue
            wh = (float(size[1]), float(size[2]))
            pad_at = parse_at(pad)
            delta = pad_rect_delta(pad)
            rect = file_pad_rect(fp_at, pad_at, wh, pad_shape_offset(pad), delta)
            hole = file_pad_rect(fp_at, pad_at, wh)
            own = (pad_at[2] - fp_at[2]) % 90.0
            oblique = min(own, 90.0 - own) > 1e-6
            custom = custom_rect(fp_at, pad, rect)
            if custom is not None:          # #192: boxed in the footprint frame
                rows.append(FilePad(str(pad[1]), (hole.cx, hole.cy), custom,
                                    custom.aabb(), False, False, True))
                continue
            w, h = trapezoid_bound(wh, delta)
            rows.append(FilePad(
                str(pad[1]), (hole.cx, hole.cy), rect,
                PadRect(rect.cx, rect.cy, w, h, fp_at[2]).aabb() if oblique else rect.aabb(),
                oblique, bool(delta[0] or delta[1])))
    return out


def build_rows(tmp_path, fp_id: str, *, spec_of=spec_for, **build_kw) -> list[Row]:
    rows = []
    for side in ("front", "back"):
        spec = spec_of(fp_id, side)
        out = tmp_path / f"{side}.kicad_pcb"
        build_pcb(spec, out, place_board=False, center_on_page=False, **build_kw)
        read = read_file_pads(out)
        rows.extend(Row(side, part, read[part.ref], out) for part in parse_spec(spec).parts)
    return rows


# --- comparing boxes -------------------------------------------------------------

def union(boxes) -> Box:
    boxes = list(boxes)
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def box_diff(a: Box, b: Box) -> float:
    return max(abs(p - q) for p, q in zip(a, b, strict=True))


def protrusion(outer: Box, inner: Box) -> float:
    """How far ``inner`` reaches out of ``outer`` (0 when it is inside)."""
    return max(outer[0] - inner[0], outer[1] - inner[1],
               inner[2] - outer[2], inner[3] - outer[3], 0.0)


def shift(box: Box, at) -> Box:
    return (box[0] + at[0], box[1] + at[1], box[2] + at[0], box[3] + at[1])


def nearest_diff(box: Box, candidates) -> float:
    return min(box_diff(box, c) for c in candidates)


# --- the readers -----------------------------------------------------------------
# Each ``err_*`` takes the rows of one footprint and returns the worst error in
# mm. ``moved_only`` readers are compared on every pad; the union readers on
# every pad's ``model_box``.

def err_envelope(rows) -> float:
    """``footprint_geom._envelope_raw_rect``: the box the placer sizes a part
    by must hold every pad's copper."""
    from kicad_mcp.authoring.pcb import footprint_geom as geom
    worst = 0.0
    for r in rows:
        env = shift(geom._envelope_raw_rect(r.part, r.rot), r.at)
        worst = max(worst, *(protrusion(env, p.model_box) for p in r.pads))
    return worst


def err_courtyard(rows) -> float:
    """``footprint_geom.courtyard_rect_world`` — the public box, grown by the
    courtyard clearance: how far copper reaches out of even that."""
    from kicad_mcp.authoring.pcb import footprint_geom as geom
    worst = 0.0
    for r in rows:
        crt = geom.courtyard_rect_world(r.part, at=r.at, rot_deg=r.rot)
        worst = max(worst, *(protrusion(crt, p.model_box) for p in r.pads))
    return worst


def err_body_centre(rows) -> float:
    """``footprint_geom.body_centre_world`` against the body centre the board
    reader takes off the emitted file (``placement_board.body_centres``)."""
    import math

    from kicad_mcp.authoring.pcb import footprint_geom as geom
    from kicad_mcp.authoring.pcb.placement_board import body_centres
    worst = 0.0
    read: dict = {}
    for r in rows:
        if r.pcb not in read:
            read[r.pcb] = body_centres(r.pcb)
        model = geom.body_centre_world(r.part, at=r.at, rot_deg=r.rot)
        worst = max(worst, math.dist(model, read[r.pcb][r.part.ref]))
    return worst


def err_outline_bbox(rows) -> float:
    """``outline._compute_pad_bbox``: the box the board outline is drawn round."""
    from kicad_mcp.authoring.pcb.outline import _compute_pad_bbox
    return max(box_diff(_compute_pad_bbox([r.part]), union(p.model_box for p in r.pads))
               for r in rows)


def err_outline_fit(rows) -> tuple[float, float]:
    """``outline_fit._pad_rect_world``: ``(rect error, centre-to-hole error)``.
    The rect is tested against the outline, the centre says whether the pad is
    off the board or over its edge."""
    import math

    from silkroute.parts.authoring.pcb.pad_offsets import copper_pads

    from kicad_mcp.authoring.pcb import footprint_geom as geom
    from kicad_mcp.authoring.pcb.outline_fit import _pad_rect_world
    rect_err = centre_err = 0.0
    for r in rows:
        boxes = [p.model_box for p in r.pads]
        holes = [p.hole for p in r.pads]
        entry = geom.catalog_entry(r.part)
        for pad, copper in zip(entry["pads"], copper_pads(entry), strict=True):
            rect, centre = _pad_rect_world(pad, r.at, r.rot, copper)
            rect_err = max(rect_err, nearest_diff(rect, boxes))
            centre_err = max(centre_err, min(math.dist(centre, h) for h in holes))
    return rect_err, centre_err


def err_pin_order_box(rows) -> float:
    """``pin_order._pad_box``: "the box round all of the part's copper"."""
    from kicad_mcp.authoring.pcb.pin_order import _pad_box
    return max(box_diff(shift(_pad_box(r.part, r.rot), r.at),
                        union(p.model_box for p in r.pads)) for r in rows)


def err_pad_rect_world_key(rows) -> float:
    """``footprint_geom.pad_rect_world`` handed the footprint KEY (what
    ``placement_suite.extract_poses`` passed): the box of each non-oblique pad
    from its position."""
    from kicad_mcp.authoring.pcb import footprint_geom as geom
    worst = 0.0
    for r in rows:
        for p in r.pads:
            if p.oblique:
                continue
            rect = geom.pad_rect_world(r.part.footprint, p.num, p.hole, r.rot)
            worst = max(worst, nearest_diff(rect, [q.box for q in r.pads if q.num == p.num]))
    return worst


def err_pad_rect_world_oblique(rows) -> float:
    """``footprint_geom.pad_rect_world`` handed the PART, on the pads with an
    off-axis angle of their own: against the turned rectangle's box."""
    from kicad_mcp.authoring.pcb import footprint_geom as geom
    worst = 0.0
    for r in rows:
        for p in r.pads:
            if not p.oblique:
                continue
            rect = geom.pad_rect_world(r.part, p.num, p.hole, r.rot)
            worst = max(worst, nearest_diff(rect, [q.box for q in r.pads if q.num == p.num]))
    return worst


def err_land_corners(rows) -> float:
    """``board_craft._land_corners`` on the board reader's pads: the local box,
    turned to the board, against the pad's box (quarter turns only — the
    reader keeps an AABB elsewhere). A trapezoid is left out: the board reader
    sizes it by ``(size)``, without its ``rect_delta`` — not the drill offset.
    So is a custom pad: the board reader reads its anchor, a board-file reader
    that #192 (the readers BEFORE the board) leaves as it was."""
    from kicad_mcp.authoring.pcb.board_craft import _land_corners
    from kicad_mcp.authoring.pcb.placement_board import read_placed_board as read_board
    worst = 0.0
    boards: dict = {}
    for r in rows:
        if r.rot % 90:
            continue
        if r.pcb not in boards:
            boards[r.pcb] = read_board(r.pcb).parts
        part = boards[r.pcb][r.part.ref]
        for pad in part.pads:
            if not pad.num:
                continue
            pts = [part.to_world(x, y) for x, y in _land_corners(pad)]
            box = (min(x for x, _ in pts), min(y for _, y in pts),
                   max(x for x, _ in pts), max(y for _, y in pts))
            same = [q for q in r.pads if q.num == pad.num]
            if any(q.trapezoid or q.custom for q in same):
                continue
            worst = max(worst, nearest_diff(box, [q.box for q in same]))
    return worst


def channel_side_changes(rows) -> int:
    """``placement_channels._sides``: pads whose side of the footprint differs
    between the pad positions (what it reads) and the copper centres."""
    from dataclasses import replace

    from kicad_mcp.authoring.pcb import placement_channels as ch
    from kicad_mcp.authoring.pcb.placement_board import read_placed_board as read_board
    changed = 0
    boards: dict = {}
    for r in rows:
        if r.pcb not in boards:
            boards[r.pcb] = read_board(r.pcb).parts
        part = boards[r.pcb][r.part.ref]
        if not ch._smd_pads(part):
            continue
        at_hole = {id(p): s for s, ps in ch._sides(part).items() for p in ps}
        on_copper = replace(part, pads=[
            replace(p, local_at=p.copper_local_at, shape_offset_local=(0.0, 0.0))
            for p in part.pads])
        by_copper = [s for s, ps in ch._sides(on_copper).items() for _ in ps]
        hole_sides = sorted(at_hole.values())
        changed += hole_sides != sorted(by_copper)
    return changed


def err_silk_label_gap(rows) -> tuple[float, float]:
    """``silk_labels._emit_pin_silk_labels``: a label's near end is
    ``_PIN_LABEL_GAP_MM`` off its pad's copper. The worst departure from that
    gap (a label that reaches the copper reads the whole gap), as ``(numbers
    with a drill offset, the other numbers)``."""
    import re

    from kicad_mcp.authoring.pcb import silk_labels as sl
    worst = [0.0, 0.0]                  # [pads with a drill offset, the others]
    for r in rows:
        nets = {p.num: (1, f"P{p.num}") for p in r.pads}
        for block in sl._emit_pin_silk_labels(r.part, nets):
            text = re.search(r'gr_text "P([^"]*)"', block).group(1)
            m = re.search(r"\(at (\S+) (\S+)(?: (\S+))?\)", block)
            x, y, ang = float(m.group(1)), float(m.group(2)), float(m.group(3) or 0.0)
            pads = [p for p in r.pads if p.num == text and not p.oblique]
            if not pads:
                continue
            half = max(1, len(f"P{text}")) * sl._PIN_LABEL_ADV_MM / 2.0
            # the baseline runs along the text angle (KiCad: CCW, board y-down)
            ux, uy = _unit_ccw(ang)
            ends = [(x + ux * half, y - uy * half), (x - ux * half, y + uy * half)]
            # a number may have several apertures: the label belongs to the
            # one it is the gap away from
            err = min(abs(min(p.rect.distance(*e) for e in ends) - sl._PIN_LABEL_GAP_MM)
                      for p in pads)
            kind = 0 if any(p.moved for p in pads) else 1
            worst[kind] = max(worst[kind], err)
    return tuple(worst)


def _unit_ccw(angle_deg: float) -> tuple[float, float]:
    import math
    t = math.radians(angle_deg)
    return math.cos(t), math.sin(t)


def bga_arrays(rows) -> int:
    """``bga_escape._arrays_from_circuit``: how many of the rows' parts it
    reads as an area array at all (its lands are then built from ``pads``)."""
    from types import SimpleNamespace

    from kicad_mcp.authoring.pcb.bga_escape import _arrays_from_circuit
    circuit = SimpleNamespace(parts=[r.part for r in rows], nets=[])
    return len(_arrays_from_circuit(circuit, {}))


def err_bga_lands(rows) -> tuple[float, float]:
    """``bga_escape``: a land's ``edge_gap`` against the distance to the pad's
    box, on the lands of every part the escape reads as an area array — built
    from the circuit and read off the board; ``(0, 0)`` when there is none.
    Front and back at 0° (a land is footprint-local: ``board = at + local``).
    A custom pad is left out of the board side: the board reader reads its
    anchor (a board-file reader, not one #192 changed)."""
    from types import SimpleNamespace

    from kicad_mcp.authoring.pcb.bga_escape import _arrays_from_board, _arrays_from_circuit
    from kicad_mcp.authoring.pcb.placement_board import read_placed_board
    probes = [(dx * 0.37, dy * 0.37) for dx in range(-9, 10, 3) for dy in range(-9, 10, 3)]
    out = []
    for board_side, arrays_of in (
            (False, lambda r: _arrays_from_circuit(SimpleNamespace(parts=[r.part], nets=[]),
                                                   {})),
            (True, lambda r: [a for a in _arrays_from_board(read_placed_board(r.pcb))
                              if a.ref == r.part.ref])):
        worst = 0.0
        for r in rows:
            if r.rot != 0:
                continue
            for arr in arrays_of(r):
                for ball in arr.balls:
                    pads = [p for p in r.pads if p.num == ball.num
                            and not (p.oblique or p.trapezoid or (board_side and p.custom))]
                    if len(pads) != 1 or ball.round:
                        continue
                    (pad,) = pads
                    for dx, dy in probes:
                        x, y = pad.hole[0] + dx, pad.hole[1] + dy
                        got = max(ball.edge_gap(x - r.at[0], y - r.at[1]), 0.0)
                        worst = max(worst, abs(got - pad.rect.distance(x, y)))
        out.append(worst)
    return tuple(out)


# --- the switch-node and wide-net escapes -----------------------------------------

ESCAPE_WIDTH_MM = 0.4
ESCAPE_EDGE_CLEAR_MM = 0.18


def escape_scan(tmp_path, ic_fp: str, pins, *, radius_mm: float = 7.0) -> dict:
    """``hot_loop_escape.generate_sw_escape`` / ``generate_wide_net_escapes``
    from pad ``pin`` of ``ic_fp`` to an 0805 on a ring round the IC, for each
    pin of ``pins``, eight directions, both sides and :data:`ROTATIONS`.

    ``wide_start_off_copper_mm``: how far the worst wide-net escape starts
    from the copper of the pad it leaves — it starts ``inset`` inside the pad's
    box, so 0 — as ``[leaving a pad with a drill offset, leaving another]``,
    quarter turns only (elsewhere the box is the turned pad's AABB).
    ``sw_start_off_copper_mm``: the same for the switch-node escape, whose first
    candidate starts inside the pad and whose later ones step off it by the
    margin a time: a start nearer the copper than half the margin is the first
    candidate, and has to be ON the copper.
    ``crowded``: switch-node escapes the generator returned whose centreline is
    closer than its own margin (half the width + the edge clearance) to a
    foreign pad of the IC — ``[at a pad with a drill offset, at any other]``."""
    import math
    from types import SimpleNamespace

    from kicad_mcp.authoring.recipes.hot_loop_escape import (
        generate_sw_escape,
        generate_wide_net_escapes,
    )
    margin = ESCAPE_WIDTH_MM / 2.0 + ESCAPE_EDGE_CLEAR_MM
    res = {"wires": 0, "crowded": [0, 0], "sw_start_off_copper_mm": [0.0, 0.0],
           "wide_wires": 0, "wide_start_off_copper_mm": [0.0, 0.0]}
    n = 0
    for side in ("front", "back"):
        for pin in pins:
            for k in range(8):
                ang = math.radians(45.0 * k)
                parts, nets = [], []
                for i, rot in enumerate(ROTATIONS):
                    ic_at = (100.0 + i * 60.0, 100.0)
                    parts.append({"ref": f"U{i + 1}", "value": "X", "footprint": ic_fp,
                                  "layer": "B.Cu" if side == "back" else "F.Cu",
                                  "at_mm": list(ic_at), "rotation_deg": rot})
                    parts.append({"ref": f"L{i + 1}", "value": "L", "footprint": "0805",
                                  "layer": "B.Cu" if side == "back" else "F.Cu",
                                  "at_mm": [ic_at[0] + radius_mm * math.cos(ang),
                                            ic_at[1] + radius_mm * math.sin(ang)],
                                  "rotation_deg": 0})
                    nets.append({"name": f"SW{i + 1}",
                                 "nodes": [[f"U{i + 1}", pin], [f"L{i + 1}", "1"]]})
                spec = {"parts": parts, "nets": nets}
                n += 1
                pcb = tmp_path / f"esc{n}.kicad_pcb"
                build_pcb(spec, pcb, place_board=False, center_on_page=False)
                circuit = parse_spec(spec)
                read = read_file_pads(pcb)
                for i in range(len(ROTATIONS)):
                    ic, net = f"U{i + 1}", f"SW{i + 1}"
                    own = [p for p in read[ic] if p.num == pin]
                    comp = SimpleNamespace(net_role="SW", role="inductor", ic_pin=pin,
                                           net=net, ref=f"L{i + 1}")
                    bound = SimpleNamespace(
                        ic_ref=ic, companions=[comp],
                        wide_nets=[(SimpleNamespace(net_role="SW",
                                                    width_mm=ESCAPE_WIDTH_MM), net)])
                    for wire in generate_sw_escape(
                            bound, circuit, pcb, width_mm=ESCAPE_WIDTH_MM,
                            edge_clear_mm=ESCAPE_EDGE_CLEAR_MM):
                        res["wires"] += 1
                        start = min(p.rect.distance(*wire.points[0]) for p in own)
                        if ROTATIONS[i] % 90 == 0 and start < margin / 2.0:
                            kind = 0 if any(p.moved for p in own) else 1
                            res["sw_start_off_copper_mm"][kind] = max(
                                res["sw_start_off_copper_mm"][kind], start)
                        for p in read[ic]:
                            if p.num == pin or p.oblique or p.trapezoid or p.num == "10":
                                continue
                            near = min(_segment_to_rect(a, b, p.rect) for a, b in
                                       zip(wire.points, wire.points[1:], strict=False))
                            if near < margin - 1e-6:
                                res["crowded"][0 if p.moved else 1] += 1
                    for wire in generate_wide_net_escapes(
                            bound, circuit, pcb, edge_clear_mm=ESCAPE_EDGE_CLEAR_MM):
                        res["wide_wires"] += 1
                        if ROTATIONS[i] % 90:
                            continue
                        kind = 0 if any(p.moved for p in own) else 1
                        res["wide_start_off_copper_mm"][kind] = max(
                            res["wide_start_off_copper_mm"][kind],
                            min(p.rect.distance(*wire.points[0]) for p in own))
    return res


def _segment_to_rect(a, b, rect: PadRect, steps: int = 200) -> float:
    """Distance from segment ``ab`` to a pad box, sampled (0.05 mm on 10 mm)."""
    return min(rect.distance(a[0] + (b[0] - a[0]) * t / steps, a[1] + (b[1] - a[1]) * t / steps)
               for t in range(steps + 1))


# --- a footprint that draws nothing but pads --------------------------------------

BARE = "Bare3561:OffsetOnly"
_BARE_MOD = """(footprint "OffsetOnly"
	(version 20241229)
	(generator "silkroute_test_3561")
	(layer "F.Cu")
	(descr "Hand-written for SR-3561: pads only, two of them with a drill offset at the edge")
	(property "Reference" "REF**" (at 0 -2.5 0) (layer "F.Fab") (hide yes)
		(effects (font (size 1 1) (thickness 0.15))))
	(property "Value" "OffsetOnly" (at 0 3.5 0) (layer "F.Fab") (hide yes)
		(effects (font (size 1 1) (thickness 0.15))))
	(attr smd)
	(pad "1" smd rect (at -2 0) (size 1 1) (layers "F.Cu" "F.Mask" "F.Paste"))
	(pad "2" smd rect (at 2 0) (size 1 1) (drill (offset 0.5 0)) (layers "F.Cu" "F.Mask" "F.Paste"))
	(pad "3" smd rect (at 0 1.5) (size 1.4 1) (drill (offset 0.3 0.4))
		(layers "F.Cu" "F.Mask" "F.Paste"))
	(pad "4" smd rect (at 0 -1.5) (size 1.4 1) (layers "F.Cu" "F.Mask" "F.Paste"))
	(embedded_fonts no)
)
"""


#: A 5 x 5 land grid at 0.8 mm — an area array to ``bga_escape`` — whose lands
#: B2 and D4 are rect pads with a drill offset.
GRID = "Bare3561:Grid5x5"
_GRID_OFFSET = {"B2": (0.1, 0.05), "D4": (-0.08, 0.12)}


def _grid_mod() -> str:
    pads = []
    for r, row in enumerate("ABCDE"):
        for c in range(5):
            num = f"{row}{c + 1}"
            off = _GRID_OFFSET.get(num)
            drill = f" (drill (offset {off[0]} {off[1]}))" if off else ""
            pads.append(f'\t(pad "{num}" smd rect (at {(c - 2) * 0.8:g} {(r - 2) * 0.8:g}) '
                        f'(size 0.4 0.4){drill} (layers "F.Cu" "F.Mask" "F.Paste"))')
    return _BARE_MOD.replace("OffsetOnly", "Grid5x5").split("\t(pad", 1)[0] + "\n".join(
        pads) + "\n\t(embedded_fonts no)\n)\n"


def write_bare_library(root) -> str:
    """Write :data:`BARE` and :data:`GRID` under ``root`` and return the
    directory to point ``KICAD_FOOTPRINT_DIR`` at."""
    lib = root / "lib" / "Bare3561.pretty"
    lib.mkdir(parents=True, exist_ok=True)
    (lib / "OffsetOnly.kicad_mod").write_text(_BARE_MOD)
    (lib / "Grid5x5.kicad_mod").write_text(_grid_mod())
    return str(root / "lib")


def pin_gap_errors(tmp_path, fp_id: str) -> dict[str, float]:
    """``placement_suite.extract_poses``: a companion's ``nearest_gap`` — the
    edge gap from its nearest pad to the IC pin — against the same gap between
    the two pads' boxes in the file. The companion is ``fp_id`` on each side at
    :data:`ROTATIONS`, beside pin 1 of a front-side SOIC-8. ``{side: worst}``."""
    from types import SimpleNamespace

    from kicad_mcp.authoring.pcb.footprint_geom import rect_gap
    from kicad_mcp.authoring.recipes.placement_suite import extract_poses
    out = {}
    for side in ("front", "back"):
        parts = []
        for i, rot in enumerate(ROTATIONS):
            parts.append({"ref": f"U{i + 1}", "value": "X", "footprint": "SOIC-8",
                          "layer": "F.Cu", "at_mm": [100 + i * 60, 100], "rotation_deg": 0})
            parts.append({"ref": f"C{i + 1}", "value": "X", "footprint": fp_id,
                          "layer": "B.Cu" if side == "back" else "F.Cu",
                          "at_mm": [90 + i * 60, 97], "rotation_deg": rot})
        spec = {"parts": parts, "nets": []}
        pcb = tmp_path / f"gap_{side}.kicad_pcb"
        build_pcb(spec, pcb, place_board=False, center_on_page=False)
        read = read_file_pads(pcb)
        worst = 0.0
        for i in range(len(ROTATIONS)):
            ic, comp = f"U{i + 1}", f"C{i + 1}"
            bound = SimpleNamespace(ic_ref=ic, companions=[SimpleNamespace(
                ref=comp, net_role="VIN", role="input", ic_pin="1", order=0)])
            pose = extract_poses(pcb, bound, spec).poses[comp]
            (pin,) = [p for p in read[ic] if p.num == "1"]
            want = min(rect_gap(p.box, pin.box) for p in read[comp])
            worst = max(worst, abs(pose.nearest_gap - want))
        out[side] = worst
    return out
