"""SR-3000 — the pose of an oscillator whose crystal has a grounded case pad.

``oscillator_template`` copies a drawing made for a two-pad crystal. A four-pad can
needs more: a fourth tip with a GND glyph on it, and its group has to share an MCU's
edge with the labels on the OSC pins' neighbours. Blind judges preferred a crystal
drawn far away to that copy, because its captions and the neighbours' names landed on
each other and on its wires. This pose keeps the same topology and gives the text room:

* the case pad points AWAY from the chip (the symbol is mirrored when no rotation does
  that), so nothing sits between the two legs;
* each leg leaves on its OSC pin's own row and turns only at the crystal, past the
  ends of the neighbours' labels; where a label is longer than that, or a motif has
  already drawn there, the group slides along the edge to where it covers least;
* a leg joins the crystal's column one grid step outside the crystal pin's tip, so no
  wire touches the pin's number;
* the load caps stand ``_CAP_ROW`` above and below the crystal's axis, and the crystal's
  caption and case-pad glyph have the room between them to themselves;
* every caption of the group is placed here (``annotation_hints``), clear of the GND
  glyphs as the scorer sizes them, and each net's name flag (which the one-flag-per-net
  pass draws later) has a place kept for it.

Frame: ``u`` is the distance out from the OSC pins' column, ``v`` is screen-down.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field

from silkroute.core.authoring.sch.net_roles import is_power_net

from .geometry import body_world_bbox, pin_outward_unit, pin_world_position
from .label_geometry import (
    GLOBAL_LABEL_ARROW_LENGTH_MM,
    GLOBAL_LABEL_LATERAL_MM,
    LABEL_CONNECTION_PAD_MM,
    bboxes_for_label_rotations,
)

_G = 1.27
#: Cap rows, from the crystal's axis: the two caption lines and the case-pad glyph of
#: the crystal fit between them.
_CAP_ROW = 7.62
#: The row a leg turns in on, from the axis: the crystal's pin tips are at 3.81.
_TAP_ROW = 5.08
#: A GND glyph as the scorer sizes it: half width, length.
_GLYPH_W, _GLYPH_L = 1.3, 4.0
#: Cost of one of the group's own texts over another of its items: above any neighbour's.
_OWN = 8.0
#: Crystal column, from the OSC pins; preferred first. ``critical_attach_far`` allows 12 mm.
_COLS = (11.43, 10.16, 12.7, 8.89)
_REACH = 11.95
#: The leg's turn, from the crystal's column: the can's outline is 3.6 mm wide.
_TURNS = (5.08, 6.35, 7.62, 8.89)
_CHAR, _TEXT_H, _GAP = 1.1, 1.3, 1.3


@dataclass
class CasePadPose:
    positions: dict = field(default_factory=dict)
    mirrors: dict = field(default_factory=dict)
    wires: list = field(default_factory=list)
    hints: dict = field(default_factory=dict)
    #: net -> places its name flag may hang, best first: ``((x, y), way)``.
    flag_sites: dict = field(default_factory=dict)
    #: net -> the box kept for its name flag.
    flags: dict = field(default_factory=dict)
    #: How many of the solid boxes are bodies and glyphs (the rest are wires).
    n_bodies: int = 0
    #: Everything above, from the OSC pins' column out.
    box: tuple = ()


def _snap(v: float) -> float:
    return round(v / _G) * _G


def _hit(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _seg_box(a, b, pad=0.3):
    return (min(a[0], b[0]) - pad, min(a[1], b[1]) - pad,
            max(a[0], b[0]) + pad, max(a[1], b[1]) + pad)


def _text_box(anchor, text):
    """Left-justified, vertically centred."""
    x, y = anchor
    return (x, y - _TEXT_H / 2, x + _CHAR * len(text), y + _TEXT_H / 2)


def _seat(part, catalog, pins: dict, *, away=None, mirrors=(None,)):
    """``part`` placed so each pad of ``pins`` is on its target, or ``None``.

    ``away = (pads, (sx, 0))`` also asks that those pads point along ``sx``."""
    pads = list(pins)
    for mirror in mirrors:
        for rot in (0.0, 90.0, 180.0, 270.0):
            trial = dataclasses.replace(part, at_mm=(0.0, 0.0), rotation_deg=rot, mirror=mirror)
            x0, y0 = pin_world_position(trial, pads[0], catalog)
            tx, ty = pins[pads[0]]
            trial = dataclasses.replace(trial, at_mm=(tx - x0, ty - y0))
            at = {pad: pin_world_position(trial, pad, catalog) for pad in pads}
            if any(abs(c - t) > 0.05 for pad in pads
                   for c, t in zip(at[pad], pins[pad], strict=True)):
                continue
            if away and any((pin_world_position(trial, p, catalog)[0] - tx) * away[1] <= 0
                            for p in away[0]):
                continue
            return trial
    return None


def _edge_obstacles(motif, chip, catalog, pin_world, circuit, own_nets, sx, px):
    """What the OSC pins' neighbours will draw on this edge: a label along the pin's
    row, or (a supply pin) a glyph at its tip."""
    net_of = {(str(r), str(p)): n.name for n in circuit.nets for r, p in n.nodes}
    out = []
    for pad in catalog.pin_numbers(chip.symbol):
        tip = pin_world(motif.chip_ref, pad)
        net = net_of.get((motif.chip_ref, str(pad)))
        if tip is None or net is None or net in own_nets or abs(tip[0] - px) > 0.05:
            continue
        try:
            if abs(pin_outward_unit(chip, pad, catalog)[0] - sx) > 0.05:
                continue
        except Exception:
            continue
        power = is_power_net(net)
        reach = 5.08 if power else 0.4 + 1.08 * len(net)     # a plain label's ink
        top, bot = (2.54, 2.54) if power else (1.9, 0.4)
        far = px + sx * reach
        out.append((min(px, far), tip[1] - top, max(px, far), tip[1] + bot))
    return out


def _leg(tip, pad_tip, turn_x, row):
    """Pin row out to ``turn_x``, to the crystal pin's row, in to the crystal's column."""
    if abs(tip[1] - row) < 0.01:
        return [(tip, pad_tip)]
    return [(tip, (turn_x, tip[1])), ((turn_x, tip[1]), (turn_x, row)), ((turn_x, row), pad_tip)]


def _touch(a, b) -> bool:
    return any(_hit(_seg_box(*p[:2], pad=0.6), _seg_box(*q[:2], pad=0.6)) for p in a for q in b)


def _line_width(part) -> float:
    return _CHAR * (len(part.ref) + len(part.value or "")) + _GAP


def _caption(part, y, texts, hints, xl=None):
    """Reference and Value on one line at height ``y``: from ``xl``, else centred."""
    (ax, ay), val = part.at_mm, part.value or ""
    if xl is None:
        xl = ax - _line_width(part) / 2
    xv = xl + _CHAR * len(part.ref) + _GAP
    hints[part.ref] = ((xl - ax, y - ay, "left"), (xv - ax, y - ay, "left"))
    texts += [_text_box((xl, y), part.ref), _text_box((xv, y), val)]


def _stacked(part, y, step, texts, hints, xc):
    """Reference over Value, centred on ``xc``; ``y`` is the line nearest the part."""
    (ax, ay), val, out = part.at_mm, part.value or "", []
    for text, row in ((part.ref, y + min(step, 0.0)), (val, y + max(step, 0.0))):
        x = xc - _CHAR * len(text) / 2
        out.append((x - ax, row - ay, "left"))
        texts.append(_text_box((x, row), text))
    hints[part.ref] = tuple(out)


def _gnd_box(x, y):
    return (x - _GLYPH_W, y, x + _GLYPH_W, y + _GLYPH_L)


def _flag_box(name, at, way):
    """The box of ``name``'s flag at ``at`` pointing ``way`` (a screen unit vector)."""
    rot, justify = {(1, 0): (0, "left"), (-1, 0): (180, "right"),
                    (0, -1): (90, "left"), (0, 1): (270, "right")}[way]
    return bboxes_for_label_rotations(
        name, at, 1.27, arrow_length_mm=GLOBAL_LABEL_ARROW_LENGTH_MM,
        lateral_mm=GLOBAL_LABEL_LATERAL_MM, connection_pad_mm=LABEL_CONNECTION_PAD_MM,
        justify=justify)[rot]


def pose_case_pad(motif, chip, parts: dict, catalog, pin_world, circuit, *,
                  drawn_boxes=()) -> CasePadPose | None:
    """The least-covering pose, or ``None`` (the caller declines the motif).

    ``parts``: ref -> ``PartSpec`` with its emitted symbol resolved. ``drawn_boxes``:
    bodies and wires earlier motifs have drawn."""
    tips = [pin_world(motif.chip_ref, p) for p in (motif.xtal_in_pin, motif.xtal_out_pin)]
    if None in tips or abs(tips[0][0] - tips[1][0]) > 0.05:
        return None
    sx = pin_outward_unit(chip, motif.xtal_in_pin, catalog)[0]
    if abs(sx) < 0.5:
        return None
    # legs top to bottom: (chip tip, crystal pad, cap, its signal and GND pads, net, has R)
    legs = [(tips[0], motif.crystal_in_pad, motif.cap_in_ref, motif.cap_in_sig_pad,
             motif.cap_in_gnd_pad, motif.xtal_in_net, False),
            (tips[1], motif.crystal_out_pad, motif.cap_out_ref, motif.cap_out_sig_pad,
             motif.cap_out_gnd_pad, motif.xtal_out_net, motif.damp_r_ref is not None)]
    legs.sort(key=lambda leg: leg[0][1])
    own = {motif.xtal_in_net, motif.xtal_out_net, motif.damp_chip_net}
    around = [(b, 4.0) for b in drawn_boxes]
    around += [(b, 1.0) for b in _edge_obstacles(motif, chip, catalog, pin_world, circuit,
                                                 own, sx, tips[0][0])]
    mid = _snap((tips[0][1] + tips[1][1]) / 2)
    # A series R's captions: outside the legs, inside on one line, inside on two.
    r_texts = (0, 1, 2) if motif.damp_r_ref else (0,)
    turns = [(t, r) for r in r_texts for t in _TURNS]
    best = None
    for n_slide, slide in enumerate((0, 1, -1, 2, -2, 3, -3, 4, -4, 5, -5)):
        for n_col, col in enumerate(_COLS):
            for n_turn, (turn, r_text) in enumerate(turns):
                got = _try(motif, legs, parts, catalog, sx, col, turn, mid + slide * _G, r_text)
                if got is None:
                    continue
                pose, texts, solids = got
                cost = _choose_flags(pose, legs, motif, texts, solids, around, sx, tips[0][0])
                boxes = texts + solids
                near = tips[0][0] + sx * 2 * _G          # the pins' own escape band stays free
                xs = [near, *(b[0] if sx < 0 else b[2] for b in boxes)]
                pose.box = (min(xs) if sx < 0 else near, min(b[1] for b in boxes),
                            near if sx < 0 else max(xs), max(b[3] for b in boxes))
                cost += sum(w for b in boxes for o, w in around if _hit(b, o))
                key = (round(cost, 3), n_slide + n_turn + n_col)
                if best is None or key < best[0]:
                    best = (key, pose)
    return best[1] if best else None


def _choose_flags(pose, legs, motif, texts, solids, around, sx, px) -> float:
    """Keep a place for each net's name flag: the candidate that covers least, added to
    ``texts``. Returns what the group's own texts cost each other and its drawing."""
    wires = [(_seg_box(a, b, pad=0.1), (a, b), net) for a, b, net in pose.wires]
    body = solids[:pose.n_bodies]

    def cost(box, net, at):
        own = sum(_hit(box, o) for o in texts) + sum(_hit(box, o) for o in body)
        # Its own wires too, unless they end where it hangs and leave another way.
        own += sum(_hit(box, w) for w, seg, n in wires if n != net or at not in seg)
        return _OWN * own + sum(w for o, w in around if _hit(box, o))

    total = _OWN * sum(
        sum(_hit(t, o) for o in texts[k + 1:]) + sum(_hit(t, o) for o in body)
        + sum(_hit(t, w) for w, _seg, _n in wires) for k, t in enumerate(texts))
    nets = [(net, pose.flag_sites[net]) for _t, _p, _c, _s, _g, net, _r in legs]
    if motif.damp_r_ref:
        nets.append((motif.damp_chip_net, pose.flag_sites[motif.damp_chip_net]))
    for net, sites in nets:
        picks = [(cost(_flag_box(net, at, way), net, at), k, _flag_box(net, at, way))
                 for k, (at, way) in enumerate(sites)]
        c, _k, box = min(picks)
        total += c - sum(w for o, w in around if _hit(box, o))   # the caller adds those
        texts.append(box)
        pose.flags[net] = box
    return total


def _seat_crystal(motif, legs, parts, catalog, sx, xc, yc):
    """``(crystal, case pads, its two pin rows)`` with the case pad outward, or ``None``."""
    crystal = parts[motif.crystal_ref]
    half = abs(catalog.pin_local(crystal.symbol, legs[0][1])[0]
               - catalog.pin_local(crystal.symbol, legs[1][1])[0]) / 2
    rows = (yc - half, yc + half)
    if half <= 0 or any(((xc - t[0]) ** 2 + (r - t[1]) ** 2) ** 0.5 > _REACH
                        for (t, *_rest), r in zip(legs, rows, strict=True)):
        return None
    case = [p for p in catalog.pin_numbers(crystal.symbol)
            if p not in (motif.crystal_in_pad, motif.crystal_out_pad)]
    y1 = _seat(crystal, catalog, {legs[0][1]: (xc, rows[0]), legs[1][1]: (xc, rows[1])},
               away=(case, sx), mirrors=(None, "y"))
    return None if y1 is None else (y1, case, rows)


def _try(motif, legs, parts, catalog, sx, col, turn, yc, r_text):
    """One candidate: ``(pose, its texts, its other boxes)``, or ``None``."""
    px = legs[0][0][0]
    xc, xt = px + sx * col, px + sx * (col - turn)
    seat = _seat_crystal(motif, legs, parts, catalog, sx, xc, yc)
    if col - turn < 2 * _G - 0.01 or seat is None:
        return None
    y1, case, rows = seat
    pose = CasePadPose(positions={y1.ref: (y1.at_mm, y1.rotation_deg)},
                       mirrors={y1.ref: y1.mirror} if y1.mirror else {})
    texts, solids = [], [body_world_bbox(y1, y1.symbol, catalog)]
    runs = []
    for leg, row, up in zip(legs, rows, (-1, 1), strict=True):
        run = _draw_leg(motif, leg, row, up, parts, catalog, sx, xc, xt, yc, pose, texts,
                        solids, r_text)
        if run is None:
            return None
        runs.append(run)
    if _touch(*runs):
        return None
    # The crystal's caption: one line, above its case-pad stub and clear of the cap's glyph.
    body, w = solids[0], _line_width(y1)
    _caption(y1, yc - 2.5, texts, pose.hints,
             xl=body[2] + 0.9 if sx > 0 else body[0] - 0.9 - w)
    solids.append(_gnd_box(*pin_world_position(y1, case[0], catalog)))
    pose.n_bodies = len(solids)
    solids += [_seg_box(*w[:2]) for w in pose.wires]
    return pose, texts, solids


def _draw_leg(motif, leg, row, up, parts, catalog, sx, xc, xt, yc, pose, texts, solids, r_text):
    """One leg: its cap, its wires and their captions, added to ``pose`` and the boxes.
    Returns the wires from the chip to the crystal, or ``None``."""
    tip, _pad, cref, sig, gnd, net, has_r = leg
    cap, tap = parts[cref], yc + up * _TAP_ROW
    length = abs(catalog.pin_local(cap.symbol, sig)[1] - catalog.pin_local(cap.symbol, gnd)[1])
    # One grid step out: a name flag hung on the cap's pin meets the leg with its point,
    # not its text.
    y_cap, x_sig = yc + up * _CAP_ROW, xc + sx * _G
    seated = _seat(cap, catalog, {sig: (x_sig, y_cap), gnd: (x_sig + sx * length, y_cap)})
    if seated is None or (y_cap - tap) * up < 2 * _G - 0.01 or (tap - row) * up < -0.01:
        return None
    pose.positions[cref] = (seated.at_mm, seated.rotation_deg)
    box = body_world_bbox(seated, seated.symbol, catalog)
    gx = x_sig + sx * length                              # its GND glyph
    solids += [box, _gnd_box(gx, y_cap)]
    # Above its cap, where no glyph hangs; the upper one starts off the crystal's column,
    # which a flag may stand on.
    if up < 0:
        near = xc + sx * 2.9
        xl = near if sx > 0 else near - _line_width(seated)
        _caption(seated, box[1] - 1.1, texts, pose.hints, xl=xl)
    else:
        _caption(seated, box[1] - 0.85, texts, pose.hints)
    pose.flag_sites[net] = [((x_sig, y_cap), (-sx, 0)), ((xc, y_cap), (0, up)),
                            ((xc, y_cap), (-sx, 0)), ((xc, tap), (sx, 0)), ((xc, tap), (-sx, 0))]
    run = [(a, b, net) for a, b in _leg(tip, (xc, tap), xt, tap)]
    if has_r:
        run = _with_damp(motif, parts, catalog, tip, sx, xc, tap, up, pose, texts, solids,
                         r_text)
    if run is not None:
        pose.wires += [*run, ((xc, tap), (xc, row), net), ((xc, tap), (xc, y_cap), net),
                       ((xc, y_cap), (x_sig, y_cap), net)]
        pose.wires = [w for w in pose.wires if w[0] != w[1]]
    return run


def _with_damp(motif, parts, catalog, tip, sx, xc, row, up, pose, texts, solids, r_text):
    """Put the series R on the leg's horizontal run: the leg's wires without the stretch
    the body takes, or ``None`` when no run is long enough."""
    r = parts[motif.damp_r_ref]
    span = abs(catalog.pin_local(r.symbol, motif.damp_r_chip_pad)[1]
               - catalog.pin_local(r.symbol, motif.damp_r_xtal_pad)[1])
    # The pin's own row all the way to the crystal's column, when it is past the
    # leg's row; else the leg's row after the turn.
    if (tip[1] - row) * up >= -0.01:
        y_r, start = tip[1], tip[0] + sx * _G
        head = [(tip, (start, y_r))]
        tail = [((start + sx * span, y_r), (xc, y_r))]
        if abs(y_r - row) > 0.01:
            tail.append(((xc, y_r), (xc, row)))
        bend = (start, y_r)
    else:
        y_r, start = row, xc - sx * span
        turn_x = tip[0] + sx * 2 * _G
        if (start - turn_x) * sx < -0.01:
            return None
        head = [(tip, (turn_x, tip[1])), ((turn_x, tip[1]), (turn_x, row))]
        if abs(start - turn_x) > 0.01:
            head.append(((turn_x, row), (start, row)))
        tail = []
        bend = (turn_x, row)
    if (xc - (start + sx * span)) * sx < -0.01:
        return None
    seated = _seat(r, catalog, {motif.damp_r_chip_pad: (start, y_r),
                                motif.damp_r_xtal_pad: (start + sx * span, y_r)})
    if seated is None:
        return None
    pose.positions[r.ref] = (seated.at_mm, seated.rotation_deg)
    box = body_world_bbox(seated, seated.symbol, catalog)
    solids.append(box)
    pose.flag_sites[motif.damp_chip_net] = [
        (bend, (0, -up)), (bend, (0, up)), (tip, (0, -up)), (tip, (0, up))]
    if r_text:                                                # inside the legs
        y, step = (box[1] - 1.1, -1.9) if up > 0 else (box[3] + 1.1, 1.9)
    else:
        y, step = (box[3] + 1.1, 1.9) if up > 0 else (box[1] - 1.1, -1.9)
    if r_text == 2:
        _stacked(seated, y, step, texts, pose.hints, seated.at_mm[0])
    else:
        near, width = tip[0] + sx * 0.7, _line_width(seated)
        xl = near if sx > 0 else near - width
        _caption(seated, y, texts, pose.hints, xl=xl if not r_text else None)
    return ([(a, b, motif.damp_chip_net) for a, b in head]
            + [(a, b, motif.xtal_out_net) for a, b in tail if a != b])


def keepout_boxes(engaged, parts: dict, hints: dict) -> dict:
    """``{key: box}`` of the room every drawn group reserved, and of its captions: what the
    router has to take another net's run round (as it does a flag's outline)."""
    out = {}
    for e in engaged:
        for i, box in enumerate(e.get("reserved", ())):
            out[f"@{e['template']}/{'-'.join(e.get('owns_refs', ()))}/{i}"] = tuple(box)
        for ref in sorted(e.get("owns_refs", ()) if e.get("reserved") else ()):
            if ref in parts and ref in hints:
                (x, y), p = parts[ref].at_mm, parts[ref]
                for i, (hint, text) in enumerate(zip(hints[ref], (p.ref, p.value or ""),
                                                     strict=True)):
                    out[f"@{ref}/{i}"] = _text_box((x + hint[0], y + hint[1]), text)
    return out


def reserved_rooms(engaged, parts: dict) -> tuple:
    """``(ref, box)`` of every reserved box, as an offset from the group's first part."""
    out = []
    for e in engaged:
        refs = [r for r in sorted(e.get("owns_refs", ())) if r in parts]
        for b in e.get("reserved", ()) if refs else ():
            x, y = parts[refs[0]].at_mm
            out.append((refs[0], (b[0] - x, b[1] - y, b[2] - x, b[3] - y)))
    return tuple(out)
