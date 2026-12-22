"""#576: ``generate_part`` asks the databases first, turns down what is not this
part, and says why each source it asked gave none. No network and no LLM: the
LCSC backend and the extractor are replaced."""
from __future__ import annotations

import json
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from silkroute.core import sexpr
from silkroute.parts.extraction import generate_part, generate_part_checks
from silkroute.parts.extraction.generate_part_build import _should_run_pinout_pass
from silkroute.parts.extraction.models import (
    BodyDimensions,
    FootprintExtraction,
    Pad,
    Pin,
)
from silkroute.parts.extraction.turned_part import turned_footprint
from silkroute.parts.footprints import FootprintArtifact, kicad_builtin

from .test_database_sources_576 import MOD, sym
from .test_generate_part_pinout_integration import _make_corpus_with_pdf, _patch_extract_footprint

NAMES = ("OUT1", "IN1-", "IN1+", "GND", "IN2+", "IN2-", "OUT2", "VCC")


def soic(part_number: str = "LM358", **kw) -> FootprintExtraction:
    return FootprintExtraction(**{
        "part_number": part_number, "package_family": "SOIC-8", "pin_count": 8,
        "body_mm": BodyDimensions(width=3.9, length=4.9, height=1.75), "pitch_mm": 1.27,
        "pads": [Pad(number=str(i), size_mm=[1.55, 0.6], shape="rect", position_mm=[
            -2.7 if i < 5 else 2.7, 1.27 * (i - 2.5 if i < 5 else 6.5 - i)])
            for i in range(1, 9)],
        "pins": [Pin(number=str(i), name=n, function="unclassified")
                 for i, n in enumerate(NAMES, 1)], **kw})


def broken(part_number: str = "LM358") -> FootprintExtraction:
    """Every pad on one point: no footprint can be built from it."""
    ext = soic(part_number)
    for p in ext.pads:
        p.position_mm = [0.0, 0.0]
    return ext


@pytest.fixture
def world(tmp_path):
    """The call's surroundings: an empty corpus, no LCSC match, no download."""
    lcsc = MagicMock()
    lcsc.available.return_value = (True, "ok")
    lcsc.fetch.return_value = FootprintArtifact(ok=False, source="lcsc", reason="no LCSC match")
    w = SimpleNamespace(tmp=tmp_path, corpus=tmp_path / "corpus", lcsc=lcsc, download=None)
    w.corpus.mkdir()

    def make(mpn="LM358DR", **kw):
        return generate_part(mpn, **{
            "out_dir": tmp_path / "out", "corpus_root": w.corpus, "allow_fetch": False,
            "allow_kicad_lib": False, "attach_3d": False, **kw})
    w.make = make

    def lcsc_has(mod=None, symbol=None, **meta):
        fp, sy = tmp_path / "C7950.kicad_mod", tmp_path / "C7950.kicad_sym"
        fp.write_text(mod or MOD.format(name="C7950"))
        sy.write_text(symbol or sym("LM358DR"))
        lcsc.fetch.return_value = FootprintArtifact(
            ok=True, source="lcsc", kicad_mod_path=fp, symbol_path=sy,
            raw_metadata={"lcsc_id": "C7950", "matched_model": "LM358DR",
                          "matched_name": "TI LM358DR", **meta})
        return lcsc.fetch.return_value
    w.lcsc_has = lcsc_has

    def checkpoint(name, ext, **more):
        folder = w.corpus / "extraction_checkpoints"
        folder.mkdir(exist_ok=True)
        path = folder / f"{name}.extraction.json"
        path.write_text(json.dumps({"ok": True, "extraction": ext.model_dump(), **more}))
        return path
    w.checkpoint = checkpoint
    with ExitStack() as stack:
        stack.enter_context(patch("silkroute.parts.footprints.LCSCBackend", return_value=lcsc))
        w.download = stack.enter_context(patch("silkroute.parts.datasheets.fetch_datasheet"))
        w.download.return_value = SimpleNamespace(ok=False, path=None, error="HTTP 404")
        yield w


@pytest.fixture
def verdict(monkeypatch):
    """Make ``verify_part`` contradict the sources named in the returned set."""
    against: set[str] = set()

    def verify(result, _extraction, _out, **_kw):
        bad = result.source in against
        result.verification = {"status": "contradicted" if bad else "unconfirmed",
                               "reasons": ["pin 1 has no pad"] if bad else [],
                               "reference": None}
        if bad:
            result.ok, result.error = False, "contradicted: pin 1 has no pad"
    monkeypatch.setattr(generate_part_checks, "verify_part", verify)
    return against


def _extracts(ext, **more):
    """The first pass reads ``ext``; the second is never needed."""
    return _patch_extract_footprint(ext, **more)


# --- the order --------------------------------------------------------------------------

def test_a_checkpoint_comes_before_lcsc(world):
    world.checkpoint("LM358DR", soic())
    world.lcsc_has()
    assert world.make().source == "checkpoint"
    world.lcsc.fetch.assert_not_called()


def test_lcsc_comes_before_a_paid_extraction(world):
    _make_corpus_with_pdf(world.corpus, "LM358DR", "LM358DR")
    world.lcsc_has()
    with _extracts(soic()) as extractor:
        res = world.make()
    assert res.ok and res.source == "lcsc", res.error
    extractor.assert_not_called()
    assert any("community drawings, not the manufacturer's" in w for w in res.warnings)
    assert res.estimated_cost_usd == 0


def test_the_kicad_library_comes_before_ul_dir_and_a_bundle_before_both(
        world, monkeypatch):
    root = world.tmp / "kicad"
    lib, pretty = root / "symbols" / "Amp.kicad_symdir", root / "footprints" / "P.pretty"
    lib.mkdir(parents=True)
    pretty.mkdir(parents=True)
    (lib / "LM358D.kicad_sym").write_text(sym("LM358D", "P:SOIC"))
    (pretty / "SOIC.kicad_mod").write_text(MOD.format(name="SOIC"))
    monkeypatch.setattr(kicad_builtin, "_symbol_roots", lambda: [root / "symbols"])
    monkeypatch.delenv("KICAD_FOOTPRINT_DIR", raising=False)
    exports = world.tmp / "exports" / "ul_LM358DR"
    exports.mkdir(parents=True)
    (exports / "X.kicad_mod").write_text(MOD.format(name="X"))
    asked = {"ul_dir": exports.parent, "allow_kicad_lib": True}
    assert world.make(**asked).source == "kicad_builtin"
    assert world.make(**asked, ul_bundle=exports).source == "ultralibrarian"
    assert world.make(**{**asked, "allow_kicad_lib": False}).source == "ultralibrarian"


# --- a source that fails is recorded and the next one is asked ---------------------------------

def test_a_checkpoint_that_does_not_build_falls_through(world):
    world.checkpoint("LM358DR", broken())
    world.lcsc_has()
    res = world.make()
    assert res.ok and res.source == "lcsc"
    assert any(w.startswith("tier-1 (checkpoint) gave no part: footprint build failed")
               for w in res.warnings), res.warnings


def test_a_failed_extraction_falls_through_and_its_cost_is_kept(world, tmp_path):
    _make_corpus_with_pdf(world.corpus, "LM358DR", "LM358DR")
    fetched = tmp_path / "fetched.pdf"
    fetched.write_bytes(b"another edition")
    world.download.return_value = SimpleNamespace(ok=True, path=fetched, error=None)
    with _extracts(broken(), input_tokens=1000) as extractor:
        good = SimpleNamespace(**vars(extractor.return_value))
        good.extraction = soic()
        good.to_dict = extractor.return_value.to_dict
        extractor.side_effect = [extractor.return_value, good]
        res = world.make(allow_fetch=True)
    assert res.ok and res.source == "fetched_pdf", res.error
    assert res.input_tokens == 2000
    assert any(w.startswith("tier-2 (local PDF) gave no part") for w in res.warnings)
    assert any(w.startswith("tier-4 (LCSC) gave no part: LCSC fetch failed")
               for w in res.warnings)


def test_the_same_pdf_is_not_paid_for_twice(world):
    pdf = _make_corpus_with_pdf(world.corpus, "LM358DR", "LM358DR")
    world.download.return_value = SimpleNamespace(ok=True, path=pdf, error=None)
    with _extracts(broken()) as extractor:
        res = world.make(allow_fetch=True)
    assert not res.ok
    assert extractor.call_count == 1
    assert "not extracted twice" in res.error


def test_every_reason_is_in_the_error(world):
    res = world.make("XQ12345", allow_fetch=True, ul_dir=world.tmp)
    assert not res.ok
    for tier in ("tier-1.5", "tier-3.5", "tier-4", "tier-3 ", "tier-5"):
        assert tier in res.error, res.error


# --- what is wrong with LCSC's part ----------------------------------------------------------

@pytest.fixture
def pdf(world):
    return _make_corpus_with_pdf(world.corpus, "LM358DR", "LM358DR")


BAD_MOD = MOD.format(name="B").replace("(at 1 0)", "(at -0.8 0)")   # overlapping pads


def test_a_broken_lcsc_footprint_waits_for_the_datasheet(world, pdf):
    world.lcsc_has(BAD_MOD)
    with _extracts(soic()):
        res = world.make()
    assert res.ok and res.source == "local_pdf", res.error
    assert any("tier-4 (LCSC) gave no part: its footprint has structural errors" in w
               for w in res.warnings), res.warnings


def test_a_broken_lcsc_footprint_is_better_than_nothing(world):
    world.lcsc_has(BAD_MOD)
    res = world.make()
    assert res.ok and res.source == "lcsc"
    assert any("do not order boards with it" in w for w in res.warnings)
    assert res.verification["status"] != "confirmed"


def test_half_a_part_does_not_end_the_search(world, pdf):
    world.lcsc_has().kicad_mod_path = None
    with _extracts(soic()):
        assert world.make().source == "local_pdf"


def test_a_contradicted_lcsc_part_is_not_served_and_no_witness(world, pdf, verdict):
    verdict.add("lcsc")
    world.lcsc_has()
    seen = []
    real = generate_part_checks.verify_part
    with _extracts(soic()), patch.object(
            generate_part_checks, "verify_part",
            side_effect=lambda r, *a, **k: (seen.append(k), real(r, *a, **k))):
        res = world.make(allow_fetch=True)
    assert res.source == "local_pdf"
    assert any("contradicted: pin 1 has no pad" in w for w in res.warnings)
    assert len(seen) > 1 and not any(k["fidelity_reference"]["lcsc"] for k in seen)


def _easyeda_soic(first: int) -> str:
    """An SOIC-8 lying down, as EasyEDA draws it: pin 1 at the bottom left when
    ``first`` is 1; pins 1 and 8 changed over when it is 8."""
    order = [first, *range(2, 8), 9 - first]
    pads = "".join(
        f' (pad "{n}" smd rect (at {1.27 * (i - 2.5 if i < 5 else 6.5 - i):g}'
        f' {2.6 if i < 5 else -2.6}) (size 0.6 1.6) (layers "F.Cu" "F.Mask" "F.Paste"))'
        for i, n in enumerate(order, 1))
    return f'(footprint "SOIC-8_L4.9-W3.9-P1.27-LS6.0-BL" (attr smd){pads})'


@pytest.mark.parametrize(("first", "ok"), [(1, True), (8, False)])
def test_a_drawing_that_is_only_turned_is_no_contradiction(world, first, ok):
    if not kicad_builtin.KicadBuiltinBackend().available()[0]:
        pytest.skip("KiCad's stock libraries are not installed")
    eight = sym("LM358DR").replace(
        ' (pin unspecified line (at -5 0 0) (length 2.54) (name "GND") (number "1"))',
        "".join(f' (pin passive line (at -5 {i} 0) (length 2.54) (name "P{i}") (number "{i}"))'
                for i in (1, *range(3, 9))))
    world.lcsc_has(_easyeda_soic(first), eight)
    res = world.make(allow_kicad_lib=True)
    assert res.ok is ok, res.error
    if ok:
        assert any("drawn turned" in r for r in res.verification["reasons"])
        assert res.verification["reference"]["level"] == "package"
        assert Path(res.kicad_mod_path).name == "C7950.kicad_mod"
    else:
        assert res.verification["status"] == "contradicted"


def test_turning_moves_pads_and_their_angle():
    text = MOD.format(name="X").replace("(at 1 0)", "(at 1 2 30)")
    root = sexpr.loads(turned_footprint(text, 90))
    ats = [sexpr.first(c, "at")[1:] for c in root if sexpr.tag_of(c) == "pad"]
    assert ats == [[0, 1, 90], [2, -1, 120]]


def test_files_that_are_not_there_are_a_miss(world):
    world.lcsc_has().kicad_mod_path.unlink()
    res = world.make()
    assert not res.ok and "is not on disk" in res.error


# --- registration -------------------------------------------------------------------------------

def test_a_contradicted_part_is_not_registered(world, verdict):
    verdict |= {"lcsc", "checkpoint"}
    world.lcsc_has()
    world.checkpoint("LM358DR", soic())
    shared = world.tmp / "shared"
    res = world.make(library_dir=shared)
    assert not res.ok
    assert res.verification["status"] == "contradicted"
    assert Path(res.kicad_mod_path).is_file()       # kept, to be looked at
    assert not list(shared.rglob("*")) if shared.exists() else True


def test_two_order_codes_are_two_catalog_entries_with_their_verdict(world, verdict):
    shared = world.tmp / "shared"
    for mpn in ("LM358DR", "LM358PWR"):
        world.checkpoint(mpn, soic("LM358"))
        assert world.make(mpn, library_dir=shared).ok
    parts = json.loads((shared / "catalog.json").read_text())["parts"]
    assert set(parts) == {"LM358DR", "LM358PWR"}
    assert parts["LM358DR"]["verification"]["status"] == "unconfirmed"


# --- checkpoints ----------------------------------------------------------------------------------

def test_the_requested_number_wins_over_the_name_inside(world):
    world.checkpoint("a_dip", soic("LM358DR", package_family="PDIP-8"),
                     requested_part_number="LM358P")
    mine = world.checkpoint("z_soic", soic("LM358"), requested_part_number="LM358DR")
    res = world.make()
    assert res.checkpoint_path == mine
    assert not any("only by the number in its extraction" in w for w in res.warnings)


def test_a_match_on_the_name_inside_is_said(world):
    world.checkpoint("LM358DR", soic("LM358"), requested_part_number="LM358DR")
    res = world.make("LM358")
    assert res.ok
    said = [w for w in res.warnings if "only by the number in its extraction" in w]
    assert len(said) == 1
    assert "made for 'LM358DR'" in said[0] and "SOIC-8" in said[0]


@pytest.mark.parametrize(("asked", "status"), [("LM358DR", "confirmed"), ("LM358", "unconfirmed")])
def test_a_match_on_the_name_inside_is_never_confirmed(world, monkeypatch, asked, status):
    """Nor may the next user of the shared library read that it was."""
    def confirm(result, *_a, **_kw):
        result.verification = {"status": "confirmed", "reasons": [], "reference": None}
    monkeypatch.setattr(generate_part_checks, "verify_part", confirm)
    world.checkpoint("LM358DR", soic("LM358"), requested_part_number="LM358DR",
                     variant={"family": "SOIC", "code": "D", "pins": 8, "page": 1, "row": ""})
    shared = world.tmp / "shared"
    res = world.make(asked, library_dir=shared)
    assert res.verification["status"] == status
    entry = json.loads((shared / "catalog.json").read_text())["parts"][asked]
    assert entry["verification"]["status"] == status
    if asked == "LM358":
        assert "only by the number" in entry["verification"]["reasons"][0]
        assert not any("order table" in w for w in res.warnings)


def test_an_extraction_is_filed_under_the_request_with_its_verdict(world, pdf, verdict):
    verdict.add("local_pdf")
    with _extracts(soic("LM358")):
        assert not world.make().ok
    saved = json.loads((world.corpus / "extraction_checkpoints"
                        / "LM358DR.extraction.json").read_text())
    assert saved["requested_part_number"] == "LM358DR"
    assert saved["verification"]["status"] == "contradicted"
    # The next call does not serve it, whatever today's check would say.
    verdict.clear()
    res = world.make(allow_extract=False)
    assert not res.ok and "is not used: the part built from it was contradicted" in res.error


# --- what the extractor was unsure about ------------------------------------------------

def test_notes_and_low_confidence_reach_the_warnings(world, verdict):
    world.checkpoint(
        "LM358DR", soic(notes="PACKAGE MISMATCH WARNING: the drawing is a TSSOP",
                        overall_confidence="low"),
        review_reasons=["two packages on page 3"])
    said = "\n".join(world.make().warnings)
    assert "extraction note: PACKAGE MISMATCH WARNING" in said
    assert "extraction: low confidence" in said
    assert "extraction: review: two packages on page 3" in said


def test_an_open_question_is_never_confirmed(world, monkeypatch):
    def confirm(result, *_a, **_kw):
        result.verification = {"status": "confirmed", "reasons": [], "reference": None}
    monkeypatch.setattr(generate_part_checks, "verify_part", confirm)
    world.checkpoint("LM358DR", soic(), review_reasons=["the order table says TSSOP"])
    assert world.make().verification == {
        "status": "unconfirmed", "reasons": ["the order table says TSSOP"], "reference": None}


def test_two_parts_can_share_an_out_dir(world, tmp_path):
    asked = []
    world.download.side_effect = lambda _pn, _mfg, dest: (
        asked.append(Path(dest).name), SimpleNamespace(ok=False, path=None, error="404"))[1]
    for mpn in ("LM358DR", "LM393DR"):
        world.make(mpn, allow_fetch=True, manufacturer="Texas Instruments")
    assert asked == ["LM358DR.datasheet.pdf", "LM393DR.datasheet.pdf"]


@pytest.mark.parametrize(("change", "runs"), [
    ({}, False),
    ({"pins": []}, True),
    ({"pins": soic().pins[:7]}, True),                              # one pin short
    ({"pins": [*soic().pins[:7], Pin(number="8", name="", function="unclassified")]}, True),
    ({"pins": [*soic().pins[:7], Pin(number="8", name="", function="nc")]}, False),
])
def test_when_the_pin_table_is_read(change, runs):
    assert _should_run_pinout_pass(soic(**change)) is runs


def test_describe_part_says_whose_checkpoint_it_found(world):
    from silkroute.parts.extraction.inspect import describe_part
    world.checkpoint("LM358DR", soic("LM358"), requested_part_number="LM358DR")
    found = {mpn: describe_part(mpn, corpus_root=world.corpus)["checkpoint"]
             for mpn in ("LM358DR", "LM358")}
    assert {m: c["made_for_this_number"] for m, c in found.items()} == {
        "LM358DR": True, "LM358": False}
