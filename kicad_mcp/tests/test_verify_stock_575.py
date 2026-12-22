"""The verdict on real parts and on KiCad's own footprints, right and wrong (#575).

KiCad's library is the oracle. Each footprint in it has to be confirmed, or at
least not contradicted, and none of the ways to spoil one may be confirmed.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import sexpdata
from silkroute.core import sexpr
from silkroute.parts.extraction import generate_part_build, part_verification
from silkroute.parts.extraction.generate_part_result import GeneratePartResult
from silkroute.parts.extraction.models import FootprintExtraction
from silkroute.parts.extraction.turned_part import turned_footprint, verify_in_any_turn
from silkroute.parts.footprints.land_numbering import _tab
from silkroute.parts.footprints.package_reference import footprint_roots
from silkroute.parts.footprints.pad_land import pads_box
from silkroute.parts.footprints.parse import parse_kicad_mod

from tests import _live_parts as live
from tests._footprint_mutations import MUTATIONS, _area, _pads, numbers

pytestmark = pytest.mark.skipif(not footprint_roots(),
                                reason="KiCad footprint libraries not installed")

SMD = "Package_TO_SOT_SMD"
THT = "Package_TO_SOT_THT"


def _stock(lib_id: str) -> Path:
    path = next((p for root in footprint_roots() if (
        p := root / f"{lib_id.replace(':', '.pretty/')}.kicad_mod").is_file()), None)
    if path is None:
        pytest.skip(f"this KiCad has no {lib_id}")
    return path


def _symbol(path: Path, pins: dict[str, str]) -> Path:
    drawn = "\n".join(
        f'(pin passive line (at 0 {-2.54 * i:g} 0) (length 2.54) (name "{name}") '
        f'(number "{number}"))' for i, (number, name) in enumerate(pins.items()))
    path.write_text('(kicad_symbol_lib (version 20241209) (generator "test") '
                    f'(symbol "X" (symbol "X_1_1"\n{drawn})))')
    return path


def _verdict(tmp_path: Path, footprint: str | list, name: str, *,
             pins: dict[str, str] | None = None,
             extraction: FootprintExtraction | None = None) -> dict:
    """The verdict on a footprint that came under ``name``, in any turn."""
    text = footprint if isinstance(footprint, str) else sexpdata.dumps(footprint)
    mod = tmp_path / f"{name}.kicad_mod"
    mod.write_text(text)
    pins = pins or {n: f"P{n}" for n in numbers(sexpr.loads(text))}
    result = GeneratePartResult(
        ok=True, part_number="ZZ1234", source="lcsc", kicad_mod_path=mod,
        kicad_sym_path=_symbol(tmp_path / "x.kicad_sym", pins))
    verify_in_any_turn(result, lambda r: part_verification.verify(
        r, extraction, package_lookup=True, trusted_source=False))
    return result.verification


def _said(verdict: dict) -> str:
    return " ".join(verdict["reasons"])


# --- 23 real parts ---------------------------------------------------------------------

#: The parts that are not confirmed, and what is left to compare.
OPEN = {
    # its datasheet's lands are half as long as KiCad's
    "AO3400A": "pad_size",
    # onsemi numbers the tab 4 and KiCad's DPAK 2
    "NTD20P06LT4G": "tab is number 4 (2 there)",
    "TPS546D24ARVFR": "no reference for the package",
    "TPS61088RHLR": "no reference for the package",
}


@pytest.fixture
def no_drc(monkeypatch):
    """KiCad's DRC takes a second a part and has its own tests."""
    monkeypatch.setattr("silkroute.parts.extraction.generate_part_checks._drc_checks",
                        lambda _path: ({"checked": True}, []))


def _build(extraction: FootprintExtraction, out: Path, **more: object) -> GeneratePartResult:
    return generate_part_build._build_outputs(
        GeneratePartResult(ok=False, part_number=extraction.part_number, source="extraction"),
        extraction, out, "part", footprint_lib_namespace="test", t0=0.0, attach_3d=False,
        fidelity_reference={"kicad_builtin": True}, **more)


@pytest.mark.parametrize("part", sorted(live.PACKAGES))
def test_a_real_part_read_right_is_never_contradicted(tmp_path, no_drc, part):
    result = _build(live.truth_extraction(part), tmp_path)
    verdict = result.verification
    assert result.ok, result.error
    assert verdict["status"] == ("unconfirmed" if part in OPEN else "confirmed"), _said(verdict)
    if part in OPEN:
        assert OPEN[part] in _said(verdict)


# --- packages with a tab, as a datasheet may draw them ----------------------------------

TABBED = [
    ("SOT-223", "SOT-223-3_TabPin2", (3.5, 6.5)), ("SOT-223-4", "SOT-223", (3.5, 6.5)),
    ("SOT-89", "SOT-89-3", (2.5, 4.5)), ("TO-252", "TO-252-2", (6.1, 6.5)),
    ("TO-252-3", "TO-252-3_TabPin2", (6.1, 6.5)), ("DPAK", "TO-252-3_TabPin4", (6.1, 6.5)),
    ("D2PAK", "TO-263-2", (9.0, 10.0)), ("TO-263-5", "TO-263-5_TabPin3", (9.0, 10.0)),
    ("TO-263-7", "TO-263-7_TabPin4", (9.0, 10.0)),
]


def _read_from(path: Path, family: str, body: tuple[float, float],
               quarters: int = 0, *, pin_count: int | None = None) -> FootprintExtraction:
    pads = [p for p in parse_kicad_mod(path).pads if p.number]
    boxes = [pads_box([p]) for p in pads]
    drills = {p.number: p.drill_mm for p in pads}
    # a DIP is drawn from its pin 1, and datasheets measure from the middle
    x0, y0, x1, y1 = zip(*boxes, strict=True)
    mid = ((min(x0) + max(x1)) / 2, (min(y0) + max(y1)) / 2) if any(drills.values()) else (0, 0)
    lands = [live._turn(live.Land(p.number, (b[0] + b[2]) / 2 - mid[0], (b[1] + b[3]) / 2 - mid[1],
                                  b[2] - b[0], b[3] - b[1]), quarters)
             for p, b in zip(pads, boxes, strict=True)]
    names = sorted({land.number for land in lands})
    return FootprintExtraction.model_validate({
        "part_number": "ZZ1234", "package_family": family, "pin_count": pin_count or len(names),
        "body_mm": {"width": body[0], "length": body[1]},
        "pads": [{"number": t.number, "position_mm": [t.x, t.y], "size_mm": [t.w, t.h],
                  "drill_mm": drills[t.number], "shape": "rect"} for t in lands],
        "pins": [{"number": n, "name": f"P{n}", "function": "passive"} for n in names]})


def _named(e: FootprintExtraction, names: dict[str, str]) -> FootprintExtraction:
    """``e`` with the pin table ``names``."""
    return FootprintExtraction.model_validate({**e.model_dump(), "pins": [
        {"number": n, "name": name, "function": "passive"} for n, name in names.items()]})


@pytest.mark.parametrize("quarters", range(4))
@pytest.mark.parametrize(("family", "name", "body"), TABBED)
def test_a_tab_package_drawn_in_any_pose_is_confirmed(
        tmp_path, no_drc, family, name, body, quarters):
    result = _build(_read_from(_stock(f"{SMD}:{name}"), family, body, quarters), tmp_path)
    assert result.verification["status"] == "confirmed", _said(result.verification)
    assert result.verification["reference"]["name"] == f"{SMD}:{name}"


@pytest.mark.parametrize(("family", "name", "body", "count"), [
    ("SOT-223", "SOT-223", (3.5, 6.5), 3), ("SOT-223", "SOT-223", (3.5, 6.5), 4),
    ("TO-252", "TO-252-2", (6.1, 6.5), 2), ("TO-252", "TO-252-2", (6.1, 6.5), 3),
    ("SOIC-8", "SOIC-8-1EP_3.9x4.9mm_P1.27mm_EP2.29x3mm", (3.9, 4.9), 8),
    ("SOIC-8", "SOIC-8-1EP_3.9x4.9mm_P1.27mm_EP2.29x3mm", (3.9, 4.9), 9)])
def test_the_tab_or_exposed_pad_may_be_counted_or_not(
        tmp_path, no_drc, family, name, body, count):
    lib = "Package_SO" if family == "SOIC-8" else SMD
    result = _build(_read_from(_stock(f"{lib}:{name}"), family, body, pin_count=count), tmp_path)
    assert result.verification["status"] == "confirmed", _said(result.verification)


@pytest.mark.parametrize("degrees", [90, 180, 270])
@pytest.mark.parametrize("lib_id", [
    "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", f"{SMD}:SOT-23", f"{SMD}:TO-252-3_TabPin2",
    "Diode_SMD:D_SOD-123"])
def test_a_footprint_turned_as_a_whole_is_confirmed(tmp_path, lib_id, degrees):
    path = _stock(lib_id)
    verdict = _verdict(tmp_path, turned_footprint(path.read_text(), degrees), path.stem)
    assert verdict["status"] == "confirmed", _said(verdict)


# --- wrong parts -----------------------------------------------------------------------

FAMILIES = [
    "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "Package_SO:SOIC-16W_7.5x10.3mm_P1.27mm",
    "Package_SO:SOIC-8-1EP_3.9x4.9mm_P1.27mm_EP2.29x3mm",
    "Package_SO:TSSOP-20_4.4x6.5mm_P0.65mm",
    "Package_SO:HTSSOP-16-1EP_4.4x5mm_P0.65mm_EP3.4x5mm",
    "Package_SO:MSOP-8_3x3mm_P0.65mm", "Package_SO:SSOP-20_5.3x7.2mm_P0.65mm",
    "Package_QFP:LQFP-48_7x7mm_P0.5mm",
    "Package_DFN_QFN:QFN-16-1EP_3x3mm_P0.5mm_EP1.7x1.7mm",
    "Package_DFN_QFN:DFN-8-1EP_3x3mm_P0.65mm_EP1.55x2.4mm",
    "Package_SON:WSON-8-1EP_3x3mm_P0.5mm_EP1.6x2.0mm",
    f"{SMD}:SOT-23", f"{SMD}:SOT-23-5", f"{SMD}:SOT-23-6", f"{SMD}:SOT-363_SC-70-6",
    f"{SMD}:SOT-143", f"{SMD}:SOT-89-3", f"{SMD}:SOT-223", f"{SMD}:SOT-223-3_TabPin2",
    f"{SMD}:TO-252-2", f"{SMD}:TO-252-3_TabPin2", f"{SMD}:TO-252-3_TabPin4",
    f"{SMD}:TO-252-5_TabPin3", f"{SMD}:TO-263-2", f"{SMD}:TO-263-3_TabPin2",
    f"{SMD}:TO-263-5_TabPin3", f"{SMD}:TO-263-7_TabPin4",
    "Package_DIP:DIP-8_W7.62mm", "Package_DIP:DIP-28_W15.24mm", "Package_DIP:DIP-32_W7.62mm",
    "Package_SO:PowerPAK_SO-8_Single", f"{SMD}:LFPAK56",
    f"{THT}:TO-220-3_Vertical", f"{THT}:TO-92_Inline",
    "Diode_SMD:D_SOD-123", "Diode_SMD:D_SOD-323", "Diode_SMD:D_SMA", "Diode_SMD:D_SOD-923",
    "Package_BGA:Texas_DSBGA-8_0.705x1.468mm_Layout2x4_P0.4mm",
]


@pytest.mark.parametrize("lib_id", FAMILIES)
def test_no_spoiled_footprint_is_confirmed(tmp_path, lib_id):
    path = _stock(lib_id)
    root = sexpr.loads(path.read_text())
    pins = {n: f"P{n}" for n in numbers(root)}
    good = _verdict(tmp_path, root, path.stem, pins=pins)
    assert good["status"] == "confirmed", _said(good)
    spoiled = {what: change(root) for what, change in MUTATIONS.items()}
    verdicts = {what: _verdict(tmp_path, wrong, path.stem, pins=pins)
                for what, wrong in spoiled.items() if wrong is not None}
    assert len(verdicts) >= 6
    assert [w for w, v in verdicts.items() if v["status"] == "confirmed"] == []


@pytest.mark.parametrize("name", ["DIP-28_W7.62mm", "DIP-32_W7.62mm"])
@pytest.mark.parametrize("change", ["marks at the wrong side", "beside the body, turned 90"])
def test_a_slender_body_across_its_pads_is_said(tmp_path, name, change):
    """Six times as long as wide: the body is no mere dot, whatever its mark says."""
    root = MUTATIONS[change](sexpr.loads(_stock(f"Package_DIP:{name}").read_text()))
    verdict = _verdict(tmp_path, root, name)
    assert verdict["status"] == "unconfirmed"
    assert "the body lies across its lands" in _said(verdict)


@pytest.mark.parametrize(("lib_id", "claimed"), [
    ("Package_DFN_QFN:VQFN-16-1EP_3x3mm_P0.5mm_EP1.6x1.6mm",
     "Infineon_MLPQ-16-14-1EP_4x4mm_P0.5mm"),
    ("Package_DFN_QFN:QFN-16-1EP_3x3mm_P0.5mm_EP1.7x1.7mm", "QFN-16-1EP_4x4mm_P0.5mm"),
    ("Package_SO:TSSOP-16_4.4x5mm_P0.65mm", "SSOP-16_5.3x6.2mm_P0.65mm"),
    ("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "SOIC-8_5.3x5.3mm_P1.27mm"),
    ("Package_SO:SOIC-8_5.3x6.2mm_P1.27mm", "SSO-8_13.6x6.3mm_P1.27mm_Clearance14.2mm"),
    ("Package_BGA:FBGA-96_7.5x13mm_Layout9x16_P0.8mm", "FBGA-96_9x14mm_Layout9x16_P0.8mm"),
    ("Package_SO:SOIC-16W_7.5x12.8mm_P1.27mm", "SOIC-16W_7.5x10.3mm_P1.27mm"),
    ("Package_QFP:LQFP-48_7x7mm_P0.5mm", "LQFP-64_7x7mm_P0.5mm"),
])
def test_a_footprint_under_another_packages_name_is_not_confirmed(tmp_path, lib_id, claimed):
    verdict = _verdict(tmp_path, _stock(lib_id).read_text(), claimed)
    assert verdict["status"] != "confirmed"


@pytest.mark.parametrize("body", [(5.3, 5.3), (5.3, 6.2)])
def test_narrow_lands_for_a_wide_body_are_refused(tmp_path, no_drc, body):
    """The usual misreading of a 208 mil flash: the drawing of the 150 mil one."""
    path = _stock("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
    good = _build(_read_from(path, "SOIC-8", (3.9, 4.9), 0), tmp_path / "good")
    assert good.verification["status"] == "confirmed", _said(good.verification)
    wrong = _build(_read_from(path, "SOIC-8", body, 0), tmp_path / "wrong")
    assert wrong.verification["status"] == "contradicted"
    assert not wrong.ok


# --- the same copper under other numbers -------------------------------------------------

def _tab_packages() -> list[Path]:
    """KiCad's packages with a row of leads and a tab, but for the two whose tab is an
    outer lead (TabPin1)."""
    wanted = re.compile(r"(SOT-223|SOT-89|TO-2(52|63|68))(?!.*TabPin1$)")
    return [path for path in sorted(_stock(f"{SMD}:SOT-223").parent.glob("*.kicad_mod"))
            if wanted.match(path.stem) and _tab(parse_kicad_mod(path))]


def _tab_as(path: Path, number: str) -> list:
    root = sexpr.loads(path.read_text())
    tab = max(_pads(root), key=_area)
    tab[1] = number
    return root


def test_a_tab_differs_in_its_number_or_is_on_another_net(tmp_path):
    """Its own number or the middle lead's: a question, whichever of them KiCad has. The
    number of a lead beside it: another net, refused as ever."""
    packages = _tab_packages()
    assert len(packages) >= 18
    wrong = []
    for path in packages:
        tab = _tab(parse_kicad_mod(path))
        used = set(numbers(sexpr.loads(path.read_text())))
        top = max(map(int, used))
        middle = {str((top + 1) // 2)} - tab.beside if top % 2 else set()
        code = re.match(r"[A-Z]+-\d+", path.stem).group(0)
        for name in (path.stem, f"{code}-{top}"):
            for number in sorted({str(top + 1), tab.number} | middle):
                verdict = _verdict(tmp_path, _tab_as(path, number), name)
                if verdict["status"] == "contradicted":
                    wrong.append(f"{name}, tab {number}: {_said(verdict)[:80]}")
            for number in sorted(tab.beside):
                verdict = _verdict(tmp_path, _tab_as(path, number), name)
                if verdict["status"] != "contradicted":
                    wrong.append(f"{name}, tab on lead {number}: {verdict['status']}")
    assert wrong == []


def test_the_number_of_the_tab_is_the_question(tmp_path):
    verdict = _verdict(tmp_path, _tab_as(_stock(f"{SMD}:SOT-89-3"), "4"), "SOT-89-3")
    assert verdict["status"] == "unconfirmed"
    assert "tab is number 4 (2 there)" in _said(verdict)


@pytest.mark.parametrize(("family", "name", "body", "count"), [
    ("TO-263-6", "TO-263-5_TabPin3", (9.0, 10.0), 5),
    ("SOT-223-4", "SOT-223-3_TabPin2", (3.5, 6.5), 3),
    ("SOT-223-4", "SOT-223-3_TabPin2", (3.5, 6.5), 4),
    ("TO-263-8", "TO-263-7_TabPin4", (9.0, 10.0), 7),
    ("TO-252-4", "TO-252-3_TabPin2", (6.1, 6.5), 3)])
def test_a_package_name_that_counts_the_tab(tmp_path, no_drc, family, name, body, count):
    result = _build(_read_from(_stock(f"{SMD}:{name}"), family, body, pin_count=count), tmp_path)
    assert result.verification["status"] == "confirmed", _said(result.verification)
    assert result.verification["reference"]["name"] == f"{SMD}:{name}"


REGULATOR = {"1": "ADJ", "2": "VOUT", "3": "VIN"}
TRANSISTOR = {"1": "G", "2": "D", "3": "S"}


def _wired(name: str, family: str, pins: dict[str, str], hint: str | None) -> FootprintExtraction:
    """A stock package whose tab has a net of its own in the reading."""
    path = _stock(f"{SMD}:{name}")
    e = _named(_read_from(path, family, (3.5, 6.5) if "223" in name else (6.1, 6.5)), pins)
    if hint is None:
        return e
    number = _tab(parse_kicad_mod(path)).number
    slug = max((p for p in e.pads if p.number == number), key=lambda p: p.size_mm[0] * p.size_mm[1])
    return FootprintExtraction.model_validate({
        **e.model_dump(), "pads": [p.model_dump() for p in e.pads if p is not slug],
        "exposed_pad": {"number": number, "size_mm": slug.size_mm,
                        "position_mm": slug.position_mm, "net_hint": hint}})


@pytest.mark.parametrize(("name", "family", "pins", "hint", "asked"), [
    ("SOT-223", "SOT-223", {**REGULATOR, "4": "GND"}, None, True),
    ("SOT-223", "SOT-223", REGULATOR, "GND", True),
    ("TO-252-3_TabPin4", "TO-252-3", {**TRANSISTOR, "4": "S"}, None, True),
    ("TO-252-3_TabPin4", "TO-252-3", {**TRANSISTOR, "4": "Source"}, None, True),
    ("TO-252-2", "TO-252", {"1": "G", "2": "D", "3": "S"}, "Source", True),
    ("SOT-223", "SOT-223", {**REGULATOR, "4": "VOUT"}, None, False),
    ("SOT-223", "SOT-223", REGULATOR, "VOUT", False),
    ("SOT-223", "SOT-223", REGULATOR, "connected to pin 2, not to GND", False),
    ("SOT-223", "SOT-223", {"1": "VIN", "2": "GND", "3": "VOUT", "4": "TAB"}, None, False),
    ("TO-252-3_TabPin4", "TO-252-3", {**TRANSISTOR, "4": "Drain"}, None, False),
    ("SOT-223", "SOT-223", {"1": "VCC", "2": "FB", "3": "D", "4": "GND"}, None, False)])
def test_a_tab_on_another_net_than_its_middle_lead_is_a_question(
        tmp_path, no_drc, name, family, pins, hint, asked):
    """They are one piece of metal. Wired as such a symbol is drawn, the part is a short
    that neither ERC nor DRC sees. The last is a switcher that has them apart."""
    verdict = _build(_wired(name, family, pins, hint), tmp_path).verification
    assert ("one piece of metal" in _said(verdict)) is asked, _said(verdict)
    assert verdict["status"] == ("unconfirmed" if asked else "confirmed"), _said(verdict)


def test_a_seven_lead_tab_package_may_have_a_source_in_the_middle(tmp_path):
    """The tab of a SiC transistor is its drain, and lead 4 is not joined to it."""
    path = _stock(f"{SMD}:TO-263-7_TabPin8")
    pins = {"1": "G", **{str(n): "S" for n in range(2, 8)}, "8": "D"}
    verdict = _verdict(tmp_path, path.read_text(), path.stem, pins=pins)
    assert "one piece of metal" not in _said(verdict)


@pytest.mark.parametrize("name", [
    "SOT-223-3_TabPin2", "TO-252-3_TabPin2", "TO-263-5_TabPin3", "SOT-223", "TO-252-2_TabPin1"])
@pytest.mark.parametrize(("which", "status"), [
    ("tab", "unconfirmed"), ("lead", "unconfirmed"), (None, "confirmed")])
def test_a_tab_or_its_lead_that_moved_alone_is_named(tmp_path, name, which, status):
    """With one number for both, the middle of the two hardly moves."""
    root = sexpr.loads(_stock(f"{SMD}:{name}").read_text())
    number = _tab(parse_kicad_mod(_stock(f"{SMD}:{name}"))).number
    pads = sorted((p for p in _pads(root) if str(p[1]) == number and any(
        str(x) == "F.Mask" for x in sexpr.first(p, "layers")[1:])), key=_area)
    if which == "lead" and len(pads) == 1:
        pytest.skip("the tab has a number of its own")
    if which:
        at = sexpr.first(pads[-1 if which == "tab" else 0], "at")
        at[2] = float(at[2]) + 0.5
    verdict = _verdict(tmp_path, root, name)
    assert verdict["status"] == status, _said(verdict)
    assert ("land_shift" in _said(verdict)) is (which is not None)


CUT = [("SOIC-8-N7_3.9x4.9mm_P1.27mm", "SOIC-8", (3.9, 4.9)),
       ("SOIC-14-16_3.9x9.9mm_P1.27mm", "SOIC-16", (3.9, 9.9)),
       ("SOIC-16W-12_7.5x10.3mm_P1.27mm", "SO-16", (7.5, 10.3))]


@pytest.mark.parametrize(("name", "family", "body"), CUT)
def test_a_package_without_one_of_its_leads_is_a_question(tmp_path, no_drc, name, family, body):
    """The datasheet of a high-voltage part calls it an SOIC-8. KiCad's own footprint for
    it is named."""
    result = _build(_read_from(_stock(f"Package_SO:{name}"), family, body), tmp_path)
    assert result.ok, result.error
    assert result.verification["status"] == "unconfirmed", _said(result.verification)
    assert "a cut lead, or one that was missed" in _said(result.verification)
    assert name in _said(result.verification)


def test_a_cut_package_that_counts_its_leads_without_a_gap(tmp_path, no_drc):
    """KiCad's SSO-8 is another size, and its SSO-8-7 is this one."""
    path = _stock("Package_SO:SSO-8-7_6.4x9.7mm_P2.54mm")
    verdict = _build(_read_from(path, "SSO-8-7", (6.4, 9.7)), tmp_path).verification
    assert verdict["status"] == "unconfirmed", _said(verdict)
    assert path.stem in _said(verdict)


def test_a_name_that_counts_the_leads_finds_kicads_footprint(tmp_path, no_drc):
    name, _, body = CUT[0]
    result = _build(_read_from(_stock(f"Package_SO:{name}"), "SOIC-7", body), tmp_path)
    assert result.verification["status"] == "confirmed", _said(result.verification)
    assert result.verification["reference"]["name"] == f"Package_SO:{name}"


@pytest.mark.parametrize("change", ["a pin without a land", "another lead moved"])
def test_a_cut_lead_excuses_nothing_else(tmp_path, change):
    name = CUT[0][0]
    root = sexpr.loads(_stock(f"Package_SO:{name}").read_text())
    pins = {n: f"P{n}" for n in numbers(root)}
    if change == "a pin without a land":
        pins["7"] = "P7"
    else:
        at = sexpr.first(next(p for p in _pads(root) if str(p[1]) == "6"), "at")
        at[2] = float(at[2]) + 0.9
    verdict = _verdict(tmp_path, root, "SOIC-8_3.9x4.9mm_P1.27mm", pins=pins)
    assert verdict["status"] == "contradicted", _said(verdict)


@pytest.mark.parametrize(("name", "family", "body"), [
    ("DFN-8-1EP_2x2mm_P0.5mm_EP0.9x1.7mm", "DFN-8", (2, 2)),
    ("WDFN-8-1EP_2x2mm_P0.5mm_EP0.8x1.2mm", "WDFN-8", (2, 2))])
def test_a_small_exposed_pad_is_no_ninth_lead(tmp_path, no_drc, name, family, body):
    e = _read_from(_stock(f"Package_DFN_QFN:{name}"), family, body, pin_count=8)
    slug = next(p for p in e.pads if p.number == "9")
    e = FootprintExtraction.model_validate({
        **e.model_dump(), "pads": [p.model_dump() for p in e.pads if p is not slug],
        "pins": [p.model_dump() for p in e.pins if p.number != "9"],
        "exposed_pad": {"number": "9", "size_mm": slug.size_mm, "position_mm": [0, 0]}})
    verdict = _build(e, tmp_path).verification
    assert "count them" not in _said(verdict)
    assert verdict["status"] == "confirmed", _said(verdict)


MOSFET = {"1": "S", "2": "S", "3": "S", "4": "G", "5": "D"}
EIGHT = {**MOSFET, "6": "D", "7": "D", "8": "D"}


@pytest.mark.parametrize("names", [MOSFET, EIGHT])
def test_kicad_numbers_a_vsonp_by_terminal(tmp_path, no_drc, names):
    """CSD18540Q5B: pins 1 to 3 are the source, and KiCad calls all three 1."""
    path = _stock("Package_SO:PowerPAK_SO-8_Single")
    e = _named(_read_from(path, "VSONP-8", (5.0, 6.0), pin_count=len(names)), names)
    result = _build(e, tmp_path)
    assert result.ok, result.error
    assert result.verification["status"] == "unconfirmed"
    assert "numbers the terminals and not the leads: 1, 2, 3 are 1" in _said(result.verification)


@pytest.mark.parametrize("names", [MOSFET, {n: f"P{n}" for n in MOSFET}])
@pytest.mark.parametrize("change", [{"3": "4", "4": "3"},
                                    {"1": "4", "4": "1", "2": "3", "3": "2"}])
def test_a_gate_among_the_sources_is_no_question(tmp_path, names, change):
    path = _stock("Package_SO:PowerPAK_SO-8_Single")
    root = sexpr.loads(path.read_text())
    for pad in _pads(root):
        pad[1] = change.get(str(pad[1]), str(pad[1]))
    verdict = _verdict(tmp_path, root, "VSONP-8", pins=names,
                       extraction=_read_from(path, "VSONP-8", (5.0, 6.0)))
    assert verdict["status"] == "contradicted", _said(verdict)


def test_one_number_on_two_leads_is_a_short(tmp_path):
    """Only one piece of copper can be several leads."""
    path = _stock("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
    root = sexpr.loads(path.read_text())
    for pad in _pads(root):
        pad[1] = "1" if str(pad[1]) == "2" else str(pad[1])
    assert _verdict(tmp_path, root, path.stem)["status"] == "contradicted"


@pytest.mark.parametrize(("lib_id", "family", "body"), [
    ("Package_SO:PowerPAK_SO-8_Single", "PowerPAK SO-8", (4.9, 5.89)),
    (f"{SMD}:TDSON-8-1", "PG-TDSON-8", (5.15, 5.9)), (f"{SMD}:LFPAK56", "LFPAK56", (5.0, 6.4)),
    ("Package_SO:Vishay_PowerPAK_1212-8_Single", "PowerPAK 1212-8", (3.05, 3.05))])
def test_eight_leads_on_five_lands_are_confirmed(tmp_path, no_drc, lib_id, family, body):
    e = _named(_read_from(_stock(lib_id), family, body, pin_count=8), EIGHT)
    verdict = _build(e, tmp_path).verification
    assert verdict["status"] == "confirmed", _said(verdict)
    assert verdict["reference"]["name"] == lib_id
    assert "count them" not in _said(verdict)


# --- diodes ------------------------------------------------------------------------------

@pytest.mark.parametrize(("lib_id", "family", "body"), [
    ("Diode_SMD:D_SMA", "SMA", (2.6, 4.3)), ("Diode_SMD:D_SOD-123", "SOD-123", (1.6, 2.7))])
@pytest.mark.parametrize(("one", "two", "status"), [
    ("1", "2", "unconfirmed"), ("PIN1", "PIN2", "unconfirmed"), ("+", "-", "confirmed"),
    ("-", "+", "confirmed"), ("A", "K", "confirmed"), ("Cathode", "Anode", "confirmed")])
def test_a_cathode_that_was_only_assumed_is_not_confirmed(
        tmp_path, no_drc, lib_id, family, body, one, two, status):
    e = _named(_read_from(_stock(lib_id), family, body), {"1": one, "2": two})
    verdict = _build(e, tmp_path).verification
    assert verdict["status"] == status, _said(verdict)
    assert ("which pin is the cathode" in _said(verdict)) is (status == "unconfirmed")
    assert "wrong way round" not in _said(verdict)


@pytest.mark.parametrize(("ends", "status"), [
    (("-", "+"), "confirmed"), (("CATHODE", "ANODE"), "confirmed"), (("K", "A"), "confirmed"),
    (("+", "-"), "not confirmed"), (("ANODE", "CATHODE"), "not confirmed")])
def test_a_diodes_pads_may_be_named_by_polarity(tmp_path, ends, status):
    """KiCad's pad 1 is the cathode."""
    root = sexpr.loads(_stock("Diode_SMD:D_SOD-123").read_text())
    for pad in _pads(root):
        pad[1] = ends[int(str(pad[1])) - 1]
    verdict = _verdict(tmp_path, root, "SOD-123")
    assert (verdict["status"] == "confirmed") is (status == "confirmed"), _said(verdict)


def test_plus_and_minus_on_a_chip_are_a_question(tmp_path):
    """Pad 1 is the + of a capacitor and the - of an LED."""
    root = sexpr.loads(_stock("Capacitor_SMD:C_0603_1608Metric").read_text())
    for pad in _pads(root):
        pad[1] = {"1": "-", "2": "+"}[str(pad[1])]
    verdict = _verdict(tmp_path, root, "0603")
    assert verdict["status"] == "unconfirmed"
    assert "which end is which" in _said(verdict)


def test_a_chip_with_plus_and_minus_and_no_mark_is_not_confirmed(tmp_path, no_drc):
    """It may be an LED or a tantalum, and the builder draws neither mark."""
    e = _named(_read_from(_stock("LED_SMD:LED_0603_1608Metric"), "0603", (0.8, 1.6)),
               {"1": "+", "2": "-"})
    verdict = _build(e, tmp_path).verification
    assert verdict["status"] == "unconfirmed"
    assert "no polarity mark is drawn" in _said(verdict)


@pytest.mark.parametrize("family", ["LED 0603", "LED", "LED_0603"])
@pytest.mark.parametrize("ends", [("+", "-"), ("-", "+"), ("A", "K"), ("K", "A")])
def test_a_leds_mark_is_at_its_minus(tmp_path, no_drc, family, ends):
    """The builder marks the cathode, and the check must not say it is the wrong end."""
    e = _named(_read_from(_stock("LED_SMD:LED_0603_1608Metric"), family, (0.8, 1.6)),
               dict(zip("12", ends, strict=True)))
    result = _build(e, tmp_path)
    assert "wrong way round" not in _said(result.verification) + " ".join(result.warnings)


@pytest.mark.parametrize("ends", [("+", "-"), ("-", "+")])
def test_a_tantalums_mark_is_at_its_plus(tmp_path, no_drc, ends):
    path = _stock("Capacitor_Tantalum_SMD:CP_EIA-3528-21_Kemet-B")
    e = _named(_read_from(path, "CASE B (3528-21)", (2.8, 3.5)), dict(zip("12", ends, strict=True)))
    result = _build(e, tmp_path)
    assert "wrong way round" not in _said(result.verification) + " ".join(result.warnings)


# --- what the builder and the extractor were unsure of -------------------------------------

@pytest.mark.parametrize(("status", "source", "held"), [
    ("confirmed", "kicad_builtin", ["cathode"]), ("confirmed", "lcsc", ["cathode", "clockwise"]),
    ("unconfirmed", None, ["cathode", "clockwise"])])
def test_what_the_builder_assumed_is_held_against_the_verdict(status, source, held):
    """KiCad's footprint has each number in the same place, so it settles the direction."""
    result = GeneratePartResult(ok=True, part_number="X", source="extraction")
    result.verification = {"status": status, "reasons": [], "reference": {"source": source}}
    issues = [{"kind": "polarity_assumed", "severity": "warning", "detail": "cathode"},
              {"kind": "clockwise", "severity": "warning", "detail": "clockwise"},
              {"kind": "turned", "severity": "warning", "detail": "turned"}]
    assert generate_part_build._build_doubts(result, issues) == held


@pytest.mark.parametrize(("width", "body"), [
    (1.95, (3.9, 4.9)), (0.9, (3.9, 4.9)), (1.95, (5.3, 5.3))])
def test_the_catalog_has_every_open_question(tmp_path, no_drc, width, body):
    """The next user of the library reads the verdict and not the warnings."""
    e = _read_from(_stock("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"), "SOIC-8", body)
    for p in e.pads:
        p.size_mm[0] = width
    why = "the checkpoint was made for another order code"
    result = _build(e, tmp_path / "out", review_reasons=[why], library_dir=tmp_path / "lib")
    if body == (5.3, 5.3):              # refused, and not registered
        assert result.verification["status"] == "contradicted"
        assert why not in result.verification["reasons"] and not result.ok
        return
    assert result.verification["status"] == "unconfirmed"
    assert result.verification["reasons"][0] == why
    assert why in (tmp_path / "lib" / "catalog.json").read_text()


# --- what only the pads say --------------------------------------------------------------

def _dip_reading(pins: int, body: tuple[float, float] | None) -> FootprintExtraction:
    return FootprintExtraction.model_validate({
        "part_number": "ZZ1234", "package_family": "PDIP", "pin_count": pins, "pitch_mm": 2.54,
        "body_mm": {"width": body[0], "length": body[1]} if body else None, "pads": []})


@pytest.mark.parametrize(("name", "body", "status", "word"), [
    ("DIP-8_W7.62mm", (6.35, 9.27), "confirmed", ""),
    ("DIP-8_W7.62mm", (7.9, 9.27), "confirmed", ""),      # the overall width, printed as body
    ("DIP-8_W10.16mm", (6.35, 9.27), "unconfirmed", "at 7.62 mm"),
    ("DIP-8_W7.62mm", (13.7, 9.27), "unconfirmed", "does not fit between rows"),
    ("DIP-28_W7.62mm", (13.7, 35.56), "contradicted", "DIP-28_W15.24mm"),
    ("DIP-8_W7.62mm", None, "unconfirmed", "only the pads"),
])
def test_a_dips_rows_are_checked_against_its_body(tmp_path, name, body, status, word):
    pins = int(re.match(r"DIP-(\d+)", name).group(1))
    verdict = _verdict(tmp_path, _stock(f"Package_DIP:{name}").read_text(), f"DIP-{pins}",
                       extraction=_dip_reading(pins, body))
    assert verdict["status"] == status, _said(verdict)
    assert word in _said(verdict)


@pytest.mark.parametrize(("name", "body", "status"), [
    ("DIP-8_W7.62mm", (6.35, 9.81), "confirmed"), ("DIP-8_W7.62mm", (7.87, 9.81), "confirmed"),
    ("DIP-14_W7.62mm", (6.35, 19.3), "confirmed"), ("DIP-16_W7.62mm", (6.35, 19.3), "confirmed"),
    ("DIP-24_W15.24mm", (13.7, 31.9), "confirmed"), ("DIP-28_W15.24mm", (13.7, 36.6), "confirmed"),
    ("DIP-40_W15.24mm", (13.7, 52.1), "confirmed"),
    # another part: a length for more pins, a body for other rows, or lying across
    ("DIP-14_W7.62mm", (6.35, 24.9), "unconfirmed"),
    ("DIP-24_W15.24mm", (6.35, 31.9), "unconfirmed"),
    ("DIP-16_W7.62mm", (10.5, 19.3), "unconfirmed")])
def test_a_dips_length_is_its_vendors(tmp_path, no_drc, name, body, status):
    """KiCad draws it from the pin count; only the width has to fit the rows."""
    family = "P" + name.split("_")[0]
    verdict = _build(_read_from(_stock(f"Package_DIP:{name}"), family, body), tmp_path).verification
    assert verdict["status"] == status, _said(verdict)


@pytest.mark.parametrize("name", ["TSSOP-16_L5.0-W4.4-P0.65-LS6.4-BL-EP",
                                  "TSSOP-16_L5.0-W4.4-P0.65-LS6.4-BL"])
def test_an_easyeda_name_does_not_decide_about_the_exposed_pad(tmp_path, name):
    """The part has the pad; the name says so, or says nothing."""
    text = _stock("Package_SO:TSSOP-16-1EP_4.4x5mm_P0.65mm").read_text()
    verdict = _verdict(tmp_path, text, name)
    assert verdict["status"] == "confirmed", _said(verdict)
    assert "-1EP" in verdict["reference"]["name"]


def test_an_exposed_pad_a_name_promises_must_be_there(tmp_path):
    text = _stock("Package_SO:TSSOP-16_4.4x5mm_P0.65mm").read_text()
    verdict = _verdict(tmp_path, text, "TSSOP-16_L5.0-W4.4-P0.65-LS6.4-BL-EP")
    assert verdict["status"] != "confirmed"


@pytest.mark.parametrize(("side", "status"), [(3.1, "confirmed"), (2.8, "confirmed"),
                                              (2.0, "unconfirmed"), (1.2, "unconfirmed")])
def test_an_exposed_pad_of_another_size_is_always_named(tmp_path, side, status):
    root = sexpr.loads(
        _stock("Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.1x3.1mm").read_text())
    pad = next(p for p in sexpr.find_all(root, "pad") if str(p[1]) == "33")
    sexpr.first(pad, "size")[1:] = [side, side]
    verdict = _verdict(tmp_path, root, "QFN-32-1EP_5x5mm_P0.5mm_EP3.1x3.1mm")
    assert verdict["status"] == status, _said(verdict)
    if side < 3:
        assert f"the exposed pad is {side:g} x {side:g} mm here" in _said(verdict)


# --- numbers and names ------------------------------------------------------------------

def _ball_grid(numbered: bool) -> list:
    """KiCad's WLCSP-16 with its balls named A1..D4, or counted 1..16."""
    root = sexpr.loads(_stock("Package_CSP:WLCSP-16_1.409x1.409mm_Layout4x4_P0.35mm").read_text())
    for pad in sexpr.find_all(root, "pad"):
        if numbered and re.fullmatch(r"[A-D][1-4]", str(pad[1])):
            pad[1] = str(4 * "ABCD".index(str(pad[1])[0]) + int(str(pad[1])[1]))
    return root


def test_balls_counted_and_balls_named_cannot_be_compared(tmp_path):
    name = "WLCSP-16_1.409x1.409mm_Layout4x4_P0.35mm"
    assert _verdict(tmp_path, _ball_grid(False), name)["status"] == "confirmed"
    verdict = _verdict(tmp_path, _ball_grid(True), name)
    assert verdict["status"] == "unconfirmed"
    assert "names its pads A1, A2, B1" in _said(verdict)


@pytest.mark.parametrize(("k", "status"), [("1", "confirmed"), ("2", "unconfirmed")])
def test_a_diodes_mark_is_at_its_cathode(tmp_path, k, status):
    pins = {k: "K", "2" if k == "1" else "1": "A"}
    verdict = _verdict(tmp_path, _stock("Diode_SMD:D_SOD-123").read_text(), "SOD-123",
                       pins=pins)
    assert verdict["status"] == status, _said(verdict)
    assert ("the wrong way round" in _said(verdict)) is (status == "unconfirmed")


@pytest.mark.parametrize(("names", "status"), [
    ({"1": "K", "2": "A"}, "confirmed"), ({"1": "C", "2": "A"}, "confirmed"),
    ({"1": "A", "2": "K"}, "not confirmed")])
def test_pads_named_k_and_a_are_kicads_1_and_2(tmp_path, names, status):
    root = sexpr.loads(_stock("Diode_SMD:D_SOD-123").read_text())
    for pad in sexpr.find_all(root, "pad"):
        pad[1] = names.get(str(pad[1]), str(pad[1]))
    verdict = _verdict(tmp_path, root, "SOD-123")
    assert (verdict["status"] == "confirmed") is (status == "confirmed"), _said(verdict)


def test_a_to92s_is_not_a_to92(tmp_path):
    """Its holes are a TO-92's, and its body is a third as deep."""
    text = _stock(f"{THT}:TO-92S").read_text()
    assert _verdict(tmp_path, text, "TO-92S")["status"] == "confirmed"
    assert _verdict(tmp_path, text, "TO-92")["status"] != "confirmed"


@pytest.mark.parametrize("lib_id", [
    "Package_CSP:Analog_LFCSP-8-1EP_3x3mm_P0.5mm_EP1.53x1.85mm",
    "Package_LGA:LGA-16_3x3mm_P0.5mm_LayoutBorder3x5y",
    f"{SMD}:SOT-223", f"{SMD}:SOT-89-5", "Package_CSP:ST_WLCSP-64_Die435"])
def test_a_rarer_footprint_of_kicads_is_not_contradicted(tmp_path, lib_id):
    path = _stock(lib_id)
    verdict = _verdict(tmp_path, path.read_text(), path.stem)
    assert verdict["status"] != "contradicted", _said(verdict)
