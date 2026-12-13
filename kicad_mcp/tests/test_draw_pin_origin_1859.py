"""SR-1859 — ``series`` / ``shunt_down`` / ``shunt_up`` on a symbol whose origin
is NOT midway between its pads.

The chain verbs computed where the part's CENTRE should go and handed that to
``PoseFrame.place``, which put the symbol's ORIGIN there. For the stock
``Device:R`` family the two coincide. For an Altium-imported symbol whose
origin is pin 1 they are half a part apart: a shunt landed with its near pad
half a part off the run (or upside down, straddling it), a series part sat half
a part out, and nothing reported it.

The gate: a pin-1-origin resistor with the same 7.62 mm pad span as
``Device:R`` must put its PADS exactly where ``Device:R`` puts them — same
points, same roles — for all three verbs. The pads are what the drawing is
made of; the origin is a library accident.
"""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.verification import netlist as N

_CORPUS = Path(__file__).parent / "datasets" / "draw_corpus"

# Pin 1's tip IS the origin; pin 2's tip is 7.62 mm below it (lib frame, +Y up).
_R_P1 = (
    '\t(symbol "TOY:R_P1" (pin_numbers (hide yes)) (pin_names (offset 0) (hide yes))'
    ' (exclude_from_sim no) (in_bom yes) (on_board yes)\n'
    '\t\t(property "Reference" "R" (at 2.54 -3.81 0) (effects (font (size 1.27 1.27))))\n'
    '\t\t(property "Value" "R_P1" (at -2.54 -3.81 0) (effects (font (size 1.27 1.27))))\n'
    '\t\t(property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
    '\t\t(property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
    '\t\t(symbol "R_P1_0_1" (rectangle (start -1.016 -1.27) (end 1.016 -6.35)'
    ' (stroke (width 0.254) (type default)) (fill (type none))))\n'
    '\t\t(symbol "R_P1_1_1"\n'
    '\t\t\t(pin passive line (at 0 0 270) (length 1.27)'
    ' (name "~" (effects (font (size 1.27 1.27))))'
    ' (number "1" (effects (font (size 1.27 1.27)))))\n'
    '\t\t\t(pin passive line (at 0 -7.62 90) (length 1.27)'
    ' (name "~" (effects (font (size 1.27 1.27))))'
    ' (number "2" (effects (font (size 1.27 1.27)))))\n'
    '\t\t)\n\t)\n')

# fixture -> the 2-pin part its chain poses
_CASES = {"series_only": "R1", "shunt_down_only": "C1", "shunt_up": "R1",
          "rc_leg_canonical": "R1"}


def _spec(name: str, ref: str, *, pin1_origin: bool) -> dict:
    spec = copy.deepcopy(json.loads((_CORPUS / name / "spec.json").read_text()))
    if pin1_origin:
        spec["_lib_symbols"]["TOY:R_P1"] = _R_P1
        next(p for p in spec["parts"] if p["ref"] == ref)["symbol"] = "TOY:R_P1"
    return spec


def _run(spec):
    diag = Diagnostics()
    res = _run_once(spec, diag=diag)
    recs = [r for r in diag.records if r.component == "user_pose"]
    return res, recs


def _pads(res, ref):
    """The part's pad positions RELATIVE to the anchor pin U1.3 — the pose's
    own frame (the sheet-level packing may translate the whole drawing)."""
    ax, ay = pin_world_position(res.parts["U1"], "3", res.catalog)[:2]
    out = {}
    for pad in ("1", "2"):
        x, y = pin_world_position(res.parts[ref], pad, res.catalog)[:2]
        out[pad] = (round(x - ax, 3), round(y - ay, 3))
    return out


@pytest.mark.parametrize("name", sorted(_CASES))
def test_pin1_origin_symbol_lands_its_pads_where_a_centred_one_does(name, tmp_path):
    ref = _CASES[name]
    centred, _ = _run(_spec(name, ref, pin1_origin=False))
    spec = _spec(name, ref, pin1_origin=True)
    res, recs = _run(spec)
    last = {r.subject: r for r in recs}
    assert [r.decision for r in last.values()] == ["posed"], \
        [(r.decision, r.rationale) for r in recs]
    assert _pads(res, ref) == _pads(centred, ref)
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH — netlist half not checked")
    nl, meta = N.emitted_netlist_kicadcli(res, tmp_path, name, with_pro=True)
    assert meta["raw_net_count"] > 0, meta
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, json.dumps(diff, indent=1)
