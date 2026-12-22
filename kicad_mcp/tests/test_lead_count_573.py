"""#573: which lands are leads, and whether one was lost.

``pads[]`` may hold the exposed pad, a tab, mounting lands, or one land for four drain
leads, and ``pin_count`` may or may not count them. Every usual way to read a correct
part has to build the same copper; a reading that lost a lead must not hide behind one
of them.
"""
from __future__ import annotations

import re

import pytest
from silkroute.parts.extraction import build_footprint_from_extraction
from silkroute.parts.extraction.consistency import check_extraction_consistency
from silkroute.parts.extraction.exposed_pad import (
    exposed_pad_number,
    is_exposed_label,
    is_mount_label,
    sort_lands,
)
from silkroute.parts.extraction.joined_leads import joined_leads
from silkroute.parts.extraction.models import ExposedPad, FootprintExtraction, Pad, Pin
from silkroute.parts.footprints.parse import parse_kicad_mod

from . import _live_parts as live
from ._stock_extraction import STOCK, stock_extraction, stock_files
from .test_explicit_land_573 import _dual, _pad, _part

need_stock = pytest.mark.skipif(not (STOCK / "Package_SO.pretty").is_dir(),
                                reason="KiCad's stock footprints are not installed")


def _build(e: FootprintExtraction, tmp_path):
    return build_footprint_from_extraction(e, tmp_path / "x.pretty" / "x.kicad_mod",
                                           run_kicad_drc=False)


def _lands(res) -> list[tuple]:
    """Numbered copper of a built part; an exposed pad's paste windows are none."""
    return sorted((p.number, *(round(v, 2) + 0.0 for v in p.position_mm))
                  for p in parse_kicad_mod(res.path).pads
                  if p.number and any(x.endswith(".Cu") for x in p.layers))


def _numbers(res) -> list[str]:
    return sorted({n for n, *_ in _lands(res)}, key=lambda n: (len(n), n))


def _pins(*names: str, first: int = 1) -> list[Pin]:
    return [Pin(number=str(i), name=n, function="passive") for i, n in enumerate(names, first)]


def _ep(w, h, x=0.0, y=0.0, number=None, hint=None) -> ExposedPad:
    return ExposedPad(size_mm=[w, h], position_mm=[x, y], number=number, net_hint=hint)


# --- labels -------------------------------------------------------------------


@pytest.mark.parametrize("label, mount, exposed", [
    ("MP", True, False), ("mp1", True, False), ("SH", True, False), ("S1", True, False),
    ("MH2", True, False), ("SHIELD", True, False), ("", True, False), (None, True, False),
    ("S", False, False), ("M1", False, False), ("A1", False, False), ("1", False, False),
    ("NC", False, False), ("TAB", False, True), ("EP", False, True), ("EP2", False, True),
    ("Thermal Pad", False, True), ("0", False, True), ("D", False, False),
    ("mb", False, True), ("Mounting Base", False, True), ("E-PAD", False, True),
    ("GND PAD", False, True), ("9 (EP)", False, True), ("EP (9)", False, True),
    ("Exposed Paddle", False, True), ("GND", False, False), ("PADJ", False, False)])
def test_what_a_pad_label_means(label, mount, exposed):
    assert (is_mount_label(label), is_exposed_label(label)) == (mount, exposed)


# --- a lost lead ---------------------------------------------------------------


def _so8_ep(lost, count, number, in_pads) -> FootprintExtraction:
    pads = [p for p in _dual(8, 1.27, 2.7, 1.5, 0.6) if p.number != lost]
    if in_pads:
        pads.append(_pad(number or 9, 0, 0, 2.4, 3.1))
    return _part("SOIC-8", pads, count, body=(3.9, 4.9), pitch=1.27,
                 exposed_pad=None if in_pads else _ep(2.4, 3.1, number=number))


@pytest.mark.parametrize("in_pads", [False, True])
@pytest.mark.parametrize("number", [None, "9", "EP"])
@pytest.mark.parametrize("count", [8, 9])
def test_an_exposed_pad_does_not_stand_in_for_a_lost_lead(tmp_path, count, number, in_pads):
    whole = _build(_so8_ep(None, count, number, in_pads), tmp_path)
    assert whole.ok, whole.error
    assert _numbers(whole) == [str(i) for i in range(1, 10)]
    for lost in map(str, range(1, 9)):
        res = _build(_so8_ep(lost, count, number, in_pads), tmp_path)
        assert not res.ok, f"built without pad {lost}: {res.warnings}"


# Labels of the thermal pad, and whether it is an entry of pads[]. "lost" is the number
# of the very lead that is missing.
THERMAL = [(None, False), ("top", False), ("lost", False), ("GND", False), ("lost", True),
           ("EP", True), ("GND", True), ("PGND", True), ("E-PAD", True), ("top (EP)", True)]


def _reading(e, lost, label, in_pads, pins, family) -> FootprintExtraction:
    """``e`` without the land of lead ``lost``; the pin table still has it."""
    e = e.model_copy(deep=True)
    numbers = [p.number for p in e.pads]
    top = max(int(n) for n in numbers) + 1
    label = {"lost": lost}.get(label, label and label.replace("top", str(top)))
    if pins:
        e.pins = [Pin(number=n, name=f"SIG{n}", function="digital_io") for n in numbers]
    e.pads = [p for p in e.pads if p.number != lost]
    if in_pads:
        e.pads.append(Pad(number=label, position_mm=e.exposed_pad.position_mm,
                          size_mm=e.exposed_pad.size_mm, shape="rect"))
        e.exposed_pad = None
    else:
        e.exposed_pad.number = label
    e.package_family = family or e.package_family
    return e


def _names_lead(issues, lost: str) -> bool:
    """An error, or a warning about a missing lead that has its number."""
    return any(i.severity == "error" or (
        i.kind in ("lost_lead", "pin_without_pad", "family_count")
        and re.search(rf"(?<!\d){lost}(?!\d|\.\d)", i.detail)) for i in issues)


@need_stock
@pytest.mark.parametrize("label, in_pads", THERMAL)
def test_no_label_hides_a_lost_lead_on_any_package(label, in_pads):
    """Every lead of stock packages with an exposed pad, one at a time, under their own
    name and one no rule knows. The complete part is never refused and never warned of."""
    seen, silent = 0, []
    for lib, n in (("SO", 12), ("SON", 10), ("DFN_QFN", 22), ("QFP", 4), ("CSP", 5)):
        for f in stock_files(f"Package_{lib}", n, seed=574, pattern="*-1EP_*"):
            e = stock_extraction(f)
            if e is None or not e.exposed_pad or e.pin_count > 64 or re.search(
                    r"-\d+-\d+-1EP", f.stem):         # MSOP-12-16: four leads are cut
                continue
            seen += 1
            for family in (None, "ZQX"):
                for pins in (False, True):
                    if label != "lost":
                        whole = check_extraction_consistency(
                            _reading(e, None, label, in_pads, pins, family))
                        assert not [i for i in whole if i.severity == "error"
                                    or i.kind in ("lost_lead", "exposed_pad_number")], f.stem
                    ends = [p.number for p in e.pads][::max(1, e.pin_count // 5)]
                    for lost in {*ends, e.pads[-1].number}:
                        got = check_extraction_consistency(
                            _reading(e, lost, label, in_pads, pins, family))
                        if not _names_lead(got, lost):
                            silent.append((f.stem, family, pins, lost))
    assert seen >= 30
    assert silent == []


@pytest.mark.parametrize("family", ["DHVQFN14", "UFDFPN14", "LLP14", "VQFN", "WSON", "ZQX"])
@pytest.mark.parametrize("count", [13, 14])
@pytest.mark.parametrize("number", [None, "EP", "14"])
def test_a_thermal_pad_never_becomes_the_supply(tmp_path, family, count, number):
    """VCC is lead 14 and its land was missed: the thermal pad was built as pad 14."""
    pads = _dual(14, 0.5, 1.4)
    names = [f"SIG{i}" for i in range(1, 14)] + ["VCC"]
    e = _part(family, pads, 14, body=(3, 4), pitch=0.5, pins=_pins(*names),
              exposed_pad=_ep(1.0, 1.5, number=None if number == "14" else number))
    whole = _build(e, tmp_path)
    assert whole.ok and _numbers(whole)[-1] == "15", whole.error
    e.pads, e.pin_count, e.exposed_pad.number = e.pads[:-1], count, number
    assert exposed_pad_number(e) == "15"
    res = _build(e, tmp_path)
    assert not res.ok or any("14" in w and "land" in w for w in res.warnings)
    assert count == 13 or not res.ok


def test_a_package_with_every_place_taken_may_count_its_pad(tmp_path):
    """Fourteen pins, thirteen leads that fill their places: the last one is the pad."""
    leads = [_pad(i + 1, -1.4, (i - 3) * 0.5) for i in range(7)]
    leads += [_pad(i + 8, 1.4, 1.25 - i * 0.5) for i in range(6)]
    e = _part("VSON-14", leads, 14, body=(3, 4), pitch=0.5, exposed_pad=_ep(1.0, 1.5),
              pins=[*_pins(*"ABCDEFHIJKLMN"), Pin(number="14", name="EP", function="exposed_pad")])
    res = _build(e, tmp_path)
    assert exposed_pad_number(e) == "14" and res.ok, res.error


def test_an_exposed_pad_with_a_leads_number_is_reported(tmp_path):
    res = _build(_part("ZQX", _dual(8, 0.65, 1.9, 0.6, 0.35), 8, body=(3, 3), pitch=0.65,
                       exposed_pad=_ep(1.6, 2.0, number="3")), tmp_path)
    assert any("number of lead 3" in w for w in res.warnings)


@pytest.mark.parametrize("lead", ["7", "20", "40"])
@pytest.mark.parametrize("label", ["GND", "PGND", "VSS"])
def test_a_lead_lost_from_both_tables_is_named(lead, label):
    """TPS546D24A: the pads, the pin table and the name all agree on a wrong count."""
    e = live.truth_extraction("TPS546D24ARVFR")
    e.package_family, e.exposed_pad.number = "LQFN-CLIP-40", label
    e.pads = [p for p in e.pads if p.number != lead]
    e.pins = [p for p in e.pins if p.number != lead]
    for e.pin_count in (39, 40):
        assert _names_lead(check_extraction_consistency(e), lead)


def test_the_live_split_pad_does_not_hide_a_lost_lead(tmp_path):
    e = live.truth_extraction("TPS61088RHLR")
    e.pads, e.pins = [p for p in e.pads if p.number != "5"], []
    res = _build(e, tmp_path)
    assert not res.ok and "missing 5" in res.error


def test_a_pin_without_a_pad_is_reported(tmp_path):
    """Pads and pin count agree on seven, but the name and the pin table have eight."""
    e = _so8_ep("5", 7, "9", in_pads=False)
    assert any("pin 5 has no land" in w for w in _build(e, tmp_path).warnings)
    e.pins = _pins(*"ABCDEFGH")
    res = _build(e, tmp_path)
    assert not res.ok and "pins without a pad in pads[]: 5" in res.error


@pytest.mark.parametrize("label", ["GND", "PGND", "VSS", "GND PAD", "E-PAD", "9 (EP)", "CP",
                                   "Exposed Paddle", "VIN"])
@pytest.mark.parametrize("count", [8, 9])
def test_the_thermal_pad_may_have_any_label(tmp_path, label, count):
    """A land between the leads is no lead, whatever the drawing writes on it."""
    e = _part("WSON-8", [*_dual(8, 0.5, 1.4), _pad(label, 0, 0, 1.3, 2.4)], count, body=(3, 3),
              pitch=0.5, pins=_pins(*"ABCDEFGH"))
    res = _build(e, tmp_path)
    assert res.ok, res.error
    assert ("9", 0.0, 0.0) in _lands(res) and len(_numbers(res)) == 9


@pytest.mark.parametrize("in_pads", [True, False])
def test_a_label_with_the_number_of_a_lead_joins_no_nets(tmp_path, in_pads):
    """"3 (EP)" on an 8-lead part: the pad must not get the net of lead 3 unsaid."""
    e = _part("ZQX", _dual(8, 0.65, 1.9, 0.6, 0.35), 8, body=(3, 3), pitch=0.65)
    if in_pads:
        e.pads.append(_pad("3 (EP)", 0, 0, 1.6, 2.0))
    else:
        e.exposed_pad = _ep(1.6, 2.0, number="3 (EP)")
    res = _build(e, tmp_path)
    assert any("number of lead 3" in w for w in res.warnings) or ("9", 0.0, 0.0) in _lands(res)


@need_stock
@pytest.mark.parametrize("name", [
    "UQFN-10_1.4x1.8mm_P0.4mm", "Renesas_UQFN-20_2x3mm_P0.4mm_LayoutBorder4x6y",
    "Nisshinbo_DFN-6_1EP_1x1mm_P0.35mm"])
def test_a_long_lead_is_no_thermal_pad(name):
    """Pin 1 of the UQFN-10 reaches almost to the middle of the package."""
    e = stock_extraction(STOCK / "Package_DFN_QFN.pretty" / f"{name}.kicad_mod")
    assert not sort_lands(e).exposed
    assert not [i for i in check_extraction_consistency(e) if i.severity == "error"]


@need_stock
@pytest.mark.parametrize("name, lost", [
    ("SiliconLabs_QFN-20-1EP_3x3mm_P0.5mm*", "9"), ("Texas_RMQ0024A_WQFN-24-1EP*", "11"),
    ("Texas_RRW0024A_WQFN-24-1EP*", "4")])
@pytest.mark.parametrize("in_pads", [True, False])
def test_a_thermal_pad_with_the_lost_number_is_seen_among_corner_leads(name, lost, in_pads):
    e = stock_extraction(next(stock for stock in stock_files("Package_DFN_QFN", pattern=name)))
    got = check_extraction_consistency(_reading(e, lost, "lost", in_pads, False, "ZQX"))
    assert _names_lead(got, lost)


@need_stock
def test_contacts_of_a_connector_are_no_exposed_pads():
    """KiCad names switch, coil and shield contacts by letters among numbered ones."""
    seen = 0
    for lib in ("Connector_Card", "Connector_RJ", "Relay_SMD", "Button_Switch_SMD", "Display"):
        for f in stock_files(lib):
            e = stock_extraction(f)
            if e is None or not any(re.fullmatch(r"[A-Z]+\d?", p.number)
                                    and not is_mount_label(p.number) for p in e.pads):
                continue
            seen += 1
            assert not [p for p in sort_lands(e).exposed if not p.number.isdigit()], f.stem
    assert seen >= 8


# --- the tab, counted or not ----------------------------------------------------


def _dpak(count, number):
    e = live.truth_extraction("NTD20P06LT4G")
    e.pin_count, e.exposed_pad.number = count, number
    return e


def _sot223(count, number):
    leads = [_pad(i + 1, -3.15, (i - 1) * 2.3, 2, 1.5) for i in range(3)]
    if number in ("in pads", "in pads as 2"):
        return _part("SOT-223", [*leads, _pad(2 if "2" in number else 4, 3.15, 0, 2, 3.8)],
                     count, body=(3.5, 6.5))
    return _part("SOT-223", leads, count, body=(3.5, 6.5), exposed_pad=_ep(2, 3.8, 3.15, 0, number))


def _d2pak7(count, number):
    leads = [_pad(i, -7.65, (i - 4) * 1.27, 4.6, 0.8) for i in (1, 2, 3, 5, 6, 7)]
    return _part("TO-263-7", leads, count, body=(9, 10), pitch=1.27,
                 exposed_pad=_ep(9.4, 10.8, 1.5, 0, number))


def _to277(count, number):
    leads = [_pad(1, -1.04, -2.765, 1.4, 1.27), _pad(2, 1.04, -2.765, 1.4, 1.27)]
    if number == "in pads":
        return _part("TO-277A", [*leads, _pad(3, 0, 1.04, 4.8, 4.72)], count, body=(4, 6.5))
    return _part("TO-277A", leads, count, body=(4, 6.5),
                 exposed_pad=_ep(4.8, 4.72, 0, 1.04, number))


@pytest.mark.parametrize("make, count, number, wanted", [
    *((_dpak, n, "4", "134") for n in (2, 3, 4)), *((_dpak, n, None, "123") for n in (2, 3)),
    *((_dpak, n, "2", "123") for n in (2, 3)), *((_dpak, n, "TAB", "123") for n in (2, 3)),
    *((_sot223, n, "4", "1234") for n in (3, 4)), *((_sot223, n, None, "1234") for n in (3, 4)),
    *((_sot223, n, "in pads", "1234") for n in (3, 4)),
    *((_sot223, n, "in pads as 2", "123") for n in (3, 4)),
    *((_d2pak7, n, "8", "1235678") for n in (6, 7, 8)),
    *((_d2pak7, n, None, "1234567") for n in (6, 7)), (_d2pak7, 7, "4", "1234567"),
    *((_to277, n, number, "123") for n in (2, 3) for number in (None, "3", "in pads")),
])
def test_a_tab_builds_whether_counted_or_not(tmp_path, make, count, number, wanted):
    res = _build(make(count, number), tmp_path)
    assert res.ok, res.error
    assert "".join(_numbers(res)) == wanted


def test_a_tab_does_not_hide_a_lost_lead(tmp_path):
    e = _d2pak7(7, "8")
    e.pads = [p for p in e.pads if p.number != "3"]
    assert not _build(e, tmp_path).ok


@pytest.mark.parametrize("count", [20, 21])
@pytest.mark.parametrize("body, fingers", [
    (None, "21"), ("EP", "21"), ("PAD", "EP"), ("21", "21"), ("21", "EP"), ("in pads", "EP")])
def test_a_split_exposed_pad_is_one_number(tmp_path, body, fingers, count):
    """The pad of a TPS61088 is a body and four fingers, labelled as one likes."""
    e = live.truth_extraction("TPS61088RHLR")
    want = _lands(_build(e, tmp_path))
    e.pin_count = count
    e.pads = [p.model_copy(update={"number": fingers if p.number == "21" else p.number})
              for p in e.pads]
    if body != "in pads":
        big = max((p for p in e.pads if p.number == fingers), key=lambda p: p.size_mm[0])
        e.pads = [p for p in e.pads if p is not big]
        e.exposed_pad = _ep(*big.size_mm, *big.position_mm, number=body)
    res = _build(e, tmp_path)
    assert res.ok, res.error
    assert _lands(res) == want
    assert exposed_pad_number(e) == "21"


# --- drain leads that share the slug's land --------------------------------------

LEFT = [(i + 1, -2.67, -1.905 + 1.27 * i, 1.27, 0.61) for i in range(4)]
RIGHT = [(8 - i, 2.795, -1.905 + 1.27 * i, 1.02, 0.61) for i in range(4)]
SLUG = (0.69, 0, 4.2, 4.4)
FET = _pins("S", "S", "S", "G", "D", "D", "D", "D")


def _fet(family, lands, count, pins, slug_number="none") -> FootprintExtraction:
    ep = None if slug_number == "none" else _ep(*SLUG[2:], *SLUG[:2], number=slug_number)
    return _part(family, [_pad(*x) for x in lands], count, body=(5.15, 6.15), pitch=1.27,
                 pins=pins, exposed_pad=ep)


READINGS = {
    "1-5, count 8": ([*LEFT, (5, *SLUG)], 8, "none"),
    "1-5, count 5": ([*LEFT, (5, *SLUG)], 5, "none"),
    "1-8 over EP": (LEFT + RIGHT, 8, None),
    "1-8 over EP 9": (LEFT + RIGHT, 8, "9"),
    "1-8 over EP 5": (LEFT + RIGHT, 8, "5"),
    "1-8 over EP D": (LEFT + RIGHT, 8, "D"),
    "1-4 and EP": (LEFT, 8, None),
    "1-4 and EP 9": (LEFT, 8, "9"),
    "1-4 and EP 5": (LEFT, 8, "5"),
    "label 5-8": ([*LEFT, ("5-8", *SLUG)], 8, "none"),
    "four on one place": (LEFT + [(n, *SLUG) for n in (5, 6, 7, 8)], 8, "none"),
}
SLUG_PIN = [Pin(number="9", name="D", function="passive")]


@pytest.mark.parametrize("pins", [FET, FET + SLUG_PIN], ids=["8 pins", "and the slug"])
@pytest.mark.parametrize("family", ["PowerPAK SO-8", "TDSON-8", "PG-TDSON-8", "SON-8",
                                    "PDFN-8 5x6"])
@pytest.mark.parametrize("reading", READINGS)
def test_a_joined_drain_is_one_land_numbered_5(tmp_path, reading, family, pins):
    lands, count, slug = READINGS[reading]
    e = _fet(family, lands, count, pins, slug)
    res = _build(e, tmp_path)
    assert res.ok, res.error
    assert _numbers(res) == ["1", "2", "3", "4", "5"]
    assert ("5", 0.69, 0.0) in _lands(res)
    assert "joined_leads" in [i["kind"] for i in res.issues]        # said, not silent


@pytest.mark.parametrize("family, ok", [("PowerPAK SO-8", True), ("TDSON-8", True),
                                        ("SOIC-8", False)])
def test_without_pin_names_the_package_must_say_it(tmp_path, family, ok):
    for reading in ("1-8 over EP", "1-4 and EP", "1-5, count 8"):
        lands, count, slug = READINGS[reading]
        assert _build(_fet(family, lands, count, [], slug), tmp_path).ok is ok, reading


OTHER = _pins("OUT", "FB", "EN", "IN", "SW", "GND", "VC", "VD")
GROUNDS = _pins("OUT", "FB", "EN", "IN", "GND", "GND", "GND", "GND")


@pytest.mark.parametrize("lands, pins", [
    (LEFT + RIGHT, OTHER),              # an exposed pad misread over the leads
    (LEFT, OTHER),                      # a whole side lost
    (LEFT, GROUNDS)])                   # the same, and an exposed pad is no slug
def test_a_misread_exposed_pad_joins_nothing(tmp_path, lands, pins):
    e = _fet("HSOIC-8-1EP", lands, 8, pins, None)
    assert joined_leads(e) == {}
    assert not _build(e, tmp_path).ok


@need_stock
def test_no_stock_part_has_joined_leads_by_mistake():
    """Without pin names only a power package can say so."""
    got = {f.stem: j for lib in ("Package_SO", "Package_SON", "Package_DFN_QFN", "Package_QFP")
           for f in stock_files(lib, 60)
           if (e := stock_extraction(f)) is not None and (j := joined_leads(e))}
    assert got == {}


# --- mounting lands ---------------------------------------------------------------


@need_stock
@pytest.mark.parametrize("label", ["MP", ""])
def test_a_connector_counts_its_contacts(tmp_path, label):
    """Mounting lands are placed and are no leads. Each of these was refused."""
    parts = [e for lib in ("Connector_JST", "Connector_Molex", "Connector_Hirose")
             for f in stock_files(lib, 12, pattern="*-1MP_*")
             if (e := stock_extraction(f)) is not None]
    assert len(parts) >= 25
    for e in parts:
        e.pin_count = len({p.number for p in e.pads if p.number != "MP"})
        want = sorted((p.number.replace("MP", label), *(round(v, 2) + 0.0 for v in p.position_mm))
                      for p in e.pads)
        for p in e.pads:
            p.number = p.number.replace("MP", label)
        res = _build(e, tmp_path)
        assert res.ok, (e.part_number, res.error)
        got = sorted((p.number, *(round(v, 2) + 0.0 for v in p.position_mm))
                     for p in parse_kicad_mod(res.path).pads
                     if p.pad_type != "np_thru_hole" and any(".Cu" in x for x in p.layers))
        assert got == want, e.part_number


def test_a_connector_that_lost_a_contact_is_refused(tmp_path):
    mounts = [_pad("MP", x, 2, 1, 2) for x in (-4, 4)]
    contacts = [_pad(i + 1, i * 1.25 - 1.9, -2, 0.6, 1.5) for i in range(4)]
    assert _build(_part("JST-GH", contacts + mounts, 4), tmp_path).ok
    for i in range(4):
        rest = [p for p in contacts if p is not contacts[i]]
        assert not _build(_part("JST-GH", rest + mounts, 4), tmp_path).ok


def test_the_shared_lands_of_a_usb_c_receptacle(tmp_path):
    """A1 and B12 are both GND and one land; A5 and B5 are two nets."""
    pads = [Pad(number=n, position_mm=[x, 0], size_mm=[0.6, 1.2], shape="rect")
            for x, *names in ((-3.2, "A1", "B12"), (-2.4, "A4", "B9"), (-1.2, "A5"), (0, "A6"),
                              (1.2, "B5"), (2.4, "A9", "B4"), (3.2, "A12", "B1")) for n in names]
    assert _build(_part("USB-C-16P", pads, len(pads)), tmp_path).ok
    pads[4].position_mm = list(pads[6].position_mm)
    assert not _build(_part("USB-C-16P", pads, len(pads)), tmp_path).ok


# --- notes of the review ------------------------------------------------------------


def test_a_second_exposed_pad_keeps_its_own_number(tmp_path):
    e = _part("DFN-8-2EP", [*_dual(8, 0.65, 1.9, 0.6, 0.35), _pad("EP2", 0, 0.8, 1.6, 1.2)], 8,
              body=(3, 3), pitch=0.65, exposed_pad=_ep(1.6, 1.2, 0, -0.8, "EP1"),
              pins=[*_pins("S1", "G1", "S2", "G2", "D2", "D2", "D1", "D1"),
                    Pin(number="EP1", name="D1", function="exposed_pad"),
                    Pin(number="EP2", name="D2", function="exposed_pad")])
    res = _build(e, tmp_path)
    assert res.ok, res.error
    assert ("9", 0.0, -0.8) in _lands(res) and ("10", 0.0, 0.8) in _lands(res)
    assert _numbers(res) == [str(i) for i in range(1, 11)]


def test_a_dpak_keeps_its_thermal_vias(tmp_path):
    e = _dpak(3, None)
    e.exposed_pad.thermal_via_recommended = True
    res = _build(e, tmp_path)
    assert res.ok, res.error
    vias = [p for p in parse_kicad_mod(res.path).pads if p.drill_mm]
    assert vias and {p.number for p in vias} == {"2"}


@pytest.mark.parametrize("family, ok", [("DIP-4 (SMD)", True), ("SMD DIP-4", True),
                                        ("DIP-4", False)])
def test_a_dip_with_bent_leads_needs_no_holes(tmp_path, family, ok):
    e = _part(family, _dual(4, 2.54, 4.4, 1.8, 1.4), 4, body=(6.5, 4.6), pitch=2.54)
    assert _build(e, tmp_path).ok is ok
