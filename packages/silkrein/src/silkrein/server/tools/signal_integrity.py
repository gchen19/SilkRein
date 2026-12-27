"""MCP tools — signal_integrity.

Split out of ``server.py`` in SR-604; the bodies moved verbatim. Importing this
module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from silkrein.analysis.analysis.annotate import legacy_emit_annotate
from silkrein.analysis.analysis.ibis_eye import analyze_eye as _analyze_eye
from silkrein.analysis.analysis.ibis_link import analyze_ibis_link as _analyze_ibis_link
from silkrein.analysis.analysis.ibis_reflection import (
    analyze_reflection_ibis as _analyze_reflection_ibis,
)
from silkrein.analysis.analysis.ibis_reflection import (
    describe_ibis as _describe_ibis,
)
from silkrein.analysis.analysis.pdn_plot import attach_ac_png, attach_dc_png
from silkrein.server import design_record_writers as records
from silkrein.server.mcp_app import (
    RF_ALL_RULES,
    NetGraph,
    _generate_antenna_keepout,
    _generate_rf_fence,
    _resolve_sch_pcb,
    analyze_ac_pdn,
    analyze_all_power_rails,
    analyze_impedance,
    analyze_length_match,
    analyze_pdn,
    analyze_reference_plane_continuity,
    apply_layout_rules_to_pro,
    build_power_tree,
    check_ampacity,
    check_rf_structure_layout,
    check_via_ampacity,
    derive_layout_rules,
    describe_project,
    find_reference_plane_crossings,
    mcp,
    render_rules_report,
    segment_currents,
    simulation,
)
from silkrein.server.result_detail import dedupe_power_rails, summarize_power_rails


@mcp.tool()
def analyze_reflection_tool(
    z0_ohm: float,
    source_impedance_ohm: float | None = None,
    length_mm: Optional[float] = None,
    eps_eff: Optional[float] = None,
    delay_ps: Optional[float] = None,
    load_impedance_ohm: float = 1e6,
    load_cap_pf: float = 0.0,
    v_high: float = 3.3,
    rise_time_ps: float = 100.0,
    settle_pct: float = 5.0,
    timeout_s: int = 30,
    driver_ibis: dict | None = None,
    receiver_ibis: dict | None = None,
    ibis_corner: str = "typ",
    ibis_edge_source: str = "ramp",
) -> dict:
    """Phase 7b — transmission-line reflection / ringing on a single trace.

    Models the trace as an ideal lossless line (ngspice ``T`` element with the
    given ``z0_ohm`` + one-way delay) driven through ``source_impedance_ohm`` by
    a ``rise_time_ps`` step to ``v_high`` into ``load_impedance_ohm`` (default
    ~open: a CMOS input) with optional ``load_cap_pf``. A transient over several
    round trips reports overshoot / undershoot / settling time and the source &
    load reflection coefficients — the SI payoff of the controlled-impedance Z0
    from ``analyze_impedance_tool``, run as a dry run on the bundled ngspice.

    Give the line delay as ``delay_ps`` directly, or ``length_mm`` + ``eps_eff``
    (use the per-net ``eps_eff`` from ``analyze_impedance_tool``). A source-
    terminated match (``source_impedance_ohm`` ≈ ``z0_ohm``) shows no ringing;
    an under-driven line overshoots. Returns ``{ok, overshoot_pct,
    undershoot_pct, settling_time_ps, ringing, gamma_source, gamma_load,
    v_final, waveform_points, …}``.

    **IBIS models (SR-2593)** can stand in for the hand-entered numbers:
    ``driver_ibis`` / ``receiver_ibis`` = ``{"path": <.ibs>, "pin": <pin>}``
    or ``{"path", "model"}`` (+ ``"component"``). The driver model supplies
    ``source_impedance_ohm`` (pull-up I-V load-line intersection with
    ``z0_ohm``), ``v_high`` and ``rise_time_ps`` (``[Ramp]`` 20-80 % ÷ 0.6;
    ``ibis_edge_source="waveform"`` reads the V-t table instead); the
    receiver model supplies ``load_cap_pf`` (``C_comp``). ``ibis_corner`` is
    ``typ`` / ``min`` / ``max`` (one column) or ``fast`` / ``slow``. Passing a
    number the model supplies is an error. The result gains ``ibis``:
    ``values_from_model`` (value, keyword, column), ``per_corner``,
    ``warnings`` and ``not_modelled`` (package RLC, clamps, edge shape).
    ``[External Model]`` and non-driver ``Model_type``s are refused by name.
    Without a model the tool behaves exactly as before. The nonlinear
    buffer (I-V/V-t tables, package, clamps) is ``analyze_ibis_link_tool``.
    """
    if driver_ibis is not None or receiver_ibis is not None \
            or source_impedance_ohm is None:
        return _analyze_reflection_ibis(
            z0_ohm=z0_ohm,
            source_impedance_ohm=source_impedance_ohm,
            driver_ibis=driver_ibis,
            receiver_ibis=receiver_ibis,
            ibis_corner=ibis_corner,
            ibis_edge_source=ibis_edge_source,
            length_mm=length_mm,
            eps_eff=eps_eff,
            delay_ps=delay_ps,
            load_impedance_ohm=load_impedance_ohm,
            load_cap_pf=load_cap_pf,
            v_high=v_high,
            rise_time_ps=rise_time_ps,
            settle_pct=settle_pct,
            timeout_s=timeout_s,
        )
    return simulation.analyze_reflection(
        z0_ohm=z0_ohm,
        source_impedance_ohm=source_impedance_ohm,
        length_mm=length_mm,
        eps_eff=eps_eff,
        delay_ps=delay_ps,
        load_impedance_ohm=load_impedance_ohm,
        load_cap_pf=load_cap_pf,
        v_high=v_high,
        rise_time_ps=rise_time_ps,
        settle_pct=settle_pct,
        timeout_s=timeout_s,
    )


@mcp.tool()
def analyze_ibis_link_tool(
    driver_ibis: dict,
    receiver_ibis: dict | None = None,
    z0_ohm: float | None = None,
    delay_ps: float | None = None,
    length_mm: float | None = None,
    eps_eff: float | None = None,
    pcb_path: str | None = None,
    net: str | None = None,
    corner: str = "typ",
    edge: str = "both",
    package: bool = True,
    timeout_s: int = 60,
) -> dict:
    """SR-2634 — an IBIS driver as the IBIS behavioural buffer (not one
    resistor), down a line, into an IBIS receiver; ngspice transient.

    Driver: ``[Pullup]`` / ``[Pulldown]`` tables as table-driven current
    sources switched by K_u(t) / K_d(t) solved from the two ``[Rising
    Waveform]`` / ``[Falling Waveform]`` fixtures (two-equation method;
    single-waveform or ``[Ramp]`` fallback, named), clamps, ``C_comp``,
    package R/L/C (``[Pin]`` values over ``[Package]``). Receiver: clamps,
    ``C_comp``, package; ``Vinl`` / ``Vinh`` from ``[Model Spec]`` or the
    model. Specs are ``{"path", "pin" | "model", "component"?}``.

    **Validated first:** the driver into each V-t table's own fixture must
    reproduce it within ``validation.tolerance_pct`` of the swing, or the
    tool refuses with the per-table errors. ``corner`` is ``typ`` / ``min``
    / ``max`` (a V-t table is one column; ``fast`` / ``slow`` are refused).

    Line: ``z0_ohm`` + ``delay_ps`` (or ``length_mm`` + ``eps_eff``), or
    ``pcb_path`` + ``net`` — Z0, εeff and routed length from
    ``analyze_impedance_tool``'s stackup reading (``line.accessor`` /
    ``stackup_source`` say which substrate). Ideal lossless line; vias,
    loss and SSO not modelled (``not_modelled``).

    ``edge`` = ``rising`` / ``falling`` / ``both``. Returns ``{ok, line,
    validation, driver, receiver, thresholds, edges: {edge: {v_max, v_min,
    v_final, overshoot_v | undershoot_v, t_cross_ps, margin_v (ring-back
    beyond the threshold after the edge turns), verdict, waveform_points}},
    warnings, not_modelled}``. Voltages are absolute.
    ``analyze_reflection_tool`` keeps the one-resistor estimate.
    """
    return _analyze_ibis_link(
        driver_ibis=driver_ibis, receiver_ibis=receiver_ibis, z0_ohm=z0_ohm,
        delay_ps=delay_ps, length_mm=length_mm, eps_eff=eps_eff,
        pcb_path=pcb_path, net=net, corner=corner, edge=edge,
        package=package, timeout_s=timeout_s)


@mcp.tool()
def analyze_ibis_eye_tool(
    driver_ibis: dict,
    bit_rate_mbps: float,
    receiver_ibis: dict | None = None,
    pattern: str = "prbs7",
    n_bits: int | None = None,
    z0_ohm: float | None = None,
    eps_eff: float | None = None,
    length_mm: float | None = None,
    width_mm: float | None = None,
    copper_thickness_mm: float | None = None,
    tan_d: float | None = None,
    pcb_path: str | None = None,
    net: str | None = None,
    termination_ohm: float | None = None,
    termination_v: float = 0.0,
    corner: str = "typ",
    package: bool = True,
    timeout_s: int = 600,
) -> dict:
    """SR-2633 — eye diagram of a point-to-point net: the IBIS behavioural
    driver (``analyze_ibis_link_tool``'s, validated against its own V-t
    fixtures first) runs a PRBS (``prbs7`` / ``prbs9`` / ``prbs15``) at
    ``bit_rate_mbps`` down a **lossy** line into the IBIS receiver (clamps,
    ``C_comp``, package) or an open end; ngspice transient.

    Line: an RLGC ladder with skin-effect (R ∝ √f) and dielectric-loss
    (G = 2πf·C·tanδ) branches. From ``pcb_path`` + ``net`` (Z0, εeff,
    length, width from ``analyze_impedance_tool``'s stackup reading; copper
    thickness and tanδ from the board's ``(stackup)``; ``line.loss_sources``
    names each), or from ``z0_ohm`` + ``eps_eff`` + ``length_mm`` +
    ``width_mm`` + ``tan_d``. **Gate:** an AC run of the same ladder must
    match the closed-form attenuation at Nyquist within 5 % (``line.
    loss_check``), and the driver must reproduce its fixtures, or no eye is
    reported. ``termination_ohm`` (to ``termination_v``) adds a far-end
    resistor.

    Eye: the receiver waveform folded at the UI after the line and buffer
    settle; ``eye_height_v`` is the inner opening at the best phase,
    ``eye_width_ps`` the phase span where every 1 ≥ ``Vinh`` and every 0 ≤
    ``Vinl`` (receiver ``[Model Spec]`` / sub-parameters; the swing's
    midpoint without a receiver), with ``margin_high_v`` / ``margin_low_v``.
    Ideal clock: ISI only, no jitter. Not modelled: AMI, crosstalk, vias,
    roughness, return-plane loss (``not_modelled``). Returns ``{ok, eye,
    thresholds, line, validation, driver, receiver, warnings}``.
    """
    return _analyze_eye(
        driver_ibis=driver_ibis, receiver_ibis=receiver_ibis,
        bit_rate_mbps=bit_rate_mbps, pattern=pattern, n_bits=n_bits,
        z0_ohm=z0_ohm, eps_eff=eps_eff, length_mm=length_mm,
        width_mm=width_mm, copper_thickness_mm=copper_thickness_mm,
        tan_d=tan_d, pcb_path=pcb_path, net=net,
        termination_ohm=termination_ohm, termination_v=termination_v,
        corner=corner, package=package, timeout_s=timeout_s)


@mcp.tool()
def describe_ibis_model(
    ibs_path: str,
    model: str | None = None,
    pin: str | None = None,
    component: str | None = None,
    z0_ohm: float = 50.0,
) -> dict:
    """SR-2593 — read an IBIS ``.ibs`` buffer-model file and report what a
    board-level SI estimate can take from it. Read-only, no simulation.

    Without ``model`` / ``pin``: the file's components (pins → signal and
    model, per-pin and package R/L/C), every ``[Model]`` with its
    ``Model_type``, the ``[Model Selector]`` groups, and — by name — what is
    **not** supported: ``unsupported`` maps a model to the keywords that
    change its behaviour and are not modelled (``[External Model]``,
    ``[Algorithmic Model]``, ``[Add Submodel]``, ``[Driver Schedule]``,
    series elements); ``ignored`` lists the other keywords that were skipped;
    ``keyword_decisions`` says, per keyword, whether it refuses or flags the
    model or why it may be read past.

    With ``model`` (a ``[Model]`` or selector name) or ``pin`` (a pin of
    ``component``, default the first): that model's sub-parameters and table
    sizes, plus ``derived`` — for each corner (``typ`` / ``min`` / ``max``
    columns and the ``fast`` / ``slow`` composites) the numbers
    ``analyze_reflection_tool`` uses: the driver's output impedance at its
    first-step operating point on a ``z0_ohm`` line (pull-up I-V load-line
    intersection; falling edge alongside), swing, 20-80 % edge time from
    ``[Ramp]`` with the V-t table's figure next to it, and ``C_comp`` as the
    receiver load. A model that cannot play a role says why (an input cannot
    drive; an open-drain edge is set by the external pull-up).

    This is a reader, not ``ibischk``: it does not validate the file against
    the IBIS specification (``warnings`` repeat a few of its structural
    rules, each naming the ibischk message). Returns ``{ok, header,
    components, models, model_selectors, unsupported, ignored,
    keyword_decisions, warnings[, selected, model, derived, not_modelled]}``.
    """
    return _describe_ibis(ibs_path, model=model, pin=pin,
                          component=component, z0_ohm=z0_ohm)


@mcp.tool()
def analyze_pdn_tool(
    pcb_path: str,
    load: dict | None = None,
    discover: dict | None = None,
    copper_thickness_m: float | None = None,
    via_resistance_ohm: float = 0.5e-3,
    include_zones: bool = True,
    zone_resolution_mm: float = 1.0,
    coupled: bool = False,
    out_png: str | bool | None = None,
    check_convergence: bool | None = None,
) -> dict:
    """Phase 7b — DC voltage-drop analysis for one power net.

    ``load`` is ``{"net", "source": {"ref", "pad"}, "sinks": [{"ref", "pad",
    "current_a"}, ...], "rail_voltage_v", "max_drop_pct"}``. ``source`` is
    optional — when omitted, the analyzer auto-resolves from Phase 12a's
    regulator tree (regulator output pin producing the rail, the rail's pad of
    a converter's inductor, or first connector / battery pad on external rails
    that is no sink). A sink that is the source pad itself is not judged:
    ``within_budget`` / ``all_within_budget`` null, named in ``not_checked``.

    ``discover`` (SR-653) is the alternative to naming sinks: pass
    ``{"net_pattern": "(?i)^/?\\+?3v3$", "total_current_a": 0.5}`` and the
    rail's load pads are found, with the stated total split across them.
    Keys: ``net_pattern`` (a net's exact name wins, else regex ``re.search``;
    ``pattern_mode: "regex"`` forces regex), ``total_current_a`` **or**
    ``per_load_current_a``, optional
    ``current_hints`` (``{refdes-or-value regex: amps}``), ``strategy``
    (``"consumers"``, the default — every pad whose schematic pin is
    ``power_in``, so bypass caps / inductors / sense resistors / test points /
    the regulator output are excluded; or
    ``"worst_case_pad"`` — inject the whole current at the single
    highest-resistance pad on the rail, a worst-case probe that cannot be
    vacuous on a routed rail), ``distribution`` (``"per_component"`` default,
    or ``"per_pad"``), ``include_refs`` / ``exclude_refs``, ``rail_voltage_v``,
    ``max_drop_pct``. The result gains a ``discovery`` block listing every pad
    on the rail with its role and the reason. A pattern matching no net, a rail
    with no load pad, or a load with no current is a **loud error**. Exactly
    one of ``load`` / ``discover``.

    Returns per-sink resistance/V_drop/power, a worst-case summary, and an
    ``all_within_budget`` flag. With ``include_zones`` (default) the filled
    pours are meshed at ``zone_resolution_mm``, halved until the answer settles
    within 5 %: ``mesh.convergence`` says how far it still
    moved (``check_convergence``: ``True`` refines past 25k nodes, ``False``
    never). ``thermal_relief`` gives a terminal's spokes. Copper per layer is
    the board stackup's unless ``copper_thickness_m`` (``stackup_source``).

    ``not_included``: ``["ground return"]``, the drop on the way back, unless
    ``load`` (or ``discover``) names a ``return_net`` (``"GND"``). It is then
    solved too and the budget is judged on the sum: ``return_drop_mv`` and
    ``loop_drop_mv`` per sink, ``return_path``. ``return_pad`` on a sink or on
    ``source`` names its pad there (default: the part's largest).

    With ``coupled`` (opt-in), all sinks draw their real current in one
    simultaneous nodal solve, so each sink's reported drop includes the IR
    induced by other sinks sharing the same copper (each sink also gains
    ``self_voltage_drop_mv`` + ``coupling_mv``).

    ``out_png`` (#241): ``True`` (renders/pcb/…) or a path draws the drop
    heatmap; ``png`` on the result.
    """
    solve = {"copper_thickness_m": copper_thickness_m, "via_resistance_ohm": via_resistance_ohm,
             "include_zones": include_zones, "zone_resolution_mm": zone_resolution_mm}
    result = analyze_pdn(pcb_path, load, discover=discover, coupled=coupled,
                         check_convergence=check_convergence, **solve)
    return attach_dc_png(result, pcb_path, out_png, **solve)


@mcp.tool()
def analyze_all_power_rails_tool(
    pcb_path: str,
    currents: dict | None = None,
    discover: dict | None = None,
    rail_voltages: Optional[dict] = None,
    max_drop_pct: float = 5.0,
    copper_thickness_m: float | None = None,
    via_resistance_ohm: float = 0.5e-3,
    include_zones: bool = True,
    zone_resolution_mm: float = 1.0,
    coupled: bool = False,
    max_rows: int = 0,
    check_convergence: bool | None = None,
) -> dict:
    """Phase 7b — batch analyze_pdn across every rail in ``currents``.

    ``currents`` maps rail name to a list of ``{ref, pad, current_a}`` sink
    dicts. The source pad for each rail is auto-resolved from Phase 12a's
    regulator tree. Rail voltage is inferred from the net name (e.g.
    ``+3V3`` → 3.3 V, ``VBUS`` → 5.0 V) unless overridden via
    ``rail_voltages``; one nothing states has a drop and a null verdict
    (``not_checked``). ``coupled`` runs each rail's sinks through a single
    simultaneous nodal solve; ``check_convergence`` and each rail's ``mesh``
    block are ``analyze_pdn_tool``'s.

    ``discover`` (SR-653) adds auto-discovered rails for callers who know a net
    pattern and a current but not the board's refdes/pad names — either one
    spec (``{"net_pattern": …, "total_current_a": …}``) or
    ``{"rails": [spec, …]}`` with shared defaults. Keys are those of
    ``analyze_pdn_tool``'s ``discover``; unlike ``currents``, one spec can
    expand to several rails because the pattern resolves against the board.
    Discovery failures land as ``ok: False`` rail entries so
    ``all_within_budget`` goes False instead of a rail silently disappearing.
    ``currents`` wins on any net both reach. What was found (pads, sinks, load
    components) is in ``discovery[].rails[]``, one entry per ``net`` (#165: no
    longer repeated under each ``rails[]`` entry).

    Returns ``{ok, pcb, rails: [per-rail report], all_within_budget (null when a
    sink was not judged: ``not_checked``), worst: {net, ref, pad,
    voltage_drop_mv}}``. Copper per layer comes from the
    board stackup unless ``copper_thickness_m`` is given (``stackup_source``).
    ``not_included`` names the ground return: no rail's budget counts it here
    (``analyze_pdn_tool`` with ``return_net`` does).

    ``max_rows`` (#165, default 0 = complete): ``> 0`` cuts ``rails[].paths``,
    each ``path_segments`` and the discovered ``pads`` to that many rows, names
    what was cut in ``truncated`` / ``omitted``, and writes the complete result
    to ``<board stem>.pdn.json`` (``full_report``). ``worst`` is never cut.
    """
    return summarize_power_rails(dedupe_power_rails(analyze_all_power_rails(
        pcb_path, currents, discover=discover,
        rail_voltages=rail_voltages,
        max_drop_pct=max_drop_pct,
        copper_thickness_m=copper_thickness_m,
        via_resistance_ohm=via_resistance_ohm,
        include_zones=include_zones,
        zone_resolution_mm=zone_resolution_mm,
        coupled=coupled,
        check_convergence=check_convergence,
    )), max_rows, pcb_path)


@mcp.tool()
def check_ampacity_tool(
    pcb_path: str,
    net_currents: Optional[dict] = None,
    loads: Optional[dict] = None,
    copper_thickness_m: float | None = None,
    inner_copper_thickness_m: Optional[float] = None,
    allowed_temp_rise_c: float = 10.0,
    include_vias: bool = True,
    via_plating_um: float = 25.0,
) -> dict:
    """Phase 7b — IPC-2221 current-carrying-capacity (ampacity) check of a
    net's TRACES AND VIAS.

    Two current models, mixable: ``net_currents`` (``{net: current_a}``)
    conservatively pushes the full net current through every segment (grouped by
    layer+width with counts) and every via; ``loads`` (``{net: {source,
    sinks}}``, the ``analyze_pdn`` shape) uses a coupled nodal solve for the real
    per-segment and per-via current, so a shared trunk is checked at the summed
    current and a leaf at its own (reported as a per-net ``hot_segments`` list).
    A net in both uses ``loads``. Each segment's temperature rise comes from its
    width + copper weight + layer (outer F.Cu/B.Cu cool better than inner);
    over-budget entries report the minimum width to meet
    ``allowed_temp_rise_c``. Copper weight per layer is read
    off the board's stackup (``stackup_source`` is ``"board"``, or
    ``"assumed_default"`` for a board with none: the emitter's default stack);
    ``copper_thickness_m`` / ``inner_copper_thickness_m`` override outer / inner
    layers.

    Vias: each via on a checked net gets the barrel-annulus temperature rise
    (drill + ``via_plating_um`` plating, IPC-2221 fit, internal derating) that
    ``check_via_ampacity_tool`` and the eval grader compute. A hot via fails its
    net like a thin trace does; ``vias.hot_vias`` lists each with its net,
    location, drill and ΔT, and ``worst_via`` is the hottest. A via whose drill
    or current can't be determined is listed in ``vias.unchecked_vias`` and is
    never counted as a pass. ``include_vias=False`` checks traces only (then
    ``vias.checked`` is false).

    Pours are never passed: a net that also runs in one is at best ``null``,
    with a ``not_checked`` row naming its layers. ``loads`` also looks for the
    pour's necks; one over the budget fails the net (``pour.hot_necks``).

    Returns a per-net report with the hottest trace entry + a per-net ``vias``
    verdict, and ``all_within_budget`` over traces AND vias: ``true`` only when
    every trace and via was checked and is within budget, ``false`` when any
    failed, ``null`` when none failed but something asked for could not be
    checked (``not_checked``).
    ``traces_within_budget`` is the trace-only roll-up.
    """
    return check_ampacity(
        pcb_path, net_currents, loads=loads,
        copper_thickness_m=copper_thickness_m,
        inner_copper_thickness_m=inner_copper_thickness_m,
        allowed_temp_rise_c=allowed_temp_rise_c,
        include_vias=include_vias,
        via_plating_um=via_plating_um,
    )


@mcp.tool()
def check_via_ampacity_tool(
    pcb_path: str,
    net_currents: Optional[dict] = None,
    loads: Optional[dict] = None,
    copper_thickness_m: float | None = None,
    via_resistance_ohm: float = 0.5e-3,
    via_plating_um: float = 25.0,
    temp_c: float = 20.0,
    allowed_temp_rise_c: float = 10.0,
    include_zones: bool = True,
    zone_resolution_mm: float = 1.0,
) -> dict:
    """Phase 7b — via current-carrying-capacity (barrel ampacity) check.

    The full per-via detail behind the via half of ``check_ampacity_tool`` (which
    folds these results into its verdict). Two current models, mixable: ``net_currents``
    (``{net: current_a}``) conservatively pushes the full net current through
    every via; ``loads`` (``{net: {source, sinks}}``, the ``analyze_pdn`` shape)
    runs a coupled nodal solve for the real per-via current (a via on a shared
    trunk is checked at the summed current, a leaf via at its own), falling back
    to the conservative current if the source/sinks don't resolve. A net in both
    uses ``loads``.

    Each via with drill geometry reports its barrel copper cross-section, current
    density (A/mm²), DC I²R barrel power, and an IPC-2221-style barrel temperature
    rise (a conservative geometry-only screen — ignores plane heat-sinking — not a
    thermal sign-off). ``within_budget`` = ΔT ≤ ``allowed_temp_rise_c``. Vias
    without drill geometry are flagged as unchecked. ``temp_c``
    scales copper resistivity (affects the barrel I²R). Returns a per-net report
    with the hottest via + an ``all_within_budget`` roll-up (``null``: see
    ``not_checked``). The nodal solve
    reads each layer's copper off the board stackup unless
    ``copper_thickness_m`` is given (``stackup_source`` on the result).
    """
    return check_via_ampacity(
        pcb_path, net_currents, loads=loads,
        copper_thickness_m=copper_thickness_m,
        via_resistance_ohm=via_resistance_ohm,
        via_plating_um=via_plating_um,
        temp_c=temp_c,
        allowed_temp_rise_c=allowed_temp_rise_c,
        include_zones=include_zones,
        zone_resolution_mm=zone_resolution_mm,
    )


@mcp.tool()
def segment_currents_tool(
    pcb_path: str,
    load: dict,
    copper_thickness_m: float | None = None,
    via_resistance_ohm: float = 0.5e-3,
    include_zones: bool = True,
    zone_resolution_mm: float = 1.0,
) -> dict:
    """Phase 7b — per-track-segment current for a net via a coupled nodal solve.

    ``load`` is the ``analyze_pdn`` shape (``{net, source: {ref, pad}, sinks:
    [{ref, pad, current_a}]}``) but ``source`` is required (no auto-resolution).
    Solves the net's conductor graph with all sinks drawing at once and
    back-computes each segment's current from the node-voltage drop across it,
    so a shared trunk carries the sum of the leaf currents. Returns
    ``{ok, net, total_current_a, segments: [{at_mm, layer, width_mm, length_mm,
    current_a}], mesh, warnings}``. The mesh is ``analyze_pdn``'s, refined alike;
    a track on the rail's own pour carries its width's share of the sheet
    current. Copper per layer comes from the board stackup
    unless ``copper_thickness_m`` is given (``stackup_source`` on the result).
    """
    return segment_currents(
        pcb_path, load,
        copper_thickness_m=copper_thickness_m,
        via_resistance_ohm=via_resistance_ohm,
        include_zones=include_zones,
        zone_resolution_mm=zone_resolution_mm,
    )


@mcp.tool()
def analyze_impedance_tool(
    pcb_path: str,
    targets: Optional[dict] = None,
    default_target_ohm: float = 50.0,
    tolerance_pct: float = 10.0,
    diff_spacing_mm: Optional[float] = None,
    dielectric_height_mm: Optional[float] = None,
    dielectric_eps_r: Optional[float] = None,
    copper_thickness_mm: Optional[float] = None,
    include_power: bool = False,
    coplanar_gaps: dict | None = None,
) -> dict:
    """Phase 7b — quasi-static controlled-impedance check (2-D line models).

    For each routed signal net, reads Z0, effective permittivity and delay of
    its dominant layer + width from the board's ``(stackup)`` — no field solver.
    ``targets`` overrides the per-net target impedance (Ω); otherwise
    ``default_target_ohm`` applies. Power / ground nets are skipped unless
    ``include_power`` or an explicit target is set.

    The verdict covers every (layer, width) of a net (``sections``): one off
    target over a run of more than 2 mm fails it (``grading_floor``). A net with
    no pour on its model's plane layer is not graded (``reference_coverage``).

    A differential pair whose class records a target (the project's
    ``.kicad_dru``) is graded on it at the gap measured from the copper
    (``measured_gap_mm``, ``coupled_fraction``); legs that do not run together
    fail with ``status: "not_coupled"``. Without a recorded target, pass
    ``diff_spacing_mm``, the gap to look for, to get a differential Z0.

    A board with no stackup is solved on the emitter's default stack
    (``stackup_source: "assumed_default"``) unless you pass
    ``dielectric_height_mm`` + ``dielectric_eps_r`` (+
    ``copper_thickness_mm``) to model every net as microstrip.

    ``z0_ohm`` is bare copper. Under a declared solder mask an outer-layer net
    also carries ``z0_masked_ohm``, and ``impedance_basis: "masked"`` says the
    verdict is taken on it. The delay follows the same rule
    (``delay_basis``, ``delay_masked_ps``; ``skew_ps`` is the line's). A net
    under a mask opening (``mask_openings``) is two sections:
    ``impedance_basis`` names the longer, ``other_section`` the shorter.

    ``coplanar_gaps`` (net → slot mm): grounded-coplanar nets, read from a
    2-D solve (bare and masked); refused outside its range.

    Returns ``{ok, nets, diff_pairs, all_within_tolerance (null: see
    not_checked), not_checked, worst, warnings}``;
    out-of-tolerance nets carry a ``suggested_width_mm`` for the target.
    """
    return analyze_impedance(
        pcb_path,
        targets=targets,
        default_target_ohm=default_target_ohm,
        tolerance_pct=tolerance_pct,
        diff_spacing_mm=diff_spacing_mm,
        dielectric_height_mm=dielectric_height_mm,
        dielectric_eps_r=dielectric_eps_r,
        copper_thickness_mm=copper_thickness_mm,
        include_power=include_power,
        coplanar_gaps=coplanar_gaps,
    )


@mcp.tool()
def analyze_length_match_tool(
    pcb_path: str,
    groups: Optional[dict] = None,
    tolerance_mm: Optional[float] = None,
    tolerance_ps: Optional[float] = None,
    dielectric_height_mm: Optional[float] = None,
    dielectric_eps_r: Optional[float] = None,
    copper_thickness_mm: Optional[float] = None,
    coplanar_gaps: dict | None = None,
) -> dict:
    """Phase 7b — length / propagation-delay matching across net groups.

    ``groups`` maps a group name → list of net names (a diff pair, a parallel
    bus). When omitted, diff pairs are auto-derived from polarity-token names.
    A leg's length is its route from pad to pad, via barrels included, converted
    to delay via its own layer's εeff. An open, branched or poured net has no such
    length: it goes to ``not_checked`` with the reason. Pads of one part tied at
    an end by at most 4 mm (USB-C A6/B6) are one end: see ``merged_pads`` on the
    leg and ``pad_tie_rule``. A group passes when its
    length spread ≤ ``tolerance_mm`` and time skew ≤ ``tolerance_ps`` (if given).

    On an outer layer whose stackup declares a solder mask (thickness and
    ``epsilon_r`` on F.Mask / B.Mask) a leg also carries ``delay_masked_ps``
    and the skew is taken on it (``delay_basis: "masked"``); ``delay_ps`` and
    ``skew_bare_ps`` stay the bare-copper figures. A leg under a solder-mask
    opening carries ``mask_open_length_mm`` and ``delay_line_ps`` (that length
    at the bare delay, the rest at the masked one), which the skew then uses.
    ``coplanar_gaps`` (net → slot mm) gives a leg the grounded-coplanar
    line's delay, as in ``analyze_impedance_tool``.

    Returns ``{ok, groups, all_matched (null: see not_checked), not_checked,
    worst, warnings}``.
    """
    return analyze_length_match(
        pcb_path, groups,
        tolerance_mm=tolerance_mm,
        tolerance_ps=tolerance_ps,
        dielectric_height_mm=dielectric_height_mm,
        dielectric_eps_r=dielectric_eps_r,
        copper_thickness_mm=copper_thickness_mm,
        coplanar_gaps=coplanar_gaps,
    )


@mcp.tool()
def analyze_reference_plane_continuity_tool(
    pcb_path: str,
    signal_nets: list,
    reference_nets: tuple = ("GND",),
    sample_step_mm: float = 0.5,
) -> dict:
    """Phase 16 C5 — reference-plane continuity grader for high-speed traces.

    A high-speed trace needs a continuous return directly under it: a
    ``reference_nets`` (default ``("GND",)``) copper pour on a physically
    adjacent copper layer. Where the plane is missing (off the pour edge, across
    a split, or on a layer with no adjacent reference) the return current has to
    detour — an impedance discontinuity and an EMI antenna. For each net in
    ``signal_nets`` this cuts its routed centre line (arcs as arcs) exactly at
    the edges of the adjacent-layer reference pours: ``coverage`` is by length,
    and a split is found whatever its width. ``sample_step_mm`` only spaces the
    points ``sampled`` / ``referenced`` count; it must be above 0.

    This is a **post-route grader** (no field solve — pair it with a routed,
    pour-filled board, like ``analyze_length_match_tool``): KiCad has no native
    plane-continuity DRC, so this realizes that SI rule. The fix for a gap is to
    keep the trace over the pour and add a return-path stitch via at layer
    changes.

    Returns ``{ok, reference_nets, nets:[{net, segments, sampled, referenced, coverage,
    gap_runs:[{layer, start, end, length_mm}], continuous}], worst, all_continuous
    (null: see not_checked), not_checked, warnings}``. Unrouted nets report
    ``coverage=None``."""
    return analyze_reference_plane_continuity(
        pcb_path, signal_nets,
        reference_nets=reference_nets,
        sample_step_mm=sample_step_mm,
    )


@mcp.tool()
def analyze_reference_plane_crossings_tool(
    pcb_path: str,
    signal_nets: list | None = None,
    reference_nets: tuple = ("GND",),
    clearance_mm: float | None = None,
) -> dict:
    """SR-516 — detect signal nets crossing a slot/split in their reference plane.

    The missing middle between the field oracle and the fixer: foreign copper
    routed ON a signal's reference layer (a power trace on the GND plane layer)
    carves a clearance slot through the return pour, and a signal trace
    crossing over it takes frequency-growing insertion loss (measured 0.1 dB
    @1 GHz → 24 dB @10 GHz on the SR-91 coupon). On solar_charger this exact
    defect (+5V under MCU_LPUART_TX on In2.Cu) cost a multi-phase FDTD
    investigation (SR-477) to find by census.

    Pure geometry, no field solve: per routed signal segment, the physically
    adjacent copper layers carrying a ``reference_nets`` pour are its
    reference; any foreign-net track there crossing under/over the segment
    inside the pour outline is a slot crossing (``kind: "track"``). So is another
    net's pour under the segment (``"pour"``), and a split between two pieces of
    the plane or a slot in one (``"gap"``, no ``offender_net``); the clearance
    hole of a pad or a via is not reported. ``signal_nets=None`` scans
    every non-reference net (bare names match hierarchical suffixes).

    Findings are ranked by the measured severity model (SR-477 phase H): slot
    delay scales ~w^0.61 in slot WIDTH but ~linearly in DETOUR (crossing →
    nearest end of the offender's run), so every crossing is flagged (no slot
    is thin enough to be safe) and ``detour_mm`` drives severity;
    ``detour_mm=None`` (a ring — no free end) is the worst case.
    ``est_delay_ps`` is single-geometry ranking guidance, not a prediction.

    Returns ``{ok, crossings:[{net, at, layer, ref_layer, kind, offender_net,
    slot_width_mm, detour_mm, est_delay_ps, severity}], no_crossings (null: see
    not_checked), not_checked, checked_nets, reference_nets, warnings, fix}`` sorted
    worst-first."""
    return find_reference_plane_crossings(
        pcb_path, signal_nets,
        reference_nets=reference_nets,
        clearance_mm=clearance_mm,
    )


@mcp.tool()
def check_rf_structure_layout_tool(
    pcb_path: str,
    f_max_hz: float,
    nets: Optional[list] = None,
    region: Optional[list] = None,
    rules: Optional[list] = None,
    targets: Optional[dict] = None,
    default_target_ohm: float = 50.0,
    tolerance_pct: float = 10.0,
    reference_nets: tuple = ("GND",),
    perimeter_step_mm: float = 0.5,
    sample_step_mm: float = 0.5,
    dielectric_height_mm: Optional[float] = None,
    dielectric_eps_r: Optional[float] = None,
    copper_thickness_mm: Optional[float] = None,
    antenna_ref: str | None = None,
    substrate_tol_pct: float = 10.0,
) -> dict:
    """Issue SR-95 — grade an existing RF structure's layout against the
    field-validated RF rules at ``f_max_hz`` (the highest frequency the
    structure must behave at). A **check surface** — findings only, no
    auto-fix, not part of default DRC/DFM output.

    Three rules, each threshold citing the openEMS study that validated it:

    * ``controlled_impedance_feed`` — every width of each net vs the target, as
      ``analyze_impedance_tool`` grades it (``skipped`` with no pour under it);
      out-of-tolerance rows carry the solved target width.
    * ``reference_plane_continuity`` — continuous adjacent-layer reference
      pour under every routed segment (the return-path study measured a plane
      slot at 14.5 dB excess loss @ 10 GHz).
    * ``stitching_fence`` — every sampled point of the region perimeter has a
      reference via within λ_g/20 (local pitch ≤ λ_g/10 — the via-fence
      study's electric-wall rule), and every signal layer transition has a
      reference stitch via within λ_g/10.

    Four more for **PCB antennas** (SR-583 slice C + SR-745), which invert the premise
    above — a radiator needs its reference plane *absent*, and copper where it
    needs air deletes the antenna rather than degrading it. They need
    ``antenna_ref`` (the antenna footprint's designator) and are ``skipped``
    without it, because a library antenna's radiator is an ``fp_poly`` with no
    net and cannot be selected by net name:

    * ``antenna_keepout_declared`` — a ``copperpour not_allowed`` rule area
      covers the radiator on every copper layer. Not inferable from pour
      outlines: an outline spans the board whether or not a rule area stops
      its copper.
    * ``antenna_keepout_matches_footprint`` — the drawn area matches the
      outline the footprint itself ships on ``Dwgs.User``. Fails on clearing
      **too little** *and* **too much** — for an IFA the plane edge is the
      counterpoise, so over-clearing retunes it just as surely.
    * ``antenna_keepout_clear`` — no foreign copper actually inside the
      keepout. The antenna's own signal nets are allowed (the feed has to
      reach it); its reference net is not.
    * ``antenna_reference_substrate`` (SR-745) — the board's stackup vs the
      substrate the footprint was **drawn for**, read from the footprint's
      own ``Antenna_Ref_*`` properties or the seeded table in
      ``analysis/data/antenna_reference_substrates.json``. Reports the delta
      **with its direction**: a thinner / lower-εr substrate means less
      dielectric loading, so resonance moves **UP** (measured: TI's 1.14 mm
      reference IFA on a 0.58 mm stack landed at 2.787 GHz vs 2.45 GHz).
      ``substrate_tol_pct`` is the per-axis allowance. This rule has a
      fourth status, **``unverified``** — an antenna whose reference stackup
      nobody recorded is neither a pass nor a board defect, and it still
      emits a finding rather than staying silent. Nothing is ever inferred
      from the copper: an unsourced value is declared ``unknown``.

    Name the structure by its signal ``nets`` and/or an explicit ``region``
    ``[x0, y0, x1, y1]`` (mm; defaults to the nets' copper bbox). Rules
    missing their inputs are ``skipped`` with a warning, never guessed.
    Boards without a ``(stackup)``: pass ``dielectric_height_mm`` +
    ``dielectric_eps_r`` (+ optional ``copper_thickness_mm``).

    Returns ``{ok, f_max_hz, stackup_source, lambda_g_mm, rules: {name: {status, cite,
    …full rows…}}, findings, counts, warnings}`` — per-rule status plus the
    flat failure list with locations (gap runs, transition sites). ``counts``
    has ``rules_unverified`` too (also: a net was not graded); the four
    buckets sum to the rules that ran.
    """
    return check_rf_structure_layout(
        pcb_path,
        f_max_hz=f_max_hz,
        nets=nets,
        region=tuple(region) if region else None,
        rules=tuple(rules) if rules else None,
        targets=targets,
        default_target_ohm=default_target_ohm,
        tolerance_pct=tolerance_pct,
        reference_nets=reference_nets,
        perimeter_step_mm=perimeter_step_mm,
        sample_step_mm=sample_step_mm,
        dielectric_height_mm=dielectric_height_mm,
        dielectric_eps_r=dielectric_eps_r,
        copper_thickness_mm=copper_thickness_mm,
        antenna_ref=antenna_ref,
        substrate_tol_pct=substrate_tol_pct,
    )


@mcp.tool()
def generate_rf_fence(
    pcb_path: str,
    f_max_hz: float,
    nets: Optional[list] = None,
    region: Optional[list] = None,
    out_pcb: Optional[str] = None,
    reference_net: str = "GND",
    offset_mm: float = 0.5,
    pitch_mm: Optional[float] = None,
    via_size_mm: float = 0.6,
    via_drill_mm: float = 0.3,
    clearance_mm: float | None = None,
    dielectric_eps_r: Optional[float] = None,
    verify: bool = True,
) -> dict:
    """Generate the λ_g/10 stitching-via fence that
    ``check_rf_structure_layout``'s ``stitching_fence`` rule grades — the
    checker's dual (SR-310 lane 4).

    Drops a ``reference_net`` via ring around the RF structure (named by
    signal ``nets`` and/or ``region`` ``[x0,y0,x1,y1]`` mm, same convention
    as the checker) on the region perimeter expanded by ``offset_mm``. The
    pitch is auto-sized to the widest spacing that still satisfies the
    check — ``2·√((λ_g/20)² − offset²)``, capped at λ_g/10 — so the fence
    passes by construction; an explicit ``pitch_mm`` is honoured if tighter.
    ``offset_mm`` must stay below λ_g/20 (validated).

    A via goes only where the board's own rules allow one (``rules``): clear
    of foreign copper, pour fills, holes, the outline and via rule areas, and
    in the reference pour. ``clearance_mm`` raises the copper clearance, never
    lowers it. The rest are in ``vias_skipped`` / ``skipped_by`` — a skip can
    open a fence gap, which the verification honestly grades. ``ok`` is false
    (``via_net_changed``) if KiCad loads a via on another net, which DRC does
    not report. The result carries
    ``fence_check_before`` / ``fence_check_after`` (the A3 rule re-run on
    input and output — ``after.status == "pass"`` is the gate) plus the
    standard ``drc_delta``. The input board is never modified; output lands
    at ``out_pcb`` (default sibling ``<stem>.fenced.kicad_pcb``) with the
    input's ``.kicad_pro`` / ``.kicad_dru`` beside it (``pro_out``, SR-3263). Boards
    without a ``(stackup)`` are refused: pass ``dielectric_eps_r``
    (``stackup_source`` says which was used).
    """
    return _generate_rf_fence(
        pcb_path, f_max_hz=f_max_hz, nets=nets,
        region=tuple(region) if region else None, out_pcb=out_pcb,
        reference_net=reference_net, offset_mm=offset_mm, pitch_mm=pitch_mm,
        via_size_mm=via_size_mm, via_drill_mm=via_drill_mm,
        clearance_mm=clearance_mm, dielectric_eps_r=dielectric_eps_r,
        verify=verify)


@mcp.tool()
@records.keeps_antenna_rules
def generate_antenna_keepout(
    pcb_path: str,
    antenna_ref: str,
    out_pcb: str | None = None,
    rect_mm: list | None = None,
    mpn: str | None = None,
    margin_mm: float = 0.0,
    name: str = "ANTENNA_KEEPOUT",
    layers: list | None = None,
    replace_existing: bool = True,
    allow_nets: list | None = None,
    reference_nets: tuple = ("GND",),
    write_dru: bool = True,
    overreach_tol_mm: float = 0.5,
    verify: bool = True,
    drc: bool = True,
    refill: bool = True,
) -> dict:
    """Draw the ``copperpour not_allowed`` rule area a PCB antenna needs —
    the dual of ``check_rf_structure_layout``'s ``antenna_keepout_declared``
    and ``antenna_keepout_matches_footprint`` rules (SR-1106).

    ``antenna_ref`` is the antenna footprint's designator — **not** a net. A
    library antenna's radiator carries no net (SR-651).

    A chip antenna (``mpn``, else the footprint's Value / MPN) gets its vendor's
    clearance; an area already covering it is kept.

    Else the rectangle is the union of the footprint's own ``Dwgs.User``
    recommendation and the radiator's bbox: the vendor outline is what C2
    grades, and the radiator bbox (which includes the feed and shorting pads,
    slightly outside that outline) is what C1 samples, so the union is what
    passes both. Pass ``rect_mm`` ``[x0,y0,x1,y1]`` to override, or
    ``margin_mm`` to expand — but note that **over-clearing is a defect too**:
    for an inverted-F the ground plane is the counterpoise, not background, so
    clearing past the vendor outline retunes the antenna.

    ``replace_existing`` (default) drops rule areas that bar ``copperpour``
    and overlap the new one, because C2 merges the bbox of *every* such area
    on the board — a stale hand-drawn keepout keeps the rule failing however
    right the new one is. Switcher keep-outs keep ``copperpour allowed`` by
    design and are never touched.

    ``write_dru`` also emits the ``A.insideArea`` rule into the output's
    ``.kicad_dru``, excusing the antenna's signal nets but not its reference
    net. The zone's ``(keepout …)``
    flags are autorouter / fill hints; the DRU rule is what ``kicad-cli pcb
    drc`` enforces.

    Pour fill inside the new area is dropped (``stale_fills_dropped``) and
    ``refill`` (default) refills the saved board (``zone_refill``).

    Returns ``{ok, pcb_in, pcb_out, rect_mm, rect_source, layers,
    removed_areas, stale_fills_dropped, zone_refill, dru_path, pro_out, geometry,
    rules_before, rules_after, drc_delta, drc_after_graded, warnings}``.
    The input board is never modified; output goes to ``out_pcb`` (default
    ``<stem>.keepout.kicad_pcb``) beside the input's ``.kicad_pro``
    (``pro_out``, SR-3263).
    ``rules_after`` — the full ``antenna_keepout_report`` re-run on the
    output — is the gate, not the fact that a zone was written. It is free
    (pure geometry); ``drc=False`` drops only the ``kicad-cli`` DRC delta.
    """
    return _generate_antenna_keepout(
        pcb_path, antenna_ref=antenna_ref, out_pcb=out_pcb,
        rect_mm=tuple(rect_mm) if rect_mm else None, mpn=mpn, margin_mm=margin_mm,
        name=name, layers=layers, replace_existing=replace_existing,
        allow_nets=allow_nets, reference_nets=tuple(reference_nets),
        write_dru=write_dru, overreach_tol_mm=overreach_tol_mm, verify=verify,
        drc=drc, refill=refill)


@mcp.tool()
def analyze_ac_pdn_tool(
    pcb_path: str,
    rail: str,
    v_ripple_v: float,
    i_transient_a: float,
    return_net: str | None = None,
    cap_models: Optional[dict] = None,
    vrm: Optional[dict] = None,
    include_plane_cap: bool = True,
    f_start_hz: float = 1e4,
    f_stop_hz: float = 1e9,
    points_per_decade: int = 50,
    load_ref: str | None = None,
    load_at_mm: list[float] | None = None,
    out_png: str | bool | None = None,
    return_nets: list[str] | None = None,
    cap_geometry: dict | None = None,
    z_target_points: list[list[float]] | None = None,
) -> dict:
    """Phase 7b — AC PDN impedance profile (target-impedance method, lumped RLC).

    Finds the rail's bypass caps on the PCB (a ``C*`` part bridging ``rail`` ↔ a
    return net), models each as a series R-L-C (per-package ESR/ESL, or
    ``cap_models={ref: {esr, esl, c}}``), adds the plane capacitance and a
    regulator branch (``vrm={r, l}``), and sweeps ``|Z(f)|`` against ``Z_target =
    v_ripple_v / i_transient_a``. Returns the curve, ``peak``,
    ``anti_resonances``, the caps, and ``within_target`` / ``margin`` at the
    ``worst`` point.

    With no ``return_net`` / ``return_nets``, every ground-named net counts as
    one node: read ``return_nets`` on the result. ``plane_pairs`` lists the
    facing rail / return pours. ``vrm_model: "default"`` means a generic 2 mΩ +
    2 nH stood in for the regulator.

    ``cap_geometry={ref: {pin_to_cap_mm, cap_to_via_mm, [plane_depth_mm,
    trace_width_mm, via_radius_mm, n_return_vias]}}`` adds each mounting loop to
    the ESL (the board is not read for it). ``z_target_points=[[freq_hz, ohm],
    ...]`` (rising; log-log between, level outside) replaces the flat target.

    Points above the planes' first cavity mode (``plane_cavity_f10_hz``) are
    flagged ``out_of_model`` and left out of the verdict: field-solve that band
    with openEMS.

    ``load_ref`` (the IC) or ``load_at_mm`` ``[x, y]`` adds each cap's plane
    spreading inductance to the load (``load_sep_mm``, ``spreading_l_h``).

    ``out_png``: ``True`` (→ ``renders/pcb/<date>/pdn-<board>/``) or a path draws
    log-log |Z(f)|; see ``png`` / ``png_error``.
    """
    return attach_ac_png(analyze_ac_pdn(
        pcb_path, rail,
        v_ripple_v=v_ripple_v,
        i_transient_a=i_transient_a,
        return_net=return_net,
        cap_models=cap_models,
        cap_geometry=cap_geometry,
        return_nets=return_nets,
        z_target_points=z_target_points,
        vrm=vrm,
        include_plane_cap=include_plane_cap,
        f_start_hz=f_start_hz,
        f_stop_hz=f_stop_hz,
        points_per_decade=points_per_decade,
        load_ref=load_ref,
        load_at_mm=tuple(load_at_mm) if load_at_mm else None,
    ), pcb_path, out_png)


@mcp.tool()
def derive_layout_rules_tool(project_path: str) -> dict:
    """Phase 12d — suggest per-netclass track widths, clearances, and diff-pair rules.

    Runs Phase 12a classification, then picks a class (Power / HighCurrent_Power
    / Ground / DiffPair / DiffPair_USB / Default) for each net. Returns the
    full patch as structured data plus a Markdown review report. The project
    is **not** modified — call :func:`apply_layout_rules_tool` to write the
    patch into the ``.kicad_pro``.
    """
    g = NetGraph.from_describe(describe_project(project_path))
    legacy_emit_annotate(g)     # what apply_layout_rules_tool writes
    build_power_tree(g)  # ensures regulator-output overrides run
    patch = derive_layout_rules(g)
    return {
        "patch": patch.to_dict(),
        "report_markdown": render_rules_report(patch),
    }


@mcp.tool()
@records.writes_rules("project_path")
def apply_layout_rules_tool(project_path: str, dry_run: bool = False) -> dict:
    """Phase 12d — derive the layout-rules patch and write it into the ``.kicad_pro``.

    ``dry_run=True`` returns the before/after structural diff without touching
    the file. Default writes the file and returns the same diff. ``project_path``
    accepts the .kicad_pro path or any project-file sibling.
    """
    sch, pcb = _resolve_sch_pcb(project_path)
    pro = Path(project_path)
    if pro.suffix != ".kicad_pro":
        pro = pro.with_suffix(".kicad_pro")
    g = NetGraph.from_describe(describe_project(project_path))
    legacy_emit_annotate(g)
    build_power_tree(g)
    patch = derive_layout_rules(g)
    result = apply_layout_rules_to_pro(pro, patch, dry_run=dry_run)
    result["summary"] = patch.summary
    result["assignment_count"] = len(patch.assignments)
    return result


