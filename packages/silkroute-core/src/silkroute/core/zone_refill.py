"""What the plot-time zone refill changed in the copper (SR-2309).

``KiCadCli.export_gerbers`` passes ``--check-zones`` by default: boards SilkRoute emits
carry zones with no stored fill (Phase 16 B′.2), and a rerouted board can carry a stale
one (SR-1753), so the fab output is refilled under the board's rules at plot time.

On a board somebody else released, that refill can change the copper that ships. The
OCP Discovery power board (KiCad 5.0.1, SR-2296) is the measured case: kicad-cli 10 plots
its stored fill exactly as the shipped gerbers have it, 1.075 mm from the board edge, and
the refill redraws both main pours 0.500 mm from it.

:func:`refill_delta` plots the copper layers a second time WITHOUT the refill and
compares them layer by layer with the refilled plot, so ``export_fab_package`` can say
whether — and how much — the copper it ships differs from the copper stored in the
board. Pass ``refill_zones=False`` there to ship the stored fill unchanged.
"""
from __future__ import annotations

import math
import re
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

#: Below these a layer counts as unchanged. KiCad's filler is not bit-reproducible
#: (SR-873): five back-to-back refills of solar_charger's L1 pour alternate between
#: 1376.1012 and 1376.0770 mm² (0.024 mm², 1.8e-5 of the pour) with the extent
#: unmoved, so the area tolerance is relative with an absolute floor — about 6x that
#: jitter. Discovery's refill (SR-2309) moves its pours 2 % / 0.575 mm, far past both.
AREA_TOL_MM2 = 0.05
AREA_TOL_REL = 1e-4
EXTENT_TOL_MM = 0.005

_FILE_FUNCTION_RE = re.compile(rb"%TF\.FileFunction,Copper,L(\d+),(\w+)")


def _scale(obj) -> float:
    return 25.4 if str(getattr(obj, "unit", "mm")).lower().startswith("inch") else 1.0


def _shoelace(points, k: float) -> float:
    pts = [(float(x) * k, float(y) * k) for x, y in points]
    return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1)
                   in zip(pts, pts[1:] + pts[:1], strict=True))) / 2.0


def copper_layer_metrics(gerber: Path) -> dict:
    """Pour metrics of one copper gerber: filled-region area (dark minus clear),
    region and flash counts, and the extent of the dark regions in mm.

    Regions are where zone fills land in a KiCad plot; pads are flashes and tracks are
    draws, which a refill does not move, so only regions carry the comparison.
    """
    from silkroute.core.gerber_text import open_gerber

    g = open_gerber(gerber)  # KiCad's fp_poly copper trips gerbonara's TD check (SR-3403)
    area = 0.0
    regions = flashes = 0
    xs: list[float] = []
    ys: list[float] = []
    for o in g.objects:
        cls = type(o).__name__
        if cls == "Flash":
            flashes += 1
        elif cls == "Region":
            regions += 1
            k = _scale(o)
            pts = list(o.outline)
            if len(pts) < 3:
                continue
            a = _shoelace(pts, k)
            if getattr(o, "polarity_dark", True):
                area += a
                xs += [float(x) * k for x, _ in pts]
                ys += [float(y) * k for _, y in pts]
            else:
                area -= a
    extent = ([round(min(xs), 4), round(min(ys), 4), round(max(xs), 4), round(max(ys), 4)]
              if xs else None)
    return {"region_area_mm2": round(area, 4), "regions": regions,
            "flashes": flashes, "region_extent_mm": extent}


def copper_gerbers(gerber_dir: Path) -> dict[str, Path]:
    """``{"L1,Top": path, ...}`` for every copper layer in a KiCad gerber folder."""
    out: dict[str, Path] = {}
    for p in sorted(Path(gerber_dir).iterdir()):
        if not p.is_file():
            continue
        try:
            head = p.read_bytes()[:4096]
        except OSError:
            continue
        m = _FILE_FUNCTION_RE.search(head)
        if m:
            out[f"L{m.group(1).decode()},{m.group(2).decode()}"] = p
    return out


#: Raster cell for :func:`region_moved_copper`. A 0.5 mm pour-edge move along 40 mm
#: reads 20 mm² either way; the 0.0005 mm the refill moves an IFA counterpoise's
#: sides (SR-3396) flips no cell centre (the phase keeps centres off round mm).
REGION_CELL_MM = 0.05
_RASTER_PHASE = 0.37


def region_polygons(gerber: Path) -> list[tuple[np.ndarray, bool]]:
    """Every ``Region`` of one gerber as ``(points (n, 2), dark)`` in BOARD mm.

    KiCad plots at the absolute origin with gerber Y up, so board ``y`` is
    gerber ``-y`` (``export_gerbers`` passes no ``--use-drill-file-origin``)."""
    from silkroute.core.gerber_text import open_gerber

    out: list[tuple[np.ndarray, bool]] = []
    for o in open_gerber(gerber).objects:
        if type(o).__name__ != "Region":
            continue
        pts = list(o.outline)
        if len(pts) < 3:
            continue
        k = _scale(o)
        arr = np.array([(float(x) * k, -float(y) * k) for x, y in pts])
        out.append((arr, bool(getattr(o, "polarity_dark", True))))
    return out


def _raster(polys: list[tuple[np.ndarray, bool]], box, cell: float) -> np.ndarray:
    """Even-odd scanline raster of ``polys`` (in plot order, clear regions erase)
    over ``box`` = ``[x0, y0, x1, y1]`` board mm, sampled at cell centres."""
    x0, y0, x1, y1 = box
    nx = max(1, math.ceil((x1 - x0) / cell))
    ny = max(1, math.ceil((y1 - y0) / cell))
    xs = x0 + (np.arange(nx) + _RASTER_PHASE) * cell
    ys = y0 + (np.arange(ny) + _RASTER_PHASE) * cell
    grid = np.zeros((ny, nx), dtype=bool)
    for pts, dark in polys:
        lo, hi = pts.min(axis=0), pts.max(axis=0)
        if hi[0] < x0 or lo[0] > x1 or hi[1] < y0 or lo[1] > y1:
            continue
        a, b = pts, np.roll(pts, -1, axis=0)
        mask = np.zeros_like(grid)
        for r in np.nonzero((ys >= lo[1]) & (ys <= hi[1]))[0]:
            y = ys[r]
            cross = (a[:, 1] > y) != (b[:, 1] > y)
            if not cross.any():
                continue
            ax, ay, bx, by = a[cross, 0], a[cross, 1], b[cross, 0], b[cross, 1]
            xi = np.sort(ax + (y - ay) * (bx - ax) / (by - ay))
            mask[r] = np.searchsorted(xi, xs) % 2 == 1
        grid = (grid | mask) if dark else (grid & ~mask)
    return grid


def region_moved_copper(stored: Path, refilled: Path, box, *,
                        cell_mm: float = REGION_CELL_MM) -> dict:
    """Pour copper that differs between two plots of one layer inside ``box``
    (``[x0, y0, x1, y1]`` board mm): ``moved_mm2`` is the area covered in one plot
    and not the other (``added_mm2`` + ``removed_mm2``), not the net change, so a
    pour that shifts sideways reads as moved. Regions only — pads and tracks are
    flashes and draws, which a refill does not move."""
    a, b = region_polygons(stored), region_polygons(refilled)
    every = [p for p, _ in a + b]
    if not every:
        return {"box_mm": list(box), "moved_mm2": 0.0, "added_mm2": 0.0,
                "removed_mm2": 0.0, "stored_mm2": 0.0, "cell_mm": cell_mm}
    lo = np.min([p.min(axis=0) for p in every], axis=0)
    hi = np.max([p.max(axis=0) for p in every], axis=0)
    clip = [max(box[0], lo[0]), max(box[1], lo[1]), min(box[2], hi[0]), min(box[3], hi[1])]
    if clip[0] >= clip[2] or clip[1] >= clip[3]:
        ga = gb = np.zeros((1, 1), dtype=bool)
    else:
        ga, gb = _raster(a, clip, cell_mm), _raster(b, clip, cell_mm)
    c2 = cell_mm * cell_mm
    added = float(np.count_nonzero(gb & ~ga)) * c2
    removed = float(np.count_nonzero(ga & ~gb)) * c2
    return {"box_mm": [round(float(v), 4) for v in box],
            "moved_mm2": round(added + removed, 3), "added_mm2": round(added, 3),
            "removed_mm2": round(removed, 3),
            "stored_mm2": round(float(np.count_nonzero(ga)) * c2, 3), "cell_mm": cell_mm}


def compare_copper(stored_dir: Path, refilled_dir: Path,
                   regions: dict[str, list] | None = None) -> dict:
    """Layer-by-layer comparison of two plots of the same board.

    ``regions`` (``{label: [x0, y0, x1, y1]}``, board mm) adds, on every CHANGED
    layer plotted on both sides, ``layers[name]["regions"][label]`` =
    :func:`region_moved_copper` — where on the board the refill moved copper."""
    stored, refilled = copper_gerbers(stored_dir), copper_gerbers(refilled_dir)
    layers: dict[str, Any] = {}
    changed: list[str] = []
    for name in sorted(set(stored) | set(refilled)):
        if name not in stored or name not in refilled:
            layers[name] = {"missing_from": "stored" if name not in stored else "refilled"}
            changed.append(name)
            continue
        a, b = copper_layer_metrics(stored[name]), copper_layer_metrics(refilled[name])
        d_area = round(b["region_area_mm2"] - a["region_area_mm2"], 4)
        if a["region_extent_mm"] and b["region_extent_mm"]:
            # Positive = the refilled pour reaches FURTHER out on that side.
            ea, eb = a["region_extent_mm"], b["region_extent_mm"]
            grow = [round(ea[0] - eb[0], 4), round(ea[1] - eb[1], 4),
                    round(eb[2] - ea[2], 4), round(eb[3] - ea[3], 4)]
        else:
            grow = None
        one_side_empty = (a["region_extent_mm"] is None) != (b["region_extent_mm"] is None)
        area_tol = max(AREA_TOL_MM2, AREA_TOL_REL * max(a["region_area_mm2"], b["region_area_mm2"]))
        diff = (abs(d_area) > area_tol
                or a["regions"] != b["regions"]
                or one_side_empty
                or (grow is not None and max(abs(v) for v in grow) > EXTENT_TOL_MM))
        layers[name] = {"stored": a, "refilled": b, "area_delta_mm2": d_area,
                        "extent_growth_mm": grow, "changed": diff}
        if diff:
            changed.append(name)
            if regions:
                layers[name]["regions"] = {
                    label: region_moved_copper(stored[name], refilled[name], box)
                    for label, box in regions.items()}
    return {"changed": bool(changed), "changed_layers": changed, "layers": layers}


def refill_delta(cli, pcb: Path | str, refilled_dir: Path,
                 regions: dict[str, list] | None = None) -> dict:
    """Plot ``pcb`` without the refill and compare it with ``refilled_dir``.

    ``stored_fill_present`` is false for a board none of whose zones carry a stored
    fill (every board SilkRoute emits before an editor touches it): there the refill
    is what puts the pours on the films at all. :func:`refill_warning` applies the
    same rule per layer — a layer whose stored plot has no pours is not warned about.
    ``regions`` is passed to :func:`compare_copper`.
    """
    text = Path(pcb).read_text(errors="replace")
    zones = len(re.findall(r"\(zone\b", text))
    stored_fill = "(filled_polygon" in text
    with tempfile.TemporaryDirectory(prefix="refill_delta_") as tmp:
        res = cli.export_gerbers(pcb, Path(tmp), check_zones=False)
        if not res.ok:
            return {"checked": False, "reason": f"stored-fill plot failed: {res.stderr[-300:]}"}
        cmp = compare_copper(Path(tmp), Path(refilled_dir), regions)
    return {"checked": True, "zones": zones, "stored_fill_present": stored_fill, **cmp}


def refill_warning(delta: dict | None, board: str) -> str | None:
    """The warning ``export_fab_package`` attaches, or ``None`` when there is none to give."""
    if not delta or not delta.get("checked") or not delta.get("changed"):
        return None
    parts = []
    for name in delta["changed_layers"]:
        lay = delta["layers"][name]
        if "area_delta_mm2" not in lay:
            parts.append(f"{name} missing from the {lay['missing_from']} plot")
            continue
        if lay["stored"]["regions"] == 0:
            # Nothing stored on this layer: the refill materialised pours the board
            # never had filled (every SilkRoute-emitted board) — the intended case.
            continue
        g = lay["extent_growth_mm"]
        reach = f", pour edge moved {max(g, key=abs):+.3f} mm" if g else ""
        parts.append(f"{name} {lay['area_delta_mm2']:+.2f} mm²{reach}")
    if not parts:
        return None
    return (f"{board}: the plot-time zone refill (--check-zones) changed the copper stored "
            f"in the board on {len(parts)} layer(s): {'; '.join(parts)}. The gerbers ship "
            "the REFILLED copper. If the stored fill is the released design (a board from "
            "another tool or person), re-export with refill_zones=False.")


__all__ = ["AREA_TOL_MM2", "AREA_TOL_REL", "EXTENT_TOL_MM", "REGION_CELL_MM", "compare_copper",
           "copper_gerbers", "copper_layer_metrics", "refill_delta", "refill_warning",
           "region_moved_copper", "region_polygons"]
