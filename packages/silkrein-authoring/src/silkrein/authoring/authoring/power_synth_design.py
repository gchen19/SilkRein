"""Top-level ``synthesize_power_tree`` and the round-trip oracle ``verify_power_design``.

Split out of :mod:`power_synthesis` (SR-1667); re-exported there.
"""
from __future__ import annotations

import math
from typing import Optional

from silkrein.analysis.analysis.annotate import legacy_emit_annotate
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.analysis.analysis.pin_voltage import (
    build_pin_voltage_overlay,
    check_pin_voltage_tolerance,
)
from silkrein.analysis.analysis.power_tree import _REGULATOR_RE, build_power_tree
from silkrein.authoring.authoring.power_synth_bias import (
    _bias_network,
)
from silkrein.authoring.authoring.power_synth_describe import (
    _design_to_describe,
)
from silkrein.authoring.authoring.power_synth_policy import (
    DEFAULT_EFFICIENCY_FLOOR,
    DEFAULT_HEADROOM_FRACTION,
    EFFICIENCY_CURRENT_THRESHOLD_A,
    LDO_DROPOUT_V,
    LDO_GROUND_CURRENT_A,
    PACKAGE_THERMAL_TABLE,
    POST_LDO_INPUT_MARGIN_V,
    SWITCHER_EFFICIENCY,
    T_AMBIENT_C,
    T_JUNCTION_MAX_C,
    THERMAL_DERATING,
    package_usable_w,
)
from silkrein.authoring.authoring.power_synth_rails import (
    _budget_rail,
    derive_rails,
)
from silkrein.authoring.authoring.power_synth_requirement import stage_requirement
from silkrein.authoring.authoring.power_synth_sequencing import (
    synthesize_rail_sequencing,
    verify_rail_sequencing,
)
from silkrein.authoring.authoring.power_synth_spec import (
    _parse_source,
)
from silkrein.authoring.authoring.power_synth_stages import (
    _select_stages,
    stage_thermal,
    thermal_warning,
)
from silkrein.parts.footprints.triage_board import Board

# ---------------------------------------------------------------------------
# Top-level synthesis
# ---------------------------------------------------------------------------

def synthesize_power_tree(
    parts: list,
    source: dict,
    *,
    headroom: Optional[float] = None,
    efficiency_floor: Optional[float] = None,
    package_ceiling: Optional[str] = None,
    ambient_c: float | None = None,
    board: dict | None = None,
    verify: bool = True,
) -> dict:
    """Derive rails, budget, and regulators from declared supply specs.

    ``parts``: ``[{"ref", "value"?, "supply_spec": {...}}]`` (see
    :func:`parse_supply_spec`). ``source``: the external input —
    ``{"v_nom", "v_min"?, "v_max"?, "name"?, "regulated"?, "i_max_a"?}``.
    ``ambient_c``: the air around the board (default 50 °C). ``board``: the board context
    of ``triage_parts``' spec (:mod:`silkrein.parts.footprints.triage_board`), passed on in
    each stage's requirement so that triage can compute the junction temperature on it.

    Heat and source current are judged at the worst end of the source window:
    a linear stage's loss at ``v_max``, a switcher's input current at ``v_min``.
    ``ok`` is False when no allowed package can take a linear stage's loss, and
    a switcher's loss is only warned about, because it is an estimate that no
    package was checked against (``thermal`` names both, and each stage's
    ``thermal`` has its estimated junction temperature).

    Returns the full design: ``rails`` (with per-rail budget + rationale),
    ``regulators`` (stage chains with real dissipation watts, package pick,
    rationale, and a ``requirement`` that goes into ``triage_parts`` unchanged, with
    ``datasheet_constraints`` and ``not_in_requirement`` beside it, see
    :mod:`.power_synth_requirement`), ``budget`` totals for
    source/thermal sizing, ``requirements`` (flat list), ``warnings``,
    ``policy`` (the knobs that produced the numbers), ``sequencing`` (the
    power-up/power-down rail order from declared constraints — see
    :func:`synthesize_rail_sequencing`; trivial single step when no part
    declares any), and — unless ``verify=False`` — ``verification``: the
    power_tree round-trip oracle + pin-voltage grading result (see
    :func:`verify_power_design`) plus ``sequencing["verification"]``, the
    ``analysis/sequence`` round-trip (see :func:`verify_rail_sequencing`).
    """
    if not isinstance(parts, list) or not parts:
        raise ValueError("parts must be a non-empty list")
    hr = DEFAULT_HEADROOM_FRACTION if headroom is None else float(headroom)
    if not (0.0 <= hr < 5.0):
        raise ValueError(f"headroom {hr} out of range [0, 5)")
    ef = (DEFAULT_EFFICIENCY_FLOOR if efficiency_floor is None
          else float(efficiency_floor))
    if not (0.0 <= ef < 1.0):
        raise ValueError(f"efficiency_floor {ef} out of range [0, 1)")
    if package_ceiling is not None and package_ceiling not in dict(
            PACKAGE_THERMAL_TABLE):
        raise ValueError(
            f"package_ceiling {package_ceiling!r} not in "
            f"{[p for p, _ in PACKAGE_THERMAL_TABLE]}")

    ambient = T_AMBIENT_C if ambient_c is None else float(ambient_c)
    if not (math.isfinite(ambient) and -100.0 < ambient < T_JUNCTION_MAX_C):
        msg = (f"ambient_c {ambient} must be above -100 °C and below the "
               f"{T_JUNCTION_MAX_C:g} °C junction limit")
        raise ValueError(msg)
    Board.from_dict(board)      # refuses a faulty one here, not in a later triage

    src = _parse_source(source)
    warnings: list[str] = []
    consumers: list[dict] = []
    for p in parts:
        ref = str(p.get("ref", ""))
        value = str(p.get("value", "") or "")
        if value and _REGULATOR_RE.search(value):
            warnings.append(
                f"consumer {ref} value {value!r} matches the extractor's "
                "regulator name patterns — power_tree will list it as a "
                "regulator with no output rails (harmless; the round-trip "
                "ignores output-less regulators)")
        consumers.append({"ref": ref, "value": value})

    rails = derive_rails(parts, src)
    used_names = {src["name"], "GND"}
    used_names.update(r["name"] for r in rails)

    regulators: list[dict] = []
    for rail in rails:
        rail["budget"] = _budget_rail(rail, hr)
        # Mid-supply bias rails synthesize as a passive divider descriptor,
        # not a regulator. Branch before the LDO-vs-switcher table.
        if rail["members"] and all(
                m["role"] == "bias" for m in rail["members"]):
            rail["bias_network"] = _bias_network(rail, src)
            rail["topology"] = "bias_divider"
            continue
        stages = _select_stages(
            rail, src, efficiency_floor=ef, package_ceiling=package_ceiling,
            used_names=used_names, ambient_c=ambient)
        rail["topology"] = ("direct" if not stages
                            else "+".join(s["kind"] for s in stages))
        for pos, stage in enumerate(stages):
            stage["for_rail"] = rail["name"]
            stage["thermal"] = stage_thermal(stage, package_ceiling, ambient)
            stage.update(stage_requirement(
                stage, is_final=(pos == len(stages) - 1),
                fam=rail["domain"].replace("negative_", ""), efficiency_floor=ef,
                ambient_c=ambient, package_ceiling=package_ceiling, board=board))
            regulators.append(stage)

    # Deterministic regulator refs, skipping any consumer ref collisions.
    taken = {c["ref"] for c in consumers}
    n = 1
    for reg in regulators:
        while f"VR{n}" in taken:
            n += 1
        reg["ref"] = f"VR{n}"
        n += 1
    warnings += [w for w in map(thermal_warning, regulators) if w]

    intermediates = [
        {"name": r["output_rail"], "v_nom": r["output_v"],
         "v_window": r["output_window"], "from": r["ref"]}
        for r in regulators
        if r["output_rail"] not in {rr["name"] for rr in rails}
    ]

    # --- totals for source / thermal sizing ---
    stage1 = [r for r in regulators if r["input_rail"] == src["name"]]
    direct_i = sum(r["budget"]["i_budget_a"] for r in rails if r["direct"])
    source_current = sum(r["i_in_a"] for r in stage1) + direct_i
    source_current_max = sum(r["i_in_max_a"] for r in stage1) + direct_i
    dissipation = sum(r["dissipation_w"] for r in regulators)
    budget_totals = {
        "headroom_fraction": hr,
        "per_rail": {r["name"]: r["budget"] for r in rails},
        "load_power_w": round(sum(r["budget"]["p_budget_w"] for r in rails), 6),
        "regulator_dissipation_w": round(dissipation, 6),
        "regulator_dissipation_max_w": round(
            sum(r["dissipation_max_w"] for r in regulators), 6),
        "source_current_a": round(source_current, 6),
        "source_current_max_a": round(source_current_max, 6),
        "source_power_w": round(src["v_nom"] * source_current, 6),
        "source_i_max_a": src["i_max_a"],
    }
    if src["i_max_a"] is not None and source_current_max > src["i_max_a"]:
        warnings.append(
            f"source current budget {source_current_max:.3f} A at the "
            f"{src['v_min']:g} V source minimum exceeds the "
            f"declared source capability {src['i_max_a']:.3f} A — upsize "
            "the source or shed load")

    result = {
        "ok": True,
        "source": src,
        "rails": rails,
        "regulators": regulators,
        "intermediate_rails": intermediates,
        "consumers": consumers,
        "requirements": [r["requirement"] for r in regulators],
        "budget": budget_totals,
        "thermal": {
            "ok": all(r["thermal"]["ok"] is not False for r in regulators),
            "ambient_c": ambient,
            "no_package": [r["ref"] for r in regulators
                           if r["thermal"]["ok"] is False],
            "not_checked": [r["ref"] for r in regulators
                            if not r["thermal"]["checked"]],
        },
        "rationale": {
            "rails": {r["name"]: r["rationale"] for r in rails},
            "regulators": {r["ref"]: r["rationale"] for r in regulators},
        },
        "warnings": warnings,
        "policy": {
            "headroom_fraction": hr,
            "efficiency_floor": ef,
            "efficiency_current_threshold_a": EFFICIENCY_CURRENT_THRESHOLD_A,
            "ldo_dropout_v": LDO_DROPOUT_V,
            "ldo_ground_current_a": LDO_GROUND_CURRENT_A,
            "post_ldo_input_margin_v": POST_LDO_INPUT_MARGIN_V,
            "t_junction_max_c": T_JUNCTION_MAX_C,
            "t_ambient_c": ambient,
            "thermal_derating": THERMAL_DERATING,
            "package_ceiling": package_ceiling,
            "packages": [
                {"name": name, "theta_ja_c_per_w": theta,
                 "p_usable_w": round(package_usable_w(theta, ambient), 4)}
                for name, theta in PACKAGE_THERMAL_TABLE],
            "switcher_efficiency": dict(SWITCHER_EFFICIENCY),
        },
    }
    result["sequencing"] = synthesize_rail_sequencing(result, parts)
    result["ok"] = bool(result["sequencing"]["ok"] and result["thermal"]["ok"])
    if verify:
        result["verification"] = verify_power_design(result)
        result["sequencing"]["verification"] = verify_rail_sequencing(result)
        result["ok"] = bool(
            result["ok"]
            and result["verification"]["ok"]
            and result["sequencing"]["verification"]["ok"])
    return result


# ---------------------------------------------------------------------------
# The free oracle: round-trip through analysis/power_tree + pin_voltage
# ---------------------------------------------------------------------------



def verify_power_design(design: dict) -> dict:
    """Round-trip oracle: extraction must reproduce the synthesized tree.

    Builds the synthesized power delivery as the circuit representation
    ``analysis/power_tree.py`` walks, runs :func:`build_power_tree`, and
    compares sources / rails (voltage, producing regulator, consumer count)
    / regulators (input + output rails, kind where the value string is
    classifiable). Then grades every power pin with
    ``analysis/pin_voltage.py`` using the *declared* windows as overrides —
    every consumer pin must be in-tolerance (zero violations, zero
    warnings).

    Negative rails cannot carry their voltage in an extractor-legible name
    (name inference has no sign channel); those nets get their
    ``voltage_nominal_v`` enriched from the design before extraction and are
    reported in ``enriched_rails``. Positive rails must round-trip through
    name inference unaided — a mismatch is a finding.
    """
    describe, overrides, expected = _design_to_describe(design)
    graph = NetGraph.from_describe(describe)
    legacy_emit_annotate(graph)

    mismatches: list[str] = []
    enriched: list[str] = []
    for name, v in expected["voltages"].items():
        tags = graph.net_tags.get(name)
        if tags is None or tags.kind != "power":
            mismatches.append(
                f"net {name!r} classified as "
                f"{tags.kind if tags else 'missing'!r}, expected 'power'")
            continue
        if tags.voltage_nominal_v is None:
            tags.voltage_nominal_v = v
            tags.sources["voltage_nominal_v"] = "synthesis"
            enriched.append(name)
        elif abs(tags.voltage_nominal_v - v) > 5e-3:
            mismatches.append(
                f"rail {name!r}: name-inferred voltage "
                f"{tags.voltage_nominal_v} V != derived {v} V")

    tree = build_power_tree(graph)

    if sorted(tree["sources"]) != [expected["source_name"]]:
        mismatches.append(
            f"extracted sources {sorted(tree['sources'])} != "
            f"[{expected['source_name']!r}]")

    ex_rails = {r["name"]: r for r in tree["rails"]}
    if set(ex_rails) != set(expected["voltages"]):
        mismatches.append(
            f"extracted rail set {sorted(ex_rails)} != derived "
            f"{sorted(expected['voltages'])}")
    else:
        for name, rail in ex_rails.items():
            want_src = expected["source_component"].get(name)
            if rail["source_component"] != want_src:
                mismatches.append(
                    f"rail {name!r}: extracted source_component "
                    f"{rail['source_component']!r} != derived {want_src!r}")
            want_n = expected["consumer_counts"].get(name, 0)
            if rail["consumer_count"] != want_n:
                mismatches.append(
                    f"rail {name!r}: extracted consumer_count "
                    f"{rail['consumer_count']} != derived {want_n}")

    # Consumers whose value strings look like regulators to the extractor
    # appear with no output rails; only output-producing regulators are the
    # synthesized ones.
    ex_regs = {r["ref"]: r for r in tree["regulators"] if r["output_rails"]}
    if set(ex_regs) != set(expected["regulators"]):
        mismatches.append(
            f"extracted regulator set {sorted(ex_regs)} != synthesized "
            f"{sorted(expected['regulators'])}")
    else:
        for ref, want in expected["regulators"].items():
            got = ex_regs[ref]
            if got["input_rails"] != [want["in"]]:
                mismatches.append(
                    f"regulator {ref}: extracted input rails "
                    f"{got['input_rails']} != [{want['in']!r}]")
            if got["output_rails"] != [want["out"]]:
                mismatches.append(
                    f"regulator {ref}: extracted output rails "
                    f"{got['output_rails']} != [{want['out']!r}]")
            if want["kind"] is not None and got["kind_guess"] != want["kind"]:
                mismatches.append(
                    f"regulator {ref}: extracted kind_guess "
                    f"{got['kind_guess']!r} != expected {want['kind']!r}")

    overlay = build_pin_voltage_overlay(graph, overrides=overrides)
    grading = check_pin_voltage_tolerance(graph, overlay)
    graded = sum(
        1 for (ref, pin), entry in overlay.items()
        if entry.get("kind") == "power_in"
        and graph.net_of(ref, pin) is not None
        and graph.net_tags.get(graph.net_of(ref, pin)) is not None
        and graph.net_tags[graph.net_of(ref, pin)].voltage_nominal_v is not None
    )

    ok = (not mismatches
          and grading["violation_count"] == 0
          and grading["warning_count"] == 0)
    return {
        "ok": ok,
        "mismatches": mismatches,
        "enriched_rails": sorted(enriched),
        "graded_power_in_pins": graded,
        "tolerance": grading,
        "extracted": {
            "sources": tree["sources"],
            "rails": tree["rails"],
            "regulators": tree["regulators"],
        },
    }
