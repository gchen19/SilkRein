"""IBIS models as the driver / receiver of ``analyze_reflection`` — SR-2593.

``simulation.analyze_reflection`` takes a source resistance, a swing, a rise
time and a load capacitance as numbers. This module fills those from IBIS
models (``ibis_derive``) and reports which value came from which keyword at
which corner. It adds nothing to the circuit: the transient that runs is the
one that would run had the same numbers been typed in by hand, so a result
can be reproduced with the plain tool from the ``values_from_model`` block.
"""
from __future__ import annotations

from silkroute.analysis import simulation
from silkroute.analysis.analysis.ibis import IbisError, IbisFile, parse_ibis
from silkroute.analysis.analysis.ibis_conformance import explain_keywords
from silkroute.analysis.analysis.ibis_derive import (
    NOT_MODELLED,
    all_corners,
    corner_columns,
    driver_numbers,
    receiver_numbers,
    resolve_model,
)

# The plain tool's defaults: a value that differs was typed by the caller.
DEFAULT_V_HIGH = 3.3
DEFAULT_RISE_TIME_PS = 100.0
DEFAULT_LOAD_CAP_PF = 0.0

_SPEC_KEYS = {"path", "pin", "model", "component"}


def _load(spec: dict, role: str) -> tuple[IbisFile, dict]:
    if not isinstance(spec, dict):
        msg = f"{role}_ibis must be a dict {{path, pin | model, component?}}"
        raise IbisError(msg)
    unknown = set(spec) - _SPEC_KEYS
    if unknown:
        msg = (f"{role}_ibis: unknown key(s) {sorted(unknown)}; "
               f"known: {sorted(_SPEC_KEYS)}")
        raise IbisError(msg)
    if not spec.get("path"):
        msg = f"{role}_ibis needs 'path' (the .ibs file)"
        raise IbisError(msg)
    if not spec.get("pin") and not spec.get("model"):
        msg = f"{role}_ibis needs 'pin' or 'model'"
        raise IbisError(msg)
    f = parse_ibis(spec["path"])
    resolved = resolve_model(f, model=spec.get("model"), pin=spec.get("pin"),
                             component=spec.get("component"))
    return f, resolved


def _selector_warning(info: dict, role: str) -> list[str]:
    sel = info.get("selector")
    if sel and sel["by_default"] and len(sel["options"]) > 1:
        return [(f"{role}: [Model Selector] {sel['name']} offers "
                f"{len(sel['options'])} models; the first ({sel['chosen']}) "
                "was used — pass 'model' to pick another")]
    return []


def _driver_side(spec: dict, *, z0_ohm: float, corner: str,
                 edge_source: str, typed: list[str]) -> dict:
    """Resolve the driver model → the three numbers it supplies, their
    provenance, and the ``ibis.driver`` block. Raises :class:`IbisError`."""
    if typed:
        msg = (f"driver_ibis supplies {', '.join(typed)}; do not pass both "
               "(drop the number, or drop driver_ibis)")
        raise IbisError(msg)
    f, res = _load(spec, "driver")
    drv = driver_numbers(res["model"], z0_ohm=z0_ohm, corner=corner,
                         edge_source=edge_source)
    if not drv["ok"]:
        raise IbisError(drv["error"])
    cols = drv["columns"]
    swing = drv["v_high"] - drv["v_low"]
    offset = ("" if drv["rail_to_rail"] and not drv["v_low"] else
              f" minus resting low level {drv['v_low']:.4g} V; the reported "
              "voltages are relative to that level")
    from_model = {
        "source_impedance_ohm": {
            "value": drv["source_impedance_ohm"],
            "from": f"{drv['rising']['table']} (+ clamps) load-line "
                    f"intersection with Z0 = {z0_ohm:g} Ω",
            "column": cols["iv"],
            "v_launch": drv["rising"]["v_launch"],
            "i_launch_a": drv["rising"]["i_launch_a"],
        },
        "v_high": {
            "value": swing,
            "from": drv["v_high_source"] + offset,
            "column": cols["voltage"],
        },
        "rise_time_ps": {
            "value": drv["rise_time_ps"],
            "from": f"{drv['edge']['source']} 20-80 % time "
                    f"{drv['t_20_80_ps']:.4g} ps ÷ 0.6 (linear ramp)",
            "column": cols["ramp"],
            "t_20_80_ps": drv["t_20_80_ps"],
        },
    }
    return {
        "from_model": from_model,
        "warnings": (drv["warnings"] + _selector_warning(res["info"], "driver")
                     + [f"driver file: {w}" for w in f.warnings[:5]]),
        "block": {
            **res["info"],
            "model_type": drv["model_type"],
            "edge": drv["edge"],
            "falling_impedance_ohm": drv["falling"].get("r_ohm"),
            "c_comp_pf": drv["c_comp_pf"],
            "per_corner": _driver_table(res["model"], z0_ohm, edge_source),
        },
    }


def _receiver_side(spec: dict, *, corner: str, typed: bool) -> dict:
    """Resolve the receiver model → ``load_cap_pf``, its provenance, and the
    ``ibis.receiver`` block. Raises :class:`IbisError`."""
    if typed:
        msg = ("receiver_ibis supplies load_cap_pf; do not pass both (drop "
               "the number, or drop receiver_ibis)")
        raise IbisError(msg)
    f, res = _load(spec, "receiver")
    model = res["model"]
    rcv = receiver_numbers(model, corner=corner)
    if not rcv["ok"]:
        raise IbisError(rcv["error"])
    per_corner = all_corners(
        lambda corner: receiver_numbers(model, corner=corner))
    return {
        "from_model": {"load_cap_pf": {
            "value": rcv["load_cap_pf"], "from": "C_comp",
            "column": rcv["columns"]["c_comp"]}},
        "warnings": (rcv["warnings"]
                     + _selector_warning(res["info"], "receiver")
                     + [f"receiver file: {w}" for w in f.warnings[:5]]),
        "block": {
            **res["info"],
            "model_type": rcv["model_type"],
            "vinl": rcv["vinl"], "vinh": rcv["vinh"],
            "per_corner": {c: r.get("load_cap_pf")
                           for c, r in per_corner.items()},
        },
    }


def analyze_reflection_ibis(
    *,
    z0_ohm: float,
    source_impedance_ohm: float | None = None,
    driver_ibis: dict | None = None,
    receiver_ibis: dict | None = None,
    ibis_corner: str = "typ",
    ibis_edge_source: str = "ramp",
    load_cap_pf: float = DEFAULT_LOAD_CAP_PF,
    v_high: float = DEFAULT_V_HIGH,
    rise_time_ps: float = DEFAULT_RISE_TIME_PS,
    **kwargs,
) -> dict:
    """``analyze_reflection`` with the driver and/or receiver numbers taken
    from IBIS models.

    A value the model supplies may not also be typed in: with ``driver_ibis``
    that is ``source_impedance_ohm``, ``v_high`` and ``rise_time_ps``; with
    ``receiver_ibis`` it is ``load_cap_pf``. Giving both is an error, not a
    silent precedence rule. The result is the plain tool's, plus an ``ibis``
    block.
    """
    numbers = {"source_impedance_ohm": source_impedance_ohm,
               "v_high": v_high, "rise_time_ps": rise_time_ps,
               "load_cap_pf": load_cap_pf}
    ibis_block: dict = {"corner": ibis_corner,
                        "not_modelled": list(NOT_MODELLED)}
    sides = []
    try:
        corner_columns(ibis_corner)
        if driver_ibis is not None:
            typed = [name for name, default in (
                ("source_impedance_ohm", None), ("v_high", DEFAULT_V_HIGH),
                ("rise_time_ps", DEFAULT_RISE_TIME_PS))
                if numbers[name] != default]
            sides.append(("driver", _driver_side(
                driver_ibis, z0_ohm=z0_ohm, corner=ibis_corner,
                edge_source=ibis_edge_source, typed=typed)))
        if receiver_ibis is not None:
            sides.append(("receiver", _receiver_side(
                receiver_ibis, corner=ibis_corner,
                typed=load_cap_pf != DEFAULT_LOAD_CAP_PF)))
    except IbisError as exc:
        return {"ok": False, "error": str(exc)}

    from_model: dict = {}
    warnings: list[str] = []
    for role, side in sides:
        from_model.update(side["from_model"])
        warnings += side["warnings"]
        ibis_block[role] = side["block"]
    numbers.update({k: v["value"] for k, v in from_model.items()})
    if numbers["source_impedance_ohm"] is None:
        return {"ok": False,
                "error": "give source_impedance_ohm, or driver_ibis"}

    result = simulation.analyze_reflection(z0_ohm=z0_ohm, **numbers, **kwargs)
    ibis_block["values_from_model"] = from_model
    ibis_block["warnings"] = warnings
    result["ibis"] = ibis_block
    if result.get("ok"):
        result["v_high"] = round(numbers["v_high"], 4)
        result["rise_time_ps"] = round(numbers["rise_time_ps"], 3)
        result["load_cap_pf"] = round(numbers["load_cap_pf"], 4)
    return result


def _driver_table(model, z0_ohm: float, edge_source: str) -> dict:
    out = {}
    for corner, d in all_corners(
            lambda corner: driver_numbers(model, z0_ohm=z0_ohm, corner=corner,
                                          edge_source=edge_source)).items():
        if d["ok"]:
            out[corner] = {
                "source_impedance_ohm": round(d["source_impedance_ohm"], 3),
                "v_high": d["v_high"],
                "t_20_80_ps": round(d["t_20_80_ps"], 3),
                "c_comp_pf": d["c_comp_pf"],
            }
        else:
            out[corner] = {"error": d["error"]}
    return out


def describe_ibis(path: str, *, model: str | None = None,
                  pin: str | None = None, component: str | None = None,
                  z0_ohm: float = 50.0, max_pins: int = 400) -> dict:
    """Summarise an ``.ibs`` file; with ``model`` / ``pin``, also the numbers
    derived from that model at each corner (see ``ibis_derive``)."""
    try:
        f = parse_ibis(path)
    except IbisError as exc:
        return {"ok": False, "error": str(exc)}
    comps = []
    for c in f.components:
        pins = [p.to_dict() for p in c.pins.values()]
        comps.append({
            "name": c.name, "manufacturer": c.manufacturer,
            "package": {k: v.to_dict() for k, v in c.package.items()},
            "pin_count": len(pins), "pins": pins[:max_pins],
            "pins_truncated": len(pins) > max_pins,
            "diff_pins": c.diff_pins, "ignored": c.ignored,
        })
    out: dict = {
        "ok": True,
        "path": f.path,
        "header": {k: v for k, v in f.header.items()
                   if k in ("ibis_ver", "file_name", "file_rev", "date")},
        "components": comps,
        "models": [{"name": m.name, "model_type": m.model_type,
                    "unsupported": m.unsupported} for m in f.models.values()],
        "model_selectors": {k: [e[0] for e in v]
                            for k, v in f.model_selectors.items()},
        "unsupported": f.unsupported(),
        "ignored": f.ignored,
        "keyword_decisions": explain_keywords(f),
        "warnings": f.warnings,
    }
    if model is None and pin is None:
        return out
    try:
        res = resolve_model(f, model=model, pin=pin, component=component)
    except IbisError as exc:
        return {**out, "ok": False, "error": str(exc)}
    m = res["model"]
    out["selected"] = res["info"]
    out["model"] = m.to_dict(tables=False)
    out["z0_ohm"] = z0_ohm
    derived = {}
    for corner in ("typ", "min", "max", "fast", "slow"):
        drv = driver_numbers(m, z0_ohm=z0_ohm, corner=corner)
        rcv = receiver_numbers(m, corner=corner)
        row: dict = {}
        if drv["ok"]:
            row["driver"] = {
                "source_impedance_ohm": drv["source_impedance_ohm"],
                "falling_impedance_ohm": drv["falling"].get("r_ohm"),
                "v_high": drv["v_high"], "v_low": drv["v_low"],
                "v_launch": drv["rising"]["v_launch"],
                "t_20_80_ps": drv["t_20_80_ps"],
                "edge": drv["edge"],
                "warnings": drv["warnings"],
            }
        else:
            row["driver"] = {"error": drv["error"]}
        if rcv["ok"]:
            row["receiver"] = {"load_cap_pf": rcv["load_cap_pf"],
                               "vinl": rcv["vinl"], "vinh": rcv["vinh"],
                               "warnings": rcv["warnings"]}
        else:
            row["receiver"] = {"error": rcv["error"]}
        derived[corner] = row
    out["derived"] = derived
    out["not_modelled"] = list(NOT_MODELLED)
    return out
