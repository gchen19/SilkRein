"""Package families the footprint builder knows, by canonical name (#573).

A family decides how the numbers run around the package and what may be continued
by symmetry, not whether a part can be built: a complete ``pads[]`` is placed for
any family (:mod:`.explicit_land`).
"""
from __future__ import annotations

import re

from silkroute.parts.package_family import one_spelling, states_count

# Imperial two-pad codes. SM0402 / 0201 metric etc. are NOT here on purpose;
# the extractor emits the imperial rollup ("0402", "0603") per the prompt.
TWOPAD_FAMILIES = {"0201", "0402", "0603", "0805", "1206", "1210"}

# Dual-row gull-wing / j-lead packages. The H-prefixed variants (HSOP / HSOIC /
# HTSSOP / HVSSOP) are the same package with an exposed pad on the underside;
# "PowerSO" is ST's marketing name for it.
SOIC_PREFIXES = {
    "SO", "SOIC", "SOP", "TSSOP", "SSOP", "MSOP", "VSSOP", "QSOP", "TSOP", "TVSOP", "VSOP",
    "HSO", "HSOIC", "HSOP", "HTSSOP", "HVSSOP", "HSSOP", "HMSOP", "HTSOP", "EPSOP", "ESOP",
    "ETSSOP",
    "PSOP", "DSO", "SSO", "HSSO", "POWERSO", "POWERSSO", "UMAX", "SOJ", "MICROSO",
}

# No-lead packages with two rows.
DUAL_NO_LEAD_PREFIXES = {
    "DFN", "UDFN", "TDFN", "VDFN", "WDFN", "XDFN", "HVDFN",
    "X1DFN", "X2DFN", "X1SON", "X2SON", "SON", "LSON", "USON", "VSON", "WSON", "XSON", "HVSON",
    "HWSON", "HUSON", "VSONP", "LLP", "MLPD",
}

# Quad flat no-lead. VQFN / TQFN / WQFN / HVQFN / UQFN differ only in thickness;
# MLF / MLP are older trade names. DFN is listed because the two were always
# dispatched together.
QFN_PREFIXES = {
    "QFN", "DFN", "VQFN", "TQFN", "WQFN", "HVQFN", "HWQFN", "HUQFN", "HXQFN", "UQFN", "XQFN",
    "LQFN", "FCQFN", "PQFN", "X1QFN", "X2QFN", "UFQFPN", "VFQFPN", "QFPN", "LFCSP", "MLF", "MLP",
    "MLPQ",
    "LGA", "LCC",
}

# Through-hole dual in-line: plastic / ceramic / shrink.
DIP_PREFIXES = {"DIP", "PDIP", "CDIP", "SDIP", "CERDIP"}

# Gull-wing quad flat packages, with (H...) or without an exposed pad.
LQFP_PREFIXES = {"LQFP", "TQFP", "PQFP", "QFP", "VQFP", "HTQFP", "HLQFP", "HVQFP", "HQFP", "EQFP"}

# Ball grid arrays. Ball names follow JEDEC (A1 upper left, no I/O/Q/S/X/Z).
BGA_PREFIXES = {
    "BGA", "FBGA", "FTBGA", "LFBGA", "TFBGA", "UFBGA", "VFBGA", "NFBGA", "MAPBGA", "DSBGA",
    "WLCSP", "WCSP", "CSP", "BGN", "SCSP", "WLP",
}

# Power packages with leads on one side and the drain's slug on the other, or on both
# sides of it. Their numbers run counter-clockwise, but no side repeats another.
POWER_PREFIXES = {"TDSON", "TSDSON", "SUPERSO", "LFPAK", "POWERPAK", "POWERDI", "PDFN", "TSON"}

# The number of a TO / SOT / SOD name is a package code, not a pin count, so these
# are matched by full name.
TO92_FAMILIES = {"TO-92", "TO-92-3"}
SOT23_FAMILIES = {"SOT-23", "SOT-23-3", "TO-236"}
TO220_FAMILIES = {
    "TO-220", "TO-220-3", "TO-220-5", "TO-220-7",
    "TO-247", "TO-247-3", "TO-247-5",
}
SOD_FAMILIES = {
    "SOD-80", "SOD-123", "SOD-123F", "SOD-123FL",
    "SOD-323", "SOD-323F", "SOD-523", "SOD-723", "SOD-882", "SOD-923",
}
DO214_FAMILIES = {
    "DO-214", "DO-214AA", "DO-214AB", "DO-214AC", "DO-214AD",
    "SMA", "SMB", "SMC", "SMAF", "SMBF",
}

_DIODE = re.compile(
    r"^D_|(?<![A-Z0-9])(SOD(?![A-Z])|DO[- ]?\d|LL-?34|POWERDI|POWERMITE|TUMD|(MINI|MICRO)?[- ]?MELF"
    r"|(SMF|(E|MICRO)?SMP[AC]?|SM[ABC]F?(?=$|[ _]*\(|[-_ ](FLAT|CASE|DO)))(?![A-Z0-9])"
    r"|PLCC-?2(?!\d)|SC-?(76|79|80)(?!\d))"
    r"|(?<![A-Z])(TOP)?LEDS?(?![A-Z])|(?<![A-Z])DIODE(?!S)")
# Tantalum case codes and electrolytic cans. "CASE 403A" is a diode's; "3528" alone may
# be an LED, and 3216 without its height any chip.
_CAPACITOR = re.compile(
    r"(?<![A-Z])(CP_|CAP(AE|PM|MP|ACITOR)|TANTAL|ELEC(?![A-Z])|ELECTROLYT|ALUMINI?UM"
    r"|POSCAP|SP-?CAP|CASE[-_ ]?(SIZE[-_ ]?)?[A-Z](?![A-Z0-9])|[A-Z][- ]CASE(?![A-Z0-9])"
    r"|EIA[-_ ]?(3528|6032|7[23]\d\d))"
    r"|(?<!\d)(1608|2012|3216|3528|6032|7[23]\d\d)-\d\d(?!\d)|^(6032|7[23]43)$")
_CODED = re.compile(
    r"^(T?SOT|SC|TO|SOD|DO|MO|D2?PAK|D3PAK|DDPAK|SM[ABC]F?$|PLCC|JLCC|CLCC|MELF|MINIMELF)(?![A-Z])")
_PREFIXES = (SOIC_PREFIXES | DUAL_NO_LEAD_PREFIXES | QFN_PREFIXES | DIP_PREFIXES | LQFP_PREFIXES
             | BGA_PREFIXES | POWER_PREFIXES)

# Makers put their own letters in front of a kind of package: DH VQFN, UF DFPN, EM SOP.
_KIND = re.compile(r"[A-Z]{1,5}?(SOIC|SOP|SON|DFP?N|QFP?N|QFP|BGA|CSP|WLP|LGA)")
_KINDS = {"DFPN": "DFN"}

# "8-Lead SOIC" and "8-SOIC": the count in front of the name.
_COUNT_FIRST = re.compile(
    r"^(\d{1,4})[- ]?(?:(?:PINS?|LEADS?|LDS?|BALLS?|BUMPS?|L)[- ])?\s*([A-Z]+)$")

_FAM_TOKEN_RE = re.compile(
    # <prefix letters>[opt-sep]<digits>[opt-EP-tag]
    # e.g. "SOIC8", "SOIC-8", "QFN-20-1EP", "TSSOP 20"
    r"^(X\d[A-Z]+|[A-Z]+)[-\s]*(\d+)(?:[-\s]*(\d*EP))?$",
)


def normalize_family(raw: str | None) -> str:
    """Canonicalize a free-form ``package_family`` string for dispatch.

    Upper-cases, strips whitespace, folds internal whitespace to single
    dashes, and rewrites ``"SOIC8"`` → ``"SOIC-8"``. Twopad imperial codes
    (``"0603"``, ``"0603 Metric"``) are returned as the bare 4-digit code.
    """
    if not raw:
        return ""
    s = one_spelling(raw)
    # Drop noise suffixes like "(METRIC)", "1608METRIC", etc.
    s = re.sub(r"\(.*?\)", "", s).strip()
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"^PG-(?=[A-Z])", "", s)         # Infineon's PG-TDSON-8
    m = _COUNT_FIRST.match(s)
    if m and m.group(2) in _PREFIXES:
        return f"{m.group(2)}-{m.group(1)}"

    # Two-pad: if any 4-digit imperial code appears as a token, use it.
    for tok in re.split(r"[\s_]+", s):
        if tok in TWOPAD_FAMILIES:
            return tok

    m = _FAM_TOKEN_RE.match(s.replace(" ", "-"))
    if m:
        prefix, n, ep = m.group(1), m.group(2), m.group(3)
        canon = f"{prefix}-{n}"
        if ep:
            canon += f"-{ep}"
        return canon

    return s


def family_prefix(canon: str) -> str:
    """The alphabetic prefix of a canonicalized family (SOIC-8 → SOIC), or the family a
    maker's own prefix is of (DHVQFN-14 → QFN, UFDFPN-8 → DFN)."""
    m = re.match(r"^(X\d[A-Z]+|[A-Z]+)", canon)
    if m is None:
        return canon
    prefix = m.group(1)
    if prefix in _PREFIXES or not (kind := _KIND.fullmatch(prefix)):
        return prefix
    return _KINDS.get(kind.group(1), kind.group(1))


def is_diode(fam: str) -> bool:
    return _DIODE.search(fam) is not None


def polar_kind(family: str | None) -> str | None:
    """What decides the polarity mark of a two-pad package: ``diode``, ``capacitor``,
    ``chip`` for a bare 0603, ``semiconductor`` for any other package a diode comes in
    (DFN1006-2, TO-220-2), None when the name says none of it."""
    text = re.sub(r"\s+", " ", (family or "").strip().upper())
    fam = normalize_family(family)
    diode, capacitor = is_diode(text) or is_diode(fam), _CAPACITOR.search(text) is not None
    if diode or capacitor:
        return None if diode and capacitor else "diode" if diode else "capacitor"
    words = [fam, *re.split(r"[^A-Z0-9]+", text)]       # X1-DFN1006-2, EIA-0603
    if any(w in _IMPERIAL_CHIPS for w in words):
        return "chip"
    return "semiconductor" if any(is_known(w) or w.startswith("DSN") for w in words) else None


def is_coded(fam: str) -> bool:
    """TO-, SOT-, SOD- and similar names, whose geometry no rule describes."""
    return _CODED.match(fam) is not None


def matched_label(fam: str) -> str | None:
    """What the builder recognised ``fam`` as: the prefix of a family that has a
    rule, the full name of a coded or chip package, None for an unknown one."""
    if fam in TWOPAD_FAMILIES:
        return None
    if family_prefix(fam) in _PREFIXES:
        return family_prefix(fam)
    return fam if is_coded(fam) else None


def is_known(fam: str) -> bool:
    return fam in TWOPAD_FAMILIES or matched_label(fam) is not None


def sides(fam: str) -> int | None:
    """4 for a quad, 2 for a dual-row family, None when the name does not say."""
    prefix = family_prefix(fam)
    if prefix in SOIC_PREFIXES | DIP_PREFIXES | DUAL_NO_LEAD_PREFIXES:
        return 2
    if prefix in QFN_PREFIXES | LQFP_PREFIXES:
        return 4
    return None


def has_leads(fam: str) -> bool:
    """Whether the leads reach out past the body (gull-wing, J, through-hole)."""
    prefix = family_prefix(fam)
    return prefix in SOIC_PREFIXES | DIP_PREFIXES | LQFP_PREFIXES or is_coded(fam)


# --- what a name says about the pins ----------------------------------------

_IMPERIAL_CHIPS = {"01005", "1812", "2010", "2512"} | TWOPAD_FAMILIES
_TAB_FAMILY = re.compile(r"^(TO-?(252|263|268|277|261|243)(?!\d)|D\d?-?PAK|DDPAK|ATPAK"
                         r"|SOT-?(223|89)(?!\d)|SC-?(62|73)(?!\d))")
_THT_FAMILY = re.compile(
    r"^([PCS]{0,2}DIP|CERDIP|TO-?(92|126|220|247|218|264|3P|251|262)|SIP|ZIP)")
#: Names whose first number is a package code, not a pin count.
_CODE_NAME = re.compile(
    r"^(?:T?SOT|SC|TO|DO|SOD|D|DD|SM|MO|MS)-?(?:PAK|\d+)?[A-Z]{0,2}(?:-(\d+))?")
_COUNT_CODED = re.compile(r"^(?:T?SOT|SC|TO|DO|SOD|D\d?-?PAK|DDPAK|SM[ABC]|MO|MS)(?![A-Z])")
_BODY_OR_PITCH = re.compile(
    r"\d+(?:\.\d+)?\s*[X\u00d7]\s*\d+(?:\.\d+)?(?:\s*[X\u00d7]\s*[\d.]+)?\s*(?:MM)?"
    r"|P\d+\.\d+(?:MM)?")
_FIXED_CODE_PINS = {"SOT-363": 6, "SOT-353": 5, "SOT-563": 6, "SOT-553": 5, "SOT-343": 4,
                    "SOT-323": 3, "SOT-523": 3, "SOT-416": 3, "SC-88": 6, "SC-88A": 5}


def family_pin_count(family: str | None) -> int | None:
    """Pins the family name states (``QFN-32-1EP`` 32, ``SOT-23-5`` 5), or None.

    ``TO-220`` and ``DFN2020`` state none: those numbers are a package code and a
    body size."""
    text = re.sub(r"\(.*?\)", " ", one_spelling(family)).strip()
    text = re.sub(r"[\s_]+", "-", _BODY_OR_PITCH.sub(" ", text)).strip("-")
    text = re.sub(r"^PG-(?=[A-Z])", "", text)
    dashed = re.sub(r"^(SOT|SC)(?=\d)", r"\1-", text)
    if text in _IMPERIAL_CHIPS or dashed in _FIXED_CODE_PINS:
        return _FIXED_CODE_PINS.get(dashed, 2)
    if re.search(r"\d+P\d+X\d+", text):                   # SOIC127P600X175-8N
        m = re.search(r"-(\d+)[A-Z]?$", text)
        return int(m.group(1)) if m else None
    if re.match(r"(\d+)-[A-Z]", text) and text.split("-")[0] in _IMPERIAL_CHIPS:   # 0603 LED
        return 2
    lead = re.match(r"^(\d{1,4})-?(?:PINS?|LEADS?|LDS?|BALLS?)?-?[A-Z]", text)
    if lead:
        return int(lead.group(1))
    return _coded_count(text) if _COUNT_CODED.match(text) else _suffix_count(text)


def _coded_count(text: str) -> int | None:
    """``SOT-23-5`` 5; ``TO-220`` and NXP's outline codes (SOT109-1 is an SO-8) None."""
    m = _CODE_NAME.match(text)
    if m is None or m.group(1) is None or not states_count(text[:m.start(1) - 1], int(m.group(1))):
        return None
    return int(m.group(1))


def _suffix_count(text: str) -> int | None:
    # Only behind a name whose number is a pin count: PowerDI-123 has two leads.
    counts = {int(m.group(2)) for m in re.finditer(r"([A-Z]+)-?(\d{1,4})(?=$|-)", text)
              if (sides(m.group(1)) and len(m.group(2)) < 4)      # DFN2020 is a body
              or m.group(1) in BGA_PREFIXES}
    if len(counts) != 1 or re.search(r"\d-\d+(?=-|$)", text):
        return None                       # two counts: QFN-28-36 has 28 pads on 36 places
    return counts.pop() or None


def says_exposed_pad(family: str | None) -> bool:
    """The family name itself promises an exposed pad (``-1EP``)."""
    return re.search(r"-\d*EP\b", one_spelling(family)) is not None


def is_tab_family(fam: str) -> bool:
    """DPAK, D2PAK, SOT-223, SOT-89: leads on one side, a tab on the other."""
    return _TAB_FAMILY.match(one_spelling(fam)) is not None


def is_tht_family(fam: str) -> bool:
    return _THT_FAMILY.match(one_spelling(fam)) is not None


__all__ = [
    "BGA_PREFIXES",
    "DIP_PREFIXES",
    "DO214_FAMILIES",
    "DUAL_NO_LEAD_PREFIXES",
    "LQFP_PREFIXES",
    "POWER_PREFIXES",
    "QFN_PREFIXES",
    "SOD_FAMILIES",
    "SOIC_PREFIXES",
    "SOT23_FAMILIES",
    "TO92_FAMILIES",
    "TO220_FAMILIES",
    "TWOPAD_FAMILIES",
    "family_pin_count",
    "family_prefix",
    "has_leads",
    "is_coded",
    "is_diode",
    "is_known",
    "is_tab_family",
    "is_tht_family",
    "matched_label",
    "normalize_family",
    "polar_kind",
    "says_exposed_pad",
    "sides",
]
