"""SR-1223 — every two-pad chip passive the recipe cascade places sits at 0/90/180/270.

The auto GND-bridge (``_maybe_bridge_to_gnd``) used to pair a tight decap with a GND
pin on ANOTHER package edge and lay the cap along that diagonal pin axis (TPS62130
C1/C7 at −120.44°, C5 at −135°; toy T10 had nine such parts on main@cf2f0e33). A
bridge now needs an axis-aligned pin pair; otherwise the cap takes the single-pin
tuck, which is orthogonal like every hand gold and datasheet figure."""
from __future__ import annotations

import warnings
from pathlib import Path

from kicad_mcp.authoring.pcb import toys
from kicad_mcp.authoring.pcb.board_placer import _BRIDGE_AXIS_TOL_DEG


def _rotations(pcb: Path) -> dict[str, float]:
    return {ref: rot for ref, (_x, _y, rot) in toys.read_poses(pcb).items()}


def test_t10_passives_are_orthogonal(tmp_path):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        b = toys.build_toy("adjacent_pin_companions", tmp_path)
    off = {ref: rot for ref, rot in _rotations(b.pcb).items()
           if ref[0] in "RCL" and abs(rot % 90.0) > 1e-6 and abs(rot % 90.0 - 90.0) > 1e-6}
    assert not off, f"non-orthogonal passives: {off}"


def test_bridge_axis_tolerance_is_tight():
    # 0.5 mm-pitch pads on one edge are collinear (0°); a corner pair is ~45°+.
    assert 0.0 < _BRIDGE_AXIS_TOL_DEG <= 10.0
