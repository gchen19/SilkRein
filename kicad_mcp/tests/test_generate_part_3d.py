"""Tests for the 3D-model attachment hook in generate_part.

Tier-1 checkpoint hits against the committed corpus exercise the full
chain: extraction → footprint → 3D resolve → STEP copy → (model …)
block emission → AABB validation. The bundled KiCad 3D models are
required for resolution to succeed; tests skip cleanly when no
KICAD_3DMODEL_DIR is found.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.extraction.generate_part import generate_part
from kicad_mcp.threed.index import detect_kicad_3dmodel_dir


CORPUS = Path(__file__).parent / "datasets" / "phase_10b"
_BUNDLED_AVAILABLE = pytest.mark.skipif(
    detect_kicad_3dmodel_dir() is None,
    reason="no bundled KiCad 3D models found (set KICAD_3DMODEL_DIR or install KiCad)",
)


# --- happy path ----------------------------------------------------------


@_BUNDLED_AVAILABLE
def test_attach_3d_default_on_writes_step_and_model_block(tmp_path: Path) -> None:
    r = generate_part(
        "LM358",
        corpus_root=CORPUS,
        out_dir=tmp_path,
        allow_fetch=False, allow_extract=False,
    )
    assert r.ok
    assert r.kicad_3d_path is not None
    assert Path(r.kicad_3d_path).is_file()
    assert r.kicad_3d_source == "kicad_bundled"
    assert Path(r.kicad_3d_path).stat().st_size > 1024     # not an empty stub

    text = Path(r.kicad_mod_path).read_text()
    assert "(model " in text
    assert "${KIPRJMOD}/" in text       # per-slug layout uses kiprjmod paths


@_BUNDLED_AVAILABLE
def test_attach_3d_uses_soic_8_for_lm358(tmp_path: Path) -> None:
    r = generate_part(
        "LM358",
        corpus_root=CORPUS,
        out_dir=tmp_path,
        allow_fetch=False, allow_extract=False,
    )
    assert r.kicad_3d_path is not None
    assert "SOIC-8" in Path(r.kicad_3d_path).name


# --- opt-out -------------------------------------------------------------


def test_attach_3d_false_emits_no_step_and_no_model_block(tmp_path: Path) -> None:
    r = generate_part(
        "LM358",
        corpus_root=CORPUS,
        out_dir=tmp_path,
        allow_fetch=False, allow_extract=False,
        attach_3d=False,
    )
    assert r.ok
    assert r.kicad_3d_path is None
    assert r.kicad_3d_source is None
    text = Path(r.kicad_mod_path).read_text()
    assert "(model " not in text


# --- library_dir mirroring ----------------------------------------------


@_BUNDLED_AVAILABLE
def test_attach_3d_populates_shared_3dshapes_under_library_dir(tmp_path: Path) -> None:
    library_dir = tmp_path / "lib"
    r = generate_part(
        "LM358",
        corpus_root=CORPUS,
        out_dir=tmp_path / "out",
        library_dir=library_dir,
        allow_fetch=False, allow_extract=False,
    )
    assert r.ok
    assert r.kicad_3d_path is not None

    shared_3d = library_dir / "kicad_mcp_generated.3dshapes"
    assert shared_3d.is_dir()
    assert (shared_3d / Path(r.kicad_3d_path).name).is_file()

    # The library-side .kicad_mod points at ${KICAD10_3DMODEL_DIR}/...
    shared_mod = library_dir / "kicad_mcp_generated.pretty" / Path(r.kicad_mod_path).name
    assert shared_mod.is_file()
    shared_text = shared_mod.read_text()
    assert "${KICAD10_3DMODEL_DIR}/kicad_mcp_generated.3dshapes/" in shared_text

    # The per-slug copy still uses ${KIPRJMOD}.
    per_slug_text = Path(r.kicad_mod_path).read_text()
    assert "${KIPRJMOD}/" in per_slug_text


# --- result serialization -----------------------------------------------


@_BUNDLED_AVAILABLE
def test_result_to_dict_surfaces_3d_fields(tmp_path: Path) -> None:
    r = generate_part(
        "LM358",
        corpus_root=CORPUS,
        out_dir=tmp_path,
        allow_fetch=False, allow_extract=False,
    )
    d = r.to_dict()
    assert "kicad_3d_path" in d
    assert "kicad_3d_source" in d
    assert d["kicad_3d_path"] is not None
    assert d["kicad_3d_source"] == "kicad_bundled"


def test_result_to_dict_3d_none_when_attach_disabled(tmp_path: Path) -> None:
    r = generate_part(
        "LM358",
        corpus_root=CORPUS,
        out_dir=tmp_path,
        allow_fetch=False, allow_extract=False,
        attach_3d=False,
    )
    d = r.to_dict()
    assert d["kicad_3d_path"] is None
    assert d["kicad_3d_source"] is None


# --- best-effort failure semantics --------------------------------------


def test_attach_3d_no_index_surfaces_warning_but_succeeds(tmp_path: Path, monkeypatch) -> None:
    """When no KICAD_3DMODEL_DIR is configured AND no UL files exist in
    out_root, the orchestrator must surface a warning but keep ok=True."""
    monkeypatch.delenv("KICAD_3DMODEL_DIR", raising=False)
    # `build_index` calls `detect_kicad_3dmodel_dir()` from the index module's
    # own namespace — patching the re-export on `threed` alone won't take effect.
    monkeypatch.setattr(
        "kicad_mcp.threed.index.detect_kicad_3dmodel_dir",
        lambda: None,
    )

    r = generate_part(
        "LM358",
        corpus_root=CORPUS,
        out_dir=tmp_path,
        allow_fetch=False, allow_extract=False,
    )
    # The footprint + symbol still ship; only 3D is missing.
    assert r.ok
    assert r.kicad_mod_path is not None
    assert r.kicad_3d_path is None
    assert any(w.startswith("3d:") and "no index" in w for w in r.warnings)
