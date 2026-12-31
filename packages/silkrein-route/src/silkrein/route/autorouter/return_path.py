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

from silkrein.core.analysis.net_lookup import roll_up

DEFAULT_STITCH_RADIUS_MM = 5.08  # 200 mil, TI SPRAAR7J p. 8


def _grade_plane(pcb_path, wanted: set[str], refs: set[str], plane_grader) -> dict:
    """Call the injected grader, keeping ``no_crossings`` null when it cannot run."""
    if plane_grader is None:
        return {"crossings": [], "no_crossings": None,
                "not_checked": [{"why": "no plane crossing grader supplied"}],
                "warnings": []}
    try:
        graded = plane_grader(
            pcb_path, signal_nets=sorted(wanted),
            reference_nets=tuple(sorted(refs)) if refs else ("GND",))
        crossings = [
            {"net": c.get("net"), "at": c.get("at"), "layer": c.get("layer"),
             "kind": c.get("kind"), "severity": c.get("severity"),
             "detour_mm": c.get("detour_mm")}
            for c in (graded.get("crossings") or [])]
        return {
            "crossings": crossings,
            "no_crossings": graded.get("no_crossings"),
            "not_checked": graded.get("not_checked") or [],
            "warnings": graded.get("warnings") or [],
        }
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return {"crossings": [], "no_crossings": None,
                "not_checked": [{"why": f"plane crossing grader failed: {exc}"}],
                "warnings": []}


def check_return_path(
    pcb_path: str | Path,
    nets,
    *,
    reference_nets: tuple[str, ...] = ("GND", "/GND"),
    stitch_via_radius_mm: float = DEFAULT_STITCH_RADIUS_MM,
    check_plane_crossings: bool = True,
    plane_grader=None,
) -> dict:
    """Grade return vias and plane crossings for the guided ``nets``.

    ``pass`` means both the vias and (unless ``check_plane_crossings=False``)
    the plane across which they were checked were fully judged — the three-valued
    roll-up of #636 (:func:`silkrein.core.analysis.net_lookup.roll_up`).
    """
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
        nearest = (min((math.dist(via.at, r.at) for r in ref_vias), default=None)
                   if refs else None)
        ok = None if not refs else (
            nearest is not None and nearest <= stitch_via_radius_mm + 1e-6)
        row = {
            "net": net_names[via.net_id],
            "at_mm": [round(float(v), 3) for v in via.at],
            "nearest_reference_via_mm": (round(nearest, 3) if nearest is not None else None),
            "ok": ok,
        }
        rows.append(row)
        if ok is False:
            findings.append({**row, "why": (
                f"no {reference_nets[0]} via within {stitch_via_radius_mm} mm "
                "(TI SPRAAR7J 200 mil)")})

    plane = None
    plane_verdict: bool | None = None
    if check_plane_crossings and wanted:
        plane = _grade_plane(pcb_path, wanted, refs, plane_grader)
        plane_verdict = (
            False if plane["crossings"] or plane["no_crossings"] is False else
            True if plane["no_crossings"] is True and not plane["not_checked"] else None)
        if plane["not_checked"]:
            not_checked += [{"why": f"plane crossings: {n.get('why', 'not checked')}"}
                            for n in plane["not_checked"]]
        elif plane_verdict is None:
            not_checked.append({"why": "plane crossings were not fully checked"
                                " (no_crossings is null)"})

    verdicts: list[bool | None] = []
    if refs and signal_vias:
        verdicts.append(all(row["ok"] for row in rows))
    else:
        verdicts.append(None)
        if refs:
            not_checked.append({"why": "no transition vias of the guided nets on the routed board"})
    if check_plane_crossings and wanted:
        verdicts.append(plane_verdict)
    verdict = roll_up(verdicts, complete=not unknown)
    status = "findings" if verdict is False else "pass" if verdict is True else "not_checked"
    checked = len(rows) if refs else 0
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
