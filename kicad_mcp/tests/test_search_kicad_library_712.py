"""#712: ``search_kicad_library`` finds a stock footprint by what the package is, and
the stock footprints that fit a symbol."""
from __future__ import annotations

import asyncio
import os

import pytest
from silkrein.parts.footprints.stock_search import read_query, search_library

from ._stock_extraction import STOCK

needs_stock = pytest.mark.skipif(
    not ((STOCK / "Package_SO.pretty").is_dir() and (STOCK.parent / "symbols").is_dir()),
    reason="KiCad's stock libraries are not installed")


# --- a small library, so that the rules are tested without KiCad -----------------------

def _mod(name: str, pads: list[str], attr: str = "smd", descr: str = "") -> str:
    rows = "\n".join(f'\t(pad "{n}" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))' for n in pads)
    return f'(footprint "{name}"\n\t(descr "{descr}")\n\t(attr {attr})\n{rows}\n)\n'


def _numbers(n: int, *more: str) -> list[str]:
    return [*(str(k) for k in range(1, n + 1)), *more]


def _symbol(name: str, pins: list[str], *, parent: str = "", **props: str) -> str:
    fields = {"Footprint": "", "Description": "", "ki_fp_filters": "", **props}
    body = [f'\t\t(extends "{parent}")'] if parent else []
    body += [f'\t\t(property "{k}" "{v}" (at 0 0 0))' for k, v in fields.items()]
    if pins:
        body.append(f'\t\t(symbol "{name}_1_1"')
        body += [f'\t\t\t(pin input line (at 0 0 0) (length 1) (name "~") (number "{n}"))'
                 for n in pins]
        body.append("\t\t)")
    return "\n".join([f'\t(symbol "{name}"', *body, "\t)"])


@pytest.fixture
def library(tmp_path):
    mods = {"Package_SO": [
        _mod("SOIC-14_3.9x8.7mm_P1.27mm", _numbers(14)),
        _mod("SOIC-16_3.9x9.9mm_P1.27mm", _numbers(16)),
        _mod("TSSOP-16_4.4x5mm_P0.65mm", _numbers(16)),
        _mod("TSSOP-16-1EP_4.4x5mm_P0.65mm_EP3x3mm", _numbers(17))],
        "Package_DFN_QFN": [
        _mod("QFN-32-1EP_5x5mm_P0.5mm_EP3.1x3.1mm", _numbers(33)),
        _mod("QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm", _numbers(33)),
        _mod("QFN-32-1EP_4x4mm_P0.4mm_EP2.65x2.65mm", _numbers(33)),
        _mod("UQFN-32_5x5mm_P0.5mm", _numbers(32))],
        "Conn": [_mod("Hdr_1x04-1MP_P2.54mm", _numbers(4, "MP"), "through_hole", "pin header")]}
    for lib, texts in mods.items():
        folder = tmp_path / "footprints" / f"{lib}.pretty"
        folder.mkdir(parents=True)
        for text in texts:
            (folder / f"{text.split(chr(34))[1]}.kicad_mod").write_text(text)
    symbols = tmp_path / "symbols"
    symbols.mkdir()
    blocks = [
        _symbol("74LS595", _numbers(16), Description="shift register",
                ki_fp_filters="SOIC*3.9x* TSSOP*"),
        _symbol("74HC595", [], parent="74LS595", Description="HCMOS shift register",
                Footprint="Package_SO:TSSOP-16_4.4x5mm_P0.65mm"),
        _symbol("Hdr", _numbers(4, "MP"), ki_fp_filters="Conn:Hdr*"),
        _symbol("Bare", _numbers(2))]
    (symbols / "74xx.kicad_sym").write_text(
        "\n".join(["(kicad_symbol_lib", "\t(version 20251024)", *blocks, ")", ""]))

    def search(kind: str, query: str = "", **kw) -> dict:
        return search_library(kind, query, footprint_dirs=[tmp_path / "footprints"],
                              symbol_dirs=[symbols], **kw)
    search.root = tmp_path
    return search


def _names(out: dict) -> list[str]:
    return [r["lib_id"].partition(":")[2] for r in out["results"]]


def test_the_package_in_words_or_in_figures_is_one_question(library):
    words = library("footprint", "QFN-32 5x5 P0.5 EP3.45")
    figures = library("footprint", "QFN", pins=32, pitch=0.5, body=[5, 5], ep=3.45)
    assert words["results"] == figures["results"]
    assert _names(words) == ["QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm",
                             "QFN-32-1EP_5x5mm_P0.5mm_EP3.1x3.1mm"]
    assert "differs" not in words["results"][0]
    assert words["results"][1]["differs"] == ["exposed pad is 3.1 x 3.1 mm"]
    assert words["results"][0]["pads"] == 33
    assert _names(library("footprint", "QFN-32", ep=0)) == ["UQFN-32_5x5mm_P0.5mm"]


@pytest.mark.parametrize("query,read", [
    ("24-pin QFN 4 x 4 mm, 0.5 mm pitch", (("QFN",), 24, 0.5, (4, 4), None)),
    ("LQFP48 7x7mm P0.5mm", (("LQFP",), 48, 0.5, (7, 7), None)),
    ("HTSSOP-16 EP 3.4x5mm", (("HTSSOP",), 16, None, None, (3.4, 5))),
    ("SOT-23-5", (("SOT-23-5",), None, None, None, None)),      # 23 is no pin count
    ("PinHeader 1x04 P2.54mm", (("PinHeader", "1x04"), None, 2.54, None, None)),
    ("0603", (("0603",), None, None, None, None)),
])
def test_how_a_query_is_read(query, read):
    w = read_query(query)
    assert (w.words, w.pins, w.pitch, w.body, w.ep) == read


def test_a_symbol_lists_the_footprints_that_have_its_pins(library):
    """The filters allow the SOIC-14 too; it has no pads 15 and 16."""
    (hit,) = library("symbol", "74HC595")["results"]
    assert (hit["pins"], hit["description"]) == (16, "HCMOS shift register")   # derived
    got = [f["lib_id"] for f in hit["footprints"]]
    assert got == ["Package_SO:TSSOP-16_4.4x5mm_P0.65mm",                     # its default
                   "Package_SO:SOIC-16_3.9x9.9mm_P1.27mm",
                   "Package_SO:TSSOP-16-1EP_4.4x5mm_P0.65mm_EP3x3mm"]
    assert hit["footprint_count"] == 3
    assert "1 more pass" in hit["footprint_note"]
    (narrow,) = library("symbol", "74HC595", pitch=1.27)["results"]
    assert [f["pads"] for f in narrow["footprints"]] == [16]


def test_a_mounting_pad_is_no_pin(library):
    (hit,) = library("symbol", "Hdr")["results"]
    assert (hit["pins"], hit["footprint_count"]) == (4, 1)
    (fp,) = library("footprint", "header", pins=4)["results"]
    assert (fp["pads"], fp["mount"]) == (4, "tht")


def test_a_symbol_without_filters_says_so(library):
    (hit,) = library("symbol", "Bare")["results"]
    assert hit["footprints"] == []
    assert "no footprint filters" in hit["footprint_note"]


def test_nothing_found_says_which_word_is_unknown(library):
    out = library("footprint", "QFN blorb")
    assert (out["ok"], out["count"]) == (True, 0)
    assert "blorb" in out["hint"]
    assert "QFN" not in out["hint"]
    assert "no entry has all" in library("footprint", "QFN-31")["hint"]


@pytest.mark.parametrize("kind,query,more,said", [
    ("footprint", "", {}, "nothing to search for"),
    ("footprint", "", {"pins": 8}, "nothing to search for"),
    ("symbol", "", {"pitch": 0.5}, "nothing to search for"),
    ("part", "x", {}, "kind must be"),
    ("footprint", "x", {"limit": 0}, "limit"),
    ("footprint", "x", {"body": [1, 2, 3]}, "body"),
])
def test_a_question_that_cannot_be_asked(library, kind, query, more, said):
    with pytest.raises(ValueError, match=said):
        library(kind, query, **more)


def test_a_library_that_changes_is_read_again(library):
    folder = library.root / "footprints" / "Package_SO.pretty"
    assert library("footprint", "SOIC-8")["count"] == 0
    (folder / "SOIC-8_3.9x4.9mm_P1.27mm.kicad_mod").write_text(_mod("SOIC-8", _numbers(8)))
    os.utime(folder, ns=(1, 1))             # the clock may not have moved since
    assert library("footprint", "SOIC-8")["count"] == 1


@pytest.mark.parametrize("pads,found", [(8, 1), (9, 1), (10, 1), (11, 0)])
def test_two_exposed_pads_are_no_pins(library, pads, found):
    """Each has its own number, or both share one."""
    folder = library.root / "footprints" / "Package_SO.pretty"
    (folder / "USON-8-2EP_3x4mm_P0.8mm.kicad_mod").write_text(_mod("USON", _numbers(pads)))
    assert library("footprint", "USON", pins=8)["count"] == found


def test_no_library_is_said_and_not_an_empty_answer(tmp_path):
    with pytest.raises(ValueError, match="KICAD_FOOTPRINT_DIR"):
        search_library("footprint", "SOIC-8", footprint_dirs=[tmp_path])


# --- KiCad's own libraries, through the server ------------------------------------------

def _call(**args) -> dict:
    from kicad_mcp import server
    return asyncio.run(server.mcp._tool_manager.call_tool("search_kicad_library", args))


@needs_stock
@pytest.mark.parametrize("query,first", [
    ("QFN-32 5x5 P0.5 EP3.45", "Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm"),
    ("SOIC-8", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"),
    ("SOT23-5", "Package_TO_SOT_SMD:SOT-23-5"),
    ("0603 resistor", "Resistor_SMD:R_0603_1608Metric"),
    ("TO-220-3 vertical", "Package_TO_SOT_THT:TO-220-3_Vertical"),
    ("LQFP-48 7x7", "Package_QFP:LQFP-48_7x7mm_P0.5mm"),
    ("PinHeader 1x04 P2.54mm vertical",
     "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"),
])
def test_the_stock_package_comes_first(query, first):
    assert _call(kind="footprint", query=query)["results"][0]["lib_id"] == first


@needs_stock
def test_the_symbol_that_names_no_footprint():
    out = _call(kind="symbol", query="74HC595")
    hit = out["results"][0]
    assert (hit["lib_id"], hit["pins"], hit["default_footprint"]) == ("74xx:74HC595", 16, None)
    listed = {f["lib_id"] for f in hit["footprints"]}
    assert {"Package_SO:SOIC-16_3.9x9.9mm_P1.27mm", "Package_SO:TSSOP-16_4.4x5mm_P0.65mm",
            "Package_DIP:DIP-16_W7.62mm"} <= listed
    assert all(f["pads"] == 16 for f in hit["footprints"])


@needs_stock
def test_an_order_code_finds_kicads_wildcard_name():
    hit = _call(kind="symbol", query="STM32F103C8T6")["results"][0]
    assert hit["lib_id"] == "MCU_ST_STM32F1:STM32F103C8Tx"
    assert hit["footprints"][0]["lib_id"] == hit["default_footprint"]


def test_a_refused_question_is_an_answer():
    out = _call(kind="footprint", query="")
    assert (out["ok"], out["results"]) == (False, [])
