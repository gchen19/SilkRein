"""SR-2013: the default pipeline must not rail a power pair through the pin
stubs of a 2-row header.

rs485_node (45 parts): ``build_project(spec, out, name)`` was refused with
``2 LETHAL wire-on-pin … rakes pin stub 'J2.4'``. The +5V pair J2.2 (2x3 ISP
header) ↔ L1.1 (ferrite bead, placed under the header) is a clean 2-pin power
group, so ``_rail_power_net`` railed it; the bend-min route turned down at
L1's x, one grid step INSIDE the header's right tip column, through the stubs
of J2.4 and J2.6. ``_rail_rides_pin_band`` is the guard for exactly that and
it missed: its band was body + 2.54 mm and a ``Connector_Generic`` pin is
3.81 mm long, so the riser sat on the band's edge. The two-part scene is
unit-tested in ``test_rail_pin_band_veto.py``; this is the sheet it came from.

The spec is the whole 45-part circuit on purpose. Delta-minimising it by part
deletion does not shrink it: the scene is a placement coincidence (L1.1 landing
1.27 mm inside J2's tips), and removing ANY one part moves J2 and L1 apart —
measured, every single-part deletion loses the rail.
"""
from __future__ import annotations

import json
import warnings
from pathlib import Path

from kicad_mcp.authoring.sch.boundary_score import ViolationKind, score_schematic
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.verification import golden as gh

_SPEC = Path(__file__).parent / "datasets" / "wire_defects_2013" / "rs485_node.spec.json"


def test_power_pair_under_a_2x3_header_is_not_railed_through_its_stubs(tmp_path):
    spec = json.loads(_SPEC.read_text())
    diag = Diagnostics()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        # One default ``_run_once`` is what a design above the selector's
        # 30-part size gate gets. The two refine passes are off for wall time
        # only (~10 s instead of minutes): the rail is drawn, or declined,
        # before either runs, and neither removes it (the full build shipped it).
        res = _run_once(spec, legibility_refine=False, glyph_pierce_refine=False,
                        diag=diag)
        sch = tmp_path / "rs485_node.kicad_sch"
        sch.write_text(gh.serialize_shipped(res))
        score = score_schematic(sch, detect_wire_over_pin_stub=True)
    rakes = [v.description for v in score.lethal
             if v.kind == ViolationKind.WIRE_OVER_PIN_STUB]
    assert rakes == []
    # Non-vacuity: the pair was still offered to the rail and the band guard is
    # what declined it. If a placement change ever moves L1 out from under the
    # header this fails loudly instead of passing on a sheet with no such rail.
    vetoed = [r for r in diag.records
              if r.component == "power_rail" and r.subject == "+5V"
              and r.rule == "rail_rides_pin_band"]
    assert vetoed, ("the sheet no longer offers the J2.2-L1.1 rail to the band "
                    "guard; this test is vacuous — see test_rail_pin_band_veto.py")
