"""1c. Requirement model: ``Constraint``, ``AvailabilityFloor``, ``PartRequirement``.

Split out of :mod:`triage` (SR-1683); re-exported there.
"""
from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field as dc_field
from typing import Any, Optional

from silkroute.parts.footprints.triage_units import (
    DEFAULT_TOLERANCE,
    Quantity,
    _resolve_unit,
)

# =============================================================================
# 1c. Requirement model
# =============================================================================

VALID_OPS = ("==", "<=", ">=", "range", "enum")


def _to_canonical(value: Any, unit: Optional[str]) -> Optional[Quantity]:
    """Convert a spec-side ``(value, unit)`` pair to a canonical Quantity."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not unit:
        return Quantity(float(value), "")
    resolved = _resolve_unit(str(unit))
    if resolved is None:
        return None
    canon, scale = resolved
    return Quantity(float(value) * scale, canon)


@dataclass
class Constraint:
    """One typed parametric constraint.

    ``value`` stays in the spec's own unit; :meth:`canonical` converts. For
    ``range`` the value is ``[lo, hi]``; for ``enum`` a list of allowed
    strings. ``tolerance`` is the relative marginal band for numeric ops.
    """

    field: str
    op: str
    value: Any
    unit: Optional[str] = None
    tolerance: float = DEFAULT_TOLERANCE

    def __post_init__(self) -> None:
        if self.op not in VALID_OPS:
            raise ValueError(
                f"constraint {self.field!r}: unknown op {self.op!r} "
                f"(valid: {', '.join(VALID_OPS)})"
            )
        if self.op == "range":
            try:
                lo, hi = self.value
            except (TypeError, ValueError):
                raise ValueError(
                    f"constraint {self.field!r}: range value must be [lo, hi], "
                    f"got {self.value!r}"
                ) from None
            self.value = [lo, hi]
        if self.op == "enum":
            if not isinstance(self.value, (list, tuple)) or not self.value:
                raise ValueError(
                    f"constraint {self.field!r}: enum value must be a non-empty "
                    f"list, got {self.value!r}"
                )
            self.value = [str(v) for v in self.value]

    # -- interchange ---------------------------------------------------------

    def to_dict(self) -> dict:
        d = {"field": self.field, "op": self.op, "value": self.value,
             "unit": self.unit}
        if self.tolerance != DEFAULT_TOLERANCE:
            d["tolerance"] = self.tolerance
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Constraint":
        if not isinstance(d, dict):
            raise ValueError(f"constraint must be a dict, got {type(d).__name__}")
        missing = [k for k in ("field", "op", "value") if k not in d]
        if missing:
            raise ValueError(f"constraint missing key(s): {', '.join(missing)}")
        return cls(
            field=str(d["field"]),
            op=str(d["op"]),
            value=d["value"],
            unit=d.get("unit"),
            tolerance=float(d.get("tolerance", DEFAULT_TOLERANCE)),
        )

    # -- display -------------------------------------------------------------

    def required_display(self) -> str:
        if self.op == "range":
            lo, hi = self.value
            u = self.unit or ""
            return f"{lo}..{hi} {u}".rstrip()
        if self.op == "enum":
            return " | ".join(self.value)
        u = self.unit or ""
        return f"{self.op} {self.value} {u}".rstrip()


@dataclass
class AvailabilityFloor:
    """Minimum sourcing bar: stock on hand + lifecycle + optional price cap.

    ``lifecycle`` is one of:
      * ``"active"`` — only Active meets; NRND/unknown are marginal;
        Obsolete-class statuses fail.
      * ``"active_or_nrnd"`` — Active *and* NRND both meet (NRND is
        explicitly acceptable here); unknown is marginal; Obsolete-class
        statuses still fail.
      * ``"any"`` — skip the lifecycle check.

    ``max_unit_price`` (when set) caps the candidate's ``unit_price``: over
    the cap fails with a ``price`` violation; a candidate with no price is
    marginal (missing data never silently passes).

    ``max_moq`` (when set) caps the candidate's minimum order quantity: a
    part you must buy 3000 of fails a ``max_moq: 10`` floor with a ``moq``
    violation. The candidate's MOQ is its ``minimum_order_quantity`` field
    (both distributor backends populate it from the live payload); when that
    is absent the smallest price-break quantity stands in (the ``supply.py``
    convention); when neither exists the check is marginal.
    """

    min_stock: int = 1
    lifecycle: str = "active"
    max_unit_price: Optional[float] = None
    max_moq: Optional[int] = None

    def to_dict(self) -> dict:
        d = {"min_stock": self.min_stock, "lifecycle": self.lifecycle}
        if self.max_unit_price is not None:
            d["max_unit_price"] = self.max_unit_price
        if self.max_moq is not None:
            d["max_moq"] = self.max_moq
        return d

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> Optional["AvailabilityFloor"]:
        if d is None:
            return None
        if not isinstance(d, dict):
            raise ValueError("availability must be a dict or null")
        mp = d.get("max_unit_price")
        mq = d.get("max_moq")
        return cls(
            min_stock=int(d.get("min_stock", 1)),
            lifecycle=str(d.get("lifecycle", "active")).lower(),
            max_unit_price=(float(mp) if mp is not None else None),
            max_moq=(int(mq) if mq is not None else None),
        )


@dataclass
class PartRequirement:
    """A structured part spec: class + constraints + package/availability floors.

    Interchange shape is documented in the module docstring; ``from_dict`` /
    ``to_dict`` round-trip it. Part classes are data (``CLASS_ATTRIBUTE_MAPS``
    keys: ldo / buck / mlcc / resistor / opamp / adc); each carries its own
    canonical fields (gain_bandwidth_hz, bits, sample_rate_hz, ...) — nothing
    here is LDO-specific.
    """

    part_class: str
    constraints: list[Constraint] = dc_field(default_factory=list)
    package_ceiling: Optional[str] = None
    availability: Optional[AvailabilityFloor] = None
    priorities: list[str] = dc_field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "part_class": self.part_class,
            "constraints": [c.to_dict() for c in self.constraints],
            "package_ceiling": self.package_ceiling,
            "availability": (self.availability.to_dict()
                             if self.availability else None),
            "priorities": list(self.priorities),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "PartRequirement":
        if not isinstance(d, dict):
            raise ValueError(f"spec must be a dict, got {type(d).__name__}")
        if not d.get("part_class"):
            raise ValueError("spec missing 'part_class'")
        return cls(
            part_class=str(d["part_class"]).lower().strip(),
            constraints=[Constraint.from_dict(c)
                         for c in (d.get("constraints") or [])],
            package_ceiling=d.get("package_ceiling"),
            availability=AvailabilityFloor.from_dict(d.get("availability")),
            priorities=[str(p) for p in (d.get("priorities") or [])],
        )
