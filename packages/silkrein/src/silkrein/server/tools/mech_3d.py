"""MCP tools — mech_3d.

Split out of ``server.py`` in SR-604; the bodies moved verbatim. Importing this
module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from silkrein.server.mcp_app import (
    _check_enclosure_fit,
    _cli,
    _enclosure_to_board_outline,
    _enclosure_to_solid_spec,
    _height_report,
    mcp,
)

if TYPE_CHECKING:
    from pathlib import Path


@mcp.tool()
def component_heights(pcb: str) -> dict:
    """Per-part component heights read off a ``.kicad_pcb`` (offline, no KiCad).

    Height = the part's extent above its mounting surface, mm. Derivation
    preference: attached vendor STEP model (Z bbox through the footprint's
    ``(model …)`` transform, STEP-header unit aware) → generated parametric
    ``.wrl`` body → package-family heuristic table. Every part carries
    ``height_source`` (``step | generated | heuristic``) and a
    ``height_unknown`` flag — a heuristic is never presented as measured.

    Returns per-part entries (ref, side, height_mm, below-board protrusion,
    XY bbox) plus coverage counts by source and the max height per side.
    This is the data ``check_enclosure_fit`` consumes.
    """
    return _height_report(pcb)


@mcp.tool()
def check_enclosure_fit(
    pcb: str,
    enclosure: dict,
    height_overrides: Optional[dict] = None,
) -> dict:
    """Check a board against an enclosure constraint set (offline, no KiCad).

    ``enclosure`` is a dict: ``internal_size_mm`` [X, Y, Z] (the cavity),
    ``standoff_height_mm`` (board bottom above the cavity floor),
    ``board_offset_mm`` (cavity XY of the outline's min corner; omitted =
    centered), ``board_xy_clearance_mm`` / ``top_clearance_mm`` /
    ``bottom_clearance_mm`` margins, ``zones`` (rect + ``max_height_mm``
    ceiling above the board surface, per side), ``keepouts`` (rect + z range
    solids: standoffs/bosses/ribs), and ``port_windows`` (wall + center +
    width [+ z range] openings a named connector ref must line up with).
    All spec XY rects are in the cavity frame (origin = cavity min corner,
    y-up); z=0 is the cavity floor.

    Checks: board outline vs envelope (with clearance), the explicit Z stack
    (standoff + board thickness from the PCB + part height + clearance vs
    cavity height, per side), per-part zone ceilings, keep-out volume
    intersections, and connector-vs-window alignment. Every finding carries
    the violating numbers and a signed ``margin_mm``. Parts whose height
    cannot be derived are reported ``unverifiable`` — never silently passed;
    pass ``height_overrides`` ({ref: mm}) to supply known heights.

    Returns ``{fits, all_verified, board: {z-stack numbers}, findings[], …}``.
    """
    return _check_enclosure_fit(pcb, enclosure, height_overrides=height_overrides)


@mcp.tool()
def enclosure_to_board_outline(
    enclosure: dict,
    fit_margin_mm: float = 0.5,
) -> dict:
    """Derive the board outline + mounting-hole pattern from an enclosure.

    Given the same ``enclosure`` dict :func:`check_enclosure_fit` consumes,
    returns the largest board that drops into the cavity with clearance:
    ``size_mm`` = cavity XY shrunk by ``board_xy_clearance_mm`` + an extra
    ``fit_margin_mm`` of assembly slack on every wall, ``origin_mm`` = the
    board's min-XY corner in the cavity frame (the spec's ``board_offset_mm``
    when pinned, else centred), and ``mounting_holes`` = one entry per
    ``boss_positions`` post in board-local coordinates
    (``{name, at_mm, diameter_mm, keepout_diameter_mm, in_bounds}``, y up).

    ``board`` is the same as a spec's ``board`` block, y down, holes that are on
    the board only: a boss's ``keepout_diameter_mm`` keeps parts, tracks, vias
    and pours out of its circle. Feed it into ``build_project``/``build_pcb`` and
    the emitted board passes ``check_enclosure_fit`` against the same enclosure
    with positive edge margins. Raises on a cavity too small to yield a
    positive-area board.
    """
    return _enclosure_to_board_outline(enclosure, fit_margin_mm=fit_margin_mm)


@mcp.tool()
def import_board_outline(dxf_path: str, layer: str | None = None,
                         units: str | None = None) -> dict:
    """Read a board outline and its cutouts from a mechanical DXF drawing.

    Returns ``board``, a spec's ``board`` block with ``outline_polygon`` (arcs kept
    as arcs) and ``cutouts``: the largest closed shape is the board, every closed
    shape inside it is milled out. The drawing's y (up) becomes the board's (down),
    with the board's upper-left corner at (0, 0). Move a round cutout that is a screw
    hole to ``mounting_holes``. Also ``size_mm``, ``units``, ``layers`` (what each
    layer of the drawing holds) and ``ignored`` (text, dimensions).

    ``layer`` reads one layer only; ``units`` (``mm``, ``cm``, ``m``, ``um``, ``in``,
    ``mil``, ``uin``) replaces the file's own, and is needed when the file states
    none. ASCII DXF with LINE, ARC, CIRCLE, LWPOLYLINE and POLYLINE. Refused, with
    the place: an outline that does not close, splines, ellipses and block inserts,
    shapes side by side.
    """
    from silkrein.core.authoring.outline_dxf import dxf_board_outline
    return dxf_board_outline(dxf_path, layer=layer, units=units)


@mcp.tool()
def enclosure_to_solid_spec(
    pcb: str,
    enclosure: dict,
    wall_mm: float = 2.0,
    lid_mm: float = 2.0,
    floor_mm: float = 2.0,
) -> dict:
    """Emit an enclosure as explicit solids for mechanical-CAD 3D verification.

    Takes the same ``enclosure`` dict ``check_enclosure_fit`` consumes and
    returns box/cylinder solids (lid, floor, walls, zone ceilings, keep-outs,
    boss posts) plus port-window cut boxes, **in the board-STEP frame** of
    ``kicad-cli pcb export step`` with the default origin — a CAD session
    (e.g. the DriftPin MCP) imports the board's exported STEP and creates the
    solids verbatim, no transform, then runs real interference /
    min-clearance checks over the assembly. All lengths mm.

    The result carries the pinned frame convention (``board_step``: y is
    negated from board coords, substrate z-span, component seat planes), an
    alignment sanity gate (the imported substrate's AABB must match
    ``board_step.substrate_box_mm`` — catches a non-default export origin),
    and ``expected_checks`` — the clearance contract under which the CAD
    verdict agrees with ``check_enclosure_fit`` by construction. Workflow +
    a worked DriftPin demo: ``design/enclosure_3d_verify_2026-07-11.md``.
    """
    return _enclosure_to_solid_spec(
        enclosure, pcb, wall_mm=wall_mm, lid_mm=lid_mm, floor_mm=floor_mm)


@mcp.tool()
def find_3d_model(
    footprint_stem: str,
    search_roots: Optional[list[str]] = None,
    substring: bool = False,
) -> dict:
    """Look up which ``.step`` files are known for a footprint stem.

    Walks the same index ``generate_part`` uses to attach 3D models —
    the bundled KiCad ``share/kicad/3dmodels/`` tree plus any ``ul_*/``
    directories from prior DigiKey fetches under ``search_roots``.

    ``footprint_stem`` is the filename without extension, case-sensitive
    (KiCad's naming convention). Set ``substring=True`` to fall back to
    case-insensitive substring scan when no exact match is found — useful
    when you don't remember the precise dimension string.

    Returns ``{ok, query, exact_match, substring_matches, total_indexed,
    bundled_root}`` where each match entry is ``{stem, path, library,
    source}``. ``source`` is one of ``"kicad_bundled"``, ``"ul_on_disk"``,
    or ``"user"`` — useful for tiebreaking when the same stem exists
    in multiple roots.
    """
    from pathlib import Path

    from silkrein.parts.threed import build_index, detect_kicad_3dmodel_dir, discover_ul_roots

    ul = discover_ul_roots(*(search_roots or []))
    bundled_root = detect_kicad_3dmodel_dir()
    index = build_index(kicad_3dmodel_dir=bundled_root, ul_roots=ul)

    def _serialize(entries: list) -> list[dict]:
        return [
            {"stem": e.stem, "path": str(e.path),
             "library": e.library, "source": e.source}
            for e in entries
        ]

    exact = index.get(footprint_stem, [])
    substr_matches: dict[str, list[dict]] = {}
    if substring and not exact:
        needle = footprint_stem.lower()
        for stem, entries in index.items():
            if needle in stem.lower():
                substr_matches[stem] = _serialize(entries)

    return {
        "ok": True,
        "query": footprint_stem,
        "exact_match": _serialize(exact),
        "substring_matches": substr_matches,
        "total_indexed": len(index),
        "bundled_root": str(bundled_root) if bundled_root else None,
    }


def _model_file(step_path: str | None, footprint_stem: str | None) -> dict:
    """``{"path", "source"}`` of the model to attach, or ``{"error"}``."""
    from pathlib import Path

    from silkrein.parts.threed import build_index, detect_kicad_3dmodel_dir

    if step_path is not None:
        path = Path(step_path)
        if not path.is_file():
            return {"error": f"step_path not found: {step_path}"}
        return {"path": path, "source": "user"}
    if footprint_stem is None:
        return {"error": "must supply either step_path or footprint_stem"}
    index = build_index(kicad_3dmodel_dir=detect_kicad_3dmodel_dir())
    entries = index.get(footprint_stem, [])
    if not entries:
        return {"error": f"no index entry for stem {footprint_stem!r} "
                         f"({len(index)} stems indexed)"}
    priority = {"ul_on_disk": 0, "user": 1, "kicad_bundled": 2}
    chosen = min(entries, key=lambda e: priority.get(e.source, 99))
    return {"path": chosen.path, "source": chosen.source}


def _triple(name: str, value: list[float] | None,
            default: tuple[float, float, float]) -> tuple[float, float, float]:
    """Three finite numbers. Raises ``ValueError`` naming the argument."""
    import math

    if value is None:
        return default
    msg = f"{name} must be three finite numbers [x, y, z], got {value!r}"
    try:
        x, y, z = (float(v) for v in value)
    except (TypeError, ValueError):
        raise ValueError(msg) from None
    if not all(math.isfinite(v) for v in (x, y, z)):
        raise ValueError(msg)
    if name == "scale" and 0 in (x, y, z):
        msg = f"scale must not hold a zero, got {value!r}"
        raise ValueError(msg)
    return x, y, z


def _model_check(model: Path, footprint: str, pose: dict) -> tuple[dict, list[str]]:
    """The tool's ``validation`` block and the warnings that go with it."""
    from silkrein.parts.threed import validate_aabb

    v = validate_aabb(model, footprint, **pose)
    return ({"status": v.status,
             "model_size_mm": v.model_bbox_mm,
             "courtyard_mm": v.courtyard_bbox_mm,
             "step_length_unit": v.length_unit},
            [f"validate: {w}" for w in v.warnings])


@mcp.tool()
def attach_3d_model(
    kicad_mod_path: str,
    step_path: str | None = None,
    footprint_stem: str | None = None,
    path_style: str = "kiprjmod",
    library_subdir: str | None = None,
    validate: bool = True,
    project_dir: str | None = None,
    offset_mm: list[float] | None = None,
    rotate_deg: list[float] | None = None,
    scale: list[float] | None = None,
) -> dict:
    """Attach a ``(model …)`` block to a ``.kicad_mod``, in place.

    The model: ``step_path``, or ``footprint_stem`` looked up as
    ``find_3d_model`` does (UL > user > bundled).

    ``offset_mm`` / ``rotate_deg`` / ``scale``: ``[x, y, z]`` as KiCad's 3D
    Models tab takes them; +y is UP the board, a positive z turn is clockwise.

    ``path_style``:
      - ``"kiprjmod"``: ``${KIPRJMOD}/<rel>``. ``project_dir`` is that
        directory; unset, the nearest one above the footprint with a
        ``.kicad_pro``, else a guess, named in ``warnings``. A model outside it
        gets KiCad's model variable if it is a stock one, else an ABSOLUTE
        path, with a warning: do not share such a library.
      - ``"kicad_3dmodel_dir"``: ``${KICAD10_3DMODEL_DIR}/<library_subdir>/<file>``;
        warns when the file is not in that tree
      - ``"absolute"``: debug only; warns.

    Re-running replaces the block for the same model; blocks for other models
    stay.

    ``validate``: compares the placed model with the footprint: size and
    centre against the courtyard, a quarter turn against the drawn package,
    lowest point against the board. It never blocks the attach.
    ``validation.status`` is ``"ok"``, ``"mismatch"`` (see ``warnings``),
    ``"unchecked"`` (no courtyard, no readable STEP, or parts moved by
    placements this check cannot apply: NOT a pass) or ``"off"``.
    It cannot see a half turn (pin 1 at the wrong end).

    Returns ``{ok, model_ref, replaced_existing, source, project_dir,
    validation, warnings, error}``.
    """
    from silkrein.parts.threed import attach_model

    found = _model_file(step_path, footprint_stem)
    if "error" in found:
        return {"ok": False, "error": found["error"]}
    try:
        pose = {"offset_xyz": _triple("offset_mm", offset_mm, (0.0, 0.0, 0.0)),
                "rotate_xyz": _triple("rotate_deg", rotate_deg, (0.0, 0.0, 0.0)),
                "scale_xyz": _triple("scale", scale, (1.0, 1.0, 1.0))}
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    r = attach_model(
        kicad_mod_path, found["path"],
        path_style=path_style,
        library_subdir=library_subdir,
        project_root=project_dir,
        **pose,
    )
    if not r.ok:
        return {"ok": False, "error": r.error, "warnings": []}

    warnings = list(r.warnings)
    if r.project_root_from == "guessed" and r.model_ref.startswith("${KIPRJMOD}"):
        warnings.append(
            f"no .kicad_pro above the footprint: ${{KIPRJMOD}} was taken to be "
            f"{r.project_root}; pass project_dir if the project is elsewhere")
    validation: dict = {"status": "off"}
    if validate:
        validation, found_wrong = _model_check(found["path"], kicad_mod_path, pose)
        warnings.extend(found_wrong)

    return {
        "ok": True,
        "model_ref": r.model_ref,
        "replaced_existing": r.replaced_existing,
        "source": found["source"],
        "project_dir": str(r.project_root),
        "validation": validation,
        "warnings": warnings,
        "error": None,
    }


@mcp.tool()
def install_3d_library(
    appimage_path: Optional[str] = None,
    cache_dir: Optional[str] = None,
    force: bool = False,
) -> dict:
    """One-shot extract of a KiCad AppImage's bundled 3D-model tree into
    a stable cache location (default ``~/.local/share/kicad_mcp/3dmodels``).

    The AppImage mounts its filesystem ephemerally under
    ``/tmp/.mount_kicad*/`` while KiCad is running — that path vanishes
    on exit and breaks any cache pinned to it. Run this once to extract
    the ~2 GB tree to a stable path, then export ``KICAD10_3DMODEL_DIR``
    so the index always finds it.

    ``appimage_path`` defaults to auto-discovery in ``~/Applications/`` +
    ``~/Downloads/`` (picks the highest version number).

    Idempotent — re-running with a populated cache returns success without
    re-extracting. Pass ``force=True`` after a KiCad version upgrade to
    wipe and rebuild.

    Returns ``{ok, cache_dir, model_count, bytes_written, env_hint,
    warnings, error}``. ``env_hint`` is the ``export KICAD10_3DMODEL_DIR=…``
    line to paste into your shell rc.
    """
    from pathlib import Path

    from silkrein.parts.threed import (
        DEFAULT_CACHE_DIR,
        extract_appimage_models,
        find_kicad_appimage,
    )

    if appimage_path:
        appimage = Path(appimage_path).expanduser()
    else:
        discovered = find_kicad_appimage()
        if discovered is None:
            return {
                "ok": False,
                "error": "no KiCad AppImage found in ~/Applications/ or "
                         "~/Downloads/; pass appimage_path explicitly",
            }
        appimage = discovered

    cache = Path(cache_dir).expanduser() if cache_dir else DEFAULT_CACHE_DIR
    result = extract_appimage_models(appimage, cache_dir=cache, force=force)

    return {
        "ok": result.ok,
        "cache_dir": str(result.cache_dir),
        "model_count": result.model_count,
        "bytes_written": result.bytes_written,
        "env_hint": result.env_hint,
        "warnings": list(result.warnings),
        "error": result.error,
    }


@mcp.tool()
def export_pcb_3d(pcb_path: str, out_file: str, fmt: str = "step",
                  on_escaping_models: str = "refuse") -> dict:
    """Export a PCB to a 3D model (step / stl / glb / vrml / ply / brep / xao).

    ``fmt``: ``step`` for fabs, ``glb`` for web. ``on_escaping_models="strip"``
    drops out-of-workspace model paths, listed in ``stripped_models``.
    """
    res = _cli.export_pcb_3d(pcb_path, out_file, fmt=fmt,
                             on_escaping_models=on_escaping_models)
    return res.to_dict()


