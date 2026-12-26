"""#576: what a part database hands over, before any cascade: LCSC, Ultra
Librarian, DigiKey, KiCad's stock libraries, and ``fetch_footprint``'s order.
No network: the vendors' APIs are replaced."""
from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from silkrein.parts.authoring.symbol_resolver import resolve_circuit_symbols
from silkrein.parts.extraction.generate_part_sources import (
    _find_ul_bundle_in_dir,
    _near_ul_bundles,
)
from silkrein.parts.footprints import (
    FootprintArtifact,
    FootprintQuery,
    LCSCBackend,
    kicad_builtin,
)
from silkrein.parts.footprints import registry as reg
from silkrein.parts.footprints.adopted import settle_adopted_symbol
from silkrein.parts.footprints.digikey import DigiKeyBackend
from silkrein.parts.footprints.lcsc import _name_the_package
from silkrein.parts.footprints.ul_variant import pick_footprint_member

from tests.util.easyeda import in_process

from .test_generate_part_adopted_legacy_3066 import _tool

MOD = ('(footprint "{name}" (attr smd)'
       ' (pad "1" smd rect (at -1 0) (size 1 1) (layers "F.Cu" "F.Mask" "F.Paste"))'
       ' (pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu" "F.Mask" "F.Paste")))')


def sym(name: str, footprint: str = "", pins: tuple[str, str] = ("GND", "VCC")) -> str:
    return (
        f'(kicad_symbol_lib (version 20241209) (generator "t") (symbol "{name}"'
        f' (property "Reference" "U" (at 0 0 0)) (property "Value" "{name}" (at 0 0 0))'
        f' (property "Footprint" "{footprint}" (at 0 0 0)) (symbol "{name}_1_1"'
        + "".join(f' (pin unspecified line (at {x} 0 0) (length 2.54) (name "{p}")'
                  f' (number "{i}"))' for i, p, x in zip((1, 2), pins, (-5, 5), strict=True))
        + ")))")


# --- LCSC ------------------------------------------------------------------------

def _hit(lcsc, model, brand="Texas Instruments", package="SOIC-8"):
    return {"lcsc": lcsc, "name": f"{brand} {model}", "model": model, "brand": brand,
            "package": package, "description": ""}


def _lcsc(*hits, pages=None):
    pages = pages or [list(hits)]
    asked = []

    def search(keyword, page=1, page_size=10):
        asked.append(page)
        return {"total": 99, "results": pages[page - 1] if page <= len(pages) else []}
    backend = LCSCBackend(use_cache=False)
    backend._ask = in_process(SimpleNamespace(search_jlcpcb_components=search, asked=asked))
    return backend


def _resolve(backend, mpn, manufacturer=None):
    return backend.resolve_lcsc_id(FootprintQuery(part_number=mpn, manufacturer=manufacturer))


def test_lcsc_takes_the_ordered_number_not_the_first_hit():
    backend = _lcsc(_hit("C1", "LM358PWR", package="TSSOP-8"), _hit("C2", "LM358DR"))
    got, meta = _resolve(backend, "LM358DR")
    assert (got, meta["match_quality"]) == ("C2", "exact")
    assert _resolve(backend, "LM358D")[0] == "C2"   # the same part, not on a reel


@pytest.mark.parametrize(("ordered", "listed"), [
    ("LM2904-N", "LM2904N"), ("LM2904N", "LM2904-N"), ("TPS22918DRL", "TPS22918D")])
def test_lcsc_does_not_take_a_family_mark_for_a_package_letter(ordered, listed):
    lcsc_id, _meta = _resolve(_lcsc(_hit("C1", listed, brand="onsemi")), ordered)
    assert lcsc_id is None


def test_lcsc_names_the_candidates_it_does_not_take(tmp_path):
    backend = _lcsc(_hit("C1", "LM358PWR", package="TSSOP-8"), _hit("C2", "LM358DR"))
    art = backend.fetch(FootprintQuery(part_number="LM358"), tmp_path)
    assert not art.ok and art.kicad_mod_path is None
    assert "no exact part-number match" in art.reason
    assert "LM358PWR (Texas Instruments, TSSOP-8, C1)" in art.reason
    assert "LM358DR (Texas Instruments, SOIC-8, C2)" in art.reason


def test_lcsc_prefers_the_asked_maker_and_says_when_there_is_none():
    hits = (_hit("C1", "LM358DR", "UMW"), _hit("C2", "LM358DR"))
    assert _resolve(_lcsc(*hits), "LM358DR", "Texas Instruments")[0] == "C2"
    got, meta = _resolve(_lcsc(hits[0]), "LM358DR", "Texas Instruments")
    assert got == "C1"
    assert "lists no Texas Instruments part" in meta["warnings"][0]


def test_lcsc_says_when_one_number_is_sold_in_two_packages():
    _got, meta = _resolve(
        _lcsc(_hit("C1", "AMS1117-3.3", "AMS", "SOT-223"),
              _hit("C2", "AMS1117-3.3", "UMW", "SOT-89")), "AMS1117-3.3")
    assert "several packages (SOT-223, SOT-89)" in meta["warnings"][0]


def test_lcsc_reads_on_while_the_number_is_not_on_the_page():
    first = [_hit(f"C{i}", f"LM358X{i}Q") for i in range(10)]
    backend = _lcsc(pages=[first, [_hit("C99", "LM358DR")]])
    assert _resolve(backend, "LM358DR")[0] == "C99"
    assert backend._ask.api.asked == [1, 2]


def test_a_dead_network_is_not_an_unknown_part(tmp_path):
    """easyeda2kicad logs the URLError and returns nothing."""
    backend = LCSCBackend(use_cache=False)

    def search(**_kw):
        logging.getLogger().error("Failed to search: <urlopen error timed out>")
        return {"total": 0, "results": []}
    backend._ask = in_process(SimpleNamespace(search_jlcpcb_components=search))
    art = backend.fetch(FootprintQuery(part_number="LM358DR"), tmp_path)
    assert not art.ok and art.raw_metadata["network_error"] is True
    assert "the search did not run: Failed to search" in art.reason

    backend._ask = in_process(SimpleNamespace(get_cad_data_of_component=lambda _i: (
        logging.getLogger().error("Failed to fetch: timed out"), {})[1]))
    art = backend.fetch(FootprintQuery(part_number="C7950"), tmp_path)
    assert not art.ok and "EasyEDA API call for C7950 failed" in art.reason


def test_a_keyword_search_gives_an_id_but_no_cad(tmp_path):
    backend = _lcsc(_hit("C1", "RC0603FR-0710KL", "YAGEO", "0603"))
    assert _resolve(backend, "10k 0603")[0] == "C1"
    art = backend.fetch(FootprintQuery(part_number="10k 0603"), tmp_path)
    assert not art.ok and "keyword search" in art.reason


def test_the_file_says_which_package_it_is(tmp_path):
    """``C7950`` tells nobody which reference to compare it with."""
    path = tmp_path / "C7950.kicad_mod"
    path.write_text(MOD.format(name="C7950"))
    _name_the_package(path, "SOIC-8_L4.9-W3.9-P1.27-LS6.0-BL")
    assert path.read_text() == MOD.format(name="SOIC-8_L4.9-W3.9-P1.27-LS6.0-BL")
    _name_the_package(path, 'a "b" (c)/d')
    assert path.read_text() == MOD.format(name="a_b_c_d")


# --- Ultra Librarian ---------------------------------------------------------------

@pytest.mark.parametrize(("members", "symbol", "pick", "notes"), [
    (["f/X-L.kicad_mod", "f/X-M.kicad_mod", "f/X.kicad_mod"], None, "f/X.kicad_mod", 0),
    (["f/X-L.kicad_mod", "f/X.kicad_mod"], sym("P", "lib:X-L"), "f/X-L.kicad_mod", 0),
    (["f/X-L.kicad_mod", "f/X-M.kicad_mod"], None, "f/X-L.kicad_mod", 1),
    (["f/A.kicad_mod", "f/B.kicad_mod"], None, "f/A.kicad_mod", 1),
    (["readme.txt"], None, None, 0),
])
def test_the_nominal_density_variant(members, symbol, pick, notes):
    got, said = pick_footprint_member(members, symbol)
    assert got == pick
    assert len(said) == notes, said


def test_the_backend_adopts_the_nominal_variant(tmp_path):
    bundle = tmp_path / "ul_X"
    pretty = bundle / "KiCADv6" / "footprints.pretty"
    pretty.mkdir(parents=True)
    for stem in ("X-L", "X-M", "X"):
        (pretty / f"{stem}.kicad_mod").write_text(MOD.format(name=stem))
    art = reg.get_backend("ultralibrarian").fetch(
        FootprintQuery(part_number="X1", extra={"ul_bundle": str(bundle)}), tmp_path / "out")
    assert art.ok, art.reason
    assert '"X"' in art.kicad_mod_path.read_text()


def test_ul_dir_does_not_take_a_longer_number(tmp_path):
    for name in ("ul_LM3580", "LM358PWR", "ul_LM358DR"):
        (tmp_path / name).mkdir()
    assert _find_ul_bundle_in_dir(tmp_path, "LM358") is None
    assert "LM358PWR" in _near_ul_bundles(tmp_path, "LM358")
    assert _find_ul_bundle_in_dir(tmp_path, "LM358DR").name == "ul_LM358DR"
    assert _find_ul_bundle_in_dir(tmp_path, "LM358D").name == "ul_LM358DR"
    (tmp_path / "LM358D-ultralibrarian (1)").mkdir()
    assert _find_ul_bundle_in_dir(tmp_path, "LM358D").name == "LM358D-ultralibrarian (1)"


# --- DigiKey -------------------------------------------------------------------------

def test_digikey_refuses_another_order_code(tmp_path):
    backend = DigiKeyBackend(client_id="x", client_secret="y",
                             token_cache_path=tmp_path / "t.json")
    products = [{"DigiKeyProductNumber": "1-ND", "ManufacturerProductNumber": "LM358PWR",
                 "Manufacturer": {"Name": "Texas Instruments"}}]
    with patch("silkrein.parts.footprints.digikey._http_post_form",
               return_value={"access_token": "T", "expires_in": 600}), \
         patch("silkrein.parts.footprints.digikey._http_post_json",
               return_value={"Products": products}):
        art = backend.fetch(FootprintQuery(part_number="LM358DR"), tmp_path)
    assert not art.ok
    assert "LM358PWR" in art.reason


# --- the symbol that comes with it -----------------------------------------------------

def test_a_vendor_symbol_gets_types_and_our_footprint(tmp_path):
    path = tmp_path / "s.kicad_sym"
    path.write_text(sym("P", "easyeda2kicad:SOIC-8"))
    notes = settle_adopted_symbol(path, "mine:C1")
    text = path.read_text()
    assert text.count("(pin power_in") == 2, text
    assert '"Footprint" "mine:C1"' in text and "easyeda2kicad" not in text
    assert any("2 pin types were set" in n for n in notes)


# --- KiCad's stock libraries --------------------------------------------------------------

@pytest.fixture
def stock(tmp_path, monkeypatch):
    """A small library: a DIP and a SOIC of one number."""
    root = tmp_path / "kicad"
    lib = root / "symbols" / "Timer.kicad_symdir"
    lib.mkdir(parents=True)
    pretty = root / "footprints" / "Pkg.pretty"
    pretty.mkdir(parents=True)
    for name, fp in (("NE555P", "DIP-8"), ("NE555D", "SOIC-8")):
        (lib / f"{name}.kicad_sym").write_text(sym(name, f"Pkg:{fp}"))
        (pretty / f"{fp}.kicad_mod").write_text(MOD.format(name=fp))
    monkeypatch.setattr(kicad_builtin, "_symbol_roots", lambda: [root / "symbols"])
    monkeypatch.delenv("KICAD_FOOTPRINT_DIR", raising=False)
    return root


def _builtin(mpn, out):
    return kicad_builtin.KicadBuiltinBackend().fetch(FootprintQuery(part_number=mpn), out)


def test_stock_part_on_a_reel_is_complete(stock, tmp_path):
    art = _builtin("NE555DR", tmp_path / "out")
    assert art.ok and art.kicad_mod_path.stem == "SOIC-8"
    assert art.raw_metadata["match_quality"] == "packing_suffix"


@pytest.mark.parametrize("mpn", ["NE555PWR", "NE555"])
def test_a_family_match_is_a_symbol_without_a_footprint(stock, tmp_path, mpn):
    art = _builtin(mpn, tmp_path / "out")
    assert art.ok and art.symbol_path is not None
    assert art.kicad_mod_path is None
    assert art.raw_metadata["match_quality"] == "inexact"
    assert "Pkg:DIP-8" in art.reason, art.reason
    # The copy must not name the footprint that was just turned down.
    assert "Pkg:" not in art.symbol_path.read_text()


@pytest.fixture
def mislabelled(stock):
    """THVD1450DR is a SOIC-8 on a reel; KiCad's entry of that name has a VSON-8."""
    lib = next((stock / "symbols").iterdir())
    link = '(property "Datasheet" "https://www.ti.com/lit/ds/x.pdf" (at 0 0 0)) (symbol "'
    for name, fp in (("THVD1450DR", "VSON-8-1EP_3x3mm"), ("DAC8551IADGK", "VSON-8-1EP_3x3mm"),
                     ("THVD1450D", "SOIC-8_3.9x4.9mm")):
        text = sym(name, f"Pkg:{fp}").replace(f'(symbol "{name}_1_1"', f"{link}{name}_1_1\"")
        (lib / f"{name}.kicad_sym").write_text(text)
        (stock / "footprints" / "Pkg.pretty" / f"{fp}.kicad_mod").write_text(MOD.format(name=fp))


def test_a_stock_entry_with_the_wrong_package_gives_way_to_the_right_one(mislabelled, tmp_path):
    art = _builtin("THVD1450DR", tmp_path / "out")
    assert art.ok and art.kicad_mod_path.stem == "SOIC-8_3.9x4.9mm"
    said = art.raw_metadata["warnings"]
    assert any("THVD1450D was used instead" in w for w in said), said


def test_a_stock_entry_with_the_wrong_package_gives_no_footprint(mislabelled, tmp_path):
    art = _builtin("DAC8551IADGKR", tmp_path / "out")
    assert art.kicad_mod_path is None
    assert "DGK" in art.reason and "VSON-8" in art.reason
    assert "Pkg:" not in art.symbol_path.read_text()


def test_the_symbol_resolver_says_when_it_matched_the_family_only():
    parts = {"parts": [{"ref": "U1", "type": "ic", "mpn": "NE555PWR", "pins": {}}]}
    circuit = {**parts, "primary_part": "NE555PWR"}
    _out, report = resolve_circuit_symbols(
        circuit, match_fn=lambda _m: ("Timer:NE555P", "matches by family only"))
    assert "matches by family only" in str(report.to_dict())


# --- fetch_footprint ------------------------------------------------------------------------

def _source(name, tmp_path, *, mod=True, available=True):
    calls = []

    def fetch(query, _out):
        calls.append(query)
        path = tmp_path / f"{name}.kicad_mod"
        path.write_text(MOD.format(name=name))
        return FootprintArtifact(ok=True, source=name, kicad_mod_path=path if mod else None,
                                 reason=None if mod else "matched by family only")
    return SimpleNamespace(name=name, fetch=fetch, calls=calls,
                           available=lambda: (available, "no key"))


@pytest.fixture
def sources(monkeypatch, tmp_path):
    made = {n: _source(n, tmp_path, mod=n != "kicad_builtin",
                       available=n not in ("cern", "ultralibrarian"))
            for n in reg.DEFAULT_BACKEND_ORDER}
    monkeypatch.setattr(reg, "get_backend", made.__getitem__)
    return made


def test_kicads_library_is_asked_first():
    assert reg.DEFAULT_BACKEND_ORDER[0] == "kicad_builtin"


def test_a_symbol_without_a_footprint_does_not_end_the_search(sources, tmp_path):
    got = reg.fetch_footprint("NE555PWR", tmp_path / "mine.pretty")
    assert got.ok and got.backend == "lcsc"
    assert got.attempts[0] == {"backend": "kicad_builtin", "stage": "fetch",
                               "reason": "symbol only: matched by family only",
                               "raw_metadata": {}}


def test_the_tool_takes_an_ultra_librarian_bundle(sources, tmp_path):
    out = _tool("fetch_footprint", part_number="X1", pretty_dir=str(tmp_path / "m.pretty"),
                ul_bundle="/some/bundle")
    assert out["backend"] == "ultralibrarian"
    assert sources["ultralibrarian"].calls[0].extra == {"ul_bundle": "/some/bundle"}
    assert not sources["lcsc"].calls


def test_a_bundle_does_not_open_a_backend_without_a_key(sources, tmp_path, monkeypatch):
    monkeypatch.setattr(sources["ultralibrarian"], "fetch", lambda *_a: FootprintArtifact(
        ok=False, source="ultralibrarian", reason="no such bundle"))
    monkeypatch.setattr(sources["lcsc"], "available", lambda: (False, "not installed"))
    got = reg.fetch_footprint("X1", tmp_path / "m.pretty", extra={"ul_bundle": "/nowhere"})
    assert got.backend == "digikey"
    assert not sources["lcsc"].calls


def test_a_miss_everywhere_names_every_reason(sources, tmp_path, monkeypatch):
    for s in sources.values():
        monkeypatch.setattr(s, "available", lambda: (False, "switched off"))
    got = reg.fetch_footprint("X1", tmp_path / "m.pretty")
    assert not got.ok
    assert got.reason.count("switched off") == len(reg.DEFAULT_BACKEND_ORDER)


def test_an_adopted_symbol_names_the_footprint_beside_it(tmp_path, monkeypatch):
    src = _source("lcsc", tmp_path)

    def fetch(query, out):
        art = src.__dict__["_fetch"](query, out)
        path = tmp_path / "v.kicad_sym"
        path.write_text(sym("V", "easyeda2kicad:Z"))
        return FootprintArtifact(ok=True, source="lcsc", kicad_mod_path=art.kicad_mod_path,
                                 symbol_path=path)
    src._fetch, src.fetch = src.fetch, fetch
    monkeypatch.setattr(reg, "get_backend", lambda _n: src)
    got = reg.fetch_footprint("X1", tmp_path / "mine.pretty", backend="lcsc")
    link = f"mine:{Path(got.kicad_mod_path).stem}"
    assert f'"Footprint" "{link}"' in Path(got.symbol_path).read_text()
    # The backend's own file is not ours to change.
    assert "easyeda2kicad:Z" in (tmp_path / "v.kicad_sym").read_text()
