"""Package/mount agreement: does the MPN's package match the assigned land? (SR-523)

The defect class this exists to catch shipped as SR-460: the ``ne555_*``
templates emitted SMD placeholder footprints (``SOIC-8``, ``0603``) while a
*through-hole* prompt was in flight, and it took a hand walkthrough to notice.
Nothing in the pipeline compared "what package did we source?" against "what
land did we put on the board?" — ERC and DRC are both blind to it, because an
SMD land under a THT part is perfectly legal geometry.

Three levels of comparison, deliberately separated because they have very
different false-positive rates:

* **mount class** — ``tht`` vs ``smd``. Always checked. A disagreement is an
  unambiguous error: the part physically cannot be assembled onto that land.
* **pin count** — ``8-SOIC`` vs ``SOIC-14``. Always checked when both names
  state one (#575); a wrong count is an error like a wrong mount. Names whose
  number is a code (``TO-252-3``) are left out: vendors count the tab or not.
* **package family + size** — ``SOIC-8`` vs ``MSOP-8``, ``0402`` vs ``0805``.
  Only checked under ``strict_package``, because library naming is not
  perfectly normalized and a "mismatch" here is often just vocabulary drift.
  Two vendors' names for one package (MSOP / VSSOP) agree.

Both sides route through the *existing* vocabulary rather than inventing a
second one: :func:`kicad_mcp.footprints.triage.normalize_package` canonicalizes
the distributor package string, and the footprint side prefers reading the real
``.kicad_mod`` over any name heuristic.

Evidence, not guessing: every verdict carries the source it was decided from
(``kicad_mod`` / ``catalog`` / ``mounting_type`` / ``package`` /
``name_heuristic``), so a wrong call is diagnosable without re-deriving it.
Anything that cannot be decided lands in ``unknown`` and never in
``mismatches`` — a detector that cries wolf gets turned off.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, NamedTuple, Optional

from silkroute.core import sexpr
from silkroute.core.lib_id_policy import LibIdRefused
from silkroute.parts.footprints.library import mount_from_pads
from silkroute.parts.footprints.package_reference import PackageSpec, parse_package_name
from silkroute.parts.footprints.triage import normalize_package
from silkroute.parts.package_family import family_classes, find_packages, same_family

MOUNT_THT = "tht"
MOUNT_SMD = "smd"

#: Distributor parameter keys that carry a package string, best first. Mirrors
#: ``mpn_resolver._PACKAGE_PARAM_KEYS`` (which is itself duplicated in
#: ``server._pkg``); kept here so this module has no import cycle into
#: ``authoring``.
PACKAGE_PARAM_KEYS = (
    "Package / Case", "Supplier Device Package", "Package", "Case",
)
MOUNTING_TYPE_PARAM_KEYS = ("Mounting Type", "Mount", "Mounting")

# Two-terminal chip (imperial) codes — always SMD.
_CHIP_CODES = frozenset({
    "01005", "0201", "0402", "0603", "0805", "1206", "1210", "1218",
    "1806", "1812", "2010", "2220", "2512", "2920",
})

# Canonical family token → mount class. Matched longest-prefix-first against
# the *normalized* package name, requiring an exact match or a following "-"
# so "TO-22" never swallows "TO-220" and "TO-220" never swallows "TO-252".
_FAMILY_MOUNT: dict[str, str] = {
    # --- through-hole ----------------------------------------------------
    "DIP": MOUNT_THT, "PDIP": MOUNT_THT, "CDIP": MOUNT_THT,
    "SDIP": MOUNT_THT, "SPDIP": MOUNT_THT, "CERDIP": MOUNT_THT,
    "SIP": MOUNT_THT, "ZIP": MOUNT_THT, "SIPP": MOUNT_THT,
    "TO-3": MOUNT_THT, "TO-5": MOUNT_THT, "TO-8": MOUNT_THT,
    "TO-18": MOUNT_THT, "TO-39": MOUNT_THT, "TO-66": MOUNT_THT,
    "TO-92": MOUNT_THT, "TO-99": MOUNT_THT, "TO-100": MOUNT_THT,
    "TO-126": MOUNT_THT, "TO-127": MOUNT_THT, "TO-202": MOUNT_THT,
    "TO-218": MOUNT_THT, "TO-220": MOUNT_THT, "TO-226": MOUNT_THT,
    "TO-247": MOUNT_THT, "TO-248": MOUNT_THT, "TO-251": MOUNT_THT,
    "TO-264": MOUNT_THT, "TO-3P": MOUNT_THT,
    "DO-7": MOUNT_THT, "DO-15": MOUNT_THT, "DO-27": MOUNT_THT,
    "DO-34": MOUNT_THT, "DO-35": MOUNT_THT, "DO-41": MOUNT_THT,
    "DO-201": MOUNT_THT, "DO-204": MOUNT_THT, "DO-205": MOUNT_THT,
    "AXIAL": MOUNT_THT, "RADIAL": MOUNT_THT, "DISC": MOUNT_THT,
    "THT": MOUNT_THT, "TH": MOUNT_THT,
    # --- surface mount ---------------------------------------------------
    "SOIC": MOUNT_SMD, "SOICN": MOUNT_SMD, "SOICW": MOUNT_SMD,
    "SO": MOUNT_SMD, "SOP": MOUNT_SMD, "PSOP": MOUNT_SMD, "HSOP": MOUNT_SMD,
    "SSOP": MOUNT_SMD, "TSSOP": MOUNT_SMD, "HTSSOP": MOUNT_SMD,
    "QSOP": MOUNT_SMD, "TSOP": MOUNT_SMD, "VSSOP": MOUNT_SMD,
    "MSOP": MOUNT_SMD, "UMAX": MOUNT_SMD,
    "QFN": MOUNT_SMD, "WQFN": MOUNT_SMD, "VQFN": MOUNT_SMD,
    "UQFN": MOUNT_SMD, "TQFN": MOUNT_SMD, "HVQFN": MOUNT_SMD,
    "DFN": MOUNT_SMD, "WDFN": MOUNT_SMD, "VDFN": MOUNT_SMD,
    "SON": MOUNT_SMD, "WSON": MOUNT_SMD, "USON": MOUNT_SMD, "VSON": MOUNT_SMD,
    "QFP": MOUNT_SMD, "LQFP": MOUNT_SMD, "TQFP": MOUNT_SMD,
    "PQFP": MOUNT_SMD, "MQFP": MOUNT_SMD, "HTQFP": MOUNT_SMD,
    "BGA": MOUNT_SMD, "FBGA": MOUNT_SMD, "LFBGA": MOUNT_SMD,
    "TFBGA": MOUNT_SMD, "VFBGA": MOUNT_SMD, "UFBGA": MOUNT_SMD,
    "CSP": MOUNT_SMD, "WLCSP": MOUNT_SMD, "SCSP": MOUNT_SMD,
    "LGA": MOUNT_SMD, "PLCC": MOUNT_SMD, "MLF": MOUNT_SMD,
    "SOT": MOUNT_SMD, "TSOT": MOUNT_SMD, "SC-59": MOUNT_SMD,
    "SC-70": MOUNT_SMD, "SC-74": MOUNT_SMD, "SC-79": MOUNT_SMD,
    "SC-88": MOUNT_SMD, "SC-89": MOUNT_SMD,
    "SOD": MOUNT_SMD, "SMA": MOUNT_SMD, "SMB": MOUNT_SMD, "SMC": MOUNT_SMD,
    "DO-214": MOUNT_SMD, "DO-215": MOUNT_SMD, "DO-216": MOUNT_SMD,
    "DO-219": MOUNT_SMD, "DO-221": MOUNT_SMD,
    "TO-236": MOUNT_SMD, "TO-243": MOUNT_SMD, "TO-252": MOUNT_SMD,
    "TO-253": MOUNT_SMD, "TO-261": MOUNT_SMD, "TO-263": MOUNT_SMD,
    "TO-268": MOUNT_SMD, "TO-277": MOUNT_SMD,
    "DPAK": MOUNT_SMD, "D2PAK": MOUNT_SMD, "D3PAK": MOUNT_SMD,
    "SMD": MOUNT_SMD, "SMT": MOUNT_SMD, "CHIP": MOUNT_SMD,
    "POWERPAK": MOUNT_SMD, "DIRECTFET": MOUNT_SMD,
}

# Longest first so the "exact-or-hyphen" test can't be short-circuited.
_FAMILY_TOKENS: tuple[str, ...] = tuple(
    sorted(_FAMILY_MOUNT, key=len, reverse=True)
)

# Footprint-name substrings, applied to the whole library-qualified id after
# upper-casing. Only consulted when the real .kicad_mod could not be read.
# Ordered: the first hit wins, so put the specific ones first.
_FOOTPRINT_NAME_HINTS: tuple[tuple[str, str], ...] = (
    ("_SMD", MOUNT_SMD), ("-SMD", MOUNT_SMD), ("_SMT", MOUNT_SMD),
    ("_THT", MOUNT_THT), ("-THT", MOUNT_THT), ("_TH_", MOUNT_THT),
    ("PACKAGE_DIP", MOUNT_THT), ("PACKAGE_TO_SOT_THT", MOUNT_THT),
    ("RESISTOR_THT", MOUNT_THT), ("CAPACITOR_THT", MOUNT_THT),
    ("DIODE_THT", MOUNT_THT), ("INDUCTOR_THT", MOUNT_THT),
    ("BUTTON_SWITCH_THT", MOUNT_THT), ("TERMINALBLOCK", MOUNT_THT),
    ("VARISTOR", MOUNT_THT), ("POTENTIOMETER_THT", MOUNT_THT),
    ("PACKAGE_TO_SOT_SMD", MOUNT_SMD), ("PACKAGE_SO", MOUNT_SMD),
    ("PACKAGE_QFP", MOUNT_SMD), ("PACKAGE_DFN_QFN", MOUNT_SMD),
    ("PACKAGE_BGA", MOUNT_SMD), ("PACKAGE_CSP", MOUNT_SMD),
    ("PACKAGE_LGA", MOUNT_SMD), ("PACKAGE_SON", MOUNT_SMD),
    ("RESISTOR_SMD", MOUNT_SMD), ("CAPACITOR_SMD", MOUNT_SMD),
    ("DIODE_SMD", MOUNT_SMD), ("INDUCTOR_SMD", MOUNT_SMD),
    ("CRYSTAL:CRYSTAL_SMD", MOUNT_SMD),
)

# Package family recovered from a footprint leaf name, most specific first.
# KiCad leaf names glue the family to a dimension suffix with an underscore
# (``DIP-8_W7.62mm``, ``SOIC-8_3.9x4.9mm_P1.27mm``), and ``_`` is a word
# character — so ``\b`` is useless here. Hand-rolled boundaries instead:
# nothing alphanumeric before, no digit continuing the pin count after.
_FAM = r"(?<![A-Z0-9])({})(?![0-9])"
_FOOTPRINT_FAMILY_RES: tuple[re.Pattern[str], ...] = tuple(
    re.compile(_FAM.format(body)) for body in (
        r"DIP-\d+", r"SOIC-\d+", r"SSOP-\d+", r"TSSOP-\d+", r"MSOP-\d+",
        r"VSSOP-\d+", r"QFN-\d+", r"DFN-\d+", r"LQFP-\d+", r"TQFP-\d+",
        r"BGA-\d+", r"SOT-\d+(?:-\d+)?", r"SOD-\d+", r"TO-\d+(?:-\d+)?",
        r"DO-\d+",
        r"01005|0201|0402|0603|0805|1206|1210|1806|1812|2010|2220|2512",
    )
)


# --- classification -------------------------------------------------------


def _family_of(canonical: str) -> Optional[str]:
    """Longest known family token that ``canonical`` starts with.

    A token matches on an exact hit, on a following ``-`` (``DIP-8``), or on a
    following *letter* variant suffix (``DO-214AC``, ``TO-220AB``). It never
    matches on a following digit — that is what keeps ``TO-3`` off ``TO-39``
    and ``TO-22`` off ``TO-220``, and why the tokens are tried longest-first.
    """
    for tok in _FAMILY_TOKENS:
        if canonical == tok or canonical.startswith(tok + "-"):
            return tok
        if canonical.startswith(tok) and not canonical[len(tok)].isdigit():
            return tok
    return None


def package_mount_class(package: Any) -> Optional[str]:
    """``"tht"`` / ``"smd"`` / ``None`` for a distributor package string.

    Runs the string through :func:`normalize_package` first, so DigiKey's
    composite forms (``"8-DIP (0.300\\", 7.62mm)"`` → ``DIP-8``) classify the
    same as bare family names. Returns ``None`` — never a guess — when the
    family is not in the table.
    """
    canonical = normalize_package(package)
    if not canonical:
        return None
    canonical = canonical.upper()
    if canonical in _CHIP_CODES:
        return MOUNT_SMD
    fam = _family_of(canonical)
    return _FAMILY_MOUNT.get(fam) if fam else None


def mounting_type_mount_class(text: Any) -> Optional[str]:
    """``"tht"`` / ``"smd"`` / ``None`` for a distributor "Mounting Type".

    Authoritative when present — it is the vendor stating the fact directly
    rather than us inferring it from a package name. ``"Chassis Mount"``,
    ``"Panel Mount"``, ``"Free Hanging"`` and friends stay ``None``: they are
    real values that say nothing about the land pattern.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    t = text.strip().upper()
    if "THROUGH" in t or t in ("TH", "THT"):
        return MOUNT_THT
    if "SURFACE" in t or t in ("SMD", "SMT"):
        return MOUNT_SMD
    return None


def footprint_package_family(footprint: Any) -> Optional[str]:
    """Canonical package family recovered from a footprint id, or ``None``.

    ``Package_DIP:DIP-8_W7.62mm`` → ``DIP-8``;
    ``Resistor_SMD:R_0603_1608Metric`` → ``0603``; bare catalog keys
    (``0603``, ``SOIC-8``) pass through :func:`normalize_package`.

    ``None`` when the name carries no recognizable family — a dimension-coded
    land like ``R_Axial_DIN0207_L6.3mm_D2.5mm_P10.16mm_Horizontal`` has no
    package family to compare against, and returning the raw string would
    manufacture a ``package_mismatch`` out of nothing.
    """
    if not isinstance(footprint, str) or not footprint.strip():
        return None
    leaf = footprint.split(":", 1)[-1].strip()
    for pat in _FOOTPRINT_FAMILY_RES:
        m = pat.search(leaf.upper())
        if m:
            return m.group(1)
    canonical = normalize_package(leaf)
    if not canonical:
        return None
    up = canonical.upper()
    if up in _CHIP_CODES or _family_of(up):
        return up
    return None


class _Land(NamedTuple):
    """What a footprint's own attr and pads say about its mount."""

    mount: Optional[str]
    #: Why attr and pads do not tell one story; ``""`` when they do.
    note: str = ""
    #: The land may take either mount, so it contradicts no part.
    either: bool = False


_ATTR_MOUNT = {"through_hole": MOUNT_THT, "smd": MOUNT_SMD}


def _judge_land(stated: Optional[str], pads: Iterable[tuple[str, str]]) -> _Land:
    """The land's mount from its stated attr and its ``(number, type)`` pads (SR-3061).

    The attr decides; without one, :func:`~.library.mount_from_pads`. Two cases
    where the file does not settle it, with what stock KiCad 10.0.0 holds
    (14,441 footprints that state a mount and have soldered pads):

    * **No pad of the stated kind** (``smd``, every soldered pad drilled; or
      ``through_hole``, none drilled): no stock file, so the attr is wrong and
      the pads decide. Stray unnumbered pads do not count.
    * **Both kinds, and attr and rule differ** (4 stock files, the attr right in
      all 4; a converter's flag is less reliable), **or a hole in every SMD
      land** (the Raspberry Pi Pico and SOT-227): the attr still names the
      mount, but ``either`` is set and no conflict is reported on it.
    """
    pads = list(pads)
    by_rule = _ATTR_MOUNT.get(mount_from_pads(pads) or "")
    voters = [p for p in pads if p[0]] or pads
    smd = {n for n, t in voters if t == "smd"}
    drilled = {n for n, t in voters if t == "thru_hole"}
    if not smd or not drilled:
        if stated and by_rule and stated != by_rule:
            return _Land(by_rule, f"its attr says {stated} but every numbered "
                                  f"soldered pad is {by_rule}")
        return _Land(stated or by_rule)
    if smd == drilled:
        return _Land(stated or by_rule, "every land has both SMD copper and a "
                                        "plated hole", either=True)
    if stated and stated != by_rule:
        return _Land(stated, f"its attr says {stated} but most of its pads are "
                             f"{by_rule}", either=True)
    return _Land(stated or by_rule)


def _land_of_file(path: Path) -> _Land:
    """:func:`_judge_land` of a ``.kicad_mod``. Read from the file, not from its
    catalog entry: that has one ``pad_meta`` record per number, and ``smd`` for
    a file that states no mount."""
    root = sexpr.load(path)
    attr = [str(t) for t in (sexpr.first(root, "attr") or [])[1:]]
    stated = next((_ATTR_MOUNT[t] for t in attr if t in _ATTR_MOUNT), None)
    return _judge_land(stated, ((str(n[1]), str(n[2])) for n in sexpr.find_all(root, "pad")))


def _land_of_entry(entry: dict) -> _Land:
    """:func:`_judge_land` of a catalog entry; a pad without ``pad_meta`` is SMD."""
    meta = entry.get("pad_meta") or {}
    pads = ((str(p[0]), (meta.get(p[0]) or {}).get("pad_type", "smd"))
            for p in entry.get("pads") or ())
    return _judge_land(_ATTR_MOUNT.get(str(entry.get("attr", ""))), pads)


def _mount_from_name(footprint: str) -> Optional[str]:
    up = footprint.upper()
    for needle, mount in _FOOTPRINT_NAME_HINTS:
        if needle in up:
            return mount
    return None


def footprint_mount_class(footprint: Any) -> tuple[Optional[str], str]:
    """``(mount_class, evidence)`` for an assigned footprint.

    Resolution order, most trustworthy first:

    1. ``kicad_mod`` — the footprint is a library-qualified id (or a TH catalog
       alias that resolves to one) and its ``.kicad_mod`` was read off disk:
       its attr, checked against its pads (:func:`_judge_land`).
    2. ``catalog`` — the emitter's ``FOOTPRINT_CATALOG`` entry for a bare key.
    3. ``name_heuristic`` — KiCad library naming (``Package_DIP:``, ``_THT``,
       ``Resistor_SMD:``). Used only when the file could not be read, e.g. on a
       machine with no KiCad libraries installed.
    4. ``package_name`` — last resort: treat the footprint name as a package
       string and classify it like an MPN package.

    Returns ``(None, "unknown")`` rather than guessing.
    """
    land, evidence = _footprint_land(footprint)
    return land.mount, evidence


def _footprint_land(footprint: Any) -> tuple[_Land, str]:
    """:func:`footprint_mount_class` with the whole :class:`_Land`."""
    if not isinstance(footprint, str) or not footprint.strip():
        return _Land(None), "unknown"
    fp = footprint.strip()

    # Tier 1/2 need the authoring layer; import lazily so this module stays
    # importable from the footprints package without pulling in the emitter.
    try:
        from silkroute.parts.authoring import library_footprint as _lf
    except Exception:  # pragma: no cover - defensive
        _lf = None  # type: ignore[assignment]

    if _lf is not None:
        fp_id = fp
        if not _lf.is_library_footprint_id(fp_id):
            alias = _lf.resolve_th_alias(fp_id)
            if alias:
                fp_id = alias
        if _lf.is_library_footprint_id(fp_id):
            try:
                path, _tried = _lf.resolve_library_footprint_path(fp_id)
            except LibIdRefused:
                raise               # SR-2655: a refusal, not an unknown mount
            except Exception:  # pragma: no cover - defensive
                path = None
            if path is not None:
                try:
                    land = _land_of_file(path)
                except Exception:  # unreadable or malformed: the name decides
                    land = _Land(None)
                if land.mount:
                    return land, "kicad_mod"

    try:
        from silkroute.parts.authoring.pcb.footprint_catalog import FOOTPRINT_CATALOG
    except Exception:  # pragma: no cover - defensive
        FOOTPRINT_CATALOG = {}  # type: ignore[assignment]
    entry = FOOTPRINT_CATALOG.get(fp)
    if isinstance(entry, dict):
        land = _land_of_entry(entry)
        if land.mount:
            return land, "catalog"

    mount = _mount_from_name(fp)
    if mount:
        return _Land(mount), "name_heuristic"

    mount = package_mount_class(footprint_package_family(fp))
    if mount:
        return _Land(mount), "package_name"
    return _Land(None), "unknown"


# --- per-part record ------------------------------------------------------


@dataclass
class PartMountCheck:
    """One part's package-vs-footprint verdict, with the evidence behind it."""

    ref: str
    footprint: Optional[str] = None
    mpn: Optional[str] = None
    manufacturer: Optional[str] = None
    package: Optional[str] = None
    package_normalized: Optional[str] = None
    package_source: str = "none"
    mpn_mount: Optional[str] = None
    mpn_mount_source: str = "unknown"
    footprint_mount: Optional[str] = None
    footprint_mount_source: str = "unknown"
    footprint_package: Optional[str] = None
    verdict: str = "unknown"          # agree | mount_mismatch | package_mismatch | unknown
    severity: Optional[str] = None    # error (mount, pin count) | warning (package)
    reason: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


# --- part-record extraction ----------------------------------------------


def _first_param(params: Any, keys: tuple[str, ...]) -> Optional[str]:
    if not isinstance(params, dict):
        return None
    for k in keys:
        v = params.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    # Case-insensitive second pass — property casing drifts between sources.
    lowered = {str(k).lower(): v for k, v in params.items()}
    for k in keys:
        v = lowered.get(k.lower())
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def _parts_from_spec(spec: dict) -> list[dict]:
    """Normalized part records from a circuit-spec dict.

    Reads the *raw* dicts rather than lifting through ``parse_spec``: ``mpn``
    and ``package`` (both written by ``resolve_circuit_mpns``) do not survive
    the lift — ``PartSpec`` has no ``mpn`` field and ``_promote_sourcing_props``
    promotes only ``mpn``/``manufacturer``/``datasheet_url``, dropping
    ``package`` entirely.
    """
    out: list[dict] = []
    for i, p in enumerate(spec.get("parts") or []):
        if not isinstance(p, dict):
            continue
        props = p.get("properties") if isinstance(p.get("properties"), dict) else {}
        mpn = p.get("mpn") or _first_param(props, ("MPN", "mpn"))
        package = p.get("package") or _first_param(props, PACKAGE_PARAM_KEYS)
        out.append({
            "ref": str(p.get("ref") or f"<part {i}>"),
            "footprint": p.get("footprint"),
            "mpn": mpn,
            "manufacturer": (p.get("manufacturer")
                             or _first_param(props, ("Manufacturer", "manufacturer"))),
            "package": package,
            "mounting_type": _first_param(props, MOUNTING_TYPE_PARAM_KEYS),
        })
    return out


def _parts_from_project(project_path: str | Path) -> tuple[list[dict], list[str]]:
    """Normalized part records from a built project via ``describe_project``.

    The netlist route is the only one that surfaces the ``MPN`` property —
    ``sch_extractor.extract_parts`` reads a hardcoded property list that
    excludes it.
    """
    from silkroute.core.schematic import describe_project

    desc = describe_project(project_path)
    notes: list[str] = []
    out: list[dict] = []
    for comp in desc.get("components") or []:
        props = comp.get("properties") or {}
        out.append({
            "ref": str(comp.get("ref") or "?"),
            "footprint": comp.get("footprint"),
            "mpn": _first_param(props, ("MPN", "mpn")),
            "manufacturer": _first_param(props, ("Manufacturer", "manufacturer")),
            "package": _first_param(props, PACKAGE_PARAM_KEYS),
            "mounting_type": _first_param(props, MOUNTING_TYPE_PARAM_KEYS),
        })
    if out and not any(r["package"] for r in out):
        notes.append(
            "no Package property on any component — packages must come from a "
            "supply lookup (resolve_missing_packages=True) or the check stays "
            "unknown for MPN-only parts"
        )
    return out, notes


# --- supply lookup (cassette-replayable) ----------------------------------


def default_package_lookup(mpn: str, manufacturer: Optional[str] = None) -> dict:
    """Look one MPN's package + mounting type up through ``resolve_supply``.

    Goes through the registry-backed unified surface, which means the
    ``KICAD_MCP_SUPPLY_CASSETTE`` record/replay layer wraps it — so this is
    testable offline against a cassette and never needs live credentials in a
    test or an eval. Returns ``{}`` when nothing resolves; ``resolve_supply``
    turns a backend failure into a per-source diagnostic rather than raising,
    so a missing key degrades to "unknown", not to an error.
    """
    from silkroute.parts.footprints.supply import resolve_supply

    # limit=10 deliberately: it is the shape distributor searches are recorded
    # at (``find_parts``' default, and what the committed ``evals/cassettes``
    # entries carry). The cassette key is a hash over the *normalized request*,
    # so an off-by-one limit turns a perfectly good fixture into a CassetteMiss.
    try:
        res = resolve_supply(mpn, limit=10, manufacturer=manufacturer)
    except Exception as exc:  # noqa: BLE001 — a lookup failure is "unknown"
        return {"error": str(exc)}
    out: dict = {}
    # Offers come back best-first. Take the first package and the first
    # mounting type found across *all* of them, not just ``best``: the ranked
    # winner is chosen on stock/price, and the vendor that states "Mounting
    # Type: Through Hole" outright is often not it (LCSC carries a package
    # string, DigiKey carries the explicit parameter).
    for offer in res.get("offers") or []:
        if not isinstance(offer, dict):
            continue
        params = offer.get("parameters") or {}
        pkg = offer.get("package") or _first_param(params, PACKAGE_PARAM_KEYS)
        if pkg and not out.get("package"):
            out["package"] = pkg
            out["source"] = offer.get("source")
        mt = _first_param(params, MOUNTING_TYPE_PARAM_KEYS)
        if mt and not out.get("mounting_type"):
            out["mounting_type"] = mt
            out.setdefault("source", offer.get("source"))
    return out


# --- the check ------------------------------------------------------------

#: Kinds of package whose name states the number of leads.
_COUNTED = frozenset({"so", "msop", "tssop", "ssop", "tvsop", "tsop", "qfn", "dfn", "qfp",
                      "dip", "bga", "csp", "lga", "lcc", "sot23"})


def _counted_pins(spec: PackageSpec | None) -> int | None:
    if spec is None or not family_classes(spec.family) & _COUNTED:
        return None
    return spec.pins


def _pin_count_conflict(chk: PartMountCheck) -> tuple[int, int] | None:
    """``(package's pins, footprint's pins)`` when both names say and differ."""
    named = next((n for n in find_packages(chk.package or "") if n.pins), None)
    package = parse_package_name(chk.package_normalized or "")
    want = _counted_pins(package) or (
        _counted_pins(PackageSpec(named.family, named.pins)) if named else None)
    leaf = str(chk.footprint or "").split(":", 1)[-1]
    land = parse_package_name(leaf)
    got = _counted_pins(land) or (3 if leaf.upper() == "SOT-23" else None)
    if want is None or got is None or want == got:
        return None
    # A few vendors count the exposed pad as a pin.
    return None if land and land.has_ep and want == got + 1 else (want, got)


def _same_package(want: str, got: str) -> bool:
    if want == got:
        return True
    if want in _CHIP_CODES or got in _CHIP_CODES:
        return False
    spec = parse_package_name(want)
    return bool(same_family(want, got, spec.pins if spec else None))


def _check_one(rec: dict, *, strict_package: bool) -> PartMountCheck:
    chk = PartMountCheck(
        ref=rec["ref"],
        footprint=rec.get("footprint"),
        mpn=rec.get("mpn"),
        manufacturer=rec.get("manufacturer"),
        package=rec.get("package"),
        package_source=rec.get("package_source", "spec" if rec.get("package") else "none"),
    )
    chk.package_normalized = normalize_package(chk.package)
    land, chk.footprint_mount_source = _footprint_land(chk.footprint)
    chk.footprint_mount = land.mount
    chk.footprint_package = footprint_package_family(chk.footprint)

    mount_from_type = mounting_type_mount_class(rec.get("mounting_type"))
    if mount_from_type:
        chk.mpn_mount, chk.mpn_mount_source = mount_from_type, "mounting_type"
    else:
        from_pkg = package_mount_class(chk.package)
        if from_pkg:
            chk.mpn_mount, chk.mpn_mount_source = from_pkg, "package"

    if chk.mpn_mount is None or chk.footprint_mount is None:
        chk.verdict = "unknown"
        missing = []
        if chk.mpn_mount is None:
            missing.append(
                "no package/mounting-type for the MPN" if not chk.mpn
                else f"package {chk.package!r} not in the mount vocabulary"
            )
        if chk.footprint_mount is None:
            missing.append(f"could not classify footprint {chk.footprint!r}")
        chk.reason = "; ".join(missing)
        return chk

    if chk.mpn_mount != chk.footprint_mount and land.either:
        chk.verdict = "unknown"
        chk.reason = (
            f"MPN {chk.mpn or '?'} is {chk.mpn_mount.upper()} and footprint "
            f"{chk.footprint!r} may take either mount: {land.note}. Confirm by eye."
        )
        return chk

    if chk.mpn_mount != chk.footprint_mount:
        chk.verdict = "mount_mismatch"
        chk.severity = "error"
        chk.reason = (
            f"MPN {chk.mpn or '?'} is {chk.mpn_mount.upper()} "
            f"(from {chk.mpn_mount_source}: {chk.package or rec.get('mounting_type')!r}) "
            f"but footprint {chk.footprint!r} is {chk.footprint_mount.upper()} "
            f"(from {chk.footprint_mount_source}{'; ' if land.note else ''}{land.note}). "
            f"The part cannot be assembled "
            f"onto that land."
        )
        return chk

    pins = _pin_count_conflict(chk)
    if pins is not None:
        chk.verdict = "package_mismatch"
        chk.severity = "error"
        chk.reason = (
            f"MPN {chk.mpn or '?'} comes in {chk.package!r} with {pins[0]} pins but "
            f"footprint {chk.footprint!r} is for {pins[1]}"
        )
        return chk

    if strict_package and chk.package_normalized and chk.footprint_package:
        want = chk.package_normalized.upper()
        got = chk.footprint_package.upper()
        if not _same_package(want, got):
            chk.verdict = "package_mismatch"
            chk.severity = "warning"
            chk.reason = (
                f"mount class agrees ({chk.mpn_mount}) but package family "
                f"differs: MPN package {want} vs footprint {got}. Library "
                f"naming is not fully normalized — confirm before acting."
            )
            return chk

    chk.verdict = "agree"
    chk.reason = f"both {chk.mpn_mount} ({chk.mpn_mount_source} / {chk.footprint_mount_source})"
    return chk


def check_mount_agreement(
    spec_or_project: dict | str | Path,
    *,
    strict_package: bool = False,
    resolve_missing_packages: bool = True,
    lookup_fn: Optional[Callable[..., dict]] = None,
) -> dict:
    """Compare each part's MPN package against its assigned footprint.

    See the module docstring for what this catches and what it deliberately
    does not. Returns counts plus the full per-part lists — ``mismatches``,
    ``agreements``, ``unknown`` — never a summary.
    """
    notes: list[str] = []
    if isinstance(spec_or_project, dict):
        records = _parts_from_spec(spec_or_project)
        source = "spec"
    else:
        path = Path(spec_or_project)
        records, project_notes = _parts_from_project(path)
        notes.extend(project_notes)
        source = str(path)

    lookups = 0
    if resolve_missing_packages:
        fn = lookup_fn or default_package_lookup
        cache: dict[tuple[str, Optional[str]], dict] = {}
        for rec in records:
            if rec.get("package") or rec.get("mounting_type") or not rec.get("mpn"):
                continue
            key = (rec["mpn"], rec.get("manufacturer"))
            if key not in cache:
                cache[key] = fn(rec["mpn"], rec.get("manufacturer")) or {}
                lookups += 1
            found = cache[key]
            if found.get("package"):
                rec["package"] = found["package"]
                rec["package_source"] = f"lookup:{found.get('source') or 'supply'}"
            if found.get("mounting_type"):
                rec["mounting_type"] = found["mounting_type"]

    checks = [_check_one(r, strict_package=strict_package) for r in records]
    mismatches = [c for c in checks if c.verdict in ("mount_mismatch", "package_mismatch")]
    agreements = [c for c in checks if c.verdict == "agree"]
    unknown = [c for c in checks if c.verdict == "unknown"]

    return {
        "ok": not mismatches,
        "source": source,
        "strict_package": strict_package,
        "part_count": len(records),
        "checked_count": len(agreements) + len(mismatches),
        "mismatch_count": len(mismatches),
        "mount_mismatch_count": sum(1 for c in mismatches if c.verdict == "mount_mismatch"),
        "package_mismatch_count": sum(1 for c in mismatches if c.verdict == "package_mismatch"),
        "agree_count": len(agreements),
        "unknown_count": len(unknown),
        "supply_lookups": lookups,
        "mismatches": [c.to_dict() for c in mismatches],
        "agreements": [c.to_dict() for c in agreements],
        "unknown": [c.to_dict() for c in unknown],
        "notes": notes,
    }


__all__ = [
    "MOUNT_SMD",
    "MOUNT_THT",
    "PACKAGE_PARAM_KEYS",
    "PartMountCheck",
    "check_mount_agreement",
    "default_package_lookup",
    "footprint_mount_class",
    "footprint_package_family",
    "mounting_type_mount_class",
    "package_mount_class",
]
