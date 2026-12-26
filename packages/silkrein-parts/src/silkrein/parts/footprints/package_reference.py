"""KiCad's own footprint for a package, found by what the package is (#575).

A generated land pattern can only be checked against another one, and a part
number finds one for a small share of parts: KiCad's symbols leave the footprint
of most chips open. Their packages, though, are nearly all in KiCad's library
under names that say what they are: ``QFN-32-1EP_5x5mm_P0.5mm_EP3.1x3.1mm``.
:func:`find_package_reference` looks one up by family, pins, pitch, body and
exposed pad.

It never settles for a likely one. The answer carries a ``status``:

* ``found``        — ``reference`` is the package; ``others`` are KiCad's further
  footprints that satisfy the same query and are as good a match for it. A looser
  fit is in ``looser``: it must not confirm a part, for a wrong one would find a
  friend there. A name without a body size is judged by the body it draws.
* ``ambiguous``    — several fit and their lands differ, or only a variant with
  another exposed pad fits: the query does not say which is meant.
* ``insufficient`` — not enough is known to look (no pitch and no body).
* ``none``         — KiCad ships nothing like it.
* ``unavailable``  — no KiCad footprint library on this machine.

Packages with a number for a name (SOT-23, TO-252, SOD-123, 0603) are listed in
:data:`_NAMED`: ``SOT-23-5`` says five pins and ``TO-252-3`` a tab convention, and
no grammar reads both. Their entries differ in pin numbering or lead form, both
right, so any of them may confirm a part.
"""
from __future__ import annotations

import dataclasses
import functools
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from silkrein.core.kicad_install import fixed_stock_symbol_roots, stock_symbol_roots
from silkrein.parts.footprints.diff import (
    CRITICAL,
    DrawnPackage,
    diff_footprint,
    measure_package,
)
from silkrein.parts.footprints.flat_tabs import lies_flat, spelled_out, tab_hole_numbers
from silkrein.parts.footprints.parse import Footprint, parse_kicad_mod
from silkrein.parts.package_family import (
    family_classes,
    one_spelling,
    plain,
    same_family,
    states_count,
)

FOUND, AMBIGUOUS, INSUFFICIENT, NONE, UNAVAILABLE = (
    "found", "ambiguous", "insufficient", "none", "unavailable")

_LIBRARIES = ("Package_SO", "Package_QFP", "Package_DFN_QFN", "Package_SON", "Package_DIP",
              "Package_BGA", "Package_CSP", "Package_LGA", "Package_LCC",
              "Package_TO_SOT_SMD", "Package_SO_J-Lead")

_PITCH_TOL_MM = 0.02
_BODY_TOL_MM = 0.35         # nominal against maximum material
_CHIP_BODY_TOL_MM = 0.12    # a chip-scale package is as large as its die
# A DFN below the first size is another package 0.3 mm further on.
_SMALL_BODY_MM, _SMALL_BODY_TOL_MM = 1.5, 0.2
_ROW_TOL_MM = 0.5
# EasyEDA rounds the lead span to 0.1 mm.
_LEAD_SPAN_TOL_MM = 0.06
_MAX_CANDIDATES = 8
# Scores this close are one answer; see _score.
_TIE = 1.5


# --- package names --------------------------------------------------------------

@dataclass(frozen=True)
class PackageSpec:
    """What a package name says. ``None`` is "does not say"."""
    family: str
    pins: int | None = None
    body_mm: tuple[float, float] | None = None
    pitch_mm: float | None = None
    row_mm: float | None = None
    has_ep: bool | None = None
    ep_size_mm: tuple[float, float] | None = None


_N = r"(\d+(?:\.\d+)?)"
# QFN-32-1EP, SOIC-20W, TSOP-I-48 behind an optional vendor prefix
_KICAD_NAME = re.compile(
    r"(?:^|_)([A-Z]+(?:-I{1,2}(?=-))?)-(\d+)(W?)(?:-(\d*)(EP|MP))?(?=_|-|$)", re.IGNORECASE)
# SOT-23-5, TO-252-3: the first number belongs to the name
_CODE_NAME = re.compile(r"(?:^|_)((?:T?SOT|TO|SC|SOD|DO)-?\d{1,3}(?!\d)[A-Z]*)(?:-(\d+))?(?=_|-|$)",
                        re.IGNORECASE)
_KICAD_BODY = re.compile(rf"_{_N}x{_N}(?:mm)?(?=_|$)")
_KICAD_PITCH = re.compile(rf"_P{_N}(?:x{_N})?mm")
_KICAD_EP = re.compile(rf"_EP{_N}x{_N}")
_KICAD_ROW = re.compile(rf"_W{_N}mm")
# EasyEDA / LCSC: SOIC-8_L5.0-W4.0-P1.27-LS6.0-BL-EP3.4
_LCSC_BODY = re.compile(rf"[_-]L{_N}-W{_N}")
_LCSC_PITCH = re.compile(rf"[_-]P{_N}(?=-|_|$)")
_LCSC_EP = re.compile(rf"-EP{_N}(?=-|_|$)")
_LCSC_BARE_EP = re.compile(r"-EP(?=-|_|$)")
_LCSC_SPAN = re.compile(rf"-LS{_N}(?=-|_|$)")


def _pair(m: re.Match | None) -> tuple[float, float] | None:
    return (float(m.group(1)), float(m.group(2))) if m else None


def _single(m: re.Match | None) -> float | None:
    return float(m.group(1)) if m else None


def parse_package_name(name: str) -> PackageSpec | None:
    """A KiCad or EasyEDA footprint name (or a plain ``SOIC-8``) as a spec;
    ``None`` when it is not ``FAMILY-PINS…``."""
    if "_" not in name:
        name = one_spelling(name)
    m = _CODE_NAME.search(name) or _KICAD_NAME.search(name)
    if m is None:
        return None
    coded = m.re is _CODE_NAME
    ep = _pair(_KICAD_EP.search(name))
    square = _single(_LCSC_EP.search(name))
    if ep is None and square is not None:
        ep = (square, square)
    # EasyEDA adds "-EP" with or without a size, and now and then forgets it.
    easyeda = _LCSC_BODY.search(name) or _LCSC_PITCH.search(name)
    detailed = "_" in name[m.start(1):] and not easyeda
    family = m.group(1).upper()
    pins = int(m.group(2)) if m.group(2) else None
    if coded and pins and not states_count(family, pins):
        pins = None
    # for a DIP the lead span is mostly the distance between its rows; see _dip_rows
    span = _LCSC_SPAN if "dip" in family_classes(family) else _KICAD_ROW
    stated = ep or (not coded and m.group(5)) or _LCSC_BARE_EP.search(name)
    return PackageSpec(
        family=family, pins=pins,
        body_mm=_pair(_KICAD_BODY.search(name)) or _pair(_LCSC_BODY.search(name)),
        pitch_mm=_single(_KICAD_PITCH.search(name)) or _single(_LCSC_PITCH.search(name)),
        row_mm=_single(_KICAD_ROW.search(name)) or _single(span.search(name)),
        # a full name lists an exposed pad when there is one, "QFN-32" may not
        has_ep=True if stated else (False if detailed else None),
        ep_size_mm=ep)


# IPC-7351, as CERN and Ultra Librarian write it, in 1/100 mm: QFN65P500X500X100-21N-S325
# is family, pitch, two sizes, height, lands, and the exposed pad when there is one.
_IPC_NAME = re.compile(
    r"P?(SOIC|SOP|QFP|QFN|SON|DFN|SOT)(\d+)P(\d+)X(\d+)(?:X(\d+))?-(\d+)[A-Z]?"
    r"(?:-(?:S(\d+)|R(\d+)X(\d+)))?(?:_\w+)?", re.IGNORECASE)
#: What IPC calls just "SOT", by pitch and lead span in 1/100 mm, and its lead counts.
_IPC_SOT = ((95, 230, 290, "SOT-23", (3, 5, 6)), (65, 260, 290, "SOT-23", (8,)),
            (65, 200, 230, "SC-70", (3, 5, 6)))
#: And its "SOP" at 0.65 mm and less, by lead span and greatest height: a wide TSSOP
#: is 1.2 mm high and an SSOP over the same span 2.0 mm.
_IPC_SOP = ((470, 510, 130, "MSOP"), (610, 670, 130, "TSSOP"), (760, 830, 130, "TSSOP"),
            (760, 830, 250, "SSOP"))


def parse_ipc_name(name: str) -> PackageSpec | None:
    """An IPC-7351 footprint name as a spec; ``None`` when it is not one, or is one
    of the many outlines IPC calls "SOT" that this does not tell apart."""
    m = _IPC_NAME.fullmatch(name)
    if m is None:
        return None
    family, pitch, first = m[1].upper(), int(m[2]), int(m[3])
    lands = int(m[6])
    if family == "SOT":
        code = next((c for p, low, high, c, counts in _IPC_SOT
                     if p == pitch and low <= first <= high and lands in counts), None)
        return PackageSpec(code, lands) if code and not (m[7] or m[8]) else None
    ep = (m[7], m[7]) if m[7] else (m[8], m[9]) if m[8] else None
    leadless = family in ("QFN", "SON", "DFN") and m[5]
    if family == "SON":
        family = "DFN"
    elif family == "SOP" and pitch <= 65:
        family = next((n for low, high, top, n in _IPC_SOP
                       if low <= first <= high and int(m[4]) <= top), family)
    return PackageSpec(
        family=family, pins=lands - 1 if ep else lands, pitch_mm=pitch / 100,
        # of a part with leads the name gives the span over them, not the body
        body_mm=(first / 100, int(m[4]) / 100) if leadless else None,
        has_ep=True if ep else None,
        ep_size_mm=(int(ep[0]) / 100, int(ep[1]) / 100) if ep else None)


# --- packages whose number is a name ----------------------------------------------

_SMD, _THT, _DIODE = "Package_TO_SOT_SMD", "Package_TO_SOT_THT", "Diode_SMD"
_SO, _SON = "Package_SO", "Package_SON"


def _tabs(code: str, *names: str) -> tuple[str, ...]:
    return tuple(f"{_SMD}:{code}-{n}" for n in names)


#: (name, {leads: KiCad footprints}). The first pattern that matches decides.
#: Leads include a tab with a number of its own. Entries this KiCad version does
#: not ship are passed over.
_NAMED: tuple[tuple[str, dict[int, tuple[str, ...]]], ...] = (
    ((r"T?SOT-?23|TSOT|TO-?236|SC-?59|SOT-?346|SOT-?2[56](?!\d)|SC-?74|SOT-?457|SOT-?753"
     r"|TSOP-?[56](?!\d)"), {
         3: (f"{_SMD}:SOT-23", f"{_SMD}:SC-59", f"{_SMD}:SOT-23-3", f"{_SMD}:TSOT-23"),
         5: (f"{_SMD}:SOT-23-5", f"{_SMD}:TSOT-23-5", f"{_SMD}:SC-74A-5_1.55x2.9mm_P0.95mm"),
         6: (f"{_SMD}:SOT-23-6", f"{_SMD}:TSOT-23-6", f"{_SMD}:SC-74-6_1.55x2.9mm_P0.95mm",
             f"{_SMD}:SOT-457T"),
         8: (f"{_SMD}:SOT-23-8", f"{_SMD}:TSOT-23-8")}),
    (r"SC-?70|SOT-?3[2456]3|SC-?88", {
        3: (f"{_SMD}:SOT-323_SC-70",), 4: (f"{_SMD}:SOT-343_SC-70-4",),
        5: (f"{_SMD}:SOT-353_SC-70-5",), 6: (f"{_SMD}:SOT-363_SC-70-6",),
        8: (f"{_SMD}:SC-70-8",)}),
    (r"SOT-?143R", {4: (f"{_SMD}:SOT-143R",)}),        # the mirror image of the SOT-143
    *((rf"SOT-?{code}", {pins: (f"{_SMD}:SOT-{code}",)}) for code, pins in (
        ("416", 3), ("523", 3), ("553", 5), ("563", 6), ("665", 5), ("666", 6),
        ("723", 3), ("883", 3), ("886", 6), ("963", 6), ("143", 4), ("543", 4))),
    (r"SOT-?583", {8: (f"{_SMD}:SOT-583-8",)}),
    (r"(?:X\d?-?|[UW])?DFN-?1006(?!\d)|XDFN-?3(?!\d)", {
        3: ("Package_DFN_QFN:Diodes_DFN1006-3", f"{_SMD}:SOT-883")}),
    (r"SOT-?223|TO-?261|SC-?73", {
        3: _tabs("SOT-223", "3_TabPin2"),
        4: (f"{_SMD}:SOT-223",), 5: _tabs("SOT-223", "5"),
        6: _tabs("SOT-223", "6", "6_TabPin3"), 8: _tabs("SOT-223", "8")}),
    (r"SOT-?89|TO-?243|SC-?62", {3: _tabs("SOT-89", "3"), 5: _tabs("SOT-89", "5")}),
    (r"TO-?252|D-?PAK", {
        2: _tabs("TO-252", "2_TabPin1"),
        3: _tabs("TO-252", "2", "3_TabPin2"),
        4: _tabs("TO-252", "3_TabPin4", "4"),
        5: _tabs("TO-252", "5_TabPin3"), 6: _tabs("TO-252", "5_TabPin6")}),
    (r"TO-?263|D2-?PAK|DDPAK", {
        2: _tabs("TO-263", "2_TabPin1"),
        3: _tabs("TO-263", "2", "3_TabPin2"),
        4: _tabs("TO-263", "3_TabPin4", "4"),
        5: _tabs("TO-263", "5_TabPin3"), 6: _tabs("TO-263", "5_TabPin6", "6"),
        7: _tabs("TO-263", "7_TabPin4"), 8: _tabs("TO-263", "7_TabPin8"),
        9: _tabs("TO-263", "9_TabPin5"), 10: _tabs("TO-263", "9_TabPin10")}),
    (r"TO-?268|D3-?PAK", {2: _tabs("TO-268", "2"), 3: _tabs("TO-268", "2")}),
    (r"TO-?220", {n: (f"{_THT}:TO-220-{n}_Vertical", f"{_THT}:TO-220F-{n}_Vertical",
                      f"{_THT}:TO-220-{n}_Horizontal_TabDown",
                      f"{_THT}:TO-220-{n}_Horizontal_TabUp") for n in (2, 3, 4, 5, 8)}),
    *((pattern, {n: tuple(f"{_THT}:TO-{code}-{n}_{form}" for form in forms)
                 for n in (2, 3, 4, 5)})
      for code in ("126", "218", "247", "251", "262", "264", "3P")
      for pattern, forms in (
          (rf"TO-?{code}.*HORIZONTAL", ("Horizontal_TabDown", "Horizontal_TabUp")),
          (rf"TO-?{code}", ("Vertical",)))),
    # thin bodies, nearly alike on both sides of the pins: a TO-92 with pins 1 and 3
    # exchanged would match them
    (r"TO-?92[- ]?S(?![A-Z])", {3: (f"{_THT}:TO-92S",)}),
    (r"TO-?92[- ]?FLAT", {3: (f"{_THT}:TO-92Flat",)}),
    (r"TO-?(?:92|226)", {
        2: (f"{_THT}:TO-92-2", f"{_THT}:TO-92-2_Wide"),
        3: tuple(f"{_THT}:TO-92{t}" for t in ("_Inline", "_Inline_Wide", "", "_Wide",
                                              "_HandSolder", "L", "L_Inline", "L_Inline_Wide",
                                              "L_Wide"))}),
    *((rf"(?:{pattern})(?![A-Z0-9])", {2: (f"{_DIODE}:D_{name}",)}) for pattern, name in (
        (r"SOD-?123F", "SOD-123F"), (r"SOD-?123", "SOD-123"), (r"SOD-?128", "SOD-128"),
        (r"SOD-?323F", "SOD-323F"), (r"SOD-?323|SC-?76", "SOD-323"),
        (r"SOD-?523|SC-?79", "SOD-523"), (r"SOD-?882", "SOD-882"), (r"SOD-?923", "SOD-923"),
        (r"SMAF|SMF", "SMF"), (r"SMA|DO-?214AC", "SMA"), (r"SMB|DO-?214AA", "SMB"),
        (r"SMC|DO-?214AB", "SMC"), (r"MICRO-?MELF", "MicroMELF"),
        (r"MINI-?MELF|SOD-?80C?|LL-?34", "MiniMELF"), (r"MELF", "MELF"))),
)
#: Power packages whose drain leads are one land with the slug, under names that say
#: eight leads. Keyed by the lands that are there: 5 with one drain, 6 with two.
_JOINED: tuple[tuple[str, dict[int, tuple[str, ...]]], ...] = (
    (r"POWER-?PAK[-_ ]*SO-?8L(?![A-Z])", {5: (f"{_SO}:PowerPAK_SO-8L_Single",)}),
    (r"POWER-?PAK[-_ ]*SO-?8(?![A-Z])", {5: (f"{_SO}:PowerPAK_SO-8_Single",),
                                        6: (f"{_SO}:PowerPAK_SO-8_Dual",)}),
    (r"POWER-?PAK[-_ ]*1212-?8(?![A-Z])", {5: (f"{_SO}:Vishay_PowerPAK_1212-8_Single",),
                                          6: (f"{_SO}:Vishay_PowerPAK_1212-8_Dual",)}),
    (r"TDSON-?8|SUPER-?SO-?8", {5: (f"{_SMD}:TDSON-8-1",
                                    f"{_SON}:Infineon_PG-TDSON-8_6.15x5.15mm")}),
    (r"LFPAK-?56(?![A-Z])|SOT-?669(?!\d)", {5: (f"{_SMD}:LFPAK56",)}),
    (r"LFPAK-?33(?![A-Z])|SOT-?1210(?!\d)", {5: (f"{_SMD}:LFPAK33",)}),
    (r"LFPAK-?88(?![A-Z])|SOT-?1235(?!\d)", {5: (f"{_SMD}:LFPAK88",)}),
    (r"SO-?8[- ]?FL(?![A-Z])", {5: (f"{_SO}:ONSemi_SO-8FL_488AA",)}),
    (r"POWER-?DI-?3333", {5: (f"{_SON}:Diodes_PowerDI3333-8",),
                          6: (f"{_SON}:Diodes_PowerDI3333-8_UXC_3.3x3.3mm_P0.65mm",)}),
)
# Inch code -> (metric code, length, width). A bare "0603" can be either system.
_CHIPS = {"01005": ("0402", 0.4, 0.2), "0201": ("0603", 0.6, 0.3), "0402": ("1005", 1.0, 0.5),
          "0603": ("1608", 1.6, 0.8), "0805": ("2012", 2.0, 1.25), "1206": ("3216", 3.2, 1.6),
          "1210": ("3225", 3.2, 2.5), "1812": ("4532", 4.5, 3.2), "2010": ("5025", 5.0, 2.5),
          "2512": ("6332", 6.3, 3.2)}
# KiCad's D_SOD-123 and LED_0603 say what is in the package first
_PART_PREFIX = re.compile(r"^(?:D|LED|Q|U)_")
_CHIP_NAME = re.compile(r"(?:(?:CHIP|SMD|LED|[RCL])[ _-]?)?(01005|0[2468]0[1-5]|1206|1210|1812"
                        r"|2010|2512)(?!\d)")


# --- the query and its answer ----------------------------------------------------

@dataclass(frozen=True)
class PackageQuery:
    """What is known about a package; leave out what is not.

    ``pins`` counts the leads, without an exposed pad. ``body_mm`` may be one or
    two edges, in any order. ``row_mm`` is a DIP's row spacing; its footprints are not
    chosen by the body. ``row_stated`` False: it was only measured on the pads.
    ``lead_span_mm`` is the wider span its name gives in that case. ``has_ep`` None
    means "not said". ``lands`` are the numbers the footprint has, tab and slug included:
    a PowerPAK SO-8 has eight leads on five lands."""
    family: str
    pins: int
    pitch_mm: float | None = None
    body_mm: tuple[float, ...] | None = None
    row_mm: float | None = None
    has_ep: bool | None = None
    ep_size_mm: tuple[float, float] | None = None
    row_stated: bool = True
    lands: int | None = None
    lead_span_mm: float | None = None


@dataclass(frozen=True)
class PackageCandidate:
    lib_id: str
    path: Path
    score: float

    def to_dict(self) -> dict:
        return {"lib_id": self.lib_id, "score": round(self.score, 2)}


@dataclass(frozen=True)
class PackageReferenceResult:
    status: str
    detail: str = ""
    reference: PackageCandidate | None = None
    others: tuple[PackageCandidate, ...] = field(default=())
    looser: tuple[PackageCandidate, ...] = field(default=())

    @property
    def candidates(self) -> tuple[PackageCandidate, ...]:
        return (self.reference, *self.others) if self.reference else self.others

    def to_dict(self) -> dict:
        return {"status": self.status, "detail": self.detail,
                "reference": self.reference.to_dict() if self.reference else None,
                "others": [c.lib_id for c in self.others]}


def footprint_roots() -> list[Path]:
    """KiCad's footprint directories: ``$KICAD_FOOTPRINT_DIR``, then the
    ``footprints`` beside each installed ``symbols``."""
    env = os.environ.get("KICAD_FOOTPRINT_DIR")
    found = [Path(env).expanduser()] if env else []
    found += [r.parent / "footprints" for r in stock_symbol_roots(fixed_stock_symbol_roots())
              if r.name == "symbols"]
    return [r for r in dict.fromkeys(found) if r.is_dir()]


@functools.lru_cache(maxsize=8)
def _index(root: Path, stamp: tuple) -> tuple[tuple[str, str, PackageSpec, int], ...]:
    """``(library, name, spec, start of the family)`` of every package named
    ``FAMILY-PINS…``. ``stamp`` only makes a changed library a new key."""
    out = []
    for lib in _LIBRARIES:
        for name in sorted(p.stem for p in (root / f"{lib}.pretty").glob("*.kicad_mod")):
            spec = parse_package_name(name)
            if spec is not None and not any(
                    p.search(name)
                    for p in (_CODE_NAME, _NOT_THE_PACKAGE, _POWERPAK, _REVERSED)):
                out.append((lib, name, spec, _KICAD_NAME.search(name).start(1)))
    return tuple(out)


@functools.lru_cache(maxsize=256)
def _drawn(path: Path, _stamp: int) -> DrawnPackage:
    return measure_package(parse_kicad_mod(path))


def _completed(spec: PackageSpec, path: Path) -> PackageSpec:
    """``spec`` with the body, pitch and exposed pad its file draws where the name
    is silent. A name that states no size must not vouch for one."""
    if spec.body_mm is not None or "dip" in family_classes(spec.family):
        return spec
    drawn = _drawn(path, path.stat().st_mtime_ns)
    return dataclasses.replace(
        spec, body_mm=drawn.body_mm, pitch_mm=spec.pitch_mm or drawn.pitch_mm,
        has_ep=drawn.ep_size_mm is not None, ep_size_mm=drawn.ep_size_mm)


def _stamp(root: Path) -> tuple:
    dirs = (root / f"{lib}.pretty" for lib in _LIBRARIES)
    return tuple(d.stat().st_mtime_ns if d.is_dir() else None for d in dirs)


# Variants of a package drawn for a purpose of their own.
_SPECIAL = ("ThermalVias", "Mask", "LongPads", "SmallPads", "Clearance",
            "HandSolder", "ToePads", "PullBack", "Layout", "SMDIP")
# Not the package itself: SOIC-8-N7 and SOIC-16W-12 have leads left out, and the
# outline of a socket or a side-brazed ceramic body is another one. Formed leads and
# a tab lying on the board make another land of a TO-220. A footprint that lost pin
# 7, or whose body is off by a pitch, would match them.
_NOT_THE_PACKAGE = re.compile(r"(?:SO|SOIC|SOP|SOJ|DIP)-\d+W?(?:-N?\d+(?=_|$)|_\d+P(?=-|$))"
                              r"|Socket|SideBrazed"
                              r"|Stagger|-1EP_Horizontal|-RM10"
                              # leads 1 and 2 close together, 3 far away: not KiCad's TO-247
                              r"|TO-?247[A-Z]*(?: ?PLUS)?-HV", re.IGNORECASE)
# Its "SO-8" is the outline and not the land pattern; see _JOINED.
_POWERPAK = re.compile("PowerPAK", re.IGNORECASE)
# These have a tab the datasheet may or may not count as a lead.
TABBED = re.compile(r"(?:PG-|\d+(?:[- ]*(?:PIN|LEAD|LD|L)S?)?[- ]+|[A-Z]{1,4} ?\()?"
                    r"(?:SOT-?(?:223|89)|TO-?(?:252|263|268|261|243)|[D23]*-?PAK|SC-?(?:62|73))")
# Numbered the other way round: a mirrored pin map would match one.
_REVERSED = re.compile(r"Clockwise|ReversePin|Reverse", re.IGNORECASE)


def _body_gap(query: tuple[float, ...], body: tuple[float, float]) -> float:
    if len(query) == 1:
        return min(abs(query[0] - b) for b in body)
    return max(abs(a - b) for a, b in zip(sorted(query), sorted(body), strict=True))


def _family_rank(query: PackageQuery, spec: PackageSpec) -> int | None:
    """0 for the same name, 1 for another vendor's, 2 for a thin/shrink cousin of
    the very same body, None when it is another kind of package."""
    asked = re.match(r"[A-Z]+", re.sub(r"^\d+[- ]*(?:PIN|LEAD)?[- ]*", "", plain(query.family)))
    if asked and asked.group(0) == spec.family:
        return 0
    if same_family(query.family, spec.family, query.pins):
        return 1
    gull = {"so", "msop", "tssop", "ssop"}
    same_size = bool(query.body_mm and spec.body_mm and query.pitch_mm)
    mine, theirs = family_classes(query.family), family_classes(spec.family)
    return 2 if same_size and mine & gull and theirs & gull else None


def is_another_gull_wing(query: PackageQuery, path: Path) -> bool:
    """Whether a footprint that was found for the body and the pitch is of another kind
    of gull-wing package than the one asked for: an SOIC for a part said to be a TSSOP."""
    spec = parse_package_name(path.stem)
    return spec is not None and _family_rank(_kicads_name(query), _completed(spec, path)) == 2


def _score(query: PackageQuery, path: Path, spec: PackageSpec, start: int,
           ) -> tuple[float, PackageSpec] | None:
    """How far a footprint is from the query, 0 best, and what it is; None when it
    is another package."""
    name = path.stem
    spec = _completed(spec, path)
    family = _family_rank(query, spec)
    if family is None:
        return None
    score = 2.0 * family + (3 if start else 0) + 2 * sum(t in name for t in _SPECIAL)
    pitch = spec.pitch_mm or (2.54 if "dip" in family_classes(spec.family) else None)
    if query.pitch_mm:
        gap = abs((pitch or query.pitch_mm) - query.pitch_mm)
        if gap > _PITCH_TOL_MM:
            return None
        score += 20 * gap if pitch else 5
    if query.body_mm and spec.body_mm:
        gap = _body_gap(query.body_mm, spec.body_mm)
        tol = (_CHIP_BODY_TOL_MM if "csp" in family_classes(spec.family) else
               _SMALL_BODY_TOL_MM if max(spec.body_mm) < _SMALL_BODY_MM else _BODY_TOL_MM)
        if gap > tol:
            return None
        score += 10 * gap
    elif query.body_mm and spec.row_mm is None:
        score += 5
    if query.row_mm and spec.row_mm:
        if abs(query.row_mm - spec.row_mm) > _ROW_TOL_MM:
            return None
        score += abs(query.row_mm - spec.row_mm)
    if query.ep_size_mm and spec.ep_size_mm:
        score += 2 * _body_gap(query.ep_size_mm, spec.ep_size_mm)
    return score, spec


def _different_lands(a: PackageCandidate, b: PackageCandidate) -> bool:
    ignore = {"solder_mask", "body_offset"}
    return any(c.dimension not in ignore
               for c in diff_footprint(a.path, b.path).mismatches(CRITICAL))


def _chip_footprints(code: str, query: PackageQuery) -> list[str] | PackageReferenceResult:
    """KiCad's footprints of a chip size code, or why there are none."""
    metric, length, width = _CHIPS.get(code, (None, 0.0, 0.0))
    if metric is None or query.pins != 2:
        return PackageReferenceResult(NONE, f"no chip package {code} with {query.pins} pins")
    if query.body_mm and _body_gap(query.body_mm, (length, width)) > _BODY_TOL_MM:
        return PackageReferenceResult(
            AMBIGUOUS, f"{code} is an inch code of {length}x{width} mm and the body given "
                       f"is not that size (a metric code?)")
    return [f"{lib}:{letter}_{code}_{metric}Metric" for lib, letter in (
        ("Resistor_SMD", "R"), ("Capacitor_SMD", "C"), ("Inductor_SMD", "L"),
        ("LED_SMD", "LED"))]


def _tab_counted(table: dict[int, tuple[str, ...]], pins: int) -> list[str]:
    """The footprints of ``pins`` - 1 leads and a tab that has a lead's number: some
    names count the tab, so an SOT-223-4 may have leads 1 to 3 and tab 2. A diode's DPAK
    has leads 1 and 2 and the cathode on lead 1 and the tab, which its datasheet may call 3.
    KiCad's SOT-223-6_TabPin3 counts the tab itself."""
    return [i for n in (pins - 1, pins + 1) for i in table.get(n, ())
            if re.search(rf"-{pins - 1}_TabPin\d+$|SOT-89-3$|SOT-223-{pins + 1}_TabPin\d+$", i)]


def _installed(ids: Sequence[str], roots: Sequence[Path]) -> list[PackageCandidate]:
    return [PackageCandidate(i, path, 0.0) for i in ids for root in roots
            if (path := root / f"{i.replace(':', '.pretty/')}.kicad_mod").is_file()]


def _joined(query: PackageQuery, roots: Sequence[Path]) -> PackageReferenceResult | None:
    """The answer for a package in :data:`_JOINED`. None when its lands are others than
    KiCad draws, eight leads and a slug for instance."""
    name = plain(query.family).strip().removeprefix("PG-")
    table = next((t for pattern, t in _JOINED if re.match(pattern, name)), {})
    found = _installed(table.get(query.lands or 0, ()), roots)
    return PackageReferenceResult(FOUND, f"{query.family} is a package name", found[0],
                                  tuple(found[1:])) if found else None


def _named(query: PackageQuery, roots: Sequence[Path]) -> PackageReferenceResult | None:
    """The answer for a package in :data:`_NAMED` or a chip size, else None."""
    name = plain(query.family).strip()
    leads = {query.pins, query.pins + 1} if (
        query.has_ep or TABBED.match(name)) else {query.pins}
    chip = _CHIP_NAME.match(name)
    if chip:
        ids = _chip_footprints(chip.group(1), query)
        if isinstance(ids, PackageReferenceResult):
            return ids
    else:
        table = next((t for pattern, t in _NAMED if re.match(pattern, name)), None)
        if table is None:
            return None
        # A tab with a number of its own is one of the lands, so none has more of them.
        most = max(leads)
        if TABBED.match(name) and query.lands:
            leads, most = leads | {query.lands}, max(query.lands, query.pins)
        ids = [i for n in sorted(leads) if n <= most for i in table.get(n, ())]
        if TABBED.match(name):
            ids += _tab_counted(table, query.pins)
        # a name that says how the leads are formed means no other form
        ids = [i for i in ids if not any(
            word in name and other in i.upper()
            for word, other in (("VERTICAL", "HORIZONTAL"), ("HORIZONTAL", "VERTICAL"),
                                ("TABUP", "TABDOWN"), ("TABDOWN", "TABUP")))]
        if not ids:
            return PackageReferenceResult(
                NONE, f"KiCad has no {query.family} with {query.pins} pins "
                      f"(it has {', '.join(map(str, sorted(table)))})")
    found = _installed(ids, roots)
    if not found:
        return PackageReferenceResult(NONE, f"{ids[0]} is not installed")
    if query.pins > 3 and re.match(r"TO-?220", name):
        return PackageReferenceResult(
            AMBIGUOUS, f"the leads of a {query.family} are formed in several ways",
            others=tuple(found))
    return PackageReferenceResult(FOUND, f"{query.family} is a package name", found[0],
                                  tuple(found[1:]))


def _by_grammar(query: PackageQuery, roots: Sequence[Path]) -> PackageReferenceResult:
    dip = "dip" in family_classes(query.family)
    if not query.pitch_mm and not query.body_mm and not dip:
        return PackageReferenceResult(
            INSUFFICIENT, f"{query.family} with {query.pins} pins and neither pitch nor body "
                          f"size known")
    fits: list[tuple[PackageCandidate, PackageSpec]] = []
    for root in roots:
        for lib, name, spec, start in _index(root, _stamp(root)):
            if spec.pins != query.pins:
                continue
            path = root / f"{lib}.pretty" / f"{name}.kicad_mod"
            fit = _score(query, path, spec, start)
            if fit is not None:
                fits.append((PackageCandidate(f"{lib}:{name}", path, fit[0]), fit[1]))
    fits.sort(key=lambda f: (f[0].score, len(f[0].lib_id), f[0].lib_id))
    if not fits:
        return PackageReferenceResult(
            NONE, f"KiCad has no {query.family} with {query.pins} pins of this pitch and body")
    right = [c for c, spec in fits if query.has_ep is None or bool(spec.has_ep) == query.has_ep]
    # Nearly every QFN has an exposed pad. One without, under a cousin's name, does
    # not outweigh the usual one: the datasheet reading may have lost the pad.
    if not right or (query.has_ep is False and right[0].score > fits[0][0].score + 1):
        has = "an exposed pad" if query.has_ep is False else "no exposed pad"
        return PackageReferenceResult(
            AMBIGUOUS, f"KiCad's footprint of this package has {has} "
                       f"({fits[0][0].lib_id}); this part is said to be otherwise",
            others=tuple(c for c, _ in fits[:3]))
    best, *rest = right[:_MAX_CANDIDATES]
    # Without a body size every width of the package fits equally well.
    tied = [c for c in rest if (not query.body_mm and not dip) or c.score <= best.score + _TIE]
    other = next((c for c in tied if _different_lands(best, c)), None)
    if other is not None:
        return PackageReferenceResult(
            AMBIGUOUS, f"{best.lib_id} and {other.lib_id} both fit and their lands differ",
            others=(best, *rest))
    return PackageReferenceResult(FOUND, "matched by family, pins, pitch and body", best,
                                  tuple(tied), tuple(c for c in rest if c not in tied))


#: NXP's outline codes of common packages: the family and the lead count.
_OUTLINES = {code: (family, pins) for family, codes in {
    "SOIC": {96: 8, 108: 14, 109: 16, 162: 16, 163: 20, 137: 24, 136: 28},
    "SSOP": {337: 14, 338: 16, 339: 20, 340: 24, 341: 28},
    "TSSOP": {505: 8, 402: 14, 403: 16, 360: 20, 355: 24, 361: 28},
    "LQFP": {358: 32, 313: 48, 314: 64, 315: 80, 407: 100, 486: 144},
    "HVQFN": {629: 16, 616: 24, 617: 32, 618: 40, 619: 48, 804: 64},
    "DHVQFN": {762: 14, 763: 16, 764: 20}}.items() for code, pins in codes.items()}
_OUTLINE_CODE = re.compile(r"SOT-?(\d{2,4})(?:-\d)?")
#: TI's DRL package has one name for three lead counts.
_SOT_5X3 = {5: "SOT-553", 6: "SOT-563", 8: "SOT-583"}


def _kicads_name(query: PackageQuery) -> PackageQuery:
    """``query`` with its family as KiCad calls it: a maker's own spelling or outline
    code put aside. The pitch and the body still have to agree."""
    name = one_spelling(query.family)
    if re.match(r"SOT-?5X3", name) and query.pins in _SOT_5X3:
        name = _SOT_5X3[query.pins]
    code = _OUTLINE_CODE.fullmatch(name)
    family, pins = _OUTLINES.get(int(code.group(1)), ("", 0)) if code else ("", 0)
    return dataclasses.replace(query, family=family if pins == query.pins else name)


def find_package_reference(query: PackageQuery, *, roots: Sequence[Path] | None = None,
                           ) -> PackageReferenceResult:
    """KiCad's footprint for the package ``query`` describes; see the module
    docstring for the statuses. ``roots`` replaces the installed libraries."""
    roots = footprint_roots() if roots is None else [r for r in roots if r.is_dir()]
    if not roots:
        return PackageReferenceResult(UNAVAILABLE, "no KiCad footprint library found")
    query = _kicads_name(query)
    return _joined(query, roots) or _named(query, roots) or _by_grammar(query, roots)


def _dip_rows(name: str, spec: PackageSpec, drawn: DrawnPackage,
              ) -> tuple[float | None, bool, float | None]:
    """``(row spacing, stated, lead span)`` of a DIP. EasyEDA's ``LS`` is its row spacing
    or, as often as someone measured the part, the width over its spread leads. Leads
    spread outwards, so rows drawn closer than ``LS`` can be right and wider ones not."""
    said, row = spec.row_mm, drawn.row_mm
    if said is None or row is None:
        return said or row, said is not None, None
    if _KICAD_ROW.search(name) or said <= row + _LEAD_SPAN_TOL_MM:
        return said, True, None
    return row, False, said


def query_from_footprint(fp: Footprint, name: str | None = None) -> PackageQuery | None:
    """The query for a footprint nobody described: what its name says, completed
    by what is drawn. None when the name does not tell the kind of package.

    The name leads. A footprint called SOIC-8 with seven pads is looked up as an
    SOIC-8, which shows the missing one, and one called ``-EP`` without the pad as
    a package with one."""
    name = name or fp.name
    drawn = measure_package(fp)
    ipc = parse_ipc_name(name)
    spec = ipc or parse_package_name(name)
    text = ipc.family if ipc else spelled_out(_PART_PREFIX.sub("", plain(name).strip()))
    if _NOT_THE_PACKAGE.search(name) or _REVERSED.search(name):
        return None
    coded = _CHIP_NAME.match(text) or any(re.match(p, text) for p, _ in _NAMED)
    if coded:
        lands = drawn.lands - (len(tab_hole_numbers(fp)) if lies_flat(text) else 0)
        return PackageQuery(text, spec.pins if spec and spec.pins else lands)
    joined = text.removeprefix("PG-")
    if any(drawn.lands in t and re.match(p, joined) for p, t in _JOINED):
        return PackageQuery(joined, spec.pins if spec and spec.pins else drawn.lands,
                            lands=drawn.lands)
    if spec is None or not family_classes(spec.family) or _POWERPAK.search(name):
        return None
    dip = "dip" in family_classes(spec.family)
    row, stated, span = _dip_rows(name, spec, drawn) if dip else (spec.row_mm, True, None)
    return PackageQuery(
        family=spec.family, pins=spec.pins or drawn.pins,
        pitch_mm=spec.pitch_mm or drawn.pitch_mm,
        body_mm=spec.body_mm or drawn.body_mm,
        row_mm=row,
        has_ep=drawn.ep_size_mm is not None if spec.has_ep is None else spec.has_ep,
        ep_size_mm=spec.ep_size_mm or drawn.ep_size_mm,
        row_stated=stated, lands=drawn.lands, lead_span_mm=span)


__all__ = [
    "AMBIGUOUS", "FOUND", "INSUFFICIENT", "NONE", "TABBED", "UNAVAILABLE",
    "PackageCandidate", "PackageQuery", "PackageReferenceResult", "PackageSpec",
    "find_package_reference", "footprint_roots", "is_another_gull_wing",
    "parse_ipc_name", "parse_package_name", "query_from_footprint",
]
