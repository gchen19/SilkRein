"""MCP tools — synthesis.

Split out of ``server.py`` in SR-604; the bodies moved verbatim. Importing this
module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from typing import Optional

from silkrein.server import design_record_writers as records
from silkrein.server.mcp_app import (
    _decide_architecture,
    _list_templates,
    _size_digital_filter_path,
    _synthesize_design,
    _synthesize_distributed_element,
    _synthesize_filter,
    _synthesize_from_template,
    _synthesize_matching_network,
    _synthesize_power_tree,
    mcp,
)


@mcp.tool()
def synthesize_filter(request: dict) -> dict:
    """Synthesize filter component values from a response spec (analysis→design).

    ``request`` keys: ``kind`` (lowpass|highpass|bandpass|bandstop),
    ``family`` (butterworth|chebyshev|bessel), ``topology`` (passive_lc|
    sallen_key|mfb|rc), ``cutoff_hz`` or ``center_hz``+``bandwidth_hz``,
    ``order`` (or ``stopband_hz``+``stopband_atten_db`` to derive it),
    ``ripple_db``, ``impedance_ohm``, ``gain`` (passband gain of the whole
    filter, mfb only; default 1, for a band-pass at its centre), ``e_series``,
    ``supply``, ``design``, ``include_terminations``, ``signal`` ({v_peak, bias_v, f_max_hz}), and
    ``opamp`` — real part parameters ({gbw_hz, aol, slew_v_per_us,
    supply: {vcc, vee}, supply_min_v/supply_max_v, rail_to_rail_input/output,
    cm/output headrooms, en_nv_rthz, in_pa_rthz}; an unread key warns).
    Any other unknown key is refused.

    Returns exact + E-series-snapped component values, an analytic
    verification of the snapped design (corner/ripple/stopband, or
    center/bandwidth, and the passband gain), a buildable ``circuit_spec``
    for ``build_project``, and a ``spice_deck`` — run it through ``spice_simulate`` (pass
    ``models=["opamp"]`` for active decks) to sim-verify with ngspice.
    Chebyshev cutoff is the ripple-band edge; bessel is active-only.

    Active designs never pass on an ideal op-amp alone:
    ``opamp_requirements`` (min GBW bisected on the realized single-pole
    curves, min slew, swing/CM needs) is always returned for part triage;
    when ``opamp`` is given, ``opamp_check`` evaluates the realized
    response, slew (incl. the GBW-capped large-signal bandwidth), supply
    span, output swing vs rails, input common-mode (SK rides the
    signal; MFB sits at virtual ground), and a first-order noise/SNR
    estimate — and gates ``meets_spec``. Without it a warning is attached.

    ``opamp_profile``: the ideal op-amp for these stages (supply, RRIO,
    GBW, slew, offset, bias, CMRR, noise, drive, Iq), each derived; its
    ``requirement`` feeds ``triage_parts``.
    """
    return _synthesize_filter(request)


# Decisions behind it: #612
@mcp.tool()
def synthesize_from_template(name: str, params: Optional[dict] = None) -> dict:
    """Synthesize a buildable circuit_spec from a named design template and its parameters.

    The ``spec`` goes to ``build_project``. Each ``name`` and its ``params``:

    * ``ne555_astable``: ``vcc`` (V, 5.0); ``freq`` (Hz, 1000) + ``duty`` (high fraction 0.5-0.95,
      0.6), or ``ra``/``rb``/``c``. ``f=1.44/((Ra+2Rb)C)``, values snapped to E24/E12.
    * ``ne555_monostable``: ``vcc``; ``pulse_width`` (s, 1e-3) or ``r``/``c``. ``t=1.1*R*C``. TRIG
      (pulled up) and OUT are open nets: add a connector.
    * ``ne555_pwm``: fixed-frequency, duty by a pot. ``vcc``, ``freq`` (1000), ``r_pot`` (Ω, 100e3),
      ``r1`` (Ω, 1e3), ``c_timing``. 4-pin VCC/GND/OUT/CTRL header.
    * ``ble_soc_antenna``: a Bluetooth SoC with DC/DC, crystals, matching and antenna. ``soc``
      (``nrf52832``), ``antenna`` (``ceramic`` | ``ufl`` | ``both``), ``antenna_mpn``, ``dcdc``,
      ``lfxo``, ``board_size_mm`` ([46, 20]). Next: ``plan_rf_frontend(spec,
      **achieved["plan_args"])``.

    ``ne555_*`` also take ``mount``: ``"tht"`` (default; real through-hole footprints) or ``"smd"``
    (chip placeholders). The through-hole one is in each part's ``Fab_Footprint`` either way.

    Returns ``{ok, template, spec, achieved, notes, available}``: ``achieved`` has the real freq /
    duty / pulse width and values, ``notes`` the caveats. A bad name or value is an error (an
    unreachable frequency says what range is).
    """
    return _synthesize_from_template(name, params)


@mcp.tool()
def list_design_templates() -> dict:
    """List the available design-template topologies (see synthesize_from_template)."""
    return {"ok": True, "templates": _list_templates()}


@mcp.tool()
def size_digital_filter_path(requirements: dict) -> dict:
    """Size the mixed-signal chain around a digital filter (fs/bits/AA).

    ``requirements`` keys: ``signal_bandwidth_hz`` + ``snr_db`` (required);
    ``transition_bandwidth_hz`` (digital transition width, default
    0.2·f_max), ``digital_stopband_atten_db``, ``headroom_bits``,
    ``fs_candidates_hz``, ``max_latency_s``, ``max_aa_order``,
    ``aa_family``/``aa_ripple_db``/``aa_stopband_atten_db``,
    ``recon_image_rejection_db``, ``dac_zoh_credit``, ``interface``,
    ``channels``.

    Returns: ``resolution`` (bits = ceil((SNR−1.76)/6.02) + headroom, with
    the achievable SNR of the chosen bits); ``fs_candidates`` — the full
    order↔fs↔latency curve (harris FIR taps, group delay, MACs/s, and the
    analog anti-alias order per candidate fs, so the higher-oversampling →
    gentler-analog-filter trade is explicit, never baked in);
    ``recommended`` fs with recorded rationale (lowest feasible fs);
    ``anti_alias_filter_spec`` and ``reconstruction_filter_spec`` in the
    exact request shape of ``synthesize_filter`` (passband edge = f_max,
    stopband edge = fs − f_max where the first alias/image band folds,
    attenuation from the dynamic-range budget; DAC zero-order-hold sinc
    droop credited by default) — feed them to ``synthesize_filter``
    unchanged for component values; and ``adc_requirement`` /
    ``dac_requirement`` part-requirement dicts (bits, fs, interface,
    channels) in the triage interchange shape.
    """
    return _size_digital_filter_path(requirements)


# Decisions behind it: SR-98, SR-95, SR-99, SR-96, SR-89, SR-136
@mcp.tool()
def decide_architecture(requirements: dict) -> dict:
    """Decide how to realize a filter from its requirements: passive, op-amp, RF, digital or not at
    all.

    ``requirements`` keys: ``bode_mask`` ({``kind`` lowpass|highpass|bandpass|bandstop,
    ``cutoff_hz`` or ``center_hz``+``bandwidth_hz``, optional ``stopband_hz``+``stopband_atten_db``,
    ``ripple_db``, ``order``}); ``gain_db``; ``snr_db``/``dynamic_range_db``;
    ``source_impedance_ohm``/``load_impedance_ohm``; ``signal`` ({``v_peak``, ``power_w``,
    ``f_max_hz``}); ``constraints`` ({``supplies_v``, ``power_budget_w``, ``size_budget_mm2``,
    ``cost_sensitivity``, ``tunable``, ``reconfigurable``}). Contradictory or unknown keys are an
    error.

    ``decision.architecture``:

        passive   LC/RC network, zero supply power
        active    op-amp (Sallen-Key / MFB) stages
        rf        distributed / transmission-line techniques
        digital   ADC -> DSP -> DAC chain
        infeasible  no architecture realizes the mask as constrained

    ``decision`` also has the winning ``rule``, the ``rationale`` and the ``runner_up`` with why it
    lost; ``rules_consulted`` lists every rule tried. Also returned: the normalized requirements,
    ``features``, ``feature_notes``, ``thresholds``.

    ``handoff`` is the next call's input, nothing is run: a ``synthesize_filter`` request (with an
    op-amp requirement for ``triage_parts``), ``size_digital_filter_path`` inputs, a record for rf,
    or ``None``. ``synthesize_design`` does the whole chain.
    """
    return _decide_architecture(requirements)


# Decisions behind it: SR-89, SR-100, SR-95, SR-2644
@mcp.tool()
@records.keeps_synthesis
def synthesize_design(
    requirements: dict,
    out_dir: Optional[str] = None,
    project_name: str = "design",
    max_attempts: int = 3,
    points_per_decade: int = 20,
    part_selection: str = "generic",
    part_candidates: Optional[dict] = None,
    require_real_parts: bool = False,
    trace_path: str | None = None,
) -> dict:
    """Design a filter from requirements to a simulated circuit: decide, size, build, check.

    ``requirements`` is ``decide_architecture``'s (Bode mask + gain / SNR / impedance / signal /
    constraints). It runs ``synthesize_filter`` or ``size_digital_filter_path`` as decided, plus
    ``synthesize_power_tree`` for a single-supply bias rail, and returns the merged
    ``circuit_spec``; ``pipeline`` lists the steps.

    With ``out_dir`` each attempt is built, must pass ERC with zero errors, and is swept in ngspice
    (supplies from ``constraints.supplies_v``); the response is checked against the mask
    (``mask_check``, dB margins). A miss tries the next order, up to ``max_attempts``; see
    ``attempts``.

    ``status``: ``verified`` = a built R/L/C sheet met the mask. ``verified_generic_model`` = one
    with op-amps did, on KiCad's generic op-amp, NOT the picked part's model. ``spec_emitted`` = no
    ``out_dir``, nothing built or simulated. ``digital_chain_sized`` = sized, but no spec to build
    (``residual``). Otherwise ``ok=False`` with ``why``: ``infeasible``; ``rf_handoff_only``; ERC,
    simulation or mask failures.

    ``part_selection="triage"`` (default ``"generic"``) picks real op-amps and regulators with
    ``triage_parts``, from ``part_candidates`` (``{"opamp": [<PartListing dicts>]}``) or a live
    search. The winner's MPN goes in the spec, its footprint only if it fits the 8-pin op-amp pin
    map; see ``result["part_selection"]`` (``refused``, ``unverified``). With none found the generic
    part stays, or with ``require_real_parts`` it fails (``part_selection_failed``).

    ``trace_path``: writes the requirements to that trace, and ``mask_check`` as evidence for
    ``REQ-FILTER-MASK``.

    Returns ``{ok, status, why?, architecture, decision, pipeline, attempts, circuit_spec, filter,
    part_requirements, part_selection?, power?, files?, erc?, mask_check?, simulation_model?,
    digital?, warnings, residual?}``. Contradictory requirements or arguments are an error.
    """
    result = _synthesize_design(
        requirements,
        out_dir,
        project_name=project_name,
        max_attempts=max_attempts,
        points_per_decade=points_per_decade,
        part_selection=part_selection,
        part_candidates=part_candidates,
        require_real_parts=require_real_parts,
    )
    if trace_path is not None:
        from silkrein.analysis.traceability.synthesis_trace import record_synthesis
        from silkrein.authoring.authoring.design_architect import validate_requirements
        from silkrein.server.tools.traceability import _registered, _tool_version
        params = {"requirements": requirements, "out_dir": out_dir,
                  "project_name": project_name, "max_attempts": max_attempts,
                  "points_per_decade": points_per_decade,
                  "part_selection": part_selection,
                  "require_real_parts": require_real_parts}
        result["trace"] = record_synthesis(
            trace_path, requirements, result, params, tool_version=_tool_version(),
            tool_registered="synthesize_design" in _registered(),
            validate=validate_requirements)
    return result


@mcp.tool()
def synthesize_matching_network(request: dict) -> dict:
    """Synthesize an impedance-matching network (L/pi/t) at a frequency.

    ``request`` keys: ``frequency_hz``; ``source``/``load`` (real number or
    ``{"r":, "x":}`` — L networks absorb complex reactance exactly, pi/t
    need real terminations); ``topology`` (l|pi|t); ``q`` (pi/t bandwidth
    knob, must exceed the L-match minimum); ``variant``
    (lowpass|highpass); ``e_series``; ``min_return_loss_db``;
    ``max_insertion_loss_db``; ``power_w``; ``components`` — real part
    parameters ({l_q, c_q, l_srf_hz, c_srf_hz, l_tol_pct, c_tol_pct,
    c_v_rating_v, l_i_rating_a}); ``touchstone`` (emit a ``.s2p`` sweep for
    the best solution) and ``touchstone_ref_ohms`` (its reference impedance).

    Returns every realizable solution with E-series-snapped L/C values,
    each verified from the snapped components: power-wave return loss at
    f0 and 10-dB-RL fractional bandwidth. ``best`` = highest snapped
    return loss. Every solution also carries ``s_params`` — S11/S21/S12/S22
    at f0 (port 1 referenced to Re(source), port 2 to Re(load)); with
    ``touchstone`` set, ``result["touchstone_s2p"]`` holds a Touchstone
    ``.s2p`` of the swept S-matrix. (Lumped network only — distributed
    geometry and field-solver S-params remain research.)

    Designs never pass on ideal L/C alone: ``component_requirements``
    (min component Q and min SRF bisected on the lossy curves, loosest
    passing tolerance class, per-arm V/I stress at ``power_w``) is always
    returned for part selection; with ``components`` given, solutions are
    re-ranked by the *realized* return loss and ``component_check``
    (lossy response + insertion loss, SRF margin, worst tolerance corner,
    stress vs ratings) gates ``meets_spec``. Without it a warning is
    attached.
    """
    return _synthesize_matching_network(request)


# Decisions behind it: SR-3159, SR-3500
@mcp.tool()
def synthesize_distributed_element(request: dict) -> dict:
    """Synthesize a distributed (transmission-line) RF structure's copper.

    (Lumped matching: ``synthesize_matching_network``.) ``request`` keys:
    ``kind`` —
    ``quarter_wave_transformer`` (``source_ohm``/``load_ohm``,
    ``n_sections`` for a binomial taper) | ``open_stub_notch``
    (``z0_ohm``, ``stub_z0_ohm``) | ``single_stub_match`` (``z0_ohm``,
    ``load`` {"r":, "x":}, ``stub`` open|short) | ``edge_coupled_bandpass``
    (``order``, ``fractional_bw``, ``family`` butterworth|chebyshev,
    ``ripple_db``, ``z0_ohm``); ``frequency_hz``; ``stackup`` ({height_mm,
    eps_r[, copper_mm, mask_thickness_mm, mask_epsilon_r]} — the
    signal-layer→plane geometry); and the floors: ``min_track_width_mm``
    (``min_clearance_mm`` for bandpass gaps), else ``fab_profile``'s, else
    the generic 0.15 mm.

    Returns microstrip dimensions (Hammerstad-Jensen widths, lengths at
    each line's own εeff, open ends shortened by ΔL; each coupled
    section's width AND gap solved for its Z0e / Z0o), a ``verification``
    block recomputed from the emitted dimensions (quasi-TEM; bandpass
    dispersive), ``warnings``, and a ``geometry`` copper plan.

    Check ``ok``: a line under the width floor, outside the model's range or unreachable, or a
    bandpass gap under the floor, is refused — ``ok: False``, ``error`` (``below_width_floor`` |
    ``below_clearance_floor`` | ``outside_model_range`` | ``unreachable``), ``reason``,
    ``refused_lines`` / ``refused_sections``, NO ``geometry``. ``stub: "short"`` has no via drawn or
    modelled: a thick dielectric refuses it (``shorted_stub_via_unmodelled``, ``recommendation``:
    the open stub), a thin one warns.

    Mask: ``stackup``'s, else ``fab_profile``'s published coat, else BARE COPPER, warned. Lines and
    coupled sections are solved under it. Only the stub notch and one 2.4 GHz bandpass are
    FDTD-gated; a request's own response is not verified by a field solve.
    """
    return _synthesize_distributed_element(request)


@mcp.tool()
def synthesize_power_tree(
    parts: list,
    source: dict,
    options: Optional[dict] = None,
) -> dict:
    """Synthesize rails, a current budget and regulators from what each part needs.

    The inverse of ``analyze_power_tree``. ``parts``: ``[{"ref", "value"?, "supply_spec": {"rails":
    [{"name", "v_nom", "v_min"?, "v_max"?, "i_quiescent_a"?, "i_active_a"?, "analog_clean"?,
    "role"?}], "split_supply"?, "archetype"?}}]``. ``source``: ``{"v_nom", "v_min"?, "v_max"?,
    "name"?, "regulated"?, "i_max_a"?}``. ``options``: ``{"headroom"? (default 30 %),
    "efficiency_floor"?, "package_ceiling"?, "ambient_c"? (50), "board"? (``triage_parts``' spec),
    "verify"?}``.

    Rails merge only where their voltage windows overlap; analog-clean never joins noisy digital;
    split, negative and reference rails stay apart. Each rail says why.

    Per rail: its current and power budget, and a regulator, LDO or switcher, chosen by heat at the
    source's ``v_max``, noise and efficiency. Its ``requirement`` goes into ``triage_parts``
    unchanged; ``thermal`` has loss and estimated junction temperature. A ``role="bias"`` rail
    (Vcc/2) gets a resistor divider instead (``rail["bias_network"]``); if ``buffer_required`` is
    set, the op-amp buffer is yours to add.

    ``ok`` is false when no package can take a linear stage's loss. A switcher's loss is an estimate
    that ``ok`` does not check (a warning says so). ``verification``: the regulator rails rebuilt as
    a circuit, read back, and each consumer pin graded for tolerance.
    """
    opts = options or {}
    return _synthesize_power_tree(
        parts,
        source,
        headroom=opts.get("headroom"),
        efficiency_floor=opts.get("efficiency_floor"),
        package_ceiling=opts.get("package_ceiling"),
        ambient_c=opts.get("ambient_c"),
        board=opts.get("board"),
        verify=bool(opts.get("verify", True)),
    )


