"""Enclosure constraint model + fit checker (issue SR-90, session 2).

Pure file-based check: a ``.kicad_pcb`` + an enclosure constraint dict →
a numeric fit report. No live KiCad, no placement change — this defines the
contract the height-aware placer (session 3) will consume.

Coordinate frames
-----------------

* **Cavity frame** — the enclosure's internal envelope, origin at the cavity's
  minimum X/Y corner, ``z = 0`` at the cavity floor, +z up. Every XY rect in
  the enclosure spec (zones, keep-outs, port windows) is in cavity mm.
* **Board frame** — the ``.kicad_pcb``'s own coordinates. The board is placed
  into the cavity by ``board_offset_mm`` = cavity XY of the board outline's
  minimum corner (default: centered). Board-frame y is **y-down** (KiCad);
  the mapping flips it so cavity y is a conventional y-up axis:
  ``cavity_x = offset_x + (x_board - outline_xmin)``,
  ``cavity_y = offset_y + (outline_ymax - y_board)``.

Explicit Z stack (all mm)
-------------------------

::

    cavity ceiling  ──────────────────────────  z = envelope Z
        ↑ top_clearance_mm (required air gap)
    top part top    = board_top + h_top
    board top       = standoff_height_mm + board_thickness
    board bottom    = standoff_height_mm
    bottom part low = board_bottom - h_bottom
        ↓ bottom_clearance_mm (required air gap)
    cavity floor    ──────────────────────────  z = 0

* ``board_thickness`` is read from the PCB's ``(general (thickness …))``
  (KiCad's own stackup total); fallback 1.6 mm with a warning.
* A top-side part of height ``h`` occupies ``[board_top, board_top + h]``.
* A bottom-side part occupies ``[board_bottom - h, board_bottom]``.
* Zone ceilings (``max_height_mm``) are measured from the part's own board
  surface — the number a mechanical drawing quotes ("components under the
  display ≤ 3 mm").

Documented ignored residuals (each < 0.1 mm class, until SR-92 session 3):
solder-mask + surface-finish thickness (~0.05 mm) on top of the copper;
THT pin protrusion past the far side (reported per part as
``below_board_mm`` but not yet subtracted from the opposite gap); board
thickness tolerance (±10 % typical).

Every finding carries the numbers a mechanical engineer would check by
hand: the limit, the actual, and the signed ``margin_mm`` (negative =
violation by that much). Parts whose height could not be derived
(``height_unknown``) are reported as ``unverifiable`` findings — never
silently passed. Heuristic heights are used but tagged ``height_source:
"heuristic"`` in the finding so a guess is never presented as measured.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from silkrein.core import sexpr
from silkrein.core.board_outline import board_outline_bbox  # moved to core in SR-3088; re-exported

# The spec model and the cavity geometry moved to core in SR-3091, so the board
# placer can read an enclosure without importing fab; re-exported here.
from silkrein.core.enclosure_spec import (  # noqa: F401
    _WALLS,
    BossPost,
    EnclosureSpec,
    HeightZone,
    KeepoutVolume,
    PortWindow,
    _Frame,
    _rect4,
    _rect_overlap,
    _span_overlap,
    parse_enclosure_spec,
)
from silkrein.core.inputs import as_number, names_missing, number
from silkrein.parts.threed.heights import PartHeight, part_heights

_DEFAULT_BOARD_THICKNESS_MM = 1.6


# ---------------------------------------------------------------------------
# Derive a board outline (+ mounting holes) FROM an enclosure
# ---------------------------------------------------------------------------


def enclosure_to_board_outline(
    enclosure: dict | EnclosureSpec,
    *,
    fit_margin_mm: float = 0.5,
) -> dict:
    """Derive the largest board that drops into ``enclosure`` with clearance.

    The board is the cavity XY envelope shrunk by the required
    ``board_xy_clearance_mm`` on every wall, plus an extra ``fit_margin_mm``
    of assembly slack so the derived board provably clears the walls (a bare
    ``clearance``-only fit lands the edge exactly on the limit — zero margin,
    not a fit you'd trust). Concretely::

        size_x = internal_X - 2 * (board_xy_clearance + fit_margin)
        size_y = internal_Y - 2 * (board_xy_clearance + fit_margin)

    ``origin_mm`` is the board's minimum-XY corner in the cavity frame — the
    explicit ``board_offset_mm`` when the spec pins one, else centred. Feed
    ``size_mm`` (and, if you want the board pinned, ``origin_mm`` as the spec's
    ``board_offset_mm``) into ``build_project``/``build_pcb`` and the result
    passes :func:`check_enclosure_fit` against the same enclosure.

    ``mounting_holes`` is one entry per :class:`BossPost`, its centre expressed
    in **board-local** coordinates (relative to ``origin_mm``, cavity-aligned
    y-up): ``{name, at_mm, diameter_mm, keepout_diameter_mm, in_bounds}``.
    ``in_bounds`` flags a boss that falls outside the derived board — the pattern
    is surfaced, never silently dropped.

    ``board`` is the ``board`` block of a spec for that board: ``size_mm`` and the
    holes that are on it, in the BOARD frame (origin 0, 0; y DOWN, so each ``y`` is
    mirrored from ``mounting_holes``), named after their boss, with the
    ``keepout_diameter_mm`` of a boss that gives one.

    Raises ``ValueError`` when the cavity is too small to yield a positive-area
    board at the requested clearance + margin.
    """
    enc = (enclosure if isinstance(enclosure, EnclosureSpec)
           else parse_enclosure_spec(enclosure))
    ex, ey, _ez = enc.internal_size_mm
    inset = enc.board_xy_clearance_mm + max(0.0, fit_margin_mm)
    size_x = ex - 2.0 * inset
    size_y = ey - 2.0 * inset
    if size_x <= 0 or size_y <= 0:
        raise ValueError(
            f"cavity {ex}x{ey} mm too small for a board at "
            f"{enc.board_xy_clearance_mm} mm clearance + {fit_margin_mm} mm "
            f"fit margin (derived size {size_x:.3f}x{size_y:.3f} mm)")

    if enc.board_offset_mm is not None:
        origin = (float(enc.board_offset_mm[0]), float(enc.board_offset_mm[1]))
    else:
        origin = ((ex - size_x) / 2.0, (ey - size_y) / 2.0)

    holes: list[dict] = []
    board_holes: list[dict] = []
    for b in enc.boss_positions:
        lx = b.at_mm[0] - origin[0]
        ly = b.at_mm[1] - origin[1]
        in_bounds = 0.0 <= lx <= size_x and 0.0 <= ly <= size_y
        holes.append({
            "name": b.name,
            "at_mm": [round(lx, 4), round(ly, 4)],
            "diameter_mm": b.hole_diameter_mm,
            "keepout_diameter_mm": (b.keepout_diameter_mm
                                    if b.keepout_diameter_mm is not None
                                    else b.hole_diameter_mm),
            "in_bounds": in_bounds,
        })
        if in_bounds:
            board_holes.append({
                "at_mm": [round(lx, 4), round(size_y - ly, 4)],
                "diameter_mm": b.hole_diameter_mm,
                **({"ref": b.name} if b.name else {}),
                **({} if b.keepout_diameter_mm is None
                   else {"keepout_diameter_mm": b.keepout_diameter_mm}),
            })

    return {
        "size_mm": [round(size_x, 4), round(size_y, 4)],
        "origin_mm": [round(origin[0], 4), round(origin[1], 4)],
        "mounting_holes": holes,
        "board": {"size_mm": [round(size_x, 4), round(size_y, 4)],
                  **({"mounting_holes": board_holes} if board_holes else {})},
        "fit_margin_mm": fit_margin_mm,
        "board_xy_clearance_mm": enc.board_xy_clearance_mm,
    }


# ---------------------------------------------------------------------------
# Board geometry off the .kicad_pcb
# ---------------------------------------------------------------------------


def board_thickness_mm(pcb_path: Path | str) -> tuple[float, Optional[str]]:
    """Board thickness from ``(general (thickness …))``; fallback 1.6 mm
    with a warning string."""
    doc = sexpr.load(pcb_path)
    for gen in sexpr.find_all(doc, "general"):
        th = sexpr.value_of(gen, "thickness")
        if th is not None:
            try:
                return float(th), None
            except (TypeError, ValueError):
                break
    return _DEFAULT_BOARD_THICKNESS_MM, (
        f"no (general (thickness …)) in {pcb_path} — assumed "
        f"{_DEFAULT_BOARD_THICKNESS_MM} mm")


# ---------------------------------------------------------------------------
# Findings
# ---------------------------------------------------------------------------


def _finding(kind: str, severity: str, message: str, *, margin_mm=None,
             ref=None, name=None, **numbers) -> dict:
    out = {
        "kind": kind,
        "severity": severity,               # "error" | "warning" | "unverifiable"
        "message": message,
    }
    if margin_mm is not None:
        out["margin_mm"] = round(margin_mm, 4)
    if ref is not None:
        out["ref"] = ref
    if name is not None:
        out["name"] = name
    if numbers:
        out["numbers"] = {k: (round(v, 4) if isinstance(v, float) else v)
                          for k, v in numbers.items()}
    return out


def _part_z_interval(p: PartHeight, board_bottom: float, board_top: float,
                     h: float) -> tuple[float, float]:
    if p.side == "top":
        return (board_top, board_top + h)
    return (board_bottom - h, board_bottom)


# ---------------------------------------------------------------------------
# The check
# ---------------------------------------------------------------------------


def check_enclosure_fit(
    pcb_path: Path | str,
    enclosure: dict | EnclosureSpec,
    *,
    height_overrides: Optional[dict[str, float]] = None,
) -> dict:
    """Check a board against an enclosure constraint set.

    Returns a dict with ``fits`` (no error findings), ``all_verified``
    (additionally: no unverifiable parts), the resolved Z stack, and a
    ``findings`` list where every entry carries the violating numbers
    (limit, actual, signed margin). ``height_overrides`` maps refs to
    known heights (mm), taking precedence over every derived source; one for a
    ref that is not on the board is refused (#845)."""
    enc = (enclosure if isinstance(enclosure, EnclosureSpec)
           else parse_enclosure_spec(enclosure))
    pcb = Path(pcb_path)
    if not pcb.is_file():
        raise ValueError(f"PCB not found: {pcb}")

    findings: list[dict] = []
    warnings: list[str] = []

    ex, ey, ez = enc.internal_size_mm
    thickness, th_warn = board_thickness_mm(pcb)
    if th_warn:
        warnings.append(th_warn)

    outline = board_outline_bbox(pcb)
    if outline is None:
        raise ValueError(
            f"{pcb} has no Edge.Cuts outline — cannot place the board in "
            f"the enclosure")
    bw = outline[2] - outline[0]
    bh = outline[3] - outline[1]

    # Board placement in the cavity: explicit offset or centered.
    if enc.board_offset_mm is not None:
        offset = enc.board_offset_mm
    else:
        offset = ((ex - bw) / 2.0, (ey - bh) / 2.0)
    frame = _Frame(outline, offset)

    board_bottom = enc.standoff_height_mm
    board_top = board_bottom + thickness

    # ---- 1. board outline vs envelope (XY, with clearance) -----------------
    edge_margins = {
        "west": offset[0] - enc.board_xy_clearance_mm,
        "east": ex - (offset[0] + bw) - enc.board_xy_clearance_mm,
        "south": offset[1] - enc.board_xy_clearance_mm,
        "north": ey - (offset[1] + bh) - enc.board_xy_clearance_mm,
    }
    for wall, margin in edge_margins.items():
        if margin < 0:
            findings.append(_finding(
                "board_outline", "error",
                f"board edge is {-margin:.3f} mm past the required "
                f"{enc.board_xy_clearance_mm} mm clearance at the {wall} wall "
                f"(board {bw:.2f}x{bh:.2f} mm in cavity {ex:.2f}x{ey:.2f} mm)",
                margin_mm=margin, name=wall,
                board_size_mm=[round(bw, 4), round(bh, 4)],
                cavity_size_mm=[ex, ey],
                board_offset_mm=[round(offset[0], 4), round(offset[1], 4)],
                required_clearance_mm=enc.board_xy_clearance_mm,
            ))

    # ---- 2. bare-board Z stack ---------------------------------------------
    board_z_margin = ez - board_top
    if board_z_margin < 0:
        findings.append(_finding(
            "board_zstack", "error",
            f"standoff {board_bottom} mm + board {thickness} mm = "
            f"{board_top:.3f} mm exceeds the cavity height {ez} mm by "
            f"{-board_z_margin:.3f} mm before any component",
            margin_mm=board_z_margin,
            standoff_height_mm=board_bottom, board_thickness_mm=thickness,
            cavity_z_mm=ez,
        ))

    # ---- per-part checks ----------------------------------------------------
    parts = part_heights(pcb)
    overrides = {ref: number(as_number(h), f"height_overrides[{ref!r}]", 0, unit="mm")
                 for ref, h in (height_overrides or {}).items()}
    names_missing(overrides, {p.ref for p in parts}, "height_overrides", "on the board")
    if not parts:
        warnings.append("no part with a height was read off the board: nothing but its "
                        "outline and thickness was checked")
    top_space = ez - board_top                 # air above the board top surface
    bottom_space = board_bottom                # air below the board bottom surface

    unverified: list[str] = []
    for p in parts:
        h = p.height_mm
        source = p.height_source
        if p.ref in overrides:
            h = overrides[p.ref]
            source = "override"
        if h is None:
            unverified.append(p.ref)
            findings.append(_finding(
                "unknown_height", "unverifiable",
                f"{p.ref} ({p.footprint}): no height could be derived "
                f"(no 3D model, no family heuristic) — envelope/zone/keep-out "
                f"checks for this part are NOT verified",
                ref=p.ref, name=p.footprint,
                side=p.side, notes=p.notes,
            ))
            continue

        z0, z1 = _part_z_interval(p, board_bottom, board_top, h)
        rect_c = (frame.to_cavity_rect(p.xy_bbox_mm) if p.xy_bbox_mm
                  else None)

        # 2a. part vs cavity ceiling / standoff gap.
        if p.side == "top":
            margin = top_space - enc.top_clearance_mm - h
            if margin < 0:
                findings.append(_finding(
                    "part_height_envelope", "error",
                    f"{p.ref} ({p.footprint}, top, h={h:.3f} mm "
                    f"[{source}]) needs {h + enc.top_clearance_mm:.3f} mm above "
                    f"the board top but only {top_space:.3f} mm exists below "
                    f"the lid — over by {-margin:.3f} mm",
                    margin_mm=margin, ref=p.ref,
                    height_mm=h, height_source=source, side="top",
                    space_above_board_mm=top_space,
                    required_clearance_mm=enc.top_clearance_mm,
                    board_top_z_mm=board_top, cavity_z_mm=ez,
                ))
        else:
            margin = bottom_space - enc.bottom_clearance_mm - h
            if margin < 0:
                findings.append(_finding(
                    "part_height_envelope", "error",
                    f"{p.ref} ({p.footprint}, bottom, h={h:.3f} mm "
                    f"[{source}]) needs {h + enc.bottom_clearance_mm:.3f} mm "
                    f"below the board but the standoffs give only "
                    f"{bottom_space:.3f} mm — over by {-margin:.3f} mm",
                    margin_mm=margin, ref=p.ref,
                    height_mm=h, height_source=source, side="bottom",
                    standoff_height_mm=board_bottom,
                    required_clearance_mm=enc.bottom_clearance_mm,
                ))

        # 2b. zone ceilings.
        for zone in enc.zones:
            if zone.side not in (p.side, "both"):
                continue
            if rect_c is None:
                continue    # covered by the unverifiable path only when h unknown
            if _rect_overlap(rect_c, zone.rect_mm) is None:
                continue
            zmargin = zone.max_height_mm - h
            if zmargin < 0:
                findings.append(_finding(
                    "part_zone_ceiling", "error",
                    f"{p.ref} ({p.footprint}, h={h:.3f} mm [{source}]) sits "
                    f"in zone {zone.name!r} (ceiling {zone.max_height_mm} mm "
                    f"above the {p.side} surface) — over by {-zmargin:.3f} mm",
                    margin_mm=zmargin, ref=p.ref, name=zone.name,
                    height_mm=h, height_source=source,
                    zone_max_height_mm=zone.max_height_mm,
                    part_rect_cavity_mm=[round(v, 4) for v in rect_c],
                    zone_rect_cavity_mm=list(zone.rect_mm),
                ))

        # 2c. keep-out volumes.
        for ko in enc.keepouts:
            if rect_c is None:
                continue
            xy = _rect_overlap(rect_c, ko.rect_mm)
            if xy is None:
                continue
            zov = _span_overlap((z0, z1), ko.z_mm)
            if zov <= 0:
                continue
            findings.append(_finding(
                "part_keepout", "error",
                f"{p.ref} ({p.footprint}) intersects keep-out {ko.name!r}: "
                f"XY overlap {xy[0]:.3f}x{xy[1]:.3f} mm, z overlap "
                f"{zov:.3f} mm (part z [{z0:.3f}, {z1:.3f}], keep-out z "
                f"[{ko.z_mm[0]}, {ko.z_mm[1]}])",
                margin_mm=-max(min(xy), zov), ref=p.ref, name=ko.name,
                xy_overlap_mm=[round(xy[0], 4), round(xy[1], 4)],
                z_overlap_mm=zov,
                part_z_mm=[round(z0, 4), round(z1, 4)],
                keepout_z_mm=list(ko.z_mm),
                part_rect_cavity_mm=[round(v, 4) for v in rect_c],
                keepout_rect_cavity_mm=list(ko.rect_mm),
            ))

        if rect_c is None and (enc.zones or enc.keepouts):
            findings.append(_finding(
                "no_xy_extent", "unverifiable",
                f"{p.ref} ({p.footprint}): no courtyard or pads to derive an "
                f"XY extent — zone/keep-out checks skipped",
                ref=p.ref,
            ))

    # ---- 3. port windows -----------------------------------------------------
    by_ref = {p.ref: p for p in parts}
    for w in enc.port_windows:
        p = by_ref.get(w.ref)
        if p is None:
            findings.append(_finding(
                "port_window", "error",
                f"window {w.name!r} on the {w.wall} wall expects {w.ref} "
                f"but the board has no such part",
                ref=w.ref, name=w.name,
            ))
            continue
        if p.xy_bbox_mm is None:
            findings.append(_finding(
                "port_window", "unverifiable",
                f"{w.ref}: no XY extent on the board — window {w.name!r} "
                f"alignment not verified",
                ref=w.ref, name=w.name,
            ))
            continue
        rect_c = frame.to_cavity_rect(p.xy_bbox_mm)

        if w.wall == "west":
            setback = rect_c[0] - 0.0
            span = (rect_c[1], rect_c[3])
        elif w.wall == "east":
            setback = ex - rect_c[2]
            span = (rect_c[1], rect_c[3])
        elif w.wall == "south":
            setback = rect_c[1] - 0.0
            span = (rect_c[0], rect_c[2])
        else:                                   # north
            setback = ey - rect_c[3]
            span = (rect_c[0], rect_c[2])

        win = (w.center_mm - w.width_mm / 2.0, w.center_mm + w.width_mm / 2.0)
        lo_margin = span[0] - win[0]
        hi_margin = win[1] - span[1]
        setback_margin = w.max_setback_mm - setback

        problems = []
        if setback_margin < 0:
            problems.append(
                f"sits {setback:.3f} mm inside the wall (max reach "
                f"{w.max_setback_mm} mm, short by {-setback_margin:.3f} mm)")
        if lo_margin < 0 or hi_margin < 0:
            problems.append(
                f"span [{span[0]:.3f}, {span[1]:.3f}] mm vs window "
                f"[{win[0]:.3f}, {win[1]:.3f}] mm (margins "
                f"{lo_margin:+.3f} / {hi_margin:+.3f} mm)")

        z_numbers = {}
        if w.z_mm is not None:
            hv = overrides.get(w.ref, p.height_mm)
            if hv is None:
                findings.append(_finding(
                    "port_window", "unverifiable",
                    f"{w.ref}: height unknown — window {w.name!r} z-alignment "
                    f"not verified",
                    ref=w.ref, name=w.name,
                ))
            else:
                z0, z1 = _part_z_interval(p, board_bottom, board_top, hv)
                zlo = z0 - w.z_mm[0]
                zhi = w.z_mm[1] - z1
                z_numbers = {"part_z_mm": [round(z0, 4), round(z1, 4)],
                             "window_z_mm": list(w.z_mm),
                             "z_margins_mm": [round(zlo, 4), round(zhi, 4)]}
                if zlo < 0 or zhi < 0:
                    problems.append(
                        f"z [{z0:.3f}, {z1:.3f}] vs window z "
                        f"[{w.z_mm[0]}, {w.z_mm[1]}] (margins {zlo:+.3f} / "
                        f"{zhi:+.3f} mm)")

        if problems:
            findings.append(_finding(
                "port_window", "error",
                f"{w.ref} misses window {w.name!r} on the {w.wall} wall: "
                + "; ".join(problems),
                margin_mm=min(setback_margin, lo_margin, hi_margin),
                ref=w.ref, name=w.name,
                setback_mm=setback, max_setback_mm=w.max_setback_mm,
                part_span_mm=[round(span[0], 4), round(span[1], 4)],
                window_span_mm=[round(win[0], 4), round(win[1], 4)],
                **z_numbers,
            ))

    errors = [f for f in findings if f["severity"] == "error"]
    unverifiable = [f for f in findings if f["severity"] == "unverifiable"]
    return {
        "fits": not errors,
        "all_verified": bool(parts) and not errors and not unverifiable,
        "enclosure": enc.name,
        "pcb": str(pcb),
        "board": {
            "outline_bbox_mm": [round(v, 4) for v in outline],
            "size_mm": [round(bw, 4), round(bh, 4)],
            "thickness_mm": thickness,
            "offset_in_cavity_mm": [round(offset[0], 4), round(offset[1], 4)],
            "board_bottom_z_mm": board_bottom,
            "board_top_z_mm": round(board_top, 4),
            "space_above_board_mm": round(ez - board_top, 4),
            "space_below_board_mm": board_bottom,
            "edge_margins_mm": {k: round(v, 4) for k, v in edge_margins.items()},
        },
        "part_count": len(parts),
        "error_count": len(errors),
        "unverifiable_count": len(unverifiable),
        "unverified_refs": unverified,
        "findings": findings,
        "warnings": warnings,
        "ignored_residuals": [
            "solder mask + surface finish thickness (~0.05 mm) not added to "
            "part heights (session 3)",
            "THT pin protrusion below the board (below_board_mm) reported "
            "per part but not subtracted from the opposite-side gap",
            "board thickness tolerance (typ. ±10%) not applied",
        ],
    }


__all__ = [
    "BossPost",
    "EnclosureSpec",
    "HeightZone",
    "KeepoutVolume",
    "PortWindow",
    "board_outline_bbox",
    "board_thickness_mm",
    "check_enclosure_fit",
    "enclosure_to_board_outline",
    "parse_enclosure_spec",
]
