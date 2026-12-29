"""Tests for kicad_mcp.threed.attach — (model …) block emission."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from kicad_mcp.threed.attach import (
    PATH_STYLE_ABSOLUTE,
    PATH_STYLE_KICAD_3D,
    PATH_STYLE_KIPRJMOD,
    attach_model,
)


# --- fixtures -------------------------------------------------------------


# Minimal valid kicad_mod with both indent styles encountered in practice.
_MOD_TWOSPACE = """\
(footprint "R_0603" (version 20240108) (generator pcbnew)
  (layer F.Cu)
  (descr "")
  (tags "")
  (attr smd)
  (fp_text reference REF (at 0 -1) (layer F.SilkS))
  (fp_line (start -0.8 0.4) (end 0.8 0.4) (layer F.CrtYd) (width 0.05))
  (pad 1 smd rect (at -0.825 0) (size 0.8 0.9) (layers F.Cu F.Mask F.Paste))
  (pad 2 smd rect (at 0.825 0) (size 0.8 0.9) (layers F.Cu F.Mask F.Paste))
)
"""

_MOD_TAB = """\
(footprint "U1" (version 20240108) (generator pcbnew)
\t(layer "F.Cu")
\t(attr smd)
\t(pad "1" smd rect
\t\t(at 0 0)
\t\t(size 1 1)
\t\t(layers "F.Cu")
\t)
)
"""


@pytest.fixture
def two_space_mod(tmp_path: Path) -> Path:
    p = tmp_path / "R_0603.kicad_mod"
    p.write_text(_MOD_TWOSPACE)
    return p


@pytest.fixture
def tab_mod(tmp_path: Path) -> Path:
    p = tmp_path / "U1.kicad_mod"
    p.write_text(_MOD_TAB)
    return p


@pytest.fixture
def model_in_project(tmp_path: Path) -> Path:
    p = tmp_path / "R_0603.step"
    p.write_text("ISO-10303-21;\nFAKE\nEND-ISO-10303-21;\n")
    return p


# --- happy path -----------------------------------------------------------


def test_attach_adds_block_before_outer_close(two_space_mod, model_in_project):
    r = attach_model(two_space_mod, model_in_project)
    assert r.ok
    assert not r.replaced_existing
    text = two_space_mod.read_text()
    assert "(model " in text
    # The block must come before the final `)` of the footprint.
    assert text.rstrip().endswith(")")
    # And there must be exactly one model block now.
    assert text.count("(model ") == 1


def test_attach_kiprjmod_uses_relative_path(two_space_mod, model_in_project):
    r = attach_model(two_space_mod, model_in_project, path_style=PATH_STYLE_KIPRJMOD)
    assert r.ok
    assert r.model_ref == "${KIPRJMOD}/R_0603.step"


def test_attach_kicad_3dmodel_dir_uses_subdir(two_space_mod, model_in_project):
    r = attach_model(
        two_space_mod, model_in_project,
        path_style=PATH_STYLE_KICAD_3D,
        library_subdir="Resistor_SMD.3dshapes",
    )
    assert r.ok
    assert r.model_ref == "${KICAD10_3DMODEL_DIR}/Resistor_SMD.3dshapes/R_0603.step"


def test_attach_kicad_3dmodel_dir_infers_subdir_from_parent(tmp_path):
    """When the model lives in a *.3dshapes/ directory and no override is
    given, the directory's name is the inferred subdir."""
    mod = tmp_path / "x.kicad_mod"
    mod.write_text(_MOD_TWOSPACE)
    shapes_dir = tmp_path / "Custom.3dshapes"
    shapes_dir.mkdir()
    model = shapes_dir / "x.step"
    model.write_text("")
    r = attach_model(mod, model, path_style=PATH_STYLE_KICAD_3D)
    assert r.model_ref == "${KICAD10_3DMODEL_DIR}/Custom.3dshapes/x.step"


def test_attach_absolute_path_style(two_space_mod, model_in_project):
    r = attach_model(two_space_mod, model_in_project, path_style=PATH_STYLE_ABSOLUTE)
    assert r.ok
    assert r.model_ref == str(model_in_project.resolve())
    assert any("absolute path" in w for w in r.warnings)


def test_attach_kiprjmod_falls_back_to_absolute_when_outside_project(
    two_space_mod, tmp_path,
):
    """Model outside the project root → kiprjmod can't form a relative path
    → fall back to absolute, and say so."""
    elsewhere = tmp_path.parent / "elsewhere.step"
    elsewhere.write_text("")
    try:
        r = attach_model(two_space_mod, elsewhere, path_style=PATH_STYLE_KIPRJMOD)
        assert r.ok
        assert r.model_ref == str(elsewhere.resolve())
        assert any("absolute path" in w and str(elsewhere.resolve()) in w for w in r.warnings)
    finally:
        elsewhere.unlink()


# --- the project directory ------------------------------------------------


def _library(tmp_path: Path, *, project_file: bool) -> tuple[Path, Path]:
    """``hw/lib/parts.pretty/R.kicad_mod`` and ``hw/models/R.step``."""
    mod = tmp_path / "hw/lib/parts.pretty/R.kicad_mod"
    mod.parent.mkdir(parents=True)
    mod.write_text(_MOD_TWOSPACE)
    model = tmp_path / "hw/models/R.step"
    model.parent.mkdir()
    model.write_text("")
    if project_file:
        (tmp_path / "hw/board.kicad_pro").write_text("{}")
    return mod, model


def test_the_project_is_the_nearest_directory_with_a_kicad_pro(tmp_path):
    mod, model = _library(tmp_path, project_file=True)
    r = attach_model(mod, model)
    assert (r.model_ref, r.warnings) == ("${KIPRJMOD}/models/R.step", ())
    assert (r.project_root, r.project_root_from) == ((tmp_path / "hw").resolve(), "kicad_pro")


def test_a_library_with_no_project_file_is_taken_to_sit_in_the_project(tmp_path):
    mod, _model = _library(tmp_path, project_file=False)
    model = tmp_path / "hw/lib/R.step"
    model.write_text("")
    r = attach_model(mod, model)
    assert (r.model_ref, r.project_root_from) == ("${KIPRJMOD}/R.step", "guessed")


def test_a_given_project_directory_wins(tmp_path):
    mod, model = _library(tmp_path, project_file=True)
    r = attach_model(mod, model, project_root=tmp_path)
    assert (r.model_ref, r.project_root_from) == ("${KIPRJMOD}/hw/models/R.step", "given")
    missing = attach_model(mod, model, project_root=tmp_path / "nowhere")
    assert not missing.ok
    assert "project directory" in missing.error


def test_a_stock_model_gets_kicads_variable_not_its_absolute_path(tmp_path, monkeypatch):
    mod, _model = _library(tmp_path, project_file=True)
    stock = tmp_path / "3dmodels/Resistor_SMD.3dshapes/R_0603.step"
    stock.parent.mkdir(parents=True)
    stock.write_text("")
    monkeypatch.setenv("KICAD_3DMODEL_DIR", str(tmp_path / "3dmodels"))
    r = attach_model(mod, stock)
    assert r.model_ref == "${KICAD10_3DMODEL_DIR}/Resistor_SMD.3dshapes/R_0603.step"
    assert str(tmp_path) not in mod.read_text()
    assert r.warnings


def test_re_attaching_drops_the_absolute_path_written_before(tmp_path):
    mod, model = _library(tmp_path, project_file=True)
    attach_model(mod, model, path_style=PATH_STYLE_ABSOLUTE)
    assert str(model.resolve()) in mod.read_text()
    r = attach_model(mod, model)
    text = mod.read_text()
    assert r.replaced_existing
    assert text.count("(model ") == 1
    assert str(tmp_path) not in text


# --- idempotent regeneration ---------------------------------------------


def test_re_attach_same_target_replaces_not_duplicates(two_space_mod, model_in_project):
    attach_model(two_space_mod, model_in_project)
    r2 = attach_model(two_space_mod, model_in_project)
    assert r2.ok
    assert r2.replaced_existing
    assert two_space_mod.read_text().count("(model ") == 1


def test_attach_different_targets_coexist(two_space_mod, tmp_path):
    a = tmp_path / "a.step"; a.write_text("")
    b = tmp_path / "b.step"; b.write_text("")
    attach_model(two_space_mod, a)
    r = attach_model(two_space_mod, b)
    assert not r.replaced_existing
    text = two_space_mod.read_text()
    assert text.count("(model ") == 2
    assert '"${KIPRJMOD}/a.step"' in text
    assert '"${KIPRJMOD}/b.step"' in text


# --- indent style detection ----------------------------------------------


def test_attach_to_tab_indented_file_uses_tabs(tab_mod, tmp_path):
    model = tmp_path / "x.step"; model.write_text("")
    attach_model(tab_mod, model)
    text = tab_mod.read_text()
    # Find the model block — its leading indent should be a tab.
    m = re.search(r"^(\s+)\(model ", text, re.M)
    assert m is not None
    assert m.group(1).startswith("\t"), f"expected tab indent, got {m.group(1)!r}"


def test_attach_to_two_space_indented_file_uses_two_spaces(two_space_mod, model_in_project):
    attach_model(two_space_mod, model_in_project)
    text = two_space_mod.read_text()
    m = re.search(r"^(\s+)\(model ", text, re.M)
    assert m is not None
    assert m.group(1) == "  "


# --- block content layout ------------------------------------------------


def test_emitted_block_has_offset_scale_rotate_in_order(two_space_mod, model_in_project):
    attach_model(two_space_mod, model_in_project)
    text = two_space_mod.read_text()
    # Order should be offset, scale, rotate.
    off = text.find("(offset")
    sca = text.find("(scale")
    rot = text.find("(rotate")
    assert -1 < off < sca < rot


def test_emitted_xyz_strips_trailing_zeros(two_space_mod, model_in_project):
    attach_model(two_space_mod, model_in_project,
                 offset_xyz=(0.0, 1.5, 2.0))
    text = two_space_mod.read_text()
    assert "(xyz 0 1.5 2)" in text


def test_emitted_xyz_keeps_negative_signs(two_space_mod, model_in_project):
    attach_model(two_space_mod, model_in_project,
                 rotate_xyz=(-90.0, 0, 180))
    text = two_space_mod.read_text()
    # Rotate block — last xyz triple
    assert "(xyz -90 0 180)" in text


# --- error paths ----------------------------------------------------------


def test_attach_unknown_path_style_returns_error(two_space_mod, model_in_project):
    r = attach_model(two_space_mod, model_in_project, path_style="bogus")
    assert not r.ok
    assert "unknown path_style" in (r.error or "")


def test_attach_missing_footprint_returns_error(tmp_path):
    r = attach_model(tmp_path / "missing.kicad_mod", tmp_path / "x.step")
    assert not r.ok
    assert "not found" in (r.error or "")


def test_attach_preserves_existing_unrelated_model(two_space_mod, tmp_path):
    """Re-attaching one model should not disturb a pre-existing different
    model block (we only replace blocks targeting the SAME ref)."""
    # Hand-inject an unrelated model first.
    text = two_space_mod.read_text()
    pre = '  (model "${KIPRJMOD}/handcrafted.step"\n    (offset (xyz 0 0 0))\n  )\n'
    inserted = text.rstrip("\n").rstrip(")") + "\n" + pre + ")\n"
    two_space_mod.write_text(inserted)

    new_model = tmp_path / "auto.step"; new_model.write_text("")
    attach_model(two_space_mod, new_model)
    text2 = two_space_mod.read_text()
    assert text2.count("(model ") == 2
    assert "handcrafted.step" in text2
    assert "auto.step" in text2
