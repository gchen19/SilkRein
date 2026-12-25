"""The model variable KiCad 10 resolves, and a round courtyard's full box."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.cli import KiCadCli, find_kicad_cli
from kicad_mcp.enclosure import check_enclosure_fit
from kicad_mcp.extraction.inspect import describe_part
from kicad_mcp.threed.attach import PATH_STYLE_KICAD_3D, attach_model
from kicad_mcp.threed.heights import iter_pcb_footprints, resolve_model_path

try:
    _CLI = find_kicad_cli()
except Exception:
    _CLI = None
needs_kicad = pytest.mark.skipif(_CLI is None, reason="kicad-cli not installed")

VERSIONED, UNVERSIONED = "KICAD10_3DMODEL_DIR", "KICAD_3DMODEL_DIR"
SHAPES = "Probe.3dshapes"
MODEL = f"{SHAPES}/ProbeBody.step"

_MOD = """(footprint "X" (version 20241229) (generator "t") (layer "F.Cu")
  (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu"))
)
"""


def _board(size: float, footprint: str) -> str:
    return f"""(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))
  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
  (gr_rect (start 0 0) (end {size} {size}) (stroke (width 0.1) (type solid))
    (fill none) (layer "Edge.Cuts"))
  {footprint}
)
"""


@pytest.fixture(autouse=True)
def _no_model_variables(monkeypatch):
    for var in list(os.environ):
        if "3DMODEL" in var or var == "KISYS3DMOD":
            monkeypatch.delenv(var)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """A model tree with one file; what is in it does not matter."""
    model = tmp_path / "models" / MODEL
    model.parent.mkdir(parents=True)
    model.write_text("ISO-10303-21;\n")
    return tmp_path / "models"


@pytest.fixture
def mod(tmp_path: Path) -> Path:
    path = tmp_path / "X.kicad_mod"
    path.write_text(_MOD)
    return path


# --- the variable ---------------------------------------------------------


def _export(board: Path, **env: str) -> str:
    """The STEP text of a raw kicad-cli export: no help from our wrapper."""
    out = board.with_suffix(".step")
    done = subprocess.run(
        [_CLI, "pcb", "export", "step", "--force", "-o", str(out), str(board)],
        env={**os.environ, **env}, stdin=subprocess.DEVNULL, capture_output=True,
        text=True, timeout=120, check=False)
    assert out.is_file(), done.stderr
    return out.read_text()


@needs_kicad
def test_kicad_exports_the_model_that_was_attached(tmp_path, tree, mod, monkeypatch):
    # A real solid: the exported body of a small bare board.
    small = tmp_path / "ProbeBody.kicad_pcb"
    small.write_text(_board(3, _MOD.replace('(layer "F.Cu")', '(layer "F.Cu") (at 1 1)')))
    (tree / MODEL).write_text(_export(small))

    assert attach_model(mod, tree / MODEL, path_style=PATH_STYLE_KICAD_3D).ok
    placed = mod.read_text().replace('(layer "F.Cu")', '(layer "F.Cu") (at 5 5)', 1)
    board = tmp_path / "new.kicad_pcb"
    board.write_text(_board(20, placed))
    old = tmp_path / "old.kicad_pcb"
    old.write_text(board.read_text().replace(VERSIONED, UNVERSIONED))

    where = {VERSIONED: str(tree)}
    assert "ProbeBody" in _export(board, **where)
    assert "ProbeBody" not in _export(old, **where), "KiCad resolves the bare name now"

    # The server's own export still finds a model under the old name.
    monkeypatch.setenv(VERSIONED, str(tree))
    out = tmp_path / "wrapped.step"
    assert KiCadCli().export_pcb_3d(old, out, fmt="step").ok
    assert "ProbeBody" in out.read_text()


@pytest.mark.parametrize("old", [UNVERSIONED, "KICAD9_3DMODEL_DIR", "KISYS3DMOD"])
def test_re_attaching_replaces_the_block_written_under_another_name(tree, mod, old):
    attach_model(mod, tree / MODEL, path_style=PATH_STYLE_KICAD_3D)
    mod.write_text(mod.read_text().replace(VERSIONED, old))
    r = attach_model(mod, tree / MODEL, path_style=PATH_STYLE_KICAD_3D)
    text = mod.read_text()
    assert r.replaced_existing
    assert text.count("(model ") == 1
    assert f"${{{VERSIONED}}}/{MODEL}" in text


def test_another_file_in_the_tree_keeps_its_block(tree, mod):
    attach_model(mod, tree / MODEL, path_style=PATH_STYLE_KICAD_3D, library_subdir="Other")
    r = attach_model(mod, tree / MODEL, path_style=PATH_STYLE_KICAD_3D)
    assert not r.replaced_existing
    assert mod.read_text().count("(model ") == 2


def test_a_model_kicad_will_not_find_is_named_without_its_directory(tree, mod, monkeypatch):
    r = attach_model(mod, tree / MODEL, path_style=PATH_STYLE_KICAD_3D)
    assert r.ok
    assert any(VERSIONED in w and "not there" in w for w in r.warnings)
    assert str(tree) not in mod.read_text()

    monkeypatch.setenv(VERSIONED, str(tree))
    assert attach_model(mod, tree / MODEL, path_style=PATH_STYLE_KICAD_3D).warnings == ()


@pytest.mark.parametrize("exported", [VERSIONED, UNVERSIONED])
@pytest.mark.parametrize("written", [VERSIONED, UNVERSIONED])
def test_either_name_is_read_whichever_is_set(tree, tmp_path, monkeypatch, exported, written):
    monkeypatch.setenv(exported, str(tree))
    ref = f"${{{written}}}/{MODEL}"
    assert resolve_model_path(ref, pcb_dir=tmp_path) == tree / MODEL

    pretty = tmp_path / "out/PN/PN.pretty"
    pretty.mkdir(parents=True)
    (pretty / "PN.kicad_mod").write_text(_MOD.replace(
        '(pad "1"', f'(model "{ref}")\n  (pad "1"'))
    seen = describe_part("PN", corpus_root=tmp_path, out_dir=tmp_path / "out")
    assert seen["generated_output"]["has_3d_model"]["step_on_disk"] is True


# --- the round courtyard --------------------------------------------------


def _round_part(path: Path, courtyard: str, *, back: bool = False) -> Path:
    path.write_text(_board(40, f"""(footprint "Capacitor_THT:CP_Radial_D10.0mm_P5.00mm"
    (layer "{'B' if back else 'F'}.Cu") (at 20 20)
    (property "Reference" "C1" (at 0 0) (layer "F.SilkS"))
    {courtyard}
    (pad "1" thru_hole circle (at -2.5 0) (size 1.6 1.6) (drill 0.8) (layers "*.Cu")))"""))
    return path


_TWO_ARCS = """(fp_arc (start -5 0) (mid 0 -5) (end 5 0) (layer "F.CrtYd"))
    (fp_arc (start 5 0) (mid 0 5) (end -5 0) (layer "F.CrtYd"))"""


@pytest.mark.parametrize(("courtyard", "back"), [
    ('(fp_circle (center 0 0) (end 5 0) (layer "F.CrtYd"))', False),
    ('(fp_circle (center 0 0) (end 3 -4) (layer "B.CrtYd"))', True),
    (_TWO_ARCS, False),
    ('(fp_poly (pts (arc (start -3 4) (mid -3 -4) (end 5 0)) (xy 0 5)) (layer "F.CrtYd"))', False),
])
def test_a_round_courtyard_gives_its_whole_box(tmp_path, courtyard, back):
    rec = iter_pcb_footprints(_round_part(tmp_path / "b.kicad_pcb", courtyard, back=back))[0]
    assert rec.world_bbox() == pytest.approx((15, 15, 25, 25))


def test_a_round_part_does_not_fit_an_enclosure_too_small_for_it(tmp_path):
    """The post reaches 1.5 mm into the can's west side, where neither the
    circle's centre nor its one edge point (to the east) is."""
    board = _round_part(tmp_path / "b.kicad_pcb",
                        '(fp_circle (center 0 0) (end 5 0) (layer "F.CrtYd"))')

    def fit(post_east_mm: float) -> dict:
        return check_enclosure_fit(board, {
            "internal_size_mm": [41, 41, 30], "standoff_height_mm": 3.0,
            "keepouts": [{"name": "post", "rect_mm": [13, 17, post_east_mm, 24],
                          "z_mm": [0, 30]}]})

    tight = fit(17.0)
    assert tight["fits"] is False
    assert [(f["kind"], f["ref"]) for f in tight["findings"]] == [("part_keepout", "C1")]
    assert tight["findings"][0]["numbers"]["xy_overlap_mm"] == pytest.approx([1.5, 7.0])
    assert fit(15.0)["fits"] is True
