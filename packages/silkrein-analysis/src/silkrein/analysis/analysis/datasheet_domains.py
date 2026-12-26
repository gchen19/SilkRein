"""Which supply a pin's logic level follows, read from a datasheet table (#464).

:mod:`.supply_domains` resolves a part's I/O domain from its supply-pin NAMES.
A ``kicad_mcp.pin_limits/1`` table may say it outright, per pin, in
``io_supply``: the part's own supply pin (``"VDD2"``), or ``"none"`` for a pin
whose level follows no supply of the part — an input with a fixed threshold,
an open-drain output, an analog pin.

Only ``io_supply`` decides. A limit stated against a supply (``VIN + 0.3 V``)
says where the pin's clamp is, not what level it swings to or switches at, so
it is never read as a domain; neither is a plain voltage number.
"""
from __future__ import annotations

from pathlib import Path
from typing import NamedTuple

from silkrein.analysis.analysis.graph import NetGraph
from silkrein.analysis.analysis.pin_voltage import (
    _limit_for_pin,
    _limit_tables,
    _part_names,
    _supply_voltage,
    table_notes,
)
from silkrein.core.pin_limits import (
    NO_SUPPLY,
    TABLES,
    match_table,
    name_tokens,
    resolve_bound,
)


class PinDomain(NamedTuple):
    """``rails`` (``{voltage_v: rail}``) for a pin that follows a supply; empty
    for one that follows none, with ``v_max`` its rated maximum if known."""

    rails: dict[float, str]
    v_max: float | None = None


def _bare_name(name: str | None, pin: str) -> str:
    """The pin's name without the ``_<pin number>`` kicad-cli appends."""
    return (name or "").removesuffix(f"_{pin}")


def _names_by_ref(graph: NetGraph) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for nodes in graph.nets.values():
        for n in nodes:
            pin = str(n["pin"])
            out.setdefault(n["ref"], {})[pin] = _bare_name(n.get("pinfunction"), pin)
    return out


def _supply_rails(graph: NetGraph, ref: str, names: dict[str, str],
                  supply: str) -> dict[float, str]:
    """``{voltage_v: rail}`` of every pin of ``ref`` named ``supply``."""
    want = name_tokens(supply)
    out: dict[float, str] = {}
    for pin, name in names.items():
        net = graph.net_of(ref, pin) if name_tokens(name) & want else None
        tags = graph.net_tags.get(net) if net else None
        if tags is not None and tags.voltage_nominal_v is not None:
            out.setdefault(tags.voltage_nominal_v, net)
    return out


def _rated_max(graph: NetGraph, ref: str, names: dict[str, str],
               limit: dict) -> float | None:
    """The recommended maximum, else the absolute one, in volts."""
    for table in reversed(TABLES):
        bound = (limit.get(table) or {}).get("max")
        volts = (_supply_voltage(graph, ref, names, bound["ref"])
                 if isinstance(bound, dict) else None)
        got = resolve_bound(bound, volts)
        if got is not None:
            return got
    return None


def datasheet_domains(graph: NetGraph, pin_limits=None, pin_limits_dir=None, *, exclude=(),
                      ) -> tuple[dict[tuple[str, str], PinDomain], dict]:
    """``({(ref, pin): PinDomain}, report)`` for every pin a table decides, on
    the parts not in ``exclude``. Both are empty when no table is asked for.

    ``report`` is ``{datasheet_pins, datasheet_skipped, datasheet_problems,
    datasheet_warnings}``: the pins decided and by which table, those whose named
    supply has no rail of known voltage (they keep the domain read from names), the
    files that could not be used, and the tables that decided nothing because no part
    is known to be theirs (#695)."""
    if pin_limits is None and pin_limits_dir is None:
        return {}, {}
    tables, problems = _limit_tables(pin_limits, pin_limits_dir)
    if pin_limits_dir is not None and not Path(pin_limits_dir).is_dir():
        problems.append("pin_limits_dir is not a directory; no table was read from it")
    used: list[dict] = []
    skipped: list[dict] = []
    out: dict[tuple[str, str], PinDomain] = {}
    for ref, names in _names_by_ref(graph).items():
        hit = match_table(_part_names(graph.components.get(ref) or {}), tables)
        if hit is None or ref in exclude:
            continue
        table, how = hit
        for pin, name in names.items():
            limit = _limit_for_pin(table, name, pin)
            supply = (limit or {}).get("io_supply")
            if supply is None:
                continue
            if supply == NO_SUPPLY:
                dom = PinDomain({}, _rated_max(graph, ref, names, limit))
            else:
                dom = PinDomain(_supply_rails(graph, ref, names, supply))
                if not dom.rails:
                    skipped.append({"ref": ref, "pin": pin, "io_supply": supply,
                                    "reason": "no pin of that name on a rail of known voltage"})
                    continue
            out[(ref, pin)] = dom
            used.append({"ref": ref, "pin": pin, "io_supply": supply, "mpn": table.mpn,
                         "match": how, "reviewed": table.reviewed})
    return out, {"datasheet_pins": used, "datasheet_skipped": skipped,
                 "datasheet_problems": problems,
                 "datasheet_warnings": table_notes(graph, tables)}


def unsupplied_candidates(v_max: float | None, others: list[dict[float, str]],
                          by_name: dict[float, str] | None) -> dict[float, str] | None:
    """What a pin that follows no supply adds to a net's comparison, given the
    other endpoints' candidates; ``None`` when it adds nothing.

    It adds nothing when every level the net can carry is within its rating.
    Above the rating it accepts the levels up to ``v_max`` and no more. With
    no rating known, the domain read from the part's names stays."""
    if not others:
        return None
    if v_max is None:
        return by_name
    levels = {v: rail for cands in others for v, rail in cands.items()}
    if max(levels) <= v_max + 1e-9:
        return None
    return {**{v: r for v, r in levels.items() if v < v_max}, v_max: "(rated maximum)"}
