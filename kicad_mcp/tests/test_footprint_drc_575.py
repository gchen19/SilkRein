"""KiCad's DRC on a lone footprint grades the pads the file draws, against declared
fab limits, and says when it did not run (#575)."""
from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from silkroute.core import sexpr
from silkroute.parts.extraction.generate_part_checks import build_footprint_compliance
from silkroute.parts.footprints.drc_runner import (
    DrcResult,
    _build_synthetic_pcb,
    run_drc,
)
from silkroute.parts.footprints.package_reference import footprint_roots

from tests._footprint_text import box, footprint, pad

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
COURTYARD = box("F.CrtYd", 8, 8)


def _mod(tmp_path: Path, *pads: str) -> Path:
    path = tmp_path / "x.kicad_mod"
    path.write_text(footprint("x", list(pads), COURTYARD))
    return path


def _board_pads(mod: Path) -> list[list]:
    board = sexpr.loads(_build_synthetic_pcb(mod)[0])
    fp = sexpr.first(board, "footprint")
    return [n for n in fp if isinstance(n, list) and sexpr.tag_of(n) == "pad"]


def test_the_board_carries_angle_shape_slot_and_layers(tmp_path):
    mod = _mod(tmp_path,
               pad("1", -2, 0, 0.9, 0.3, angle=90, kind="smd roundrect",
                   extra="(roundrect_rratio 0.25)"),
               pad("2", 2, 0, 1.2, 2, kind="thru_hole oval", layers='"*.Cu" "*.Mask"',
                   extra="(drill oval 0.6 1.4 (offset 0.1 0))"),
               pad("3", 0, 0, 0.2, 0.2, kind="smd custom", layers='"B.Cu" "B.Mask"',
                   extra="(options (clearance outline) (anchor rect)) (primitives (gr_poly "
                         "(pts (xy 0 0) (xy 1 0) (xy 0 1)) (width 0) (fill yes)))"))
    turned, slot, custom = _board_pads(mod)
    assert sexpr.first(turned, "at")[1:] == [-2, 0, 90]
    assert sexpr.first(turned, "roundrect_rratio")[1] == 0.25
    drill = sexpr.first(slot, "drill")
    assert [str(x) for x in drill[1:4]] == ["oval", "0.6", "1.4"]
    assert sexpr.first(drill, "offset")[1:] == [0.1, 0]
    assert sexpr.first(custom, "layers")[1:] == ["B.Cu", "B.Mask"]
    assert sexpr.first(sexpr.first(custom, "primitives"), "gr_poly")


@needs_cli
def test_turned_fine_pitch_pads_are_clean_and_unturned_ones_short(tmp_path):
    row = [pad(str(i), i * 0.4, 0, 0.9, 0.22, angle=90) for i in range(1, 5)]
    res = run_drc(_mod(tmp_path, *row))
    assert (res.ok, res.checked, res.hard_violations()) == (True, True, [])
    flat = [pad(str(i), i * 0.4, 0, 0.9, 0.22) for i in range(1, 5)]
    res = run_drc(_mod(tmp_path, *flat))
    assert res.checked and not res.ok


@needs_cli
def test_lands_too_close_for_any_fab_are_reported(tmp_path):
    res = run_drc(_mod(tmp_path, pad("1", 0, 0, 0.5, 0.5), pad("2", 0.55, 0, 0.5, 0.5)))
    assert res.checked and not res.ok
    assert {v.kind for v in res.hard_violations()} == {"clearance"}


@needs_cli
@pytest.mark.skipif(not footprint_roots(), reason="KiCad footprint libraries not installed")
@pytest.mark.parametrize("name", [
    "Package_DFN_QFN.pretty/QFN-40-1EP_5x5mm_P0.4mm_EP3.6x3.6mm",
    "Package_QFP.pretty/LQFP-128_14x14mm_P0.4mm",
    "Connector_USB.pretty/USB_C_Receptacle_GCT_USB4085"])
def test_kicads_fine_pitch_footprints_pass(name):
    """All three failed under KiCad's built-in 0.2 mm."""
    path = footprint_roots()[0] / f"{name}.kicad_mod"
    if not path.is_file():
        pytest.skip(f"this KiCad has no {name}")
    block = build_footprint_compliance(path)
    assert block["ok"], block["checks"]
    assert block["drc"] == {"checked": True}


# --- "did not run" is not "clean" --------------------------------------------------

def _compliance(tmp_path: Path, **run: object) -> dict:
    with patch("silkroute.parts.footprints.run_drc", **run):
        return build_footprint_compliance(_mod(tmp_path, pad("1", 0, 0, 1, 1)))


def test_a_failed_drc_run_is_not_checked(tmp_path):
    failed = SimpleNamespace(ok=False, returncode=3, report=None, stdout="",
                             stderr="could not load board")
    with patch("silkroute.core.cli.KiCadCli") as cli:
        cli.return_value.drc.return_value = failed
        res = run_drc(_mod(tmp_path, pad("1", 0, 0, 1, 1)))
    assert (res.ok, res.checked) == (False, False)
    assert "could not load board" in res.error


def test_compliance_fails_when_kicad_could_not_grade_it(tmp_path):
    block = _compliance(tmp_path, return_value=DrcResult(
        ok=False, pcb_path=None, report=None, checked=False, error="could not load board"))
    assert not block["ok"]
    assert block["drc"] == {"checked": False, "reason": "could not load board"}
    assert [c["check"] for c in block["checks"]] == ["drc_error"]


def test_compliance_without_kicad_cli_says_so_and_keeps_the_validators_verdict(tmp_path):
    block = _compliance(tmp_path, side_effect=FileNotFoundError("no kicad-cli"))
    assert block["ok"]
    assert block["drc"]["checked"] is False
    assert "no kicad-cli" in block["drc"]["reason"]


def test_a_bug_in_the_check_is_marked_as_one(tmp_path):
    block = _compliance(tmp_path, side_effect=TypeError("boom"))
    assert not block["ok"]
    assert "TypeError" in str(block["drc"]["check_error"])
