"""The caller's pin ratings (``overrides`` of the pin-voltage check), read strictly (#845).

An override that matched no pin, or whose key was ``vmax``, changed nothing and was not
mentioned: the check then answered 0 violations for a limit it never compared.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from silkrein.core.inputs import InputError, a_dict, nearest, number, refuse_unknown

if TYPE_CHECKING:
    from .graph import NetGraph

_VOLTS = ("v_max", "v_min", "v_nom", "v_abs_min", "v_rec_min", "v_rec_max")
KINDS = ("power_in", "power_out", "ground", "io", "signal", "other")
_EXAMPLE = "{'v_max': 4.5, 'kind': 'power_in'}"


def _pin_of(key: str) -> tuple[str, str]:
    """``"U1,16"`` or ``"U1.16"``, the spelling of connector_protection's waivers."""
    ref, _, pin = key.partition("," if "," in key else ".")
    if not ref.strip() or not pin.strip():
        msg = f'overrides[{key!r}]: write the pin as "U1,16"'
        raise InputError(msg)
    return ref.strip(), pin.strip()


def parse_overrides(given: dict | None) -> dict[tuple[str, str], dict]:
    """``{(ref, pin): spec}``, or a refusal that names the pin and the key."""
    out: dict[tuple[str, str], dict] = {}
    for key, spec in a_dict(given or {}, "overrides", f"{{'U1,16': {_EXAMPLE}}}").items():
        what = f"overrides[{key!r}]"
        pin = _pin_of(str(key))
        refuse_unknown(a_dict(spec, what, _EXAMPLE), (*_VOLTS, "kind"), what)
        for name in _VOLTS:
            if spec.get(name) is not None:
                number(spec[name], f"{what}.{name}", unit="V")
        if spec.get("kind", "other") not in KINDS:
            near = nearest(spec["kind"], KINDS)
            hint = f"did you mean {near!r}? " if near else ""
            msg = f"{what}.kind {spec['kind']!r}: {hint}one of {', '.join(KINDS)}"
            raise InputError(msg)
        if pin in out:
            msg = f"{what}: pin {pin[0]}.{pin[1]} is given twice"
            raise InputError(msg)
        out[pin] = dict(spec)
    return out


def override_report(graph: NetGraph, overrides: dict[tuple[str, str], dict]) -> dict:
    """What became of the overrides, for a tool's result: empty when none were given, else
    ``{"overrides": {"applied", "unmatched"}}`` with the pins as ``"U1,16"``."""
    if not overrides:
        return {}
    pins = {(n["ref"], str(n["pin"])) for nodes in graph.nets.values() for n in nodes}
    pins |= set(graph.pin_tags)
    return {"overrides": {
        "applied": sorted(",".join(k) for k in overrides if k in pins),
        "unmatched": sorted(",".join(k) for k in overrides if k not in pins)}}
