"""SR-1710 — the Value placer must see the wires a power glyph is drawn on.

``serialize_annotations._AnnotationPass`` built its occupancy from
``geometry.wires`` only. A power glyph's stub (``ps.stub``) and a de-stacked
PWR_FLAG's leg (``ps.flag_stub``) are drawn as wires too, but live on the
``PowerSym``, so a slot they cross read as clear. On push_pull_output the SR-1651
DRIVE flag took the slot left of Q1, and the placer then put "2N3904" above Q1,
where the collector's +5V stub runs through it (0.16 mm² graze); Q2's "2N3906"
sat on the GND stub the same way.

When the chosen Value touches such a stub, the ship frame now moves it to the
first ring slot clear of everything the placer models, the stubs, and every
rotation of every power glyph; if none qualifies the pick stands.
"""
from __future__ import annotations

import json

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.boundary_score import score_schematic
from kicad_mcp.authoring.sch_gd import serialize_annotations as SA
from kicad_mcp.authoring.sch_gd.ir import PowerSym
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once


def test_power_stub_wires_cover_the_stub_and_the_flag_leg():
    ps = PowerSym(at=(10.0, 10.0), net="+5V", outward=(0.0, -1.0),
                  sym_at=(12.54, 7.46),
                  stub=[(10.0, 10.0), (10.0, 7.46), (12.54, 7.46)])
    ps.flag_at = (17.62, 7.46)
    segs = [(w.a, w.b) for w in SA._power_stub_wires([ps])]
    assert segs == [((10.0, 10.0), (10.0, 7.46)),
                    ((10.0, 7.46), (12.54, 7.46)),
                    ((12.54, 7.46), (17.62, 7.46))]


def _shipped(fx, tmp_path):
    spec = golden.load_spec(fx)
    combo = json.loads(golden._combo_path(fx).read_text())["combo"]
    out = tmp_path / f"{fx}.kicad_sch"
    out.write_text(golden._serialize(cached_run_once(spec, combo)))
    return score_schematic(out, spec=parse_spec(spec, strict=False))


def test_push_pull_output_values_clear_the_power_stubs(tmp_path):
    """Both transistor Values used to graze a power stub (Q1's +5V collector
    stub, Q2's GND stub). Now the sheet carries no defect at all."""
    sc = _shipped("push_pull_output", tmp_path)
    grazes = [v.description for v in sc.cosmetic if "[Value]" in v.description]
    assert not grazes, grazes
    assert sc.lex_tuple() == (0, 0, 0, 0), [v.to_dict() for v in
                                            sc.lethal + sc.hard + sc.soft + sc.cosmetic]


def test_score_frames_are_untouched(monkeypatch):
    """The rescue runs in the ship frame only (``escape_rings``): the score
    frames inside ``_run_once`` keep their placement, so selection never moves."""
    called = []
    monkeypatch.setattr(SA._AnnotationPass, "stub_grazed",
                        lambda self, *a: called.append(a) or True)
    a = SA._AnnotationPass({}, None, None, [], destack=True, escape_rings=False)
    a.stub_boxes = [(0.0, 0.0, 1.0, 1.0)]
    a.placed = {"R1": ((0, 0, "left"), (0, 0, 1, 1), (1, 2, "left"), (0, 0, 1, 1),
                       (0, 0, 1, 1))}
    a.clear_power_stubs()
    assert a.overrides == {} and not called
