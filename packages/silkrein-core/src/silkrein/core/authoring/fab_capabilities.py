"""What a manufacturer publishes, kept apart from what a build emits.

A capability has up to two values. ``published`` is what the manufacturer says it
can make, with the page it was read from and the day it was read.
``design_default`` is what a new board is built to, stated where this project is
deliberately more careful than the manufacturer. Each reader takes one side:

* **published** — "can this fab make it": :func:`fab_floor`, used by
  ``validate_against_fab`` (spec and board file), by the assembly package check,
  by the panel limits, and by the bound under which a spec's own ``min_*`` rule
  may not go.
* **design_default** — what is written into a project: the plain attributes of
  :class:`~.board_spec_profiles.FabProfile` (``min_track_width_mm`` and the rest).

The values are read from ``fab_data/*.toml`` by :mod:`.fab_profile_data`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

#: A published figure older than this gets a warning. JLCPCB changed its page
#: several times in 2025-26, so half a year is long enough to have missed one.
MAX_AGE_DAYS = 180

#: Dimensions where a SMALLER number is the more capable fab, so a design default
#: under the published figure asks for more than the fab offers.
_SMALLER_IS_FINER = "min_"


@dataclass(frozen=True)
class Capability:
    """One figure: its two values, and where the published one comes from."""
    name: str
    unit: str | None = None
    published: Any = None
    design_default: Any = None
    source_url: str | None = None
    source_title: str | None = None
    #: The day the page was read; ``None`` when nobody recorded it.
    read: date | None = None
    quote: str | None = None
    applies_to: str | None = None
    #: Other published values of the same figure, ``({value, applies_to}, ...)``.
    options: tuple[dict, ...] = ()
    note: str | None = None
    #: Why there is no source, for a published figure without one.
    basis: str | None = None

    def to_dict(self) -> dict:
        """The stated fields only, JSON-ready."""
        out = {k: v for k, v in vars(self).items() if v not in (None, ()) and k != "name"}
        if self.read is not None:
            out["read"] = self.read.isoformat()
        return {k: [dict(o) if isinstance(o, dict) else o for o in v]
                if isinstance(v, tuple) else v for k, v in out.items()}


@dataclass(frozen=True)
class FabCapabilities:
    """Every figure of one profile, by capability name."""
    manufacturer: str
    data_file: str
    built_in: bool = True
    entries: dict[str, Capability] = field(default_factory=dict)

    def published(self, name: str) -> Any:
        cap = self.entries.get(name)
        return None if cap is None else cap.published


def published(profile, name: str) -> Any:
    """The published figure ``name`` of ``profile``, or ``None``."""
    caps = profile.capabilities
    return None if caps is None else caps.published(name)


def is_stated(profile, name: str) -> bool:
    """Does ``profile``'s file give the figure ``name``? Where not, its attribute of that
    name is the dataclass default, which no manufacturer said."""
    return profile.capabilities is not None and name in profile.capabilities.entries


def fab_floor(profile, name: str) -> Any:
    """What the fab can make: the published figure, else the value a build uses."""
    value = published(profile, name)
    return getattr(profile, name) if value is None else value


#: The break method a published panel figure is for (JLCPCB states the break tab for
#: mouse bites and the largest panel for V-cut). Another method keeps the profile's own.
_PANEL_METHOD = {"min_panel_tab_mm": "mouse_bites", "max_panel_size_mm": "v_score"}


def panel_limit(profile, name: str, break_method: str) -> Any:
    """:func:`fab_floor` for a panel figure, where it applies to ``break_method``."""
    return (fab_floor(profile, name) if _PANEL_METHOD[name] == break_method
            else getattr(profile, name))


def rule_floor(profile, name: str, rule: float) -> float:
    """The smallest value a net class may take: the board's own resolved ``rule``,
    but never under what the fab makes."""
    return max(rule, fab_floor(profile, name))


def sourced_floor(profile, name: str, rule: float) -> tuple[float, str]:
    """:func:`rule_floor` and where it comes from: the board's own rule when the
    spec moved it off the profile's, else the profile."""
    value = rule_floor(profile, name, rule)
    if value == rule != getattr(profile, name):
        return value, f"board.design_rules.{name}"
    return value, f"fab profile {profile.key} {name}"


def published_figures(profile) -> dict[str, Any]:
    """``{name: value}`` of every published figure."""
    caps = profile.capabilities
    if caps is None:
        return {}
    return {n: list(c.published) if isinstance(c.published, tuple) else c.published
            for n, c in sorted(caps.entries.items()) if c.published is not None}


def looser_than_published(profile) -> list[dict]:
    """Minimums a build may go under although the fab states a larger one, as
    ``{name, design_default, published}``."""
    caps = profile.capabilities
    out = []
    for name, cap in sorted((caps.entries if caps else {}).items()):
        pub, own = cap.published, cap.design_default
        numeric = all(isinstance(v, (int, float)) and not isinstance(v, bool)
                      for v in (pub, own))
        if name.startswith(_SMALLER_IS_FINER) and numeric and own < pub - 1e-9:
            out.append({"name": name, "design_default": own, "published": pub})
    return out


def today() -> date:
    """The current UTC date (a function, so that a test can fix it)."""
    return datetime.now(timezone.utc).date()


def reading_age(read: date | str) -> dict:
    """``{read, age_days, max_age_days, stale}`` of one page reading."""
    day = date.fromisoformat(read) if isinstance(read, str) else read
    age = (today() - day).days
    return {"read": day.isoformat(), "age_days": age, "max_age_days": MAX_AGE_DAYS,
            "stale": age > MAX_AGE_DAYS}


def data_age(profile) -> dict | None:
    """How old ``profile``'s published figures are; ``None`` when it has none.

    ``read_oldest`` / ``read_newest`` are the days the pages were read,
    ``age_days`` counts from the oldest. ``undated`` lists figures whose page is
    known and whose day is not, ``unsourced`` those with no page. ``warning`` is a
    sentence when the oldest is past ``max_age_days`` or something is undated."""
    caps = profile.capabilities
    stated = [c for c in (caps.entries.values() if caps else ()) if c.published is not None]
    if not stated:
        return None
    dates = sorted(c.read for c in stated if c.read is not None)
    undated = sorted(c.name for c in stated if c.source_url and c.read is None)
    unsourced = sorted(c.name for c in stated if not c.source_url)
    age = (today() - dates[0]).days if dates else None
    out = {
        "manufacturer": caps.manufacturer, "data_file": caps.data_file,
        "read_oldest": dates[0].isoformat() if dates else None,
        "read_newest": dates[-1].isoformat() if dates else None,
        "age_days": age, "max_age_days": MAX_AGE_DAYS,
        "stale": None if age is None else age > MAX_AGE_DAYS,
        "undated": undated, "unsourced": unsourced,
    }
    out["warning"] = _age_warning(profile.key, out)
    return out


def _age_warning(key: str, age: dict) -> str | None:
    parts = []
    if age["stale"]:
        parts.append(f"the oldest was read {age['age_days']} days ago "
                     f"({age['read_oldest']}), past the {MAX_AGE_DAYS} days this check allows")
    if age["undated"]:
        parts.append(f"{len(age['undated'])} have no recorded reading date")
    if not parts:
        return None
    return (f"{key}'s published figures may be out of date: {'; '.join(parts)}. "
            f"Compare them with the manufacturer's page before ordering")


def age_finding(profile) -> tuple[dict | None, list[dict]]:
    """``(data_age, warnings)`` for a ``validate_against_fab`` result."""
    age = data_age(profile)
    if age is None or age["warning"] is None:
        return age, []
    return age, [{"rule": "fab data age", "severity": "warning",
                  "requested": age["age_days"], "minimum": None,
                  "message": age["warning"]}]
