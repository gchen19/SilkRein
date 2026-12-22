"""Phase 17 — the board-only ground-truth runner (review fix 2).

Grades a freshly-emitted genuine BQ25622 board against the datasheet ground-truth
rubric (``design/ground_truth_rubrics_2026-06-08/bq25622.json``). Guards two
things: (1) the datasheet-faithful plane stack + layer count stay correct (the E1
mapping — PGND on In1.Cu+B.Cu, 4 layers), and (2) the via-stitch ground-truth gaps
(no under-IC field, one return via per cap) stay RED until E2/E4 land — a failing
test to turn green.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig
from kicad_mcp.authoring.recipes.ground_truth_runner import (
    _net_resolver,
    grade_board,
    parse_pcb,
    resolve_net,
)
from tests.conftest import seeded_footprints

sys.path.insert(0, str(Path(__file__).parent))
import test_bq25622_genuine as bq

_RUBRIC = (Path(__file__).resolve().parents[2]
           / "design/ground_truth_rubrics_2026-06-08/bq25622.json")
_needs_rubric = pytest.mark.skipif(
    not _RUBRIC.exists(), reason="ground-truth rubric JSON not present")


# --- fast unit tests: the load-bearing format-duality parser ---------------

@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("WQFN-HR18__RYK_TEX"):
        yield


def test_net_resolver_handles_both_forms():
    netof = _net_resolver('(net 11 "GND")')
    assert netof("(net 11)") == "GND"            # numeric ref → declaration table
    assert netof('(net "PMID")') == "PMID"       # name-only form (routed fixtures)
    assert netof('(net_name "SW")') == "SW"      # zone form
    assert netof("(no net here)") is None


def test_resolve_net_ground_alias_and_substring():
    assert resolve_net("PGND", ["GND", "PMID"]) == "GND"   # ground alias
    assert resolve_net("SYS", ["GND", "SYS"]) == "SYS"     # exact
    assert resolve_net("VBUS", ["GND"]) is None            # absent


def test_parse_pcb_reads_footprints_zones_vias():
    txt = ('(kicad_pcb (layers (0 "F.Cu" signal) (2 "B.Cu" signal))\n'
           '(net 1 "GND")\n'
           '(footprint "C" (at 5 5 90) (property "Reference" "C1" (at 0 0))\n'
           '  (pad "2" smd roundrect (at -0.5 0) (size 1 1) (net 1 "GND")))\n'
           '(via (at 5 5) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1))\n'
           '(zone (net 1) (net_name "GND") (layer "B.Cu")))\n')
    pcb = parse_pcb(txt)
    assert "C1" in pcb["footprints"] and pcb["footprints"]["C1"]["pads"][0]["net"] == "GND"
    assert pcb["vias"][0]["net"] == "GND" and pcb["vias"][0]["layers"] == ("F.Cu", "B.Cu")
    assert {"net": "GND", "layer": "B.Cu"} in pcb["zones"]


# --- the genuine golden board vs the rubric --------------------------------

def _golden_board(tmp_path):
    """Emit the genuine 4-layer datasheet-fidelity board: golden recipe
    (inductor-with-SYS + In1+B PGND stack), per-cap return + SW vias, BTST back,
    plus the E2 under-IC PGND via field + E4 multi-via cap returns."""
    bq._register()
    res = build_project(
        bq._spec(), tmp_path / "p", project_name="bq", place_board=True,
        layout_recipes=["bq25622_golden"], extra_lib_symbols=bq.LIB_SYMBOLS,
        return_vias=True, wide_net_vias=True, thermal_via_field=True,
        placer=BoardPlacerConfig(backside_opposite=True))
    return res


@_needs_rubric
def test_golden_board_satisfies_plane_and_layer_ground_truth(tmp_path):
    """The datasheet-faithful stack (E1): PGND on In1.Cu+B.Cu, SW on In2.Cu, 4 layers
    — the corrected rubric (review fix 1) must PASS on the golden board."""
    pcb = Path(_golden_board(tmp_path)["files"]["pcb"])
    rows = {r["id"]: r for r in
            grade_board(json.loads(_RUBRIC.read_text()), pcb.read_text())}
    assert rows["plane_stack"]["status"] == "PASS", rows["plane_stack"]
    assert rows["layer_count"]["status"] == "PASS", rows["layer_count"]


@_needs_rubric
def test_via_stitch_ground_truth_is_green(tmp_path):
    """E2 + E4: the under-IC PGND via field and the per-cap multi-via returns are
    now generated, so the two via-stitch gates PASS on the golden board with their
    electrical metrics beating the single-via baseline (was the E2/E4 RED gap)."""
    res = _golden_board(tmp_path)
    pcb = Path(res["files"]["pcb"])
    rows = {r["id"]: r for r in
            grade_board(json.loads(_RUBRIC.read_text()), pcb.read_text())}

    # E2 — under-IC field present, SHORT-FREE, and as good as the package allows.
    e2 = rows["under_ic_via_field"]
    assert e2["status"] == "PASS", e2
    # ⚠ SR-1353 — this floor was 2, and asserted `return_r_improvement_x >= 2.0`.
    # SR-1324 then proved that one of those two vias was drilled through pad U1.1
    # on the BTST net, a short `kicad-cli pcb drc` does not report; its geometric
    # guard drops it, leaving ONE legal under-IC via on this package. The
    # parallel-barrel improvement the old assertion demanded was bought by the
    # shorting via, so it is required only where the package can honour it.
    #
    # Trail, each step measured: EVM ~12-20 -> 3 (min via) -> 2 (SR-1255, the
    # fab-legal 0.8 mm hole-to-hole pitch) -> 1 (SR-1324, the short).
    assert e2["measured"]["via_field_count"] >= 1                 # package-honest floor
    assert (e2["measured"]["dc_return_resistance_mohm"]
            <= e2["measured"]["dc_return_resistance_single_via_mohm"])
    if e2["measured"]["via_field_count"] >= 2:
        assert e2["measured"]["return_r_improvement_x"] >= 2.0    # parallel barrels
    # The assertion that carries the weight now, and the one SR-1324 showed was
    # silently violated: no field via is drilled through a foreign-net pad.
    assert e2["measured"]["via_on_foreign_pad"] == 0, e2["measured"]
    assert res["layout_recipes"]["thermal_via_field_stamped"] >= 1

    # E4 — every power cap has >= 2 return vias at its ground pad.
    e4 = rows["per_cap_return_vias"]
    assert e4["status"] == "PASS", e4
    assert e4["measured"]["worst"] >= 2
    assert all(c >= 2 for c in e4["measured"]["vias_per_cap"].values()), e4
