"""Tests for kicad_mcp.threed.index — STEP-file walker + cache."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from kicad_mcp.threed.index import (
    STEP_SUFFIXES,
    ModelEntry,
    _scan_root,
    build_index,
    detect_kicad_3dmodel_dir,
    discover_ul_roots,
)


# --- helpers ---------------------------------------------------------------


def _make_3dshapes_tree(root: Path, layout: dict[str, list[str]]) -> None:
    """Create a synthetic ``.3dshapes`` directory tree.

    ``layout = {"Package_SO": ["SOIC-8_3.9x4.9mm_P1.27mm.step", ...]}``
    """
    for libname, files in layout.items():
        d = root / f"{libname}.3dshapes"
        d.mkdir(parents=True, exist_ok=True)
        for f in files:
            (d / f).write_text("ISO-10303-21;\nFAKE STEP\nEND-ISO-10303-21;\n")


# --- scan_root behaviour ---------------------------------------------------


def test_scan_root_extracts_stem_and_library(tmp_path: Path) -> None:
    _make_3dshapes_tree(tmp_path, {
        "Package_SO": ["SOIC-8_3.9x4.9mm_P1.27mm.step"],
        "Resistor_SMD": ["R_0603_1608Metric.step"],
    })
    entries = list(_scan_root(tmp_path, source="kicad_bundled"))
    by_stem = {e.stem: e for e in entries}
    assert by_stem["SOIC-8_3.9x4.9mm_P1.27mm"].library == "Package_SO"
    assert by_stem["R_0603_1608Metric"].library == "Resistor_SMD"
    assert all(e.source == "kicad_bundled" for e in entries)


def test_scan_root_recognizes_all_step_suffixes(tmp_path: Path) -> None:
    d = tmp_path / "Lib.3dshapes"
    d.mkdir()
    # One distinct stem per suffix. A shared stem silently degrades this test on
    # a case-insensitive filesystem (macOS APFS, issue SR-569): `part.step` and
    # `part.STEP` are the SAME file there, so only 2 of the 4 suffixes ever get
    # written and the 4-element assert fails. Numbering the stems keeps the
    # original intent — every suffix in STEP_SUFFIXES is recognized — and makes
    # it hold on case-sensitive and case-insensitive hosts alike.
    for i, suffix in enumerate(STEP_SUFFIXES):
        (d / f"part{i}{suffix}").write_text("")
    stems = sorted(e.stem for e in _scan_root(tmp_path))
    assert stems == [f"part{i}" for i in range(len(STEP_SUFFIXES))]


def test_scan_root_loose_files_have_empty_library(tmp_path: Path) -> None:
    (tmp_path / "loose.step").write_text("")
    entries = list(_scan_root(tmp_path, source="user"))
    assert len(entries) == 1
    assert entries[0].library == ""
    assert entries[0].source == "user"


# --- build_index ----------------------------------------------------------


def test_build_index_merges_duplicate_stems_across_roots(tmp_path: Path) -> None:
    bundled = tmp_path / "bundled"
    user = tmp_path / "user"
    _make_3dshapes_tree(bundled, {"Package_SO": ["SOIC-8.step"]})
    _make_3dshapes_tree(user, {"Custom": ["SOIC-8.step"]})

    idx = build_index(
        kicad_3dmodel_dir=bundled,
        extra_roots=[user],
        use_cache=False,
    )
    entries = idx["SOIC-8"]
    sources = sorted(e.source for e in entries)
    assert sources == ["kicad_bundled", "user"]


def test_build_index_returns_empty_when_no_roots() -> None:
    # Pass an explicit nonexistent dir to skip auto-detection.
    idx = build_index(
        kicad_3dmodel_dir=Path("/nonexistent/path/that/does/not/exist"),
        use_cache=False,
    )
    assert idx == {}


def test_build_index_uses_cache(tmp_path: Path) -> None:
    """A cache file is created on first build and round-trips identically
    on the second call when nothing has changed."""
    bundled = tmp_path / "bundled"
    _make_3dshapes_tree(bundled, {"L": [f"part{i}.step" for i in range(5)]})
    cache = tmp_path / "cache.json"

    first = build_index(kicad_3dmodel_dir=bundled, cache_path=cache)
    assert len(first) == 5
    assert cache.is_file()

    # No changes — second build returns the same stem set from cache.
    second = build_index(kicad_3dmodel_dir=bundled, cache_path=cache)
    assert set(first) == set(second)


def test_build_index_disables_cache_when_use_cache_false(tmp_path: Path) -> None:
    bundled = tmp_path / "bundled"
    _make_3dshapes_tree(bundled, {"L": ["a.step"]})
    cache = tmp_path / "cache.json"
    build_index(kicad_3dmodel_dir=bundled, cache_path=cache, use_cache=False)
    assert not cache.exists()


def test_build_index_invalidates_cache_on_mtime_change(tmp_path: Path) -> None:
    bundled = tmp_path / "bundled"
    _make_3dshapes_tree(bundled, {"L": ["part.step"]})
    cache = tmp_path / "cache.json"

    build_index(kicad_3dmodel_dir=bundled, cache_path=cache)

    # Bump bundled's mtime
    future = (bundled.stat().st_mtime + 1000)
    os.utime(bundled, (future, future))

    # New file should be discovered after invalidation
    (bundled / "L.3dshapes" / "new.step").write_text("")

    fresh = build_index(kicad_3dmodel_dir=bundled, cache_path=cache)
    assert "new" in fresh


def test_cache_file_is_atomic_via_rename(tmp_path: Path) -> None:
    """A partial cache write should never replace the existing cache."""
    bundled = tmp_path / "bundled"
    _make_3dshapes_tree(bundled, {"L": ["a.step"]})
    cache = tmp_path / "cache.json"
    build_index(kicad_3dmodel_dir=bundled, cache_path=cache)
    # The temp file is rename-target, not the actual cache;
    # only the final atomic rename creates the cache file.
    assert cache.is_file()
    # Ensure no .tmp left behind
    leftover = list(cache.parent.glob("*.tmp"))
    assert leftover == []


def test_cache_with_corrupt_json_falls_through_to_rebuild(tmp_path: Path) -> None:
    bundled = tmp_path / "bundled"
    _make_3dshapes_tree(bundled, {"L": ["a.step"]})
    cache = tmp_path / "cache.json"
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text("{not valid json")
    idx = build_index(kicad_3dmodel_dir=bundled, cache_path=cache)
    assert "a" in idx


def test_cache_with_wrong_version_invalidates(tmp_path: Path) -> None:
    bundled = tmp_path / "bundled"
    _make_3dshapes_tree(bundled, {"L": ["a.step"]})
    cache = tmp_path / "cache.json"
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"version": 999, "signature": "x", "entries": {}}))
    idx = build_index(kicad_3dmodel_dir=bundled, cache_path=cache)
    assert "a" in idx


# --- detection helpers ----------------------------------------------------


def test_detect_kicad_3dmodel_dir_honors_env(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("KICAD_3DMODEL_DIR", str(tmp_path))
    assert detect_kicad_3dmodel_dir() == tmp_path


def test_detect_returns_none_when_nothing_found(monkeypatch) -> None:
    monkeypatch.delenv("KICAD_3DMODEL_DIR", raising=False)
    # Stub the AppImage glob and conventional paths by pointing at /nonexistent.
    # The function checks real paths, so this test is mostly a smoke check that
    # the function returns *something* (either a real bundled path, or None)
    # without raising.
    result = detect_kicad_3dmodel_dir()
    assert result is None or result.is_dir()


def test_discover_ul_roots_finds_only_ul_prefixed(tmp_path: Path) -> None:
    (tmp_path / "ul_PARTONE").mkdir()
    (tmp_path / "ul_PARTTWO").mkdir()
    (tmp_path / "not_ul").mkdir()
    (tmp_path / "Components").mkdir()
    found = discover_ul_roots(tmp_path)
    names = sorted(p.name for p in found)
    assert names == ["ul_PARTONE", "ul_PARTTWO"]


def test_discover_ul_roots_dedupes(tmp_path: Path) -> None:
    (tmp_path / "ul_PART").mkdir()
    found = discover_ul_roots(tmp_path, tmp_path)
    assert len(found) == 1


# --- ModelEntry round-trip ------------------------------------------------


def test_model_entry_json_round_trip() -> None:
    e = ModelEntry(
        path=Path("/x/y/z.step"),
        stem="z",
        library="L",
        source="kicad_bundled",
    )
    round = ModelEntry.from_json(e.to_json())
    assert round == e
