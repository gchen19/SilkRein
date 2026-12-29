"""SR-496 — spec-level copper keep-outs (``board.keepouts``).

The only keep-out emitter was the switcher rule area, which deliberately keeps
``copperpour allowed``: it bars victim routing from a switch node without
deleting the ground return plane underneath. A PCB antenna needs the exact
opposite — a meandered monopole only radiates if the ground plane STOPS before
it — so the one geometric constraint that decides whether an on-board antenna
works could not be stated at all.

Three consequences are asserted here, matching the issue: the pour respects it,
the stitching generator stays out of it, and a ``.kicad_dru`` rule makes
``kicad-cli pcb drc`` actually enforce it (the zone flags alone are only
autorouter / fill hints).
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from kicad_mcp.analysis.layout_rules import board_keepout_dru_rules
from kicad_mcp.authoring.board_spec import parse_board_spec
from kicad_mcp.authoring.pcb_writer import (
    _emit_keepout_zone, build_pcb, parse_spec,
)

ANT = [0.0, 0.0, 21.5, 13.0]


def _spec(with_keepout: bool = True):
    parts = [{"ref": "U1", "value": "BLE", "footprint": "QFN-16",
              "symbol": "Connector_Generic:Conn_01x16",
              "at_mm": [120.0, 100.0], "pcb_at_mm": [15.0, 25.0]}]
    for i in range(4):
        parts.append({"ref": f"C{i + 1}", "value": "100nF", "footprint": "0402",
                      "symbol": "Device:C", "at_mm": [100.0 + 5 * i, 110.0],
                      "pcb_at_mm": [6.0 + 6.0 * i, 32.0]})
    nets = [
        {"name": "RF_ANT", "nodes": [["U1", "1"]]},
        {"name": "+3V3",
         "nodes": [["U1", "2"]] + [[f"C{i + 1}", "1"] for i in range(4)]},
        {"name": "GND",
         "nodes": [["U1", "9"]] + [[f"C{i + 1}", "2"] for i in range(4)]},
    ]
    board = {"layers": 2, "size_mm": [30.0, 40.0], "origin_mm": [0.0, 0.0]}
    if with_keepout:
        board["keepouts"] = [{
            "name": "ANTENNA", "rect_mm": ANT, "layers": "all_copper",
            "copperpour": "not_allowed", "tracks": "not_allowed",
            "vias": "not_allowed", "allow_nets": ["RF_ANT"]}]
    return {"parts": parts, "nets": nets, "board": board}


def _build(tmp_path: Path, name: str, **kw) -> str:
    pcb = tmp_path / f"{name}.kicad_pcb"
    build_pcb(parse_spec(_spec(**kw)), pcb, generate_pours=True,
              generate_stitching=True, stitch_pitch_mm=3.0)
    return pcb.read_text()


def _vias(text):
    return [(float(x), float(y)) for x, y in
            re.findall(r"\(via\s*\(at ([-\d.]+) ([-\d.]+)\)", text)]


# --- the generalised emitter stays byte-identical for the switcher ----------

def test_switcher_defaults_are_unchanged():
    """Phase 17 E2's call site passes no flags and must emit exactly what it
    always did — copperpour ALLOWED, so the GND return plane survives."""
    pts = [(0.0, 0.0), (10.0, 0.0), (10.0, 5.0), (0.0, 5.0)]
    z = _emit_keepout_zone("SW1", pts, ("F.Cu", "B.Cu"))
    assert "(tracks not_allowed)" in z
    assert "(vias not_allowed)" in z
    assert "(pads allowed)" in z
    assert "(copperpour allowed)" in z
    assert "(footprints allowed)" in z


def test_emitter_rejects_a_bad_flag():
    pts = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    with pytest.raises(ValueError, match="must be 'allowed' or 'not_allowed'"):
        _emit_keepout_zone("X", pts, ("F.Cu",), copperpour="nope")


# --- spec parsing -----------------------------------------------------------

def test_keepout_parses_with_antenna_defaults():
    board = parse_board_spec({"layers": 2, "size_mm": [30.0, 40.0],
                              "keepouts": [{"name": "A", "rect_mm": ANT}]})
    ko = board.keepouts[0]
    # Declaring a keep-out in a spec means "keep copper out" — unlike the
    # switcher rule area, whose purpose is the opposite.
    assert ko.copperpour == "not_allowed"
    assert ko.tracks == "not_allowed"
    assert ko.vias == "not_allowed"
    assert ko.pads == "allowed"
    assert ko.allow_nets == []


def test_keepout_rect_is_normalised():
    board = parse_board_spec({"layers": 2, "size_mm": [30.0, 40.0],
                              "keepouts": [{"name": "A",
                                            "rect_mm": [21.5, 13.0, 0.0, 0.0]}]})
    assert board.keepouts[0].rect_mm == (0.0, 0.0, 21.5, 13.0)


@pytest.mark.parametrize("raw, match", [
    ({"rect_mm": ANT}, "needs 'name' and 'rect_mm'"),
    ({"name": "A"}, "needs 'name' and 'rect_mm'"),
    ({"name": "A", "rect_mm": [0, 0, 1]}, r"rect_mm must be"),
    ({"name": "A", "rect_mm": [0, 0, 0, 5]}, "degenerate"),
    ({"name": "A", "rect_mm": ANT, "copperpour": "maybe"}, "must be 'allowed'"),
    ({"name": "A", "rect_mm": ANT, "allow_nets": "RF"}, "must be a list"),
])
def test_keepout_parse_errors(raw, match):
    with pytest.raises(ValueError, match=match):
        parse_board_spec({"layers": 2, "size_mm": [30.0, 40.0],
                          "keepouts": [raw]})


# --- consequence 1 + 2: the zone is emitted, stitching stays out ------------

def test_keepout_zone_is_emitted_with_pour_barred(tmp_path: Path):
    pcb = _build(tmp_path, "ant")
    assert '(name "ANTENNA")' in pcb
    zone = pcb[pcb.index('(name "ANTENNA")'):]
    keepout = zone[zone.index("(keepout"):zone.index("(polygon")]
    assert "(copperpour not_allowed)" in keepout
    assert "(tracks not_allowed)" in keepout
    assert "(vias not_allowed)" in keepout


def test_stitch_vias_stay_out_of_the_keepout(tmp_path: Path):
    with_ko = _vias(_build(tmp_path, "with"))
    without = _vias(_build(tmp_path, "without", with_keepout=False))

    def _inside(vs):
        return [v for v in vs
                if ANT[0] <= v[0] <= ANT[2] and ANT[1] <= v[1] <= ANT[3]]

    # Without the declaration the grid floods straight through the antenna.
    assert len(_inside(without)) > 0
    assert _inside(with_ko) == []
    assert len(with_ko) < len(without)


def test_no_keepouts_is_byte_identical(tmp_path: Path):
    """A spec that declares no keep-outs must emit exactly what it always did."""
    a = tmp_path / "a.kicad_pcb"
    b = tmp_path / "b.kicad_pcb"
    spec = _spec(with_keepout=False)
    build_pcb(parse_spec(spec), a, generate_pours=True,
              generate_stitching=True, stitch_pitch_mm=3.0)
    spec2 = _spec(with_keepout=False)
    spec2["board"]["keepouts"] = []
    build_pcb(parse_spec(spec2), b, generate_pours=True,
              generate_stitching=True, stitch_pitch_mm=3.0)
    assert a.read_bytes() == b.read_bytes()
    assert "(name " not in a.read_text()


# --- consequence 3: the DRU rule DRC actually enforces ----------------------

def test_dru_rule_bars_everything_but_the_allowed_net():
    areas = [{"name": "ANTENNA", "allow_nets": ["RF_ANT"],
              "tracks": "not_allowed", "vias": "not_allowed",
              "copperpour": "not_allowed", "pads": "allowed",
              "footprints": "allowed"}]
    (rule,) = board_keepout_dru_rules(areas)
    assert "A.insideArea('ANTENNA')" in rule
    assert "A.NetName != 'RF_ANT'" in rule
    assert "disallow" in rule
    for tok in ("track", "via", "zone"):
        assert tok in rule
    assert "pad" not in rule.split("disallow")[1]


def test_dru_rule_skipped_when_nothing_is_barred():
    areas = [{"name": "OPEN", "allow_nets": [], "tracks": "allowed",
              "vias": "allowed", "copperpour": "allowed", "pads": "allowed",
              "footprints": "allowed"}]
    assert board_keepout_dru_rules(areas) == []


def test_build_project_writes_the_dru_and_surfaces_the_areas(tmp_path: Path):
    """A board that declares ONLY keep-outs (no crosstalk / switcher / length
    match) still needs its .kicad_dru written — that guard used to exclude it."""
    from kicad_mcp.authoring import build_project

    res = build_project(spec=_spec(), out_dir=tmp_path, project_name="ant",
                        generate_pours=True, generate_stitching=True,
                        stitch_pitch_mm=3.0)
    assert res["ok"]
    assert [a["name"] for a in res["board_keepout_areas"]] == ["ANTENNA"]
    dru = res["files"]["dru"]
    assert dru, "no .kicad_dru written for a keep-out-only board"
    text = Path(dru).read_text()
    assert "A.insideArea('ANTENNA')" in text
    # the board has the name of the sheet, where the net is drawn with a label
    assert "A.NetName != '/RF_ANT'" in text
    assert '"/RF_ANT"' in Path(res["files"]["pcb"]).read_text()
