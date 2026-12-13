"""SR-1844 — ``_relocate_pierced_glyphs``' setup survives a part it cannot resolve.

The SR-1844 byte gate (``corpus_1669``, 1,094 ship-frame schematics) reaches 189 of the
function's 194 statements; this pins two of the other five on real inputs (the ``ams1117``
golden), passing on the function before its extraction and after: a part whose body box
cannot be computed, and one whose pin list raises, are skipped by the setup — the pass
still runs to its verdict. (The remaining three are the ``_SCORE_CAP`` breaks and the
pin-on-wire-interior ``continue`` inside the candidate loops — inner-loop control flow the
extraction moves as one verbatim block.)

The serializer calls this pass inside a bare ``try/except`` that swallows any exception,
so a defect here would silently skip the pass rather than raise; a direct call sees it.
"""
from __future__ import annotations

import copy

from kicad_mcp.authoring.pcb_writer import default_symbol_for
from kicad_mcp.authoring.sch import geometry as sch_geometry
from kicad_mcp.authoring.sch_gd import glue
from kicad_mcp.authoring.sch_gd.serialize_glyphs import _relocate_pierced_glyphs
from kicad_mcp.authoring.sch_gd.verification.golden import load_spec


def test_setup_skips_a_part_whose_body_or_pins_cannot_be_resolved(monkeypatch):
    res = glue._run_once(load_spec("ams1117"))
    geom = copy.deepcopy(res.geometry)
    geom.pierce_clear = True
    before = [(ps.sym_at, list(ps.stub), ps.rotation) for ps in geom.power_symbols]

    real_body = sch_geometry.body_world_bbox

    def body(p, lib, cat):
        if p.ref == "C1":
            raise ValueError
        return real_body(p, lib, cat)
    monkeypatch.setattr(sch_geometry, "body_world_bbox", body)
    real_pins = res.catalog.pin_numbers
    u1 = res.parts["U1"]
    u1_lib = u1.symbol or default_symbol_for(u1.ref, u1.footprint)     # what the pass looks up

    def pins(lib):
        if lib == u1_lib:
            raise KeyError
        return real_pins(lib)
    monkeypatch.setattr(res.catalog, "pin_numbers", pins)

    n = _relocate_pierced_glyphs(res.parts, res.catalog, geom, [],
                                 driven_power_nets=frozenset())
    assert n == 0                            # no through-wire pierce on this golden
    assert [(ps.sym_at, list(ps.stub), ps.rotation) for ps in geom.power_symbols] == before
