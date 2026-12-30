"""A buck OUTPUT cap is graded for proximity to the INDUCTOR output node, not the
IC VOUT *sense* pin it merely shares the net with.

The datasheet rule is "place the output capacitor close to the inductor". A
multi-rail integrated buck (tps546c23) tucks its output caps at the inductor's
VOUT pad — physically correct, but ~11-16 mm from the IC's VOUT sense pin. Before
the re-anchor, ``score_datasheet_intent`` graded those caps to the IC sense pin
(the ``bc.ic_pin`` branch), reading a phantom proximity miss. The grader now
anchors an output-node cap (a cap whose net ALSO carries the inductor) to
whichever of {IC pin, inductor output} it is actually near (min) — so a correct
inductor-output tuck scores, and a cap genuinely at the IC pin is unchanged.
"""
import json
import math
import re
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.analysis.pdn import _parse_pads
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe, library_recipe, score_datasheet_intent)
from kicad_mcp.authoring.recipes.datasheet_intent import _ref_pad_on_net

_SPEC = (Path(__file__).parent
         / "datasets/hand_authored_references/tps546c23/spec.json")


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _output_caps(pcb, circuit, bound):
    """``{ref: (mm to the IC's VOUT pin, mm to the inductor's VOUT pad)}`` for the output caps,
    measured on the board file."""
    pads = _parse_pads(sexpr.load(pcb))
    ind = next(c.ref for c in bound.companions if c.role == "inductor")
    dists = {}
    for c in bound.companions:
        if c.role == "output" and c.ic_pin:
            cap = pads[c.ref, str(_ref_pad_on_net(circuit, c.net, c.ref))].world_at
            out = pads[ind, str(_ref_pad_on_net(circuit, c.net, ind))].world_at
            dists[c.ref] = (_dist(cap, pads[bound.ic_ref, str(c.ic_pin)].world_at),
                            _dist(cap, out))
    return dists


def _too_far(pcb, circuit, bound, check="proximity"):
    """``{ref: mm}`` for the parts ``check`` calls too far. It names no others."""
    score = score_datasheet_intent(pcb, bound, circuit, part="tps546c23")
    found = next(c for c in score.checks if c.archetype == check and c.applicable)
    return {ref: float(mm) for ref, mm in re.findall(r"(\w+):([\d.]+)[>/]", found.detail)}


def test_output_cap_is_graded_to_the_nearer_of_inductor_and_ic_pin(tmp_path):
    """Every part has a fixed place here, so no placer decides whether this checks anything.
    C3 is off the inductor and C4 is off the IC's VOUT pin, each too far to pass, so the
    grader prints the distance it used for both."""
    spec = json.loads(_SPEC.read_text())
    fixed = {"U1": (100, 100), "L1": (130, 100), "C3": (145, 100), "C4": (85, 100)}
    others = [p for p in spec["parts"] if p["ref"] not in fixed]
    fixed |= {p["ref"]: (60 + 10 * i, 140) for i, p in enumerate(others)}
    for part in spec["parts"]:
        part["pcb_at_mm"] = fixed[part["ref"]]
    circuit = parse_spec(spec, strict=True)
    bound = bind_recipe(circuit, library_recipe("tps546c23"))[0]
    pcb = Path(build_project(spec, tmp_path, project_name="tps546c23", place_board=False,
                             schematic=False)["files"]["pcb"])

    dists, graded = _output_caps(pcb, circuit, bound), _too_far(pcb, circuit, bound)
    c3_ic, c3_ind = dists["C3"]
    c4_ic, c4_ind = dists["C4"]
    assert c3_ind + 5 < c3_ic and c4_ic + 5 < c4_ind, dists     # the layout is what it claims
    assert graded["C3"] == pytest.approx(c3_ind, abs=0.06)
    assert graded["C4"] == pytest.approx(c4_ic, abs=0.06)


def test_output_caps_resnap_to_settled_inductor_on_integrated_buck(tmp_path):
    """The cascade chains the VOUT output caps tight at the inductor, but the
    soft-anchored inductor drifts during legalize/refine and STRANDS the frozen caps
    (measured 8-14 mm off the output node). The post-settle re-snap (cluster path, no
    half-bridge) re-chains them to the inductor's final position — every output cap
    ends within a couple cap-bodies of the inductor's VOUT pad."""
    spec = json.loads(_SPEC.read_text())
    rec = library_recipe("tps546c23")
    circuit = parse_spec(spec, strict=True)
    bound = bind_recipe(circuit, rec)[0]
    inds = [c.ref for c in bound.companions if c.role == "inductor"]
    assert inds

    res = build_project(spec, tmp_path / "b", project_name="tps546c23",
                        place_board=True, layout_recipes=[rec], refine_seed=5,
                        cluster_output_caps=True, schematic=False)
    pads = _parse_pads(sexpr.load(Path(res["files"]["pcb"])))

    seen = False
    for c in bound.companions:
        if c.role != "output":
            continue
        li = next((x for x in inds if _ref_pad_on_net(circuit, c.net, x)), None)
        if li is None:
            continue
        cpad = pads.get((c.ref, str(_ref_pad_on_net(circuit, c.net, c.ref))))
        ipad = pads.get((li, str(_ref_pad_on_net(circuit, c.net, li))))
        if not (cpad and ipad):
            continue
        seen = True
        d = _dist(cpad.world_at, ipad.world_at)
        # tight to the output node — well under the ~8-14 mm strand the re-snap fixes
        # (an in-line chain of a few caps grows by one cap body per rank).
        assert d < 7.0, f"{c.ref} stranded {d:.1f} mm from the inductor output (re-snap failed)"
    assert seen, "expected output caps on the inductor net"

    # Far from the IC pin and tight at the inductor is a correct layout, so the grader has
    # nothing to say about these caps. Graded to the IC pin alone, both would be too far.
    # "compactness" also needs the right part: its target comes from that part's outline.
    pcb = Path(res["files"]["pcb"])
    dists = _output_caps(pcb, circuit, bound)
    assert dists and all(ic > 10 for ic, _ in dists.values()), dists
    for check in ("proximity", "compactness"):
        assert not dists.keys() & _too_far(pcb, circuit, bound, check).keys(), check
