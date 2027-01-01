"""MCP tools — spice.

Split out of ``server.py`` in SR-604; the bodies moved verbatim. Importing this
module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from typing import Optional

from silkrein.analysis import spice_error_terms, spice_models, spice_tolerance
from silkrein.analysis.spice_compare.compare import compare_candidates
from silkrein.analysis.spice_compare.result import summarize, summarize_sweep
from silkrein.parts.footprints.supply import resolve_supply
from silkrein.server.mcp_app import (
    mcp,
    simulation,
)

# The vendor-model fetch's distributor-metadata leg (SR-85) needs a supply
# lookup that analysis code may not import (SR-3092); the server installs it.
spice_models.use_supply_lookup(resolve_supply)


@mcp.tool()
def spice_backend_diagnostics() -> dict:
    """Report ngspice's location and version, or what to install if it is missing."""
    return simulation.SpiceBackend().available()


@mcp.tool()
def spice_simulate(
    source: str,
    analysis: dict,
    sources: list | None = None,
    probes: list | None = None,
    models: list | None = None,
    directives: list | None = None,
    timeout_s: int = 60,
    full_data: bool = False,
    step_at_s: float | None = None,
    settle_band_pct: float = 1.0,
) -> dict:
    """Run ngspice on a ``.kicad_sch`` / ``.kicad_pro`` / ``.cir``.

    ``analysis``: ``{"kind": "op"}``; ``ac``: ``start_hz, stop_hz,
    points_per_decade=10, sweep="dec"|"oct"|"lin"``; ``tran``: ``step_s, stop_s,
    tstart_s=0`` (+ ``fourier={freq_hz, probe}``: THD); ``dc``: ``source_ref,
    start_v, stop_v, step_v``; ``noise``: ac's + ``source_ref``, output =
    ``probes[0]``.

    M is mega, m is milli, ``4k7`` is 4.7k, in a ``.cir`` too; ``values``
    lists what was respelled, unread or mismatched.

    ``sources``: ``{ref, net_pos, net_neg, dc_v, ac_mag_v, ac_phase_deg, pulse,
    sin}``. ``probes``: nets. ``models``: a generic name (``opamp``,
    ``opamp_dual``, ``opamp_quad``, ``diode``, ``npn``, ``pnp``, ``nmos``,
    ``pmos``; device lines name ``kicad_builtin_opamp`` (in+ in- vcc vee out),
    ``Dgen``, ``Qnpn``, ``Qpnp``, ``Mnmos``, ``Mpmos``) or a vendor model
    ``{mpn, lib_path | url, subckt, ref, nodes: {port: net}, fallback}``, which
    replaces the line of ``ref`` (``add: true`` appends it). Its ``fidelity`` says what
    it is: vendor | from_datasheet | generic; without it a ``lib_path`` is ``user_supplied``
    and a ``url`` off the known vendors' sites ``unverified``. ``directives``: extra SPICE
    lines; shell and writes outside the run are refused.

    Returns ``{ok, metrics, data, model_fidelity, artifacts}`` with ``time_s`` |
    ``freq_hz`` | ``sweep_v``. ``metrics`` per probe: first, last, min, max with
    where; tran: mean, rms, ripple, frequency; with ``step_at_s``: overshoot,
    undershoot, settling. ``measured``: ``.meas``. Curves are shortened to keep
    the result under 100 kB (``curves.reduced``; extremes stay; every point is
    in ``artifacts.data``); ``full_data=True`` returns all, up to 2 MB. op:
    ``data: {node: V}``; ac: ``magnitude_db``, ``phase_deg``; noise:
    ``inoise_total``, ``onoise_total``, spectra.

    ``excluded_from_sim``: parts without a model. A failure, also of a run that
    stops early, is ``{ok: false, errors, log_tail}``. To compare parts:
    ``spice_compare_candidates``.
    """
    stop = analysis.get("stop_s") if analysis.get("kind") == "tran" else None
    return summarize(
        simulation.simulate(
            source,
            analysis,
            sources=sources or [],
            probes=probes or [],
            models=models or [],
            directives=directives or [],
            timeout_s=timeout_s,
        ),
        full_data=full_data, step_at_s=step_at_s, settle_band_pct=settle_band_pct, stop_s=stop)


@mcp.tool()
def spice_compare_candidates(
    bench: dict,
    candidates: list,
    out_dir: str,
    timeout_s: float = 60,
) -> dict:
    """Put up to 8 parts through one SPICE bench: one row of figures per part and an
    overlay plot. Use it to choose between parts; simulated, not measured.

    ``bench``: ``kind`` buck | boost: ``vin_v, vout_v, load_low_a, load_high_a, l_h,
    cout_f`` (+ ``cout_esr_ohm, l_dcr_ohm, load_edge_s, startup``); ldo: the same
    without ``l_h``; opamp: ``vcc_v, vee_v, input_low_v, input_high_v`` (+ ``gain,
    configuration, vref_v, load_ohm, load_f``). ``vref_v`` is where gain network and load
    go, mid supply if not given: give 0 for a circuit referenced to ground, such as a
    low-side current sense. Plain numbers, the unit is in the key.
    ``cout_f`` is what the capacitor has left at its DC bias.

    ``candidates``: ``{name, mpn, source, mode, parameters}``. ``parameters`` are
    datasheet numbers, each a number or ``{value, source}``: ``switching_frequency_hz`` or
    ``on_time_s``, ``min_on_time_s, min_off_time_s, rds_on_high_ohm, rds_on_low_ohm,
    peak_current_limit_a, light_load_peak_a, quiescent_current_a, switching_charge_c,
    crossover_hz, soft_start_s, vin_min_v, vin_max_v, load_max_a``; ldo: ``dropout_v,
    dropout_current_a, output_current_limit_a``; opamp: ``gbw_hz, slew_v_per_s,
    phase_margin_deg, supply_min_v, common_mode_from_vcc_v, output_high_from_vcc_v
    (-1.5 = VCC - 1.5 V), output_current_limit_a``. ``mode``: pulse_skipping |
    forced_pwm. A model file instead: ``model={lib_path | url, subckt, nodes: {port:
    net}, parts, fidelity}``, nets VIN SW OUT EN GND | INP INN VCC VEE OUT; ``fidelity``:
    vendor | from_datasheet | generic, else a ``lib_path`` is ``user_supplied``, a ``url``
    off vendors' sites ``unverified``.

    A row has droop, overshoot, settling, ripple, switching frequency and efficiency,
    each with its ``fidelity`` and the assumed numbers it hangs on. ``ranking`` never
    crosses fidelities; only vendor and from_datasheet are ranked. ``status`` other than
    ok (no_regulation, too_short, outside_limits, …) has reasons and no figures. ``out_dir``
    gets decks, full waveforms and ``overlay.html``.
    """
    return compare_candidates(bench, candidates, out_dir=out_dir, timeout_s=timeout_s)


# Decisions behind it: SR-2615
@mcp.tool()
def spice_sweep_parameter(
    source: str,
    analysis: dict,
    parameter: dict,
    sources: list | None = None,
    probes: list | None = None,
    models: list | None = None,
    directives: list | None = None,
    timeout_s: int = 60,
    full_data: bool = False,
) -> dict:
    """Run a SPICE analysis over a parameter sweep.

    Equivalent to ngspice's ``.step``; each point is a ``spice_simulate`` result,
    shortened so that all points together stay small (``full_data`` as there).

    ``parameter`` is one of:

    * ``{"kind": "component", "ref": "R1", "values": ["1k", "10k", "100k"]}``
      — rewrites the component's value in the SPICE netlist between
      iterations, for R / L / C and a DC-only source line. On a subcircuit
      part (``"ref": "U1", "values": ["OPA", "OPB"]``) it swaps the model
      name and keeps the nodes, so the candidates must share a port order; a
      mismatch is a failure. Define them in ``directives``, or as vendor
      ``models`` entries with ``subckt`` and no ``nodes`` (each point loads
      only its own). Other device lines are refused. Values follow the
      SCHEMATIC convention: M is mega, m is milli, ``4k7`` is
      4.7k; each point's ``netlist_value`` is the SPICE spelling written
      (``"1M"`` → ``1Meg``).
    * ``{"kind": "source", "ref": "V1", "field": "dc_v",
      "values": [0.5, 1.0, 2.0]}`` — varies an injected source's ``dc_v`` /
      ``ac_mag_v`` / ``ac_phase_deg`` per iteration. The source must be
      present in the ``sources`` list.

    Returns ``{"ok", "parameter", "points":[{"value","result":<sim>}, ...],
    "failures":[...], "values"}`` — ``values`` as in ``spice_simulate``,
    plus the swept values that were respelled or could not be read.
    """
    return summarize_sweep(simulation.sweep_parameter(
        source,
        analysis=analysis,
        parameter=parameter,
        sources=sources or [],
        probes=probes or [],
        models=models or [],
        directives=directives or [],
        timeout_s=timeout_s,
    ), full_data=full_data)


def _over_temperature(fn, source: str, temperatures_c: list | None, **kw) -> dict:
    """One run, or one per temperature (#467) with the envelope across them."""
    if temperatures_c is None:
        return fn(source, **kw)
    return spice_error_terms.over_temperature(
        fn, source, temperatures_c=temperatures_c, **kw)


@mcp.tool()
def spice_monte_carlo(
    source: str,
    analysis: dict,
    measure: dict,
    runs: int = 200,
    seed: int = 0,
    distribution: str = "uniform",
    limits: dict | None = None,
    parts: list | dict | None = None,
    tolerances: dict | None = None,
    components: list | None = None,
    default_tolerance_pct: dict | None = None,
    sources: list | None = None,
    probes: list | None = None,
    models: list | None = None,
    directives: list | None = None,
    histogram_bins: int = 10,
    return_samples: bool = True,
    timeout_s: int = 60,
    error_terms: dict | str | None = None,
    temperatures_c: list | None = None,
) -> dict:
    """Run a Monte Carlo over component tolerances: distribution of one measured scalar, pass rate
    against ``limits``, dominant components.

    ``source``/``analysis``/``sources``/``probes``/``models``/``directives``
    are ``spice_simulate``'s (kind ``op``|``ac``|``tran``|``dc``).
    ``measure={"probe": "VOUT", "stat": …}``: op ``value``; ac
    ``magnitude_db_at``/``phase_deg_at`` (+``at_hz``), ``cutoff_hz``
    (``drop_db=3``), ``peak_db``, ``peak_hz``; tran/dc ``final``, ``max``,
    ``min``, ``at_time`` (+``at_s``) / ``at_sweep`` (+``at_v``).
    ``limits={"min": x, "max": y}``.

    Tolerances (± %), first of ``tolerances={"R1": 0.1}``;
    ``parts[].ratings.tolerance_pct``; else a DEFAULT (R 1, C 10, L 20;
    ``default_tolerance_pct`` overrides), named in ``defaulted``. Every
    top-level R/L/C varies unless ``components`` narrows it.
    ``error_terms`` (dict or JSON path), ± datasheet max:
    ``{"U1": {"kind": "opamp", "noninverting": net, "inverting": net,
    "vos_v", "vos_drift_v_per_c", "ib_a", "ios_a"}, "VREF": {"kind":
    "reference", "tolerance_pct", "tempco_ppm_per_c"} (+ "output",
    "nominal_v" for an IC), "R1": {"kind": "passive", "tempco_ppm_per_c"}}``.
    ``temperatures_c=[-40, 85]`` runs once per temperature (drift = coeff ×
    |T - 25|) and returns ``{by_temperature, envelope, pass}``.

    Each of ``runs`` (2..5000) draws every variable: ``distribution=
    "uniform"`` or ``"gaussian"`` (tol = 3σ). ``seed`` fixes ``samples``.

    Returns ``{ok, nominal, stats: {n, mean, std, min, max, median, p01..p99},
    histogram, samples, pass_rate, pass_rate_ci95, sensitivity: [{ref,
    correlation, r_squared, slope_per_pct|slope_per_unit}], tolerances,
    error_terms, defaulted, held, not_varied, held_in_path, partial,
    failures, warnings}``. ``pass_rate`` is ``None`` without ``limits``;
    ``partial``: parts in ``held_in_path`` can move the result and did not
    vary (``tolerances={"V1": 0}``: exact). A failed run makes ``ok`` false.
    """
    return _over_temperature(
        spice_tolerance.monte_carlo, source, temperatures_c,
        analysis=analysis, measure=measure, runs=runs, seed=seed,
        distribution=distribution, limits=limits, parts=parts,
        tolerances=tolerances, components=components,
        default_tolerance_pct=default_tolerance_pct,
        sources=sources or [], probes=probes or [], models=models or [],
        directives=directives or [], histogram_bins=histogram_bins,
        return_samples=return_samples, timeout_s=timeout_s,
        error_terms=error_terms,
    )


@mcp.tool()
def spice_worst_case(
    source: str,
    analysis: dict,
    measure: dict,
    method: str = "signed",
    limits: dict | None = None,
    parts: list | dict | None = None,
    tolerances: dict | None = None,
    components: list | None = None,
    default_tolerance_pct: dict | None = None,
    sources: list | None = None,
    probes: list | None = None,
    models: list | None = None,
    directives: list | None = None,
    timeout_s: int = 60,
    error_terms: dict | str | None = None,
    temperatures_c: list | None = None,
) -> dict:
    """Find the worst case of one measured scalar over component tolerances, by corner analysis.

    ``source``/``analysis``/``sources``/``probes``/``models``/``directives``
    are ``spice_simulate``'s (kind ``op``|``ac``|``tran``|``dc``);
    ``measure``, ``limits``, the tolerance sources (``tolerances``,
    ``parts[].ratings.tolerance_pct``, defaults named in ``defaulted``,
    ``components``) are ``spice_monte_carlo``'s.
    ``error_terms`` and ``temperatures_c``: also as there (op-amp offset
    and bias, reference tolerance, tempco; ``{by_temperature, envelope,
    pass}``).

    ``method="signed"`` (default): a run at +tol and at -tol per part gives
    its signed sensitivity, then the two corners those signs point at are
    simulated — ``2N+3`` runs, not ``2**N``. ``"exhaustive"`` runs every
    corner (max 10 parts). BLIND SPOT: only corners are evaluated, so a
    response with an extremum inside the tolerance box (a resonance read at
    a fixed frequency) or a sign that depends on the other parts is
    under-bounded; ``non_monotonic`` lists parts whose two probes moved the
    measurement the same way.

    Returns ``{ok, nominal, max: {value, pct_of_nominal, corner: {ref: ±1|0},
    values}, min: {…}, max_deviation_pct, sensitivity: [{ref, half_swing,
    share, direction, pct_per_pct, monotonic}], budget: {contributors: [{ref,
    half_swing, share_rss}], rss, worst_case_sum}, non_monotonic, pass,
    margin, tolerances, error_terms, defaulted, held, not_varied: {ref:
    {device, reason, in_path}}, held_in_path, partial, method_note,
    warnings}``. ``pass`` is ``None`` without ``limits``, and with
    ``pass_varied_only: true`` when the limits hold but a source, zener or
    IC in ``held_in_path`` was not varied: declare its error in
    ``error_terms``, or ``tolerances={"V1": 0}`` if it is exact.
    """
    return _over_temperature(
        spice_tolerance.worst_case, source, temperatures_c,
        analysis=analysis, measure=measure, method=method,
        limits=limits, parts=parts, tolerances=tolerances,
        components=components, default_tolerance_pct=default_tolerance_pct,
        sources=sources or [], probes=probes or [], models=models or [],
        directives=directives or [], timeout_s=timeout_s,
        error_terms=error_terms,
    )
