"""Chip thermal data from datasheet PDFs — issue SR-617.

`analysis/thermal.py` (SR-592) solves the **board** side of the thermal problem.
This module supplies the **chip** side: the per-part junction-to-X resistances
that turn a pad temperature into a junction temperature.

Deterministic, not generative
-----------------------------
Thermal data is a small, highly regular labelled table, so this is a text
parser over ``pdftotext -layout`` output — no model call, no API cost, and no
opportunity to invent a number. That last point is the reason for the choice:
vision/LLM extraction has been observed fabricating plausible values from
vendor PDFs, and a fabricated thermal resistance is indistinguishable from a
real one downstream.

Three vendor dialects are handled, taken from real datasheets:

* **TI** — symbol-first table, one metric per line::

      RθJA           Junction-to-ambient thermal resistance      28.7    °C/W
      RθJC(bottom)   Junction-to-case(bottom) thermal resistance  1.6    °C/W

  With several packages there is one value column each, and a value belongs to
  the package printed above it (:mod:`.thermal_columns`).

* **ADI / Maxim** — prose rows, symbol parenthesised, value glued to the unit,
  with the board condition as a *heading* above the block::

      Thermal Resistance, Four-Layer Board:
      Junction to Ambient (θJA)                        223.6°C/W

* **ST** — one symbol column spanning many rows, package in the description::

      ΘJA   Thermal resistance junction-ambient
            LQFP100 - 14 × 14 mm / 0.5 mm pitch          42       °C/W

"N/A", "TBD" and dashes mean the datasheet gives no value; they are kept in
``ThermalData.not_given`` so that "this package has no figure" can be told from
"this package is not in the datasheet" (#585). A line naming two metrics with
the numbers in another line (ADI's one-row-per-package table, ``Package Type
θJA θJC``) is not read.

What composes, and what does not
--------------------------------
This is the part that matters, and it is why the parser records a *kind* per
value rather than a bare number.

* **θJC(bottom)** — junction to the exposed pad. For a board-mounted
  exposed-pad part this is the series element in front of our board model.
  **Composable.**
* **θJC(top)** — junction to the top of the case. Only meaningful with a
  heatsink on top. Composable *for that path*, not for the board path.
* **θJB** — junction to board, but measured with a JEDEC ring-cold-plate that
  contributes its own resistance. Treated as a **fallback**, flagged.
* **ψJT / ψJB** — *characterization parameters*, not resistances. They exist to
  back out T_j from a measured surface temperature. Never composable; carried
  for validation against measurement only.
* **θJA** — measured on a specific JEDEC board (JESD51-3 low-K, JESD51-7
  high-K / 2s2p) and **already contains that board's spreading and
  convection**. Composing it with our board model double-counts the board.
  **Never composable** — but retained, because it is the input to the
  known-answer control in
  :func:`kicad_mcp.analysis.thermal_jedec.jedec_board_spec`.

A θJA harvested without its board condition is worse than no data, so
:class:`ThermalEntry` carries ``jedec_board`` and ``package`` and
:meth:`ThermalData.composable_theta_jc` refuses rather than guesses.
"""
from __future__ import annotations

import re
import subprocess
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

# The metric kinds live in core since SR-3092, where the JEDEC cross-check
# (``kicad_mcp.analysis.thermal_jedec``) reads them too.
from silkroute.core.thermal_kinds import CHARACTERIZATION_KINDS as CHARACTERIZATION_KINDS
from silkroute.core.thermal_kinds import (
    COMPOSABLE_ORDER,
    PSI_JB,
    PSI_JT,
    THETA_JA,
    THETA_JB,
    THETA_JC,
    THETA_JC_BOTTOM,
    THETA_JC_TOP,
)
from silkroute.core.thermal_kinds import KIND_LABEL as _KIND_LABEL
from silkroute.parts.datasheets import thermal_columns as _tc
from silkroute.parts.datasheets.thermal_columns import PACKAGE_RE as _PACKAGE_RE
from silkroute.parts.datasheets.thermal_columns import UNIT as _UNIT

# --- text normalization ---------------------------------------------------

def _normalize(text: str) -> str:
    """Fold the Greek/typographic variants vendors use into ASCII markers.

    theta appears as U+03B8/U+0398 (and occasionally as a bare 'O' in bad
    extractions); psi as U+03C8/U+03A8. Degree signs and non-breaking spaces
    vary too. Normalizing once keeps the patterns readable.

    A superscript footnote number goes to "(1)" first: NFKC alone would make
    "28.7¹" read 28.71."""
    text = re.sub("[⁰¹²³⁴-⁹]+", r"(\g<0>)", text)
    text = unicodedata.normalize("NFKC", text)
    for ch in ("θ", "Θ", "ϑ"):
        text = text.replace(ch, "@TH@")
    for ch in ("ψ", "Ψ"):
        text = text.replace(ch, "@PSI@")
    text = text.replace(" ", " ").replace("–", "-").replace("—", "-")
    return text


# Value + °C/W unit. The unit may be glued to the number (Maxim) or separated
# by a column of whitespace (TI), and °C/W has several spellings.
_VALUE_UNIT = re.compile(
    r"(?<![\d.])(\d{1,4}(?:\.\d{1,3})?)\s*" + _UNIT, re.IGNORECASE)
#: "R@TH@JA = 40°C/W": the line says itself which value it gives, so another
#: number on it is something else, such as the scale of the chart it is in.
_STATED = re.compile(r"=\s*" + _VALUE_UNIT.pattern, re.IGNORECASE)
#: "Changed ... from 94.3°C/W to 92.8°C/W" in a revision history: an old value.
_REVISION_LINE = re.compile(
    r"\s*(?:[•●▪-]\s*)?(?:changed|added|deleted|removed|updated|corrected)\b",
    re.IGNORECASE)


def _classify(line: str) -> str | None:
    """Which thermal metric, if any, does this line name?

    Symbol match is tried first (unambiguous), then the description phrase —
    vendors that omit the symbol column always spell the phrase out."""
    s = line.lower()
    compact = re.sub(r"[\s\-_]+", "", s)

    # --- symbols: r@TH@ja, @TH@jc(top), @PSI@jt, rthja, ... ---
    sym = compact.replace("@th@", "th").replace("@psi@", "psi")
    if re.search(r"(?:^|[^a-z])(?:r?th|r?theta)jc\(?top\)?", sym):
        return THETA_JC_TOP
    if re.search(r"(?:^|[^a-z])(?:r?th|r?theta)jc\(?bot(?:tom)?\)?", sym):
        return THETA_JC_BOTTOM
    if re.search(r"(?:^|[^a-z])(?:r?th|r?theta)ja(?![a-z])", sym):
        return THETA_JA
    if re.search(r"(?:^|[^a-z])(?:r?th|r?theta)jb(?![a-z])", sym):
        return THETA_JB
    if re.search(r"(?:^|[^a-z])psijt(?![a-z])", sym):
        return PSI_JT
    if re.search(r"(?:^|[^a-z])psijb(?![a-z])", sym):
        return PSI_JB
    if re.search(r"(?:^|[^a-z])(?:r?th|r?theta)jc(?![a-z])", sym):
        return THETA_JC

    # --- description phrases ---
    # Characterization parameters first: they also contain "junction-to-top" /
    # "junction-to-board", so matching resistance phrases first would steal them.
    if "characterizationparameter" in compact or "characterisation" in compact:
        if "junctiontotop" in compact or "junctiontop" in compact:
            return PSI_JT
        if "junctiontoboard" in compact or "junctionboard" in compact:
            return PSI_JB
    if "junctiontocase" in compact or "junctioncase" in compact:
        if "bottom" in compact:
            return THETA_JC_BOTTOM
        if "top" in compact:
            return THETA_JC_TOP
        return THETA_JC
    if "junctiontoambient" in compact or "junctionambient" in compact:
        return THETA_JA
    if "junctiontoboard" in compact or "junctionboard" in compact:
        return THETA_JB
    return None


# --- board condition / package context ------------------------------------

_JEDEC_PATTERNS = (
    # TI also prints "JEDEC PCB 51-7" and "JEDEC 51-7 PCB".
    (r"(?:jesd|jedec(?: pcb)?)\s*51\s*-\s*7", "JESD51-7"),
    (r"(?:jesd|jedec(?: pcb)?)\s*51\s*-\s*3", "JESD51-3"),
    (r"(?:jesd|jedec(?: pcb)?)\s*51\s*-\s*9", "JESD51-9"),
    (r"(?:jesd|jedec(?: pcb)?)\s*51\s*-\s*5", "JESD51-5"),
    (r"2\s*s\s*2\s*p", "2s2p"),
    (r"\bfour[\s-]*layer\b", "4-layer"),
    (r"\b4[\s-]*layer\b", "4-layer"),
    (r"\bsingle[\s-]*layer\b", "1-layer"),
    (r"\btwo[\s-]*layer\b", "2-layer"),
    (r"\bhigh[\s-]*k\b", "high-K"),
    (r"\blow[\s-]*k\b", "low-K"),
)


def _board_condition(text: str) -> str | None:
    """JEDEC board the numbers were measured on, from surrounding text."""
    low = text.lower()
    hits = [label for pat, label in _JEDEC_PATTERNS if re.search(pat, low)]
    # De-duplicate, keep order, drop layer-count when a JESD number already says it.
    out: list[str] = []
    for h in hits:
        if h not in out:
            out.append(h)
    return ", ".join(out) if out else None


def _packages(text: str) -> list[str]:
    seen: list[str] = []
    for m in _PACKAGE_RE.finditer(text):
        tok = m.group(1).upper()
        if tok not in seen:
            seen.append(tok)
    return seen


# --- data model -----------------------------------------------------------

@dataclass
class ThermalEntry:
    """One harvested thermal number, with everything needed to judge it."""
    kind: str
    #: None only in ``ThermalData.not_given``.
    value_k_w: float | None
    #: Package family ("SOIC"), or the vendor's code when no family is printed.
    package: str | None = None
    jedec_board: str | None = None
    source_line: str = ""
    page: int | None = None
    #: The vendor's package code ("D", "DGK") and pin count.
    package_code: str | None = None
    pins: int | None = None
    #: The part the table is for, when one datasheet covers several. Parts
    #: that share a table are joined with "/".
    device: str | None = None
    #: Measured on the vendor's evaluation board: not a figure for a package.
    evaluation_board: bool = False
    #: The heading does not single its column out: the figure is not known to
    #: be this package's.
    ambiguous: bool = False

    @property
    def label(self) -> str:
        return _KIND_LABEL.get(self.kind, self.kind)

    @property
    def is_composable(self) -> bool:
        return self.kind in COMPOSABLE_ORDER

    @property
    def variant(self) -> tuple[str | None, str | None, str | None, int | None]:
        """What the figure is for. Two variants never stand in for each other:
        an 8-pin SOIC is not a 14-pin SOIC."""
        return (self.device, self.package_code, self.package, self.pins)

    @property
    def variant_label(self) -> str:
        code, name = self.package_code, self.package
        if name is None:
            text = "a package the datasheet does not name"
        elif code and not name.startswith(code):
            text = f"{code} ({name})"
        else:
            text = name
        if self.pins:
            text += f", {self.pins} pins"
        parts = _devices(self)
        if len(parts) > 3:
            parts = [*parts[:2], f"{len(parts) - 2} more"]
        return f"{'/'.join(parts)} {text}" if parts else text

    def matches_package(self, hint: str) -> bool:
        """Is this figure for the package ``hint`` names?

        ``hint`` may be the family ("SOT-23"), the code ("DBV"), both
        ("DBV (SOT-23)"), or the family with a pin count ("SOIC-8",
        "8-SOIC"). A family that only resembles it ("QFN" for a "VQFN") is
        another package."""
        if self.evaluation_board or self.package is None:
            return False
        both = re.fullmatch(r"\s*([A-Za-z0-9]+)\s*\((.+)\)\s*", hint)
        if both and self.package_code:
            return all(_package_key(h) in self._package_keys() for h in both.groups())
        return _package_key(hint) in self._package_keys()

    def _package_keys(self) -> set[str]:
        keys = {_package_key(p) for p in (self.package, self.package_code) if p}
        if self.pins:
            keys |= {f"{k}{self.pins}" for k in keys}
        return keys

    def to_dict(self) -> dict:
        out = {
            "kind": self.kind, "label": self.label,
            "value_k_w": self.value_k_w, "package": self.package,
            "package_code": self.package_code, "pins": self.pins,
            "device": self.device,
            "jedec_board": self.jedec_board, "page": self.page,
            "is_composable": self.is_composable,
            "source_line": self.source_line.strip()[:200],
        }
        if self.evaluation_board:
            out["evaluation_board"] = True
        if self.ambiguous:
            out["ambiguous"] = True
        return out


def _package_key(name: str) -> str:
    """One spelling per package: "SOT-23" = "SOT23", "8-Pin SOIC" = "SOIC8"."""
    name = re.sub(r"[μµ]", "U", name).upper()
    name = re.sub(r"[\s-]*\b(?:PINS?|LEADS?)\b", "", name)
    key = re.sub(r"[^A-Z0-9]", "", name)
    m = re.fullmatch(r"(\d+)([A-Z].*)", key)
    return m.group(2) + m.group(1) if m else key


@dataclass
class ThermalData:
    """Every thermal number found for one part, plus the composability rules."""
    entries: list[ThermalEntry] = field(default_factory=list)
    source: str | None = None
    part: str | None = None
    warnings: list[str] = field(default_factory=list)
    #: Metrics the table lists as "N/A", "TBD" or a dash.
    not_given: list[ThermalEntry] = field(default_factory=list)
    #: The part as the caller named it. Unlike ``part``, never the file's name,
    #: so it may choose between the tables of several devices.
    order_code: str | None = None
    #: The package asked for; the default for every ``package`` argument here.
    package_hint: str | None = None

    def _for_part(self, entries: list[ThermalEntry]) -> list[ThermalEntry]:
        """Drop the tables of other devices, when one is for ``order_code``.

        A device name matches an order code that starts with it; the longest
        wins, so TLV9062SIDGSR is a TLV9062S and not a TLV9062."""
        part = (self.order_code or "").upper()
        devices = {name for e in [*self.entries, *self.not_given]
                   for name in _devices(e) if part.startswith(name)}
        if not devices:
            return entries
        mine = max(devices, key=len)
        return [e for e in entries if mine in _devices(e)]

    def of_kind(self, kind: str, package: str | None = None) -> list[ThermalEntry]:
        """The values of one metric. With a package (here or as
        ``package_hint``) only that package's: ``[]`` when it has none."""
        out = [e for e in self._for_part(self.entries) if e.kind == kind]
        package = package or self.package_hint
        return [e for e in out if e.matches_package(package)] if package else out

    def _variants(self, package: str | None) -> dict[tuple, list[ThermalEntry]]:
        """Every variant the datasheet covers, with its rows (given or not)."""
        rows = [e for e in self._for_part([*self.entries, *self.not_given])
                if not e.evaluation_board]
        if package:
            rows = [e for e in rows if e.matches_package(package)]
        elif any(e.package for e in rows):
            # A figure quoted in running text names no package; the table does.
            rows = [e for e in rows if e.package]
        out: dict[tuple, list[ThermalEntry]] = {}
        for e in rows:
            out.setdefault(e.variant, []).append(e)
        return out

    def composable_theta_jc(
        self, package: str | None = None, has_exposed_pad: bool = True,
    ) -> dict:
        """The junction-to-case resistance to put in series with the board model.

        Prefers ``theta_jc_bottom`` for an exposed-pad part — that is the path
        the heat actually takes into the board. Falls back through unqualified
        ``theta_jc``, then ``theta_jc_top``, then ``theta_jb`` (flagged, since
        its JEDEC fixture contributes resistance of its own).

        Never answers with another package's number: a ``package`` the
        datasheet does not list gives nothing, and so does a datasheet whose
        packages differ when no ``package`` is named (#585).

        Returns ``{value_k_w, kind, entry, reason, confident}``. ``value_k_w``
        is ``None`` when the datasheet has nothing composable — which is a real
        and common outcome (ST parts routinely publish only theta-JA), not an
        error. Never falls back to theta-JA."""
        package = package or self.package_hint
        order = COMPOSABLE_ORDER
        if not has_exposed_pad:
            order = (THETA_JC_TOP, THETA_JC, THETA_JB)
        variants = self._variants(package)
        if package and not variants:
            return _nothing(f"the datasheet's thermal data names no package {package!r}; "
                            f"it has {self._variant_names() or 'no thermal data'}")
        picks = [(rows[0].variant_label, _pick(rows, order)) for rows in variants.values()]
        clash = next((why for _, (_, why) in picks if why), None)
        if clash:
            return _nothing(clash)
        if len({(e.kind, e.value_k_w) if e else None for _, (e, _) in picks}) > 1:
            each = "; ".join(f"{name}: {e.label} {e.value_k_w} K/W" if e else f"{name}: none"
                             for name, (e, _) in picks)
            return _nothing("the datasheet gives a different figure for each variant, so "
                            f"none is chosen; name the package (or the part) — {each}")
        if picks and picks[0][1][0]:
            best = picks[0][1][0]
            others = {e.value_k_w for rows in variants.values() for e in rows
                      if e.kind == best.kind} - {best.value_k_w, None}
            return _verdict(best, has_exposed_pad, sorted(others))
        ja = self.of_kind(THETA_JA, package)
        reason = "no composable junction-to-case figure in this datasheet"
        if package:
            reason += f" for package {package!r}"
        if ja:
            reason += (f" — theta-JA is published ({ja[0].value_k_w} K/W on "
                       f"{ja[0].jedec_board or 'an unstated board'}) but is NOT "
                       "composable: it already contains that JEDEC board's "
                       "spreading and convection")
        return _nothing(reason)

    def _variant_names(self) -> str:
        names = [rows[0].variant_label for rows in self._variants(None).values()]
        return "; ".join(dict.fromkeys(names))

    def to_dict(self) -> dict:
        pkgs: list[str] = []
        for e in [*self.entries, *self.not_given]:
            if e.package and e.package not in pkgs:
                pkgs.append(e.package)
        return {
            "part": self.part,
            "source": self.source,
            "packages": pkgs,
            "entries": [e.to_dict() for e in self.entries],
            "not_given": [e.to_dict() for e in self.not_given],
            "composable": self.composable_theta_jc(),
            "warnings": self.warnings,
        }


def _nothing(reason: str) -> dict:
    return {"value_k_w": None, "kind": None, "entry": None,
            "reason": reason, "confident": False}


def _devices(e: ThermalEntry) -> list[str]:
    return e.device.split(_tc.DEVICE_SEPARATOR) if e.device else []


def _pick(rows: list[ThermalEntry], order: tuple[str, ...],
          ) -> tuple[ThermalEntry | None, str | None]:
    """``(entry, None)`` for one variant, or ``(None, why)`` when one row holds
    several values and nothing says which column is meant.

    Two tables can each give the variant a figure (a legacy and a new die):
    the larger one is taken, so that the part is not made to look cooler."""
    for kind in order:
        found = [e for e in rows if e.kind == kind and e.value_k_w is not None]
        if not found:
            continue
        for e in found:
            row = [x.value_k_w for x in rows if x.kind == kind
                   and x.source_line == e.source_line]
            if len(set(row)) > 1 or (e.ambiguous and len(row) == 1):
                shown = ", ".join("not given" if v is None else str(v) for v in row)
                name = f" for {e.variant_label}" if e.package else ""
                return None, (f"the row for {e.label} has several columns{name} ({shown}; "
                              "K/W) and the headings do not say which is which")
        return max(found, key=lambda e: e.value_k_w), None
    return None, None


def _verdict(e: ThermalEntry, has_exposed_pad: bool, others: list[float]) -> dict:
    confident = e.kind in (THETA_JC_BOTTOM, THETA_JC_TOP)
    reason = f"using {e.label} = {e.value_k_w} K/W"
    if e.package:
        reason += f" for {e.variant_label}"
    if others:
        reason += (f" — the datasheet also gives {', '.join(map(str, others))} K/W for it "
                   "in another place; the largest is used, so check which one applies")
        confident = False
    if e.kind == THETA_JB:
        reason += (" — fallback: theta-JB's JEDEC ring-cold-plate fixture "
                   "adds resistance our board model also accounts for, so "
                   "this over-counts")
    elif e.kind == THETA_JC:
        reason += (" — vendor did not qualify top/bottom; assumed the "
                   "board-side path")
    elif e.kind == THETA_JC_TOP and has_exposed_pad:
        reason += (" — fallback: no bottom/exposed-pad figure published, "
                   "and the top path is not the board path")
        confident = False
    return {"value_k_w": e.value_k_w, "kind": e.kind, "entry": e.to_dict(),
            "reason": reason, "confident": confident}


# --- parsing --------------------------------------------------------------

def parse_thermal_text(text: str, page: int | None = None) -> list[ThermalEntry]:
    """Harvest thermal entries from ``pdftotext -layout`` output.

    One entry per package column. A metric the table gives as "N/A", "TBD" or
    a dash has no entry; :func:`parse_thermal_rows` returns those too."""
    return parse_thermal_rows(text, page)[0]


def parse_thermal_rows(
    text: str, page: int | None = None,
) -> tuple[list[ThermalEntry], list[ThermalEntry]]:
    """``(values, not given)`` from ``pdftotext -layout`` output.

    Works line-wise, carrying a small window of context so a metric can pick up
    the package and JEDEC board stated in a heading above it (the ADI/Maxim
    shape) or in the surrounding table (the TI and ST shapes)."""
    lines = _normalize(text).splitlines()
    entries: list[ThermalEntry] = []
    not_given: list[ThermalEntry] = []
    for i, raw in enumerate(lines):
        if not _is_row(raw):
            continue
        kind = _row_kind(lines, i)
        found = _row_values(lines, i)
        if not found:
            for kind_, value in _values_in_prose(raw):
                # Running text names its package on the same line or not at all.
                named = _packages(raw)
                entries.append(ThermalEntry(
                    kind=kind_, value_k_w=value, package=named[-1] if named else None,
                    jedec_board=_board_above(lines, i), source_line=raw, page=page))
            continue
        for e in _table_entries(lines, i, found):
            e.kind, e.page = kind, page
            if e.value_k_w is None:
                not_given.append(e)
            elif 0.0 < e.value_k_w < 2000.0:
                entries.append(e)
    return entries, not_given


def _is_row(line: str) -> bool:
    """Does this line name a thermal metric, as a row and not as a heading, a
    footnote or a revision note?"""
    if (_classify(line) is None or _tc.FOOTNOTE_LINE.match(line)
            or _REVISION_LINE.match(line)):
        return False
    # ST prints the symbol once in a column that spans many rows
    # ("            @TH@JA                          °C/W"). That cell names
    # a metric but is a *header*, not a data row — without this it steals
    # the next variant's value and duplicates it under the wrong package.
    if any(c.isdigit() for c in line) or _tc.value_cells(line):
        return True
    stripped = re.sub(_UNIT, "", line, flags=re.IGNORECASE)
    stripped = re.sub(r"[@A-Za-z]*(?:TH|PSI)[@A-Za-z]*", "", stripped)
    return len(stripped.strip()) >= 8


def _row_kind(lines: list[str], i: int) -> str:
    """The metric of row ``i``. A narrow table wraps "Junction-to-board" and
    "characterization parameter" onto two lines; without the second the row
    would pass for a resistance."""
    raw = lines[i]
    if "@" not in raw and not re.search(r"resistance|parameter", raw, re.IGNORECASE):
        rest = []
        for nxt in lines[i + 1:i + 3]:
            if not nxt.strip() or _is_row(nxt):
                break
            rest.append(nxt)
        return _classify(" ".join([raw, *rest])) or _classify(raw)
    return _classify(raw)


def _row_values(lines: list[str], i: int) -> list[_tc.Cell]:
    """Row ``i``'s value cells: on its own line, else on the next line that
    holds nothing but values (ST wraps the value below the description)."""
    if _STATED.search(lines[i]):
        return []
    found = _tc.value_cells(lines[i])
    if found:
        return found
    if _names_two_metrics(lines[i]) or _VALUE_UNIT.search(lines[i]):
        return []
    for nxt in lines[i + 1:i + 3]:
        # Past a blank line or a page break a lone number is a page number.
        if (not nxt.strip() or "\f" in nxt or _tc.FOOTNOTE_LINE.match(nxt)
                or _is_row(nxt)):
            break
        if _tc.is_values_only(nxt):
            found = _tc.value_cells(nxt)
            # Several values need a heading to say what they are.
            return found if len(found) == 1 or _tc.columns_for(lines, i, _is_row) else []
    return []


def _names_two_metrics(line: str) -> bool:
    symbols = re.findall(r"@(?:TH|PSI)@\s*J\s*[A-Z]", line, re.IGNORECASE)
    return len({re.sub(r"\s", "", s).upper() for s in symbols}) > 1


def _values_in_prose(line: str) -> list[tuple[str, float]]:
    """Values with a unit in running text, each under the metric named just
    before it: "θJA = 40°C/W, θJC = 5°C/W"."""
    out, start = [], 0
    for m in _VALUE_UNIT.finditer(line):
        kind = _classify(line[start:m.start()])
        start = m.end()
        if kind is not None:
            out.append((kind, float(m.group(1))))
    return out


def _board_above(lines: list[str], i: int) -> str | None:
    """Board condition from a *heading* above the block
    (ADI/Maxim: "Thermal Resistance, Four-Layer Board:")."""
    return _board_condition("\n".join(lines[max(0, i - 20):i + 1]))


def _table_entries(lines: list[str], i: int, found: list[_tc.Cell]) -> list[ThermalEntry]:
    """One entry per value cell of row ``i``, under the package it stands
    below. The caller fills in the kind."""
    raw = lines[i]
    columns = _tc.columns_for(lines, i, _is_row) or []
    if not any(c.package or c.statistic for c in columns):
        # No heading names a package. One value takes the package printed
        # beside it; several could each be for a different one, and so could
        # one value under a heading that prints several names.
        unclear = len(found) > 1 or any(c.mentions_package for c in columns)
        package = None if unclear else _package_near(lines, i)
        return [ThermalEntry("", c.value, package=package,
                             jedec_board=_board_above(lines, i), source_line=raw)
                for c in found]
    placed = _tc.place(found, columns)
    if any(col.statistic for col in columns) and not any(col.package for col in columns):
        # MIN / TYP / MAX columns: one figure for the part, the worst case.
        package = _package_near(lines, i)
        return [ThermalEntry("", c.value, package=package, device=col.device,
                             jedec_board=_board_above(lines, i), source_line=raw)
                for c, col in _tc.worst_case(placed)]
    boards = [_board_condition(col.label) for col in columns]
    shared = None if any(boards) else _board_above(lines, i)
    return [ThermalEntry("", c.value, package=col.package, package_code=col.package_code,
                         pins=col.pins, device=col.device,
                         evaluation_board=col.is_evaluation_board, ambiguous=col.ambiguous,
                         jedec_board=_board_condition(col.label) or shared, source_line=raw)
            for c, col in _tc.worst_case(placed)]


def _package_near(lines: list[str], i: int) -> str | None:
    """The package of a row whose table has no package columns.

    It differs by vendor, so try in order of specificity:
      1. the metric line itself;
      2. the next couple of *non-metric* lines — ST prints the package on
         the row below the value ("Thermal resistance junction-ambient" /
         "42" / "LQFP100 - 14 x 14 mm"), so a backward-only search
         mis-attributes every variant to the first package in the table;
      3. a heading above.
    The forward window stops at the next metric line so one package block
    cannot leak its name onto the previous block's numbers."""
    pkgs = _packages(lines[i])
    if pkgs:
        return pkgs[-1]
    for nxt in lines[i + 1:i + 3]:
        # A blank line ends the row group. Without this the search walks
        # out of one package block and into the next one's heading
        # ("6 WLP"), stealing its name for the previous block's numbers.
        if not nxt.strip() or _classify(nxt) is not None:
            break
        if pkgs := _packages(nxt):
            return pkgs[-1]
    # Nearest heading wins. Scan outward line by line rather than
    # calling _packages on the whole block: that de-duplicates by first
    # appearance, so an earlier stray mention ("Continuous Power
    # Dissipation (WLP)") would outrank the actual nearest heading.
    for prev in reversed(lines[max(0, i - 20):i]):
        if pkgs := _packages(prev):
            return pkgs[-1]
    return None


def pdf_to_text(pdf_path: Path | str, first_page: int | None = None,
                last_page: int | None = None, timeout_s: float = 120.0) -> str:
    """``pdftotext -layout`` — layout mode is required, table columns collapse
    without it. Raises RuntimeError when poppler is not installed."""
    cmd = ["pdftotext", "-layout"]
    if first_page:
        cmd += ["-f", str(first_page)]
    if last_page:
        cmd += ["-l", str(last_page)]
    cmd += [str(pdf_path), "-"]
    try:
        p = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout_s)
    except FileNotFoundError as exc:
        raise RuntimeError(
            "pdftotext not found — install poppler-utils "
            "(apt install poppler-utils)") from exc
    except subprocess.TimeoutExpired as exc:
        # TimeoutExpired.stdout/.stderr come back as bytes even with text=True.
        raise RuntimeError(f"pdftotext timed out after {timeout_s}s") from exc
    if p.returncode != 0:
        raise RuntimeError(
            f"pdftotext failed ({p.returncode}): "
            f"{p.stderr.decode('utf-8', 'replace')[:300]}")
    return p.stdout.decode("utf-8", "replace")


def extract_thermal_data(
    pdf_path: Path | str,
    part: str | None = None,
    package_hint: str | None = None,
) -> ThermalData:
    """Extract every thermal metric from a datasheet PDF.

    ``package_hint`` names the package you have, as its family ("SOT-23") or
    the vendor's code ("DBV"). Every entry is kept regardless, but
    :meth:`ThermalData.composable_theta_jc` then answers for that package or
    not at all. ``part`` does the same for a datasheet that covers several
    devices."""
    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        raise FileNotFoundError(f"datasheet not found: {pdf_path}")
    entries, not_given = parse_thermal_rows(pdf_to_text(pdf_path))

    # A table-of-contents line ("7.4 Thermal Information ..... 4") can look like
    # a metric with a page number as its value. Real tables come in groups, so
    # drop lone entries that carry a dotted leader.
    entries = [e for e in entries if "...." not in e.source_line]

    data = ThermalData(entries=entries, not_given=not_given, source=str(pdf_path),
                       part=part or pdf_path.stem, order_code=part,
                       package_hint=package_hint)
    if not entries:
        data.warnings.append(
            "no thermal metrics found — the datasheet may publish them as an "
            "image, or use an unrecognized layout")
    if package_hint and not data._variants(package_hint):
        data.warnings.append(
            f"package {package_hint!r} is not one the thermal data names "
            f"({data._variant_names() or 'none'}); no composable value is given for it")
    ja = [e for e in entries if e.kind == THETA_JA and not e.jedec_board]
    if ja:
        data.warnings.append(
            f"{len(ja)} theta-JA value(s) carry no JEDEC board condition — "
            "unusable for the JEDEC cross-check and never composable")
    return data
