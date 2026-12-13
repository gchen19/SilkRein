"""SR-1856 — two chains that each end ``to`` the same part.

The first chain's net was silently handed back to the router. ``to`` ADOPTS
its target (freezes it where it stands), and the adopted part rides in the
pose's ``placed_parts``. Whenever the second chain also overrode something —
a recognizer, or a ``place`` of one of its own parts — the SR-693 retraction ran
over EVERY earlier emission sharing a part with it, read the shared target as
"re-posed", and dropped every net through it: the first chain's run, and the
``place`` that had put the target there. An adoption moves nothing.

On the SR-1852 bench this withdrew ADC1 / AIN1_RAW and their siblings on the
afe4ch layouts (10 posed segments), and agents learned to allow "one `to` per
target part".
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
    """U1 (pins 3 / 4 on its right) drives J1.1 through R1 and J1.2 through R2."""
    spec = copy.deepcopy(json.loads(_BASE.read_text()))
    spec["board"] = {"name": "two_tos_1856"}
    r1 = next(p for p in spec["parts"] if p["ref"] == "R1")
    spec["parts"].append({**r1, "ref": "R2"})
    spec["nets"] = [
        {"name": "IN", "nodes": [["U1", "1"]]},
        {"name": "VDD", "nodes": [["U1", "2"]]},
        {"name": "A", "nodes": [["U1", "3"], ["R1", "1"]]},
        {"name": "A_OUT", "nodes": [["R1", "2"], ["J1", "1"]]},
        {"name": "B", "nodes": [["U1", "4"], ["R2", "1"]]},
        {"name": "B_OUT", "nodes": [["R2", "2"], ["J1", "2"]]},
    ]
    spec["draw"] = draw
    return spec


_DRAW = [
    {"place": "J1", "relative_to": "U1", "side": "right", "gap_mm": 30.48},
    {"place": "R2", "relative_to": "U1", "side": "below", "gap_mm": 10.16},
    {"anchor": "U1.3", "chain": [{"series": "R1"}, {"to": "J1.1"}]},
    # overrides the ``place`` of R2 above — which is what makes the retraction run
    {"anchor": "U1.4", "override": True, "chain": [{"series": "R2"}, {"to": "J1.2"}]},
]


def _run(spec):
    diag = Diagnostics()
    res = _run_once(spec, diag=diag)
    return res, diag


def _retractions(diag):
    return [r.rationale for r in diag.records
            if r.component == "templates" and "retracted" in r.decision]


def test_second_to_into_the_same_part_keeps_the_first_chains_net(tmp_path):
    spec = _spec(_DRAW)
    res, diag = _run(spec)
    pose = {r.subject: r for r in diag.records if r.component == "user_pose"
            and r.subject.startswith("draw[")}
    assert {r.decision for r in pose.values()} == {"posed"}, \
        [(r.subject, r.decision, r.rationale) for r in pose.values()]
    # the only thing withdrawn is what the second chain really re-posed: R2's place
    assert _retractions(diag) == [
        "user pose re-posed ['R2']; user_pose dropped nets [] (nothing retained)"]
    engaged = [(e["owns_refs"], e["owns_nets"]) for e in res.layer2["engaged"]
               if e["template"] == "user_pose"]
    assert (["J1"], []) in engaged                              # the place of J1 stands
    assert (["J1", "R1"], ["A", "A_OUT"]) in engaged            # chain 1 keeps its run
    assert (["J1", "R2"], ["B", "B_OUT"]) in engaged
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH — netlist half not checked")
    nl, meta = N.emitted_netlist_kicadcli(res, tmp_path, "two_tos", with_pro=True)
    assert meta["raw_net_count"] > 0, meta
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, json.dumps(diff, indent=1)


def test_a_to_that_flips_its_target_still_retracts_the_earlier_run():
    """Adoption is harmless because the part does not move. A ``to`` that
    MIRRORS its target does move the pins, so the earlier chain's wire into
    that part is stale and must go back to the router — the SR-693 rule, kept."""
    draw = copy.deepcopy(_DRAW)
    draw[3]["chain"][1]["mirror"] = "x"
    _res, diag = _run(_spec(draw))
    declined = [r.rationale for r in diag.records
                if r.component == "user_pose" and r.decision == "declined"]
    assert declined or any("re-posed ['J1']" in r and "A_OUT" in r
                           for r in _retractions(diag)), (_retractions(diag), declined)
