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

* **ADI / Maxim** — prose rows, symbol parenthesised, value glued to the unit,
  with the board condition as a *heading* above the block::

      Thermal Resistance, Four-Layer Board:
      Junction to Ambient (θJA)                        223.6°C/W

* **ST** — one symbol column spanning many rows, package in the description::

      ΘJA   Thermal resistance junction-ambient
            LQFP100 - 14 × 14 mm / 0.5 mm pitch          42       °C/W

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

# --- text normalization ---------------------------------------------------

def _normalize(text: str) -> str:
    """Fold the Greek/typographic variants vendors use into ASCII markers.

    theta appears as U+03B8/U+0398 (and occasionally as a bare 'O' in bad
    extractions); psi as U+03C8/U+03A8. Degree signs and non-breaking spaces
    vary too. Normalizing once keeps the patterns readable."""
    text = unicodedata.normalize("NFKC", text)
    for ch in ("θ", "Θ", "ϑ"):
        text = text.replace(ch, "@TH@")
    for ch in ("ψ", "Ψ"):
        text = text.replace(ch, "@PSI@")
    text = text.replace(" ", " ").replace("–", "-").replace("—", "-")
    return text


# Value + °C/W unit. The unit may be glued to the number (Maxim) or separated
# by a column of whitespace (TI), and °C/W has several spellings.
_UNIT = r"(?:°?\s*C\s*/\s*W|K\s*/\s*W|°C/W)"
_VALUE_UNIT = re.compile(
    r"(?<![\d.])(\d{1,4}(?:\.\d{1,3})?)\s*" + _UNIT, re.IGNORECASE)
# A bare number in a value column (ST puts the unit once for the whole table).
_BARE_VALUE = re.compile(r"(?<![\d.\-])(\d{1,4}(?:\.\d{1,3})?)(?![\d.])")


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
    (r"jesd\s*51\s*-\s*7", "JESD51-7"),
    (r"jesd\s*51\s*-\s*3", "JESD51-3"),
    (r"jesd\s*51\s*-\s*9", "JESD51-9"),
    (r"jesd\s*51\s*-\s*5", "JESD51-5"),
    (r"2\s*s\s*2\s*p", "2s2p"),
    (r"\bfour[\s-]*layer\b", "4-layer"),
    (r"\b4[\s-]*layer\b", "4-layer"),
    (r"\bsingle[\s-]*layer\b", "1-layer"),
    (r"\btwo[\s-]*layer\b", "2-layer"),
    (r"\bhigh[\s-]*k\b", "high-K"),
    (r"\blow[\s-]*k\b", "low-K"),
)

# NFKC folds U+00B5 MICRO SIGN to U+03BC GREEK SMALL MU, but either can survive
# a bad extraction. A mu prefix is common (uDFN, uMAX, uSOIC) and it defeats a
# plain \b, because Python treats a Greek letter as a word character — so
# "6 uDFN" would match only the bare "DFN" and let a *distant* package name win
# the nearest-wins tiebreak. Match the prefix explicitly instead.
_PACKAGE_RE = re.compile(
    r"(?<![A-Za-z0-9])"
    # uMAX / uSOIC only count as packages *with* the mu — bare "MAX" is the
    # vendor's part-number prefix, not a package.
    r"([μµ](?:MAX|SOIC)\d{0,3}"
    r"|[μµ]?(?:"
    r"[VWU]?[QD]FN(?:-?[A-Z]{1,3})?(?:-?\d{1,3})?"
    r"|LQFP\d{0,3}|TQFP\d{0,3}|UFQFPN\d{0,3}|UFBGA\d{0,3}|[TVW]?SSOP\d{0,3}"
    r"|SOIC\d{0,3}|WLCSP\d{0,3}|WLP|BGA\d{0,3}|TO-?\d{2,3}|SOT-?\d{2,3}"
    r"|DSBGA|[SD]?PAK"
    r"))(?![A-Za-z0-9])", re.IGNORECASE)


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
    value_k_w: float
    package: str | None = None
    jedec_board: str | None = None
    source_line: str = ""
    page: int | None = None

    @property
    def label(self) -> str:
        return _KIND_LABEL.get(self.kind, self.kind)

    @property
    def is_composable(self) -> bool:
        return self.kind in COMPOSABLE_ORDER

    def to_dict(self) -> dict:
        return {
            "kind": self.kind, "label": self.label,
            "value_k_w": self.value_k_w, "package": self.package,
            "jedec_board": self.jedec_board, "page": self.page,
            "is_composable": self.is_composable,
            "source_line": self.source_line.strip()[:200],
        }


@dataclass
class ThermalData:
    """Every thermal number found for one part, plus the composability rules."""
    entries: list[ThermalEntry] = field(default_factory=list)
    source: str | None = None
    part: str | None = None
    warnings: list[str] = field(default_factory=list)

    def of_kind(self, kind: str, package: str | None = None) -> list[ThermalEntry]:
        out = [e for e in self.entries if e.kind == kind]
        if package:
            pk = package.upper()
            exact = [e for e in out if e.package and e.package.upper() == pk]
            if exact:
                return exact
        return out

    def composable_theta_jc(
        self, package: str | None = None, has_exposed_pad: bool = True,
    ) -> dict:
        """The junction-to-case resistance to put in series with the board model.

        Prefers ``theta_jc_bottom`` for an exposed-pad part — that is the path
        the heat actually takes into the board. Falls back through unqualified
        ``theta_jc``, then ``theta_jc_top``, then ``theta_jb`` (flagged, since
        its JEDEC fixture contributes resistance of its own).

        Returns ``{value_k_w, kind, entry, reason, confident}``. ``value_k_w``
        is ``None`` when the datasheet has nothing composable — which is a real
        and common outcome (ST parts routinely publish only theta-JA), not an
        error. Never falls back to theta-JA."""
        order = COMPOSABLE_ORDER
        if not has_exposed_pad:
            order = (THETA_JC_TOP, THETA_JC, THETA_JB)
        for kind in order:
            found = self.of_kind(kind, package)
            if not found:
                continue
            e = min(found, key=lambda x: x.value_k_w)
            confident = kind in (THETA_JC_BOTTOM, THETA_JC_TOP)
            reason = f"using {e.label} = {e.value_k_w} K/W"
            if kind == THETA_JB:
                reason += (" — fallback: theta-JB's JEDEC ring-cold-plate fixture "
                           "adds resistance our board model also accounts for, so "
                           "this over-counts")
            elif kind == THETA_JC:
                reason += (" — vendor did not qualify top/bottom; assumed the "
                           "board-side path")
            elif kind == THETA_JC_TOP and has_exposed_pad:
                reason += (" — fallback: no bottom/exposed-pad figure published, "
                           "and the top path is not the board path")
                confident = False
            return {"value_k_w": e.value_k_w, "kind": kind, "entry": e.to_dict(),
                    "reason": reason, "confident": confident}
        ja = self.of_kind(THETA_JA, package)
        reason = "no composable junction-to-case figure in this datasheet"
        if ja:
            reason += (f" — theta-JA is published ({ja[0].value_k_w} K/W on "
                       f"{ja[0].jedec_board or 'an unstated board'}) but is NOT "
                       "composable: it already contains that JEDEC board's "
                       "spreading and convection")
        return {"value_k_w": None, "kind": None, "entry": None,
                "reason": reason, "confident": False}

    def to_dict(self) -> dict:
        pkgs: list[str] = []
        for e in self.entries:
            if e.package and e.package not in pkgs:
                pkgs.append(e.package)
        return {
            "part": self.part,
            "source": self.source,
            "packages": pkgs,
            "entries": [e.to_dict() for e in self.entries],
            "composable": self.composable_theta_jc(),
            "warnings": self.warnings,
        }


# --- parsing --------------------------------------------------------------

def parse_thermal_text(text: str, page: int | None = None) -> list[ThermalEntry]:
    """Harvest thermal entries from ``pdftotext -layout`` output.

    Works line-wise, carrying a small window of context so a metric can pick up
    the package and JEDEC board stated in a heading above it (the ADI/Maxim
    shape) or in the surrounding table (the ST shape)."""
    text = _normalize(text)
    lines = text.splitlines()
    entries: list[ThermalEntry] = []

    # Table-wide unit declaration (ST prints °C/W once for the whole table).
    for i, raw in enumerate(lines):
        kind = _classify(raw)
        if kind is None:
            continue
        # ST prints the symbol once in a column that spans many rows
        # ("            @TH@JA                          °C/W"). That cell names
        # a metric but is a *header*, not a data row — without this it steals
        # the next variant's value and duplicates it under the wrong package.
        if not any(c.isdigit() for c in raw):
            stripped = re.sub(_UNIT, "", raw, flags=re.IGNORECASE)
            stripped = re.sub(r"[@A-Za-z]*(?:TH|PSI)[@A-Za-z]*", "", stripped)
            if len(stripped.strip()) < 8:
                continue

        # Board condition always comes from a *heading* above the block
        # (ADI/Maxim: "Thermal Resistance, Four-Layer Board:").
        back = "\n".join(lines[max(0, i - 20):i])
        board = _board_condition(back + "\n" + raw)

        # Value: prefer one carrying the unit on this line, else the same line's
        # bare number, else the next non-empty line (ST wraps the value below).
        val = None
        m = _VALUE_UNIT.search(raw)
        if m:
            val = float(m.group(1))
        else:
            tail = raw[_last_word_end(raw, kind):]
            bare = _BARE_VALUE.search(tail)
            if bare:
                val = float(bare.group(1))
            else:
                for nxt in lines[i + 1:i + 3]:
                    m2 = _VALUE_UNIT.search(nxt) or _BARE_VALUE.search(nxt)
                    if m2:
                        val = float(m2.group(1))
                        break
        if val is None or not (0.0 < val < 2000.0):
            continue

        # Package attribution differs by vendor, so try in order of specificity:
        #   1. the metric line itself;
        #   2. the next couple of *non-metric* lines — ST prints the package on
        #      the row below the value ("Thermal resistance junction-ambient" /
        #      "42" / "LQFP100 - 14 x 14 mm"), so a backward-only search
        #      mis-attributes every variant to the first package in the table;
        #   3. a heading above (TI puts "RWL (VQFN)" in the column header).
        # The forward window stops at the next metric line so one package block
        # cannot leak its name onto the previous block's numbers.
        pkgs = _packages(raw)
        if not pkgs:
            for nxt in lines[i + 1:i + 3]:
                # A blank line ends the row group. Without this the search walks
                # out of one package block and into the next one's heading
                # ("6 WLP"), stealing its name for the previous block's numbers.
                if not nxt.strip() or _classify(nxt) is not None:
                    break
                found = _packages(nxt)
                if found:
                    pkgs = found
                    break
        if not pkgs:
            # Nearest heading wins. Scan outward line by line rather than
            # calling _packages on the whole block: that de-duplicates by first
            # appearance, so an earlier stray mention ("Continuous Power
            # Dissipation (WLP)") would outrank the actual nearest heading.
            for prev in reversed(lines[max(0, i - 20):i]):
                found = _packages(prev)
                if found:
                    pkgs = found
                    break
        entries.append(ThermalEntry(
            kind=kind, value_k_w=val, package=(pkgs[-1] if pkgs else None),
            jedec_board=board, source_line=raw, page=page))
    return entries


def _last_word_end(line: str, kind: str) -> int:
    """Index just past the metric's description, so the value search does not
    grab a digit out of the label ('RθJC(bottom)' has no digits, but ST's
    'LQFP100 - 14 × 14 mm' does)."""
    low = _normalize(line).lower()
    for token in ("resistance", "parameter", "ambient", "board", "case", "top"):
        idx = low.rfind(token)
        if idx >= 0:
            return idx + len(token)
    return 0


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

    ``package_hint`` is used to disambiguate a multi-package datasheet (ST
    publishes one theta-JA per package variant in a single table); entries are
    kept regardless, but the hint drives which one
    :meth:`ThermalData.composable_theta_jc` selects."""
    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        raise FileNotFoundError(f"datasheet not found: {pdf_path}")
    text = pdf_to_text(pdf_path)
    entries = parse_thermal_text(text)

    # A table-of-contents line ("7.4 Thermal Information ..... 4") can look like
    # a metric with a page number as its value. Real tables come in groups, so
    # drop lone entries that carry a dotted leader.
    entries = [e for e in entries if "...." not in e.source_line]

    data = ThermalData(entries=entries, source=str(pdf_path),
                       part=part or pdf_path.stem)
    if not entries:
        data.warnings.append(
            "no thermal metrics found — the datasheet may publish them as an "
            "image, or use an unrecognized layout")
    if package_hint:
        pk = package_hint.upper()
        if not any(e.package and pk in e.package.upper() for e in entries):
            data.warnings.append(
                f"package hint {package_hint!r} did not match any harvested "
                f"entry; composability selection is package-agnostic")
    ja = [e for e in entries if e.kind == THETA_JA and not e.jedec_board]
    if ja:
        data.warnings.append(
            f"{len(ja)} theta-JA value(s) carry no JEDEC board condition — "
            "unusable for the JEDEC cross-check and never composable")
    return data
