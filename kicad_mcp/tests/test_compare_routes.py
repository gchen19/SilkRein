"""Per-net routed copper measurement and revision comparison."""
from __future__ import annotations

import asyncio
import csv
import math
from pathlib import Path

import pytest
from silkrein.core.analysis.route_measure import (
    _arc_length_mm,
    compare_routes,
    measure_routes,
    write_csv,
)

from kicad_mcp import server

REPO = Path(__file__).resolve().parents[2]


def _board(path: Path, body: str) -> Path:
    path.write_text(
        '(kicad_pcb (version 20241229) (generator "test")\n'
        '  (layers (0 "F.Cu" signal) (2 "B.Cu" signal))\n'
        '  (net 0 "") (net 1 "SIG") (net 2 "PWR")\n'
        + body + ')\n', encoding="utf-8")
    return path


def test_arc_length_is_exact():
    # Quarter circle centred at (0, 0), radius 10 mm
    r = 10.0
    a, m, b = (r, 0.0), (r / math.sqrt(2), r / math.sqrt(2)), (0.0, r)
    assert _arc_length_mm(a, m, b) == pytest.approx(math.pi / 2 * r, abs=1e-6)


@pytest.mark.parametrize(("mid", "end", "sweep"), [
    ((10 / math.sqrt(2), -10 / math.sqrt(2)), (0.0, -10.0), math.pi / 2),
    ((-10 / math.sqrt(2), -10 / math.sqrt(2)), (0.0, 10.0), 3 * math.pi / 2),
    ((-10 / math.sqrt(2), 10 / math.sqrt(2)), (0.0, -10.0), 3 * math.pi / 2),
])
def test_arc_length_handles_clockwise_and_long_sweeps(mid, end, sweep):
    """Clockwise quarter, clockwise 270 degrees, and counter-clockwise 270 degrees."""
    assert _arc_length_mm((10.0, 0.0), mid, end) == pytest.approx(10 * sweep, abs=1e-6)


def test_arc_length_of_a_whole_circle():
    """KiCad reads an arc with start == end as a full turn (DRC: 18.8496 mm)."""
    got = _arc_length_mm((113.0, 110.0), (107.0, 110.0), (113.0, 110.0))
    assert got == pytest.approx(2 * math.pi * 3, abs=1e-6)


def test_arcs_are_read_from_a_kicad_pcb(tmp_path):
    q = 10 / math.sqrt(2)
    pcb = _board(tmp_path / "arcs.kicad_pcb",
                 f'\t(arc (start 10 0) (mid {q:.6f} {q:.6f}) (end 0 10) '
                 f'(width 0.2) (layer "F.Cu") (net 1))\n'
                 f'\t(arc (start 10 0) (mid {-q:.6f} {-q:.6f}) (end 0 10) '
                 f'(width 0.2) (layer "B.Cu") (net 2))\n')
    got = measure_routes(pcb)
    assert got["nets"]["SIG"]["mm"] == pytest.approx(10 * math.pi / 2, abs=0.001)
    assert got["nets"]["SIG"]["segments"] == 1
    assert got["nets"]["PWR"]["mm"] == pytest.approx(10 * 3 * math.pi / 2, abs=0.001)
    assert "F.Cu/0.2=15.7080" in got["nets"]["SIG"]["detail"]
    assert got["total_mm"] == pytest.approx(10 * 2 * math.pi, abs=0.002)


def test_measure_routes_matches_kicad_pcbnew_on_solar_charger():
    """Independent second source: measure.py (pcbnew) -> 2052.842 mm, 266 vias."""
    pcb = REPO / "solar_charger" / "solar_charger.kicad_pcb"
    if not pcb.is_file():
        pytest.skip("solar_charger board not present")
    got = measure_routes(pcb)
    assert got["total_mm"] == pytest.approx(2052.842, abs=0.005)
    assert got["total_vias"] == 266
    assert got["nets"]["Net-(J1-D+-PadA6)"]["mm"] == pytest.approx(2.7387, abs=0.001)


def test_compare_routes_delta_csv_and_filter(tmp_path):
    before = _board(tmp_path / "old.kicad_pcb",
                    '\t(segment (start 0 0) (end 10 0) (width 0.2) '
                    '(layer "F.Cu") (net 1))\n'
                    '\t(via (at 5 0) (size 0.6) (drill 0.3) '
                    '(layers "F.Cu" "B.Cu") (net 2))\n')
    after = _board(tmp_path / "new.kicad_pcb",
                   '\t(segment (start 0 0) (end 8 0) (width 0.2) '
                   '(layer "F.Cu") (net 1))\n'
                   '\t(via (at 5 0) (size 0.6) (drill 0.3) '
                   '(layers "F.Cu" "B.Cu") (net 2))\n'
                   '\t(via (at 6 0) (size 0.6) (drill 0.3) '
                   '(layers "F.Cu" "B.Cu") (net 2))\n')
    got = compare_routes(after, before_pcb=before)
    by_net = {r["net"]: r for r in got["nets"]}
    assert by_net["SIG"]["mm"] == pytest.approx(8.0)
    assert by_net["SIG"]["delta_mm"] == pytest.approx(-2.0)
    assert by_net["PWR"]["vias"] == 2 and by_net["PWR"]["delta_vias"] == 1
    assert got["delta_total_mm"] == pytest.approx(-2.0)
    assert got["delta_total_vias"] == 1
    assert got["nets"][0]["net"] == "SIG"  # largest decrease first
    assert "F.Cu/0.2=8.0000" in by_net["SIG"]["detail"]
    filtered = compare_routes(after, before_pcb=before, nets=["SIG"])
    assert len(filtered["nets"]) == 1
    assert filtered["total_mm"] == 8.0 and filtered["delta_total_mm"] == -2.0
    assert filtered["delta_total_vias"] == 0

    out = tmp_path / "cmp.csv"
    write_csv(got, out)
    rows = list(csv.reader(out.read_text(encoding="utf-8-sig").splitlines(), delimiter=";"))
    assert rows[0] == ["net", "mm", "vias", "delta_mm", "delta_vias",
                       "layer/width_mm=length_mm"]
    assert rows[1][:5] == ["SIG", "8.0", "0", "-2.0", "0"]
    with pytest.raises(FileExistsError):
        write_csv(got, out)


def test_a_renamed_net_shows_as_removed_and_added(tmp_path):
    seg = ('\t(segment (start 0 0) (end 10 0) (width 0.2) '
           '(layer "F.Cu") (net 1))\n')
    before = _board(tmp_path / "old.kicad_pcb", seg)
    after = _board(tmp_path / "new.kicad_pcb",
                   seg.replace('(net 1)', '(net 2)'))
    got = compare_routes(after, before_pcb=before)
    by_net = {r["net"]: r for r in got["nets"]}
    assert set(by_net) == {"SIG", "PWR"}
    assert (by_net["SIG"]["mm"], by_net["SIG"]["delta_mm"]) == (0.0, -10.0)
    assert (by_net["PWR"]["mm"], by_net["PWR"]["delta_mm"]) == (10.0, 10.0)
    assert got["delta_total_mm"] == 0.0


def test_compare_routes_real_board_before_and_after(tmp_path):
    """Real board: solar_charger's USB D+ leg, stripped vs routed.

    Independent second source: ``measure.py`` (KiCad pcbnew) reads
    ``Net-(J1-D+-PadA6)`` as 2.7387 mm, 0 vias on F.Cu/0.2.
    """
    pcb = REPO / "solar_charger" / "solar_charger.kicad_pcb"
    if not pcb.is_file():
        pytest.skip("solar_charger board not present")
    from silkrein.server.tools.routing import strip_tracks_and_vias

    stripped = tmp_path / "solar_charger.stripped.kicad_pcb"
    strip_tracks_and_vias(str(pcb), str(stripped))
    got = compare_routes(str(pcb), before_pcb=str(stripped),
                         nets=["Net-(J1-D+-PadA6)"])
    row = got["nets"][0]
    assert row["net"] == "Net-(J1-D+-PadA6)"
    assert row["mm"] == pytest.approx(2.7387, abs=0.001)
    assert row["vias"] == 0
    assert row["delta_mm"] == pytest.approx(2.7387, abs=0.001)
    assert "F.Cu/0.2=2.7387" in row["detail"]
    assert got["delta_total_mm"] == pytest.approx(2.7387, abs=0.001)
    out = tmp_path / "cmp.csv"
    write_csv(got, out)
    assert "Net-(J1-D+-PadA6);2.7387;0;2.7387;0;" in out.read_text(encoding="utf-8-sig")


def test_compare_routes_tool_is_registered():
    names = {t.name for t in asyncio.run(server.mcp.list_tools())}
    assert "compare_routes" in names
