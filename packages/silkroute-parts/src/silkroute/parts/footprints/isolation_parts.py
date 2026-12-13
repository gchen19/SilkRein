"""Choosing a barrier part by its isolation ratings — issue SR-753.

The other half of the component leg of SR-747. ``datasheets/isolation_table.py``
reads the safety table out of a datasheet; this module lets the agent *pick*
a part with it — "2xMOPP at 250 Vrms working, >= 8 mm creepage" — instead of
only verifying one it was handed.

Four verdicts, and the distinction between the last two is the whole point
--------------------------------------------------------------------------
``qualified``   every constrained field has a stated rating that meets.
``failed``      at least one stated rating does not meet.
``unverified``  nothing fails, but at least one constrained field has **no
                stated rating**. Not a pass. A missing certified creepage
                distance is not a satisfied one.
``unrated``     the candidate carries no isolation data at all — a part that
                was never characterised as a barrier.

:func:`select_barrier_parts` puts *nothing* except ``qualified`` in the
shortlist, and when ``qualified`` is empty it returns ``ok=False`` with a
reason naming the nearest misses. The failure mode SR-753 calls out by name is
a search with isolation filters quietly handing back unrated parts as though
they had passed; that cannot happen here, because ``ranked`` is built from
``qualified`` alone and an empty shortlist is an explicit, structured "no
part in this candidate set qualifies".

Vrms is not Vpk
---------------
Datasheets state the working voltage as VIORM — a maximum repetitive **peak**.
Equipment standards and the SR-748 pair table state working voltage in **Vrms**.
Comparing them directly is a factor-of-1.41 error in the unsafe direction, so
a cross-basis comparison is ``unknown`` (unverified) unless the caller opts in
with ``assume_sinusoidal=True``, which applies sqrt(2) and records the
assumption in the check's own text.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from silkroute.core.authoring.isolation import (
    BARRIER_TYPE_ENUM,
    INSULATION_ENUM,
    insulation_covers,
)

__all__ = [
    "ISOLATION_BOM_COLUMNS",
    "FieldCheck",
    "IsolationRequirement",
    "evaluate_barrier",
    "isolation_bom_extras",
    "select_barrier_parts",
]

MEETS = "meets"
FAILS = "fails"
UNKNOWN = "unknown"

#: Voltage bases a working-voltage figure can be stated on.
VOLTAGE_BASIS_ENUM: frozenset[str] = frozenset({"vpk", "vrms"})

#: Numeric floors, as ``(requirement attr, candidate key, label)``. Every one
#: is a "candidate must be >= requirement" comparison.
_FLOORS: tuple[tuple[str, str, str], ...] = (
    ("min_creepage_mm", "creepage_mm", "certified external creepage (mm)"),
    ("min_clearance_mm", "clearance_mm", "certified external clearance (mm)"),
    ("min_dti_mm", "dti_mm", "distance through insulation (mm)"),
    ("min_transient_voltage_v", "transient_voltage_v",
     "transient isolation voltage VIOTM (V)"),
    ("min_impulse_voltage_v", "impulse_voltage_v",
     "impulse voltage VIMP (V)"),
    ("min_withstand_voltage_v", "withstand_voltage_v",
     "withstand isolation voltage VISO (Vrms)"),
    ("min_cti_v", "cti_v", "comparative tracking index (V)"),
)

#: Candidate keys that count as "this part carries isolation data at all".
_RATING_KEYS: tuple[str, ...] = (
    "type", "insulation", "working_voltage_v", "transient_voltage_v",
    "impulse_voltage_v", "withstand_voltage_v", "creepage_mm",
    "clearance_mm", "dti_mm", "cti_v",
)


@dataclass
class IsolationRequirement:
    """What a barrier part has to be rated for.

    Every field is optional; an unset field is simply not constrained (and
    therefore never makes a candidate unverified). ``working_voltage_basis``
    declares whether ``working_voltage_v`` is peak or RMS — see the module
    docstring for why it is not assumed.
    """
    working_voltage_v: float | None = None
    working_voltage_basis: str = "vpk"
    insulation: str | None = None
    allowed_types: list[str] = field(default_factory=list)
    min_creepage_mm: float | None = None
    min_clearance_mm: float | None = None
    min_dti_mm: float | None = None
    min_transient_voltage_v: float | None = None
    min_impulse_voltage_v: float | None = None
    min_withstand_voltage_v: float | None = None
    min_cti_v: float | None = None

    def __post_init__(self) -> None:
        if self.working_voltage_basis not in VOLTAGE_BASIS_ENUM:
            msg = (f"working_voltage_basis {self.working_voltage_basis!r} not "
                   f"in {sorted(VOLTAGE_BASIS_ENUM)}")
            raise ValueError(msg)
        if self.insulation is not None and self.insulation not in INSULATION_ENUM:
            msg = (f"insulation {self.insulation!r} not in INSULATION_ENUM "
                   f"(accepted: {sorted(INSULATION_ENUM)})")
            raise ValueError(msg)
        bad = [t for t in self.allowed_types if t not in BARRIER_TYPE_ENUM]
        if bad:
            msg = (f"allowed_types {bad} not in BARRIER_TYPE_ENUM "
                   f"(accepted: {sorted(BARRIER_TYPE_ENUM)})")
            raise ValueError(msg)
        for attr, _, _ in _FLOORS:
            v = getattr(self, attr)
            if v is not None and float(v) <= 0:
                msg = f"{attr} must be > 0, got {v}"
                raise ValueError(msg)
        if self.working_voltage_v is not None and self.working_voltage_v <= 0:
            msg = f"working_voltage_v must be > 0, got {self.working_voltage_v}"
            raise ValueError(msg)

    @classmethod
    def from_dict(cls, d: Any) -> IsolationRequirement:
        if not isinstance(d, dict):
            msg = (f"isolation requirement must be a dict, got "
                   f"{type(d).__name__}")
            raise TypeError(msg)
        known = set(cls.__dataclass_fields__)
        unknown = sorted(set(d) - known)
        if unknown:
            msg = (f"unknown isolation-requirement field(s) {unknown}; "
                   f"accepted: {sorted(known)}")
            raise ValueError(msg)
        kw: dict = {}
        for k, v in d.items():
            if k == "allowed_types":
                kw[k] = [str(t) for t in (v or [])]
            elif k in ("insulation", "working_voltage_basis"):
                kw[k] = str(v) if v is not None else None
            else:
                kw[k] = float(v) if v is not None else None
        if kw.get("working_voltage_basis") is None:
            kw.pop("working_voltage_basis", None)
        return cls(**kw)

    def to_dict(self) -> dict:
        return {k: v for k, v in {
            "working_voltage_v": self.working_voltage_v,
            "working_voltage_basis": self.working_voltage_basis,
            "insulation": self.insulation,
            "allowed_types": list(self.allowed_types),
            "min_creepage_mm": self.min_creepage_mm,
            "min_clearance_mm": self.min_clearance_mm,
            "min_dti_mm": self.min_dti_mm,
            "min_transient_voltage_v": self.min_transient_voltage_v,
            "min_impulse_voltage_v": self.min_impulse_voltage_v,
            "min_withstand_voltage_v": self.min_withstand_voltage_v,
            "min_cti_v": self.min_cti_v,
        }.items() if v not in (None, [])}

    def constrained_fields(self) -> list[str]:
        out = [k for k in self.to_dict() if k != "working_voltage_basis"]
        return sorted(out)


@dataclass
class FieldCheck:
    """One requirement field judged against one candidate."""
    field: str
    verdict: str
    required: Any = None
    actual: Any = None
    detail: str = ""
    margin: float | None = None

    def to_dict(self) -> dict:
        return {"field": self.field, "verdict": self.verdict,
                "required": self.required, "actual": self.actual,
                "margin": self.margin, "detail": self.detail}


def _num(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _floor_check(name: str, label: str, required: float,
                 actual: Any) -> FieldCheck:
    got = _num(actual)
    if got is None:
        return FieldCheck(
            field=name, verdict=UNKNOWN, required=required, actual=None,
            detail=(f"{label}: the part states no value — declared-unknown, "
                    f"NOT satisfied. Extract it from the datasheet's safety "
                    f"table or declare it, then re-run."))
    if got >= required:
        return FieldCheck(
            field=name, verdict=MEETS, required=required, actual=got,
            margin=got - required,
            detail=f"{label}: {got} >= {required} required")
    return FieldCheck(
        field=name, verdict=FAILS, required=required, actual=got,
        margin=got - required,
        detail=f"{label}: {got} < {required} required")


def _working_voltage_check(req: IsolationRequirement, candidate: dict,
                           assume_sinusoidal: bool) -> FieldCheck:
    required = float(req.working_voltage_v)  # type: ignore[arg-type]
    got = _num(candidate.get("working_voltage_v"))
    cand_basis = str(candidate.get("working_voltage_basis") or "vpk").lower()
    if got is None:
        return FieldCheck(
            field="working_voltage_v", verdict=UNKNOWN, required=required,
            actual=None,
            detail=("rated working voltage: the part states none "
                    "(no VIORM row) — declared-unknown, NOT satisfied"))
    if cand_basis == req.working_voltage_basis:
        return _floor_check(
            "working_voltage_v",
            f"rated working voltage ({cand_basis})", required, got)
    if not assume_sinusoidal:
        return FieldCheck(
            field="working_voltage_v", verdict=UNKNOWN, required=required,
            actual=got,
            detail=(f"requirement is {required} {req.working_voltage_basis} "
                    f"but the part is rated {got} {cand_basis}. Vrms and Vpk "
                    f"differ by the waveform's crest factor (sqrt(2) only for "
                    f"a sinusoid); assuming one silently is a ~41% error in "
                    f"the unsafe direction. Pass assume_sinusoidal=True to "
                    f"convert explicitly, or restate the requirement on the "
                    f"part's basis."))
    # Convert the requirement onto the candidate's basis.
    if req.working_voltage_basis == "vrms" and cand_basis == "vpk":
        conv = required * math.sqrt(2.0)
    else:
        conv = required / math.sqrt(2.0)
    chk = _floor_check("working_voltage_v",
                       f"rated working voltage ({cand_basis})", conv, got)
    chk.detail += (f" [requirement {required} "
                   f"{req.working_voltage_basis} converted to {conv:.1f} "
                   f"{cand_basis} ASSUMING a sinusoid]")
    return chk


def evaluate_barrier(req: IsolationRequirement, candidate: dict,
                     *, assume_sinusoidal: bool = False) -> dict:
    """Judge one candidate against the requirement.

    ``candidate`` is the shape
    :meth:`~kicad_mcp.datasheets.isolation_table.IsolationData.to_candidate`
    produces (also accepted: a hand-written dict with the same keys, or a
    spec part's ``isolation_rating`` block plus ``mpn``).

    Returns ``{candidate, verdict, checks, unknown_fields, failed_fields,
    margins}``. ``verdict`` is one of ``qualified`` / ``failed`` /
    ``unverified`` / ``unrated``.
    """
    if not isinstance(candidate, dict):
        msg = f"candidate must be a dict, got {type(candidate).__name__}"
        raise TypeError(msg)

    has_any = any(candidate.get(k) is not None for k in _RATING_KEYS)
    checks: list[FieldCheck] = []

    if req.allowed_types:
        got = candidate.get("type")
        if got is None:
            checks.append(FieldCheck(
                field="type", verdict=UNKNOWN,
                required=list(req.allowed_types), actual=None,
                detail=("barrier type not declared — declared-unknown. The "
                        "type decides which pads the checker bonds; it is "
                        "not inferable from the safety table alone.")))
        elif str(got) in req.allowed_types:
            checks.append(FieldCheck(
                field="type", verdict=MEETS,
                required=list(req.allowed_types), actual=got,
                detail=f"barrier type {got!r} is allowed"))
        else:
            checks.append(FieldCheck(
                field="type", verdict=FAILS,
                required=list(req.allowed_types), actual=got,
                detail=f"barrier type {got!r} not in {req.allowed_types}"))

    if req.insulation:
        got = candidate.get("insulation")
        if got is None:
            checks.append(FieldCheck(
                field="insulation", verdict=UNKNOWN,
                required=req.insulation, actual=None,
                detail=("insulation level (MOOP/MOPP) not declared. No "
                        "datasheet states a means-of-protection count — it "
                        "is an assessment against the equipment standard, so "
                        "it must be declared, never extracted.")))
        elif got not in INSULATION_ENUM:
            checks.append(FieldCheck(
                field="insulation", verdict=FAILS,
                required=req.insulation, actual=got,
                detail=f"insulation {got!r} not in {sorted(INSULATION_ENUM)}"))
        elif insulation_covers(str(got), req.insulation):
            checks.append(FieldCheck(
                field="insulation", verdict=MEETS,
                required=req.insulation, actual=got,
                detail=f"{got} covers {req.insulation}"))
        else:
            checks.append(FieldCheck(
                field="insulation", verdict=FAILS,
                required=req.insulation, actual=got,
                detail=(f"{got} does not cover {req.insulation} (MOPP never "
                        f"substituted by MOOP)")))

    if req.working_voltage_v is not None:
        checks.append(_working_voltage_check(req, candidate,
                                             assume_sinusoidal))

    for attr, key, label in _FLOORS:
        required = getattr(req, attr)
        if required is None:
            continue
        checks.append(_floor_check(attr, label, float(required),
                                   candidate.get(key)))

    failed = [c.field for c in checks if c.verdict == FAILS]
    unknown = [c.field for c in checks if c.verdict == UNKNOWN]
    if not has_any:
        verdict = "unrated"
    elif failed:
        verdict = "failed"
    elif unknown:
        verdict = "unverified"
    else:
        verdict = "qualified"

    return {
        "candidate": candidate,
        "verdict": verdict,
        "checks": [c.to_dict() for c in checks],
        "failed_fields": failed,
        "unknown_fields": unknown,
        "margins": {c.field: c.margin for c in checks
                    if c.margin is not None},
    }


def _label(entry: dict) -> str:
    """Name a candidate in a diagnostic. The package matters: one datasheet
    yields one candidate per package variant, and DW-16 vs DBQ-16 is the
    difference between 8 mm and 3.7 mm of creepage."""
    cand = entry.get("candidate") or {}
    mpn = cand.get("mpn") or "<unnamed>"
    pkg = cand.get("package")
    return f"{mpn} ({pkg})" if pkg else str(mpn)


def _rank_key(entry: dict, priorities: list[str]) -> tuple:
    """Best-first ordering: most headroom on the priority axes wins."""
    margins = entry.get("margins") or {}
    out: list[float] = []
    for p in priorities:
        m = margins.get(p)
        out.append(-float(m) if m is not None else 0.0)
    return tuple(out)


def select_barrier_parts(
    requirement: Any,
    candidates: list[dict],
    *,
    limit: int = 20,
    assume_sinusoidal: bool = False,
    priorities: list[str] | None = None,
) -> dict:
    """Filter + rank barrier candidates against an isolation requirement.

    ``ranked`` is built from ``qualified`` **only**. ``unverified`` and
    ``unrated`` candidates are returned in their own buckets so the agent
    can see them and go get the missing numbers — but they are never
    promoted into the shortlist, and ``ok`` is False whenever ``qualified``
    is empty, with ``reason`` naming what stopped each near-miss.

    ``priorities`` names the margin axes to rank on, best headroom first
    (default: creepage, clearance, working voltage).
    """
    req = (requirement if isinstance(requirement, IsolationRequirement)
           else IsolationRequirement.from_dict(requirement))
    if not isinstance(candidates, list):
        msg = f"candidates must be a list, got {type(candidates).__name__}"
        raise TypeError(msg)
    priorities = priorities or ["min_creepage_mm", "min_clearance_mm",
                                "working_voltage_v"]

    buckets: dict[str, list[dict]] = {
        "qualified": [], "failed": [], "unverified": [], "unrated": []}
    for cand in candidates:
        ev = evaluate_barrier(req, cand, assume_sinusoidal=assume_sinusoidal)
        buckets[ev["verdict"]].append(ev)

    ranked = sorted(buckets["qualified"],
                    key=lambda e: _rank_key(e, priorities))[:limit]

    constrained = req.constrained_fields()
    ok = bool(ranked)
    if ok:
        reason = (f"{len(ranked)} of {len(candidates)} candidate(s) carry "
                  f"stated ratings meeting every constrained field "
                  f"({', '.join(constrained) or 'none'})")
    else:
        near = [
            *(f"{_label(ev)}: unverified — no stated "
              f"{', '.join(ev['unknown_fields'])}"
              for ev in buckets["unverified"]),
            *(f"{_label(ev)}: fails {', '.join(ev['failed_fields'])}"
              for ev in buckets["failed"]),
            *(f"{_label(ev)}: unrated — carries no isolation data at all"
              for ev in buckets["unrated"]),
        ]
        reason = (
            f"NO candidate qualifies. {len(candidates)} candidate(s) "
            f"examined against {', '.join(constrained) or 'no constraints'}; "
            f"{len(buckets['unverified'])} unverified, "
            f"{len(buckets['failed'])} failed, "
            f"{len(buckets['unrated'])} unrated. An unverified or unrated "
            f"part is NOT a fallback — its missing ratings have to be "
            f"sourced from the datasheet before it can be used as a barrier."
            + (" Nearest: " + "; ".join(near[:10]) if near else ""))

    return {
        "ok": ok,
        "requirement": req.to_dict(),
        "constrained_fields": constrained,
        "assume_sinusoidal": assume_sinusoidal,
        "priorities": list(priorities),
        "counts": {k: len(v) for k, v in buckets.items()},
        "ranked": ranked,
        "best": (ranked[0]["candidate"] if ranked else None),
        "qualified": buckets["qualified"],
        "unverified": buckets["unverified"],
        "failed": buckets["failed"],
        "unrated": buckets["unrated"],
        "reason": reason,
    }


# --- BOM round-trip -------------------------------------------------------

#: Columns the isolation BOM extras table carries, in order.
ISOLATION_BOM_COLUMNS: tuple[str, ...] = (
    "ref", "mpn", "value", "isolation_type", "insulation",
    "working_voltage_v", "creepage_mm", "clearance_mm", "declared_unknown",
)


def _rating_of(part: Any) -> Any:
    """The part's isolation rating, from a spec dict or a parsed PartSpec."""
    if isinstance(part, dict):
        return part.get("isolation_rating")
    return getattr(part, "isolation_rating", None)


def _rating_fields(rating: Any) -> dict:
    """Normalise a ``BarrierRating`` dataclass **or** its raw dict form."""
    if rating is None:
        return {}
    if isinstance(rating, dict):
        get = rating.get
    else:
        def get(k, default=None):
            return getattr(rating, k, default)
    return {
        "isolation_type": get("type"),
        "insulation": get("insulation"),
        "working_voltage_v": get("working_voltage_v"),
        "creepage_mm": get("creepage_mm"),
        "clearance_mm": get("clearance_mm"),
    }


def _attr(part: Any, key: str, default: Any = None) -> Any:
    if isinstance(part, dict):
        return part.get(key, default)
    return getattr(part, key, default)


def isolation_bom_extras(circuit: Any) -> dict:
    """The isolation rows a BOM has to carry — the SR-753 round-trip endpoint.

    Accepts either a raw circuit spec dict (parts as dicts, ratings as
    dicts) or the parsed
    :class:`~kicad_mcp.authoring.pcb_writer.CircuitSpec` (parts as
    ``PartSpec``, ratings as ``BarrierRating``), so the same call closes the
    loop at either end of ``parse_spec``.

    Each row carries ``declared_unknown`` — the rating fields the spec left
    unset. A blank creepage cell in a BOM reads as "not applicable"; a
    populated ``declared_unknown`` reads as "nobody has sourced this yet",
    which is what a safety reviewer needs to see.
    """
    parts = (circuit.get("parts", []) if isinstance(circuit, dict)
             else getattr(circuit, "parts", []))
    rows: list[dict] = []
    seen_refs: set[str] = set()
    for part in parts:
        rating = _rating_of(part)
        if rating is None:
            continue
        ref = str(_attr(part, "ref", "?"))
        if ref in seen_refs:
            continue                       # multi-unit: one physical part
        seen_refs.add(ref)
        fields = _rating_fields(rating)
        props = _attr(part, "properties", None) or {}
        mpn = _attr(part, "mpn", None) or (
            props.get("MPN") if isinstance(props, dict) else None)
        unknown = sorted(k for k in ("working_voltage_v", "creepage_mm",
                                     "clearance_mm")
                         if fields.get(k) is None)
        rows.append({
            "ref": ref,
            "mpn": mpn,
            "value": _attr(part, "value", None),
            **fields,
            "declared_unknown": unknown,
            "bom_field": _bom_field(fields, unknown),
        })
    rows.sort(key=lambda r: r["ref"])
    return {
        "columns": list(ISOLATION_BOM_COLUMNS),
        "rows": rows,
        "counts": {
            "barrier_parts": len(rows),
            "with_declared_unknowns": sum(1 for r in rows
                                          if r["declared_unknown"]),
        },
    }


def _bom_field(fields: dict, unknown: list[str]) -> str:
    """One-cell rendering for a BOM column, e.g.
    ``2xMOPP optocoupler 565V creepage>=5mm clearance>=5mm``."""
    bits = [str(fields.get("insulation") or "insulation=?"),
            str(fields.get("isolation_type") or "type=?")]
    wv = fields.get("working_voltage_v")
    bits.append(f"{wv:g}V" if wv is not None else "Vw=?")
    for key, tag in (("creepage_mm", "creepage"), ("clearance_mm", "clearance")):
        v = fields.get(key)
        bits.append(f"{tag}>={v:g}mm" if v is not None else f"{tag}=?")
    if unknown:
        bits.append("UNSOURCED:" + ",".join(unknown))
    return " ".join(bits)
