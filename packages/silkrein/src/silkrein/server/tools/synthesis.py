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
    filter, mfb only), ``e_series``, ``supply``, ``design``,
    ``include_terminations``, ``signal`` ({v_peak, bias_v, f_max_hz}), and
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


@mcp.tool()
def synthesize_from_template(name: str, params: Optional[dict] = None) -> dict:
    """Synthesize a buildable circuit_spec from a named design template.

    A template turns a topology name + parameters into a ``{"parts", "nets"}``
    circuit_spec for ``build_project``.

    Available templates (``name``):

    * ``ne555_astable`` — 555 oscillator. ``params``: ``vcc`` (V, def 5.0);
      either ``freq`` (Hz, def 1000) + ``duty`` (high fraction 0.5-0.95, def
      0.6), or explicit ``ra``/``rb``/``c``. Solves Ra/Rb/C from
      ``f=1.44/((Ra+2Rb)C)``, ``D=(Ra+Rb)/(Ra+2Rb)``, snaps E24/E12.
    * ``ne555_monostable`` — 555 one-shot. ``params``: ``vcc``; either
      ``pulse_width`` (s, def 1e-3) or explicit ``r``/``c``. ``t=1.1*R*C``.
      TRIG (pull-up) + OUT exposed.
    * ``ne555_pwm`` — constant-frequency diode-steered PWM. ``params``: ``vcc``,
      ``freq`` (Hz, def 1000), ``r_pot`` (Ω, def 100e3), ``r1`` (Ω, def 1e3),
      optional ``c_timing``. Pot + 2×1N4148 steering + 4-pin VCC/GND/OUT/CTRL
      breakout header.

    * ``ble_soc_antenna`` — a Bluetooth SoC with its DC/DC, crystals, matching
      and antenna (#612). ``params``: ``soc`` (``nrf52832``), ``antenna``
      (``ceramic`` | ``ufl`` | ``both``), ``antenna_mpn``, ``dcdc``, ``lfxo``,
      ``board_size_mm`` (def [46, 20]). Next: ``plan_rf_frontend(spec,
      **achieved["plan_args"])`` places the radio and the antenna together.

    The ``ne555_*`` templates take an optional ``mount`` param: ``"tht"`` (default) emits
    real through-hole land patterns (DIP-8 / axial R / disc C / DO-35 /
    3386P pot / 2.54 mm header) in each part's ``footprint``; ``"smd"``
    emits compact SMD chip placeholders instead. Either way the TH land is
    mirrored in the part's ``Fab_Footprint`` property.

    Returns ``{ok, template, spec, achieved, notes, available}``: ``spec`` is
    the buildable dict; ``achieved`` reports the realized freq/duty/pulse-width
    and snapped component values; ``notes`` carries topology + footprint
    caveats. Invalid names/params raise a clear error (e.g. an unachievable
    frequency reports the achievable range).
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


@mcp.tool()
def decide_architecture(requirements: dict) -> dict:
    """Top-down design architect (SR-98): pick a filter realization architecture.

    Takes analog/mixed-signal filtering ``requirements`` — a Bode mask plus
    gain, SNR, impedance, and supply/power/size/cost constraints — validates
    them, derives the boundary features (transition ratio, required order, Q,
    frequency regime, power class), and chooses the realization architecture
    via an ordered, auditable decision table:

        passive   LC/RC network, zero supply power
        active    op-amp (Sallen-Key / MFB) stages
        rf        distributed / transmission-line techniques (SR-95)
        digital   ADC -> DSP -> DAC chain (SR-99)
        infeasible  no architecture realizes the mask as constrained

    ``requirements`` keys: ``bode_mask`` ({``kind``
    lowpass|highpass|bandpass|bandstop, ``cutoff_hz`` or
    ``center_hz``+``bandwidth_hz``, optional ``stopband_hz``+
    ``stopband_atten_db``, ``ripple_db``, ``order``}); ``gain_db``;
    ``snr_db``/``dynamic_range_db``; ``source_impedance_ohm``/
    ``load_impedance_ohm``; ``signal`` ({``v_peak``, ``power_w``,
    ``f_max_hz``}); ``constraints`` ({``supplies_v``, ``power_budget_w``,
    ``size_budget_mm2``, ``cost_sensitivity``, ``tunable``,
    ``reconfigurable``}).

    Returns the full audit trail: the normalized requirements echo, derived
    ``features`` + ``feature_notes``, the ``thresholds`` echo, the
    ``decision`` (``architecture``, winning ``rule``, formatted
    ``rationale``, and the ``runner_up`` with why it lost),
    ``rules_consulted`` (every row in table order with fired/failed status),
    and a typed ``handoff`` stub for the next step — a ``synthesize_filter``
    request (SR-96) for analog (with a derived op-amp part requirement in the
    SR-89 triage shape), ``size_digital_filter_path`` inputs (SR-136/SR-99) for
    digital, the SR-95 record for rf; ``None`` when infeasible. This module
    never calls the executors — the handoff is data. Raises ``ValueError``
    on contradictory intake (stopband inside the passband, gain with no
    supply power, unknown keys).
    """
    return _decide_architecture(requirements)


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
    """Design orchestrator: requirement -> simulated design.

    ``status`` ``verified``: a built R/L/C sheet met the mask in ngspice.
    ``verified_generic_model``: so did one with op-amps, on KiCad's generic
    op-amp and not the picked part's model (``simulation_model``).

    Takes ``decide_architecture``'s ``requirements`` (Bode mask + gain/SNR/
    impedance/signal/constraints) and RUNS the executors —
    ``synthesize_filter`` for analog verdicts,
    ``size_digital_filter_path`` plus the anti-alias/reconstruction
    filter values for digital verdicts, ``synthesize_power_tree``
    for the single-supply mid-supply bias rail — and composes the merged
    buildable ``circuit_spec``. ``pipeline`` lists every step.

    With ``out_dir`` given, each attempt is realized end to end:
    ``build_project`` emits the .kicad_pro/.kicad_sch/.kicad_pcb, ``kicad-cli
    sch erc`` gates at ZERO errors, an ngspice AC sweep runs on the BUILT
    schematic (stimulus at SRC/IN, supplies from
    ``constraints.supplies_v``, probe OUT), and the measured response is
    checked against the original Bode mask via ``check_bode_mask`` —
    per-band margins in dB. A failed mask re-synthesizes at the next
    order (up to ``max_attempts`` and the analog order ceiling); every
    verdict is in ``attempts``.

    ``part_selection="triage"`` (SR-89; default ``"generic"``) sends the
    filter's op-amp requirement (its ``opamp_profile``) and the SR-100
    regulators' to ``triage_parts``. An op-amp is picked only if its
    numbers pass ``opamp_check``. Candidates per part_class from
    ``part_candidates`` (``{"opamp": [<PartListing dicts>]}``, offline);
    an omitted class uses triage's live pull. The op-amp winner's MPN
    lands in the spec parts (``MPN``/``Manufacturer``/``Package``,
    BOM-visible); its footprint only if it hosts the generic 8-pin op-amp
    pin map. Per-part verdicts (winner, rationale, counts, ``refused``,
    ``unverified``) land in ``result["part_selection"]`` and the
    ``pipeline`` audit. No candidates / offline / all-fail keeps the
    generic part, or fails (``status="part_selection_failed"``) if
    ``require_real_parts``.

    Honest failure surfaces (``ok=False`` + ``status`` + ``why``): an
    ``infeasible`` decision returns the architect's rationale; ``rf``
    verdicts return the handoff unexecuted (SR-95 has no executor);
    ``digital`` verdicts size the chain but emit no merged mixed-signal
    spec (part selection is SR-89 — named in ``residual``); executor
    ``ValueError``s, ERC errors, sim failures, and mask-fail-at-ceiling
    are all attributed, never silently degraded.

    ``trace_path`` (SR-2644): also write the intake as requirements to that
    trace and the ``mask_check`` as evidence for ``REQ-FILTER-MASK``
    (``result["trace"]``); no ``mask_check``, no evidence.

    Returns ``{ok, status, why?, architecture, decision, pipeline,
    attempts, circuit_spec, filter, part_requirements, part_selection?,
    power?, files?, erc?, mask_check?, simulation_model?, digital?,
    warnings, residual?}``.
    Raises ``ValueError`` on contradictory intake (same contract as
    ``decide_architecture``) or a contradictory knob combination.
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

    Check ``ok``: a line under the width floor, outside the model's range
    or unreachable, or a bandpass gap under the floor, is refused —
    ``ok: False``, ``error`` (``below_width_floor`` |
    ``below_clearance_floor`` | ``outside_model_range`` | ``unreachable``),
    ``reason``, ``refused_lines`` / ``refused_sections``, NO ``geometry``.
    ``stub: "short"`` has no via drawn or modelled: a thick dielectric
    refuses it (``shorted_stub_via_unmodelled``, ``recommendation``: the
    open stub), a thin one warns (interim, SR-3159).

    Mask: ``stackup``'s, else ``fab_profile``'s published coat, else
    BARE COPPER, warned (SR-3500). Lines and coupled sections are solved
    under it. Only the stub notch and one 2.4 GHz bandpass are
    FDTD-gated; a request's own response is not verified by a field
    solve.
    """
    return _synthesize_distributed_element(request)


@mcp.tool()
def synthesize_power_tree(
    parts: list,
    source: dict,
    options: Optional[dict] = None,
) -> dict:
    """Derive rails, consumption budget, and regulators from declared supply
    specs — the inverse of ``analyze_power_tree``.

    ``parts``: ``[{"ref", "value"?, "supply_spec": {...}}]`` where each
    ``supply_spec`` declares the rails a part needs:
    ``{"rails": [{"name", "v_nom", "v_min"?, "v_max"?, "i_quiescent_a"?,
    "i_active_a"?, "analog_clean"?, "role"?}], "split_supply"?,
    "archetype"?}`` (covers op-amp ±V/single, ADC AVDD/DVDD/VREF, MCU
    core/IO). ``source``: the external input —
    ``{"v_nom", "v_min"?, "v_max"?, "name"?, "regulated"?, "i_max_a"?}``.
    ``options``: ``{"headroom"?, "efficiency_floor"?, "package_ceiling"?,
    "ambient_c"? (default 50), "board"? (``triage_parts``' spec), "verify"?}``.

    Rails merge only where voltage windows intersect; analog-clean never
    merges with noisy digital; split/negative and reference rails stay
    apart — with the merge/don't-merge rationale recorded per rail. Each
    rail gets a current+power budget (ΣIq + ΣI_active, explicit headroom
    policy, default 30%) and a regulator from an explicit LDO-vs-switcher
    decision table (watts at the source's ``v_max`` vs package-realistic
    θJA limits, noise-sensitive analog → LDO or LDO-post-switcher,
    efficiency floor), each carrying a ``requirement`` that goes into
    ``triage_parts`` unchanged, and ``thermal`` (loss, estimated junction
    temperature). ``ok`` is false when no package can take a linear
    stage's loss; a switcher's loss is an estimate, not checked, and
    warned. A ``role="bias"`` rail (mid-supply reference, e.g. Vcc/2) is
    instead given a passive two-resistor divider descriptor on
    ``rail["bias_network"]`` (ratio-exact legs, RC-corner decoupling cap,
    ``buffer_required`` flag) rather than a regulator; the buffered op-amp
    that flag calls for is not emitted. ``verification`` holds the round-trip
    oracle for regulator-produced rails: the synthesized
    delivery is rebuilt as a circuit, re-extracted with the power_tree
    walker, asserted to match, and every consumer pin is graded
    in-tolerance by the pin-voltage checker.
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


