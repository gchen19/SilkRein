"""Issue SR-2325 — a second chip-antenna surrogate topology as two recorded
knobs: ``layers`` (one thick single-layer conductor instead of the stacked
pair) and ``top_plate_mm`` (a top-loading plate on the block's top face,
joined to the first layer's last limb). Pure geometry and plumbing; no
solver.
"""
from __future__ import annotations

import pytest

from kicad_mcp.openems.chip_antenna import (
    SURROGATE_KNOBS,
    calibrate_chip_surrogate,
    evb_geometry,
    resolve_entry,
    surrogate_layout,
)
from kicad_mcp.openems.chip_surrogate_topology import (
    TOPOLOGY_KNOBS,
    layer_limbs,
    topology_knobs,
    topology_record,
)

MPN = "2450AT18A0100001E"
BASE = {"stub_len_mm": 3.2, "limb_mm": 1.6}


def _inside(r, b):
    return (b[0] - 1e-9 <= r[0] and r[2] <= b[2] + 1e-9
            and b[1] - 1e-9 <= r[1] and r[3] <= b[3] + 1e-9)


def test_the_knobs_are_registered_and_validated():
    assert set(TOPOLOGY_KNOBS) <= set(SURROGATE_KNOBS)
    assert topology_knobs({}) == (None, 0.0)
    assert topology_knobs({"layers": 1, "top_plate_mm": 1.5}) == (1, 1.5)
    assert topology_knobs({"layers": 2.0}) == (2, 0.0)
    for bad in ({"layers": 0}, {"layers": 4}, {"layers": 1.5}, {"top_plate_mm": -1}):
        with pytest.raises(ValueError):
            topology_knobs(bad)


def test_layers_decide_the_calibration_limbs():
    assert layer_limbs(None, 1.6) == {"limb_mm": 1.6, "limb2_mm": 1.6, "limb3_mm": 0.0}
    assert layer_limbs(1, 1.6) == {"limb_mm": 1.6, "limb2_mm": 0.0, "limb3_mm": 0.0}
    assert layer_limbs(3, 1.6) == {"limb_mm": 1.6, "limb2_mm": 1.6, "limb3_mm": 1.6}


def test_a_single_wide_layer_is_one_conductor_with_no_via():
    g = evb_geometry(MPN)
    lay = surrogate_layout(MPN, g, {**BASE, "limb2_mm": 0.0, "strip_width_mm": 0.6})
    assert lay["meander2"] == [] and lay["via2"] is None
    assert lay["n_limbs"] == 3 and lay["conductor_len_mm"] == pytest.approx(6.6)
    assert lay["top_plate"] is None and lay["via_top"] is None
    assert topology_record(lay) == {"layers": 1, "top_plate_mm": 0.0}


def test_the_top_plate_sits_on_the_block_over_the_last_limb():
    g = evb_geometry(MPN)
    e = resolve_entry(MPN)
    lay = surrogate_layout(MPN, g, {**BASE, "limb2_mm": 0.0, "strip_width_mm": 0.6,
                                    "top_plate_mm": 1.5})
    b, plate, via = lay["block"], lay["top_plate"], lay["via_top"]
    assert _inside(plate, b) and _inside(via, plate)
    # The package width across, 1.5 mm along the axis (y on the EVB), ending
    # one strip width inside the far face.
    assert plate[2] - plate[0] == pytest.approx(e.package_mm.width)
    assert plate[3] - plate[1] == pytest.approx(1.5)
    assert plate[1] == pytest.approx(b[1] + 0.6)
    # The connector is the first layer's last limb's free-side square.
    last = lay["meander"][2 * (lay["n_limbs"] - 1)]
    assert via[1] == pytest.approx(last[1]) and via[3] == pytest.approx(last[3])
    assert via[2] - via[0] == pytest.approx(0.6)
    assert lay["top_plate_mm"] == 1.5 and topology_record(lay)["top_plate_mm"] == 1.5
    # The stacked rig is byte-for-byte what it was: no plate, no new keys set.
    two = surrogate_layout(MPN, g, {**BASE, "limb2_mm": 1.6})
    assert two["top_plate"] is None and topology_record(two)["layers"] == 2


def test_a_plate_too_short_to_reach_the_last_limb_is_refused_with_the_span():
    g = evb_geometry(MPN)
    with pytest.raises(ValueError, match="does not reach the first layer's last limb"):
        surrogate_layout(MPN, g, {**BASE, "limb2_mm": 0.0, "strip_width_mm": 0.6,
                                  "top_plate_mm": 0.5})
    with pytest.raises(ValueError, match="package length less two strip widths"):
        surrogate_layout(MPN, g, {**BASE, "limb2_mm": 0.0, "top_plate_mm": 3.0})


def test_the_calibration_lays_down_the_layers_the_knob_asks_for():
    seen = []

    def fake(entry, geo, params, **kw):
        seen.append(dict(params))
        return {"ok": False, "error": "no solver in this test"}

    r = calibrate_chip_surrogate(MPN, simulate=fake, max_solves=1, eps_r_start=60.0,
                                 knobs={"layers": 1, "strip_width_mm": 0.6,
                                        "top_plate_mm": 1.5})
    assert r["ok"] is False
    (p,) = seen
    assert p["limb_mm"] == 1.6 and p["limb2_mm"] == 0.0 and p["limb3_mm"] == 0.0
    assert p["layers"] == 1 and p["top_plate_mm"] == 1.5 and p["strip_width_mm"] == 0.6
    # And the default is the SR-2223 rig's two layers.
    seen.clear()
    calibrate_chip_surrogate(MPN, simulate=fake, max_solves=1, eps_r_start=60.0)
    assert seen[0]["limb2_mm"] == 1.6 and "layers" not in seen[0]


def test_the_cache_key_tells_the_topologies_apart():
    import importlib.util
    from pathlib import Path
    script = (Path(__file__).resolve().parents[1] / "scripts"
              / "chip_antenna_2251_match_calibrate.py")
    spec = importlib.util.spec_from_file_location("cal", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    base = {"eps_r_block": 60.0, "stub_len_mm": 3.2}
    k0 = mod.solve_key(base)
    k1 = mod.solve_key({**base, "layers": 1, "strip_width_mm": 0.6})
    k2 = mod.solve_key({**base, "layers": 1, "strip_width_mm": 0.6, "top_plate_mm": 1.5})
    assert len({k0, k1, k2}) == 3 and k0 == "eps60.000_stub3.200"
    assert k2.endswith("_layers1_top_plate_mm1.5")
