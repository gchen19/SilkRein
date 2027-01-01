"""SR-3077 — a fetch never writes over a file of the libraries it reads from, nor
over a file in a ``.pretty`` that no earlier fetch wrote there.

Through the registered MCP tools with the real backend over user library roots.
``library_dir`` is not an MCP argument, so those rows call the function.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from kicad_mcp.extraction import generate_part
from kicad_mcp.footprints import FootprintQuery, KicadBuiltinBackend, kicad_builtin
from kicad_mcp.footprints.adopted import symbol_names

from .test_generate_part_adopted_legacy_3066 import _snapshot, _tool, needs_cli
from .test_generate_part_backend_notes_3057 import LEGACY

PART = "PART3077"
CURRENT = LEGACY.replace("(module easyeda2kicad:R", '(footprint "R"', 1)
OTHER_FP = CURRENT.replace('(footprint "R"', '(footprint "SOMETHING_ELSE"')


def _sym(name: str, fp: str = "") -> str:
    return (f'\t(symbol "{name}"\n\t\t(property "Reference" "U" (at 0 0 0))\n'
            f'\t\t(property "Footprint" "{fp}" (at 0 0 0))\n\t)\n')


def _lib(*syms: str) -> str:
    return ('(kicad_symbol_lib\n\t(version 20251024)\n'
            '\t(generator "kicad_symbol_editor")\n' + "".join(syms) + ")\n")


def _put(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


@pytest.fixture
def roots(tmp_path, monkeypatch):
    """``S``: a symbol root, a whole library named like the part. ``S2``: a
    second one. ``R``: the footprint root."""
    s, s2, r = (tmp_path / "libs" / n for n in ("S", "S2", "R"))
    _put(s / f"{PART}.kicad_sym",
         _lib(_sym("OTHER"), _sym(PART, f"{PART}:{PART}"), _sym("ZZZ")))
    s2.mkdir()
    _put(r / f"{PART}.pretty" / f"{PART}.kicad_mod", CURRENT)
    monkeypatch.setattr(kicad_builtin, "_symbol_roots", lambda: [s, s2])
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(r))
    monkeypatch.chdir(tmp_path)  # no checkpoint, no local PDF
    return s, s2, r


def _part(out_dir: Path, **kw) -> dict:
    return _tool("generate_part", part_number=PART, out_dir=str(out_dir),
                 allow_fetch=False, allow_extract=False, attach_3d=False,
                 allow_lcsc_fallback=False, **kw)


def _fetch(pretty: Path, **kw) -> dict:
    return _tool("fetch_footprint", part_number=PART, pretty_dir=str(pretty),
                 backend="kicad_builtin", **kw)


def _said(out: dict, path: Path) -> list[str]:
    return [w for w in out["warnings"] if str(path) in w and "not " in w]


def _unchanged(before: dict, root: Path) -> bool:
    """Every file that was there, byte and mtime."""
    return before.items() <= _snapshot(root).items()


# --- generate_part -----------------------------------------------------------

def test_a_whole_library_is_not_replaced_by_one_symbol(roots, tmp_path):
    s, _, _ = roots
    before = _snapshot(tmp_path / "libs")
    out = _part(s)
    assert out["ok"] and out["source"] == "kicad_builtin", out
    assert _unchanged(before, tmp_path / "libs")
    assert out["kicad_sym_path"] is None  # three symbols: not this part's file
    [said] = _said(out, s / f"{PART}.kicad_sym")
    assert f"'{PART}:{PART}'" in said
    assert Path(out["kicad_mod_path"]).read_text() == CURRENT


def test_a_symbol_only_hit_does_not_replace_the_library_either(roots, tmp_path):
    """The tier falls through without a footprint, but it has fetched by then."""
    s, _, r = roots
    (r / f"{PART}.pretty" / f"{PART}.kicad_mod").unlink()
    before = _snapshot(tmp_path / "libs")
    assert not _part(s)["ok"]
    assert _unchanged(before, tmp_path / "libs")


def test_the_librarys_own_footprint_is_named_not_copied_over_itself(roots, tmp_path):
    _, _, r = roots
    before = _snapshot(tmp_path / "libs")
    out = _part(r)
    own = r / f"{PART}.pretty" / f"{PART}.kicad_mod"
    assert out["ok"] and out["kicad_mod_path"] == str(own), out
    assert _unchanged(before, tmp_path / "libs")
    assert len(_said(out, own)) == 1
    assert symbol_names(Path(out["kicad_sym_path"])) == [PART]


@needs_cli
def test_a_legacy_footprint_of_the_library_is_reported_not_upgraded(roots, tmp_path):
    _, _, r = roots
    own = _put(r / f"{PART}.pretty" / f"{PART}.kicad_mod", LEGACY)
    before = _snapshot(tmp_path / "libs")
    out = _part(r)
    assert _unchanged(before, tmp_path / "libs")
    note = [w for w in out["warnings"] if "was not upgraded" in w]
    assert len(note) == 1 and "the library's own file" in note[0], out["warnings"]
    assert str(own) in note[0] and "bundle" not in note[0]


@pytest.mark.parametrize("where", ["S", "S2", "R"])
def test_no_root_is_written_not_only_the_matched_one(where, roots, tmp_path):
    """The part is matched in ``S``; the path is another root's library, of one
    symbol, which is not our earlier output because it is in a root."""
    s, s2, r = roots
    _put(s / "Mine.kicad_symdir" / f"{PART}.kicad_sym", _lib(_sym(PART, f"{PART}:{PART}")))
    (s / f"{PART}.kicad_sym").unlink()
    root = {"S": s, "S2": s2, "R": r}[where]
    theirs = _put(root / f"{PART}.kicad_sym", _lib(_sym("UNRELATED")))
    before = _snapshot(tmp_path / "libs")
    out = _part(root)
    assert out["ok"], out
    assert _unchanged(before, tmp_path / "libs")
    assert len(_said(out, theirs)) == 1
    # the matched file holds that one symbol, so it can be named
    assert out["kicad_sym_path"] == str(s / "Mine.kicad_symdir" / f"{PART}.kicad_sym")


def test_another_librarys_footprint_is_kept_and_not_taken_for_the_parts(
        roots, tmp_path):
    """out_dir = R, and R/<part>.pretty/A is not the Mine:A the symbol names."""
    s, _, r = roots
    _put(s / f"{PART}.kicad_sym", _lib(_sym(PART, "Mine:A")))
    theirs = _put(r / f"{PART}.pretty" / "A.kicad_mod", OTHER_FP)
    source = _put(r / "Mine.pretty" / "A.kicad_mod", CURRENT)
    before = _snapshot(tmp_path / "libs")
    out = _part(r)
    assert out["ok"] and out["kicad_mod_path"] == str(source), out
    assert _unchanged(before, tmp_path / "libs")
    assert len(_said(out, theirs)) == 1


@pytest.mark.parametrize("link", [os.symlink, os.link], ids=["symlink", "hardlink"])
def test_a_link_to_a_library_file_is_not_written_through(link, roots, tmp_path):
    s, _, r = roots
    out_dir = tmp_path / "out"
    (out_dir / f"{PART}.pretty").mkdir(parents=True)
    sym, mod = out_dir / f"{PART}.kicad_sym", out_dir / f"{PART}.pretty" / f"{PART}.kicad_mod"
    link(s / f"{PART}.kicad_sym", sym)
    link(r / f"{PART}.pretty" / f"{PART}.kicad_mod", mod)
    before = _snapshot(tmp_path / "libs")
    out = _part(out_dir)
    assert out["ok"], out
    assert _snapshot(tmp_path / "libs") == before
    assert out["kicad_sym_path"] is None and out["kicad_mod_path"] == str(mod)
    assert len(_said(out, sym)) == len(_said(out, mod)) == 1


@pytest.mark.parametrize("text,n", [
    (_lib(_sym("A"), _sym("B")), "2 symbols"),
    (_lib(_sym("A"), _sym("B")).replace("\t", "  "), "2 symbols"),
    ("not a library", "can be read")], ids=["tabs", "spaces", "unreadable"])
def test_a_whole_library_outside_every_root_is_kept_too(text, n, roots, tmp_path):
    theirs = _put(tmp_path / "mylibs" / f"{PART}.kicad_sym", text)
    out = _part(theirs.parent)
    assert out["ok"] and theirs.read_text() == text
    assert n in _said(out, theirs)[0]
    assert out["kicad_sym_path"] == str(theirs.with_name(f"{PART}_silkrein.kicad_sym"))  # #59
    assert symbol_names(Path(out["kicad_sym_path"])) == [PART]


def test_our_own_earlier_output_is_overwritten(roots, tmp_path):
    s, _, r = roots
    out = _part(tmp_path / "out")
    assert out["ok"]
    sym, mod = Path(out["kicad_sym_path"]), Path(out["kicad_mod_path"])
    _put(s / f"{PART}.kicad_sym", _lib(_sym("OTHER"), _sym(PART, f"{PART}:{PART}")
                                      .replace('"U"', '"Q"')))
    _put(r / f"{PART}.pretty" / f"{PART}.kicad_mod", OTHER_FP)
    again = _part(tmp_path / "out")
    assert (again["kicad_sym_path"], again["kicad_mod_path"]) == (str(sym), str(mod))
    assert '"Q"' in sym.read_text() and mod.read_text() == OTHER_FP
    assert symbol_names(sym) == [PART]
    assert not [w for w in again["warnings"] if "not written" in w]


def test_a_rerun_in_a_root_names_the_same_part(roots, tmp_path):
    """out_dir = the second symbol root: the first run's file becomes a library."""
    _, s2, _ = roots
    first = _part(s2)
    assert first["ok"] and not _said(first, s2)
    before = _snapshot(tmp_path / "libs")
    again = _part(s2)
    assert again["kicad_sym_path"] == first["kicad_sym_path"]
    assert Path(again["kicad_mod_path"]).read_text() == CURRENT
    assert _unchanged(before, tmp_path / "libs")


# --- the shared library ------------------------------------------------------

def _register(out_dir: Path, lib: Path, ns: str):
    return generate_part(
        PART, out_dir=out_dir, library_dir=lib, footprint_lib_namespace=ns,
        allow_fetch=False, allow_extract=False, allow_lcsc_fallback=False)


def test_a_whole_library_is_not_merged_into_the_shared_one(roots, tmp_path):
    s, _, _ = roots
    lib = tmp_path / "shared"
    res = _register(s, lib, "ns")
    assert res.ok and res.kicad_sym_path is None
    assert not lib.exists()
    assert sum("was not registered" in w for w in res.warnings) == 1


def test_a_shared_library_that_is_the_users_is_not_written(roots, tmp_path):
    s, _, _ = roots
    before = _snapshot(tmp_path / "libs")
    res = _register(tmp_path / "out", s, PART)
    assert res.ok
    assert _snapshot(tmp_path / "libs") == before  # no catalog either
    assert sum("was not registered" in w for w in res.warnings) == 1


def test_a_shared_footprint_that_is_the_users_is_not_written(roots, tmp_path):
    _, _, r = roots
    _put(r / "Mine.pretty" / f"{PART}.kicad_mod", OTHER_FP)
    before = _snapshot(tmp_path / "libs")
    res = _register(tmp_path / "out", r, "Mine")
    assert res.ok and _snapshot(tmp_path / "libs") == before
    assert sum("was not registered" in w for w in res.warnings) == 1


def test_our_shared_library_in_a_configured_root_keeps_growing(
        roots, tmp_path, monkeypatch):
    _, s2, _ = roots
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(s2))
    _put(s2 / f"{PART}.pretty" / f"{PART}.kicad_mod", CURRENT)
    for mod in (CURRENT, OTHER_FP):
        _put(s2 / f"{PART}.pretty" / f"{PART}.kicad_mod", mod)
        res = _register(tmp_path / "out", s2, "kicad_mcp_generated")
        assert res.ok and not any("not registered" in w for w in res.warnings)
        shared = s2 / "kicad_mcp_generated.pretty" / f"{PART}.kicad_mod"
        assert shared.read_text() == mod
    assert symbol_names(s2 / "kicad_mcp_generated.kicad_sym") == [PART]


# --- fetch_footprint ---------------------------------------------------------

def test_fetch_footprint_into_the_symbol_root(roots, tmp_path):
    s, _, _ = roots
    before = _snapshot(tmp_path / "libs")
    out = _fetch(s)
    assert out["ok"] and out["symbol_path"] == str(s / f"{PART}_silkrein.kicad_sym"), out
    assert _unchanged(before, tmp_path / "libs")
    assert len(_said(out, s / f"{PART}.kicad_sym")) == 1
    assert Path(out["kicad_mod_path"]).read_text() == CURRENT


@pytest.mark.parametrize("mod", [CURRENT, LEGACY], ids=["current", "legacy"])
def test_fetch_footprint_into_the_footprints_own_library(mod, roots, tmp_path):
    _, _, r = roots
    own = _put(r / f"{PART}.pretty" / f"{PART}.kicad_mod", mod)
    before = _snapshot(tmp_path / "libs")
    for _ in range(2):  # the sidecar of the first must not claim the file
        out = _fetch(own.parent)
        assert out["ok"] and out["kicad_mod_path"] == str(own), out
        assert _unchanged(before, tmp_path / "libs")
    upgraded = [w for w in out["warnings"] if "was not upgraded" in w]
    assert len(upgraded) == (mod is LEGACY)
    assert all("the library's own file" in w for w in upgraded)


def test_fetch_footprint_keeps_a_file_no_fetch_wrote(roots, tmp_path):
    pretty = tmp_path / "mine.pretty"
    theirs = _put(pretty / f"{PART}.kicad_mod", OTHER_FP)
    for _ in range(2):
        out = _fetch(pretty)
        assert out["ok"] and theirs.read_text() == OTHER_FP
        beside = pretty / f"{PART}_silkrein.kicad_mod"     # #59
        assert out["kicad_mod_path"] == str(beside) and beside.read_text() == CURRENT
        assert len(_said(out, theirs)) == 1 and len(out["warnings"]) == 1
    prov = json.loads((pretty / f"{PART}.provenance.json").read_text())
    assert prov["files"]["kicad_mod"] == beside.name and prov["kept"] == [theirs.name]


def test_fetch_footprint_overwrites_its_own_earlier_output(roots, tmp_path):
    _, _, r = roots
    pretty = r / "mine.pretty"  # in a configured root, at that
    first = _fetch(pretty)
    assert "kept" not in json.loads((pretty / f"{PART}.provenance.json").read_text())
    _put(r / f"{PART}.pretty" / f"{PART}.kicad_mod", OTHER_FP)
    again = _fetch(pretty)
    assert again["kicad_mod_path"] == first["kicad_mod_path"]
    assert Path(again["kicad_mod_path"]).read_text() == OTHER_FP
    assert again["warnings"] == first["warnings"] == []


@pytest.mark.parametrize("link", [os.symlink, os.link], ids=["symlink", "hardlink"])
def test_fetch_footprint_does_not_write_through_a_link(link, roots, tmp_path):
    _, _, r = roots
    pretty = tmp_path / "mine.pretty"
    mod = Path(_fetch(pretty)["kicad_mod_path"])
    theirs = _put(r / "Mine.pretty" / "A.kicad_mod", OTHER_FP)
    mod.unlink()
    link(theirs, mod)
    before = _snapshot(tmp_path / "libs")
    out = _fetch(pretty)
    assert out["ok"] and out["kicad_mod_path"] == str(pretty / f"{PART}_silkrein.kicad_mod")
    assert _snapshot(tmp_path / "libs") == before
    assert len(_said(out, mod)) == 1


# --- cost and shape ----------------------------------------------------------

def test_nothing_is_listed_when_no_output_path_exists(roots, tmp_path, monkeypatch):
    monkeypatch.setattr(kicad_builtin, "library_inodes", lambda _r: pytest.fail("listed"))
    art = KicadBuiltinBackend().fetch(FootprintQuery(part_number=PART), tmp_path / "o")
    assert art.ok and "warnings" not in art.raw_metadata
