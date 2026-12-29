"""What a regulator can do, for :mod:`.rail_budget`: stated by the caller, or read from
the part's datasheet table (``kicad_mcp.electrical_characteristics/1``).

A table often has several rows for one quantity, and which one applies cannot always be
told. So a figure is a :class:`Span`: ``low`` and ``high`` over the rows that may apply. A
check passes only against the worse end and is a finding only against the better one.
A typical value proves nothing and is left out, except for efficiency and thermal
resistance, which datasheets print no other way.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from silkrein.analysis.analysis.pin_voltage import _part_names
from silkrein.authoring.authoring.power_synth_policy import PACKAGE_THERMAL_TABLE
from silkrein.authoring.authoring.rail_budget_loads import TOPOLOGIES
from silkrein.parts.extraction import electrical_characteristics as EC
from silkrein.parts.footprints.triage_conditions import Given, read_conditions

#: Numbers a caller may state for a regulator, and the datasheet quantity of each
NUMBERS = {
    "i_out_max_a": "output_current",
    "dropout_v": "dropout_voltage",
    "on_resistance_ohm": "on_resistance",
    "efficiency": "efficiency_pct",
    "quiescent_a": "quiescent_current",
    "theta_ja_c_per_w": "theta_ja",
    "t_junction_max_c": None,
    "v_ref": "feedback_voltage",
}
FIELDS = (*NUMBERS, "topology", "input_rail")
_TYPICAL_COUNTS = frozenset({"efficiency", "theta_ja_c_per_w"})
_SCALE = {"efficiency": 0.01}


@dataclass(frozen=True)
class Span:
    """A figure between ``low`` and ``high``, either of them ``None`` when the source
    does not show it, and where it is from."""

    low: float | None
    high: float | None
    source: str

    def as_dict(self) -> dict:
        return {"low": self.low, "high": self.high, "source": self.source}


def number(name: str, value, *, zero: bool = False) -> float:
    """``value`` as a finite positive float (``zero`` allows 0), or ``ValueError``."""
    ok = (isinstance(value, (int, float)) and not isinstance(value, bool)
          and math.isfinite(value) and (value > 0 or (zero and value == 0)))
    if not ok:
        msg = f"{name} must be a number {'of at least' if zero else 'above'} 0, not {value!r}"
        raise ValueError(msg)
    return float(value)


def check_settings(settings: dict[str, dict], nets) -> dict[str, dict]:
    """The caller's ``regulators`` argument with every field checked."""
    out: dict[str, dict] = {}
    for ref, given in settings.items():
        if not isinstance(given, dict):
            msg = f"regulators[{ref!r}] must be an object of {', '.join(FIELDS)}"
            raise ValueError(msg)          # noqa: TRY004 - one error type for the caller
        if unknown := sorted(set(given) - set(FIELDS)):
            msg = f"regulators[{ref!r}]: unknown {', '.join(unknown)}; known: {', '.join(FIELDS)}"
            raise ValueError(msg)
        if given.get("topology", TOPOLOGIES[0]) not in TOPOLOGIES:
            msg = f"regulators[{ref!r}].topology must be one of {', '.join(TOPOLOGIES)}"
            raise ValueError(msg)
        if "input_rail" in given and given["input_rail"] not in nets:
            msg = f"regulators[{ref!r}].input_rail: no net {given['input_rail']!r}"
            raise ValueError(msg)
        out[ref] = {k: number(f"regulators[{ref!r}].{k}", v, zero=k in ("dropout_v", "quiescent_a"))
                    if k in NUMBERS else v for k, v in given.items()}
        if out[ref].get("efficiency", 1.0) > 1:
            msg = f"regulators[{ref!r}].efficiency is a fraction, at most 1"
            raise ValueError(msg)
    return out


def _package_theta(footprint: str | None) -> Span | None:
    """The forward synthesis' typical thermal resistance for this footprint's package."""
    name = (footprint or "").rpartition(":")[2].upper()
    for package, theta in PACKAGE_THERMAL_TABLE:
        if re.match(rf"{re.escape(package)}(?!\d)", name):
            return Span(theta, theta, f"typical for {package} (power synthesis table)")
    return None


def _covers(given: Given, vout: float) -> bool:
    """May a row measured under ``given`` hold at this output voltage?"""
    if "vout" not in given.spans:
        return True
    low, high = given.spans["vout"]
    return (low <= vout <= high and not (vout == low and ("vout", 0) in given.strict)
            and not (vout == high and ("vout", 1) in given.strict))


class Limits:
    """The figures of one regulator."""

    def __init__(self, comp: dict, stated: dict, tables: list[EC.ECTable]):
        self.comp, self.stated = comp, stated
        found = EC.match_tables(_part_names(comp), tables)
        self.table, self.how = found[0] if found else (None, None)

    def _source(self) -> str:
        t = self.table
        return (f"datasheet table {t.mpn}" + ("" if t.reviewed else ", not reviewed")
                + ("" if self.how == "exact" else f", matched by {self.how}"))

    def _rows(self, name: str, vout: float | None) -> list[tuple[dict, dict]]:
        """``(row, its condition spans)`` of ``name``, without the rows measured at
        another output voltage."""
        if self.table is None or NUMBERS[name] is None:
            return []
        rows = [(r, read_conditions(r.get("conditions"), r.get("measured_at")))
                for r in self.table.parameters if r["quantity"] == NUMBERS[name]]
        return [(r, g.spans) for r, g in rows if vout is None or _covers(g, vout)]

    @staticmethod
    def _values(row: dict, *, typical: bool) -> list[float]:
        got = [row["min"], row["max"], *([row["typ"]] if typical else [])]
        out = [EC.row_quantity(v, row["unit"]) for v in got if v is not None]
        return [q.value for q in out if q is not None]

    def get(self, name: str, vout: float | None = None) -> Span | None:
        """The span of ``name``: stated, else from the table, else (thermal resistance
        only) from the package."""
        if name in self.stated:
            return Span(self.stated[name], self.stated[name], "stated")
        scale = _SCALE.get(name, 1.0)
        values = [v * scale for r, _s in self._rows(name, vout)
                  for v in self._values(r, typical=name in _TYPICAL_COUNTS)]
        if values:
            return Span(min(values), max(values), self._source())
        return _package_theta(self.comp.get("footprint")) if name == "theta_ja_c_per_w" else None

    def reference(self) -> Span | None:
        """The voltage that the feedback pin is held at: stated, else the typical value of
        each row in the table (its middle where the row gives only limits). The spread of
        one row is the part's tolerance, not doubt about which divider is right."""
        if "v_ref" in self.stated:
            return self.get("v_ref")
        values = []
        for row, _spans in self._rows("v_ref", None):
            both = None not in (row["min"], row["max"])
            nominal = row["typ"] if row["typ"] is not None else (
                (row["min"] + row["max"]) / 2 if both else None)
            volts = None if nominal is None else EC.row_quantity(nominal, row["unit"])
            if volts is not None and volts.value > 0:
                values.append(volts.value)
        return Span(min(values), max(values), self._source()) if values else None

    def dropout(self, vout: float | None, load: float) -> Span | None:
        """The dropout at ``load``. It grows with the load, so a row measured at no less
        bounds it from above (``high``) and one at no more from below (``low``). A row
        that does not say its load does neither."""
        if "dropout_v" in self.stated:
            return self.get("dropout_v")
        above, below = [], []
        for row, spans in self._rows("dropout_v", vout):
            values = self._values(row, typical=False)
            if not values or "iout" not in spans:
                continue
            if spans["iout"][0] >= load:
                above.append(max(values))
            if spans["iout"][1] <= load:
                below.append(min(values))
        if not above and not below:
            return None
        return Span(min(below) if below else None, max(above) if above else None, self._source())


__all__ = ["FIELDS", "NUMBERS", "Limits", "Span", "check_settings", "number"]
