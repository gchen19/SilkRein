"""``attach_3d_model``, the MCP tool: what it writes and what it says of it."""
from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from kicad_mcp.server import attach_3d_model

_SOIC8 = """(footprint "SOIC-8"
  (fp_rect (start -3.7 -2.7) (end 3.7 2.7) (layer "F.CrtYd"))
  (fp_rect (start -1.95 -2.45) (end 1.95 2.45) (layer "F.Fab"))
  (pad "1" smd rect (at -2.475 -1.905) (size 1.95 0.6) (layers "F.Cu"))
  (pad "8" smd rect (at 2.475 -1.905) (size 1.95 0.6) (layers "F.Cu"))
)
"""


def _step(path: Path, lo: tuple, hi: tuple) -> Path:
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        "ISO-10303-21;\nDATA;\n"
        "#1=( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );\n"
        + "".join(f"#{i}=CARTESIAN_POINT('',({x},{y},{z}));\n"
                  for i, (x, y, z) in enumerate((lo, hi), 2)))
    return path


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "board.kicad_pro").write_text("{}")
    (tmp_path / "lib.pretty").mkdir()
    (tmp_path / "lib.pretty/SOIC-8.kicad_mod").write_text(_SOIC8)
    _step(tmp_path / "models/good.step", (-3, -2.45, 0), (3, 2.45, 1.75))
    # the same body lying on its side, 30 mm away
    _step(tmp_path / "models/off.step", (27.55, -3, 0), (32.45, 3, 1.75))
    return tmp_path


def _attach(project: Path, model: str, **kw) -> dict:
    return attach_3d_model(str(project / "lib.pretty/SOIC-8.kicad_mod"),
                           str(project / "models" / model), **kw)


def test_a_right_model_in_a_project_says_ok_and_nothing_else(project):
    r = _attach(project, "good.step")
    assert r["ok"]
    assert r["model_ref"] == "${KIPRJMOD}/models/good.step"
    assert r["project_dir"] == str(project.resolve())
    assert r["warnings"] == []
    assert r["validation"] == {"status": "ok", "model_size_mm": pytest.approx((6, 4.9, 1.75)),
                               "courtyard_mm": pytest.approx((7.4, 5.4)),
                               "step_length_unit": "mm"}


def test_a_displaced_and_turned_model_is_named_and_can_be_put_right(project):
    r = _attach(project, "off.step")
    assert r["ok"], "a warning, never a refusal"
    assert r["validation"]["status"] == "mismatch"
    assert any("displaced" in w for w in r["warnings"])
    assert any("quarter turn" in w for w in r["warnings"])

    # turned 90 clockwise, the centre (30, 0) goes to (0, -30)
    r = _attach(project, "off.step", rotate_deg=[0, 0, 90], offset_mm=[0, 30, 0])
    assert (r["validation"]["status"], r["warnings"]) == ("ok", [])
    assert r["replaced_existing"]
    text = (project / "lib.pretty/SOIC-8.kicad_mod").read_text()
    assert "(xyz 0 30 0)" in text
    assert "(xyz 0 0 90)" in text


def test_scale_is_written_and_checked(project):
    r = _attach(project, "good.step", scale=[2, 2, 2])
    assert any("larger than courtyard" in w for w in r["warnings"])
    assert "(xyz 2 2 2)" in (project / "lib.pretty/SOIC-8.kicad_mod").read_text()


@pytest.mark.parametrize("bad", [
    {"offset_mm": [1, 2]}, {"rotate_deg": [0, 0, float("nan")]},
    {"offset_mm": ["a", 0, 0]}, {"scale": [1, 0, 1]}])
def test_a_bad_triple_is_refused_before_the_file_is_touched(project, bad):
    r = _attach(project, "good.step", **bad)
    assert not r["ok"]
    assert next(iter(bad)) in r["error"]
    assert (project / "lib.pretty/SOIC-8.kicad_mod").read_text() == _SOIC8


def test_no_courtyard_is_unchecked(project):
    mod = project / "lib.pretty/SOIC-8.kicad_mod"
    mod.write_text(_SOIC8.replace("F.CrtYd", "F.SilkS"))
    r = _attach(project, "good.step")
    assert r["ok"]
    assert r["validation"]["status"] == "unchecked"
    assert any("not checked" in w for w in r["warnings"])


def test_validate_false_says_off(project):
    assert _attach(project, "off.step", validate=False)["validation"] == {"status": "off"}


def test_a_model_outside_the_project_warns_of_the_absolute_path(project, tmp_path_factory):
    outside = _step(tmp_path_factory.mktemp("elsewhere") / "x.step",
                    (-3, -2.45, 0), (3, 2.45, 1.75))
    mod = str(project / "lib.pretty/SOIC-8.kicad_mod")
    r = attach_3d_model(mod, str(outside))
    assert r["model_ref"] == str(outside.resolve())
    assert any("absolute path" in w and "project directory" in w for w in r["warnings"])
    r = attach_3d_model(mod, str(outside), project_dir=str(outside.parent))
    assert r["model_ref"] == "${KIPRJMOD}/x.step"
    assert str(outside.parent) not in Path(mod).read_text()


def test_a_guessed_project_directory_is_named(project):
    (project / "board.kicad_pro").unlink()
    r = _attach(project, "good.step")
    assert r["model_ref"] == "${KIPRJMOD}/models/good.step"
    assert any("project_dir" in w for w in r["warnings"])
    assert _attach(project, "good.step", project_dir=str(project))["warnings"] == []


def test_the_docstring_fits_as_sent_with_its_indentation():
    source = inspect.getsource(inspect.unwrap(attach_3d_model))
    assert len(source.split('"""')[1]) < 2000
