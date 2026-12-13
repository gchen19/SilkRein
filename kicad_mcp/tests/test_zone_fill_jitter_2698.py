"""SR-2698 — a refill that moved no copper must not read as a fill change.

KiCad 10's filler lands solar_charger in one of two states run to run (three F.Cu
pours flip together; nothing in our staging, threads or ASLR decides it). The two
states' point lists differ, so a point-list comparison calls every refill of the
testbed a change. :mod:`kicad_mcp.zone_fill_diff` compares fills within tolerances
and ``run_refill_zones`` reports it as ``res.zone_fills``.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.zone_fill_diff import (
    HAUSDORFF_TOL_MM,
    compare_fill,
    compare_zone_fills,
    read_zone_fills,
)

HERE = Path(__file__).parent
TWO_STATES = HERE / "datasets" / "zone_fill_jitter_2698" / "batt_fcu_two_states.json"
SOLAR = HERE.parent.parent / "solar_charger"

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


def _states() -> tuple[np.ndarray, np.ndarray]:
    d = json.loads(TWO_STATES.read_text())
    return np.array(d["state_a"], dtype=float), np.array(d["state_b"], dtype=float)


def _rect(x0, y0, x1, y1) -> np.ndarray:
    return np.array([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], dtype=float)


def _board(*zones: tuple[str, str, list[np.ndarray]]) -> str:
    out = ["(kicad_pcb\n\t(version 20241229)\n"]
    for uuid, net, islands in zones:
        out.append(f'\t(zone\n\t\t(net_name "{net}")\n\t\t(layer "F.Cu")\n'
                   f'\t\t(uuid "{uuid}")\n\t\t(polygon\n\t\t\t(pts (xy 0 0) (xy 50 0) (xy 50 50))\n'
                   "\t\t)\n")
        for isl in islands:
            pts = " ".join(f"(xy {x:.6f} {y:.6f})" for x, y in isl)
            out.append(f'\t\t(filled_polygon\n\t\t\t(layer "F.Cu")\n\t\t\t(pts {pts})\n\t\t)\n')
        out.append("\t)\n")
    out.append(")\n")
    return "".join(out)


# --- the measured case ---------------------------------------------------------------

def test_the_two_measured_states_differ_point_for_point():
    a, b = _states()
    # What any point-list comparison sees: the fills are not the same.
    assert len(a) != len(b)
    assert {tuple(p) for p in a} != {tuple(p) for p in b}


def test_the_two_measured_states_are_jitter_not_a_change():
    a, b = _states()
    got = compare_fill([a], [b])
    assert got["status"] == "jitter", got
    assert abs(got["area_delta_mm2"]) == pytest.approx(0.0332, abs=1e-3)
    assert got["hausdorff_mm"] == pytest.approx(0.0679, abs=1e-3)
    assert got["hausdorff_mm"] < HAUSDORFF_TOL_MM


def test_identical_fills_are_identical():
    a, _ = _states()
    assert compare_fill([a], [a.copy()])["status"] == "identical"


# --- real changes stay changes -------------------------------------------------------

def test_a_local_notch_past_the_outline_bound_is_changed():
    # 0.3 x 0.3 mm notch: 0.09 mm² is just over the area floor, and the notch's
    # inner corner is 0.3 mm from the old outline — far past the Hausdorff bound.
    a = _rect(0, 0, 10, 10)
    b = np.array([(0, 0), (4.85, 0), (4.85, 0.3), (5.15, 0.3), (5.15, 0), (10, 0),
                  (10, 10), (0, 10)], dtype=float)
    got = compare_fill([a], [b])
    assert got["status"] == "changed" and "outline" in got["reason"]


def test_an_edge_moved_a_little_over_a_long_run_is_changed_by_area():
    # 0.02 mm along a 40 mm edge: well under the Hausdorff bound, 0.8 mm² of copper.
    got = compare_fill([_rect(0, 0, 40, 40)], [_rect(0, 0, 40, 40.02)])
    assert got["hausdorff_mm"] < HAUSDORFF_TOL_MM
    assert got["status"] == "changed" and got["reason"] == "area"


def test_an_island_dropped_is_changed():
    got = compare_fill([_rect(0, 0, 40, 40), _rect(45, 0, 46, 1)], [_rect(0, 0, 40, 40)])
    assert got["status"] == "changed" and "island count" in got["reason"]


def test_board_level_census_and_one_sided_zones():
    a, b = _states()
    gnd = [_rect(0, 0, 40, 40)]
    before = _board(("u-batt", "+BATT", [a]), ("u-gnd", "GND", gnd), ("u-gone", "X", gnd))
    after = _board(("u-batt", "+BATT", [b]), ("u-gnd", "GND", gnd), ("u-new", "Y", gnd))
    fills = read_zone_fills(before)
    assert set(fills) == {"u-batt", "u-gnd", "u-gone"} and fills["u-batt"]["net"] == "+BATT"
    got = compare_zone_fills(before, after)
    assert [r["zone"] for r in got["identical"]] == ["u-gnd"]
    assert [r["zone"] for r in got["jitter"]] == ["u-batt"]
    assert sorted(r["zone"] for r in got["changed"]) == ["u-gone", "u-new"]
    assert got["copper_changed"] is True
    no_change = compare_zone_fills(_board(("u-batt", "+BATT", [a])),
                                   _board(("u-batt", "+BATT", [b])))
    assert no_change["copper_changed"] is False


# --- the seam: run_refill_zones on the testbed ---------------------------------------

@needs_cli
def test_refilling_a_normalised_testbed_reports_no_copper_change(tmp_path: Path):
    """Within one KiCad build, a refill of a refill moves no copper — only jitter.

    The comparison is NOT refill-vs-committed, and the board is refilled twice
    before the refill under test. The committed file is format 20241229, and
    KiCad 10.0.0's first save rewrites the `F&B.Cu` THT/NPTH pads of J1, J2 and
    J7 as `*.Cu`. Reloaded that way, those pads carve the inner pours: the next
    refill takes 0.24-3.38 mm² off +VDC/VBUS/GND on In1/In2. That is a real
    copper change, and ``compare_zone_fills`` rightly calls it ``changed``
    (SR-2698). The macOS CI runner's kicad-cli already shows it on the first
    refill. From the second save on, the file is a fixed point: refills 3 and 4
    differ only by the filler's two-state jitter.

    Since SR-2727 ``run_refill_zones`` writes those NPTH pads ``*.Cu`` before the
    first refill (the carve is the correct fill: the legacy read pours across the
    holes), so the first refill already lands on the fixed point."""
    from kicad_mcp.drc import run_refill_zones

    for name in ("solar_charger.kicad_pcb", "solar_charger.kicad_pro"):
        shutil.copyfile(SOLAR / name, tmp_path / name)
    pcb = tmp_path / "solar_charger.kicad_pcb"
    rules = SOLAR / "solar_charger.kicad_pcb"
    first = run_refill_zones(pcb, rules_from=rules)
    assert first.ok, first.stderr[-500:]
    # Against the committed fill: checked and complete. The verdict depends on
    # how the build reads the legacy pads, so it is not asserted.
    assert first.zone_fills and first.zone_fills["checked"], first.zone_fills
    assert first.zone_fills["zones"] == 19
    assert "zone_fills" in first.to_dict()

    assert run_refill_zones(pcb, rules_from=rules).ok  # read back in KiCad 10's own format

    third = run_refill_zones(pcb, rules_from=rules)
    assert third.ok, third.stderr[-500:]
    zf = third.zone_fills
    assert zf and zf["checked"], zf
    # Whichever of the two states each refill landed in, no zone moved copper.
    assert zf["changed"] == [], zf["changed"]
    assert zf["copper_changed"] is False
    assert len(zf["identical"]) + len(zf["jitter"]) == 19
