"""Per-net routed copper measurements and revision deltas.

Conventions match the upstream ``measure.py`` of ``radiolok/pcb-layout-skill``:
sum of track and arc *centreline* lengths per full net name, count physical
vias, group length by ``(layer, width)``, and report ``current − before`` deltas.
Copper pours, pads, vertical via barrels and package delays are excluded.
Uses the repo's own ``pdn_parse._parse_pcb`` — no ``pcbnew`` dependency.
"""
from __future__ import annotations

import csv
import math
from collections import Counter, defaultdict
from pathlib import Path

from .pdn_parse import _parse_pcb

_CSV_HEADER = ["net", "mm", "vias", "delta_mm", "delta_vias",
               "layer/width_mm=length_mm"]


def _arc_length_mm(start, mid, end) -> float:
    """Exact length of the circular arc through ``start -> mid -> end``."""
    (x1, y1), (x2, y2), (x3, y3) = start, mid, end
    d = 2.0 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(d) < 1e-12:
        return math.dist(start, mid) + math.dist(mid, end)
    s1 = x1 * x1 + y1 * y1
    s2 = x2 * x2 + y2 * y2
    s3 = x3 * x3 + y3 * y3
    cx = (s1 * (y2 - y3) + s2 * (y3 - y1) + s3 * (y1 - y2)) / d
    cy = (s1 * (x3 - x2) + s2 * (x1 - x3) + s3 * (x2 - x1)) / d
    r = math.hypot(x1 - cx, y1 - cy)
    if r <= 0:
        return 0.0
    a1 = math.atan2(y1 - cy, x1 - cx)
    am = math.atan2(y2 - cy, x2 - cx)
    a3 = math.atan2(y3 - cy, x3 - cx)
    while am < a1:
        am += 2.0 * math.pi
    sweep = a3 - a1
    while sweep < 0:
        sweep += 2.0 * math.pi
    if am - a1 > sweep + 1e-6:
        sweep -= 2.0 * math.pi
    return r * abs(sweep)


def measure_routes(pcb_path: Path | str) -> dict:
    """``{total_mm, total_vias, nets: {name: {mm, vias, segments, detail}}}``."""
    pcb = _parse_pcb(pcb_path)
    names = pcb["net_names"]
    length: Counter = Counter()
    vias: Counter = Counter()
    segments: Counter = Counter()
    widths: dict[str, Counter] = defaultdict(Counter)
    for track in pcb["tracks"]:
        net = names.get(track.net_id) or "<no net>"
        d = (_arc_length_mm(track.start, track.mid, track.end)
             if track.mid is not None else math.dist(track.start, track.end))
        length[net] += d
        segments[net] += 1
        widths[net][(track.layer, round(float(track.width_mm), 4))] += d
    for via in pcb["vias"]:
        vias[names.get(via.net_id) or "<no net>"] += 1
    nets = {}
    for net in set(length) | set(vias):
        detail = " | ".join(f"{layer}/{w:g}={d:.4f}"
                            for (layer, w), d in sorted(widths[net].items()))
        nets[net] = {
            "mm": round(length[net], 4),
            "vias": vias[net],
            "segments": segments[net],
            "detail": detail,
        }
    return {
        "total_mm": round(sum(length.values()), 3),
        "total_vias": sum(vias.values()),
        "nets": nets,
    }


def compare_routes(pcb_path: Path | str, before_pcb: Path | str | None = None,
                   nets: list[str] | None = None) -> dict:
    """Per-net measurements, with signed ``current − before`` deltas if ``before_pcb``.

    ``nets`` filters full net names (``fnmatch`` patterns allowed). Rows are
    ordered by the largest length decrease first, as in ``measure.py``. A net
    renamed between the two boards is not paired across the rename: it shows up
    as one removed (negative delta) and one added (positive delta).
    """
    import fnmatch

    cur = measure_routes(pcb_path)
    prev = measure_routes(before_pcb) if before_pcb else None
    all_names = set(cur["nets"]) | (set(prev["nets"]) if prev else set())
    if nets:
        all_names = {n for n in all_names
                     if any(fnmatch.fnmatchcase(n, p) for p in nets)}
    rows = []
    for net in sorted(all_names, key=lambda n: (
            -(prev["nets"].get(n, {}).get("mm", 0.0) - cur["nets"].get(n, {}).get("mm", 0.0))
            if prev else 0.0, n)):
        c, p = cur["nets"].get(net, {}), (prev["nets"].get(net, {}) if prev else {})
        row = {"net": net, "mm": c.get("mm", 0.0), "vias": c.get("vias", 0),
               "detail": c.get("detail", "")}
        if prev is not None:
            row["delta_mm"] = round(c.get("mm", 0.0) - p.get("mm", 0.0), 4)
            row["delta_vias"] = c.get("vias", 0) - p.get("vias", 0)
        rows.append(row)
    out = {
        "ok": True, "pcb_path": str(pcb_path),
        "total_mm": cur["total_mm"] if not nets else round(sum(r["mm"] for r in rows), 3),
        "total_vias": cur["total_vias"] if not nets else sum(r["vias"] for r in rows),
        "nets": rows,
        "basis": ("routed centreline track/arc length and via counts; excludes "
                  "zones, pads, via barrels and package delays"),
    }
    if prev is not None:
        out["before_pcb"] = str(before_pcb)
        # Keep totals and deltas on the same basis when ``nets`` filters rows.
        out["delta_total_mm"] = (
            round(sum(r["delta_mm"] for r in rows), 4) if nets
            else round(cur["total_mm"] - prev["total_mm"], 4))
        out["delta_total_vias"] = (
            sum(r["delta_vias"] for r in rows) if nets
            else cur["total_vias"] - prev["total_vias"])
    return out


def write_csv(report: dict, out_path: Path | str) -> None:
    """Write the report in ``measure.py`` semicolon CSV format; never overwrite."""
    has_before = "before_pcb" in report
    with Path(out_path).open("x", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh, delimiter=";")
        writer.writerow(_CSV_HEADER)
        for row in report["nets"]:
            diff = ([row["delta_mm"], row["delta_vias"]] if has_before else ["", ""])
            writer.writerow([row["net"], row["mm"], row["vias"], *diff,
                             row["detail"]])
