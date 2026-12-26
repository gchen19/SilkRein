"""Issue SR-3396 — the IFA writer drew the counterpoise to the board edge.

``emit_ifa_board`` wrote the B.Cu GND zone's ``polygon`` AND its stored
``filled_polygon`` as the bare rectangle ``(0, 0)–(board_l, y_gnd)``, three
sides on Edge.Cuts. Every emitted board failed ``copper_edge_clearance``, and
the plot-time refill in ``export_fab_package`` pulled the fill back, so the
gerbers shipped a smaller ground than the one the solve and the gate graded.

Now the layout insets the counterpoise's three outer sides by the copper-to-
edge clearance (the board outline stays as declared), the solve uses that
rectangle, the writer stores it as the fill with the zone settings KiCad
itself writes, and the result records the inset. These tests use the writer
alone — no solver: DRC clean as stored AND after a refill, and the refill a
no-op on the counterpoise (stored vs refilled plot of B.Cu, the
``zone_refill`` instrument). The pre-fix emission is kept as the control.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.openems.ifa_geometry import (
    IFA_EDGE_CLEARANCE_MM,
    board_edge_clearance_mm,
    emit_ifa_board,
)
from tests.test_openems_2415_lumped_match import _block
from tests.test_openems_2415_lumped_match import _result as _match_result
from tests.test_openems_ifa import _dims, _layout

F0 = 2.45e9
REPO = Path(__file__).resolve().parents[2]
#: The eval's own seed project (no rules: KiCad's 0.5 mm edge clearance),
#: which is the project every `antenna_ifa_*` board is graded under.
SEED_PRO = REPO / "evals/fixtures/antenna_lora_seed/project/lora_ifa.kicad_pro"

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not installed")


def _result(**layout_kw):
    d = _dims()
    return {"dims": d, "layout": _layout(d, **layout_kw),
            "setup": {"eps_r": 4.4, "h_mm": 0.8, "f0_hz": F0},
            "loss_model": {"loss_tangent": 0.02}}


def _emit(tmp_path: Path, name: str, result: dict, **kw) -> Path:
    pcb = tmp_path / f"{name}.kicad_pcb"
    emit_ifa_board(result, pcb, **kw)
    shutil.copy(SEED_PRO, pcb.with_suffix(".kicad_pro"))
    return pcb


def _drc(pcb: Path, *, refill: bool) -> list[str]:
    rep = pcb.with_name(pcb.stem + (".drc_refill.json" if refill else ".drc.json"))
    cmd = ["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
           "-o", str(rep), *(["--refill-zones"] if refill else []), str(pcb)]
    subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
    rep_json = json.loads(rep.read_text())
    return ([v["type"] for v in rep_json["violations"]]
            + ["unconnected"] * len(rep_json["unconnected_items"]))


def _gnd_zone(text: str) -> tuple[list, list]:
    """(polygon, filled_polygon) points of the GND zone, as written."""
    z = text[text.index('(net_name "GND") (layer "B.Cu")'):]
    def pts(tag):
        body = z[z.index(f"({tag}"):]
        body = body[:body.index("))") + 1]
        return [tuple(map(float, m)) for m in
                re.findall(r"\(xy ([-\d.]+) ([-\d.]+)\)", body)]
    return pts("polygon"), pts("filled_polygon")


def test_the_layout_insets_the_ground_and_keeps_the_outline():
    lay = _layout()
    c = IFA_EDGE_CLEARANCE_MM
    assert c == 0.5
    assert lay["board_l_mm"] == 40.0                 # the declared edge
    assert lay["ground"] == (c, c, 40.0 - c, lay["y_gnd_mm"])
    assert lay["ground_inset_mm"] == c
    # The short's via still lands on the plane, and the feed microstrip still
    # runs over it from the port to the ground edge.
    via_r = max(0.6, 0.6) / 2
    assert lay["ground"][0] <= lay["x_short_mm"] - via_r
    assert lay["ground"][1] < lay["port_at"][1] < lay["ground"][3]


def test_the_project_clearance_is_read_and_an_unkeepable_one_refused(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    assert board_edge_clearance_mm(pcb) == 0.5        # no project: KiCad default
    pcb.with_suffix(".kicad_pro").write_text(json.dumps(
        {"board": {"design_settings": {"rules": {"min_copper_edge_clearance": 0.3}}}}))
    assert board_edge_clearance_mm(pcb) == 0.3
    shutil.copy(SEED_PRO, pcb.with_suffix(".kicad_pro"))
    assert board_edge_clearance_mm(pcb) == 0.5        # project states none
    assert _layout(edge_clearance_mm=0.3)["ground"][:3] == (0.3, 0.3, 39.7)
    # The short sits at x = 1.3 (edge gap 1 + w/2) with a 0.3 mm via radius:
    # an inset past 1.0 mm would leave the via off the plane, so it is
    # refused, not emitted.
    assert _layout(edge_clearance_mm=1.0)["ground"][0] == 1.0
    with pytest.raises(ValueError, match="off the plane"):
        _layout(edge_clearance_mm=1.1)


def test_the_writer_stores_the_solved_ground_as_the_fill(tmp_path):
    res = _result()
    board = emit_ifa_board(res, tmp_path / "ifa.kicad_pcb")
    poly, fill = _gnd_zone(Path(board["path"]).read_text())
    x1, y1, x2, y2 = res["layout"]["ground"]
    rect = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
    assert poly == rect and fill == rect
    assert board["counterpoise"] == [x1, y1, x2, y2]
    assert board["ground_inset_mm"] == 0.5
    assert (board["board_l_mm"], board["keepout"][2]) == (40.0, 40.0)
    text = Path(board["path"]).read_text()
    assert "(filled_areas_thickness no)" in text      # else KiCad grows it 0.125 mm


@needs_cli
@pytest.mark.parametrize("kind", ["bare", "lumped_match"])
def test_the_emitted_board_is_drc_clean_stored_and_refilled(tmp_path, kind):
    pcb = (_emit(tmp_path, kind, _result()) if kind == "bare" else
           _emit(tmp_path, kind, _match_result(), lumped_match=_block()))
    assert _drc(pcb, refill=False) == []
    assert _drc(pcb, refill=True) == []


@needs_cli
@pytest.mark.parametrize("width", [0.2, 0.3, 0.5, 0.6, 1.0])
def test_the_short_via_stays_out_of_the_keepout(tmp_path, width):
    """#840: the via is 0.6 mm at least, but it was centred half a TRACE below
    the ground edge, so under a trace narrower than that its ring was in the
    keep-out: ``items_not_allowed`` from KiCad 10.0.4 on."""
    dims = _dims(trace_width_mm=width)
    res = {**_result(), "dims": dims, "layout": _layout(dims)}
    pcb = _emit(tmp_path, "narrow", res)
    y, size = map(float, re.search(
        r"\(via \(at [\d.]+ ([\d.]+)\) \(size ([\d.]+)\)", pcb.read_text()).groups())
    assert y + size / 2 <= res["layout"]["y_gnd_mm"] + 1e-6
    assert _drc(pcb, refill=False) == []
    assert _drc(pcb, refill=True) == []


@needs_cli
def test_the_pre_fix_emission_is_the_control(tmp_path):
    """The old geometry (inset 0) on the same writer fails exactly the edge
    rule — the test above is not passing because DRC grades nothing."""
    pcb = _emit(tmp_path, "legacy", _result(edge_clearance_mm=0.0))
    assert _drc(pcb, refill=False) == ["copper_edge_clearance"]


@needs_cli
def test_a_refill_is_a_no_op_on_the_counterpoise(tmp_path):
    """Stored fill vs the plot-time refill (`export_fab_package`'s
    ``--check-zones``), measured on the B.Cu films with ``zone_refill``'s own
    metrics and tolerances. MEASURED on this 40 x 30 mm board: stored
    1150.5 mm², refilled 1150.4328 mm² (KiCad rounds the four corners by
    min_thickness / 2 and moves the sides 0.5 µm). The pre-fix ground read
    1200.0 → 1150.4328 mm², a 4.1 % cut."""
    pytest.importorskip("gerbonara")
    from silkrein.core.cli import KiCadCli
    from silkrein.core.zone_refill import (
        AREA_TOL_MM2,
        AREA_TOL_REL,
        EXTENT_TOL_MM,
        copper_gerbers,
        copper_layer_metrics,
    )

    cli = KiCadCli()

    def films(pcb):
        out = {}
        for refill in (False, True):
            d = tmp_path / f"{pcb.stem}_{refill}"
            assert cli.export_gerbers(pcb, d, check_zones=refill).ok
            out[refill] = copper_layer_metrics(copper_gerbers(d)["L2,Bot"])
        return out[False], out[True]

    def delta(a, b):
        area = abs(b["region_area_mm2"] - a["region_area_mm2"])
        edge = max(abs(p - q) for p, q in
                   zip(a["region_extent_mm"], b["region_extent_mm"], strict=True))
        tol = max(AREA_TOL_MM2, AREA_TOL_REL * a["region_area_mm2"])
        return area, edge, tol

    stored, refilled = films(_emit(tmp_path, "new", _result()))
    area, edge, tol = delta(stored, refilled)
    assert stored["regions"] == refilled["regions"] == 1
    assert area <= tol and edge <= EXTENT_TOL_MM, (stored, refilled)
    assert stored["region_area_mm2"] == pytest.approx(39.0 * 29.5)

    old_s, old_r = films(_emit(tmp_path, "old", _result(edge_clearance_mm=0.0)))
    area, edge, tol = delta(old_s, old_r)
    assert area > tol and edge >= 0.5 - 1e-3          # the control moves
