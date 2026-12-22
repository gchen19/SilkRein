"""MCP tools — spice.

Split out of ``server.py`` in SR-604; the bodies moved verbatim. Importing this
module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from typing import Optional

from silkroute.analysis import spice_error_terms, spice_models, spice_tolerance
from silkroute.parts.footprints.supply import resolve_supply
from silkroute.server.mcp_app import (
    mcp,
    simulation,
)

# The vendor-model fetch's distributor-metadata leg (SR-85) needs a supply
# lookup that analysis code may not import (SR-3092); the server installs it.
spice_models.use_supply_lookup(resolve_supply)


@mcp.tool()
def spice_backend_diagnostics() -> dict:
    """Phase 7a — report ngspice executable location + version, or a clean
    remediation message if it's missing.
    """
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
) -> dict:
    """Run a SPICE simulation via ngspice.

    ``source`` is a ``.kicad_sch`` / ``.kicad_pro`` / ``.cir`` path. ``analysis``
    is ``{"kind": "op"|"ac"|"tran"|"dc"|"noise", ...params}``:

    Values follow the SCHEMATIC convention: M is mega, m is milli,
    ``4k7`` is 4.7k — in a schematic and in a ``.cir`` alike. They are
    respelled for ngspice (``1M`` → ``1Meg``); the result's ``values`` lists
    ``normalized`` (respellings that changed what is simulated), ``unparsed``
    (R/L/C, passed verbatim) and ``mismatched`` (netlist ≠ drawn Value).

    * ``op``: no params.
    * ``ac``: ``start_hz``, ``stop_hz``, ``points_per_decade=10``,
      ``sweep="dec"|"oct"|"lin"``.
    * ``tran``: ``step_s``, ``stop_s``, ``tstart_s=0``. Optional
      ``fourier={"freq_hz", "probe"}`` adds a THD block (``thd_pct`` +
      per-harmonic table).
    * ``dc``: ``source_ref``, ``start_v``, ``stop_v``, ``step_v``.
    * ``noise``: ``source_ref`` (the input reference),
      ``start_hz``, ``stop_hz``, ``points_per_decade=10``,
      ``sweep="dec"|"oct"|"lin"``. ``probes[0]`` names the observed output
      node. Totals are integrated RMS, spectra V/√Hz.

    ``sources``: ``{ref, net_pos, net_neg, dc_v, ac_mag_v, ac_phase_deg,
    pulse, sin}`` test stimuli. ``probes``: the nets to record.

    ``models`` entries:

    * **str** — generic models (``"opamp"``, ``"opamp_dual"``,
      ``"opamp_quad"``, ``"diode"``, ``"npn"``, ``"pnp"``, ``"nmos"``,
      ``"pmos"``). The device line must reference the model: op-amps
      instantiate via ``X<ref> in+ in- vcc vee out kicad_builtin_opamp``;
      semiconductors reference ``Dgen`` / ``Qnpn`` / ``Qpnp`` / ``Mnmos`` /
      ``Mpmos``.
    * **dict** — a *vendor* SPICE model: ``{"mpn": "TLV9062",
      "lib_path": "/path/model.lib"`` (or ``"url": …``, or neither to try
      the part-supply metadata leg), ``"subckt": …, "ref": "U1",
      "nodes": {"IN+": "0", "IN-": "FB", "VCC": "VCC", "VEE": "VEE",
      "OUT": "VOUT"}, "fallback": {"model": "opamp", "nodes": {…}}}``.
      Models are cached by MPN and dry-run (PSpice-flavored ones get
      ``ngbehavior=psa``); a broken one fails with the ngspice diagnostic,
      or uses ``fallback``. ``ref`` must be a part in the netlist, whose
      line the model replaces (``"add": true`` appends a new part).
      ``nodes`` maps *subckt port names* → nets, checked against the
      ``.subckt`` header.

    ``directives``: extra SPICE lines (``.include``, ``.subckt``,
    ``.model``) spliced verbatim; ``shell``/``cd``/``load``, code loading
    and writes outside the run dir are refused.

    Results carry ``model_fidelity`` (``overall:
    generic|vendor|mixed`` + per-device records). Returns one of:

    * op: ``{"ok", "kind":"op", "data":{node:v, ...}, "artifacts":{...}}``
    * ac: ``{"ok", "freq_hz", "data":{probe:{"magnitude_db","phase_deg"}}, ...}``
    * tran: ``{"ok", "time_s", "data":{probe:[v_t, ...]}, ...}`` (+ ``fourier``)
    * dc: ``{"ok", "sweep_v", "data":{probe:[v_sweep, ...]}, ...}``
    * noise: ``{"ok", "inoise_total", "onoise_total", "freq_hz",
      "data":{"inoise_spectrum", "onoise_spectrum"}, ...}``

    A model-less connector / test point / hole / fiducial is left out,
    listed in ``excluded_from_sim``. On failure: ``{"ok": False,
    "errors", "log_tail", "artifacts"}``; ``errors`` names the part.
    Two different definitions of one ``.subckt`` / ``.model``, or an
    unknown op-amp parameter, fail. Each call has its own folder.
    """
    return simulation.simulate(
        source,
        analysis,
        sources=sources or [],
        probes=probes or [],
        models=models or [],
        directives=directives or [],
        timeout_s=timeout_s,
    )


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
) -> dict:
    """Phase 7a — run a SPICE analysis over a parameter sweep.

    Equivalent to ngspice's ``.step``, implemented at the Python layer so each
    sweep point's ``simulate()`` return shape is reused verbatim.

    ``parameter`` is one of:

    * ``{"kind": "component", "ref": "R1", "values": ["1k", "10k", "100k"]}``
      — rewrites the component's value in the SPICE netlist between
      iterations, for R / L / C and a DC-only source line. On a subcircuit
      part (``"ref": "U1", "values": ["OPA", "OPB"]``) it swaps the model
      name and keeps the nodes, so the candidates must share a port order; a
      mismatch is a failure. Define them in ``directives``, or as vendor
      ``models`` entries with ``subckt`` and no ``nodes`` (each point loads
      only its own). Other device lines are refused. Values follow the
      SCHEMATIC convention (SR-2615): M is mega, m is milli, ``4k7`` is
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
    return simulation.sweep_parameter(
        source,
        analysis=analysis,
        parameter=parameter,
        sources=sources or [],
        probes=probes or [],
        models=models or [],
        directives=directives or [],
        timeout_s=timeout_s,
    )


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
    """Monte Carlo over component tolerances: the distribution of
    one measured scalar, its pass rate against ``limits``, and which
    components dominate.

    ``source``/``analysis``/``sources``/``probes``/``models``/``directives``
    are ``spice_simulate``'s (kind ``op``|``ac``|``tran``|``dc``).
    ``measure={"probe": "VOUT", "stat": …}``: op ``value``; ac
    ``magnitude_db_at``/``phase_deg_at`` (+``at_hz``), ``cutoff_hz``
    (``drop_db=3``), ``peak_db``, ``peak_hz``; tran/dc ``final``, ``max``,
    ``min``, ``at_time`` (+``at_s``) / ``at_sweep`` (+``at_v``).
    ``limits={"min": x, "max": y}``.

    Tolerances (± %), first hit wins: ``tolerances={"R1": 0.1}``;
    ``parts[].ratings.tolerance_pct``; else a DEFAULT (R 1, C 10, L 20;
    ``default_tolerance_pct`` overrides), named in ``defaulted``. Every
    top-level R/L/C with a plain value varies unless ``components`` narrows it.
    ``error_terms`` (dict or JSON path) adds ± datasheet-max terms,
    injected as sources: ``{"U1": {"kind": "opamp",
    "noninverting": net, "inverting": net, "vos_v", "vos_drift_v_per_c",
    "ib_a", "ios_a"}, "VREF": {"kind": "reference", "tolerance_pct",
    "tempco_ppm_per_c"} (+ "output", "nominal_v" for an IC), "R1": {"kind":
    "passive", "tempco_ppm_per_c"}}``. ``temperatures_c=[-40, 85]`` runs once
    per temperature (drift = coeff × |T - 25|) and
    returns ``{by_temperature, envelope, pass}``.

    Each of ``runs`` (2..5000) draws every variable
    independently: ``distribution="uniform"`` or ``"gaussian"`` (tol = 3σ,
    truncated). The same ``seed`` returns identical ``samples``.

    Returns ``{ok, nominal, stats: {n, mean, std, min, max, median, p01..p99},
    histogram, samples, pass_rate, pass_rate_ci95, sensitivity: [{ref,
    correlation, r_squared, slope_per_pct|slope_per_unit}], tolerances,
    error_terms, defaulted, held, failures, warnings}``. ``pass_rate`` is
    ``None`` without ``limits``; a failed run makes ``ok`` false and is never
    a pass.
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
    """Worst case of one measured scalar over component tolerances, by
    extreme-value (corner) analysis (SR-2587).

    ``source``/``analysis``/``sources``/``probes``/``models``/``directives``
    are ``spice_simulate``'s (kind ``op``|``ac``|``tran``|``dc``);
    ``measure``, ``limits``, the tolerance sources (``tolerances``, ``parts``,
    defaults named in ``defaulted``, ``components``) are
    ``spice_monte_carlo``'s.
    ``error_terms`` (#467; dict or JSON path) adds ± datasheet-max terms,
    injected as sources, never as model edits: ``{"U1": {"kind": "opamp",
    "noninverting": net, "inverting": net, "vos_v", "vos_drift_v_per_c",
    "ib_a", "ios_a"}, "VREF": {"kind": "reference", "tolerance_pct",
    "tempco_ppm_per_c"} (+ "output", "nominal_v" for an IC), "R1": {"kind":
    "passive", "tempco_ppm_per_c"}}``. ``temperatures_c=[-40, 85]`` runs once
    per temperature (drift = coeff × |T - 25|, ngspice ``.temp T``) and
    returns ``{by_temperature, envelope, pass}``.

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
    margin, tolerances, error_terms, defaulted, held, method_note,
    warnings}``. ``pass`` is ``None`` without ``limits``.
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
