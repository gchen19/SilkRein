"""Isolation / safety ratings from datasheet PDFs — issue SR-753.

The component leg of the SR-747 safety-spacing epic. ``authoring/isolation.py``
(SR-748) already carries :class:`~kicad_mcp.authoring.isolation.BarrierRating` —
the *declared* rating a spec author writes down. This module supplies the
evidence behind that declaration: the numbers actually printed in the
datasheet's safety / insulation-characteristics table.

Deterministic, not generative
-----------------------------
Same rule as :mod:`kicad_mcp.datasheets.thermal_table`, and here it is a
safety rule rather than a cost one: a fabricated creepage distance is
indistinguishable downstream from a certified one, and it would be used to
justify a mains-adjacent layout. So this is a text parser over
``pdftotext -layout`` output — no model call, no WebFetch summary, no recall.
Every harvested number carries the source line it came from.

Three real dialects are handled, taken from datasheets that were actually
fetched (see ``tests/datasets/isolation/PROVENANCE.md``):

* **TI, multi-package** (ISO7741 §5.6 "Insulation Specifications") — symbol
  column, then one value column per package variant::

       CLR   External clearance   Shortest terminal-to-terminal ...   >8    >3.7   mm
       DTI                        Minimum internal gap                >17   >17    μm

  Two package columns (``DW-16`` / ``DBQ-16``) declared in a header line
  above the table; DTI in **μm**, not mm.

* **TI, single-column** (ISO1541 §6.6) — same symbols, one value column,
  DTI in **mm** (``0.014``).

* **Vishay, prose** (VOM617A "Safety and Insulation Ratings", 4N25
  "Absolute Maximum Ratings / Coupler") — no symbol column for the
  distances, the label spells the parameter out, and the value may wrap to
  the following line::

       Creepage distance                                        ≥5    mm
       Insulation thickness                            DTI      ≥ 0.4 mm

What is *not* inferred
----------------------
The MOOP/MOPP insulation level is **never** extracted. Datasheets state
withstand/working voltages and the standards a part is certified to
(DIN EN 60747-17, UL 1577, …); the means-of-protection count for a given
application is an assessment made against the equipment standard, not a
number in the table. :meth:`IsolationData.to_barrier_rating` therefore
leaves ``insulation`` for the spec author and says so.

Anything the datasheet does not state is recorded as **declared-unknown**
(``None`` plus an entry in :attr:`IsolationData.unknown`), never guessed.
Downstream (:mod:`kicad_mcp.footprints.isolation_parts`) treats unknown as
*unverified*, which is a distinct verdict from *satisfied*.
"""
from __future__ import annotations

import re
import subprocess
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

# --- rating kinds ---------------------------------------------------------
# Canonical unit is baked into the name so a bare float is never ambiguous.

CREEPAGE_MM = "creepage_mm"
CLEARANCE_MM = "clearance_mm"
DTI_MM = "dti_mm"
CTI_V = "cti_v"
MATERIAL_GROUP = "material_group"
POLLUTION_DEGREE = "pollution_degree"
WORKING_VOLTAGE_VPK = "working_voltage_vpk"      # VIORM
TRANSIENT_VOLTAGE_VPK = "transient_voltage_vpk"  # VIOTM
IMPULSE_VOLTAGE_VPK = "impulse_voltage_vpk"      # VIMP
SURGE_VOLTAGE_VPK = "surge_voltage_vpk"          # VIOSM
WITHSTAND_VOLTAGE_VRMS = "withstand_voltage_vrms"  # VISO (UL 1577, 1 min)

#: Every kind this module knows how to harvest, in report order.
KINDS: tuple[str, ...] = (
    CREEPAGE_MM, CLEARANCE_MM, DTI_MM, CTI_V, MATERIAL_GROUP,
    POLLUTION_DEGREE, WORKING_VOLTAGE_VPK, TRANSIENT_VOLTAGE_VPK,
    IMPULSE_VOLTAGE_VPK, SURGE_VOLTAGE_VPK, WITHSTAND_VOLTAGE_VRMS,
)

_KIND_LABEL: dict[str, str] = {
    CREEPAGE_MM: "external creepage (across the package surface)",
    CLEARANCE_MM: "external clearance (through air)",
    DTI_MM: "distance through insulation (internal)",
    CTI_V: "comparative tracking index",
    MATERIAL_GROUP: "IEC 60664-1 material group",
    POLLUTION_DEGREE: "pollution degree",
    WORKING_VOLTAGE_VPK: "maximum repetitive peak working voltage (VIORM)",
    TRANSIENT_VOLTAGE_VPK: "maximum transient isolation voltage (VIOTM)",
    IMPULSE_VOLTAGE_VPK: "maximum impulse voltage (VIMP)",
    SURGE_VOLTAGE_VPK: "maximum surge isolation voltage (VIOSM)",
    WITHSTAND_VOLTAGE_VRMS: "withstand isolation voltage, 1 min (VISO)",
}

#: Kinds whose value is a distance in mm.
_DISTANCE_KINDS = frozenset({CREEPAGE_MM, CLEARANCE_MM, DTI_MM})
#: Kinds whose value is a voltage in volts.
_VOLTAGE_KINDS = frozenset({
    WORKING_VOLTAGE_VPK, TRANSIENT_VOLTAGE_VPK, IMPULSE_VOLTAGE_VPK,
    SURGE_VOLTAGE_VPK, WITHSTAND_VOLTAGE_VRMS, CTI_V,
})
#: Kinds whose value is a plain integer with no unit.
_COUNT_KINDS = frozenset({POLLUTION_DEGREE})
#: Kinds that may legitimately print no unit at all — the last cell on the
#: row is the value. CTI is a voltage but Vishay prints it bare.
_BARE_OK_KINDS = frozenset({POLLUTION_DEGREE, CTI_V})
#: Kinds whose value is a roman-numeral token.
_ROMAN_KINDS = frozenset({MATERIAL_GROUP})

#: Plausibility windows. A parse outside these is a mis-read, not a rating.
_RANGE: dict[str, tuple[float, float]] = {
    CREEPAGE_MM: (0.05, 100.0),
    CLEARANCE_MM: (0.05, 100.0),
    DTI_MM: (0.001, 10.0),
    CTI_V: (50.0, 1000.0),
    POLLUTION_DEGREE: (1.0, 3.0),
    WORKING_VOLTAGE_VPK: (10.0, 20000.0),
    TRANSIENT_VOLTAGE_VPK: (100.0, 50000.0),
    IMPULSE_VOLTAGE_VPK: (100.0, 50000.0),
    SURGE_VOLTAGE_VPK: (100.0, 50000.0),
    WITHSTAND_VOLTAGE_VRMS: (100.0, 50000.0),
}

# --- barrier types (shares the vocabulary of authoring/isolation.py) ------

#: Document phrases → BARRIER_TYPE_ENUM member. Order matters: the more
#: specific device families are tested first (a photo-MOSFET relay datasheet
#: also says "optically coupled").
_TYPE_PHRASES: tuple[tuple[str, str], ...] = (
    ("solid state relay", "relay"),
    ("solid-state relay", "relay"),
    ("photo mosfet", "relay"),
    ("photomosfet", "relay"),
    ("digital isolator", "digital_isolator"),
    ("digital isolators", "digital_isolator"),
    ("capacitive isolation barrier", "digital_isolator"),
    ("optocoupler", "optocoupler"),
    ("opto-coupler", "optocoupler"),
    ("optoisolator", "optocoupler"),
    ("opto-isolator", "optocoupler"),
    ("photocoupler", "optocoupler"),
    ("phototransistor output", "optocoupler"),
    ("photodarlington output", "optocoupler"),
    ("isolation transformer", "transformer"),
    ("gate drive transformer", "transformer"),
    ("y-capacitor", "capacitor"),
    ("y capacitor", "capacitor"),
    ("class y2", "capacitor"),
    ("class y1", "capacitor"),
    ("safety capacitor", "capacitor"),
)

# --- text normalization ---------------------------------------------------

def _normalize(text: str) -> str:
    """Fold the typographic variants vendors use, WITHOUT changing widths.

    Column positions carry the package attribution in the multi-column
    dialect, so every substitution here is length-preserving (μ→u, ≥→>,
    non-breaking space→space). NFKC is applied first and can change widths,
    so it runs only when it does not (the common case for these tables); a
    width-changing NFKC result is discarded rather than silently shifting
    every column.
    """
    folded = unicodedata.normalize("NFKC", text)
    if len(folded) == len(text):
        text = folded
    return text.translate(_FOLD_MAP)


#: Length-preserving character folds, written as escapes so the source stays
#: ASCII. Every entry is a typographic variant these vendors actually print,
#: and every replacement is exactly one character wide — column positions
#: carry the package attribution in the multi-column dialect.
_FOLD_MAP = str.maketrans({
    "\u00b5": "u",   # MICRO SIGN
    "\u03bc": "u",   # GREEK SMALL LETTER MU
    "\u2265": ">",   # GREATER-THAN OR EQUAL TO
    "\u2264": "<",   # LESS-THAN OR EQUAL TO
    "\u2248": "~",   # ALMOST EQUAL TO
    "\u2245": "~",   # APPROXIMATELY EQUAL TO
    "\u2243": "~",   # ASYMPTOTICALLY EQUAL TO
    "\u00d7": "x",   # MULTIPLICATION SIGN, as in "1.2 x VIORM"
    "\u00a0": " ",   # NO-BREAK SPACE
    "\u2007": " ",   # FIGURE SPACE
    "\u202f": " ",   # NARROW NO-BREAK SPACE
    "\u2013": "-",   # EN DASH
    "\u2014": "-",   # EM DASH
    "\u2212": "-",   # MINUS SIGN
})


# --- line classification --------------------------------------------------

def _symbol_is_a_row_head(line: str, sym: str) -> bool:
    """True when ``sym`` opens this table row, rather than appearing in a
    formula inside one.

    Every isolation datasheet re-uses its own symbols inside the partial-
    discharge test conditions — ``Vini = VIOTM, tini = 60 s``,
    ``Vpd(m) = 1.2 x VIORM = 680 VPK``, ``VTEST = 1.2 x VISO``. Those lines
    carry real-looking numbers (680, 1062) that are *test stimuli derived
    from* the rating, not the rating; harvesting one would silently
    overwrite a part's working voltage with a conditioning voltage.

    The discriminator is geometry, not content: the symbol dialects (TI,
    ADI) print the symbol in its own left-hand column, so a row head is
    **line-initial and followed by column padding** — two or more spaces,
    or nothing. A wrapped test condition can start a line with a symbol too
    (``VIOTM, tini = 60 s; Vpd(m) = 1.2 x VIORM = 680 VPK``), but it is
    followed by punctuation, not a column gap. Vendors who print no symbol
    column (Vishay) are matched by phrase instead, so nothing is lost by
    being strict here.
    """
    return re.match(rf"\s*{re.escape(sym)}(?:\s\s|\s*$)", line) is not None


#: Symbol column -> kind. TI/ADI print the symbol in its own left column.
_SYMBOL_KINDS: tuple[tuple[str, str], ...] = (
    ("CPG", CREEPAGE_MM), ("CLR", CLEARANCE_MM), ("DTI", DTI_MM),
    ("VIORM", WORKING_VOLTAGE_VPK), ("VIOTM", TRANSIENT_VOLTAGE_VPK),
    ("VIOSM", SURGE_VOLTAGE_VPK), ("VIMP", IMPULSE_VOLTAGE_VPK),
    ("VISO", WITHSTAND_VOLTAGE_VRMS), ("CTI", CTI_V),
)

#: Whitespace-and-punctuation-stripped label fragments -> kind, for the
#: vendors that print no symbol column. Order matters: "clearance" would
#: otherwise steal "internal clearance", which is DTI's test condition.
_PHRASE_KINDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("distancethroughtheinsulation", "distancethroughinsulation",
      "insulationthickness", "isolationthickness", "internalplasticgap",
      "minimuminternalgap"), DTI_MM),
    (("creepage", "externaltrackingpath", "trackingpath"), CREEPAGE_MM),
    (("externalairgap",), CLEARANCE_MM),
    (("comparativetrackingindex",), CTI_V),
    (("materialgroup",), MATERIAL_GROUP),
    (("pollutiondegree",), POLLUTION_DEGREE),
    (("maximumrepetitivepeakisolationvoltage",), WORKING_VOLTAGE_VPK),
    (("maximumtransientisolationvoltage",), TRANSIENT_VOLTAGE_VPK),
    (("maximumsurgeisolationvoltage",), SURGE_VOLTAGE_VPK),
    (("maximumimpulsevoltage",), IMPULSE_VOLTAGE_VPK),
    (("isolationtestvoltage", "withstandisolationvoltage",
      "maximumwithstandingisolationvoltage",
      "maximumratedwithstandingisolationvoltage"), WITHSTAND_VOLTAGE_VRMS),
)


def _classify(line: str) -> str | None:
    """Which isolation rating, if any, does this line name?

    Symbol match first (TI prints ``CLR`` / ``CPG`` / ``DTI`` in their own
    column, unambiguous), then the description phrase (Vishay spells it out
    and prints no symbol for the distances).
    """
    s = _normalize(line)
    compact = re.sub(r"[\s\-_(),.]+", "", s.lower())

    for sym, kind in _SYMBOL_KINDS:
        if _symbol_is_a_row_head(s, sym):
            return kind
    for fragments, kind in _PHRASE_KINDS:
        if any(f in compact for f in fragments):
            return kind
    # "Clearance distance" / "External clearance", but NOT DTI's condition
    # line "Minimum internal gap (internal clearance)" — which the DTI
    # fragments above have already claimed when it carries its own label.
    if "clearance" in compact and "internal" not in compact:
        return CLEARANCE_MM
    return None


# --- unit handling --------------------------------------------------------

# Distances. Unit tokens are matched as whole tokens against the value's
# right-hand neighbourhood, so "mm" inside "mm/s" will not match.
_DISTANCE_UNITS: tuple[tuple[str, float], ...] = (
    ("mm", 1.0), ("um", 1e-3), ("mil", 0.0254), ("cm", 10.0),
)
_VOLTAGE_UNITS: tuple[tuple[str, float], ...] = (
    ("kvrms", 1000.0), ("kvpk", 1000.0), ("kvdc", 1000.0), ("kv", 1000.0),
    ("vrms", 1.0), ("vpk", 1.0), ("vpeak", 1.0), ("vdc", 1.0), ("v", 1.0),
)

_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9])(kVRMS|kVPK|kVDC|kV|VRMS|VPK|Vpeak|VDC|V|mm|um|mil|cm)"
    r"(?![A-Za-z0-9])")


def _unit_scale(kind: str, token: str) -> float | None:
    t = token.lower()
    table = (_DISTANCE_UNITS if kind in _DISTANCE_KINDS
             else _VOLTAGE_UNITS if kind in _VOLTAGE_KINDS else ())
    for name, scale in table:
        if t == name:
            return scale
    return None


# A numeric cell, optionally qualified: ">8", ">= 0.4", "~1", "1012".
_CELL_RE = re.compile(r"(?<![A-Za-z0-9./-])([><~]?)\s*(\d+(?:\.\d+)?)"
                      r"(?![\d.]*\s*[eE][-+]?\d)(?![A-Za-z0-9./-])")
# Roman-numeral cell for the material group: I, II, IIIa, IIIb (or I-IV
# ranges, which belong to the overvoltage-category row and are rejected).
_ROMAN_RE = re.compile(r"(?<![A-Za-z0-9-])(I{1,3}[ab]?|IV)(?![A-Za-z0-9-])")


@dataclass
class _Cell:
    """One numeric (or roman) token with its character span in the line."""
    text: str
    qualifier: str
    value: float | None
    start: int
    end: int


def _cells(line: str) -> list[_Cell]:
    return [_Cell(text=m.group(0).strip(), qualifier=m.group(1),
                  value=float(m.group(2)), start=m.start(2), end=m.end(2))
            for m in _CELL_RE.finditer(line)]


# --- package-column header detection --------------------------------------

# A package variant column head: DW-16, DBQ-16, SOIC-8, DWW-16, R-PDSO-G16.
_PKG_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z]{1,6}(?:-[A-Z0-9]{1,6})+)"
                           r"(?![A-Za-z0-9])")


@dataclass
class _Column:
    name: str
    start: int
    end: int

    @property
    def mid(self) -> float:
        return (self.start + self.end) / 2.0


def _header_index(lines: list[str]) -> dict[int, list[_Column]]:
    """Every package-column header in the document, by line number.

    A header is a line whose entire content is 2+ package-shaped tokens —
    exactly the ``DW-16     DBQ-16`` row TI prints under ``VALUE``. Anything
    with prose on it is not a header.

    Indexing the whole document (rather than searching a fixed window back
    from each row) is deliberate: TI's insulation table runs 40+ physical
    lines with the header printed once at the top, so a bounded look-back
    loses the column names halfway down the table and silently degrades the
    rows underneath to single-column parsing.
    """
    out: dict[int, list[_Column]] = {}
    for i, raw in enumerate(lines):
        stripped = raw.strip()
        if not stripped:
            continue
        toks = list(_PKG_TOKEN_RE.finditer(raw))
        if len(toks) < 2:
            continue
        covered = sum(m.end() - m.start() for m in toks)
        # Compare against the line's non-whitespace length: the header row is
        # nothing but package names separated by column padding.
        if covered < len(re.sub(r"\s+", "", stripped)):
            continue          # prose on the line ⇒ not a bare header row
        out[i] = [_Column(name=m.group(1), start=m.start(), end=m.end())
                  for m in toks]
    return out


def _columns_for(headers: dict[int, list[_Column]], i: int) -> list[_Column]:
    """The nearest package-column header above line ``i``.

    ``[]`` for the single-column dialects (ISO1541, both Vishay parts),
    which is the signal to attribute every value to the part as a whole.
    """
    best = -1
    for h in headers:
        if h < i and h > best:
            best = h
    return headers.get(best, [])


# --- data model -----------------------------------------------------------

@dataclass
class IsolationEntry:
    """One harvested safety rating, with everything needed to judge it."""
    kind: str
    value: float | str
    unit: str
    qualifier: str = ""          # "", ">", "<", "~" as printed
    package: str | None = None   # value column, when the table has several
    source_line: str = ""
    page: int | None = None

    @property
    def label(self) -> str:
        return _KIND_LABEL.get(self.kind, self.kind)

    def to_dict(self) -> dict:
        return {
            "kind": self.kind, "label": self.label, "value": self.value,
            "unit": self.unit, "qualifier": self.qualifier,
            "package": self.package, "page": self.page,
            "source_line": self.source_line.strip()[:220],
        }


@dataclass
class IsolationData:
    """Every safety rating found for one part, plus the declared-unknowns.

    ``unknown`` is load-bearing: it is the list of kinds the datasheet did
    not state, and it is what makes a missing creepage distance read as
    *unverified* downstream instead of silently absent.
    """
    entries: list[IsolationEntry] = field(default_factory=list)
    part: str | None = None
    source: str | None = None
    barrier_type: str | None = None
    barrier_type_evidence: str | None = None
    packages: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    # -- lookup ------------------------------------------------------------

    def of_kind(self, kind: str, package: str | None = None,
                ) -> list[IsolationEntry]:
        out = [e for e in self.entries if e.kind == kind]
        if package:
            pk = package.upper()
            exact = [e for e in out if e.package
                     and e.package.upper() == pk]
            # A part-wide row (no package column) applies to every package.
            wide = [e for e in out if e.package is None]
            if exact or wide:
                return exact + wide
        return out

    def rating(self, kind: str, package: str | None = None) -> float | str | None:
        """The value to *claim* for ``kind`` — the conservative one.

        Datasheets print several rows per symbol when a part has device
        variants (ISO7741's VIORM is 2121 VPK for ISO774x and 1414 VPK for
        ISO7741B). Selecting the minimum means a part is never credited with
        a rating some orderable variant of it does not have. Roman-numeral
        kinds return the single distinct value or ``None`` when they
        disagree.
        """
        found = self.of_kind(kind, package)
        if not found:
            return None
        if kind in _ROMAN_KINDS:
            vals = {e.value for e in found}
            return next(iter(vals)) if len(vals) == 1 else None
        return min(float(e.value) for e in found)

    @property
    def unknown(self) -> list[str]:
        """Kinds this datasheet does not state — declared-unknown, not zero."""
        return [k for k in KINDS if not self.of_kind(k)]

    # -- handoff to the authoring schema -----------------------------------

    def to_barrier_rating(self, package: str | None = None,
                          sides: list[list[str]] | None = None) -> dict:
        """Draft the spec's ``isolation_rating`` block from what was read.

        Returns ``{"rating": {...}, "unsourced": [...], "not_in_schema":
        {...}, "notes": [...]}``:

        * ``rating`` carries only the fields
          :class:`~kicad_mcp.authoring.isolation.BarrierRating` accepts
          today, and omits any the datasheet did not state.
        * ``insulation`` is **never** filled in — the MOOP/MOPP count is an
          assessment against the equipment standard, not a datasheet number.
          It is listed in ``unsourced`` so ``parse_spec`` failing on the
          draft is the expected, loud outcome rather than a silent default.
        * ``not_in_schema`` holds the extracted ratings ``BarrierRating``
          has no field for (transient/impulse/surge/withstand voltage, DTI,
          CTI, material group, pollution degree). They are reported rather
          than dropped — dropping cross-stage intent is the SR-544 defect
          class this epic is explicitly guarding against.
        """
        rating: dict = {}
        unsourced: list[str] = []
        notes: list[str] = []

        if self.barrier_type:
            rating["type"] = self.barrier_type
        else:
            unsourced.append("type")
            notes.append(
                "barrier type not stated in the fetched text — declare it "
                "explicitly (one of the BARRIER_TYPE_ENUM members)")

        vw = self.rating(WORKING_VOLTAGE_VPK, package)
        if vw is not None:
            rating["working_voltage_v"] = vw
            notes.append(
                "working_voltage_v is VIORM (maximum repetitive PEAK working "
                "voltage). A pair table stated in Vrms must be compared on "
                "the same basis — VIORM is not Vrms.")
        else:
            unsourced.append("working_voltage_v")

        for kind, key in ((CREEPAGE_MM, "creepage_mm"),
                          (CLEARANCE_MM, "clearance_mm")):
            v = self.rating(kind, package)
            if v is not None:
                rating[key] = v
            else:
                unsourced.append(key)

        unsourced.append("insulation")
        notes.append(
            "insulation (MOOP/MOPP) is deliberately NOT extracted: no "
            "datasheet states a means-of-protection count, it is an "
            "assessment against the equipment standard.")
        unsourced.append("sides")
        if sides:
            rating["sides"] = sides
        else:
            notes.append(
                "sides (the galvanic pad partition) comes from the pinout, "
                "not the safety table — declare it from the part's symbol.")

        not_in_schema = {}
        for kind in (DTI_MM, TRANSIENT_VOLTAGE_VPK, IMPULSE_VOLTAGE_VPK,
                     SURGE_VOLTAGE_VPK, WITHSTAND_VOLTAGE_VRMS, CTI_V,
                     MATERIAL_GROUP, POLLUTION_DEGREE):
            v = self.rating(kind, package)
            if v is not None:
                not_in_schema[kind] = v

        return {"rating": rating, "unsourced": sorted(set(unsourced)),
                "not_in_schema": not_in_schema, "notes": notes,
                "package": package}

    # -- handoff to selection ---------------------------------------------

    def to_candidate(self, package: str | None = None,
                     mpn: str | None = None,
                     manufacturer: str | None = None) -> dict:
        """A candidate dict for :mod:`kicad_mcp.footprints.isolation_parts`.

        Absent ratings are ``None`` — never 0 and never omitted, so the
        selector can tell "does not qualify" from "cannot be verified".
        """
        return {
            "mpn": mpn or self.part,
            "manufacturer": manufacturer,
            "package": package,
            "type": self.barrier_type,
            "insulation": None,     # never extractable — see to_barrier_rating
            "working_voltage_v": self.rating(WORKING_VOLTAGE_VPK, package),
            "transient_voltage_v": self.rating(TRANSIENT_VOLTAGE_VPK, package),
            "impulse_voltage_v": self.rating(IMPULSE_VOLTAGE_VPK, package),
            "withstand_voltage_v": self.rating(WITHSTAND_VOLTAGE_VRMS, package),
            "creepage_mm": self.rating(CREEPAGE_MM, package),
            "clearance_mm": self.rating(CLEARANCE_MM, package),
            "dti_mm": self.rating(DTI_MM, package),
            "cti_v": self.rating(CTI_V, package),
            "material_group": self.rating(MATERIAL_GROUP, package),
            "pollution_degree": self.rating(POLLUTION_DEGREE, package),
            "source": self.source,
            "unknown": self.unknown,
        }

    def to_dict(self) -> dict:
        return {
            "part": self.part, "source": self.source,
            "barrier_type": self.barrier_type,
            "barrier_type_evidence": self.barrier_type_evidence,
            "packages": list(self.packages),
            "entries": [e.to_dict() for e in self.entries],
            "ratings": {
                pkg or "_part": {
                    k: self.rating(k, pkg) for k in KINDS
                    if self.rating(k, pkg) is not None
                }
                for pkg in (self.packages or [None])
            },
            "unknown": self.unknown,
            "warnings": list(self.warnings),
        }


# --- parsing --------------------------------------------------------------

def classify_barrier_type(text: str) -> tuple[str | None, str | None]:
    """Infer the barrier family from the document's own words.

    Returns ``(type, evidence_phrase)``; ``(None, None)`` when nothing in
    the text names a family — an honest unknown, since guessing the family
    would silently pick which side of a barrier the checker bonds.
    """
    # Collapse every run of whitespace: cover titles wrap mid-phrase
    # ("… Quad-Channel Digital\n     Isolators"), and a newline between the
    # two words is not a different device family.
    low = re.sub(r"\s+", " ", _normalize(text).lower())
    for phrase, kind in _TYPE_PHRASES:
        if phrase in low:
            return kind, phrase
    return None, None


def _value_from_block(kind: str, block: list[tuple[int, str]],
                      columns: list[_Column],
                      ) -> list[tuple[float | str, str, str, str, str | None]]:
    """Harvest ``(value, unit, qualifier, source_line, package)`` per row.

    ``block`` is the classified line plus the wrapped continuation lines
    that belong to the same table row. Two attribution strategies:

    * **columns known** — a cell counts only when its span lands on a
      package column (nearest midpoint within half the inter-column gap).
      That is also what keeps test-condition numbers ("VIO = 500 V",
      "IEC 60112") out: they sit far to the left of the value region.
    * **no columns** — the cell immediately to the left of a unit token on
      the same line wins; failing that, the last cell on the line. Vishay's
      prose rows put the condition's numbers before the label and the value
      last, so last-cell is the right tiebreak there.
    """
    out: list[tuple[float | str, str, str, str, str | None]] = []

    if kind in _ROMAN_KINDS:
        for _, line in block:
            for m in _ROMAN_RE.finditer(line):
                col = None
                if columns:
                    col = _nearest_column(m.start(), m.end(), columns)
                    if col is None:
                        continue
                if m.group(1) == "IV":
                    continue          # overvoltage-category range, not a group
                out.append((m.group(1), "", "", line,
                            col.name if col else None))
        return out

    # The unit for the row: the first unit token anywhere in the block that
    # is valid for this kind. TI prints it once at the right of the row.
    unit_tok = ""
    scale = 1.0
    for _, line in block:
        for m in _UNIT_RE.finditer(line):
            s = _unit_scale(kind, m.group(1))
            if s is not None:
                unit_tok, scale = m.group(1), s
                break
        if unit_tok:
            break

    if kind in _COUNT_KINDS:
        scale, unit_tok = 1.0, ""
    elif not unit_tok and kind not in _BARE_OK_KINDS:
        return out                     # no unit ⇒ not this row's value

    for _, line in block:
        cells = _cells(line)
        if not cells:
            continue
        picked: list[tuple[_Cell, str | None]] = []
        if columns:
            for c in cells:
                col = _nearest_column(c.start, c.end, columns)
                if col is not None:
                    picked.append((c, col.name))
        else:
            picked = [(c, None) for c in _pick_uncolumned(kind, line, cells)]
        for c, pkg in picked:
            assert c.value is not None
            val = c.value * scale
            lo, hi = _RANGE.get(kind, (float("-inf"), float("inf")))
            if not (lo <= val <= hi):
                continue
            out.append((val, _canonical_unit(kind), c.qualifier, line, pkg))
    return out


def _canonical_unit(kind: str) -> str:
    if kind in _DISTANCE_KINDS:
        return "mm"
    if kind in _VOLTAGE_KINDS:
        return "V"
    return ""


def _nearest_column(start: int, end: int, columns: list[_Column],
                    ) -> _Column | None:
    """The value column this cell belongs to, or None when it is outside
    the value region entirely (a test-condition number)."""
    mid = (start + end) / 2.0
    left = min(c.start for c in columns)
    right = max(c.end for c in columns)
    span = max(right - left, 1)
    if mid < left - span or mid > right + span:
        return None
    return min(columns, key=lambda c: abs(c.mid - mid))


def _pick_uncolumned(kind: str, line: str, cells: list[_Cell]) -> list[_Cell]:
    """Single-column dialect: the cell that owns the row's value.

    Prefer the cell immediately left of a unit token valid for ``kind``;
    that pins ``≥ 0.4   mm`` and rejects the ``60747-5-5`` in the test
    condition. With no usable unit token on this line, fall back to the
    last cell — Vishay puts conditions first and the value last.
    """
    best: _Cell | None = None
    for m in _UNIT_RE.finditer(line):
        if _unit_scale(kind, m.group(1)) is None:
            continue
        left = [c for c in cells if c.end <= m.start()]
        if left:
            cand = left[-1]
            if best is None or cand.end > best.end:
                best = cand
    if best is not None:
        return [best]
    if kind in _BARE_OK_KINDS:
        # No unit on the row (Vishay prints CTI and pollution degree
        # unitless). The value is the last cell — the vendors put the test
        # condition's numbers ("DIN IEC 112/VDE 0303, part 1") first.
        return [cells[-1]]
    return []


def _row_block(lines: list[str], i: int) -> list[tuple[int, str]]:
    """The classified line at ``i`` plus its wrapped continuation lines.

    Only consulted when the classified line itself yields no value — see
    :func:`parse_isolation_text`. TI wraps a long parameter name so the
    symbol lands on a line with no numbers and the values sit on the lines
    above and below (ISO7741's VIORM); Vishay wraps the label so the value
    lands on the next line (4N25's "Isolation thickness between emitter
    and" / "≥ 0.4  mm"). The window is small (2 either side) and stops at a
    blank line or another classified row, so one row cannot steal its
    neighbour's numbers.
    """
    block: list[tuple[int, str]] = [(i, lines[i])]
    for step in (-1, 1):
        for k in range(1, 3):
            j = i + step * k
            if j < 0 or j >= len(lines):
                break
            if not lines[j].strip():
                break
            if _classify(lines[j]) is not None:
                break
            block.append((j, lines[j]))
    block.sort()
    return block


def parse_isolation_text(text: str, page: int | None = None,
                         ) -> list[IsolationEntry]:
    """Harvest isolation ratings from ``pdftotext -layout`` output.

    ``-layout`` is mandatory: the package attribution in the multi-column
    dialect is character-column geometry, and it is gone without it.
    """
    text = _normalize(text)
    lines = text.splitlines()
    headers = _header_index(lines)
    entries: list[IsolationEntry] = []
    seen: set[tuple] = set()

    for i, raw in enumerate(lines):
        kind = _classify(raw)
        if kind is None:
            continue
        if "...." in raw:
            continue                   # table-of-contents dotted leader
        columns = _columns_for(headers, i)
        # The row's OWN line first. Widening to the wrapped continuation
        # lines is a fallback, never an addition: the line above a symbol
        # row is routinely the previous row's data ("Rated mains voltage
        # <= 300 VRMS  I-III" sits directly above ISO1541's VIORM), and
        # absorbing it hands the working-voltage row a mains-category
        # number.
        found = _value_from_block(kind, [(i, raw)], columns)
        if not found:
            found = _value_from_block(kind, _row_block(lines, i), columns)
        for value, unit, qualifier, src, pkg in found:
            key = (kind, value, pkg)
            if key in seen:
                continue
            seen.add(key)
            entries.append(IsolationEntry(
                kind=kind, value=value, unit=unit, qualifier=qualifier,
                package=pkg, source_line=src, page=page))
    return entries


def pdf_to_text(pdf_path: Path | str, first_page: int | None = None,
                last_page: int | None = None, timeout_s: float = 120.0) -> str:
    """``pdftotext -layout`` — layout mode is required, table columns
    collapse without it. Raises RuntimeError when poppler is missing."""
    cmd = ["pdftotext", "-layout"]
    if first_page:
        cmd += ["-f", str(first_page)]
    if last_page:
        cmd += ["-l", str(last_page)]
    cmd += [str(pdf_path), "-"]
    try:
        p = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout_s,
                           check=False)
    except FileNotFoundError as exc:
        msg = ("pdftotext not found — install poppler-utils "
               "(apt install poppler-utils)")
        raise RuntimeError(msg) from exc
    except subprocess.TimeoutExpired as exc:
        # TimeoutExpired.stdout/.stderr come back as bytes even with text=True.
        msg = f"pdftotext timed out after {timeout_s}s"
        raise RuntimeError(msg) from exc
    if p.returncode != 0:
        msg = (f"pdftotext failed ({p.returncode}): "
               f"{p.stderr.decode('utf-8', 'replace')[:300]}")
        raise RuntimeError(msg)
    return p.stdout.decode("utf-8", "replace")


def extract_isolation_data(text: str, part: str | None = None,
                           source: str | None = None,
                           page: int | None = None) -> IsolationData:
    """Build an :class:`IsolationData` from already-extracted PDF text.

    Kept separate from :func:`extract_isolation_ratings` so the goldens can
    run against cached ``pdftotext`` output with no PDF and no network.
    """
    entries = parse_isolation_text(text, page=page)
    packages: list[str] = []
    for e in entries:
        if e.package and e.package not in packages:
            packages.append(e.package)
    btype, evidence = classify_barrier_type(text)

    data = IsolationData(entries=entries, part=part, source=source,
                         barrier_type=btype, barrier_type_evidence=evidence,
                         packages=packages)

    if not entries:
        data.warnings.append(
            "no isolation ratings found — the datasheet may publish the "
            "safety table as an image, or use an unrecognized layout")
    if btype is None:
        data.warnings.append(
            "barrier type not stated in the supplied text — declare it "
            "explicitly rather than letting a consumer assume one")
    missing = [k for k in (CREEPAGE_MM, CLEARANCE_MM, DTI_MM,
                           WORKING_VOLTAGE_VPK) if not data.of_kind(k)]
    if missing:
        data.warnings.append(
            "declared-unknown (not stated in this text, NOT zero): "
            + ", ".join(missing))
    for pkg in (packages or [None]):
        for kind in KINDS:
            found = data.of_kind(kind, pkg)
            if kind in _ROMAN_KINDS:
                continue
            vals = sorted({float(e.value) for e in found})
            if len(vals) > 1:
                data.warnings.append(
                    f"{kind} has {len(vals)} distinct values for "
                    f"{pkg or 'this part'} ({', '.join(str(v) for v in vals)})"
                    f" — device-variant rows; the LOWEST is reported")
    return data


def extract_isolation_ratings(
    pdf_path: Path | str,
    part: str | None = None,
    first_page: int | None = None,
    last_page: int | None = None,
) -> IsolationData:
    """Extract the safety / insulation table from a datasheet PDF.

    ``first_page`` / ``last_page`` narrow the scan when the part number is
    ambiguous across a multi-device datasheet; the default reads the whole
    document, which also gives :func:`classify_barrier_type` the title page
    it needs.
    """
    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        msg = f"datasheet not found: {pdf_path}"
        raise FileNotFoundError(msg)
    text = pdf_to_text(pdf_path, first_page=first_page, last_page=last_page)
    return extract_isolation_data(text, part=part or pdf_path.stem,
                                  source=str(pdf_path), page=first_page)
