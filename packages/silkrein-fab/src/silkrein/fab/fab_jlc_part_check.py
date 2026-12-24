"""Is the part behind each LCSC code the part on the schematic (issue #691)?

JLCPCB places by the ``LCSC Part #`` alone and ``bom.jlcpcb.csv`` has no column
for a manufacturer's part number, so a code that belongs to another part is built
as that other part. :func:`add_to_package` compares each BOM line's symbol with what
the assembly catalog answered for its code and writes the result to
``bom_reports["jlcpcb"]["part_check"]``. It asks the catalog nothing itself: it reads
the answers ``jlc_catalog=True`` already fetched.

Each line is ``match``, ``differs`` or ``not_checked``:

* ``differs`` - the part number, the package or the value contradicts the symbol.
  Both readings are in the entry and in a warning.
* ``match`` - the part number is the symbol's (packing codes aside) and nothing
  contradicts it; or, for a resistor, capacitor or inductor whose symbol has no
  part number, value and package both agree.
* ``not_checked`` - everything else: no code, no answer, or an answer that does not
  settle it. ``why`` says which. It is never counted as a match.

Part numbers are compared by :func:`~silkrein.parts.footprints.mpn_match.same_order_code`.
One that only begins the other (``AMS1117`` and ``AMS1117-3.3``) is not settled: the
rest can be a package, a voltage or nothing that matters. Packages are compared by
:func:`~silkrein.parts.footprints.triage_packages.packages_agree` and, for the many
names one land has, :func:`~silkrein.parts.footprints.mount_agreement.check_mount_agreement`.
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from silkrein.core.component_values import parse
from silkrein.core.unrun_check import TOOL_FAILURES
from silkrein.fab import fab_bom_vendor
from silkrein.parts.footprints.mount_agreement import (
    check_mount_agreement,
    footprint_package_family,
)
from silkrein.parts.footprints.mpn_match import match_name, same_order_code
from silkrein.parts.footprints.package_match import compare_packages
from silkrein.parts.footprints.package_reference import parse_package_name
from silkrein.parts.footprints.triage_packages import package_size, packages_agree
from silkrein.parts.package_family import family_classes, find_packages, same_family

if TYPE_CHECKING:
    from silkrein.core.cli import KiCadCli
    from silkrein.fab.manufacturing import FabPackage

MATCH, DIFFERS, NOT_CHECKED = "match", "differs", "not_checked"

COMPARED = ("the symbol's MPN with the catalog's part number; the footprint's package kind, "
            "lead count and, where both names state one, body size with the catalog's package; "
            "for R, C and L also the value with the one in the catalog's description")
NOT_COMPARED = ("manufacturer, tolerance, voltage, power, dielectric, exposed pad, pin order; "
                "the value of any part but R, C and L")

_CODE_RE = re.compile(r"C\d+", re.IGNORECASE)
_BLANK = frozenset({"", "~", "-", "N/A"})
_PASSIVE_RE = re.compile(r"([RCL])\d")
_PASSIVE_UNIT = {"R": "ohm", "C": "f", "L": "h"}
#: A value with its unit in a catalog description: "10kΩ", "100nF", "2.2uH".
#: Not "100MHz", nor the temperature coefficient "100ppm/℃".
_STATED_RE = re.compile(
    r"(?<![\w.])\d+(?:\.\d+)?\s?[pnuµμmkKMG]?(?:Ω|\u2126|[Oo]hms?|F|H)(?![A-Za-z0-9/])")
#: LCSC gives the body width of an SO package in mils: "SOIC-8_208mil".
_SO_MILS_RE = re.compile(r"(?:SOIC|SOP|SO)-(\d+)[-_ ](\d{3})mil", re.IGNORECASE)
_SO_WIDTH_MM = {"150": 3.9, "173": 4.4, "208": 5.3, "209": 5.3, "300": 7.5}
_STATES_BODY_RE = re.compile(r"\d\s*(?:mm)?\s*[xX\u00d7]\s*\d|\d\s*mm\s+Width")
#: Kinds whose names stand for different lead counts without writing them as one.
_COUNT_IN_NAME = frozenset({"sc70", "sot5x3"})


def _text(v: Any) -> str:
    s = str(v or "").strip()
    return "" if s.upper() in _BLANK else s


# --- part number ----------------------------------------------------------------


def compare_mpn(symbol: Any, catalog: Any) -> dict:
    """``{"status", "symbol", "catalog"}`` and a ``note`` where it is not settled."""
    a, b = _text(symbol), _text(catalog)
    out = {"symbol": a or None, "catalog": b or None}
    if not a or not b:
        who = "symbol has no MPN" if not a else "catalog gives no part number"
        return {"status": NOT_CHECKED, **out, "note": who}
    if same_order_code(a, b) is not None:
        return {"status": MATCH, **out}
    if match_name(a, b) is not None or match_name(b, a) is not None:
        return {"status": NOT_CHECKED, **out,
                "note": f"part number {a} on the symbol and {b} in the catalog: one begins the "
                        f"other, and the rest can be another version"}
    return {"status": DIFFERS, **out}


# --- package ----------------------------------------------------------------------


def _names_kind(text: str) -> bool:
    """Does ``text`` name a package at all? ``SMD`` does not."""
    return bool(family_classes(text)) or package_size(text).source == "table"


def _land_package(footprint: str) -> str | None:
    """The package a footprint is for, as a vendor would write it: ``QFN-32 (5x5mm)``."""
    leaf = footprint.split(":", 1)[-1].strip()
    names = []
    if spec := parse_package_name(leaf):
        pins = f"-{spec.pins}" if spec.pins else ""
        body = f" ({spec.body_mm[0]:g}x{spec.body_mm[1]:g}mm)" if spec.body_mm else ""
        names.append(f"{spec.family}{pins}{body}")
    names.append(footprint_package_family(leaf) or "")
    names += [p.family for p in find_packages(leaf.replace("_", " "))]
    return next((n for n in names if n and _names_kind(n)), None)


def _vendor_package(text: str) -> str:
    """The catalog's package with an SO body width in mm, as ``package_size`` reads it."""
    m = _SO_MILS_RE.match(text)
    width = _SO_WIDTH_MM.get(m[2]) if m else None
    return f"SOIC-{m[1]} ({width:.2f}mm Width)" if m and width else text


def _pins(text: str) -> int | None:
    return next((p.pins for p in find_packages(text) if p.pins), None)


def _contradiction(footprint: str, land: str, vendor: str) -> str | None:
    """What of the package differs (``kind`` / ``body``), or ``None``."""
    res = check_mount_agreement(
        {"parts": [{"ref": "X1", "footprint": footprint, "package": vendor}]},
        strict_package=True, resolve_missing_packages=False)
    pins = _pins(land), _pins(vendor)
    if res["mismatches"] or same_family(land, vendor, pins[0]) is False:
        return "kind"
    if (None not in pins and pins[0] != pins[1]
            and family_classes(land) & family_classes(vendor) & _COUNT_IN_NAME):
        return "kind"
    if all(_STATES_BODY_RE.search(t) for t in (land, vendor)):
        a, b = package_size(land).area, package_size(vendor).area
        if a and b and abs(a - b) > 0.1 * a:
            return "body"
    return None


def _stated_body_differs(land: str, vendor: str) -> bool:
    """Both texts state a body and the bodies differ. ``packages_agree`` allows 10 % of
    area, which lets a 4.40 mm SO pass for a 3.90 mm one; a difference by name alone
    (``SOT-23`` / ``SOT-23-3``) is not taken from here."""
    got = compare_packages([land], [vendor])
    return got["status"] == "different" and got.get("basis") == "package_dims"


def compare_package(footprint: Any, catalog: Any) -> dict:
    """``{"status", "symbol", "catalog"}``: the footprint's name and the catalog's text."""
    a, b = _text(footprint), _text(catalog)
    out = {"symbol": a.split(":", 1)[-1] or None, "catalog": b or None}
    if not a or not b:
        who = "symbol has no footprint" if not a else "catalog gives no package"
        return {"status": NOT_CHECKED, **out, "note": who}
    land, vendor = _land_package(a), _vendor_package(b)
    if land is None or not _names_kind(vendor):
        return {"status": NOT_CHECKED, **out,
                "note": f"no package can be read from {out['symbol'] if land is None else b}"}
    if _stated_body_differs(land, vendor):
        return {"status": DIFFERS, **out, "what": "body"}
    if packages_agree(land, vendor):
        return {"status": MATCH, **out}
    what = _contradiction(a, land, vendor)
    return {"status": DIFFERS, **out, "what": what} if what else {"status": MATCH, **out}


# --- value ------------------------------------------------------------------------


def _symbol_value(text: str, letter: str) -> float | None:
    """``10k``, ``100nF`` or the first word of ``100nF 16V``, in SI units."""
    whole = parse(text)
    got = whole or parse(re.split(r"[\s/,]+", text)[0])
    if got is None or got.unit not in ("", _PASSIVE_UNIT[letter], *(("r", "ohms")
                                       if letter == "R" else ())):
        return None
    if not got.unit and not got.prefix and (letter != "R" or whole is None):
        return None         # a bare "100" is ohms on a resistor and anybody's guess on a capacitor
    return got.value


def compare_value(refs: list[str], value: Any, description: Any) -> dict | None:
    """The same for the value of an R, C or L; ``None`` for any other part."""
    letters = {m[1] if (m := _PASSIVE_RE.match(r)) else None for r in refs}
    letter = letters.pop() if len(letters) == 1 else None
    if letter is None:
        return None
    drawn = _text(value)
    stated = {v.value: v.text for t in _STATED_RE.findall(_text(description))
              if (v := parse(t)) and v.unit.removesuffix("s") == _PASSIVE_UNIT[letter]}
    out = {"symbol": drawn or None, "catalog": " / ".join(stated.values()) or None}
    mine = _symbol_value(drawn, letter)
    if mine is None or len(stated) != 1:
        note = (f"the symbol's value {drawn!r} is not read as a number" if mine is None else
                "catalog description gives several values" if stated else
                "catalog description gives no value")
        return {"status": NOT_CHECKED, **out, "note": note}
    same = math.isclose(mine, next(iter(stated)), rel_tol=1e-6)
    return {"status": MATCH if same else DIFFERS, **out}


# --- a line, the BOM --------------------------------------------------------------


def _no_answer(code: str, answer: Mapping | None) -> str | None:
    """Why the catalog says nothing about ``code``; ``None`` when it does."""
    if not code:
        return "no LCSC code"
    if not _CODE_RE.fullmatch(code):
        return f"{code!r} is not an LCSC code"
    if not answer:
        return "the catalog was not asked"
    if not answer.get("ok"):
        return f"catalog lookup failed: {answer.get('error') or 'no reason given'}"
    if not answer.get("found") or not answer.get("part"):
        return "not in JLCPCB's catalog"
    return None


def check_line(row: Mapping, answers: Mapping[str, Mapping]) -> dict:
    """One BOM line: ``row`` has ``Reference``, ``Value``, ``Footprint``, ``MPN`` and
    ``LCSC``; ``answers`` is ``{code: JlcCatalog.lookup result}``."""
    refs = [r.strip() for r in _text(row.get("Reference")).split(",") if r.strip()]
    code = _text(row.get("LCSC")).upper()
    entry: dict[str, Any] = {"refs": refs, "lcsc": code or None}
    if why := _no_answer(code, answers.get(code)):
        return {**entry, "status": NOT_CHECKED, "why": why}
    part = answers[code]["part"]
    checks = {"mpn": compare_mpn(row.get("MPN"), part.get("mpn")),
              "package": compare_package(row.get("Footprint"), part.get("package"))}
    if value := compare_value(refs, row.get("Value"), part.get("description")):
        checks["value"] = value
    differs = [k for k, c in checks.items() if c["status"] == DIFFERS]
    if differs:
        return {**entry, "status": DIFFERS, "differs": differs, **checks}
    if checks["mpn"]["symbol"]:
        settled = checks["mpn"]["status"] == MATCH
        needed = ("mpn",)
    else:
        settled = "value" in checks and checks["package"]["status"] == checks["value"][
            "status"] == MATCH
        needed = tuple(checks)
    if settled:
        return {**entry, "status": MATCH, **checks}
    why = "; ".join(checks[k]["note"] for k in needed if "note" in checks[k])
    return {**entry, "status": NOT_CHECKED, "why": why, **checks}


def check_lines(rows: list[dict], answers: Mapping[str, Mapping]) -> dict:
    """The report of every line. Lines are per value, footprint, MPN and code, so a
    line of the BOM file whose symbols have different MPNs is several here."""
    lines = [check_line(r, answers) for r in rows]
    by = {s: [e for e in lines if e["status"] == s] for s in (DIFFERS, NOT_CHECKED, MATCH)}
    return {"checked": True, "lines": len(lines), "counts": {s: len(v) for s, v in by.items()},
            **by, "compared": COMPARED, "not_compared": NOT_COMPARED}


def _some(texts: list[str]) -> str:
    return "; ".join(texts[:6]) + (f"; +{len(texts) - 6} more" if len(texts) > 6 else "")


def warnings_for(rep: Mapping, file: str) -> list[str]:
    """The warnings for ``rep``. Lines with no code at all are left to the BOM's
    own warning about empty columns."""
    names = {"mpn": "part number", "package": "package", "value": "value"}
    out = []
    if rep[DIFFERS]:
        shown = _some([f"{','.join(e['refs'])} {e['lcsc']}: " + ", ".join(
            f"{names[k]} {e[k]['symbol']} on the symbol, {e[k]['catalog']} in the catalog"
            for k in e["differs"]) for e in rep[DIFFERS]])
        out.append(f"{file}: {len(rep[DIFFERS])} line(s) with the LCSC code of a different part "
                   f"({shown}); JLCPCB places by the code, so correct it before ordering")
    open_ = [e for e in rep[NOT_CHECKED] if e["lcsc"]]
    if open_:
        shown = _some([f"{','.join(e['refs'])} {e['lcsc']}: {e['why']}" for e in open_])
        out.append(f"{file}: {len(open_)} line(s) whose LCSC code was not confirmed to be the "
                   f"symbol's part ({shown}); see bom_reports['jlcpcb']['part_check']")
    return out


def add_to_package(pkg: FabPackage, cli: KiCadCli, sch: Path) -> None:
    """Put ``part_check`` into ``pkg``'s jlcpcb BOM report, and its warnings."""
    report = (pkg.bom_reports or {}).get("jlcpcb")
    if report is None:
        return
    if pkg.jlc_catalog is None:
        report["part_check"] = {
            "checked": False, "why": "no catalog answers: jlc_catalog=True was not passed, or "
                                     "its lookup was skipped with a warning"}
        return
    try:
        rows = fab_bom_vendor._wide_rows(cli, sch, [*fab_bom_vendor._BASE, "LCSC"])
    except (RuntimeError, *TOOL_FAILURES) as exc:
        report["part_check"] = {"checked": False, "why": str(exc)}
        pkg.warnings.append(f"{report['file']}: LCSC codes not compared with the symbols ({exc})")
        return
    report["part_check"] = check_lines(rows, pkg.jlc_catalog["parts"])
    pkg.warnings += warnings_for(report["part_check"], report["file"])
