"""#507 — a fixed three-terminal LDO is a regulator to the bring-up checks, and a
``design_review`` row whose sub-checks did not all run is never ``pass``.

The board is the one an end-to-end run built: an STM32G030 on +3V3 from an
``AMS1117-3.3`` (``Regulator_Linear``) fed by +5V. Before, no value pattern named
AMS, so the power tree had no regulator, ``verify`` called boot sequence and power
cycles not assessed, and ``design_review`` showed the bring-up row as ``pass``.
Hand-written netlists, no KiCad.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from silkrein.analysis.analysis import (
    NetGraph,
    annotate,
    build_power_tree,
    derive_boot_sequence,
)
from silkrein.server import design_review as dr
from silkrein.server import verify_summary as vs

from tests.test_verify_bring_up_402 import _described

ROOT = Path("board.kicad_sch")          # never opened: ``describe`` is injected

PARTS = {"U1": ("STM32G030F6Px", "MCU_ST_STM32G0:STM32G030F6Px"),
         "U2": ("AMS1117-3.3", "Regulator_Linear:AMS1117-3.3"),
         "C1": ("10u", "Device:C"), "C2": ("10u", "Device:C")}


def _nets(vo_type: str = "power_out") -> dict:
    return {"+5V": ["U2.3 VI power_in", "C1.1 ~ passive"],
            "+3V3": [f"U2.2 VO {vo_type}", "C2.1 ~ passive", "U1.4 VDD power_in"],
            "GND": ["U2.1 GND power_in", "C1.2 ~ passive", "C2.2 ~ passive",
                    "U1.5 VSS power_in"],
            "NRST": ["U1.6 PF2-NRST bidirectional"]}


def _rail_steps(parts: dict, nets: dict) -> list[list[str]]:
    graph = NetGraph.from_describe(_described(parts, nets))
    annotate(graph)
    tree = build_power_tree(graph)
    seq = derive_boot_sequence(graph, tree["causality"])
    assert seq["ok"] and not seq["cycles"]
    rails = {r["name"] for r in tree["rails"]}
    return [[n for n in s["nodes"] if n in rails] for s in seq["steps"]
            if any(n in rails for n in s["nodes"])]


@pytest.mark.parametrize("vo_type", ["power_out", "power_in"])
def test_a_three_terminal_ldo_gives_a_two_step_boot_sequence(vo_type):
    """+5V, then +3V3 — whether the symbol types VO as an output or (a common
    library quirk) as one more power input."""
    assert _rail_steps(PARTS, _nets(vo_type)) == [["+5V"], ["+3V3"]]
    graph = NetGraph.from_describe(_described(PARTS, _nets(vo_type)))
    annotate(graph)
    (reg,) = build_power_tree(graph)["regulators"]
    assert (reg["ref"], reg["input_rails"], reg["output_rails"]) == ("U2", ["+5V"], ["+3V3"])


def test_verify_assesses_boot_sequence_and_power_cycles_on_it():
    got = vs.bring_up(ROOT, lambda _p: _described(PARTS, _nets()))
    boot, cycles = got["checks"]["boot_sequence"], got["checks"]["power_cycles"]
    assert boot["status"] == cycles["status"] == "no_findings"
    assert boot["derivable"] is True
    assert cycles["regulators"] == 1
    assert {"boot_sequence", "power_cycles"} <= set(got["assessed"])


def test_a_part_outside_the_regulator_libraries_is_not_made_one():
    parts = {**PARTS, "U2": ("AMS1117-3.3", "MyLib:AMS1117-3.3")}
    graph = NetGraph.from_describe(_described(parts, _nets()))
    annotate(graph)
    assert build_power_tree(graph)["regulators"] == []


# --- design_review's bring_up row -----------------------------------------------------

def _review() -> dr.Review:
    return dr.Review(sch=ROOT, pcb=None, describe=lambda _p: _described(PARTS, _nets()))


def test_a_row_with_unassessed_sub_checks_is_not_pass(monkeypatch):
    row = dr._bring_up(_review())
    assert row["status"] == "partly_assessed"
    assert row["findings"] == 0
    assert (row["fully_assessed"], row["of"]) == (5, 14)
    assert row["not_assessed"] == ["strap_conflicts", "floating_control_pins", "support_pins",
                                   "usb_c_cc", "crystal_load", "i2c_addresses", "bus_lines",
                                   "part_wiring", "opamp_inputs"]
    assert "9 of 14" in row["reason"]
    monkeypatch.setattr(dr, "CHECKS", {"bring_up": ("verify", dr._bring_up)})
    got = dr.run(_review())
    assert got["verdict"] == "incomplete"
    assert got["passed"] == []
    assert got["partly_assessed"] == {"bring_up": row["reason"]}


def _block(**statuses) -> dict:
    checks = {k: {"status": s, **({"findings": 0} if s != "not_assessed" else {})}
              for k, s in statuses.items()}
    assessed = [k for k, s in statuses.items() if s != "not_assessed"]
    return {"status": "no_findings", "with_findings": [], "assessed": assessed,
            "not_assessed": [k for k in statuses if k not in assessed], "checks": checks}


def test_a_sub_check_that_ran_only_in_part_is_not_pass(monkeypatch):
    clean = dict.fromkeys(vs.CHECKS, "no_findings")
    monkeypatch.setattr(vs, "bring_up", lambda *_a, **_k: _block(
        **{**clean, "voltage_mismatches": "partly_assessed"}))
    row = dr._bring_up(_review())
    assert row["status"] == "partly_assessed"
    assert "voltage_mismatches" in row["reason"]


def test_a_clean_fully_assessed_row_is_still_pass(monkeypatch):
    monkeypatch.setattr(vs, "bring_up", lambda *_a, **_k: _block(
        **dict.fromkeys(vs.CHECKS, "no_findings")))
    row = dr._bring_up(_review())
    assert row == {"status": "pass", "findings": 0, "assessed": list(vs.CHECKS)}
