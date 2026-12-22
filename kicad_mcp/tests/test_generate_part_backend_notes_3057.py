"""SR-3057 — what the LCSC backend says is wrong with a part reaches the caller.

``LCSCBackend.fetch`` reports a footprint it could not bring out of the legacy
``(module …)`` form (which ``build_project`` refuses) and a 3D model it could
not get, as two ``raw_metadata`` keys. ``generate_part`` read neither, so
without kicad-cli the part was ``ok`` with no hint.

Offline: the real backend behind the registered MCP tool; only EasyEDA's API
and converter are replaced.
"""
from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from kicad_mcp import server
from kicad_mcp.footprints import LCSCBackend
from tests.util.easyeda import in_process

_PADS = "".join(
    f"\t(pad {n} smd rect (at {x} 0) (size 0.8 0.9) (layers F.Cu F.Paste F.Mask))\n"
    for n, x in ((1, -0.75), (2, 0.75)))
LEGACY = ("(module easyeda2kicad:R (layer F.Cu) (tedit 5DC5F6A4)\n\t(attr smd)\n"
          "\t(fp_text reference REF** (at 0 -2) (layer F.SilkS)\n"
          "\t\t(effects (font (size 1 1) (thickness 0.15)))\n\t)\n"
          "\t(fp_text value V (at 0 2) (layer F.Fab)\n"
          "\t\t(effects (font (size 1 1) (thickness 0.15)))\n\t)\n"
          f"{_PADS})")
SYMBOL = ("(kicad_symbol_lib (version 20251024)\n"
          '\t(symbol "R" (property "Reference" "R" (at 0 0 0)))\n)\n')


def _write(text: str):
    return lambda path, *_a, **_k: bool(Path(path).write_text(text, encoding="utf-8"))


def _generate_part(out_dir: Path, lcsc_id: str = "C3057", **kw) -> dict:
    """The ``generate_part`` tool's result for an LCSC id, tier 4 only."""
    backend = LCSCBackend(use_cache=False)
    backend._ask = in_process(MagicMock())
    with patch("silkroute.parts.footprints.LCSCBackend", return_value=backend), \
         patch("easyeda2kicad.EasyedaSymbolImporter"), \
         patch("easyeda2kicad.EasyedaFootprintImporter"), \
         patch("easyeda2kicad.ExporterSymbolKicad") as sym, \
         patch("easyeda2kicad.ExporterFootprintKicad") as fp, \
         patch("easyeda2kicad.easyeda.easyeda_importer.Easyeda3dModelImporter",
               side_effect=RuntimeError("no EasyEDA here")):
        sym.return_value.save_to_lib.side_effect = _write(SYMBOL)
        fp.return_value.export.side_effect = _write(LEGACY)
        out = asyncio.run(server.mcp._tool_manager.call_tool("generate_part", {
            "part_number": lcsc_id, "out_dir": str(out_dir), "allow_fetch": False,
            "allow_extract": False, "allow_kicad_lib": False, **kw}))
    assert out["ok"], out["error"]
    assert out["source"] == "lcsc"
    return out


def _build(mod: Path, out_dir: Path, monkeypatch) -> dict:
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(mod.parent.parent))
    parts = [{"ref": ref, "value": "v", "symbol": "Device:R",
              "footprint": f"{mod.parent.stem}:{mod.stem}"} for ref in ("R1", "R2")]
    nets = [{"name": f"N{n}", "nodes": [["R1", n], ["R2", n]]} for n in "12"]
    return asyncio.run(server.mcp._tool_manager.call_tool("build_pcb", {
        "out_path": str(out_dir / "b.kicad_pcb"),
        "spec": {"parts": parts, "nets": nets}}))


def _format_notes(out: dict) -> list[str]:
    return [w for w in out["warnings"] if "legacy '(module" in w]


@pytest.fixture
def no_kicad_cli(monkeypatch, tmp_path):
    from kicad_mcp import cli
    monkeypatch.delenv("KICAD_BIN", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(cli, "_POSIX_FALLBACK_PATHS", ())
    monkeypatch.setattr(cli, "_windows_fallback_paths", tuple)
    with pytest.raises(FileNotFoundError):
        cli.find_kicad_cli()


def test_a_footprint_left_in_the_legacy_format_is_reported(
        no_kicad_cli, tmp_path, monkeypatch):
    out = _generate_part(tmp_path / "out", attach_3d=False)
    mod = Path(out["kicad_mod_path"])
    refused = _build(mod, tmp_path, monkeypatch)  # so the note is true
    assert refused["error"] == "FootprintResolutionError", refused
    notes = _format_notes(out)
    assert len(notes) == 1, out["warnings"]
    assert mod.name in notes[0]
    assert "kicad-cli fp upgrade" in notes[0]


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
def test_an_upgraded_footprint_has_no_note(tmp_path, monkeypatch):
    # Its own id: a built footprint is cached per id for the process (SR-3056).
    out = _generate_part(tmp_path / "out", "C30570", attach_3d=False)
    built = _build(Path(out["kicad_mod_path"]), tmp_path, monkeypatch)
    assert built.get("error") is None, built
    assert (tmp_path / "b.kicad_pcb").is_file()
    assert _format_notes(out) == []


@pytest.mark.parametrize("attach_3d", [True, False])
def test_a_missing_3d_model_is_reported_when_one_was_asked_for(attach_3d, tmp_path):
    out = _generate_part(tmp_path / "out", attach_3d=attach_3d)
    said = [w for w in out["warnings"] if "no EasyEDA here" in w]
    assert len(said) == int(attach_3d), out["warnings"]
    assert all(w.startswith("3d: ") for w in said)
