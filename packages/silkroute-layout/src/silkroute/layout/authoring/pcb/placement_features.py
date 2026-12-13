"""Route-free placement features + a labelled-row log (SR-1723).

SR-1012 refuted every route-free routability proxy AS A SINGLE SCALAR: RUDY
anti-correlated, occupancy inverted between boards, crossings flipped sign,
HPWL was inconsistent. A learned COMBINATION has never been tried. The data to
try it has been produced and thrown away every time a placement was routed:
the SR-1453 portfolio slates, SR-1720's ensemble, SR-1722's nuisance selector.

This module does two things.

* :func:`placement_features` reads one placed ``.kicad_pcb`` and returns a fixed
  vector of route-free numbers (~0.1–0.5 s). It reuses the SR-1012 proxies so the
  learned model sees exactly what they saw, and adds size, density and
  pad-spacing terms.
* :func:`append_row` appends one labelled row to a JSONL: features, board sha,
  routed outcome, engine and version. Every row is self-describing, so
  rows from different benches pool without a schema file.

Label with **Freerouting**, the production router. SR-1720 measured KRT's floor
ranking placements AGAINST FR on 3 of 4 frontier boards.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from pathlib import Path

#: The feature vector, in order. A row carries its features BY NAME, so adding a
#: name here does not invalidate old rows (a model reads the names it was
#: trained on; a missing one is a row it skips).
FEATURE_NAMES: tuple[str, ...] = (
    "n_pads", "n_nets", "board_w_mm", "board_h_mm", "board_area_mm2",
    "pad_density_per_cm2", "hpwl_mm", "hpwl_per_net_mm", "max_net_span_mm",
    "rudy_p95", "rudy_peak", "rudy_mean",
    "crossings",
    "escape_deficit",
    "occ_worst", "occ_mean", "occ_blocked_1mm",
    "gap_min_mm", "gap_p10_mm", "gap_mean_mm", "n_gaps_below_0p5mm",
    "vias", "track_mm",
)


def _pad_gap_stats(pads, id_to_name) -> dict:
    """Nearest cross-net pad EDGE gap per pad (axis-aligned boxes; rotation is
    folded into the box). This is the geometric neck a trace must pass."""
    from .routability_oracle import _pad_world_aabb
    boxes = [(_pad_world_aabb(p), id_to_name.get(p.net_id or 0, "")) for p in pads]
    nearest: list[float] = []
    for i, (a, na) in enumerate(boxes):
        best = math.inf
        for j, (b, nb) in enumerate(boxes):
            if i == j or (na and na == nb):
                continue
            dx = max(b[0] - a[2], a[0] - b[2], 0.0)
            dy = max(b[1] - a[3], a[1] - b[3], 0.0)
            best = min(best, math.hypot(dx, dy))
        if best < math.inf:
            nearest.append(best)
    if not nearest:
        return {"gap_min_mm": 0.0, "gap_p10_mm": 0.0, "gap_mean_mm": 0.0,
                "n_gaps_below_0p5mm": 0}
    s = sorted(nearest)
    return {"gap_min_mm": round(s[0], 4), "gap_p10_mm": round(s[len(s) // 10], 4),
            "gap_mean_mm": round(sum(s) / len(s), 4),
            "n_gaps_below_0p5mm": sum(1 for g in s if g < 0.5)}


def placement_features(pcb: Path | str, *, route_nets: list[str] | None = None) -> dict:
    """``{name: float}`` for every name in :data:`FEATURE_NAMES`, plus
    ``_secs``. A proxy that fails on this board contributes ``None``; the row is
    kept, and the model decides what a missing value means."""
    from silkroute.route.autorouter.engines import _count_copper

    from . import routability_oracle as ro

    t0 = time.monotonic()
    pcb = Path(pcb)
    pads, id_to_name = ro._parse_board_pads(pcb)
    nets, (x0, y0, x1, y1) = ro._net_pads(pcb, route_nets)
    w, h = max(x1 - x0, 0.0), max(y1 - y0, 0.0)
    area = w * h
    spans = [(max(q[0] for q in pts) - min(q[0] for q in pts))
             + (max(q[1] for q in pts) - min(q[1] for q in pts)) for pts in nets.values()]
    f: dict = {
        "n_pads": len(pads), "n_nets": len(nets),
        "board_w_mm": round(w, 3), "board_h_mm": round(h, 3), "board_area_mm2": round(area, 2),
        "pad_density_per_cm2": round(len(pads) / (area / 100.0), 4) if area else None,
        "hpwl_mm": round(sum(spans), 3),
        "hpwl_per_net_mm": round(sum(spans) / len(spans), 4) if spans else 0.0,
        "max_net_span_mm": round(max(spans), 3) if spans else 0.0,
    }
    rudy = ro.score_placement_rudy(pcb, route_nets=route_nets)
    f.update(rudy_p95=rudy.get("score"), rudy_peak=rudy.get("peak"), rudy_mean=rudy.get("mean"))
    f["crossings"] = ro.score_placement_crossings(pcb, route_nets=route_nets).get("score")
    f["escape_deficit"] = ro.score_placement_escape_deficit(pcb, route_nets=route_nets).get("score")
    occ = ro.score_placement_escape_occupancy(pcb, route_nets=route_nets)
    f.update(occ_worst=occ.get("worst_ref_occupancy"), occ_mean=occ.get("mean_occupancy"),
             occ_blocked_1mm=occ.get("blocked_1mm"))
    f.update(_pad_gap_stats(pads, id_to_name))
    f["vias"], f["track_mm"] = _count_copper(pcb)     # pre-stamped copper, if any
    f["_secs"] = round(time.monotonic() - t0, 3)
    return f


def board_sha(pcb: Path | str) -> str:
    return hashlib.sha256(Path(pcb).read_bytes()).hexdigest()[:16]


def append_row(log: Path | str, *, board: str, pcb: Path | str, outcome: dict,
               engine: str, engine_version: str | None = None, slate: str | None = None,
               features: dict | None = None, **extra) -> dict:
    """Append one labelled placement to ``log`` (JSONL) and return the row.

    ``outcome`` is the routed verdict, at least ``unconnected``, and ideally
    ``drc_errors`` / ``net_new_floor`` / ``vias`` / ``track_mm``. ``slate`` names
    the set of candidates this placement was ranked against. Within-slate
    ranking is the question a selector asks (SR-1722), so a model is evaluated per
    slate. ``features`` defaults to :func:`placement_features` of ``pcb``."""
    row = {"board": board, "slate": slate, "sha": board_sha(pcb), "pcb": str(pcb),
           "engine": engine, "engine_version": engine_version,
           "features": features if features is not None else placement_features(pcb),
           "outcome": outcome, **extra}
    log = Path(log)
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a") as fh:
        fh.write(json.dumps(row, default=str) + "\n")
    return row
