"""The stackup half of ``validate_against_fab`` (SR-2553): does the board's
stackup match one the fab publishes, and does an explicit ``stackup`` have as
many copper layers as ``layers`` says.

Kept beside :mod:`board_spec_validate` rather than inside it so that module
stays about floors. Two entry points: :func:`check_stackup_against_fab` (folded
into ``validate_against_fab``) and :func:`validate_pcb_against_fab`, which
validates a ``.kicad_pcb`` on its own — a board file carries its stackup, so
it can be checked against a fab without the spec that built it.
"""
from __future__ import annotations

from pathlib import Path

from .board_spec_model import BoardSpec
from .board_spec_profiles import FabProfile
from .board_spec_rules import stackup_provenance
from .custom_stackup import asymmetry_warning
from .fab_capabilities import age_finding, fab_floor
from .fab_stackup_catalog import compare_with_catalog, get_stackup
from .fab_stackup_select import no_published_stackup_warning


def _delta_text(deltas: list[dict], limit: int = 6) -> str:
    parts = []
    for d in deltas[:limit]:
        unit = " mm" if d["field"] == "thickness_mm" else ""
        what = "height" if d["field"] == "thickness_mm" else d["field"]
        parts.append(f"{d['layer']} {what} {d['board']}{unit} vs "
                     f"{d['catalog']}{unit}")
    more = len(deltas) - limit
    return "; ".join(parts) + (f"; +{more} more" if more > 0 else "")


def _mismatch_warning(profile: FabProfile, cmp: dict, what: str) -> dict:
    """One advisory item for a stackup that is not an offered one."""
    if cmp["entry"] is None:
        msg = (f"{what} does not match any stackup {profile.key} publishes: "
               f"{cmp.get('reason', 'no entry is close')} "
               f"(offered: {cmp['offered']})")
    elif cmp["status"] == "nearest":
        msg = (f"{what} is not a stackup {profile.key} publishes; nearest is "
               f"{cmp['entry']}: {_delta_text(cmp['deltas'])}. Impedance "
               f"computed from this board is for a laminate the fab does not "
               f"list")
    else:
        msg = (f"{what} matches no stackup {profile.key} publishes (closest, "
               f"{cmp['entry']}, is {cmp['distance'] * 100:.0f} % off in "
               f"dielectric height): {_delta_text(cmp['deltas'])}")
    return {"rule": "stackup", "severity": "warning", "message": msg,
            "requested": None, "minimum": None,
            "nearest": cmp["entry"]}


def _board_file_check(profile: FabProfile, pcb: Path | str,
                      layers: int | None) -> tuple[dict, list[dict]]:
    """Compare the stackup WRITTEN in ``pcb`` with the profile's catalog."""
    from ..analysis.mask_material import mask_warnings
    from ..analysis.tline import parse_stackup  # lazy: sexpr parse

    stack = parse_stackup(pcb)
    n = sum(1 for lay in stack if lay.kind == "copper")
    warnings: list[dict] = []
    if not stack:
        report = {"status": "no_stackup", "copper_layers": 0, "deltas": [],
                  "entry": None}
        warnings.append({
            "rule": "stackup", "severity": "warning", "requested": None,
            "minimum": None,
            "message": (f"{Path(pcb).name} declares no (stackup): there is "
                        f"nothing to compare with {profile.key}, and every "
                        f"analysis of this board will assume a substrate")})
        return report, warnings
    offered = [get_stackup(name)
               for name in profile.offered_stackups.get(n, ())]
    if not profile.offered_stackups:
        w = no_published_stackup_warning(profile, n, Path(pcb).name)
        warnings.extend([w] if w else [])
        return {"status": "no_catalog", "copper_layers": n, "deltas": [],
                "entry": None, "published_stackup": False}, warnings
    report = compare_with_catalog(stack, offered)
    report["board_thickness_mm"] = round(
        sum(lay.thickness_mm for lay in stack), 4)
    # SR-3151: a mask material that lost the fab's second thickness
    warnings.extend({"rule": "solder_mask", "severity": "warning", "requested": w["material"],
                     "minimum": None, "message": w["message"], "detail": w}
                    for w in mask_warnings(stack))
    if report["status"] != "exact":
        warnings.append(_mismatch_warning(
            profile, report, f"the stackup written in {Path(pcb).name}"))
    if layers is not None and n != layers:
        warnings.append({
            "rule": "stackup", "severity": "warning", "requested": n,
            "minimum": layers,
            "message": (f"{Path(pcb).name} has {n} copper layers in its "
                        f"stackup; the spec says {layers}")})
    return report, warnings


def check_stackup_against_fab(
    board: BoardSpec, profile: FabProfile,
    routed_pcb: Path | str | None = None,
) -> tuple[list[dict], list[dict], dict]:
    """``(violations, warnings, report)`` for the board's stackup.

    * an explicit ``stackup`` whose copper count differs from ``layers`` is a
      violation — the layer table and the stackup would describe two boards;
    * a stackup that is not one the profile publishes is a warning carrying
      the nearest entry and the per-layer differences (board minus catalog);
    * with ``routed_pcb``, the stackup written in that file gets the same
      comparison under ``report["board_file"]``.

    A profile with no catalog entries reports ``status: "no_catalog"``
    (``published_stackup: false``). On a profile that names a fab it also
    WARNS (SR-2556): the board then emits the generic table, which is not the
    fab's laminate. The generic profile names no fab and stays silent.
    """
    violations: list[dict] = []
    warnings: list[dict] = []
    if board.stackup:
        n = sum(1 for lay in board.stackup if lay.kind == "copper")
        if n != board.layers:
            violations.append({
                "rule": "stackup copper layers", "requested": n,
                "minimum": board.layers, "severity": "error",
                "message": (f"board.stackup has {n} copper layers but "
                            f"board.layers is {board.layers}")})
    report = stackup_provenance(board)
    cmp = report.pop("catalog_match")
    if cmp is None:
        report["spec"] = {"status": "no_catalog", "entry": None, "deltas": [],
                          "published_stackup": False}
        if not board.stackup:   # an explicit stackup is the caller's claim
            w = no_published_stackup_warning(profile, board.layers)
            warnings.extend([w] if w else [])
    else:
        report["spec"] = cmp
        if cmp["status"] != "exact":
            what = {"explicit": "the spec's explicit stackup",
                    "generic": "the generic default stackup",
                    }.get(report["source"],
                          f"{report['entry']} as modified by "
                          f"{', '.join(report['modified_by']) or 'the spec'}")
            warning = _mismatch_warning(profile, cmp, what)
            sel = report.get("catalog_selection")
            if sel and sel["entry"] is None:   # SR-2556: say why, not just how far
                warning["message"] += f". {sel['reason']}"
            warnings.append(warning)
    if report.get("asymmetry"):
        warnings.append({"rule": "stackup symmetry", "severity": "warning", "requested": None,
                         "minimum": None, "message": asymmetry_warning(report["asymmetry"])})
    if routed_pcb is not None:
        report["board_file"], file_warnings = _board_file_check(
            profile, routed_pcb, board.layers)
        warnings.extend(file_warnings)
    return violations, warnings, report


def validate_pcb_against_fab(pcb: Path | str, fab_profile: str) -> dict:
    """Validate a ``.kicad_pcb`` against a fab profile with no spec (SR-2553).

    Checks what the file itself states: the copper-layer count against the
    profile's supported counts, the written stackup against the profile's
    published catalog (exact / nearest with per-layer deltas / no match), the
    finished thickness against the laminate floor, and the routed tracks, arcs,
    vias and pad holes against the floors (``not_checked`` names the rest). Same result shape as
    ``validate_against_fab`` — ``{ok, profile, violations, warnings,
    stackup_check}`` — with ``stackup_check["board_file"]`` holding the
    comparison. Spec-level checks (default net-class geometry, density,
    surface finish, impedance intent) need the spec and are not run.
    """
    from ..analysis.tline import parse_stackup
    from .board_spec_validate import _violation, scan_routed_board
    from .fab_profile_name import resolve_fab_profile_name
    from .fab_rules_checked import board_file_rules, stackup_rules

    violations: list[dict] = []
    stack = parse_stackup(pcb)
    n = sum(1 for lay in stack if lay.kind == "copper")
    # #499: a fab's name resolves for the layer count the file declares.
    name = resolve_fab_profile_name(fab_profile, n or None)
    profile = name.profile
    if stack and n not in profile.supported_layers:
        violations.append({
            "rule": "layers", "requested": n,
            "minimum": list(profile.supported_layers), "severity": "error",
            "message": (f"{n}-layer not supported by {profile.key} "
                        f"(supports {list(profile.supported_layers)})")})
    thickness = round(sum(lay.thickness_mm for lay in stack), 4)
    thinnest = fab_floor(profile, "min_board_thickness_mm")
    if stack and thickness < thinnest - 1e-9:
        violations.append(_violation("board thickness", thickness, thinnest, "error"))
    report, warnings = _board_file_check(profile, pcb, None)
    scan = scan_routed_board(pcb, profile)
    violations.extend(scan["violations"])
    warnings.extend(scan["warnings"])
    fab_data, age_warnings = age_finding(profile)
    warnings.extend(age_warnings)
    return {
        "ok": not violations,
        "profile": profile.key,
        "violations": violations,
        "warnings": warnings,
        "stackup_check": {"source": "board_file", "board_file": report},
        "fab_data": fab_data,
        "rules_checked": [*stackup_rules(stack, profile), *board_file_rules(pcb, profile)],
        "not_checked": scan["not_checked"],
        **({"fab_profile_resolved": name.note()} if name.by_vendor else {}),
    }
