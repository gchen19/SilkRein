"""SR-1866 — ``label_outward_justify`` defaults to AUTO: ON for a posed spec
(one that carries ``draw`` entries), OFF otherwise.

A left-facing pin's net label is emitted at rotation 180, and KiCad takes a
horizontal label's text direction from ``justify``, not rotation. Under the
old default (``justify left``) its text ran back across the pin name and body.
Every arm-E agent in SR-1810 / SR-1814 hit this, and the blind judges cited it more
than any other defect. On the 31 saved arm-E specs it took inward-drawn labels
from 86 to 1, with netlist parity unchanged (see the PR).

The contract pinned here:
* a posed spec's default emit equals the same spec built with the switch ON;
* an unposed spec's default emit equals the switch OFF, so the routine-corpus
  goldens (none of which carries ``draw``) are byte-identical;
* an explicit False from the caller still wins on a posed spec.
"""
from __future__ import annotations

import copy
import json
import tempfile
from pathlib import Path

import pytest

CORPUS = Path(__file__).resolve().parent / "datasets" / "draw_corpus"
# label_end_fanout: left-facing pins carry net labels, so the switch changes the
# emit (2 vs 0 ``justify right`` labels); a fixture where ON == OFF would make
# every assertion below vacuous.
FIXTURE = "label_end_fanout"


def _emit(spec, **levers) -> str:
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file

    res = _run_once(spec, **levers)
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "t.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="auto",
                          horizontal_fields=True, hide_placeholder_pin_numbers=True,
                          pierce_clear=True)
        return out.read_text()


@pytest.fixture(scope="module")
def posed():
    spec = json.loads((CORPUS / FIXTURE / "spec.json").read_text())
    assert spec.get("draw"), "fixture must be a posed spec"
    return spec


def test_posed_spec_defaults_on(posed):
    assert _emit(posed) == _emit(posed, label_outward_justify=True)


def test_unposed_spec_defaults_off(posed):
    bare = copy.deepcopy(posed)
    bare.pop("draw")
    assert _emit(bare) == _emit(bare, label_outward_justify=False)


def test_fixture_is_not_vacuous(posed):
    on = _emit(posed, label_outward_justify=True)
    off = _emit(posed, label_outward_justify=False)
    assert on != off
    assert on.count("(justify right)") > off.count("(justify right)")


def test_explicit_false_wins_on_posed_spec(posed):
    assert _emit(posed, label_outward_justify=False) != _emit(posed)


def test_signature_default_is_auto():
    import inspect

    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.glue_options import _RunOptions

    assert inspect.signature(_run_once).parameters["label_outward_justify"].default is None
    assert _RunOptions().label_outward_justify is None



class _Geo:
    def __init__(self):
        self.labels = []


class _Res:
    def __init__(self, tag):
        self.tag, self.geometry = tag, _Geo()


def _veto_harness(monkeypatch, lethal_by_tag, levers=None):
    """Drive ``ship_outward`` with fake build/serialize steps: the 'file' is the tag
    of the last serialized build, and LETHAL count is looked up by that tag."""
    from kicad_mcp.authoring.sch_gd import label_justify_guard as G

    shipped = {}
    built = []

    def build(lv):
        tag = "off" if lv.get("label_outward_justify") is False else "on"
        built.append(tag)
        return _Res(tag)

    def serialize(res):
        shipped["file"] = res.tag

    monkeypatch.setattr(G, "guard_flipped_labels", lambda *a, **k: [])
    monkeypatch.setattr(G, "_lethal", lambda out, spec: lethal_by_tag[shipped["file"]])
    res = G.ship_outward(build, serialize, Path("x"), {"draw": [1]}, levers or {})
    return res.tag, shipped["file"], built


def test_veto_ships_off_when_on_adds_a_lethal(monkeypatch):
    """SR-1944: outward text can steer an UNflipped label under a rail glyph; the
    veto ships the lever-off build whenever it has strictly fewer LETHALs."""
    tag, file, built = _veto_harness(monkeypatch, {"on": 2, "off": 0})
    assert (tag, file, built) == ("off", "off", ["on", "off"])


def test_veto_keeps_on_when_off_is_no_better(monkeypatch):
    tag, file, _ = _veto_harness(monkeypatch, {"on": 1, "off": 1})
    assert (tag, file) == ("on", "on")


def test_veto_skips_the_off_build_when_on_is_lethal_free(monkeypatch):
    tag, _, built = _veto_harness(monkeypatch, {"on": 0, "off": 0})
    assert (tag, built) == ("on", ["on"])


def test_explicit_lever_bypasses_the_veto(monkeypatch):
    tag, _, built = _veto_harness(monkeypatch, {"on": 3, "off": 0},
                                  levers={"label_outward_justify": True})
    assert (tag, built) == ("on", ["on"])
