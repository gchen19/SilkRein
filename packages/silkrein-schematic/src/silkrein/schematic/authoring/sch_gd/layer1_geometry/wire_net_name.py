"""SR-1001 — name a WIRE-rendered net, so the artifact keeps the spec's net name.

THE GAP. ``classify_net`` decides per net whether to draw a WIRE or emit LABELs.
A wire is the legible choice and usually the right one — but a wire carries no
name. KiCad then derives the node name from its topology, so a net the caller
declared as ``VOUT`` exports as ``Net-_C1-Pad1_``, and every downstream consumer
that addresses nodes BY SPEC NAME misses it. ``spice_simulate`` is the loudest
(``VOUT not in op data``, SR-1001), but the same loss hits netlist diffing, test
point plans, and anyone reading the sheet.

Measured on the whole corpus, 2026-09-05, at each fixture's recorded combo:
**156 of 654 declared net names (23.9 %) never reach the shipped schematic**,
across 101 fixtures — up to 80 % on ``signal_bus_crossing`` and 75 % on
``flasher_astable``. It is not a SPICE edge case; it is a general loss of the
caller's naming.

WHY NOT ``port_labels``. That lever (Scope D) fixes the same defect class for
*external-interface* nets, and its docstring names the opamp OUT bug in exactly
these terms. It does not help here: measured with ``port_labels=True`` on
``flasher_astable`` / ``signal_bus_crossing`` / ``opamp_inverter`` /
``dual_ldo_power_tree``, the lost-name count is **identical** (6/8/1/2). The nets
this module names are INTERNAL, which is precisely the set ``detect_port_nets``
excludes.

WHY ONE LABEL, NOT A CONVERSION TO LABELS. The terminal-fuse gate already has a
net→labels conversion, and it is expensive: it deletes the wires and emits a
label at EVERY pin of the net. KiCad needs no such thing — a single net label
anywhere on the wire names the whole net. Verified end to end through
``kicad-cli sch export netlist --format spice`` on the ``rc_lowpass`` spec:

    legacy engine                       nodes = /VIN  /VOUT  GND
    sch_gd (today)                      nodes = /VIN  Net-_C1-Pad1_  GND
    sch_gd + ONE label on the VOUT wire nodes = /VIN  /VOUT  GND

So the cost is one text glyph per net, and the wires are untouched.

PLACEMENT IS REFUSAL-FIRST. Every candidate anchor is measured with the
scorer-faithful label footprint (``_port_label_bbox``, the same geometry
``obstacle_pool_parser`` registers) against bodies, existing labels, pin text,
Reference/Value zones, power glyphs and the labels this pass has already placed.
**If nothing is clear, the net is left unnamed** and the reason is recorded.

A label also grows the CLUSTER box its net belongs to — ``_expanded_subsystem_
boxes`` unions every label glyph into the box of its nearest part's subsystem —
and a box that grows into its neighbour is a ``cluster_bbox_overlap`` HARD. That
is emergent: no per-object keepout can see it, and on the first cut of this pass
it cost exactly one fixture (``diff_pair_mirror``) a HARD (SR-1419).

So the cluster check is part of the refusal too, and it models the detector
rather than approximating it: for each candidate the label's bbox is unioned
into its own cluster's box exactly as the serializer will, and the candidate is
rejected if that grown box — padded to the RECTANGLE ``emit_subsystem_box``
draws, which is what the detector reads (SR-1474) — overlaps any OTHER cluster's.
Accepted labels update the running boxes, so successive names on one sheet
accumulate the way the emit will. Sheets with fewer than two clusters skip the
check — the detector cannot fire there, so refusing would cost names for
nothing.

The boxes handed in must be the ones the serializer will draw, which is why the
pass runs as the LAST label actor of ``_run_once`` (SR-1474): read any earlier,
they were stale by up to 3.82 mm per edge on the corpus's multi-subsystem
fixtures, and ``signal_bus_crossing`` shipped a 4.25 mm cluster overlap off a
label the check had found clear.

None of that reaches the shipped artifact while the flag is off, which is why
the two-sided SR-1261 corpus floor is untouched by this commit.

LAST-ACTOR, default OFF, byte-identical when off — the ``port_labels`` contract.
"""
from __future__ import annotations

from ..ir import Geometry, LabelGlyph
from .port_label import _port_label_bbox

_XY = tuple[float, float]

# Anchor candidates are taken at these fractions along each wire segment. The
# midpoint first (furthest from both junctions, so the text is least likely to
# land on a neighbouring stub), then the quarter points as fallbacks.
_FRACTIONS = (0.5, 0.25, 0.75, 0.35, 0.65)

# A label anchored closer than this to either end of its segment sits on the
# junction/pin the segment terminates at, where the scorer's connection pad
# overlaps the pin's own text. One grid step.
_END_MARGIN_MM = 1.27

# (rotation, justify) pairs tried at each anchor, in order. 0/left reads
# left-to-right off the wire, which is the house convention for a net label;
# the others let a crowded anchor still find air.
_ORIENTATIONS = ((0, "left"), (0, "right"), (90, "left"), (90, "right"))


def _as_boxes(zones) -> list[tuple]:
    """Normalise a keep-out entry to a flat list of bboxes.

    ``pin_text_zones_by_pad`` and ``annotation_zones_by_ref`` both key by ref/pad
    but differ in shape — one hands back a single box, the other a tuple of the
    Reference and Value boxes. A flat 4-tuple of floats IS one box; anything else
    is a container of them.
    """
    if not zones:
        return []
    if (len(zones) == 4 and all(isinstance(v, (int, float)) for v in zones)):
        return [tuple(zones)]
    out: list[tuple] = []
    for z in zones:
        out.extend(_as_boxes(z))
    return out


def _bb_overlaps(a: tuple, b: tuple) -> bool:
    return not (a[2] <= b[0] or a[0] >= b[2] or a[3] <= b[1] or a[1] >= b[3])


def _segments_for_net(geometry: Geometry, net: str) -> list[tuple[_XY, _XY]]:
    """The net's wire segments, longest first — a long run has the most air."""
    segs = [(w.a, w.b) for w in geometry.wires if w.net == net]
    segs.sort(key=lambda s: -(abs(s[0][0] - s[1][0]) + abs(s[0][1] - s[1][1])))
    return segs


def _anchors(seg: tuple[_XY, _XY]) -> list[_XY]:
    (ax, ay), (bx, by) = seg
    length = abs(bx - ax) + abs(by - ay)
    if length < 2 * _END_MARGIN_MM:
        return []
    out: list[_XY] = []
    for f in _FRACTIONS:
        if min(f, 1.0 - f) * length < _END_MARGIN_MM:
            continue
        out.append((ax + (bx - ax) * f, ay + (by - ay) * f))
    return out


def _label_box(net: str, at, rotation, justify, hex_nets) -> tuple | None:
    """The scorer-faithful footprint, or None when it cannot be sized.

    A leaf so its ``try`` is not inside a loop: a symbol the catalog cannot
    measure must skip that one obstacle, never abort the keep-out.
    """
    try:
        return _port_label_bbox(net, at, int(rotation), justify or "left",
                                hex_nets)
    except Exception:
        return None


def _power_box(ps, hex_nets) -> tuple | None:
    """Render footprint of a power glyph, or None when it cannot be sized."""
    from ...sch.label_geometry import bboxes_for_power_symbol_rotations
    try:
        table = bboxes_for_power_symbol_rotations(
            ps.net, ps.sym_at or ps.at, lib_id=(ps.lib or ""))
        return table.get(int(ps.rotation) % 360, table[0])
    except Exception:
        return None


def _union(a: tuple, b: tuple) -> tuple:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _cluster_of(nearest_subsystem, clusters, anchor):
    """Which cluster a label at ``anchor`` will be unioned into, or None.

    Mirrors `_expanded_subsystem_boxes`' assignment (nearest part-body centre),
    which is supplied as a callable so this module needs no part geometry.
    """
    if clusters is None or nearest_subsystem is None:
        return None
    sub = nearest_subsystem(anchor)
    return sub if sub in clusters else None


def _drawn_rect(box: tuple) -> tuple:
    """The rectangle `emit_subsystem_box` will DRAW around a cluster box.

    `_detect_cluster_bbox_overlap` reads the drawn ``(rectangle …)`` — content
    box + ``SUBSYSTEM_BOX_MARGIN`` on every side + ``SUBSYSTEM_TITLE_HEIGHT``
    on top — not the content box. Two content boxes 5 mm apart are therefore
    two rectangles overlapping by 0.08 mm, a HARD. SR-1474: the refusal compared
    content boxes, so it believed every corridor 5.08 mm wider (10.08 mm
    vertically) than the sheet has; on ``signal_bus_crossing`` a label 0.12 mm
    clear of the neighbouring box shipped a 4.25 mm cluster overlap.
    """
    from ...sch.emit import SUBSYSTEM_BOX_MARGIN as _M
    from ...sch.emit import SUBSYSTEM_TITLE_HEIGHT as _TH
    x0, y0, x1, y1 = box
    return (x0 - _M, y0 - _M - _TH, x1 + _M, y1 + _M)


def _would_collide_clusters(clusters, nearest_subsystem, anchor, bb) -> bool:
    """True if placing this label grows its cluster into another cluster's box.

    This is `_detect_cluster_bbox_overlap`'s rule, evaluated one label early: it
    compares the GROWN box against the others, not the label against them, which
    is why a per-object keepout could never have caught it (SR-1419) — and it
    compares them as DRAWN (`_drawn_rect`), which is what the detector sees
    (SR-1474).
    """
    sub = _cluster_of(nearest_subsystem, clusters, anchor)
    if sub is None:
        return False
    grown = _drawn_rect(_union(clusters[sub], bb))
    for other, box in clusters.items():
        if other == sub:
            continue
        if _bb_overlaps(grown, _drawn_rect(box)):
            return True
    return False


def _grow_cluster(clusters, nearest_subsystem, anchor, bb) -> None:
    sub = _cluster_of(nearest_subsystem, clusters, anchor)
    if sub is not None:
        clusters[sub] = _union(clusters[sub], bb)


def _first_clear_anchor(name: str, segs, hex_nets, bodies, taken,
                        clusters=None, nearest_subsystem=None):
    """First ``(anchor, rotation, justify, bbox)`` whose footprint hits nothing.

    Segments are tried longest-first (most air), anchors midpoint-first, and the
    orientations in reading-order preference. ``None`` when every candidate
    collides — the refusal that keeps this pass from ever placing an overlap.
    """
    for seg in segs:
        for cand in _anchors(seg):
            for r, j in _ORIENTATIONS:
                bb = _label_box(name, cand, r, j, hex_nets)
                if bb is None:
                    continue
                if any(_bb_overlaps(bb, ob) for ob in bodies):
                    continue
                if any(_bb_overlaps(bb, ob) for ob in taken):
                    continue
                if _would_collide_clusters(clusters, nearest_subsystem,
                                           cand, bb):
                    continue
                return cand, r, j, bb
    return None


def _occupied_boxes(geometry: Geometry, hex_nets, pin_text_zones,
                    annotation_zones) -> list[tuple]:
    """Everything already drawn that a new name must clear.

    Existing labels, pin text, Reference/Value zones and power glyphs. SR-1025's
    lesson is why the annotation zones are here: a placement blind to them parks
    on a caption's nominal anchor, the serialize-time occupancy pass has nowhere
    left to put it, and the caption stack surfaces as a COSMETIC rise instead.
    Measured — without them, 3 of 6 probe fixtures rose on lex slots 2-3.
    """
    taken = [b for b in (_label_box(lab.net, lab.at, lab.rotation, lab.justify,
                                    hex_nets)
                         for lab in geometry.labels) if b is not None]
    for zones_by_key in (pin_text_zones, annotation_zones):
        for zones in (zones_by_key or {}).values():
            taken.extend(_as_boxes(zones))
    taken.extend(b for b in (_power_box(ps, hex_nets)
                             for ps in geometry.power_symbols) if b is not None)
    return taken


def name_wired_nets(
    geometry: Geometry,
    circuit,
    *,
    ref_bboxes: dict,
    power_symbol_for=None,
    pin_text_zones: dict | None = None,
    annotation_zones: dict | None = None,
    cluster_boxes: dict | None = None,
    nearest_subsystem=None,
    diag=None,
    report: dict | None = None,
) -> int:
    """Place at most one net label on each unnamed, wire-rendered spec net.

    Returns the number of labels placed. Skips a net when it already carries a
    label, when it renders as a power symbol, when it has no wire long enough to
    hold a label, or when every candidate anchor collides. Returns 0 and mutates
    nothing on a geometry whose nets are all already named.
    """
    labelled = {lab.net for lab in geometry.labels}
    powered = {ps.net for ps in geometry.power_symbols}
    hex_nets = getattr(geometry, "hex_label_nets", ()) or ()

    bodies = list(ref_bboxes.values())
    taken = _occupied_boxes(geometry, hex_nets, pin_text_zones, annotation_zones)
    # Fewer than two clusters ⇒ `_detect_cluster_bbox_overlap` returns early, so
    # there is nothing to protect and refusing on it would only lose names.
    clusters = (dict(cluster_boxes)
                if cluster_boxes and len(cluster_boxes) >= 2 else None)
    # SR-1474 instrument: what this pass BELIEVED about the clusters, so a caller
    # can hold it against the rectangles the serializer actually draws.
    if report is not None:
        report["cluster_boxes_hook"] = dict(cluster_boxes or {})
        report["placed"] = []
        report["refused"] = []

    placed = 0
    for net in circuit.nets:
        name = getattr(net, "name", None)
        if not name or name in labelled or name in powered:
            continue
        if power_symbol_for is not None and power_symbol_for(name):
            continue
        segs = _segments_for_net(geometry, name)
        if not segs:
            continue
        pick = _first_clear_anchor(name, segs, hex_nets, bodies, taken,
                                   clusters, nearest_subsystem)
        if pick is None:
            if report is not None:
                report["refused"].append(name)
            if diag is not None:
                diag.record(
                    component="wire_net_name", subject=name,
                    decision="unnamed", rule="no_clear_anchor",
                    rationale=f"net {name} renders as a wire and every candidate "
                              f"anchor on its {len(segs)} segment(s) collides; "
                              f"left unnamed rather than placing an overlap")
            continue
        anchor, rot, just, bb = pick
        geometry.labels.append(
            LabelGlyph(at=anchor, net=name, rotation=float(rot), justify=just))
        taken.append(bb)
        # The accepted label really does grow its cluster; carry that forward so
        # the next net is judged against the box this one leaves behind.
        _grow_cluster(clusters, nearest_subsystem, anchor, bb)
        labelled.add(name)
        placed += 1
        if report is not None:
            report["placed"].append({
                "net": name, "at": anchor, "rotation": rot, "justify": just,
                "bbox": bb,
                "cluster": _cluster_of(nearest_subsystem, clusters, anchor)})
        if diag is not None:
            diag.record(
                component="wire_net_name", subject=name,
                decision="named", rule="wire_rendered_net",
                rationale=f"one net label at {anchor} (rot {rot}, {just}) so the "
                          f"exported netlist keeps the spec name")
    if report is not None:
        report["cluster_boxes_after"] = dict(clusters or cluster_boxes or {})
    return placed
