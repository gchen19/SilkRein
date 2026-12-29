"""Tests for kicad_mcp.threed.install — AppImage extract orchestrator.

The actual ``--appimage-extract`` subprocess is mocked because:
(a) it takes ~30-60 s and ~2 GB of disk per run,
(b) CI doesn't have a real KiCad AppImage.

A live-extract smoke test against the on-disk AppImage is gated behind
the ``THREED_INSTALL_LIVE=1`` env var so a curious developer can opt in.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from kicad_mcp.threed.install import (
    INTERNAL_3DMODELS_PATH,
    extract_appimage_models,
    find_kicad_appimage,
)


# --- find_kicad_appimage ---------------------------------------------------


def test_find_kicad_appimage_picks_lex_max(tmp_path: Path) -> None:
    (tmp_path / "kicad-9.0.0-1-x86_64.AppImage").write_text("")
    (tmp_path / "kicad-10.0.0-1-x86_64.AppImage").write_text("")
    found = find_kicad_appimage(search_dirs=(tmp_path,))
    assert found is not None
    assert "10.0.0" in found.name


def test_find_kicad_appimage_picks_highest_patch(tmp_path: Path) -> None:
    """A newer PATCH release (10.0.4) must win over the same minor's .0 —
    the numeric-tuple sort must not stop at major.minor. Guards the 10.0.x
    upgrade path where 10.0.0 and 10.0.4 coexist on the box."""
    (tmp_path / "kicad-9.0.0-1-x86_64.AppImage").write_text("")
    (tmp_path / "kicad-10.0.0-1-x86_64.AppImage").write_text("")
    (tmp_path / "kicad-10.0.4-1-x86_64.AppImage").write_text("")
    found = find_kicad_appimage(search_dirs=(tmp_path,))
    assert found is not None
    assert "10.0.4" in found.name


def test_find_kicad_appimage_returns_none_when_empty(tmp_path: Path) -> None:
    """Even searching only an empty dir should return None — assuming
    Applications/ + Downloads/ don't contain a KiCad AppImage. In CI
    those dirs are empty; on the dev box this test is skipped to avoid
    a false positive from the user's own AppImages."""
    if any(
        Path(d).expanduser().is_dir()
        and list(Path(d).expanduser().glob("kicad-*.AppImage"))
        for d in ("~/Applications", "~/Downloads")
    ):
        pytest.skip("user's Applications/Downloads has a real AppImage")
    assert find_kicad_appimage(search_dirs=(tmp_path,)) is None


# --- extract_appimage_models — mocked subprocess --------------------------


def _mock_extract(layout: dict[str, list[str]]):
    """Build a side_effect callable that simulates ``--appimage-extract``
    by writing the requested .3dshapes tree into ``cwd/squashfs-root/<INTERNAL>``."""

    def side_effect(cmd, **kwargs):
        cwd = Path(kwargs["cwd"])
        target = cwd / "squashfs-root" / INTERNAL_3DMODELS_PATH
        target.mkdir(parents=True, exist_ok=True)
        for libname, files in layout.items():
            d = target / f"{libname}.3dshapes"
            d.mkdir()
            for f in files:
                (d / f).write_text("ISO-10303-21;\nEND-ISO-10303-21;\n")
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    return side_effect


def test_extract_copies_3dshapes_into_cache(tmp_path: Path) -> None:
    appimage = tmp_path / "kicad-test.AppImage"
    appimage.write_text("not really an AppImage")
    cache = tmp_path / "cache"

    with patch(
        "kicad_mcp.threed.install.subprocess.run",
        side_effect=_mock_extract({
            "Package_SO": ["SOIC-8.step", "TSSOP-20.step"],
            "Resistor_SMD": ["R_0603_1608Metric.step"],
        }),
    ):
        r = extract_appimage_models(appimage, cache_dir=cache)

    assert r.ok
    assert (cache / "Package_SO.3dshapes" / "SOIC-8.step").is_file()
    assert (cache / "Resistor_SMD.3dshapes" / "R_0603_1608Metric.step").is_file()
    assert r.model_count == 3
    assert f"KICAD10_3DMODEL_DIR={cache}" in r.env_hint
    assert f"KICAD_3DMODEL_DIR={cache}" in r.env_hint


def test_extract_idempotent_skips_when_cache_populated(tmp_path: Path) -> None:
    appimage = tmp_path / "kicad.AppImage"
    appimage.write_text("")
    cache = tmp_path / "cache"

    with patch(
        "kicad_mcp.threed.install.subprocess.run",
        side_effect=_mock_extract({"Package_SO": ["SOIC-8.step"]}),
    ) as mock_run:
        r1 = extract_appimage_models(appimage, cache_dir=cache)
        assert r1.ok
        first_call_count = mock_run.call_count

        r2 = extract_appimage_models(appimage, cache_dir=cache)
        assert r2.ok
        assert mock_run.call_count == first_call_count, "second call should not invoke subprocess"
        assert any("already populated" in w for w in r2.warnings)


def test_extract_force_rewipes_cache(tmp_path: Path) -> None:
    appimage = tmp_path / "kicad.AppImage"
    appimage.write_text("")
    cache = tmp_path / "cache"
    # Pre-populate cache with an old file that won't be in the new payload.
    (cache / "Old.3dshapes").mkdir(parents=True)
    (cache / "Old.3dshapes" / "stale.step").write_text("")

    with patch(
        "kicad_mcp.threed.install.subprocess.run",
        side_effect=_mock_extract({"Package_SO": ["SOIC-8.step"]}),
    ):
        r = extract_appimage_models(appimage, cache_dir=cache, force=True)

    assert r.ok
    assert (cache / "Package_SO.3dshapes" / "SOIC-8.step").is_file()
    assert not (cache / "Old.3dshapes").exists()


def test_extract_returns_error_when_appimage_missing(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    r = extract_appimage_models(tmp_path / "nope.AppImage", cache_dir=cache)
    assert not r.ok
    assert "not found" in (r.error or "")


def test_extract_returns_error_on_subprocess_failure(tmp_path: Path) -> None:
    appimage = tmp_path / "kicad.AppImage"
    appimage.write_text("")
    cache = tmp_path / "cache"

    def failing(cmd, **kwargs):
        raise subprocess.CalledProcessError(1, cmd, b"", b"squashfs corrupt")

    with patch("kicad_mcp.threed.install.subprocess.run", side_effect=failing):
        r = extract_appimage_models(appimage, cache_dir=cache)

    assert not r.ok
    assert "rc=1" in (r.error or "")
    assert "squashfs corrupt" in (r.error or "")


def test_extract_returns_error_when_3dmodels_missing(tmp_path: Path) -> None:
    """AppImage extracted successfully but contains no 3dmodels tree."""
    appimage = tmp_path / "kicad.AppImage"
    appimage.write_text("")
    cache = tmp_path / "cache"

    def empty_extract(cmd, **kwargs):
        # Write an empty squashfs-root that's missing the 3dmodels subdir.
        (Path(kwargs["cwd"]) / "squashfs-root").mkdir()
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    with patch("kicad_mcp.threed.install.subprocess.run", side_effect=empty_extract):
        r = extract_appimage_models(appimage, cache_dir=cache)

    assert not r.ok
    assert "no *.3dshapes" in (r.error or "")


# --- live integration (opt-in) -------------------------------------------


@pytest.mark.skipif(
    os.environ.get("THREED_INSTALL_LIVE") != "1",
    reason="set THREED_INSTALL_LIVE=1 to run the real AppImage extract (~60s, ~2GB)",
)
def test_live_extract_against_real_appimage(tmp_path: Path) -> None:
    appimage = find_kicad_appimage()
    if appimage is None:
        pytest.skip("no KiCad AppImage in ~/Applications/")
    cache = tmp_path / "live_cache"
    r = extract_appimage_models(appimage, cache_dir=cache)
    assert r.ok
    assert r.model_count > 1000, f"too few models: {r.model_count}"
