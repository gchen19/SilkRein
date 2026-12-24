"""``validate_against_fab`` and the routed-board scans behind it, including fiducial grading.

Split out of :mod:`board_spec` (SR-1684); re-exported there.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .board_spec_density import (
    check_component_sizes,
    density_passive_sizes,
)
from .board_spec_fabs import (
    get_fab_profile,
)
from .board_spec_impedance import (
    _impedance_thickness_hint,
    resolve_stackup,
)
from .board_spec_model import (
    BoardSpec,
    DesignRules,
)
from .board_spec_profiles import (
    FabProfile,
)
from .board_spec_rules import (
    resolve_design_rules,
)
from .diff_pair_held import fab_pair_warnings
from .impedance_width import back_solves_heights, fab_warnings

# --- validation ------------------------------------------------------------


def _violation(rule: str, requested: float, minimum: float, severity: str) -> dict:
    return {
        "rule": rule,
        "requested": requested,
        "minimum": minimum,
        "severity": severity,
        "message": (
            f"{requested}mm {rule} < {minimum}mm fab minimum"
            if severity == "error"
            else f"{rule}: requested {requested}, fab minimum {minimum}"
        ),
    }


def hole_clearance_floor(profile) -> float:
    """The smallest copper-to-hole rule a board on ``profile`` may declare
    (SR-2550): the number the fab publishes when the profile records one, else
    the rule the profile emits (KiCad's 0.25 mm default)."""
    floor = profile.min_hole_clearance_floor_mm
    return profile.min_hole_clearance_mm if floor is None else floor


def validate_against_fab(
    board: BoardSpec,
    *,
    design_rules: Optional[DesignRules] = None,
    routed_pcb: Optional[Path | str] = None,
    passive_packages: Optional[list[str]] = None,
    check_fiducials: bool = False,
) -> dict:
    """Check a board against its fab profile's capabilities.

    Returns ``{ok, profile, violations[], warnings[]}``. ``violations`` are
    hard ``error`` items (caller should refuse to build); ``warnings`` are
    advisory. When ``routed_pcb`` is given, also scans the routed board's
    track and arc widths, via diameters, drills and rings, and pad holes
    (:func:`scan_routed_board`); ``not_checked`` then lists the floors it does
    not grade (clearances) with the tool that does.

    ``stackup_check`` (SR-2553) — always present. The board's stackup is
    compared with the stackups the fab profile PUBLISHES
    (:mod:`fab_stackup_catalog`): ``spec.status`` is ``exact`` / ``nearest``
    (with per-layer ``deltas``, board minus catalog) / ``no_match`` /
    ``no_catalog``; anything but an exact match on a profile that has a
    catalog adds a ``stackup`` warning. With ``routed_pcb`` the stackup
    written in that file is compared too (``board_file``). An explicit
    ``stackup`` whose copper count differs from ``layers`` is a violation.

    ``passive_packages`` (SR-352) — the chip-passive footprint families the
    spec's parts actually use (e.g. ``["0402", "01005"]``); each is checked
    against the profile's assembly + clearance floors via
    :func:`check_component_sizes`. The board's own ``density`` level (when
    set) is always checked the same way, no caller argument needed.

    ``check_fiducials`` (SR-760) — additionally grade the ``routed_pcb``'s
    assembly fiducials via :func:`scan_fiducials`. **Opt-in on purpose:** the
    presence rule fails any board carrying fewer than three global fiducials,
    which is every board emitted before SR-760, so defaulting it on would turn a
    fab pre-flight into a wall of red for existing designs. Turn it on once the
    board is built with ``fiducials=True``.
    ``stencil_review`` / ``check_test_coverage`` (SR-763, SR-761) are the
    assembly reviews; they read analysis and layout code, so they live a
    layer up, in :func:`kicad_mcp.authoring.pcb.assembly_review.validate_against_fab`
    (SR-3087), which runs this function first.
    """
    profile = get_fab_profile(board.fab_profile)
    dr = design_rules or resolve_design_rules(board)
    violations: list[dict] = []
    warnings: list[dict] = []

    # SR-352: component-size floors — the density policy's implied packages plus
    # any packages the caller collected from the spec's parts.
    size_pkgs: set[str] = set(passive_packages or ())
    density_sizes = density_passive_sizes(board.density)
    if density_sizes:
        size_pkgs.update(density_sizes.values())
    if size_pkgs:
        size_violations, size_warnings = check_component_sizes(
            profile, size_pkgs, design_rules=dr)
        violations.extend(size_violations)
        warnings.extend(size_warnings)

    # Layer-count support.
    if board.layers not in profile.supported_layers:
        violations.append({
            "rule": "layers",
            "requested": board.layers,
            "minimum": list(profile.supported_layers),
            "severity": "error",
            "message": (
                f"{board.layers}-layer not supported by {profile.key} "
                f"(supports {list(profile.supported_layers)})"
            ),
        })

    # Surface finish must be on the fab's menu (SR-92 session 5). "None" (the
    # legacy default emit) states no requirement and always passes; an empty
    # profile menu means unrestricted.
    if (board.surface_finish != "None" and profile.supported_finishes
            and board.surface_finish not in profile.supported_finishes):
        violations.append({
            "rule": "surface finish",
            "requested": board.surface_finish,
            "minimum": list(profile.supported_finishes),
            "severity": "error",
            "message": (
                f"surface finish {board.surface_finish!r} not offered by "
                f"{profile.key} (offers {list(profile.supported_finishes)})"
            ),
        })

    # The geometry the board will actually route with must clear the floor.
    checks = [
        ("trace", dr.default_track_width_mm, profile.min_track_width_mm),
        ("clearance", dr.default_clearance_mm, profile.min_clearance_mm),
        ("via diameter", dr.default_via_diameter_mm, profile.min_via_diameter_mm),
        ("via drill", dr.default_via_drill_mm, profile.min_via_drill_mm),
    ]
    for rule, requested, minimum in checks:
        if requested is not None and requested < minimum - 1e-9:
            violations.append(_violation(rule, requested, minimum, "error"))

    # Any explicit min_* override that promises tighter than the fab supports.
    floor_checks = [
        ("min trace", dr.min_track_width_mm, profile.min_track_width_mm),
        ("min clearance", dr.min_clearance_mm, profile.min_clearance_mm),
        ("min via diameter", dr.min_via_diameter_mm, profile.min_via_diameter_mm),
        ("min via drill", dr.min_via_drill_mm, profile.min_via_drill_mm),
        ("min hole", dr.min_hole_mm, profile.min_hole_mm),
        ("min hole clearance", dr.min_hole_clearance_mm, hole_clearance_floor(profile)),
    ]
    for rule, requested, minimum in floor_checks:
        if requested is not None and requested < minimum - 1e-9:
            violations.append(_violation(rule, requested, minimum, "error"))

    # Annular ring from the emitted via geometry.
    if dr.default_via_diameter_mm is not None and dr.default_via_drill_mm is not None:
        annular = (dr.default_via_diameter_mm - dr.default_via_drill_mm) / 2.0
        if annular < profile.min_annular_ring_mm - 1e-9:
            violations.append(_violation(
                "annular ring", round(annular, 4), profile.min_annular_ring_mm, "error"))

    # SR-493 — the finished board must be thicker than the fab laminates. This
    # catches BOTH an explicit sub-floor ``target_thickness_mm`` and a
    # ``controlled_impedance`` back-solve that quietly deleted the board to hit
    # a Z0 target at an unachievable trace width.
    resolved_thickness = sum(l.thickness_mm for l in resolve_stackup(board))
    if resolved_thickness < profile.min_board_thickness_mm - 1e-9:
        v = _violation("board thickness", round(resolved_thickness, 4),
                       profile.min_board_thickness_mm, "error")
        if back_solves_heights(board):
            # Name the cause and the fix — the request is not obviously silly
            # (50 Ω microstrip needs 2.75 mm of width on a normal 1.6 mm
            # 2-layer board, so a narrow width is exactly what a user reaches
            # for), and without this the error looks like it came from nowhere.
            hint = _impedance_thickness_hint(board, profile)
            v["message"] += (
                " — the controlled_impedance back-solve thinned the board to "
                "hit the impedance targets" + (f"; {hint}" if hint else ""))
        violations.append(v)

    # Mounting-hole drills.
    for mh in board.mounting_holes:
        if mh.diameter_mm < profile.min_hole_mm - 1e-9:
            violations.append(_violation(
                "mounting hole", mh.diameter_mm, profile.min_hole_mm, "error"))

    if board.controlled_impedance and not profile.controlled_impedance:
        warnings.append({
            "rule": "controlled_impedance",
            "severity": "warning",
            "message": (
                f"{profile.key} does not offer controlled impedance; "
                f"target impedance will not be guaranteed"
            ),
        })

    # SR-2553: the stackup against the fab's PUBLISHED ones (and, with a board
    # file, the stackup written in it), plus the copper count of an explicit
    # ``stackup`` against ``layers``.
    from .board_spec_stackup_check import check_stackup_against_fab  # cycle

    s_violations, s_warnings, stackup_report = check_stackup_against_fab(
        board, profile, routed_pcb)
    violations.extend(s_violations)
    warnings.extend(s_warnings)
    warnings.extend(fab_warnings(board))          # SR-2555: unmet width targets
    warnings.extend(fab_pair_warnings(board))     # SR-3161: unmet differential pairs

    not_checked = {} if routed_pcb is None else _grade_board_file(
        routed_pcb, profile, check_fiducials, violations, warnings)

    result = {
        "ok": not violations,
        "profile": profile.key,
        "violations": violations,
        "warnings": warnings,
        "stackup_check": stackup_report,
        **not_checked,
    }

    return result


def _grade_board_file(routed_pcb: Path | str, profile: FabProfile, check_fiducials: bool,
                      violations: list[dict], warnings: list[dict]) -> dict:
    """Add a written board's findings to the two lists; returns its result keys."""
    scan = scan_routed_board(routed_pcb, profile)
    violations.extend(scan["violations"])
    warnings.extend(scan["warnings"])
    if check_fiducials:
        for f in scan_fiducials(routed_pcb, profile):
            (violations if f["severity"] == "error" else warnings).append(f)
    return {"not_checked": scan["not_checked"]}


def scan_routed_board(routed_pcb: Path | str, profile: FabProfile) -> dict:
    """``{violations, warnings, not_checked}`` of a routed ``.kicad_pcb``: its
    tracks, arcs, vias and pad holes against the fab floors (#689)."""
    from .. import sexpr  # lazy: heavy parse, only when checking a board
    from .fab_profile_name import board_copper_layers
    from .pad_hole_rule import scan_board_pad_holes
    from .routed_copper_scan import scan_copper

    scan = scan_copper(sexpr.load(routed_pcb), profile)
    scan["violations"] += scan_board_pad_holes(
        Path(routed_pcb).read_text(errors="replace"), profile,
        board_copper_layers(routed_pcb))
    return scan


def _scan_routed_board(routed_pcb: Path | str, profile: FabProfile) -> list[dict]:
    """The violations of :func:`scan_routed_board`."""
    return scan_routed_board(routed_pcb, profile)["violations"]


def _finding(rule: str, severity: str, message: str, **extra) -> dict:
    """A non-dimensional finding, in the same item shape as :func:`_violation`.

    ``_violation`` phrases everything as "X mm < Y mm minimum", which does not
    fit "these three dots form an equilateral triangle". Same keys so callers
    that group by ``rule``/``severity`` keep working.
    """
    return {"rule": rule, "requested": extra.pop("requested", None),
            "minimum": extra.pop("minimum", None), "severity": severity,
            "message": message, **extra}


@dataclass
class _FiducialGeometry:
    """What a fiducial grade needs out of a ``.kicad_pcb``, already in world mm."""
    globals_: list[tuple[float, float]] = field(default_factory=list)
    locals_: list[tuple[float, float]] = field(default_factory=list)
    copper: list[tuple[float, float, float, float]] = field(default_factory=list)
    fine_pitch: list[tuple[str, tuple[float, float]]] = field(default_factory=list)
    findings: list[dict] = field(default_factory=list)


def _sexpr_num(v, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _node_at(sexpr, node) -> tuple[float, float, float]:
    """``(at X Y [ROT])`` → (x, y, rot_deg)."""
    a = sexpr.first(node, "at")
    if a is None or len(a) < 3:
        return (0.0, 0.0, 0.0)
    rot = _sexpr_num(a[3]) if len(a) >= 4 else 0.0
    return (_sexpr_num(a[1]), _sexpr_num(a[2]), rot)


def _rot_y_down(x: float, y: float, deg: float) -> tuple[float, float]:
    """Rotate a pad-local offset into world mm.

    KiCad's board frame is y-DOWN, so a footprint ``(at … frot)`` turns its
    pads CLOCKWISE — world offset is ``R(-frot)·(px, py)``. Same convention as
    ``analysis/pdn._parse_pads``, which verified it against pcbnew.
    """
    r = math.radians(-deg)
    c, s = math.cos(r), math.sin(r)
    return (x * c - y * s, x * s + y * c)


def _grade_fiducial_pad(sexpr, pad, profile: FabProfile,
                        at: tuple[float, float]) -> list[dict]:
    """Mask-opening findings for one fiducial pad."""
    fx, fy = at
    size = sexpr.first(pad, "size")
    copper_d = _sexpr_num(size[1]) if size is not None and len(size) >= 2 else 0.0
    mask_d = copper_d + 2.0 * _sexpr_num(sexpr.value_of(pad, "solder_mask_margin"), 0.0)
    if mask_d <= copper_d + 1e-9:
        return [_finding(
            "fiducial mask opening", "error",
            f"fiducial at ({fx:.2f}, {fy:.2f}) mm has a {mask_d:g} mm mask "
            f"opening over a {copper_d:g} mm copper dot — the opening must "
            f"clear the dot on every side or the camera sees no contrast ring",
            requested=round(mask_d, 4), minimum=round(copper_d, 4))]
    if mask_d < profile.fiducial_mask_dia_mm - 1e-9:
        return [_finding(
            "fiducial mask opening", "warning",
            f"fiducial at ({fx:.2f}, {fy:.2f}) mm has a {mask_d:g} mm mask "
            f"opening, below the {profile.fiducial_mask_dia_mm:g} mm this "
            f"profile expects",
            requested=round(mask_d, 4), minimum=profile.fiducial_mask_dia_mm)]
    return []


def _read_fiducial_geometry(sexpr, doc, profile: FabProfile) -> _FiducialGeometry:
    """Pull fiducials, other copper, and fine-pitch parts out of a parsed board."""
    from .pcb import fiducials as _fid

    geo = _FiducialGeometry()
    for fp in sexpr.find_all(doc, "footprint"):
        name = str(fp[1]).strip('"') if len(fp) >= 2 else ""
        fx, fy, frot = _node_at(sexpr, fp)
        pads = [p for p in fp if isinstance(p, list) and sexpr.tag_of(p) == "pad"]

        if "fiducial" in name.lower():
            for pad in pads:
                geo.findings.extend(
                    _grade_fiducial_pad(sexpr, pad, profile, (fx, fy)))
            # A local fiducial serves one part; a global one anchors the board.
            # The emitter records which in (descr …); absent that, read it as
            # global — the conservative choice for a presence count.
            descr = sexpr.value_of(fp, "descr")
            is_local = bool(descr) and "local" in str(descr).lower()
            (geo.locals_ if is_local else geo.globals_).append((fx, fy))
            continue

        centers: list[tuple[float, float]] = []
        for pad in pads:
            px, py, _pr = _node_at(sexpr, pad)
            centers.append((px, py))
            size = sexpr.first(pad, "size")
            pw = _sexpr_num(size[1]) if size is not None and len(size) >= 2 else 0.0
            ph = _sexpr_num(size[2]) if size is not None and len(size) >= 3 else pw
            wx, wy = _rot_y_down(px, py, frot)
            cx, cy = fx + wx, fy + wy
            half = max(pw, ph) / 2.0
            geo.copper.append((cx - half, cy - half, cx + half, cy + half))
        if _fid.is_fine_pitch(centers, profile.local_fiducial_pitch_mm):
            ref = None
            for prop in sexpr.find_all(fp, "property"):
                if len(prop) >= 3 and str(prop[1]).strip('"') == "Reference":
                    ref = str(prop[2]).strip('"')
            geo.fine_pitch.append((ref or name, (fx, fy)))

    # Routed copper counts too — a trace through the contrast ring is as bad as
    # a pad in it.
    for seg in sexpr.find_all(doc, "segment"):
        s, e = sexpr.first(seg, "start"), sexpr.first(seg, "end")
        if s is None or e is None:
            continue
        w = _sexpr_num(sexpr.value_of(seg, "width"), 0.0)
        x0, y0 = _sexpr_num(s[1]), _sexpr_num(s[2])
        x1, y1 = _sexpr_num(e[1]), _sexpr_num(e[2])
        geo.copper.append((min(x0, x1) - w / 2, min(y0, y1) - w / 2,
                           max(x0, x1) + w / 2, max(y0, y1) + w / 2))
    return geo


def _grade_fiducial_pattern(pattern: dict, count: int,
                            profile: FabProfile) -> list[dict]:
    """Presence + rotation-ambiguity findings for the global pattern."""
    if count < profile.min_global_fiducials:
        return [_finding(
            "fiducials", "error",
            f"board carries {count} global fiducial(s); "
            f"{profile.min_global_fiducials} are required for the "
            f"pick-and-place line to register the board",
            requested=count, minimum=profile.min_global_fiducials)]
    if pattern["ambiguous"]:
        why = ("are collinear, which leaves rotation undetermined"
               if pattern["shape"] == "collinear"
               else "form an equilateral triangle, which maps onto itself "
                    "under a 120° rotation — a board loaded a "
                    "third-turn round would register as correct")
        return [_finding(
            "fiducial pattern", "error",
            f"the {count} global fiducials {why}; "
            f"sides {pattern['sides_mm']} mm",
            requested=pattern["shape"], minimum="scalene")]

    out: list[dict] = []
    if pattern["mirror_ambiguous"]:
        out.append(_finding(
            "fiducial pattern", "warning",
            f"the global fiducials form an isosceles triangle "
            f"(sides {pattern['sides_mm']} mm) — unambiguous under "
            f"rotation, but mirror-symmetric, so a board that can be presented "
            f"either face up is not uniquely oriented",
            requested=pattern["shape"], minimum="scalene"))
    if pattern.get("weak_triangle"):
        out.append(_finding(
            "fiducial pattern", "warning",
            f"the global fiducials form a very flat triangle (height "
            f"{pattern['height_ratio']:.3f} of its longest side) — "
            f"rotation is resolvable but poorly conditioned",
            requested=pattern["height_ratio"], minimum=0.10))
    return out


def scan_fiducials(pcb: Path | str, profile: FabProfile) -> list[dict]:
    """Grade a board's fiducials for assembly registration (SR-760).

    Reads an emitted or routed ``.kicad_pcb`` and returns findings in the
    ``validate_against_fab`` item shape. Checks, in order:

    * **presence** — fewer than ``profile.min_global_fiducials`` globals;
    * **pattern** — collinear or equilateral (rotation-ambiguous) => error,
      isosceles (mirror-ambiguous) or a very flat triangle => warning;
    * **mask opening** — an aperture that does not clear the copper dot on
      every side, which is the whole optical point of the feature;
    * **copper clearance** — other copper inside the contrast annulus;
    * **local fiducials** — a fine-pitch part with none within reach.

    A board with no fiducials at all yields the presence error, so this doubles
    as the "nothing was placed" gate. Never raises: a malformed board must not
    turn a validation call into a traceback.
    """
    from .. import sexpr  # lazy: heavy parse, only when checking a board
    from .pcb import fiducials as _fid

    try:
        doc = sexpr.load(pcb)
    except Exception as exc:
        # SR-3371: an unreadable / malformed board (OSError, sexpr's ValueError)
        # is this warning; a defect in the parse also gets ``check_error`` and
        # a second finding saying the scan itself is broken.
        from ..unrun_check import mark
        finding = _finding("fiducials", "warning",
                           f"could not parse {pcb} for fiducials: {exc}")
        loud = mark(finding, exc, expected=(OSError, ValueError), what="fiducial scan")
        return [finding, *(_finding("fiducials", "warning", m) for m in loud)]

    geo = _read_fiducial_geometry(sexpr, doc, profile)
    out: list[dict] = list(geo.findings)
    pattern = _fid.pattern_report(geo.globals_)
    out.extend(_grade_fiducial_pattern(pattern, len(geo.globals_), profile))

    # Copper inside the contrast annulus of any dot, global or local.
    ring = profile.fiducial_mask_dia_mm / 2.0 + profile.fiducial_copper_clearance_mm
    for (fx, fy) in geo.globals_ + geo.locals_:
        for (x0, y0, x1, y1) in geo.copper:
            near_x = min(max(fx, x0), x1)
            near_y = min(max(fy, y0), y1)
            d = math.hypot(fx - near_x, fy - near_y)
            if d < ring:
                out.append(_finding(
                    "fiducial copper clearance", "error",
                    f"copper {d:.3f} mm from the fiducial at "
                    f"({fx:.2f}, {fy:.2f}) mm intrudes the {ring:g} mm "
                    f"contrast annulus the camera needs",
                    requested=round(d, 4), minimum=round(ring, 4)))
                break

    # Fine-pitch parts with no local fiducial in reach.
    all_pts = geo.globals_ + geo.locals_
    for ref, (px, py) in geo.fine_pitch:
        near = _fid.nearest_distance((px, py), all_pts)
        if near is not None and near <= profile.local_fiducial_radius_mm:
            continue
        where = (f"(nearest is {near:.1f} mm)" if near is not None
                 else "(the board has none)")
        out.append(_finding(
            "local fiducial", "warning",
            f"fine-pitch part {ref} has no fiducial within "
            f"{profile.local_fiducial_radius_mm:g} mm {where} — local "
            f"registration corrects the laminate stretch that board-level "
            f"fiducials cannot",
            requested=round(near, 2) if near is not None else None,
            minimum=profile.local_fiducial_radius_mm))
    return out
