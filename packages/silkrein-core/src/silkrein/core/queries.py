"""Read-only query surface over the open PCB (Phase 3).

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
from typing import Any

from . import ipc, region_geometry
from .cli import KiCadCli
from .run_report import snapshot_error


# --- small helpers shared across queries ---


def _footprint_bbox_mm(board, fp) -> tuple[float, float, float, float] | None:
    """Return (x, y, w, h) mm for a footprint's bbox, or None if kipy refuses."""
    bb = board.get_item_bounding_box(fp)
    if bb is None:
        return None
    return (bb.pos.x / 1e6, bb.pos.y / 1e6, bb.size.x / 1e6, bb.size.y / 1e6)


def _rects_overlap(a: tuple, b: tuple) -> bool:
    """Inclusive overlap of (x, y, w, h) rects."""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return not (ax + aw < bx or bx + bw < ax or ay + ah < by or by + bh < ay)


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


def _fp_summary_extended(board, fp, pad_index: dict | None = None) -> dict:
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
    pcb_path: str | None = None,
) -> dict:
    """Filter footprints on the open board.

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

    Returns ``{ok, count, footprints}`` — the same shape as ``list_footprints``.
    """
    if pcb_path:
        from . import file_queries
        return file_queries.find_footprints(
            pcb_path, value=value, ref_prefix=ref_prefix, layer=layer,
            in_rect_mm=in_rect_mm, on_net=on_net, fixed=fixed,
            constraints_path=constraints_path)
    # Pure-argument validation first, before we reach for kipy — lets misuse
    # surface offline (useful for tests + for agents prototyping against a
    # disconnected environment).
    fixed_refs: set[str] | None = None
    if fixed is not None:
        if not constraints_path:
            return {
                "ok": False,
                "reason": "fixed=… requires constraints_path pointing at a .constraints.json sidecar",
            }
        from . import constraints as _c
        try:
            loaded = _c.load_constraints(constraints_path)
        except _c.ConstraintsSchemaError as exc:
            return {"ok": False, "reason": f"constraints file invalid: {exc}"}
        fixed_refs = set(loaded.refs())

    board, err = ipc._connect_board()
    if err:
        return {**err, "source": "live",
                "hint": ("find_footprints without pcb_path reads the board open in KiCad; "
                         "KiCad is not running here. Pass pcb_path to read a file.")}

    layer_id = None
    if layer is not None:
        try:
            layer_id = ipc._resolve_layer(layer)
        except ValueError as exc:
            return {"ok": False, "reason": str(exc)}

    target_rect = None
    if in_rect_mm is not None:
        if len(in_rect_mm) != 4:
            return {"ok": False, "reason": "in_rect_mm must be [x, y, w, h]"}
        target_rect = tuple(float(v) for v in in_rect_mm)

    pads_on_net_ids: set[str] | None = None
    if on_net is not None:
        net = ipc._lookup_net(board, on_net)
        if net is None:
            return {"ok": False, "reason": f"net {on_net!r} not found"}
        pads_on_net_ids = {
            it.id.value for it in board.get_items_by_net(net)
            if type(it).__name__ == "Pad"
        }

    out: list[dict] = []
    for fp in board.get_footprints():
        try:
            fp_value = fp.value_field.text.value
        except Exception:
            fp_value = ""
        try:
            fp_ref = fp.reference_field.text.value
        except Exception:
            fp_ref = ""

        if value is not None and value not in fp_value:
            continue
        if ref_prefix is not None and not fp_ref.startswith(ref_prefix):
            continue
        if layer_id is not None and int(fp.layer) != layer_id:
            continue
        if fixed_refs is not None:
            is_fixed = fp_ref in fixed_refs
            if fixed is True and not is_fixed:
                continue
            if fixed is False and is_fixed:
                continue

        summary = _fp_summary_extended(board, fp)

        if target_rect is not None:
            bb = summary.get("bbox_mm")
            if bb is None:
                continue
            fp_rect = (bb["x"], bb["y"], bb["w"], bb["h"])
            if not _rects_overlap(fp_rect, target_rect):
                continue

        if pads_on_net_ids is not None:
            pad_ids = {p.id.value for p in fp.definition.pads}
            if pad_ids.isdisjoint(pads_on_net_ids):
                continue

        out.append(summary)

    return {"ok": True, "source": "live", "count": len(out), "footprints": out}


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


def describe_net(net_name: str, pcb_path: str | None = None) -> dict:
    """Return pads, tracks, vias, and zones on the named net.

    Pads are resolved back to their parent footprint references via the
    board-wide pad index (kipy's ``Pad`` wrapper doesn't carry a parent ref).

    ``tracks`` holds segments and arcs alike (#392): each says ``kind``
    (``segment`` | ``arc``) and an arc carries ``mid_mm``; ``counts.arcs``
    says how many of ``counts.tracks`` are arcs. An item of any other type is
    not dropped: ``other`` counts it under its kipy type name and
    ``counts.other`` is their total.
    """
    if pcb_path:
        from . import file_queries
        return file_queries.describe_net(net_name, pcb_path)

    board, err = ipc._connect_board()
    if err:
        return {**err, "source": "live",
                "hint": ("describe_net without pcb_path reads the board open in KiCad; "
                         "KiCad is not running here. Pass pcb_path to read a file.")}

    net = ipc._lookup_net(board, net_name)
    if net is None:
        return {"ok": False, "reason": f"net {net_name!r} not found"}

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

    return {
        "ok": True,
        "source": "live",
        "net": net_name,
        "counts": {
            "pads": len(pads), "tracks": len(tracks),
            "vias": len(vias), "zones": len(zones),
            "arcs": sum(t["kind"] == "arc" for t in tracks),
            "other": sum(other.values()),
        },
        "pads": pads,
        "tracks": tracks,
        "vias": vias,
        "zones": zones,
        "other": other,
    }


# --- describe_region ---


def _region_track(t, rect: region_geometry.Rect) -> dict | None:
    """The summary of a track or arc whose copper reaches ``rect``, else None."""
    is_arc = type(t).__name__ == "ArcTrack"
    start, end = _mm(t.start), _mm(t.end)
    path = region_geometry.arc_points(start, _mm(t.mid), end) if is_arc else [start, end]
    if not region_geometry.stroke_touches_rect(path, int(t.width) / 1e6, rect):
        return None
    inside = all(region_geometry.point_in_rect(p, rect) for p in path)
    return {**_track_entry(t), "relation": "inside" if inside else "crosses"}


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
    filled = [ipc._layer_name(int(layer)) for layer, polys in z.filled_polygons.items()
              if any(region_geometry.polygon_hits_rect(_polygon_rings_mm(p), rect)
                     for p in polys)]
    if not filled and not region_geometry.polygon_hits_rect(
            _polygon_rings_mm(z.outline), rect):
        return None
    net = z.net
    return {
        "id": z.id.value,
        "name": z.name,
        "net": net.name if net is not None else None,
        "layers": [ipc._layer_name(int(layer)) for layer in z.layers],
        "rule_area": bool(z.is_rule_area()),
        "filled_layers_in_region": filled,
    }


def describe_region(x_mm: float, y_mm: float, w_mm: float, h_mm: float,
                    pcb_path: str | None = None) -> dict:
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
    if pcb_path:
        from . import file_queries
        return file_queries.describe_region(x_mm, y_mm, w_mm, h_mm, pcb_path)

    board, err = ipc._connect_board()
    if err:
        return {**err, "source": "live",
                "hint": ("describe_region without pcb_path reads the board open in KiCad; "
                         "KiCad is not running here. Pass pcb_path to read a file.")}

    target = (float(x_mm), float(y_mm), float(w_mm), float(h_mm))

    # footprints by bbox overlap
    fps_out: list[dict] = []
    for fp in board.get_footprints():
        summary = _fp_summary_extended(board, fp)
        bb = summary.get("bbox_mm")
        if bb is None:
            continue
        fp_rect = (bb["x"], bb["y"], bb["w"], bb["h"])
        if _rects_overlap(fp_rect, target):
            fps_out.append(summary)

    tracks = (_region_track(t, target) for t in board.get_tracks()
              if type(t).__name__ in ("Track", "ArcTrack"))
    tracks_out = [t for t in tracks if t is not None]

    vias_out: list[dict] = []
    for v in board.get_vias():
        at = _mm(v.position)
        if region_geometry.point_rect_distance(at, target) <= int(v.diameter) / 2e6:
            inside = region_geometry.point_in_rect(at, target)
            vias_out.append({**ipc._via_summary(v),
                             "relation": "inside" if inside else "crosses"})

    zones = (_region_zone(z, target) for z in board.get_zones())
    zones_out = [z for z in zones if z is not None]

    return {
        "ok": True,
        "source": "live",
        "region_mm": {"x": target[0], "y": target[1], "w": target[2], "h": target[3]},
        "counts": {
            "footprints": len(fps_out),
            "tracks": len(tracks_out),
            "vias": len(vias_out),
            "zones": len(zones_out),
        },
        "footprints": fps_out,
        "tracks": tracks_out,
        "vias": vias_out,
        "zones": zones_out,
    }


# --- board_summary ---


def _board_outline_bbox_mm(board) -> dict | None:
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
    """Return [{layer_name, type, thickness_nm, ...}] for each stackup entry.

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
        v = getattr(L, "thickness", None)
        if v not in (None, ""):
            entry["thickness_nm"] = v
        for k in ("material_name", "user_name"):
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


def board_summary(run_drc: bool = True, pcb_path: str | None = None) -> dict:
    """Return headline dimensions, stackup, counts, and DRC summary.

    Cheap to call; the only expensive part is the optional DRC pass (turn off
    via ``run_drc=False`` for a quick counts-only view).
    """
    if pcb_path:
        from . import file_queries
        return file_queries.board_summary(pcb_path, run_drc=run_drc)

    board, err = ipc._connect_board()
    if err:
        return {**err, "source": "live",
                "hint": ("board_summary without pcb_path reads the board open in KiCad; "
                         "KiCad is not running here. Pass pcb_path to read a file.")}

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
        "source": "live",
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
        # A board KiCad gave no report on has unknown counts, not 0 (#143).
        lost = snapshot_error(report)
        result["drc_summary"] = {
            "checked": lost is None,
            "violation_count": None if lost else len(report.get("violations", [])),
            "unconnected_net_count": None if lost else len(report.get("unconnected_items", [])),
            # graded against a fresh fill, not the one stored in the board (#248)
            "refilled": bool(report.get("zones_refilled")),
            **({"reason": lost} if lost else {}),
        }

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
