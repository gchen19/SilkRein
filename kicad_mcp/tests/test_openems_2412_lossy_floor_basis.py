"""SR-2412: ``IFA_ETA_RAD_FLOOR_LOSSY`` sits where the measurement put it.

Solver-free. Reads the committed results of
``scripts/openems_2412_lossy_floor.py`` (``design/openems_2412_lossy_floor.json``:
seven recorded IFAs replayed at tan δ 0.01 / 0.02 / 0.03, σ 5.8e7, plus
deliberately broken rigs) and holds the constant to them, so the floor cannot
be moved by feel again without re-measuring — and the data cannot drift from
the records it claims to replay.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.openems.ifa_geometry import IFA_ETA_RAD_FLOOR, IFA_ETA_RAD_FLOOR_LOSSY

_DATA = Path(__file__).resolve().parents[2] / "design" / "openems_2412_lossy_floor.json"
#: The margin the floor must keep on each side (the SR-2412 decision rule).
_MARGIN = 0.10


@pytest.fixture(scope="module")
def rows() -> list[dict]:
    if not _DATA.exists():
        pytest.skip(f"{_DATA} not in this checkout")
    data = json.loads(_DATA.read_text())
    out = [r for r in data["rows"] if r.get("ok")]
    assert len(out) >= 20, f"expected the full SR-2412 grid, got {len(out)} rows"
    return out


def test_every_replay_control_reproduces_its_record(rows):
    """The tan δ 0.02 rows rebuild a recorded eval ``best`` — if η_rad moved,
    the replay is not the antenna it claims to be and nothing else here holds."""
    ctl = [r for r in rows if r["loss_tangent"] == 0.02 and not r.get("mod")]
    assert len(ctl) >= 5
    for r in ctl:
        assert r["eta_rad"] == pytest.approx(r["recorded"]["eta_rad"], abs=0.01), r["id"]


def test_good_designs_on_fr4_clear_the_lossy_floor_with_margin(rows):
    good = [r for r in rows if r["kind"] == "good" and r["loss_tangent"] <= 0.03]
    assert {r["board"] for r in good} >= {"ble", "wifi_dual", "wifi5", "lora_2l_a8"}
    worst = min(good, key=lambda r: r["eta_rad"])
    assert worst["eta_rad"] - IFA_ETA_RAD_FLOOR_LOSSY >= _MARGIN, worst


def test_the_rig_break_fails_the_lossy_floor_with_margin(rows):
    """The failure the floor exists for: the SR-583 NF2FF normal inversion."""
    brk = [r for r in rows if r["id"].startswith("ble_rig_break")]
    assert len(brk) == 1
    assert IFA_ETA_RAD_FLOOR_LOSSY - brk[0]["eta_rad"] >= _MARGIN, brk[0]


def test_physical_but_poor_designs_are_not_what_the_floor_fails(rows):
    """Electrically small / mis-tapped folds and a near-shorted feed read
    0.49-0.71 on FR-4 — above the floor. They fail ``matched_at_f0``; the η
    check is a rig control, and a pass says the rig is not broken, not that
    the antenna is efficient."""
    poor = [r for r in rows if r["kind"] == "poor"
            or r["id"] in ("ble_shorted_feed@0.02", "ble_detuned@0.02")]
    assert poor
    for r in poor:
        assert r["eta_rad"] >= IFA_ETA_RAD_FLOOR_LOSSY, r["id"]
        assert "matched_at_f0" in r["failed_checks"], r["id"]


def test_the_lossy_floor_stays_below_the_lossless_one():
    assert IFA_ETA_RAD_FLOOR_LOSSY < IFA_ETA_RAD_FLOOR
