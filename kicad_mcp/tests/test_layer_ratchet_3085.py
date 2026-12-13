"""``.github/layer_ratchet.py`` (SR-3085, step 1 of SR-3084) — no new layer crossing.

The split of ``kicad_mcp`` into ``silkroute-*`` packages starts by writing the
packages down as a table and refusing any new import that crosses it. These
cases pin the table lookup (most specific rule wins), the edge semantics
(function-local imports count, a submodule import is not a hub import, implicit
parents are not edges), and the merge-base comparison (a pair whose count rises
fails; a module that moves and keeps its crossings passes).
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_GH = Path(__file__).resolve().parents[2] / ".github"
_SCRIPT = _GH / "layer_ratchet.py"


@pytest.fixture()
def lr():
    if not _SCRIPT.exists():
        pytest.skip(f"{_SCRIPT} not present")
    sys.path.insert(0, str(_GH))
    spec = importlib.util.spec_from_file_location("_layer_ratchet_under_test", _SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _tree(root: Path, files: dict[str, str]) -> Path:
    """Write a fake ``kicad_mcp`` package under ``root``; return its package dir."""
    pkg = root / "kicad_mcp" / "kicad_mcp"
    for rel, text in files.items():
        p = pkg / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    for d in [pkg, *[p for p in pkg.rglob("*") if p.is_dir()]]:
        (d / "__init__.py").touch(exist_ok=True)
    return pkg


# --- the table ------------------------------------------------------------------

def test_most_specific_rule_wins(lr):
    assert lr.package_of("kicad_mcp.authoring.pcb.spec_model") == "core"
    assert lr.package_of("kicad_mcp.authoring.pcb.board_placer") == "layout"
    assert lr.package_of("kicad_mcp.authoring.project_builder") == "authoring"
    assert lr.package_of("kicad_mcp.authoring.board_spec_parse") == "core"
    assert lr.package_of("kicad_mcp.authoring.sch_gd.glue") == "schematic"
    assert lr.package_of("kicad_mcp.authoring.sch.symbol_catalog") == "parts"
    assert lr.package_of("kicad_mcp.authoring.sch.pin_roles") == "core"
    assert lr.package_of("kicad_mcp.openems.server") == "em"
    assert lr.package_of("kicad_mcp.tools.placement") == "server"
    assert lr.package_of("kicad_mcp") == "core"


def test_glob_does_not_swallow_the_bare_name(lr):
    # ``schematic_*`` (schematic engine) must not catch ``schematic`` (core I/O).
    assert lr.package_of("kicad_mcp.schematic") == "core"
    assert lr.package_of("kicad_mcp.schematic_edit") == "schematic"


def test_a_new_top_level_module_has_no_package(lr):
    assert lr.package_of("kicad_mcp.brand_new_thing") is None


def test_every_package_in_allowed_is_a_layer_and_edges_point_down(lr):
    assert set(lr.ALLOWED) == set(lr.LAYERS)
    for src, dsts in lr.ALLOWED.items():
        for d in dsts:
            assert lr.LAYERS[d] <= lr.LAYERS[src], (src, d)
    assert set(lr.PACKAGE_RULES.values()) <= set(lr.LAYERS)


def test_the_real_tree_maps_every_module(lr):
    meas = lr.Measurement(lr.REPO_ROOT / lr.PKG_REL)
    assert meas.unmapped == []
    assert meas.edges_total > 1000          # the walk saw the real tree


# --- edges ------------------------------------------------------------------------

def test_function_local_import_is_a_crossing_and_marked(lr, tmp_path):
    pkg = _tree(tmp_path, {
        "sexpr.py": "def f():\n    from .openems import solver\n",
        "openems/solver.py": "",
    })
    meas = lr.Measurement(pkg)
    edges = meas.crossings[("core", "em")]
    assert edges == {("kicad_mcp.sexpr", "kicad_mcp.openems.solver"): (2, True)}


def test_submodule_import_is_not_a_hub_import(lr, tmp_path):
    pkg = _tree(tmp_path, {
        "authoring/board_spec.py": "",
        "authoring/project_builder.py": "",
        "sexpr.py": "from kicad_mcp.authoring import board_spec\n",
        "cli.py": "from kicad_mcp.authoring import build_project\n",
    })
    meas = lr.Measurement(pkg)
    # board_spec is core, so sexpr's import is legal; cli's names the hub.
    assert ("core", "authoring") in meas.counts()
    assert set(meas.crossings[("core", "authoring")]) == {
        ("kicad_mcp.cli", "kicad_mcp.authoring")}


def test_implicit_parent_is_not_an_edge(lr, tmp_path):
    pkg = _tree(tmp_path, {
        "authoring/board_spec.py": "",
        "sexpr.py": "import kicad_mcp.authoring.board_spec\n",
    })
    assert lr.Measurement(pkg).counts() == {}


def test_allowed_edge_is_not_a_crossing(lr, tmp_path):
    pkg = _tree(tmp_path, {
        "openems/solver.py": "from ..analysis import impedance\n",
        "analysis/impedance.py": "from .. import sexpr\n",
        "sexpr.py": "",
    })
    assert lr.Measurement(pkg).counts() == {}


# --- the ratchet ------------------------------------------------------------------

def test_a_new_crossing_fails_and_is_named(lr, tmp_path):
    base = _tree(tmp_path / "b", {"sexpr.py": "", "openems/solver.py": ""})
    head = _tree(tmp_path / "h", {"sexpr.py": "from .openems import solver\n",
                                  "openems/solver.py": ""})
    fails = lr.compare(lr.Measurement(base), lr.Measurement(head))
    assert fails[0].startswith("core -> em: 0 -> 1")
    assert "+ " in fails[1] and "sexpr -> openems.solver" in fails[1]


def test_a_moved_module_keeping_its_crossings_passes(lr, tmp_path):
    # board_spec_x (core) reaches up into layout; it is renamed board_spec_y.
    base = _tree(tmp_path / "b", {
        "authoring/board_spec_x.py": "from .pcb import placer\n",
        "authoring/pcb/placer.py": ""})
    head = _tree(tmp_path / "h", {
        "authoring/board_spec_y.py": "from .pcb import placer\n",
        "authoring/pcb/placer.py": ""})
    assert lr.compare(lr.Measurement(base), lr.Measurement(head)) == []


def test_a_cut_crossing_passes(lr, tmp_path):
    base = _tree(tmp_path / "b", {"sexpr.py": "from .openems import solver\n",
                                  "openems/solver.py": ""})
    head = _tree(tmp_path / "h", {"sexpr.py": "", "openems/solver.py": ""})
    assert lr.compare(lr.Measurement(base), lr.Measurement(head)) == []


def test_an_unmapped_module_fails(lr, tmp_path):
    base = _tree(tmp_path / "b", {"sexpr.py": ""})
    head = _tree(tmp_path / "h", {"sexpr.py": "", "brand_new_thing.py": ""})
    fails = lr.compare(lr.Measurement(base), lr.Measurement(head))
    assert len(fails) == 1 and "brand_new_thing" in fails[0]


# --- a crossing may move down the stack (SR-3087) ----------------------------------

def test_a_crossing_that_moves_down_passes(lr, tmp_path):
    # analysis stops importing the layout facade and imports the parts module
    # behind it: analysis -> parts rises, analysis -> layout falls; it passes.
    files = {"authoring/pcb_writer.py": "", "authoring/pcb/footprint_catalog.py": ""}
    base = _tree(tmp_path / "b", {**files, "analysis/stencil.py":
                                  "def f():\n    from ..authoring import pcb_writer\n"})
    head = _tree(tmp_path / "h", {**files, "analysis/stencil.py":
                                  "def f():\n    from ..authoring.pcb import footprint_catalog\n"})
    b, h = lr.Measurement(base), lr.Measurement(head)
    assert h.counts() == {("analysis", "parts"): 1}
    assert lr.compare(b, h) == []


def test_a_crossing_that_moves_up_fails(lr, tmp_path):
    files = {"authoring/pcb_writer.py": "", "authoring/pcb/footprint_catalog.py": ""}
    base = _tree(tmp_path / "b", {**files, "analysis/stencil.py":
                                  "def f():\n    from ..authoring.pcb import footprint_catalog\n"})
    head = _tree(tmp_path / "h", {**files, "analysis/stencil.py":
                                  "def f():\n    from ..authoring import pcb_writer\n"})
    fails = lr.compare(lr.Measurement(base), lr.Measurement(head))
    assert fails and fails[0].startswith("analysis -> layout: 0 -> 1")


def test_a_vanished_crossing_excuses_only_its_own_module(lr, tmp_path):
    # stencil drops its layout crossing; a DIFFERENT module gains a parts one.
    files = {"authoring/pcb_writer.py": "", "authoring/pcb/footprint_catalog.py": ""}
    base = _tree(tmp_path / "b", {**files, "analysis/stencil.py":
                                  "from ..authoring import pcb_writer\n",
                                  "analysis/other.py": ""})
    head = _tree(tmp_path / "h", {**files, "analysis/stencil.py": "",
                                  "analysis/other.py":
                                  "from ..authoring.pcb import footprint_catalog\n"})
    fails = lr.compare(lr.Measurement(base), lr.Measurement(head))
    assert fails and "analysis.other -> authoring.pcb.footprint_catalog" in fails[1]


def test_bare_board_sheet_uuid_has_one_value():
    # SR-3087 put a copy in project_writer (core) so project_file stops importing
    # the board emitter; the two must stay equal until the emitter's copy goes.
    from kicad_mcp.authoring import project_writer
    from kicad_mcp.authoring.pcb import board_emit
    assert project_writer._BARE_BOARD_SHEET_UUID == board_emit._BARE_BOARD_SHEET_UUID
