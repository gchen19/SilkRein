"""#378 — a KiCad DRC error whose items all belong to ONE footprint is set aside.

A USB-C receptacle's GND pads sit 0.194 mm from its own mounting holes under a
0.25 mm hole-clearance rule. No placement changes that, so ``check_placement``
reports it under ``drc.footprint_internal`` (one warning per footprint) instead
of counting it in ``errors`` and calling the placement illegal. An error between
two footprints, or a footprint and the board edge, is still an error; an item
whose owner cannot be read is never internal.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
import silkroute.core.drc as core_drc

from kicad_mcp.authoring.pcb.placement_check import _drc_owner, _internal_ref, check_placement

REPO = Path(__file__).resolve().parents[2]
CORPUS_BOARD = (REPO / "experiments" / "authoring_ab_1792" / "runs_r5" / "rp2040_min"
                / "E_opus" / "rp2040_min.kicad_pcb")
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                                 reason="kicad-cli not on PATH")
needs_board = pytest.mark.skipif(not CORPUS_BOARD.exists(), reason="corpus board absent")

PARTS = {"J1": None, "U1": None}


@pytest.mark.parametrize(("desc", "owner"), [
    ("Pad A1 [GND] of J1 on F.Cu", "J1"),
    ("Pad 3 of U1 on F.Cu", "U1"),
    ("NPTH pad of J1", "J1"),
    ("PTH pad of H2", "H2"),
    ("Footprint J1", "J1"),
    ("Line on Edge.Cuts", None),
    ("Rule Area [keepout]", None),
    ("something KiCad 11 says", None),
])
def test_owner_of_each_item_kind(desc, owner):
    assert _drc_owner(desc) == owner


@pytest.mark.parametrize(("descs", "ref"), [
    (["Pad A1 [GND] of J1 on F.Cu", "NPTH pad of J1"], "J1"),
    (["Pad A1 [GND] of J1 on F.Cu", "Pad 3 of U1 on F.Cu"], None),  # two footprints
    (["Pad A1 [GND] of J1 on F.Cu", "Line on Edge.Cuts"], None),  # footprint vs edge
    (["Pad A1 [GND] of J1 on F.Cu", "something unreadable"], None),  # unknown owner
    (["Footprint J1"], None),  # one item: the other party (a keep-out) is implicit
    (["Pad 1 of X9 on F.Cu", "NPTH pad of X9"], None),  # not a part on the board
])
def test_internal_only_when_every_item_has_the_same_known_owner(descs, ref):
    items = [{"description": d, "uuid": f"u{n}"} for n, d in enumerate(descs)]
    assert _internal_ref(items, PARTS) == ref


def test_an_item_reported_against_itself_is_not_internal():
    """On a pile of stacked parts KiCad 10.0.9 reports ``clearance`` between SW2 pad 1
    and itself (one uuid, twice; runs_r4 rp2040_min E_haiku): the real collider is
    hidden, so the row stays an error. Two distinct pads with one name are fine."""
    same = {"description": "Pad 1 [RUN] of SW2 on F.Cu", "uuid": "a", "pos": {"x": 1, "y": 2}}
    assert _internal_ref([same, dict(same)], {"SW2": None}) is None
    other = {**same, "uuid": "b", "pos": {"x": 7, "y": 2}}
    assert _internal_ref([same, other], {"SW2": None}) == "SW2"
    no_uuid = [{k: v for k, v in i.items() if k != "uuid"} for i in (same, same)]
    assert _internal_ref(no_uuid, {"SW2": None}) is None


def _violation(kind, *descs, need=0.25, actual=0.194):
    return {"type": kind, "severity": "error",
            "description": f"Hole clearance violation (board setup constraints hole clearance "
                           f"{need:.4f} mm; actual {actual:.4f} mm)",
            "items": [{"description": d, "uuid": f"u{n}", "pos": {"x": 7.38, "y": 19.8}}
                      for n, d in enumerate(descs)]}


@needs_board
def test_internal_set_aside_and_cross_footprint_counted(monkeypatch):
    """A synthetic KiCad report on the real board: two J1-internal rows, one J1-vs-U1
    row, one J1-vs-edge row. The two cross rows are errors; the internal rows are one
    warning and leave ``legal`` to the rest."""
    report = {"violations": [
        _violation("hole_clearance", "Pad A1 [GND] of J1 on F.Cu", "NPTH pad of J1"),
        _violation("hole_clearance", "Pad B1 [GND] of J1 on F.Cu", "NPTH pad of J1"),
        _violation("hole_clearance", "Pad A5 [CC1] of J1 on F.Cu", "Pad 3 [GND] of U1 on F.Cu"),
        _violation("copper_edge_clearance", "Pad A1 [GND] of J1 on F.Cu",
                   "Line on Edge.Cuts"),
    ]}
    monkeypatch.setattr(core_drc, "run_drc", lambda *a, **k: SimpleNamespace(report=report))
    res = check_placement(CORPUS_BOARD, run_drc=True)
    drc = res["drc"]
    assert drc["errors"] == 2 and drc["by_kind"] == {"copper_edge_clearance": 1,
                                                      "hole_clearance": 1}
    assert [i["items"] for i in drc["items"]] == [["J1.A1", "edge"], ["J1.A5", "U1.3"]]
    assert drc["footprint_internal_count"] == 2 and drc["footprint_internal_refs"] == ["J1"]
    assert {r["ref"] for r in drc["footprint_internal"]} == {"J1"}
    assert "no placement changes it" in drc["footprint_internal_note"]
    assert res["counts"]["drc_footprint_internal"] == 2 and res["counts"]["drc_errors"] == 2
    assert res["errors"] == 2 and res["legal"] is False

    # Only the internal rows left: legal, and one warning for J1 (not one per row).
    report["violations"] = report["violations"][:2]
    clean = check_placement(CORPUS_BOARD, run_drc=True)
    assert clean["errors"] == 0 and clean["legal"] is True
    assert clean["warnings"] == res["warnings"]
    report["violations"] = []
    none = check_placement(CORPUS_BOARD, run_drc=True)
    assert "footprint_internal" not in none["drc"]
    assert clean["warnings"] == none["warnings"] + 1


@needs_kicad
@needs_board
def test_the_usb_c_board_is_legal_with_its_four_rows_set_aside():
    """The real board, under KiCad's own DRC: J1 (GCT USB4105) GND pads against its
    own NPTH holes, 0.194 mm under a 0.25 mm rule, four times."""
    res = check_placement(CORPUS_BOARD, run_drc=True)
    drc = res["drc"]
    assert drc["ran"] and drc["errors"] == 0 and drc["items"] == []
    assert drc["footprint_internal_count"] == 4 and drc["footprint_internal_refs"] == ["J1"]
    assert sorted(r["items"][0] for r in drc["footprint_internal"]) == [
        "J1.A1", "J1.A12", "J1.B1", "J1.B12"]
    assert all((r["kind"], r["ref"], r["items"][1], r["need_mm"], r["actual_mm"])
               == ("hole_clearance", "J1", "NPTH pad of J1", 0.25, 0.194)
               for r in drc["footprint_internal"])
    assert res["counts"]["drc_footprint_internal"] == 4
    assert res["errors"] == 0 and res["unchecked"] == [] and res["legal"] is True


def test_the_tool_docstring_names_the_key():
    import kicad_mcp.server as server
    assert "footprint_internal" in server.mcp._tool_manager.get_tool("check_placement").description
