"""Ports on a board: mesh lines, port resolution, the band centre, the shared sim setup, and
``simulate_ports``.

Split out of :mod:`run` (SR-1832); re-exported there.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

import numpy as np

from .absorber import absorber_cells, absorber_refusal, absorber_report, xy_policy
from .board_farfield import board_farfield, open_farfield
from .bodies import add_bodies, bodies_digest
from .conductor_model import effective_loss_model, fallback_warnings, sheet_census
from .debye import tan_delta_profile
from .export import export_to_csxcad
from .mesh import (
    MeshBudgetError,
    build_general_mesh,
    lambda_resolution_mm,
    pin_vias,
    snap_lines_to,
    widen_vias,
)
from .mesh_edges import edges_off_line_report, edges_off_line_warning
from .ports import add_lumped_port, set_open_boundaries
from .run_board import (
    _new_fdtd,
    _require_backend,
)
from .tht_ports import refuse_ports_in_pads
from .workdir import manages_sim_workdir

# ---------------------------------------------------------------------------
# General N-port S-parameters on an arbitrary routed board (lumped ports).
# ---------------------------------------------------------------------------


def _note_edges_off_line(mesh, model, mesh_summary: dict, displaced: dict) -> None:
    """SR-3414: re-read which metal edges have no mesh line AFTER the port-line
    fix (a port line moved onto its coordinate can take an edge's line), and
    put a warning on the model when any is left off."""
    mesh_summary["edges_off_line"] = edges_off_line_report(
        {ax: mesh.GetLines(ax) for ax in ("x", "y")},
        {"x": model.metal_edges_x, "y": model.metal_edges_y}, displaced)
    warning = edges_off_line_warning(mesh_summary["edges_off_line"])
    if warning:
        model.warnings.append(warning)


def _ensure_port_mesh_lines(mesh, resolved: list[dict], *,
                            merge_tol_mm: float) -> dict:
    """Guarantee every lumped port's box lands on mesh lines — AFTER smoothing.

    Forced port-centre lines go in before ``SmoothMeshLines``, but on a
    copper-dense board ``merge_close_lines`` can average them into a nearby
    metal-edge straddle and the smoother can drop them; the port box then
    encloses no cell edge, openEMS discards it as an *unused primitive*, no
    energy is injected, and every S-parameter comes back NaN (measured on a
    0.2 mm solar_charger pad port whose centre line drifted 0.05 mm — issue
    SR-91 B1's "port launch quality on real pads" risk, made loud).

    Post-smoothing, per port: the **zero-extent axis** gets a line exactly at
    the port coordinate — moving the nearest line onto it when it sits within
    ``merge_tol_mm`` (adding a second line µm away would recreate the sliver
    cell the via-fence study spent a day on), adding one otherwise; the
    **width axis** gets a centre line only when no line falls inside the span.
    On every validated fixture the lines already coincide, so this is a
    no-op there (their meshes stay identical). Returns ``{added, moved}``
    per-axis counts for the mesh summary.
    """
    added: dict[str, int] = {"x": 0, "y": 0}
    moved: dict[str, int] = {"x": 0, "y": 0}
    for p in resolved:
        x, y = p["at"]
        hw = p["width_mm"] / 2.0
        if p.get("gap_mm"):
            _pin_gap_faces(mesh, p, merge_tol_mm, added, moved)
            continue
        spans = {"x": (x, x), "y": (y, y)}
        spans["y" if p["axis"] == "y" else "x"] = (
            (y - hw, y + hw) if p["axis"] == "y" else (x - hw, x + hw))
        for ax, (lo, hi) in spans.items():
            lines = np.asarray(mesh.GetLines(ax), dtype=float)
            if lo == hi:
                d = np.abs(lines - lo)
                j = int(np.argmin(d))
                if d[j] <= 1e-9:
                    continue
                if d[j] < merge_tol_mm:
                    lines[j] = lo
                    mesh.SetLines(ax, np.sort(lines))
                    moved[ax] += 1
                else:
                    mesh.AddLine(ax, lo)
                    added[ax] += 1
            elif not np.any((lines >= lo) & (lines <= hi)):
                mesh.AddLine(ax, 0.5 * (lo + hi))
                added[ax] += 1
    return {"added": added, "moved": moved}


def _pin_gap_faces(mesh, p: dict, merge_tol_mm: float, added: dict, moved: dict) -> None:
    """A gap port's box needs a line on both faces it bridges and one inside
    its width, or it encloses no edge and drives nothing."""
    ax = "y" if p["axis"] == "x" else "x"
    c = p["at"]["xy".index(ax)]
    want = [(ax, c - p["gap_mm"] / 2.0), (ax, c + p["gap_mm"] / 2.0)]
    across = p["at"]["xy".index(p["axis"])]
    lines = np.asarray(mesh.GetLines(p["axis"]), dtype=float)
    if not np.any(np.abs(lines - across) < p["width_mm"] / 2.0):
        want.append((p["axis"], across))
    for a, v in want:
        lines = np.asarray(mesh.GetLines(a), dtype=float)
        j = int(np.argmin(np.abs(lines - v)))
        if abs(lines[j] - v) <= 1e-9:
            continue
        if abs(lines[j] - v) < merge_tol_mm:
            lines[j] = v
            mesh.SetLines(a, np.sort(lines))
            moved[a] += 1
        else:
            mesh.AddLine(a, v)
            added[a] += 1


def _resolve_gap_port(port: dict, model, default_signal: str) -> dict:
    """``{at, gap_mm, width_mm, direction: "x"|"y", signal_layer?, z0?}`` — a
    port ACROSS a gap in one copper layer, with no reference plane: what a
    dipole, a loop, a slot or a single-layer flex antenna is fed by. ``at`` is
    the gap's centre and ``direction`` the way the current crosses it.
    ``z_mm: [z0, z1]`` puts it at that height instead of on a copper layer: a
    port between the board and a metal body (a phone's frame)."""
    sig, direction = port.get("signal_layer", default_signal), port.get("direction")
    if direction not in ("x", "y") or not (float(port["gap_mm"]) > 0
                                           and float(port["width_mm"]) > 0):
        msg = ("a gap port needs gap_mm > 0, width_mm > 0 and direction 'x' or 'y' "
               "(across the gap)")
        raise ValueError(msg)
    if port.get("z_mm") is not None:
        zb, zt = sorted(map(float, port["z_mm"]))
    elif sig not in model.layer_z_mm:
        msg = f"port signal_layer {sig!r} not a copper layer ({sorted(model.layer_z_mm)})"
        raise ValueError(msg)
    else:
        sheets = getattr(model, "copper_sheet_z_mm", None)
        zb, zt = (sheets[sig], sheets[sig]) if sheets else model.layer_z_mm[sig]
    return {"at": (float(port["at"][0]), float(port["at"][1])),
            "width_mm": float(port["width_mm"]), "gap_mm": float(port["gap_mm"]),
            "axis": "y" if direction == "x" else "x",
            "z_bottom": zb, "z_top": zt, "R": float(port.get("z0", 50.0))}


def _resolve_port(port: dict, model, default_signal: str, default_ref: str) -> dict:
    """Normalize one port spec → the concrete lumped-port box parameters.

    A port spec is ``{at: [x, y], width_mm, axis: "x"|"y", signal_layer?,
    ref_layer?, z0?, excite?}``. ``z_bottom`` is the reference plane's top
    surface, ``z_top`` the signal conductor's bottom surface — so the port
    bridges exactly the dielectric gap. Raises ValueError on an unknown layer or
    a degenerate (signal == reference) span. A spec with ``gap_mm`` is an
    in-plane port instead (:func:`_resolve_gap_port`).
    """
    if port.get("gap_mm") is not None:
        return _resolve_gap_port(port, model, default_signal)
    if across := {"direction", "z_mm"} & set(port):
        msg = f"port has {sorted(across)} and no gap_mm: a port across a gap needs its width"
        raise ValueError(msg)
    at = port["at"]
    sig = port.get("signal_layer", default_signal)
    ref = port.get("ref_layer", default_ref)
    if sig not in model.layer_z_mm:
        raise ValueError(f"port signal_layer {sig!r} not a copper layer "
                         f"({sorted(model.layer_z_mm)})")
    if ref not in model.layer_z_mm:
        raise ValueError(f"port ref_layer {ref!r} not a copper layer "
                         f"({sorted(model.layer_z_mm)})")
    sig_zb, sig_zt = model.layer_z_mm[sig]
    ref_zb, ref_zt = model.layer_z_mm[ref]
    if sig_zb > ref_zt:            # signal above reference (normal microstrip)
        z_bottom, z_top = ref_zt, sig_zb
    elif ref_zb > sig_zt:          # reference above signal
        z_bottom, z_top = sig_zt, ref_zb
    else:
        raise ValueError(f"signal layer {sig!r} and ref layer {ref!r} overlap in "
                         "z — can't form a vertical port between them")
    sheets = getattr(model, "copper_sheet_z_mm", None)
    if sheets:                     # SR-1613: planar lossy copper — land ON the sheets
        z_bottom, z_top = sorted((sheets[sig], sheets[ref]))
    return {
        "at": (float(at[0]), float(at[1])),
        "width_mm": float(port["width_mm"]),
        "axis": port.get("axis", "y"),
        "z_bottom": z_bottom,
        "z_top": z_top,
        "R": float(port.get("z0", 50.0)),
    }


def _band_centre_hz(f_min_hz: float | None, f_max_hz: float) -> float:
    """Where a dielectric fit should pin (Dk, tan δ) for a sweep (SR-593).

    All three loss models match the datasheet pair *exactly* at one frequency
    and differ only away from it, so the fit frequency is a real choice, not a
    detail. When the caller named the low edge (the antenna gate always does —
    0.55·f0 … 1.45·f0) the arithmetic band centre IS f0, which is the frequency
    the verdict is graded at. Callers that leave ``f_min_hz`` unset keep the
    historical ``f_max/2``.
    """
    if f_min_hz is None:
        return f_max_hz / 2.0
    return 0.5 * (f_min_hz + f_max_hz)


def _lines_on_shared_edges(lines: dict, model) -> dict:
    """``lines`` (``{"x": [...], "y": [...], "z": [...]}``) with every in-plane
    value within 1e-7 mm of one of the board's drawn edges put ON it (SR-3348).

    A ``keep`` line is emitted verbatim and the mesher drops the edge lines
    within its merge tolerance, so a keep line one ulp off a polygon's edge
    would replace that edge's line and cost the polygon its row of PEC edges
    — the SR-3335 tie, arriving after the export."""
    from .export_geometry import _snap_to_edges
    out = dict(lines)
    for ax in ("x", "y"):
        if out.get(ax):
            out[ax] = _snap_to_edges(out[ax], getattr(model, f"metal_edges_{ax}"))
    return out


def _ports_on_shared_edges(resolved: list[dict], model) -> list[dict]:
    """Each port's ``at`` on the board's drawn edges, as
    :func:`_lines_on_shared_edges` (SR-3348): ``_ensure_port_mesh_lines`` moves
    the nearest line ONTO a port coordinate, so a centre one ulp off an edge
    would pull that edge's line off it."""
    out = []
    for p in resolved:
        sx = _lines_on_shared_edges({"x": [p["at"][0]], "y": [p["at"][1]]}, model)
        out.append({**p, "at": (sx["x"][0], sx["y"][0])})
    return out


def _prepare_sim(
    pcb_path: Path | str,
    ports: list[dict],
    *,
    signal_layer: str,
    ref_layer: str,
    driven_port: int,
    f_max_hz: float,
    lambda_frac: int,
    resolution_mm: Optional[float],
    air_margin_mm: float,
    boundary: str,
    end_criteria: float,
    nr_timesteps: int,
    mesh_override: Optional[dict],
    mesh_keep: Optional[dict],
    min_gap_mm: Optional[float],
    max_cells: int,
    region_mm: Optional[tuple],
    draw_pads: bool,
    stitch_crop_nets: Optional[list],
    stitch_pitch_mm: float = 2.5,
    honor_copper_keepouts: bool = False,
    pour_geometry: str = "auto",
    z_air_above_mm: float | None = None,
    z_air_below_mm: float | None = None,
    copper_conductivity_s_per_m: float | None = None,
    loss_tangent: float | str | None = None,
    dielectric_model: str = "constant_kappa",
    df_f0_hz: float | None = None,
    df_band_hz: tuple | None = None,
    n_poles: int = 8,
    bodies: list | None = None,
    pin_via_lines: bool = False,
) -> dict:
    """Everything :func:`simulate_ports` does *before* timestepping: export,
    port resolution, FDTD + boundary setup, meshing, lumped ports.

    Split out (issue SR-301) so the pre-solve PEC-connectivity gate
    (:mod:`~kicad_mcp.openems.diagnose`) grades the **exact** solver setup by
    construction — the four wasted SR-288 solves were spent discovering a short
    a setup-only check on this very mesh would have caught. Returns
    ``{ok, model, resolved, fdtd, port_objs, mesh_summary, resolution_mm}``
    or ``{ok: False, error, …}``.
    """
    _err = _require_backend() or _port_args_error(ports, driven_port)
    if _err is not None:
        return _err


    # Where (Dk, tan δ) are pinned. Every model matches the datasheet pair
    # exactly here and differs only away from it, so the caller's band centre
    # — not a hard-coded 5 GHz — is the honest default (SR-593).
    f_eval_hz = df_f0_hz if df_f0_hz is not None else f_max_hz / 2.0

    try:
        model = export_to_csxcad(pcb_path, region_mm=region_mm,
                                 draw_pads=draw_pads,
                                 stitch_crop_nets=stitch_crop_nets,
                                 stitch_pitch_mm=stitch_pitch_mm,
                                 honor_copper_keepouts=honor_copper_keepouts,
                                 pour_geometry=pour_geometry,
                                 copper_conductivity_s_per_m=(
                                     copper_conductivity_s_per_m),
                                 loss_tangent=loss_tangent,
                                 f_eval_hz=f_eval_hz,
                                 dielectric_model=dielectric_model,
                                 df_band_hz=df_band_hz,
                                 n_poles=n_poles)
        _surround(model, bodies, f_eval_hz, cropped=region_mm is not None)
        resolved = [_resolve_port(p, model, signal_layer, ref_layer) for p in ports]
        refuse_ports_in_pads(resolved, model.tht_sites)
        if region_mm is not None:
            rx0, ry0, rx1, ry1 = region_mm
            lo_x, hi_x = min(rx0, rx1), max(rx0, rx1)
            lo_y, hi_y = min(ry0, ry1), max(ry0, ry1)
            outside = [p["at"] for p in resolved
                       if not (lo_x <= p["at"][0] <= hi_x
                               and lo_y <= p["at"][1] <= hi_y)]
            if outside:
                raise ValueError(
                    f"port(s) at {outside} lie outside region_mm "
                    f"{tuple(region_mm)} — the cropped model has no copper "
                    f"there to launch from")
    except (RuntimeError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}

    eps_max = max((e for e, _zb, _zt in model.dielectrics), default=4.4)
    # ``resolution_mm`` overrides λ/N: a mesh coarser than the thinnest trace
    # staircases it into disconnected islands (the measured thin-trace MUR
    # failure class) — plan_region_mesh(resolve_traces=True) hands the capped
    # resolution here.
    res = (float(resolution_mm) if resolution_mm
           else lambda_resolution_mm(f_max_hz, eps_max, n=lambda_frac))

    # Issue SR-301 scope 3: the perimeter stitch ring is an electric wall only
    # at ≤ λg/10 pitch (the SR-269 validation this convention rides on) — a
    # pitch that made sense at 5 GHz silently stops being a wall at 10.
    pitch = model.summary.get("crop_stitch_pitch_mm")
    if pitch and model.summary.get("crop_stitch_vias"):
        lambda_g_mm = 299792458.0 / (f_max_hz * math.sqrt(eps_max)) * 1e3
        if pitch > lambda_g_mm / 10.0:
            model.warnings.append(
                f"crop-edge stitch pitch {pitch} mm exceeds λg/10 = "
                f"{lambda_g_mm / 10.0:.2f} mm at f_max "
                f"{f_max_hz / 1e9:.2g} GHz — the perimeter ring is no "
                f"longer an electric wall; pass a tighter "
                f"stitch pitch or lower f_max")

    FDTD = _new_fdtd(nr_timesteps, end_criteria, f_max_hz)
    FDTD.SetCSX(model.csx)            # reuse the exported geometry
    set_open_boundaries(FDTD, boundary)
    mesh = model.csx.GetGrid()

    # Force mesh lines through each port footprint, then auto-mesh. Port
    # centres and any ``mesh_keep`` structure (e.g. plan_region_mesh's
    # corridor lattice) ride the mesher's protected channel — on dense
    # copper the sliver merge otherwise averages them away (issue SR-288);
    # ``mesh_override`` stays best-effort refinement.
    resolved = _ports_on_shared_edges(resolved, model)
    keep = {"x": [p["at"][0] for p in resolved],
            "y": [p["at"][1] for p in resolved], "z": []}
    if mesh_keep:
        for ax in ("x", "y", "z"):
            keep[ax] = list(keep.get(ax, [])) + list(mesh_keep.get(ax, []))
    extra = {"x": [], "y": [], "z": []}
    if mesh_override:
        for ax in ("x", "y", "z"):
            extra[ax] = list(extra.get(ax, [])) + list(mesh_override.get(ax, []))
    edge_displaced: dict = {}
    keep, extra = (_lines_on_shared_edges(d, model) for d in (keep, extra))
    try:
        mesh_summary = build_general_mesh(
            mesh, model, resolution_mm=res, air_margin_mm=air_margin_mm,
            extra_lines=extra, keep_lines=keep, min_gap_mm=min_gap_mm,
            max_cells=max_cells,
            z_air_above_mm=z_air_above_mm, z_air_below_mm=z_air_below_mm,
            edge_displaced_out=edge_displaced,
            xy_absorber_cells=(absorber_cells(boundary)
                               if xy_policy() == "widen" else 0),
        )
    except MeshBudgetError as exc:
        return {"ok": False, "error": str(exc),
                "estimated_cells": exc.estimated_cells, "max_cells": exc.max_cells}

    refusal = _finish_mesh(mesh, model, resolved, res, boundary, mesh_summary,
                           edge_displaced, pin_via_lines)
    if refusal is not None:
        return refusal

    port_objs = _add_ports_on_lines(FDTD, mesh, resolved, driven_port)
    return {"ok": True, "model": model, "resolved": resolved, "fdtd": FDTD,
            "port_objs": port_objs, "mesh_summary": mesh_summary,
            "resolution_mm": res, "eps_r_max": eps_max}


def _surround(model, bodies: list | None, f_hz: float, *, cropped: bool = False) -> None:
    """Draw the bodies around the board (:mod:`.bodies`) into its model and
    leave the mesher their extent and lines."""
    if not bodies:
        return
    if cropped and any(isinstance(b, dict) and b.get("shape") == "housing" for b in bodies):
        msg = ("a housing is drawn around the whole board, and region_mm crops it: solve "
               "the whole board, or give the walls as boxes")
        raise ValueError(msg)
    zs = _board_extent(model)["z"]
    edges = {"x": model.metal_edges_x, "y": model.metal_edges_y,
             "z": [z for pair in model.layer_z_mm.values() for z in pair]}
    report = add_bodies(model.csx, bodies, board_bbox_mm=model.board_bbox_mm,
                        z_board_mm=zs, f_hz=f_hz, edges_mm=edges)
    model.body_extent_mm, model.body_lines_mm = report.extent, report.lines
    model.body_metal_faces_mm = report.metal_faces
    model.summary["bodies"] = {"digest": bodies_digest(bodies), "drawn": report.summary}


def _port_args_error(ports: list, driven_port: int) -> dict | None:
    if not ports:
        return {"ok": False, "error": "no ports given"}
    if not (0 <= driven_port < len(ports)):
        return {"ok": False, "error":
                f"driven_port {driven_port} out of range (0..{len(ports) - 1})"}
    return None


def _finish_mesh(mesh, model, resolved: list, res: float, boundary: str,
                 mesh_summary: dict, edge_displaced: dict,
                 pin_via_lines: bool = False) -> dict | None:
    """After the mesher: port lines, sheet planes, the edge report and the
    absorber grade (#103). Returns the absorber refusal, else ``None``."""
    port_fix = _ensure_port_mesh_lines(mesh, resolved, merge_tol_mm=res / 20.0)
    sheets = getattr(model, "copper_sheet_z_mm", None)
    if sheets:                     # SR-1613: a 2-D sheet off its line is DROPPED (SR-583)
        mesh_summary["sheet_z_snap"] = snap_lines_to(mesh, "z", sorted(set(sheets.values())))
    vias = pin_vias(mesh, model.via_barrels_mm, pin=pin_via_lines)
    vias["one_line_wide"] = (widen_vias(model.csx, mesh, model.vias_mm)
                             if pin_via_lines else 0)
    if any(vias.values()):
        mesh_summary["vias"] = vias
    if vias["one_line_wide"]:
        model.warnings.append(
            f"{vias['one_line_wide']} of {len(model.vias_mm)} vias are one mesh "
            "line wide and read as a thin wire: copper grounded through them alone resonates "
            "low; a smaller cell resolves them")
    if vias["off_mesh"]:
        model.warnings.append(
            f"{vias['off_mesh']} of {len(model.via_barrels_mm)} via barrels are crossed by "
            "no mesh line, so they are not in the solve and what they join is open; "
            "pass pin_via_lines=True or a smaller cell")
    if (vias["pinned"] or any(port_fix["added"].values())
            or any(port_fix["moved"].values())):
        for ax in ("x", "y", "z"):
            mesh_summary["lines"][ax] = len(mesh.GetLines(ax))
        mesh_summary["estimated_cells"] = (
            mesh_summary["lines"]["x"] * mesh_summary["lines"]["y"]
            * mesh_summary["lines"]["z"])
        mesh_summary["port_lines"] = port_fix
    _note_edges_off_line(mesh, model, mesh_summary, edge_displaced)
    return _grade_absorber(mesh, model, boundary, mesh_summary)


def _board_extent(model) -> dict:
    """``{axis: (lo, hi)}`` of what the board puts in the box: the board
    outline in x/y; copper, laminate and solder-mask coat in z; and the bodies
    around it, which the absorber must clear as well."""
    zs = [z for zz in model.layer_z_mm.values() for z in zz]
    zs += [z for _e, zb, zt in model.dielectrics for z in (zb, zt)]
    zs += [float(z) for z in getattr(model, "mask_z_mm", ())]
    xmin, ymin, xmax, ymax = model.board_bbox_mm
    own = {"x": (xmin, xmax), "y": (ymin, ymax), "z": (min(zs), max(zs))}
    around = getattr(model, "body_extent_mm", None) or own
    return {ax: (min(lo, around[ax][0]), max(hi, around[ax][1]))
            for ax, (lo, hi) in own.items()}


def _grade_absorber(mesh, model, boundary: str, mesh_summary: dict) -> dict | None:
    """#103: put the absorber's depth against the air on every face into the
    mesh summary, and return the structured refusal when a z face's absorber
    reaches into the board (an explicitly small ``z_air_*_mm``)."""
    report = absorber_report({ax: mesh.GetLines(ax) for ax in ("x", "y", "z")},
                             _board_extent(model), boundary)
    mesh_summary["absorber"] = report
    refusal = absorber_refusal(report)
    if refusal is not None:
        refusal["mesh"] = mesh_summary
    return refusal


def _add_ports_on_lines(FDTD, mesh, resolved: list[dict], driven_port: int) -> list:
    """One lumped port per ``resolved`` entry, added after meshing with its
    faces ON the finished mesh's lines: the excitation is an exact inside test,
    so a face one ulp off its line loses a column (SR-3348)."""
    on_lines = {ax: mesh.GetLines(ax) for ax in ("x", "y")}
    return [add_lumped_port(
        FDTD, i + 1, at=p["at"], width_mm=p["width_mm"], axis=p["axis"],
        z_bottom=p["z_bottom"], z_top=p["z_top"], R=p["R"],
        excite=(i == driven_port), snap_to=on_lines, gap_mm=p.get("gap_mm"))
        for i, p in enumerate(resolved)]


def port_s_params(port_objs: list, driven_port: int) -> tuple[dict, dict]:
    """``S_i,driven`` in dB and degrees for every port, at every frequency the
    ports were evaluated on — full resolution, no stride (SR-2197). Pure over
    objects carrying ``uf_ref`` / ``uf_inc`` so it is testable without an
    engine."""
    inc = port_objs[driven_port].uf_inc
    s_db: dict[str, list[float]] = {}
    s_deg: dict[str, list[float]] = {}
    for i, p in enumerate(port_objs):
        s = p.uf_ref / inc
        key = f"S{i + 1}{driven_port + 1}"
        s_db[key] = [round(float(v), 3)
                     for v in 20.0 * np.log10(np.abs(s) + 1e-30)]
        s_deg[key] = [round(float(v), 2) for v in np.angle(s, deg=True)]
    return s_db, s_deg


@manages_sim_workdir("kicad_mcp_openems_ports_")
def simulate_ports(
    pcb_path: Path | str,
    ports: list[dict],
    *,
    signal_layer: str = "F.Cu",
    ref_layer: str = "B.Cu",
    driven_port: int = 0,
    f_max_hz: float = 10e9,
    f_min_hz: Optional[float] = None,
    lambda_frac: int = 50,
    resolution_mm: Optional[float] = None,
    air_margin_mm: float = 5.0,
    boundary: str = "MUR",
    end_criteria: float = 1e-4,
    n_freq: int = 401,
    nr_timesteps: int = 60000,
    mesh_override: Optional[dict] = None,
    mesh_keep: Optional[dict] = None,
    min_gap_mm: Optional[float] = None,
    max_cells: int = 12_000_000,
    region_mm: Optional[tuple] = None,
    draw_pads: bool = False,
    stitch_crop_nets: Optional[list] = None,
    stitch_pitch_mm: float = 2.5,
    honor_copper_keepouts: bool = False,
    pour_geometry: str = "auto",
    z_air_above_mm: float | None = None,
    z_air_below_mm: float | None = None,
    preflight: Optional[dict] = None,
    excitation_multiple: float | None = None,
    copper_conductivity_s_per_m: float | None = None,
    loss_tangent: float | str | None = None,
    dielectric_model: str = "constant_kappa",
    df_f0_hz: float | None = None,
    df_band_hz: tuple | None = None,
    n_poles: int = 8,
    sim_dir: Optional[str] = None,
    verbose: int = 0,
    refuse_never_decayed: bool = True,
    bodies: list | None = None,
    farfield_hz: list | None = None,
    pin_via_lines: bool = False,
) -> dict:
    """General full-wave S-parameters of a routed board via lumped ports.

    The generalization of :func:`simulate_microstrip` past a single straight
    line. Exports the *whole* board geometry to CSXCAD (every net drawn as real
    metal — :func:`export_to_csxcad`), floats it in an air box with absorbing
    boundaries on all six faces, meshes it with the general thirds-rule + λ/N
    mesher (:func:`build_general_mesh`; pass ``mesh_override`` to force extra
    lines), drops a vertical lumped port at each entry in ``ports``, excites
    ``driven_port``, runs the engine, and returns the driven column of the
    S-matrix (S\\ :sub:`i,driven`) plus the driven port's input impedance.

    Each port spec: ``{at: [x_mm, y_mm], width_mm, axis: "x"|"y", signal_layer?,
    ref_layer?, z0?}``, or ``{at, gap_mm, width_mm, direction, signal_layer?,
    z0?}`` for a port across a gap in one layer (a dipole, loop or slot; no
    reference plane) — ``axis`` is the transverse (width) direction, the
    in-plane defaults come from ``signal_layer`` / ``ref_layer``, ``z0`` is the
    port reference impedance (default 50 Ω). Full N×N matrices are a per-port
    excitation loop on the caller side (re-run with a different ``driven_port``).

    ``boundary`` defaults to ``"MUR"`` (1st-order absorbing) on all six faces:
    the exporter draws full-board copper that reaches the air-box walls, and
    **PML is numerically unstable where metal crosses it** (energy diverges
    instead of decaying) — MUR is stable with metal at the boundary, and the
    microstrip's confined fields barely reach the walls anyway. Choose
    ``"PML_8"`` only for genuinely radiating structures, and then give it real
    clearance (``air_margin_mm`` ≫ 8 cells) so no copper enters the PML.
    Under a ``PML_N`` boundary ``air_margin_mm`` is a floor (#185): the x/y
    air is widened to at least ``(N + 1)`` background cells
    (:func:`~.absorber.min_xy_air_mm`) so the absorber stays off the board,
    and ``mesh.xy_air_mm`` says what was asked and what was given.

    Returns ``{ok, n_ports, driven_port, freq_hz, s_db: {"S{i}{d}": [...]},
    s_deg: {...}, z_in_ohm: {re, im}, z_in_freq_ohm: {freq_hz, re, im}, mesh,
    geometry, engine_health, warnings}`` or ``{ok: False, error}``.
    ``engine_health`` is the parsed energy-decay trace from the engine log
    (:func:`~kicad_mcp.openems.health.run_engine_logged` — issue SR-288): check
    ``verdict`` (``"decayed"`` | ``"ringing"`` | ``"rising"`` |
    ``"under_integrated"``, plus the insufficient-evidence pair
    ``"coverage_unknown"`` | ``"undersampled"`` — SR-871) before trusting
    the S-parameters; ``"rising"`` is the measured MUR-instability signature
    and also lands in ``warnings``. **A run that ended at its peak energy is
    refused (SR-3499):** when the engine's last energy sample is within 0.5 dB
    of the largest it ever printed, with at least two samples taken after the
    excitation ended, the energy never decayed (or diverged) and the call
    returns ``{ok: False, refused: "energy_never_decayed", error,
    engine_health, sim_path}`` — no ``s_db``. A run that only stopped short of
    ``end_criteria`` (-30 dB where -40 was asked) is returned as before.

    **The z box (#103).** ``z_air_above_mm`` / ``z_air_below_mm`` default to
    at least 6 mm each (:func:`~.mesh.default_z_air_mm`; it was 2 mm / 0.5 mm
    on a thin laminate, where a ``PML_8`` absorber reached through the board).
    A box whose absorber is deeper than the z air it is given is refused
    before the engine starts: ``{ok: False, refused: "absorber_exceeds_air",
    error, absorber, mesh}``, the message stating the absorber's depth and the
    air on each offending face. ``mesh.absorber`` reports every face on a
    solve that runs; x/y air is widened to fit instead (#185, above).
    ``z_in_freq_ohm`` is the
    driven-port input impedance across the **full** (un-strided) frequency grid
    — use it to locate resonant poles (e.g. plane-pair cavity modes); the scalar
    ``z_in_ohm`` is just its mid-band sample. **Scope honesty:** validated on the microstrip
    known-answer (reproduces its 242 ps S21 phase + matched-line S11/S21); the
    lumped-port vertical discontinuity makes the reported ``z_in_ohm`` run a few
    Ω low, so trust the S-parameter phase/magnitude over the raw port Z. Dense /
    multi-GHz boards remain mesh-sensitive (use ``mesh_override``) — see
    ``design/phase_7c_openems_scope.md`` (D2).

    **Substrate loss is opt-in and OFF by default (SR-593).** Without
    ``loss_tangent`` the board is a lossless laminate: |S21| magnitudes,
    resonance depths, Q and anything derived from them are **upper bounds**,
    and ``loss_model.lossless`` says so. ``dielectric_model`` picks how tan δ
    is realized — ``"constant_kappa"`` (default) holds κ fixed so tan δ rolls
    as 1/f, ``"debye"`` is one pole, ``"djordjevic"`` stacks ``n_poles``
    relaxations across ``df_band_hz`` to hold it flat. Measured on the shipped
    coupon over 1-10 GHz (``design/openems_593_substrate_loss_2026-08-25.md``):
    constant-κ returns a frequency-**flat** α_d — +380 % against the flat-tan δ
    closed form at 1 GHz and −51 % at 10 GHz — while the 8-pole fit tracks it
    to ≤ 18 %. ``df_f0_hz`` is where (Dk, tan δ) are pinned and defaults to the
    swept band's centre (:func:`_band_centre_hz`), which for the antenna gate's
    0.55-1.45 f0 window is f0 itself. ``loss_model.tan_delta_profile`` reports
    what the run actually presented and its caveat is echoed in ``warnings``.

    **Workdir retention (SR-867).** ``sim_dir`` names a directory the engine
    artifacts are written to; it is *yours* and is never removed. Without one
    the solve runs in a temporary directory that is **removed when the call
    returns** — pass ``keep_sim_dir=True`` to keep that one instead. The
    result's ``sim_dir_kept`` says which happened, and ``sim_path`` is ``None``
    exactly when the directory was removed.

    ``bodies`` draws what surrounds the board (housing, battery, hand;
    :mod:`.bodies` is the spec), and grows the air box around it. The result's
    ``bodies`` says what was drawn. ``farfield_hz`` adds ``farfield``: gain and
    efficiency at each frequency, on this board (:mod:`.board_farfield`).
    ``pin_via_lines`` puts a mesh line through every via barrel that has none
    (:func:`~.mesh.pin_vias`) and gives the board's vias their width
    (:func:`~.mesh.widen_vias`); without it a via with no line is named in ``warnings``.
    """
    preflight_result = None
    if preflight is not None:
        # Issue SR-301: the opt-in pre-solve rasterized-connectivity gate —
        # a 40 s setup-only check on the exact mesh this solve would use
        # (four measured ~30 min SR-288 solves were burned on a short it
        # catches). ``preflight`` is {"signal_net": …, "ref_nets": […]}.
        from .diagnose import check_rasterized_connectivity

        if not preflight.get("signal_net"):
            return {"ok": False, "error":
                    "preflight needs {'signal_net': …} to grade connectivity"}
        preflight_result = check_rasterized_connectivity(
            pcb_path, preflight["signal_net"],
            ref_nets=tuple(preflight.get("ref_nets", ("GND",))),
            ports=ports, signal_layer=signal_layer, ref_layer=ref_layer,
            f_max_hz=f_max_hz, lambda_frac=lambda_frac,
            resolution_mm=resolution_mm, air_margin_mm=air_margin_mm,
            boundary=boundary, mesh_override=mesh_override,
            mesh_keep=mesh_keep, min_gap_mm=min_gap_mm, max_cells=max_cells,
            region_mm=region_mm, draw_pads=draw_pads,
            stitch_crop_nets=stitch_crop_nets,
            stitch_pitch_mm=stitch_pitch_mm)
        if not preflight_result.get("ok"):
            return preflight_result
        if not preflight_result["passed"]:
            return {"ok": False, "error":
                    "preflight rasterized-connectivity gate FAILED — "
                    "solving this setup would waste the run (see "
                    "preflight.bridges / preflight.ref_isolated / "
                    "preflight.ports_connected for where and why)",
                    "preflight": preflight_result}

    prep = _prepare_sim(
        pcb_path, ports, signal_layer=signal_layer, ref_layer=ref_layer,
        driven_port=driven_port, f_max_hz=f_max_hz, lambda_frac=lambda_frac,
        resolution_mm=resolution_mm, air_margin_mm=air_margin_mm,
        boundary=boundary, end_criteria=end_criteria,
        nr_timesteps=nr_timesteps, mesh_override=mesh_override,
        mesh_keep=mesh_keep, min_gap_mm=min_gap_mm, max_cells=max_cells,
        region_mm=region_mm, draw_pads=draw_pads,
        stitch_crop_nets=stitch_crop_nets, stitch_pitch_mm=stitch_pitch_mm,
        honor_copper_keepouts=honor_copper_keepouts,
        pour_geometry=pour_geometry,
        z_air_above_mm=z_air_above_mm, z_air_below_mm=z_air_below_mm,
        copper_conductivity_s_per_m=copper_conductivity_s_per_m,
        loss_tangent=loss_tangent, dielectric_model=dielectric_model,
        df_f0_hz=df_f0_hz if df_f0_hz is not None else _band_centre_hz(
            f_min_hz, f_max_hz),
        df_band_hz=df_band_hz, n_poles=n_poles, bodies=bodies,
        pin_via_lines=pin_via_lines)
    if not prep["ok"]:
        return prep
    model = prep["model"]
    resolved = prep["resolved"]
    FDTD = prep["fdtd"]
    port_objs = prep["port_objs"]
    mesh_summary = prep["mesh_summary"]
    eps_max = prep["eps_r_max"]

    nf2ff, refusal = open_farfield(
        FDTD, farfield_hz, boundary,
        window_hz=(f_min_hz if f_min_hz is not None else f_max_hz / 100.0, f_max_hz))
    if refusal is not None:
        return refusal

    path = sim_dir                    # owned by @manages_sim_workdir (SR-867)
    # Issue SR-288: run with the engine log captured + parsed — a clean exit
    # says nothing (four measured solar_charger traps all exited cleanly);
    # the energy-decay trace is the first-class health signal.
    from .health import (
        budget_timesteps,
        measure_excitation_timesteps,
        run_engine_logged,
    )
    # Issue SR-1095: a fixed timestep budget is chosen blind — the excitation's
    # length in timesteps depends on f_max AND the CFL timestep, and the
    # engine condemns a run that covers it < 3× as under_integrated. With
    # `excitation_multiple` set, ask the engine (setup_only) how long its
    # excitation is and raise the budget to cover it that many times.
    timestep_budget = None
    if excitation_multiple:
        probe = measure_excitation_timesteps(FDTD, path)
        timestep_budget = budget_timesteps(
            nr_timesteps, probe["excite_timesteps"], excitation_multiple)
        timestep_budget["excite_seconds"] = probe["excite_seconds"]
        if timestep_budget["raised"]:
            FDTD.SetNumberOfTimeSteps(timestep_budget["used"])
            nr_timesteps = timestep_budget["used"]
    engine_health = run_engine_logged(
        FDTD, path, end_criteria=end_criteria, nr_timesteps=nr_timesteps,
        verbose=verbose, refuse_never_decayed=refuse_never_decayed)

    f_min = f_min_hz if f_min_hz is not None else max(1e6, f_max_hz / 100.0)
    f = np.linspace(f_min, f_max_hz, n_freq)
    for p in port_objs:
        p.CalcPort(path, f, ref_impedance=resolved[driven_port]["R"])

    # SR-593: the loss the solve carried, and — for a lossy dielectric — the
    # tan δ the chosen model actually presented across the swept band. The
    # caveat also lands in `warnings`, because the default constant_kappa's
    # 1/f roll-off is a property of the ANSWER, not of the documentation.
    # SR-1613: the conductor model the ENGINE used — a sheet it cannot apply is PEC.
    loss_summary = effective_loss_model(model.summary.get("loss_model"),
                                        engine_health, sheet_census(model.csx))
    # SR-1182: `loss_tangent` may have arrived as the sentinel `"stackup"`, so
    # the effective value is whatever the export RESOLVED — never the argument.
    tan_d = loss_summary.get("loss_tangent")
    loss_summary["lossless"] = not (tan_d is not None and tan_d > 0)
    loss_caveat = None
    if tan_d is not None and tan_d > 0:
        profile = tan_delta_profile(
            eps_max, tan_d, dielectric_model=dielectric_model,
            f_eval_hz=loss_summary.get("f_eval_hz")
            or _band_centre_hz(f_min_hz, f_max_hz),
            f_min_hz=f_min, f_max_hz=f_max_hz,
            df_band_hz=df_band_hz, n_poles=n_poles)
        loss_summary["tan_delta_profile"] = profile
        loss_caveat = profile["caveat"]
        loss_summary["caveat"] = loss_caveat

    d = port_objs[driven_port]
    s_db, s_deg = port_s_params(port_objs, driven_port)

    # Driven-port input impedance Z_in = U_tot / I_tot.
    z_in = d.uf_tot / d.if_tot
    z_mid = z_in[len(z_in) // 2]
    # Last: the port terms at each far-field frequency overwrite its sweep.
    farfield = board_farfield(nf2ff, d, path, farfield_hz, model,
                              z_ref_ohm=resolved[driven_port]["R"])

    return {
        "ok": True,
        "n_ports": len(ports),
        "driven_port": driven_port,
        # SR-2197: exactly the `n_freq` points asked for. Until SR-2197 these three
        # were strided to ~60 points "for serialisation" while `n_freq` was
        # honoured only by `z_in_freq_ohm` — a 901-point request over
        # 2.0–6.5 GHz came back as 61 points on a 75 MHz grid, too coarse to
        # place a band edge, and nothing in the result said so.
        "n_freq": int(n_freq),
        "f_step_hz": (float(f[1] - f[0]) if n_freq > 1 else None),
        "freq_hz": [float(x) for x in f],
        "s_db": s_db,
        "s_deg": s_deg,
        "z_in_ohm": {"re": round(float(np.real(z_mid)), 3),
                     "im": round(float(np.imag(z_mid)), 3)},
        # Full-resolution driven-port Z_in(f) (un-strided, unlike ``freq_hz`` /
        # ``s_db``): resonant-peak location must not be quantization-limited.
        # Same "scope honesty" caveat as ``z_in_ohm`` — the lumped-port vertical
        # discontinuity offsets the |Z| magnitude a few Ω, but not the pole
        # *frequencies*, which is what the cavity study compares.
        "z_in_freq_ohm": {
            "freq_hz": [float(x) for x in f],
            "re": [float(v) for v in np.real(z_in)],
            "im": [float(v) for v in np.imag(z_in)],
        },
        "mesh": mesh_summary,
        "geometry": {"eps_r_max": round(eps_max, 4),
                     "board_bbox_mm": list(model.board_bbox_mm),
                     "copper_layers": list(model.layer_z_mm.keys())},
        # SR-593: what loss the solve actually carried. `lossless` here is a
        # first-class result, not an omission — an efficiency or bandwidth
        # number off a lossless solve is an upper bound and must say so.
        "loss_model": loss_summary,
        # SR-3305: whether the board's declared solder mask was drawn, and how.
        "solder_mask": model.summary.get("solder_mask"),
        "bodies": model.summary.get("bodies"),      # None = free space
        # #636: board copper no stage drew; also one line per kind in `warnings`.
        "omitted_copper": model.summary.get("omitted_copper"),
        **({"farfield": farfield} if farfield else {}),
        "engine_health": engine_health,
        # SR-1095: how the run length was chosen (None = the requested budget,
        # unmeasured). `raised` says the excitation probe lengthened the run.
        "timestep_budget": timestep_budget,
        **({"preflight": preflight_result} if preflight_result else {}),
        "warnings": (model.warnings
                     + ([loss_caveat] if loss_caveat else [])
                     + fallback_warnings(loss_summary)
                     + ([f"engine health: {engine_health['verdict']} "
                         f"(final {engine_health.get('final_energy_db')} dB, "
                         f"tail {engine_health.get('tail_slope_db')} dB, "
                         f"excite {engine_health.get('excite_timesteps')} of "
                         f"{engine_health.get('last_timestep')} timesteps) — "
                         "do not trust these S-parameters"]
                        if engine_health.get("healthy") is False else [])
                     + (["engine energy rising post-excitation — verify "
                         "S-parameter passivity before trusting (marginal "
                         "MUR on resonant structures does this while the "
                         "poles stay accurate)"]
                        if engine_health.get("verdict") == "rising" else [])),
        "sim_path": path,
    }
