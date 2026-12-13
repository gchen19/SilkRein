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

import re
import tempfile
from pathlib import Path
from typing import Any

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


def compare_copper(stored_dir: Path, refilled_dir: Path) -> dict:
    """Layer-by-layer comparison of two plots of the same board."""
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
    return {"changed": bool(changed), "changed_layers": changed, "layers": layers}


def refill_delta(cli, pcb: Path | str, refilled_dir: Path) -> dict:
    """Plot ``pcb`` without the refill and compare it with ``refilled_dir``.

    ``stored_fill_present`` is false for a board none of whose zones carry a stored
    fill (every board SilkRoute emits before an editor touches it): there the refill
    is what puts the pours on the films at all. :func:`refill_warning` applies the
    same rule per layer — a layer whose stored plot has no pours is not warned about.
    """
    text = Path(pcb).read_text(errors="replace")
    zones = len(re.findall(r"\(zone\b", text))
    stored_fill = "(filled_polygon" in text
    with tempfile.TemporaryDirectory(prefix="refill_delta_") as tmp:
        res = cli.export_gerbers(pcb, Path(tmp), check_zones=False)
        if not res.ok:
            return {"checked": False, "reason": f"stored-fill plot failed: {res.stderr[-300:]}"}
        cmp = compare_copper(Path(tmp), Path(refilled_dir))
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


__all__ = ["AREA_TOL_MM2", "AREA_TOL_REL", "EXTENT_TOL_MM", "compare_copper", "copper_gerbers",
           "copper_layer_metrics", "refill_delta", "refill_warning"]
