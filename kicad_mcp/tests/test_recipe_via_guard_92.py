"""#92 — the last two via placers that skipped the pad guard.

``generate_hot_loop_wiring`` returned a return via on every ``gnd_stitch``
companion's ground pad with no pad guard, and ``generate_via_in_pad_fanout``
filtered only when a ``cli`` was given. Both now go through
``_guard_candidate_vias``, and both report what they refuse in a ``declined``
list; the via-in-pad stamp surfaces that list in its report and warnings.
"""
from __future__ import annotations

import math
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.parts.authoring.library_footprint import build_catalog_entry

from kicad_mcp import sexpr
from kicad_mcp.analysis.pdn import _parse_pads
from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
from kicad_mcp.authoring.recipes import (
    generate_hot_loop_wiring,
    generate_via_in_pad_fanout,
)
from tests import test_return_via_pad_guard_3424 as tps
from tests.conftest import seeded_footprints

# --- generate_hot_loop_wiring: return vias are guarded -----------------------


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("RWL0009A"):
        yield


@pytest.fixture(scope="module")
def small_bare(tmp_path_factory):
    """The SR-3424 TPS61235 board with C1 0201 / C2 01005 / C3 0402, no return
    vias stamped (what the hot-loop wiring generator sees)."""
    return tps._build(tmp_path_factory.mktemp("bare"), small=True, return_vias=False)


def test_hot_loop_return_vias_refuse_the_crowded_cap_and_report_it(small_bare):
    _res, pcb, circuit, bound = small_bare
    declined: list = []
    wires, vias = generate_hot_loop_wiring(bound, circuit, pcb, declined=declined)

    assert len(wires) == 3
    centres = tps._gnd_pad_centres(pcb)
    on_pad = {ref for ref, c in centres.items()
              if any(math.dist(v.at_mm, c) < 1e-3 for v in vias)}
    assert on_pad == {"C3", "C4"}          # C2 (01005) is crowded; C3/C4 have room
    assert all(v.net == "GND" for v in vias)

    (rec,) = declined
    assert rec["net"] == "GND" and rec["reason"] == "pad_clearance"
    assert rec["via_size_mm"] == 0.6
    assert math.dist(rec["at_mm"], centres["C2"]) < 1e-3
    first = rec["conflicts"][0]
    assert (first["pad"], first["net"], first["gap_mm"]) == ("C2.1", "VOUT", 0.0)


def test_hot_loop_return_vias_are_unchanged_where_every_cap_has_room(tmp_path):
    from tests.test_hot_loop_fixed_wiring import _emit_recipe_board

    pcb, circ, bound = _emit_recipe_board(tmp_path)
    declined: list = []
    _wires, vias = generate_hot_loop_wiring(bound, circ, pcb, declined=declined)
    assert len(vias) == 3 and declined == []


def test_hot_loop_wiring_threads_cli_and_declined_to_the_guard(monkeypatch, small_bare):
    import silkrein.layout.authoring.recipes.hot_loop_wiring as HW

    seen: dict = {}

    def guard(pcb_path, vias, cli, *, via_size_mm, via_drill_mm, declined=None):
        seen.update(cli=cli, via_size_mm=via_size_mm, via_drill_mm=via_drill_mm)
        if declined is not None:
            declined.append({"net": "GND", "at_mm": [0.0, 0.0],
                             "via_size_mm": via_size_mm, "reason": "guard"})
        return list(vias)[1:]

    monkeypatch.setattr(HW, "_guard_candidate_vias", guard)
    _res, pcb, circuit, bound = small_bare
    sentinel = object()
    declined: list = []
    _wires, vias = generate_hot_loop_wiring(
        bound, circuit, pcb, cli=sentinel, via_size_mm=0.5, via_drill_mm=0.25,
        declined=declined)
    assert seen == {"cli": sentinel, "via_size_mm": 0.5, "via_drill_mm": 0.25}
    assert len(vias) == 2 and len(declined) == 1


# --- generate_via_in_pad_fanout: the no-oracle path is guarded ---------------

#: A synthetic 0.4 mm-pitch row of 0.3 x 0.2 mm pads; the default 0.3 mm via at
#: one pad's centre leaves 0.15 mm to each neighbour, under the board's 0.2 mm.
_H92 = """(footprint "H92" (layer "F.Cu") (attr smd)
 (property "Reference" "REF**" (at 0 -2) (layer "F.SilkS"))
 (pad "1" smd rect (at 0 0) (size 0.3 0.2) (layers "F.Cu" "F.Mask"))
 (pad "2" smd rect (at 0 0.4) (size 0.3 0.2) (layers "F.Cu" "F.Mask"))
 (pad "3" smd rect (at 0 0.8) (size 0.3 0.2) (layers "F.Cu" "F.Mask"))
 (fp_rect (start -0.5 -0.5) (end 0.5 1.3) (stroke (width 0.05) (type solid)) (fill no)
  (layer "F.CrtYd")))"""


def _row_spec() -> dict:
    return {
        "board": {"layers": 2, "fab_profile": "jlcpcb_2layer"},
        "parts": [{"ref": "U1", "value": "X", "footprint": "H92"}],
        "nets": [{"name": "A", "nodes": [["U1", "1"]]},
                 {"name": "B", "nodes": [["U1", "2"]]},
                 {"name": "C", "nodes": [["U1", "3"]]}],
    }


@pytest.fixture
def pitch_row(tmp_path):
    """A board with one synthetic 0.4 mm-pitch IC row, and its circuit."""
    mod = tmp_path / "H92.kicad_mod"
    mod.write_text(_H92)
    prev = pcb_writer.FOOTPRINT_CATALOG.get("H92")
    pcb_writer.FOOTPRINT_CATALOG["H92"] = build_catalog_entry("t:H92", mod)
    try:
        spec = _row_spec()
        pcb = tmp_path / "row.kicad_pcb"
        build_pcb(parse_spec(spec), pcb, place_board=True)
        yield pcb, parse_spec(spec), SimpleNamespace(ic_ref="U1")
    finally:
        if prev is None:
            pcb_writer.FOOTPRINT_CATALOG.pop("H92", None)
        else:
            pcb_writer.FOOTPRINT_CATALOG["H92"] = prev


def _pad_centres(pcb: Path) -> list[list[float]]:
    pads = _parse_pads(sexpr.load(pcb))
    return [[round(pads[("U1", str(i))].world_at[0], 4),
             round(pads[("U1", str(i))].world_at[1], 4)] for i in (1, 2, 3)]


def test_no_oracle_via_in_pad_fanout_refuses_crowded_pads(pitch_row):
    pcb, circuit, bound = pitch_row
    declined: list = []
    vias, od, drill = generate_via_in_pad_fanout(
        bound, circuit, pcb, cli=None, declined=declined)

    assert (od, drill) == (0.3, 0.15)
    assert vias == []
    assert sorted(r["at_mm"] for r in declined) == sorted(_pad_centres(pcb))
    assert len(vias) + len(declined) == 3
    for rec in declined:
        assert rec["reason"] == "pad_clearance" and rec["via_size_mm"] == 0.3
        assert rec["conflicts"] and all(c["gap_mm"] < rec["clearance_mm"]
                                        for c in rec["conflicts"])
    middle = next(r for r in declined if r["at_mm"] == _pad_centres(pcb)[1])
    assert {c["pad"] for c in middle["conflicts"]} == {"U1.1", "U1.3"}
    # the declined list is optional: the old call shape gets the guarded result too
    again, _od, _drill = generate_via_in_pad_fanout(bound, circuit, pcb, cli=None)
    assert again == []


def test_no_oracle_via_in_pad_fanout_keeps_every_via_with_room(tmp_path):
    spec = {
        "board": {"layers": 2, "fab_profile": "jlcpcb_2layer"},
        "parts": [{"ref": "U1", "value": "X", "footprint": "QFN-16"}],
        "nets": [{"name": "A", "nodes": [["U1", "1"]]},
                 {"name": "B", "nodes": [["U1", "2"]]},
                 {"name": "C", "nodes": [["U1", "3"]]}],
    }
    pcb = tmp_path / "qfn.kicad_pcb"
    build_pcb(parse_spec(spec), pcb, place_board=True)
    declined: list = []
    vias, _od, _drill = generate_via_in_pad_fanout(
        SimpleNamespace(ic_ref="U1"), parse_spec(spec), pcb, cli=None, declined=declined)
    assert len(vias) == 3 and declined == []


def test_with_cli_via_in_pad_fanout_reports_the_refused_pads(pitch_row):
    from kicad_mcp.cli import KiCadCli, find_kicad_cli
    if find_kicad_cli() is None:
        pytest.skip("kicad-cli not found — the DRC oracle is unavailable")
    pcb, circuit, bound = pitch_row
    declined: list = []
    vias, _od, _drill = generate_via_in_pad_fanout(
        bound, circuit, pcb, cli=KiCadCli(), declined=declined)
    assert vias == [] and sorted(r["at_mm"] for r in declined) == sorted(_pad_centres(pcb))
    assert all(r["reason"] == "pad_clearance" for r in declined)


def test_the_via_in_pad_stamp_reports_its_refusals(monkeypatch, pitch_row):
    import silkrein.core.cli as core_cli
    from silkrein.authoring.authoring import recipe_stamps as RS

    monkeypatch.setattr(core_cli, "KiCadCli", lambda *_a, **_k: object())
    pcb, circuit, bound = pitch_row
    report: dict = {}
    assert RS._stamp_recipe_via_in_pad_fanout(
        pcb, [bound], circuit, "full", report=report) == 0
    assert len(report["via_in_pad_fanout_declined"]) == 3

    result: dict = {}
    RS.note_unplaced_copper(result, report, [])
    warning = next(w for w in result["warnings"] if w.startswith("via in pad fanout:"))
    assert warning.startswith("via in pad fanout: 3 via(s) not placed")
    assert "U1.2" in warning
