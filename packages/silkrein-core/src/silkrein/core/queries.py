"""Read-only query surface over a PCB (Phase 3): the one open in KiCad, or a file.

The first four take ``pcb_path`` (#873): with it they answer from that ``.kicad_pcb``
(:mod:`silkrein.core.file_queries`; no KiCad, no ``kipy``), without it from the board
open in KiCad. Both give the same keys and units, and ``source`` says which was read.

All functions are JSON-friendly — they never return raw kipy wrappers. Connect
helpers + layer resolution live in :mod:`kicad_mcp.ipc`; this module stays
focused on "give me the state" rather than "change the state."

Functions:
  * :func:`find_footprints` — filter footprints by value/prefix/layer/rect/net.
  * :func:`describe_net` — full breakdown of a named net.
  * :func:`describe_region` — everything reaching into an (x, y, w, h) rect.
  * :func:`board_summary` — dims, stackup, counts, DRC summary.
  * :func:`diff_boards` — structural diff of two ``.kicad_pcb`` files (offline).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from . import ipc, region_geometry
from . import query_answers as answers
from .cli import KiCadCli
from .query_answers import LIVE
from .run_report import snapshot_error

# --- small helpers shared across queries ---


def _live_board(tool: str) -> tuple[Any, dict | None]:
    """``(board, None)``, or ``(None, refusal)`` that names the way without KiCad."""
    board, err = ipc._connect_board()
    if err is None:
        return board, None
    return None, answers.refused(
        LIVE, f"{tool} without pcb_path reads the board open in KiCad, and KiCad cannot be "
        f"reached here ({err['reason']}). Pass pcb_path to read a file.")


def _footprint_bbox_mm(board, fp) -> Optional[tuple[float, float, float, float]]:
    """Return (x, y, w, h) mm for a footprint's bbox, or None if kipy refuses."""
    bb = board.get_item_bounding_box(fp)
    if bb is None:
        return None
    return (bb.pos.x / 1e6, bb.pos.y / 1e6, bb.size.x / 1e6, bb.size.y / 1e6)


def _build_pad_index(board) -> dict:
    """{pad_id_value: (fp_reference, pad_number)} for all pads on the board."""
    index: dict[str, tuple[str, Any]] = {}
    for fp in board.get_footprints():
        try:
            ref = fp.reference_field.text.value
        except Exception:
            ref = "?"
        for pad in fp.definition.pads:
            try:
                index[pad.id.value] = (ref, pad.number)
            except Exception:
                continue
    return index


def _fp_summary_extended(board, fp, pad_index: Optional[dict] = None) -> dict:
    """Same shape as ipc._footprint_summary, plus bbox if available."""
    base = ipc._footprint_summary(fp)
    bb = _footprint_bbox_mm(board, fp)
    if bb is not None:
        base["bbox_mm"] = {"x": bb[0], "y": bb[1], "w": bb[2], "h": bb[3]}
    return base


# --- find_footprints ---


def find_footprints(
    value: str | None = None,
    ref_prefix: str | None = None,
    layer: str | None = None,
    in_rect_mm: list | None = None,
    on_net: str | None = None,
    fixed: bool | None = None,
    constraints_path: str | None = None,
    *,
    pcb_path: Path | str | None = None,
) -> dict:
    """Filter the footprints of a board.

    Every filter is optional and AND-combined:
      * ``value`` — case-sensitive substring match against each footprint's value.
      * ``ref_prefix`` — reference starts with this (e.g. ``"C"`` for all caps).
      * ``layer`` — ``"F.Cu"`` / ``"B.Cu"`` / ``"BL_F_Cu"``. Matches footprint
        placement layer.
      * ``in_rect_mm`` — ``[x, y, w, h]`` in mm. A footprint matches if its bbox
        intersects the rect (inclusive).
      * ``on_net`` — net name. Footprint matches if any of its pads is on this net.
      * ``fixed`` — when ``True``/``False``, filter by placement-constraint
        membership. Requires ``constraints_path`` pointing at a
        ``.constraints.json`` sidecar. Useful for auditing the fixed set
        ("show me every ref under a constraint") or excluding it from a
        batch mutation plan.

    Returns ``{ok, source, count, footprints}``, each footprint as ``list_footprints``
    has it, with its ``bbox_mm``.
    """
    try:            # before any board is read, so misuse shows offline too
        wanted = answers.FootprintFilter.of(
            value=value, ref_prefix=ref_prefix, layer=layer, in_rect_mm=in_rect_mm,
            on_net=on_net, fixed=fixed, constraints_path=constraints_path)
    except ValueError as exc:
        return answers.refused(LIVE if pcb_path is None else answers.FILE, str(exc))
    if pcb_path is not None:
        from . import file_queries
        return file_queries.find_footprints(pcb_path, wanted)
    board, err = _live_board("find_footprints")
    return err or _find_live_footprints(board, wanted)


def _find_live_footprints(board, wanted: answers.FootprintFilter) -> dict:
    on_net: set[str] | None = None
    if wanted.on_net is not None:
        net = ipc._lookup_net(board, wanted.on_net)
        if net is None:
            return answers.no_such_net(LIVE, wanted.on_net)
        on_net = {it.id.value for it in board.get_items_by_net(net)
                  if type(it).__name__ == "Pad"}

    def text(read) -> str:
        try:
            return read().text.value
        except Exception:
            return ""

    out: list[dict] = []
    for fp in board.get_footprints():
        if not wanted.takes(text(lambda fp=fp: fp.reference_field),
                            text(lambda fp=fp: fp.value_field), int(fp.layer)):
            continue
        if on_net is not None and on_net.isdisjoint(p.id.value for p in fp.definition.pads):
            continue
        summary = _fp_summary_extended(board, fp)
        if wanted.reaches(summary.get("bbox_mm")):
            out.append(summary)
    return answers.footprints_answer(LIVE, out)


def _mm(v) -> tuple[float, float]:
    return (v.x / 1e6, v.y / 1e6)


def _track_entry(t) -> dict:
    """A track or arc summary with its ``kind``; an arc also carries ``mid_mm``."""
    is_arc = type(t).__name__ == "ArcTrack"
    out = {**ipc._track_summary(t), "kind": "arc" if is_arc else "segment"}
    if is_arc:
        out["mid_mm"] = list(_mm(t.mid))
    return out


# --- describe_net ---


def describe_net(net_name: str, *, pcb_path: Path | str | None = None) -> dict:
    """Return pads, tracks, vias, and zones on the named net.

    ``metrics`` sums the net's tracks: their length in all and by layer, the narrowest
    and the widest. It is the length of the copper drawn, stubs included and vias not,
    and not how far a signal travels.

    Pads are resolved back to their parent footprint references via the
    board-wide pad index (kipy's ``Pad`` wrapper doesn't carry a parent ref).

    ``tracks`` holds segments and arcs alike (#392): each says ``kind``
    (``segment`` | ``arc``) and an arc carries ``mid_mm``; ``counts.arcs``
    says how many of ``counts.tracks`` are arcs. An item of any other type is
    not dropped: ``other`` counts it under its kipy type name and
    ``counts.other`` is their total.

    ``copper_pieces`` says how many separate pieces of copper the net is in and which
    pads are on each, or why that is not decided (:mod:`silkrein.core.net_copper`).
    """
    if pcb_path is not None:
        from . import file_queries
        return file_queries.describe_net(pcb_path, net_name)
    board, err = _live_board("describe_net")
    if err:
        return err

    net = ipc._lookup_net(board, net_name)
    if net is None:
        return answers.no_such_net(LIVE, net_name)

    pad_index = _build_pad_index(board)
    items = board.get_items_by_net(net)

    pads: list[dict] = []
    tracks: list[dict] = []
    vias: list[dict] = []
    zones: list[dict] = []
    other: dict[str, int] = {}

    for it in items:
        kind = type(it).__name__
        if kind == "Pad":
            ref, num = pad_index.get(it.id.value, ("?", None))
            pads.append({
                "id": it.id.value,
                "footprint_ref": ref,
                "pad_number": num,
                "position_mm": [it.position.x / 1e6, it.position.y / 1e6],
            })
        elif kind in ("Track", "ArcTrack"):
            tracks.append(_track_entry(it))
        elif kind == "Via":
            vias.append(ipc._via_summary(it))
        elif kind == "Zone":
            try:
                layers = [ipc._layer_name(int(L)) for L in it.layers]
            except Exception:
                layers = []
            zones.append({
                "id": it.id.value,
                "layers": layers,
                "name": getattr(it, "name", None),
            })
        else:
            other[kind] = other.get(kind, 0) + 1

    return answers.net_answer(LIVE, net_name, pads=pads, tracks=tracks, vias=vias,
                              zones=zones, other=other,
                              copper_pieces=_live_pieces(board, net_name))


def _live_pieces(board, net_name: str) -> dict:
    """Read from the board's text, as a file's are, so the two cannot disagree."""
    from . import file_queries
    from .net_copper import not_decided
    try:
        return file_queries.pieces_in_text(board.get_as_string(), net_name)
    except Exception as exc:  # KiCad busy, or closed since: the rest of the answer stands
        return not_decided(f"the board's text could not be had from KiCad and read: {exc}")


# --- describe_region ---


def _polygon_rings_mm(poly) -> list[list[tuple[float, float]]]:
    """A kipy ``PolygonWithHoles`` as point rings, its arc nodes flattened."""
    rings = []
    for line in (poly.outline, *poly.holes):
        ring: list[tuple[float, float]] = []
        for node in line.nodes:
            if node.has_arc:
                ring += region_geometry.arc_points(
                    _mm(node.arc.start), _mm(node.arc.mid), _mm(node.arc.end))
            elif node.has_point:
                ring.append(_mm(node.point))
        rings.append(ring)
    return rings


def _region_zone(z, rect: region_geometry.Rect) -> dict | None:
    """The summary of a zone whose outline or fill reaches ``rect``, else None."""
    net = z.net
    return answers.zone_in_region({
        "id": z.id.value,
        "name": z.name,
        "net": net.name if net is not None else None,
        "layers": [ipc._layer_name(int(layer)) for layer in z.layers],
        "rule_area": bool(z.is_rule_area()),
    }, _polygon_rings_mm(z.outline), {
        ipc._layer_name(int(layer)): [_polygon_rings_mm(p) for p in polys]
        for layer, polys in z.filled_polygons.items()}, rect)


def describe_region(x_mm: float, y_mm: float, w_mm: float, h_mm: float, *,
                    pcb_path: Path | str | None = None) -> dict:
    """Return every footprint/track/via/zone reaching into an (x, y, w, h) rect in mm.

    Semantics (#249):
      * Footprints — bbox-overlap test.
      * Tracks, arcs included — any of the copper, its width counted, reaches
        the rect. ``relation`` is ``inside`` when the whole centre line is in
        the rect, else ``crosses``; ``kind`` is ``segment`` or ``arc``.
      * Vias — the via's pad reaches the rect; ``relation`` is ``inside`` when
        its centre is in the rect, else ``crosses``.
      * Zones — the outline or a filled polygon overlaps the rect.
        ``filled_layers_in_region`` names the layers with copper there: an
        empty list is a rule area, an unfilled zone, or a gap in the pour.
    """
    target = (float(x_mm), float(y_mm), float(w_mm), float(h_mm))
    if pcb_path is not None:
        from . import file_queries
        return file_queries.describe_region(pcb_path, target)
    board, err = _live_board("describe_region")
    if err:
        return err

    footprints = (_fp_summary_extended(board, fp) for fp in board.get_footprints())
    tracks = (answers.track_in_region(_track_entry(t), target) for t in board.get_tracks()
              if type(t).__name__ in ("Track", "ArcTrack"))
    vias = (answers.via_in_region(ipc._via_summary(v), target) for v in board.get_vias())
    zones = (_region_zone(z, target) for z in board.get_zones())
    return answers.region_answer(
        LIVE, target,
        footprints=[fp for fp in footprints
                    if answers.box_overlaps(fp.get("bbox_mm"), target)],
        tracks=[t for t in tracks if t is not None],
        vias=[v for v in vias if v is not None],
        zones=[z for z in zones if z is not None])


# --- board_summary ---


def _board_outline_bbox_mm(board) -> Optional[dict]:
    """Compute the board outline bounding box from Edge.Cuts shapes."""
    from kipy.board_types import BoardLayer
    edge_cuts = BoardLayer.BL_Edge_Cuts
    edges = [s for s in board.get_shapes() if int(s.layer) == edge_cuts]
    if not edges:
        return None
    bbs = []
    for s in edges:
        try:
            bbs.append(s.bounding_box())
        except Exception:
            continue
    bbs = [b for b in bbs if b is not None]
    if not bbs:
        return None
    # NOTE: kipy's Box2.merge mutates in place and returns None — see LIMITATIONS.md.
    merged = bbs[0]
    for b in bbs[1:]:
        merged.merge(b)
    return {
        "x_mm": merged.pos.x / 1e6,
        "y_mm": merged.pos.y / 1e6,
        "w_mm": merged.size.x / 1e6,
        "h_mm": merged.size.y / 1e6,
    }


def _stackup_summary(board) -> list[dict]:
    """Return [{layer_name, type, thickness, ...}] for each stackup entry; ``thickness``
    is in nm.

    Stackup entry types map to the kipy ``BoardLayerType`` enum: 1=copper,
    2=dielectric, 3=silkscreen, 4=mask, 5=paste. The ``enabled`` flag on the
    proto is unreliable (default-false) — we cross-reference with the board's
    actual enabled-layer set.
    """
    enabled_set = {int(L) for L in board.get_enabled_layers()}
    type_name = {1: "copper", 2: "dielectric", 3: "silkscreen", 4: "mask", 5: "paste"}
    stackup = board.get_stackup()
    out: list[dict] = []
    for L in stackup.layers:
        entry: dict[str, Any] = {
            "type": int(getattr(L, "type", 0)),
            "type_name": type_name.get(int(getattr(L, "type", 0)), "unknown"),
        }
        lid = getattr(L, "layer", None)
        if lid is not None:
            try:
                entry["layer_name"] = board.get_layer_name(int(lid))
                entry["layer_id"] = int(lid)
                entry["enabled"] = int(lid) in enabled_set
            except Exception:
                pass
        for k in ("thickness", "material_name", "user_name"):
            v = getattr(L, k, None)
            if v not in (None, ""):
                entry[k] = v
        out.append(entry)
    return out


def _enabled_copper_layers(board) -> list[dict]:
    """[{id, name}] for enabled copper layers only."""
    from kipy.board_types import is_copper_layer
    return [
        {"id": int(L), "name": board.get_layer_name(int(L))}
        for L in sorted(int(x) for x in board.get_enabled_layers())
        if is_copper_layer(int(L))
    ]


def board_summary(run_drc: bool = True, *, pcb_path: Path | str | None = None) -> dict:
    """Return headline dimensions, stackup, counts, and DRC summary.

    Cheap to call; the only expensive part is the optional DRC pass (turn off
    via ``run_drc=False`` for a quick counts-only view).
    """
    if pcb_path is not None:
        from . import file_queries
        return file_queries.board_summary(pcb_path, run_drc=run_drc)
    board, err = _live_board("board_summary")
    if err:
        return err

    counts = {
        "footprints": len(board.get_footprints()),
        "tracks": len(board.get_tracks()),
        "vias": len(board.get_vias()),
        "zones": len(board.get_zones()),
        "nets": len(board.get_nets()),
        "pads": len(board.get_pads()),
    }

    result: dict[str, Any] = {
        "ok": True,
        "source": LIVE,
        "copper_layer_count": board.get_copper_layer_count(),
        "copper_layers": _enabled_copper_layers(board),
        "outline_mm": _board_outline_bbox_mm(board),
        "stackup": _stackup_summary(board),
        "counts": counts,
    }

    if run_drc:
        import shutil, tempfile
        cli = KiCadCli()
        with tempfile.TemporaryDirectory(prefix="kicad_mcp_summary_") as td:
            workdir = Path(td)
            report = ipc._snapshot_and_drc(board, cli, workdir, "summary")
        result["drc_summary"] = answers.drc_answer(
            report, snapshot_error(report), refilled=bool(report.get("zones_refilled")))

    return result


# --- diff_boards (file-based) ---


def diff_boards(pcb_a: str, pcb_b: str) -> dict:
    """Structural diff between two ``.kicad_pcb`` files.

    Parses the S-expression directly (no KiCad required); the body is
    :mod:`silkrein.core.board_diff`. Sections, each with ``checked`` and counts:

      * ``footprints`` — ``added`` / ``removed`` / ``moved`` / ``renamed`` /
        ``changed`` (library id, value, DNP and other attributes, properties, pad
        shapes). Paired by uuid, then by reference (#250).
      * ``pads`` — pads whose net changed, by reference and pad number.
      * ``tracks`` / ``arcs`` / ``vias`` — copper by layer, geometry, width and
        net NAME (``""`` for no net, SR-1931). A duplicate counts.
      * ``zones`` — settings and outline, plus ``fill``, where KiCad's filler
        noise is ``jitter`` and not a change.
      * ``outline`` / ``graphics`` — the Edge.Cuts drawings / every other ``gr_*``.

    ``changed_sections`` names the sections with a difference, ``other_changed``
    the top-level items outside them that differ (``setup``, ``layers``, …) and
    ``not_compared`` what this diff does not look at. Lists stop at 50 rows
    (footprint added/removed/moved/renamed do not); counts are complete.
    """
    from .board_diff import diff_board_files

    return diff_board_files(pcb_a, pcb_b)
