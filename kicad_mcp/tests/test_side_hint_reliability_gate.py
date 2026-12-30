"""An IC whose datasheet-figure side hints don't reproduce the footprint pinout
gets them DROPPED at placement time — the placement-side twin of the scorer's
systematic-mismatch guard. **Opt-in** (`strip_unreliable_side_hints`), default
OFF.

``score_datasheet_intent`` already N/As the side check when >50% of graded
hints sit ≥2 octants off their anchor pin's true octant ("footprint does not
reproduce the datasheet pinout"). With the flag ON the placer stops *placing*
by those junk hints: on tps546c23 the edge-ring packer crammed all 8 resistors
into one W-edge row (courtyard overflow 5.3 mm), tanking the proximity /
compactness terms the board IS graded on — placement_score 0.603 → 0.828 with
the gate.

Why default OFF: FR-measured routability verdict (×3 interleaved, FANOUT=0
baseline, quiet box 2026-07-18) — tps546c23 7→8, tps59124 8→14 unrouted. The
junk-hinted edges were accidentally FR-friendly (spread companions = open
escape corridors); the pin-tight fallback crowds the pin ring. Default-ON
needs routability-aware selection (SR-65) first. See
design/side_hint_reliability_gate_2026-07-17.md.
"""
import json
import math
import warnings
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import (_RelAnchor,
                                                  _strip_systematic_side_hints)
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import bind_recipe, library_recipe
from kicad_mcp.authoring.recipes.datasheet_intent import score_datasheet_intent
from kicad_mcp.authoring.recipes.schema import SIDE_OCTANTS

_SPEC = (Path(__file__).parent
         / "datasets/hand_authored_references/tps546c23/spec.json")
_IC_AT = (50.0, 50.0)


def _setup():
    circuit = parse_spec(json.loads(_SPEC.read_text()), strict=True)
    by_ref = {p.ref: p for p in circuit.parts}
    positions = {"U1": _IC_AT}
    ic = by_ref["U1"]
    pads = geom.pad_world_positions(ic, at=_IC_AT, rot_deg=ic.rotation_deg)
    return circuit, by_ref, positions, pads


def _true_octant(pads, pin):
    px, py = pads[str(pin)]
    ang = math.degrees(math.atan2(-(py - _IC_AT[1]), px - _IC_AT[0]))
    return SIDE_OCTANTS[int(((90 - ang) % 360 + 22.5) // 45) % 8]


def _anchor(ref, pin, hint, role="decouple"):
    return _RelAnchor(ref=ref, ic_ref="U1", pin=str(pin), offset=None,
                      max_dist_mm=3.0, side="near", lock=False,
                      side_hint=hint, role=role)


def _off_hint(pads, pin, k=4):
    """A hint ``k`` octants off the pin's true octant (k≥2 ⇒ a mismatch vote)."""
    o = _true_octant(pads, pin)
    return SIDE_OCTANTS[(SIDE_OCTANTS.index(o) + k) % 8]


def test_majority_off_hints_dropped_for_the_whole_ic():
    """3 of 4 hints ≥2 octants off ⇒ every hint on that IC is dropped (the
    consistent 4th too — the datasheet figure as a whole is untrustworthy)."""
    circuit, by_ref, positions, pads = _setup()
    pins = list(pads)[:4]
    rel = [_anchor(f"C{i+1}", p, _off_hint(pads, p)) for i, p in enumerate(pins[:3])]
    rel.append(_anchor("C4", pins[3], _true_octant(pads, pins[3])))
    with pytest.warns(UserWarning, match="do not reproduce the footprint pinout"):
        out = _strip_systematic_side_hints(rel, by_ref, positions, {},
                                           circuit.nets)
    assert all(a.side_hint is None for a in out)
    assert [a.ref for a in out] == [a.ref for a in rel]   # order/refs preserved


def test_consistent_hints_returned_untouched():
    """All hints on the pin's true octant ⇒ the SAME list object comes back
    (byte-identity for every hint-reliable board)."""
    circuit, by_ref, positions, pads = _setup()
    pins = list(pads)[:4]
    rel = [_anchor(f"C{i+1}", p, _true_octant(pads, p))
           for i, p in enumerate(pins)]
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        out = _strip_systematic_side_hints(rel, by_ref, positions, {},
                                           circuit.nets)
    assert out is rel


def test_boot_role_excluded_from_the_vote():
    """Boot caps are excluded from the vote (mirrors the scorer's population):
    2 off-hint boot anchors + 2 true-octant decaps ⇒ 0/2 graded off, no strip."""
    circuit, by_ref, positions, pads = _setup()
    pins = list(pads)[:4]
    rel = [_anchor("C1", pins[0], _off_hint(pads, pins[0]), role="boot"),
           _anchor("C2", pins[1], _off_hint(pads, pins[1]), role="boot"),
           _anchor("C3", pins[2], _true_octant(pads, pins[2])),
           _anchor("C4", pins[3], _true_octant(pads, pins[3]))]
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        out = _strip_systematic_side_hints(rel, by_ref, positions, {},
                                           circuit.nets)
    assert out is rel


def test_default_off_never_strips(tmp_path):
    """Default build (flag omitted): the gate must not run — no strip warning,
    and the hint-following layout keeps its measured 0.603-class score (the
    FR-preferred baseline)."""
    spec = json.loads(_SPEC.read_text())
    rec = library_recipe("tps546c23")
    circuit = parse_spec(spec, strict=True)
    bound = bind_recipe(circuit, rec)[0]
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        res = build_project(spec, tmp_path / "b", project_name="tps546c23",
                            place_board=True, layout_recipes=[rec],
                            refine_seed=0, schematic=False)
    assert not [x for x in w
                if "do not reproduce the footprint pinout" in str(x.message)]
    sc = score_datasheet_intent(Path(res["files"]["pcb"]), bound, circuit,
                                part="tps546c23")
    assert (sc.placement_score or 0.0) < 0.75   # the pre-gate baseline layout


def test_flag_on_gate_fires_and_companions_reach_their_pins(tmp_path):
    """`strip_unreliable_side_hints=True` on the board that motivated the gate:
    the build emits the guard warning and the intent placement_score clears the
    hint-following ceiling (0.603 baseline; 0.828 measured with the gate)."""
    spec = json.loads(_SPEC.read_text())
    rec = library_recipe("tps546c23")
    circuit = parse_spec(spec, strict=True)
    bound = bind_recipe(circuit, rec)[0]
    with pytest.warns(UserWarning, match="do not reproduce the footprint pinout"):
        res = build_project(spec, tmp_path / "b", project_name="tps546c23",
                            place_board=True, layout_recipes=[rec],
                            refine_seed=0, strip_unreliable_side_hints=True, schematic=False)
    sc = score_datasheet_intent(Path(res["files"]["pcb"]), bound, circuit,
                                part="tps546c23")
    assert (sc.placement_score or 0.0) > 0.75, (
        f"placement_score {sc.placement_score} — companions did not fall back "
        f"to their pin edges (hint-following baseline is 0.603)")
