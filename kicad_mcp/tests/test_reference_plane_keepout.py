"""Issue SR-664 — a copper keepout must break reference-plane continuity.

`analyze_reference_plane_continuity` tested each sample point against the
reference pour's **outline**. A rule area barring `copperpour` does not change
that outline, so the rule reported a continuous return path over a region where
the board explicitly bars copper — the most deliberate way there is to make a
return path absent, and exactly what the rule exists to detect.

Measured on `experiments/asset_tag_ble_2026-07-25/boards/tag_pcb_antenna`, where
ANTENNA_KEEPOUT bars copper on every layer over (0,0)-(18.6,13) and RF_ANT is
routed through it to reach the antenna feed:

    before   coverage 1.000  status=pass  gaps=0
    after    coverage 0.720  status=fail  gaps=1

against an independent 0.05 mm-step measurement of 3.30 mm bare out of 11.17 mm
routed (29.5 %).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.analysis.pdn import analyze_reference_plane_continuity

# A 20 mm trace on F.Cu over a whole-board B.Cu GND pour, with a rule area
# barring copper from x < 8 — so the first 8 mm of the trace has no return.
_BOARD = """(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))
\t(paper "A4")
\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
\t(net 0 "") (net 1 "SIG") (net 2 "GND")
\t(segment (start 2 10) (end 22 10) (width 0.3) (layer "F.Cu") (net 1)
\t\t(uuid "00000000-0000-0000-0000-000000000001"))
\t(zone (net 2) (net_name "GND") (layer "B.Cu")
\t\t(uuid "00000000-0000-0000-0000-000000000002")
\t\t(polygon (pts (xy 0 0) (xy 30 0) (xy 30 20) (xy 0 20))))
%s
)
"""
_KEEPOUT = """\t(zone (net 0) (net_name "") (layers "F.Cu" "B.Cu")
\t\t(uuid "00000000-0000-0000-0000-000000000003")
\t\t(name "NO_COPPER")
\t\t(keepout (tracks allowed) (vias allowed) (pads allowed)
\t\t\t(copperpour not_allowed) (footprints allowed))
\t\t(polygon (pts (xy 0 0) (xy 8 0) (xy 8 20) (xy 0 20))))"""


def _board(tmp_path: Path, keepout: bool) -> Path:
    pcb = tmp_path / f"ref_{keepout}.kicad_pcb"
    pcb.write_text(_BOARD % (_KEEPOUT if keepout else ""))
    return pcb


def test_pour_alone_is_full_coverage(tmp_path):
    r = analyze_reference_plane_continuity(_board(tmp_path, False), ["SIG"])
    assert r["nets"][0]["coverage"] == pytest.approx(1.0)
    assert r["nets"][0]["continuous"] is True


def test_keepout_removes_the_return_path(tmp_path):
    """The trace runs x = 2..22; copper is barred below x = 8, so 6 of its
    20 mm have no reference — 70 % coverage, and it is not continuous."""
    r = analyze_reference_plane_continuity(_board(tmp_path, True), ["SIG"])
    net = r["nets"][0]
    assert net["coverage"] == pytest.approx(0.70, abs=0.03)
    assert net["continuous"] is False
    assert len(net["gap_runs"]) == 1
    gap = net["gap_runs"][0]
    assert gap["layer"] == "F.Cu"
    assert gap["start"][0] == pytest.approx(2.0, abs=0.6)
    assert gap["end"][0] == pytest.approx(8.0, abs=0.6)


def test_keepout_that_allows_pour_is_not_a_gap(tmp_path):
    """Only `copperpour not_allowed` removes plane. A routing-only keepout —
    the flavour the emitter writes for switcher victim-routing — leaves the
    return plane intact and must not be read as a break."""
    pcb = tmp_path / "routing_only.kicad_pcb"
    pcb.write_text(_BOARD % _KEEPOUT.replace("(copperpour not_allowed)",
                                             "(copperpour allowed)"))
    r = analyze_reference_plane_continuity(pcb, ["SIG"])
    assert r["nets"][0]["coverage"] == pytest.approx(1.0)
