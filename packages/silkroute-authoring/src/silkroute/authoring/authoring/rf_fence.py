"""RF stitching-fence generator (SR-310 lane 4) — the A3 checker's dual.

:func:`analysis.rf_rules.check_rf_structure_layout`'s ``stitching_fence``
rule grades an RF structure's perimeter for a reference-via ring at pitch
≤ λ_g/10 (nearest-via form: every perimeter sample within λ_g/20 of a
reference via) — the field-validated electric-wall condition
(``design/openems_via_fence_2026-07-13.md``, SR-269). This module *generates*
that ring on an existing routed board, sized so the checker passes by
construction, then re-runs the checker as the gate.

Geometry: vias sit on the region perimeter expanded outward by
``offset_mm``. A perimeter sample's worst distance to the ring is
``sqrt(offset² + (pitch/2)²)``, so the pitch is auto-sized to
``2·sqrt((λ_g/20)² − offset²)`` (capped at the nominal λ_g/10) — the widest
spacing that still satisfies the check. ``offset_mm`` must therefore stay
below λ_g/20; that's validated, not guessed.

Same post-route text-append contract as :mod:`authoring.return_path` (the
targeted return-via sibling): the input board is never modified, candidate
vias that would collide with foreign copper are skipped (reported — a skip
can open a fence gap, which the after-check will honestly fail), and the
result carries the fence check before/after plus a DRC delta.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Optional

from silkroute.core import sexpr
from silkroute.core.analysis.board_stackup import resolve_board_stackup
from silkroute.analysis.analysis.pdn import _parse_pcb
from silkroute.core.analysis.pdn_parse import _loads_board_text, _net_ref_tokens, pad_rect_of
from silkroute.analysis.analysis.rf_rules import (
    _region_of_nets, check_rf_structure_layout, lambda_g_mm)
from silkroute.layout.authoring.pcb_writer import (
    _STITCH_VIA_DRILL_MM,
    _STITCH_VIA_SIZE_MM,
    _emit_via,
)
from silkroute.authoring.authoring.return_path import _insert_before_final_paren
from silkroute.authoring.project_file import ensure_project_file

# Edge.Cuts graphic tags and the coordinate-bearing children scanned for the
# outline bbox.
_EDGE_TAGS = ("gr_line", "gr_rect", "gr_arc", "gr_poly", "gr_circle")
_COORD_TAGS = ("start", "end", "mid", "center")


def _edge_cuts_bbox(pcb_path: Path) -> Optional[tuple]:
    """Bounding box (x0, y0, x1, y1) of the board's ``Edge.Cuts`` outline
    graphics, or ``None`` when the board carries no outline. Exact for the
    rectangular outlines the emitter produces; for non-rectangular boards it
    is a coarse guard (over-permissive on concave regions — the DRC delta
    still catches those)."""
    try:
        doc = sexpr.load(pcb_path)
    except Exception:
        return None
    xs: list[float] = []
    ys: list[float] = []
    for tag in _EDGE_TAGS:
        for node in sexpr.find_all(doc, tag):
            layer = sexpr.first(node, "layer")
            if not (layer is not None and len(layer) >= 2
                    and str(layer[1]) == "Edge.Cuts"):
                continue
            for ct in _COORD_TAGS:
                c = sexpr.first(node, ct)
                if c is not None and len(c) >= 3:
                    xs.append(float(c[1]))
                    ys.append(float(c[2]))
            pts = sexpr.first(node, "pts")
            if pts is not None:
                for xy in sexpr.find_all(pts, "xy"):
                    if len(xy) >= 3:
                        xs.append(float(xy[1]))
                        ys.append(float(xy[2]))
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _point_segment_dist(px, py, ax, ay, bx, by) -> float:
    vx, vy = bx - ax, by - ay
    L2 = vx * vx + vy * vy
    if L2 <= 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / L2))
    return math.hypot(px - (ax + t * vx), py - (ay + t * vy))


def _perimeter_ring(region, offset_mm, pitch_mm) -> list[tuple[float, float]]:
    """Via centers on the region rect expanded by ``offset_mm``, spaced ≤
    ``pitch_mm`` per side with corners always included (deterministic)."""
    x0, y0, x1, y1 = region
    x0, y0, x1, y1 = (x0 - offset_mm, y0 - offset_mm,
                      x1 + offset_mm, y1 + offset_mm)
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    pts: list[tuple[float, float]] = []
    for i, (ax, ay) in enumerate(corners):
        bx, by = corners[(i + 1) % 4]
        side = math.hypot(bx - ax, by - ay)
        n = max(1, math.ceil(side / pitch_mm))
        for k in range(n):        # corner included, next corner owned by next side
            t = k / n
            pts.append((round(ax + (bx - ax) * t, 4),
                        round(ay + (by - ay) * t, 4)))
    return pts


def generate_rf_fence(
    pcb_path: Path | str,
    *,
    f_max_hz: float,
    nets: Optional[list[str]] = None,
    region: Optional[tuple] = None,
    out_pcb: Optional[Path | str] = None,
    reference_net: str = "GND",
    offset_mm: float = 0.5,
    pitch_mm: Optional[float] = None,
    via_size_mm: float = _STITCH_VIA_SIZE_MM,
    via_drill_mm: float = _STITCH_VIA_DRILL_MM,
    clearance_mm: float = 0.3,
    dielectric_eps_r: Optional[float] = None,
    verify: bool = True,
) -> dict:
    """Drop a λ_g/10 reference-via fence around an RF structure and verify.

    The structure is named by signal ``nets`` (region = their routed copper's
    snug bbox) and/or an explicit ``region`` ``(x0, y0, x1, y1)`` in mm —
    the same convention as ``check_rf_structure_layout``. Returns
    ``{ok, pcb_out, pro_out, vias_added, vias_skipped, pitch_mm, lambda_g_mm,
    fence_check_before?, fence_check_after?, drc_delta?, warnings}``.
    """
    pcb_path = Path(pcb_path).resolve()
    if not pcb_path.exists():
        return {"ok": False, "reason": f"{pcb_path} does not exist"}
    if f_max_hz <= 0:
        return {"ok": False, "reason": "f_max_hz must be > 0"}

    warnings: list[str] = []
    pcb = _parse_pcb(pcb_path)
    name_to_id = {name: nid for nid, name in pcb["net_names"].items()}
    ref_id = name_to_id.get(reference_net)
    if ref_id is None:
        return {"ok": False,
                "reason": f"reference net {reference_net!r} not in board"}
    sig_ids = {name_to_id[n] for n in (nets or []) if n in name_to_id}
    for n in (nets or []):
        if n not in name_to_id:
            warnings.append(f"signal net {n!r} not found in board net table")

    # λ_g sizing mirrors the checker exactly: largest dielectric εr wins.
    # SR-2886: declared layers only — this writes copper, so a board without a
    # stackup is refused, never sized on an assumed one.
    board_stack = resolve_board_stackup(pcb_path, allow_assumed=False)
    eps_candidates = [l.eps_r for l in board_stack.layers
                      if l.kind == "dielectric" and l.eps_r]
    eps = dielectric_eps_r if dielectric_eps_r is not None else (
        max(eps_candidates) if eps_candidates else None)
    if eps is None:
        return {"ok": False, **board_stack.provenance(), "reason":
                "no dielectric eps_r resolvable — pass dielectric_eps_r"}
    prov = (board_stack.provenance() if dielectric_eps_r is None
            else {"stackup_source": "argument"})
    lam = lambda_g_mm(f_max_hz, eps)
    fence_thresh = lam / 20.0

    if region is not None:
        x0, y0, x1, y1 = region
        region = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
    else:
        region = _region_of_nets(pcb, sig_ids)
    if region is None:
        return {"ok": False, "reason":
                "no region — pass region= or nets with routed copper"}

    if offset_mm >= fence_thresh:
        return {"ok": False, "reason": (
            f"offset_mm={offset_mm:g} ≥ λ_g/20={fence_thresh:.3f} mm at "
            f"{f_max_hz:g} Hz — a ring that far out cannot satisfy the fence "
            "check; reduce offset_mm or f_max_hz")}
    auto_pitch = 2.0 * math.sqrt(fence_thresh ** 2 - offset_mm ** 2)
    pitch = min(pitch_mm or auto_pitch, auto_pitch, lam / 10.0)

    # Collision guard: skip ring positions that would land the via barrel
    # within ``clearance_mm`` of foreign copper (tracks, vias, pads on other
    # nets). Skips are reported; the after-check grades the resulting gap.
    r_via = via_size_mm / 2.0
    foreign_tracks = [t for t in pcb["tracks"] if t.net_id != ref_id]
    foreign_vias = [v for v in pcb["vias"] if v.net_id != ref_id]
    # each with the centre of its copper (a drill offset moves it off the pad)
    foreign_pads = [(p, pad_rect_of(p)) for p in pcb["pads"].values()
                    if p.net_id is not None and p.net_id != ref_id]

    def _collides(x: float, y: float) -> Optional[str]:
        for t in foreign_tracks:
            d = _point_segment_dist(x, y, *t.start, *t.end)
            if d < r_via + t.width_mm / 2.0 + clearance_mm:
                return f"track net {pcb['net_names'].get(t.net_id, t.net_id)}"
        for v in foreign_vias:
            if math.hypot(x - v.at[0], y - v.at[1]) < (
                    r_via + (v.size_mm or via_size_mm) / 2.0 + clearance_mm):
                return f"via net {pcb['net_names'].get(v.net_id, v.net_id)}"
        for p, rect in foreign_pads:
            if p.copper is not None:
                # #310: a custom pad is its anchor AND primitives — the
                # distance to that copper, not to a disc round the anchor
                hit = p.copper.distance(x, y) < r_via + clearance_mm
            else:
                half = max(p.size_mm) / 2.0 if any(p.size_mm) else 0.5
                hit = math.hypot(x - rect.cx, y - rect.cy) < r_via + half + clearance_mm
            if hit:
                return f"pad {p.ref}.{p.number}"
        return None

    # Board-edge guard: a fence ring around a structure near the edge must
    # not emit vias outside (or hard against) Edge.Cuts. Bbox of the outline
    # graphics, shrunk by the via radius + clearance.
    outline = _edge_cuts_bbox(pcb_path)
    if outline is None:
        warnings.append("no Edge.Cuts outline found — fence positions not "
                        "checked against the board edge")
    edge_margin = r_via + clearance_mm

    # SR-1905 — write the vias in the board's own net dialect. ``ref_id`` is a
    # synthetic id on a board KiCad 10 saved (no net table); a bare ``(net N)``
    # there loads on no net, or on an unrelated one, while our own re-read of
    # it still resolves — so the fence check below would pass on copper KiCad
    # does not put on the reference net.
    text = pcb_path.read_text()
    ref_tok = _net_ref_tokens(_loads_board_text(text)).get(reference_net, ref_id)
    ring = _perimeter_ring(region, offset_mm, pitch)
    blocks: list[str] = []
    added: list[dict] = []
    skipped: list[dict] = []
    for x, y in ring:
        if outline is not None and not (
                outline[0] + edge_margin <= x <= outline[2] - edge_margin
                and outline[1] + edge_margin <= y <= outline[3] - edge_margin):
            skipped.append({"at": [x, y], "blocked_by": "board edge"})
            continue
        hit = _collides(x, y)
        if hit is not None:
            skipped.append({"at": [x, y], "blocked_by": hit})
            continue
        blocks.append(_emit_via(ref_tok, x, y,
                                size_mm=via_size_mm, drill_mm=via_drill_mm))
        added.append({"at": [x, y]})
    if skipped:
        warnings.append(
            f"{len(skipped)} fence via(s) skipped (foreign copper / board "
            "edge) — the fence check below grades the resulting gap(s)")

    out = (Path(out_pcb).resolve() if out_pcb
           else pcb_path.with_name(f"{pcb_path.stem}.fenced.kicad_pcb"))
    out.write_text(_insert_before_final_paren(text, blocks))
    # SR-3263: the project travels with the fenced board, or the next tool on it
    # (DRC, a keep-out, another fence) is refused as a detached board.
    carried = ensure_project_file(out, rules_from=pcb_path)
    if not carried.get("ok"):
        warnings.append(f"{out.name} has no .kicad_pro: {carried.get('reason')} "
                        "— DRC refuses it until ensure_project_file makes one")

    result: dict[str, Any] = {
        "ok": True,
        "pcb_in": str(pcb_path),
        "pcb_out": str(out),
        "pro_out": carried.get("project"),
        **prov,
        "eps_r": eps,
        "lambda_g_mm": round(lam, 3),
        "fence_threshold_mm": round(fence_thresh, 3),
        "pitch_mm": round(pitch, 3),
        "region": [round(v, 3) for v in region],
        "vias_added": added,
        "vias_skipped": skipped,
        "warnings": warnings,
    }

    if verify:
        check_kw = dict(f_max_hz=f_max_hz, nets=nets, region=region,
                        rules=("stitching_fence",),
                        reference_nets=(reference_net,),
                        dielectric_eps_r=dielectric_eps_r)
        result["fence_check_before"] = check_rf_structure_layout(
            pcb_path, **check_kw)["rules"]["stitching_fence"]
        result["fence_check_after"] = check_rf_structure_layout(
            out, **check_kw)["rules"]["stitching_fence"]
        # DRC delta — late import to keep authoring/ free of a hard
        # autorouter dependency at import time.
        import shutil
        import tempfile
        from silkroute.core.cli import KiCadCli
        from silkroute.route.autorouter._verify import drc_before_after
        cli = KiCadCli()
        with tempfile.TemporaryDirectory(prefix="kicad_mcp_rffence_") as td:
            staged = Path(td) / out.name
            shutil.copy(out, staged)
            result.update(drc_before_after(pcb_path, staged, cli, Path(td)))

    return result
