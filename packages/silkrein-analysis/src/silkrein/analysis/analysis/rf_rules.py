"""Issue SR-95 — structure-relative RF layout-rule checks.

Grades copper that *exists* against the RF layout rules the SR-91 openEMS
field validations measured — a **check surface**, not a generator or an
auto-fixer, and deliberately NOT enrolled in default DRC/DFM output
(that is a separate enrollment decision, per the ``calibrated=True``
opt-in pattern).

Three rules, each threshold citing the study that validated it:

* **A1 ``controlled_impedance_feed``** — the structure's feed traces sit
  near their target Z0 on the parsed stackup (the :mod:`.line_models` forward model,
  :func:`~.impedance.solve_width_for_z0` inverse). The closed form is
  the one the Phase 7c openEMS microstrip oracle graded.
* **A2 ``reference_plane_continuity``** — a continuous reference pour on
  an adjacent copper layer under every routed segment. The return-path
  study measured a reference-plane slot at **14.5 dB excess |S21| loss at
  10 GHz** (monotonic from 0.0 dB at 1 GHz); a bridge + stitch vias
  recovered 12.1 dB of it (``design/openems_return_path_2026-07-13.md``).
  Re-measured 2026-07-31 under SR-727 — the original 24 dB came from a
  divergent MUR solve; direction and order of magnitude survived, the
  magnitude did not.
* **A3 ``stitching_fence``** — a perimeter reference-via ring at pitch
  ≤ λ_g/10 at ``f_max_hz`` behaves as an electric wall (the via-fence
  verdict: the open-edge ``m·n = 0`` cavity-mode ladder is deleted —
  ``design/openems_via_fence_2026-07-13.md``, SR-269). Checked point-wise:
  every sampled point of the region perimeter must have a reference via
  within **λ_g/20** (the nearest-via equivalent of a local pitch ≤
  λ_g/10), and every signal-net layer transition must have a reference
  stitch via within **λ_g/10**.

λ_g is the wavelength in the dielectric — ``λ_g = c₀ / (f·√εr)``, the
via-fence study's convention — using the **largest** dielectric εr in the
stackup: conservative (shortest λ, densest required fence).

All results are findings-shaped: per-rule status + full per-item rows,
plus a flat ``findings`` list and counts (``debug_output_early_phase``).
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

from silkrein.analysis.analysis.antenna_rules import (
    ANTENNA_CITATIONS,
    ANTENNA_RULES,
    DEFAULT_SUBSTRATE_TOL_PCT,
    antenna_keepout_report,
)
from silkrein.analysis.analysis.impedance import (
    _net_geometry,
    _resolve_geometry,
    _section_reading,
    layer_geometry,
    line_reading,
    reading_fields,
    solve_width_for_z0,
)
from silkrein.analysis.analysis.line_sections import (
    GRADING_FLOOR,
    grade_line,
    reference_of,
)
from silkrein.analysis.analysis.pdn import _parse_pcb, analyze_reference_plane_continuity
from silkrein.analysis.analysis.pdn_inputs import check_perimeter_step, check_sample_step
from silkrein.analysis.analysis.plane_cover import PourCopper
from silkrein.core.analysis.board_stackup import (
    STACKUP_SOURCE_BOARD,
    STACKUP_SOURCE_NONE,
    resolve_board_stackup,
)
from silkrein.core.analysis.mask_material import mask_warning_keys, mask_warning_messages
from silkrein.core.analysis.net_lookup import by_board_net, net_not_found, resolve_net
from silkrein.core.inputs import number

_C0_MM_PER_S = 299792458.0e3

CITATIONS = {
    "controlled_impedance_feed":
        "quasi-static line model, FDTD-oracle-graded (Phase 7c microstrip "
        "oracle); inverse target width via solve_width_for_z0",
    "reference_plane_continuity":
        "return-path slot study: 14.5 dB excess |S21| at 10 GHz over a "
        "reference-plane slot, bridge + stitch vias recover 12.1 dB "
        "(design/openems_return_path_2026-07-13.md, re-measured since)",
    "stitching_fence":
        "via-fence study: perimeter GND ring at pitch <= lambda_g/10 acts "
        "as an electric wall, deleting the m*n=0 open-edge mode ladder "
        "(design/openems_via_fence_2026-07-13.md)",
}

# Issue SR-583 slice C. Enrolled here so one call grades a whole RF structure,
# but kept in their own module because they invert this module's premise: A2
# demands a continuous reference plane, and these demand its ABSENCE. They also
# key off a footprint reference rather than a net, because a library antenna's
# radiator is an fp_poly with no net at all (SR-651).
CITATIONS.update(ANTENNA_CITATIONS)

#: The default rule set: the three SR-95 structure rules. The antenna rules are
#: deliberately NOT in it — this module is an opt-in check surface (see the
#: module docstring), and a board with no antenna should not grow three
#: permanently-skipped rules in its report. They switch on when the caller
#: names an ``antenna_ref``, which is the only way to identify a radiator
#: anyway, or asks for them by name.
ALL_RULES = ("controlled_impedance_feed", "reference_plane_continuity",
             "stitching_fence")

#: Everything, for a caller that wants to ask explicitly.
RULES_WITH_ANTENNA = ALL_RULES + ANTENNA_RULES


def lambda_g_mm(f_hz: float, eps_r: float) -> float:
    """Guided wavelength in the dielectric (mm) — the via-fence convention."""
    return _C0_MM_PER_S / (f_hz * math.sqrt(eps_r))


def _region_of_nets(pcb: dict, sig_ids: set[int]) -> Optional[tuple]:
    """Snug bbox (x0, y0, x1, y1) over the nets' routed copper, or ``None``."""
    xs: list[float] = []
    ys: list[float] = []
    for t in pcb["tracks"]:
        if t.net_id in sig_ids:
            path = t.path()               # an arc's bulge is in the box too (#265)
            xs += [p[0] for p in path]
            ys += [p[1] for p in path]
    for v in pcb["vias"]:
        if v.net_id in sig_ids:
            xs.append(v.at[0])
            ys.append(v.at[1])
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _perimeter_points(region: tuple, step_mm: float) -> list[tuple[float, float]]:
    """Sample the rectangular region boundary at ~``step_mm`` spacing."""
    x0, y0, x1, y1 = region
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    pts: list[tuple[float, float]] = []
    for (ax, ay), (bx, by) in zip(corners, corners[1:]):
        length = math.hypot(bx - ax, by - ay)
        n = max(1, math.ceil(length / max(step_mm, 1e-6)))
        for k in range(n):        # endpoint omitted — the next edge supplies it
            f = k / n
            pts.append((ax + (bx - ax) * f, ay + (by - ay) * f))
    return pts


def _nearest_mm(px: float, py: float, vias) -> Optional[float]:
    best = None
    for v in vias:
        d = math.hypot(v.at[0] - px, v.at[1] - py)
        if best is None or d < best:
            best = d
    return best


def _rule_status(rows: list[dict]) -> str:
    """A per-net rule's status: ``skipped`` when no net was graded, and
    ``unverified`` when none failed but one of them was not graded (#636)."""
    got = {r["status"] for r in rows}
    if not got - {"skipped"}:
        return "skipped"
    if "fail" in got:
        return "fail"
    return "unverified" if "skipped" in got else "pass"


def _rule_impedance(pcb, stackup, nets, targets, default_target_ohm,
                    tolerance_pct, overrides, warnings) -> dict:
    """A1 — per-feed-net Z0 vs target on the parsed stackup."""
    rows: list[dict] = []
    warnings.extend(mask_warning_messages(stackup))      # SR-3151
    name_to_id = {name: nid for nid, name in pcb["net_names"].items()}
    pours = PourCopper(pcb, lambda z: z.net_id)     # one on no net carries no return
    for net in nets:
        geom = _net_geometry(pcb["tracks"], name_to_id[net])
        if geom is None:
            warnings.append(f"controlled_impedance_feed: net {net!r} is unrouted")
            rows.append({"net": net, "status": "skipped", "note": "unrouted"})
            continue
        geo = _resolve_geometry(stackup, geom["dominant_layer"], **overrides)
        if geo is None:
            warnings.append(
                f"controlled_impedance_feed: net {net!r}: cannot resolve "
                f"stackup geometry for layer {geom['dominant_layer']!r} — "
                "pass dielectric_height_mm + dielectric_eps_r")
            rows.append({"net": net, "status": "skipped",
                         "note": "stackup geometry unresolved"})
            continue
        width = geom["dominant_width_mm"]
        try:
            reading = line_reading(geo, width)
            z0, line = reading["z0_ohm"], reading["line_ohm"]
        except ValueError as exc:      # OutsideModelRange (SR-3037): no figure
            warnings.append(f"controlled_impedance_feed: net {net!r} not graded: {exc}")
            rows.append({"net": net, "status": "skipped",
                         "note": f"{width:g} mm {geo['kind']}: {exc}"})
            continue
        target = targets.get(net, default_target_ohm)
        # SR-3120: graded on the line's impedance (masked where declared).
        dev_pct = (line - target) / target * 100.0
        # #861: the whole net, as analyze_impedance grades it.
        mine = [t for t in pcb["tracks"] if t.net_id == name_to_id[net]]
        ref = reference_of(pcb, pours, stackup, mine, name_to_id[net])
        grade = grade_line(
            mine, (geom["dominant_layer"], width), abs(dev_pct) <= tolerance_pct,
            lambda layer, w, target=target: _section_reading(
                _resolve_geometry(stackup, layer, **overrides), w, None, False,
                target, tolerance_pct), ref)
        status = {True: "pass", False: "fail", None: "skipped"}[grade.within]
        note = grade.reason if status == "fail" else grade.reason or ref.notes()
        if note and status != "fail":
            warnings.append(f"controlled_impedance_feed: net {net!r}"
                            f"{' not graded' if status == 'skipped' else ''}: {note}")
        rows.append({
            "net": net,
            "status": status,
            **({"note": note} if note else {}),
            **({"sections": grade.sections} if grade.sections else {}),
            **ref.keys(),
            "kind": geo["kind"],
            "stackup_source": (
                STACKUP_SOURCE_BOARD
                if layer_geometry(stackup, geom["dominant_layer"]) else "argument"),
            "layer": geom["dominant_layer"],
            "width_mm": width,
            "target_width_mm": round(
                solve_width_for_z0(target, geo["height_mm"],
                                   geo["copper_thickness_mm"], geo["eps_r"],
                                   kind=geo["kind"], geometry=geo), 3),
            "z0_ohm": round(z0, 2),
            **reading_fields(reading),
            "target_ohm": target,
            "deviation_pct": round(dev_pct, 1),
            "length_mm": round(geom["total_length_mm"], 3),
        })
    return {"status": _rule_status(rows),
            "cite": CITATIONS["controlled_impedance_feed"],
            "tolerance_pct": tolerance_pct, "grading_floor": GRADING_FLOOR,
            **mask_warning_keys(stackup), "nets": rows}


def _rule_continuity(pcb_path, nets, reference_nets, sample_step_mm) -> dict:
    """A2 — adjacent-layer reference-pour coverage under each net's tracks."""
    res = analyze_reference_plane_continuity(
        pcb_path, nets, reference_nets=reference_nets,
        sample_step_mm=sample_step_mm)
    rows = []
    for r in res["nets"]:
        status = ("skipped" if r["coverage"] is None
                  else "pass" if r["continuous"] else "fail")
        rows.append({"status": status, **r})
    return {"status": _rule_status(rows),
            "cite": CITATIONS["reference_plane_continuity"],
            "reference_nets": list(res["reference_nets"]),
            "nets": rows, "warnings": res["warnings"]}


def _rule_fence(pcb, region, sig_ids, ref_ids, lam_mm, perimeter_step_mm,
                warnings) -> dict:
    """A3 — perimeter fence density + layer-transition stitching."""
    if lam_mm is None:
        warnings.append(
            "stitching_fence: no dielectric eps_r resolvable — pass "
            "dielectric_eps_r to size lambda_g")
        return {"status": "skipped",
                "cite": CITATIONS["stitching_fence"], "note": "no eps_r"}
    if region is None:
        warnings.append("stitching_fence: no region — pass region= or nets "
                        "with routed copper")
        return {"status": "skipped",
                "cite": CITATIONS["stitching_fence"], "note": "no region"}

    fence_thresh = lam_mm / 20.0    # nearest-via form of pitch <= lambda_g/10
    stitch_thresh = lam_mm / 10.0
    ref_vias = [v for v in pcb["vias"] if v.net_id in ref_ids]
    sig_vias = [v for v in pcb["vias"] if v.net_id in sig_ids]

    pts = _perimeter_points(region, perimeter_step_mm)
    fenced_flags: list[bool] = []
    worst: Optional[dict] = None
    for px, py in pts:
        d = _nearest_mm(px, py, ref_vias)
        ok = d is not None and d <= fence_thresh
        fenced_flags.append(ok)
        if d is not None and (worst is None or d > worst["nearest_ref_via_mm"]):
            worst = {"at": [round(px, 3), round(py, 3)],
                     "nearest_ref_via_mm": round(d, 3)}

    # Contiguous unfenced runs along the (cyclic) perimeter. Rotate the walk
    # to start on a fenced sample so a run never splits across the seam.
    gap_runs: list[dict] = []
    n = len(pts)
    if not any(fenced_flags):
        gap_runs.append({"start": list(pts[0]), "end": list(pts[-1]),
                         "points": n,
                         "length_mm": round(n * perimeter_step_mm, 3)})
    else:
        first = fenced_flags.index(True)
        run: Optional[dict] = None
        for k in range(n):
            i = (first + k) % n
            if fenced_flags[i]:
                if run is not None:
                    gap_runs.append(run)
                    run = None
            else:
                pt = [round(pts[i][0], 3), round(pts[i][1], 3)]
                if run is None:
                    run = {"start": pt, "end": pt, "points": 0, "length_mm": 0.0}
                run["end"] = pt
                run["points"] += 1
                run["length_mm"] = round(run["points"] * perimeter_step_mm, 3)
        if run is not None:
            gap_runs.append(run)

    coverage = sum(fenced_flags) / n if n else None
    transitions: list[dict] = []
    for v in sig_vias:
        d = _nearest_mm(v.at[0], v.at[1], ref_vias)
        transitions.append({
            "at": [round(v.at[0], 3), round(v.at[1], 3)],
            "nearest_ref_via_mm": round(d, 3) if d is not None else None,
            "stitched": bool(d is not None and d <= stitch_thresh),
        })

    fence_ok = coverage is not None and coverage >= 1.0
    stitch_ok = all(t["stitched"] for t in transitions)
    return {
        "status": "pass" if (fence_ok and stitch_ok) else "fail",
        "cite": CITATIONS["stitching_fence"],
        "lambda_g_mm": round(lam_mm, 3),
        "fence_threshold_mm": round(fence_thresh, 3),
        "stitch_threshold_mm": round(stitch_thresh, 3),
        "reference_via_count": len(ref_vias),
        "perimeter_sampled": n,
        "perimeter_coverage": round(coverage, 4) if coverage is not None else None,
        "worst_perimeter_point": worst,
        "gap_runs": gap_runs,
        "layer_transitions": transitions,
    }


def _substrate_provenance(stack, height_mm, eps_r) -> tuple[str, dict]:
    """``(eps_r_source, {"stackup_source"[, "stackup_note"]})`` (SR-2886).

    ``stackup_source`` follows ``analyze_impedance``: a declared stackup wins
    for Z0, explicit height + εr stand in for a missing one (``"argument"``),
    else ``"none"`` (A1 skips). ``eps_r_source`` is where λ_g's εr came from;
    there an explicit εr wins over the stackup.
    """
    eps_source = stack.source if eps_r is None else "argument"
    if (stack.source == STACKUP_SOURCE_NONE
            and height_mm is not None and eps_r is not None):
        return eps_source, {"stackup_source": "argument"}
    return eps_source, stack.provenance()


def check_rf_structure_layout(
    pcb_path: Path | str,
    *,
    f_max_hz: float,
    nets: Optional[list[str]] = None,
    region: Optional[tuple] = None,
    rules: tuple | None = None,
    targets: Optional[dict[str, float]] = None,
    default_target_ohm: float = 50.0,
    tolerance_pct: float = 10.0,
    reference_nets: tuple = ("GND",),
    perimeter_step_mm: float = 0.5,
    sample_step_mm: float = 0.5,
    dielectric_height_mm: Optional[float] = None,
    dielectric_eps_r: Optional[float] = None,
    copper_thickness_mm: Optional[float] = None,
    antenna_ref: str | None = None,
    substrate_tol_pct: float = DEFAULT_SUBSTRATE_TOL_PCT,
) -> dict:
    """Grade an existing RF structure's layout against the field-validated
    rules at ``f_max_hz`` (the highest frequency it must behave at).

    The structure is named by its signal ``nets`` (feed + structure copper)
    and/or an explicit ``region`` ``(x0, y0, x1, y1)`` in board mm; with only
    ``nets``, the region defaults to their routed copper's snug bbox. Rules
    that lack their inputs are ``skipped`` with a warning, never guessed:
    A1/A2 need ``nets``; A3 needs a region + a resolvable dielectric εr
    (largest in the stackup, or ``dielectric_eps_r``). A1 grades every (layer,
    width) of a net and needs a pour on the layer its model takes as the plane, as
    ``analyze_impedance`` does (#861): a net without one is ``skipped``. ``nets`` and ``targets``
    find a net with or without its leading ``/``. A rule that found nothing wrong
    but could not grade one of the ``nets``, or A1 one of the ``targets``, is
    ``unverified``, not ``pass``, and a warning says which (#636).

    ``rules`` selects a subset of :data:`ALL_RULES`. Boards without a
    ``(stackup)`` block: pass ``dielectric_height_mm`` + ``dielectric_eps_r``
    (+ optional ``copper_thickness_mm``), as in ``analyze_impedance``.

    ``stackup_source`` is ``"board"``, ``"argument"`` (height + εr given on a
    board without one) or ``"none"``; no default stack is ever substituted.

    Returns ``{ok, pcb, f_max_hz, stackup_source, lambda_g_mm, nets, region, rules: {name:
    {status, cite, …full rows…}}, findings, counts, warnings}`` where
    ``findings`` is the flat list of failures (rule, net/where, message) and
    every rule result carries its full per-item rows, not just counts.
    """
    number(f_max_hz, "f_max_hz", above=0, unit="Hz")
    check_sample_step(sample_step_mm)
    check_perimeter_step(perimeter_step_mm)
    if rules is None:
        # Antenna rules join the default set only when there is an antenna to
        # point them at, so an ordinary RF structure's report is unchanged.
        rules = ALL_RULES + (ANTENNA_RULES if antenna_ref else ())
    unknown = [r for r in rules if r not in RULES_WITH_ANTENNA]
    if unknown:
        raise ValueError(
            f"unknown rules {unknown}; valid: {list(RULES_WITH_ANTENNA)}")

    pcb = _parse_pcb(pcb_path)
    # SR-2886: declared layers only. A pass/fail on an assumed substrate would be
    # a guess, and the contract is "skipped, never guessed".
    board_stack = resolve_board_stackup(pcb_path, allow_assumed=False)
    stackup = list(board_stack.layers)
    name_to_id = {name: nid for nid, name in pcb["net_names"].items()}
    asked = list(nets or [])
    found = {n: resolve_net(n, name_to_id) for n in asked}
    nets = list(dict.fromkeys(n for n in found.values() if n is not None))
    lost = [net_not_found(n, name_to_id) for n, net in found.items() if net is None]
    targets, no_target = by_board_net("targets", targets, name_to_id)
    sig_ids = {name_to_id[n] for n in nets}
    ref_ids = {name_to_id[n] for n in reference_nets if n in name_to_id}
    warnings = lost + [n["why"] for n in no_target]
    no_nets = "none of the nets given is on the board" if asked else "no nets given"

    eps_candidates = [l.eps_r for l in stackup
                      if l.kind == "dielectric" and l.eps_r]
    if dielectric_eps_r is not None:
        eps_for_lambda: Optional[float] = dielectric_eps_r
    elif eps_candidates:
        eps_for_lambda = max(eps_candidates)
    else:
        eps_for_lambda = None
    eps_source, stack_prov = _substrate_provenance(
        board_stack, dielectric_height_mm, dielectric_eps_r)
    lam = lambda_g_mm(f_max_hz, eps_for_lambda) if eps_for_lambda else None

    if region is not None:
        x0, y0, x1, y1 = region
        region = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
    else:
        region = _region_of_nets(pcb, sig_ids)

    overrides = {"height_mm": dielectric_height_mm, "eps_r": dielectric_eps_r,
                 "thickness_mm": copper_thickness_mm}
    results: dict[str, dict] = {}
    if "controlled_impedance_feed" in rules:
        if nets:
            results["controlled_impedance_feed"] = _rule_impedance(
                pcb, stackup, nets, targets, default_target_ohm,
                tolerance_pct, overrides, warnings)
        else:
            results["controlled_impedance_feed"] = {
                "status": "skipped",
                "cite": CITATIONS["controlled_impedance_feed"],
                "note": no_nets}
    if "reference_plane_continuity" in rules:
        if nets:
            results["reference_plane_continuity"] = _rule_continuity(
                pcb_path, nets, reference_nets, sample_step_mm)
            warnings.extend(results["reference_plane_continuity"]["warnings"])
        else:
            results["reference_plane_continuity"] = {
                "status": "skipped",
                "cite": CITATIONS["reference_plane_continuity"],
                "note": no_nets}
    if "stitching_fence" in rules:
        results["stitching_fence"] = _rule_fence(
            pcb, region, sig_ids, ref_ids, lam, perimeter_step_mm, warnings)
    for name, res in results.items():          # a net or a target was not used
        if res["status"] == "pass" and (
                lost or (no_target and name == "controlled_impedance_feed")):
            res["status"] = "unverified"

    antenna_wanted = tuple(r for r in rules if r in ANTENNA_RULES)
    if antenna_wanted:
        if antenna_ref:
            sub = antenna_keepout_report(
                pcb_path, antenna_ref=antenna_ref, rules=antenna_wanted,
                reference_nets=reference_nets,
                substrate_tol_pct=substrate_tol_pct)
            results.update(sub["rules"])
            antenna_findings = sub["findings"]
            warnings.extend(sub["warnings"])
        else:
            for name in antenna_wanted:
                results[name] = {
                    "status": "skipped", "cite": CITATIONS[name],
                    "note": ("no antenna_ref given -- a radiator is an fp_poly "
                             "with no net, so it cannot be selected by net "
                             "name")}
            antenna_findings = []
    else:
        antenna_findings = []

    findings: list[dict] = []
    imp = results.get("controlled_impedance_feed")
    if imp:
        for r in imp["nets"] if "nets" in imp else []:
            if r["status"] == "fail":
                findings.append({
                    "rule": "controlled_impedance_feed", "net": r["net"],
                    "message": (
                        f"net {r['net']!r}: {r['note']}" if r.get("note") else
                        f"net {r['net']!r}: Z0 {r['z0_ohm']} ohm is "
                        f"{r['deviation_pct']:+.1f}% off the "
                        f"{r['target_ohm']} ohm target on {r['layer']} "
                        f"(width {r['width_mm']} mm; target width "
                        f"{r['target_width_mm']} mm)")})
    cont = results.get("reference_plane_continuity")
    if cont:
        for r in cont.get("nets", []):
            if r["status"] == "fail":
                findings.append({
                    "rule": "reference_plane_continuity", "net": r["net"],
                    "gap_runs": r["gap_runs"],
                    "message": (
                        f"net {r['net']!r}: reference-plane coverage "
                        f"{r['coverage']:.2%} — {len(r['gap_runs'])} gap "
                        f"run(s) where the return path must detour")})
    fence = results.get("stitching_fence")
    if fence and fence["status"] == "fail":
        if fence["perimeter_coverage"] is not None \
                and fence["perimeter_coverage"] < 1.0:
            findings.append({
                "rule": "stitching_fence",
                "gap_runs": fence["gap_runs"],
                "message": (
                    f"perimeter fence coverage "
                    f"{fence['perimeter_coverage']:.2%} at lambda_g/20 = "
                    f"{fence['fence_threshold_mm']} mm — "
                    f"{len(fence['gap_runs'])} gap run(s); "
                    f"{fence['reference_via_count']} reference via(s) found")})
        for t in fence.get("layer_transitions", []):
            if not t["stitched"]:
                findings.append({
                    "rule": "stitching_fence", "at": t["at"],
                    "message": (
                        f"layer transition at {t['at']} has no reference "
                        f"stitch via within lambda_g/10 = "
                        f"{fence['stitch_threshold_mm']} mm (nearest: "
                        f"{t['nearest_ref_via_mm']} mm)")})

    findings.extend(antenna_findings)
    statuses = [r["status"] for r in results.values()]
    return {
        "ok": True,
        "pcb": str(pcb_path),
        "antenna_ref": antenna_ref,
        "f_max_hz": f_max_hz,
        **stack_prov,
        "eps_r_for_lambda": eps_for_lambda,
        "eps_r_source": eps_source,
        "lambda_g_mm": round(lam, 3) if lam else None,
        "nets": asked,
        "region": [round(c, 3) for c in region] if region else None,
        "rules": results,
        "findings": findings,
        "counts": {
            "rules_pass": statuses.count("pass"),
            "rules_fail": statuses.count("fail"),
            "rules_skipped": statuses.count("skipped"),
            # SR-745: the antenna substrate rule. #636: a rule with nothing
            # failing but a net or target it was given and could not use.
            "rules_unverified": statuses.count("unverified"),
            "findings": len(findings),
        },
        "warnings": warnings,
    }
