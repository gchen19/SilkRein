"""SR-2983 — the fill-to-fill GND opens SR-2692's canonicaliser leaves raw still forked
KRT's diagnosis probe.

Measured on solar_charger (``design/router_bench/2026-11-26-2733-coop-finish-repeat.md``):
the probe's first oracle DRC graded the same copper twice, the refill differed
(SR-2698), and of 147 canonical entries the one that differed was a GND fill-to-fill
open — ``In1.Cu <-> F.Cu`` in run B1, ``In2.Cu <-> F.Cu`` in run B2 (teed call 000).
KRT repaired it differently, so the second DRC (call 001) graded different copper,
and its raw GND entry came back with its sides swapped (``B.Cu, F.Cu`` vs
``F.Cu, B.Cu``).

kicad-cli puts a zone sub-item at its zone outline's FIRST CORNER (solar's four GND
pours all start at (113.5, 86)), so the item names a zone layer, never a fill
island. The GND entries below are the four fill-to-fill entries of each real raw
report (B1 and B2, calls 000 and 001), as kicad-cli wrote them. The board is a
small stand-in with solar's GND structure: the four pours, with solar's uuids and
outline, stitched by a via into one cluster. In1.Cu and In2.Cu have all their
islands in that cluster (as on solar), while F.Cu and B.Cu each also hold an
isolated island, so those two layers name no single cluster.
"""
from __future__ import annotations

import copy
from pathlib import Path

from kicad_mcp import drc_anchor_canon as dac

F_CU = ("F.Cu", "442e1cab-bd44-4346-a3b6-55cab6f4edd1")
IN1 = ("In1.Cu", "efeff653-f155-42cd-8b84-3461f3719046")
IN2 = ("In2.Cu", "ea9e49b3-1044-4b40-85ae-7313b38ccbed")
B_CU = ("B.Cu", "869d419c-10bc-401a-8d90-01d52861a016")

#: The GND fill-to-fill entries of the real raw reports, side by side, in report order.
RAW = {
    ("000", "B1"): [(IN1, F_CU), (F_CU, F_CU), (B_CU, F_CU), (F_CU, B_CU)],
    ("000", "B2"): [(IN2, F_CU), (F_CU, F_CU), (B_CU, F_CU), (F_CU, B_CU)],
    ("001", "B1"): [(IN1, F_CU), (F_CU, F_CU), (B_CU, F_CU), (B_CU, F_CU)],
    ("001", "B2"): [(IN1, F_CU), (F_CU, F_CU), (B_CU, F_CU), (F_CU, B_CU)],
}

_OUTLINE = "(polygon (pts (xy 113.5 86) (xy 113.5 113) (xy 182.5 113) (xy 182.5 86)))"


def _fill(layer: str, x0: float, y0: float, x1: float, y1: float) -> str:
    return (f'(filled_polygon (layer "{layer}") '
            f"(pts (xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1})))")


def _zone(layer: str, uuid: str, *fills: tuple) -> str:
    body = " ".join(_fill(layer, *f) for f in fills)
    return (f'(zone (net 1) (net_name "GND") (layer "{layer}") (uuid "{uuid}") '
            f"(priority 0) {_OUTLINE} {body})")


def _board(tmp_path: Path) -> Path:
    main = (114, 87, 182, 112)                    # holds the stitching via at (120, 95)
    zones = [
        _zone(*F_CU, main, (160, 93, 161, 94)),   # + an isolated F.Cu island
        _zone(*IN1, main),
        _zone(*IN2, main),
        _zone(*B_CU, main, (174.5, 100.6, 178, 102.5)),   # + an isolated B.Cu island
    ]
    text = f"""(kicad_pcb (version 20241229) (generator "pcbnew")
  (layers (0 "F.Cu" signal) (4 "In1.Cu" signal) (6 "In2.Cu" signal) (2 "B.Cu" signal))
  (net 0 "") (net 1 "GND")
  (via (at 120 95) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1) (uuid "v1"))
  {" ".join(zones)}
)
"""
    p = tmp_path / "gnd.kicad_pcb"
    p.write_text(text)
    return p


def _side(zone: tuple[str, str]) -> dict:
    layer, uuid = zone
    return {"description": f"Zone [GND] on {layer}, priority 0",
            "pos": {"x": 113.5, "y": 86.0}, "uuid": uuid}


def _report(pairs) -> dict:
    return {"source": "x", "violations": [], "unconnected_items": [
        {"description": dac.PAIR_DESCRIPTION, "items": [_side(a), _side(b)],
         "severity": "error", "type": "unconnected_items"} for a, b in pairs]}


def _canon(call: str, run: str, board: Path) -> dict:
    return dac.canonicalize(copy.deepcopy(_report(RAW[call, run])), board)


def _krt_view(rep: dict) -> list:
    """What KRT's oracle reads of each entry: description and position, in order."""
    return [[(i["description"], i["pos"]["x"], i["pos"]["y"]) for i in e["items"]]
            for e in rep["unconnected_items"]]


def test_the_fixture_is_one_gnd_cluster_seen_through_four_pours(tmp_path):
    """The premise: our model puts every named side in one cluster, so each entry
    stays raw (we do not overrule KiCad), as all four did on solar."""
    rep = _canon("000", "B1", _board(tmp_path))
    assert rep[dac.STATS_KEY]["raw"] == {"same_cluster_in_our_model": 4}


def test_call_000_does_not_depend_on_which_inner_layer_the_refill_named(tmp_path):
    board = _board(tmp_path)
    b1, b2 = _canon("000", "B1", board), _canon("000", "B2", board)
    assert _krt_view(b1) == _krt_view(b2)
    assert b1["unconnected_items"] == b2["unconnected_items"]
    # the inner side is named by the cluster's first inner pour, In1.Cu, in both runs
    descs = {i["description"] for e in b2["unconnected_items"] for i in e["items"]}
    assert "Zone [GND] on In2.Cu, priority 0" not in descs
    assert "Zone [GND] on In1.Cu, priority 0" in descs
    assert b2[dac.STATS_KEY]["raw_zone_sides_renamed"] == 1
    assert b1[dac.STATS_KEY]["raw_zone_sides_renamed"] == 0


def test_call_001_does_not_depend_on_the_order_kicad_wrote_the_sides(tmp_path):
    board = _board(tmp_path)
    b1, b2 = _canon("001", "B1", board), _canon("001", "B2", board)
    assert _krt_view(b1) == _krt_view(b2)


def test_kicads_count_and_the_ambiguous_layers_stand(tmp_path):
    """F.Cu and B.Cu each hold an island outside the main cluster, so naming them
    by another layer could change which cluster the entry means: they are kept."""
    for (call, run), pairs in RAW.items():
        rep = _canon(call, run, _board(tmp_path))
        out = rep["unconnected_items"]
        assert len(out) == len(pairs)
        for e in out:
            layers = sorted(i["description"].split(" on ")[1].split(",")[0]
                            for i in e["items"])
            assert layers in (["F.Cu", "In1.Cu"], ["F.Cu", "F.Cu"], ["B.Cu", "F.Cu"])


def test_a_renamed_side_sits_where_kicad_puts_that_zone(tmp_path):
    """kicad-cli's ``pos`` for a zone sub-item is its outline's first corner; the
    renamed side keeps that convention for the zone it now names."""
    rep = _canon("000", "B2", _board(tmp_path))
    for e in rep["unconnected_items"]:
        for i in e["items"]:
            assert (i["pos"]["x"], i["pos"]["y"]) == (113.5, 86.0)
