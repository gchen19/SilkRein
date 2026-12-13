"""Net-class definitions, the default class templates, and current-driven trace-width tiers.

Split out of :mod:`layout_rules` (SR-1682); re-exported there.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from silkroute.core.netclass_floors import NetClassFloors, clamp_netclass_to_floors  # noqa: F401

# --- class definitions -----------------------------------------------------

# KiCad stores netclass geometry as millimetres (float) for clearance/width
# fields and as integer mil-equivalents for schematic-side `wire_width`.
# These defaults are picked for a generic 2–4 layer, 1 oz copper, 0.1 mm
# minimum feature process (JLCPCB standard). Agents can override any field
# by mutating the returned patch before applying.

@dataclass
class NetClassDefinition:
    """KiCad netclass geometry. All mm except ``wire_width`` / ``bus_width``.

    Mirrors the ``net_settings.classes[]`` schema KiCad 10 writes to
    ``.kicad_pro``. Omitted fields (``None``) fall back to KiCad's defaults
    when the patch is applied.
    """
    name: str
    clearance: float
    track_width: float
    via_diameter: float
    via_drill: float
    # Diff-pair geometry — set on any class the agent might pair up. Generic
    # clearance rules already honor these when present.
    diff_pair_gap: Optional[float] = None
    diff_pair_width: Optional[float] = None
    diff_pair_via_gap: Optional[float] = None
    # Microvias — rarely needed on the boards we emit, but KiCad wants them
    # non-zero if the class is used at all.
    microvia_diameter: float = 0.3
    microvia_drill: float = 0.1
    # Schematic-side cosmetics.
    wire_width: int = 6
    bus_width: int = 12
    line_style: int = 0
    # `priority` resolves ties when multiple patterns match a single net.
    # KiCad assigns the lowest-priority number as "highest priority." We
    # offset from the Default-class priority so explicit classes always win.
    priority: int = 10
    # Colors are display-only; agents can tint rails/signals to taste.
    pcb_color: str = "rgba(0, 0, 0, 0.000)"
    schematic_color: str = "rgba(0, 0, 0, 0.000)"

    def to_kicad_dict(self) -> dict:
        """Serialize into the ``classes[]`` entry shape KiCad 10 expects."""
        out: dict = {
            "name": self.name,
            "clearance": self.clearance,
            "track_width": self.track_width,
            "via_diameter": self.via_diameter,
            "via_drill": self.via_drill,
            "microvia_diameter": self.microvia_diameter,
            "microvia_drill": self.microvia_drill,
            "wire_width": self.wire_width,
            "bus_width": self.bus_width,
            "line_style": self.line_style,
            "priority": self.priority,
            "pcb_color": self.pcb_color,
            "schematic_color": self.schematic_color,
        }
        # KiCad requires all three diff-pair fields together or not at all;
        # if any are set, fill the others with the class's base track width.
        if any(v is not None for v in (
            self.diff_pair_gap, self.diff_pair_width, self.diff_pair_via_gap,
        )):
            out["diff_pair_gap"] = self.diff_pair_gap or self.clearance
            out["diff_pair_width"] = self.diff_pair_width or self.track_width
            out["diff_pair_via_gap"] = self.diff_pair_via_gap or self.clearance
        return out


# Class templates — agents can fetch and tune these before the patch is
# built. Priority numbers climb from HIGH_CURRENT_POWER (most specific) to
# SIGNAL_DEFAULT (broadest). Lower number = higher priority in KiCad.
HIGH_CURRENT_POWER_CLASS = NetClassDefinition(
    name="HighCurrent_Power",
    clearance=0.20,
    track_width=0.50,
    via_diameter=0.80,
    via_drill=0.40,
    priority=5,
)

POWER_CLASS = NetClassDefinition(
    name="Power",
    clearance=0.15,
    track_width=0.30,
    via_diameter=0.60,
    via_drill=0.30,
    priority=10,
)

GROUND_CLASS = NetClassDefinition(
    name="Ground",
    clearance=0.15,
    track_width=0.40,
    via_diameter=0.60,
    via_drill=0.30,
    priority=10,
)

DIFF_PAIR_USB_CLASS = NetClassDefinition(
    name="DiffPair_USB",
    clearance=0.15,
    track_width=0.20,
    via_diameter=0.45,
    via_drill=0.20,
    diff_pair_gap=0.15,
    diff_pair_width=0.20,
    diff_pair_via_gap=0.20,
    priority=8,
)

DIFF_PAIR_CLASS = NetClassDefinition(
    name="DiffPair",
    clearance=0.15,
    track_width=0.20,
    via_diameter=0.45,
    via_drill=0.20,
    diff_pair_gap=0.25,
    diff_pair_width=0.20,
    diff_pair_via_gap=0.25,
    priority=15,
)


def default_class_template() -> NetClassDefinition:
    """The baseline ``Default`` class KiCad creates for every project.

    Emitted unchanged when the patch is applied; this function exists so
    callers can tweak defaults before building a patch.
    """
    return NetClassDefinition(
        name="Default",
        clearance=0.15,
        track_width=0.20,
        via_diameter=0.60,
        via_drill=0.30,
        priority=2147483647,  # KiCad's sentinel — lowest possible priority
    )


# Rails we treat as "high current" by default. Anything battery-sourced or
# USB supply rails typically carry >500 mA in real designs; bumping their
# class buys some margin without the agent having to reason about loads.
_HIGH_CURRENT_RAIL_NAMES = {
    "+BATT", "VBAT", "+BAT", "BATT",
    "VBUS",
    "+VDC", "+VSYS",
    "+5V",
}


def _rail_is_high_current(name: str) -> bool:
    bare = name.rsplit("/", 1)[-1].upper()
    return bare in {n.upper() for n in _HIGH_CURRENT_RAIL_NAMES}


# --- Phase 16 B′.1: current-driven trace width -----------------------------
#
# The name list above is a coarse proxy: it widens battery/USB rails by NAME
# whatever they actually carry, and silently leaves a 5 A ``+VSOLAR_IN`` on the
# Default 0.20 mm track. When a net's *current* is known (explicit annotation),
# size its track from the IPC-2221 ampacity curve instead: the width that holds
# ΔT at/under a budget for that current. Same physics ``check_ampacity`` runs;
# here it runs forward to *set* the width. Per-net widths are bucketed into
# coarse tiers so nets that need the same width share one KiCad class (rather
# than emitting a class per net).

# Granularity for bucketing an ampacity-required width up to a shared class.
_WIDTH_TIER_MM = 0.05
# Current-derived classes carry a high-current clearance (a wide track is a
# power conductor) and out-prioritise the name-based classes.
_CURRENT_CLASS_CLEARANCE_MM = 0.20
_CURRENT_CLASS_PRIORITY = 4


def _width_tier(width_mm: float) -> float:
    """Round ``width_mm`` *up* to the nearest tier so the chosen class always
    meets (never undershoots) the ampacity requirement."""
    n = math.ceil(width_mm / _WIDTH_TIER_MM - 1e-9)
    return round(n * _WIDTH_TIER_MM, 4)


def _current_driven_class(tier_mm: float) -> NetClassDefinition:
    """A net class sized to a current-derived width tier. Via geometry scales
    with the track so a wide power trace gets a via that can carry it."""
    via_drill = max(0.30, round(min(tier_mm, 1.2) * 0.5, 2))
    via_diameter = round(via_drill + 0.30, 2)
    return NetClassDefinition(
        name=f"Current_{tier_mm:.2f}mm",
        clearance=_CURRENT_CLASS_CLEARANCE_MM,
        track_width=tier_mm,
        via_diameter=via_diameter,
        via_drill=via_drill,
        priority=_CURRENT_CLASS_PRIORITY,
    )


# --- SR-1895: no class below the fab floor -----------------------------------
#
# ``NetClassFloors`` and ``clamp_netclass_to_floors`` are core's since SR-3089
# (``silkroute.core.netclass_floors``): the router reads a project's classes
# against its floors too, and may not import analysis. Re-exported here.


def netclass_clamp_warnings(clamps: list[dict]) -> list[str]:
    """One human line per class that was clamped (or could not be)."""
    by_class: dict[str, list[dict]] = {}
    for c in clamps:
        by_class.setdefault(str(c["netclass"]), []).append(c)
    lines: list[str] = []
    for name, recs in by_class.items():
        source = recs[0].get("source")
        where = f" ({source})" if source else ""
        done = [f"{r['field']} {r['requested']:g} -> {r['clamped_to']:g} mm "
                f"({r['rule']})" for r in recs if r["clamped"]]
        kept = [f"{r['field']} {r['requested']:g} mm is below the "
                f"{r['floor']:g} mm floor ({r['rule']})"
                for r in recs if not r["clamped"]]
        if done:
            lines.append(
                f"net class {name!r} was below the fab floor{where} and was "
                f"clamped: " + "; ".join(done))
        if kept:
            lines.append(
                f"net class {name!r} is below the fab floor{where} and was "
                f"NOT clamped (impedance-solved width): " + "; ".join(kept))
    return lines
