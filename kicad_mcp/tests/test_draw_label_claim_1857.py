"""SR-1857 — a ``draw`` chain can draw a net AND name it, and can draw only part of one.

Two things the SR-1810 / SR-1814 agents could not say:

* a ``label`` on a net the chain fully wired was dropped, so a drawn rail could
  not carry its name;
* a chain that reached only some of a net's pins lost every wire it drew for
  that net — the claim rule is all-or-nothing — and each pin got its own label.

A ``label`` step now claims what the chain drew of its net: one label on the
run, per-pin labels only on the pins the chain did not reach. Without the
``label`` the old rule stands.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd import posed_wire_report as PWR
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.verification import netlist as N

_CORPUS = Path(__file__).parent / "datasets" / "draw_corpus"
_CHAIN = [{"gap_mm": 7.62}, {"shunt_down": "C1"}, {"gap_mm": 5.08}, {"label": True}]


def _spec(name, chain=None, extra=()) -> dict:
    spec = copy.deepcopy(json.loads((_CORPUS / name / "spec.json").read_text()))
    if chain is not None:
        spec["draw"] = [{"anchor": "U1.3", "chain": chain}, *extra]
    return spec


def _run(spec):
    diag = Diagnostics()
    return _run_once(spec, diag=diag), diag


def _pose(diag, i=0):
    return [r for r in diag.records if r.component == "user_pose"
            and r.subject == f"draw[{i}]"][-1]


def _labels(res, net):
    return [g for g in res.geometry.labels if g.net == net]


def _on_a_wire(res, pt, net) -> bool:
    return any(w.net == net and min(w.a[0], w.b[0]) - 1e-6 <= pt[0] <= max(w.a[0], w.b[0]) + 1e-6
               and min(w.a[1], w.b[1]) - 1e-6 <= pt[1] <= max(w.a[1], w.b[1]) + 1e-6
               for w in res.geometry.wires)


def _exact(res, spec, tmp_path) -> None:
    nl, _meta = N.emitted_netlist_kicadcli(res, tmp_path, "t", with_pro=True)
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, diff


def test_a_claimed_net_carries_its_label(tmp_path):
    spec = _spec("label_on_claimed_run_1857")
    res, diag = _run(spec)
    rec = _pose(diag)
    assert rec.features["claimed"] == ["MID"] and rec.features["labelled"] == ["MID"]
    assert "partial" not in rec.features
    assert res.net_render["MID"] == "template"
    (lab,) = _labels(res, "MID")
    # on the run, at the node the chain stopped on — not on a pin
    assert lab.owner is None and _on_a_wire(res, lab.at, "MID")
    _exact(res, spec, tmp_path)


def test_a_partial_claim_keeps_the_drawn_run_and_labels_only_the_rest(tmp_path):
    spec = _spec("label_partial_claim_1857")
    res, diag = _run(spec)
    rec = _pose(diag)
    assert rec.features["claimed"] == [] and rec.features["partial"] == ["MID"]
    assert "drawn and labelled ['MID']" in rec.rationale
    assert res.net_render["MID"] == "label"
    labs = _labels(res, "MID")
    # one label on the run, one on the pin the chain never reached — and none
    # on the two pins the run connects
    assert sorted(str(g.owner) for g in labs) == ["('J1', '1')", "None"]
    run = next(g for g in labs if g.owner is None)
    assert _on_a_wire(res, run.at, "MID")
    assert res.geometry.posed_wired_pins == frozenset({("U1", "3"), ("C1", "1")})
    # the run is the author's: the legibility passes leave it, the report watches it
    assert "MID" in res.geometry.posed_nets and not PWR.rewritten(res.geometry)
    _exact(res, spec, tmp_path)


def test_without_a_label_the_old_rule_stands(tmp_path):
    """No ``label`` ⇒ the chain said nothing about where the wire stops, so a
    net with an unreached member is the router's, whole."""
    spec = _spec("label_partial_claim_1857", _CHAIN[:-1])
    res, diag = _run(spec)
    rec = _pose(diag)
    assert rec.features["claimed"] == [] and "partial" not in rec.features
    assert not res.geometry.posed_wired_pins and "MID" not in res.geometry.posed_nets
    assert res.net_render["MID"] != "template"
    _exact(res, spec, tmp_path)


def test_a_label_straight_off_a_pad_is_unchanged():
    """``series R1`` then ``label`` draws nothing of the labelled net, so there
    is no run to name: per-pin labels on every member, as SR-1207 shipped it."""
    spec = _spec("label_end_fanout")
    res, diag = _run(spec)
    rec = _pose(diag)
    assert "partial" not in rec.features and "labelled" not in rec.features
    assert not res.geometry.posed_wired_pins
    assert sorted(g.owner for g in _labels(res, "SIG")) == [("R1", "2"), ("U1", "3")]


def test_a_later_pose_that_moves_a_member_withdraws_the_partial_run(tmp_path):
    """The run and its label go together, and the pins it had connected get
    their per-pin labels back — a withdrawn run must not leave them open."""
    again = {"anchor": "U1.4", "override": True,
             "chain": [{"gap_mm": 12.7}, {"shunt_down": "C1"}]}
    spec = _spec("label_partial_claim_1857", _CHAIN, extra=[again])
    res, diag = _run(spec)
    assert _pose(diag, 1).decision == "posed"
    assert not res.geometry.posed_wired_pins
    assert "MID" not in res.geometry.posed_nets
    assert not [g for g in _labels(res, "MID") if g.owner is None]
    _exact(res, spec, tmp_path)


def test_a_later_pose_elsewhere_leaves_the_partial_run_standing(tmp_path):
    """SR-1192's rule, extended: only what the later pose invalidates goes. It
    re-poses R3 (net N2), so N2 falls to the router; MID has no moved member
    and keeps its run, its label and the pins the run connects."""
    spec = _spec("label_partial_claim_1857")
    c1 = next(p for p in spec["parts"] if p["ref"] == "C1")
    res_fp = "Resistor_SMD:R_0402_1005Metric"
    spec["parts"] += [{**c1, "ref": r, "symbol": "Device:R", "value": "1k", "footprint": res_fp}
                      for r in ("R2", "R3")]
    next(n for n in spec["nets"] if n["name"] == "MID")["nodes"].append(["R2", "1"])
    spec["nets"] += [{"name": "N2", "nodes": [["R2", "2"], ["R3", "1"]]},
                     {"name": "N3", "nodes": [["R3", "2"], ["U1", "1"]]}]
    spec["draw"] = [
        {"anchor": "U1.3", "override": True,
         "chain": [{"gap_mm": 7.62}, {"shunt_down": "C1"},
                   {"branch": [[{"series": "R2"}, {"series": "R3"}], [{"label": True}]]}]},
        {"anchor": "U1.1", "override": True, "chain": [{"gap_mm": 12.7}, {"series": "R3"}]}]
    res, diag = _run(spec)
    assert _pose(diag, 0).features["partial"] == ["MID"]
    assert _pose(diag, 1).decision == "posed"
    assert res.net_render["N2"] != "template"            # withdrawn with R3
    assert res.geometry.posed_wired_pins == frozenset(
        {("U1", "3"), ("C1", "1"), ("R2", "1")})
    assert sorted(str(g.owner) for g in _labels(res, "MID")) == ["('J1', '1')", "None"]
    _exact(res, spec, tmp_path)


@pytest.mark.parametrize("name", ["label_on_claimed_run_1857", "label_partial_claim_1857"])
def test_two_emits_agree(name):
    spec = _spec(name)
    a, _ = _run(spec)
    b, _ = _run(spec)
    key = lambda r: (sorted((w.a, w.b, w.net) for w in r.geometry.wires),      # noqa: E731
                     sorted((g.at, g.net, g.rotation, g.justify) for g in r.geometry.labels))
    assert key(a) == key(b)
