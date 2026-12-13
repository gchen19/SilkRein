"""``_design_to_describe``: a synthesized design in ``describe_project`` form, for the verifiers.

Split out of :mod:`power_synthesis` (SR-1667); re-exported there.
"""
from __future__ import annotations

from typing import Optional

from silkroute.authoring.authoring.power_synth_stages import (
    _EXPECTED_KIND_GUESS,
)


def _design_to_describe(design: dict) -> tuple[dict, dict, dict]:
    """Build the ``describe_project``-shaped circuit the extractor walks.

    Returns ``(describe, overrides, expected)`` where ``overrides`` is the
    pin-voltage overlay override map ``{(ref, pin): {...}}`` built from every
    *declared* window (consumers) and every designed input window
    (regulators), and ``expected`` carries the derived tree the extraction
    must reproduce.
    """
    src = design["source"]
    gnd = "GND"
    comps: list[dict] = []
    nets: dict[str, list[dict]] = {src["name"]: [], gnd: []}
    overrides: dict[tuple[str, str], dict] = {}
    expected_voltages: dict[str, float] = {src["name"]: src["v_nom"]}
    expected_source: dict[str, Optional[str]] = {src["name"]: None}
    expected_counts: dict[str, int] = {src["name"]: 0}

    def _add(net: str, ref: str, pin: int, pf: str, pt: str) -> None:
        nets.setdefault(net, []).append(
            {"ref": ref, "pin": str(pin), "pinfunction": pf, "pintype": pt})

    taken = {c["ref"] for c in design["consumers"]}
    taken.update(r["ref"] for r in design["regulators"])
    jref = "J_SRC"
    while jref in taken:
        jref += "X"
    comps.append({"ref": jref, "value": "PWR_SOURCE"})
    # Neutral pinfunctions (P1/P2): connector pins must not classify as
    # power_in or they would inflate the source rail's consumer count.
    _add(src["name"], jref, 1, "P1", "passive")
    _add(gnd, jref, 2, "P2", "passive")

    for reg in design["regulators"]:
        comps.append({"ref": reg["ref"], "value": reg["value"]})
        _add(reg["input_rail"], reg["ref"], 1, "VIN_1", "power_in")
        _add(reg["output_rail"], reg["ref"], 2, "VOUT_2", "power_out")
        _add(gnd, reg["ref"], 3, "GND_3", "passive")
        lo, hi = reg["input_window"]
        overrides[(reg["ref"], "1")] = {
            "v_min": lo, "v_max": hi, "v_nom": reg["input_v"],
            "kind": "power_in"}
        expected_voltages[reg["output_rail"]] = reg["output_v"]
        expected_source[reg["output_rail"]] = reg["ref"]
        expected_counts.setdefault(reg["output_rail"], 0)
        expected_counts[reg["input_rail"]] = (
            expected_counts.get(reg["input_rail"], 0) + 1)

    comps.extend(
        {"ref": c["ref"], "value": c["value"]} for c in design["consumers"])
    pin_no: dict[str, int] = {}
    for rail in design["rails"]:
        net = rail["name"]
        if not rail["direct"]:
            expected_voltages.setdefault(net, rail["v_target"])
            expected_counts.setdefault(net, 0)
            expected_source.setdefault(net, None)
        for m in rail["members"]:
            ref = m["ref"]
            pin_no[ref] = pin_no.get(ref, 0) + 1
            pin = pin_no[ref]
            _add(net, ref, pin, f"{m['rail']}_{pin}", "power_in")
            overrides[(ref, str(pin))] = {
                "v_min": m["v_min"], "v_max": m["v_max"],
                "v_nom": m["v_nom"], "kind": "power_in"}
            expected_counts[net] = expected_counts.get(net, 0) + 1
    for c in design["consumers"]:
        ref = c["ref"]
        pin_no[ref] = pin_no.get(ref, 0) + 1
        _add(gnd, ref, pin_no[ref], f"GND_{pin_no[ref]}", "passive")

    describe = {
        "components": comps,
        "nets": [
            {"name": name, "code": i, "nodes": nodes}
            for i, (name, nodes) in enumerate(nets.items())
        ],
    }
    expected = {
        "voltages": expected_voltages,
        "source_component": expected_source,
        "consumer_counts": expected_counts,
        "regulators": {
            r["ref"]: {
                "in": r["input_rail"], "out": r["output_rail"],
                "kind": _EXPECTED_KIND_GUESS.get(r["kind"]),
            } for r in design["regulators"]
        },
        "source_name": src["name"],
    }
    return describe, overrides, expected
