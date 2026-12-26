"""SR-2641 — a differential net class records its target impedance, and on a
controlled-impedance board its width is solved from the stackup.

Before: ``DiffPair_USB`` was the constant 0.20 mm / 0.15 mm on every board —
103.5 Ω on a ``jlcpcb_4layer`` board (USB 2.0 wants 90 Ω) — and nothing in the project said 90 Ω was
meant, so the coupon tool reported ``target_declared: false``.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.diff_pair_impedance import (
    diff_targets_from_dru,
    is_differential_target,
)
from kicad_mcp.authoring.impedance_coupon import (
    declared_impedance_classes,
    emit_impedance_coupons,
)

#: The 90 Ω width on ``jlcpcb_4layer``. It follows the profile's stackup, so it
#: moved 0.258 -> 0.266 mm when SR-2553 (PR SR-2557) put the profile on JLC's
#: published JLC04161H-7628 stackup; the solve still lands on 90 Ω, which is
#: what the tests below hold it to. 0.266 -> 0.279 mm with SR-3037: the pair is
#: read by the 2-D pair model instead of IPC-2141A's 2·Z0·(1 − 0.48·e^(−0.96·s/h))
#: (a 2-D finite-difference solve reads the old 0.266 mm pair 92.5 Ω).
#: 0.279 -> 0.244 mm with SR-3120: the catalog now declares JLCPCB's solder mask
#: (0.6 mil on the copper, 1.2 mil between the traces, dk 3.8), and the pair is
#: solved for the impedance under it. The 0.279 mm pair is bare-copper 90 Ω.
USB_90_OHM_WIDTH_MM = 0.244


def _spec(*extra_targets, ci: bool = True) -> dict:
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "at_mm": [100, 50]},
            {"ref": "J1", "value": "USB", "footprint": "SOIC-8", "at_mm": [120, 50]},
            {"ref": "J2", "value": "ANT", "footprint": "SOIC-8", "at_mm": [110, 65]}],
        "nets": [
            {"name": "RF_FEED", "nodes": [["U1", "1"], ["J2", "1"]]},
            {"name": "GND", "nodes": [["U1", "2"], ["J1", "2"], ["J2", "2"]]},
            {"name": "USB_D+", "nodes": [["U1", "3"], ["J1", "3"]]},
            {"name": "USB_D-", "nodes": [["U1", "4"], ["J1", "4"]]}],
        "board": {"layers": 4, "fab_profile": "jlcpcb_4layer", "controlled_impedance": ci,
                  "impedance_solve": "height",      # the default before #831: 0.35 mm is kept
                  "impedance_targets": [
                      {"net": "RF_FEED", "z0": 50, "width_mm": 0.35, "layer": "F.Cu"},
                      *extra_targets]}}


def _build(tmp_path: Path, spec: dict) -> tuple[dict, dict]:
    res = build_project(spec, str(tmp_path), project_name="b", schematic=False)
    assert res["ok"], res.get("reason")
    pro = json.loads((tmp_path / "b.kicad_pro").read_text())
    return res, {c["name"]: c for c in pro["net_settings"]["classes"]}


def test_usb_pair_is_solved_to_90_ohm_and_the_target_is_recorded(tmp_path):
    res, cls = _build(tmp_path, _spec())
    usb = cls["DiffPair_USB"]
    assert usb["diff_pair_gap"] == 0.15
    assert usb["diff_pair_width"] == usb["track_width"] == pytest.approx(
        USB_90_OHM_WIDTH_MM, abs=0.001)
    (rec,) = res["diff_pair_impedance"]
    assert (rec["netclass"], rec["zdiff_ohm"], rec["source"]) == ("DiffPair_USB", 90.0, "default")
    assert rec["achieved_zdiff_ohm"] == pytest.approx(90.0, abs=0.1)
    # SR-3120: jlcpcb_4layer declares JLCPCB's mask, so the pair is solved, and the
    # template read, under it. The template 0.2 / 0.15 mm pair was 103.47 ohm as
    # bare copper; masked it is 96.9 — inside 10 % of the target, so the
    # "template missed" warning no longer fires for it.
    assert rec["solved_for"] == "masked" and rec["achieved_masked_ohm"] == rec[
        "achieved_zdiff_ohm"]
    assert rec["achieved_bare_ohm"] == pytest.approx(97.2, abs=0.3)
    assert rec["template_zdiff_ohm"] == pytest.approx(96.89, abs=0.1)
    assert not any("90 ohm target" in w for w in res["warnings"])
    assert diff_targets_from_dru(tmp_path / "b.kicad_dru") == {"DiffPair_USB": 90.0}


def test_the_coupon_reads_the_recorded_target(tmp_path):
    _build(tmp_path, _spec())
    got = {c.name: c for c in declared_impedance_classes(tmp_path / "b.kicad_pcb")["classes"]}
    usb = got["DiffPair_USB"]
    assert usb.target_declared and usb.target_ohm == 90.0
    if shutil.which("kicad-cli") is None:
        return
    r = emit_impedance_coupons(tmp_path / "b.kicad_pcb", tmp_path / "coupon.kicad_pcb")
    row = {c["name"]: c for c in r["classes"]}["DiffPair_USB"]
    assert row["target_declared"] is True and row["within_tolerance"] is True
    assert row["analyzed_ohm"] == pytest.approx(90.0, abs=0.5)


def test_a_declared_differential_target_replaces_the_default(tmp_path):
    res, cls = _build(tmp_path, _spec(
        {"pair": ["USB_D+", "USB_D-"], "zdiff": 85, "gap_mm": 0.2}))
    usb = cls["DiffPair_USB"]
    assert usb["diff_pair_gap"] == 0.2 and usb["diff_pair_width"] > 0.3
    (rec,) = res["diff_pair_impedance"]
    assert (rec["zdiff_ohm"], rec["source"]) == (85.0, "declared")
    assert diff_targets_from_dru(tmp_path / "b.kicad_dru") == {"DiffPair_USB": 85.0}
    # the single-ended back-solve did not read the pair entry as a 50 ohm net
    ci = res["controlled_impedance"]
    assert [t["net"] for t in ci["targets"]] == ["RF_FEED"]
    assert not any("no 'z0'" in w for w in ci["warnings"])


def test_a_target_that_names_no_differential_class_is_said_not_dropped(tmp_path):
    res, cls = _build(tmp_path, _spec({"pair": ["RF_FEED", "GND"], "zdiff": 100}))
    assert any("differential impedance target" in w and "skipped" in w
               for w in res["warnings"])
    assert cls["DiffPair_USB"]["diff_pair_width"] == pytest.approx(USB_90_OHM_WIDTH_MM, abs=0.001)


def test_a_board_without_controlled_impedance_is_untouched(tmp_path):
    res, cls = _build(tmp_path, _spec(ci=False))
    usb = cls["DiffPair_USB"]
    assert (usb["diff_pair_width"], usb["diff_pair_gap"]) == (0.20, 0.15)
    assert "diff_pair_impedance" not in res
    assert diff_targets_from_dru(tmp_path / "b.kicad_dru") == {}


def test_differential_entries_are_recognised():
    assert is_differential_target({"pair": ["A", "B"], "zdiff": 90})
    assert is_differential_target({"netclass": "DiffPair_USB", "zdiff_ohm": 90})
    assert not is_differential_target({"net": "RF", "z0": 50})
