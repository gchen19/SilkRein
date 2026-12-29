"""MCP tools — analysis.

Split out of ``server.py`` in SR-604; the bodies moved verbatim. Importing this
module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from typing import Optional

from silkrein.analysis.analysis.held_pins import BUCKETS
from silkrein.analysis.analysis.pin_overrides import override_report, parse_overrides
from silkrein.analysis.analysis.rail_voltages import rail_voltage_report
from silkrein.server import design_record_writers as records
from silkrein.server import verify_summary
from silkrein.server.mcp_app import (
    NetGraph,
    annotate,
    build_enable_tree,
    build_pin_voltage_overlay,
    build_power_tree,
    check_floating_control_pins,
    check_pin_voltage_tolerance,
    check_power_cycles,
    check_strap_conflicts,
    check_support_pins,
    check_voltage_mismatch,
    derive_boot_sequence,
    describe_project,
    mcp,
    render_enable_tree,
    render_power_tree,
    render_sequence_mermaid,
    verify_boot_sequence,
)


@mcp.tool()
def analyze_power_tree(
    project_path: str,
    loads: dict | None = None,
    rail_voltages: dict | None = None,
    regulators: dict | None = None,
    electrical_characteristics_dir: str | None = None,
    ambient_c: float = 50.0,
) -> dict:
    """Extract the power distribution tree from the schematic and check each
    regulator against its load (rated output current, dropout, dissipation) and
    its feedback divider against the rail's voltage.

    Returns ``rails``, ``regulators``, external ``sources``, a mermaid
    ``flowchart TD``, and ``rail_budget``: ``{status, regulators, findings,
    not_assessed}``. A schematic states no currents, so without inputs the
    budget is ``not_assessed``, never a pass; each entry's ``needs`` names the
    input that would unlock it:

    * ``loads`` in amps: ``{"U1": 0.05}``, ``{"U1": {"+3V3": 0.05, "+1V8":
      0.01}}`` for a part on several rails, ``{"+3V3": 0.2}`` for a rail's
      total. A load that no regulator row used is in ``unused_loads``. A part
      left out is unknown, not zero: the sum can then prove an overload but
      not a pass. A regulator's input current follows from its own load.
    * ``rail_voltages``: ``{"+VSYS": 3.8}``, or ``{"+BATT": [3.0, 4.2]}`` where
      the minimum matters (dropout) or the maximum (heat).
    * ``regulators``: ``{"U4": {"i_out_max_a": 0.5, "dropout_v": 0.3,
      "theta_ja_c_per_w": 60}}``; also ``efficiency`` (0-1),
      ``on_resistance_ohm``, ``quiescent_a``, ``t_junction_max_c``, ``v_ref``
      (the voltage its feedback pin is held at),
      ``topology`` (linear | switcher | load_switch), ``input_rail``.
    * ``electrical_characteristics_dir``: tables saved by
      ``save_electrical_characteristics``, for what ``regulators`` leaves out.
    """
    from silkrein.authoring.authoring.rail_budget import check_rail_budget
    g = NetGraph.from_describe(describe_project(project_path))
    annotate(g, rail_voltages)
    pt = build_power_tree(g)
    return {
        "rails": pt["rails"],
        "regulators": pt["regulators"],
        "sources": pt["sources"],
        "mermaid": render_power_tree(pt),
        **rail_voltage_report(g.nets, rail_voltages),
        "rail_budget": check_rail_budget(
            g, loads=loads, rail_voltages=rail_voltages, regulators=regulators,
            electrical_characteristics_dir=electrical_characteristics_dir,
            ambient_c=ambient_c),
    }


@mcp.tool()
def analyze_enable_tree(project_path: str) -> dict:
    """Extract the enable/reset causality graph.

    Returns active driver edges, hw-enabled pins (pull resistors), rail-tied
    pins (always-on when a rail is up), floating pins (no driver found), and
    a mermaid ``flowchart LR`` diagram. A pull or tie is compared with the
    pin's active level: ``held_inactive`` pins keep their part off,
    ``waits_for_driver`` ones do until something else on the net moves them,
    and ``undecided`` ones have a level neither name nor part tells.
    """
    g = NetGraph.from_describe(describe_project(project_path))
    annotate(g)
    pt = build_power_tree(g)
    et = build_enable_tree(g, causality=pt["causality"])
    return {
        "active_edges": et["active_edges"],
        "hw_enabled": et["hw_enabled"],
        "rail_tied": et["rail_tied"],
        "contention": et["contention"],
        "floating": et["floating"],
        **{k: et[k] for k in BUCKETS},
        "control_pins": verify_summary.control_pins(g, et),
        "mermaid": render_enable_tree(et),
    }


@mcp.tool()
def check_power_cycles_tool(project_path: str) -> dict:
    """Detect chicken-and-egg / circular power-up dependencies.

    Returns cycles (every non-trivial SCC), with each tagged as ``critical``
    (a member can never start; ``reason`` names the pin that waits for its own
    part) or ``info`` (an enable is released from outside: a pull-up, a button,
    an always-on part). A regulator's input rail is no such entry. ``info`` with
    ``confirmed: false`` rests on something the schematic does not settle.
    ``dependencies`` counts what was looked at: 0 is no pass.
    """
    g = NetGraph.from_describe(describe_project(project_path))
    annotate(g)
    pt = build_power_tree(g)
    build_enable_tree(g, causality=pt["causality"])
    return {**check_power_cycles(g, pt["causality"]),
            "dependencies": verify_summary.dependencies(pt["causality"])}


@mcp.tool()
def check_floating_pins(project_path: str) -> dict:
    """Detect enable/reset pins with no driver, no pull, and no rail tie, and
    those held inactive: a pull or tie at the level that keeps the part off
    (``kind: "held_inactive"``), with no driver.

    ``undecided`` lists held pins whose active level neither the name nor the
    part says (a plain ``RESET``, ``CE``, ``SHDN``): check the datasheet.

    Known-good cases (e.g. STM32 NRST with internal pull-up) are suppressed
    by default but reported separately so agents can see the full picture.
    ``control_pins`` counts the pins recognised: 0 is no pass.
    """
    g = NetGraph.from_describe(describe_project(project_path))
    annotate(g)
    pt = build_power_tree(g)
    et = build_enable_tree(g, causality=pt["causality"])
    return {**check_floating_control_pins(g, enable_tree_result=et),
            "control_pins": verify_summary.control_pins(g, et)}


@mcp.tool()
def check_strap_conflicts_tool(project_path: str) -> dict:
    """Lint MCU boot-strap nets for conflicts a symbol library cannot see.

    Flags LED loads (ESP32 GPIO2 class), heavy caps (GPIO0 rule), boot
    buttons with no pull, and peripheral ICs loading a strap (GPIO12/MTDI
    brick class). Mode-select jumpers/headers and the RP2040 shared
    QSPI_SS/BOOTSEL node are reported separately as suppressed — deliberate
    strapping, not conflicts.

    A strap at the level that stops a normal boot (``strap_wrong_level``) or at
    none (``strap_floating``) is a finding for STM32 BOOT0, ESP32 / S3 / C3 and
    RP2040. ``straps`` gives each pin's ``level``, ``set_by`` and ``status``;
    ``undecided`` ones are counted, not passed. Strap pins resolve by pin NAME (the SR-385
    boot_strap role, plus value-gated vendor tables), so boards whose symbols
    carry no pin names produce no findings.
    """
    g = NetGraph.from_describe(describe_project(project_path))
    return check_strap_conflicts(g)


@mcp.tool()
def derive_boot_sequence_tool(project_path: str) -> dict:
    """Derive the board's boot sequence as a topological order of components and
    power rails.

    Returns a stepwise timeline, a list of any cycles that prevent clean ordering,
    and a mermaid ``sequenceDiagram`` rendering for human review. An enable or
    reset pin held inactive with no driver leaves no order: ``ok`` is false and
    ``blocked_by`` names the pin.
    """
    g = NetGraph.from_describe(describe_project(project_path))
    annotate(g)
    pt = build_power_tree(g)
    build_enable_tree(g, causality=pt["causality"])
    seq = derive_boot_sequence(g, pt["causality"])
    seq["dependencies"] = verify_summary.dependencies(pt["causality"])
    seq["mermaid"] = render_sequence_mermaid(seq)
    return seq


@mcp.tool()
def verify_boot_sequence_tool(project_path: str, proposed_sequence: list,
                              allow_partial: bool = False) -> dict:
    """Verify a proposed boot timeline against the causality graph.

    ``proposed_sequence`` is a list of ``{"step": int, "nodes": [...]}`` entries.
    ``ok`` needs every prerequisite strictly earlier, every name known, and
    (#258) every node of the derived boot tree placed once: ``coverage`` lists
    ``missing`` nodes, ``unknown`` names (not in the schematic: a typo) and
    ``unknown_to_graph`` ones (in the schematic, missed by the derived tree).
    A malformed entry, a node listed twice, an empty sequence and a cyclic
    tree (``cycles`` names the members) are violations, never ok.
    ``allow_partial=True`` lets omitted nodes through for a deliberate
    prefix check; the result then says ``partial: true`` / ``complete: false``.
    """
    g = NetGraph.from_describe(describe_project(project_path))
    annotate(g)
    pt = build_power_tree(g)
    build_enable_tree(g, causality=pt["causality"])
    return verify_boot_sequence(g, pt["causality"], proposed_sequence,
                                allow_partial=allow_partial)


@mcp.tool()
def check_voltage_mismatch_tool(
    project_path: str,
    pin_limits_dir: str | None = None,
    rail_voltages: dict | None = None,
) -> dict:
    """Detect signal nets that span multiple voltage domains.

    Flags nets where endpoint components are powered from rails at different
    nominal voltages (e.g. a 3.3V GPIO driving a 1.8V-only input). I²C/SPI/SWD
    bidirectional buses are downgraded to warnings by default.

    A part with several supplies is compared by its I/O supply where the pin
    names say which it is (IOVDD, VDDIO, VIO; a VCCA/VCCB translator per
    side). Where they do not, a net that fits one supply and not another is
    in ``undecided`` (not a violation): check which supply drives that pin.

    A pull-up sets a net's level only if no push-pull output is on it; then
    a pin whose supply is below the pull-up rail is flagged.

    ``pin_limits_dir`` is an optional directory of
    ``<MPN>.pin_limits.json`` files (``kicad_mcp.pin_limits/1``). A pin entry
    with ``"io_supply": "<supply pin name>"`` is compared by that supply;
    ``"io_supply": "none"`` (fixed-threshold input, open-drain output) is
    compared only against the pin's rated maximum. The result then lists
    ``datasheet_pins``, ``datasheet_skipped``, ``datasheet_problems`` and
    ``datasheet_warnings`` (tables that decided nothing: they match no part, or
    a part whose suffix is not a known order code).

    ``rail_voltages`` (``{"VBAT": 7.4}``) replaces the voltage read from a net's
    name; ``rail_voltages.unmatched`` in the result lists names of no net.

    ``parts_compared`` counts the parts on a rail of known voltage: 0 is no pass.
    ``not_assessed`` lists each part whose supply voltage is not known, with the
    nets not compared for it; give ``rail_voltages`` for the ``rail`` it names.
    """
    g = NetGraph.from_describe(describe_project(project_path))
    annotate(g, rail_voltages)
    build_power_tree(g)
    supplied = len(verify_summary.supplied_parts(g))
    return {**check_voltage_mismatch(g, pin_limits_dir=pin_limits_dir),
            "parts_compared": supplied if supplied > 1 else 0,
            **rail_voltage_report(g.nets, rail_voltages)}


@mcp.tool()
def check_pin_voltage_tolerance_tool(
    project_path: str,
    overrides: dict | None = None,
    pin_limits_dir: str | None = None,
    rail_voltages: dict | None = None,
) -> dict:
    """Flag pins whose net's voltage is above their v_max or below their v_min.

    0 violations is no pass for a pin that was not compared. Read ``compared``,
    ``not_compared`` (by reason) and ``self_referential``: supply pins with no
    rating, whose only limit is their own rail + 10 %. Each is in
    ``not_assessed``; an override or a table gives it a rating.

    Over-voltage findings on bidirectional buses (I²C/SPI/SWD) or with a gap
    ≤ 0.3V are reported as warnings; larger gaps on directional pins are errors.
    Under-voltage on power_in pins are always warnings.

    ``overrides`` is an optional ``{"U1,1": {"v_max": 4.5, "kind": "power_in"}}``
    dict (keys are "ref,pin" or "ref.pin") that takes precedence over all inference;
    ``overrides.unmatched`` lists those of no pin.

    ``rail_voltages`` (``{"VBAT": 7.4, "+VSYS": 8.4}``) replaces the voltage read
    from a net's name; ``rail_voltages.unmatched`` lists names of no net.

    ``pin_limits_dir`` is an optional directory of ``kicad_mcp.pin_limits/1``
    datasheet tables (one per MPN, SR-3177); a part found there gets its
    abs-max limits instead of the structural rail+10% guess.

    Ground and power-output pins are not checked: ``skipped_by_class`` names each.
    ``undecided_outputs`` are outputs by name only: if one is really an input,
    give it ``{"kind": "io", "v_max": <rating>}`` in ``overrides``.

    Also returns ``{violation_count, warning_count, violations, warnings,
    skipped_by_class_count, skipped_by_class, overlay_size}``
    (plus ``datasheet_pins``, ``datasheet_problems`` and ``datasheet_warnings`` with
    ``pin_limits_dir``; the last names each table that matched no part, or only a
    part whose suffix is unknown, for which it can add a finding but not clear one).
    """
    parsed_overrides = parse_overrides(overrides)
    g = NetGraph.from_describe(describe_project(project_path))
    annotate(g, rail_voltages)
    build_power_tree(g)
    overlay = build_pin_voltage_overlay(g, overrides=parsed_overrides,
                                        pin_limits_dir=pin_limits_dir, report=(tables := {}))
    result = check_pin_voltage_tolerance(g, overlay)
    result["overlay_size"] = len(overlay)
    result.update(rail_voltage_report(g.nets, rail_voltages))
    result.update(override_report(g, parsed_overrides))
    if pin_limits_dir:
        result["datasheet_pins"] = sum(e.get("source") == "datasheet" for e in overlay.values())
        result["datasheet_problems"] = tables["problems"]
        result["datasheet_warnings"] = tables["notes"]
    return result


@mcp.tool()
def enhanced_erc_report(
    project_path: str,
    i2c_bus_speed_hz: float | dict | None = None,
    i2c_bus_capacitance_pf: float | dict | None = None,
    rail_voltages: dict | None = None,
    crystals: dict | None = None,
    i2c_addresses: dict | None = None,
) -> dict:
    """Run all Phase 13a analyses and return a bundled report.

    Includes power tree, enable tree, cycle check, mermaid diagrams, and
    ``i2c_pullups``: is each SDA / SCL line's pull-up small enough for the
    bus's rise time and large enough for a device to pull the line low?

    ``i2c_bus_speed_hz`` and ``i2c_bus_capacitance_pf`` (traces, pins and
    cables) are one number for every bus or ``{net: number}``. Neither is on a
    schematic: without them ``i2c_pullups.not_assessed`` says which is missing,
    and ``lines[].rise_time.by_mode`` gives the largest capacitance the fitted
    resistor supports. ``not_assessed`` is not a pass. ``rail_voltages``
    (``{"+VIO": 1.8}``) is for a pull-up rail whose name does not say it.

    ``support_pins``: bootstrap, compensation and soft-start pins, which ERC
    does not judge because they are passive, and pins of unknown purpose.

    ``usb_c_cc``: the resistor on each CC pin of a USB-C connector.
    ``crystal_load``: a crystal's load capacitors, against its datasheet CL in
    ``crystals`` (``{"Y1": {"load_pf": 10, "stray_pf": 4}}``, stray optional).
    ``i2c_addresses``: two parts at one address on a bus; ``i2c_addresses``
    (``{"U3": 0x76}``, 7-bit) is for a part the built-in table does not know.

    ``enable_tree.control_pins`` and ``cycles.dependencies`` count what those two
    looked at: 0 is no pass.

    Each regulator against its load is in ``analyze_power_tree``.
    """
    from silkrein.analysis.analysis.crystal_load import check_crystal_load
    from silkrein.analysis.analysis.i2c_pullups import check_i2c_pullups
    from silkrein.analysis.analysis.usb_c_cc import check_usb_c_cc
    from silkrein.authoring.authoring.i2c_addresses import check_i2c_addresses
    g = NetGraph.from_describe(describe_project(project_path))
    annotate(g, rail_voltages)
    pt = build_power_tree(g)
    et = build_enable_tree(g, causality=pt["causality"])
    cycles = check_power_cycles(g, pt["causality"])
    return {
        "power_tree": {
            "rails": pt["rails"], "regulators": pt["regulators"],
            "sources": pt["sources"], "mermaid": render_power_tree(pt),
        },
        "enable_tree": {
            "active_edges": et["active_edges"], "hw_enabled": et["hw_enabled"],
            "rail_tied": et["rail_tied"], "contention": et["contention"],
            "floating": et["floating"], **{k: et[k] for k in BUCKETS},
            "control_pins": verify_summary.control_pins(g, et),
            "mermaid": render_enable_tree(et),
        },
        "cycles": {**cycles, "dependencies": verify_summary.dependencies(pt["causality"])},
        "support_pins": check_support_pins(g),
        **rail_voltage_report(g.nets, rail_voltages),
        "i2c_pullups": check_i2c_pullups(
            g, i2c_bus_speed_hz=i2c_bus_speed_hz,
            i2c_bus_capacitance_pf=i2c_bus_capacitance_pf, rail_voltages=rail_voltages),
        "usb_c_cc": check_usb_c_cc(g, rail_voltages=rail_voltages),
        "crystal_load": check_crystal_load(g, crystals=crystals),
        "i2c_addresses": check_i2c_addresses(g, i2c_addresses=i2c_addresses),
    }


@mcp.tool()
def analyze_thermal_tool(
    pcb_path: str,
    dissipation: dict,
    ambient_c: float = 25.0,
    h_conv: float | None = None,
    emissivity: float = 0.90,
    top_face_blocked_frac: float = 0.25,
    outer_cu_um: float | None = None,
    inner_cu_um: float | None = None,
    board_area_mm2: float | None = None,
    vias_filled: bool = False,
    max_junction_c: float | None = None,
) -> dict:
    """SR-592 — steady-state thermal analysis of a board.

    ``dissipation`` maps a part reference to either its power in watts
    (``{"U1": 1.2}``) or a dict
    ``{"power_w", "theta_jc_k_w", "pad", "datasheet_pdf", "package", "part"}``.
    ``theta_jc_k_w`` is the part's junction-to-case resistance from its
    datasheet — **without it the reported temperature is the thermal-pad
    temperature, not the junction temperature**, and the result says so.

    Or pass ``datasheet_pdf`` (SR-617): the figure is read from the PDF's
    thermal table, preferring ``theta_jc_bottom`` (the exposed pad). Name
    ``package`` ("SOIC" or "DBV"), and ``part`` (the order code) if the PDF
    covers several devices: packages that differ give no figure otherwise. An
    explicit ``theta_jc_k_w`` always wins. ``theta_jc_source`` says which value
    was used and how confidently. A datasheet with only ``theta_ja`` (it
    contains its own JEDEC board) gives no figure: the part is reported as a
    pad temperature with a warning.

    Each part is solved over the board's real layer stack with the copper on
    ITS OWN nets, where it lies (pads, tracks, filled pours: ``own_copper``),
    and the vias under its pad. Other parts' power is a board-wide bulk rise.
    Copper weights: the board stackup unless ``outer_cu_um`` / ``inner_cu_um``.

    A part with about no such copper within 10 mm has ``status:
    "not_assessed"``, no temperature and a ``reason``: pour copper first.

    Returns per-part ``theta_ja_k_w`` / ``t_junction_c`` / ``n_thermal_vias``
    hottest-first, ``stack``, ``convection`` and ``warnings``; with
    ``max_junction_c`` also ``margin_k`` / ``within_budget`` and
    ``all_within_budget`` (null when a part was not assessed, or only its pad
    temperature is known and that is under the limit: ``not_checked``).

    Model is **ranking-grade** (±25 % band; validated against an analytic
    flux-tube solution and driftpin's ``thermal_composite_wall``). Compare
    options with it; do not quote its absolute theta-JA.
    """
    from silkrein.analysis.analysis.thermal import analyze_thermal
    from silkrein.parts.datasheets.thermal_table import extract_thermal_data
    return analyze_thermal(
        pcb_path, dissipation, ambient_c=ambient_c, h_conv=h_conv,
        emissivity=emissivity, top_face_blocked_frac=top_face_blocked_frac,
        outer_cu_um=outer_cu_um, inner_cu_um=inner_cu_um,
        board_area_mm2=board_area_mm2, vias_filled=vias_filled,
        max_junction_c=max_junction_c, thermal_extractor=extract_thermal_data,
    )


@mcp.tool()
def extract_chip_thermal_data_tool(
    pdf_path: str,
    part: str | None = None,
    package_hint: str | None = None,
    jedec_cross_check_pad_mm: list | None = None,
) -> dict:
    """Issue SR-617 — harvest a chip's thermal resistances from its datasheet PDF.

    Text parsing of the thermal table (`pdftotext -layout`), not a model call.
    Reads TI (one value column per package), ADI/Maxim (prose rows) and ST
    (one symbol column spanning many package rows) layouts.

    ``entries``: every value with ``kind``, ``device``, ``package``,
    ``package_code``, ``pins``, ``jedec_board``. ``not_given``: what the table
    marks "N/A", "TBD" or a dash. ``composable``: the one number that may go
    in series with the board model, and why.

    Name ``package_hint`` ("SOT-23", code "DBV", or "SOIC-8" when one comes in
    several pin counts) and ``part`` (when one datasheet covers several).
    ``composable`` never answers with another package's number: an unlisted
    package, or several that match and differ, give ``value_k_w: None`` and a
    ``reason`` naming the choices.

    **What composes matters more than the numbers.** ``theta_jc_bottom`` is the
    exposed-pad path and is preferred; ``theta_jc_top`` is the heatsink path;
    ``theta_jb`` is a flagged fallback; ``psi_jt``/``psi_jb`` are
    characterization parameters, never resistances. **``theta_ja`` is never
    composable** — it was measured on a JEDEC board and already contains that
    board's spreading and convection, so adding it to our board model
    double-counts the board. A datasheet with only ``theta_ja`` (common on ST
    parts) correctly yields ``composable.value_k_w = None``.

    ``jedec_cross_check_pad_mm`` (``[w, h]`` of the exposed pad) adds
    ``jedec_cross_check``: the JEDEC board modelled with the published theta-JC
    against the published theta-JA. A sanity check, not a calibration: pad size
    and via count are assumed.

    ``analyze_thermal_tool`` does this itself for a dissipation entry with
    ``datasheet_pdf``.
    """
    from silkrein.analysis.analysis.thermal_jedec import jedec_cross_check
    from silkrein.parts.datasheets.thermal_table import extract_thermal_data
    data = extract_thermal_data(pdf_path, part=part, package_hint=package_hint)
    out = data.to_dict()
    if jedec_cross_check_pad_mm:
        if len(jedec_cross_check_pad_mm) != 2:
            raise ValueError("jedec_cross_check_pad_mm must be [width_mm, height_mm]")
        out["jedec_cross_check"] = jedec_cross_check(
            data,
            (float(jedec_cross_check_pad_mm[0]), float(jedec_cross_check_pad_mm[1])),
            package=package_hint,
        )
    return out


@mcp.tool()
def rank_thermal_via_arrays_tool(
    pad_size_mm: list,
    power_w: float,
    via_counts: list | None = None,
    board_area_mm2: float = 2500.0,
    board_thickness_mm: float = 1.6,
    drill_mm: float = 0.3,
    filled: bool = False,
    copper_layers: int = 2,
    plane_coverage: float = 0.85,
    ambient_c: float = 25.0,
    theta_jc_k_w: float = 0.0,
    h_conv: float | None = None,
) -> dict:
    """Issue SR-592 — rank thermal via arrays under an exposed pad.

    Answers the layout question directly: *how many vias is this pad worth?*
    Sweeps ``via_counts`` (default ``[0, 4, 9, 16, 25, 36, 49]``) and returns
    theta-JA and junction temperature for each, the gain versus no vias, and the
    **marginal gain per added via** — which is what shows where the array stops
    paying for itself. ``knee_n_vias`` is the last count still buying >=5 % of
    the total available gain.

    Board-independent by design (no ``.kicad_pcb`` needed), so it can be used at
    layout-decision time, before the vias exist. For a board that already exists,
    use ``analyze_thermal_tool`` instead — it reads the real stack and the real
    vias.

    ``pad_size_mm`` is ``[w, h]`` of the exposed pad. Without ``theta_jc_k_w``
    (the part's junction-to-case resistance) ``t_junction_c`` is the pad
    temperature, not the junction, and ``note`` says so. Ranking-grade (±25 %);
    the ordering is the trustworthy part, not the absolute values.
    """
    from silkrein.analysis.analysis.thermal import rank_via_arrays
    if via_counts is None:
        via_counts = [0, 4, 9, 16, 25, 36, 49]
    if len(pad_size_mm) != 2:
        raise ValueError("pad_size_mm must be [width_mm, height_mm]")
    return rank_via_arrays(
        pad_size_mm=(float(pad_size_mm[0]), float(pad_size_mm[1])),
        power_w=power_w, via_counts=[int(n) for n in via_counts],
        board_area_mm2=board_area_mm2, board_thickness_mm=board_thickness_mm,
        drill_mm=drill_mm, filled=filled, copper_layers=copper_layers,
        plane_coverage=plane_coverage, ambient_c=ambient_c,
        theta_jc_k_w=theta_jc_k_w, h_conv=h_conv,
    )


@mcp.tool()
def check_isolation_topology_tool(spec: dict) -> dict:
    """SR-749 — verify a circuit spec's isolation-domain topology BEFORE geometry.

    For a spec that declares isolation domains (SR-748: per-part/per-net
    ``isolation_domain`` tags, an ``isolation.pairs`` insulation table, and
    ``isolation_rating`` on barrier parts), checks that no galvanic path
    connects two domains except through a declared barrier part, and that
    each crossing barrier's rated insulation (MOOP/MOPP + working voltage,
    r.m.s. and peak on one basis) and its stated ``creepage_mm`` /
    ``clearance_mm`` cover what the pair needs. A distance the rating does not
    state is a warning.

    This is the fatal-error tier of the safety-spacing family (SR-747): an
    accidental domain bridge cannot be fixed by any amount of creepage or
    clearance. Run it at schematic stage, before placement or routing.

    Returns ``{checked, ok, domains, net_domains, unassigned_nets,
    barrier_parts, crossings, violations, counts}`` — full lists, not just
    counts. ``ok`` is False when any error-severity violation exists
    (domain bridge, net domain conflict, under-rated barrier, unmapped
    barrier pad). A spec with no isolation declarations returns
    ``checked=False, ok=True``.
    """
    from silkrein.layout.authoring.isolation_rules import check_isolation
    from silkrein.layout.authoring.pcb_writer import parse_spec

    circuit = parse_spec(spec, strict=False)
    return check_isolation(circuit)


@mcp.tool()
def derive_isolation_rules_tool(spec: dict,
                                standard: str = "iec60601-1") -> dict:
    """SR-750 — required creepage/clearance per isolation domain pair, as DRC rules.

    Reads the spec's SR-748 domain-pair table (working voltage, MOOP/MOPP level,
    pollution degree, material group, altitude) through ``standard``'s spacing
    tables, realizes each domain as an ``ISO_<DOMAIN>`` net class, and returns
    the netclass-conditioned ``clearance`` + ``creepage`` rules ready for the
    project ``.kicad_dru``. ``build_project`` emits these automatically for any
    domain-declaring spec; this tool is the standalone preview — "what will the
    board be held to, and where did the number come from".

    KiCad ≥ 9 computes creepage natively, slots and cut-outs included, so
    ``kicad-cli pcb drc`` is the enforcement, not us. Bare-board assumption: no
    conformal-coating credit is taken.

    Every derived distance carries its provenance. An input the standard has no
    sourced row for — a working voltage above the highest band, pollution
    degree 3 against a degree-2 table, an altitude above the correction base —
    is returned as ``{"ok": false, "error": …}`` rather than extrapolated: an
    approximated safety distance is worse than none, because it looks checked.

    Returns ``{ok, standard, rules, netclasses, net_netclass, net_domains,
    skipped, warnings, counts, dru}`` where ``dru`` is the rendered
    ``.kicad_dru`` text, or ``{ok: false, error}`` on an unsourced input.
    """
    from silkrein.layout.authoring.isolation_rules import (
        SpacingTableError,
        derive_isolation_rules,
        render_isolation_dru,
    )
    from silkrein.layout.authoring.pcb_writer import parse_spec

    circuit = parse_spec(spec, strict=False)
    try:
        ruleset = derive_isolation_rules(circuit, standard=standard)
    except SpacingTableError as exc:
        return {"ok": False, "standard": standard, "error": str(exc)}
    out = {"ok": True, **ruleset.as_dict()}
    out["dru"] = render_isolation_dru(ruleset)
    return out


@mcp.tool()
@records.keeps_constraints
def plan_isolation_layout(spec: dict, standard: str = "iec60601-1",
                          axis: str = "x",
                          board_size_mm: list | None = None,
                          constraints_out: str | None = None) -> dict:
    """Turn isolation spacing into a FLOORPLAN, or refuse with a slot proposal.

    SR-750 derives the creepage/clearance per domain pair and writes
    ``.kicad_dru`` rules a post-route DRC enforces. This is the feed-forward
    half: one region per domain, separated by **barrier corridors** as wide as
    the derived creepage, with barrier parts (optocouplers, transformers)
    pinned across the corridor of the pair they bridge.

    ⚠ Provenance: the IEC 60601-1 distances are reproduced from vendor
    application notes, **not hand-read from the paywalled standard**.
    Engineering aids, not certified dimensions.

    * **Two domains** — a 1-D split along ``axis``; ``plan.corridor``.
    * **Three or more** (mains / SELV / patient) — a region TREE:
      ``plan.corridors`` has one entry per boundary, each at ITS pair's
      creepage; ``plan.tree`` is the chosen rooting; ``plan.barrier_poses``
      pins each barrier (position + rotation, its pads facing their own
      domain). A pair no barrier bridges is kept non-adjacent when the outline
      allows. A 3-cycle of barriers is a T-junction
      (``plan.tree["junctions"]``). Refuses by name: a chordless ring of four
      or more, a barrier touching three domains.

    ``board_size_mm`` (``[w, h]``) overrides the spec's outline, which is
    REQUIRED: an inferred one grows to fit anything.

    ``constraints_out``: write the plan as a ``.constraints.json`` sidecar.
    Name it ``<board stem>.constraints.json`` beside the ``out_path`` you give
    ``place_board`` and the placer honours it. Then gate the placed
    board with DRC: the ``iso_*`` rules are per pair.

    When the outline cannot hold the regions plus corridors — or a barrier
    package is narrower than the creepage it must span — returns ``{ok: false,
    error, proposals, detail}`` with **creepage-slot proposals** (a routed slot
    ≥ 1 mm interrupts the surface path; KiCad credits the detour). Reported,
    never applied: apply deliberately with
    ``authoring.isolation_layout.emit_creepage_slots``.

    Returns ``{ok, plan, constraints[, constraints_path]}``.
    """
    from silkrein.authoring.authoring.isolation_layout import (
        IsolationFloorplanError,
        plan_isolation_regions,
    )
    from silkrein.layout.authoring.isolation_rules import (
        SpacingTableError,
        derive_isolation_rules,
    )
    from silkrein.layout.authoring.pcb_writer import parse_spec

    circuit = parse_spec(spec, strict=False)
    rect = None
    if board_size_mm and len(board_size_mm) == 2:
        rect = (0.0, 0.0, float(board_size_mm[0]), float(board_size_mm[1]))
    try:
        ruleset = derive_isolation_rules(circuit, standard=standard)
        plan = plan_isolation_regions(circuit, ruleset, axis=axis,
                                      board_rect=rect)
    except IsolationFloorplanError as exc:
        return {"ok": False, "standard": standard, **exc.as_dict()}
    except SpacingTableError as exc:
        return {"ok": False, "standard": standard, "error": str(exc),
                "proposals": []}
    fixed = plan.to_constraints().fixed
    out = {
        "ok": True, "standard": standard, "plan": plan.as_dict(),
        "constraints": {
            ref: {"region": list(c.region) if c.region else None,
                  "x_mm": c.x_mm, "y_mm": c.y_mm, "reason": c.reason,
                  # SR-2596: a region-tree barrier is a hard, oriented pose.
                  **({"rotation_deg": c.rotation_deg, "lock": c.lock}
                     if c.rotation_deg is not None else {})}
            for ref, c in sorted(fixed.items())},
    }
    if constraints_out:
        from silkrein.authoring.authoring.isolation_partition import write_constraints_sidecar
        out["constraints_path"] = write_constraints_sidecar(
            fixed, constraints_out)
    return out


@mcp.tool()
def check_derating_tool(
    spec: dict,
    profile: str = "commercial-80",
) -> dict:
    """Component derating / worst-case margin pass over a circuit spec.

    ``check_pin_voltage_tolerance_tool`` asks "is this *interconnect* level
    legal?". This asks the other question a design review starts from: **is each
    component operated inside its own ratings, with margin?** It is the classic
    silently-wrong-until-temperature class, and the input an IEC 60601
    single-fault analysis needs.

    Four checks, over the parsed spec plus each part's declared ``ratings``:

    * ``voltage`` — the potential across the part vs its rated working voltage
      at the profile's factor. A 6.3 V part on a 5 V rail passes plain (79 %)
      and fails an 80 % profile — the *margin*, not the bit, is the finding.
    * ``cap_dc_bias`` — a class-II ceramic (X5R/X7R/…) loses capacitance under
      DC bias; a 10 µF 0603 X5R near its rating can measure ~3 µF, and filter
      or decoupling math that ignores it is silently wrong. Class-I (C0G/NP0)
      is reported stable, never flagged.
    * ``resistor_power`` — V²/R vs rated power at the profile's factor.
    * ``divider_tolerance`` — worst-case output error of a feedback divider
      from both resistors' tolerances.

    Declare ratings per part in the spec::

        {"ref": "C1", "value": "10uF", "footprint": "0603",
         "ratings": {"voltage_v": 6.3, "dielectric": "X5R"}}
        {"ref": "R1", "value": "10k", "footprint": "0402",
         "ratings": {"power_w": 0.0625, "tolerance_pct": 1.0}}

    ``profile`` is ``"none"`` (ratings at face value), ``"commercial-80"``
    (default: 80 % voltage, 50 % power) or ``"automotive-60"``.

    **A part with no usable rating is never silently passed** — it lands in
    ``unassessed`` with the reason, and the summary reports ``assessed`` and
    ``unassessed_count`` side by side. Read both: a clean report that got clean
    by having no data is the failure mode this check exists to prevent.

    Returns ``{profile, error_count, warning_count, assessed, unassessed_count,
    findings, unassessed}`` — findings worst-margin-first, each with ``ref``,
    ``check``, ``stress``, ``rating``, ``derated_limit``, ``margin``,
    ``severity``, ``detail``.
    """
    from silkrein.analysis.analysis.derating import PROFILES, check_derating
    from silkrein.layout.authoring.pcb_writer import parse_spec as _parse
    if profile not in PROFILES:
        return {"ok": False,
                "error": f"unknown profile {profile!r}",
                "profiles": sorted(PROFILES)}
    return check_derating(_parse(spec, strict=True), profile=profile).to_dict()
