"""Real-board KRT time matching with ``pin_delay_ps`` staged as pad ``die_delay``."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from silkrein.route.autorouter import length_match as lm
from silkrein.route.autorouter.pin_delay import stage_pin_delay
from silkrein.server.tools.routing import strip_tracks_and_vias

from tests.conftest import requires_krt

BOARD = (Path(__file__).resolve().parents[2]
         / "evals/fixtures/planted_defects/buck_5v_2a/project/buck_5v.kicad_pcb")


@requires_krt
def test_route_length_matched_splits_pin_delay_across_real_board_pads(tmp_path):
    """KiCad 10 name-only pads + KRT #1248 pad-to-die time matching.

    KRT logs ``Pad-to-die delay included (#1248): VCC +4.000ps`` on this board
    and targets 16.65 ps, but reports ``No suitable straight run found for
    meanders (need >= 2.0mm)``: the group therefore stays unmatched, honestly.
    """
    if not BOARD.is_file():
        pytest.skip("buck_5v_2a fixture not present")
    dst = tmp_path / "proj"
    shutil.copytree(BOARD.parent, dst)
    pcb = dst / "buck_5v.kicad_pcb"
    stripped = dst / "buck_5v.stripped.kicad_pcb"
    strip_tracks_and_vias(str(pcb), str(stripped))
    staged = dst / "staged.kicad_pcb"
    assert stage_pin_delay(stripped, {"VCC": 4.0}, str(staged)) == (True, [])
    # KiCad 10 uses name-only (net "VCC") on pads; VCC has two pads, half each.
    assert staged.read_text(encoding="utf-8").count("(die_delay 2)") == 2

    got = lm.route_length_matched(
        stripped, out_pcb=dst / "buck_5v.matched.kicad_pcb",
        nets=["BOOT", "VCC"], length_match_groups=[["BOOT", "VCC"]],
        time_matching=True, time_match_tolerance_ps=2.0,
        pin_delay_ps={"VCC": 4.0}, verify=False, amplitude_fallback=False,
        timeout_s=120)
    assert got["ok"] is True, got.get("reason")
    assert got["pin_delay_ps"] == {"VCC": 4.0}
    rep = got.get("match_report") or {}
    group = rep["groups"][0]
    vcc = next(leg for leg in group["legs"] if leg["net"] == "VCC")
    assert vcc["pin_delay_ps"] == 4.0
    assert group["skew_ps"] == pytest.approx(4.47, abs=1.0)
