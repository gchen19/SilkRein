"""SR-3081: merging a part into a shared ``.kicad_sym`` loses none of it."""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.extraction import generate_part
from kicad_mcp.footprints.backends import FootprintQuery
from kicad_mcp.footprints.kicad_builtin import (
    KicadBuiltinBackend,
    _read_footprint_property,
)
from kicad_mcp.symbols import (
    PinSpec,
    Symbol,
    SymbolLibraryMergeError,
    default_properties,
    lay_out,
    merge_into_library,
    merge_library_files,
    render_library,
)
from kicad_mcp.symbols.generators import _extract_symbol_blocks

need_kicad_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

HEAD = '(kicad_symbol_lib (version {v}) (generator "kicad_symbol_editor")\n'


def _part(name: str, pins: tuple[str, ...] = ("IN", "OUT")) -> Symbol:
    layout = lay_out([PinSpec(number=str(i + 1), name=n, function="digital_io")
                      for i, n in enumerate(pins)])
    return Symbol(name=name, layout=layout, properties=default_properties(
        name=name, ref_prefix="U", body_half_height=layout.body_half_height))


def _spaced(*names: str, version: int = 20211014, description: str = "") -> str:
    """A library as KiCad 6-7 wrote it."""
    return HEAD.format(v=version) + "".join(
        f'  (symbol "{n}" (in_bom yes) (on_board yes)\n'
        f'    (property "Reference" "U" (id 0) (at 0 0 0)\n'
        f'      (effects (font (size 1.27 1.27)))\n    )\n'
        f'    (property "Description" "{description}" (id 4) (at 0 0 0))\n'
        f'    (symbol "{n}_1_1"\n'
        f'      (pin passive line (at 0 0 0) (length 2.54)\n'
        f'        (name "{n}" (effects (font (size 1.27 1.27))))\n'
        f'        (number "1" (effects (font (size 1.27 1.27))))\n'
        f'      )\n    )\n  )\n' for n in names) + ")\n"


@pytest.fixture
def merge(tmp_path: Path):
    """``merge(target_bytes, *parts) -> (target path, notes)``"""
    def run(target: str | bytes, *parts: Symbol) -> tuple[Path, list[str]]:
        lib, src = tmp_path / "My.kicad_sym", tmp_path / "src.kicad_sym"
        lib.write_bytes(target if isinstance(target, bytes) else target.encode())
        src.write_text(render_library(list(parts or (_part("P9"),))))
        notes: list[str] = []
        merge_library_files(lib, src, notes=notes)
        return lib, notes
    return run


def _refused(tmp_path: Path, target: str, source: str, match: str) -> None:
    lib, src = tmp_path / "My.kicad_sym", tmp_path / "src.kicad_sym"
    lib.write_text(target)
    src.write_text(source)
    with pytest.raises(SymbolLibraryMergeError, match=match):
        merge_library_files(lib, src)
    assert lib.read_text() == target
    assert sorted(p.name for p in tmp_path.iterdir()) == [lib.name, src.name]


# --- nothing of the target is lost -------------------------------------------

@pytest.mark.parametrize("text", [
    _spaced("A", "B"),
    _spaced("A", "B").replace("\n", "\r\n"),
    _spaced("A", "B", description="range (min"),
    _spaced("A", "B", description="max) range"),
    _spaced("A", "B", description=r'quote \" ( and backslash \\'),
    _spaced("A", "B", description='(symbol "\\"X'),
    _spaced("A", "B", version=20251024).replace("  ", "\t"),
    " ".join(_spaced("A", "B").split()),
    _spaced("A", "B").replace("  (symbol \"B\"", "  # a ( comment \"\n  (symbol \"B\""),
    _spaced("A", "B") + "  # a last comment)\n",
], ids=["spaces", "crlf", "open-paren", "close-paren", "escapes", "symbol-in-string",
        "tabs", "one-line", "comment", "trailing-comment"])
def test_the_targets_text_is_kept_byte_for_byte(merge, text):
    lib, notes = merge(text)
    data, before = lib.read_bytes(), text.encode()
    start = data.index(b'\t(symbol "P9"')
    part = _extract_symbol_blocks(data.decode())["P9"]
    if b"\r\n" in before:
        assert b"\n" not in data.replace(b"\r\n", b"")
        part = part.replace("\n", "\r\n")
    rest = data[:start] + data[start + len(part.encode()):]
    assert b"".join(rest.split()) == b"".join(before.split())
    assert rest.startswith(before[:before.rindex(b")") if "comment)" not in text
                                  else before.rindex(b")\n  #")].rstrip())
    assert list(_extract_symbol_blocks(data.decode())) == ["A", "B", "P9"]
    assert notes == []


def test_an_existing_file_of_ours_comes_out_as_before(tmp_path):
    """Appending to a library this repo wrote gives what it always gave."""
    lib = tmp_path / "shared.kicad_sym"
    for n in "AB":
        merge_into_library([_part(n)], lib)
    assert lib.read_text() == render_library([_part("A"), _part("B")])


def test_a_byte_order_mark_is_dropped(merge):
    """KiCad cannot load a library that starts with one."""
    lib, _ = merge(b"\xef\xbb\xbf" + _spaced("A").encode())
    assert lib.read_bytes().startswith(b"(kicad_symbol_lib (version 20211014)")
    assert list(_extract_symbol_blocks(lib.read_text())) == ["A", "P9"]


def test_generate_part_keeps_the_users_library(tmp_path):
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "My.kicad_sym").write_text(_spaced("A", "B"))
    res = generate_part("LM358", out_dir=tmp_path / "out", library_dir=lib,
                        allow_fetch=False, footprint_lib_namespace="My")
    assert res.ok, res.error
    names = list(_extract_symbol_blocks((lib / "My.kicad_sym").read_text()))
    assert names[:2] == ["A", "B"] and len(names) == 3
    assert any("registered with HTTP library" in w for w in res.warnings)


def test_generate_part_says_it_could_not_register(tmp_path):
    lib = tmp_path / "lib"
    lib.mkdir()
    text = _spaced("A", version=20991231)
    (lib / "My.kicad_sym").write_text(text)
    res = generate_part("LM358", out_dir=tmp_path / "out", library_dir=lib,
                        allow_fetch=False, footprint_lib_namespace="My")
    assert res.ok, res.error
    assert (lib / "My.kicad_sym").read_text() == text
    assert any("library registration failed" in w and "20991231" in w
               for w in res.warnings)
    assert not any("registered with HTTP library" in w for w in res.warnings)


# --- refusals leave the target alone ------------------------------------------

GOOD = render_library([_part("P9")])


@pytest.mark.parametrize("target, match", [
    (_spaced("A", version=20991231), "20991231, newer than"),
    (_spaced("A").replace("(version 20211014) ", ""), "no format version"),
    (_spaced("A")[:-3], "never closed"),
    (_spaced("A") + '\t(symbol "C"\n\t)\n)\n', "after the library's closing"),
    (_spaced("A") + ")", "unmatched|after the library's closing"),
    (_spaced("A").replace('"Reference"', '"Reference'), "never ends|cannot be told"),
    ("EESchema-LIBRARY Version 2.4\n", "not a .kicad_symbol_lib"),
    (_spaced("A", "P9", "P9"), "more than one symbol named 'P9'"),
], ids=["newer", "no-version", "truncated", "after-the-end", "extra-paren",
        "string", "legacy", "twice"])
def test_a_target_that_cannot_be_kept_whole_is_refused(tmp_path, target, match):
    _refused(tmp_path, target, GOOD, match)


@pytest.mark.parametrize("source, match", [
    (_spaced("A", version=20991231), "20991231, newer than"),
    (GOOD[:-3], "never closed"),
    (_spaced("P9", "P9"), "more than one symbol named 'P9'"),
    (HEAD.format(v=20251024) + '(symbol "Kid" (extends "Nope")))', "extends 'Nope'"),
    (HEAD.format(v=20251024) + '(symbol "Kid" (extends "Kid")))', "extend itself"),
], ids=["newer", "truncated", "twice", "orphan", "cycle"])
def test_a_source_that_would_break_the_target_is_refused(tmp_path, source, match):
    _refused(tmp_path, _spaced("X"), source, match)


def test_a_result_that_differs_is_never_written(tmp_path, monkeypatch):
    from kicad_mcp.symbols import library_text
    real = library_text._splice
    monkeypatch.setattr(library_text, "_splice", lambda *a: real(*a).replace(
        '"A_1_1"', '"A_2_1"'))
    _refused(tmp_path, _spaced("A", "B"), GOOD, "would not hold the symbols of both")


def test_a_kept_symbol_whose_bytes_changed_is_never_written(tmp_path, monkeypatch):
    from kicad_mcp.symbols import library_text
    real = library_text._splice
    monkeypatch.setattr(library_text, "_splice", lambda *a: real(*a).replace(
        "(in_bom yes)", "(in_bom  yes)"))
    _refused(tmp_path, _spaced("A", "B"), GOOD, "would not hold the symbols of both")


# --- same name, derived symbols ------------------------------------------------

def test_the_same_symbol_again_changes_nothing(merge, tmp_path):
    text = render_library([_part("A"), _part("P9"), _part("B")]).replace("\t", "  ")
    lib, notes = merge(text)
    assert lib.read_text() == text and notes == []


def test_a_different_symbol_of_that_name_is_replaced_in_place_and_said(merge):
    lib, notes = merge(_spaced("A", "P9", "B", description="(("))
    text = lib.read_text()
    assert list(_extract_symbol_blocks(text)) == ["A", "P9", "B"]
    assert '"IN"' in text and text.startswith(HEAD.format(v=20211014))
    for name in "AB":
        assert (_extract_symbol_blocks(text)[name]
                == _extract_symbol_blocks(_spaced("A", "P9", "B", description="(("))[name])
    assert len(notes) == 1 and "different symbol 'P9'" in notes[0]


def test_without_notes_a_replacement_warns(tmp_path):
    lib = tmp_path / "l.kicad_sym"
    merge_into_library([_part("A")], lib)
    with pytest.warns(UserWarning, match="different symbol 'A'") as got:
        merge_into_library([_part("A", ("X", "Y", "Z"))], lib)
    assert got[0].filename == __file__


def test_generate_part_again_is_quiet_then_reports_a_users_symbol(tmp_path):
    lib = tmp_path / "lib"

    def run():
        return generate_part("LM358", out_dir=tmp_path / "out", library_dir=lib,
                             allow_fetch=False, footprint_lib_namespace="My")
    run()
    first = (lib / "My.kicad_sym").read_bytes()
    again = run()
    assert (lib / "My.kicad_sym").read_bytes() == first
    assert not any("different symbol" in w for w in again.warnings)
    (name,) = _extract_symbol_blocks(first.decode())
    (lib / "My.kicad_sym").write_text(_spaced(name))
    mine = run()
    assert any(f"different symbol {name!r}" in w for w in mine.warnings)


def test_a_derived_symbol_and_its_parent(merge, tmp_path):
    base = _spaced("Base")[:-2] + '  (symbol "Kid" (extends "Base"))\n)\n'
    lib, _ = merge(base)
    assert list(_extract_symbol_blocks(lib.read_text())) == ["Base", "Kid", "P9"]
    src = tmp_path / "kid2.kicad_sym"
    src.write_text(HEAD.format(v=20251024) + '\t(symbol "Kid2" (extends "Base"))\n)\n')
    merge_library_files(lib, src)  # the parent is in the target
    assert list(_extract_symbol_blocks(lib.read_text()))[-1] == "Kid2"


# --- the file ------------------------------------------------------------------

def test_mode_and_symlink_are_kept(tmp_path):
    real = tmp_path / "real" / "shared.kicad_sym"
    real.parent.mkdir()
    real.write_text(_spaced("A"))
    os.chmod(real, 0o640)
    link = tmp_path / "shared.kicad_sym"
    link.symlink_to(real)
    merge_into_library([_part("P9")], link)
    assert link.is_symlink()
    assert list(_extract_symbol_blocks(real.read_text())) == ["A", "P9"]
    assert stat.S_IMODE(real.stat().st_mode) == 0o640
    assert [p.name for p in real.parent.iterdir()] == [real.name]


def test_a_failed_write_leaves_the_target_and_no_temp_file(tmp_path, monkeypatch):
    lib = tmp_path / "shared.kicad_sym"
    lib.write_text(_spaced("A"))

    def fail(*_a):
        raise OSError("no")
    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError, match="no"):
        merge_into_library([_part("P9")], lib)
    assert lib.read_text() == _spaced("A")
    assert [p.name for p in tmp_path.iterdir()] == [lib.name]


@pytest.mark.parametrize("text", ["", "\n"])
def test_a_blank_file_is_a_new_library(merge, text):
    lib, _ = merge(text)
    assert lib.read_text() == GOOD


# --- the shared extractor --------------------------------------------------------

def test_extractor_reads_by_token():
    text = _spaced("A", "B", description="(").replace("\n", "\r\n")
    blocks = _extract_symbol_blocks("﻿" + text)
    assert list(blocks) == ["A", "B"]
    assert blocks["A"].startswith('  (symbol "A"') and blocks["A"].endswith("\n  )")
    assert "\r" not in blocks["A"]
    assert _extract_symbol_blocks("") == {}
    assert _extract_symbol_blocks("(kicad_sch (symbol \"A\"))") == {}
    assert list(_extract_symbol_blocks(text[:-20])) == ["A"]


@pytest.mark.parametrize("description", ["", "range (min"])
def test_kicad_builtin_takes_a_space_indented_symbol(tmp_path, description):
    root = tmp_path / "symbols"
    root.mkdir()
    text = _spaced("ZXCV1234", "ZXCV9999", description=description)
    text = text.replace('"Description"', '"Footprint"')
    (root / "Mine.kicad_sym").write_text(text)
    art = KicadBuiltinBackend(symbol_roots=[root], footprint_roots=[]).fetch(
        FootprintQuery(part_number="ZXCV9999"), tmp_path / "out")
    assert art.ok, art.reason
    got = Path(art.symbol_path).read_text()
    assert list(_extract_symbol_blocks(got)) == ["ZXCV9999"]
    assert got.endswith("\n)\n")
    assert _read_footprint_property(text, "ZXCV9999") == description


# --- KiCad reads the result --------------------------------------------------------

def _svgs(lib: Path, out: Path) -> dict[str, str]:
    r = subprocess.run(["kicad-cli", "sym", "export", "svg", "-o", str(out), str(lib)],
                       capture_output=True, text=True, timeout=120,
                       stdin=subprocess.DEVNULL, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    return {p.name: p.read_text().split("</title>", 1)[-1]
            for p in out.glob("*.svg")}


@need_kicad_cli
@pytest.mark.parametrize("text", [
    _spaced("A", "B"), _spaced("A", "B").replace("\n", "\r\n"),
    _spaced("A", "B", description="range (min"),
    _spaced("A", "B")[:-2] + '  (symbol "Kid" (extends "A"))\n)\n',
], ids=["v6-spaces", "crlf", "paren", "derived"])
def test_kicad_draws_the_same_symbols(merge, tmp_path, text):
    before = tmp_path / "before.kicad_sym"
    before.write_bytes(text.encode())
    alone = tmp_path / "alone.kicad_sym"
    alone.write_text(GOOD)
    want = {**_svgs(before, tmp_path / "o1"), **_svgs(alone, tmp_path / "o2")}
    lib, _ = merge(text)
    assert _svgs(lib, tmp_path / "o3") == want
    up = subprocess.run(["kicad-cli", "sym", "upgrade", "--force", str(lib)],
                        capture_output=True, text=True, timeout=120,
                        stdin=subprocess.DEVNULL, check=False)
    assert up.returncode == 0, up.stderr
    assert set(_extract_symbol_blocks(lib.read_text())) == {
        n.removesuffix("_unit1.svg") for n in want}
