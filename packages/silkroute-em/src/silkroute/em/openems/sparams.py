"""Issue SR-95 — one-call solver-sourced S-parameters for a routed net.

Productizes the SR-288-validated general-board recipe (see
``design/openems_thin_trace_launch_2026-07-17.md``), which until now lived
only inside the solar gate test: crop a region around the net, plan a mesh
that resolves the trace and lays a corridor lattice along it, hand the plan's
knobs to the solver verbatim, then grade the run with the two independent
health signals before anyone reads the S-parameters.

The trust rule is measured, not aspirational (issue SR-288): four plausible
S-parameter sets came out of cleanly-exiting runs before the health gate
existed. ``engine_health.healthy is False`` (under-integrated — the source
was still injecting) means discard; ``None`` (late-time energy rising) is a
flag whose calibrated decider is passivity — a passive N-port cannot gain,
and every measured rig failure showed S-parameters above 0 dB long before it
faked plausible physics.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from .region import plan_region_mesh, region_of_net
from .run import simulate_net

# Passivity ceiling in dB — the calibrated rig-failure threshold used by both
# solver gates (solar SR-288, stub notch SR-95): real MUR divergence overshoots
# by tens of dB, so a small allowance over 0 dB stays discriminating while
# tolerating numerical ripple on a matched line.
PASSIVITY_MAX_DB = 0.5

# Rising-tail ceiling in dB — measured 2026-07-18 on the microstrip coupon
# (controlled matrix, scratchpad/diag_coupon_matrix.py): a slow MUR
# instability on a MUR-marginal cropped board can pollute the whole spectrum
# while passivity still squeaks under +0.5 dB (S21 phase −12° vs −87° known
# answer at tail slope +55 dB; already −118° at +21.3 dB). The benign side:
# the validated crop cavity rises +14.25 dB with 1 %-accurate poles, the
# correct coupon window +1.5 dB, solar −8.4 dB. 18 dB is the midpoint of the
# measured benign/broken gap (14.25 / 21.3) — a deliberately thin, honest
# 2-point calibration; SR-301's pre-solve gate lane is where a stronger
# discriminator lands.
RISING_TAIL_MAX_DB = 18.0


def health_verdict(result: dict, *,
                   passivity_max_db: float = PASSIVITY_MAX_DB) -> dict:
    """Grade a ``simulate_net`` / ``simulate_ports`` result: trust or not.

    Two independent signals (issue SR-288): the engine's own energy-decay trace
    (``engine_health``) and S-parameter passivity. Verdict semantics:

    * engine ``healthy is False`` (``under_integrated``) → **not trusted**,
      whatever the S-parameters look like — they are source tail.
    * engine ``ended_at_peak is True`` (SR-3499) → **not trusted**: the energy
      never decayed. ``simulate_ports`` refuses such a run itself.
    * engine ``healthy is None`` (``rising``) → indeterminate flag; the
      passivity check below is the calibrated decider — **except** a tail
      slope ≥ :data:`RISING_TAIL_MAX_DB`, which is measured-broken on its
      own (a slow MUR instability can dominate the spectrum while passivity
      still squeaks under the ceiling — see the constant's calibration).
    * any ``s_db`` sample above ``passivity_max_db`` → **not trusted** — a
      passive structure cannot gain; this is a rig failure, not physics.
    * an unparsed / missing engine log → **not trusted** — no evidence.

    Returns ``{trusted, passive, max_s_db, engine_verdict, reasons}`` where
    ``reasons`` is empty exactly when ``trusted`` is True.
    """
    engine = result.get("engine_health") or {}
    reasons: list[str] = []

    s_db = result.get("s_db") or {}
    samples = [v for vals in s_db.values() for v in (vals or [])]
    max_s_db = max(samples) if samples else None
    passive = max_s_db is not None and max_s_db <= passivity_max_db
    if max_s_db is None:
        reasons.append("no S-parameter samples to grade")
    elif not passive:
        reasons.append(
            f"non-passive S-parameters (max {max_s_db:+.1f} dB > "
            f"{passivity_max_db} dB) — rig failure, not physics")

    if not engine.get("parsed"):
        reasons.append("engine log missing or unparsed — no energy-decay "
                       "evidence to trust the run on")
    elif engine.get("healthy") is False:
        reasons.append(
            f"engine verdict {engine.get('verdict')!r} — discard: the "
            "excitation was still injecting when the run ended; the "
            "S-parameters are source tail")
    elif engine.get("ended_at_peak") is True:
        # SR-3499: the solver refuses these before any S-parameter is read
        # (``refused: "energy_never_decayed"``); a result graded here anyway
        # (a recorded one, a hand-built one) gets the same answer.
        reasons.append(
            f"engine energy ended at its peak ({engine.get('final_energy_db')} "
            "dB after the excitation) — the run never decayed; discard")
    elif (engine.get("verdict") == "rising"
          and (engine.get("tail_slope_db") or 0.0) >= RISING_TAIL_MAX_DB):
        reasons.append(
            f"engine energy rising {engine.get('tail_slope_db')} dB over the "
            f"tail (≥ {RISING_TAIL_MAX_DB} dB measured-broken threshold) — "
            "a slow MUR instability is dominating the late-time field; the "
            "spectrum is polluted even though passivity may hold. Shorten "
            "nr_timesteps to the class-validated integration window or fix "
            "the boundary condition")

    return {
        "trusted": not reasons,
        "passive": passive,
        "max_s_db": max_s_db,
        "engine_verdict": engine.get("verdict"),
        "reasons": reasons,
    }


def rf_net_sparams(
    pcb_path: Path | str,
    signal_net: str,
    *,
    f_max_hz: float,
    ref_layer: str = "B.Cu",
    z0: float = 50.0,
    anchor: str = "pads",
    margin_mm: float = 2.0,
    region_mm: Optional[tuple] = None,
    corridor_cells: int = 3,
    min_core_cells: Optional[float] = None,
    stitch_crop_nets: Optional[list] = ("GND",),
    max_cells: int = 12_000_000,
    air_margin_mm: float = 5.0,
    boundary: str = "MUR",
    end_criteria: float = 1e-4,
    nr_timesteps: int = 120_000,
    n_freq: int = 401,
    full_matrix: bool = False,
    max_ports: Optional[int] = None,
    preflight=False,
    sim_dir: Optional[str] = None,
    verbose: int = 0,
) -> dict:
    """S-parameters of a *named routed net*: plan → solve → health-gate.

    The one-call front door to the SR-288 recipe. ``f_max_hz`` is deliberately
    required: the frequency ceiling is board-class coupled (measured — plane
    cavities are MUR-stable to 4 GHz, thin-trace microstrip *needs* ~10 GHz
    so λ/50 resolves the trace, solar's routed net ran at 5 GHz) and a silent
    default would pick the wrong class for someone.

    Steps, each knob flowing verbatim from the previous stage:

    1. ``region_of_net(margin_mm)`` — crop rectangle around the net's copper
       (or pass an explicit ``region_mm``; ports must lie inside it).
    2. ``plan_region_mesh(resolve_traces=True, corridor_net=signal_net,
       draw_pads=<anchor needs pads>)`` — resolution capped at the finest
       trace, a ``corridor_cells``-across protected lattice along the net,
       the CFL ``min_gap_mm`` floor.
    3. ``simulate_net(anchor=…)`` with the plan's ``resolution_mm`` /
       ``mesh_lines`` / ``mesh_keep`` / ``min_gap_mm``, perimeter stitch
       barrels for the crop-severed nets in ``stitch_crop_nets``, and the
       120k-timestep default that leaves real decay room (the engine still
       exits early at ``end_criteria`` when it can).
    4. :func:`health_verdict` — the returned ``health.trusted`` is the
       measured trust rule; **do not** read the S-parameters when it is
       False (``health.reasons`` says why).

    ``min_core_cells`` (issue SR-302/SR-378 lane A; opt-in, default ``None`` =
    off → byte-identical) caps the mesh resolution at ``core_gap /
    min_core_cells`` where ``core_gap`` is this net's own signal→``ref_layer``
    dielectric span, so a core *thinner* than the trace is still resolved. A
    mesh coarser than the core inflates the extracted εeff/delay — measured on
    the SR-302 anchor as a spurious +15 % εeff that converged to textbook once
    the core was resolved (design/openems_302_lane_a_validation + the SR-378
    off-anchor sweep re-run, 2026-07-24). The convergence requirement is
    **≥2 cells across the core gap**: use ``min_core_cells=2`` for a
    core-resolved solve — ``=1`` bounds only the grossest under-resolution and
    can still read ~15 % high. Leave off for the shipped (trace-capped)
    behaviour.

    ``anchor="pads"`` (default) is the real-board convention — a routed
    net's true launches are its component pads. Fixture coupons without
    footprints use ``anchor="open_ends"``. Note an open-end port *loads*
    the trace end with ``z0`` — on a deliberately-open stub (e.g. a notch
    filter's resonator) that destroys the physics being asked about; port
    only real launches.

    Returns the :func:`~.run.simulate_net` shape plus ``plan`` (the full
    plan echo — knobs, ladder attempts, corridor summary) and ``health``.
    On failure: ``{ok: False, error, stage: "region"|"plan"|"solve", …}``
    with whatever partial evidence the failed stage produced.
    """
    if region_mm is not None:
        region = tuple(region_mm)
    else:
        try:
            region = region_of_net(pcb_path, signal_net, margin_mm=margin_mm)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "stage": "region"}

    draw_pads = anchor in ("pads", "both")
    try:
        plan = plan_region_mesh(
            pcb_path, region, f_max_hz=f_max_hz, max_cells=max_cells,
            air_margin_mm=air_margin_mm, resolve_traces=True,
            draw_pads=draw_pads, corridor_net=signal_net,
            corridor_cells=corridor_cells,
            ref_layer=ref_layer, min_core_cells=min_core_cells)
    except (RuntimeError, ValueError) as exc:
        return {"ok": False, "error": str(exc), "stage": "plan"}
    if not plan["ok"]:
        return {"ok": False, "error": plan["error"], "stage": "plan",
                "plan": plan}

    result = simulate_net(
        pcb_path, signal_net,
        ref_layer=ref_layer, z0=z0, full_matrix=full_matrix,
        max_ports=max_ports, f_max_hz=f_max_hz,
        resolution_mm=plan["resolution_mm"],
        air_margin_mm=air_margin_mm, boundary=boundary,
        end_criteria=end_criteria, n_freq=n_freq,
        nr_timesteps=nr_timesteps,
        mesh_override=plan["mesh_lines"], mesh_keep=plan["mesh_keep"],
        min_gap_mm=plan["min_gap_mm"], max_cells=max_cells,
        region_mm=region, anchor=anchor,
        stitch_crop_nets=list(stitch_crop_nets) if stitch_crop_nets else None,
        preflight=preflight, sim_dir=sim_dir, verbose=verbose,
    )
    if not result.get("ok"):
        stage = "preflight" if "preflight" in result else "solve"
        return {**result, "stage": stage, "plan": plan}

    return {**result, "plan": plan, "health": health_verdict(result)}
