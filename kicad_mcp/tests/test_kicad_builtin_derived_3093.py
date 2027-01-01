"""SR-3093: a derived stock symbol is handed over flattened, so KiCad loads it."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.extraction import generate_part
from kicad_mcp.extraction.generate_part_build import _extract_first_symbol_name
from kicad_mcp.footprints import FootprintQuery, KicadBuiltinBackend, kicad_builtin
from kicad_mcp.footprints.adopted import symbol_names
from kicad_mcp.symbols import merge_library_files
from kicad_mcp.symbols.derived import DerivedSymbolError, flatten_symbol

from .test_generate_part_adopted_legacy_3066 import _snapshot
from .test_generate_part_backend_notes_3057 import LEGACY

needs_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
STOCK = next((r for r in kicad_builtin._symbol_roots()
              if list(r.glob("*.kicad_symdir"))), None)
MOD = LEGACY.replace("(module easyeda2kicad:R", '(footprint "R"', 1)


def _prop(name: str, value: str, y: int = 0, private: str = "") -> str:
    return f'\t\t(property {private}"{name}" "{value}"\n\t\t\t(at 0 {y} 0)\n\t\t)\n'


def _pin(number: str, name: str, x: int = 0) -> str:
    return (f'\t\t\t(pin input line (at {x} 0 0) (length 2.54)\n'
            f'\t\t\t\t(name "{name}") (number "{number}"))\n')


# The pin name starts with "ROOT3093_", the property holds a parenthesis and a quote.
ROOT = (
    '\t(symbol "ROOT3093"\n\t\t(power global)\n\t\t(pin_names (offset 1.016))\n'
    '\t\t(exclude_from_sim yes)\n\t\t(in_bom no)\n\t\t(on_board yes)\n'
    '\t\t(in_pos_files no)\n'
    + _prop("Reference", "U", 1) + _prop("Value", "ROOT3093", 2)
    + _prop("Footprint", "Mine:R", 3) + _prop("Datasheet", "https://root", 4)
    + _prop("Description", r'the \"root\" (one', 5) + _prop("Note", "root's", 6)
    + _prop("ki_keywords", "root words") + _prop("ki_fp_filters", "R* Q*")
    + _prop("ki_locked", "")
    + '\t\t(symbol "ROOT3093_0_1"\n\t\t\t(rectangle (start -5 5) (end 5 -5)'
      ' (stroke (width 0) (type default)) (fill (type none)))\n\t\t)\n'
    + '\t\t(symbol "ROOT3093_1_1"\n\t\t\t(unit_name "gate")\n'
    + _pin("1", "ROOT3093_A", -10) + '\t\t)\n'
    + '\t\t(symbol "ROOT3093_2_1"\n' + _pin("2", "B", 10) + '\t\t)\n'
    + '\t\t(embedded_fonts no)\n\t)\n')


def _child(name: str, parent: str, *props: str) -> str:
    return f'\t(symbol "{name}"\n\t\t(extends "{parent}")\n{"".join(props)}\t)\n'


KID = _child(
    "KID3093", "ROOT3093", _prop("Reference", "Q", 11), _prop("Value", "KID3093", 12),
    _prop("Footprint", "", 13), _prop("Datasheet", "", 14),
    _prop("Description", "the kid", 15), _prop("Note", "", 16),
    _prop("Own", "kid's", 17, "private "), _prop("ki_keywords", ""),
    _prop("ki_fp_filters", "K*"))
KID2 = _child("KID3093B", "ROOT3093", _prop("Reference", "U"), _prop("Value", "KID3093B"),
              _prop("Footprint", "Mine:R"))
GRAND = _child("GRAND3093", "KID3093", _prop("Reference", "Q"),
               _prop("Value", "GRAND3093"), _prop("Datasheet", "https://grand"))
ALL = {"ROOT3093": ROOT, "KID3093": KID, "KID3093B": KID2, "GRAND3093": GRAND}


def _lib(*blocks: str, version: int = 20251024) -> str:
    return (f'(kicad_symbol_lib\n\t(version {version})\n'
            '\t(generator "kicad_symbol_editor")\n' + "".join(blocks) + ")\n")


def _write(root: Path, layout: str, blocks: dict[str, str]) -> Path:
    if layout == "monolithic":
        root.mkdir(parents=True)
        (root / "Mine.kicad_sym").write_text(_lib(*blocks.values()))
    else:
        (root / "Mine.kicad_symdir").mkdir(parents=True)
        for name, block in blocks.items():
            (root / "Mine.kicad_symdir" / f"{name}.kicad_sym").write_text(_lib(block))
    return root


@pytest.fixture(params=["per-symbol", "monolithic"])
def stock(request, tmp_path, monkeypatch) -> Path:
    root = _write(tmp_path / "libs" / "symbols", request.param, ALL)
    pretty = tmp_path / "libs" / "footprints" / "Mine.pretty"
    pretty.mkdir(parents=True)
    (pretty / "R.kicad_mod").write_text(MOD)
    monkeypatch.setattr(kicad_builtin, "_symbol_roots", lambda: [root])
    monkeypatch.delenv("KICAD_FOOTPRINT_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    return root


def _fetch(name: str, out: Path):
    return KicadBuiltinBackend().fetch(FootprintQuery(part_number=name), out)


def _symbol(path: Path) -> list:
    root = sexpr.loads(path.read_text())
    [sym] = [n for n in root if sexpr.tag_of(n) == "symbol"]
    return sym


def _props(sym: list) -> dict[str, tuple[str, int]]:
    """``{name: (value, y)}``, of private ones too."""
    out = {}
    for p in sym:
        if sexpr.tag_of(p) == "property":
            name, value = [a for a in p[1:] if not sexpr.tag_of([a]) and isinstance(a, str)]
            out[name] = (value, sexpr.first(p, "at")[2])
    return out


def _flag(sym: list, tag: str) -> str | None:
    node = sexpr.first(sym, tag)
    return None if node is None else sexpr.tag_of(node[1:2])


def test_the_fields_are_the_derived_symbols_else_the_parents(stock, tmp_path):
    art = _fetch("KID3093", tmp_path / "o")
    sym = _symbol(art.symbol_path)
    assert _props(sym) == {
        "Reference": ("Q", 11), "Value": ("KID3093", 12),
        "Footprint": ("Mine:R", 3), "Datasheet": ("https://root", 4),  # empty: inherited
        "Description": ("the kid", 15), "Own": ("kid's", 17),
        "Note": ("", 16),  # an empty user field is the derived symbol's own
        "ki_keywords": ("root words", 0), "ki_fp_filters": ("K*", 0),
        "ki_locked": ("", 0)}
    assert '(property private "Own"' in art.symbol_path.read_text()
    # the footprint it inherits is the footprint it has
    assert art.raw_metadata["footprint_id"] == "Mine:R" and art.kicad_mod_path.is_file()


def test_all_else_is_the_roots(stock, tmp_path):
    sym = _symbol(_fetch("KID3093", tmp_path / "o").symbol_path)
    root = sexpr.loads(ROOT)
    assert sexpr.first(sym, "extends") is None
    for tag in ("power", "pin_names", "exclude_from_sim", "in_bom", "on_board",
                "in_pos_files", "embedded_fonts"):
        assert sexpr.first(sym, tag) == sexpr.first(root, tag) is not None
    units, want = ([n for n in s if sexpr.tag_of(n) == "symbol"] for s in (sym, root))
    assert [u[1] for u in units] == ["KID3093_0_1", "KID3093_1_1", "KID3093_2_1"]
    # pins and graphics untouched, the pin called "ROOT3093_A" included
    assert [u[2:] for u in units] == [u[2:] for u in want]


def test_a_chain_is_applied_from_the_root_down(stock, tmp_path):
    sym = _symbol(_fetch("GRAND3093", tmp_path / "o").symbol_path)
    props = _props(sym)
    assert props["Datasheet"] == ("https://grand", 0)
    assert props["Description"] == ("the kid", 15) and props["Own"][0] == "kid's"
    assert props["Footprint"] == ("Mine:R", 3) and props["ki_fp_filters"][0] == "K*"
    # KiCad takes three flags from the immediate parent, which states none
    # (LIB_SYMBOL::Flatten), and the fourth from the root.
    assert [_flag(sym, t) for t in ("exclude_from_sim", "in_bom", "on_board",
                                    "in_pos_files")] == [None, None, None, "no"]
    assert [u[1] for u in sym if sexpr.tag_of(u) == "symbol"][1] == "GRAND3093_1_1"


@pytest.mark.parametrize("name", ["KID3093", "GRAND3093"])
def test_one_symbol_named_as_the_derived_one(stock, tmp_path, name):
    before = _snapshot(tmp_path / "libs")
    art = _fetch(name, tmp_path / "o")
    assert symbol_names(art.symbol_path) == [name]
    assert _extract_first_symbol_name(art.symbol_path) == name
    assert art.raw_metadata["symbol_name"] == name
    assert _snapshot(tmp_path / "libs") == before


def test_a_symbol_that_is_not_derived_is_handed_over_as_before(stock, tmp_path):
    got = _fetch("ROOT3093", tmp_path / "o").symbol_path.read_text()
    assert ROOT in got
    src = next(stock.rglob("*.kicad_sym"))
    if src.parent != stock:
        assert got == (src.parent / "ROOT3093.kicad_sym").read_text()


def test_two_children_of_one_parent_register_in_one_library(stock, tmp_path):
    lib = tmp_path / "shared"
    for name in ("KID3093", "KID3093B", "GRAND3093", "KID3093"):
        res = generate_part(name, out_dir=tmp_path / "out", library_dir=lib,
                            allow_fetch=False, allow_extract=False,
                            allow_lcsc_fallback=False, footprint_lib_namespace="ns")
        assert res.ok and res.source == "kicad_builtin", res.error
        assert any("registered with HTTP library" in w for w in res.warnings), res.warnings
    shared = lib / "ns.kicad_sym"
    assert symbol_names(shared) == ["KID3093", "KID3093B", "GRAND3093"]
    entries = json.dumps([json.loads(p.read_text()) for p in lib.rglob("*.json")])
    assert all(f'"{n}"' in entries for n in ("KID3093", "KID3093B", "GRAND3093"))
    if shutil.which("kicad-cli"):
        assert len(_svgs(shared, tmp_path / "svg")) == 6  # two units each


# --- SR-3077 -------------------------------------------------------------------

def test_the_librarys_own_file_is_kept_and_not_named(stock, tmp_path):
    """The derived symbol's own file does not load, so it is not its symbol file."""
    out = next(stock.rglob("*.kicad_sym")).parent
    if out != stock:
        dst = out / "KID3093.kicad_sym"
    else:
        dst = stock / "KID3093.kicad_sym"
        shutil.copyfile(stock / "Mine.kicad_sym", dst)
    before = _snapshot(tmp_path / "libs")
    art = _fetch("KID3093", out)
    assert art.ok and art.symbol_path is None
    assert art.raw_metadata["warnings"] and str(dst) in art.raw_metadata["warnings"][0]
    assert before.items() <= _snapshot(tmp_path / "libs").items()


def test_an_earlier_output_without_a_note_is_kept(stock, tmp_path):
    """It cannot be told from the user's own file (#59); the whole symbol goes beside it."""
    old = tmp_path / "o" / "KID3093.kicad_sym"
    old.parent.mkdir()
    old.write_text(_lib(KID))  # what a fetch used to write
    for _ in range(2):
        art = _fetch("KID3093", tmp_path / "o")
        assert art.symbol_path == old.with_name("KID3093_silkrein.kicad_sym")
        assert old.read_text() == _lib(KID)
        assert "extends" not in art.symbol_path.read_text()
        assert str(old) in art.raw_metadata["warnings"][0]


# --- refused -------------------------------------------------------------------

BROKEN = {
    "missing": ({"KID3093": KID}, "extends 'ROOT3093', which is not in its library"),
    "missing-far": ({"GRAND3093": GRAND, "KID3093": KID}, "'KID3093' extends 'ROOT3093'"),
    "itself": ({"KID3093": _child("KID3093", "KID3093")}, "extends itself"),
    "cycle": ({"KID3093": _child("KID3093", "OTHER"), "OTHER": _child("OTHER", "THIRD"),
               "THIRD": _child("THIRD", "OTHER")}, "extends itself: KID3093 -> OTHER"),
    "unit": ({"KID3093": KID, "ROOT3093": ROOT.replace("ROOT3093_2_1", "ROOT3093")},
             "no unit number"),
}


@pytest.mark.parametrize("layout", ["per-symbol", "monolithic"])
@pytest.mark.parametrize("case", BROKEN)
def test_a_broken_chain_is_a_failure_and_writes_nothing(case, layout, tmp_path, monkeypatch):
    blocks, why = BROKEN[case]
    root = _write(tmp_path / "libs", layout, blocks)
    name = "GRAND3093" if "GRAND3093" in blocks else "KID3093"
    monkeypatch.setattr(kicad_builtin, "_symbol_roots", lambda: [root])
    monkeypatch.chdir(tmp_path)
    art = _fetch(name, tmp_path / "o")
    assert not art.ok and art.symbol_path is None and art.kicad_mod_path is None
    assert why in art.reason and f"Mine:{name}" in art.reason
    assert not list((tmp_path / "o").iterdir())
    res = generate_part(name, out_dir=tmp_path / "p", allow_fetch=False,
                        allow_extract=False, allow_lcsc_fallback=False)
    assert why in res.error
    assert not res.ok and not list((tmp_path / "p").rglob("*.kicad_sym"))


def test_files_of_different_formats_are_not_mixed(tmp_path):
    root = _write(tmp_path / "libs", "per-symbol", {"KID3093": KID, "ROOT3093": ROOT})
    d = root / "Mine.kicad_symdir"
    (d / "ROOT3093.kicad_sym").write_text(_lib(ROOT, version=20241209))
    with pytest.raises(DerivedSymbolError, match=r"format 20251024 .* 20241209"):
        flatten_symbol(d / "KID3093.kicad_sym", "KID3093")


# --- how a library is written --------------------------------------------------

def _flat(path: Path, name: str = "KID3093") -> list:
    text = flatten_symbol(path, name)
    assert text is not None
    out = path.parent.parent / "flat.kicad_sym"
    out.write_text(text)
    return _symbol(out)


@pytest.mark.parametrize("edit", [
    lambda t: t.replace("\t", "  "), lambda t: t.replace("\n", "\r\n"),
    lambda t: " ".join(t.split()), lambda t: "﻿" + t,
    lambda t: t.replace("\t(symbol", "# a ( comment \"\n\t(symbol"),
], ids=["spaces", "crlf", "one-line", "bom", "comments"])
def test_the_layout_of_the_text_means_nothing(tmp_path, edit):
    lib = tmp_path / "l" / "Mine.kicad_sym"
    lib.parent.mkdir()
    lib.write_text(_lib(ROOT, KID))
    want = _flat(lib)
    lib.write_bytes(edit(_lib(ROOT, KID)).encode())
    assert _flat(lib) == want


def test_a_tilde_is_empty_in_an_older_format_only(tmp_path):
    lib = tmp_path / "l" / "Mine.kicad_sym"
    lib.parent.mkdir()
    kid = _child("KID3093", "ROOT3093", _prop("Datasheet", "~"))
    for version, want in ((20211014, "https://root"), (20251024, "~")):
        lib.write_text(_lib(ROOT, kid, version=version))
        assert _props(_flat(lib))["Datasheet"][0] == want


def test_a_parent_in_a_file_of_another_name(tmp_path):
    d = _write(tmp_path / "libs", "per-symbol", {"KID3093": KID, "ROOT3093": ROOT})
    d /= "Mine.kicad_symdir"
    (d / "ROOT3093.kicad_sym").rename(d / "Base.kicad_sym")
    assert _props(_flat(d / "KID3093.kicad_sym"))["Footprint"][0] == "Mine:R"


def test_a_parents_name_is_not_a_path(tmp_path):
    d = _write(tmp_path / "libs", "per-symbol", {"KID3093": _child("KID3093", "../ROOT3093")})
    (d / "ROOT3093.kicad_sym").write_text(_lib(ROOT.replace("ROOT3093", "../ROOT3093")))
    with pytest.raises(DerivedSymbolError, match="not in its library"):
        flatten_symbol(d / "Mine.kicad_symdir" / "KID3093.kicad_sym", "KID3093")


@pytest.mark.parametrize("written", ["A/B3093", "A{slash}B3093"])
def test_an_escaped_slash_is_a_slash(tmp_path, written):
    kid = KID.replace('"ROOT3093"', f'"{written}"')
    d = _write(tmp_path / "libs", "per-symbol", {
        "KID3093": kid, "A{slash}B3093": ROOT.replace("ROOT3093", "A{slash}B3093")})
    sym = _flat(d / "Mine.kicad_symdir" / "KID3093.kicad_sym")
    assert next(u[1] for u in sym if sexpr.tag_of(u) == "symbol") == "KID3093_0_1"


def test_embedded_files_of_both(tmp_path):
    def emb(*names: str, data: str) -> str:
        return ("\t\t(embedded_files\n" + "".join(
            f'\t\t\t(file (name "{n}") (type datasheet) (data |{data}|))\n' for n in names)
            + "\t\t)\n")
    root = ROOT.removesuffix("\t)\n") + emb("a.pdf", "b.pdf", data="root") + "\t)\n"
    kid = _child("KID3093", "ROOT3093", emb("b.pdf", "c.pdf", data="kid"))
    lib = tmp_path / "l" / "Mine.kicad_sym"
    lib.parent.mkdir()
    lib.write_text(_lib(root, kid))
    text = flatten_symbol(lib, "KID3093")
    assert text.count("(embedded_files") == 1 and text.count("|root|") == 2
    assert text.index('"a.pdf"') < text.index('"b.pdf"') < text.index('"c.pdf"')


# --- KiCad -------------------------------------------------------------------

def _svgs(lib: Path, out: Path) -> dict[str, str]:
    r = subprocess.run(["kicad-cli", "sym", "export", "svg", "-o", str(out), str(lib)],
                       capture_output=True, text=True, timeout=120,
                       stdin=subprocess.DEVNULL, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    return {p.name: p.read_text().split("</title>", 1)[-1] for p in out.glob("*.svg")}


@needs_cli
def test_kicad_loads_it_and_draws_the_same(tmp_path):
    """One-unit symbols that state each visible field: of a derived symbol
    kicad-cli draws no inherited field and letters no unit."""
    one = ROOT.replace('(symbol "ROOT3093_2_1"', '(symbol "ROOT3093_1_1"', 1)
    fields = [_prop(n, f"{n}'s", 3 * i) for i, n in enumerate(
        ("Reference", "Value", "Footprint", "Datasheet", "Description", "Note"))]
    blocks = [_child("KID3093", "ROOT3093", *fields),
              _child("GRAND3093", "KID3093", *fields[::-1])]
    lib = tmp_path / "Mine.kicad_sym"
    lib.write_text(_lib(one, *blocks))
    want = _svgs(lib, tmp_path / "o1")
    del want["ROOT3093_unit1.svg"]
    flat = tmp_path / "flat.kicad_sym"
    for name in ("KID3093", "GRAND3093"):
        src = tmp_path / f"{name}.kicad_sym"
        src.write_text(flatten_symbol(lib, name))
        merge_library_files(flat, src)
    assert _svgs(flat, tmp_path / "o2") == want != {}
    # What was handed over before: the derived symbol without its parent. In a
    # directory of its own, because KiCad 10.0.9 resolves a missing parent
    # from a sibling .kicad_sym in the same directory (Mine.kicad_sym holds
    # ROOT3093), and 10.0.0 does not (#100).
    alone = tmp_path / "handed_over" / "alone.kicad_sym"
    alone.parent.mkdir()
    alone.write_text(_lib(KID))
    with pytest.raises(AssertionError):
        _svgs(alone, tmp_path / "o3")


def _mismatches(lib: Path, symbols: dict[str, str], tmp_path: Path) -> list[str]:
    """The symbols of which KiCad says that the one in the schematic is not the
    library's, flattened by KiCad: keywords, filters, the text of the fields."""
    uid = "00000000-0000-0000-0000-00000000000"
    placed = "".join(
        f'(symbol (lib_id "Mine:{n}") (at {50 * i + 50} 50 0) (unit 1) (uuid "{uid}{i + 2}")'
        f' (property "Reference" "Q{i + 1}" (at 0 0 0)) (property "Value" "{n}" (at 0 0 0))'
        f' (instances (project "t" (path "/{uid}1" (reference "Q{i + 1}") (unit 1)))))\n'
        for i, n in enumerate(symbols))
    embedded = "".join(
        s[s.index("\t(symbol"):s.rindex(")")].replace(f'"{n}"', f'"Mine:{n}"', 1)
        for n, s in symbols.items())
    d = tmp_path / "erc"
    d.mkdir(exist_ok=True)
    (d / "t.kicad_sch").write_text(
        f'(kicad_sch (version 20250114) (generator "eeschema") (uuid "{uid}1") (paper "A3")\n'
        f'(lib_symbols\n{embedded})\n{placed}(sheet_instances (path "/" (page "1"))))')
    (d / "t.kicad_pro").write_text("{}")
    (d / "sym-lib-table").write_text(
        f'(sym_lib_table (version 7) (lib (name "Mine")(type "KiCad")(uri "{lib}")'
        '(options "")(descr "")))')
    r = subprocess.run(
        ["kicad-cli", "sch", "erc", "--severity-all", "--format", "json", "-o",
         str(d / "erc.json"), str(d / "t.kicad_sch")],
        capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    said = [v for s in json.loads((d / "erc.json").read_text())["sheets"]
            for v in s["violations"] if v["type"].startswith("lib_symbol")]
    assert {v["type"] for v in said} <= {"lib_symbol_mismatch"}, said
    return sorted(v["description"].split("'")[1] for v in said)


@needs_cli
def test_kicads_own_flatten_agrees(stock, tmp_path):
    lib = next(stock.iterdir())
    names = ["GRAND3093", "KID3093", "KID3093B"]
    ours = {n: flatten_symbol(lib / f"{n}.kicad_sym" if lib.is_dir() else lib, n)
            for n in names}
    assert _mismatches(lib, ours, tmp_path) == []
    for was, now in (("root words", "other words"), ("K*", "R*"), ("the kid", "the root")):
        wrong = {n: s.replace(f'"{was}"', f'"{now}"') for n, s in ours.items()}
        assert _mismatches(lib, wrong, tmp_path) == [n for n in names if wrong[n] != ours[n]]


@needs_cli
@pytest.mark.skipif(STOCK is None, reason="KiCad 10 stock libraries not installed")
@pytest.mark.parametrize("part", [
    "Regulator_Linear:AMS1117-3.3", "Amplifier_Operational:LM358", "Transistor_FET:2N7002"])
def test_a_stock_part_has_its_root_parents_pins(part, tmp_path):
    lib, name = part.split(":")
    src = STOCK / f"{lib}.kicad_symdir" / f"{name}.kicad_sym"
    out = tmp_path / "flat.kicad_sym"
    out.write_text(flatten_symbol(src, name))
    root = _symbol(src)
    while (parent := sexpr.value_of(root, "extends")) is not None:
        root = _symbol(src.with_name(f"{parent}.kicad_sym"))

    def units(sym):
        return [u[2:] for u in sym if sexpr.tag_of(u) == "symbol"]
    assert units(_symbol(out)) == units(root) != []
    assert symbol_names(out) == [name] and _svgs(out, tmp_path / "svg")
