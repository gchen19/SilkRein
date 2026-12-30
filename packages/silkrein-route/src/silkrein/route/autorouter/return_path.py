"""Return-path check for guided copper (geometry only, no field solve).

TI SPRAAR7J (rev. Feb 2023, p. 8) places GND stitching vias symmetrically within
200 mil (5.08 mm, centre-to-centre, closer is better) of a signal via that
changes reference; NXP AN2321 (pp. 20-26) ties return-path impedance to EMC and
warns that via concentrations and split apertures raise plane impedance. This
module grades the routed copper of guided nets:

* every transition via of a guided net needs a reference-net via within
  ``stitch_via_radius_mm`` (default 5.08 mm);
* reference-plane split crossings are reported by an injected ``plane_grader``
  (the server layer supplies the existing
  ``silkrein.analysis.analysis.pdn_reference_plane.find_reference_plane_crossings``;
  this package may not import ``silkrein.analysis``).

A nearby return via is evidence, not proof, of a continuous return pour: this
is a geometric post-route check and does not solve fields or validate EMC.
"""
from __future__ import annotations

import math
from pathlib import Path

DEFAULT_STITCH_RADIUS_MM = 5.08  # 200 mil, TI SPRAAR7J p. 8


def check_return_path(
    pcb_path: str | Path,
    nets,
    *,
    reference_nets: tuple[str, ...] = ("GND", "/GND"),
    stitch_via_radius_mm: float = DEFAULT_STITCH_RADIUS_MM,
    check_plane_crossings: bool = True,
    plane_grader=None,
) -> dict:
    """Grade return vias and plane crossings for the guided ``nets``."""
    from silkrein.core.analysis.net_lookup import resolve_net
    from silkrein.core.analysis.pdn_parse import _parse_pcb

    if stitch_via_radius_mm <= 0:
        msg = "stitch_via_radius_mm must be positive"
        raise ValueError(msg)
    pcb = _parse_pcb(pcb_path)
    net_names = pcb["net_names"]
    board_nets = set(net_names.values())
    unknown = [n for n in nets if resolve_net(n, board_nets) is None]
    wanted = {resolve_net(n, board_nets) for n in nets} - {None}
    refs = {resolved for n in reference_nets
            if (resolved := resolve_net(n, board_nets)) is not None}
    signal_vias = [v for v in pcb["vias"] if net_names.get(v.net_id) in wanted]
    ref_vias = [v for v in pcb["vias"] if net_names.get(v.net_id) in refs]

    rows: list[dict] = []
    findings: list[dict] = []
    not_checked: list[dict] = []
    if unknown:
        not_checked.append({"why": f"guided nets not on the board: {sorted(unknown)}"})
    if not refs:
        not_checked.append({"why": f"no reference net ({list(reference_nets)}) on the board"})

    for via in signal_vias:
        nearest = min((math.dist(via.at, r.at) for r in ref_vias), default=None)
        ok = nearest is not None and nearest <= stitch_via_radius_mm + 1e-6
        row = {
            "net": net_names[via.net_id],
            "at_mm": [round(float(v), 3) for v in via.at],
            "nearest_reference_via_mm": (round(nearest, 3) if nearest is not None else None),
            "ok": ok,
        }
        rows.append(row)
        if not ok:
            findings.append({**row, "why": (
                f"no {reference_nets[0]} via within {stitch_via_radius_mm} mm "
                "(TI SPRAAR7J 200 mil)")})

    plane = None
    if check_plane_crossings and wanted:
        if plane_grader is None:
            plane = {"not_checked": [{"why": "no plane crossing grader supplied"}]}
        else:
            try:
                graded = plane_grader(
                    pcb_path, signal_nets=sorted(wanted),
                    reference_nets=tuple(sorted(refs)) if refs else ("GND",))
                crossings = [
                    {"net": c.get("net"), "at": c.get("at"), "layer": c.get("layer"),
                     "kind": c.get("kind"), "severity": c.get("severity"),
                     "detour_mm": c.get("detour_mm")}
                    for c in (graded.get("crossings") or [])]
                plane = {
                    "crossings": crossings,
                    "no_crossings": graded.get("no_crossings"),
                    "not_checked": graded.get("not_checked") or [],
                    "warnings": graded.get("warnings") or [],
                }
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                plane = {"not_checked": [{"why": f"plane crossing grader failed: {exc}"}]}

    checked = len(signal_vias)
    status = ("not_checked" if checked == 0 and not_checked else
              "findings" if findings or (plane and plane.get("crossings"))
              else "pass" if checked else "not_checked")
    if checked == 0 and not not_checked:
        not_checked.append({"why": "no transition vias of the guided nets on the routed board"})
    return {
        "status": status,
        "checked": checked,
        "radius_mm": stitch_via_radius_mm,
        "reference_nets": sorted(refs) or list(reference_nets),
        "vias": rows,
        "findings": findings,
        "not_checked": not_checked,
        "plane_crossings": plane,
        "basis": ("TI SPRAAR7J p.8 (GND stitching via within 200 mil = 5.08 mm of "
                  "a signal transition via); NXP AN2321 return-path impedance; "
                  "geometry only, no field solve"),
    }
