"""SR-1991 — a power glyph must not be placed on the next pin's net label.

``_place_power_keepout`` stubs each power symbol to the first spot that clears
bodies, foreign pins, titles and the glyphs placed before it. Net labels are not
in that occupancy (only the ``power_avoid_wires`` lever adds them), and the
footprint it tests for a sideways-facing pin is the legacy outward-text box —
a 3.4 mm square at the anchor plus the name along the pin axis — which is not
where a GND triangle is drawn (2.54 mm BELOW the anchor).

The round-4 ``afe4ch`` sheet (Fable arm) shows what that costs. J2 is a 1x5
header: ``+5V``, ``GND``, ``SDA``, ``SCL``, ``ALERT`` on a 2.54 mm pitch, pins
facing left. The ``+5V`` glyph takes the first slot; the ``GND`` glyph's own
slot collides with it, so it jogs one pitch down — onto pin 3's row. Its stub
ends on the ``SDA`` label's baseline and the triangle hangs over ``SCL``:
``power_glyph_on_label``, LETHAL, "reads as the GND rail on net SCL".

The label slide is the pass that resolves a label under a glyph, by moving the
label outward on a stub — and here every such stub would run through the glyph
itself, so the labels stay. ``refine_glyph_off_label`` (SR-1991) moves the glyph
instead: after the slide, only for a glyph still drawn on a foreign label, and
only when the scored sheet loses the finding and gains nothing.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.multi_unit_gate import expand_single_entry_multi_unit
from kicad_mcp.authoring.sch.boundary_score import (
    _POWER_GLYPH_ON_LABEL_LETHAL_MM2,
    score_schematic,
)
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, PowerSym
from kicad_mcp.authoring.sch_gd.layer1_geometry import glyph_off_label as gol
from kicad_mcp.authoring.sch_gd.occupancy import power_symbol_bbox
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from kicad_mcp.authoring.sch_gd.verification import netlist as N
from kicad_mcp.schematic_inspect import _lens_kwargs

_SPEC = (Path(__file__).resolve().parents[2] / "experiments" / "authoring_ab_1792"
         / "runs_r4" / "afe4ch" / "E_fable" / "afe4ch.spec.json")


def _solve(**kw):
    """The issue's sheet, as ``build_project`` solves it: the SR-1862 unit
    expansion, then the one lever the round-4 build pinned."""
    spec, _warnings = expand_single_entry_multi_unit(json.loads(_SPEC.read_text()))
    diag = Diagnostics()
    return spec, _run_once(spec, diag=diag, label_outward_justify=True, **kw), diag


@pytest.fixture(scope="module")
def emitted():
    return _solve()


@pytest.fixture(scope="module")
def unrefined():
    """The same solve with the last-actor glyph passes off — what main ships."""
    return _solve(glyph_pierce_refine=False)


def _j2_ground(res):
    """The power symbol on J2 pin 2 (GND): one pitch below the header's first pin."""
    (jx, jy), _rot = res.geometry.part_poses["J2"]
    gnd = [ps for ps in res.geometry.power_symbols
           if ps.net == "GND" and abs(ps.at[0] - (jx - 5.08)) < 0.01
           and abs(ps.at[1] - (jy - 2.54)) < 0.01]
    assert len(gnd) == 1, gnd
    return gnd[0]


def _rel(res, xy):
    (jx, jy), _rot = res.geometry.part_poses["J2"]
    return (round(xy[0] - jx, 2), round(xy[1] - jy, 2))


def _on_label(res, tmp_path, name):
    """``power_glyph_on_label`` findings on the SHIP frame (the serialize kwargs the
    goldens and the corpus floor use), per lens, plus the production LETHAL count."""
    sch = tmp_path / f"{name}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, sch, **gh.SERIALIZE_KW,
                      driven_power_nets=getattr(res, "driven_power_nets", frozenset()))
    out = {}
    for lens in ("eyeball", "production"):
        got = score_schematic(sch, **_lens_kwargs(
            lens, detect_net_merge=True, detect_annotation_stack=False)).to_dict()
        out[lens] = sorted(v["kind"] for vs in got["violations"].values() for v in vs
                           if v["kind"] == "power_glyph_on_label")
        if lens == "production":
            out["lethal"] = got["summary"]["lethal"]
    return out


def test_no_power_glyph_is_left_on_a_foreign_label(emitted):
    _spec, res, _diag = emitted
    zones = gol.label_text_zones(res.geometry.labels)
    assert gol.stuck_glyphs(res.geometry, zones) == []


def test_the_emitted_sheet_has_no_power_glyph_on_label(emitted, tmp_path):
    """The same claim on the file, by the scorer, through both lenses."""
    _spec, res, _diag = emitted
    assert _on_label(res, tmp_path, "fixed") == {"eyeball": [], "production": [], "lethal": 0}


def test_without_the_pass_the_sheet_carries_the_issues_lethal(unrefined, tmp_path):
    """The control: the finding is real and it is this pass that removes it."""
    _spec, res, _diag = unrefined
    ps = _j2_ground(res)
    assert _rel(res, ps.sym_at) == (-7.62, 0.0)            # pin 3's row, under SDA
    zones = gol.label_text_zones(res.geometry.labels)
    assert gol.stuck_glyphs(res.geometry, zones) == [ps]
    assert _on_label(res, tmp_path, "main") == {
        "eyeball": ["power_glyph_on_label"], "production": ["power_glyph_on_label"], "lethal": 1}


def test_j2_ground_glyph_moves_to_its_own_row_and_nothing_else_moves(emitted, unrefined):
    _spec, res, diag = emitted
    _spec0, res0, _diag0 = unrefined
    ps = _j2_ground(res)
    assert _rel(res, ps.sym_at) == (-10.16, -2.54)         # straight out of pin 2
    assert [_rel(res, p) for p in ps.stub] == [(-5.08, -2.54), (-10.16, -2.54)]
    recs = [r for r in diag.records if r.component == "glyph_off_label"]
    assert [(r.subject, r.decision) for r in recs] == [("GND", "restubbed")]

    def others(r):
        return sorted((p.net, p.at, p.sym_at, tuple(p.stub)) for p in r.geometry.power_symbols
                      if p is not _j2_ground(r))

    assert others(res) == others(res0)
    assert ([(lab.net, lab.at, lab.rotation) for lab in res.geometry.labels]
            == [(lab.net, lab.at, lab.rotation) for lab in res0.geometry.labels])


def test_netlist_is_exact(emitted, tmp_path):
    spec, res, _diag = emitted
    nl, _meta = N.emitted_netlist_kicadcli(res, tmp_path, "t", with_pro=True)
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, diff


# --- the pieces, on afe4ch's measured numbers (solve frame) -------------------

_TIP_X = 219.71                                   # J2's pin tips
_ROWS = {"+5V": 341.63, "GND": 344.17, "SDA": 346.71, "SCL": 349.25, "ALERT": 351.79}
_BODY = (223.52, 340.36, 226.06, 353.06)


def _labels(*nets, net=None):
    return [LabelGlyph(at=(_TIP_X, _ROWS[n]), net=net or n, rotation=180.0, justify="right")
            for n in nets]


def _gnd(sym_at):
    return PowerSym(at=(_TIP_X, _ROWS["GND"]), net="GND", outward=(-1.0, 0.0), sym_at=sym_at,
                    stub=[(_TIP_X, _ROWS["GND"]), sym_at])


def test_ink_is_the_scorers_lethal_on_the_measured_spot():
    zones = gol.label_text_zones(_labels("SDA", "SCL", "ALERT"))
    ink = gol.glyph_ink_on_labels("GND", (217.17, 346.71), 0, zones)
    assert ink >= _POWER_GLYPH_ON_LABEL_LETHAL_MM2, ink
    assert gol.stub_through_label("GND", [((217.17, 344.17), (217.17, 346.71))], zones)
    assert gol.glyph_ink_on_labels("GND", (214.63, 344.17), 0, zones) == 0.0


def test_a_same_net_label_is_not_a_finding():
    own = gol.label_text_zones(_labels("SDA", "SCL", net="GND"))
    assert gol.glyph_ink_on_labels("GND", (217.17, 346.71), 0, own) == 0.0
    assert not gol.stub_through_label("GND", [((217.17, 344.17), (217.17, 346.71))], own)
    assert gol.stuck_glyphs(Geometry(power_symbols=[_gnd((217.17, 346.71))]), own) == []


def test_a_glyph_clear_of_every_label_is_not_stuck():
    zones = gol.label_text_zones(_labels("SDA", "SCL", "ALERT"))
    assert gol.stuck_glyphs(Geometry(power_symbols=[_gnd((214.63, 344.17))]), zones) == []
    assert gol.stuck_glyphs(Geometry(power_symbols=[_gnd((217.17, 346.71))]), zones) != []


def test_candidates_skip_labels_bodies_and_other_glyphs():
    zones = gol.label_text_zones(_labels("SDA", "SCL", "ALERT"))
    ps = _gnd((217.17, 346.71))
    five_v = power_symbol_bbox("+5V", (217.17, 341.63))
    cands = list(gol._candidates(ps, zones, [_BODY], [five_v]))
    got = [(round(x, 2), round(y, 2)) for (x, y), _path, _rot in cands]
    assert (217.17, 346.71) not in got                     # where it was: on SDA / SCL
    assert (217.17, 349.25) not in got                     # one row further: on ALERT
    assert (214.63, 344.17) in got                         # its own row, past the labels
    for sym, _path, rot in cands:                           # at the rotation it ships (SR-2045)
        assert gol.glyph_ink_on_labels("GND", sym, rot, zones) == 0.0
    wall = [((0.0, 0.0, 400.0, 400.0), "X")]
    assert list(gol._candidates(ps, wall, [_BODY], [five_v])) == []
