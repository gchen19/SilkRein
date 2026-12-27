"""Read-only query surface over a ``.kicad_pcb`` FILE (issue #873).

Mirrors the shapes of :mod:`silkrein.core.queries` (which reads the live board
through KiCad IPC) so all four query tools answer the same questions from a
file with no KiCad window and no ``kipy`` installed. Every result carries
``source: "file"`` (or ``"live"`` in the IPC path, stamped by the caller).

No file under the input directory is modified: DRC for ``board_summary`` runs
on a temporary copy of the board and its sidecars.
"""
from __future__ import annotations

import math
import shutil
import subprocess
import tempfile
from collections import defaultdict
from itertools import pairwise
from pathlib import Path
from typing import Any

from . import region_geometry, sexpr
from .run_report import no_report_reason, read_report

_PARSE_ERRORS = (
    OSError, ValueError, TypeError, IndexError, KeyError,
    AssertionError, UnicodeError, RuntimeError,
    sexpr.sexpdata.ExpectClosingBracket,
)


def _refusal(reason: Any) -> dict:
    return {"ok": False, "source": "file", "reason": str(reason)}


def _direct(node: list, *tags: str) -> list[list]:
    """Only direct children of ``node`` — find_all is recursive and would pick
    up ``(arc …)`` inside a zone outline or pad oval (#873 review)."""
    return [c for c in node[1:] if isinstance(c, list)
            and sexpr.tag_of(c) in tags]


def _known_nets(board: FileBoard) -> set[str]:
    known = set(board.id_to_name.values())
    for fp in board.footprints:
        known.update(p["net"] for p in fp["pads"] if p["net"])
    for item in board.all_tracks + board.vias + board.zones:
        if item.get("net"):
            known.add(item["net"])
    return known


def _load_board(path: str | Path) -> tuple[FileBoard | None, dict | None]:
    """Parse ``path``; return ``(board, refusal)`` so a bad file never raises."""
    try:
        return FileBoard(path), None
    except _PARSE_ERRORS as exc:
        return None, _refusal(f"cannot read {Path(path).name}: {exc}")


def _plain(node: Any) -> Any:
    if isinstance(node, sexpr.sexpdata.Symbol):
        return node.value()
    if isinstance(node, list):
        return [_plain(x) for x in node]
    return node


_STACKUP_TYPES = {"copper": 1, "dielectric": 2, "silkscreen": 3,
                  "mask": 4, "paste": 5}


def _stackup_entry(node: list) -> dict:
    """One ``(layer …)`` / ``(dielectric …)`` row, shaped like live stackup."""
    name = sexpr.value_of(node, "layer") or ""
    typ = str(sexpr.value_of(node, "type") or sexpr.tag_of(node))
    out: dict[str, Any] = {"type": _STACKUP_TYPES.get(typ, 0),
                           "type_name": typ}
    if name:
        out["layer_name"] = name
    val = sexpr.value_of(node, "thickness")
    if val is not None:
        # Live board_summary reports KiCad internal units (nm) under thickness_nm.
        out["thickness_nm"] = round(float(val) * 1e6)
    for key in ("material", "epsilon_r", "loss_tangent"):
        val = sexpr.value_of(node, key)
        if val is not None:
            out["material_name" if key == "material" else key] = val
    return out


def _children(node: list, *tags: str) -> list[list]:
    return [c for c in node if isinstance(c, list)
            and sexpr.tag_of(c) in tags]


def _xy(node: list, tag: str) -> tuple[float, float] | None:
    c = sexpr.first(node, tag)
    if c is None or len(c) < 3:
        return None
    return (float(c[1]), float(c[2]))


def _layers(node: list) -> tuple[str, ...]:
    c = sexpr.first(node, "layers")
    if c is not None:
        return tuple(str(sexpr._sym(t) or t) for t in c[1:])
    one = sexpr.value_of(node, "layer")
    return (str(one),) if one else ()


def _uuid(node: list) -> str | None:
    return sexpr.value_of(node, "uuid") or sexpr.value_of(node, "tstamp")


class FileBoard:
    """A ``.kicad_pcb`` parsed into JSON-friendly query records."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        if not self.path.is_file():
            raise FileNotFoundError(str(self.path))
        self.root = sexpr.load(self.path)
        if not isinstance(self.root, list) or sexpr.tag_of(self.root) != "kicad_pcb":
            msg = f"not a .kicad_pcb file: {self.path.name}"
            raise ValueError(msg)
        self.id_to_name: dict[int, str] = {}
        for n in _direct(self.root, "net"):
            if len(n) >= 3 and isinstance(n[1], int):
                self.id_to_name[n[1]] = str(n[2])
        self.footprints: list[dict] = []
        self.segments: list[dict] = []
        self.arcs: list[dict] = []
        self.vias: list[dict] = []
        self.zones: list[dict] = []
        self.copper_layers: list[dict] = []
        self.outline_mm: dict | None = None
        self.stackup: list[dict] = []
        self._read()

    def net_of(self, node: list) -> str:
        raw = sexpr.value_of(node, "net")
        if raw is None:
            return ""
        if isinstance(raw, int) and raw:
            return self.id_to_name.get(raw, f"<id {raw}>")
        return str(raw)

    def _read(self):
        # layers and stackup (same shapes as live board_summary)
        for L in _direct(self.root, "layers"):
            for item in L[1:]:
                if (isinstance(item, list) and len(item) >= 2
                        and str(item[1]).endswith(".Cu") and isinstance(item[0], int)):
                    # File layer indices (F.Cu=0, B.Cu=2) are not KiCad API
                    # layer IDs (3, 34); omit id rather than report a wrong one.
                    self.copper_layers.append({"name": str(item[1])})
        setup = sexpr.first(self.root, "setup")
        stack = sexpr.first(setup, "stackup") if setup else None
        if stack:
            self.stackup = [_stackup_entry(c) for c in stack[1:]
                            if isinstance(c, list)
                            and sexpr.tag_of(c) in ("layer", "dielectric")]
        self._read_footprints()
        for tag, into in (("segment", self.segments), ("arc", self.arcs)):
            for item in _direct(self.root, tag):
                out = {
                    "id": _uuid(item),
                    "net": self.net_of(item),
                    "layer": _layers(item)[0] if _layers(item) else None,
                    "start_mm": list(_xy(item, "start") or (0.0, 0.0)),
                    "end_mm": list(_xy(item, "end") or (0.0, 0.0)),
                    "width_mm": float(sexpr.value_of(item, "width") or 0.0),
                    "kind": "arc" if tag == "arc" else "segment",
                }
                out["width_nm"] = round(out["width_mm"] * 1e6)
                if tag == "arc":
                    out["mid_mm"] = list(_xy(item, "mid") or (0.0, 0.0))
                into.append(out)
        for item in _direct(self.root, "via"):
            at = _xy(item, "at") or (0.0, 0.0)
            layers = _layers(item)
            self.vias.append({
                "id": _uuid(item),
                "net": self.net_of(item),
                "position_mm": list(at),
                "diameter_nm": round(float(sexpr.value_of(item, "size") or 0.0) * 1e6),
                "drill_diameter_nm": round(float(sexpr.value_of(item, "drill") or 0.0) * 1e6),
                "layer_from": layers[0] if layers else None,
                "layer_to": layers[-1] if layers else None,
            })
        for item in _direct(self.root, "zone"):
            self.zones.append(self._read_zone(item))
        self._read_outline()

    def _read_footprints(self):
        for fp in sexpr.find_all(self.root, "footprint"):
            props = {str(p[1]): str(p[2]) for p in _children(fp, "property")
                     if len(p) >= 3}
            at = sexpr.first(fp, "at")
            x, y = (float(at[1]), float(at[2])) if at and len(at) >= 3 else (0.0, 0.0)
            rot = float(at[3]) if at and len(at) > 3 else 0.0
            layer = sexpr.value_of(fp, "layer")
            rad = math.radians(rot)
            cs, sn = math.cos(rad), math.sin(rad)

            pads = []
            pts: list[tuple[float, float]] = []
            for pad in _children(fp, "pad"):
                pat = sexpr.first(pad, "at")
                lx, ly = (float(pat[1]), float(pat[2])) if pat and len(pat) >= 3 else (0.0, 0.0)
                pad_rot = float(pat[3]) if pat and len(pat) > 3 else 0.0
                px, py = _to_board(lx, ly, x, y, cs, sn)
                size = sexpr.first(pad, "size")
                half_w = float(size[1]) / 2.0 if size and len(size) >= 3 else 0.0
                half_h = float(size[2]) / 2.0 if size and len(size) >= 3 else 0.0
                pads.append({
                    "id": _uuid(pad),
                    "number": str(pad[1]) if len(pad) > 1 else "",
                    "net": self.net_of(pad),
                    "position_mm": [px, py],
                    "size_mm": [half_w * 2, half_h * 2],
                    "layers": _layers(pad),
                })
                # Rotate all four pad corners by the pad's own angle in
                # footprint-local space; _to_board then applies rot (#873).
                pr = math.radians(pad_rot)
                pcs, psn = math.cos(pr), math.sin(pr)
                for ux, uy in ((-half_w, -half_h), (half_w, -half_h),
                               (half_w, half_h), (-half_w, half_h)):
                    pts.append(_to_board(
                        lx + ux * pcs + uy * psn,
                        ly - ux * psn + uy * pcs,
                        x, y, cs, sn))
            for g in _children(fp, "fp_line", "fp_rect", "fp_circle", "fp_arc", "fp_poly"):
                for tag in ("start", "end", "center", "mid"):
                    p = _xy(g, tag)
                    if p:
                        pts.append(_to_board(p[0], p[1], x, y, cs, sn))
                for poly in _children(g, "pts"):
                    pts.extend(_to_board(float(xy[1]), float(xy[2]), x, y, cs, sn)
                               for xy in _children(poly, "xy") if len(xy) >= 3)
            bbox = None
            if pts:
                xs, ys = zip(*pts, strict=True)
                bbox = {"x": min(xs), "y": min(ys),
                        "w": max(xs) - min(xs), "h": max(ys) - min(ys)}
            self.footprints.append({
                "reference": props.get("Reference", ""),
                "value": props.get("Value", ""),
                "layer": layer,
                "x_mm": x, "y_mm": y, "rotation_deg": rot,
                "uuid": _uuid(fp),
                "bbox_mm": bbox,
                "pads": pads,
            })

    def _read_zone(self, zone: list) -> dict:
        filled_polygons: dict[str, list[list[tuple[float, float]]]] = defaultdict(list)
        for poly in _children(zone, "filled_polygon"):
            layer = sexpr.value_of(poly, "layer")
            pts_node = sexpr.first(poly, "pts")
            pts = [(float(p[1]), float(p[2])) for p in _children(pts_node, "xy")
                   if len(p) >= 3] if pts_node else []
            if pts:
                filled_polygons[str(layer)].append(pts)
        outline_pts = [(float(p[1]), float(p[2]))
                       for poly in _children(zone, "polygon")
                       for pts in _children(poly, "pts")
                       for p in _children(pts, "xy") if len(p) >= 3]
        return {
            "id": _uuid(zone),
            "name": sexpr.value_of(zone, "name"),
            "net": self.net_of(zone),
            "layers": list(_layers(zone)),
            "rule_area": bool(_children(zone, "keepout")),
            "outline_pts": outline_pts,
            "filled_polygons": dict(filled_polygons),
        }

    def _read_outline(self):
        xs, ys = [], []
        for item in _direct(self.root, "gr_line", "gr_rect", "gr_arc",
                            "gr_circle", "gr_poly"):
            if "Edge.Cuts" not in _layers(item):
                continue
            for tag in ("start", "end", "center", "mid"):
                p = _xy(item, tag)
                if p:
                    xs.append(p[0])
                    ys.append(p[1])
            # A gr_circle only gives its centre and one edge point: expand by
            # the radius on both axes, or one side reads 0 (#873 review).
            if sexpr.tag_of(item) == "gr_circle":
                c, e = _xy(item, "center"), _xy(item, "end")
                if c and e:
                    r = math.dist(c, e)
                    xs += [c[0] - r, c[0] + r]
                    ys += [c[1] - r, c[1] + r]
            for poly in _children(item, "pts"):
                for xy in _children(poly, "xy"):
                    if len(xy) >= 3:
                        xs.append(float(xy[1]))
                        ys.append(float(xy[2]))
        if xs:
            self.outline_mm = {"x_mm": min(xs), "y_mm": min(ys),
                               "w_mm": max(xs) - min(xs),
                               "h_mm": max(ys) - min(ys)}

    @property
    def all_tracks(self) -> list[dict]:
        return self.segments + self.arcs


def _rects_overlap(a: dict | tuple, b: tuple) -> bool:
    ax, ay, aw, ah = (a["x"], a["y"], a["w"], a["h"]) if isinstance(a, dict) else a
    bx, by, bw, bh = b
    return not (ax + aw < bx or bx + bw < ax or ay + ah < by or by + bh < ay)


def _to_board(
    px: float, py: float, x: float, y: float, cs: float, sn: float,
) -> tuple[float, float]:
    """KiCad footprint-local mm -> board mm (y down, rotation clockwise)."""
    return (x + px * cs + py * sn, y - px * sn + py * cs)


def _fp_summary(fp: dict) -> dict:
    return {k: v for k, v in fp.items() if k not in ("pads", "uuid")}


# --- 1. find_footprints --------------------------------------------------------


def find_footprints(
    pcb_path: str | Path,
    *,
    value: str | None = None,
    ref_prefix: str | None = None,
    layer: str | None = None,
    in_rect_mm: list | None = None,
    on_net: str | None = None,
    fixed: bool | None = None,
    constraints_path: str | None = None,
) -> dict:
    fixed_refs: set[str] | None = None
    if fixed is not None:
        if not constraints_path:
            return {"ok": False, "source": "file",
                    "reason": ("fixed=… requires constraints_path pointing at a "
                               ".constraints.json sidecar")}
        from . import constraints as _c
        try:
            loaded = _c.load_constraints(constraints_path)
        except _c.ConstraintsSchemaError as exc:
            return {"ok": False, "source": "file",
                    "reason": f"constraints file invalid: {exc}"}
        fixed_refs = set(loaded.refs())

    board, refused = _load_board(pcb_path)
    if refused:
        return refused
    if on_net is not None and on_net not in _known_nets(board):
        return _refusal(f"net {on_net!r} not found")
    target = tuple(float(v) for v in in_rect_mm) if in_rect_mm else None
    out: list[dict] = []
    for fp in board.footprints:
        ref = fp["reference"]
        if value is not None and value not in fp["value"]:
            continue
        if ref_prefix is not None and not ref.startswith(ref_prefix):
            continue
        if layer is not None and fp["layer"] != layer:
            continue
        if target is not None:
            bb = fp.get("bbox_mm")
            if bb is None or not _rects_overlap(bb, target):
                continue
        if on_net is not None and not any(p["net"] == on_net for p in fp["pads"]):
            continue
        if fixed_refs is not None:
            is_fixed = ref in fixed_refs
            if (fixed is True and not is_fixed) or (fixed is False and is_fixed):
                continue
        out.append(_fp_summary(fp))
    return {"ok": True, "source": "file", "count": len(out), "footprints": out}


# --- 2. describe_net -----------------------------------------------------------


def describe_net(net_name: str, pcb_path: str | Path) -> dict:
    board, refused = _load_board(pcb_path)
    if refused:
        return refused
    if net_name not in _known_nets(board):
        return _refusal(f"net {net_name!r} not found")

    pads: list[dict] = [{
        "id": p["id"],
        "footprint_ref": fp["reference"],
        "pad_number": p["number"],
        "position_mm": p["position_mm"],
    } for fp in board.footprints for p in fp["pads"] if p["net"] == net_name]
    tracks = [t for t in board.all_tracks if t["net"] == net_name]
    vias = [v for v in board.vias if v["net"] == net_name]
    zones = [{"id": z["id"], "layers": z["layers"], "name": z["name"]}
             for z in board.zones if z["net"] == net_name]

    length_by_layer: dict[str, float] = defaultdict(float)
    for t in tracks:
        layer = t["layer"] or "?"
        if t["kind"] == "arc" and "mid_mm" in t:
            pts = region_geometry.arc_points(
                tuple(t["start_mm"]), tuple(t["mid_mm"]), tuple(t["end_mm"]))
            length = sum(math.dist(a, b) for a, b in pairwise(pts))
        else:
            length = math.dist(t["start_mm"], t["end_mm"])
        length_by_layer[layer] += length
    widths = [t["width_mm"] for t in tracks if t["width_mm"] > 0]

    return {
        "ok": True, "source": "file", "net": net_name,
        "counts": {
            "pads": len(pads), "tracks": len(tracks),
            "vias": len(vias), "zones": len(zones),
            "arcs": sum(t["kind"] == "arc" for t in tracks),
            "other": 0,
        },
        "pads": pads, "tracks": tracks, "vias": vias, "zones": zones, "other": {},
        "metrics": {
            "track_length_by_layer_mm": {
                k: round(v, 4) for k, v in sorted(length_by_layer.items())
            },
            "total_track_length_mm": round(sum(length_by_layer.values()), 4),
            "width_range_mm": [min(widths), max(widths)] if widths else None,
            "via_count": len(vias),
            "pad_count": len(pads),
            "zone_count": len(zones),
        },
    }


# --- 3. describe_region --------------------------------------------------------


def describe_region(
    x_mm: float, y_mm: float, w_mm: float, h_mm: float,
    pcb_path: str | Path,
) -> dict:
    board, refused = _load_board(pcb_path)
    if refused:
        return refused
    target = (float(x_mm), float(y_mm), float(w_mm), float(h_mm))
    rect = region_geometry.Rect(target)

    fps_out = [_fp_summary(fp) for fp in board.footprints
               if fp.get("bbox_mm") and _rects_overlap(fp["bbox_mm"], target)]

    tracks_out = []
    for t in board.all_tracks:
        start, end = tuple(t["start_mm"]), tuple(t["end_mm"])
        path = (region_geometry.arc_points(start, tuple(t["mid_mm"]), end)
                if t["kind"] == "arc" and "mid_mm" in t else [start, end])
        if not region_geometry.stroke_touches_rect(path, t["width_mm"], rect):
            continue
        inside = all(region_geometry.point_in_rect(p, rect) for p in path)
        tracks_out.append({**t, "relation": "inside" if inside else "crosses"})

    vias_out = []
    for v in board.vias:
        at = tuple(v["position_mm"])
        r = v["diameter_nm"] / 2e6
        if region_geometry.point_rect_distance(at, rect) > r:
            continue
        vias_out.append({**v, "relation": "inside"
                         if region_geometry.point_in_rect(at, rect) else "crosses"})

    zones_out = []
    for z in board.zones:
        filled = [layer for layer, polys in z["filled_polygons"].items()
                  if any(region_geometry.polygon_hits_rect(p, rect) for p in polys)]
        outline = (region_geometry.polygon_hits_rect(z["outline_pts"], rect)
                   if z["outline_pts"] else False)
        if not filled and not outline:
            continue
        zones_out.append({
            "id": z["id"], "name": z["name"], "net": z["net"],
            "layers": z["layers"], "rule_area": z["rule_area"],
            "filled_layers_in_region": filled,
        })
    return {"ok": True, "source": "file",
            "region_mm": {"x": x_mm, "y": y_mm, "w": w_mm, "h": h_mm},
            "counts": {"footprints": len(fps_out), "tracks": len(tracks_out),
                       "vias": len(vias_out), "zones": len(zones_out)},
            "footprints": fps_out, "tracks": tracks_out,
            "vias": vias_out, "zones": zones_out}


# --- 4. board_summary ----------------------------------------------------------


def board_summary(pcb_path: str | Path, run_drc: bool = True) -> dict:
    board, refused = _load_board(pcb_path)
    if refused:
        return refused

    result: dict[str, Any] = {
        "ok": True, "source": "file",
        "copper_layer_count": len(board.copper_layers),
        "copper_layers": board.copper_layers,
        "outline_mm": board.outline_mm,
        "stackup": board.stackup,
        "counts": {
            "footprints": len(board.footprints),
            "tracks": len(board.all_tracks),
            "vias": len(board.vias),
            "zones": len(board.zones),
            "nets": len(_known_nets(board)),
            "pads": sum(len(fp["pads"]) for fp in board.footprints),
        },
    }
    if run_drc:
        from .cli import KiCadCli
        from .drc import DetachedBoardError

        try:
            cli = KiCadCli()
            with tempfile.TemporaryDirectory(prefix="kicad_mcp_summary_") as td:
                work = Path(td)
                staged = work / board.path.name
                shutil.copy2(board.path, staged)
                for ext in (".kicad_pro", ".kicad_dru", ".kicad_prl"):
                    side = board.path.with_suffix(ext)
                    if side.is_file():
                        shutil.copy2(side, staged.with_suffix(ext))
                res = cli.drc(staged, report_path=work / "drc.json",
                              schematic_parity=False, refill_zones=True)
        except (DetachedBoardError, OSError, RuntimeError,
                subprocess.SubprocessError) as exc:
            # The board counts are still valid; only the DRC verdict is missing.
            result["drc_summary"] = {"checked": False, "refilled": False,
                                     "reason": str(exc)}
            return result
        report = read_report(res)
        lost = no_report_reason(res)
        if report is not None:
            report = {**report, "zones_refilled": True}
        result["drc_summary"] = {
            "checked": lost is None,
            "violation_count": None if lost else len(report.get("violations", [])),
            "unconnected_net_count": None if lost else len(report.get("unconnected_items", [])),
            "refilled": report is not None and bool(report.get("zones_refilled")),
            **({"reason": lost} if lost else {}),
        }
    return result
