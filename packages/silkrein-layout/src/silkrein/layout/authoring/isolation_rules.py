"""SR-750 (Layer 3 of the SR-747 safety-spacing epic) — the spacing-table engine.

Layer 1 (SR-748) gave the spec a **domain-pair insulation table**
(:class:`~.isolation.IsolationPair`: working voltage, MOOP/MOPP level,
pollution degree, material group, altitude). Layer 2 (SR-749) proved no galvanic
path crosses a domain boundary except through a rated barrier. This module is
the geometry half: map each pair row through a **standard's** spacing tables to
a required creepage + clearance in mm, realize domain membership as **net
classes**, and render netclass-conditioned ``clearance`` + ``creepage``
constraints into the project ``.kicad_dru`` so stock ``kicad-cli pcb drc`` is
the deterministic gate.

We do **not** reimplement surface-path geometry. KiCad ≥ 9 computes creepage
natively, including the detour around a slot or cut-out — measured on this
repo's ``kicad-cli`` 10.0.0: two tracks 2 mm apart report 1.5 mm creepage;
drop a 0.4 mm slot between them and the same pair reports 6.11 mm while the
clearance stays 1.5 mm. We write the rule; kicad-cli enforces it.

Design notes
------------

**Data-driven and standard-pluggable.** A standard is data
(:class:`SpacingStandard`), not code: a per-insulation-level table of voltage
band rows, the conditions each row is stated under, the interpolation rule the
standard itself specifies, and the altitude correction ladder. 62368-1 /
61010-1 slot in through :func:`register_standard` with no code change.

**Every number carries provenance, and an unsourced input REFUSES.** The IEC
documents are paywalled; this module ships only values it can attribute, each
row carrying its own ``source`` string. An input that falls outside the
sourced rows — a working voltage above the highest band, pollution degree 3
against a table stated for degree 2, an altitude above the correction base —
raises :class:`SpacingTableError` naming the missing table. It does not
extrapolate, and it does not invent. Under-specifying a creepage distance is
the failure mode that kills someone; a loud refusal is the only safe default.

**Conservative substitution is allowed, and recorded.** A row stated at the
most-demanding value of a condition axis covers every less-demanding request
(a material-group IIIb row is valid — merely generous — for a IIIa laminate;
a pollution-degree-2 row covers degree 1). Each such substitution lands in the
requirement's ``warnings`` so an over-specified board says so out loud.

**Working-voltage BASIS is load-bearing, not a detail.** These tables are
indexed on **r.m.s.** working voltage; a real isolator datasheet states V_IORM
as a **peak** figure. Reading one as the other is a √2 ≈ 1.41× error that
picks the wrong row and produces a number that still looks authoritative.
So every lookup takes ``working_voltage_basis``: matching ⇒ clean, undeclared
⇒ read against the table's own basis *and flagged*, declared-but-different ⇒
refused (60664-1 dimensions peak working voltage from a separate Annex F
table, not by scaling this one).

**Uncredited coating.** Bare-board assumption per SR-750: no Type-1/Type-2
coating credit is taken. A coated-board flag is future work.

**What this does NOT derive.** Under 60664-1 a clearance is properly
dimensioned from *impulse withstand* (overvoltage category), not from working
voltage alone. The mains-band 60601-1 rows shipped here already embed the
OVC-II mains transient, so no impulse input is needed for THIS table — but
``BarrierRating`` carries ``impulse_voltage_v`` / ``transient_voltage_v``
(SR-753's datasheet extraction) so a table that wants the axis has a declared
input instead of needing a schema change.
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from silkrein.core.authoring.isolation import INSULATION_ENUM
from silkrein.core.kicad_files import read_project
from silkrein.core.netclass_patterns import named_net
from silkrein.core.sexpr import dru_literal

# --- the data model ---------------------------------------------------------

# Condition axes, ordered LEAST → MOST demanding. A table row stated at value
# ``v`` legitimately covers any request at or below ``v`` on this ladder (the
# derived distance is then conservative); a request ABOVE ``v`` is unsourced
# and refuses. One uniform rule, so a new standard adds rows, not branches.
CONDITION_LADDERS: dict[str, tuple] = {
    # IEC 60664-1 pollution degrees: 3 (conductive pollution) is the worst.
    "pollution_degree": (1, 2, 3),
    # CTI material groups: IIIb (CTI 100…175) is the worst tracking performer
    # and therefore demands the largest creepage.
    "material_group": ("I", "II", "IIIa", "IIIb"),
}

# Interpolation policies a table may declare.
#
# ``next_higher_row`` — use the first row whose band upper bound is >= the
#   working voltage. For a BAND table ("up to and including 250 V") this is
#   simply "the row whose band contains it"; for a POINT table it is the
#   standard's stated "use the next higher tabulated value" rule. Always legal:
#   a larger distance never violates a spacing requirement.
# ``linear_round_up`` — linear interpolation between the two bracketing rows,
#   the result rounded UP to the next 0.1 mm. Only for a table whose own note
#   permits interpolation; the rounding direction is what keeps a rounded value
#   on the compliant side.
INTERPOLATION_POLICIES: frozenset[str] = frozenset(
    {"next_higher_row", "linear_round_up"})


class SpacingTableError(ValueError):
    """An input the loaded standard's tables do not cover.

    Raised — never silently approximated — when the working voltage is above
    the highest sourced band, a condition axis is more demanding than the row
    it would be read from, the requested altitude exceeds the correction data,
    or the standard has no table for the requested insulation level.
    """


@dataclass(frozen=True)
class SpacingRow:
    """One voltage band of one insulation level's spacing table.

    ``max_working_voltage_v`` is the band's INCLUSIVE upper bound.
    ``source`` is mandatory: a number with no attribution is a number we
    are not allowed to enforce against.
    """
    max_working_voltage_v: float
    creepage_mm: float
    clearance_mm: float
    source: str


@dataclass(frozen=True)
class SpacingTable:
    """The rows for one insulation level, plus how to read between them."""
    insulation: str
    rows: tuple[SpacingRow, ...]
    # What the rows are stated FOR. Keys must be in CONDITION_LADDERS.
    row_conditions: Mapping[str, object] = field(default_factory=dict)
    interpolation: str = "next_higher_row"
    # "rms" or "peak" — recorded so a future peak-voltage table is not silently
    # read against an r.m.s. spec field.
    voltage_basis: str = "rms"

    def __post_init__(self) -> None:
        if self.interpolation not in INTERPOLATION_POLICIES:
            msg = (f"SpacingTable({self.insulation!r}).interpolation "
                   f"{self.interpolation!r} not in "
                   f"{sorted(INTERPOLATION_POLICIES)}")
            raise ValueError(msg)
        for axis in self.row_conditions:
            if axis not in CONDITION_LADDERS:
                msg = (f"SpacingTable({self.insulation!r}).row_conditions "
                       f"names unknown axis {axis!r} (known: "
                       f"{sorted(CONDITION_LADDERS)})")
                raise ValueError(msg)
        if not self.rows:
            msg = f"SpacingTable({self.insulation!r}) has no rows"
            raise ValueError(msg)


@dataclass(frozen=True)
class AltitudeFactor:
    """One row of a clearance altitude-correction ladder."""
    max_altitude_m: float
    multiplier: float
    source: str


@dataclass(frozen=True)
class SpacingStandard:
    """A pluggable spacing standard: tables + how to correct them."""
    key: str
    title: str
    edition: str
    tables: Mapping[str, SpacingTable]
    provenance: str = ""
    # Altitude at or below which no clearance correction applies (the altitude
    # the tables themselves are stated at). Empty ``altitude_factors`` means we
    # have no sourced correction ladder — anything above the base REFUSES.
    altitude_base_m: float = 2000.0
    altitude_factors: tuple[AltitudeFactor, ...] = ()
    # Altitude thins the air, so it corrects CLEARANCE. Creepage is a surface
    # path and is not altitude-dependent.
    altitude_applies_to: tuple[str, ...] = ("clearance",)


# --- the shipped standard ---------------------------------------------------

# Provenance, stated honestly: the IEC documents are paywalled and were NOT
# read directly. These four rows are the mains-band (<= 250 V r.m.s.) values
# reproduced identically by two independent vendor application notes:
#
#   [AN-AE]  Advanced Energy, "Methods of Protection, MOOPs and MOPS"
#            (E01.R00) — "At a working voltage of 240 VAC, one MOOP (basic /
#            1 layer of insulation) has a test voltage requirement of 1500 VAC
#            and a creepage distance of 2.5 mm. Two MOOP (double/2 layers of
#            insulation) has a test voltage of 3000 VAC and 5.0 mm of creepage.
#            For one MOPP, the voltage is the same but the distance is raised
#            to 4.0 mm. For two MOPP, the voltage is increased to 4000 VAC and
#            the creepage is even higher at 8.0 mm."  (creepage only)
#   [AN-MW]  Mean Well, "The Difference between MOPP and MOOP in IEC 60601-1
#            3rd" — creepage/clearance pairs: 1xMOOP 2.5 mm / 2 mm;
#            2xMOOP 5 mm / 4 mm; 1xMOPP 4 mm / 2.5 mm; 2xMOPP 8 mm / 5 mm.
#
# The MOOP rows trace to IEC 60950-1 (60601-1 §8.9 adopts 60950-1 spacing for
# operator protection); the MOPP rows to IEC 60601-1 §8.9 Table 12. Both sets
# are stated for pollution degree 2 and material group IIIb, the conservative
# FR4 assumption. A row hand-read from the IEC document itself should replace
# this block and tighten ``source``; until then every derived number reports
# which application note it came from.
_MAINS_BAND_V = 250.0
_SRC_MOOP = ("IEC 60950-1 spacing adopted by IEC 60601-1 3rd ed. §8.9 for "
             "means of operator protection; <=250 V r.m.s. band, pollution "
             "degree 2, material group IIIb. Secondary source: Mean Well "
             "app note 'The Difference between MOPP and MOOP in IEC 60601-1 "
             "3rd' (creepage independently corroborated by Advanced Energy "
             "app note E01.R00). NOT hand-read from the IEC document.")
_SRC_MOPP = ("IEC 60601-1 3rd ed. §8.9 Table 12 (means of patient "
             "protection); <=250 V r.m.s. band, pollution degree 2, material "
             "group IIIb. Secondary source: Mean Well app note 'The "
             "Difference between MOPP and MOOP in IEC 60601-1 3rd' (creepage "
             "independently corroborated by Advanced Energy app note "
             "E01.R00). NOT hand-read from the IEC document.")

_60601_CONDITIONS: dict[str, object] = {
    "pollution_degree": 2, "material_group": "IIIb"}


def _mains_table(insulation: str, creepage_mm: float, clearance_mm: float,
                 source: str) -> SpacingTable:
    return SpacingTable(
        insulation=insulation,
        rows=(SpacingRow(max_working_voltage_v=_MAINS_BAND_V,
                         creepage_mm=creepage_mm, clearance_mm=clearance_mm,
                         source=source),),
        row_conditions=dict(_60601_CONDITIONS),
        # Only one sourced band ships, so the policy is not exercised by the
        # 60601-1 data today; ``next_higher_row`` is the conservative reading
        # and the one that stays correct when lower bands are added.
        interpolation="next_higher_row",
        voltage_basis="rms",
    )


IEC_60601_1 = SpacingStandard(
    key="iec60601-1",
    title="IEC 60601-1 medical electrical equipment — basic safety",
    edition="3rd ed. (2005) + A1:2012, §8.9 spacing tables",
    tables={
        "1xMOOP": _mains_table("1xMOOP", 2.5, 2.0, _SRC_MOOP),
        "2xMOOP": _mains_table("2xMOOP", 5.0, 4.0, _SRC_MOOP),
        "1xMOPP": _mains_table("1xMOPP", 4.0, 2.5, _SRC_MOPP),
        "2xMOPP": _mains_table("2xMOPP", 8.0, 5.0, _SRC_MOPP),
    },
    provenance=("Mains band only (<=250 V r.m.s.), uncredited coating (bare "
                "board). Values from vendor application notes reproducing the "
                "standard's tables — see module source for the exact quotes."),
    altitude_base_m=2000.0,
    # IEC 60664-1 Annex F Table F.9 ("Altitude correction factors for
    # clearance correction") is the right ladder and its identity is
    # confirmable, but its VALUES could not be sourced. Shipping none means an
    # altitude above the 2000 m base refuses instead of being silently
    # under-spaced.
    altitude_factors=(),
    altitude_applies_to=("clearance",),
)

# ``functional`` insulation asks for no safety credit at all — ordinary
# netclass clearance governs. Deliberately absent from every standard's
# ``tables``; :func:`required_spacing` returns ``None`` for it.
_NO_CREDIT_INSULATION = "functional"

STANDARDS: dict[str, SpacingStandard] = {IEC_60601_1.key: IEC_60601_1}

DEFAULT_STANDARD = IEC_60601_1.key


def register_standard(standard: SpacingStandard, *, replace_existing: bool = False):
    """Plug in another standard (62368-1, 61010-1, a house rule).

    Refuses to shadow a registered key unless ``replace_existing`` — a silent
    table swap is exactly the kind of change nobody would notice until a board
    shipped under the wrong distances.
    """
    if standard.key in STANDARDS and not replace_existing:
        msg = (f"spacing standard {standard.key!r} is already registered "
               f"({STANDARDS[standard.key].title}); pass "
               f"replace_existing=True to override it deliberately")
        raise ValueError(msg)
    for name, table in standard.tables.items():
        if name != table.insulation:
            msg = (f"standard {standard.key!r} maps {name!r} to a table "
                   f"declaring insulation {table.insulation!r}")
            raise ValueError(msg)
        if name not in INSULATION_ENUM:
            msg = (f"standard {standard.key!r} declares a table for "
                   f"{name!r}, not in INSULATION_ENUM "
                   f"({sorted(INSULATION_ENUM)})")
            raise ValueError(msg)
    STANDARDS[standard.key] = standard
    return standard


def get_standard(key: str) -> SpacingStandard:
    try:
        return STANDARDS[key]
    except KeyError:
        msg = (f"unknown spacing standard {key!r} (registered: "
               f"{sorted(STANDARDS)}) — register it with "
               f"register_standard() before deriving against it")
        raise SpacingTableError(msg) from None


# --- table lookup -----------------------------------------------------------


@dataclass(frozen=True)
class SpacingRequirement:
    """What the standard demands for one domain pair, and why."""
    creepage_mm: float
    clearance_mm: float
    standard: str
    edition: str
    insulation: str
    working_voltage_v: float
    row_source: str
    # How the working voltage was measured, and what the table expects. Both
    # recorded so a derived distance can be re-checked without re-deriving it.
    working_voltage_basis: str | None = None
    table_voltage_basis: str = "rms"
    # Corrections applied on top of the raw row (altitude, …).
    adjustments: tuple[str, ...] = ()
    # Conservative substitutions and other things the reader should know.
    warnings: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            "creepage_mm": self.creepage_mm,
            "clearance_mm": self.clearance_mm,
            "standard": self.standard,
            "edition": self.edition,
            "insulation": self.insulation,
            "working_voltage_v": self.working_voltage_v,
            "working_voltage_basis": self.working_voltage_basis,
            "table_voltage_basis": self.table_voltage_basis,
            "row_source": self.row_source,
            "adjustments": list(self.adjustments),
            "warnings": list(self.warnings),
        }


def _check_conditions(table: SpacingTable, requested: Mapping[str, object],
                      *, where: str) -> list[str]:
    """Verify each requested condition is covered by the row's stated one.

    Returns the conservative-substitution warnings; raises when a request is
    MORE demanding than the row (that value is simply not in our data).
    """
    warnings: list[str] = []
    for axis, row_value in table.row_conditions.items():
        if axis not in requested:
            continue
        ladder = CONDITION_LADDERS[axis]
        req_value = requested[axis]
        if req_value not in ladder:
            msg = (f"{where}: {axis}={req_value!r} is not on the "
                   f"{axis} ladder {list(ladder)}")
            raise SpacingTableError(msg)
        if ladder.index(req_value) > ladder.index(row_value):
            msg = (f"{where}: the {table.insulation} table is stated for "
                   f"{axis}={row_value!r}, which does NOT cover the "
                   f"requested {axis}={req_value!r} (more demanding). No "
                   f"sourced row exists — refusing rather than "
                   f"extrapolating a safety distance.")
            raise SpacingTableError(msg)
        if ladder.index(req_value) < ladder.index(row_value):
            warnings.append(
                f"{axis}={req_value!r} read from the {axis}={row_value!r} "
                f"row — the derived distance is CONSERVATIVE (the standard "
                f"permits a reduction we have no sourced row for)")
    return warnings


def _read_row(table: SpacingTable, working_voltage_v: float, *,
              where: str) -> tuple[float, float, str]:
    """(creepage_mm, clearance_mm, provenance) for a working voltage."""
    rows = sorted(table.rows, key=lambda r: r.max_working_voltage_v)
    higher = [r for r in rows if r.max_working_voltage_v >= working_voltage_v]
    if not higher:
        msg = (f"{where}: working voltage {working_voltage_v:g} V exceeds the "
               f"highest sourced {table.insulation} band "
               f"({rows[-1].max_working_voltage_v:g} V). The spacing tables "
               f"shipped here cover the mains band only — refusing rather "
               f"than extrapolating a safety distance.")
        raise SpacingTableError(msg)
    upper = higher[0]
    if table.interpolation == "next_higher_row":
        return (upper.creepage_mm, upper.clearance_mm,
                (f"{upper.source} [row: <= {upper.max_working_voltage_v:g} V, "
                 f"read by next-higher-row]"))
    # linear_round_up — interpolate between the bracketing rows and round UP to
    # the next 0.1 mm so the rounding lands on the compliant side.
    lower_rows = [r for r in rows if r.max_working_voltage_v < working_voltage_v]
    if not lower_rows:
        return (upper.creepage_mm, upper.clearance_mm,
                (f"{upper.source} [row: <= {upper.max_working_voltage_v:g} V, "
                 f"below the lowest interpolation bracket]"))
    lower = lower_rows[-1]
    span = upper.max_working_voltage_v - lower.max_working_voltage_v
    frac = (working_voltage_v - lower.max_working_voltage_v) / span
    out = []
    for lo, hi in ((lower.creepage_mm, upper.creepage_mm),
                   (lower.clearance_mm, upper.clearance_mm)):
        val = lo + frac * (hi - lo)
        out.append(round(math.ceil(round(val * 10, 6)) / 10, 4))
    return (out[0], out[1],
            (f"{upper.source} [interpolated between "
             f"{lower.max_working_voltage_v:g} V and "
             f"{upper.max_working_voltage_v:g} V, rounded up to 0.1 mm]"))


def _altitude_multiplier(standard: SpacingStandard, altitude_m: float, *,
                         where: str) -> tuple[float, str | None]:
    if altitude_m <= standard.altitude_base_m:
        return 1.0, None
    ladder = sorted(standard.altitude_factors,
                    key=lambda a: a.max_altitude_m)
    covering = [a for a in ladder if a.max_altitude_m >= altitude_m]
    if not covering:
        msg = (f"{where}: altitude {altitude_m:g} m is above the "
               f"{standard.key} table base of {standard.altitude_base_m:g} m "
               f"and no sourced clearance altitude-correction row covers it "
               f"(IEC 60664-1 Annex F Table F.9). Refusing rather than "
               f"guessing a correction factor — register a standard carrying "
               f"``altitude_factors`` to derive above the base altitude.")
        raise SpacingTableError(msg)
    row = covering[0]
    return row.multiplier, (
        f"clearance x{row.multiplier:g} for altitude {altitude_m:g} m "
        f"(<= {row.max_altitude_m:g} m row; {row.source})")


def _check_voltage_basis(table: SpacingTable, basis: str | None, *,
                         where: str) -> list[str]:
    """Guard the sqrt(2) trap.

    The 60601-1 pair tables are indexed on **r.m.s.** working voltage; a real
    isolator datasheet states V_IORM as a **peak** figure. Reading one as the
    other is a 1.41x error that picks the wrong row and produces a number that
    looks authoritative. Three cases:

    * basis matches the table's ⇒ clean;
    * basis UNDECLARED ⇒ read against the table's own basis, and say so. Not a
      refusal: every spec written before the field existed would break, and
      the table's basis is the conventional reading. But it is never silent.
    * basis DECLARED and different ⇒ refuse. 60664-1 handles peak working
      voltage with a *different table* (Annex F, steady-state peak clearances),
      not with a sqrt(2) scaling of this one — and we do not ship it.
    """
    if basis is None:
        return [(f"working voltage basis is UNDECLARED and was read as "
                 f"{table.voltage_basis!r} (this table's basis). A datasheet "
                 f"V_IORM is a PEAK figure and would be sqrt(2) larger than "
                 f"the r.m.s. value this row is indexed on — declare "
                 f"working_voltage_basis to remove the ambiguity")]
    if basis != table.voltage_basis:
        msg = (f"{where}: working voltage is stated as {basis!r} but the "
               f"{table.insulation} table is indexed on "
               f"{table.voltage_basis!r}. Converting between them is not a "
               f"sqrt(2) scaling of this table — the standard uses a separate "
               f"table for peak working voltage (IEC 60664-1 Annex F), which "
               f"is not shipped here. Refusing rather than approximating.")
        raise SpacingTableError(msg)
    return []


def required_spacing(*, insulation: str, working_voltage_v: float,
                     pollution_degree: int = 2, material_group: str = "IIIb",
                     altitude_m: float = 2000.0,
                     working_voltage_basis: str | None = None,
                     standard: str = DEFAULT_STANDARD,
                     ) -> SpacingRequirement | None:
    """Required creepage + clearance (mm) for one domain-pair row.

    ``None`` when ``insulation == "functional"`` — no safety credit is claimed,
    so ordinary netclass clearance governs and no rule is written.

    ``working_voltage_basis`` (``"rms"`` / ``"peak"`` / ``"dc"``) pins how
    ``working_voltage_v`` is measured; see :func:`_check_voltage_basis` for why
    an unstated basis is a 1.41x hazard rather than a detail.

    Raises :class:`SpacingTableError` for anything the loaded standard's
    sourced rows do not cover. See the module docstring for why that is a
    refusal and not an extrapolation.
    """
    if insulation not in INSULATION_ENUM:
        msg = (f"insulation {insulation!r} not in INSULATION_ENUM "
               f"({sorted(INSULATION_ENUM)})")
        raise SpacingTableError(msg)
    if insulation == _NO_CREDIT_INSULATION:
        return None
    std = get_standard(standard)
    where = f"{std.key} {insulation}"
    table = std.tables.get(insulation)
    if table is None:
        msg = (f"{where}: standard {std.key!r} ({std.title}) ships no table "
               f"for insulation level {insulation!r} (has: "
               f"{sorted(std.tables)})")
        raise SpacingTableError(msg)

    warnings = _check_voltage_basis(table, working_voltage_basis, where=where)
    warnings += _check_conditions(
        table, {"pollution_degree": pollution_degree,
                "material_group": material_group}, where=where)
    creepage_mm, clearance_mm, row_source = _read_row(
        table, float(working_voltage_v), where=where)
    adjustments: list[str] = []
    mult, note = _altitude_multiplier(std, float(altitude_m), where=where)
    if note is not None:
        adjustments.append(note)
        if "clearance" in std.altitude_applies_to:
            clearance_mm = round(clearance_mm * mult, 4)
        if "creepage" in std.altitude_applies_to:
            creepage_mm = round(creepage_mm * mult, 4)
    return SpacingRequirement(
        creepage_mm=creepage_mm, clearance_mm=clearance_mm,
        standard=std.key, edition=std.edition, insulation=insulation,
        working_voltage_v=float(working_voltage_v), row_source=row_source,
        working_voltage_basis=working_voltage_basis,
        table_voltage_basis=table.voltage_basis,
        adjustments=tuple(adjustments), warnings=tuple(warnings),
    )


# --- domains → net classes → .kicad_dru -------------------------------------

# Prefix for the emitted domain net classes. Stable by construction: the
# ``.kicad_dru`` conditions below are written against these names, and SR-750's
# whole point is that the condition tokens do not drift.
NETCLASS_PREFIX = "ISO_"

# Lower number = higher priority in KiCad. The isolation class must win any
# pattern tie against the topology-derived Power/Ground/Signal classes; those
# start at 2 (see analysis/layout_rules.py), so 1 is the isolation slot.
NETCLASS_PRIORITY = 1


def domain_netclass(domain: str) -> str:
    """``"MAINS"`` → ``"ISO_MAINS"``. Deterministic and injective enough for a
    domain set that already refuses duplicates at parse time."""
    slug = re.sub(r"[^A-Za-z0-9]+", "_", str(domain)).strip("_").upper()
    if not slug:
        msg = f"isolation domain {domain!r} has no usable characters for a net-class name"
        raise ValueError(msg)
    return NETCLASS_PREFIX + slug


@dataclass
class IsolationRule:
    """One derived domain-pair spacing rule, ready to render."""
    domain_a: str
    domain_b: str
    netclass_a: str
    netclass_b: str
    insulation: str
    working_voltage_v: float
    creepage_mm: float
    clearance_mm: float
    standard: str
    edition: str
    row_source: str
    adjustments: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def slug(self) -> str:
        a, b = sorted((self.domain_a, self.domain_b))
        return re.sub(r"[^A-Za-z0-9]+", "_", f"{a}_{b}").strip("_")

    @property
    def clearance_rule_name(self) -> str:
        return f"iso_clearance_{self.slug}"

    @property
    def creepage_rule_name(self) -> str:
        return f"iso_creepage_{self.slug}"

    def as_dict(self) -> dict:
        return {
            "domains": [self.domain_a, self.domain_b],
            "netclasses": [self.netclass_a, self.netclass_b],
            "insulation": self.insulation,
            "working_voltage_v": self.working_voltage_v,
            "creepage_mm": self.creepage_mm,
            "clearance_mm": self.clearance_mm,
            "standard": self.standard,
            "edition": self.edition,
            "row_source": self.row_source,
            "adjustments": list(self.adjustments),
            "warnings": list(self.warnings),
            "rule_names": [self.clearance_rule_name, self.creepage_rule_name],
        }


@dataclass
class IsolationRuleSet:
    """Everything Layer 3 derived, plus what it could not derive and why."""
    standard: str
    rules: list[IsolationRule] = field(default_factory=list)
    # domain -> net class name (only domains that actually own nets).
    netclasses: dict[str, str] = field(default_factory=dict)
    # net name -> net class name.
    net_netclass: dict[str, str] = field(default_factory=dict)
    net_domains: dict[str, str] = field(default_factory=dict)
    # Pairs that produced no rule, each with a machine-readable reason.
    skipped: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def rule_names(self) -> list[str]:
        names: list[str] = []
        for r in self.rules:
            names += [r.clearance_rule_name, r.creepage_rule_name]
        return names

    def as_dict(self) -> dict:
        return {
            "standard": self.standard,
            "rules": [r.as_dict() for r in self.rules],
            "netclasses": dict(sorted(self.netclasses.items())),
            "net_netclass": dict(sorted(self.net_netclass.items())),
            "net_domains": dict(sorted(self.net_domains.items())),
            "skipped": list(self.skipped),
            "warnings": list(self.warnings),
            "counts": {"rules": len(self.rules),
                       "netclasses": len(self.netclasses),
                       "nets": len(self.net_netclass),
                       "skipped": len(self.skipped),
                       "warnings": len(self.warnings)},
        }


def _pair_spacing(pair, standard: str) -> SpacingRequirement | None:
    return required_spacing(
        insulation=pair.insulation,
        working_voltage_v=pair.working_voltage_v,
        pollution_degree=pair.pollution_degree,
        material_group=pair.material_group,
        altitude_m=pair.altitude_m,
        working_voltage_basis=getattr(pair, "working_voltage_basis", None),
        standard=standard)


def check_isolation(spec, *, standard: str = DEFAULT_STANDARD) -> dict:
    """:func:`~silkrein.core.authoring.isolation.check_isolation_topology` with each
    barrier part's own creepage and clearance held to ``standard``'s (#864).

    A certified package distance is not what a board DRC measures, so this is the
    only gate that compares it."""
    from silkrein.core.authoring.isolation import check_isolation_topology

    return check_isolation_topology(
        spec, spacing_for=lambda pair: _pair_spacing(pair, standard))


def derive_isolation_rules(spec, *, standard: str = DEFAULT_STANDARD,
                           topology: dict | None = None) -> IsolationRuleSet:
    """SR-750 — the domain-pair table → required spacing → net classes + rules.

    Net→domain membership is taken from :func:`~.isolation.check_isolation_topology`
    (explicit ``isolation_domain`` net tags, plus inheritance from every net a
    domain-tagged non-barrier part touches). Reusing the Layer-2 assignment is
    deliberate: the checker's verdict and the emitted geometry rules must be
    talking about the same nets, or the gate is checking one thing and the DRC
    another. Pass ``topology`` to reuse an already-computed verdict.

    A spec with no isolation intent returns an empty rule set (no rules, no
    net classes) — nothing is emitted and the build stays byte-identical.

    Raises :class:`SpacingTableError` when a declared pair's inputs fall
    outside the standard's sourced rows.
    """
    from silkrein.core.authoring.isolation import check_isolation_topology

    if topology is None:
        topology = check_isolation_topology(spec)
    out = IsolationRuleSet(standard=standard)
    if not topology.get("checked"):
        return out

    net_domains: dict[str, str] = dict(topology.get("net_domains") or {})
    out.net_domains = dict(sorted(net_domains.items()))
    domains_with_nets = sorted(set(net_domains.values()))
    out.netclasses = {d: domain_netclass(d) for d in domains_with_nets}
    out.net_netclass = {net: out.netclasses[dom]
                        for net, dom in sorted(net_domains.items())}

    isolation = getattr(spec, "isolation", None)
    pairs = list(isolation.pairs) if isolation is not None else []
    for pair in sorted(pairs, key=lambda p: sorted(p.key())):
        da, db = sorted((pair.domain_a, pair.domain_b))
        missing = [d for d in (da, db) if d not in out.netclasses]
        if missing:
            out.skipped.append({
                "domains": [da, db], "reason": "domain_owns_no_nets",
                "detail": (f"isolation pair {da!r}/{db!r} declares a "
                           f"requirement but domain(s) {missing} own no net "
                           f"in this spec — no net class exists to condition "
                           f"a rule on, so no spacing rule was written"),
            })
            out.warnings.append(
                f"isolation pair {da}/{db}: no rule emitted — {missing} "
                f"own no nets")
            continue
        requirement = _pair_spacing(pair, standard)
        if requirement is None:
            out.skipped.append({
                "domains": [da, db], "reason": "functional_insulation",
                "detail": (f"isolation pair {da!r}/{db!r} declares "
                           f"'functional' insulation — no safety credit is "
                           f"claimed, so ordinary net-class clearance "
                           f"governs and no rule was written"),
            })
            continue
        rule = IsolationRule(
            domain_a=da, domain_b=db,
            netclass_a=out.netclasses[da], netclass_b=out.netclasses[db],
            insulation=requirement.insulation,
            working_voltage_v=requirement.working_voltage_v,
            creepage_mm=requirement.creepage_mm,
            clearance_mm=requirement.clearance_mm,
            standard=requirement.standard, edition=requirement.edition,
            row_source=requirement.row_source,
            adjustments=list(requirement.adjustments),
            warnings=list(requirement.warnings))
        out.rules.append(rule)
        out.warnings += [f"isolation pair {da}/{db}: {w}"
                         for w in requirement.warnings]
    return out


def _pair_condition(rule: IsolationRule) -> str:
    """Symmetric net-class condition.

    Written both ways round on purpose: DRC hands the two items to the rule in
    board order, so a one-sided condition silently misses whenever the tracks
    happen to be serialized the other way. Verified against ``kicad-cli``
    10.0.0 with the segment order swapped — the symmetric form fires either
    way, and it is one token nobody has to remember.
    """
    a, b = dru_literal(rule.netclass_a), dru_literal(rule.netclass_b)
    return (f"(A.NetClass == '{a}' && B.NetClass == '{b}') || "
            f"(A.NetClass == '{b}' && B.NetClass == '{a}')")


def isolation_dru_rules(ruleset: IsolationRuleSet) -> list[str]:
    """``(rule …)`` blocks — one ``clearance`` + one ``creepage`` per pair.

    Both constraints are written for every pair, never one or the other: they
    measure different paths (through air vs along the surface) and a board can
    satisfy either alone. A slot between the domains buys creepage and does
    nothing for clearance; wide spacing buys both.
    """
    blocks: list[str] = []
    for rule in ruleset.rules:
        cond = _pair_condition(rule)
        head = (f"# {rule.domain_a} <-> {rule.domain_b}: {rule.insulation} @ "
                f"{rule.working_voltage_v:g} V per {rule.standard} "
                f"({rule.edition})\n"
                f"# {rule.row_source}\n")
        for note in rule.adjustments:
            head += f"# {note}\n"
        for note in rule.warnings:
            head += f"# NOTE: {note}\n"
        blocks.append(
            f'{head}(rule "{rule.clearance_rule_name}"\n'
            f'\t(condition "{cond}")\n'
            f"\t(constraint clearance (min {rule.clearance_mm:.4g}mm)))")
        blocks.append(
            f'(rule "{rule.creepage_rule_name}"\n'
            f'\t(condition "{cond}")\n'
            f"\t(constraint creepage (min {rule.creepage_mm:.4g}mm)))")
    return blocks


def render_isolation_dru(ruleset: IsolationRuleSet) -> str:
    """The isolation rules as a standalone ``.kicad_dru`` document."""
    from silkrein.analysis.analysis.layout_rules import render_kicad_dru
    return render_kicad_dru(isolation_dru_rules(ruleset))


def isolation_netclass_patch(net_settings: dict | None,
                             ruleset: IsolationRuleSet,
                             ) -> tuple[dict | None, list[str]]:
    """Fold the domain net classes into a ``.kicad_pro`` ``net_settings`` dict.

    Returns ``(net_settings, superseded)``. ``superseded`` names every
    ``"<net> (was <class>)"`` whose earlier pattern assignment the isolation
    class replaced — reported, never silent, because that net loses the
    topology-derived width it would otherwise have had.

    An isolation class carries the *Default* class geometry, not the derived
    spacing: the domain-pair distance is a rule between two classes, and
    putting it on the class itself would also apply it WITHIN the domain
    (mains track to mains track), which the standard never asks for.

    A spec with no isolation net classes returns ``net_settings`` unchanged —
    including ``None``, so a board-less, isolation-less spec still emits no
    ``net_settings`` key at all.
    """
    if not ruleset.netclasses:
        return net_settings, []
    ns = net_settings
    if ns is None:
        # A domain-declaring spec with no BoardSpec still needs its classes:
        # without them the .kicad_dru conditions match nothing and the whole
        # derivation is dropped between stages (the SR-544 defect class).
        ns = {"meta": {"version": 4}, "classes": [],
              "netclass_patterns": [], "netclass_assignments": None,
              "net_colors": None}
    else:
        ns = dict(ns)
        ns["classes"] = list(ns.get("classes") or [])
        ns["netclass_patterns"] = list(ns.get("netclass_patterns") or [])

    template = next((dict(c) for c in ns["classes"]
                     if c.get("name") == "Default"), None)
    existing = {c.get("name") for c in ns["classes"]}
    for _domain, cname in sorted(ruleset.netclasses.items()):
        if cname in existing:
            continue
        cls = dict(template) if template else {"name": cname}
        cls["name"] = cname
        cls["priority"] = NETCLASS_PRIORITY
        ns["classes"].append(cls)

    superseded: list[str] = []
    prior = {p.get("pattern"): p.get("netclass")
             for p in ns["netclass_patterns"]}
    ns["netclass_patterns"] = [p for p in ns["netclass_patterns"]
                               if p.get("pattern") not in ruleset.net_netclass]
    for net, cname in sorted(ruleset.net_netclass.items()):
        was = prior.get(net)
        if was is not None and was != cname:
            superseded.append(f"{net} (was {was})")
        ns["netclass_patterns"].append({"pattern": net, "netclass": cname})
    return ns, superseded


def _altered_rules(ruleset: IsolationRuleSet, dru_text: str, dru_path) -> list[str]:
    """The derived rules the file holds under their name with another text: a build
    leaves a rule somebody edited as it stands, so it may ask for less than derived."""
    out = []
    for block in isolation_dru_rules(ruleset):
        rule = block[block.index("(rule "):]
        name = rule.split('"')[1]
        if f'"{name}"' in dru_text and rule not in dru_text:
            out.append(
                f"rule {name!r} in {dru_path} is not the derived one: it was changed by "
                f"hand, or an earlier build left it. Delete it to have the derived rule "
                f"back; to ask for more than the derived distance, add a rule of another "
                f"name after it")
    return out


def verify_isolation_emitted(ruleset: IsolationRuleSet, *,
                             dru_path, pro_path, board_names: dict | None = None) -> dict:
    """SR-544-class guard: prove the derived intent REACHED the emitted files.

    Deriving without emitting, or emitting the rules without the net classes
    they condition on, is a structured failure — not a silent pass. Reads the
    files back off disk (not the in-memory dicts that produced them) and
    raises ``ValueError`` naming exactly what is missing.

    Returns a report of what was verified so the build can ship the evidence.

    ``board_names`` (SR-2943) is ``{spec net: name the board carries}`` for the
    auto-named nets the board took the schematic's name for: such a net's class
    assignment is looked for under the name it has on the board.
    """
    from pathlib import Path

    if not ruleset.rules and not ruleset.netclasses:
        return {"verified": False, "reason": "no isolation intent derived"}

    problems: list[str] = []
    dru_text = ""
    if not ruleset.rules:
        # Domains exist but nothing is enforceable: every declared pair was
        # ``functional`` (no safety credit claimed) or named a domain that
        # owns no net. The net classes still have to land — domain membership
        # is real, and SR-751's router rules will condition on it — but
        # demanding a ``.kicad_dru`` that would have no rules to carry would
        # fail a perfectly correct build.
        dru_path = None
    elif not dru_path or not Path(dru_path).exists():
        problems.append(
            f"{len(ruleset.rules)} isolation spacing rule(s) were derived but "
            f"no .kicad_dru was written (dru_path={dru_path!r}) — the DRC "
            f"gate would report zero violations on a non-compliant board")
    else:
        dru_text = Path(dru_path).read_text()
        problems += [f"derived rule {name!r} is missing from {dru_path}"
                     for name in ruleset.rule_names
                     if f'"{name}"' not in dru_text]
        problems += _altered_rules(ruleset, dru_text, dru_path)

    pro_classes: list[str] = []
    pro_patterns: dict[str, str] = {}
    if not pro_path or not Path(pro_path).exists():
        problems.append(f"no .kicad_pro at {pro_path!r} to carry the "
                        f"isolation net classes")
    else:
        doc = read_project(Path(pro_path))
        ns = doc.get("net_settings") or {}
        pro_classes = [c.get("name") for c in (ns.get("classes") or [])]
        pro_patterns = {named_net(p.get("pattern") or ""): p.get("netclass")
                        for p in (ns.get("netclass_patterns") or [])}
        problems += [
            (f"isolation net class {cname!r} is missing from {pro_path} — "
             f"the .kicad_dru conditions reference a class the board does "
             f"not define, so every rule is inert")
            for cname in sorted(set(ruleset.netclasses.values()))
            if cname not in pro_classes]
        for net, cname in sorted(ruleset.net_netclass.items()):
            got = pro_patterns.get((board_names or {}).get(net, net))
            if got != cname:
                problems.append(
                    f"net {net!r} is not assigned to isolation class "
                    f"{cname!r} in {pro_path} (got "
                    f"{got!r}) — its domain membership was "
                    f"dropped between derivation and emit")
    if problems:
        msg = ("build_project: isolation spacing intent was derived but did "
               "not reach the emitted bundle (a dropped-clearance failure):\n  "
               + "\n  ".join(problems))
        raise ValueError(msg)
    return {
        "verified": True,
        "dru": str(dru_path) if dru_path else None,
        "pro": str(pro_path),
        "rules_in_dru": list(ruleset.rule_names),
        "netclasses_in_pro": sorted(set(ruleset.netclasses.values())),
        "nets_assigned": dict(sorted(ruleset.net_netclass.items())),
    }


__all__ = [
    "CONDITION_LADDERS",
    "DEFAULT_STANDARD",
    "IEC_60601_1",
    "INTERPOLATION_POLICIES",
    "NETCLASS_PREFIX",
    "NETCLASS_PRIORITY",
    "STANDARDS",
    "AltitudeFactor",
    "IsolationRule",
    "IsolationRuleSet",
    "SpacingRequirement",
    "SpacingRow",
    "SpacingStandard",
    "SpacingTable",
    "SpacingTableError",
    "derive_isolation_rules",
    "domain_netclass",
    "get_standard",
    "isolation_dru_rules",
    "isolation_netclass_patch",
    "register_standard",
    "render_isolation_dru",
    "required_spacing",
    "verify_isolation_emitted",
]
