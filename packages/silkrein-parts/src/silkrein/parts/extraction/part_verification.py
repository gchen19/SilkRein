"""Is this part what the datasheet and KiCad's library say it is? (#575)

:func:`judge_part` weighs a finished footprint and symbol against everything that
can be asked without a person, and answers ``confirmed``, ``unconfirmed`` or
``contradicted`` with the reasons:

* the symbol against the footprint: a pin with no pad is a connection the board
  cannot make, a pad with no pin is copper on no net;
* KiCad's footprint for this very part number, when there is one;
* otherwise KiCad's footprint for the package
  (:mod:`silkrein.parts.footprints.package_reference`);
* the lead count the datasheet reading gives, and the compliance verdict.

Only a reference that has to be right can contradict: KiCad's for the part number
or for an unmistakable package. LCSC's drawings are made by its users, so one that
differs is a reason to look, and so is a package KiCad has several shapes of. Two
correct land patterns for one package differ in toe length and exposed-pad size;
that is never a contradiction, but an exposed pad of another size is always named. Nor
is the same copper under other numbers, where both can be right: the tab of a DPAK is 2
or 4, and KiCad numbers some power MOSFETs by terminal
(:mod:`silkrein.parts.footprints.land_numbering`). That is a question.

A part is confirmed only by a reference that was found without its own copper. A row
spacing or a chip-scale body that nothing but the checked pads give confirms nothing.
The footprint's own pin-1 or cathode mark is compared with its pads as well, because
that is what the part is placed by.

The checks see copper and numbers. They cannot see that pin 3 is called VIN where
the datasheet says GND, so every verdict on a part built from a datasheet says
that the names remain to be compared.
"""
from __future__ import annotations

import functools
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from silkrein.core.unrun_check import mark
from silkrein.parts.extraction.consistency import check_extraction_consistency
from silkrein.parts.extraction.cut_leads import cut_leads, kicads_with_the_same_leads
from silkrein.parts.extraction.exposed_pad import (
    exposed_labels,
    exposed_pad_number,
    is_exposed_label,
    is_mount_label,
    land_number,
    sort_lands,
)
from silkrein.parts.extraction.families import is_diode, is_known, normalize_family, polar_kind
from silkrein.parts.extraction.generate_part_result import GeneratePartResult
from silkrein.parts.extraction.models import FootprintExtraction
from silkrein.parts.extraction.pad_set import prepare_pads
from silkrein.parts.extraction.tab_net import tab_on_another_net
from silkrein.parts.footprints.diff import (
    CRITICAL,
    SOFT,
    DimensionCheck,
    DrawnPackage,
    FootprintFidelityDiff,
    diff_footprint,
    exposed_lands,
    lies_across,
    measure_package,
)
from silkrein.parts.footprints.flat_tabs import (
    leads_on_the_tab,
    lies_flat,
    tab_hole_numbers,
    tab_side,
    with_plain_tab_hole,
)
from silkrein.parts.footprints.land_numbering import grouped_numbers, named_ends, tab_number
from silkrein.parts.footprints.mpn_match import EXACT
from silkrein.parts.footprints.package_reference import (
    FOUND,
    NONE,
    TABBED,
    PackageCandidate,
    PackageQuery,
    PackageReferenceResult,
    find_package_reference,
    is_another_gull_wing,
    parse_package_name,
    query_from_footprint,
)
from silkrein.parts.footprints.pad_land import has_copper, pads_box
from silkrein.parts.footprints.parse import Footprint, parse_kicad_mod
from silkrein.parts.footprints.pin1_mark import cathode_pin, marked_pad, misplaced_mark
from silkrein.parts.package_family import family_classes, plain, same_family
from silkrein.parts.symbols.symbol_pins import read_symbol_pins

CONFIRMED, UNCONFIRMED, CONTRADICTED = "confirmed", "unconfirmed", "contradicted"

_HAS_EP = re.compile(r"\bEP\b|\dEP\b|EXPOSED|POWERPAD", re.IGNORECASE)
# Land sizes this far apart are no longer two density levels of one package.
_DENSITY_RATIO = 0.6
# One vendor draws the body of a leaded part, the next one with the mould flash and the
# lead shoulders. A leadless body has neither.
_BODY_SLACK_MM = 0.9
_LEADLESS = re.compile(r"QFN|QFPN|DFN|SON|BGA|CSP|WLP|LGA|LCC|ML[FP]|LLP", re.IGNORECASE)
# An exposed pad of another size is another variant of the package sooner than that.
_EP_RATIO = 0.8
# Two density levels shift a land's centre a little; most of it still coincides.
_DENSITY_COVER = 0.85
# Soft differences between two correct land patterns for one package.
_DENSITY_ONLY = frozenset({"row_span", "courtyard_extent"})
_MAX_LISTED = 8
# Rows of the DIPs that are made, and how much wider than its rows a "body" may be
# printed: the 300 mil family's overall width is up to 8.26 mm.
_DIP_ROWS_MM = (7.62, 10.16, 15.24, 22.86, 25.4)
_DIP_WIDTH_SLACK_MM = 1.0
# JEDEC MS-001 and MS-011: the narrowest body is four fifths of its row spacing.
_DIP_MIN_WIDTH = 0.78
# How much shorter or longer than KiCad's a DIP may be: its length follows from the pin
# count there, and real bodies end up to 1.5 mm earlier or later. A pitch is another part.
_DIP_LENGTH_SLACK_MM = 2.5
# KiCad's D_SOD-123, EasyEDA's SMA_L4.3-W2.6: the kind of package comes first.
_DIODE_NAME = re.compile(r"(?:D_)?([A-Z]+(?:-?\d+[A-Z]*)*)")
# What the reading's own check says of a repair, or what another check here says better.
# Any other kind is a doubt about a land, which only KiCad's own footprint settles.
_NO_DOUBT = frozenset({
    "exposed_pad_in_pads", "joined_leads", "tab_number", "pad_repeated", "pad_size_turned",
    "pad_narrowed", "pad_without_pin", "odd_pitch"})


@dataclass
class _Verdict:
    against: list[str] = field(default_factory=list)    # contradictions
    doubts: list[str] = field(default_factory=list)     # what a person must check
    notes: list[str] = field(default_factory=list)
    agrees: bool = False                                 # with a real reference
    reference: dict | None = None
    settled: bool = False                                # KiCad has every land where it is
    known_family: bool = True                            # its body lies between its leads

    def to_dict(self) -> dict:
        status = (CONTRADICTED if self.against else
                  CONFIRMED if self.agrees and not self.doubts else UNCONFIRMED)
        return {"status": status,
                "reasons": [*self.against, *self.doubts, *self.notes],
                "reference": self.reference}


def _listed(items: list[str]) -> str:
    more = f" (+{len(items) - _MAX_LISTED} more)" if len(items) > _MAX_LISTED else ""
    return ", ".join(items[:_MAX_LISTED]) + more


# --- the symbol against the footprint ----------------------------------------------

def _check_symbol(v: _Verdict, fp: Footprint, sym_path: Path | None, *,
                  trusted: bool) -> dict[str, str] | None:
    """Every symbol pin needs a pad and every pad a pin. Returns the symbol's
    ``{number: name}``, None when there is no symbol to ask."""
    if sym_path is None or not Path(sym_path).is_file():
        v.doubts.append("there is no symbol, so the pad numbers were compared with nothing")
        return None
    try:
        pins = read_symbol_pins(sym_path)
    except (OSError, ValueError) as exc:
        v.doubts.append(f"the symbol could not be read ({exc}): check that it opens in KiCad")
        return None
    lands = {p.number for p in fp.pads
             if p.number and p.pad_type != "np_thru_hole" and has_copper(p)}
    orphans = [p for p in pins if p.number not in lands]
    if orphans:
        text = "symbol pins with no pad on the footprint: " + _listed(
            [f"{p.number} ({p.name})" for p in orphans])
        # KiCad's symbols list a chip's missing pins as no-connects.
        harmless = trusted or all(p.electrical_type == "no_connect" for p in orphans)
        (v.doubts if harmless else v.against).append(text)
    names = {p.number: p.name for p in pins}
    bare = sorted(n for n in lands - set(names) if not is_mount_label(n))
    if bare:
        v.doubts.append(f"pads with no symbol pin, which leaves them on no net: {_listed(bare)}")
    return names


# --- the footprint against a reference -----------------------------------------------

def _says_diode(name: str) -> bool:
    """Whether a package or file name is a diode's: SOD-123, D_SMA, SMA_L4.3-W2.6."""
    text = plain(name).strip()
    m = _DIODE_NAME.match(text)
    return is_diode(normalize_family(text)) or (m is not None and is_diode(m.group(1)))


def _first_end(names: dict[str, str | None], package: str, *, diode: bool | None) -> str | None:
    """The pad of a two-pad part that KiCad would number 1 and mark: a diode's cathode,
    the + end of a capacitor. None when nothing says which."""
    marked = marked_pad(package, names)
    if marked is None and polar_kind(package) != "capacitor":
        marked = cathode_pin(names, diode=diode)
    return marked


def _numbered(fp: Footprint, package: str = "", *, diode: bool = False) -> Footprint:
    """``fp`` with a diode's pads K and A numbered 1 and 2, as KiCad does. ``diode``:
    the ``package`` is one, so pads - and + are its cathode and its anode."""
    pads = {p.number for p in fp.pads if p.number and has_copper(p)}
    first = _first_end({n: n for n in pads}, package, diode=diode)
    if first is None:
        return fp
    return replace(fp, pads=[replace(p, number="1" if p.number == first else "2")
                             if p.number in pads else p for p in fp.pads])


@functools.lru_cache(maxsize=64)
def _parsed(path: Path, _stamp: int) -> Footprint:
    return _numbered(parse_kicad_mod(path))


def _reference_footprint(path: Path) -> Footprint:
    """A library footprint, read once: a turned part is compared four times."""
    return _parsed(path, path.stat().st_mtime_ns)


def _diff(fp: Footprint, reference: Path) -> FootprintFidelityDiff:
    return diff_footprint(fp, _reference_footprint(reference))


def _relabelled_pads(fp: Footprint, diff: FootprintFidelityDiff,
                     symbol: dict[str, str] | None) -> list[str]:
    """``["EP (33 there)"]``: exposed pads and tabs that sit where the reference has
    them under another number, when that is all that differs. The symbol has to use
    the number too; with no symbol to ask it stays a question."""
    critical = diff.mismatches(CRITICAL)
    if [c.dimension for c in critical] != ["pin_numbers"]:
        return []
    mine, theirs = set(critical[0].generated), set(critical[0].reference)
    extra, missing = mine - theirs, theirs - mine
    pairs = re.findall(r"land (\S+) is numbered (\S+?)(?=[;\s]|$)", critical[0].detail)
    if (len(pairs) != len(extra) or {a for a, _ in pairs} != missing
            or {b for _, b in pairs} != extra or not extra <= exposed_lands(fp)
            or (symbol is not None and not extra <= set(symbol))):
        return []
    return [f"{here} ({there} there)" for there, here in sorted(pairs)]


def _ratio(a: Sequence[float], b: Sequence[float]) -> float:
    return min(min(p, q) / max(p, q) for p, q in zip(a, b, strict=True))


def _dip_body_fits(fp: Footprint, diff: FootprintFidelityDiff, body: DimensionCheck) -> bool:
    """Whether a DIP's body is one KiCad's footprint is for. KiCad draws its length from
    the pin count, and every vendor's is a little shorter or longer. The side that has to
    fit is the one between the rows; read as the overall width it is a little wider."""
    row, span = measure_package(fp).row_mm, diff.check("row_span")
    if row is None or span is None or not span.generated:
        return False
    across = 0 if abs(span.generated[0] - row) < 0.05 else 1
    width, length = body.generated[across], body.generated[1 - across]
    return (_DIP_MIN_WIDTH * row <= width <= row + _DIP_WIDTH_SLACK_MM
            and abs(length - body.reference[1 - across]) <= _DIP_LENGTH_SLACK_MM
            and not lies_across(body.generated, body.reference, _BODY_SLACK_MM))


def _soft_differences(fp: Footprint, diff: FootprintFidelityDiff, *, drilled: bool,
                      name: str) -> tuple[list[str], list[str]]:
    """``(open, explained)``: the soft differences a person has to settle, and those
    worth a word although another density level explains them. Longer toes move the
    rows of a surface-mount part apart; holes have to sit where the leads are."""
    settle, mention = [], []
    # KiCad draws a DPAK with its leads and tab, a datasheet gives the body alone
    enough_sides = (None if _LEADLESS.search(name) else
                    any if TABBED.search(name.upper()) else all)
    dip = drilled and "Package_DIP:" in name
    for c in diff.mismatches(SOFT):
        if c.dimension in _DENSITY_ONLY and not (drilled and c.dimension == "row_span"):
            continue
        if c.dimension == "land_overlap" and c.generated >= _DENSITY_COVER:
            continue
        if c.dimension == "pad_size" and _ratio(c.generated, c.reference) >= _DENSITY_RATIO:
            continue
        if (c.dimension == "body_extent" and enough_sides
                and not lies_across(c.generated, c.reference, _BODY_SLACK_MM)
                and enough_sides(abs(a - b) <= _BODY_SLACK_MM and min(a, b) >= 0.75 * max(a, b)
                                 for a, b in zip(c.generated, c.reference, strict=True))):
            mention.append(f"body_extent: {c.detail}")
            continue
        if c.dimension == "body_extent" and dip and _dip_body_fits(fp, diff, c):
            mention.append(f"body_extent: {c.detail}")
            continue
        if c.dimension == "thermal_ep_size":
            (w, h), (rw, rh) = c.generated, c.reference
            text = f"the exposed pad is {w:g} x {h:g} mm here and {rw:g} x {rh:g} mm there"
            small = _ratio(c.generated, c.reference) < _EP_RATIO
            (settle if small else mention).append(text)
            continue
        settle.append(f"{c.dimension}: {c.detail}")
    return settle, mention


def _other_numbers(fp: Footprint, reference: Path,
                   symbol: dict[str, str] | None) -> str | None:
    """What to say of a reference with the same copper under other numbers, where both
    can be right. None when that is not all."""
    ref = _reference_footprint(reference)
    if tab := tab_number(fp, ref):
        return (f"has the tab as number {tab[1]}, and it is number {tab[0]} here: check the "
                f"number the datasheet gives it")
    if ends := named_ends(fp, ref):
        return (f"numbers its pads 1 and 2, and they are {' and '.join(ends)} here: check in "
                f"the datasheet and in the symbol which end is which")
    if grouped := grouped_numbers(fp, ref, symbol):
        return f"{grouped}. Compare every pin number with the datasheet's drawing"
    gone = cut_leads(fp, ref, diff_footprint(fp, ref), symbol)
    same = kicads_with_the_same_leads(fp, _diff, _reference_footprint, like=reference.stem)
    if gone:
        return (f"has {'leads' if len(gone) > 1 else 'a lead'} {_listed(gone)}, and there is no "
                f"land here: a cut lead, or one that was missed. Count the leads in the package "
                f"drawing" + (f"; KiCad's {same[0].lib_id} has the lands of this part"
                              if same else ""))
    if same:
        return (f"differs, and KiCad's {same[0].lib_id}, with a lead left out, has the very lands "
                f"of this part: count the leads in the package drawing")
    return None


def _renamed(fp: Footprint, candidates: Sequence[PackageCandidate],
             symbol: dict[str, str] | None) -> tuple[PackageCandidate, str] | None:
    """The first candidate with the same copper under other numbers, and what to say of
    it. None when one has the very numbers of ``fp`` in other places: then two of them
    were exchanged. That is not so for a diode in a D2PAK, with leads 1 and 2 and a tab
    the datasheet calls 3: the transistor's footprint has leads 1 and 3 there."""
    mine = {p.number for p in fp.pads if p.number and has_copper(p)}
    if any({p.number for p in _reference_footprint(c.path).pads if p.number} == mine
           for c in candidates) and not any(
               tab_number(fp, _reference_footprint(c.path)) for c in candidates):
        return None
    return next(((c, said) for c in candidates
                 if (said := _other_numbers(fp, c.path, symbol))), None)


def _weigh(v: _Verdict, fp: Footprint, diff: FootprintFidelityDiff, name: str, *,
           can_contradict: bool, symbol: dict[str, str] | None,
           other: str | None = None) -> None:
    """Take one comparison into the verdict. ``other`` says that only the numbers
    differ, and how."""
    critical = diff.mismatches(CRITICAL)
    relabelled = _relabelled_pads(fp, diff, symbol)
    if critical and not relabelled and other:
        v.agrees = True
        v.doubts.append(f"{name} {other}")
        return
    drilled = any(p.pad_type == "thru_hole" and p.number for p in fp.pads
                  ) and not any(p.pad_type == "smd" and p.number for p in fp.pads)
    if critical and not relabelled:
        said = "; ".join(f"{c.dimension}: {c.detail}" for c in critical[:3])
        # Every land is right and the outline is not: a TO-220 measured from its leads, a
        # module without its antenna. An SOIC has its body between its leads.
        outline = (drilled or not v.known_family) and [
            c.dimension for c in critical] == ["body_offset"]
        (v.against if can_contradict and not outline else v.doubts).append(
            f"differs from {name}: {said}")
        return
    v.agrees = True
    if relabelled:
        v.doubts.append(f"the exposed pad or tab is number {_listed(relabelled)} in {name}: "
                        f"check the number the datasheet gives it")
    settle, mention = _soft_differences(fp, diff, drilled=drilled, name=name)
    v.settled = can_contradict and not relabelled and not settle
    v.doubts += [f"compare with the datasheet, {name} has it otherwise: {d}" for d in settle]
    v.notes += [f"another variant or density level than {name}: {d}" for d in mention]


def _reference(level: str, source: str, name: str, fidelity: str, **more: object) -> dict:
    return {"level": level, "source": source, "name": name, "fidelity": fidelity, **more}


def _other_package(query: PackageQuery | None, reference: Path) -> bool:
    """Is the reference another kind of package than the one asked for?"""
    theirs = query_from_footprint(parse_kicad_mod(reference), reference.stem)
    return (query is not None and theirs is not None
            and same_family(query.family, theirs.family, query.pins) is False)


def _check_part_reference(v: _Verdict, result: GeneratePartResult, fp: Footprint,
                          query: PackageQuery | None, symbol: dict[str, str] | None) -> bool:
    """The reference fetched for this very part number (``result.fidelity``).
    True when it is KiCad's, which settles the footprint."""
    fidelity = result.fidelity or {}
    if fidelity.get("status") == "error":
        v.doubts.append(f"the comparison with the reference failed: {fidelity.get('detail')}")
    if fidelity.get("status") != "diffed":
        return False
    path = Path(fidelity["reference_path"])
    source = fidelity["reference_source"]
    kicad = source == "kicad_builtin"
    diff = _diff(fp, path)
    v.reference = _reference("part", source, path.stem, diff.fidelity, path=str(path))
    # KiCad files the LM7805 as a TO-220, and it is sold as a TO-263 too. Only a
    # number read through to its package code decides which one it is.
    if (kicad and diff.fidelity == "mismatch" and fidelity.get("reference_match") == EXACT
            and _other_package(query, path)):
        v.doubts.append(f"KiCad has {result.part_number} in another package "
                        f"({path.stem}): check that the part you order comes in {query.family}")
        return False
    whose = "KiCad's" if kicad else "LCSC's user-drawn" if source == "lcsc" else f"{source}'s"
    _weigh(v, fp, diff, f"{whose} {path.stem} for this part number", can_contradict=kicad,
           symbol=symbol, other=_other_numbers(fp, path, symbol) if diff.mismatches(CRITICAL)
           else None)
    return kicad


def _drawn(fp: Footprint) -> DrawnPackage:
    """The package without a connector's mounting lands: those are no leads."""
    return measure_package(replace(fp, pads=[p for p in fp.pads if not is_mount_label(p.number)]))


def _leads(e: FootprintExtraction, drawn: DrawnPackage) -> int:
    """How many leads to look the package up by. ``pin_count`` may include the
    exposed pad or a lead that is cut off; a name like SOIC-8 says it outright."""
    spec = parse_package_name(plain(e.package_family))
    if spec is not None and spec.pins:
        return spec.pins
    if TABBED.match(plain(e.package_family).strip()):
        return drawn.lands
    return drawn.pins if e.pin_count == drawn.lands else e.pin_count


def query_from_extraction(e: FootprintExtraction, fp: Footprint) -> PackageQuery:
    """The package as the datasheet reading describes it. The footprint stands in
    only for a pitch, a body or an exposed pad the reading lacks."""
    drawn = _drawn(fp)
    leads = _leads(e, drawn)
    dip = "dip" in family_classes(e.package_family)
    pitch = e.pitch_mm or (e.ball_grid.pitch_mm if e.ball_grid else None) or drawn.pitch_mm
    body = tuple(d for d in (e.body_mm.width, e.body_mm.length) if d) if e.body_mm else ()
    ep = e.exposed_pad if exposed_pad_number(e) else None
    # one so small that it could be a lead: land 9 of a DFN-8
    small = drawn.lands == leads + 1 and any(p.number == str(leads + 1) for p in fp.pads)
    return PackageQuery(
        family=e.package_family, pins=leads, pitch_mm=pitch,
        # the body drawn on a DIP comes from its rows, which are to be checked
        body_mm=body or (None if dip else drawn.body_mm), row_mm=drawn.row_mm if dip else None,
        has_ep=(ep is not None or drawn.ep_size_mm is not None or small
                or bool(_HAS_EP.search(e.package_family))),
        ep_size_mm=(ep.size_mm[0], ep.size_mm[1]) if ep else drawn.ep_size_mm,
        row_stated=not dip, lands=drawn.lands)


def _query_by_name(fp: Footprint, stem: str) -> PackageQuery | None:
    """The package a downloaded footprint is, by its file's name or, when that is only
    a part number, by the name inside. A file named after some other package, one this
    module does not know, is not looked up as what the name inside says."""
    query = query_from_footprint(fp, stem)
    said = parse_package_name(stem)
    if query is not None or (said is not None and (said.body_mm or said.pitch_mm)):
        return query
    return query_from_footprint(fp)


def _settle_dip_row(query: PackageQuery) -> tuple[PackageQuery, str | None]:
    """A DIP's row spacing against its body. ``row_mm`` was measured on the pads that
    are to be checked, so by itself it finds KiCad's DIP with the same error. Returns
    the query, corrected when the body cannot fit, and what remains to be asked."""
    if query.row_stated or query.row_mm is None:
        return query, None
    row, sides = query.row_mm, query.body_mm or ()
    if not sides:
        return query, (f"the rows are {row:g} mm apart, which only the pads say: compare the "
                       f"row spacing with the datasheet")
    # the length follows from the pins; the other side lies between the rows
    along = query.pins / 2 * 2.54
    width = sides[0] if len(sides) == 1 else sum(sides) - min(
        sides, key=lambda side: abs(side - along))
    usual = next((r for r in _DIP_ROWS_MM if r >= width + 0.25), row)
    if width > row + _DIP_WIDTH_SLACK_MM:
        return replace(query, row_mm=usual), (
            f"a body {width:g} mm wide does not fit between rows {row:g} mm apart: compare "
            f"both with the datasheet")
    # a wider lead span in the name: the row spacing is in doubt, and slack in the body too
    if (width < row or query.lead_span_mm) and abs(usual - row) > 0.5:
        return query, (f"the rows are {row:g} mm apart, and a body {width:g} mm wide usually "
                       f"has them at {usual:g} mm: compare the row spacing with the datasheet")
    span = query.lead_span_mm
    wider = next((r for r in _DIP_ROWS_MM if span and abs(span - r) <= 0.1 and r > row + 0.5), None)
    if wider:
        return query, (f"the rows are {row:g} mm apart and the name gives a lead span of {span:g} "
                       f"mm, over spread leads or between rows {wider:g} mm apart: compare the "
                       f"row spacing with the datasheet")
    return query, None


def _by_letters(fp: Footprint) -> bool:
    """Are the pads of a ball grid named A1, B2 and not counted 1, 2, 3?"""
    names = [p.number for p in fp.pads if p.number and has_copper(p)]
    return sum(bool(re.fullmatch(r"[A-Z]{1,2}\d+", n)) for n in names) > len(names) / 2


def _best_of(fp: Footprint, candidates: Sequence[PackageCandidate],
             ) -> tuple[PackageCandidate, FootprintFidelityDiff] | None:
    """The candidate the footprint fits best, by the exposed pad's size among equals;
    the first one on a tie."""
    order = {"exact": 0, "close": 1, "mismatch": 2}

    def rank(tried: tuple[PackageCandidate, FootprintFidelityDiff]) -> tuple:
        diff = tried[1]
        ep = diff.check("thermal_ep_size")
        apart = max(abs(a - b) for a, b in zip(ep.generated, ep.reference, strict=True)
                    ) if ep else 0.0
        return (order[diff.fidelity], len(diff.mismatches(CRITICAL)), apart,
                len(diff.mismatches()))
    return min(((c, _diff(fp, c.path)) for c in candidates), key=rank, default=None)


def _with_plain_tab(v: _Verdict, fp: Footprint, query: PackageQuery) -> Footprint:
    """A part that lies on the board as KiCad draws it, its tab's hole without a number.
    What the number said, a land of its own or the net of a lead, is asked."""
    if not lies_flat(query.family):
        return fp
    if numbers := tab_hole_numbers(fp):
        v.doubts.append(
            f"the tab's mounting hole is land {', '.join(numbers)} here and a plain hole in "
            f"KiCad's footprint: check in the datasheet what the tab is connected to")
    if leads := leads_on_the_tab(fp):
        v.doubts.append(
            f"the tab's mounting hole is joined to lead {', '.join(leads)} here and a plain "
            f"hole in KiCad's footprint: check in the datasheet that the tab is on that lead")
    return with_plain_tab_hole(fp)


def _check_package(v: _Verdict, fp: Footprint, query: PackageQuery | None,
                   symbol: dict[str, str] | None) -> None:
    if query is None:
        v.doubts.append(f"the name {fp.name!r} does not say which package this is, so no "
                        f"reference was looked up: compare the lands with the datasheet")
        return
    fp = _with_plain_tab(v, fp, query)
    query, row_doubt = _settle_dip_row(query)
    v.doubts += [row_doubt] if row_doubt else []
    res: PackageReferenceResult = find_package_reference(query)
    if res.status == NONE and (cut := kicads_with_the_same_leads(
            fp, _diff, _reference_footprint, query)):
        # an SOIC-7: the name counts the leads, and KiCad has one with the same left out
        res = PackageReferenceResult(FOUND, "matched by the leads it has", cut[0], tuple(cut[1:]))
    if res.status != FOUND:
        near = _best_of(fp, res.candidates)
        hint = (f"; the footprint agrees with {near[0].lib_id}"
                if near and near[1].fidelity != "mismatch" else "")
        v.doubts.append(f"no reference for the package ({res.status}: {res.detail}){hint}: "
                        f"compare pad positions, sizes and numbers with the datasheet")
        return
    lettered = _by_letters(fp)
    alike = [c for c in res.candidates if _by_letters(_reference_footprint(c.path)) == lettered]
    if not alike:
        v.doubts.append(
            f"KiCad's {res.reference.lib_id} names its pads "
            f"{'1, 2, 3' if lettered else 'A1, A2, B1'} and this footprint does not, so the two "
            f"cannot be compared: compare the pad names with the datasheet")
        return
    candidate, diff = _best_of(fp, alike)
    if lies_flat(query.family) and tab_side(fp) == -tab_side(
            _reference_footprint(candidate.path)) != 0:
        # Leads in one row fit either way round; the tab says which way is right.
        v.against.append(f"the tab is on the other side of the leads than in KiCad's "
                         f"{candidate.lib_id}: the pins are numbered from the wrong end")
    renamed = None
    if diff.fidelity == "mismatch" and not _relabelled_pads(fp, diff, symbol):
        renamed = _renamed(fp, alike, symbol)
        variant = None if renamed else _best_of(fp, res.looser)
        if variant and variant[1].fidelity != "mismatch":
            v.doubts.append(f"the lands are those of {variant[0].lib_id}, which fits what is "
                            f"known less well than {candidate.lib_id}: check which of the two "
                            f"the datasheet shows")
            return
        # say what is wrong against the package's plain footprint
        candidate = renamed[0] if renamed else alike[0]
        diff = _diff(fp, candidate.path)
    v.reference = _reference("package", "kicad_builtin", candidate.lib_id, diff.fidelity,
                             path=str(candidate.path), detail=res.detail)
    if diff.fidelity != "mismatch" and is_another_gull_wing(query, candidate.path):
        # The lands of the narrow SOIC under the name TSSOP: one datasheet, two drawings.
        v.doubts.append(f"the lands are those of KiCad's {candidate.lib_id}, and the package is "
                        f"said to be {query.family}: check that both were read from the drawing "
                        f"of the same package")
    _weigh(v, fp, diff, f"KiCad's {candidate.lib_id}", can_contradict=True, symbol=symbol,
           other=renamed[1] if renamed else None)


# --- the rest ---------------------------------------------------------------------

def _small_exposed_pad(fp: Footprint, e: FootprintExtraction) -> int:
    """1 when the reading names an exposed pad that by its size alone would be a lead."""
    number = exposed_pad_number(e)
    if number is None or number in exposed_lands(fp):
        return 0
    lead = any(str(land_number(p.number)) == number for p in sort_lands(e).leads)
    return int(not lead and any(p.number == number for p in fp.pads))


def _check_lead_count(v: _Verdict, fp: Footprint, e: FootprintExtraction) -> None:
    """The leads that were read against those that are there. The drain leads of a power
    package are one land with the slug, so its count is also taken as the builder has it."""
    drawn = _drawn(fp)
    least, most = drawn.pins - _small_exposed_pad(fp, e), drawn.lands
    if TABBED.match(plain(e.package_family).strip()):
        # its tab may be left out of the count or in it, and its cut lead may be in it
        least -= 1
        most = max([most, drawn.pieces, *(int(p.number) for p in fp.pads if p.number.isdigit())])
    if not any(least <= n <= most for n in (e.pin_count, prepare_pads(e).extraction.pin_count)):
        v.doubts.append(f"the datasheet reading has {e.pin_count} pins and the footprint "
                        f"{least} leads: count them in the package drawing")


def _check_placeholders(v: _Verdict, e: FootprintExtraction,
                        symbol: dict[str, str] | None) -> None:
    """Pins the symbol builder made for lands that the pin table does not mention."""
    labels = exposed_labels(e)
    # A resistor's datasheet only numbers its ends; between named pins it is one not read.
    named = any(p.name and p.name.strip() != p.number.strip() for p in e.pins)
    listed = {labels.get(n.upper(), n) for p in e.pins for n in (p.number.strip(),)
              if (p.name or "").strip() or not named}
    made = [n for n, name in (symbol or {}).items() if name == n and n not in listed]
    if made:
        v.doubts.append(f"the pin table that was read has no name for pads {_listed(made)}, "
                        f"which got placeholder pins: name them from the datasheet")


# The same packages without these letters have no exposed pad: HTSSOP, ESOP, HLQFP.
_HEAT_NAME = re.compile(
    r"(?:\d+[-\s]*(?:PIN|LEAD|LD|L)?S?[-\s]*)?"
    r"(?:(?:H|HT|HV|E|ET)(?:SSOP|SOP|SO|SOIC|MSOP)|(?:H|HT|HL|E)QFP|PSOP(?=-?8))")


def _check_lost_exposed_pad(v: _Verdict, e: FootprintExtraction) -> None:
    """An exposed pad that the package name or the pin table speaks of and no land shows.
    KiCad's plain package agrees with what is left, so it settles nothing."""
    family = plain(e.package_family).strip()
    if exposed_pad_number(e) is not None or not e.pads or TABBED.match(family):
        return
    drawn = {p.number.strip() for p in e.pads}
    pins = [p for p in e.pins if p.function == "exposed_pad" or (
        is_exposed_label(p.number) and p.number.strip() != "0") or (
        is_exposed_label(p.name) and p.number.strip() not in drawn)]
    said = (f"the pin table lists an exposed pad ({pins[0].number} {pins[0].name or ''}".rstrip()
            + ")" if pins else f"{e.package_family} names a package with an exposed pad"
            if _HEAT_NAME.match(family) else "")
    if said:
        v.doubts.append(f"{said}, and no land was read for it: look for it in the land pattern, "
                        f"or for a drawing that has it on top of the package")


def _check_reading(v: _Verdict, e: FootprintExtraction) -> None:
    """What the reading leaves open about its lands: a lead that may be missing, off its
    row or numbered the other way round. KiCad's own footprint with every land in the same
    place answers it. A user's drawing may have been copied from the same page."""
    if v.settled or v.against:
        return
    v.doubts += [i.detail for i in check_extraction_consistency(e)
                 if i.severity == "warning" and i.kind not in _NO_DOUBT]


def _check_mark(v: _Verdict, fp: Footprint, symbol: dict[str, str] | None,
                package: str, *, diode: bool | None) -> None:
    """The footprint's own pin-1 or cathode mark against its pads."""
    ep = exposed_lands(fp)
    lands: dict[str, list] = {}
    for p in fp.pads:
        if p.number not in ep and not is_mount_label(p.number) and has_copper(p):
            lands.setdefault(p.number, []).append(p)
    boxes = {n: pads_box(pads) for n, pads in lands.items()}
    first = _first_end({n: (symbol or {}).get(n) for n in boxes}, package, diode=diode)
    wanted = first or next((n for n in ("1", "A1", "K", "C") if n in boxes), "")
    if wrong := misplaced_mark(fp, boxes, wanted):
        v.doubts.append(f"{wrong}: the part would be placed the wrong way round. Compare the "
                        f"silkscreen with the datasheet")


def _check_tab(fp: Footprint, e: FootprintExtraction | None, symbol: dict[str, str] | None,
               package: str) -> str | None:
    """The tab and its middle lead on two nets, in a package where they are one."""
    if TABBED.match(re.sub(r"^PG-", "", plain(package).strip())) is None:
        return None
    return tab_on_another_net(fp, e, symbol)


def _check_compliance(v: _Verdict, compliance: dict | None) -> None:
    block = compliance or {}
    errors = [c for c in block.get("checks", ()) if c.get("severity") == "error"]
    if errors:
        v.doubts.append("the footprint fails its own checks: " + _listed(
            [f"{c['check']} ({c['detail']})" for c in errors]))
    drc = block.get("drc") or {}
    if drc.get("checked") is False and drc.get("reason"):
        v.notes.append(f"KiCad's DRC did not run on the footprint: {drc['reason']}")


def _names_note(result: GeneratePartResult, e: FootprintExtraction | None) -> str:
    if e is None:
        return f"pin names are {result.source}'s: compare them with the datasheet"
    page = f" (land pattern from page {e.source_page})" if e.source_page else ""
    return ("pin names come from reading the datasheet and nothing here checks them: "
            f"compare them with its pin table{page}")


def judge_part(result: GeneratePartResult, extraction: FootprintExtraction | None, *,
               package_lookup: bool = True, trusted_source: bool = False) -> dict:
    """The ``verification`` block of ``result``; its ``fidelity`` and
    ``compliance`` are read, nothing is changed. ``package_lookup=False`` leaves
    KiCad's library out. ``trusted_source`` says the files are KiCad's own."""
    v = _Verdict()
    if result.kicad_mod_path is None or not Path(result.kicad_mod_path).is_file():
        v.doubts.append("there is no footprint to check")
        return v.to_dict()
    fp = parse_kicad_mod(result.kicad_mod_path)
    symbol = _check_symbol(v, fp, result.kicad_sym_path, trusted=trusted_source)
    if extraction is not None:
        _check_lead_count(v, fp, extraction)
        _check_placeholders(v, extraction, symbol)
        _check_lost_exposed_pad(v, extraction)
    if trusted_source:
        v.agrees = True
        v.reference = _reference("part", result.source, fp.name, "same file")
        v.notes.append("symbol and footprint are KiCad's own for this part number")
    else:
        stem = Path(result.kicad_mod_path).stem
        # a file name that is no diode's says nothing: it may be a part number
        diode = (is_diode(normalize_family(extraction.package_family)) if extraction is not None
                 else _says_diode(stem) or _says_diode(fp.name) or None)
        package = (extraction.package_family if extraction is not None
                   else stem if polar_kind(stem) else fp.name)
        v.known_family = is_known(normalize_family(package))
        _check_mark(v, fp, symbol, package, diode=diode)
        if conflict := _check_tab(fp, extraction, symbol, package):
            v.doubts.append(conflict)
        fp = _numbered(fp, package, diode=bool(diode))
        query = (query_from_extraction(extraction, fp) if extraction is not None
                 else _query_by_name(fp, stem))
        settled = _check_part_reference(v, result, fp, query, symbol)
        if not settled and package_lookup:
            _check_package(v, fp, query, symbol)
        elif not settled and not v.agrees:
            v.doubts.append("no reference was consulted: compare pad positions, sizes and "
                            "numbers with the datasheet")
        if extraction is not None:
            _check_reading(v, extraction)
    if not trusted_source:
        v.notes.append(_names_note(result, extraction))
    if v.agrees and not v.against and v.reference and not trusted_source:
        v.notes.insert(0, f"the lands agree with {v.reference['name']} "
                          f"({v.reference['source']}, by {v.reference['level']})")
    _check_compliance(v, result.compliance)
    return v.to_dict()


def verify(result: GeneratePartResult, extraction: FootprintExtraction | None, *,
           package_lookup: bool, trusted_source: bool) -> None:
    """:func:`judge_part` written into ``result``; ``contradicted`` fails it.
    Never raises: a check that broke is reported as one."""
    try:
        block = judge_part(result, extraction, package_lookup=package_lookup,
                           trusted_source=trusted_source)
    except Exception as exc:  # noqa: BLE001 — the part must survive a broken check
        block = {"status": UNCONFIRMED, "reference": None,
                 "reasons": [(f"the verification did not finish ({type(exc).__name__}: {exc}): "
                             f"compare the part with the datasheet")]}
        result.warnings += mark(block, exc, expected=(OSError, ValueError),
                                what="part verification")
    result.verification = block
    if block["status"] == CONTRADICTED:
        result.ok = False
        why = f"the part contradicts its reference: {block['reasons'][0]}"
        result.error = f"{result.error}; {why}" if result.error else why


__all__ = ["CONFIRMED", "CONTRADICTED", "UNCONFIRMED", "judge_part",
           "query_from_extraction", "verify"]
