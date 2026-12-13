"""SR-1977 — the Value-text placer must not park a Value on a wire's strike-through.

``serialize_annotations._AnnotationPass`` judged wires by AREA (< 0.5 mm²), and
a 0.1 mm wire running straight along a 1.7 mm-tall text band never reaches
that, so a Value with a wire drawn through every glyph read as a harmless
graze. The eyeball lens scores it as a ``label_over_annotation`` strike-through
HARD (caption ruler, SR-1289/SR-1802). The placer now asks the scorer's own
predicate, in the ship frame only (``escape_rings``).

Measured on the 101 routine fixtures with today's defaults: 99 emits are
byte-identical, lm2662 and tps546c25 each lose that HARD.
"""
from __future__ import annotations

import copy
import json
import re

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.text_layout import PROP_CLEARANCE, PROP_SEPARATION
from kicad_mcp.authoring.sch_gd import serialize_annotations as SA
from kicad_mcp.authoring.sch_gd.ir import WireSeg
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once

_LABEL_RE = re.compile(r'\((?:hierarchical_label|global_label|label)\s+"([^"]+)"')


def _strike_throughs(fx: str, tmp_path, **kw) -> list[str]:
    spec = golden.load_spec(fx)
    combo = json.loads(golden._combo_path(fx).read_text())["combo"]
    res = cached_run_once(spec, {**combo, **kw})
    out = tmp_path / f"{fx}.kicad_sch"
    out.write_text(golden._serialize(res))
    d = diagnose(out, parse_spec(spec, strict=False))
    return [v["description"] for v in d["violations"]
            if v["kind"] == "label_over_annotation" and v["tier"] == "hard"
            and "[Value]" in v["description"]], out


def test_lm2662_default_emit_ships_no_value_strike_through(tmp_path):
    """The default-path carrier: C2's ``10uF`` was parked along the GND wire
    (0.44 mm² to the area test). Now it moves below C2."""
    bad, _ = _strike_throughs("lm2662", tmp_path)
    assert not bad, bad


def test_bq25622_charger_names_on_ships_no_value_strike_through(tmp_path):
    """The ``wire_net_names`` carrier: with names ON the SCL/SDA labels take
    the slot left of R1, and the de-stack used to drop ``10K`` straight along
    the SDA wire."""
    bad, out = _strike_throughs("bq25622_charger", tmp_path, wire_net_names=True)
    assert {"SCL", "SDA"} <= set(_LABEL_RE.findall(out.read_text())), \
        "the carrier no longer names SCL/SDA — the test would go vacuous"
    assert not bad, bad


def _rc():
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    spec = {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [100, 50]},
            {"ref": "C1", "value": "100n", "footprint": "0603",
             "at_mm": [130, 50], "symbol": "Device:C"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["R1", "1"]]},
            {"name": "VOUT", "nodes": [["R1", "2"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["C1", "2"]]},
        ],
    }
    return _run_once(spec)


def _value_at(overrides, res, ref):
    from kicad_mcp.authoring.pcb_writer import default_symbol_for
    from kicad_mcp.authoring.sch.text_layout import property_offsets
    ov = overrides.get(ref)
    if ov:
        return ov[1]
    p = res.parts[ref]
    lib = p.symbol or default_symbol_for(p.ref, p.footprint)
    _, (voff, vj) = property_offsets(p.rotation_deg, res.catalog.body_bbox(lib))
    return (p.at_mm[0] + voff[0], p.at_mm[1] + voff[1], vj)


def test_value_placement_refuses_a_strike_through_and_is_ship_frame_only():
    """Unit level. Lay a short wire along every first-ring Value slot of R1
    (and the stack-below slot), so every area-judged path settles on a struck
    slot; the outward ring stays clear. With the predicate the ship-frame
    placer must leave R1's Value unstruck and still nearest R1; without it the
    Value stays struck (so this is not vacuous); and the internal score frame
    (``escape_rings=False``) is byte-identical with or without it."""
    res = _rc()
    geom = copy.deepcopy(res.geometry)
    a0 = SA._AnnotationPass(res.parts, res.catalog, geom, [], True, True)
    a0.build_occupancy()
    bx0, by0, bx1, by1 = a0.bodies["R1"]
    cx, cy = (bx0 + bx1) / 2.0, (by0 + by1) / 2.0
    vx, vy, vj = _value_at({}, res, "R1")
    slots = [((vx, vy), vj),
             ((bx1 + PROP_CLEARANCE, cy), "left"),
             ((cx, by1 + PROP_CLEARANCE), "left"),
             ((bx0 - PROP_CLEARANCE, cy), "right"),
             ((cx, by0 - PROP_CLEARANCE), "left")]
    # The stack-below-Reference slot is one PROP_SEPARATION under each
    # possible Reference anchor; strike those too.
    slots += [((x, y + PROP_SEPARATION), j) for (x, y), j in slots]
    for (sx, sy), sj in slots:
        x0, x1 = (sx - 0.5, sx + 4.0) if sj == "left" else (sx - 4.0, sx + 0.5)
        geom.wires.append(WireSeg(a=(x0, sy), b=(x1, sy), net="XSTRIKE"))

    def run(escape_rings, blind=False):
        real = SA._AnnotationPass.struck_by_wire
        try:
            if blind:
                SA._AnnotationPass.struck_by_wire = lambda *a, **k: False
            return SA._annotation_overrides(res.parts, res.catalog, geom, [],
                                            escape_rings=escape_rings)
        finally:
            SA._AnnotationPass.struck_by_wire = real

    def struck(overrides):
        a = SA._AnnotationPass(res.parts, res.catalog, geom, [], True, True)
        a.build_occupancy()
        x, y, j = _value_at(overrides, res, "R1")
        return a.struck_by_wire(res.parts["R1"].value, (x, y), j), a, (x, y, j)

    hit_blind = struck(run(True, blind=True))[0]
    if not hit_blind:
        pytest.skip("the blocking geometry no longer forces a struck Value "
                    "slot on this symbol — rebuild the scenario")
    hit, a, (x, y, j) = struck(run(True))
    assert not hit, (x, y, j)
    assert not a._nearer_foreign(a.scorer_abox(res.parts["R1"].value, (x, y), j), "R1")
    assert run(False) == run(False, blind=True)
