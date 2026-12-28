"""Warn when the plot-time refill moves copper a fresh antenna verdict graded (#84, SR-3402).

``export_fab_package`` refills zones at plot time (SR-2309) and measures what that
changed (:func:`silkrein.core.zone_refill.refill_delta`). The antenna gate's verdict
sidecar, ``<stem>.antenna_verdict.json``, is keyed on the SHA-256 of the board file —
the UNREFILLED board — and the gate exports the stored ``filled_polygon`` copper. So
when the refill moves copper near an antenna, the verdict still reads as fresh while
the gerbers ship copper the solve never saw. SR-3396 removed the known instance (the
IFA writer's counterpoise ran to the board edge and the refill pulled it back 0.5 mm);
any hand-edited or third-party board with a stale stored fill near an antenna is the
same class.

This module reads the sidecar BY SCHEMA: ``silkrein-fab`` may not import
``silkrein-em`` (``.github/layer_ratchet.py``). The keys it relies on are the ones
``antenna_gate.write_verdict_sidecar`` writes: ``antennas.<ref>.pcb_sha256``,
``passed`` (``None`` for a rules-only record), ``f0_hz``, ``bands[].f0_hz``,
``subject.radiator_bbox``, ``port.at`` and ``recipe.region_mm`` when a solve was
cropped.

The solve REGION of one antenna is the box around its radiator, every rule area
(keepout) that touches the radiator, and its feed port, grown by the reactive
near-field radius λ0/2π at the verdict's f0 (the lowest of its bands)
— the ground copper within that reach is
the counterpoise whose edge is part of the resonant structure. The gate's exporter
draws every copper layer of the board, so every copper layer counts as one the model
used. A layer whose stored plot has no pours is skipped, as
:func:`~silkrein.core.zone_refill.refill_warning` skips it: there the gate drew the
zone outline, not the stored copper, and the refill materialises the pour.

Never a refusal: the result is warnings plus a record in ``zone_refill.antennas``.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from silkrein.core.authoring.antenna_corners import required_by_project
from silkrein.core.fab_artifact import sha256_file
from silkrein.core.zone_refill import AREA_TOL_MM2, AREA_TOL_REL

#: ``silkrein.em.openems.antenna_gate.VERDICT_SUFFIX``, restated (fab may not import em).
VERDICT_SUFFIX = ".antenna_verdict.json"
#: Growth around the radiator when a verdict records no f0 (never seen in practice).
FALLBACK_MARGIN_MM = 10.0
#: A rule area within this of the radiator's box belongs to the antenna.
KEEPOUT_TOUCH_MM = 1.0
_C_MM_PER_S = 299_792_458e3
_COPPER = ["F.Cu", "B.Cu", *(f"In{i}.Cu" for i in range(1, 31))]


def verdict_path_for(pcb: Path | str) -> Path:
    p = Path(pcb)
    return p.with_name(p.stem + VERDICT_SUFFIX)


def kicad_layer(gerber_layer: str) -> str:
    """``"L1,Top"`` → ``F.Cu``, ``"L4,Bot"`` → ``B.Cu``, ``"L2,Inr"`` → ``In1.Cu``."""
    num, _, side = gerber_layer.partition(",")
    if side == "Top":
        return "F.Cu"
    if side == "Bot":
        return "B.Cu"
    try:
        return f"In{int(num.lstrip('L')) - 1}.Cu"
    except ValueError:
        return gerber_layer


def _merge(a: list, b: list) -> list:
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]


def _touches(a: list, b: list, tol: float) -> bool:
    return not (a[2] + tol < b[0] or b[2] + tol < a[0]
                or a[3] + tol < b[1] or b[3] + tol < a[1])


def _keepout_boxes(pcb: Path) -> list[tuple[str, list]]:
    from silkrein.core import sexpr
    from silkrein.core.analysis.pdn_parse import _parse_keepouts

    out = []
    for ko in _parse_keepouts(sexpr.load(pcb), _COPPER):
        xs = [p[0] for p in ko.outline]
        ys = [p[1] for p in ko.outline]
        out.append((ko.name or "rule area", [min(xs), min(ys), max(xs), max(ys)]))
    return out


def _region_of(v: dict, keepouts: list[tuple[str, list]]) -> dict:
    box = [float(c) for c in v["subject"]["radiator_bbox"]]
    parts = ["radiator"]
    for name, kb in keepouts:
        if _touches(box, kb, KEEPOUT_TOUCH_MM):
            box = _merge(box, kb)
            parts.append(f"keepout {name!r}")
    at = (v.get("port") or {}).get("at")
    if isinstance(at, list | tuple) and len(at) == 2:
        box = _merge(box, [float(at[0]), float(at[1])] * 2)
        parts.append("feed port")
    f0 = min((b["f0_hz"] for b in v.get("bands") or []), default=v.get("f0_hz"))
    margin = (_C_MM_PER_S / float(f0) / (2 * math.pi)) if f0 else FALLBACK_MARGIN_MM
    region = [box[0] - margin, box[1] - margin, box[2] + margin, box[3] + margin]
    crop = (v.get("recipe") or {}).get("region_mm")
    if isinstance(crop, list | tuple) and len(crop) == 4:
        region = [max(region[0], crop[0]), max(region[1], crop[1]),
                  min(region[2], crop[2]), min(region[3], crop[3])]
        parts.append("cropped to recipe.region_mm")
    return {"bbox_mm": [round(c, 3) for c in region], "margin_mm": round(margin, 3),
            "from": parts, "passed": v.get("passed")}


def _held(region: dict, v: dict, required: bool) -> dict:
    """#968: where the project requires the tolerance corners, a PASS that did not hold at
    all of them is REFUSED, as the antenna check of the same package says."""
    held = (v.get("corners") or {}).get("passed") is True
    return {**region, "passed": False} if required and not held else region


def antenna_regions(pcb: Path | str) -> dict[str, Any]:
    """The solve region of every FRESH solved verdict recorded beside ``pcb``.

    ``regions`` is ``{ref: {bbox_mm, margin_mm, from, passed}}``; ``skipped`` lists
    each recorded antenna left out and why (``stale`` = the sidecar's SHA-256 is not
    this board's — ``check_antenna_verdicts`` reports that one; ``rules only``;
    ``no radiator``). ``sidecar`` is ``None`` when there is none."""
    pcb = Path(pcb)
    path = verdict_path_for(pcb)
    rec: dict[str, Any] = {"sidecar": None, "regions": {}, "skipped": []}
    if not path.is_file():
        return rec
    rec["sidecar"] = path.name
    try:
        antennas = json.loads(path.read_text()).get("antennas")
    except (OSError, ValueError, AttributeError) as exc:
        rec["skipped"].append({"ref": None, "reason": f"unreadable sidecar: {exc}"})
        return rec
    if not isinstance(antennas, dict):
        return rec
    sha = sha256_file(pcb) if pcb.is_file() else None
    keepouts: list[tuple[str, list]] | None = None
    required = required_by_project(pcb)
    for ref, v in sorted(antennas.items()):
        if not isinstance(v, dict):
            continue
        if v.get("pcb_sha256") != sha:
            rec["skipped"].append({"ref": ref, "reason": "stale: SHA-256 is not this board's"})
        elif v.get("passed") is None:
            rec["skipped"].append({"ref": ref, "reason": "rules only: no solve recorded"})
        elif not (v.get("subject") or {}).get("radiator_bbox"):
            rec["skipped"].append({"ref": ref, "reason": "no radiator_bbox recorded"})
        else:
            if keepouts is None:
                keepouts = _keepout_boxes(pcb)
            rec["regions"][ref] = _held(_region_of(v, keepouts), v, required)
    return rec


def antenna_refill_findings(delta: dict | None, regions: dict[str, dict]) -> list[dict]:
    """One row per (antenna, layer) whose refill moved copper inside the region."""
    if not delta or not delta.get("checked") or not regions:
        return []
    rows = []
    for name in delta.get("changed_layers") or []:
        lay = (delta.get("layers") or {}).get(name) or {}
        if (lay.get("stored") or {}).get("regions", 0) == 0:
            continue
        for ref, moved in sorted((lay.get("regions") or {}).items()):
            if ref not in regions:
                continue
            tol = max(AREA_TOL_MM2, AREA_TOL_REL * moved["stored_mm2"])
            if moved["moved_mm2"] <= tol:
                continue
            rows.append({"antenna": ref, "layer": kicad_layer(name), "gerber_layer": name,
                         "moved_mm2": moved["moved_mm2"], "added_mm2": moved["added_mm2"],
                         "removed_mm2": moved["removed_mm2"],
                         "region_mm": regions[ref]["bbox_mm"],
                         "verdict_passed": regions[ref]["passed"]})
    return rows


def antenna_refill_warning(row: dict, board: str) -> str:
    verdict = "PASS" if row["verdict_passed"] else "REFUSED"
    return (f"{board}: antenna {row['antenna']}: the plot-time zone refill moved "
            f"{row['moved_mm2']:.2f} mm² of {row['layer']} copper inside its solve region "
            f"{row['region_mm']} (+{row['added_mm2']:.2f} / -{row['removed_mm2']:.2f} mm²). "
            f"Its openEMS verdict ({verdict}) still matches the board's SHA-256 but graded "
            "the STORED, unrefilled copper, so the gerbers ship an antenna the gate never "
            "measured. Refill the board and re-run openems_antenna_gate, or re-export with "
            "refill_zones=False to ship the copper that was graded.")


__all__ = ["VERDICT_SUFFIX", "antenna_refill_findings", "antenna_refill_warning",
           "antenna_regions", "kicad_layer", "verdict_path_for"]
