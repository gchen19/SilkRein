"""SR-3656 — a spec net split by a stage after lever selection refuses the build.

SR-3446 made lever selection veto a candidate that opens a spec net, but the lock
passes run after selection: the re-pose repair (``gd_bridge._gd_repair_reposed_wires``,
SR-1877/SR-3391), ``lock_wire_square`` and ``lock_rake_reroute`` (SR-3635/SR-3642). A split
one of them left was reported in ``netlist_partition.split`` and warned, and the
build returned ``ok``. ``strict_net_merge`` now refuses it like a merge.

The plant: on an opamp_inverter rebuild after a hand move of U1 (the lock path), the
rake reroute — the last wire pass of the re-pose — also drops every wire of a net
that touches U1. The selection never sees that frame.
"""
from __future__ import annotations

import copy
import json
import shutil

import pytest
from silkroute.authoring.authoring.emit_scans import (
    _refuse_partition_split,
    _scan_netlist_partition,
)
from silkroute.schematic.authoring.sch import gd_bridge

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from tests.test_rebuild_spec_pose_3278 import _move_in_file

needs_kicad = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

_SPLIT = {"checked": True, "ok": False, "spec_nets": 2, "merged": [],
          "split": [{"spec_net": "NINV", "groups": [["Rf.1", "Rin.2"], ["U1.2"]]}],
          "unverified_pins": 0}
_CLEAN = {**_SPLIT, "ok": True, "split": []}


# ── the gate itself ─────────────────────────────────────────────────────────────

def test_a_split_refuses_under_strict_net_merge():
    want = r"splits 1 spec net.*NINV is 2 nets \[Rf\.1, Rin\.2 \| U1\.2\]"
    with pytest.raises(ValueError, match=want):
        _scan_netlist_partition("unused.kicad_sch", None, True, precomputed=_SPLIT)


def test_a_split_is_reported_when_the_gate_is_off():
    assert _scan_netlist_partition("unused.kicad_sch", None, False, precomputed=_SPLIT) is _SPLIT


@pytest.mark.parametrize("report", [
    _CLEAN,
    {"checked": False, "reason": "kicad-cli not found"},   # unmeasured: never a refusal
    {**_SPLIT, "checked": False},
], ids=["clean", "unchecked", "unchecked_with_split"])
def test_no_refusal_without_a_checked_split(report):
    _refuse_partition_split(report)
    assert _scan_netlist_partition("unused.kicad_sch", None, True, precomputed=report) is report


def test_a_merge_still_refuses_first():
    merged = {**_SPLIT, "merged": [{"emitted_net": "X", "spec_nets": ["A", "B"],
                                    "pins": {"A": ["R1.1"], "B": ["R2.1"]}}]}
    with pytest.raises(ValueError, match="merges 1 group"):
        _scan_netlist_partition("unused.kicad_sch", None, True, precomputed=merged)


# ── end to end: a split planted after selection, on the lock path ───────────────

def _first_build(tmp_path):
    spec = gh.load_spec("opamp_inverter")
    combo = json.loads((gh.GOLDEN_DIR / "opamp_inverter.combo.json").read_text())["combo"]
    build_project(spec, tmp_path, project_name="p", sch_gd_levers=combo)
    _move_in_file(tmp_path / "p.kicad_sch", "U1", 2.54, 0.0)
    return spec, combo


def _plant_open(monkeypatch, net: str) -> list:
    """After the rake reroute (the last wire pass of a lock re-pose), drop every wire
    of ``net``. Returns a list that records how many wires were dropped."""
    real = gd_bridge.reroute_stub_rakes
    dropped: list = []

    def reroute_then_cut(res, moved, net_pins):
        out = real(res, moved, net_pins)
        keep = [w for w in res.geometry.wires if w.net != net]
        dropped.append(len(res.geometry.wires) - len(keep))
        res.geometry.wires[:] = keep
        return out

    monkeypatch.setattr(gd_bridge, "reroute_stub_rakes", reroute_then_cut)
    return dropped


@needs_kicad
def test_a_split_made_by_a_lock_pass_refuses_the_build(tmp_path, monkeypatch):
    spec, combo = _first_build(tmp_path)
    dropped = _plant_open(monkeypatch, "NINV")
    with pytest.raises(ValueError, match=r"splits \d+ spec net.*NINV"):
        build_project(copy.deepcopy(spec), tmp_path, project_name="p", sch_gd_levers=combo)
    assert dropped and dropped[0] > 0, "the plant never ran: the lock path was not taken"


@needs_kicad
def test_the_same_split_ships_as_a_report_with_the_gate_off(tmp_path, monkeypatch):
    spec, combo = _first_build(tmp_path)
    _plant_open(monkeypatch, "NINV")
    res = build_project(copy.deepcopy(spec), tmp_path, project_name="p",
                        sch_gd_levers=combo, strict_net_merge=False)
    assert res["preserved_refs"] == ["U1"]
    part = res["netlist_partition"]
    assert part["checked"] is True and part["ok"] is False and part["merged"] == []
    assert [s["spec_net"] for s in part["split"]] == ["NINV"]
    assert any("spec net NINV" in w and "an open" in w for w in res["warnings"])


@needs_kicad
def test_a_clean_lock_rebuild_still_ships(tmp_path):
    """The control: the same hand move with no plant rebuilds under the default gate."""
    spec, combo = _first_build(tmp_path)
    res = build_project(copy.deepcopy(spec), tmp_path, project_name="p", sch_gd_levers=combo)
    assert res["preserved_refs"] == ["U1"]                    # the lock path really ran
    assert res["strict_defaults"]["strict_net_merge"] is True
    part = res["netlist_partition"]
    assert part["checked"] is True and part["split"] == [] and part["merged"] == []
