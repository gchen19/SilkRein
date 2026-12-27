"""Supply-spec data model, parsing, archetype constructors, the source model, rail-voltage tokens.

Split out of :mod:`power_synthesis` (SR-1667); re-exported there.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Optional

from silkrein.authoring.authoring.power_synth_policy import (
    _RAIL_ROLES,
)
from silkrein.core.legacy_emit import legacy_emit_classify_net, legacy_emit_rail_voltage

# ---------------------------------------------------------------------------
# Supply-spec data model (session 1)
# ---------------------------------------------------------------------------

@dataclass
class RailNeed:
    """One rail a part needs, as declared by its ``supply_spec``.

    Voltages in volts (negative for below-ground rails; a window must not
    span 0). Currents in amps: ``i_quiescent_a`` is the always-on floor,
    ``i_active_a`` the signal-dependent adder — the budget sums both.
    ``analog_clean`` marks a noise-sensitive supply (never merged with noisy
    digital; regulator selection forces a linear final stage). ``role`` is
    the semantic tag (``digital|analog|core|io|reference|bias``);
    ``reference`` rails cluster in their own domain and select a series
    voltage reference rather than a general-purpose regulator.
    """
    name: str
    v_nom: float
    v_min: float
    v_max: float
    i_quiescent_a: float = 0.0
    i_active_a: float = 0.0
    analog_clean: bool = False
    role: str = "digital"

    @property
    def negative(self) -> bool:
        return self.v_nom < 0

    def to_dict(self) -> dict:
        return {
            "name": self.name, "v_nom": self.v_nom, "v_min": self.v_min,
            "v_max": self.v_max, "i_quiescent_a": self.i_quiescent_a,
            "i_active_a": self.i_active_a, "analog_clean": self.analog_clean,
            "role": self.role,
        }


_POWER_DOWN_POLICIES = frozenset({"reverse", "same", "none"})


@dataclass
class SequenceRequirement:
    """One declared rail-ordering requirement of a part.

    ``first``/``then`` name two of the *same part's* declared rails: rail
    ``first`` must be in regulation before rail ``then`` powers up ("core
    before IO" → first=core; "AVDD after DVDD" → first=DVDD, then=AVDD).
    ``min_delay_ms``/``max_delay_ms`` bound the time between the two (both
    optional; declared, never invented). ``power_down`` states what the part
    requires at power-down: ``reverse`` (default, ``then`` drops before
    ``first``), ``same`` (order holds on the way down too), or ``none``
    (no power-down requirement).
    """
    first: str
    then: str
    min_delay_ms: Optional[float] = None
    max_delay_ms: Optional[float] = None
    power_down: str = "reverse"
    note: str = ""

    def to_dict(self) -> dict:
        return {
            "first": self.first, "then": self.then,
            "min_delay_ms": self.min_delay_ms,
            "max_delay_ms": self.max_delay_ms,
            "power_down": self.power_down, "note": self.note,
        }


@dataclass
class SupplySpec:
    """Declared supply needs of one part: its rails + split-supply flag.

    ``archetype`` is documentation only (``opamp|adc|mcu|...``) — behavior is
    fully determined by the rails. ``split_supply`` asserts the part needs a
    matched positive/negative pair (validated: both signs present).
    ``sequencing`` lists the part's declared rail-ordering requirements
    (empty by default — a part that declares nothing contributes none).
    """
    rails: list[RailNeed]
    archetype: Optional[str] = None
    split_supply: bool = False
    sequencing: list[SequenceRequirement] = field(default_factory=list)


def parse_supply_spec(obj: Any) -> SupplySpec:
    """Validate + lift a plain-dict supply spec. Raises ``ValueError``.

    Window defaults: when ``v_min``/``v_max`` are omitted they default to
    ``v_nom ∓ 5%·|v_nom|``. ``analog_clean`` defaults True for roles
    ``analog``/``reference``, False otherwise.
    """
    if isinstance(obj, SupplySpec):
        return obj
    if not isinstance(obj, dict):
        raise ValueError(
            f"supply_spec must be a dict, got {type(obj).__name__}")
    rails_raw = obj.get("rails")
    if not isinstance(rails_raw, list) or not rails_raw:
        raise ValueError("supply_spec needs a non-empty 'rails' list")

    rails: list[RailNeed] = []
    for i, r in enumerate(rails_raw):
        if not isinstance(r, dict):
            raise ValueError(f"rails[{i}] must be a dict")
        name = str(r.get("name") or "")
        if not name:
            raise ValueError(f"rails[{i}] needs a 'name'")
        if "v_nom" not in r:
            raise ValueError(f"rails[{i}] ({name}) needs 'v_nom'")
        v_nom = float(r["v_nom"])
        if v_nom == 0.0:
            raise ValueError(f"rails[{i}] ({name}) v_nom must be nonzero")
        tol = 0.05 * abs(v_nom)
        v_min = float(r.get("v_min", v_nom - tol))
        v_max = float(r.get("v_max", v_nom + tol))
        if not (v_min <= v_nom <= v_max):
            raise ValueError(
                f"rails[{i}] ({name}) window must satisfy v_min <= v_nom <= "
                f"v_max, got [{v_min}, {v_nom}, {v_max}]")
        if v_min < 0.0 < v_max:
            raise ValueError(
                f"rails[{i}] ({name}) voltage window [{v_min}, {v_max}] "
                "spans 0 V — declare positive and negative rails separately")
        role = str(r.get("role", "digital"))
        if role not in _RAIL_ROLES:
            raise ValueError(
                f"rails[{i}] ({name}) role {role!r} not in "
                f"{sorted(_RAIL_ROLES)}")
        if role == "reference" and v_nom < 0:
            raise ValueError(
                f"rails[{i}] ({name}) negative reference rails are "
                "unsupported (session-3 scope)")
        analog_clean = bool(r.get("analog_clean", role in ("analog", "reference")))
        i_q = float(r.get("i_quiescent_a", 0.0))
        i_a = float(r.get("i_active_a", 0.0))
        if i_q < 0 or i_a < 0:
            raise ValueError(f"rails[{i}] ({name}) currents must be >= 0")
        rails.append(RailNeed(
            name=name, v_nom=v_nom, v_min=v_min, v_max=v_max,
            i_quiescent_a=i_q, i_active_a=i_a,
            analog_clean=analog_clean, role=role,
        ))

    split = bool(obj.get("split_supply", False))
    if split:
        if not (any(r.negative for r in rails)
                and any(not r.negative for r in rails)):
            raise ValueError(
                "split_supply=True requires both a positive and a negative "
                "rail in 'rails'")
    archetype = obj.get("archetype")
    return SupplySpec(
        rails=rails,
        archetype=str(archetype) if archetype is not None else None,
        split_supply=split,
        sequencing=_parse_sequencing(obj.get("sequencing"), rails),
    )


def _parse_sequencing(raw: Any, rails: list[RailNeed]) -> list[SequenceRequirement]:
    """Validate the declared ``sequencing`` list of a supply spec."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("supply_spec 'sequencing' must be a list")
    rail_counts = Counter(r.name for r in rails)
    reqs: list[SequenceRequirement] = []
    for i, s in enumerate(raw):
        if not isinstance(s, dict):
            raise ValueError(f"sequencing[{i}] must be a dict")
        first = str(s.get("first") or "")
        then = str(s.get("then") or "")
        if not first or not then:
            raise ValueError(
                f"sequencing[{i}] needs 'first' and 'then' rail names")
        if first == then:
            raise ValueError(
                f"sequencing[{i}] 'first' and 'then' must differ "
                f"(both {first!r})")
        for name in (first, then):
            if rail_counts.get(name, 0) == 0:
                raise ValueError(
                    f"sequencing[{i}] names rail {name!r} which is not "
                    "declared in this spec's 'rails'")
            if rail_counts[name] > 1:
                raise ValueError(
                    f"sequencing[{i}] names rail {name!r} which is declared "
                    f"{rail_counts[name]} times — ambiguous")
        mn = s.get("min_delay_ms")
        mx = s.get("max_delay_ms")
        mn = float(mn) if mn is not None else None
        mx = float(mx) if mx is not None else None
        if (mn is not None and mn < 0) or (mx is not None and mx < 0):
            raise ValueError(f"sequencing[{i}] delays must be >= 0")
        if mn is not None and mx is not None and mn > mx:
            raise ValueError(
                f"sequencing[{i}] min_delay_ms {mn} > max_delay_ms {mx}")
        pd = str(s.get("power_down", "reverse"))
        if pd not in _POWER_DOWN_POLICIES:
            raise ValueError(
                f"sequencing[{i}] power_down {pd!r} not in "
                f"{sorted(_POWER_DOWN_POLICIES)}")
        reqs.append(SequenceRequirement(
            first=first, then=then, min_delay_ms=mn, max_delay_ms=mx,
            power_down=pd, note=str(s.get("note", "") or "")))
    return reqs


# --- archetype constructors (the three canonical shapes; return plain dicts,
#     emphasising that the declared interchange is dicts, not our classes) ---

def opamp_supply_spec(
    *, v_pos: float, v_neg: Optional[float] = None,
    i_quiescent_a: float = 0.0, i_active_a: float = 0.0,
    tolerance: float = 0.05, analog_clean: bool = True,
    sequencing: Optional[list] = None,
) -> dict:
    """Op-amp archetype: single supply (V+ only) or split ±V pair.

    The supply current physically flows V+ → V−, so a split pair carries the
    same Iq/I_active on both rails.
    """
    def _window(v: float) -> tuple[float, float]:
        t = tolerance * abs(v)
        return (v - t, v + t)

    role = "analog" if analog_clean else "digital"
    lo, hi = _window(v_pos)
    rails = [{
        "name": "V+", "v_nom": v_pos, "v_min": lo, "v_max": hi,
        "i_quiescent_a": i_quiescent_a, "i_active_a": i_active_a,
        "analog_clean": analog_clean, "role": role,
    }]
    if v_neg is not None:
        if v_neg >= 0:
            raise ValueError("v_neg must be negative")
        lo, hi = _window(v_neg)
        rails.append({
            "name": "V-", "v_nom": v_neg, "v_min": lo, "v_max": hi,
            "i_quiescent_a": i_quiescent_a, "i_active_a": i_active_a,
            "analog_clean": analog_clean, "role": role,
        })
    spec = {"rails": rails, "archetype": "opamp",
            "split_supply": v_neg is not None}
    if sequencing is not None:
        spec["sequencing"] = sequencing
    return spec


def adc_supply_spec(
    *, avdd: float, i_avdd_a: float,
    dvdd: Optional[float] = None, i_dvdd_a: float = 0.0,
    vref: Optional[float] = None, i_vref_a: float = 0.0005,
    tolerance: float = 0.05, sequencing: Optional[list] = None,
) -> dict:
    """ADC/DAC archetype: AVDD (analog-clean) + optional DVDD + optional VREF."""
    def _rail(name: str, v: float, i: float, role: str) -> dict:
        t = tolerance * abs(v)
        return {"name": name, "v_nom": v, "v_min": v - t, "v_max": v + t,
                "i_quiescent_a": 0.0, "i_active_a": i, "role": role,
                "analog_clean": role in ("analog", "reference")}

    rails = [_rail("AVDD", avdd, i_avdd_a, "analog")]
    if dvdd is not None:
        rails.append(_rail("DVDD", dvdd, i_dvdd_a, "digital"))
    if vref is not None:
        rails.append(_rail("VREF", vref, i_vref_a, "reference"))
    spec = {"rails": rails, "archetype": "adc", "split_supply": False}
    if sequencing is not None:
        spec["sequencing"] = sequencing
    return spec


def mcu_supply_spec(
    *, vdd: float, i_quiescent_a: float, i_active_a: float,
    vcore: Optional[float] = None, i_core_a: float = 0.0,
    tolerance: float = 0.05, sequencing: Optional[list] = None,
) -> dict:
    """MCU/processor archetype: VDD (IO) + optional externally-fed core rail."""
    def _rail(name: str, v: float, iq: float, ia: float, role: str) -> dict:
        t = tolerance * abs(v)
        return {"name": name, "v_nom": v, "v_min": v - t, "v_max": v + t,
                "i_quiescent_a": iq, "i_active_a": ia, "role": role,
                "analog_clean": False}

    rails = [_rail("VDD", vdd, i_quiescent_a, i_active_a, "io")]
    if vcore is not None:
        rails.append(_rail("VCORE", vcore, 0.0, i_core_a, "core"))
    spec = {"rails": rails, "archetype": "mcu", "split_supply": False}
    if sequencing is not None:
        spec["sequencing"] = sequencing
    return spec


# ---------------------------------------------------------------------------
# Source model
# ---------------------------------------------------------------------------

def _parse_source(source: Any) -> dict:
    """Normalize the source dict: name/v_nom/v_min/v_max/regulated/i_max_a.

    The source is the externally supplied input (USB VBUS, DC jack, upstream
    rail). ``regulated=True`` marks it as a *clean, regulated* rail that
    compatible noisy-digital loads may use directly (never analog-clean
    loads). The name must be extractor-legible: ``legacy_emit_classify_net`` must call it
    power, and if the name implies a voltage it must match ``v_nom``.
    """
    if not isinstance(source, dict):
        raise ValueError(f"source must be a dict, got {type(source).__name__}")
    if "v_nom" not in source:
        raise ValueError("source needs 'v_nom'")
    v_nom = float(source["v_nom"])
    if v_nom <= 0:
        raise ValueError(
            "source v_nom must be positive (negative input sources are "
            "unsupported; declare negative rails as loads instead)")
    tol = 0.05 * v_nom
    v_min = float(source.get("v_min", v_nom - tol))
    v_max = float(source.get("v_max", v_nom + tol))
    if not (0 < v_min <= v_nom <= v_max):
        raise ValueError(
            f"source window must satisfy 0 < v_min <= v_nom <= v_max, "
            f"got [{v_min}, {v_nom}, {v_max}]")
    name = str(source.get("name") or f"+{_format_rail_voltage(v_nom)}")
    if legacy_emit_classify_net(name) != "power":
        raise ValueError(
            f"source name {name!r} is not power-classified by the extractor "
            "(analysis.annotate.classify_net) — pick a rail-style name like "
            "'+5V', 'VIN', 'VBUS'")
    implied = legacy_emit_rail_voltage(name)
    if implied is not None and abs(implied - v_nom) > 0.01:
        raise ValueError(
            f"source name {name!r} implies {implied} V but v_nom is {v_nom} V")
    i_max = source.get("i_max_a")
    return {
        "name": name, "v_nom": v_nom, "v_min": v_min, "v_max": v_max,
        "regulated": bool(source.get("regulated", False)),
        "i_max_a": float(i_max) if i_max is not None else None,
    }
def _format_rail_voltage(v: float) -> str:
    """3.3 → '3V3', 5.0 → '5V', 2.5 → '2V5', 3.25 → '3V25' (magnitude only)."""
    s = f"{abs(v):.2f}".rstrip("0").rstrip(".")
    whole, _, frac = s.partition(".")
    return f"{whole}V{frac}"
