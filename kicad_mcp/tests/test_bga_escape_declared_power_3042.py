"""SR-3042: ``report_bga_escape`` counts no declared-``power`` layer as a signal layer.

The routers lay no track on an inner layer the board's layer table types
``power``, poured or not (SR-1824, ``plane_layers``). The report read the poured
layers only: ``bga216_stm32f429_sdram`` with In3 / In4 retyped ``power`` said 4
signal layers were available where 2 are open.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.pcb.bga_escape import report_bga_escape, summarize
from kicad_mcp.autorouter.plane_layers import detect_plane_layers

from .test_bga_escape_2550 import _stock

_FX = Path(__file__).resolve().parent / "datasets" / "bga_2549"
_NAME = "bga216_stm32f429_sdram"
_PLANES = ["In1.Cu", "In2.Cu"]

pytestmark = pytest.mark.skipif(not _stock(),
                                reason="KiCad stock libraries / kicad-cli not installed")


def _build(out: Path, **kw) -> Path:
    spec = json.loads((_FX / f"{_NAME}.spec.json").read_text())
    res = pb.build_project(spec, out, project_name=_NAME, schematic=False,
                           pour_thermal=False, **kw)
    assert res["ok"], res.get("error")
    return Path(res["files"]["pcb"])


@pytest.fixture(scope="module")
def poured(tmp_path_factory) -> Path:
    """GND on In1, +3V3 on In2; In3 / In4 carry nothing."""
    return _build(tmp_path_factory.mktemp("poured_3042"),
                  generate_pours=True, pour_power_planes=True)


def _retyped(src: Path, out: Path, *layers: str) -> Path:
    """``src`` with ``layers`` typed ``power`` in its layer table, next to the
    same project and rules files."""
    text = src.read_text()
    for ly in layers:
        text, n = re.subn(rf'(\(\d+ "{re.escape(ly)}" )signal\)', r"\1power)", text)
        assert n == 1, ly
    pcb = out / src.name
    pcb.write_text(text)
    for ext in (".kicad_pro", ".kicad_dru"):
        if src.with_suffix(ext).exists():
            shutil.copy(src.with_suffix(ext), pcb.with_suffix(ext))
    return pcb


def _without_path(rep: dict) -> dict:
    return {k: v for k, v in rep.items() if k != "pcb"}


def test_a_declared_power_layer_nothing_pours_is_not_a_signal_layer(poured, tmp_path):
    base = report_bga_escape(poured)
    rep = report_bga_escape(_retyped(poured, tmp_path, "In3.Cu", "In4.Cu"))
    (was,), (u1,) = base["parts"], rep["parts"]
    assert (was["layers"]["signal_layers_needed"],
            was["layers"]["signal_layers_available"]) == (2, 4)
    lay = u1["layers"]
    assert (lay["signal_layers_needed"], lay["signal_layers_available"], lay["fits"]) == (
        2, 2, True)
    assert lay["plane_layers"] == rep["board"]["plane_layers"] == [*_PLANES, "In3.Cu", "In4.Cu"]
    assert rep["board"]["unpoured_power_layers"] == ["In3.Cu", "In4.Cu"]
    assert summarize(rep)["parts"][0]["layers"]["signal_layers_available"] == 2
    # nothing else in the report moves: not the rows, the plane nets or the verdict
    assert u1["rows"] == was["rows"] and u1["verdict"] == was["verdict"]
    assert rep["warnings"] == base["warnings"]


def test_the_report_names_the_layers_the_routers_keep_off(poured, tmp_path):
    for layers in ((), ("In3.Cu",), ("In4.Cu",), ("In3.Cu", "In4.Cu")):
        pcb = _retyped(poured, tmp_path, *layers)
        assert report_bga_escape(pcb)["board"]["plane_layers"] == \
            detect_plane_layers(pcb)["layers"], layers


def test_declaring_a_layer_the_board_pours_changes_nothing(poured, tmp_path):
    pcb = _retyped(poured, tmp_path, *_PLANES)
    assert detect_plane_layers(pcb)["detail"]["In1.Cu"]["reason"] == "declared_power"
    rep = report_bga_escape(pcb)
    assert "unpoured_power_layers" not in rep["board"]
    assert _without_path(rep) == _without_path(report_bga_escape(poured))


def test_an_outer_layer_declared_power_is_still_a_signal_layer(poured, tmp_path):
    rep = report_bga_escape(_retyped(poured, tmp_path, "B.Cu"))
    assert _without_path(rep) == _without_path(report_bga_escape(poured))


def test_the_no_plane_note_is_not_given_to_a_board_that_declares_one(tmp_path):
    bare = _build(tmp_path / "bare", generate_pours=False)
    (u1,) = report_bga_escape(bare)["parts"]
    assert u1["layers"]["signal_layers_available"] == 6
    assert "every copper layer is counted" in u1["layers"]["note"]
    (tmp_path / "declared").mkdir()
    (u1,) = report_bga_escape(_retyped(bare, tmp_path / "declared", *_PLANES))["parts"]
    assert u1["layers"]["signal_layers_available"] == 4
    assert "note" not in u1["layers"]
