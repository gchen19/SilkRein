"""Input data model: :class:`PDNSink` and :class:`PDNLoad`.

Split out of :mod:`pdn` (SR-1666); re-exported there.
"""
from __future__ import annotations

from dataclasses import dataclass

# --- input / output data model ---------------------------------------------


@dataclass
class PDNSink:
    """Current sink on the net: `{ref}.{pad}` pulling ``current_a`` amps, returned
    through ``return_pad`` when the load names a return net."""
    ref: str
    pad: str
    current_a: float
    return_pad: str = ""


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
    """
    net: str
    sinks: list[PDNSink]
    source_ref: str = ""
    source_pad: str = ""
    rail_voltage_v: float = 3.3
    max_drop_pct: float = 5.0
    return_net: str = ""
    source_return_pad: str = ""

    @classmethod
    def from_dict(cls, obj: dict) -> "PDNLoad":
        source = obj.get("source") or {}
        return cls(
            net=obj["net"],
            source_ref=str(source.get("ref", "")),
            source_pad=str(source.get("pad", "")),
            sinks=[
                PDNSink(
                    ref=s["ref"], pad=str(s["pad"]),
                    current_a=float(s["current_a"]),
                    return_pad=str(s.get("return_pad") or ""),
                )
                for s in obj.get("sinks", [])
            ],
            rail_voltage_v=float(obj.get("rail_voltage_v", 3.3)),
            max_drop_pct=float(obj.get("max_drop_pct", 5.0)),
            return_net=str(obj.get("return_net") or ""),
            source_return_pad=str(source.get("return_pad") or ""),
        )
