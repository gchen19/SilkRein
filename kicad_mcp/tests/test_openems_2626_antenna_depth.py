"""Issue SR-2626 — the antenna region's depth is bounded by the brief.

Round 5 D (SR-2539): a 50 × 100 mm brief with 20 mm of its length for the
antenna; 10 limbs × 9 mm at 10 mm height and a 1 mm trace came out 20.5 mm
deep, a 100.5 mm board, and nothing refused it. SR-2194 bounded only the edge.
Pinned here without openEMS: the layout arithmetic, the refusal before any
solve, the ``tune_height`` ceiling clamp, and the MCP surface.
"""
from __future__ import annotations

import inspect

import pytest

import kicad_mcp.openems.ifa as ifa_facade
import kicad_mcp.openems.server as srv
from kicad_mcp.openems import ifa_tune as _IFA
from kicad_mcp.openems.ifa_depth import (
    antenna_depth_mm,
    antenna_depth_record,
    depth_capped_height_max,
)
from kicad_mcp.openems.ifa_geometry import _ifa_layout, meander_arm_mm
from kicad_mcp.openems.ifa_sim import simulate_ifa
from kicad_mcp.openems.ifa_tune import tune_ifa
from tests.util.rebind import rebind_everywhere

# Round 5 D's geometry (antenna_ifa_lte_low): 80 mm of ground + 20 mm region.
D = {"height_mm": 10.0, "trace_width_mm": 1.0, "n_limbs": 10,
     "amplitude_mm": 9.0, "gnd_len_mm": 80.0, "gnd_width_mm": 50.0}


def _d_layout(**kw):
    w, h = D["trace_width_mm"], D["height_mm"]
    arm = 130.0
    dims = {"trace_width_mm": w, "arm_mm": arm, "height_mm": h,
            "feed_offset_mm": 0.25 * arm}
    fold = meander_arm_mm(arm, w, n_limbs=D["n_limbs"],
                          amplitude_mm=D["amplitude_mm"])
    return _ifa_layout(dims, gnd_len_mm=D["gnd_len_mm"],
                       gnd_width_mm=D["gnd_width_mm"], feed_width_mm=1.5,
                       edge_gap_mm=1.0, meander=fold, **kw)


def test_round_5_d_geometry_is_20_5_mm_deep():
    assert antenna_depth_mm(height_mm=10.0, trace_width_mm=1.0,
                            amplitude_mm=9.0, edge_gap_mm=1.0) == 20.5
    lay = _d_layout()                      # no bound declared: as before
    assert lay["board_w_mm"] == pytest.approx(100.5)
    assert lay["board_w_mm"] - lay["y_gnd_mm"] == pytest.approx(20.5)


def test_the_layout_refuses_a_region_deeper_than_declared():
    with pytest.raises(ValueError) as exc:
        _d_layout(antenna_depth_max_mm=20.0)
    msg = str(exc.value)
    assert "20.50 mm deep" in msg and "antenna_depth_max_mm=20" in msg
    assert "0.50 mm over" in msg and "SR-2626" not in msg
    # The exact allowance fits.
    assert _d_layout(antenna_depth_max_mm=20.5)["board_w_mm"] == pytest.approx(100.5)


def test_tune_ifa_refuses_before_any_solve(monkeypatch):
    def no_solve(**kw):                    # pragma: no cover - must not run
        msg = "a solve ran on a geometry the brief refuses"
        raise AssertionError(msg)

    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", no_solve)
    with pytest.raises(ValueError, match="antenna_depth_max_mm=20"):
        tune_ifa(f0_hz=7.9e8, height_mm=D["height_mm"],
                 trace_width_mm=D["trace_width_mm"],
                 meander={"n_limbs": 10, "amplitude_mm": 9.0},
                 gnd_len_mm=80.0, gnd_width_mm=50.0, antenna_depth_max_mm=20.0)


def test_the_height_ceiling_is_clamped_inside_the_depth():
    kw = {"trace_width_mm": 1.0, "meander": {"n_limbs": 10, "amplitude_mm": 9.0},
          "antenna_depth_max_mm": 20.0}
    # Default ceiling 2 × 5 = 10 mm would make a 20.5 mm region: 9.5 is the cap.
    assert depth_capped_height_max(None, 5.0, kw) == pytest.approx(9.5)
    assert depth_capped_height_max(12.0, 5.0, kw) == pytest.approx(9.5)
    assert depth_capped_height_max(7.0, 5.0, kw) == 7.0
    # No bound declared: unchanged, None stays None (the SR-2272 default).
    assert depth_capped_height_max(None, 5.0, {"trace_width_mm": 1.0}) is None


def test_the_record_reports_depth_and_board_length():
    t = {"best": {"dims": {"height_mm": 10.0}}}
    rec = antenna_depth_record(t, trace_width_mm=1.0,
                               meander={"n_limbs": 10, "amplitude_mm": 9.0},
                               gnd_len_mm=80.0, antenna_depth_max_mm=20.0)
    assert rec == {"depth_mm": 20.5, "board_len_mm": 100.5, "max_mm": 20.0,
                   "fits": False}
    rec = antenna_depth_record(t, trace_width_mm=1.0, meander=None,
                               gnd_len_mm=80.0, antenna_depth_max_mm=None)
    assert rec["depth_mm"] == 11.5 and rec["fits"] is None
    assert antenna_depth_record({"best": None}, trace_width_mm=1.0, meander=None,
                                gnd_len_mm=80.0, antenna_depth_max_mm=None) is None


def test_the_mcp_tool_forwards_the_bound_and_reports_the_depth(monkeypatch):
    calls: list[dict] = []

    def fake_tune(**kw):
        calls.append(kw)
        return {"ok": True, "converged": True, "history": [],
                "best": {"dims": {"height_mm": 5.0}}}

    monkeypatch.setattr(ifa_facade, "tune_ifa", fake_tune)
    monkeypatch.setattr(srv.OpenEMSBackend, "available",
                        lambda self: {"available": True})
    r = srv.openems_synthesize_ifa(f0_hz=2.44e9, gnd_len_mm=30.0,
                                   antenna_depth_max_mm=8.0, polish=False)
    assert calls[-1]["antenna_depth_max_mm"] == 8.0
    assert r["antenna_depth"] == {"depth_mm": 6.3, "board_len_mm": 36.3,
                                  "max_mm": 8.0, "fits": True}
    srv.openems_synthesize_ifa(f0_hz=2.44e9, polish=False)
    assert "antenna_depth_max_mm" not in calls[-1]   # unset knob is absent


def test_the_library_seams_take_the_bound():
    assert "antenna_depth_max_mm" in inspect.signature(simulate_ifa).parameters
    assert "antenna_depth_max_mm" in inspect.signature(_ifa_layout).parameters
    doc = srv.openems_synthesize_ifa.__doc__
    assert "antenna_depth_max_mm" in doc and "SR-2626" in doc
