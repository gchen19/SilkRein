"""SR-3066 — an adopted vendor footprint in the legacy ``(module …)`` form is
upgraded, or reported, by every ``generate_part`` tier that adopts one.

Through the registered MCP tools, real backends, offline: DigiKey's HTTP
helpers are the only thing replaced. ``library_dir`` is not an MCP argument, so
those rows call ``generate_part`` itself.
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import shutil
import zipfile
from pathlib import Path

import pytest

from kicad_mcp import server
from kicad_mcp.extraction import generate_part
from kicad_mcp.footprints import (
    FootprintArtifact,
    LCSCBackend,
    digikey,
    kicad_builtin,
)

from .test_generate_part_backend_notes_3057 import LEGACY, SYMBOL, _build, no_kicad_cli

__all__ = ["no_kicad_cli"]  # a fixture

needs_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
TIERS = ("ultralibrarian", "ultralibrarian_zip", "digikey", "kicad_builtin")
PART = "PART3066"


def _tool(name: str, **kw) -> dict:
    return asyncio.run(server.mcp._tool_manager.call_tool(name, kw))


def _bundle(root: Path, mod: str | bytes = LEGACY) -> Path:
    """An Ultra Librarian export: the part's footprint and a neighbour's."""
    pretty = root / "bundle" / "KiCADv5" / "footprints.pretty"
    pretty.mkdir(parents=True)
    data = mod.encode() if isinstance(mod, str) else mod
    (pretty / "A.kicad_mod").write_bytes(data)
    (pretty / "B.kicad_mod").write_bytes(data)
    (pretty.parent / "s.kicad_sym").write_text(SYMBOL)
    return root / "bundle"


def _zip(bundle: Path) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for p in sorted(bundle.rglob("*")):
            if p.is_file():
                zf.writestr(str(p.relative_to(bundle)), p.read_bytes())
    return buf.getvalue()


def _mock_digikey(monkeypatch, zip_bytes: bytes, tmp_path: Path) -> None:
    monkeypatch.setenv("DIGIKEY_CLIENT_ID", "x")
    monkeypatch.setenv("DIGIKEY_CLIENT_SECRET", "y")
    init = digikey.DigiKeyBackend.__init__
    monkeypatch.setattr(digikey.DigiKeyBackend, "__init__", lambda self: init(
        self, token_cache_path=tmp_path / "token.json"))
    for name, value in (
            ("_http_post_form", {"access_token": "T", "expires_in": 600}),
            ("_http_post_json", {"Products": [{
                "DigiKeyProductNumber": f"{PART}-ND",
                "ManufacturerProductNumber": PART}]}),
            ("_http_get_json", {"MediaLinks": [{
                "MediaType": "EDA / CAD", "Title": "Ultra Librarian KiCad",
                "Url": "https://example.invalid/ul.zip"}]}),
            ("_http_get_bytes", zip_bytes)):
        monkeypatch.setattr(digikey, name, lambda *_a, _v=value, **_k: _v)


def _mock_builtin(monkeypatch, root: Path, mod: bytes) -> Path:
    """A user's own KiCad library root, legacy footprints included."""
    sym = root / "symbols" / "Mine.kicad_symdir"
    sym.mkdir(parents=True)
    (sym / f"{PART}.kicad_sym").write_text(
        "(kicad_symbol_lib (version 20251024)\n"
        f'\t(symbol "{PART}" (property "Reference" "R" (at 0 0 0))\n'
        '\t\t(property "Footprint" "Mine:A" (at 0 0 0)))\n)\n')
    pretty = root / "footprints" / "Mine.pretty"
    pretty.mkdir(parents=True)
    (pretty / "A.kicad_mod").write_bytes(mod)
    (pretty / "B.kicad_mod").write_bytes(mod)
    monkeypatch.setattr(kicad_builtin, "_symbol_roots", lambda: [root / "symbols"])
    monkeypatch.delenv("KICAD_FOOTPRINT_DIR", raising=False)
    return root


def _args(tier: str, tmp_path: Path, monkeypatch, mod: str | bytes = LEGACY) -> dict:
    """``generate_part`` arguments that leave only ``tier`` able to answer."""
    monkeypatch.chdir(tmp_path)  # no checkpoint, no local PDF
    bundle = _bundle(tmp_path / "user", mod)
    kw = {"part_number": PART, "out_dir": str(tmp_path / "out"),
          "allow_fetch": False, "allow_extract": False, "attach_3d": False,
          "allow_lcsc_fallback": False, "allow_kicad_lib": tier == "kicad_builtin"}
    if tier == "ultralibrarian":
        kw["ul_bundle"] = str(bundle)
    elif tier == "ultralibrarian_zip":
        z = tmp_path / "user" / "b.zip"
        z.write_bytes(_zip(bundle))
        kw["ul_bundle"] = str(z)
    elif tier == "digikey":
        _mock_digikey(monkeypatch, _zip(bundle), tmp_path)
        kw["allow_digikey_fallback"] = True
    else:
        _mock_builtin(monkeypatch, tmp_path / "user" / "kicad",
                      (bundle / "KiCADv5/footprints.pretty/A.kicad_mod").read_bytes())
    return kw


def _snapshot(root: Path) -> dict[str, tuple[bytes, int]]:
    return {str(p): (p.read_bytes(), p.stat().st_mtime_ns)
            for p in sorted(root.rglob("*")) if p.is_file()}


def _ok(out: dict, tier: str) -> Path:
    assert out["ok"], out["error"]
    assert out["source"] == tier.removesuffix("_zip")
    return Path(out["kicad_mod_path"])


def _build_it(mod: Path, tmp_path: Path, monkeypatch) -> dict:
    """``build_pcb`` on the adopted bytes, under an id no other row used: a
    footprint is cached per id for the process (SR-3056)."""
    lib = tmp_path / "fps" / f"{tmp_path.name}.pretty"
    lib.mkdir(parents=True)
    return _build(Path(shutil.copy(mod, lib)), tmp_path, monkeypatch)


def _notes(warnings: list[str]) -> list[str]:
    return [w for w in warnings if "legacy '(module" in w]


@needs_cli
@pytest.mark.parametrize("tier", TIERS)
def test_the_adopted_copy_is_upgraded_and_builds(tier, tmp_path, monkeypatch):
    kw = _args(tier, tmp_path, monkeypatch)
    before = _snapshot(tmp_path / "user")
    # A neighbour already in the .pretty the copy lands in.
    stem = {"digikey": f"{PART}-ND"}.get(tier, PART)
    neighbour = tmp_path / "out" / f"{stem}.pretty" / "other.kicad_mod"
    neighbour.parent.mkdir(parents=True)
    neighbour.write_text(LEGACY)

    mod = _ok(out := _tool("generate_part", **kw), tier)

    assert mod.read_text().startswith("(footprint"), out["warnings"]
    assert neighbour.parent == mod.parent
    assert neighbour.read_text() == LEGACY
    assert _snapshot(tmp_path / "user") == before
    assert _notes(out["warnings"]) == []
    built = _build_it(mod, tmp_path, monkeypatch)
    assert built.get("error") is None, built


@pytest.mark.parametrize("tier", TIERS)
def test_without_kicad_cli_the_part_is_ok_and_reported(
        tier, no_kicad_cli, tmp_path, monkeypatch):
    kw = _args(tier, tmp_path, monkeypatch)
    before = _snapshot(tmp_path / "user")
    mod = _ok(out := _tool("generate_part", **kw), tier)
    notes = _notes(out["warnings"])
    assert len(notes) == 1, out["warnings"]
    assert mod.name in notes[0]
    assert f"kicad-cli fp upgrade {mod.parent}" in notes[0]
    assert _snapshot(tmp_path / "user") == before
    refused = _build_it(mod, tmp_path, monkeypatch)  # so the note is true
    assert refused["error"] == "FootprintResolutionError", refused


@pytest.mark.parametrize("tier", TIERS)
def test_a_current_footprint_is_left_byte_for_byte(tier, tmp_path, monkeypatch):
    current = LEGACY.replace("(module easyeda2kicad:R", '(footprint "R"', 1)
    mod = _ok(out := _tool(
        "generate_part", **_args(tier, tmp_path, monkeypatch, current)), tier)
    assert mod.read_text() == current
    assert _notes(out["warnings"]) == []


@needs_cli
@pytest.mark.parametrize("data", [
    b"\xef\xbb\xbf" + LEGACY.encode(),
    LEGACY.replace("value V", 'value "\xb5"').encode("cp1252"),
], ids=["bom", "cp1252"])
def test_a_legacy_file_the_upgrade_cannot_read_is_reported(
        data, tmp_path, monkeypatch):
    out = _tool("generate_part", **_args(
        "ultralibrarian", tmp_path, monkeypatch, data))
    mod = _ok(out, "ultralibrarian")
    assert mod.read_bytes() == data
    assert len(_notes(out["warnings"])) == 1, out["warnings"]


@needs_cli
@pytest.mark.parametrize("pads,mount", [("smd", "smd"), ("thru_hole", "through_hole")])
def test_a_mount_type_the_file_does_not_state_comes_from_its_pads(
        pads, mount, tmp_path, monkeypatch):
    legacy = LEGACY.replace("\t(attr smd)\n", "")
    if pads == "thru_hole":
        legacy = legacy.replace(" smd rect", " thru_hole rect").replace(
            "(layers F.Cu F.Paste F.Mask)", "(drill 0.4) (layers *.Cu *.Mask)")
    out = _tool("generate_part", **_args(
        "ultralibrarian", tmp_path, monkeypatch, legacy))
    mod = _ok(out, "ultralibrarian")
    assert f"(attr {mount})" in mod.read_text()  # SR-3072
    assert not any("states no (attr" in w for w in out["warnings"])


@needs_cli
@pytest.mark.parametrize("how", ["same", "symlink", "hardlink"])
def test_a_bundle_member_that_is_the_output_path_is_not_rewritten(
        how, tmp_path, monkeypatch):
    kw = _args("ultralibrarian", tmp_path, monkeypatch)
    bundle = Path(kw["ul_bundle"])
    original = bundle / "KiCADv5/footprints.pretty/A.kicad_mod"
    dst = Path(kw["out_dir"]) / f"{PART}.pretty" / f"{PART}.kicad_mod"
    if how == "same":
        pretty = original.parent.rename(original.parent.parent / f"{PART}.pretty")
        original = (pretty / "A.kicad_mod").rename(pretty / f"{PART}.kicad_mod")
        (pretty / "B.kicad_mod").unlink()
        kw["out_dir"] = str(pretty.parent)
    else:
        dst.parent.mkdir(parents=True)
        (dst.symlink_to if how == "symlink" else dst.hardlink_to)(original)
    out = _tool("generate_part", **kw)
    _ok(out, "ultralibrarian")
    assert original.read_text() == LEGACY
    notes = _notes(out["warnings"])
    assert len(notes) == 1 and "the bundle's own file" in notes[0], out["warnings"]


def test_digikey_bundle_warnings_reach_the_caller(tmp_path, monkeypatch):
    """No bundle produces one today (every append returns without a file), so
    the seam is ``_extract_ul_bundle``'s documented return value."""
    kw = _args("digikey", tmp_path, monkeypatch)
    real = digikey._extract_ul_bundle

    def warned(*a, **k):
        return (*real(*a, **k)[:3], ["bundle: two footprints, took the first"])
    monkeypatch.setattr(digikey, "_extract_ul_bundle", warned)
    out = _tool("generate_part", **kw)
    _ok(out, "digikey")
    assert out["warnings"].count("bundle: two footprints, took the first") == 1


@pytest.mark.parametrize("corrupt", ["truncated", "bad_crc", "no_kicad"])
def test_a_digikey_bundle_that_does_warn_is_a_failure_that_says_so(
        corrupt, tmp_path, monkeypatch):
    kw = _args("digikey", tmp_path, monkeypatch)
    data = bytearray(digikey._http_get_bytes())
    if corrupt == "truncated":
        data = data[:-30]
    elif corrupt == "bad_crc":
        data[data.index(b"(module")] ^= 1
    else:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("readme.txt", "x")
        data = buf.getvalue()
    monkeypatch.setattr(digikey, "_http_get_bytes", lambda *_a, **_k: bytes(data))
    out = _tool("generate_part", **kw)
    assert not out["ok"]
    assert "not a valid ZIP" in out["error"] or "no .kicad_sym" in out["error"]


# --- the library_dir copy ----------------------------------------------------


def _library(tier: str, tmp_path: Path, monkeypatch, **over):
    kw = _args(tier, tmp_path, monkeypatch) | over
    lib = tmp_path / "lib"
    pretty = lib / "kicad_mcp_generated.pretty"
    pretty.mkdir(parents=True)
    (pretty / "other.kicad_mod").write_text(LEGACY)
    res = generate_part(**kw, library_dir=lib, corpus_root=tmp_path / "corpus")
    assert res.ok, res.error
    assert (pretty / "other.kicad_mod").read_text() == LEGACY
    assert json.loads((lib / "catalog.json").read_text())
    return res, pretty / res.kicad_mod_path.name


@needs_cli
@pytest.mark.parametrize("tier", TIERS)
def test_the_library_copy_is_current(tier, tmp_path, monkeypatch):
    res, copy = _library(tier, tmp_path, monkeypatch)
    assert copy.read_text().startswith("(footprint")
    assert _notes(res.warnings) == []


@pytest.mark.parametrize("tier", TIERS)
def test_a_legacy_library_copy_is_named(tier, no_kicad_cli, tmp_path, monkeypatch):
    res, copy = _library(tier, tmp_path, monkeypatch)
    assert copy.read_text().startswith("(module")
    named = [w for w in _notes(res.warnings) if str(copy) in w]
    assert len(named) == 1, res.warnings
    assert len(_notes(res.warnings)) == 2


@needs_cli
def test_a_library_copy_of_an_in_place_bundle_file_is_upgraded(tmp_path, monkeypatch):
    out = tmp_path / "user2"
    (out / f"{PART}.pretty").mkdir(parents=True)
    original = out / f"{PART}.pretty" / f"{PART}.kicad_mod"
    original.write_text(LEGACY)
    res, copy = _library("ultralibrarian", tmp_path, monkeypatch,
                         ul_bundle=str(out), out_dir=str(out))
    assert os.path.samefile(res.kicad_mod_path, original)
    assert original.read_text() == LEGACY
    assert copy.read_text().startswith("(footprint")


def test_the_lcsc_tiers_legacy_library_copy_is_named(
        no_kicad_cli, tmp_path, monkeypatch):
    def fetch(_self, _query, out_dir):
        mod = Path(out_dir) / "C1.pretty" / "C1.kicad_mod"
        mod.parent.mkdir(parents=True)
        mod.write_text(LEGACY)
        return FootprintArtifact(ok=True, source="lcsc", kicad_mod_path=mod, raw_metadata={
            "lcsc_id": "C1", "footprint_format_note": "C1 legacy '(module …)'"})
    monkeypatch.setattr(LCSCBackend, "available", lambda _self: (True, ""))
    monkeypatch.setattr(LCSCBackend, "fetch", fetch)
    res, copy = _library("ultralibrarian", tmp_path, monkeypatch,
                         ul_bundle=None, allow_lcsc_fallback=True)
    assert res.source == "lcsc"
    notes = _notes(res.warnings)
    assert len(notes) == 2 and str(copy) in notes[1], res.warnings
