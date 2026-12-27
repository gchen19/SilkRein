"""Phase 7c — openEMS MCP surface: full-wave SI tools for the main server.

openEMS is a heavy, optional, build-from-source dependency, so its tools live in
this sub-package and are attached to the main ``FastMCP`` server via
:func:`register` (called from :mod:`kicad_mcp.server`). Every tool gates its work
on ``OpenEMSBackend.available()`` and returns a structured ``{ok: False, error}``
where the bindings are absent — mirroring the ngspice / Freerouting backends — so
the main server stays importable everywhere and degrades cleanly on a host
without the engine.

V1 surface (the validated milestone):

* ``openems_status`` — cheap availability probe (no engine run); call it before
  the slow tools to learn whether openEMS is installed on this host. Also the
  only place a solve in progress shows (``solve_in_progress``, SR-2191): the
  engine is a thread of this process. **One solve per server at a time** —
  the engine-running tools are serialised and a second call answers
  ``{ok: False, busy}``; a client cancellation stops the running engine
  (``ABORT`` file) instead of leaving it to finish for nobody; and every
  long call sends MCP progress notifications so the client's idle timer
  does not fire on a healthy run.
* ``openems_export_summary`` — KiCad→CSXCAD geometry-extraction summary; works on
  an arbitrary routed board (the exporter is general) and returns only
  JSON-serializable metadata (z-stack, dielectric gaps, net→metal map, board
  bbox, primitive counts, warnings). Lets an agent validate what the exporter
  sees *before* committing to a slow FDTD run.
* ``openems_simulate_microstrip`` — the validated full-wave run: Z0 / εeff / S11
  / S21 of a single straight microstrip, cross-checked against the closed-form
  ``analyze_impedance``.
* ``openems_simulate`` — **general** N-port S-parameters of an arbitrary routed
  board via vertical lumped ports (no straight-axis requirement): draws every
  net as real metal, floats it in an air box with absorbing boundaries, meshes
  it with the general thirds-rule + λ/N mesher (with a ``mesh_override`` hook),
  and returns the driven column of the S-matrix. Validated on the microstrip
  known-answer (reproduces its 242 ps S21 phase + matched S11/S21).
* ``openems_simulate_net`` — **name a net**, ports placed automatically (at the
  net's open trace ends), then run ``openems_simulate``; ``full_matrix=True``
  sweeps the excitation across ports for the full N×N matrix. The agent front
  door — no hand-computed coordinates.
* ``openems_simulate_diff_pair`` — (D4) mixed-mode S-parameters of a coupled-line
  differential pair (DP/DN over ground): 4-port single-ended matrix →
  Sdd/Scc/Sdc/Scd via the Bockelman/Eisenstadt transform.
* ``openems_rf_net_sparams`` — (issue SR-95) the **one-call** productization of
  the SR-288-validated general-board recipe: region crop → trace-resolving
  corridor mesh plan → solve → health gate. Returns S-params with a
  ``health.trusted`` verdict attached; prefer this over hand-chaining
  ``openems_plan_region_mesh`` + ``openems_simulate_net``.
* ``openems_emit_coupled_pair`` / ``openems_emit_coupled_stripline`` /
  ``openems_measure_crosstalk`` / ``openems_fit_crosstalk_model`` — (issues
  SR-590, SR-609) the NEXT/FEXT **calibration oracle** for the shipped
  ``k = A·e^(−B·s/h)`` coupling model. That model is not merely advisory:
  ``build_project(crosstalk_rules=True)`` turns it into router clearance rules,
  so its unquantified error steers real boards. The four tools are one loop —
  emit a parametric coupled-pair fixture (microstrip or stripline, no solver),
  measure its NEXT/FEXT full-wave, then fit/grade A,B across the points.
  ``openems_measure_crosstalk`` reads microstrip-vs-stripline off the board's
  own stackup and switches boundaries, ports and the analytic reference to
  match — there is no kind flag to get wrong. Every result carries ``caveats``
  and an ``envelope`` verdict, because an unqualified k is the dangerous output
  here, not a missing one.
* ``openems_check_connectivity`` — (issue SR-301) setup-only PEC
  rasterized-connectivity gate on the exact solve mesh (~40 s, no
  timestepping): net connected port-to-port, isolated from the reference
  nets, bridges localized on failure. Also available as ``preflight=True``
  on the solve tools.

``openems_simulate_microstrip`` also takes opt-in loss params
(``copper_conductivity_s_per_m`` / ``loss_tangent``, D1). The mesher grades its
cells + guards a cell budget (D2). Robust meshing of dense / multi-GHz boards
stays the deferred research-grade piece (``mesh_override`` escape hatch). See
``design/phase_7c_openems_scope.md`` (D1/D2/D4).
"""
from __future__ import annotations

from typing import Optional

from .backend import OpenEMSBackend
from .chip_board_tool import openems_emit_chip_antenna_board
from .frame_antenna_tool import openems_frame_antenna
from .planar_antenna_tool import openems_synthesize_antenna
from .product_tool import openems_antenna_in_product, openems_antenna_isolation
from .solve_lock import one_solve_at_a_time
from .solve_lock import snapshot as _solve_snapshot


def openems_status() -> dict:
    """Phase 7c — is the openEMS FDTD engine + its Python bindings installed here?

    Full-wave SI (openEMS) is an optional, heavy, build-from-source dependency.
    This probes for the CSXCAD/openEMS Python bindings and the solver binary
    *without running anything*, so an agent can decide whether to attempt a
    (slow) FDTD run or fall back to the closed-form ``analyze_impedance`` /
    ``analyze_ac_pdn`` tools.

    Returns ``{available, reason?, openems_module?, csxcad_module?,
    solver_binary?, warning?, solve_in_progress}`` — never raises.

    ``solve_in_progress`` (SR-2191) is ``null`` when this server is idle, else
    the solve it is running: ``{tool, started_at, elapsed_s, sim_dir,
    abort_requested_at, engine: {timestep, max_timesteps, speed_mc_s}}``.
    The engine is a thread of this process, not a child process, so this is
    the only place it shows; one solve runs at a time and a second engine
    tool call returns ``{ok: False, busy}`` until this is ``null`` again.
    """
    info = OpenEMSBackend().available()
    info["solve_in_progress"] = _solve_snapshot()
    return info


def openems_export_summary(pcb_path: str, margin_mm: float = 0.0) -> dict:
    """Phase 7c — summarize the KiCad→CSXCAD geometry export of a routed board.

    Builds the CSXCAD ``ContinuousStructure`` (substrate dielectric boxes from the
    ``(stackup)``, one PEC material per net, traces / pours extruded at their
    layer z, vias as cylinders) and returns only the **serializable** geometry
    metadata — the CSX object itself stays in the engine. Useful as a cheap,
    no-solve sanity check that the exporter saw the board correctly before
    spending an FDTD run. Works on an arbitrary routed board (the exporter is
    general), unlike ``openems_simulate_microstrip``.

    Needs the CSXCAD bindings (returns ``{ok: False, error}`` if absent).
    Returns ``{ok, summary: {metals, substrate_boxes, traces, pour_polys, vias,
    copper_layers}, layer_z_mm, dielectrics, net_metals, board_bbox_mm,
    total_height_mm, warnings}``.
    """
    backend = OpenEMSBackend()
    avail = backend.available()
    if not avail["available"]:
        return {"ok": False, "error": avail["reason"]}
    from .export import export_to_csxcad

    try:
        m = export_to_csxcad(pcb_path, margin_mm=margin_mm)
    except (RuntimeError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    return {
        "ok": True,
        "summary": m.summary,
        "layer_z_mm": {k: list(v) for k, v in m.layer_z_mm.items()},
        "dielectrics": [list(d) for d in m.dielectrics],
        "net_metals": m.net_metals,
        "board_bbox_mm": list(m.board_bbox_mm),
        "total_height_mm": m.total_height_mm,
        "warnings": m.warnings,
    }


@one_solve_at_a_time
def openems_simulate_microstrip(
    pcb_path: str,
    signal_net: str = "RF",
    f_max_hz: float = 10e9,
    lambda_frac: int = 50,
    end_criteria: float = 1e-4,
    n_freq: int = 801,
    nr_timesteps: int = 60000,
    sim_dir: Optional[str] = None,
    copper_conductivity_s_per_m: Optional[float] = None,
    loss_tangent: Optional[float] = None,
    dielectric_model: str = "constant_kappa",
    df_f0_hz: Optional[float] = None,
    df_band_hz: list | None = None,
    n_poles: int = 8,
) -> dict:
    """Phase 7c — full-wave FDTD Z0 / S-parameters of a single microstrip (openEMS).

    The validated V1 milestone. Reads the trace + stackup off a routed
    ``.kicad_pcb`` (``signal_net`` selects the line; ``GND`` is the reference
    plane), builds the FDTD-idiomatic microstrip model (dielectric substrate,
    MSL-port-drawn trace, ground = z-min PEC boundary), meshes it (thirds rule +
    λ/``lambda_frac`` at ``f_max_hz``), drops an MSL port at each trace end, runs
    the engine, and extracts the line's characteristic impedance, effective
    permittivity, propagation delay, and S11/S21 — **plus** the closed-form
    ``analyze_impedance`` prediction and a within-5% agreement verdict, so a pass
    validates the two against each other. A declared solder mask is in both
    (``solder_mask``; ``analytic.basis`` says when the closed form is bare).

    **Loss (default lossless):** set
    ``copper_conductivity_s_per_m`` (copper 5.8e7) for a finite-σ
    ConductingSheet trace and/or ``loss_tangent`` (FR4 ~0.02) for a lossy
    dielectric; the result gains a ``loss_model`` block with the closed-form α·L
    prediction. ``dielectric_model`` picks the tan δ → material map: the default
    ``"constant_kappa"`` is exact at f_max/2 but under-predicts loss at the top
    of the band; ``"debye"`` uses a native dispersive single-pole
    ``CSPropDebyeMaterial`` fit (``df_f0_hz`` sets the match frequency, default
    f_max/2) so tan δ tracks across the band — closer to the analytic α at
    10 GHz. ``"djordjevic"`` stacks ``n_poles`` (default 8)
    Djordjević–Sarkar relaxations across ``df_band_hz`` (``[f_low, f_high]``,
    default the decade centred on the fit frequency) so tan δ stays approximately
    *flat* across the band, which is how a real FR4-class laminate is specified —
    a single pole cannot do that. ``n_poles`` is floored, not clamped: fewer
    poles than the band resolves is **refused** with the minimum named, because
    convergence is non-monotonic and an under-resolved stack over-predicts loss
    (``n_poles=2`` reads tan δ 1.7× high). Floor 5 / measured optimum 6-8 for the
    default 1-decade band. See ``kicad_mcp.openems.debye``.

    Scope: a single straight, x-propagating microstrip. Multi-port / bent-net /
    differential cases use ``openems_simulate`` / ``openems_simulate_net`` /
    ``openems_simulate_diff_pair``. FDTD is slow (~5–10 s); check
    ``openems_status().available`` first.

    Returns ``{ok, z0_ohm, eps_eff, delay_ps, s11_db_max, geometry, solder_mask, analytic,
    agreement, loss_model, freq_hz, s11_db, s21_db, sim_path}`` or
    ``{ok: False, error}``.
    """
    from .run import simulate_microstrip

    return simulate_microstrip(
        pcb_path,
        signal_net=signal_net,
        f_max_hz=f_max_hz,
        lambda_frac=lambda_frac,
        end_criteria=end_criteria,
        n_freq=n_freq,
        nr_timesteps=nr_timesteps,
        sim_dir=sim_dir,
        copper_conductivity_s_per_m=copper_conductivity_s_per_m,
        loss_tangent=loss_tangent,
        dielectric_model=dielectric_model,
        df_f0_hz=df_f0_hz,
        df_band_hz=(tuple(df_band_hz) if df_band_hz is not None else None),
        n_poles=n_poles,
    )


@one_solve_at_a_time
def openems_simulate(
    pcb_path: str,
    ports: list[dict],
    signal_layer: str = "F.Cu",
    ref_layer: str = "B.Cu",
    driven_port: int = 0,
    f_max_hz: float = 10e9,
    f_min_hz: Optional[float] = None,
    lambda_frac: int = 50,
    air_margin_mm: float = 5.0,
    boundary: str = "MUR",
    end_criteria: float = 1e-4,
    n_freq: int = 401,
    nr_timesteps: int = 60000,
    excitation_multiple: float | None = 3.0,
    mesh_override: Optional[dict] = None,
    resolution_mm: float | None = None,
    min_gap_mm: float | None = None,
    max_cells: int = 12_000_000,
    region_mm: tuple | None = None,
    honor_copper_keepouts: bool = False,
    z_air_above_mm: float | None = None,
    z_air_below_mm: float | None = None,
    copper_conductivity_s_per_m: float | None = None,
    loss_tangent: float | None = None,
    dielectric_model: str = "constant_kappa",
    df_f0_hz: float | None = None,
    df_band_hz: list | None = None,
    n_poles: int = 8,
    sim_dir: Optional[str] = None,
) -> dict:
    """Phase 7c — general full-wave N-port S-parameters of a routed board (openEMS).

    The generalization past the single microstrip: works on **any** net, of any
    shape, because it draws the whole board as real metal and uses vertical
    *lumped* ports (no straight-propagation-axis requirement). Floats the board
    in an air box with absorbing boundaries, meshes it with the general
    thirds-rule + λ/``lambda_frac`` mesher, drops a lumped port at each entry in
    ``ports``, excites ``driven_port``, runs the engine, and returns the driven
    column of the S-matrix (S\\ :sub:`i,driven`) in dB + degrees, plus the driven
    port's input impedance.

    Each port: ``{at: [x_mm, y_mm], width_mm, axis: "x"|"y", signal_layer?,
    ref_layer?, z0?}`` — ``axis`` is the transverse (width) direction
    perpendicular to current flow (usually the trace width), the layer defaults
    come from ``signal_layer`` / ``ref_layer``, ``z0`` is the port reference
    impedance (default 50 Ω). For a full N×N matrix, call once per ``driven_port``.

    ``boundary`` defaults to ``"MUR"`` — the full-board copper reaches the
    air-box walls and PML goes unstable where metal crosses it; pick ``"PML_8"``
    only for radiating structures (``air_margin_mm`` is a floor, #185).
    ``mesh_override={"x": [...], "y": [...], "z": [...]}`` forces extra mesh lines
    for dense / multi-GHz boards the auto-mesher can't resolve alone — the
    documented escape hatch (port auto-placement + robust auto-mesh are deferred).

    **Simulating a radiating structure (a PCB antenna) — the defaults are all
    wrong for it, on purpose, and every one must be overridden:**

    * ``honor_copper_keepouts=True`` — **mandatory**. Pours export as
      their outline extruded solid, so without this the ground clearance that
      makes the antenna radiate is filled with plane and the radiator is shorted
      out. The default path warns when it skips a keepout; do not ignore it.
    * ``boundary="PML_8"`` with ``air_margin_mm`` **and** ``z_air_above_mm`` /
      ``z_air_below_mm`` ≥ λ₀/4 — 30 mm at 2.45 GHz. The z defaults are a
      guided-line box (at least 6 mm each side, #103), far inside the reactive
      near field; ``air_margin_mm`` only ever controlled x/y.
    * ``resolution_mm`` + ``min_gap_mm`` — a whole board at λ/50 with no CFL
      floor meshes to tens of millions of cells. Measured on a 60 × 34 mm
      2-layer tag: ``resolution_mm=0.30, min_gap_mm=0.10`` → 3.7 M cells
      (29.7 M without the floor). Keep ``min_gap_mm`` well under the antenna's
      finest gap or the meander staircases into a blob.
    * ``end_criteria=1e-5`` and a generous ``nr_timesteps`` — a resonant antenna
      rings down slowly; ``1e-4`` truncates into the tail.
    * Read ``engine_health.verdict`` before trusting anything. A run whose
      energy never decayed is refused (``refused: "energy_never_decayed"``).

    Copper drawn as graphics — how library antenna footprints ship their
    radiator — is now always exported; check ``geometry`` / the export warnings
    for the netless-metal census.
    FDTD is slow (~10–40 s here); confirm ``openems_status().available`` first.

    **Substrate loss is opt-in and OFF by default (SR-593).** Without
    ``loss_tangent`` the board is a lossless laminate, so |S21| magnitudes,
    resonance depths, Q and any efficiency derived from them are **upper
    bounds** — measured on the shipped coupon, FR4's 0.02 tan δ costs 0.85 dB
    over 40 mm at 10 GHz. ``dielectric_model`` picks how tan δ is realized:
    ``"constant_kappa"`` (default) holds κ fixed, so tan δ rolls as 1/f and is
    exact only at the fit frequency — **measured 4.9× the flat-tan δ answer at
    the low edge of a decade and 0.50× at the top**; ``"debye"`` is a single
    pole (rolls off both sides); ``"djordjevic"`` stacks ``n_poles``
    relaxations across ``df_band_hz`` to hold tan δ flat, which is how a
    laminate datasheet specifies it, and tracked the closed form to ~10 % over
    the whole decade. ``df_f0_hz`` is where (Dk, tan δ) are pinned and defaults
    to the swept band's centre. The result's ``loss_model.tan_delta_profile``
    reports what the run actually presented, and its caveat is echoed in
    ``warnings``.

    ``freq_hz`` / ``s_db`` / ``s_deg`` carry **exactly ``n_freq`` points**
    (SR-2197, never strided); ``f_step_hz`` is the grid.
    ``timestep_budget`` is populated when ``excitation_multiple`` is set
    (default 3.0, the SR-1095 rule: the run covers the excitation that many
    times, lengthened if ``nr_timesteps`` does not); ``None`` turns the probe
    off and leaves the budget unmeasured.

    Returns ``{ok, n_ports, driven_port, n_freq, f_step_hz, freq_hz, s_db,
    s_deg, z_in_ohm, mesh, geometry, loss_model, timestep_budget, warnings,
    sim_path}`` or ``{ok: False, error}``. The lumped-port
    discontinuity biases ``z_in_ohm`` a few Ω low — trust the S-parameter
    phase/magnitude. Validated against the microstrip known-answer (S21 phase
    reproduces the 242 ps delay; matched-line S11 < −15 dB, |S21| ≈ 0 dB).
    """
    from .run import simulate_ports

    return simulate_ports(
        pcb_path, ports,
        signal_layer=signal_layer, ref_layer=ref_layer, driven_port=driven_port,
        f_max_hz=f_max_hz, f_min_hz=f_min_hz, lambda_frac=lambda_frac,
        air_margin_mm=air_margin_mm, boundary=boundary, end_criteria=end_criteria,
        n_freq=n_freq, nr_timesteps=nr_timesteps,
        excitation_multiple=excitation_multiple, mesh_override=mesh_override,
        resolution_mm=resolution_mm, min_gap_mm=min_gap_mm, max_cells=max_cells,
        region_mm=region_mm, honor_copper_keepouts=honor_copper_keepouts,
        z_air_above_mm=z_air_above_mm, z_air_below_mm=z_air_below_mm,
        copper_conductivity_s_per_m=copper_conductivity_s_per_m,
        loss_tangent=loss_tangent, dielectric_model=dielectric_model,
        df_f0_hz=df_f0_hz,
        df_band_hz=(tuple(df_band_hz) if df_band_hz is not None else None),
        n_poles=n_poles,
        sim_dir=sim_dir,
    )


@one_solve_at_a_time
def openems_simulate_net(
    pcb_path: str,
    signal_net: str,
    ref_layer: str = "B.Cu",
    z0: float = 50.0,
    full_matrix: bool = False,
    max_ports: Optional[int] = None,
    f_max_hz: float = 10e9,
    f_min_hz: Optional[float] = None,
    lambda_frac: int = 50,
    air_margin_mm: float = 5.0,
    boundary: str = "MUR",
    end_criteria: float = 1e-4,
    n_freq: int = 401,
    nr_timesteps: int = 60000,
    mesh_override: Optional[dict] = None,
    mesh_keep: Optional[dict] = None,
    min_gap_mm: Optional[float] = None,
    region_mm: Optional[list] = None,
    anchor: str = "open_ends",
    stitch_crop_nets: Optional[list] = None,
    resolution_mm: Optional[float] = None,
    copper_conductivity_s_per_m: float | None = None,
    loss_tangent: float | None = None,
    dielectric_model: str = "constant_kappa",
    df_f0_hz: float | None = None,
    df_band_hz: list | None = None,
    n_poles: int = 8,
    sim_dir: Optional[str] = None,
) -> dict:
    """Phase 7c — full-wave S-parameters of a *named net*, ports placed for you.

    The agent front door to the general solver: name a net and it finds the
    ports automatically, then runs ``openems_simulate``. No hand-computed
    coordinates. ``anchor`` selects the port sites: ``"open_ends"`` (the net's
    degree-1 trace ends — fixture-board convention), ``"pads"`` (component SMD
    pad centres — the real-board convention; a routed net's true launches are
    its pads, and open-end derivation over-ports nets with stubs), or
    ``"both"``. ``ref_layer`` is the reference plane (default ``B.Cu``),
    ``z0`` the port impedance. ``max_ports`` caps the port count.

    ``region_mm = [xmin, ymin, xmax, ymax]`` crops the board to a rectangle
    before the run (issue SR-91): on a real board this is what makes FDTD
    tractable — cells and wall-clock drop ~3× for a net-sized region — and
    the crop's open edges are a *known* boundary condition. Ports must lie
    inside the region. Pick the region with ~2 mm margin around the net's
    copper so the launch environment survives the crop.

    ``full_matrix=False`` (default) excites port 0 and returns that S-matrix
    column (S11, S21, …) in one FDTD run; ``full_matrix=True`` excites each port
    in turn (one run per port — N× the time) and returns the full N×N matrix,
    symmetric for a reciprocal passive net (S\\ :sub:`ij` ≈ S\\ :sub:`ji`).

    **Substrate loss is opt-in and OFF by default** — same knobs and
    same caveat as ``openems_simulate``: without ``loss_tangent`` every |S21|
    magnitude here is a lossless upper bound, and the default
    ``dielectric_model="constant_kappa"`` holds tan δ exact at one frequency
    only (measured 4.9× high a decade low, 2× low a decade high). The result's
    ``loss_model.tan_delta_profile`` says what the run presented.

    All FDTD knobs match ``openems_simulate`` (``boundary`` defaults to MUR;
    ``mesh_override`` is the dense-board escape hatch; ``mesh_keep`` carries
    *protected* lines — ``openems_plan_region_mesh``'s corridor lattice —
    that must survive the dense-copper sliver merge, issue SR-288). FDTD is
    slow — confirm ``openems_status().available`` first, and expect N× for
    the full matrix.

    Returns ``{ok, signal_net, n_ports, auto_ports, freq_hz, s_db, s_deg, ...}``
    (plus ``z_in_ohm`` in single-excitation mode) or ``{ok: False, error}``
    (openEMS missing, unknown / unrouted net, or no open ends to port). Validated
    on the microstrip: auto-derives both trace-end ports and reproduces the
    matched through-line; the full matrix comes out reciprocal to <0.01 dB.
    """
    from .run import simulate_net

    return simulate_net(
        pcb_path, signal_net,
        ref_layer=ref_layer, z0=z0, full_matrix=full_matrix, max_ports=max_ports,
        f_max_hz=f_max_hz, f_min_hz=f_min_hz, lambda_frac=lambda_frac,
        air_margin_mm=air_margin_mm, boundary=boundary, end_criteria=end_criteria,
        n_freq=n_freq, nr_timesteps=nr_timesteps, mesh_override=mesh_override,
        mesh_keep=mesh_keep, min_gap_mm=min_gap_mm,
        region_mm=tuple(region_mm) if region_mm else None, anchor=anchor,
        stitch_crop_nets=stitch_crop_nets,
        resolution_mm=resolution_mm,
        copper_conductivity_s_per_m=copper_conductivity_s_per_m,
        loss_tangent=loss_tangent, dielectric_model=dielectric_model,
        df_f0_hz=df_f0_hz,
        df_band_hz=(tuple(df_band_hz) if df_band_hz is not None else None),
        n_poles=n_poles,
        sim_dir=sim_dir,
    )


def openems_plan_region_mesh(
    pcb_path: str,
    f_max_hz: float,
    region_mm: Optional[list] = None,
    signal_net: Optional[str] = None,
    region_margin_mm: float = 2.0,
    max_cells: int = 12_000_000,
    resolve_traces: bool = True,
    air_margin_mm: float = 5.0,
    corridor_net: Optional[str] = None,
    corridor_cells: int = 3,
    ref_layer: Optional[str] = None,
    min_core_cells: Optional[float] = None,
) -> dict:
    """Issue SR-91 B1 — plan a tractable FDTD mesh for a *region* of a real board.

    The planning half of region extraction, **no solver run**: crops the board
    to ``region_mm`` (``[xmin, ymin, xmax, ymax]``; or derives it from
    ``signal_net``'s routed copper + ``region_margin_mm``), then walks a
    coarsening ladder (λ/50 → λ/20 crossed with background-fill multipliers)
    through the general mesher until a knob set fits ``max_cells`` — instead
    of guessing knobs and hitting the budget error mid-run.

    ``resolve_traces=True`` (default) caps the resolution at the finest trace
    the region keeps: a mesh coarser than the trace staircases thin copper
    into disconnected islands (measured: a fake series-capacitor S21 through
    a fully-connected 0.2 mm net). Hand the returned ``resolution_mm``, the
    ``mesh_lines`` (as ``mesh_override``) and the same ``region_mm`` to
    ``openems_simulate_net`` for the solver leg.

    ``corridor_net`` additionally lays a ``corridor_cells``-across
    local lattice along that net's routed corridor (plus a one-trace-width halo
    over the carved coplanar gap) — the launch-fidelity refinement for thin
    routed nets, without the ~6× cost of refining the whole region.

    ``min_core_cells`` (issue SR-302/SR-378 lane A; opt-in, default ``None`` = off)
    caps the resolution at ``core_gap / min_core_cells`` where ``core_gap`` is
    ``corridor_net``'s signal→``ref_layer`` dielectric span — so a core thinner
    than the trace is resolved and εeff/delay aren't inflated by a coarse mesh.
    Pass ``ref_layer`` (e.g. ``"B.Cu"``) with ``corridor_net`` to key off this
    net's own core; without them it falls back to the board's thinnest
    dielectric (``core_gap_basis`` in the result records which).

    Returns ``{ok, region_mm, lambda_frac, resolution_mm, res_bg_mm, mesh,
    mesh_lines, corridor, finest_trace_mm, resolution_covers_traces,
    core_gap_cap_mm, core_gap_basis, attempts, export_summary, warnings}`` —
    every ladder rung tried is in ``attempts``; ``ok: False`` with
    ``error: "… crop a smaller region"`` when nothing fits.
    """
    from .region import plan_region_mesh, region_of_net

    if region_mm is None:
        if not signal_net:
            return {"ok": False,
                    "error": "pass region_mm or signal_net to size the region"}
        try:
            region_mm = list(region_of_net(pcb_path, signal_net,
                                           margin_mm=region_margin_mm))
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
    try:
        return plan_region_mesh(
            pcb_path, tuple(region_mm), f_max_hz=f_max_hz,
            max_cells=max_cells, air_margin_mm=air_margin_mm,
            resolve_traces=resolve_traces,
            corridor_net=corridor_net, corridor_cells=corridor_cells,
            ref_layer=ref_layer, min_core_cells=min_core_cells)
    except (RuntimeError, ValueError) as exc:
        # RuntimeError: CSXCAD bindings missing; ValueError: unknown
        # corridor net / no corridor copper in the region
        return {"ok": False, "error": str(exc)}


@one_solve_at_a_time
def openems_check_connectivity(
    pcb_path: str,
    signal_net: str,
    f_max_hz: float,
    ref_nets: Optional[list] = None,
    anchor: str = "pads",
    ref_layer: str = "B.Cu",
    margin_mm: float = 2.0,
    region_mm: Optional[list] = None,
    corridor_cells: int = 3,
    stitch_crop_nets: Optional[list] = None,
    max_cells: int = 12_000_000,
    sim_dir: Optional[str] = None,
) -> dict:
    """Issue SR-301 — setup-only rasterized-connectivity gate, NO solve (~40 s).

    The durable SR-288 guard: four ~30 min solves were burned discovering the
    signal trace was rasterization-shorted to the coplanar pour — a fault
    this check catches from the FDTD operator's PEC dump alone. Plans the
    same mesh ``openems_rf_net_sparams`` would use (region crop around the
    net + trace-resolving corridor plan), builds the exact solver setup,
    and union-finds the metal Yee-edge graph: is the net connected
    port-to-port, and is it isolated from every net in ``ref_nets``
    (default ``["GND"]``)? On a short, ``bridges`` localizes the crossing
    edges by layer + location so the fix is a look, not a hunt.

    Run this BEFORE a slow solve on any new board/net/mesh combination —
    or pass ``preflight=True`` to ``openems_rf_net_sparams`` /
    ``openems_simulate_net`` to gate the solve automatically (same check,
    aborts instead of wasting the run). Returns ``{ok, passed,
    ports_connected, port_on_metal, ref_isolated, ref_hits, bridges,
    n_pec_points, n_pec_edges, mesh, plan, warnings, sim_path}`` or
    ``{ok: False, error, stage}``.
    """
    from .diagnose import check_net_connectivity

    r = check_net_connectivity(
        str(pcb_path), signal_net, f_max_hz=f_max_hz,
        ref_nets=tuple(ref_nets) if ref_nets else ("GND",),
        anchor=anchor, ref_layer=ref_layer, margin_mm=margin_mm,
        region_mm=tuple(region_mm) if region_mm else None,
        corridor_cells=corridor_cells,
        stitch_crop_nets=(("GND",) if stitch_crop_nets is None
                          else stitch_crop_nets),
        max_cells=max_cells, sim_dir=sim_dir)
    plan = r.get("plan")
    if isinstance(plan, dict):
        trimmed = dict(plan)
        for key in ("mesh_lines", "mesh_keep"):
            if isinstance(trimmed.get(key), dict):
                trimmed[key] = {ax: len(lines)
                                for ax, lines in trimmed[key].items()}
        r["plan"] = trimmed
    return r


@one_solve_at_a_time
def openems_rf_net_sparams(
    pcb_path: str,
    signal_net: str,
    f_max_hz: float,
    ref_layer: str = "B.Cu",
    z0: float = 50.0,
    anchor: str = "pads",
    margin_mm: float = 2.0,
    region_mm: Optional[list] = None,
    corridor_cells: int = 3,
    min_core_cells: Optional[float] = None,
    stitch_crop_nets: Optional[list] = None,
    max_cells: int = 12_000_000,
    nr_timesteps: int = 120_000,
    n_freq: int = 401,
    full_matrix: bool = False,
    max_ports: Optional[int] = None,
    preflight: bool = False,
    sim_dir: Optional[str] = None,
) -> dict:
    """Issue SR-95 — solver-sourced S-parameters of a routed net, one call.

    The productized SR-288 recipe, validated end-to-end on a real 0.2 mm routed
    net: crop a region around the net (``margin_mm`` of launch context, or an
    explicit ``region_mm = [xmin, ymin, xmax, ymax]``), plan a mesh that
    resolves the finest trace and lays a protected ``corridor_cells``-across
    lattice along the net's corridor, hand every plan knob to the solver
    verbatim (``anchor="pads"`` — a routed net's true launches are its
    component pads; use ``"open_ends"`` on fixture coupons without
    footprints), then grade the run before anyone reads the S-parameters.

    ``f_max_hz`` is required because the ceiling is board-class coupled
    (measured: plane cavities 4 GHz, thin-trace microstrip 10 GHz, a routed
    signal net 5 GHz). ``stitch_crop_nets`` defaults to ``["GND"]`` —
    perimeter stitch barrels stand in for the reference stitching the crop
    severs; pass ``[]`` to disable.

    ``min_core_cells`` (issue SR-302/SR-378 lane A; opt-in, default off) caps the
    mesh resolution at the net's own signal→``ref_layer`` core gap divided by
    ``min_core_cells``, resolving a core thinner than the trace. A coarse mesh
    over a thin core inflates the extracted εeff/delay (measured: a spurious
    +15 % εeff on the SR-302 anchor, and the SR-378 off-anchor sweep confirmed the
    whole excess is a mesh artifact). The convergence requirement is **≥2
    cells across the core gap**: use ``min_core_cells=2`` for a core-resolved
    solve — ``=1`` bounds only the grossest under-resolution and can still read
    ~15 % high. Omit for the shipped trace-capped behaviour (byte-identical).

    ``preflight=True`` first runs the setup-only
    rasterized-connectivity gate (``openems_check_connectivity``) on the
    exact solve mesh and ABORTS instead of burning a slow run when the
    net rasterizes shorted or broken (~40 s extra; bridges localized in
    the failure result).

    **Trust rule** (measured): only read the S-parameters when
    ``health.trusted`` is True — it requires the engine's energy-decay trace
    to not be under-integrated AND the S-parameters to be passive
    (≤ +0.5 dB); ``health.reasons`` explains any failure. FDTD is slow
    (minutes to ~30 min for a dense region at 120k timesteps) — check
    ``openems_status().available`` first. Returns the ``openems_simulate_net``
    shape plus ``health`` and a ``plan`` echo (mesh-line lists summarized to
    counts; re-run ``openems_plan_region_mesh`` for the full lattice), or
    ``{ok: False, error, stage: "region"|"plan"|"solve"}``.
    """
    from .sparams import rf_net_sparams

    r = rf_net_sparams(
        pcb_path, signal_net, f_max_hz=f_max_hz, ref_layer=ref_layer, z0=z0,
        anchor=anchor, margin_mm=margin_mm,
        region_mm=tuple(region_mm) if region_mm else None,
        corridor_cells=corridor_cells, min_core_cells=min_core_cells,
        stitch_crop_nets=(("GND",) if stitch_crop_nets is None
                          else stitch_crop_nets),
        max_cells=max_cells, nr_timesteps=nr_timesteps, n_freq=n_freq,
        full_matrix=full_matrix, max_ports=max_ports, preflight=preflight,
        sim_dir=sim_dir,
    )
    plan = r.get("plan")
    if isinstance(plan, dict):
        trimmed = dict(plan)
        for key in ("mesh_lines", "mesh_keep"):
            if isinstance(trimmed.get(key), dict):
                trimmed[key] = {ax: len(lines)
                                for ax, lines in trimmed[key].items()}
        r["plan"] = trimmed
    return r


@one_solve_at_a_time
def openems_simulate_diff_pair(
    pcb_path: str,
    f_max_hz: float = 10e9,
    lambda_frac: int = 40,
    end_criteria: float = 1e-4,
    n_freq: int = 601,
    nr_timesteps: int = 60000,
    sim_dir: Optional[str] = None,
) -> dict:
    """Phase 7c (D4) — mixed-mode S-parameters of a coupled-line differential pair.

    The board must carry two parallel x-propagating traces on nets ``DP``/``DN``
    (or ``/DP``/``/DN``) over a ground plane. Adds an MSL port at each of the four
    trace ends, drives each in turn to assemble the full single-ended 4×4
    S-matrix, then applies the Bockelman/Eisenstadt transform to yield the
    differential (Sdd), common (Scc), and mode-conversion (Sdc/Scd) blocks. A
    declared solder mask is in the solve (``solder_mask``); ``analytic.basis``
    says whether the closed form has it, ``basis_reason`` why not.

    Runs the engine four times (one per port) — slow; confirm
    ``openems_status().available`` first. Returns ``{ok, geometry, solder_mask,
    analytic: {zdiff_ohm}, s4_db, sdd_db, scc_db, sdc_db, scd_db, sdd21_db, validation:
    {reciprocity_max_db, passive, mode_conversion_*_db, ...}, freq_hz}`` or
    ``{ok: False, error}``. Validated on the coupled fixture: reciprocal to
    <0.1 dB, mode conversion < −40 dB (symmetry), matched differential through.
    """
    from .run import simulate_coupled_lines

    return simulate_coupled_lines(
        pcb_path, f_max_hz=f_max_hz, lambda_frac=lambda_frac,
        end_criteria=end_criteria, n_freq=n_freq, nr_timesteps=nr_timesteps,
        sim_dir=sim_dir,
    )


def openems_emit_coupled_pair(
    out_path: str,
    width_mm: float = 0.2,
    gap_mm: float = 0.2,
    h_mm: float = 0.2,
    eps_r: float = 4.4,
    loss_tangent: float | None = None,
    material: str | None = None,
    length_mm: float = 40.0,
    board_w_mm: float = 8.0,
    solder_mask: dict | bool | None = None,
    fab_profile: str | None = None,
) -> dict:
    """Issue SR-590 — write a parametric coupled-microstrip fixture to calibrate
    the crosstalk model against, and report where it sits vs the measured
    envelope.

    Two x-propagating F.Cu traces (nets DP/DN) of ``width_mm``, separated
    edge-to-edge by ``gap_mm``, over a full B.Cu ground pour at dielectric
    height ``h_mm``, with four port footprints (P1/P2 near, P3/P4 far). This is
    the family the SR-91 study swept; the emitter is **deterministic** (UUIDs are
    uuid5-seeded from the geometry), so identical parameters produce identical
    bytes and a study is reproducible.

    No solver and no openEMS bindings — this only writes a board. Feed the
    result to ``openems_measure_crosstalk`` to get the full-wave k, then
    ``openems_fit_crosstalk_model`` over ≥ 3 geometries to fit A,B.

    The returned ``envelope`` says whether (s/h, w/h) lands inside the region
    the shipped terms were actually measured on — outside it the width-blind
    form is extrapolating, which is where its ±25–40 % residual lives. Returns
    ``{ok, pcb_path, geometry, k_model: {shipped_ipc, shipped_calibrated,
    shipped_width_aware}, envelope, caveats}`` or ``{ok: False, error}``.
    ``shipped_width_aware`` (SR-590) is the most accurate of the three — 4.6 %
    mean on held-out geometries vs 16.0 % for ``shipped_calibrated`` — and is
    the one the router does NOT use.

    ``loss_tangent`` / ``material`` declare the laminate in the emitted
    stackup. Both default to declaring **nothing** rather than to the literal
    ``FR4`` / ``0.02`` this used to hardcode beside whatever ``eps_r`` the
    caller chose -- asking for a Rogers 4350B coupon produced a file naming
    FR4 with a Df 5.4x too large (SR-1286). ``fab_profile`` declares that fab's
    published solder mask in the stackup, ``solder_mask`` another (``False`` =
    bare); neither is bare copper with a warning (SR-3500).
    """
    from silkrein.analysis.analysis.impedance import (
        coupled_microstrip_coupling,
        coupled_microstrip_coupling_width_aware,
    )
    from silkrein.core.authoring.mask_default import choose_mask
    from silkrein.em.openems.xtalk import MODEL_CAVEATS, emit_coupled_pair_pcb, envelope_check

    try:
        choice = choose_mask(solder_mask, fab_profile)
        path = emit_coupled_pair_pcb(
            out_path, width_mm=width_mm, gap_mm=gap_mm, h_mm=h_mm,
            eps_r=eps_r, loss_tangent=loss_tangent, material=material,
            length_mm=length_mm, board_w_mm=board_w_mm, solder_mask=choice)
    except (ValueError, OSError) as exc:
        return {"ok": False, "error": str(exc)}

    return choice.label({
        "ok": True,
        "pcb_path": str(path),
        "geometry": {
            "width_mm": width_mm, "gap_mm": gap_mm, "h_mm": h_mm,
            "eps_r": eps_r, "length_mm": length_mm,
            "board_w_mm": board_w_mm,
        },
        "k_model": {
            "shipped_ipc": round(
                coupled_microstrip_coupling(h_mm, gap_mm), 5),
            "shipped_calibrated": round(
                coupled_microstrip_coupling(h_mm, gap_mm, calibrated=True), 5),
            "shipped_width_aware": round(
                coupled_microstrip_coupling_width_aware(
                    h_mm, gap_mm, width_mm), 5),
        },
        "envelope": envelope_check(width_mm, gap_mm, h_mm),
        "caveats": list(MODEL_CAVEATS),
    })


def openems_emit_coupled_stripline(
    out_path: str,
    width_mm: float = 0.2,
    gap_mm: float = 0.2,
    b_mm: float = 0.4,
    eps_r: float = 4.4,
    loss_tangent: float | None = None,
    material: str | None = None,
    length_mm: float = 40.0,
    board_w_mm: float = 8.0,
) -> dict:
    """Issue SR-609 — write a parametric coupled-**stripline** fixture: two buried
    strips centred between two ground planes.

    The stripline sibling of ``openems_emit_coupled_pair``. Same DP/DN traces,
    but on ``In1.Cu`` midway between F.Cu and In2.Cu pours (a 4-layer board
    KiCad loads; B.Cu is empty), with ``b_mm`` the
    **plane-to-plane** separation (each dielectric half is ``b_mm/2``). The
    ratio the coupling model takes is ``s/b``.

    Feed the result to ``openems_measure_crosstalk``, which detects stripline
    from the stackup and switches boundary conditions, ports and the analytic
    reference automatically — you do not pass a kind anywhere.

    ⚠ ``k_model.shipped_ipc`` is the IPC-2141A stripline term (A=0.347, B=2.9),
    which had **no measured basis** when this fixture was written. The SR-590
    item-2 grid has since measured 16 points on it and found it over-predicts
    full-wave coupling by **24–351 %**, worsening with width. The fitted
    replacement is reported alongside as ``shipped_width_aware``
    (``0.1143·(w/b)^-0.6960·e^(-3.1012·s/b)``, 2.2 % mean on held-out
    geometries) — prefer it, and note the router still runs the IPC term.

    Returns ``{ok, pcb_path, geometry, k_model: {shipped_ipc,
    shipped_calibrated, shipped_width_aware}, envelope, caveats}`` or
    ``{ok: False, error}``. ``shipped_calibrated`` is ``None``: the stripline
    replacement is width-aware, so no width-blind calibrated pair exists.
    ``envelope.within`` is judged against the measured **stripline** envelope
    (s/b 0.25–2.0, w/b 0.25–1.0) — it was microstrip-only before SR-590 item 2.

    ``loss_tangent`` / ``material`` declare the laminate in the emitted
    stackup (both dielectrics). Both default to declaring **nothing** rather
    than to the literal ``FR4`` / ``0.02`` this used to hardcode beside
    whatever ``eps_r`` the caller chose (SR-1286).
    """
    from silkrein.analysis.analysis.impedance import (
        coupled_stripline_coupling,
        coupled_stripline_coupling_width_aware,
    )
    from silkrein.em.openems.xtalk import (
        MODEL_CAVEATS,
        emit_coupled_stripline_pcb,
        envelope_check,
    )

    try:
        path = emit_coupled_stripline_pcb(
            out_path, width_mm=width_mm, gap_mm=gap_mm, b_mm=b_mm,
            eps_r=eps_r, loss_tangent=loss_tangent, material=material,
            length_mm=length_mm, board_w_mm=board_w_mm,
        )
    except (ValueError, OSError) as exc:
        return {"ok": False, "error": str(exc)}

    return {
        "ok": True,
        "pcb_path": str(path),
        "geometry": {
            "kind": "stripline",
            "width_mm": width_mm, "gap_mm": gap_mm, "b_mm": b_mm,
            "s_over_b": round(gap_mm / b_mm, 4),
            "eps_r": eps_r, "length_mm": length_mm,
            "board_w_mm": board_w_mm,
        },
        "k_model": {
            "shipped_ipc": round(coupled_stripline_coupling(b_mm, gap_mm), 5),
            # No width-BLIND stripline calibration exists — SR-590 item 2's
            # fitted replacement carries a width term, so it lands below.
            "shipped_calibrated": None,
            "shipped_width_aware": round(
                coupled_stripline_coupling_width_aware(
                    b_mm, gap_mm, width_mm), 5),
        },
        "envelope": envelope_check(width_mm, gap_mm, b_mm, kind="stripline"),
        "caveats": list(MODEL_CAVEATS),
    }


@one_solve_at_a_time
def openems_measure_crosstalk(
    pcb_path: str,
    f_max_hz: float = 10e9,
    lambda_frac: int = 40,
    nr_timesteps: int = 40000,
    end_criteria: float = 1e-4,
    n_freq: int = 401,
    peak_f_min_hz: float = 2e8,
    sim_dir: Optional[str] = None,
) -> dict:
    """Issue SR-590 — measure NEXT/FEXT full-wave on a coupled pair and compare
    against both shipped coupling models.

    Runs the 4-port FDTD (four engine runs — slow, ~30–90 s per point; confirm
    ``openems_status().available`` first) on a board carrying two parallel
    x-propagating DP/DN traces over a plane — e.g. one written by
    ``openems_emit_coupled_pair`` — then extracts the peaks. Port convention:
    drive P1 → ``NEXT = |S21|``, ``THRU = |S31|``, ``FEXT = |S41|``.

    ``k_fdtd`` is ``max_f |S21|``: for a matched symmetric coupled pair the
    backward response peaks at exactly the coupling coefficient, which is what
    makes the NEXT peak the natural full-wave measurement of the IPC ``k``.
    **FEXT is reported, never fitted** — it comes from even/odd-mode velocity
    mismatch and has no counterpart in the single-k form.

    Check ``validation.passive`` / ``reciprocal_lt_1dB`` before believing a
    point: an unstable run reads as a number just like a good one. Returns
    ``{ok, geometry, kind, s_over_h, k_fdtd, k_analytic,
    k_analytic_calibrated, k_analytic_width_aware, rel_err_vs_fdtd, peaks,
    envelope, floor, line, eps_eff_check, line_referenced, validation,
    sim_path, caveats}`` or ``{ok: False, error}``. All three analytic models
    are reported per point (SR-701), so one measurement shows the shipped IPC
    term, the width-blind calibrated term and the width-aware surface side by
    side — ``k_analytic_calibrated`` is ``None`` for stripline, where no
    width-blind calibration was ever fitted.
    """
    backend = OpenEMSBackend()
    avail = backend.available()
    if not avail["available"]:
        return {"ok": False, "error": avail["reason"]}
    from .xtalk import run_calibration_point

    try:
        return run_calibration_point(
            pcb_path, f_max_hz=f_max_hz, lambda_frac=lambda_frac,
            nr_timesteps=nr_timesteps, end_criteria=end_criteria,
            n_freq=n_freq, peak_f_min_hz=peak_f_min_hz, sim_dir=sim_dir,
        )
    except (RuntimeError, ValueError, OSError) as exc:
        return {"ok": False, "error": str(exc)}


def openems_fit_crosstalk_model(
    s_over_h: list[float],
    k_measured: list[float],
    w_over_h: Optional[list[float]] = None,
    kind: str = "microstrip",
    loo_mean_max: float = 0.2026,
) -> dict:
    """Fit the coupling terms to measured couplings and grade
    them against the enrollment bar. **Two arms: width-blind and width-aware.**

    Pure math, no solver: pass the ``s_over_h`` / ``k_fdtd`` pairs collected
    from ``openems_measure_crosstalk``, and ``w_over_h`` for the same points.

    * The **width-blind** arm fits ``k = A·e^(−B·s/h)`` (≥ 3 points, all k > 0,
      ≥ 2 distinct s/h) and scores it against the shipped terms for ``kind``.
    * The **width-aware** arm (``width_aware``, needs ``w_over_h``) fits
      ``A(w/h)·e^(−B(w/h)·s/h)`` — the form the shipped
      ``coupled_*_coupling_width_aware`` functions actually use. Before SR-701
      this arm did not exist, so the gate graded a form nobody intended to
      enroll while the models that are 3–70× more accurate went unjudged.
      Requires ≥ 3 distinct w/h and ≥ 2 distinct s/h *within each* w/h group.

    ``kind`` selects the reference models and the fitting form. ``"stripline"``
    scores against the IPC stripline terms (0.347/2.9), reports
    ``errors.shipped_calibrated: None`` (no width-blind stripline calibration
    was ever fitted), and holds B width-independent — a homogeneous TEM medium
    sets the decay by geometry ratio alone (measured: 1.4 % spread across the
    grid, versus 23 % for microstrip).

    The gate exists because SR-375 was a term fit to one geometry that shipped
    and was later proven an artifact (reverted in SR-479). The width-aware
    arm asks for more than the width-blind one, because two extra parameters
    have to earn their place: its leave-one-out error must land strictly
    **below the width-blind arm's** on the same folds. A richer model always
    wins in-sample.

    ``loo_mean_max`` defaults to **0.2026**, the shipped microstrip fit's own
    leave-one-out score over the SR-91 points — *not* the 14 % figure in
    ``LIMITATIONS.md``, which is in-sample. Comparing a candidate's
    out-of-sample error to the incumbent's in-sample error would be the wrong
    comparison, so the honest bar is used.

    ``ready=True`` is necessary, not sufficient: flipping a default still gates
    on the full floor set. Returns ``{ok, n_points, kind, fit, errors:
    {fitted, shipped_ipc, shipped_calibrated}, holdout, enrollment,
    width_aware: {ran, fit, errors, holdout, enrollment} | {ran: False,
    reason}, caveats}`` or ``{ok: False, error}``.
    """
    from .xtalk import crosstalk_calibration_report

    try:
        report = crosstalk_calibration_report(
            s_over_h, k_measured, w_over_h=w_over_h, kind=kind,
            loo_mean_max=loo_mean_max,
        )
    except (ValueError, TypeError) as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, **report}



def openems_antenna_setup_check(
    f0_hz: float,
    air_margin_mm: float,
    boundary: str = "MUR",
    z_air_above_mm: float | None = None,
    z_air_below_mm: float | None = None,
    end_criteria: float | None = None,
    resolution_mm: float | None = None,
) -> dict:
    """Issue SR-583 — grade a proposed **antenna** setup before spending a run.

    Pure math, no solver, no bindings needed. Every default in this package is
    tuned for copper that must NOT radiate, and each wrong one fails *silently*
    on a radiator — you get a plausible pattern, not an error:

    * ``boundary`` — ``MUR`` is the transmission-line default and reflects a few
      percent of every obliquely-incident wave. A radiator needs ``PML_8``.
    * ``air_margin_mm`` — must clear **both** λ₀/4 (out of the reactive near
      field) **and** the PML depth in cells. MEASURED: at λ/30 the λ/4 margin is
      7.5 cells while PML_8 is 8, so the copper lands inside the absorber and
      the run returns a *negative* radiated power. Pass ``resolution_mm`` or
      only the first requirement is checked.
    * ``z_air_above_mm`` / ``z_air_below_mm`` — ``air_margin_mm`` has never
      controlled z. Set them, or z keeps the guided-line default (at least
      6 mm each side, #103).
    * ``end_criteria`` — a resonant antenna rings down slowly; 1e-4 truncates
      into the tail.

    Returns ``{ok, lambda0_mm, required_margin_mm, margin_cells, pml_cells,
    problems, warnings}``. ``ok`` is False when a setting would invalidate the
    far field rather than merely degrade it.
    """
    from .farfield import antenna_defaults_check

    try:
        return antenna_defaults_check(
            f0_hz, air_margin_mm=air_margin_mm, boundary=boundary,
            z_air_above_mm=z_air_above_mm, z_air_below_mm=z_air_below_mm,
            end_criteria=end_criteria, resolution_mm=resolution_mm)
    except (ValueError, TypeError) as exc:
        return {"ok": False, "error": str(exc)}


@one_solve_at_a_time
def openems_antenna_selftest(
    control: str = "dipole",
    f0_hz: float | None = None,
    lambda_frac: int | None = None,
    sim_dir: str | None = None,
) -> dict:
    """Issue SR-583 — run a **known-answer control** for the far-field oracle.

    A far-field pattern always *looks* reasonable, which is the SR-91 trap ("a
    clean exit with no peaks proves nothing") at its worst. Both SR-583 bugs
    produced entirely plausible patterns — one while radiating nothing at all.
    So the only thing worth running before trusting an antenna number is a
    structure whose answer is known independently of the solver.

    ``control`` picks which, and they are **not** interchangeable:

    * ``"dipole"`` (default, ~1 min, ~59 k cells) — a half-wave dipole in free
      space: 2.15 dBi and a figure-8, from theory, no fitted constant. Validates
      the nf2ff machinery. MEASURED 2.06 dBi (−0.09 dB), nulls −172 dB along the
      wire, η_rad 0.979, E-plane matching ``cos(π/2·cosθ)/sinθ`` within 0.06 dB
      everywhere. But it is a bare wire in vacuum, and it sits at the origin —
      which is why it stayed green through a phase-centre unit bug that a
      non-zero centre exposes immediately.
    * ``"patch"`` (~25 s, ~378 k cells) — a probe-fed rectangular patch on
      Rogers 5880: a dielectric, a **finite ground plane**, and a feed through
      the board, i.e. what a PCB antenna actually is. MEASURED 7.96 dBi, η_rad
      0.955, F/B 17.9 dB, broadside peak. Also returns ``resonance`` (a band
      ``|S11|`` sweep): the cavity-model synthesis lands **4 % low** once
      discretised, so size a real radiator on the measured resonance.
    * ``"both"`` — runs both and returns ``{ok, passed, dipole, patch}``.
      ``passed`` is True only if both controls passed. This is the honest bar.

    ``f0_hz`` / ``lambda_frac`` default per control (1 GHz / λ40 for the dipole,
    2.45 GHz / λ30 for the patch) rather than sharing one number, because the
    dipole's answer is frequency-free and the patch's substrate is not.

    Returns ``{ok, control: {passed, checks}, metrics, e_plane, h_plane, setup,
    engine_health, sim_path}`` (plus ``patch`` / ``resonance`` for the patch),
    or ``{ok: False, error}``.
    """
    backend = OpenEMSBackend()
    avail = backend.available()
    if not avail["available"]:
        return {"ok": False, "error": avail["reason"]}
    from .farfield import simulate_dipole_farfield, simulate_patch_farfield

    which = str(control).lower()
    if which not in ("dipole", "patch", "both"):
        return {"ok": False,
                "error": f"control must be dipole|patch|both, got {control!r}"}

    def _dipole(sd):
        kw = {"sim_dir": sd}
        if f0_hz is not None:
            kw["f0_hz"] = f0_hz
        if lambda_frac is not None:
            kw["lambda_frac"] = lambda_frac
        return simulate_dipole_farfield(**kw)

    def _patch(sd):
        kw = {"sim_dir": sd}
        if f0_hz is not None:
            kw["f0_hz"] = f0_hz
        if lambda_frac is not None:
            kw["lambda_frac"] = lambda_frac
        return simulate_patch_farfield(**kw)

    try:
        if which == "dipole":
            return _dipole(sim_dir)
        if which == "patch":
            return _patch(sim_dir)
        dip = _dipole(None if sim_dir is None else f"{sim_dir}_dipole")
        pat = _patch(None if sim_dir is None else f"{sim_dir}_patch")
        return {
            "ok": bool(dip.get("ok") and pat.get("ok")),
            "passed": bool(dip.get("control", {}).get("passed")
                           and pat.get("control", {}).get("passed")),
            "dipole": dip,
            "patch": pat,
        }
    except (RuntimeError, ValueError, OSError) as exc:
        return {"ok": False, "error": str(exc)}

@one_solve_at_a_time
def openems_synthesize_ifa(
    f0_hz: float = 2.45e9,
    eps_r: float = 4.4,
    h_mm: float = 0.8,
    height_mm: float = 5.0,
    trace_width_mm: float = 0.6,
    feed_frac: float = 0.25,
    gnd_len_mm: float = 30.0,
    gnd_width_mm: float = 40.0,
    antenna_depth_max_mm: float | None = None,
    out_pcb: str | None = None,
    max_iter: int = 5,
    tol_pct: float = 1.0,
    meander_limbs: int = 0,
    meander_amplitude_mm: float = 0.0,
    tune_tap: bool = False,
    match_target_db: float = -10.0,
    loss_tangent: float | None = None,
    dielectric_model: str = "constant_kappa",
    copper_conductivity_s_per_m: float | None = None,
    polish: bool = True,
    polish_max_iter: int | None = None,
    arm_iter_per_tap: int | None = None,
    feed_frac_bounds: list | None = None,
    band_span: float | None = None,
    n_band: int | None = None,
    farfield_at_resonance: bool | None = None,
    copper_thickness_mm: float | None = None,
    df_band_hz: list | None = None,
    n_poles: int | None = None,
    band_hz: list | None = None,
    s11_max_db: float | None = None,
    r_tol_ohm: float | None = None,
    tune_height: bool | None = None,
    height_max_mm: float | None = None,
    x_tol_ohm: float | None = None,
    verify_match: bool | None = None,
    emit_match: bool = False,
    parts_model: str | None = None,
    solder_mask: dict | bool | None = None,
    fab_profile: str | None = None,
    sim_dir: str | None = None,
    keep_sim_dirs: str = "best",
    detail: str = "compact",
) -> dict:
    """Issue SR-583 slice B — synthesize a PCB **inverted-F antenna**, tune it
    against the solver, and optionally emit the copper as a ``.kicad_pcb``.
    The result is the compact view; ``full_record`` is the file.

    ⚠ **The resonance is rig-dependent (SR-2189).** The tuner meshes the copper
    at the trace width; the SR-767 gate meshes it at 0.30 mm and reads
    **higher** on the same copper (+2.2 % at 2.44 GHz), so
    ``converged`` on a coarse cell can be a board the gate refuses.
    ``polish=True`` (default) finishes on the verdict mesh (0.30 mm cell,
    1.5 mm background, gridded the gate's way, SR-2206; ~2 extra solves);
    ``best``/``converged`` then describe that rig and ``polish.mesh_shift_pct``
    is the disagreement. Read ``mesh_bias`` either way — ``exceeds_tol`` means
    ``converged`` is a coarse-rig statement. The gate on the EMITTED board is
    the oracle.

    ⚠ **Cost and cancel.** 2–3 coarse solves at ~2 min plus the polish. A
    client abort returns an error at once but the solve runs on and
    its result is dropped; do not start another solve meanwhile.

    ⚠ **The counterpoise is never widened to fit the arm:** an arm or
    fold needing a longer edge than ``gnd_width_mm`` is refused, with the
    edge it needs, before any solve. ⚠ **Read ``best.control.checks`` before
    any number**: ``feed_and_short_touch_the_radiator`` exists because a folded
    arm whose tap misses returns a plausible ``Zin`` through stray
    capacitance. ⚠ **The substrate is lossless unless you pass
    ``loss_tangent``** (FR4 ≈ 0.02) and the copper PEC unless you pass
    ``copper_conductivity_s_per_m`` (5.8e7): by default η_rad and bandwidth
    are upper bounds (SR-593, SR-1345); the copper is BARE unless you pass
    ``fab_profile`` / ``solder_mask``. ⚠ **Read ``coverage`` / ``bw_10db_hz``,
    not just the match**: a deep |S11| on f0 with a narrow band will not
    survive a real board. ⚠ The counterpoise is a bare rectangle: a battery
    or a hand beside the antenna detunes it.

    **Band coverage is the objective when you declare one (SR-2192).**
    ``band_hz=[lo, hi]`` + ``s11_max_db`` (the bar; defaults to
    ``match_target_db``): every solve reports ``resonance.coverage`` from its
    own sweep (covered / uncovered spans with interpolated edges,
    ``covered_frac``, ``worst_db`` at ``worst_f_hz``), ``result["coverage"]``
    is ``best``'s, ``best`` ranks on coverage first (fraction, then the worst
    point; SR-2193's f0 rule breaks ties), ``converged`` means covered too, and
    the ``band_covered_at_bar`` check grades it (SR-2649).
    ``r_tol_ohm`` (10 Ω): with ``tune_tap`` the tap loop steps while
    ``|R − 50| > r_tol_ohm``. ``match`` reports each part of the objective.

    **The closed form is not trusted, by design.** A bracketed quarter-wave
    start, a solve, a correction on the quarter-wave law, repeat.
    ``height_mm`` is a packaging input — it trades bandwidth against keepout
    and counts toward the quarter wave — and is held unless ``tune_height``
    is on. Measured numbers: ``kicad_mcp/docs/antenna_workflow.md``.

    **Three search knobs, not interchangeable.** ``meander_limbs`` /
    ``meander_amplitude_mm`` fold the arm (SR-744; set both, limbs **even**,
    limb gap ≥ 0.3 mm; the tuner corrects on the fold's effective length,
    SR-836). ``tune_tap`` adds the 2-D search over ``(arm, feed_frac)``,
    the **R** axis — needed sub-GHz, where R at resonance is 2.5–4.5 Ω and
    the arm cannot raise it; each tap step re-runs the arm loop because the
    tap moves the frequency too. ``tune_height`` (SR-2272, needs ``tune_tap``)
    adds the **X** axis: the arm height is stepped by ``−X/slope`` while the
    series reactance AT THE DIP exceeds ``x_tol_ohm`` (10 Ω), once R is
    within tolerance or the tap cannot move. The first step uses a slope
    measured at 2.4–2.5 GHz (−11 Ω/mm); outside that no X-driven step is
    taken (#515). The board's own secant follows; each step is capped
    at half the height and clamped to ``height_max_mm`` (default 2× the
    start; pass the packaging's keepout). ``height_steps`` /
    ``height_law`` record it, every ``history`` row names the ``knob`` that
    moved, and ``best.control.checks`` gains
    ``series_reactance_zeroed_at_the_dip``; with the knob off,
    ``height_hint`` names it when X is the residual. An unmet objective
    also carries ``lumped_match`` (SR-2415), the L network at the feed;
    ``verify_match`` / ``emit_match`` solve/emit it. ``parts_model=
    "typical_0402"`` (#150) picks it through real 0402 parts and pads, on the
    power delivered, and ``emit_match`` reads that grade; ``lumped_match.
    real_part`` holds both grades. Pass it above 3 GHz.

    ``antenna_depth_max_mm`` caps copper depth (SR-2626; see ``antenna_depth``).

    ``dielectric_model`` chooses how tan δ is realized, pinned at f0; the
    models' answers differ (4 points of η_rad on the SR-744 fold, SR-1183) —
    pass ``"djordjevic"`` when an efficiency is quoted.

    **Solver knobs this tool reaches (SR-2183)**, each ``None`` = the library's
    default, so ``best.setup`` is the record of what ran: ``band_span`` /
    ``n_band`` (sweep window as a fraction of f0, and points; ±40 % / 201),
    ``farfield_at_resonance`` (the pattern at the measured resonance,
    SR-1183), ``copper_thickness_mm`` (35 µm), ``df_band_hz`` ``[lo, hi]`` /
    ``n_poles`` (the Djordjevic fit), ``arm_iter_per_tap`` /
    ``feed_frac_bounds`` ``[lo, hi]`` (the 2-D search's per-tap arm budget
    and the tap's range), ``polish_max_iter``. Sub-GHz the coarse rig alone
    is not enough (SR-1127: λ/30 mis-read 868 MHz by ~2.3 %); ``polish``
    closes that.

    **Disk (SR-2199).** Solves go in ``sim_dir/<pass>_i<n>`` (SR-2366);
    ``keep_sim_dirs``: ``"best"`` (default), ``"all"``, ``"none"``.
    ``solver_time`` sums every solve.

    With ``out_pcb`` the copper is a 2-layer board with a real
    ``copperpour not_allowed`` keepout (SR-662), the radiator as footprint
    ``AE1`` carrying its port (SR-2195, SR-2442), and the whole record
    ``<stem>.ifa_result.json`` (``full_record``; else under ``sim_dir``).
    A board already there is kept with sidecars as
    ``<stem>.replaced-<n>.*`` (``replaced_board``; no solve to restore).
    The result is the compact view (``board.port``, ``best_pick``,
    ``coverage``, ``match``, ``best.control.checks``, ``lumped_match``,
    ``solver_time``, ``steps``); ``detail="full"`` is all of it.
    With ``tune_tap=True``, ``best`` is the solve that clears
    ``match_target_db`` at f0 (on frequency first, then the deeper match), or
    the deepest |S11| at f0 when none does; ``best_pick.reason`` says which
    (SR-2193).

    ``tol_pct`` below the sweep grid (0.40 % of f0 at the defaults) raises
    the grid for free (SR-2198, ``resolution`` says what was used); an arm
    step the mesh cannot represent stops the tune with ``mesh-limited`` in
    ``stop_reason``. Polish is the way past it.
    """
    from .ifa_geometry import SIM_DIR_POLICIES, board_edge_clearance_mm, prune_sim_dirs
    from .ifa_keep import keep_replaced_board
    from .ifa_lumped_match import emit_caution, emit_refusal
    from .ifa_result_view import DETAIL_LEVELS, finish_ifa_result
    if keep_sim_dirs not in SIM_DIR_POLICIES:
        return {"ok": False, "error": (f"keep_sim_dirs must be one of "
                                       f"{SIM_DIR_POLICIES}, got {keep_sim_dirs!r}")}
    if detail not in DETAIL_LEVELS:
        return {"ok": False, "error": (f"detail must be one of {DETAIL_LEVELS}, "
                                       f"got {detail!r}")}
    backend = OpenEMSBackend()
    avail = backend.available()
    if not avail["available"]:
        return {"ok": False, "error": avail["reason"]}
    from .ifa import emit_ifa_board, tune_ifa
    from .ifa_tune import solver_time, verdict_mesh_for

    meander = ({"n_limbs": int(meander_limbs),
                "amplitude_mm": float(meander_amplitude_mm)}
               if meander_limbs and meander_amplitude_mm > 0 else None)
    # SR-2183: forwarded only when set, so the library's defaults stay the
    # single source and an unset knob is absent from the call, not re-stated.
    knobs = {
        "polish_max_iter": polish_max_iter,
        "arm_iter_per_tap": arm_iter_per_tap,
        "feed_frac_bounds": (tuple(feed_frac_bounds)
                             if feed_frac_bounds is not None else None),
        "band_span": band_span,
        "n_band": n_band,
        "farfield_at_resonance": farfield_at_resonance,
        "copper_thickness_mm": copper_thickness_mm,
        "df_band_hz": tuple(df_band_hz) if df_band_hz is not None else None,
        "n_poles": n_poles,
        # SR-2192: the brief's band and bar, and the R tolerance of the tap loop.
        "band_hz": tuple(band_hz) if band_hz is not None else None,
        "s11_max_db": s11_max_db,
        "r_tol_ohm": r_tol_ohm,
        # SR-2272: the height knob — on only when asked, bounded by the brief.
        "tune_height": tune_height,
        "height_max_mm": height_max_mm,
        "x_tol_ohm": x_tol_ohm,
        # SR-2415: one verifying solve of the L match on the verdict mesh.
        "verify_match": verify_match,
        "parts_model": parts_model,      # #150: picks the match through real parts
        # SR-2626: the antenna region's depth, the brief's other board bound.
        "antenna_depth_max_mm": antenna_depth_max_mm,
        # SR-3305 / SR-3500: the declared mask, else the fab profile's published coat.
        "solder_mask": solder_mask, "fab_profile": fab_profile,
        # SR-3396: the ground is inset by the board project's edge clearance.
        "edge_clearance_mm": board_edge_clearance_mm(out_pcb) if out_pcb else None,
    }
    knobs = {k: v for k, v in knobs.items() if v is not None}
    try:
        t = tune_ifa(
            f0_hz=f0_hz, max_iter=max_iter, tol_pct=tol_pct, sim_dir=sim_dir,
            eps_r=eps_r, h_mm=h_mm, height_mm=height_mm,
            trace_width_mm=trace_width_mm, feed_frac=feed_frac,
            gnd_len_mm=gnd_len_mm, gnd_width_mm=gnd_width_mm,
            meander=meander, tune_tap=tune_tap,
            match_target_db=match_target_db,
            loss_tangent=loss_tangent, dielectric_model=dielectric_model,
            copper_conductivity_s_per_m=copper_conductivity_s_per_m,
            # SR-2274: the verdict cell is f0's (λ0/420, floor 0.30 mm).
            polish_res_fine_mm=(verdict_mesh_for(f0_hz)["res_fine_mm"]
                                if polish else None),
            polish_res_bg_mm=(verdict_mesh_for(f0_hz)["res_bg_mm"]
                              if polish else None),
            **knobs)
    except (RuntimeError, ValueError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    if not t.get("ok"):
        return t
    from .ifa_depth import antenna_depth_record
    t["antenna_depth"] = antenna_depth_record(
        t, trace_width_mm=trace_width_mm, meander=meander,
        gnd_len_mm=gnd_len_mm, antenna_depth_max_mm=antenna_depth_max_mm)
    if out_pcb:
        # SR-2415: the board carries the L match only when the agent accepts it.
        lm = t.get("lumped_match") if emit_match else None
        refusal = emit_refusal(lm) if emit_match else None
        if refusal:
            # SR-2625 FRAGILE, SR-2775 loses coverage: the block still says
            # what it predicted; the board goes out bare.
            t.setdefault("warnings", []).append(refusal)
            lm = None
        elif caution := emit_caution(lm):              # #114: emitted, but thin
            t.setdefault("warnings", []).append(caution)
        try:
            # #514: the board already there is kept under a numbered name first.
            if kept := keep_replaced_board(out_pcb):
                t["replaced_board"] = kept
        except OSError as exc:      # not kept, so neither it nor its record is replaced
            t["board"] = {"error": f"the board already at out_pcb could not be kept "
                                   f"({exc}), so the new one was not written"}
            out_pcb = None
        else:
            try:
                t["board"] = emit_ifa_board(t, out_pcb, lumped_match=lm)
            except (ValueError, OSError) as exc:
                t["board"] = {"error": str(exc)}
    # SR-2199: prune first so the sidecar records the directories that remain.
    t["sim_dirs"] = prune_sim_dirs(t, keep_sim_dirs)
    # SR-2366: the cost in one field, and each row marked kept / pruned.
    t["solver_time"] = solver_time(t["history"], t["sim_dirs"]["removed"])
    # SR-2442: the full record to disk (beside the board, else under sim_dir),
    # the compact view over the wire unless detail="full".
    return finish_ifa_result(t, detail=detail, out_pcb=out_pcb, sim_dir=sim_dir)


# The tools register() attaches, in agent-discovery order (probe → inspect → run).
@one_solve_at_a_time
def openems_antenna_gate(
    pcb_path: str,
    antenna_ref: str,
    f0_hz: float,
    port: dict | None = None,
    band_hz: list | None = None,
    s11_max_db: float = -6.0,
    resonance_tol_pct: float = 5.0,
    signal_layer: str = "F.Cu",
    ref_layer: str = "B.Cu",
    rules_only: bool = False,
    resolution_mm: float | None = None,
    min_gap_mm: float = 0.10,
    air_margin_mm: float | None = None,
    z_air_above_mm: float | None = None,
    z_air_below_mm: float | None = None,
    boundary: str = "PML_8",
    n_freq: int = 701,
    end_criteria: float = 1e-5,
    nr_timesteps: int = 90_000,
    max_cells: int = 12_000_000,
    loss_tangent: float | str | None = "stackup",
    dielectric_model: str = "constant_kappa",
    copper_conductivity_s_per_m: float | None = 5.8e7,
    f_min_hz: float | None = None,
    f_max_hz: float | None = None,
    write_verdict: bool = True,
    matching: str | None = "board",
    parts_model: str = "ideal",
    sim_dir: str | None = None,
    bodies: list | None = None,
    stackup: str | dict = "board",
    corners: bool = False,
    also_bands: list | None = None,
    enforce_corners: bool = False,
) -> dict:
    """Issue SR-767 — the end-to-end antenna **verdict**: PASS or REFUSED.

    Runs the static antenna rules (SR-583 C1-C3 keepout, SR-745 D1 substrate),
    then a one-port openEMS sweep with the SR-651 recipe (PML, λ0/4 air, CFL
    floor, slow ring-down), and grades the **in-band |S11|** against the
    declared bar plus the ``nearest_feature`` resonance
    against a tolerance. ``resonance`` is the |S11| dip when one is real:
    retune on its ``detuning_pct``. The verdict is recorded beside the board
    (``<board>.antenna_verdict.json``, keyed by the board's SHA-256) so
    ``export_fab_package(antennas=…)`` warns on a missing/stale one and
    **refuses** a REFUSED one.

    ⚠ **A client abort** (idle-timeout cancel) returns an error at once; the
    solve runs on in the background and still writes the verdict sidecar. Read
    ``engine_health`` and ``caveats`` — an unhealthy run is a refusal.
    ``resolution_mm`` defaults to the cell rule
    ``max(0.30 mm, λ0/420)``, re-meshed coarser to fit ``max_cells``;
    ``mesh_cell`` reports it. An explicit cell is kept.
    ``stackup`` is the laminate graded: ``"board"``, the file's (often not what
    a fab builds), or a fab's published one: a ``list_fab_profiles`` key, or
    ``{"fab_profile", "finished_thickness_mm", "epsilon_r_tolerance", "entry"}``.
    ``corners=True`` adds a full solve at each end of its tolerances
    (``rules_only``: only files); a miss there is a warning.
    ``enforce_corners=True``, or the spec's ``board.enforce_antenna_corners``,
    refuses a corner missed or not run.
    ⚠ **A lossless verdict is not the conservative one.** Loss walks R
    *toward* the port: an under-matched antenna (the sub-GHz case) is
    graded **harder** than reality and an over-matched one **easier**.
    ``loss_tangent`` defaults to ``"stackup"`` (the tan δ the board
    declares, else lossless); a number overrides, ``0`` is lossless.
    ``caveats`` says which; a stored verdict on another
    laminate or conductor model is **stale**.

    * ``antenna_ref`` — the antenna FOOTPRINT's designator (the radiator
      carries no net, SR-651). ``subject.found`` says whether it owns copper
      and ``rules_skipped`` the static rules that had no subject — a PASS
      with rules skipped is the |S11| half only.
      ``openems_synthesize_ifa`` emits the radiator as footprint ``AE1``.
    * ``port`` — ``{"at": [x, y], "width_mm": w, "axis": "x"|"y"}`` on the
      feed line where a reference plane still exists. **Omit it for a
      synthesized board**: it carries its port. ``rules_only=True``: the
      static rules, no solve.
    * ``band_hz`` — ``[lo, hi]``; defaults to ±2 % of ``f0_hz`` — declare the
      real band (BLE: 2.400–2.4835 GHz). ``s11_max_db`` / ``resonance_tol_pct``
      are the thresholds. ``coverage`` (SR-2192): ``covered_spans_hz``,
      ``uncovered_spans_hz``, ``covered_frac``, ``worst_db``,
      ``edges_at_bar_hz``.
    * ``also_bands`` grades a dual-band antenna on ONE solve (a second run
      replaces the record): ``[{"band_hz": [lo, hi], "f0_hz",
      "s11_max_db"}]``. ``passed`` needs every band; ``bands``: a row each.
    * The three air margins default to ``max(30 mm, λ0/4)`` at ``f0_hz``.
    * ``bodies`` (#612) puts the board in its housing, as in
      ``openems_antenna_in_product``; never recorded as the board's verdict.
    * ``copper_conductivity_s_per_m`` defaults to ``5.8e7`` (SR-1345, a
      skin-effect sheet); ``None`` is PEC.

    * ``matching="board"`` (SR-2415) grades a board carrying its L match
      behind it: ``match: "lumped"``, ``bare`` keeps the raw figures.
      ``parts_model="typical_0402"`` (#82) re-grades it with real 0402
      parts + pads in ``lumped_match.real_part`` (report-only).

    Returns ``{ok, passed, reasons, s11, coverage, resonance, rules,
    stackup, corners, engine_health, loss_model, caveats, match, port_source,
    verdict_path, …}`` or ``{ok: False, error}``.
    """
    from .antenna_gate import antenna_gate
    try:
        return antenna_gate(
            pcb_path, antenna_ref=antenna_ref, f0_hz=f0_hz, port=port,
            band_hz=band_hz, s11_max_db=s11_max_db,
            resonance_tol_pct=resonance_tol_pct, signal_layer=signal_layer,
            ref_layer=ref_layer, rules_only=rules_only,
            resolution_mm=resolution_mm, min_gap_mm=min_gap_mm,
            air_margin_mm=air_margin_mm, z_air_above_mm=z_air_above_mm,
            z_air_below_mm=z_air_below_mm, boundary=boundary, n_freq=n_freq,
            end_criteria=end_criteria, nr_timesteps=nr_timesteps,
            max_cells=max_cells, f_min_hz=f_min_hz, f_max_hz=f_max_hz,
            loss_tangent=loss_tangent, dielectric_model=dielectric_model,
            copper_conductivity_s_per_m=copper_conductivity_s_per_m,
            write_verdict=write_verdict, sim_dir=sim_dir, matching=matching,
            parts_model=parts_model, bodies=bodies, stackup=stackup, corners=corners,
            also_bands=also_bands, enforce_corners=enforce_corners)
    except (ValueError, RuntimeError, OSError) as exc:
        return {"ok": False, "error": str(exc)}


def openems_chip_antenna_check(
    pcb_path: str,
    mpn: str,
    antenna_ref: str,
    stage: str = "rules",
    reference_nets: list | None = None,
    reference: str = "record",
    nr_timesteps: int = 90_000,
    end_criteria: float = 1e-5,
    loss_tangent: float | str | None = "geometry",
    dielectric_model: str = "constant_kappa",
    copper_conductivity_s_per_m: float | None = 5.8e7,
    matching: str | None = "catalog",
    sim_dir: str | None = None,
) -> dict:
    """Issue SR-2223 — evaluate a catalog CHIP antenna (``find_antennas``) on
    THIS board: static rules always, a calibrated-surrogate solve on request.

    ⚠ **Every solve number is COMPARATIVE.** The ceramic's internals are not
    simulable (no vendor publishes them), so the chip is a surrogate — a
    dielectric block of the catalog package carrying a serpentine meander,
    its limb length calibrated on the vendor EVB to resonate at the catalog
    centre — and ``f_res`` / ``bw_10db`` / ``eta_rad`` are DELTAS of this
    board against the same surrogate on the EVB (``delta_vs_evb``): same
    rig, mesh and loss model. The element is un-tuned; ``matching="catalog"``
    applies the EVB matching network as IDEAL lumped elements at its
    port (``None`` grades the raw port; a string like ``"1.0 pF series,
    2.7 nH shunt"`` applies that, source → antenna); the result's
    ``matching`` block says what was applied, ``unmatched`` keeps the raw
    port. Values on a client's board differ, so |S11| is not the shipped
    match: the deltas measure what the ground plane does. The final
    matching values come from a VNA sweep.

    ⚠ A solve is 3–10 min on the gate mesh; one at a time (else ``busy``,
    #235). A client abort returns an error at once but the solve runs on
    in the background and its result is dropped (SR-2191/SR-2202).

    ``stage="rules"`` (default, no solver, ~1 s): the footprint's copperpour
    keepout vs the catalog's clearance rectangle (REFUSES when smaller, or
    when none encloses the chip), mounting location vs the vendor's
    (corner-mount part at a board centre refuses), board extent vs the EVB
    (warns when smaller), feed impedance by the stackup (microstrip model),
    matching slots when the vendor requires them, plus SR-583 C1/C3.
    ``stage="solve"`` runs the surrogate on the board reduced to its plane
    geometry (pour outlines minus keepouts, the clearance, the chip's pads,
    the stackup; other copper and parts are NOT drawn —
    ``geometry.assumptions`` lists every substitution). A static refusal
    skips the solve. Only parts with a recorded calibration
    (``footprints/data/chip_antenna_calibration.json``) can be solved;
    there are no fallback parameters.

    ``reference``: ``"record"`` (the calibration's EVB solve) or ``"solve"``
    (re-solve the EVB, doubling the cost). ``loss_tangent="geometry"`` uses
    the board's tan δ (lossless when undeclared, SR-593); copper is a
    skin-effect sheet at ``copper_conductivity_s_per_m`` (SR-1345).
    ``loss_model`` and ``caveats`` name what was solved.

    Returns ``{ok, stage, passed, reasons, rules, catalog, chip, …}`` plus,
    for a solve, ``{params, calibration, geometry, user, evb, delta_vs_evb,
    loss_model, caveats}``.
    """
    from .chip_antenna_static import evaluate_chip_antenna as run
    if stage == "solve":
        avail = OpenEMSBackend().available()
        if not avail["available"]:
            return {"ok": False, "error": avail["reason"]}
        run = one_solve_at_a_time(run, tool="openems_chip_antenna_check")
    try:
        return run(
            pcb_path, mpn, antenna_ref, stage=stage, reference=reference, sim_dir=sim_dir,
            reference_nets=tuple(reference_nets or ("GND",)), matching=matching,
            nr_timesteps=nr_timesteps, end_criteria=end_criteria,
            loss_tangent=loss_tangent, dielectric_model=dielectric_model,
            copper_conductivity_s_per_m=copper_conductivity_s_per_m)
    except (ValueError, RuntimeError, OSError) as exc:
        return {"ok": False, "error": str(exc)}


_TOOLS = (
    openems_status, openems_export_summary, openems_plan_region_mesh,
    openems_check_connectivity,
    openems_simulate_microstrip, openems_simulate, openems_simulate_net,
    openems_rf_net_sparams, openems_simulate_diff_pair,
    openems_emit_coupled_pair, openems_emit_coupled_stripline,
    openems_measure_crosstalk, openems_fit_crosstalk_model,
    openems_antenna_setup_check, openems_antenna_selftest,
    openems_synthesize_ifa,
    openems_antenna_gate,
    openems_emit_chip_antenna_board,
    openems_chip_antenna_check,
    one_solve_at_a_time(openems_antenna_in_product),
    one_solve_at_a_time(openems_antenna_isolation),
    one_solve_at_a_time(openems_synthesize_antenna),
    one_solve_at_a_time(openems_frame_antenna),
)


def register(mcp, wrap=lambda fn: fn) -> list[str]:
    """Attach the openEMS tools to a ``FastMCP`` instance; return their names.
    ``wrap`` is applied to each body first (the main server indexes the gate's verdict).

    Programmatic equivalent of ``@mcp.tool()`` on each (``mcp.tool()(fn)`` is
    exactly what the decorator does). Importing this module is safe without the
    openEMS bindings — the heavy ``export`` / ``run`` imports are deferred into
    the tool bodies — so calling :func:`register` from the main server never
    breaks startup on a host without the engine.
    """
    for fn in _TOOLS:
        mcp.tool()(wrap(fn))
    return [fn.__name__ for fn in _TOOLS]
