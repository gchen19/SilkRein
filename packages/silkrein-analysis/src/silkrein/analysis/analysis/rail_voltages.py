"""Rail voltages given by the caller, beside those read from net names.

``annotate`` reads a rail's voltage from its name: ``+3V3`` says it, ``VBAT``
and ``VBUS`` get a convention (3.7 V, 5 V), ``+VSYS`` gets none. The board may
be another case (a 2S pack, a USB-PD contract at 20 V), and only its designer
knows.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping


def _volts(name: str, value: object) -> float:
    # the rail budget takes a ``[min, max]`` pair for a rail that moves (a battery);
    # a pin sees the highest of it, so that is the one voltage the graph carries
    if (isinstance(value, (list, tuple)) and len(value) == 2
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value)):
        value = max(value)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        msg = f"rail_voltages[{name!r}] must be a number of volts, got {value!r}"
        raise ValueError(msg)
    return float(value)


def _bare(name: str) -> str:
    return name.rsplit("/", 1)[-1]


def match_rail_voltages(net_names: Iterable[str], given: Mapping[str, float] | None,
                        ) -> tuple[dict[str, float], list[str]]:
    """``({net: volts}, [names that match no net])``.

    A name is a net's full name, or its last part (``VBAT`` for ``/power/VBAT``,
    on every sheet that has one). A full name wins over a last part. Raises
    ``ValueError`` for a value that is no finite number. A ``[min, max]`` pair counts
    as its maximum.
    """
    if not given:
        return {}, []
    volts = {name: _volts(name, v) for name, v in given.items()}
    nets = list(net_names)
    by_bare: dict[str, list[str]] = {}
    for net in nets:
        by_bare.setdefault(_bare(net), []).append(net)
    exact = {name for name in volts if name in set(nets)}
    unmatched = [name for name in volts if name not in exact and name not in by_bare]
    applied = {net: v for name, v in volts.items() if name not in exact
               for net in by_bare.get(name, [])}
    applied.update({name: volts[name] for name in exact})
    return dict(sorted(applied.items())), unmatched


def rail_voltage_report(net_names: Iterable[str], given: Mapping[str, float] | None) -> dict:
    """What became of the caller's voltages, for a tool's result: empty when
    none were given, else ``{"rail_voltages": {"applied", "unmatched"}}``."""
    if not given:
        return {}
    applied, unmatched = match_rail_voltages(net_names, given)
    return {"rail_voltages": {"applied": applied, "unmatched": unmatched}}
