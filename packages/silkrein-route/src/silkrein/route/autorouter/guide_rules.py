"""The track width and clearance a Route Guide is routed at.

The router takes both from the net class of the board's ``.kicad_pro``. A guide
sized for other figures is too narrow or too wide, so by default the guide reads
the class of its nets; a figure the caller names goes to the router as a net class
of the routing intent.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from silkrein.core.kicad_files import read_project

from ..intent import NetClassIntent
from .route_verdict import _class_of

#: Used only where neither the caller nor the board's project names a figure.
FALLBACK_TRACK_MM = 0.2
FALLBACK_CLEARANCE_MM = 0.15


@dataclass(frozen=True)
class GuideRules:
    """``track_mm`` and ``clearance_mm`` size the guide (the largest of its nets),
    ``net_classes`` carry a figure the caller named, ``nets`` are the board's own
    spellings (a name the board does not have is kept as given). Freerouting holds a
    keep-out at the Default class's clearance where that is larger, so a hard corridor
    is sized with ``wall_clearance_mm``."""

    track_mm: float
    clearance_mm: float
    wall_clearance_mm: float
    nets: tuple[str, ...] = ()
    net_classes: tuple[NetClassIntent, ...] = ()
    source: dict[str, str] = field(default_factory=dict)


def _number(cls: dict, key: str) -> float | None:
    value = cls.get(key)
    return float(value) if isinstance(value, int | float) and value > 0 else None


def _project_settings(pcb_path: Path | str) -> dict:
    try:
        doc = read_project(Path(pcb_path).with_suffix(".kicad_pro"))
        settings = doc["net_settings"]
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    return settings if isinstance(settings, dict) else {}


def _board_spelling(pcb_path: Path | str, nets) -> tuple[str, ...]:
    from silkrein.core.analysis.net_lookup import resolve_net

    from ..intent_route import board_net_names
    try:
        names = board_net_names(Path(pcb_path).read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return tuple(nets)
    return tuple(resolve_net(n, names) or n for n in nets)


def _largest(given: float | None, classes: list[dict], key: str,
             fallback: float) -> tuple[float, str]:
    if given is not None:
        return float(given), "argument"
    values = [v for c in classes if (v := _number(c, key)) is not None]
    return (max(values), "net class") if values else (fallback, "fallback")


def _intent_class(name: str, cls: dict, nets: list[str], track_mm: float | None,
                  clearance_mm: float | None) -> NetClassIntent:
    """The board class ``name`` for ``nets``, with the figures the caller named."""
    return NetClassIntent(
        name=f"routeGuide_{name}", nets=tuple(nets),
        track_width_mm=track_mm if track_mm is not None else _number(cls, "track_width"),
        clearance_mm=clearance_mm if clearance_mm is not None else _number(cls, "clearance"),
        via_diameter_mm=_number(cls, "via_diameter"), via_drill_mm=_number(cls, "via_drill"))


def guide_rules(pcb_path: Path | str, nets, *, track_mm: float | None = None,
                clearance_mm: float | None = None) -> GuideRules:
    """Read the rules ``nets`` are routed at on ``pcb_path``; never raises on a bad board."""
    for label, value in (("track_mm", track_mm), ("clearance_mm", clearance_mm)):
        if value is not None and float(value) <= 0:
            msg = f"{label} must be positive"
            raise ValueError(msg)
    settings = _project_settings(pcb_path)
    classes = {c["name"]: c for c in settings.get("classes") or []
               if isinstance(c, dict) and c.get("name")}
    patterns = [(str(p["pattern"]), str(p["netclass"]))
                for p in settings.get("netclass_patterns") or []
                if isinstance(p, dict) and p.get("pattern") and p.get("netclass")]
    assigned = settings.get("netclass_assignments")
    assigned = assigned if isinstance(assigned, dict) else {}
    names = _board_spelling(pcb_path, nets)
    members: dict[str, list[str]] = {}
    for net in dict.fromkeys(names):
        members.setdefault(_class_of(net, patterns, assigned), []).append(net)
    default = classes.get("Default", {})
    used = [classes.get(name, default) for name in members] or [default]
    track, track_from = _largest(track_mm, used, "track_width", FALLBACK_TRACK_MM)
    clearance, clearance_from = _largest(clearance_mm, used, "clearance", FALLBACK_CLEARANCE_MM)
    named = track_mm is not None or clearance_mm is not None
    return GuideRules(
        track, clearance, max(clearance, _number(default, "clearance") or 0.0), names,
        tuple(_intent_class(name, classes.get(name, default), group, track_mm, clearance_mm)
              for name, group in members.items()) if named else (),
        {"track_mm": track_from, "clearance_mm": clearance_from})
