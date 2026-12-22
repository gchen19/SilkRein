"""#573: which way a part lies, where its cathode is, and which way its pins run.

A datasheet draws a DPAK with its leads at the bottom, KiCad with its leads on the left:
the builder turns it, and never mirrors it. What cannot be put right by a rotation, a
swapped or mirrored numbering, is reported or refused.
"""
from __future__ import annotations

import time

import pytest
from silkroute.parts.extraction import build_footprint_from_extraction
from silkroute.parts.extraction.consistency import check_extraction_consistency
from silkroute.parts.extraction.explicit_land import cathode_number, turn_extraction
from silkroute.parts.extraction.families import is_known, normalize_family, sides
from silkroute.parts.extraction.models import FootprintExtraction, Pad, Pin
from silkroute.parts.footprints.parse import parse_kicad_mod

from . import _live_parts as live
from ._stock_extraction import STOCK, stock_extraction, stock_files
from .test_explicit_land_573 import _dual, _pad, _part

need_stock = pytest.mark.skipif(not (STOCK / "Package_SO.pretty").is_dir(),
                                reason="KiCad's stock footprints are not installed")


def _build(e: FootprintExtraction, tmp_path):
    return build_footprint_from_extraction(e, tmp_path / "x.pretty" / "x.kicad_mod",
                                           run_kicad_drc=False)


def _kinds(res) -> set[str]:
    return {i["kind"] for i in res.issues}


def _copper(path) -> list[tuple]:
    return sorted((p.number, *(round(v, 2) + 0.0 for v in (*p.position_mm, *p.size_mm)))
                  for p in parse_kicad_mod(path).pads
                  if p.number and any(x.endswith(".Cu") for x in p.layers))


# --- the pose of a part with a tab ---------------------------------------------------

TABBED = ("TO-252-2", "TO-252-3_TabPin2", "TO-252-3_TabPin4", "TO-263-2", "TO-263-3_TabPin2",
          "TO-263-5_TabPin3", "TO-263-7_TabPin4", "TO-263-7_TabPin8", "TO-268-2", "SOT-223",
          "SOT-223-3_TabPin2", "SOT-223-5", "SOT-89-3", "TO-277A", "TO-277B", "ATPAK-2")


@need_stock
@pytest.mark.parametrize("name", TABBED)
def test_a_tabbed_part_lies_as_kicad_draws_it(tmp_path, name):
    path = STOCK / "Package_TO_SOT_SMD.pretty" / f"{name}.kicad_mod"
    if not path.is_file() or (e := stock_extraction(path)) is None:
        pytest.skip(f"{name} is not in this library as plain pads")
    for degrees in (0, 90, 180, 270):
        res = _build(turn_extraction(e, degrees), tmp_path)
        assert res.ok, res.error
        assert _copper(res.path) == _copper(path), degrees
        assert ("turned" in _kinds(res)) is bool(degrees)       # and it says so
        assert "clockwise" not in _kinds(res)


@need_stock
def test_a_mirrored_tabbed_part_is_reported(tmp_path):
    e = stock_extraction(STOCK / "Package_TO_SOT_SMD.pretty" / "TO-252-2.kicad_mod")
    for p in e.pads:
        p.position_mm[1] *= -1
    assert "clockwise" in _kinds(_build(e, tmp_path))


@need_stock
def test_no_live_part_is_contradicted(tmp_path):
    """Datasheet truth through the whole build, verdict included. NTD20P06LT4G, whose
    datasheet has the leads at the bottom, used to be contradicted by KiCad's DPAK."""
    from silkroute.parts.extraction.generate_part_build import _build_outputs
    from silkroute.parts.extraction.generate_part_result import GeneratePartResult
    got = {}
    for part in live.PACKAGES:
        out = tmp_path / part
        out.mkdir()
        res = _build_outputs(
            GeneratePartResult(ok=False, part_number="ZZ1234", source="extracted"),
            live.truth_extraction(part), out, "part", footprint_lib_namespace="x",
            t0=time.monotonic(), attach_3d=False,
            fidelity_reference={"kicad_builtin": True, "lcsc": False})
        assert res.ok, (part, res.error)
        got[part] = (res.verification or {}).get("status")
    assert {p: v for p, v in got.items() if v not in ("confirmed", "unconfirmed")} == {}
    assert sum(v == "confirmed" for v in got.values()) >= 15


# --- the cathode ----------------------------------------------------------------------


def _diode(names, numbers=("1", "2"), family="SMA", swap=False) -> FootprintExtraction:
    x = 2 if swap else -2
    return _part(family, [_pad(numbers[0], x, 0, 2.5, 1.8), _pad(numbers[1], -x, 0, 2.5, 1.8)],
                 2, body=(2.6, 4.3),
                 pins=[Pin(number=n, name=name, function="passive")
                       for n, name in zip(numbers, names or (), strict=False)])


@pytest.mark.parametrize("names, numbers, cathode, assumed", [
    (("K", "A"), "12", "1", False), (("A", "K"), "12", "2", False),
    (("Anode", "CATHODE (K)"), "12", "2", False), (("Anode", "Cathode band"), "12", "2", False),
    (("A", "K (cathode)"), "12", "2", False), (("Anode", "Kathode"), "12", "2", False),
    (("+", "-"), "12", "2", False), (("-", "+"), "12", "1", False),
    (("Anode", "2"), "12", "2", False), (("1", "Cathode"), "12", "2", False),
    (("1", "2"), "12", "1", True), ((), "12", "1", True), (("A/K", "NC"), "12", "1", True),
    (("A", "A"), "12", "1", True),
    ((), "KA", "K", False), ((), "AK", "K", False), ((), "CA", "C", False), ((), "AC", "C", False),
    (("", ""), "AK", "K", False), (("K", "A"), "KA", "K", False)])
def test_the_polarity_mark_is_at_the_cathode(tmp_path, names, numbers, cathode, assumed):
    for swap in (False, True):
        e = _diode(names, numbers, swap=swap)
        number, why = cathode_number(e, "SMA")
        assert (number, bool(why)) == (cathode, assumed)
        res = _build(e, tmp_path)
        assert res.ok, res.error
        assert ("polarity_assumed" in _kinds(res)) is assumed
        at = {p.number: p.position_mm[0] for p in parse_kicad_mod(res.path).pads}
        assert set(at) == set(numbers)              # letters stay letters
        assert at[cathode] < 0                      # KiCad's pose: cathode, and mark, left


@pytest.mark.parametrize("family", ["PowerDI-123", "LED_0603", "LED 0805"])
def test_a_diode_is_known_by_its_package(tmp_path, family):
    for names, cathode in ((("+", "-"), "2"), (("-", "+"), "1"), (None, "1")):
        res = _build(_diode(names, family=family), tmp_path)
        assert res.ok, res.error
        assert ("polarity_assumed" in _kinds(res)) is (names is None)
        at = {p.number: p.position_mm[0] for p in parse_kicad_mod(res.path).pads}
        assert at[cathode] < 0


@pytest.mark.parametrize("family", ["DFN1006-2", "3528", "0603"])
def test_a_polarised_part_without_a_mark_is_said(tmp_path, family):
    """+ is the anode of a diode and the marked end of a capacitor."""
    assert "polarity_unmarked" in _kinds(_build(_diode(("+", "-"), family=family), tmp_path))
    assert "polarity_unmarked" not in _kinds(_build(_diode(("1", "2"), family=family), tmp_path))


@pytest.mark.parametrize("family, names", [
    ("0603", ("1", "2")), ("0603", ("C", "D")), ("SOT-23", ("1", "2"))])
def test_no_polarity_is_made_up_for_other_parts(family, names):
    assert cathode_number(_diode(names, family=family), family) == (None, None)


# --- the way the numbers run ------------------------------------------------------------


def _zigzag(n, pitch, x) -> list[Pad]:
    """1 to N/2 down the left side, N/2+1 to N down the right one as well."""
    return [p if int(p.number) <= n // 2
            else p.model_copy(update={"position_mm": [p.position_mm[0], -p.position_mm[1]]})
            for p in _dual(n, pitch, x, 1.5, 0.3)]


def _swapped(pads, a, b) -> list[Pad]:
    names = {str(a): str(b), str(b): str(a)}
    return [p.model_copy(update={"number": names.get(p.number, p.number)}) for p in pads]


@pytest.mark.parametrize("family, count, pitch", [
    ("SOIC-8", 8, 1.27), ("TSSOP-16", 16, 0.65), ("DFN-8", 8, 0.5), ("8-Lead SOIC", 8, 1.27),
    ("PG-DSO-8", 8, 1.27)])
def test_numbers_out_of_order_are_refused(tmp_path, family, count, pitch):
    good = _dual(count, pitch, 2.7, 1.5, 0.3)
    assert _build(_part(family, good, count, pitch=pitch), tmp_path).ok
    for bad in (_zigzag(count, pitch, 2.7), _swapped(good, 2, 3), _swapped(good, 1, count - 1)):
        res = _build(_part(family, bad, count, pitch=pitch), tmp_path)
        assert not res.ok and "do not run round the package" in res.error


@need_stock
def test_stock_parts_run_in_order():
    """No false alarm, but for the four Bosch LGAs that do run clockwise."""
    odd = {}
    for lib, n in (("Package_SO", 60), ("Package_QFP", 25), ("Package_DFN_QFN", 50),
                   ("Package_SON", 40), ("Package_LGA", None), ("Package_CSP", 60),
                   ("Package_BGA", 40)):
        for f in stock_files(lib, n):
            if (e := stock_extraction(f)) is None:
                continue
            kinds = {i.kind for i in check_extraction_consistency(e)}
            if hits := kinds & {"pin_order", "clockwise", "mirrored_balls",
                                "exposed_pad_outside"}:
                odd[f.stem] = hits
    assert {n for n in odd if "ClockwisePinNumbering" not in n} <= {"WLCSP-6_1.4x1.0mm_P0.4mm"}


def _mirrored(pads) -> list[Pad]:
    return [p.model_copy(update={"position_mm": [-p.position_mm[0], p.position_mm[1]]})
            for p in pads]


@pytest.mark.parametrize("family, count", [
    ("DHVQFN14", 14), ("UFDFPN8", 8), ("MicroSO8", 8), ("LLP8", 8), ("Power Stage", 8)])
def test_a_makers_own_package_name_hides_no_wrong_order(tmp_path, family, count):
    """The only warning was that no rule knows the name, as the correct part had too."""
    good = _dual(count, 0.65, 1.9, 0.8, 0.3)
    res = _build(_part(family, good, count, pitch=0.65), tmp_path)
    assert res.ok and not _kinds(res) & {"clockwise", "pin_order", "lost_lead"}
    res = _build(_part(family, _mirrored(good), count, pitch=0.65), tmp_path)
    assert "clockwise" in _kinds(res)
    res = _build(_part(family, _zigzag(count, 0.65, 1.9), count, pitch=0.65), tmp_path)
    assert "pin_order" in _kinds(res)


@need_stock
def test_a_package_without_a_known_name_runs_in_order():
    """No false alarm where only the pads can say so: stock parts under no family."""
    odd, seen = {}, 0
    for lib, n in (("Package_SO", 60), ("Package_DFN_QFN", 40), ("Package_SON", 40),
                   ("Package_QFP", 15), ("Package_TO_SOT_SMD", 60), ("RF_Module", None),
                   ("Connector_PinSocket_2.54mm", None)):
        for f in stock_files(lib, n):
            if (e := stock_extraction(f)) is None or "ClockwisePinNumbering" in f.stem:
                continue
            e.package_family, seen = "ZQX", seen + 1
            if hits := {i.kind for i in check_extraction_consistency(e)} & {
                    "pin_order", "clockwise"}:
                odd[f.stem] = hits
    assert seen >= 200
    assert set(odd) <= {"TSOP-I-32_18.4x8mm_P0.5mm_Reverse", "TO-263-6", "Texas_DQK",
                        "Heltec_HT-CT62",
                        # these three modules do run clockwise
                        "Laird_BL652", "Laird_BL653", "CYBLE-21Pin-10x10mm",
                        # two pads with a late number stand between low ones
                        "ST-SiP-LGA-86-11x7.3mm", "MCU_Seeed_ESP32C3"}


@need_stock
@pytest.mark.parametrize("name", ["TO-263-7_TabPin4", "TO-252-5_TabPin3", "TO-263-5_TabPin3"])
def test_swapped_leads_in_the_row_of_a_tabbed_part_are_refused(tmp_path, name):
    e = stock_extraction(STOCK / "Package_TO_SOT_SMD.pretty" / f"{name}.kicad_mod")
    assert _build(e, tmp_path).ok
    e.pads = _swapped(e.pads, 1, 2)
    res = _build(e, tmp_path)
    assert not res.ok and "not numbered in order" in res.error


@need_stock
def test_a_reverse_pinout_and_a_small_ball_grid_are_no_mirror_images():
    for lib, name in (("Package_TO_SOT_SMD", "SOT-143R*"), ("Package_BGA", "EPC_BGA-4_0.9x0.9*")):
        for f in stock_files(lib, pattern=name):
            e = stock_extraction(f, family=f.stem.split("_0.9")[0])
            assert "clockwise" not in {i.kind for i in check_extraction_consistency(e)}, f.stem


@need_stock
def test_a_ball_side_view_is_reported():
    seen = 0
    for f in [*stock_files("Package_BGA", 25), *stock_files("Package_CSP", 25)]:
        e = stock_extraction(f)
        if e is None or e.pin_count < 6 or not e.pads[0].number[0].isalpha():
            continue
        for p in e.pads:
            p.position_mm[0] *= -1
        assert "mirrored_balls" in {i.kind for i in check_extraction_consistency(e)}, f.stem
        seen += 1
    assert seen >= 25


# --- names ------------------------------------------------------------------------------


@pytest.mark.parametrize("raw, family, rows", [
    ("8-Lead SOIC", "SOIC-8", 2), ("8-SOIC", "SOIC-8", 2), ("20-Pin VQFN", "VQFN-20", 4),
    ("PG-VQFN-48", "VQFN-48", 4), ("PG-TDSON-8", "TDSON-8", None), ("PQFN-8", "PQFN-8", 4),
    ("PowerPAK SO-8", "POWERPAK SO-8", None), ("SOIC8", "SOIC-8", 2), ("0603", "0603", None)])
def test_a_family_is_known_by_its_usual_spellings(raw, family, rows):
    assert normalize_family(raw) == family
    assert is_known(family) and sides(family) == rows
