"""Per-part electrical RATINGS (SR-764) — what the component is allowed to take.

``check_pin_voltage_tolerance`` (Phase 13b) answers "is this *interconnect*
level legal?". Nothing answered "is this *component* operated inside its own
ratings, with margin?" — the classic silently-wrong-until-temperature class, and
the input a design review (or an IEC 60601 single-fault analysis) actually
starts from.

This module is the declaration side: a ``ratings`` block on a part carries the
numbers the datasheet states. :mod:`kicad_mcp.analysis.derating` is the checker.

Design notes, learned from :class:`~kicad_mcp.authoring.isolation.BarrierRating`:

* **Undeclared is never "fine".** Every field defaults to ``None``, and the
  checker reports a part with no usable rating as ``unassessed`` — it is never
  silently counted as a pass. A derating report whose clean bill of health comes
  from missing data is worse than no report.
* **Parse strictly.** A typo'd unit ("100mW" in a field documented as watts)
  that silently becomes 100 W would invert every finding, so values must be
  numbers and must be positive.
* **Dielectric matters more than the number.** A 10 µF 0603 X5R at 80 % of its
  rated voltage can measure ~3 µF. Class-II ceramics (X5R/X7R/Y5V/Z5U) lose
  capacitance with DC bias; class-I (C0G/NP0) and non-ceramics do not. The
  ``dielectric`` string is what tells the checker which physics applies.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Class-II ceramic dielectrics: high volumetric efficiency, strongly DC-bias
# dependent. Class-I (C0G/NP0) is stable and is deliberately NOT in this set.
CLASS_II_DIELECTRICS: frozenset[str] = frozenset({
    "X5R", "X7R", "X6S", "X7S", "X7T", "X8R", "Y5V", "Z5U", "X5S",
})
CLASS_I_DIELECTRICS: frozenset[str] = frozenset({"C0G", "NP0", "U2J"})


@dataclass(frozen=True)
class PartRatings:
    """A part's declared ratings. Every field optional; every field reported.

    * ``voltage_v`` — rated working voltage (a cap's WVDC, a MOSFET's V_DS, a
      resistor's maximum working voltage).
    * ``power_w`` — rated power dissipation at the datasheet's reference
      temperature (a resistor's 1/16 W, a package's P_D).
    * ``current_a`` — rated continuous current.
    * ``tolerance_pct`` — the component-value tolerance, ± percent. Feeds the
      feedback-divider worst-case stack.
    * ``dielectric`` — ceramic dielectric code (``"X7R"``, ``"C0G"``). Selects
      the DC-bias model; see :data:`CLASS_II_DIELECTRICS`.
    * ``temp_max_c`` — maximum operating temperature.
    """
    voltage_v: float | None = None
    power_w: float | None = None
    current_a: float | None = None
    tolerance_pct: float | None = None
    dielectric: str | None = None
    temp_max_c: float | None = None

    def is_empty(self) -> bool:
        return all(getattr(self, f) is None for f in
                   ("voltage_v", "power_w", "current_a", "tolerance_pct",
                    "dielectric", "temp_max_c"))


_NUMERIC_FIELDS = ("voltage_v", "power_w", "current_a", "tolerance_pct",
                   "temp_max_c")
_UNITS = {"voltage_v": "volts", "power_w": "watts", "current_a": "amps",
          "tolerance_pct": "percent", "temp_max_c": "degrees C"}


def parse_part_ratings(raw: object, *, ref: str,
                       part_index: int | None = None) -> PartRatings | None:
    """Parse a part's ``ratings`` block. ``None`` in ⇒ ``None`` out.

    Rejects unknown keys and non-positive magnitudes: a rating that silently
    reads 0 W or drops a misspelt key would make the checker report margin it
    never verified."""
    if raw is None:
        return None
    where = f"parts[{part_index}] ({ref!r}).ratings" if part_index is not None \
        else f"part {ref!r} ratings"
    if not isinstance(raw, dict):
        msg = f"{where} must be a dict, got {type(raw).__name__}"
        raise TypeError(msg)

    known = set(_NUMERIC_FIELDS) | {"dielectric"}
    unknown = sorted(set(raw) - known)
    if unknown:
        msg = (f"{where}: unknown key(s) {unknown} "
               f"(accepted: {sorted(known)})")
        raise ValueError(msg)

    vals: dict[str, Any] = {}
    for field_name in _NUMERIC_FIELDS:
        if raw.get(field_name) is None:
            continue
        try:
            v = float(raw[field_name])
        except (TypeError, ValueError):
            msg = (f"{where}.{field_name} must be a number "
                   f"({_UNITS[field_name]}), got {raw[field_name]!r}")
            raise ValueError(msg) from None
        # temp_max_c is the one field a negative value is physical for
        # (a cold-rated part); the rest are magnitudes.
        if v <= 0 and field_name != "temp_max_c":
            msg = f"{where}.{field_name} must be > 0, got {v}"
            raise ValueError(msg)
        vals[field_name] = v

    diel = raw.get("dielectric")
    if diel is not None:
        diel = str(diel).upper().strip()
        if diel not in CLASS_II_DIELECTRICS | CLASS_I_DIELECTRICS:
            msg = (f"{where}.dielectric {diel!r} is not a recognised ceramic "
                   f"code (class II: {sorted(CLASS_II_DIELECTRICS)}; "
                   f"class I: {sorted(CLASS_I_DIELECTRICS)})")
            raise ValueError(msg)
        vals["dielectric"] = diel

    return PartRatings(**vals)


__all__ = [
    "CLASS_II_DIELECTRICS",
    "CLASS_I_DIELECTRICS",
    "PartRatings",
    "parse_part_ratings",
]
