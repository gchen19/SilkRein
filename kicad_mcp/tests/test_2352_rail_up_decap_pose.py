"""SR-2352 — a decap stood rail-up above its consumer's top-edge supply pin lost
its own orient gate, or won it with a loop.

Stacked on SR-2326, which stands such a cap rail-up (supply up, GND down) instead
of pointing its supply pad at the pin. Two things then went wrong:

1. usb_front_end_c: the rail-up C2's GND pad and U2's GND pin 2 formed a 2-pin
   rail group, and the router joined them with a 49 mm U round U2's far side
   (pins 19 mm apart). That wire pushed U2's Value onto its VBUS label: one
   HARD ``label_over_annotation`` in the gate's emit frame, so the gate turned
   the pose down and C2 shipped horizontal against the title strip. A rail that
   detours round a body now falls back to per-pin glyphs (``rail_decision``, SR-2999).
2. transimpedance_amp / four_sided_chip: the rail-up cap sat ON the pin's
   column, so its supply pad was on the far side of its own body and the wire
   looped round the cap (Cvp: a 40 mm V+ loop for a 14 mm gap). The cap now
   moves one step beside the column (``orient.rail_up_side_shift``) and the
   wire is an inverted L.
"""
from __future__ import annotations

import warnings

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd import glue
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.layer1_geometry.rail_decision import direct_run_is_clear
from kicad_mcp.authoring.sch_gd.scoring import _orient_metrics
from kicad_mcp.authoring.sch_gd.verification import golden


def _spec(fx):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return golden.load_spec(fx), parse_spec(golden.load_spec(fx), strict=False)


def test_a_body_between_the_pins_has_no_direct_rail():
    # usb_front_end_c's C2.2 -> U2.2: U2's body blocks both elbows and the midlines,
    # so the router's 49 mm U round its far side is not a direct run.
    a, b = (167.64, 83.82), (171.45, 99.06)
    assert direct_run_is_clear(a, b, [])
    assert direct_run_is_clear(a, b, [(169.0, 85.0, 170.0, 98.0)])      # an elbow passes
    assert not direct_run_is_clear(a, b, [(160.0, 88.0, 180.0, 96.0)])


def test_usb_c_rail_up_c2_no_longer_loses_its_gate():
    spec, circuit = _spec("usb_front_end_c")
    base = _orient_metrics(glue._run_once(spec), circuit)
    d = Diagnostics()
    cand = glue._run_once(spec, _orient_overrides={"C2": 0.0}, diag=d)
    m = _orient_metrics(cand, circuit)
    # main of SR-2326: base (0, 0), candidate (0, 1) — the HARD label_over_annotation the
    # U-rail caused. The candidate must carry no HARD the base does not.
    # SR-2800: both read (0, 1) now, and it is not the rail. J1's four stacked GND pins
    # draw one glyph on the tip, and in THIS gate's frame (no ``horizontal_fields``, the
    # SR-628 split) J1's Reference is still drawn beside that pin: the glyph meets it
    # (label_over_annotation). The shipped sheet moves the Reference to the top of the
    # body and carries no HARD — floor (15, 11), was (19, 16).
    assert m[0][:2] == base[0][:2] == (0, 1)
    assert m[3] <= base[3]           # honest area does not grow either
    assert any(r.rule == "no_direct_rail" and r.subject == "GND" for r in d.records)
    assert not any(w.net == "GND" and max(w.a[0], w.b[0]) > 180 and w.a[1] < 100
                   for w in cand.geometry.wires)


def test_tia_rail_up_cvp_stands_beside_pin_8_with_an_l_wire():
    spec, _ = _spec("transimpedance_amp")
    d = Diagnostics()
    res = glue._run_once(spec, joint_power_annotation=True, port_labels=True,
                         _orient_overrides={"Cvp": 0.0}, diag=d)
    assert any(r.rule == "rail_up_side_shift" and r.subject == "Cvp" for r in d.records)
    vplus = [w for w in res.geometry.wires if w.net == "V+"]
    # SR-2326 alone: 3 segments, 40.2 mm round the cap. Now one bend.
    assert len(vplus) == 2
    route = [r for r in d.records if r.component == "routing" and r.subject == "V+"]
    assert route and route[-1].decision == "1bend"


def test_foreign_wire_across_a_reoriented_lead_is_counted():
    # instrumentation_amp: standing Cvp rail-up puts the Rf1 wire across its
    # GND lead, a crossing no selection ruler prices. The orient gate's veto
    # counts it; the unrotated build has none.
    from kicad_mcp.authoring.sch_gd.layer1_geometry.orient import (
        foreign_wire_pin_crossings,
    )
    spec, circuit = _spec("instrumentation_amp")
    base = glue._run_once(spec, port_labels=True)
    cand = glue._run_once(spec, port_labels=True, _orient_overrides={"Cvp": 0.0})
    assert foreign_wire_pin_crossings(base, circuit, ["Cvp"]) == 0
    assert foreign_wire_pin_crossings(cand, circuit, ["Cvp"]) >= 1
