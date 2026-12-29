"""#1068 — tests find KiCad's libraries the way the product does.

A path that is only right on Linux makes a test skip on a Mac, where nobody sees that it
did not run, or fail there with a missing file.
"""
from __future__ import annotations

import io
import re
import tokenize
from pathlib import Path

import pytest
from silkrein.parts.footprints.package_reference import footprint_roots

from ._stock_extraction import STOCK, STOCK_SYMBOLS

_TESTS = Path(__file__).parent
_FIXED = re.compile(r"/usr/(?:local/)?share/kicad|/Applications/KiCad.*SharedSupport")


def _paths_in_code(path: Path) -> list[str]:
    """Strings of ``path`` that ARE a fixed KiCad path; one inside a longer text, such as
    a docstring, is prose."""
    toks = list(tokenize.generate_tokens(io.StringIO(path.read_text(encoding="utf-8")).readline))
    start = getattr(tokenize, "FSTRING_START", None)       # Python 3.12 splits an f-string
    return [f"{path.name}:{tok.start[0]}"
            for before, tok in zip([None, *toks[:-1]], toks, strict=True)
            if (tok.type == tokenize.STRING or (start and before and before.type == start))
            and _FIXED.match(tok.string.lstrip("rbfRBF").strip("\"'"))]


def test_no_test_names_a_fixed_kicad_library_path():
    fixed = [hit for f in sorted(_TESTS.rglob("*.py")) if "kicad" in (t := f.read_text(
        encoding="utf-8")).lower() and _FIXED.search(t) for hit in _paths_in_code(f)]
    assert fixed == [], ("take STOCK or STOCK_SYMBOLS from tests/_stock_extraction.py: "
                         f"{fixed}")


def test_the_scan_sees_a_path_and_not_prose(tmp_path):
    f = tmp_path / "sample.py"
    f.write_text('"""Read from /usr/share/kicad/symbols."""\n'
                 'A = "/usr/share/kicad/symbols"\n'
                 'B = f"/usr/share/kicad/symbols/{A}.kicad_sym"\n'
                 'C = f"{A}/usr/share/kicad/symbols"\n')
    assert _paths_in_code(f) == ["sample.py:2", "sample.py:3"]


@pytest.mark.skipif(not footprint_roots(), reason="KiCad's libraries are not installed")
def test_the_libraries_the_product_finds_are_the_ones_the_tests_read():
    assert (STOCK / "Package_SO.pretty").is_dir()
    assert list(STOCK_SYMBOLS.glob("Device.kicad_sym*"))
