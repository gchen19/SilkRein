"""Input data model: :class:`PDNSink` and :class:`PDNLoad`.

Split out of :mod:`pdn` (SR-1666); re-exported there.
"""
from __future__ import annotations

from dataclasses import dataclass

# --- input / output data model ---------------------------------------------


@dataclass
class PDNSink:
    """Current sink on the net: `{ref}.{pad}` pulling ``current_a`` amps."""
    ref: str
    pad: str
    current_a: float


@dataclass
class PDNLoad:
    """One net's full source→sinks current declaration.

    ``source_ref`` / ``source_pad`` are optional. When empty, the analyzer
    auto-resolves the source from Phase 12a's regulator tree: the regulator
    output pin that produces this rail, the rail's pad of a converter's
    inductor, or (for external rails) the first connector-ref (``J*``) pad on
    the rail that is no sink.
    """
    net: str
    sinks: list[PDNSink]
    source_ref: str = ""
    source_pad: str = ""
    rail_voltage_v: float = 3.3
    max_drop_pct: float = 5.0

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
                )
                for s in obj.get("sinks", [])
            ],
            rail_voltage_v=float(obj.get("rail_voltage_v", 3.3)),
            max_drop_pct=float(obj.get("max_drop_pct", 5.0)),
        )
