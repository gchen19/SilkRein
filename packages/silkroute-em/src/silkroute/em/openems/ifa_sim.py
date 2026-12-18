"""One IFA solve: substrate material, the CSX build, far field, loss model, ``simulate_ifa`` and
its control checks.

Split out of :mod:`ifa` (SR-1834); re-exported there.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from .debye import DIELECTRIC_MODELS
from .farfield import (
    ANTENNA_BC,
    MM_TO_M,
    farfield_metrics,
    lambda0_mm,
    min_air_margin_mm,
    pattern_cut,
    port_terms_at,
)
from .ifa_coverage import (
    band_coverage_check,
    coverage_of_resonance,
    single_frequency_note,
)
from .ifa_geometry import (
    IFA_DIRECTIVITY_DBI_RANGE,
    IFA_EDGE_CLEARANCE_MM,
    IFA_ETA_RAD_FLOOR,
    IFA_ETA_RAD_FLOOR_LOSSY,
    _feed_basis,
    _feed_width_mm,
    _ifa_layout,
    _meander_hidden_mm,
    ifa_dimensions_mm,
    meander_arm_mm,
)
from .run_health import run_health_check
from .workdir import manages_sim_workdir

_EPS0 = 8.854187817620389e-12


def _substrate_material(csx, *, eps_r: float, loss_tangent: float | None,
                        dielectric_model: str, f_eval_hz: float | None,
                        df_band_hz: tuple | None, n_poles: int):
    """The antenna substrate as a CSXCAD material — lossless or lossy (SR-593).

    Same three models the microstrip/board paths carry
    (:data:`~.debye.DIELECTRIC_MODELS`), pinned at ``f_eval_hz`` (the antenna's
    f0, not a 5 GHz default): ``"constant_kappa"`` holds κ fixed so tan δ rolls
    as 1/f, ``"debye"`` is the single-pole fit, ``"djordjevic"`` the multi-pole
    wideband fit that holds tan δ flat the way a laminate datasheet specifies
    it. ``"constant_kappa"`` stays the default here — the models are matched
    exactly at f0 and an antenna's window is only ±45 % — but ⚠ agreeing on
    tan δ is not the same as agreeing on the answer: measured 4 points of
    η_rad apart on the SR-744 fold (SR-1183).
    """
    from .debye import (
        DIELECTRIC_MODELS,
        attach_debye_material,
        debye_params_from_dk_df,
        djordjevic_sarkar_params,
        resolve_df_band,
    )

    if dielectric_model not in DIELECTRIC_MODELS:
        msg = (f"dielectric_model must be one of "
               f"{', '.join(repr(m) for m in DIELECTRIC_MODELS)}, "
               f"got {dielectric_model!r}")
        raise ValueError(msg)
    if not (loss_tangent and loss_tangent > 0):
        return csx.AddMaterial("substrate", epsilon=eps_r)
    if f_eval_hz is None or f_eval_hz <= 0:
        msg = ("a lossy substrate needs f_eval_hz > 0 to pin (Dk, tan δ) — "
               "pass the antenna's f0")
        raise ValueError(msg)
    if dielectric_model == "debye":
        return attach_debye_material(
            csx, "substrate", debye_params_from_dk_df(eps_r, loss_tangent,
                                                      f_eval_hz))
    if dielectric_model == "djordjevic":
        lo, hi = resolve_df_band(df_band_hz, f_eval_hz)
        return attach_debye_material(
            csx, "substrate",
            djordjevic_sarkar_params(eps_r, loss_tangent, lo, hi,
                                     n_poles=n_poles))
    kappa = 2.0 * math.pi * f_eval_hz * _EPS0 * eps_r * loss_tangent
    return csx.AddMaterial("substrate", epsilon=eps_r, kappa=kappa)


def _build_ifa(fdtd, csx, dims: dict, lay: dict, *, eps_r: float, h_mm: float,
               res_fine: float, res_bg: float, margin: float,
               loss_tangent: float | None = None,
               dielectric_model: str = "constant_kappa",
               f_eval_hz: float | None = None,
               df_band_hz: tuple | None = None,
               n_poles: int = 8,
               copper_conductivity_s_per_m: float | None = None,
               copper_thickness_mm: float = 0.035,
               mesher: str = "tuner", mask=None) -> tuple:
    """Emit the IFA into a CSXCAD structure + mesh it. Returns ``(port,)``.

    ``mesher`` (SR-2206) picks who grids the copper: ``"tuner"`` is this rig's
    own mesh (edge lines ON the copper edges, four z-lines through the
    laminate, air graded from ``res_bg``); ``"gate"`` is the SR-767 verdict
    rig's :func:`~.mesh.build_general_mesh` on the SAME geometry — thirds-
    rule straddle lines on every edge, the 35 µm foil lines the exported
    stack carries (so z grades from 0.035 mm at both sheets), air graded
    from ``res_fine``. MEASURED at the verdict cell on the SR-2201 eval
    boards: the gate mesher reads the same copper −0.6 % (2.44 GHz) /
    −1.5 % (5.5 GHz) below the tuner mesher, so a polish that claims the
    verdict rig has to mesh like it, not just at its cell.

    Every conductor here is a **zero-thickness sheet**, so every plane it lives
    on is snapped to its exact coordinate after smoothing
    (:func:`~.mesh.snap_lines_to`). Skipping that is not a small error: SR-583
    lost an entire patch radiator to 2.9e-15 mm of ``SmoothMeshLines`` drift,
    silently, and the run stayed clean.
    """
    from .ports import add_lumped_port

    mesh = csx.GetGrid()
    mesh.SetDeltaUnit(1e-3)

    # Substrate: lossless unless the caller declared a loss tangent (SR-593).
    # A lossless laminate is not a neutral default — it makes every radiation
    # efficiency an upper bound, which is why the knob is here and reported.
    sub = _substrate_material(
        csx, eps_r=eps_r, loss_tangent=loss_tangent,
        dielectric_model=dielectric_model, f_eval_hz=f_eval_hz,
        df_band_hz=df_band_hz, n_poles=n_poles)
    sub.AddBox([0.0, 0.0, 0.0],
               [lay["board_l_mm"], lay["board_w_mm"], h_mm], priority=0)

    # SR-1181: the radiator was PEC unconditionally, so even a lossy-substrate
    # η_rad stayed an upper bound. A meandered sub-GHz IFA is the WORST case for
    # that: SR-744 measured 2.5-4.5 Ω radiation resistance on straight 868 MHz
    # arms, so η_rad = R_rad/(R_rad + R_loss) is at its most sensitive exactly
    # where the rig claimed perfect copper — and a fold multiplies conductor
    # length while keeping the trace narrow (α_c ∝ 1/w).
    #
    # Same contract as `export_to_csxcad` and `simulate_microstrip`, which have
    # carried this since Phase 7c D1: σ set → `AddConductingSheet` (2-D
    # skin-effect); σ None → `AddMetal` (PEC), so every existing caller is
    # byte-identical. `AddConductingSheet` thickness is METRES — CSXCAD bypasses
    # the grid unit for that one parameter.
    #
    # The conductors stay ZERO-THICKNESS SHEETS geometrically (SR-583: they are
    # snapped to their exact plane after smoothing or the radiator vanishes);
    # `thickness` here is the skin-effect model's parameter, not the geometry.
    def _conductor(name: str):
        if copper_conductivity_s_per_m:
            return csx.AddConductingSheet(
                name, conductivity=float(copper_conductivity_s_per_m),
                thickness=copper_thickness_mm * 1e-3,
            )
        return csx.AddMetal(name)

    top = _conductor("ifa")
    for x1, y1, x2, y2 in lay["arm_rects"]:
        top.AddBox([x1, y1, h_mm], [x2, y2, h_mm], priority=10)
    for key in ("short", "feed_ms", "feed_tap"):
        x1, y1, x2, y2 = lay[key]
        top.AddBox([x1, y1, h_mm], [x2, y2, h_mm], priority=10)

    gnd = _conductor("ground")
    gx1, gy1, gx2, gy2 = lay["ground"]
    gnd.AddBox([gx1, gy1, 0.0], [gx2, gy2, 0.0], priority=10)

    # The short's via wall: a real 3-D conductor top→bottom. Modelled as a
    # solid wall rather than a round barrel because at 2.45 GHz a 0.6 mm
    # feature is 0.005 λ — its shape cannot matter, only that it connects.
    via = _conductor("short_via")
    vx1, vy1, vx2, vy2 = lay["short_via"]
    via.AddBox([vx1, vy1, 0.0], [vx2, vy2, h_mm], priority=10)

    # SR-3305: the declared solder mask, homogenised into the first cell outside
    # each face — the gate mesh's 35 um foil cell, or a cell as tall as this
    # rig's own laminate cells (no cell smaller than the rig already has).
    coat_cell = _GateMeshShim.FOIL_MM if mesher == "gate" else h_mm / 3.0
    if mask is not None:
        _coat_ifa(csx, lay, mask, h_mm=h_mm, cell_mm=coat_cell)

    if mesher == "gate":
        _gate_mesh(mesh, lay, eps_r=eps_r, h_mm=h_mm, res_fine=res_fine,
                   res_bg=res_bg, margin=margin)
    elif mesher == "tuner":
        _tuner_mesh(mesh, lay, h_mm=h_mm, res_fine=res_fine, res_bg=res_bg,
                    margin=margin,
                    coat_cell=coat_cell if mask is not None else None)
    else:
        msg = f"mesher must be 'tuner' or 'gate', got {mesher!r}"
        raise ValueError(msg)
    # after the mesh, ON its lines: the excitation is an exact inside test (SR-3348)
    port = add_lumped_port(
        fdtd, 1, at=lay["port_at"], width_mm=lay["feed_width_mm"], axis="x",
        z_bottom=0.0, z_top=h_mm, R=50.0, excite=True,
        snap_to={ax: mesh.GetLines(ax) for ax in ("x", "y")})
    return (port,)


def _ifa_edges(lay: dict) -> dict:
    """Every rectangle edge of the IFA rig, and the port's faces drawn ON them
    where they meet one within 1e-7 mm (SR-3348) — what both meshers force."""
    from .ports import lumped_port_box
    xs: set[float] = set()
    ys: set[float] = set()
    rects = list(lay["arm_rects"]) + [
        lay[k] for k in ("short", "feed_ms", "feed_tap", "ground", "short_via")]
    for x1, y1, x2, y2 in rects:
        xs.update((x1, x2))
        ys.update((y1, y2))
    start, stop = lumped_port_box(lay["port_at"], lay["feed_width_mm"], "x", 0.0, 0.0,
                                  snap_to={"x": xs, "y": ys})
    xs.update((start[0], stop[0]))
    ys.add(start[1])
    return {"x": xs, "y": ys}


def _tuner_mesh(mesh, lay: dict, *, h_mm: float, res_fine: float, res_bg: float,
                margin: float, coat_cell: float | None = None) -> None:
    """The tuner's own mesh: every copper edge forced, fine over the antenna,
    graded out to the PML, every edge and sheet plane snapped (SR-583).
    ``coat_cell`` (SR-3305) adds the solder-mask coat's cell on each face."""
    from .mesh import merge_close_lines, snap_lines_to

    # In-plane mesh: every copper edge forced, fine over the antenna, graded
    # out to the PML. The thirds rule is not used here — these are 2-D sheets
    # and SR-583 measured it makes no difference to whether they are kept; edge
    # lines plus a fine local pitch is what the geometry needs.
    forced = _ifa_edges(lay)

    for ax, lo, hi in (("x", 0.0, lay["board_l_mm"]),
                       ("y", 0.0, lay["board_w_mm"])):
        # Sliver guard (SR-288) BEFORE any smoothing: forced lines come from
        # independent rectangles and any pair closer than the tolerance would
        # be graded into a chain of sub-micron cells, collapsing the global
        # CFL timestep. Merging first means `vals` is also what we snap to,
        # so the two passes cannot disagree about where an edge is.
        vals = list(merge_close_lines(sorted(forced[ax] | {lo, hi}),
                                      res_fine / 20.0))
        mesh.AddLine(ax, vals)
        mesh.SmoothMeshLines(ax, res_fine, 1.3)
        mesh.AddLine(ax, [lo - margin, hi + margin])
        mesh.SmoothMeshLines(ax, res_bg, 1.5)
        snap_lines_to(mesh, ax, vals)

    mesh.AddLine("z", list(np.linspace(0.0, h_mm, 4)))
    if coat_cell is not None:                 # the coat's cells (SR-3305)
        mesh.AddLine("z", [-coat_cell, h_mm + coat_cell])
    mesh.AddLine("z", [-margin, h_mm + margin])
    mesh.SmoothMeshLines("z", res_bg, 1.5)
    snap_lines_to(mesh, "z", [0.0, h_mm])


def _coat_ifa(csx, lay: dict, mask, *, h_mm: float, cell_mm: float) -> None:
    """The declared solder mask on both faces of the tuner's board (SR-3305):
    over the laminate everywhere, and over every sheet of copper — the arm,
    the short and the feed on top, the counterpoise underneath. The emitted
    board opens the mask nowhere (:func:`~.ifa_geometry.emit_ifa_board`)."""
    from .mask_coat import paint_sheet_rig
    board = (0.0, 0.0, lay["board_l_mm"], lay["board_w_mm"])
    top = [*lay["arm_rects"], *(lay[k] for k in ("short", "feed_ms", "feed_tap"))]
    paint_sheet_rig(csx, np, mask, layer="F.Cu", z_face=h_mm, sign=1,
                    cell_mm=cell_mm, board=board, copper_rects=top)
    paint_sheet_rig(csx, np, mask, layer="B.Cu", z_face=0.0, sign=-1,
                    cell_mm=cell_mm, board=board, copper_rects=[lay["ground"]])


def _counterpoise_check(layout: dict, gnd_width_mm: float) -> dict:
    """``counterpoise_as_declared`` (SR-2194): the board edge is the declared
    one, never widened, and the ground spans it less exactly the recorded
    copper-to-edge inset on each side (SR-3396) — the inset is stated in the
    detail, not folded silently into "as declared"."""
    bl = float(layout["board_l_mm"])
    gx1, gy1, gx2, gy2 = (float(v) for v in layout["ground"])
    c = float(layout.get("ground_inset_mm", 0.0))
    same = (abs(bl - gnd_width_mm) <= 1e-6 and abs(gx1 - c) <= 1e-6
            and abs(gx2 - (gnd_width_mm - c)) <= 1e-6)
    inset = (f", inset {c:g} mm from the board edge on its three outer "
             f"sides for copper-to-edge clearance" if c else "")
    return {
        "name": "counterpoise_as_declared",
        "pass": same,
        "detail": (f"ground plane {gx2 - gx1:.3f} x {gy2 - gy1:.3f} mm"
                   f"{inset} on a {bl:.3f} mm board edge, declared "
                   f"gnd_width_mm={gnd_width_mm:g}"
                   + ("" if same else
                      " — the board grew to fit the arm, so this solve is "
                      "of a different counterpoise than the brief "
                      "declared"))}


class _GateMeshShim:
    """What :func:`~.mesh.build_general_mesh` reads off an
    :class:`~.export.ExportedModel`, for the tuner's own geometry (SR-2206).

    The copper layers are declared 35 µm thick OUTSIDE the laminate — B.Cu
    at ``(-0.035, 0)``, F.Cu at ``(h, h+0.035)`` — exactly where the
    exporter's z-stack puts the foils around its sheets, so the general
    mesher grades z from the foil lines the way it does on an exported
    board. The sheets themselves stay at ``0`` and ``h``.
    """

    FOIL_MM = 0.035

    def __init__(self, lay: dict, *, eps_r: float, h_mm: float):
        edges = _ifa_edges(lay)
        self.metal_edges_x = sorted(edges["x"])
        self.metal_edges_y = sorted(edges["y"])
        self.board_bbox_mm = (0.0, 0.0, lay["board_l_mm"], lay["board_w_mm"])
        self.layer_z_mm = {"B.Cu": (-self.FOIL_MM, 0.0),
                           "F.Cu": (h_mm, h_mm + self.FOIL_MM)}
        self.dielectrics = [(eps_r, 0.0, h_mm)]
        self.copper_sheet_z_mm = {"B.Cu": 0.0, "F.Cu": h_mm}


def _gate_mesh(mesh, lay: dict, *, eps_r: float, h_mm: float,
               res_fine: float, res_bg: float, margin: float) -> dict:
    """Mesh the tuner's geometry the way the SR-767 gate meshes an exported
    board (SR-2206): same function, same knobs, same port and sheet snaps."""
    from .antenna_gate import RECIPE_DEFAULTS
    from .mesh import build_general_mesh, snap_lines_to
    px, py = lay["port_at"]
    summary = build_general_mesh(
        mesh, _GateMeshShim(lay, eps_r=eps_r, h_mm=h_mm),
        resolution_mm=res_fine, air_margin_mm=margin,
        keep_lines={"x": [px], "y": [py], "z": []},
        res_bg_mm=res_bg, z_air_above_mm=margin, z_air_below_mm=margin,
        min_gap_mm=RECIPE_DEFAULTS["min_gap_mm"],
        max_cells=RECIPE_DEFAULTS["max_cells"])
    # 2-D sheets off their z line are dropped (SR-583): the gate snaps too.
    summary["sheet_z_snap"] = snap_lines_to(mesh, "z", [0.0, h_mm])
    return summary


def _resolved_dims(*, f0_hz: float, eps_r: float, h_mm: float,
                   height_mm: float, trace_width_mm: float, feed_frac: float,
                   arm_mm: float | None, feed_arc_mm: float | None) -> dict:
    """The synthesized dimensions with the caller's two overrides applied.

    ``arm_mm`` is the knob :func:`tune_ifa` turns. ``feed_arc_mm`` requests the
    tap at an ARC LENGTH along the conductor instead of at ``feed_frac × arm``
    (SR-1047) — `_ifa_layout` snaps it to reachable copper exactly as it would
    the ``feed_frac`` request, so a held tap stays on the segment it was built
    on while the arm moves under it.
    """
    dims = ifa_dimensions_mm(f0_hz, eps_r, h_mm, height_mm=height_mm,
                             trace_width_mm=trace_width_mm,
                             feed_frac=feed_frac)
    if arm_mm is not None:
        dims = {**dims, "arm_mm": round(float(arm_mm), 4),
                "feed_offset_mm": round(feed_frac * float(arm_mm), 4),
                "total_length_mm": round(float(arm_mm) + height_mm, 4)}
    if feed_arc_mm is not None:
        dims = {**dims, "feed_offset_mm": round(float(feed_arc_mm), 4)}
    return dims


def _ifa_farfield(nf2ff, port, path: str, *, f0_hz: float, resonance: dict,
                  s11: float, p_inc: float, centre: list, n_theta: int,
                  n_phi: int, at_resonance: bool, verbose: int) -> dict:
    """The far field, and *at which frequency* it was evaluated (issue SR-1183).

    ``CalcNF2FF`` transforms the recorded near-field dumps at whatever
    frequencies it is asked for, so the choice is free of solve cost but is not
    free of meaning: on a detuned antenna, f0 and the measured resonance are
    different operating points and their efficiencies differ. SR-1183 measured
    two lossy substrate models 4 points of η_rad apart on the same geometry
    while their resonances sat 2 sweep bins apart — a confounder that only
    exists because everything was reported at a common f0.

    ``metrics`` stays at f0 (the contract every caller already has).
    ``at_resonance`` adds the twin at ``resonance["f_res_hz"]``, with the port
    terms re-read **at that frequency** (:func:`~.farfield.port_terms_at`) —
    dividing a resonance-point pattern by f0's accepted power is exactly the
    mixing this exists to avoid. It is opt-in because the NF2FF transform, not
    the solve, is what it costs, and the tuner runs this 5-8 times.
    """
    theta = np.linspace(0.0, 180.0, n_theta)
    phi = np.linspace(0.0, 360.0, n_phi)
    ctr = [c * MM_TO_M for c in centre]
    f_res = float(resonance.get("f_res_hz") or 0.0)
    detune_pct = resonance.get("detuning_pct")
    want_res = bool(at_resonance and f_res > 0
                    and abs(f_res - f0_hz) > 1e-9 * f0_hz)

    freqs = [f0_hz] + ([f_res] if want_res else [])
    ff = nf2ff.CalcNF2FF(path, np.array(freqs), theta, phi, center=ctr,
                         verbose=verbose)
    # SR-2504: |Γ| beside the pattern it scales — `total_efficiency` and
    # `mismatch_efficiency` in each block are read at that block's frequency.
    m0 = farfield_metrics(ff, freq_index=0, p_incident_w=p_inc, s11_lin=s11)
    m0["s11_lin"] = round(float(s11), 6)
    out = {
        "metrics": m0,
        "e_plane": pattern_cut(ff, freq_index=0, phi_deg=0.0),   # along the arm
        "h_plane": pattern_cut(ff, freq_index=0, phi_deg=90.0),  # across it
        "farfield_at": {"freq_hz": f0_hz, "is_resonance": not want_res,
                        "detuning_pct": detune_pct},
    }
    if not want_res:
        return out
    # Port terms AT f_res — not f0's, which is the whole point.
    s11_res, p_inc_res = port_terms_at(port, path, f_res)
    at = farfield_metrics(ff, freq_index=1, p_incident_w=p_inc_res,
                          s11_lin=s11_res)
    at["freq_hz"] = f_res
    at["s11_lin"] = round(s11_res, 6)
    out["metrics_at_resonance"] = at
    return out


def _ifa_loss_model(*, eps_r: float, loss_tangent: float | None,
                    dielectric_model: str, f0_hz: float, band_span: float,
                    df_band_hz: tuple | None, n_poles: int,
                    copper_conductivity_s_per_m: float | None = None,
                    copper_thickness_mm: float = 0.035) -> dict:
    """What laminate a solve ran on, said out loud (SR-593).

    ``lossless: True`` is a first-class result, not an omission: every
    efficiency and bandwidth off a lossless solve is an upper bound, and the
    SR-744 coarse fold measured the gap at **13 points of η_rad** (0.9987 →
    0.8700 on FR4 tan δ 0.02) with realized gain 0.827 → 0.389 dBi. For a
    lossy run the profile also says what tan δ the model actually held across
    the ``band_span`` sweep, since all three match only at f0.
    """
    lossy = bool(loss_tangent and loss_tangent > 0)
    # SR-1181: the conductor is the OTHER loss term, and it was neither modelled
    # nor reported. Both are named separately so a reader can attribute the
    # bound instead of guessing which half is missing — on the shipped coupon
    # the closed form puts conductor loss ABOVE dielectric at 1 GHz (6.51 vs
    # 2.98 dB/m), so "lossless copper" is not the small caveat.
    pec = not (copper_conductivity_s_per_m and copper_conductivity_s_per_m > 0)
    out: dict = {"lossless": not lossy, "loss_tangent": loss_tangent,
                 "dielectric_model": dielectric_model if lossy else None,
                 "f_eval_hz": f0_hz if lossy else None,
                 "pec_conductor": pec,
                 "copper_conductivity_s_per_m": (
                     None if pec else float(copper_conductivity_s_per_m)),
                 "copper_thickness_mm": None if pec else copper_thickness_mm}
    bounds = []
    if not lossy:
        bounds.append("substrate (no loss_tangent declared)")
    if pec:
        bounds.append("conductor (PEC — no copper_conductivity_s_per_m)")
    if bounds:
        out["caveat"] = (
            "lossless " + " and ".join(bounds)
            + ": radiation_efficiency and bandwidth are UPPER BOUNDS")
    if not lossy:
        return out
    from .debye import tan_delta_profile
    out["tan_delta_profile"] = tan_delta_profile(
        eps_r, loss_tangent, dielectric_model=dielectric_model,
        f_eval_hz=f0_hz, f_min_hz=f0_hz * (1.0 - band_span),
        f_max_hz=f0_hz * (1.0 + band_span), df_band_hz=df_band_hz,
        n_poles=n_poles)
    # SR-1181: APPEND, do not overwrite. A lossy-substrate run with PEC copper
    # still has an upper-bound caveat to make, and clobbering it here is how
    # the conductor half stayed invisible for a reader who had done the
    # substrate half correctly.
    profile_caveat = out["tan_delta_profile"]["caveat"]
    prior = out.get("caveat")
    out["caveat"] = f"{prior} | {profile_caveat}" if prior else profile_caveat
    return out


@manages_sim_workdir("kicad_mcp_ifa_")
def simulate_ifa(
    *,
    f0_hz: float = 2.45e9,
    eps_r: float = 4.4,
    h_mm: float = 0.8,
    height_mm: float = 5.0,
    trace_width_mm: float = 0.6,
    feed_frac: float = 0.25,
    feed_arc_mm: float | None = None,
    track_hz: float | None = None,
    arm_mm: float | None = None,
    meander: dict | None = None,
    gnd_len_mm: float = 30.0,
    gnd_width_mm: float = 40.0,
    edge_gap_mm: float = 1.0,
    edge_clearance_mm: float = IFA_EDGE_CLEARANCE_MM,
    antenna_depth_max_mm: float | None = None,
    res_fine_mm: float | None = None,
    lambda_frac: int = 30,
    air_margin_frac: float = 0.25,
    end_criteria: float = 1e-5,
    nr_timesteps: int = 60000,
    excitation_multiple: float | None = 3.0,
    n_theta: int = 91,
    n_phi: int = 73,
    band_span: float = 0.4,
    n_band: int = 201,
    band_trace: bool = False,
    loss_tangent: float | None = None,
    dielectric_model: str = "constant_kappa",
    df_band_hz: tuple | None = None,
    n_poles: int = 8,
    copper_conductivity_s_per_m: float | None = None,
    copper_thickness_mm: float = 0.035,
    mesher: str = "tuner",
    farfield_at_resonance: bool = False,
    band_hz: tuple | None = None,
    s11_max_db: float | None = None,
    solder_mask: dict | bool | str | None = None,
    fab_profile: str | None = None,
    sim_dir: str | None = None,
    verbose: int = 0,
) -> dict:
    """One FDTD solve of a synthesized IFA: resonance + far field.

    ``solder_mask`` (SR-3305) declares the board's solder mask —
    ``{"thickness_mm", "epsilon_r"[, "over_laminate_mm"]}``, the figures a
    stackup's ``F.Mask`` / ``B.Mask`` carry. The rig then has the coat on both
    faces (:mod:`.mask_coat`: over the laminate and over all the copper, the
    antenna included — the emitted board opens the mask nowhere), the feed is
    the width that reads 50 Ω under it (``setup["feed_width_basis"]``), and
    ``emit_ifa_board`` writes the mask into the board's stackup.

    Left at ``None`` the mask follows ``fab_profile`` (SR-3500,
    :func:`silkroute.core.authoring.mask_default.choose_mask`): a
    ``list_fab_profiles`` key gives that fab's PUBLISHED coat (JLCPCB:
    0.01524 / 3.8 / 0.03048 over the laminate); with no profile, or one whose
    fab publishes no coat, the solve is bare copper on a board that declares
    no mask and ``warnings`` says so. ``solder_mask=False`` states bare copper
    and is not warned about. ``solder_mask_basis`` records which it was.

    ``arm_mm`` overrides the synthesized arm — that is the knob
    :func:`tune_ifa` turns. Everything else describes the board.

    ``feed_arc_mm`` requests the tap at an ARC LENGTH along the conductor
    instead of at ``feed_frac × arm`` (SR-1047). On a folded arm the tap is
    snapped to reachable copper, and ``feed_frac × arm`` can sit dead between
    two reachable segments — MEASURED on the 4-limb 2.45 GHz fold: the
    request lands 3.81 mm from BOTH, so a 5 µm change of arm flips the built
    tap between 1.8 mm and 9.4 mm and the resonance by ~5 %. The arm loop
    passes the tap it built last time so the arm↔f law is fitted at one tap.
    The snap, and the move it made, are still reported in ``layout``.

    ``edge_clearance_mm`` (SR-3396): the counterpoise's three outer sides sit
    this far in from the board edge — the copper KiCad's DRC passes and its
    refill keeps, so the solve is of the ground that ships. Pass the
    project's ``min_copper_edge_clearance``; the default is KiCad's 0.5 mm.
    ``layout["ground_inset_mm"]`` records it.

    ``excitation_multiple`` (SR-1157, the SR-1095 machinery on this rig): a
    ``setup_only`` probe reads the engine's measured excitation length and
    raises ``nr_timesteps`` to cover it that many times (3 = the engine's
    own coverage rule; ``None`` restores the blind fixed budget). The
    result's ``timestep_budget`` says what happened, and the tuning loops
    refuse to fit their laws on an ``under_integrated``/``rising`` solve.

    ``track_hz`` makes the resonance detector pick the feature nearest that
    frequency instead of running its cold-start ladder (SR-1056) — the arm loop
    passes where its own law predicted the resonance, so one solve's poorly
    matched dip cannot be swapped for a crossing 25 % away. ``resonance``
    carries ``candidates`` and ``tracked`` either way.

    ``farfield_at_resonance`` (SR-1183) also evaluates the pattern at the
    **measured** ``resonance.f_res_hz``, with the port terms re-read there, and
    returns it as ``metrics_at_resonance``. ``metrics`` stays at f0 either way,
    and ``farfield_at`` says which frequency it came from and how far that is
    from resonance — on a detuned antenna those are different operating points,
    and comparing two runs whose resonances differ compares two questions.
    Opt-in because the NF2FF transform is what it costs and the tuner runs this
    5-8 times.

    ``band_hz`` / ``s11_max_db`` (SR-2192) declare the brief's band and bar;
    ``resonance.coverage`` then reports the covered / uncovered spans of that
    band from this solve's own sweep. Both ``None`` still yields the block,
    with the edges at −10 dB around f0 and no band fraction. A declared band
    is also GRADED (SR-2649): ``control.checks`` gains ``band_covered_at_bar``
    (every in-band point at the bar — −10 dB unless ``s11_max_db`` says
    otherwise, where ``openems_antenna_gate`` defaults to −6 dB), because
    ``matched_at_f0`` grades f0 alone and passes a resonance outside the band
    on its skirt. No band, no band check — ``matched_at_f0`` says so.

    Returns ``{ok, dims, layout, resonance, metrics, farfield_at, e_plane,
    h_plane, control, setup, engine_health, loss_model, sim_path}`` (plus
    ``metrics_at_resonance`` when asked). ``resonance`` is the **cheap gate**:
    read it before the far field. A flat ``|S11|`` means the structure is not
    resonating at all, and no far-field number from such a run means anything —
    SR-583 spent a debugging pass on exactly that confusion.

    Defaults are FR4 (ε_r 4.4, 0.8 mm) rather than the patch control's Rogers,
    because unlike the patch this rig has **no closed-form answer to protect**:
    its acceptance is a measured match and a scaling law, both of which are
    substrate-agnostic. FR4 is what an IFA is actually built on.

    **Substrate loss (SR-593).** ``loss_tangent`` is opt-in and the substrate is
    **lossless without it** — which is not a neutral default: a lossless
    laminate makes ``radiation_efficiency`` an *upper bound*, and on FR4 the
    real number is materially lower. ``dielectric_model`` picks how tan δ is
    realized (``"constant_kappa"`` | ``"debye"`` | ``"djordjevic"``; see
    :mod:`kicad_mcp.openems.debye`) and is pinned at **f0**, not at a 5 GHz
    default. ``"constant_kappa"`` remains the default here because an antenna's
    ±45 % window is where its 1/f roll-off hurts least (82 % worst-case tan δ
    error against 400 % over a decade) — ⚠ but that is a compatibility default,
    NOT a measured no-op: on the SR-744 fold the two lossy models came back 4
    points of η_rad and 0.30 dB apart (0.870 vs 0.829), a gap their tan δ at
    the operating point does not explain (issue SR-1183). Declare
    ``"djordjevic"`` when an efficiency number is going to be quoted. The
    result's ``loss_model`` says which was used and what tan δ it
    actually presented across the sweep, and ``metrics.lossless_substrate``
    flags the far-field numbers so a reader cannot mistake an upper bound for
    a number.

    **Conductor loss (SR-1181).** ``copper_conductivity_s_per_m`` is the other
    half, also opt-in: set it (IACS copper is ``5.8e7``) and the arm, ground
    and short-via become ``AddConductingSheet`` 2-D skin-effect conductors of
    ``copper_thickness_mm``; leave it ``None`` and they stay PEC, so every
    pre-SR-1181 caller is unchanged. Until it is set a lossy-SUBSTRATE
    ``radiation_efficiency`` is still an upper bound — and on a meandered
    sub-GHz arm that is the larger omission, since η_rad = R_rad/(R_rad +
    R_loss) and SR-744 measured R_rad at only 2.5-4.5 Ω. Both terms are named
    separately in ``loss_model`` (``lossless`` / ``pec_conductor``) so a reader
    can attribute the bound instead of guessing which half is missing.

    **Workdir retention (SR-867).** ``sim_dir`` names a directory the engine
    artifacts are written to; it is *yours* and is never removed. Without one
    the solve runs in a temporary directory that is **removed when the call
    returns** — pass ``keep_sim_dir=True`` to keep that one instead. The
    result's ``sim_dir_kept`` says which happened, and ``sim_path`` is ``None``
    exactly when the directory was removed.
    """
    try:
        from CSXCAD import ContinuousStructure
        from openEMS import openEMS
    except ImportError as exc:                       # pragma: no cover
        return {"ok": False, "error": f"openEMS bindings unavailable: {exc}"}

    if dielectric_model not in DIELECTRIC_MODELS:
        # Up front, not inside `_build_ifa`: the arm loop reads a raised
        # ValueError as "this geometry is unbuildable" and would misreport a
        # typo'd model name as a refused fold.
        return {"ok": False, "error":
                f"dielectric_model must be one of "
                f"{', '.join(repr(m) for m in DIELECTRIC_MODELS)}, "
                f"got {dielectric_model!r}"}

    from silkroute.core.authoring.mask_default import choose_mask
    try:                 # up front, for the same reason as the model name
        mask_choice = choose_mask(solder_mask, fab_profile)       # SR-3500
    except (TypeError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    mask = mask_choice.mask

    from .farfield import _port_resonance

    dims = _resolved_dims(f0_hz=f0_hz, eps_r=eps_r, h_mm=h_mm,
                          height_mm=height_mm, trace_width_mm=trace_width_mm,
                          feed_frac=feed_frac, arm_mm=arm_mm,
                          feed_arc_mm=feed_arc_mm)

    lam = lambda0_mm(f0_hz)
    res_bg = lam / float(lambda_frac)
    res_fine = (res_fine_mm if res_fine_mm is not None
                else max(trace_width_mm, 0.4))
    margin = min_air_margin_mm(f0_hz, air_margin_frac, resolution_mm=res_bg)
    fw = _feed_width_mm(50.0, h_mm, eps_r, mask=mask)
    fold = (meander_arm_mm(dims["arm_mm"], dims["trace_width_mm"],
                           n_limbs=int(meander["n_limbs"]),
                           amplitude_mm=float(meander["amplitude_mm"]))
            if meander else None)
    lay = _ifa_layout(dims, gnd_len_mm=gnd_len_mm, gnd_width_mm=gnd_width_mm,
                      feed_width_mm=fw, edge_gap_mm=edge_gap_mm, meander=fold,
                      antenna_depth_max_mm=antenna_depth_max_mm,
                      edge_clearance_mm=edge_clearance_mm)

    fdtd = openEMS(NrTS=nr_timesteps, EndCriteria=end_criteria)
    fdtd.SetGaussExcite(f0_hz, f0_hz * 0.5)
    fdtd.SetBoundaryCond(list(ANTENNA_BC))
    csx = ContinuousStructure()
    fdtd.SetCSX(csx)
    (port,) = _build_ifa(fdtd, csx, dims, lay, eps_r=eps_r, h_mm=h_mm,
                         res_fine=res_fine, res_bg=res_bg, margin=margin,
                         loss_tangent=loss_tangent,
                         dielectric_model=dielectric_model,
                         f_eval_hz=f0_hz, df_band_hz=df_band_hz,
                         n_poles=n_poles,
                         copper_conductivity_s_per_m=copper_conductivity_s_per_m,
                         copper_thickness_mm=copper_thickness_mm,
                         mesher=mesher, mask=mask)
    nf2ff = fdtd.CreateNF2FFBox()
    mesh = csx.GetGrid()

    path = sim_dir                    # owned by @manages_sim_workdir (SR-867)
    # SR-1157 (the SR-1095 machinery, on the tuner's rig): a fixed budget is
    # chosen blind — the excitation length depends on the pulse bandwidth
    # AND the CFL timestep, and SR-1094's acceptance measured an
    # under_integrated solve feeding the arm/tap laws. NrTS is a CEILING
    # (healthy runs still stop at end_criteria), so sizing it from the
    # measured excitation only extends runs that need it.
    timestep_budget = None
    if excitation_multiple:
        from .health import budget_timesteps, measure_excitation_timesteps
        probe = measure_excitation_timesteps(fdtd, path)
        timestep_budget = budget_timesteps(
            nr_timesteps, probe["excite_timesteps"], excitation_multiple)
        timestep_budget["excite_seconds"] = probe["excite_seconds"]
        if timestep_budget["raised"]:
            fdtd.SetNumberOfTimeSteps(timestep_budget["used"])
            nr_timesteps = timestep_budget["used"]
    engine_health = _run_ifa_engine(fdtd, path, mask_choice, end_criteria=end_criteria,
                                    nr_timesteps=nr_timesteps, verbose=verbose)

    resonance, s11, p_inc = _port_resonance(port, path, f0_hz, span=band_span,
                                            n_freq=n_band, trace=band_trace,
                                            track_hz=track_hz, band_hz=band_hz,
                                            bar_db=s11_max_db)

    # Phase centre at the antenna, in METRES (SR-583: mm here inverts every
    # nf2ff face normal and negates Prad — see farfield.MM_TO_M).
    centre = [lay["x_short_mm"] + dims["arm_mm"] / 2.0, lay["y_arm_mm"],
              h_mm / 2.0]
    far = _ifa_farfield(nf2ff, port, path, f0_hz=f0_hz, resonance=resonance,
                        s11=s11, p_inc=p_inc, centre=centre, n_theta=n_theta,
                        n_phi=n_phi, at_resonance=farfield_at_resonance,
                        verbose=verbose)
    metrics, e_plane, h_plane = far["metrics"], far["e_plane"], far["h_plane"]
    from .conductor_model import effective_loss_model, sheet_census
    # SR-1613: the conductor model the ENGINE used (the 3-D short-via wall is PEC).
    loss_model = effective_loss_model(_ifa_loss_model(
        eps_r=eps_r, loss_tangent=loss_tangent,
        dielectric_model=dielectric_model, f0_hz=f0_hz,
        band_span=band_span, df_band_hz=df_band_hz, n_poles=n_poles,
        copper_conductivity_s_per_m=copper_conductivity_s_per_m,
        copper_thickness_mm=copper_thickness_mm), engine_health, sheet_census(csx))
    metrics["lossless_substrate"] = loss_model["lossless"]
    metrics["pec_conductor"] = loss_model["pec_conductor"]

    connectivity = _arm_connectivity(lay)
    checks = _ifa_control_checks(dims, resonance, metrics,
                                 dropped=engine_health.get("dropped_primitives"),
                                 connectivity=connectivity, meander=meander,
                                 layout=lay, gnd_width_mm=gnd_width_mm,
                                 loss_model=loss_model,
                                 bar_declared=s11_max_db is not None,
                                 run={"engine_health": engine_health,
                                      "s11_lin": s11})
    # SR-3500: which mask the solve carried and, when bare by default, the warning.
    return mask_choice.label({
        "ok": True,
        "control": {"passed": all(c["pass"] for c in checks),
                    "checks": checks},
        "dims": dims,
        "layout": lay,
        "connectivity": connectivity,
        "resonance": resonance,
        "metrics": metrics,
        "e_plane": e_plane,
        "h_plane": h_plane,
        # SR-1183: the far field is evaluated at a FREQUENCY, and on a detuned
        # antenna that is not the same question as "how does it radiate".
        # `metrics` is always at f0 (the contract every caller has); this says
        # so out loud, and carries the resonance-point twin when it was asked
        # for.
        "farfield_at": far["farfield_at"],
        **({"metrics_at_resonance": far["metrics_at_resonance"]}
           if far.get("metrics_at_resonance") else {}),
        "s11_lin": round(s11, 5),
        "timestep_budget": timestep_budget,
        "setup": {
            "f0_hz": f0_hz, "lambda0_mm": round(lam, 3), "eps_r": eps_r,
            "h_mm": h_mm, "res_fine_mm": round(res_fine, 4),
            "res_bg_mm": round(res_bg, 4), "air_margin_mm": round(margin, 3),
            "mesher": mesher,
            "boundary": list(ANTENNA_BC),
            "cells": int(np.prod([len(mesh.GetLines(a)) for a in "xyz"])),
            # SR-3305: only on a solve that declared a mask.
            **({"solder_mask": mask_choice.as_dict(),
                "feed_width_basis": _feed_basis(h_mm, eps_r, mask=mask)}
               if mask is not None else {}),
        },
        "engine_health": engine_health,
        # SR-593: what laminate the far field was computed on. `lossless: True`
        # is the loud form of "every efficiency below is an upper bound".
        "loss_model": loss_model,
        "sim_path": str(Path(path)),
    })


def _run_ifa_engine(fdtd, path, mask_choice, **kw) -> dict:
    """:func:`~.health.run_engine_logged` for :func:`simulate_ifa`. A run that
    never decayed is refused before any S11 is read (SR-3499) and the decorator
    returns the refusal; SR-3500's mask basis (and its bare-copper warning) is
    put on it here, as it is on every other ``simulate_ifa`` result."""
    from .health import EnergyNeverDecayed, run_engine_logged
    try:
        return run_engine_logged(fdtd, path, **kw)
    except EnergyNeverDecayed as exc:
        mask_choice.label(exc.refusal)
        raise


def carry_mask_basis(result: dict, kw: dict) -> dict:
    """Put on a TUNE's result the mask choice each of its solves made from the
    same ``solder_mask`` / ``fab_profile`` (SR-3500): ``solder_mask_basis`` and,
    on copper left bare by default, the warning."""
    from silkroute.core.authoring.mask_default import choose_mask
    try:
        return choose_mask(kw.get("solder_mask"), kw.get("fab_profile")).label(result)
    except (TypeError, ValueError):       # the solves already refused it
        return result


def _touching(a: tuple, b: tuple) -> bool:
    """Do two axis-aligned rectangles share area? (Edge contact is enough —
    two rectangles meeting on a line are one conductor in a zero-thickness
    sheet model, which is how the fold's corners are built.)"""
    return (min(a[2], b[2]) - max(a[0], b[0]) >= -1e-9
            and min(a[3], b[3]) - max(a[1], b[1]) >= -1e-9)


def _arm_connectivity(lay: dict) -> dict:
    """Does the feed tap — and the short — actually touch the radiator?

    **The SR-583 ``no_dropped_primitives`` lesson, one level up.** That check
    catches copper the engine threw away; this one catches copper the engine
    faithfully simulated *without it being connected to anything*. Both fail
    the same way: every number underneath stays plausible. SR-991 measured a
    meandered arm whose tap missed by 3.4 mm returning ``Re(Z)`` of 0.1 ohm
    with a clean run and a confident "series resonance" at 1251 MHz.
    """
    arm = lay["arm_rects"]
    return {
        "feed": any(_touching(lay["feed_tap"], q) for q in arm),
        "short": any(_touching(lay["short"], q) for q in arm),
        "tap_moved_mm": lay.get("feed_tap_moved_mm", 0.0),
    }


def _ifa_control_checks(dims: dict, resonance: dict, metrics: dict,
                        *, dropped: list | None = None,
                        connectivity: dict | None = None,
                        meander: dict | None = None,
                        layout: dict | None = None,
                        gnd_width_mm: float | None = None,
                        loss_model: dict | None = None,
                        bar_declared: bool | None = None,
                        run: dict | None = None) -> list:
    """Grade one IFA solve. See :data:`IFA_DIRECTIVITY_DBI_RANGE` for why the
    directivity band is wide and which checks are actually load-bearing.

    ``run_health`` (#257, when ``run`` is given) leads, then
    ``no_dropped_primitives`` for the same reason it does on the patch:
    when it fails, every number under it describes a different antenna, and
    they all still look reasonable.

    SR-2649: ``matched_at_f0`` is one frequency. With a band declared
    (``resonance.coverage``) ``band_covered_at_bar`` grades it, at the
    coverage block's bar; without one the check is absent and
    ``matched_at_f0`` says it graded a single frequency.
    """
    lo, hi = IFA_DIRECTIVITY_DBI_RANGE
    d = metrics["directivity_dbi"]
    eta = metrics["radiation_efficiency"]
    s11_f0 = resonance["s11_at_f0_db"]
    cov = coverage_of_resonance(resonance)
    band = band_coverage_check(cov, bar_declared=bar_declared)
    con = connectivity or {}
    hidden = _meander_hidden_mm(meander)
    # SR-2261: one trace width of slack at each end of the bracket (see the
    # check below). A dims dict without a width — the pre-SR-2261 fixtures —
    # gets none, so the straight-arm fixtures keep their meaning.
    width_tol = float(dims.get("trace_width_mm") or 0.0)
    # SR-2194: the ground that was solved is the ground that was declared. The
    # layout refuses to grow the board, so this is the guard on that
    # invariant — graded only when the layout is supplied, never vacuously.
    declared: list = []
    if layout is not None and gnd_width_mm is not None:
        declared = [_counterpoise_check(layout, gnd_width_mm)]
    # #257: with the solve's `run` (engine trace + |S11| at f0) the run-health
    # check leads — when it fails, every check after it graded noise.
    lead = [run_health_check(run)] if run is not None else []
    return [
        *lead,
        {"name": "no_dropped_primitives",
         "pass": not dropped,
         "detail": (f"openEMS discarded {dropped} as unused — that geometry "
                    f"was NOT simulated" if dropped
                    else "engine kept every primitive")},
        {"name": "feed_and_short_touch_the_radiator",
         "pass": bool(con.get("feed", True) and con.get("short", True)),
         "detail": (
             f"feed tap touches the arm: {con.get('feed')}, short touches the "
             f"arm: {con.get('short')}"
             + (f" (tap snapped {con.get('tap_moved_mm')} mm along the arm to "
                f"reach reachable copper)" if con.get("tap_moved_mm") else "")
             + " — a disconnected radiator still returns a plausible Zin "
               "through the tap's stray capacitance, so this check leads for "
               "the same reason no_dropped_primitives does")},
        {"name": "matched_at_f0",
         "pass": s11_f0 <= -10.0,
         "detail": (f"|S11| at f0 = {s11_f0:.2f} dB (slice B bar: "
                    f"<= -10 dB, i.e. <= 10 % of offered power reflected)"
                    + single_frequency_note(cov))},
        # ⚠ The bracket out of `ifa_dimensions_mm` is a bracket on the
        # **effective** length — it is derived from `L + H = λ/4`, and for a
        # straight arm the arm IS the effective length. A folded arm needs
        # extra *unfolded* copper to reach the same effective length, so the
        # bracket has to be shifted by exactly the copper the fold hides
        # (SR-836); comparing a meander's unfolded arm against the straight-arm
        # bracket fails a correctly-tuned antenna. MEASURED: the 868 MHz
        # acceptance run converged at 86.06 mm against a straight bracket of
        # [47.55, 81.35] and read as "outside" while being right.
        # ⚠ And the bracket is on a CENTRELINE length the copper does not
        # have (SR-2261). `_ifa_layout` draws the arm from `x0 - w/2` to
        # `x0 + arm + w/2` and the short strip `w` wide, so the resonant path
        # is `arm + H` only to within one trace width — the closed form never
        # says which edge the quarter wave runs along. At the 0.6 mm default
        # that is noise; at the 2.0 mm trace the SR-2184 LTE-mid run chose, the
        # tuner converged at 27.52 mm against an upper limit of 26.63 mm
        # (3.3 % outside, with the gate reading 421.5 of the brief's 460 MHz)
        # and this check failed an honest result. Widen both ends by `w`.
        {"name": "arm_within_synthesis_bracket",
         "pass": (dims["arm_min_mm"] + hidden - width_tol <= dims["arm_mm"]
                  <= dims["arm_max_mm"] + hidden + width_tol),
         "detail": (f"arm {dims['arm_mm']:.2f} mm vs bracket "
                    f"[{dims['arm_min_mm'] + hidden - width_tol:.2f}, "
                    f"{dims['arm_max_mm'] + hidden + width_tol:.2f}] — outside "
                    f"means the quarter-wave model is wrong, not that the "
                    f"antenna is"
                    + (f" (bracket widened by the {hidden:.2f} mm of limb "
                       f"copper this fold hides)" if hidden else "")
                    + (f" (and by the {width_tol:.2f} mm trace width at each "
                       f"end, the copper the centreline model does not place)"
                       if width_tol else ""))},
        {"name": "directivity_physical_for_a_finite_counterpoise",
         "pass": lo <= d <= hi,
         "detail": (f"{d:.2f} dBi (must beat isotropic; cannot reach the "
                    f"5.15 dBi of a monopole over an INFINITE plane)")},
        _efficiency_check(eta, loss_model,
                          total=metrics.get("total_efficiency")),
        *([band] if band else []),
        *declared,
    ]


def _mismatch_note(total) -> str:
    """SR-2504: what η_rad leaves out, said in the check itself."""
    tot = "not available" if total is None else f"{total}"
    return (f" | eta_rad is P_rad / P_ACCEPTED and EXCLUDES mismatch: a "
            f"detuned antenna keeps its matched twin's eta_rad. "
            f"total_efficiency = eta_rad * (1 - |S11|^2) = {tot}; "
            f"matched_at_f0 is the mismatch check")


def _efficiency_check(eta, loss_model: dict | None, *,
                      total: float | None = None) -> dict:
    """The η_rad control, graded against the laminate the solve RAN on (SR-2365).

    PEC on a lossless substrate keeps the slice-B name, wording and
    :data:`IFA_ETA_RAD_FLOOR`. A solve that declared loss — ``loss_tangent``
    and/or a copper σ that reached the engine (``loss_model`` is the
    :func:`~.conductor_model.effective_loss_model` one, so a SR-1613 fallback
    to PEC reads as PEC) — is ``radiation_efficiency_with_declared_loss``,
    names its tan δ and σ, and is held to :data:`IFA_ETA_RAD_FLOOR_LOSSY`:
    it already includes the loss, and the lossless floor fails it for that.
    No ``loss_model`` (the pre-SR-2365 callers) reads as lossless.

    SR-2504: η_rad is P_rad / P_accepted, so neither floor can see a mismatch.
    The detail says so and names ``total`` (``metrics["total_efficiency"]``,
    η_rad · (1 − |S11|²)) beside it — REPORTED, not graded: whether to gate
    it is SR-2504's open decision, and ``matched_at_f0`` is the mismatch check.
    """
    lm = loss_model or {}
    lossless = lm.get("lossless", True)
    pec = lm.get("pec_conductor", True)
    if lossless and pec:
        return {"name": "radiation_efficiency_high_on_lossless_substrate",
                "pass": eta is not None and eta >= IFA_ETA_RAD_FLOOR,
                "detail": (f"eta_rad = {eta} (PEC on a LOSSLESS substrate — "
                           f"excludes laminate loss, which on FR4 is not "
                           f"small)" + _mismatch_note(total))}
    sub = ("LOSSLESS substrate" if lossless else
           f"substrate tan δ {lm.get('loss_tangent'):g}"
           + (f" ({lm['dielectric_model']})" if lm.get("dielectric_model")
              else ""))
    sigma = lm.get("copper_conductivity_s_per_m")
    cu = ("PEC copper" if pec or not sigma else f"copper sigma {sigma:.3g} S/m")
    if pec and lm.get("copper_conductivity_requested_s_per_m"):
        cu += (f" (sigma {lm['copper_conductivity_requested_s_per_m']:.3g} S/m "
               f"requested; the engine fell back to PEC)")
    return {"name": "radiation_efficiency_with_declared_loss",
            "pass": eta is not None and eta >= IFA_ETA_RAD_FLOOR_LOSSY,
            "detail": (f"eta_rad = {eta} on {sub}, {cu} — the declared loss "
                       f"is INCLUDED, so the floor is the lossy one "
                       f"(>= {IFA_ETA_RAD_FLOOR_LOSSY}, not the lossless "
                       f"{IFA_ETA_RAD_FLOOR})"
                       + _mismatch_note(total))}
