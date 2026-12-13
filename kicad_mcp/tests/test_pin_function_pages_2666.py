"""SR-2666 — find_pin_function_pages on a table keyed by bare GPIO numbers.

RP2040's function-select table (datasheet §1.4.3 and §2.19.2) prints its
rows as ``22 SPI0 SCK UART1 CTS I2C1 SDA PWM3 A …``. There is no ``GPIO22``
token and no ``UART1_CTS``, so before SR-2666 no page qualified, and the finder
returned the pinout pass's two pages (neither holds the table). The ST AF
tables must still produce exactly the pages the SR-2617 bench sliced.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from kicad_mcp.extraction import pin_function_extractor as X

HERE = Path(__file__).parent
BENCH = HERE / "datasets" / "pin_function_bench_2617" / "recorded"
ST_PDFS = {
    "F407": HERE / "datasets/phase_10b/tier2_smt_jellybean/STM32F407VET6_LQFP100/datasheet.pdf",
    "L431": HERE.parents[1] / "solar_charger/Components/stm32l431cc.pdf",
    "L412": HERE / "datasets/phase_10b/tier3_bga/STM32L412_WLCSP36/datasheet.pdf",
}

# The layout of RP2040's table, written out for the test (facts, not a copy
# of the page): a GPIO column of bare numbers, cells "PERIPHn SIGNAL".
_RP_ROWS = "\n".join(
    f"{g} SPI{(g // 8) % 2} {('RX', 'CSn', 'SCK', 'TX')[g % 4]} "
    f"UART{((g // 4 + 1) // 2) % 2} {('TX', 'RX', 'CTS', 'RTS')[g % 4]} "
    f"I2C{(g // 2) % 2} {('SDA', 'SCL')[g % 2]} PWM{(g // 2) % 8} {'AB'[g % 2]} "
    f"SIO PIO0 PIO1 USB VBUS DET" for g in range(16))
_RP_PAGE = f"Function\nGPIO F1 F2 F3 F4 F5 F6 F7 F8 F9\n{_RP_ROWS}\n"


def test_a_table_keyed_by_bare_gpio_numbers_qualifies():
    assert X._is_pin_function_page(_RP_PAGE)


def test_the_space_separated_signals_are_what_it_needs():
    # the same rows with the signals unreadable: no page
    assert not X._is_pin_function_page(_RP_PAGE.replace("UART", "XART")
                                       .replace("I2C", "XXC").replace("SCK", "XCK"))


def test_numbered_rows_without_signals_do_not_qualify():
    """A register map, an errata list, a numbered spec table: rows start with
    a number but carry at most one peripheral signal each."""
    regs = "\n".join(f"{n} GPIO{n}_CTRL RW 0x{n * 8:03x} UART0 TX select" for n in range(20))
    assert not X._is_pin_function_page(regs.replace("GPIO", "REG"))
    prose = "\n".join(f"{n} The UART0 TX line idles high." for n in range(1, 12))
    assert not X._is_pin_function_page(prose)


def test_the_st_rule_still_holds():
    st = "PA9 USART1_TX TIM1_CH2\nPA10 USART1_RX\nPB6 I2C1_SCL\nPB7 I2C1_SDA\nPA5 SPI1_SCK"
    assert X._is_pin_function_page(st)
    assert not X._is_pin_function_page("PA9 PA10 PB6 PB7 PA5 USART1_TX")


# Pages the finder returns beyond the bench's recorded slice, 1-indexed (SR-2757).
#
# L412 page 72 is the memory map (Table 17), right after the last page of the
# alternate-function table (Table 16, AF8-AF15, page 70). The bench sliced the
# AF table under pypdf 6.x, which extracts many of those cells letter-spaced
# (``P C 0 L P U A R T 1 _ R X``), so page 70 did not qualify and the ±2
# run-widening stopped at 71. The finder now reads letter-spaced text joined
# (``_join_letter_spacing``), so page 70 qualifies under every pypdf version and
# the widening reaches 72 — the same widening that already gives F407 two
# memory-map pages (73-74) in its recorded slice. The bench's 71 was the
# misread; no content-agnostic rule reproduces it while also holding F407's and
# L431's slices. One extra page, read by the LLM, costs a few cents and never
# drops an AF row.
_EXPECTED_EXTRA = {"F407": set(), "L431": set(), "L412": {72}}


@pytest.mark.parametrize("name", sorted(ST_PDFS))
def test_the_st_datasheets_get_the_pages_the_bench_sliced(name):
    """The recordings store the sliced pages 1-indexed. Since SR-2685 the
    device-feature count table's pages (ST Table 2) are added to them, and
    since SR-2757 the extra pages in :data:`_EXPECTED_EXTRA`. The answer must
    not depend on the pypdf version (SR-2754)."""
    pdf = ST_PDFS[name]
    if not pdf.exists():
        pytest.skip(f"{pdf.name} not present")
    rec = json.loads((BENCH / f"{name}.json").read_text(encoding="utf-8"))
    table2 = {"F407": [15, 16], "L431": [13, 14, 15], "L412": [13, 14]}[name]
    assert [p + 1 for p in X.find_pin_function_pages(pdf)] == \
        sorted(set(rec["sliced_pages"]) | set(table2) | _EXPECTED_EXTRA[name])


def test_letter_spaced_cells_are_read_joined():
    """SR-2757: pypdf 6.x extracts ST AF cells one glyph at a time; 7.x joins
    them. Both must give the same verdict."""
    joined = "PA9 USART1_TX TIM1_CH2\nPA10 USART1_RX\nPB6 I2C1_SCL\nPB7 I2C1_SDA\nPA5 SPI1_SCK"
    spaced = "\n".join(" ".join(tok) for tok in joined.split("\n"))
    assert X._join_letter_spacing("P C 1 0 U S A R T 3 _ T X") == "PC10USART3_TX"
    assert X._join_letter_spacing("PA9 USART1_TX a b") == "PA9 USART1_TX ab"
    assert X._is_pin_function_page(spaced) == X._is_pin_function_page(joined) is True


@pytest.mark.skipif(not os.environ.get("KICAD_MCP_RP2040_DATASHEET"),
                    reason="set KICAD_MCP_RP2040_DATASHEET to the RP2040 datasheet PDF "
                           "(datasheets.raspberrypi.com/rp2040/rp2040-datasheet.pdf)")
def test_the_rp2040_datasheet_reaches_its_function_select_tables():
    """Not committed (CC BY-ND, 642 pages); run by hand — the PR records it."""
    from pypdf import PdfReader
    pdf = Path(os.environ["KICAD_MCP_RP2040_DATASHEET"])
    reader = PdfReader(str(pdf))
    table = [i for i, p in enumerate(reader.pages)
             if "GPIO F1 F2 F3 F4 F5 F6 F7 F8 F9" in (p.extract_text() or "")]
    assert table, "no function-select table page found by text"
    pages = X.find_pin_function_pages(pdf)
    assert set(table) <= set(pages) and len(pages) <= X.MAX_PAGES
