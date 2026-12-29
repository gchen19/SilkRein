"""#849 — the fab package's DRC grades the copper that is plotted.

With ``refill_zones=False`` the gerbers carry the stored fill; DRC refilled in memory all
the same, so a board with an unfilled ground pour shipped as ``pass``, 0 unconnected.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp.manufacturing import export_fab_package

FIXTURE = (Path(__file__).resolve().parents[2]
           / "evals/fixtures/planted_defects/mcu_blink_swd/project")
_FILL = re.compile(r"(?ms)^\t\t\(filled_polygon.*?^\t\t\)\n")


def _export(tmp_path: Path, *, filled: bool, refill: bool):
    src = tmp_path / "p"
    shutil.copytree(FIXTURE, src)
    pcb = src / "mcu_blink.kicad_pcb"
    if not filled:
        pcb.write_text(_FILL.sub("", pcb.read_text()))
    return export_fab_package(src, tmp_path / "out", refill_zones=refill, strict_drc=True,
                              include_3d=False)


def test_an_unfilled_pour_plotted_as_stored_fails(tmp_path):
    pkg = _export(tmp_path, filled=False, refill=False)
    assert pkg.drc["verdict"] == "fail"
    assert pkg.drc["unconnected_count"] == 6 and pkg.drc["unconnected_nets"] == ["GND"]
    assert "--refill-zones" not in pkg.drc["command"]
    assert "--schematic-parity" in pkg.drc["command"]
    assert pkg.ok is False
    assert pkg.zone_refill["unfilled_zones"] == [{"net": "GND", "layers": ["B.Cu"]}]
    assert any("no stored fill: GND on B.Cu" in w for w in pkg.warnings)


@pytest.mark.parametrize(("filled", "refill"), [(True, False), (False, True)])
def test_copper_that_is_there_when_plotted_passes(tmp_path, filled, refill):
    pkg = _export(tmp_path, filled=filled, refill=refill)
    assert pkg.ok is True and pkg.drc["verdict"] == "pass"
    assert ("--refill-zones" in pkg.drc["command"]) is refill
    assert not any("stored fill:" in w for w in pkg.warnings)
