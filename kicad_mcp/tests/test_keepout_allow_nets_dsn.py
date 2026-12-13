"""SR-547 ask 1c — an ``allow_nets`` keep-out must not lock the router out.

The asset tag's antenna keep-out bars pour/tracks/vias so the ground plane stops
short of the meander, and ``allow_nets: ["RF_ANT"]`` says the feed may still
enter. The ``.kicad_dru`` rule expresses that exactly. The DSN did not: KiCad's
exporter writes the zone as

    (keepout "" (polygon F.Cu 0  0 0  18600 0  18600 -13000  0 -13000  0 0))

which is net-blind, so Freerouting walled the feed out of the region it must
enter and reported ``RF_ANT`` as ``needs_placement`` — while a hand-drawn track
there is DRC-clean.

**There is no net-scoped keep-out to emit.** Verified with ``javap`` against the
``freerouting-2.2.4.jar`` the KiCad plugin ships:

* ``Structure.insert_keepout`` → ``BasicBoard.insert_obstacle(Area, layer,
  clearance_class, FixedState)`` — the overload with **no** net array. The
  keepout scope's only rule handle is ``(clearance_class …)``, which changes the
  margin, not who may enter.
* ``ObstacleArea.is_obstacle(Item)`` *does* open with
  ``if (p_other.shares_net(this)) return false;`` — the board model can express
  the exception; no DSN scope ever populates those nets.
* ``(plane <net> <shape>)`` is the only structure-scope construct carrying a net,
  and ``Structure`` inserts it with ``is_obstacle=false`` — it bars nothing.

So the exception has to be geometric: the region **minus** a corridor per
invited net that has a pad inside it. Enforcement does not move — the DRU rule
still bars every other net from the whole region — but the router stops
concluding the feed is impossible.

⚠ Verified here at DSN **text** level plus the jar's parser shapes. The
Freerouting round-trip ("the feed now routes") is NOT verified: a concurrent
session owns the router and this repo forbids concurrent Freerouting runs.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.analysis.layout_rules import (
    board_keepout_allow_nets_from_dru,
    board_keepout_dru_rules,
    board_keepouts_from_project,
)
from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
from kicad_mcp.autorouter.dsn_si import (
    _rect_subtract,
    augment_dsn_text,
    rewrite_board_keepouts,
)

ANT = [0.0, 0.0, 18.6, 13.0]

# A minimal DSN in KiCad's own shape — the two keep-out lines are copied
# verbatim from a real ``pcbnew.ExportSpecctraDSN`` run on the fixture below.
DSN = """(pcb "b.dsn"
  (parser
    (string_quote ")
    (host_cad "KiCad's Pcbnew")
  )
  (resolution um 10)
  (unit um)
  (structure
    (layer F.Cu (type signal))
    (layer B.Cu (type signal))
    (boundary (path pcb 0  0 0  30000 0  30000 -40000  0 -40000  0 0))
    (keepout "" (polygon F.Cu 0  0 0  18600 0  18600 -13000  0 -13000  0 0))
    (keepout "" (polygon B.Cu 0  0 0  18600 0  18600 -13000  0 -13000  0 0))
  )
  (network
  )
  (wiring
  )
)
"""


def _spec(*, allow_nets=("RF_ANT",), ant_at=(10.0, 8.0), rect=None) -> dict:
    """A BLE-module-plus-antenna board: E1 sits inside the keep-out, U1 outside."""
    return {
        "parts": [
            {"ref": "U1", "value": "BLE", "footprint": "QFN-16",
             "symbol": "Connector_Generic:Conn_01x16",
             "at_mm": [120.0, 100.0], "pcb_at_mm": [24.0, 25.0]},
            {"ref": "E1", "value": "ANT", "footprint": "0402",
             "symbol": "Device:R", "at_mm": [100.0, 110.0],
             "pcb_at_mm": list(ant_at)},
            {"ref": "C1", "value": "100nF", "footprint": "0402",
             "symbol": "Device:C", "at_mm": [110.0, 110.0],
             "pcb_at_mm": [24.0, 33.0]},
        ],
        "nets": [
            {"name": "RF_ANT", "nodes": [["U1", "1"], ["E1", "1"]]},
            {"name": "GND", "nodes": [["U1", "9"], ["E1", "2"], ["C1", "2"]]},
            {"name": "+3V3", "nodes": [["U1", "2"], ["C1", "1"]]},
        ],
        "board": {
            "layers": 2, "size_mm": [30.0, 40.0], "origin_mm": [0.0, 0.0],
            "keepouts": [{
                "name": "ANTENNA", "rect_mm": list(rect or ANT),
                "layers": "all_copper", "copperpour": "not_allowed",
                "tracks": "not_allowed", "vias": "not_allowed",
                "allow_nets": list(allow_nets),
            }],
        },
    }


def _areas(tmp_path: Path, **kw) -> list[dict]:
    res = build_pcb(parse_spec(_spec(**kw)), tmp_path / "b.kicad_pcb",
                    generate_pours=True)
    return res.get("board_keepout_areas", [])


def _keepout_lines(text: str) -> list[str]:
    return [ln.strip() for ln in text.splitlines() if "(keepout" in ln]


def _covered(text: str, layer: str, x: float, y: float) -> bool:
    """Is board point ``(x, y)`` mm inside some emitted keep-out on ``layer``?

    Reads the DSN back the way Freerouting does: µm, y-negated.
    """
    import re
    for m in re.finditer(
            r"\(keepout\s+(?:\"[^\"]*\")?\s*\(polygon\s+(\S+)\s+\S+\s+"
            r"([-\d.\s]+?)\)\s*\)", text):
        if m.group(1) != layer:
            continue
        raw = m.group(2).split()
        pts = [(float(raw[i]) / 1000.0, -float(raw[i + 1]) / 1000.0)
               for i in range(0, len(raw), 2)]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        if min(xs) <= x <= max(xs) and min(ys) <= y <= max(ys):
            return True
    return False


# --- the corridors build_pcb derives from allow_nets + pad geometry ---------

def test_allow_nets_pad_inside_produces_a_corridor(tmp_path: Path):
    (area,) = _areas(tmp_path)
    (win,) = area["allow_windows_mm"]
    x0, y0, x1, y1 = win
    # 1 mm wide, centred on E1 pad 1 (the 0402's pad 1 sits ~0.5 mm left of the
    # body origin at x = 10), and it runs out to the region edge nearest the rest
    # of RF_ANT's copper — U1 is below the region, at y = 25.
    assert (x1 - x0) == pytest.approx(1.0)
    assert y1 == pytest.approx(ANT[3])
    assert x0 < 9.5 < x1
    assert y0 < 8.0            # overshoots the pad so a trace can land on it


def test_no_allow_nets_no_corridor(tmp_path: Path):
    (area,) = _areas(tmp_path, allow_nets=())
    assert "allow_windows_mm" not in area


def test_allowed_net_entirely_outside_the_region_gets_no_corridor(tmp_path: Path):
    """Nothing to reach ⇒ nothing to carve; the wall stays whole."""
    (area,) = _areas(tmp_path, ant_at=(25.0, 35.0))
    assert "allow_windows_mm" not in area


def test_corridor_stays_inside_the_region(tmp_path: Path):
    (area,) = _areas(tmp_path)
    for x0, y0, x1, y1 in area["allow_windows_mm"]:
        assert ANT[0] <= x0 < x1 <= ANT[2]
        assert ANT[1] <= y0 < y1 <= ANT[3]


# --- allow_nets → the DSN keep-out ------------------------------------------

def test_dsn_keepout_is_carved_for_the_allowed_net(tmp_path: Path):
    areas = _areas(tmp_path)
    out, applied = rewrite_board_keepouts(DSN, areas)
    (win,) = areas[0]["allow_windows_mm"]
    mid_x = (win[0] + win[2]) / 2.0
    mid_y = (win[1] + win[3]) / 2.0

    # The blanket, un-named keep-out is gone; every replacement names its area.
    assert '(keepout ""' not in out
    assert all('"ANTENNA"' in ln for ln in _keepout_lines(out))
    # The corridor is open on both copper layers…
    for layer in ("F.Cu", "B.Cu"):
        assert not _covered(out, layer, mid_x, mid_y)
        # …and the rest of the region is still walled off.
        assert _covered(out, layer, 2.0, 2.0)
        assert _covered(out, layer, 17.0, 12.0)
    assert [a["name"] for a in applied] == ["ANTENNA", "ANTENNA"]
    assert [a["layer"] for a in applied] == ["F.Cu", "B.Cu"]


def test_the_blanket_keepout_covers_the_corridor_before_the_rewrite(tmp_path: Path):
    """The defect itself: as exported, the corridor point is walled off."""
    areas = _areas(tmp_path)
    (win,) = areas[0]["allow_windows_mm"]
    mid = ((win[0] + win[2]) / 2.0, (win[1] + win[3]) / 2.0)
    assert _covered(DSN, "F.Cu", *mid)


def test_rewrite_is_a_noop_without_allow_nets(tmp_path: Path):
    areas = _areas(tmp_path, allow_nets=())
    out, applied = rewrite_board_keepouts(DSN, areas)
    assert out == DSN
    assert applied == []


def test_augment_dsn_text_is_byte_identical_without_allow_nets(tmp_path: Path):
    assert augment_dsn_text(DSN) == DSN
    assert augment_dsn_text(
        DSN, board_keepouts=_areas(tmp_path, allow_nets=())) == DSN


def test_unmatched_keepouts_are_left_alone():
    """A keep-out whose geometry matches no declaration — a switcher rule area,
    a hand-drawn one — must survive untouched."""
    out, applied = rewrite_board_keepouts(DSN, [{
        "name": "ELSEWHERE", "rect_mm": [20.0, 20.0, 25.0, 25.0],
        "allow_nets": ["RF_ANT"], "allow_windows_mm": [[21.0, 20.0, 22.0, 25.0]],
    }])
    assert out == DSN
    assert applied == []


def test_multiple_allowed_nets_each_get_a_corridor(tmp_path: Path):
    """Two invited nets, two pads inside, two corridors — and both are open."""
    spec = _spec(allow_nets=("RF_ANT", "GND"))
    res = build_pcb(parse_spec(spec), tmp_path / "m.kicad_pcb",
                    generate_pours=True)
    (area,) = res["board_keepout_areas"]
    wins = area["allow_windows_mm"]
    assert len(wins) == 2, wins
    out, applied = rewrite_board_keepouts(DSN, [area])
    for x0, y0, x1, y1 in wins:
        assert not _covered(out, "F.Cu", (x0 + x1) / 2.0, (y0 + y1) / 2.0)
    assert _covered(out, "F.Cu", 2.0, 2.0)
    assert applied[0]["replaced_with"] >= 3


def test_emitted_keepout_polygons_are_closed_rings(tmp_path: Path):
    """Match KiCad's own vertex convention (first point repeated) so a rewritten
    keep-out reads like a native one."""
    import re
    out, _ = rewrite_board_keepouts(DSN, _areas(tmp_path))
    for m in re.finditer(r"\(polygon\s+\S+\s+\S+\s+([-\d.\s]+?)\)\s*\)", out):
        raw = m.group(1).split()
        assert len(raw) % 2 == 0
        assert raw[:2] == raw[-2:], raw


# --- allow_nets → the .kicad_dru rule --------------------------------------

def test_dru_rule_excludes_every_allowed_net():
    (rule,) = board_keepout_dru_rules([{
        "name": "ANTENNA", "allow_nets": ["RF_ANT", "GND"],
        "tracks": "not_allowed", "vias": "not_allowed",
        "copperpour": "not_allowed", "pads": "allowed",
        "footprints": "allowed"}])
    assert "A.insideArea('ANTENNA')" in rule
    assert "A.NetName != 'RF_ANT'" in rule
    assert "A.NetName != 'GND'" in rule


def test_dru_allow_nets_round_trip(tmp_path: Path):
    """The DRU is the project's durable record of the exception — ``autoroute``
    is handed only a ``.kicad_pcb``, so it has to be recoverable."""
    dru = tmp_path / "b.kicad_dru"
    dru.write_text("(version 1)\n" + "\n".join(board_keepout_dru_rules([{
        "name": "ANTENNA", "allow_nets": ["RF_ANT", "GND"],
        "tracks": "not_allowed", "vias": "not_allowed",
        "copperpour": "not_allowed", "pads": "allowed",
        "footprints": "allowed"}])) + "\n")
    assert board_keepout_allow_nets_from_dru(dru) == {
        "ANTENNA": ["RF_ANT", "GND"]}


def test_dru_recovery_ignores_a_keepout_with_no_exception(tmp_path: Path):
    dru = tmp_path / "b.kicad_dru"
    dru.write_text("(version 1)\n" + "\n".join(board_keepout_dru_rules([{
        "name": "ANTENNA", "allow_nets": [], "tracks": "not_allowed",
        "vias": "not_allowed", "copperpour": "not_allowed",
        "pads": "allowed", "footprints": "allowed"}])) + "\n")
    assert board_keepout_allow_nets_from_dru(dru) == {}


def test_dru_recovery_survives_a_missing_file(tmp_path: Path):
    assert board_keepout_allow_nets_from_dru(tmp_path / "nope.kicad_dru") == {}


# --- recovery straight off a shipped project -------------------------------

def test_corridors_recovered_from_disk_match_the_emitters(tmp_path: Path):
    """``autoroute`` gets a bare ``.kicad_pcb``: the corridors must be
    reconstructible from the board's named zones + the sibling DRU alone."""
    spec = _spec()
    pcb = tmp_path / "b.kicad_pcb"
    res = build_pcb(parse_spec(spec), pcb, generate_pours=True)
    (area,) = res["board_keepout_areas"]
    (tmp_path / "b.kicad_dru").write_text(
        "(version 1)\n" + "\n".join(board_keepout_dru_rules([area])) + "\n")

    (recovered,) = board_keepouts_from_project(pcb)
    assert recovered["name"] == "ANTENNA"
    assert recovered["allow_nets"] == ["RF_ANT"]
    assert recovered["rect_mm"] == pytest.approx(area["rect_mm"])
    assert len(recovered["allow_windows_mm"]) == len(area["allow_windows_mm"])
    for got, want in zip(recovered["allow_windows_mm"],
                         area["allow_windows_mm"], strict=True):
        assert list(got) == pytest.approx(list(want))


def test_corridors_survive_a_kicad_resave(tmp_path: Path):
    """SR-1905 — KiCad 10 re-saves the board without a net table (pads carry
    ``(net "name")``). The pad-centre reader only knew ``(net N "name")``, so
    after any save the recovery returned ``[]`` and the router got the blanket
    keep-out back — silently."""
    import shutil
    import subprocess
    cli = shutil.which("kicad-cli")
    if cli is None:
        pytest.skip("kicad-cli not on PATH")
    pcb = tmp_path / "b.kicad_pcb"
    res = build_pcb(parse_spec(_spec()), pcb, generate_pours=True)
    (area,) = res["board_keepout_areas"]
    (tmp_path / "b.kicad_dru").write_text(
        "(version 1)\n" + "\n".join(board_keepout_dru_rules([area])) + "\n")
    before = board_keepouts_from_project(pcb)
    subprocess.run([cli, "pcb", "upgrade", "--force", str(pcb)],
                   check=True, capture_output=True, timeout=120)
    assert '(net "RF_ANT")' in pcb.read_text()
    after = board_keepouts_from_project(pcb)
    assert len(after) == 1 and after[0]["allow_nets"] == ["RF_ANT"]
    assert len(after[0]["allow_windows_mm"]) == len(before[0]["allow_windows_mm"])
    for got, want in zip(after[0]["allow_windows_mm"],
                         before[0]["allow_windows_mm"], strict=True):
        assert list(got) == pytest.approx(list(want), abs=1e-3)


def test_recovery_raises_when_the_boards_nets_cannot_be_read(tmp_path: Path):
    """SR-1905 — keep-outs with ``allow_nets``, pads, and not one named net:
    ``[]`` would hand the router a keep-out its own net cannot enter."""
    import re

    from kicad_mcp.analysis.pdn_parse import NetsNotReadable
    pcb = tmp_path / "b.kicad_pcb"
    res = build_pcb(parse_spec(_spec()), pcb, generate_pours=True)
    (area,) = res["board_keepout_areas"]
    (tmp_path / "b.kicad_dru").write_text(
        "(version 1)\n" + "\n".join(board_keepout_dru_rules([area])) + "\n")
    pcb.write_text(re.sub(r'\(net \d+ "[^"]*"\)', "", pcb.read_text()))
    with pytest.raises(NetsNotReadable):
        board_keepouts_from_project(pcb)


def test_recovery_returns_nothing_without_a_dru(tmp_path: Path):
    pcb = tmp_path / "b.kicad_pcb"
    build_pcb(parse_spec(_spec()), pcb, generate_pours=True)
    assert board_keepouts_from_project(pcb) == []


# --- the rectangle subtraction itself --------------------------------------

@pytest.mark.parametrize("holes, expect_area", [
    ([], 100.0),
    ([[0.0, 0.0, 10.0, 10.0]], 0.0),                    # hole swallows it
    ([[4.0, 0.0, 6.0, 10.0]], 80.0),                    # full-height slot
    ([[4.0, 5.0, 6.0, 10.0]], 90.0),                    # half-height notch
    ([[0.0, 0.0, 2.0, 2.0], [8.0, 8.0, 10.0, 10.0]], 92.0),
])
def test_rect_subtract_conserves_area(holes, expect_area):
    parts = _rect_subtract((0.0, 0.0, 10.0, 10.0), holes)
    got = sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in parts)
    assert got == pytest.approx(expect_area)


def test_rect_subtract_parts_are_disjoint_and_avoid_the_hole():
    parts = _rect_subtract((0.0, 0.0, 10.0, 10.0), [[4.0, 5.0, 6.0, 10.0]])
    assert parts
    for x0, y0, x1, y1 in parts:
        assert x1 > x0 and y1 > y0
        # No part may contain the hole's centre.
        assert not (x0 <= 5.0 <= x1 and y0 <= 7.5 <= y1)
    # Pairwise disjoint interiors.
    for i, a in enumerate(parts):
        for b in parts[i + 1:]:
            assert not (min(a[2], b[2]) - max(a[0], b[0]) > 1e-9
                        and min(a[3], b[3]) - max(a[1], b[1]) > 1e-9)


def test_a_corridor_that_swallows_the_region_keeps_the_original_keepout():
    """Carving everything would silently delete the wall. Better to hand the
    router the keep-out it was given and let the DRU rule be the arbiter."""
    dsn = ('(structure\n  (keepout "" (polygon F.Cu 0  0 0  1000 0  1000 -1000'
           "  0 -1000  0 0))\n)\n")
    out, applied = rewrite_board_keepouts(dsn, [{
        "name": "K", "rect_mm": [0.0, 0.0, 1.0, 1.0], "allow_nets": ["N"],
        "allow_windows_mm": [[0.0, 0.0, 1.0, 1.0]]}])
    assert out == dsn
    assert applied == []


def test_a_region_thinner_than_the_corridor_still_yields_a_valid_rect():
    """Clamping to the region must not invert the rectangle."""
    from kicad_mcp.authoring.pcb_writer import _corridor_rect
    x0, y0, x1, y1 = _corridor_rect(
        5.0, 0.2, (0.0, 0.0, 10.0, 0.4), [(5.0, 9.0)], 0.5)
    assert x0 < x1 and y0 < y1
    assert (y0, y1) == (0.0, 0.4)          # clamped to the strip
    assert _rect_subtract((0.0, 0.0, 10.0, 0.4), [[x0, y0, x1, y1]]) == [
        (0.0, 0.0, x0, 0.4), (x1, 0.0, 10.0, 0.4)]


def test_a_non_um_dsn_is_scaled_not_mis_scaled():
    """KiCad exports µm, but ``(resolution mm …)`` must not be read as µm."""
    dsn = ("(resolution mm 10)\n(structure\n"
           '  (keepout "" (polygon F.Cu 0  0 0  18.6 0  18.6 -13  0 -13  0 0))\n)\n')
    out, applied = rewrite_board_keepouts(dsn, [{
        "name": "A", "rect_mm": [0.0, 0.0, 18.6, 13.0], "allow_nets": ["X"],
        "allow_windows_mm": [[9.0, 6.0, 10.0, 13.0]]}])
    assert applied and applied[0]["replaced_with"] == 3
    assert "18600" not in out            # not silently promoted to µm
    assert "(polygon F.Cu 0  0 0  18.6 0  18.6 -6  0 -6  0 0)" in out
    assert "(polygon F.Cu 0  10 -6  18.6 -6  18.6 -13  10 -13  10 -6)" in out


def test_rect_subtract_clips_a_hole_that_pokes_outside():
    parts = _rect_subtract((0.0, 0.0, 10.0, 10.0), [[-5.0, 4.0, 5.0, 6.0]])
    got = sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in parts)
    assert got == pytest.approx(100.0 - 5.0 * 2.0)
