"""The verdict on a finished part: confirmed, unconfirmed or contradicted (#575)."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from silkroute.parts.extraction import generate_part_checks as checks
from silkroute.parts.extraction.consistency import Issue
from silkroute.parts.extraction.generate_part_result import GeneratePartResult
from silkroute.parts.extraction.models import FootprintExtraction, Pad, Pin
from silkroute.parts.extraction.part_verification import judge_part
from silkroute.parts.footprints.package_reference import footprint_roots

from tests._footprint_text import SMD, SOIC8, dip8, dual_row, pad, soic8, symbol, write

FLIP = {1: "8", 8: "1", 2: "7", 7: "2", 3: "6", 6: "3", 4: "5", 5: "4"}
EIGHT = [str(i) for i in range(1, 9)]
QFN8 = "DFN-8-1EP_3x3mm_P0.65mm_EP1.5x2.4mm"


def _dfn(ep: str = "9", **change: object) -> str:
    args = {"pins": 8, "pitch": 0.65, "span": 2.9, "land": (0.6, 0.3), "body": (3, 3),
            "more": (pad(ep, 0, 0, 1.5, 2.4),) if ep else (), **change}
    return dual_row(QFN8, **args)


@pytest.fixture(autouse=True)
def library(tmp_path, monkeypatch) -> Path:
    """The only KiCad libraries these tests see. No DRC: it has its own tests."""
    root = tmp_path / "stock"
    write(root / "Package_SO.pretty" / f"{SOIC8}.kicad_mod", soic8())
    write(root / "Package_DFN_QFN.pretty" / f"{QFN8}.kicad_mod", _dfn())
    write(root / "Package_DIP.pretty" / "DIP-8_W7.62mm.kicad_mod", dip8())
    monkeypatch.setattr("silkroute.parts.footprints.package_reference.footprint_roots",
                        lambda: [root])
    monkeypatch.setattr("silkroute.parts.footprints.run_drc",
                        lambda _p: (_ for _ in ()).throw(FileNotFoundError("no kicad-cli")))
    return root


def _extraction(family: str = "SOIC-8", *, pins: int = 8, pitch: float = 1.27,
                body: tuple[float, float] = (3.9, 4.9), **more: object) -> FootprintExtraction:
    return FootprintExtraction.model_validate({
        "part_number": "ZZ1234", "package_family": family, "pin_count": pins,
        "pitch_mm": pitch, "body_mm": {"width": body[0], "length": body[1]},
        "pads": [], "source_page": 7, **more})


def _verify(tmp_path: Path, text: str, *, pins: list[str] | None = None,
            extraction: FootprintExtraction | None = None, types: dict | None = None,
            package_lookup: bool = True, trusted: bool = False,
            reference: tuple | None = None) -> GeneratePartResult:
    result = GeneratePartResult(
        ok=True, part_number="ZZ1234", source="extracted",
        kicad_mod_path=write(tmp_path / "out" / "part.kicad_mod", text),
        kicad_sym_path=symbol(tmp_path / "out" / "part.kicad_sym", pins or EIGHT, types=types))
    with patch.object(checks, "_resolve_reference_footprint",
                      return_value=reference or (None, None, ["not looked up"], None)):
        checks.verify_part(result, extraction, tmp_path / "out", manufacturer=None,
                           fidelity_reference={"kicad_builtin": package_lookup},
                           trusted_source=trusted)
    return result


def _status(result: GeneratePartResult) -> str:
    return result.verification["status"]


# --- confirmed -------------------------------------------------------------------------

def test_a_good_part_is_confirmed_against_the_package(tmp_path):
    result = _verify(tmp_path, soic8(), extraction=_extraction())
    assert _status(result) == "confirmed"
    assert result.ok and result.error is None
    assert result.verification["reference"]["name"] == f"Package_SO:{SOIC8}"
    assert result.verification["reference"]["level"] == "package"
    said = " ".join(result.verification["reasons"])
    assert "pin names" in said and "page 7" in said


def test_another_density_level_is_still_confirmed(tmp_path):
    result = _verify(tmp_path, soic8(land=(1.7, 0.5), span=5.25), extraction=_extraction())
    assert _status(result) == "confirmed"


def test_an_adopted_footprint_is_looked_up_by_its_name(tmp_path):
    result = _verify(tmp_path, soic8("SOIC-8_L4.9-W3.9-P1.27-LS6.0-BL"))
    assert _status(result) == "confirmed"


# --- contradicted ----------------------------------------------------------------------

@pytest.mark.parametrize(("change", "word"), [
    ({"numbers": {1: "2", 2: "1"}}, "WRONG PIN MAP"),
    ({"numbers": FLIP}, "MIRRORED"),
    ({"leave_out": frozenset({3})}, "3"),
    ({"layers": '"B.Cu" "B.Mask" "B.Paste"'}, "copper_side"),
    ({"layers": '"F.Cu" "F.Paste"'}, "solder_mask"),
    ({"body_dx": 1.0}, "body_offset"),
    ({"pitch": 1.0}, "pitch"),
    ({"span": 7.7}, "land_overlap"),
    ({"angle": 90}, "pad_size"),
])
def test_dangerous_footprints_are_contradicted(tmp_path, change, word):
    result = _verify(tmp_path, soic8(**change), extraction=_extraction())
    assert _status(result) == "contradicted"
    assert word in " ".join(result.verification["reasons"])
    assert not result.ok
    assert result.verification["reasons"][0] in result.error
    # the files stay to be looked at
    assert result.kicad_mod_path.is_file() and result.kicad_sym_path.is_file()


def test_the_same_holds_without_an_extraction(tmp_path):
    assert _status(_verify(tmp_path, soic8(numbers=FLIP))) == "contradicted"


def test_a_halved_drill_is_contradicted(tmp_path):
    e = _extraction("PDIP-8", pitch=2.54, body=(6.35, 9.27))
    assert _status(_verify(tmp_path, dip8(), extraction=e)) == "confirmed"
    result = _verify(tmp_path, dip8(drill=0.4), extraction=e)
    assert _status(result) == "contradicted"
    assert "drill" in result.error


def test_a_shifted_through_hole_row_is_not_confirmed(tmp_path):
    """Longer toes move a surface-mount row; holes have to meet the leads."""
    e = _extraction("PDIP-8", pitch=2.54, body=(6.35, 9.27))
    result = _verify(tmp_path, dip8(span=8.0), extraction=e)
    assert _status(result) == "unconfirmed"
    assert "row_span" in " ".join(result.verification["reasons"])


def test_symbol_pin_without_a_pad(tmp_path):
    result = _verify(tmp_path, soic8(), pins=[*EIGHT, "9"], extraction=_extraction())
    assert _status(result) == "contradicted"
    assert "9 (P9)" in result.error


# --- the exposed pad ----------------------------------------------------------------------

def _dfn_extraction() -> FootprintExtraction:
    return _extraction("DFN-8", pitch=0.65, body=(3, 3),
                       exposed_pad={"size_mm": [1.5, 2.4], "position_mm": [0, 0]})


def test_renumbered_exposed_pad(tmp_path):
    good = _verify(tmp_path, _dfn(), pins=[*EIGHT, "9"], extraction=_dfn_extraction())
    assert _status(good) == "confirmed"
    # the symbol still says 9
    lost = _verify(tmp_path, _dfn("EP"), pins=[*EIGHT, "9"], extraction=_dfn_extraction())
    assert _status(lost) == "contradicted"
    # the pad has another pin's number
    shorted = _verify(tmp_path, _dfn("1"), pins=EIGHT, extraction=_dfn_extraction())
    assert _status(shorted) == "contradicted"


def test_exposed_pad_called_ep_in_both_files_is_for_a_person(tmp_path):
    result = _verify(tmp_path, _dfn("EP"), pins=[*EIGHT, "EP"], extraction=_dfn_extraction())
    assert _status(result) == "unconfirmed"
    assert "exposed pad" in result.verification["reasons"][0]


def test_renumbered_exposed_pad_without_a_symbol_is_a_question(tmp_path):
    """A symbol that could not be built must not make the tab's number an error."""
    result = GeneratePartResult(
        ok=True, part_number="ZZ1234", source="extraction",
        kicad_mod_path=write(tmp_path / "out" / "part.kicad_mod", _dfn("EP")))
    verdict = judge_part(result, _dfn_extraction())
    assert verdict["status"] == "unconfirmed"
    assert any("number EP (9 there)" in r for r in verdict["reasons"])


@pytest.mark.parametrize("number", ["MP", "SH", "S1"])
def test_mounting_lands_are_not_counted_as_leads(tmp_path, number):
    text = soic8(more=(pad(number, 0, 4, 1.5, 1.5), pad(number, 0, -4, 1.5, 1.5)))
    result = _verify(tmp_path, text, extraction=_extraction())
    assert "leads: count them" not in " ".join(result.verification["reasons"])


def test_a_lost_lead_is_counted(tmp_path):
    result = _verify(tmp_path, soic8(leave_out=frozenset({3})), extraction=_extraction())
    assert "8 pins and the footprint 7 leads" in " ".join(result.verification["reasons"])


def test_exposed_pad_on_no_net_is_named(tmp_path):
    result = _verify(tmp_path, _dfn(), pins=EIGHT, extraction=_dfn_extraction())
    assert _status(result) == "unconfirmed"
    assert result.verification["reasons"][0].endswith("no net: 9")


# --- unconfirmed ---------------------------------------------------------------------------

def test_no_reference_is_unconfirmed_and_says_why(tmp_path):
    e = _extraction("SOIC-14", pins=14, body=(3.9, 8.7))
    text = dual_row("x", 14, 1.27, 4.95, (1.95, 0.6), (3.9, 8.7))
    result = _verify(tmp_path, text, pins=[str(i) for i in range(1, 15)], extraction=e)
    assert _status(result) == "unconfirmed" and result.ok
    assert "SOIC-14" in result.verification["reasons"][0]
    assert result.verification["reference"] is None


def test_kicads_library_can_be_left_out(tmp_path):
    result = _verify(tmp_path, soic8(numbers=FLIP), extraction=_extraction(),
                     package_lookup=False)
    assert _status(result) == "unconfirmed" and result.ok


def test_an_ambiguous_package_never_contradicts(tmp_path, library):
    write(library / "Package_SO.pretty" / "SOIC-8_3.9x5mm_P1.27mm.kicad_mod", soic8(span=7.7))
    result = _verify(tmp_path, soic8(numbers=FLIP), extraction=_extraction())
    assert _status(result) == "unconfirmed"
    assert "ambiguous" in " ".join(result.verification["reasons"])


def test_missing_no_connect_pin_is_only_named(tmp_path):
    result = _verify(tmp_path, soic8(), pins=[*EIGHT, "9"], types={"9": "no_connect"},
                     extraction=_extraction())
    assert _status(result) == "unconfirmed"
    assert "9 (P9)" in result.verification["reasons"][0]


def test_failing_its_own_checks_is_no_confirmation(tmp_path):
    result = _verify(tmp_path, soic8(more=(pad("", 0, 0, 0.5, 0.5, layers=SMD),
                                           pad("1", 2.475, -1.905, 0.5, 0.5))),
                     extraction=_extraction())
    assert _status(result) != "confirmed"


def _reading(**names: str) -> FootprintExtraction:
    """An SOIC-8 with all of its lands, as the extractor gives them. ``P8="VCC"`` names a
    pin."""
    at = [(-2.475, -1.905 + 1.27 * i) for i in range(4)]
    at += [(-x, -y) for x, y in at]
    e = _extraction()
    e.pads = [Pad(number=n, position_mm=list(xy), size_mm=[1.95, 0.6], shape="rect")
              for n, xy in zip(EIGHT, at, strict=True)]
    e.pins = [Pin(number=n, name=names.get(f"P{n}", f"P{n}"), function="passive") for n in EIGHT]
    return e


def test_a_placeholder_pin_is_no_pin_that_was_read(tmp_path):
    """The symbol builder names a pin that the table lacks by its number."""
    mod = write(tmp_path / "part.kicad_mod", soic8())
    sym = symbol(tmp_path / "part.kicad_sym", EIGHT)
    sym.write_text(sym.read_text().replace('(name "P8"', '(name "8"'))
    result = GeneratePartResult(ok=True, part_number="ZZ1234", source="extracted",
                                kicad_mod_path=mod, kicad_sym_path=sym)
    verdict = judge_part(result, _reading(P8=""))
    assert verdict["status"] == "unconfirmed"
    assert "no name for pads 8" in " ".join(verdict["reasons"])
    # a part whose table does say "8" is as it was read
    assert judge_part(result, _reading(P8="8"))["status"] == "confirmed"


@pytest.mark.parametrize(("source", "status"), [
    ("kicad_builtin", "confirmed"), ("lcsc", "unconfirmed")])
@pytest.mark.parametrize("kind", ["lost_lead", "exposed_pad_number", "extent", "a_kind_to_come"])
def test_a_doubt_about_the_reading_is_settled_by_kicad_alone(
        tmp_path, monkeypatch, kind, source, status):
    """A user's drawing may have been copied from the same page."""
    monkeypatch.setattr(
        "silkroute.parts.extraction.part_verification.check_extraction_consistency",
        lambda _e: [Issue(kind, "warning", "look at lead 3"),
                    Issue("joined_leads", "warning", "a repair")])
    result = _verify(tmp_path, soic8(), extraction=_reading(),
                     package_lookup=False, reference=_reference(tmp_path, soic8(), source))
    said = " ".join(result.verification["reasons"])
    assert _status(result) == status
    assert ("look at lead 3" in said) is (status == "unconfirmed") and "a repair" not in said


# --- a reference for the very part number ----------------------------------------------------

def _reference(tmp_path: Path, text: str, source: str, match: str = "exact",
               stem: str = SOIC8) -> tuple:
    return write(tmp_path / "ref" / f"{stem}.kicad_mod", text), source, [], match


def test_kicads_footprint_for_the_part_number_settles_it(tmp_path):
    ref = _reference(tmp_path, soic8(), "kicad_builtin")
    good = _verify(tmp_path, soic8(), extraction=_extraction(), reference=ref)
    assert _status(good) == "confirmed"
    assert good.verification["reference"]["level"] == "part"
    bad = _verify(tmp_path, soic8(numbers=FLIP), extraction=_extraction(), reference=ref)
    assert _status(bad) == "contradicted"
    assert bad.fidelity["status"] == "diffed" and bad.fidelity["fidelity"] == "mismatch"


def test_lcsc_alone_never_contradicts(tmp_path):
    """Its drawings are made by users. The package reference still decides."""
    ref = _reference(tmp_path, soic8(numbers=FLIP), "lcsc")
    result = _verify(tmp_path, soic8(), extraction=_extraction(), reference=ref)
    assert _status(result) == "unconfirmed" and result.ok
    assert "user-drawn" in result.verification["reasons"][0]


def test_a_number_sold_in_two_packages(tmp_path):
    """KiCad files the bare number under a DIP; the datasheet page is the SOIC."""
    e = _extraction()
    bare = _reference(tmp_path, dip8(), "kicad_builtin", "exact", "DIP-8_W7.62mm")
    result = _verify(tmp_path, soic8(), extraction=e, reference=bare)
    assert _status(result) == "unconfirmed" and result.ok
    assert "another package" in result.verification["reasons"][0]
    # an order code read through to its package letter leaves no such doubt
    full = _reference(tmp_path, dip8(), "kicad_builtin", "wildcard_full", "DIP-8_W7.62mm")
    assert _status(_verify(tmp_path, soic8(), extraction=e, reference=full)) == "contradicted"


def test_a_similar_part_number_is_no_reference(tmp_path):
    from silkroute.parts.footprints import FootprintArtifact
    art = FootprintArtifact(ok=True, source="kicad_builtin",
                            kicad_mod_path=write(tmp_path / "r.kicad_mod", soic8()),
                            raw_metadata={"match_quality": "inexact"})
    target = "silkroute.parts.footprints.kicad_builtin.KicadBuiltinBackend"
    with patch(f"{target}.available", return_value=(True, "")), \
            patch(f"{target}.fetch", return_value=art):
        path, _, tried, _ = checks._resolve_reference_footprint(
            "ZZ1234", tmp_path, manufacturer=None, fidelity_reference={"kicad_builtin": True})
    assert path is None
    assert "similar" in tried[0]


# --- trusted source, and never raising ------------------------------------------------------

def test_kicads_own_files_are_their_own_reference(tmp_path):
    result = _verify(tmp_path, soic8(numbers=FLIP), trusted=True)
    assert _status(result) == "confirmed"
    # but a symbol that does not fit its footprint is still said
    result = _verify(tmp_path, soic8(), pins=[*EIGHT, "9"], trusted=True)
    assert _status(result) == "unconfirmed" and result.ok


def test_a_caller_s_fidelity_and_compliance_are_kept(tmp_path):
    result = GeneratePartResult(
        ok=True, part_number="ZZ1234", source="lcsc",
        kicad_mod_path=write(tmp_path / "a.kicad_mod", soic8()),
        kicad_sym_path=symbol(tmp_path / "a.kicad_sym", EIGHT),
        fidelity={"status": "reference_is_source", "reference_source": "lcsc"},
        compliance={"ok": True, "checks": []})
    checks.verify_part(result, None, tmp_path, manufacturer=None,
                       fidelity_reference={"kicad_builtin": True})
    assert result.fidelity == {"status": "reference_is_source", "reference_source": "lcsc"}
    assert result.compliance == {"ok": True, "checks": []}
    assert _status(result) == "confirmed"


def test_missing_and_broken_files_do_not_raise(tmp_path):
    result = GeneratePartResult(ok=False, part_number="ZZ1234", source="extracted")
    checks.verify_part(result, None, tmp_path, manufacturer=None, fidelity_reference={})
    assert _status(result) == "unconfirmed"
    broken = _verify(tmp_path, "(not a footprint")
    assert _status(broken) == "unconfirmed"
    assert "did not finish" in broken.verification["reasons"][0]


def test_a_defect_in_the_check_is_marked_and_the_part_survives(tmp_path):
    with patch("silkroute.parts.extraction.part_verification.measure_package",
               side_effect=TypeError("boom")):
        result = _verify(tmp_path, soic8(), extraction=_extraction())
    assert result.ok and _status(result) == "unconfirmed"
    assert "TypeError" in str(result.verification["check_error"])
    assert any("TypeError" in w for w in result.warnings)


@pytest.mark.skipif(not footprint_roots(), reason="KiCad footprint libraries not installed")
@pytest.mark.parametrize("name", [
    "Package_QFP.pretty/LQFP-48_7x7mm_P0.5mm", "Package_TO_SOT_SMD.pretty/SOT-23-5",
    "Package_DIP.pretty/DIP-28_W7.62mm", "Package_TO_SOT_SMD.pretty/TO-252-2_TabPin1",
    "Package_DFN_QFN.pretty/QFN-32-1EP_5x5mm_P0.5mm_EP3.1x3.1mm_ThermalVias"])
def test_kicads_own_footprints_are_confirmed(tmp_path, monkeypatch, name):
    from silkroute.parts.footprints.parse import parse_kicad_mod
    monkeypatch.undo()
    monkeypatch.setattr("silkroute.parts.footprints.run_drc",
                        lambda _p: (_ for _ in ()).throw(FileNotFoundError("no kicad-cli")))
    path = footprint_roots()[0] / f"{name}.kicad_mod"
    if not path.is_file():
        pytest.skip(f"this KiCad has no {name}")
    numbers = list(dict.fromkeys(p.number for p in parse_kicad_mod(path).pads if p.number))
    assert _status(_verify(tmp_path, path.read_text(), pins=numbers)) == "confirmed"

