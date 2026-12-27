"""Input data model: :class:`PDNSink` and :class:`PDNLoad`.

Split out of :mod:`pdn` (SR-1666); re-exported there.
"""
from __future__ import annotations

from dataclasses import dataclass

from silkrein.core.inputs import InputError, a_dict, as_number, number, refuse_unknown

# --- input / output data model ---------------------------------------------

_LOAD_KEYS = ("net", "source", "sinks", "rail_voltage_v", "max_drop_pct", "return_net")
_LOAD = ("{'net': 'VOUT', 'source': {'ref': 'U1', 'pad': '5'}, "
         "'sinks': [{'ref': 'J2', 'pad': '1', 'current_a': 0.5}]}")
_SINK = "{'ref': 'J2', 'pad': '1', 'current_a': 0.5}"


def rail_volts(value, what: str) -> float:
    """The magnitude of a rail's voltage: a drop is a share of it whichever its sign."""
    volts = abs(number(value, what, unit="V"))
    return number(volts, what, above=0, unit="V", why="the drop is judged as a share of it")


@dataclass
class PDNSink:
    """Current sink on the net: `{ref}.{pad}` pulling ``current_a`` amps, returned
    through ``return_pad`` when the load names a return net."""
    ref: str
    pad: str
    current_a: float
    return_pad: str = ""

    @classmethod
    def from_dict(cls, obj: dict, what: str) -> PDNSink:
        a_dict(obj, what, _SINK)
        refuse_unknown(obj, ("ref", "pad", "current_a", "return_pad"), what)
        if obj.get("ref") is None or obj.get("pad") is None:
            msg = f"{what} needs 'ref' and 'pad': the pad that draws the current"
            raise InputError(msg)
        return cls(ref=obj["ref"], pad=str(obj["pad"]), current_a=number(
            as_number(obj.get("current_a")), f"{what}.current_a", above=0, unit="A",
            why="give the current the pad draws, in amps"),
            return_pad=str(obj.get("return_pad") or ""))


@dataclass
class PDNLoad:
    """One net's full source→sinks current declaration.

    ``source_ref`` / ``source_pad`` are optional. When empty, the analyzer
    auto-resolves the source from Phase 12a's regulator tree: the regulator
    output pin that produces this rail, the rail's pad of a converter's
    inductor, or (for external rails) the first connector-ref (``J*``) pad on
    the rail that is no sink.

    ``return_net`` (#860) is the net the current goes back on: its drop then counts
    against the budget too.

    ``rail_voltage_v`` ``None`` is "not stated": the analyzer reads it off the
    project or the net's name, and gives no verdict where neither says it (#845).
    """
    net: str
    sinks: list[PDNSink]
    source_ref: str = ""
    source_pad: str = ""
    rail_voltage_v: float | None = None
    max_drop_pct: float = 5.0
    return_net: str = ""
    source_return_pad: str = ""

    @classmethod
    def from_dict(cls, obj: dict, what: str = "load") -> PDNLoad:
        """The load a caller described, or an :class:`InputError` that names what no load
        can have: a current that is not above 0, an unknown key (#845)."""
        a_dict(obj, what, _LOAD)
        refuse_unknown(obj, _LOAD_KEYS, what)
        if not obj.get("net"):
            msg = f"{what} needs a 'net', e.g. {_LOAD}"
            raise InputError(msg)
        source = a_dict(obj.get("source") or {}, f"{what}.source", "{'ref': 'U1', 'pad': '5'}")
        refuse_unknown(source, ("ref", "pad", "return_pad"), f"{what}.source")
        sinks = obj.get("sinks") or []
        if not isinstance(sinks, (list, tuple)):
            msg = f"{what}.sinks must be a list, e.g. [{_SINK}], got {sinks!r}"
            raise InputError(msg)
        volts, drop = obj.get("rail_voltage_v"), obj.get("max_drop_pct", 5.0)
        return cls(
            net=obj["net"],
            source_ref=str(source.get("ref", "")),
            source_pad=str(source.get("pad", "")),
            sinks=[PDNSink.from_dict(s, f"{what}.sinks[{i}]") for i, s in enumerate(sinks)],
            rail_voltage_v=(None if volts is None
                            else rail_volts(as_number(volts), f"{what}.rail_voltage_v")),
            max_drop_pct=drop_pct(as_number(drop), f"{what}.max_drop_pct"),
            return_net=str(obj.get("return_net") or ""),
            source_return_pad=str(source.get("return_pad") or ""),
        )


def drop_pct(value, what: str = "max_drop_pct") -> float:
    """The drop a rail may have, in percent of its voltage."""
    return number(value, what, hi=100, above=0, unit="%", why="percent of the rail's voltage")
