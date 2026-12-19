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
from typing import Any, Optional

from . import ipc, region_geometry, sexpr
from .cli import KiCadCli


# --- small helpers shared across queries ---


def _footprint_bbox_mm(board, fp) -> Optional[tuple[float, float, float, float]]:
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


def _fp_summary_extended(board, fp, pad_index: Optional[dict] = None) -> dict:
    """Same shape as ipc._footprint_summary, plus bbox if available."""
    base = ipc._footprint_summary(fp)
    bb = _footprint_bbox_mm(board, fp)
    if bb is not None:
        base["bbox_mm"] = {"x": bb[0], "y": bb[1], "w": bb[2], "h": bb[3]}
    return base


# --- find_footprints ---


def find_footprints(
    value: Optional[str] = None,
    ref_prefix: Optional[str] = None,
    layer: Optional[str] = None,
    in_rect_mm: Optional[list] = None,
    on_net: Optional[str] = None,
    fixed: Optional[bool] = None,
    constraints_path: Optional[str] = None,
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
    # Pure-argument validation first, before we reach for kipy — lets misuse
    # surface offline (useful for tests + for agents prototyping against a
    # disconnected environment).
    fixed_refs: Optional[set[str]] = None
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
        return err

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

    pads_on_net_ids: Optional[set[str]] = None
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

    return {"ok": True, "count": len(out), "footprints": out}


# --- describe_net ---


def describe_net(net_name: str) -> dict:
    """Return pads, tracks, vias, and zones on the named net.

    Pads are resolved back to their parent footprint references via the
    board-wide pad index (kipy's ``Pad`` wrapper doesn't carry a parent ref).
    """
    board, err = ipc._connect_board()
    if err:
        return err

    net = ipc._lookup_net(board, net_name)
    if net is None:
        return {"ok": False, "reason": f"net {net_name!r} not found"}

    pad_index = _build_pad_index(board)
    items = board.get_items_by_net(net)

    pads: list[dict] = []
    tracks: list[dict] = []
    vias: list[dict] = []
    zones: list[dict] = []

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
        elif kind == "Track":
            tracks.append(ipc._track_summary(it))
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

    return {
        "ok": True,
        "net": net_name,
        "counts": {
            "pads": len(pads), "tracks": len(tracks),
            "vias": len(vias), "zones": len(zones),
        },
        "pads": pads,
        "tracks": tracks,
        "vias": vias,
        "zones": zones,
    }


# --- describe_region ---


def _mm(v) -> tuple[float, float]:
    return (v.x / 1e6, v.y / 1e6)


def _region_track(t, rect: region_geometry.Rect) -> dict | None:
    """The summary of a track or arc whose copper reaches ``rect``, else None."""
    is_arc = type(t).__name__ == "ArcTrack"
    start, end = _mm(t.start), _mm(t.end)
    path = region_geometry.arc_points(start, _mm(t.mid), end) if is_arc else [start, end]
    if not region_geometry.stroke_touches_rect(path, int(t.width) / 1e6, rect):
        return None
    inside = all(region_geometry.point_in_rect(p, rect) for p in path)
    out = {**ipc._track_summary(t), "kind": "arc" if is_arc else "segment",
           "relation": "inside" if inside else "crosses"}
    if is_arc:
        out["mid_mm"] = list(_mm(t.mid))
    return out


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


def describe_region(x_mm: float, y_mm: float, w_mm: float, h_mm: float) -> dict:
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
    board, err = ipc._connect_board()
    if err:
        return err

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


def board_summary(run_drc: bool = True) -> dict:
    """Return headline dimensions, stackup, counts, and DRC summary.

    Cheap to call; the only expensive part is the optional DRC pass (turn off
    via ``run_drc=False`` for a quick counts-only view).
    """
    board, err = ipc._connect_board()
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
        violations = report.get("violations", []) if isinstance(report, dict) else []
        unconn = report.get("unconnected_items", []) if isinstance(report, dict) else []
        result["drc_summary"] = {
            "violation_count": len(violations),
            "unconnected_net_count": len(unconn),
        }

    return result


# --- diff_boards (file-based) ---


def _pcb_struct(path: Path) -> dict:
    """Extract diff-friendly structural info from a .kicad_pcb file."""
    from .analysis.pdn_parse import _declared_nets, _net_name_of
    root = sexpr.load(path)
    # Copper is compared by net NAME (SR-1931). The raw ``(net …)`` value is an
    # id on a board with a net table and a name on a KiCad-10-saved one, so a
    # board diffed against its own re-save reported every track and via as
    # removed-and-added; and an id means nothing across two boards anyway.
    # The declared table is all an id needs; a name-only ref carries its name.
    id_to_name = _declared_nets(root)

    def _net(node: list) -> str:
        name = _net_name_of(node, id_to_name)
        if not name:
            raw = sexpr.value_of(node, "net")
            if isinstance(raw, int) and raw:
                return f"<id {raw}>"    # an id the board declares nowhere
        return name

    footprints: dict[str, dict] = {}
    for fp_node in sexpr.find_all(root, "footprint"):
        # Reference is in a property "Reference"
        ref = None
        for prop in fp_node:
            if isinstance(prop, list) and sexpr.tag_of(prop) == "property":
                if len(prop) >= 3 and prop[1] == "Reference":
                    ref = prop[2]
                    break
        if ref is None:
            continue
        at = sexpr.first(fp_node, "at")
        layer = sexpr.value_of(fp_node, "layer")
        footprints[ref] = {
            "layer": layer,
            "at": tuple(at[1:]) if at is not None else None,
        }

    segments: list[tuple] = []
    for seg in sexpr.find_all(root, "segment"):
        s = sexpr.first(seg, "start")
        e = sexpr.first(seg, "end")
        layer = sexpr.value_of(seg, "layer")
        width = sexpr.value_of(seg, "width")
        net = _net(seg)
        if s and e:
            segments.append((layer, tuple(s[1:3]), tuple(e[1:3]), width, net))

    vias: list[tuple] = []
    for v in sexpr.find_all(root, "via"):
        at = sexpr.first(v, "at")
        size = sexpr.value_of(v, "size")
        drill = sexpr.value_of(v, "drill")
        net = _net(v)
        if at:
            vias.append((tuple(at[1:3]), size, drill, net))

    return {
        "footprints": footprints,
        "segment_set": set(segments),
        "via_set": set(vias),
    }


def diff_boards(pcb_a: str, pcb_b: str) -> dict:
    """Structural diff between two ``.kicad_pcb`` files.

    Returns counts + sample lists of added/removed/changed footprints, tracks,
    and vias. Parses the S-expression directly (no KiCad required).

    Footprints are keyed by reference; positions are compared to flag moves.
    Tracks and vias are compared as tuples of (layer, endpoints, width, net),
    where ``net`` is the net NAME in either net dialect — ``""`` for copper on
    no net (SR-1931; it was the raw id on a tabled board).
    """
    a = _pcb_struct(Path(pcb_a))
    b = _pcb_struct(Path(pcb_b))

    refs_a, refs_b = set(a["footprints"]), set(b["footprints"])
    added_fps = sorted(refs_b - refs_a)
    removed_fps = sorted(refs_a - refs_b)
    moved_fps = []
    for r in refs_a & refs_b:
        if a["footprints"][r] != b["footprints"][r]:
            moved_fps.append({
                "ref": r,
                "before": a["footprints"][r],
                "after": b["footprints"][r],
            })

    added_segs = list(b["segment_set"] - a["segment_set"])
    removed_segs = list(a["segment_set"] - b["segment_set"])
    added_vias = list(b["via_set"] - a["via_set"])
    removed_vias = list(a["via_set"] - b["via_set"])

    def _seg_summary(s):
        layer, start, end, width, net = s
        return {"layer": layer, "start": start, "end": end,
                "width": width, "net": net}

    def _via_summary_file(v):
        pos, size, drill, net = v
        return {"position": pos, "size": size, "drill": drill, "net": net}

    return {
        "ok": True,
        "a": str(pcb_a),
        "b": str(pcb_b),
        "footprints": {
            "added_count": len(added_fps),
            "removed_count": len(removed_fps),
            "moved_count": len(moved_fps),
            "added": added_fps,
            "removed": removed_fps,
            "moved": moved_fps,
        },
        "tracks": {
            "added_count": len(added_segs),
            "removed_count": len(removed_segs),
            "added": [_seg_summary(s) for s in added_segs[:50]],
            "removed": [_seg_summary(s) for s in removed_segs[:50]],
        },
        "vias": {
            "added_count": len(added_vias),
            "removed_count": len(removed_vias),
            "added": [_via_summary_file(v) for v in added_vias[:50]],
            "removed": [_via_summary_file(v) for v in removed_vias[:50]],
        },
    }
