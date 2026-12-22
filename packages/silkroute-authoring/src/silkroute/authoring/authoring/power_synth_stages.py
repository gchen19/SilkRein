"""Regulator selection decision table and the SR-89 requirement interchange.

Split out of :mod:`power_synthesis` (SR-1667); re-exported there.
"""
from __future__ import annotations

from typing import Optional

from silkroute.analysis.analysis.annotate import classify_net, infer_rail_voltage
from silkroute.authoring.authoring.power_synth_policy import (
    _DEFAULT_AVAILABILITY,
    ANALOG_NOISE_UVRMS_MAX,
    ANALOG_PSRR_1KHZ_DB_MIN,
    EFFICIENCY_CURRENT_THRESHOLD_A,
    LDO_DROPOUT_V,
    LDO_GROUND_CURRENT_A,
    PACKAGE_THERMAL_TABLE,
    POST_LDO_INPUT_MARGIN_V,
    SWITCHER_EFFICIENCY,
    T_AMBIENT_C,
    T_JUNCTION_MAX_C,
    THERMAL_DERATING,
    junction_c,
    package_usable_w,
)
from silkroute.authoring.authoring.power_synth_spec import (
    _format_rail_voltage,
)

# ---------------------------------------------------------------------------
# Regulator selection decision table (session 2)
# ---------------------------------------------------------------------------

_LINEAR_KINDS = frozenset({"ldo", "negative_ldo", "reference"})

_PART_CLASS = {
    "ldo": "ldo_regulator",
    "negative_ldo": "negative_ldo_regulator",
    "buck": "buck_regulator",
    "boost": "boost_regulator",
    "buck_boost": "buck_boost_regulator",
    "inverting": "inverting_regulator",
    "reference": "voltage_reference",
}

# Expected power_tree ``kind_guess`` per stage kind (None = extractor cannot
# classify the value string; the round-trip skips the label there).
_EXPECTED_KIND_GUESS = {
    "ldo": "ldo", "negative_ldo": "ldo", "reference": "ldo",
    "buck": "buck", "boost": "boost", "buck_boost": "boost",
    "inverting": None,
}


def _pick_package(p_w: float, ceiling: Optional[str],
                  ambient_c: float = T_AMBIENT_C) -> tuple[Optional[str], list[str]]:
    """Smallest package whose derated θJA limit covers ``p_w`` watts.

    Returns ``(package or None, notes)``; notes record the actual numbers so
    the decision is auditable ("compute the actual watts").
    """
    notes: list[str] = []
    for name, theta in PACKAGE_THERMAL_TABLE:
        usable = package_usable_w(theta, ambient_c)
        if p_w <= usable + 1e-12:
            notes.append(
                f"dissipation {p_w:.3f} W fits {name} "
                f"(θJA {theta:.0f} °C/W → derated limit {usable:.3f} W at "
                f"Tj≤{T_JUNCTION_MAX_C:.0f} °C, Ta {ambient_c:.0f} °C, "
                f"derating {THERMAL_DERATING})")
            return name, notes
        notes.append(
            f"{name} rejected: {p_w:.3f} W > derated limit {usable:.3f} W "
            f"(θJA {theta:.0f} °C/W)")
        if ceiling is not None and name == ceiling:
            notes.append(f"package ceiling {ceiling} reached")
            return None, notes
    return None, notes


def _max_drop(input_window: list[float], output_v: float) -> float:
    """The voltage a linear stage drops at the far end of its input window: its
    worst-case loss is this times the load current (#587)."""
    return max(abs(v) for v in input_window) - abs(output_v)


def stage_thermal(stage: dict, ceiling: str | None,
                  ambient_c: float = T_AMBIENT_C) -> dict:
    """The heat verdict for one stage at its worst-case loss.

    ``ok`` is None (``checked`` False) for a switcher: its loss is a constant
    efficiency, not a figure for a part, and the package table lists linear
    regulators. For a linear stage nothing fits, the junction temperature is
    the one the largest allowed package would reach.
    """
    out = {"checked": stage["kind"] in _LINEAR_KINDS, "ok": None,
           "loss_w": stage["dissipation_max_w"], "ambient_c": ambient_c,
           "package": None, "theta_ja_c_per_w": None, "t_junction_c": None,
           "t_junction_max_c": T_JUNCTION_MAX_C}
    if not out["checked"]:
        return out
    out["ok"] = stage["package"] is not None
    package = stage["package"] or ceiling or PACKAGE_THERMAL_TABLE[-1][0]
    theta = dict(PACKAGE_THERMAL_TABLE)[package]
    out.update(package=package, theta_ja_c_per_w=theta,
               t_junction_c=round(junction_c(stage["dissipation_max_w"], theta, ambient_c), 1))
    return out


def thermal_warning(stage: dict) -> str | None:
    """What the user must know about this stage's heat, if anything."""
    t = stage["thermal"]
    who = f"{stage['ref']} ({stage['kind']}, {stage['input_rail']} to {stage['output_rail']})"
    if not t["checked"]:
        largest = package_usable_w(PACKAGE_THERMAL_TABLE[-1][1], t["ambient_c"])
        return (f"{who}: a loss of about {t['loss_w']:.2f} W, from an assumed "
                f"{stage['efficiency']:.0%} efficiency, was not checked against a "
                "package — check it with the part's own efficiency curve"
                + (f"; it is more than the largest package in the table can shed "
                   f"({largest:.2f} W)" if t["loss_w"] > largest else ""))
    if t["ok"]:
        return None
    return (f"{who}: no allowed package can take {t['loss_w']:.2f} W at "
            f"{t['ambient_c']:g} °C ambient; {t['package']} would reach about "
            f"{t['t_junction_c']:.0f} °C against {t['t_junction_max_c']:.0f} °C")


def _stage(kind: str, *, value: str, input_rail: str, input_v: float,
           input_window: list[float], output_rail: str, output_v: float,
           output_window: list[float], i_out: float, rationale: list[str],
           package: Optional[str] = None) -> dict:
    """Build one regulator stage record with honest current/power chaining.

    ``i_in_a`` / ``dissipation_w`` are at the nominal input; ``i_in_max_a`` /
    ``dissipation_max_w`` at the worst end of ``input_window``: the high end for
    a linear stage's loss, the low end for a switcher's input current.
    """
    if kind in _LINEAR_KINDS:
        i_in = i_out + LDO_GROUND_CURRENT_A
        i_in_max = i_in
        dissipation = (abs(input_v) - abs(output_v)) * i_out
        dissipation_max = _max_drop(input_window, output_v) * i_out
        efficiency = round(abs(output_v) / abs(input_v), 4)
    else:
        eff = SWITCHER_EFFICIENCY[kind]
        p_out = abs(output_v) * i_out
        p_in = p_out / eff
        i_in = p_in / abs(input_v)
        i_in_max = p_in / min(abs(v) for v in input_window)
        dissipation = dissipation_max = p_in - p_out
        efficiency = eff
    return {
        "kind": kind,
        "value": value,
        "input_rail": input_rail,
        "input_v": input_v,
        "input_window": [round(min(input_window), 6), round(max(input_window), 6)],
        "output_rail": output_rail,
        "output_v": output_v,
        "output_window": [round(min(output_window), 6), round(max(output_window), 6)],
        "i_out_a": round(i_out, 6),
        "i_in_a": round(i_in, 6),
        "i_in_max_a": round(i_in_max, 6),
        "dissipation_w": round(dissipation, 6),
        "dissipation_max_w": round(dissipation_max, 6),
        "efficiency": efficiency,
        "package": package,
        "rationale": rationale,
    }


def _pre_window(v: float) -> list[float]:
    """±5% acceptance window for a synthesized intermediate rail."""
    a, b = v * 0.95, v * 1.05
    return [min(a, b), max(a, b)]


def _select_stages(rail: dict, src: dict, *, efficiency_floor: float,
                   package_ceiling: Optional[str],
                   used_names: set[str],
                   ambient_c: float = T_AMBIENT_C) -> list[dict]:
    """The LDO-vs-switcher decision table for one derived rail.

    Returns the regulator chain source → rail (0 stages for direct rails,
    2 for LDO-post-switcher). Every row evaluated leaves its numbers in the
    stage rationale. Heat is judged at the high end of each input window (#587).
    """
    if rail["direct"]:
        return []

    vt = rail["v_target"]
    i_out = rail["budget"]["i_budget_a"]
    fam = rail["domain"].replace("negative_", "")
    token = _format_rail_voltage(vt) + ("N" if vt < 0 else "")
    src_window = [src["v_min"], src["v_max"]]
    rail_window = rail["v_window"]

    # Row 0 — reference rails: series voltage reference, dissipation checked
    # like a linear device. It only drops voltage: where the source leaves no
    # headroom, rows 2 and 3 put a switcher in front of it.
    if fam == "reference" and src["v_min"] >= vt + LDO_DROPOUT_V:
        p = _max_drop(src_window, vt) * i_out
        pkg, notes = _pick_package(p, package_ceiling, ambient_c)
        rationale = [
            "reference rail → series voltage reference (accuracy "
            "semantics; general-purpose regulators are not references)",
            f"series dissipation at the input maximum "
            f"({src['v_max']:.2f}−{vt:.2f}) V × {i_out:.4f} A = {p:.3f} W",
            *notes,
        ]
        return [_stage(
            "reference", value=f"VREF-LDO_{token}",
            input_rail=src["name"], input_v=src["v_nom"],
            input_window=src_window, output_rail=rail["name"], output_v=vt,
            output_window=rail_window, i_out=i_out,
            rationale=rationale, package=pkg)]

    # Row 1 — negative rails: inverting switcher; analog-clean adds a
    # negative-LDO post-regulator to strip switching ripple.
    if rail["negative"]:
        if rail["analog_clean"]:
            v_pre = vt - POST_LDO_INPUT_MARGIN_V
            pre_name = _rail_name_intermediate(v_pre, used_names)
            drop = _max_drop(_pre_window(v_pre), vt)
            ldo_p = drop * i_out
            pkg, notes = _pick_package(ldo_p, package_ceiling, ambient_c)
            post = _stage(
                "negative_ldo", value=f"LDO-NEG_{token}",
                input_rail=pre_name, input_v=v_pre,
                input_window=_pre_window(v_pre),
                output_rail=rail["name"], output_v=vt,
                output_window=rail_window, i_out=i_out,
                rationale=[
                    "analog-clean negative rail: inverting switchers carry "
                    "ripple → linear post-regulation required",
                    f"post-LDO dissipation {drop:.2f} V × "
                    f"{i_out:.4f} A = {ldo_p:.3f} W",
                    *notes,
                ], package=pkg)
            pre = _stage(
                "inverting", value=f"INVERTING-REGULATOR_{token}",
                input_rail=src["name"], input_v=src["v_nom"],
                input_window=src_window, output_rail=pre_name,
                output_v=v_pre, output_window=_pre_window(v_pre),
                i_out=post["i_in_a"],
                rationale=[
                    f"negative rail from positive source "
                    f"{src['name']} → inverting topology mandatory",
                    f"pre-regulates to {v_pre:.2f} V "
                    f"({POST_LDO_INPUT_MARGIN_V:.1f} V below target for the "
                    "post-LDO's dropout + PSRR headroom)",
                ])
            return [pre, post]
        return [_stage(
            "inverting", value=f"INVERTING-REGULATOR_{token}",
            input_rail=src["name"], input_v=src["v_nom"],
            input_window=src_window, output_rail=rail["name"], output_v=vt,
            output_window=rail_window, i_out=i_out,
            rationale=[
                f"negative rail from positive source {src['name']} → "
                "inverting topology mandatory",
                "rail is not analog-clean → switching ripple acceptable, "
                "single stage",
            ])]

    def _with_post_ldo(pre_kind: str, why: list[str]) -> list[dict]:
        v_pre = vt + POST_LDO_INPUT_MARGIN_V
        pre_name = _rail_name_intermediate(v_pre, used_names)
        drop = _max_drop(_pre_window(v_pre), vt)
        ldo_p = drop * i_out
        pkg, notes = _pick_package(ldo_p, package_ceiling, ambient_c)
        post = _stage(
            "reference" if fam == "reference" else "ldo",
            value=f"VREF-LDO_{token}" if fam == "reference"
            else f"LDO_{token}{'_A' if fam == 'analog' else ''}",
            input_rail=pre_name, input_v=v_pre,
            input_window=_pre_window(v_pre), output_rail=rail["name"],
            output_v=vt, output_window=rail_window, i_out=i_out,
            rationale=[
                *why,
                f"post-LDO dissipation {drop:.2f} V × "
                f"{i_out:.4f} A = {ldo_p:.3f} W",
                *notes,
            ], package=pkg)
        pre = _stage(
            pre_kind, value=f"{pre_kind.upper().replace('_', '-')}_"
            f"{_format_rail_voltage(v_pre)}",
            input_rail=src["name"], input_v=src["v_nom"],
            input_window=src_window, output_rail=pre_name, output_v=v_pre,
            output_window=_pre_window(v_pre), i_out=post["i_in_a"],
            rationale=[
                f"switcher pre-stage to {v_pre:.2f} V "
                f"({POST_LDO_INPUT_MARGIN_V:.1f} V above target) at "
                f"η≈{SWITCHER_EFFICIENCY[pre_kind]:.2f} carries the bulk of "
                "the conversion; the linear stage strips the ripple",
            ])
        return [pre, post]

    # Row 2 — target above the source window: boost mandatory.
    if vt > src["v_max"]:
        why = [f"target {vt:.2f} V exceeds source maximum "
               f"{src['v_max']:.2f} V → boost topology mandatory"]
        if rail["analog_clean"]:
            return _with_post_ldo("boost", [
                *why,
                "analog-clean rail: boost output carries ripple → linear "
                "post-regulation required",
            ])
        return [_stage(
            "boost", value=f"BOOST_{token}",
            input_rail=src["name"], input_v=src["v_nom"],
            input_window=src_window, output_rail=rail["name"], output_v=vt,
            output_window=rail_window, i_out=i_out, rationale=why)]

    # Row 3 — source window straddles the target (min too low for LDO
    # dropout, max above target): buck-boost.
    if src["v_min"] < vt + LDO_DROPOUT_V:
        why = [
            f"source window [{src['v_min']:.2f}, {src['v_max']:.2f}] V "
            f"straddles target {vt:.2f} V: minimum leaves "
            f"{src['v_min'] - vt:.2f} V of headroom < LDO dropout "
            f"{LDO_DROPOUT_V:.2f} V and maximum is above target → "
            "buck-boost topology"]
        if rail["analog_clean"]:
            return _with_post_ldo("buck_boost", [
                *why,
                "analog-clean rail: switcher output carries ripple → "
                "linear post-regulation required",
            ])
        return [_stage(
            "buck_boost", value=f"BUCK-BOOST_{token}",
            input_rail=src["name"], input_v=src["v_nom"],
            input_window=src_window, output_rail=rail["name"], output_v=vt,
            output_window=rail_window, i_out=i_out, rationale=why)]

    # Row 4 — LDO candidate: compute the actual watts and the efficiency.
    p_ldo = _max_drop(src_window, vt) * i_out
    eta_ldo = vt / src["v_nom"]
    pkg, thermal_notes = _pick_package(p_ldo, package_ceiling, ambient_c)
    thermal_ok = pkg is not None
    eff_waived = i_out < EFFICIENCY_CURRENT_THRESHOLD_A
    eff_ok = eta_ldo >= efficiency_floor or eff_waived
    facts = [
        f"LDO dissipation at the input maximum ({src['v_max']:.2f}−{vt:.2f}) V "
        f"× {i_out:.4f} A = {p_ldo:.3f} W",
        *thermal_notes,
        f"LDO efficiency Vout/Vin = {eta_ldo:.2f} vs floor "
        f"{efficiency_floor:.2f}"
        + (f" (waived: I {i_out:.4f} A < "
           f"{EFFICIENCY_CURRENT_THRESHOLD_A} A threshold)" if eff_waived
           else ""),
    ]

    if thermal_ok and eff_ok:
        why = [*facts, "LDO feasible: dissipation within package limit and "
               "efficiency acceptable → LDO"]
        if rail["analog_clean"]:
            why.append("analog-clean rail: LDO is also the low-noise choice")
        return [_stage(
            "ldo", value=f"LDO_{token}{'_A' if fam == 'analog' else ''}",
            input_rail=src["name"], input_v=src["v_nom"],
            input_window=src_window, output_rail=rail["name"], output_v=vt,
            output_window=rail_window, i_out=i_out, rationale=why,
            package=pkg)]

    fail = ("dissipation exceeds every allowed package" if not thermal_ok
            else "efficiency below floor at meaningful current")
    if rail["analog_clean"]:
        # A buck cannot make the pre-rail from an input at or below it (#587).
        need = vt + POST_LDO_INPUT_MARGIN_V + LDO_DROPOUT_V
        kind = "buck" if src["v_min"] >= need else "buck_boost"
        return _with_post_ldo(kind, [
            *facts,
            f"single LDO rejected: {fail}",
            "analog-clean rail still requires a linear final stage → "
            f"LDO-post-switcher ({kind.replace('_', '-')} pre-regulator takes the "
            f"drop: source minimum {src['v_min']:.2f} V vs the {need:.2f} V a buck "
            "needs)",
        ])
    return [_stage(
        "buck", value=f"BUCK_{token}",
        input_rail=src["name"], input_v=src["v_nom"], input_window=src_window,
        output_rail=rail["name"], output_v=vt, output_window=rail_window,
        i_out=i_out,
        rationale=[*facts, f"single LDO rejected: {fail} → buck switcher "
                   f"(η≈{SWITCHER_EFFICIENCY['buck']:.2f})"])]


def _rail_name_intermediate(v: float, used: set[str]) -> str:
    """Name for a synthesized pre-regulation rail (e.g. ``+6V_PRE``).

    Positive names stay voltage-legible to the extractor; negative
    intermediates use ``VEE_PRE`` (voltage enriched by the verifier).
    """
    if v < 0:
        base = "VEE_PRE"
    else:
        base = f"+{_format_rail_voltage(v)}_PRE"
    name = base
    suffix = ord("B")
    while name in used:
        name = f"{base}_{chr(suffix)}"
        suffix += 1
    if classify_net(name) != "power":
        raise AssertionError(f"intermediate rail name {name!r} not power")
    if v > 0:
        implied = infer_rail_voltage(name)
        if implied is None or abs(implied - v) > 5e-3:
            raise AssertionError(
                f"intermediate rail name {name!r} implies {implied} V, "
                f"want {v} V")
    used.add(name)
    return name


# ---------------------------------------------------------------------------
# SR-89 requirement interchange (plain dicts; do NOT import the triage engine)
# ---------------------------------------------------------------------------

def _requirement(stage: dict, *, is_final: bool, fam: str,
                 efficiency_floor: float) -> dict:
    """Emit the part requirement for one regulator stage.

    Interchange shape (agreed with the sibling triage PR):
    ``{"part_class": str, "constraints": [{"field", "op", "value", "unit"}],
    "package_ceiling": str|None, "availability": {"min_stock", "lifecycle"}
    |None, "priorities": [str], "operating_point": {...}}`` with ``op`` ∈ ``==|<=|>=|range|enum``.
    """
    kind = stage["kind"]
    in_lo, in_hi = stage["input_window"]
    constraints: list[dict] = [
        {"field": "vin_min", "op": "<=", "value": round(in_lo, 4), "unit": "V"},
        {"field": "vin_max", "op": ">=", "value": round(in_hi, 4), "unit": "V"},
    ]
    if is_final:
        constraints.append({
            "field": "vout", "op": "range",
            "value": [round(stage["output_window"][0], 4),
                      round(stage["output_window"][1], 4)],
            "unit": "V"})
    else:
        constraints.append({
            "field": "vout", "op": "==",
            "value": round(stage["output_v"], 4), "unit": "V"})
    constraints.append({
        "field": "iout", "op": ">=",
        "value": round(stage["i_out_a"], 4), "unit": "A"})

    if kind in _LINEAR_KINDS:
        # min |Vin| − |Vout| over the input window is the dropout budget.
        dropout_budget = min(abs(in_lo), abs(in_hi)) - abs(stage["output_v"])
        constraints.append({
            "field": "dropout_v", "op": "<=",
            "value": round(dropout_budget, 4), "unit": "V"})
        constraints.append({
            "field": "pd_max", "op": ">=",
            "value": round(stage["dissipation_max_w"], 4), "unit": "W"})
    else:
        constraints.append({
            "field": "topology", "op": "enum", "value": [kind], "unit": None})
        constraints.append({
            "field": "efficiency", "op": ">=",
            "value": round(min(SWITCHER_EFFICIENCY[kind], efficiency_floor)
                           if kind in SWITCHER_EFFICIENCY else efficiency_floor,
                           4),
            "unit": None})

    if fam in ("analog", "reference") and is_final:
        constraints.append({
            "field": "output_noise_uvrms", "op": "<=",
            "value": ANALOG_NOISE_UVRMS_MAX, "unit": "uVrms"})
        constraints.append({
            "field": "psrr_1khz_db", "op": ">=",
            "value": ANALOG_PSRR_1KHZ_DB_MIN, "unit": "dB"})
    if kind == "reference":
        constraints.append({
            "field": "initial_accuracy_pct", "op": "<=",
            "value": 0.5, "unit": "%"})

    if kind == "reference":
        priorities = ["accuracy", "noise", "temperature_drift"]
    elif fam in ("analog", "reference") and is_final:
        priorities = ["noise", "psrr", "accuracy"]
    elif kind in _LINEAR_KINDS:
        priorities = ["cost", "dropout", "simplicity"]
    else:
        priorities = ["efficiency", "cost"]

    return {
        "part_class": _PART_CLASS[kind],
        "constraints": constraints,
        "package_ceiling": stage["package"],
        "availability": dict(_DEFAULT_AVAILABILITY),
        "priorities": priorities,
        # where the regulator runs, in triage's own names (#590)
        "operating_point": {
            "input_voltage": {"min": round(min(in_lo, in_hi), 4),
                              "max": round(max(in_lo, in_hi), 4), "unit": "V"},
            "output_voltage": {"value": round(stage["output_v"], 4), "unit": "V"},
            "load_current": {"value": round(stage["i_out_a"], 4), "unit": "A"}},
    }
