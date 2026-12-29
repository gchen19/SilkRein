"""SR-2860 — ``engine="krt"`` lays every impedance-class net at its rule width.

On the SR-2641 board (``jlcpcb_4layer`` + ``controlled_impedance``: RF_FEED at
0.35 mm through a per-net ``z50_RF_FEED`` rule that lives only in the
``.kicad_dru``, USB_D+/- in ``DiffPair_USB`` at 0.266 mm) the KRT arm shipped
8 KiCad ``track_width`` errors: segments of both nets at the 0.20 mm Default.
Two causes, both needed for the fix:

* **The staging.** ``_stage_project_file`` put only the ``.kicad_pro`` beside
  the copy KRT routes, so KRT's design-rule resolver never saw the
  ``.kicad_dru`` (the grader did — ``_copy_sidecars`` runs after the route).
* **The neck.** KRT's post-route width neck narrowed every wide segment that
  grazed a foreign pad's bounding circle to the layer default, below the
  net's own rule minimum (KRT holds the minimum itself since 0.25.2, KRT#2288;
  before that it was a patch of ours).

The integration test routes the board with the INSTALLED KRT, so it goes red
if the submodule is repinned to a KRT without the neck fix.
"""
from __future__ import annotations

import shutil
from collections import Counter

import pytest

from kicad_mcp.autorouter.routability_board_rules import _stage_project_file


def test_stage_project_file_stages_the_dru(tmp_path):
    src = tmp_path / "in.kicad_pcb"
    out = tmp_path / "o" / "out.kicad_pcb"
    out.parent.mkdir()
    (tmp_path / "in.kicad_pro").write_text("pro")
    (tmp_path / "in.kicad_dru").write_text("(version 1)")
    _stage_project_file(src, out)
    assert (out.parent / "out.kicad_pro").read_text() == "pro"
    assert (out.parent / "out.kicad_dru").read_text() == "(version 1)"   # was absent
    (out.parent / "out.kicad_dru").write_text("already")
    _stage_project_file(src, out)                                   # never overwrites
    assert (out.parent / "out.kicad_dru").read_text() == "already"


def _spec() -> dict:
    """The SR-2641 board, as ``test_impedance_neck_2721`` builds it."""
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "at_mm": [100, 50]},
            {"ref": "J1", "value": "USB", "footprint": "SOIC-8", "at_mm": [120, 50]},
            {"ref": "J2", "value": "ANT", "footprint": "SOIC-8", "at_mm": [110, 65]}],
        "nets": [
            {"name": "RF_FEED", "nodes": [["U1", "1"], ["J2", "1"]]},
            {"name": "GND", "nodes": [["U1", "2"], ["J1", "2"], ["J2", "2"]]},
            {"name": "USB_D+", "nodes": [["U1", "3"], ["J1", "3"]]},
            {"name": "USB_D-", "nodes": [["U1", "4"], ["J1", "4"]]}],
        "board": {"layers": 4, "fab_profile": "jlcpcb_4layer", "controlled_impedance": True,
                  "impedance_solve": "height",      # the default before #831: 0.35 mm is kept
                  "impedance_targets": [
                      {"net": "RF_FEED", "z0": 50, "width_mm": 0.35, "layer": "F.Cu"}]}}


def test_krt_routes_impedance_nets_at_their_rule_width(tmp_path):
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH")
    from kicad_mcp.authoring import build_project
    from kicad_mcp.autorouter.engines import route_krt
    from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend
    from kicad_mcp.cli import KiCadCli
    ok, why = KiCadRoutingToolsBackend().available()
    if not ok:
        pytest.skip(why)
    assert build_project(_spec(), str(tmp_path), project_name="b", schematic=False)["ok"]
    pcb, routed = tmp_path / "b.kicad_pcb", tmp_path / "krt.kicad_pcb"
    assert pcb.with_suffix(".kicad_dru").is_file()

    res = route_krt(pcb, out_pcb=routed, timeout_s=300.0)
    assert res["ok"], res.get("reason")
    # the oracle: KiCad's DRC on the SHIPPED bundle, with its own sidecars
    rep = KiCadCli().drc(routed, report_path=tmp_path / "oracle.json",
                         schematic_parity=False).report
    errors = Counter(v["type"] for v in rep.get("violations") or []
                     if v.get("severity") == "error")
    assert errors["track_width"] == 0, errors                       # was 8
    assert errors["clearance"] == 0, errors
    assert not rep.get("unconnected_items")
    assert res["drc_errors_by_type"].get("track_width", 0) == 0
