"""Board-level driver for the orientation-mark audit (SR-762, epic SR-758).

Reads a written ``.kicad_pcb`` — the only input that reflects what the fab
will actually receive — and grades every polarized/keyed part's orientation
mark. The geometry primitives and the "what counts as a mark" rule live in
:mod:`orientation_silk`; this module is the file-format half.

Reading the board rather than the spec is deliberate. The mark lives in the
**footprint**, and the emitter re-emits a library footprint verbatim, so the
board file is where the silk actually is. It also means this audit works on
boards this repo never emitted — solar_charger, or anything a user hands us.
"""
from __future__ import annotations

import math
from pathlib import Path

from silkrein.core.pad_copper import file_pad_box, is_custom_pad
from silkrein.core.pad_rect import file_pad_rect, pad_rect_delta, pad_shape_offset

from . import orientation_position as _where
from . import orientation_silk as _os
from .orientation_silk import OrientationAudit, PartMarkReport, Segment

# Graphic tags that carry silk geometry inside a footprint block.
_GFX_TAGS = ("fp_line", "fp_circle", "fp_arc", "fp_poly", "fp_rect")
# Point-bearing children of those tags.
_POINT_TAGS = ("start", "end", "center", "mid", "at")
# Circles/arcs are sampled into this many chords. Enough that a pin-1 dot's
# outline is not missed by a pad it actually sits on, cheap enough to run over
# a 115-part board.
_ARC_SAMPLES = 16


def _num(v, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _node_at(sexpr, node) -> tuple[float, float, float]:
    a = sexpr.first(node, "at")
    if a is None or len(a) < 3:
        return (0.0, 0.0, 0.0)
    return (_num(a[1]), _num(a[2]), _num(a[3]) if len(a) >= 4 else 0.0)


def _xy(sexpr, node, tag: str) -> tuple[float, float] | None:
    n = sexpr.first(node, tag)
    return (_num(n[1]), _num(n[2])) if n is not None and len(n) >= 3 else None


def _closed_ring(pts: list[tuple[float, float]]) -> list[Segment]:
    """Consecutive points joined into a closed loop of segments."""
    n = len(pts)
    return [(pts[i], pts[(i + 1) % n]) for i in range(n)] if n >= 2 else []


def _seg_fp_line(sexpr, node) -> list[Segment]:
    a, b = _xy(sexpr, node, "start"), _xy(sexpr, node, "end")
    return [(a, b)] if a and b else []


def _seg_fp_rect(sexpr, node) -> list[Segment]:
    a, b = _xy(sexpr, node, "start"), _xy(sexpr, node, "end")
    if not (a and b):
        return []
    (x0, y0), (x1, y1) = a, b
    return _closed_ring([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])


def _seg_fp_circle(sexpr, node) -> list[Segment]:
    c, e = _xy(sexpr, node, "center"), _xy(sexpr, node, "end")
    if not (c and e):
        return []
    r = math.hypot(e[0] - c[0], e[1] - c[1])
    return _closed_ring([
        (c[0] + r * math.cos(2 * math.pi * i / _ARC_SAMPLES),
         c[1] + r * math.sin(2 * math.pi * i / _ARC_SAMPLES))
        for i in range(_ARC_SAMPLES)])


def _seg_fp_arc(sexpr, node) -> list[Segment]:
    # Chord approximation through the three defining points is plenty for an
    # overlap test and avoids reconstructing the circumcircle.
    a, m, b = (_xy(sexpr, node, t) for t in ("start", "mid", "end"))
    return [(p, q) for p, q in ((a, m), (m, b)) if p and q]


def _seg_fp_poly(sexpr, node) -> list[Segment]:
    pts_node = sexpr.first(node, "pts")
    if pts_node is None:
        return []
    return _closed_ring([
        (_num(xy[1]), _num(xy[2])) for xy in pts_node[1:]
        if isinstance(xy, list) and sexpr.tag_of(xy) == "xy" and len(xy) >= 3])


_SEG_BUILDERS = {
    "fp_line": _seg_fp_line,
    "fp_rect": _seg_fp_rect,
    "fp_circle": _seg_fp_circle,
    "fp_arc": _seg_fp_arc,
    "fp_poly": _seg_fp_poly,
}


def _graphic_segments(sexpr, node) -> list[Segment]:
    """One silk graphic → footprint-local segments."""
    builder = _SEG_BUILDERS.get(sexpr.tag_of(node) or "")
    return builder(sexpr, node) if builder else []


def _layer_of(sexpr, node) -> str:
    lay = sexpr.first(node, "layer")
    return str(lay[1]).strip('"') if lay is not None and len(lay) >= 2 else ""


def _prop(sexpr, fp, name: str) -> str | None:
    for p in sexpr.find_all(fp, "property"):
        if len(p) >= 3 and str(p[1]).strip('"') == name:
            return str(p[2]).strip('"')
    return None


def _pad_rect_world(px: float, py: float, pw: float, ph: float,
                    fx: float, fy: float, frot: float, prot: float | None = None,
                    offset: tuple[float, float] = (0.0, 0.0),
                    rect_delta: tuple[float, float] = (0.0, 0.0),
                    ) -> tuple[float, float, float, float]:
    """World AABB of a rotated pad rectangle.

    The true box of the turned rectangle rather than one inflated by
    ``max(w, h)`` on both axes — the lazy form over-covers a 0.975 x 1.4 mm
    pad by 0.4 mm a side, which is enough to invent silk-over-pad findings on
    clean footprints.

    ``prot`` is the pad's own ``(at … A)`` — absolute in a board file, and the
    angle that orients the rectangle (SR-3442). ``frot`` only places the centre.
    A library pad drawn at 90° inside its footprint has ``A = frot + 90``;
    turning it by ``frot`` exchanged its width and height (SR-3460). ``None``
    is the emitter's own case, ``A = frot``. ``offset`` is the pad's drill
    ``(offset …)``, which moves the rectangle off the pad's position (SR-3503);
    ``rect_delta`` a trapezoid's, whose box holds its wide side (SR-3531).
    """
    return file_pad_rect((fx, fy, frot), (px, py, frot if prot is None else prot),
                         (pw, ph), offset, rect_delta).aabb()


def _read_parts(sexpr, doc) -> list[dict]:
    """Every footprint on the board, with silk / pads / courtyard in world mm."""
    parts: list[dict] = []
    for fp in sexpr.find_all(doc, "footprint"):
        name = str(fp[1]).strip('"') if len(fp) >= 2 else ""
        fx, fy, frot = _node_at(sexpr, fp)
        layer = _layer_of(sexpr, fp) or "F.Cu"
        want_silk = _os.silk_layers_for(layer)

        silk_segs: list[Segment] = []
        court_pts: list[tuple[float, float]] = []
        for child in fp[1:]:
            if not isinstance(child, list) or sexpr.tag_of(child) not in _GFX_TAGS:
                continue
            lay = _layer_of(sexpr, child)
            if lay == want_silk:
                silk_segs.extend(_graphic_segments(sexpr, child))
            elif lay.endswith(".CrtYd"):
                court_pts.extend(p for seg in _graphic_segments(sexpr, child)
                                 for p in seg)

        pads_world: list[tuple[float, float, float, float]] = []
        pad_names: set[str] = set()
        pads_local: list[_where.LocalPad] = []
        for pad in fp:
            if not isinstance(pad, list) or sexpr.tag_of(pad) != "pad":
                continue
            if len(pad) >= 2:
                pad_names.add(str(pad[1]).strip('"'))
            px, py, prot = _node_at(sexpr, pad)
            pads_local.append(_where.LocalPad(
                number=str(pad[1]).strip('"') if len(pad) >= 2 else "", x=px, y=py,
                smd=len(pad) >= 3 and (sexpr._sym(pad[2]) or str(pad[2])) == "smd",
                function=str(sexpr.value_of(pad, "pinfunction", "") or "")))
            if is_custom_pad(pad):
                # #310: a custom pad's (size …) is its anchor; the box of its copper
                pads_world.append(file_pad_box((fx, fy, frot), pad).aabb())
                continue
            size = sexpr.first(pad, "size")
            pw = _num(size[1]) if size is not None and len(size) >= 2 else 0.0
            ph = _num(size[2]) if size is not None and len(size) >= 3 else pw
            pads_world.append(_pad_rect_world(px, py, pw, ph, fx, fy, frot, prot,
                                              pad_shape_offset(pad),
                                              pad_rect_delta(pad)))

        # Courtyard in world mm; fall back to the pad extent when the footprint
        # carries none (the minimal emitter does not emit courtyards).
        if court_pts:
            world = [(fx + dx, fy + dy) for (dx, dy)
                     in (_os._rot(x, y, frot) for (x, y) in court_pts)]
            courtyard = (min(p[0] for p in world), min(p[1] for p in world),
                         max(p[0] for p in world), max(p[1] for p in world))
        elif pads_world:
            courtyard = (min(p[0] for p in pads_world),
                         min(p[1] for p in pads_world),
                         max(p[2] for p in pads_world),
                         max(p[3] for p in pads_world))
        else:
            courtyard = None

        silk_pts = [p for seg in silk_segs for p in seg]
        parts.append({
            "ref": _prop(sexpr, fp, "Reference") or "?",
            "footprint": name,
            "at": (fx, fy),
            "rot": frot,
            "layer": layer,
            "silk_segs": silk_segs,
            "silk_pts": silk_pts,
            "pads_world": pads_world,
            "pads_local": pads_local,
            "courtyard_local": (_os._bbox(court_pts) if court_pts else None),
            "pad_names": pad_names,
            "courtyard": courtyard,
        })
    return parts


def _grade_position(audit: OrientationAudit, p: dict, part_type: str | None) -> bool:
    """Compare the mark's place with pad 1 or the cathode (#859). ``True`` when it is at
    the wrong end, which is a finding; everything else short of ``ok`` is only listed."""
    ref = p["ref"]
    got = _where.mark_position(
        p["silk_segs"], p["pads_local"], ref=ref, part_type=part_type,
        footprint=p["footprint"], courtyard=p["courtyard_local"])
    if got.verdict == _where.UNCLEAR:
        audit.position_unclear[ref] = got.why
    elif got.verdict == _where.NOT_JUDGED:
        audit.position_not_judged[ref] = got.why
    elif got.verdict == _where.ONE_WAY:
        audit.fits_one_way.append(ref)
    elif got.verdict == _where.REPORTED:
        audit.capacitor_marks[ref] = got.why
    if got.verdict != _where.WRONG_END:
        return False
    audit.findings.append(PartMarkReport(
        ref=ref, footprint=p["footprint"], status="mark_at_wrong_end",
        detail=(f"the orientation mark is nearest pad {got.near_pad}, "
                f"{got.distance_mm} mm from {got.wanted}. As drawn, the part will be "
                "fitted turned by 180 degrees. Fix the FOOTPRINT's silkscreen"),
        mark_bbox_mm=_os.mark_bbox_world(p["silk_pts"], at=p["at"], rot_deg=p["rot"])))
    return True


def audit_orientation_marks(
    pcb: Path | str,
    *,
    part_types: dict[str, str] | None = None,
    pin_names: dict[str, set[str]] | None = None,
) -> OrientationAudit:
    """Grade every polarized/keyed part's orientation mark on a written board.

    ``part_types`` / ``pin_names`` carry the SYMBOL and PIN semantics the board
    file cannot supply — ``{ref: "led"}`` and ``{ref: {"A", "K"}}``. Callers
    that have the CircuitSpec should pass both; without them polarity falls
    back to the pad names present in the footprint and then to the
    reference-designator prefix — weaker, but never a guess from the footprint
    NAME, which the issue explicitly rules out.

    Returns an :class:`OrientationAudit`. Parts that are not polarized are
    listed in ``skipped_unpolarized`` and never produce findings, so a board of
    plain passives yields an empty report rather than noise.
    """
    from silkrein.core import sexpr  # lazy: heavy parse, only when auditing

    audit = OrientationAudit()
    try:
        doc = sexpr.load(pcb)
    except Exception as exc:
        audit.findings.append(PartMarkReport(
            ref="?", footprint="?", status="unreadable",
            detail=f"could not parse {pcb}: {exc}"))
        return audit

    parts = _read_parts(sexpr, doc)
    part_types = part_types or {}
    pin_names = pin_names or {}

    for p in parts:
        ref = p["ref"]
        # Synthetic no-net helpers (mounting holes, fiducials) are not parts.
        if not p["pads_world"] and not p["silk_segs"]:
            continue
        if not _os.is_polarized(
            ref=ref,
            part_type=part_types.get(ref),
            pin_names=pin_names.get(ref) or p["pad_names"],
            pad_count=len(p["pads_world"]),
        ):
            audit.skipped_unpolarized.append(ref)
            continue
        audit.checked.append(ref)

        if not _os.has_orientation_mark(p["silk_pts"]):
            audit.findings.append(PartMarkReport(
                ref=ref, footprint=p["footprint"],
                status="no_mark_in_footprint",
                detail=("the footprint's silkscreen is unchanged by a 180° "
                        "rotation, so it cannot indicate which way round the "
                        "part goes — fix the FOOTPRINT, not the placement")))
            continue
        if _grade_position(audit, p, part_types.get(ref)):
            continue

        marks = _os.rotate_segments(p["silk_segs"], at=p["at"], rot_deg=p["rot"])
        bbox = _os.segments_bbox(marks)

        # Silk printed across a mask opening is clipped at fab: on screen but
        # not on the board. Checked first — it is the invisible failure.
        over = next(
            ((q["ref"], pad) for q in parts for pad in q["pads_world"]
             if any(_os.segment_hits_rect(s, pad) for s in marks)), None)
        if over is not None:
            audit.findings.append(PartMarkReport(
                ref=ref, footprint=p["footprint"], status="silk_over_pad",
                detail=(f"the orientation mark crosses a pad of {over[0]}; "
                        f"silk over a mask opening is clipped at fab and "
                        f"disappears from the finished board"),
                mark_bbox_mm=bbox, obscured_by=over[0]))
            continue

        # A neighbour's body sitting on top of the mark.
        blocker = next(
            (q["ref"] for q in parts
             if q["ref"] != ref and q["courtyard"] is not None
             and q["layer"] == p["layer"]
             and any(_os.segment_hits_rect(s, q["courtyard"]) for s in marks)),
            None)
        if blocker is not None:
            audit.findings.append(PartMarkReport(
                ref=ref, footprint=p["footprint"], status="obscured",
                detail=(f"the orientation mark falls inside {blocker}'s "
                        f"courtyard — once populated, nobody can read it"),
                mark_bbox_mm=bbox, obscured_by=blocker))
    return audit
