"""Build the footprint of an extraction and compare its copper with the ground truth (#576).

The scorer compares numbers the model returned. What a board gets is what the
generator made of them, so the bench builds that file, reads it back and compares
pad by pad. A footprint may sit on the board at any quarter turn and with any
origin, so the best of the four turns counts; a mirror image never does.
"""
from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from silkroute.parts.corpus.score import (
    DRILL_TOL_MM,
    EP_DIM_TOL_MM,
    EP_POSITION_TOL_MM,
    PAD_DIM_TOL_MM,
    PAD_POSITION_TOL_MM,
    pair_pads,
)
from silkroute.parts.extraction.models import FootprintExtraction
from silkroute.parts.footprints.parse import Footprint, parse_kicad_mod

_EPS = 1e-6


@dataclass
class BuiltCheck:
    """``matches`` is None when there was nothing to compare with."""
    built: bool
    error: str | None = None
    matches: bool | None = None
    rotation_deg: int | None = None
    problems: list[str] = field(default_factory=list)


def _turn(x: float, y: float, quarter: int) -> tuple[float, float]:
    for _ in range(quarter % 4):
        x, y = y, -x
    return x, y


def built_pads(footprint: Footprint) -> list[dict]:
    """Numbered copper pads as ``{number, position_mm, size_mm, drill_mm}``.
    Paste-only apertures and unplated holes carry no net and are left out."""
    out = []
    for p in footprint.pads:
        copper = any(layer.endswith(".Cu") for layer in p.layers)
        if not p.number or p.pad_type == "np_thru_hole" or not copper:
            continue
        w, h = p.size_mm
        if round(p.rotation_deg / 90) % 2:
            w, h = h, w
        out.append({"number": p.number, "position_mm": list(p.position_mm),
                    "size_mm": [w, h], "drill_mm": p.drill_mm})
    return out


def _with_exposed_pad(groundtruth: dict, built: list[dict]) -> tuple[list[dict], list[dict]]:
    """Ground-truth and built pads with the exposed pad as one more numbered pad.

    Its number is the generator's own; the thermal vias in it share that number."""
    want = list(groundtruth.get("pads") or [])
    numbers = {str(p.get("number")) for p in want}
    leads = [p for p in built if p["number"] in numbers]
    rest = [p for p in built if p["number"] not in numbers]
    if not rest:
        ep_number = "exposed pad"
    else:
        largest = max(rest, key=lambda p: p["size_mm"][0] * p["size_mm"][1])
        ep_number = largest["number"]
        rest = [largest, *(p for p in rest if p["number"] != ep_number)]
    if ep := groundtruth.get("exposed_pad"):
        want.append({**ep, "number": ep_number, "exposed": True})
    return want, leads + rest


def _at_turn(want: list[dict], built: list[dict], quarter: int) -> list[str]:
    turned = []
    for p in built:
        w, h = p["size_mm"]
        turned.append({**p, "position_mm": list(_turn(*p["position_mm"], quarter)),
                       "size_mm": [h, w] if quarter % 2 else [w, h]})
    pairs, extra = pair_pads(want, turned)
    matched = [(g, b) for g, b in pairs if b is not None]
    problems = [f"pad {g['number']} is missing" for g, b in pairs if b is None]
    problems += [f"pad {p['number']} is not in the ground truth" for p in extra]
    if not matched:
        return problems
    shift = [sum(g["position_mm"][i] - b["position_mm"][i] for g, b in matched) / len(matched)
             for i in (0, 1)]
    for g, b in matched:
        position_tol = EP_POSITION_TOL_MM if g.get("exposed") else PAD_POSITION_TOL_MM
        size_tol = EP_DIM_TOL_MM if g.get("exposed") else PAD_DIM_TOL_MM
        off = max(abs(g["position_mm"][i] - b["position_mm"][i] - shift[i]) for i in (0, 1))
        if off > position_tol + _EPS:
            problems.append(f"pad {g['number']} is {off:.3f} mm out of place")
        size = max(abs(g["size_mm"][i] - b["size_mm"][i]) for i in (0, 1))
        if size > size_tol + _EPS:
            problems.append(f"pad {g['number']} is {b['size_mm'][0]:g} x {b['size_mm'][1]:g} mm, "
                            f"not {g['size_mm'][0]:g} x {g['size_mm'][1]:g}")
        want_drill, drill = g.get("drill_mm"), b.get("drill_mm")
        if (want_drill is None) != (drill is None):
            problems.append(f"pad {g['number']}: "
                            + ("no hole" if drill is None else "an unexpected hole"))
        elif drill is not None and abs(want_drill - drill) > DRILL_TOL_MM + _EPS:
            problems.append(f"pad {g['number']}: drill {drill:g} mm, not {want_drill:g}")
    return problems


def compare_footprint(footprint: Footprint, groundtruth: dict[str, Any]
                      ) -> tuple[bool | None, int | None, list[str]]:
    """``(matches, rotation, problems at that rotation)``; matches is None when the
    ground truth lists no pads (a ball grid is scored from its own fields)."""
    if not groundtruth.get("pads"):
        return None, None, []
    want, built = _with_exposed_pad(groundtruth, built_pads(footprint))
    tried = [(len(p), q, p) for q in range(4) for p in [_at_turn(want, built, q)]]
    count, quarter, problems = min(tried, key=lambda t: t[:2])
    return count == 0, quarter * 90, problems


def check_built_footprint(extraction: FootprintExtraction,
                          groundtruth: dict[str, Any]) -> BuiltCheck:
    """Build ``extraction`` in a scratch folder and compare it. Never raises for a
    footprint that cannot be built: that is the finding."""
    from silkroute.parts.extraction.generate import build_footprint_from_extraction
    with tempfile.TemporaryDirectory(prefix="silkroute-bench-") as folder:
        try:
            result = build_footprint_from_extraction(extraction, Path(folder) / "part.kicad_mod")
            if not result.ok or result.path is None:
                return BuiltCheck(built=False, error=result.error or "no file was written")
            footprint = parse_kicad_mod(result.path)
        except Exception as e:      # any failure to build is a failed part, not a failed bench
            return BuiltCheck(built=False, error=f"{type(e).__name__}: {e}")
    matches, rotation, problems = compare_footprint(footprint, groundtruth)
    return BuiltCheck(built=True, matches=matches, rotation_deg=rotation, problems=problems)


__all__ = ["BuiltCheck", "built_pads", "check_built_footprint", "compare_footprint"]
