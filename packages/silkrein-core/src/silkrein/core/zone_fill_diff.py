"""Zone-by-zone comparison of two fills of the same board, tolerant to filler jitter (SR-2698).

KiCad 10's filler is not reproducible run to run. Refilling the SAME unmodified
``solar_charger.kicad_pcb`` lands in one of exactly two states (measured: 31 refills
in six configurations, the committed state in 12), and the state is shared by three
F.Cu pours — GND 442e1cab, +VSYS 71d3c98b, +BATT b968fb39 — while the other 16 zones
come back byte-identical. It is KiCad's, not our staging (bare ``kicad-cli pcb drc
--refill-zones --save-board`` on a plain copy flips too), and not plain thread
scheduling or heap layout: it reproduces with ``MaximumThreads=1`` in
``kicad_advanced``, with ASLR off, with both, and under ``MALLOC_PERTURB_``. The two
states differ in how thermal-spoke ends and knock-out arcs around a few pads are
drawn; measured between them:

==========  ===============  ===============  ==================
zone        area delta mm²   Hausdorff mm     vertices
==========  ===============  ===============  ==================
GND         −0.0089 / 1179   0.0077           10401 ↔ 10347
+VSYS       −0.0001 / 51     0.0008           309 ↔ 304
+BATT       +0.0332 / 16     0.0679           197 ↔ 120
==========  ===============  ===============  ==================

The +BATT 0.068 mm is J3 pin 1 (a 1.7 mm THT pad inside its own pour): one state
draws the thermal-spoke ends round, the other flat.

So a refill that changed no copper still rewrites the ``filled_polygon`` point lists,
and any comparison of point lists reports a change. :func:`compare_zone_fills` sorts
every zone/layer into ``identical`` (same points), ``jitter`` (points differ, but
area, islands and outline all agree within the tolerances below) or ``changed``.
The tolerances are the per-layer ones :mod:`kicad_mcp.zone_refill` already uses for
"the refill changed nothing" plus a Hausdorff bound ~1.5× the largest jitter
measured. A real edit that moves a pour edge by < 0.1 mm over any length moves the
area past the floor; a local one ≥ 0.1 mm moves the Hausdorff distance past it.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import numpy as np

from . import sexpr
from .zone_refill import AREA_TOL_MM2, AREA_TOL_REL

#: Largest point-to-outline distance (either direction) still read as filler jitter.
#: Measured jitter on solar_charger: 0.068 mm (SR-2698).
HAUSDORFF_TOL_MM = 0.1

#: Unmatched vertices beyond this are sampled evenly for the Hausdorff distance —
#: a fill that differs in that many vertices is a real change anyway.
_MAX_EXACT_VERTICES = 4000

_ZONE_BLOCK_RE = re.compile(r"^\t\(zone\b.*?^\t\)", re.DOTALL | re.MULTILINE)
_UUID_RE = re.compile(r'\(uuid "?([^"\s)]+)"?\)')
_NET_NAME_RE = re.compile(r'\(net_name "((?:[^"\\]|\\.)*)"\)')
_NET_RE = re.compile(r'\(net (?:\d+ )?"((?:[^"\\]|\\.)*)"\)')
_LAYER_RE = re.compile(r'\(layer "([^"]+)"\)')
_XY_RE = re.compile(r"\(xy (-?[\d.eE+-]+) (-?[\d.eE+-]+)\)")


def _zone_net(block: str) -> str | None:
    m = _NET_NAME_RE.search(block) or _NET_RE.search(block)
    return m.group(1) if m else None


def _fill_islands(block: str) -> dict[str, list[np.ndarray]]:
    """``{layer: [island points (n, 2)]}`` of one zone block's ``filled_polygon``s."""
    out: dict[str, list[np.ndarray]] = {}
    for chunk in block.split("(filled_polygon")[1:]:
        layer = _LAYER_RE.search(chunk)
        pts = _XY_RE.findall(chunk.split("(polygon", 1)[0])
        if layer and len(pts) >= 3:
            out.setdefault(layer.group(1), []).append(np.array(pts, dtype=float))
    return out


def read_zone_fills(board: Path | str) -> dict[str, dict[str, Any]]:
    """``{zone key: {"net", "fills": {layer: [islands]}}}`` from a ``.kicad_pcb``.

    ``board`` is a path or the file's text. The key is the zone's uuid (``#<i>``
    when it has none). Read with regexes, not the s-expression parser: a 115-part
    board's fills are ~15 k vertices and this runs after every refill."""
    text = board if isinstance(board, str) and "\n" in board else Path(board).read_text(
        errors="replace")
    zones: dict[str, dict[str, Any]] = {}
    for i, block in enumerate(_ZONE_BLOCK_RE.findall(text)):
        head = block.split("(polygon", 1)[0]
        uuid = _UUID_RE.search(head)
        key = uuid.group(1) if uuid else f"#{i}"
        zones[key] = {"net": _zone_net(head), "fills": _fill_islands(block)}
    return zones


def _on_copper(names: list, copper: list[str]) -> list[str]:
    """The copper layers a ``(layers …)`` list means, ``*.Cu`` and ``F&B.Cu`` spelled out."""
    out: list[str] = []
    for name in map(str, names):
        out += (copper if name == "*.Cu" else ["F.Cu", "B.Cu"] if name == "F&B.Cu"
                else [name] if name in copper else [])
    return out


def unfilled_zones(board: Path | str) -> list[dict[str, Any]]:
    """``{"net", "layers"}`` per copper zone and the layers it has no stored fill on
    (#849): a plot without a refill draws nothing there. A keep-out is not copper."""
    doc = sexpr.loads(Path(board).read_text(encoding="utf-8", errors="replace"))
    table = {row[1]: str(row[2]) for row in doc if sexpr.tag_of(row) == "net" and len(row) > 2}
    copper = [str(row[1]) for row in (sexpr.first(doc, "layers") or [])[1:]
              if len(row) > 2 and str(row[2]) in ("signal", "power", "mixed", "jumper")]
    out = []
    for zone in sexpr.find_all(doc, "zone"):
        polys = sexpr.find_all(zone, "filled_polygon") + sexpr.find_all(zone, "fill_segments")
        on = [sexpr.value_of(p, "layer") for p in polys]
        if sexpr.first(zone, "keepout") or None in on:      # KiCad 5: a fill names no layer
            continue
        names = [n for tag in ("layer", "layers") for n in (sexpr.first(zone, tag) or [])[1:]]
        empty = [n for n in _on_copper(names, copper) if n not in on]
        if empty:
            net = sexpr.value_of(zone, "net_name") or sexpr.value_of(zone, "net") or ""
            out.append({"net": table.get(net, "") if isinstance(net, int) else str(net),
                        "layers": empty})
    return out


def _area(islands: list[np.ndarray]) -> float:
    # A KiCad filled_polygon is a fractured outline (holes bridged in), so the
    # shoelace of each island is its copper area.
    return float(sum(abs(np.dot(p[:, 0], np.roll(p[:, 1], -1))
                         - np.dot(p[:, 1], np.roll(p[:, 0], -1))) / 2.0 for p in islands))


def _directed(a: list[np.ndarray], b: list[np.ndarray]) -> tuple[float, bool]:
    """Largest distance from a vertex of ``a`` to the outline of ``b``; ``sampled``."""
    av = np.vstack(a)
    bv = np.vstack(b)
    shared = {tuple(r) for r in bv.tolist()}
    far = np.array([tuple(r) not in shared for r in av.tolist()])
    pts = av[far]
    if not len(pts):
        return 0.0, False
    sampled = len(pts) > _MAX_EXACT_VERTICES
    if sampled:
        pts = pts[np.linspace(0, len(pts) - 1, _MAX_EXACT_VERTICES).astype(int)]
    p0 = np.vstack(b)
    p1 = np.vstack([np.roll(isl, -1, axis=0) for isl in b])
    v = p1 - p0
    vv = np.maximum((v * v).sum(axis=1), 1e-18)
    worst = 0.0
    for i in range(0, len(pts), 256):
        q = pts[i:i + 256, None, :]
        t = np.clip(((q - p0) * v).sum(axis=-1) / vv, 0.0, 1.0)
        d = np.linalg.norm(q - (p0 + t[..., None] * v), axis=-1).min(axis=1)
        worst = max(worst, float(d.max()))
    return worst, sampled


def compare_fill(a: list[np.ndarray], b: list[np.ndarray]) -> dict[str, Any]:
    """One zone/layer: ``identical`` / ``jitter`` / ``changed`` and the measures."""
    rec: dict[str, Any] = {"islands": [len(a), len(b)],
                           "vertices": [int(sum(len(p) for p in a)),
                                        int(sum(len(p) for p in b))]}
    if not a or not b:
        rec["status"] = "changed" if (a or b) else "identical"
        rec["reason"] = "filled on one side only" if (a or b) else "unfilled on both"
        return rec
    if len(a) == len(b) and all(np.array_equal(x, y) for x, y in zip(a, b, strict=True)):
        rec.update(status="identical", area_delta_mm2=0.0, hausdorff_mm=0.0)
        return rec
    aa, ab = _area(a), _area(b)
    h1, s1 = _directed(a, b)
    h2, s2 = _directed(b, a)
    rec.update(area_mm2=[round(aa, 4), round(ab, 4)], area_delta_mm2=round(ab - aa, 6),
               hausdorff_mm=round(max(h1, h2), 6))
    if s1 or s2:
        rec["hausdorff_sampled"] = True
    area_tol = max(AREA_TOL_MM2, AREA_TOL_REL * max(aa, ab))
    reasons = []
    if len(a) != len(b):
        reasons.append("island count")
    if abs(ab - aa) > area_tol:
        reasons.append("area")
    if max(h1, h2) > HAUSDORFF_TOL_MM:
        reasons.append("outline")
    rec["status"] = "changed" if reasons else "jitter"
    if reasons:
        rec["reason"] = ", ".join(reasons)
    return rec


def compare_zone_fills(before: Path | str | dict, after: Path | str | dict) -> dict[str, Any]:
    """Zone-by-zone, layer-by-layer comparison of two fills of a board.

    ``before`` / ``after`` are ``.kicad_pcb`` paths, their text, or
    :func:`read_zone_fills` output. ``copper_changed`` is false when every zone is
    ``identical`` or ``jitter`` — a refill that changed no copper (SR-2698). ``changed``
    lists the zone/layers that moved past the tolerances, ``jitter`` the ones whose
    points differ within them; a zone present on one side only is ``changed``."""
    za = before if isinstance(before, dict) else read_zone_fills(before)
    zb = after if isinstance(after, dict) else read_zone_fills(after)
    out: dict[str, list] = {"identical": [], "jitter": [], "changed": []}
    for key in sorted(set(za) | set(zb)):
        if key not in za or key not in zb:
            side = "after" if key not in za else "before"
            out["changed"].append({"zone": key, "net": (za.get(key) or zb[key])["net"],
                                   "status": "changed", "reason": f"zone only {side}"})
            continue
        fa, fb = za[key]["fills"], zb[key]["fills"]
        for layer in sorted(set(fa) | set(fb)):
            rec = compare_fill(fa.get(layer, []), fb.get(layer, []))
            row = {"zone": key, "net": za[key]["net"], "layer": layer, **rec}
            out[rec["status"]].append(row if rec["status"] != "identical"
                                      else {"zone": key, "layer": layer})
    return {"checked": True, "zones": len(set(za) | set(zb)),
            "copper_changed": bool(out["changed"]), **out,
            "tolerance": {"area_mm2": AREA_TOL_MM2, "area_rel": AREA_TOL_REL,
                          "hausdorff_mm": HAUSDORFF_TOL_MM}}


__all__ = ["HAUSDORFF_TOL_MM", "compare_fill", "compare_zone_fills", "read_zone_fills"]
