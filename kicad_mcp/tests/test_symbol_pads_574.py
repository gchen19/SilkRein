"""Every pad of a generated footprint has a pin in the generated symbol (#574)."""

from __future__ import annotations

from pathlib import Path

import pytest
from silkroute.parts.extraction import build_footprint_from_extraction
from silkroute.parts.extraction.models import BodyDimensions, ExposedPad, FootprintExtraction, Pad
from silkroute.parts.extraction.models import Pin as P
from silkroute.parts.extraction.symbol_build import build_symbol_from_extraction
from silkroute.parts.footprints.parse import parse_kicad_mod
from silkroute.parts.symbols import infer_unit_partition, read_symbol_pins


def part(
    pins: list[tuple[str, str]],
    *,
    pads: int | None = None,
    family: str = "SOIC",
    ep: dict | None = None,
    numbers: list[str] | None = None,
    name: str = "PART1",
) -> FootprintExtraction:
    n = pads if pads is not None else len(pins)
    numbers = numbers or [str(i + 1) for i in range(len(pins))]
    return FootprintExtraction(
        part_number=name,
        package_family=f"{family}-{n}",
        pin_count=n,
        pitch_mm=1.27,
        body_mm=BodyDimensions(width=4, length=5, height=1.5),
        pads=[
            Pad(number=str(i + 1), position_mm=[i, 0], size_mm=[0.6, 1.5], shape="rect")
            for i in range(n)
        ],
        pins=[P(number=num, name=a, function=f) for num, (a, f) in zip(numbers, pins, strict=True)],
        exposed_pad=ExposedPad(size_mm=[2, 2], position_mm=[0, 0], **ep)
        if ep is not None
        else None,
    )


BUCK = [
    ("BOOT", "analog_io"),
    ("VIN", "power_in"),
    ("EN", "enable"),
    ("SS", "analog_io"),
    ("VSENSE", "analog_io"),
    ("COMP", "analog_io"),
    ("GND", "ground"),
    ("PH", "power_out"),
]
DUAL_OPAMP = [
    ("OUT1", "analog_io"),
    ("IN1-", "analog_io"),
    ("IN1+", "analog_io"),
    ("V-", "power_in"),
    ("IN2+", "analog_io"),
    ("IN2-", "analog_io"),
    ("OUT2", "analog_io"),
    ("V+", "power_in"),
]
MCU = [("VDD", "power_in"), ("VSS", "ground"), *((f"PA{i}", "digital_io") for i in range(14))]


def build(ext: FootprintExtraction, tmp_path: Path, **kw):
    res = build_symbol_from_extraction(ext, tmp_path / "s.kicad_sym", **kw)
    pins = {n: (name, t) for n, name, t in read_symbol_pins(res.path)} if res.ok else {}
    return res, pins


@pytest.mark.parametrize("pins", [BUCK, DUAL_OPAMP, MCU], ids=["buck", "dual-opamp", "mcu"])
def test_the_exposed_pad_is_a_pin(pins, tmp_path: Path):
    """The footprint had pad 9 and the symbol no pin 9: the thermal pad floated."""
    res, got = build(part(pins, ep={}), tmp_path)
    number = str(len(pins) + 1)
    assert res.ok and got[number] == ("EP", "passive")
    assert res.pin_count == len(pins) + 1 == len(got)
    (note,) = [w for w in res.warnings if w.startswith(f"exposed pad {number}")]
    assert "does not say its net" in note and "usually ground" in note


@pytest.mark.parametrize(
    "hint, etype, said",
    [
        ("GND", "power_in", "ground pin"),
        ("Connect to PGND plane", "power_in", "ground pin"),
        ("VIN", "passive", "'VIN'"),
        ("float", "passive", "'float'"),
        ("not connected to GND", "passive", "not connected"),
    ],
)
def test_the_exposed_pads_net_hint(hint, etype, said, tmp_path: Path):
    res, got = build(part(BUCK, ep={"net_hint": hint}), tmp_path)
    assert got["9"] == ("EP", etype)
    # A pad whose net is known to be a supply or a drain is not "usually ground".
    assert not any("usually ground" in w for w in res.warnings)
    assert any(said in w for w in res.warnings if w.startswith("exposed pad 9"))


@pytest.mark.parametrize(
    "number, name, function, expected",
    [
        ("EP", "EP", "ground", ("EP", "power_in")),
        ("PAD", "Thermal Pad", "unclassified", ("Thermal Pad", "passive")),
        ("0", "GND", "ground", ("GND", "power_in")),
        ("9", "PowerPAD", "exposed_pad", ("PowerPAD", "passive")),
        ("9", "PGND", "ground", ("PGND", "power_in")),
        ("EP", "VIN", "power_in", ("VIN", "power_in")),
    ],
)
def test_a_listed_exposed_pad_moves_to_the_footprints_number(
    number, name, function, expected, tmp_path
):
    numbers = [*(str(i) for i in range(1, 9)), number]
    ext = part([*BUCK, (name, function)], pads=8, ep={}, numbers=numbers)
    res, got = build(ext, tmp_path, footprint_pad_numbers=[str(i) for i in range(1, 10)])
    assert res.ok, res.error
    assert len(got) == 9 and got["9"] == expected
    assert res.uncovered_pads == []


def test_a_tab_without_a_land_is_no_pin(tmp_path: Path):
    ext = part(
        [("IN", "power_in"), ("GND", "ground"), ("OUT", "power_out"), ("TAB", "ground")],
        pads=3,
        family="TO-220",
        numbers=["1", "2", "3", "TAB"],
    )
    res, got = build(ext, tmp_path, footprint_pad_numbers=["1", "2", "3"])
    assert res.ok and set(got) == {"1", "2", "3"}
    assert any("no land" in w for w in res.warnings)


def test_a_pad_without_a_pin_gets_a_placeholder(tmp_path: Path):
    res, got = build(part(BUCK[:6], pads=8), tmp_path)
    assert res.ok and res.uncovered_pads == ["7", "8"]
    assert got["7"] == ("7", "passive")
    assert any("placeholder" in w for w in res.warnings)
    assert res.to_dict()["uncovered_pads"] == ["7", "8"]


def test_mechanical_and_unnumbered_pads_need_no_pin(tmp_path: Path):
    res, got = build(
        part(BUCK),
        tmp_path,
        footprint_pad_numbers=["", "MP", "MP1", *(str(i) for i in range(1, 9))],
    )
    assert res.ok and res.uncovered_pads == [] and len(got) == 8


def test_a_depopulated_ball_grid_is_tolerated(tmp_path: Path):
    ext = part([("VDD", "power_in"), ("VSS", "ground")], pads=4, family="BGA")
    res, got = build(ext, tmp_path)
    assert res.ok and len(got) == 2 and res.uncovered_pads == []
    res, got = build(ext, tmp_path, footprint_pad_numbers=["1", "2", "3"])
    assert res.ok and len(got) == 2 and res.uncovered_pads == ["3"]
    assert any("depopulated" in w for w in res.warnings)


def test_a_pin_without_a_pad_refuses_only_against_the_real_footprint(tmp_path: Path):
    ext = part(BUCK, pads=6)
    res, _ = build(ext, tmp_path)
    assert res.ok and any("no matching footprint pad" in w for w in res.warnings)
    res, _ = build(ext, tmp_path, footprint_pad_numbers=[str(i) for i in range(1, 7)])
    assert not res.ok and "['7', '8']" in res.error


def test_mixed_pin_numbers_do_not_crash(tmp_path: Path):
    """Pin 'EP' beside '1' was a TypeError out of the sort key."""
    ext = part([*BUCK, ("EP", "ground")], pads=8, numbers=[*(str(i) for i in range(1, 9)), "EP"])
    for banking in ("auto", "on", "off"):
        res, got = build(ext, tmp_path, banking=banking)
        assert res.ok and len(got) == 9


@pytest.mark.parametrize(
    "pins",
    [
        [*DUAL_OPAMP, ("NULL", "unclassified"), ("EP", "unclassified")],
        [
            *((f"{i}{x}", "digital_io") for i in range(1, 5) for x in "ABY"),
            ("VCC", "power_in"),
            ("GND", "ground"),
            ("FROB", "unclassified"),
        ],
    ],
    ids=["opamp", "quad-gate"],
)
def test_no_pin_is_lost_to_an_inferred_partition(pins, tmp_path: Path):
    ext = part(pins)
    units = infer_unit_partition(ext.pins)
    assert units and sorted(n for u in units for n in u) == sorted(p.number for p in ext.pins)
    res, got = build(ext, tmp_path)
    assert res.unit_count == len(units) and len(got) == len(pins)


def test_given_units_keep_the_pad_the_caller_did_not_know(tmp_path: Path):
    ext = part(BUCK, ep={})
    res, got = build(ext, tmp_path, units=[["1", "8"], ["2", "7", "3", "4", "5"]])
    assert res.ok and "9" in got
    assert "6" not in got and res.uncovered_pads == ["6"]
    assert any("dropped" in w for w in res.warnings)


def test_reserved_pins_are_named_in_a_warning(tmp_path: Path):
    res, got = build(part([*MCU, ("RSVD", "digital_io"), ("DNC", "nc")]), tmp_path)
    assert got["17"] == ("RSVD", "passive") and got["18"] == ("DNC", "no_connect")
    assert any("17:RSVD" in w and "datasheet" in w for w in res.warnings)


# --- pads and pins that do not match one to one ---------------------------------


NUMBERS = [str(i) for i in range(1, 9)]
DUAL_FET = [(n, "passive") for n in ("S1", "G1", "S2", "G2", "D2", "D2", "D1", "D1")]


def _dual_fet(first: str, second: str, **ep) -> FootprintExtraction:
    pins = [*DUAL_FET, (first, "passive"), (second, "passive")]
    return part(pins, pads=8, ep=ep, numbers=[*NUMBERS, "EP1", "EP2"])


def test_a_second_exposed_pad_is_never_dropped_in_silence(tmp_path: Path):
    """EP2 was in neither the footprint nor the symbol, and nothing said so."""
    ext = _dual_fet("D1", "D2", number="EP1")
    res, _ = build(ext, tmp_path, footprint_pad_numbers=[*NUMBERS, "9"])
    assert not res.ok and "EP2" in res.error
    res, got = build(ext, tmp_path, footprint_pad_numbers=[*NUMBERS, "9", "10"])
    assert res.ok and got["9"][0] == "D1" and got["10"][0] == "D2"
    res, got = build(ext, tmp_path)
    assert res.ok and any("EP2" in w for w in res.warnings)


def test_two_names_of_one_exposed_pad_are_one_pin(tmp_path: Path):
    for first, second in (("GND", "GND"), ("GND", "TAB"), ("EP", "GND")):
        ext = _dual_fet(first, second)
        res, got = build(ext, tmp_path, footprint_pad_numbers=[*NUMBERS, "9"])
        assert res.ok and got["9"][0] == "GND" and len(got) == 9
        assert any("EP2" in w for w in res.warnings)


def test_further_exposed_pads_in_the_pad_list_have_their_pins(tmp_path: Path):
    """As the reply is stored: the second exposed pad is an entry of pads[]."""
    ext = part(
        [*DUAL_FET, ("D1", "exposed_pad"), ("D2", "exposed_pad")],
        pads=8,
        ep={"number": "9"},
        numbers=[*NUMBERS, "9", "10"],
    )
    ext.pads.append(Pad(number="10", position_mm=[3, 3], size_mm=[2, 2], shape="rect"))
    res, got = build(ext, tmp_path, footprint_pad_numbers=[*NUMBERS, "9", "10"])
    assert res.ok, res.error
    assert (got["9"][0], got["10"][0]) == ("D1", "D2")


FET = [("Gate", "digital_in"), ("Drain", "passive"), ("Source", "passive")]


def _dpak(pins, numbers, *, family="TO-252", hint=None, name="FET1") -> FootprintExtraction:
    ext = part(pins, pads=3, ep={"number": "4", "net_hint": hint}, numbers=numbers, name=name)
    ext.package_family = family
    ext.pads = [p for p in ext.pads if p.number != "2"]
    return ext


@pytest.mark.parametrize(
    "pins, numbers, hint",
    [
        (FET, ["1", "2", "3"], "Drain"),
        (FET, ["1", "2", "3"], None),
        ([*FET, ("Drain", "passive")], ["1", "2", "3", "4"], None),
        ([*FET, ("D", "passive")], ["1", "2", "3", "4"], None),
        ([*FET, ("TAB", "exposed_pad")], ["1", "2", "3", "4"], "Drain"),
    ],
)
def test_a_cut_leads_net_is_on_the_tab(pins, numbers, hint, tmp_path: Path):
    """NTD20P06L: lead 2 is cut off, and the whole symbol was refused for it."""
    ext = _dpak(pins, numbers, hint=hint)
    res, got = build(ext, tmp_path, footprint_pad_numbers=["1", "3", "4"])
    assert res.ok, res.error
    assert set(got) == {"1", "3", "4"} and got["4"][0] in ("Drain", "D")
    assert got["1"][1] == "input" and got["4"][1] == "passive"
    assert any("cut lead" in w and "pin 4" in w for w in res.warnings)


@pytest.mark.parametrize(
    "pins, numbers, family, hint",
    [
        # the tab is on another net than the lead without a land
        ([*FET, ("Source", "passive")], ["1", "2", "3", "4"], "TO-252", None),
        (FET, ["1", "2", "3"], "TO-252", "Source"),
        # a lead is lost, not cut
        (FET, ["1", "2", "3"], "SOT-23", "Drain"),
    ],
)
def test_a_lost_lead_still_refuses_the_symbol(pins, numbers, family, hint, tmp_path: Path):
    ext = _dpak(pins, numbers, family=family, hint=hint)
    res, _ = build(ext, tmp_path, footprint_pad_numbers=["1", "3", "4"])
    assert not res.ok and "have no pad" in res.error


def test_a_cut_lead_that_is_not_connected_is_left_out(tmp_path: Path):
    pins = [("VIN", "power_in"), ("NC", "nc"), ("VOUT", "power_out"), ("GND", "ground")]
    ext = _dpak(pins, ["1", "2", "3", "4"])
    res, got = build(ext, tmp_path, footprint_pad_numbers=["1", "3", "4"])
    assert res.ok and {n: g[0] for n, g in got.items()} == {"1": "VIN", "3": "VOUT", "4": "GND"}


def test_leads_of_one_land_are_one_pin(tmp_path: Path):
    """A PowerPAK SO-8: leads 5 to 8 are the drain land, which has the lowest number."""
    pins = [(n, "passive") for n in ("S", "S", "S", "G", "D", "D", "D", "D")]
    ext = part(pins, family="POWERPAK-SO", ep={"net_hint": "D"})
    ext.pads = ext.pads[:4]
    pads = ["1", "2", "3", "4", "5"]
    res, got = build(ext, tmp_path, footprint_pad_numbers=pads)
    assert res.ok, res.error
    assert sorted(got) == pads and got["5"][0] == "D" and got["4"] == ("G", "input")


def test_one_entry_for_several_pads_is_a_pin_for_each(tmp_path: Path):
    ext = part(
        [("S", "passive"), ("G", "passive"), ("D", "passive")],
        pads=8,
        numbers=["1-3", "4", "5,6,7,8"],
    )
    res, got = build(ext, tmp_path, footprint_pad_numbers=NUMBERS)
    assert res.ok, res.error
    assert "".join(got[n][0] for n in NUMBERS) == "SSSGDDDD"


def test_a_mounting_pin_never_refuses_the_symbol(tmp_path: Path):
    ext = part([*BUCK, ("MP", "passive")], pads=8, numbers=[*NUMBERS, "MP"])
    res, got = build(ext, tmp_path, footprint_pad_numbers=[*NUMBERS, "MP"])
    assert res.ok and "MP" in got
    res, got = build(ext, tmp_path, footprint_pad_numbers=NUMBERS)
    assert res.ok and "MP" not in got and any("mounting" in w for w in res.warnings)


# --- the pad has a word where the datasheet gives no number ------------------------


@pytest.mark.parametrize("in_pads", [False, True])
@pytest.mark.parametrize("label, pin", [
    ("GND", "GND"), ("GND", "9"), ("PGND", "GND"), ("mb", "MB"), ("E-PAD", "EP"),
    ("9 (EP)", "9"), ("9", "9 (EP)"), ("EP (9)", "EP (9)"), ("Exposed Paddle", "9")])
def test_the_pin_finds_the_pad_under_any_label(tmp_path: Path, label, pin, in_pads):
    """The pad is number 9 in the footprint, so the pin must be 9 in the symbol."""
    ext = part([*BUCK, ("AGND", "ground")], pads=8, numbers=[*map(str, range(1, 9)), pin],
               ep={"number": label})
    for i, p in enumerate(ext.pads):
        p.position_mm = [-3 if i < 4 else 3, -1.905 + 1.27 * (i if i < 4 else 7 - i)]
        p.size_mm = [1.5, 0.6]
    if in_pads:
        ext.exposed_pad = None
        ext.pads.append(Pad(number=label, position_mm=[0, 0], size_mm=[2, 2], shape="rect"))
    fp = build_footprint_from_extraction(ext, tmp_path / "x.pretty" / "x.kicad_mod",
                                         run_kicad_drc=False)
    assert fp.ok, fp.error
    assert not [w for w in fp.warnings if "without a pad" in w or "without an entry" in w]
    numbers = {p.number for p in parse_kicad_mod(fp.path).pads if p.number}
    res, got = build(ext, tmp_path, footprint_pad_numbers=sorted(numbers))
    assert res.ok, res.error
    assert set(got) == numbers == set(map(str, range(1, 10)))
    assert got["9"] == ("AGND", "power_in")


@pytest.mark.parametrize("label, name, kind", [
    ("GND", "GND", "power_in"), ("VIN", "EP", "passive")])
def test_a_pad_labelled_with_a_net_says_its_net(tmp_path: Path, label, name, kind):
    numbers = [*map(str, range(1, 9)), *([label] if label == "GND" else [])]
    pins = [*BUCK, *([(label, "ground")] if label == "GND" else [])]
    res, got = build(part(pins, pads=8, numbers=numbers, ep={"number": label}), tmp_path)
    assert res.ok and got["9"] == (name, kind)
    assert label == "GND" or any("the datasheet says 'VIN'" in w for w in res.warnings)


@pytest.mark.parametrize("family", ["LFPAK56", "SOT669", "LFPAK56; Power-SO8"])
@pytest.mark.parametrize("count", [4, 5])
@pytest.mark.parametrize("in_pads", [False, True])
def test_nexperias_mounting_base_is_the_drain(tmp_path: Path, family, count, in_pads):
    """Nexperia numbers no drain: its tables call it mb. KiCad's pad is 5."""
    slug = {"position_mm": [0.7, 0], "size_mm": [4.2, 4.4], "number": "mb"}
    ext = part([("S", "passive")] * 3 + [("G", "passive"), ("D", "passive")], pads=4,
               numbers=["1", "2", "3", "4", "mb"])
    ext.package_family, ext.pin_count = family, count
    for i, p in enumerate(ext.pads):
        p.position_mm, p.size_mm = [-2.67, -1.905 + 1.27 * i], [1.27, 0.61]
    if in_pads:
        ext.pads.append(Pad(shape="rect", **slug))
    else:
        ext.exposed_pad = ExposedPad(**slug)
    fp = build_footprint_from_extraction(ext, tmp_path / "x.pretty" / "x.kicad_mod",
                                         run_kicad_drc=False)
    assert fp.ok, fp.error
    numbers = sorted({p.number for p in parse_kicad_mod(fp.path).pads if p.number})
    res, got = build(ext, tmp_path, footprint_pad_numbers=numbers)
    assert numbers == ["1", "2", "3", "4", "5"] and res.ok, res.error
    assert got["5"][0] == "D"


@pytest.mark.parametrize("family", ["PowerPAK SO-8", "PowerPAK-SO-8", "LFPAK56"])
@pytest.mark.parametrize("count", [5, 8])
def test_a_drain_that_is_only_called_d_is_pad_five(tmp_path: Path, family, count):
    """Leads 5 to 8 are one land with the slug; the reading calls all of it D."""
    ext = part([("S", "passive")] * 3 + [("G", "passive"), ("D", "passive")], pads=4,
               numbers=["1", "2", "3", "4", "D"])
    ext.package_family, ext.pin_count = family, count
    for i, p in enumerate(ext.pads):
        p.position_mm, p.size_mm = [-2.67, -1.905 + 1.27 * i], [1.27, 0.61]
    ext.pads.append(Pad(number="D", position_mm=[0.7, 0], size_mm=[4.2, 4.4], shape="rect"))
    fp = build_footprint_from_extraction(ext, tmp_path / "x.pretty" / "x.kicad_mod",
                                         run_kicad_drc=False)
    assert fp.ok, fp.error
    numbers = sorted({p.number for p in parse_kicad_mod(fp.path).pads if p.number})
    res, got = build(ext, tmp_path, footprint_pad_numbers=numbers)
    assert numbers == ["1", "2", "3", "4", "5"] and res.ok, res.error
    assert got["5"][0] == "D"


@pytest.mark.parametrize(("change", "said"), [
    ({"GND": "passive"}, "(GND) has the name of a ground"),
    ({"VCC": "nc"}, "(VCC) has the name of a supply"), ({}, None)])
def test_a_rail_read_as_another_kind_of_pin_is_said(tmp_path: Path, change, said):
    """ERC looks for a driver at power pins only. The type stays as it was read."""
    pins = [("VCC" if n == "VIN" else n, f) for n, f in BUCK]
    res, got = build(part([(n, change.get(n, f)) for n, f in pins]), tmp_path)
    assert res.ok, res.error
    told = [w for w in res.warnings if "has the name of a" in w]
    assert [said in w for w in told] == ([True] if said else [])
    if change:
        assert dict(got.values())[next(iter(change))] in ("passive", "no_connect")
