"""SR-1967 — a ``label`` step on a power rail must not rename the rail.

A rail's name is carried by its power symbols: KiCad names the net ``+3V3``
because a ``power:+3V3`` glyph sits on it. A ``label`` step used to force the
whole net to per-pin LOCAL labels (SR-1207's override, which SR-1857's partial
claim made easy to reach), and a local label names the net ``/+3V3`` — the
board still says ``+3V3``, so every pad on the rail is a schematic-parity
``net_conflict`` that neither ERC nor the netlist PARTITION can see.

So these assert the NAME kicad-cli gives the net and the number of power
symbols on the sheet, not just the partition.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.verification import netlist as N

_CORPUS = Path(__file__).parent / "datasets" / "draw_corpus"
_RAIL = "+3V3"


def _on_rail(name: str, net: str) -> dict:
    """A SR-1857 / SR-1207 corpus fixture with its labelled net renamed to a rail."""
    spec = copy.deepcopy(json.loads((_CORPUS / name / "spec.json").read_text()))
    (hit,) = [n for n in spec["nets"] if n["name"] == net]
    hit["name"] = _RAIL
    return spec


def _emit(spec, tmp_path):
    diag = Diagnostics()
    res = _run_once(spec, diag=diag)
    rec = [r for r in diag.records if r.component == "user_pose"
           and r.subject == "draw[0]"][-1]
    nl, _meta = N.emitted_netlist_kicadcli(res, tmp_path, "t", with_pro=True)
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, diff
    sch = (tmp_path / "t.kicad_sch").read_text()
    return res, rec, nl, sch


def _rail_pins(spec) -> frozenset:
    (net,) = [n for n in spec["nets"] if n["name"] == _RAIL]
    return frozenset((str(r), str(p)) for r, p in net["nodes"])


def _assert_named(spec, nl, sch, n_symbols: int | None) -> None:
    # the name kicad-cli gives the net — the thing the board is compared against
    assert _RAIL in nl and "/" + _RAIL not in nl, sorted(nl)
    assert {p for p in nl[_RAIL] if not p[0].startswith("#")} == _rail_pins(spec)
    if n_symbols is not None:
        assert sch.count(f'(lib_id "power:{_RAIL}")') == n_symbols
    assert f'(label "{_RAIL}"' not in sch and f'(global_label "{_RAIL}"' not in sch


def test_a_partial_claim_on_a_rail_keeps_the_rail_named(tmp_path):
    """The issue's shape: the chain wires some of the rail's pins and stops on
    ``label``. The run ends on the rail's power symbol, and the pin the chain
    did not reach keeps its own — two glyphs, no label, net ``+3V3``."""
    spec = _on_rail("label_partial_claim_1857", "MID")
    res, rec, nl, sch = _emit(spec, tmp_path)
    assert rec.features["partial"] == [_RAIL] and rec.features["claimed"] == []
    assert res.net_render[_RAIL] == "power"
    assert not [g for g in res.geometry.labels if g.net == _RAIL]
    assert res.geometry.posed_wired_pins == frozenset({("U1", "3"), ("C1", "1")})
    assert _RAIL in res.geometry.posed_nets          # the run is still the author's
    _assert_named(spec, nl, sch, n_symbols=2)


def test_a_label_straight_off_a_pad_on_a_rail_keeps_power_symbols(tmp_path):
    """SR-1207's form — nothing of the rail is drawn, the ``label`` comes straight
    off a pad. Before SR-1857 existed this renamed the rail just the same: the
    override is what was wrong, not the partial claim."""
    spec = _on_rail("label_end_fanout", "SIG")
    res, rec, nl, sch = _emit(spec, tmp_path)
    assert "partial" not in rec.features and "labelled" not in rec.features
    assert res.net_render[_RAIL] == "power"
    _assert_named(spec, nl, sch, n_symbols=len(_rail_pins(spec)))


def test_a_claimed_rail_is_named_by_a_power_symbol(tmp_path):
    """The chain reaches every pin and ends on ``label``: one glyph on the run
    names the rail — a local label there is the same rename."""
    spec = _on_rail("label_on_claimed_run_1857", "MID")
    res, rec, nl, sch = _emit(spec, tmp_path)
    assert rec.features["claimed"] == [_RAIL] and rec.features["labelled"] == [_RAIL]
    assert res.net_render[_RAIL] == "template"
    _assert_named(spec, nl, sch, n_symbols=1)


@pytest.mark.parametrize("name,net", [("label_partial_claim_1857", "MID"),
                                      ("label_end_fanout", "SIG")])
def test_a_signal_net_still_renders_as_labels(name, net):
    """The control: the same fixtures, net not renamed — labels, as shipped."""
    spec = copy.deepcopy(json.loads((_CORPUS / name / "spec.json").read_text()))
    res = _run_once(spec, diag=Diagnostics())
    assert res.net_render[net] == "label"
    assert [g for g in res.geometry.labels if g.net == net]
    assert not [p for p in res.geometry.power_symbols if p.net == net]


def test_a_withdrawn_run_on_a_rail_takes_its_power_symbol_with_it(tmp_path):
    """SR-1857's retraction, on a rail: a later pose re-poses C1, so the run and
    the glyph that ended it go; the generic power pass owns every pin again
    (it may share a glyph between neighbours, so the count is its business)."""
    spec = _on_rail("label_partial_claim_1857", "MID")
    spec["draw"].append({"anchor": "U1.4", "override": True,
                         "chain": [{"gap_mm": 12.7}, {"shunt_down": "C1"}]})
    res, _rec, nl, sch = _emit(spec, tmp_path)
    assert not res.geometry.posed_wired_pins and _RAIL not in res.geometry.posed_nets
    assert sch.count(f'(lib_id "power:{_RAIL}")') >= 1
    _assert_named(spec, nl, sch, n_symbols=None)
