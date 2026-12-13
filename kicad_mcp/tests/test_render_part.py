"""Tests for kicad_mcp.extraction.inspect.render_part.

kicad-cli is mocked at the subprocess.run boundary so the suite doesn't
require KiCad to be installed. Real-render smoke testing is covered by
hand against the generated LM358 in development sessions.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from kicad_mcp.extraction import render_part
from kicad_mcp.extraction.inspect import render_symbol_to_svg
from kicad_mcp.library_server.catalog import Catalog, CatalogEntry


# --- fixture builders ----------------------------------------------------


def _make_kicad_mod(path: Path, name: str = "FP") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'(footprint "{name}" (version 20241229) (generator t)\n'
        f'  (layer "F.Cu")\n'
        f'  (pad "1" smd rect (at -1 0) (size 1 1) (layers "F.Cu" "F.Mask"))\n'
        f'  (pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu" "F.Mask"))\n'
        f')\n'
    )
    return path


def _make_kicad_sym(path: Path, sym_name: str = "X") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'(kicad_symbol_lib (version 20251024) (generator t)\n'
        f'  (symbol "{sym_name}"\n'
        f'    (property "Reference" "U" (at 0 0 0))\n'
        f'  )\n'
        f')\n'
    )
    return path


class _FakeRun:
    """Mock for subprocess.run that writes a tiny SVG into the requested
    --output dir and returns rc=0."""

    def __init__(self, *, write_svgs: bool = True, returncode: int = 0,
                 stderr: str = ""):
        self.write_svgs = write_svgs
        self.returncode = returncode
        self.stderr = stderr
        self.calls: list[list[str]] = []

    def __call__(self, cmd, *args, **kwargs):
        self.calls.append(list(cmd))
        # Find --output <dir> in the cmd and drop a fake SVG there.
        if self.write_svgs and self.returncode == 0:
            try:
                out_dir_idx = cmd.index("--output") + 1
            except ValueError:
                out_dir_idx = None
            if out_dir_idx is not None:
                out_dir = Path(cmd[out_dir_idx])
                out_dir.mkdir(parents=True, exist_ok=True)
                (out_dir / "fake.svg").write_text("<svg></svg>")
        return subprocess.CompletedProcess(
            args=cmd, returncode=self.returncode,
            stdout="", stderr=self.stderr,
        )


# --- render_symbol_to_svg unit tests -------------------------------------


def test_render_symbol_to_svg_invokes_kicad_cli_with_symbol_arg(tmp_path: Path):
    sym = _make_kicad_sym(tmp_path / "lib.kicad_sym", "LM358")
    out_svg = tmp_path / "out.svg"
    fake = _FakeRun()
    with patch("subprocess.run", side_effect=fake), \
         patch("kicad_mcp.extraction.generate._kicad_cli", return_value="kicad-cli"):
        result = render_symbol_to_svg(sym, out_svg, symbol_name="LM358")

    assert result == out_svg
    assert out_svg.is_file()
    # Confirm the --symbol arg landed in the invocation.
    cmd = fake.calls[0]
    assert "--symbol" in cmd
    assert cmd[cmd.index("--symbol") + 1] == "LM358"


def test_render_symbol_to_svg_omits_symbol_arg_when_none(tmp_path: Path):
    sym = _make_kicad_sym(tmp_path / "lib.kicad_sym")
    fake = _FakeRun()
    with patch("subprocess.run", side_effect=fake), \
         patch("kicad_mcp.extraction.generate._kicad_cli", return_value="kicad-cli"):
        render_symbol_to_svg(sym, tmp_path / "out.svg")

    cmd = fake.calls[0]
    assert "--symbol" not in cmd


def test_render_symbol_to_svg_raises_on_missing_file(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        render_symbol_to_svg(tmp_path / "nope.kicad_sym", tmp_path / "o.svg")


def test_render_symbol_to_svg_raises_on_nonzero_exit(tmp_path: Path):
    sym = _make_kicad_sym(tmp_path / "lib.kicad_sym")
    fake = _FakeRun(returncode=1, stderr="bad library")
    with patch("subprocess.run", side_effect=fake), \
         patch("kicad_mcp.extraction.generate._kicad_cli", return_value="kicad-cli"):
        with pytest.raises(RuntimeError, match="bad library"):
            render_symbol_to_svg(sym, tmp_path / "o.svg")


def test_render_symbol_to_svg_raises_when_no_svg_produced(tmp_path: Path):
    """rc=0 but the CLI didn't produce any SVG — surface as RuntimeError."""
    sym = _make_kicad_sym(tmp_path / "lib.kicad_sym")
    fake = _FakeRun(write_svgs=False)
    with patch("subprocess.run", side_effect=fake), \
         patch("kicad_mcp.extraction.generate._kicad_cli", return_value="kicad-cli"):
        with pytest.raises(RuntimeError, match="no SVG"):
            render_symbol_to_svg(sym, tmp_path / "o.svg")


# --- render_part orchestration tests -------------------------------------


def _setup_per_slug_part(tmp_path: Path, slug: str = "LM358") -> Path:
    out_root = tmp_path / "gen"
    part_dir = out_root / slug
    _make_kicad_mod(part_dir / f"{slug}.pretty" / f"{slug}.kicad_mod", slug)
    _make_kicad_sym(part_dir / f"{slug}.kicad_sym", slug)
    return out_root


def test_render_part_empty_input(tmp_path: Path):
    result = render_part("", out_dir=tmp_path)
    assert result["ok"] is False
    assert "empty" in result["error"]


def test_render_part_finds_per_slug_layout_and_renders_both(tmp_path: Path):
    out_root = _setup_per_slug_part(tmp_path, "LM358")
    fake = _FakeRun()
    with patch("subprocess.run", side_effect=fake), \
         patch("kicad_mcp.extraction.generate._kicad_cli", return_value="kicad-cli"):
        result = render_part(
            "LM358", out_dir=out_root, review_dir=tmp_path / "review",
        )

    assert result["ok"] is True
    assert result["footprint_svg"] is not None
    assert result["symbol_svg"] is not None
    assert Path(result["review_html"]).is_file()
    assert Path(result["footprint_svg"]).is_file()
    assert Path(result["symbol_svg"]).is_file()
    # HTML embeds both SVGs.
    html = Path(result["review_html"]).read_text()
    assert "LM358_footprint.svg" in html
    assert "LM358_symbol.svg" in html


def test_render_part_falls_back_to_flat_out_dir(tmp_path: Path):
    """When out_dir is the flat layout (no per-slug nesting), still find files."""
    flat = tmp_path / "flat"
    _make_kicad_mod(flat / "LM358_SOIC.pretty" / "LM358_SOIC.kicad_mod")
    _make_kicad_sym(flat / "LM358.kicad_sym")
    fake = _FakeRun()
    with patch("subprocess.run", side_effect=fake), \
         patch("kicad_mcp.extraction.generate._kicad_cli", return_value="kicad-cli"):
        result = render_part(
            "LM358", out_dir=flat, review_dir=tmp_path / "review",
        )
    assert result["ok"] is True
    assert result["footprint_svg"] is not None
    assert result["symbol_svg"] is not None


def test_render_part_finds_library_dir_entry_by_mpn(tmp_path: Path):
    """When no per-slug dir exists but library_dir holds the part, use that."""
    out_root = tmp_path / "empty"
    lib = tmp_path / "lib"
    lib.mkdir()
    _make_kicad_mod(lib / "kicad_mcp_generated.pretty" / "LM358_FP.kicad_mod",
                    "LM358_FP")
    _make_kicad_sym(lib / "kicad_mcp_generated.kicad_sym", "LM358")
    catalog = Catalog()
    catalog.upsert(CatalogEntry(
        id="LM358_FP",
        name="LM358_FP",
        symbol_lib="kicad_mcp_generated", symbol_name="LM358",
        footprint_lib="kicad_mcp_generated", footprint_name="LM358_FP",
        mpn="LM358",
    ))
    catalog.save(lib)

    fake = _FakeRun()
    with patch("subprocess.run", side_effect=fake), \
         patch("kicad_mcp.extraction.generate._kicad_cli", return_value="kicad-cli"):
        result = render_part(
            "LM358",
            out_dir=out_root, library_dir=lib,
            review_dir=tmp_path / "review",
        )
    assert result["ok"] is True
    assert result["footprint_svg"] is not None
    assert result["symbol_svg"] is not None


def test_render_part_fails_cleanly_when_files_missing(tmp_path: Path):
    """No artifact anywhere → ok=False with structured error."""
    result = render_part(
        "NOPE", out_dir=tmp_path / "empty", review_dir=tmp_path / "review",
    )
    assert result["ok"] is False
    assert "no .kicad_mod or .kicad_sym" in result["error"]


def test_render_part_continues_when_only_one_side_present(tmp_path: Path):
    """Symbol-only OR footprint-only is a useful partial result, not a failure."""
    out_root = tmp_path / "gen"
    _make_kicad_sym(out_root / "LM358" / "LM358.kicad_sym")
    fake = _FakeRun()
    with patch("subprocess.run", side_effect=fake), \
         patch("kicad_mcp.extraction.generate._kicad_cli", return_value="kicad-cli"):
        result = render_part(
            "LM358", out_dir=out_root, review_dir=tmp_path / "review",
        )
    assert result["ok"] is True
    assert result["symbol_svg"] is not None
    assert result["footprint_svg"] is None
    # HTML notes the footprint as missing.
    html = Path(result["review_html"]).read_text()
    assert "no footprint rendered" in html


def test_render_part_fails_cleanly_when_kicad_cli_missing(tmp_path: Path):
    """kicad-cli not on PATH → both renders fail → ok=False with structured error."""
    out_root = _setup_per_slug_part(tmp_path, "LM358")
    with patch("kicad_mcp.extraction.generate._kicad_cli",
               side_effect=FileNotFoundError("kicad-cli not found")):
        result = render_part(
            "LM358", out_dir=out_root, review_dir=tmp_path / "review",
        )
    assert result["ok"] is False
    assert "both renders failed" in result["error"]
    # Warnings carry the underlying reason.
    assert any("kicad-cli" in w for w in result["warnings"])


def test_render_part_partial_success_on_one_cli_failure(tmp_path: Path):
    """Footprint renders, symbol fails — emit warning but keep going."""
    out_root = _setup_per_slug_part(tmp_path, "LM358")
    call_count = [0]

    def picky_run(cmd, *args, **kwargs):
        call_count[0] += 1
        # Fail the symbol export (cmd contains "sym"), succeed the footprint.
        if "sym" in cmd:
            return subprocess.CompletedProcess(
                args=cmd, returncode=1, stdout="", stderr="symbol broken",
            )
        # Footprint path: write the fake SVG.
        out_dir_idx = cmd.index("--output") + 1
        out_dir = Path(cmd[out_dir_idx])
        (out_dir / "fake.svg").write_text("<svg></svg>")
        return subprocess.CompletedProcess(
            args=cmd, returncode=0, stdout="", stderr="",
        )

    with patch("subprocess.run", side_effect=picky_run), \
         patch("kicad_mcp.extraction.generate._kicad_cli", return_value="kicad-cli"):
        result = render_part(
            "LM358", out_dir=out_root, review_dir=tmp_path / "review",
        )
    assert result["ok"] is True
    assert result["footprint_svg"] is not None
    assert result["symbol_svg"] is None
    assert any("symbol render" in w for w in result["warnings"])
