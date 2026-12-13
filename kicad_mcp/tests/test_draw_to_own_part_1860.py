"""SR-1860 — a chain that ends ``to`` a pin of its OWN anchor part.

The feedback shape: out of one pin, through a part, back into another pin of
the same IC (an op-amp's feedback resistor, a crystal across two MCU pins).
It always declined with "posed wire … crosses foreign pin tip <anchor pin>":
``emit`` listed every pin of a ``to`` target except the target pad as foreign
geometry, and when the target is the anchor's own part that list includes the
pin the chain STARTS on — so the first segment hit it every time.
"""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.verification import netlist as N

_BASE = Path(__file__).parent / "datasets" / "draw_corpus" / "to_pin_end" / "spec.json"


def _spec(draw) -> dict:
    """U1 (TOY:CONS4: 1/2 on the left, 3/4 on the right) with R1 from pin 3
    back to pin 4."""
    spec = copy.deepcopy(json.loads(_BASE.read_text()))
    spec["board"] = {"name": "to_own_part_1860"}
    spec["parts"] = [p for p in spec["parts"] if p["ref"] in ("U1", "R1")]
    spec["nets"] = [
        {"name": "IN", "nodes": [["U1", "1"]]},
        {"name": "VDD", "nodes": [["U1", "2"]]},
        {"name": "OUT", "nodes": [["U1", "3"], ["R1", "1"]]},
        {"name": "FB", "nodes": [["R1", "2"], ["U1", "4"]]},
    ]
    spec["draw"] = draw
    return spec


def _poses(spec):
    diag = Diagnostics()
    res = _run_once(spec, diag=diag)
    return res, [r for r in diag.records if r.component == "user_pose"]


@pytest.mark.parametrize("to_step", [
    {"to": "U1.4"},
    {"to": "U1.4", "corner": "vh"},
])
def test_feedback_chain_back_into_the_anchor_part_is_posed(to_step, tmp_path):
    spec = _spec([{"anchor": "U1.3", "chain": [{"series": "R1"}, to_step]}])
    res, recs = _poses(spec)
    assert [(r.decision, r.rationale) for r in recs if r.decision == "declined"] == []
    posed = [r for r in recs if r.decision == "posed"]
    assert len(posed) == 1
    assert "claimed ['FB', 'OUT']" in posed[0].rationale, posed[0].rationale
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH — netlist half not checked")
    nl, meta = N.emitted_netlist_kicadcli(res, tmp_path, "to_own_part", with_pro=True)
    assert meta["raw_net_count"] > 0, meta
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, json.dumps(diff, indent=1)


def _across_spec():
    spec = _spec([{"anchor": "U1.3", "chain": [{"series": "R1"},
                                                {"to": "U1.1", "corner": "hv"}]}])
    spec["nets"][0]["nodes"] = [["U1", "1"], ["R1", "2"]]      # R1.2 now ends on U1.1
    spec["nets"][3]["nodes"] = [["U1", "4"]]
    return spec


def test_another_nets_run_back_across_the_start_pin_still_declines(monkeypatch):
    """The exemption is for the anchor's own net only. Send the feedback to
    U1.1 instead — the pin on the far side, on the SAME row as the anchor — and
    the FB run comes straight back along that row, across U1.3's tip. KiCad
    would bond FB onto OUT there, so the entry must decline and say why.

    SR-1855: the knee search now walks that run around U1 (next test), so it is
    switched off here to hold the decline rule itself."""
    from kicad_mcp.authoring.sch_gd.layer2_templates import user_pose
    monkeypatch.setattr(user_pose._knee, "choose",
                        lambda node, tip, corner, jog, *a, **k: (corner, jog, None))
    _res, recs = _poses(_across_spec())
    assert [r.decision for r in recs] == ["declined"], recs
    assert "crosses foreign pin tip U1.3" in recs[0].rationale, recs[0].rationale


def test_the_knee_search_takes_that_run_around_the_part(tmp_path):
    """SR-1855: the asked-for ``hv`` run is dirty (through U1, across U1.3), so
    ``_walk_to`` searches further knees and poses the first clean one — reported
    on the record — instead of drawing a run the gate must decline."""
    spec = _across_spec()
    res, recs = _poses(spec)
    assert [r.decision for r in recs] == ["posed"], recs
    knees = recs[0].features["knees"]
    assert knees[0]["from"] == {"corner": "hv", "jog_mm": 0.0} and "U1" in knees[0]["why"]
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH — netlist half not checked")
    nl, _meta = N.emitted_netlist_kicadcli(res, tmp_path, "to_own_part_across", with_pro=True)
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, json.dumps(diff, indent=1)
