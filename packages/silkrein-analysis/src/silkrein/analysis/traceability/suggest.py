"""Requirement kind -> the checks that can verify it, and the mapping from the
``synthesize_design`` intake to trace requirements (SR-2591).

**Suggestions only.** The table below is shown next to a requirement that has
no verification, to say which tool could produce some. Nothing here marks a
requirement verified, and nothing here runs a tool.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

# kind -> (tool, what its result shows). Order is the order suggested.
# A tool the reporting server does not register (a narrower tool profile) is
# dropped by the caller.
KIND_CHECKS: dict[str, tuple[tuple[str, str], ...]] = {
    "erc": (
        ("verify", "ERC errors, with net-merging warnings promoted (erc_completeness)"),
        ("enhanced_erc_report", "power / enable / boot / voltage findings"),
    ),
    "drc": (("verify", "DRC violations and unconnected items"),),
    "impedance": (
        ("analyze_impedance_tool", "every width of a net against a target and tolerance"),
    ),
    "length_match": (("analyze_length_match_tool", "skew within a matched group"),),
    "return_path": (
        ("analyze_reference_plane_continuity_tool", "reference-plane gaps under a net"),
        ("analyze_reference_plane_crossings_tool",
         "plane-split crossings: tracks, pours and gaps (verdict: no_crossings)"),
    ),
    "signal_integrity": (
        ("analyze_reflection_tool", "reflection / termination"),
        ("openems_measure_crosstalk", "coupled-line crosstalk"),
    ),
    "isolation": (
        ("safety_spacing_report", "creepage and clearance between voltage domains"),
        ("check_isolation_topology_tool", "what bridges the barrier"),
    ),
    "tolerance": (
        ("spice_worst_case", "worst-case corners of component tolerances"),
        ("spice_monte_carlo", "yield across the tolerance distribution"),
        ("spice_sweep_parameter", "response across a swept component value"),
    ),
    "frequency_response": (
        ("synthesize_design", ("mask_check: the built schematic's simulated response "
                               "against the Bode mask, per band")),
        ("spice_simulate", "AC sweep of the schematic"),
    ),
    "esd": (
        ("check_connector_protection", "every external connector pin protected or waived"),
    ),
    "thermal": (("analyze_thermal_tool", "junction temperature per part"),),
    "ampacity": (
        ("check_ampacity_tool", "track width against current"),
        ("check_via_ampacity_tool", "via count against current"),
    ),
    "derating": (("check_derating_tool", "voltage / power stress ratios"),),
    "power_integrity": (
        ("analyze_pdn_tool", "DC drop per rail"),
        ("analyze_ac_pdn_tool", "PDN impedance against target"),
    ),
    "power_budget": (
        ("analyze_power_tree", "rail loads against regulator limits"),
        ("analyze_all_power_rails_tool", "every rail, one report"),
    ),
    "boot_sequence": (
        ("verify_boot_sequence_tool", "derived power-up order against the required one"),
    ),
    "voltage_levels": (
        ("check_voltage_mismatch_tool", "logic-level mismatches"),
        ("check_pin_voltage_tolerance_tool", "pins driven above their rating"),
    ),
    "floating_pins": (("check_floating_pins", "control pins left undriven"),),
    "pinmux": (
        ("check_pinmux", "required function against what each MCU pin can carry"),
    ),
    "antenna": (
        ("openems_antenna_gate", "matched return loss and efficiency in band"),
    ),
    "manufacturability": (
        ("validate_against_fab", "the board against a fab's process floors"),
        ("export_fab_package", "the fab bundle with its DRC record and per-file SHA-256"),
    ),
    "fab_output": (
        ("export_fab_package", "gerbers, drill, BOM, placement and a hashed manifest"),
        ("diff_gerbers_vs_pcb", "exported gerbers against the board"),
    ),
    "testability": (("dft_coverage", "nets reachable by a test point"),),
    "mechanical": (
        ("check_enclosure_fit", "board and part heights inside the enclosure"),
        ("check_mount_agreement", "mounting holes against the enclosure"),
    ),
    "cost": (("estimate_pcba_cost", "assembled-board cost against a budget"),),
    "sourcing": (("resolve_supply", "every part orderable, with stock"),),
}

# Used only when a requirement declares no ``kind``. Whole words in the text.
_KEYWORDS: tuple[tuple[str, str], ...] = (
    (r"impedance|\d\s*(ω|ohm)", "impedance"),      # text is lower-cased: Ω -> ω
    (r"creepage|clearance|isolat|reinforced|galvanic", "isolation"),
    (r"\besd\b|\btvs\b|surge|iec ?61000", "esd"),
    (r"tolerance|worst[- ]case|monte ?carlo", "tolerance"),
    (r"\berc\b|electrical rules?", "erc"),
    (r"\bdrc\b|design rules?|unconnected|unrouted", "drc"),
    (r"junction|temperature rise|thermal", "thermal"),
    (r"ampacity|current[- ]carrying|track width", "ampacity"),
    (r"derat", "derating"),
    (r"length[- ]match|skew", "length_match"),
    (r"cutoff|passband|stopband|bandwidth|frequency response|attenuat", "frequency_response"),
    (r"power[- ]up|sequenc|boot order", "boot_sequence"),
    (r"voltage drop|\bpdn\b|ripple", "power_integrity"),
    (r"test ?points?|testab|\bict\b", "testability"),
    (r"gerber|fabricat|manufactur|assembly", "fab_output"),
    (r"enclosure|height|mounting", "mechanical"),
    (r"antenna|return loss|\bvswr\b", "antenna"),
    (r"\bcost\b|\bbom price\b", "cost"),
)


def infer_kind(text: str) -> str | None:
    low = text.lower()
    for pattern, kind in _KEYWORDS:
        if re.search(pattern, low):
            return kind
    return None


def suggest_checks(requirement: dict,
                   registered: Iterable[str] | None = None) -> dict | None:
    """``{kind, basis, tools: [{tool, shows}]}`` for one requirement, or
    ``None`` when the table has nothing for it. ``basis`` is ``declared`` (the
    requirement's own ``kind``) or ``keyword`` (guessed from its text — weaker,
    and said so). ``registered`` limits the answer to tools that exist."""
    kind, basis = requirement.get("kind"), "declared"
    if kind not in KIND_CHECKS:
        kind, basis = infer_kind(requirement.get("text", "")), "keyword"
    if kind is None:
        return None
    known = None if registered is None else set(registered)
    tools = [{"tool": t, "shows": why} for t, why in KIND_CHECKS[kind]
             if known is None or t in known]
    if not tools:
        return None
    return {"kind": kind, "basis": basis, "tools": tools}


# --- synthesize_design / decide_architecture intake -> requirements ---------

def _eng(value: float, unit: str) -> str:
    for scale, prefix in ((1e9, "G"), (1e6, "M"), (1e3, "k")):
        if abs(value) >= scale:
            return f"{value / scale:g} {prefix}{unit}"
    return f"{value:g} {unit}"


def _mask_text(mask: dict) -> str:
    kind = mask["kind"]
    if kind in ("lowpass", "highpass"):
        text = (f"The signal path shall be a {kind} with its cutoff at "
                f"{_eng(mask['cutoff_hz'], 'Hz')}")
        if mask.get("stopband_hz") is not None:
            text += (f" and at least {mask['stopband_atten_db']:g} dB of attenuation at "
                     f"{_eng(mask['stopband_hz'], 'Hz')}")
    else:
        text = (f"The signal path shall be a {kind} centred on {_eng(mask['center_hz'], 'Hz')} "
                f"with a bandwidth of {_eng(mask['bandwidth_hz'], 'Hz')}")
    if mask.get("ripple_db") is not None:
        text += f", with no more than {mask['ripple_db']:g} dB of passband ripple"
    if mask.get("order") is not None:
        text += f" (order {int(mask['order'])})"
    return text + "."


def requirements_from_design_intake(requirements: dict, prefix: str = "REQ", *,
                                    validate) -> dict:
    """Map the ``requirements`` dict ``synthesize_design`` / ``decide_architecture``
    accept onto trace requirements.

    That intake is ONE parametric object (a Bode mask plus gain, SNR,
    impedances, signal levels and constraints) — it has no ids, no text and no
    verification method, so it cannot be the trace format. Each key that states
    something checkable becomes one requirement whose id is derived from the
    key (so the mapping is stable across runs), whose ``source`` names the key,
    and whose ``parameters`` carry the original value. ``cost_sensitivity`` is
    a preference, not a requirement, and is returned under ``skipped``.

    The intake is validated first by ``validate`` — pass
    ``kicad_mcp.authoring.design_architect.validate_requirements``, so the
    errors are ``decide_architecture``'s own. It is passed in because the
    intake's validator is authoring code, which this analysis package may not
    import (SR-3092). Returns ``{requirements, skipped}``.
    """
    reqs = validate(requirements)
    src = "synthesize_design.requirements"
    out: list[dict] = []

    def add(suffix: str, text: str, key: str, params, kind: str | None,
            method: str = "analysis") -> None:
        row = {"id": f"{prefix}-{suffix}", "text": text, "source": f"{src}.{key}",
               "verification_method": method,
               "parameters": params if isinstance(params, dict) else {key.split(".")[-1]: params}}
        if kind:
            row["kind"] = kind
        out.append(row)

    given = requirements
    mask = reqs["bode_mask"]
    add("FILTER-MASK", _mask_text(mask), "bode_mask", dict(mask), "frequency_response")
    if "gain_db" in given:
        add("GAIN", f"The in-band gain shall be {reqs['gain_db']:g} dB.", "gain_db",
            reqs["gain_db"], "frequency_response")
    if reqs.get("snr_db") is not None:
        add("SNR", f"The signal-to-noise ratio shall be at least {reqs['snr_db']:g} dB.",
            "snr_db", reqs["snr_db"], None)
    if reqs.get("dynamic_range_db") is not None:
        add("DYNAMIC-RANGE", "The dynamic range shall be at least "
            f"{reqs['dynamic_range_db']:g} dB.", "dynamic_range_db",
            reqs["dynamic_range_db"], None)
    for key, suffix, what in (("source_impedance_ohm", "SOURCE-Z", "driven from a source of"),
                              ("load_impedance_ohm", "LOAD-Z", "terminated in a load of")):
        if reqs.get(key) is not None:
            add(suffix, f"The signal path shall meet its response when {what} "
                f"{_eng(reqs[key], 'Ω')}.", key, reqs[key], "frequency_response")
    signal = {k: v for k, v in (reqs.get("signal") or {}).items() if v is not None}
    if signal:
        parts = [f"{label} {_eng(signal[k], unit)}" for k, label, unit in
                 (("v_peak", "a peak of", "V"), ("power_w", "a power of", "W"),
                  ("f_max_hz", "content up to", "Hz")) if k in signal]
        add("SIGNAL", "The signal path shall pass a signal with " + ", ".join(parts)
            + " without clipping.", "signal", signal, None)
    cons = reqs.get("constraints") or {}
    skipped: list[dict] = []
    if cons.get("supplies_v"):
        rails = ", ".join(f"{v:g} V" for v in cons["supplies_v"])
        add("SUPPLIES", f"The design shall run from the available rails only: {rails}.",
            "constraints.supplies_v", {"supplies_v": list(cons["supplies_v"])},
            "voltage_levels", "inspection")
    if cons.get("power_budget_w") is not None:
        add("POWER-BUDGET", "The electronics shall draw no more than "
            f"{_eng(cons['power_budget_w'], 'W')}.", "constraints.power_budget_w",
            cons["power_budget_w"], "power_budget")
    if cons.get("size_budget_mm2") is not None:
        add("SIZE-BUDGET", "The circuit shall occupy no more than "
            f"{cons['size_budget_mm2']:g} mm² of board.", "constraints.size_budget_mm2",
            cons["size_budget_mm2"], "mechanical", "inspection")
    for flag in ("tunable", "reconfigurable"):
        if cons.get(flag):
            add(flag.upper(), f"The response shall be {flag} after assembly.",
                f"constraints.{flag}", True, None, "demonstration")
    if "cost_sensitivity" in (given.get("constraints") or {}):
        skipped.append({"key": "constraints.cost_sensitivity",
                        "value": cons.get("cost_sensitivity"),
                        "why": "a preference that steers the architecture choice; it "
                               "states nothing a check can pass or fail"})
    return {"requirements": out, "skipped": skipped}
