"""Core stops importing upward (SR-3087).

Four of core's last cross-package imports are gone:

* the two-pad land table is data in ``authoring.passive_lands`` (core); the
  footprint emitter and the stencil review read it from there;
* ``project_file`` (a fab profile's ``.kicad_pro``) moved to the authoring
  package, which is where its net classes come from;
* ``KiCadCli.review`` never ran kicad-cli; it is ``review.review_project``;
* the 3D-model escape check reads model paths itself instead of the height
  machinery, so the kicad-cli wrapper's 3D export stays in core.

The routed-board assembly reviews are covered by
``test_core_assembly_review_3087``.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from kicad_mcp import kicad_install
from kicad_mcp.authoring import passive_lands
from kicad_mcp.threed import heights, model_scan

_REPO = Path(__file__).resolve().parents[2]
_GH = _REPO / ".github"
_PKG = Path(kicad_install.__file__).resolve().parent


def test_the_land_table_is_one_object():
    from kicad_mcp.authoring.pcb import footprint_catalog
    from kicad_mcp.authoring.pcb_writer import _PASSIVE_FAMILIES

    assert footprint_catalog._PASSIVE_FAMILIES is passive_lands.PASSIVE_FAMILIES
    assert _PASSIVE_FAMILIES is passive_lands.PASSIVE_FAMILIES


def test_pad_gaps_match_the_emitter_menu():
    from kicad_mcp.authoring.board_spec_density import _passive_pad_gaps
    from kicad_mcp.authoring.pcb.footprint_catalog import supported_passive_packages

    menu = {p["key"]: p["min_pad_gap_mm"] for p in supported_passive_packages()}
    assert _passive_pad_gaps() == menu
    assert menu["01005"] == pytest.approx(0.10)


def test_review_is_a_function_not_a_cli_method():
    from kicad_mcp import review
    from kicad_mcp.cli import KiCadCli

    assert callable(review.review_project)
    assert not hasattr(KiCadCli, "review")


def test_heights_re_exports_the_model_path_expansion():
    assert heights.expand_model_path is kicad_install.expand_model_path
    assert heights._fp_reference is model_scan._fp_reference


_BOARD = """(kicad_pcb (version 20241229)
  (footprint "Resistor_SMD:R_0603" (layer "F.Cu") (at 10 10)
    (property "Reference" "R1")
    (model "${KIPRJMOD}/r.step")
    (model "/etc/x.step"))
  (footprint "Old:Part" (layer "F.Cu") (at 20 10 90)
    (fp_text reference "U1" (at 0 0))
    (model "kicad-embed://u.step"))
  (footprint "NoAt:Part" (layer "F.Cu")
    (property "Reference" "X1")
    (model "/etc/y.step"))
)
"""


def test_model_scan_reads_the_same_paths_as_the_height_parser(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(_BOARD)
    old = [(rec.ref, m.path_raw) for rec in heights.iter_pcb_footprints(pcb)
           for m in rec.models]
    assert model_scan._board_model_paths(pcb) == old
    assert old == [("R1", "${KIPRJMOD}/r.step"), ("R1", "/etc/x.step"),
                   ("U1", "kicad-embed://u.step")]


@pytest.fixture()
def lr():
    script = _GH / "layer_ratchet.py"
    if not script.exists():
        pytest.skip(f"{script} not present")
    sys.path.insert(0, str(_GH))
    spec = importlib.util.spec_from_file_location("_layer_ratchet_3087b", script)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_core_imports_nothing_above_it(lr):
    # The routed-board assembly reviews moved to authoring.pcb.assembly_review
    # and the fiducial geometry is core, so core now crosses into no package.
    meas = lr.Measurement(_PKG)
    core = {pair: edges for pair, edges in meas.crossings.items()
            if pair[0] == "core" and edges}
    assert core == {}
    for mod in ("authoring.passive_lands", "threed.model_scan",
                "threed.model_strip", "kicad_install", "cli",
                "authoring.board_spec_validate", "authoring.pcb.fiducials"):
        assert lr.package_of(f"kicad_mcp.{mod}") == "core", mod
    assert lr.package_of("kicad_mcp.project_file") == "authoring"
    assert lr.package_of("kicad_mcp.authoring.pcb.assembly_review") == "layout"
