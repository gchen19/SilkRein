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


def test_output_cap_min_anchor_grades_to_the_inductor_when_nearer(tmp_path):
    """On at least one placement seed an output cap lands nearer the inductor than
    the IC sense pin; the grader must then report the (smaller) inductor distance
    for it — proving the min-anchor re-anchor, not the old IC-only anchor."""
    spec = json.loads(_SPEC.read_text())
    rec = library_recipe("tps546c23")
    circuit = parse_spec(spec, strict=True)
    bound = bind_recipe(circuit, rec)[0]
    inds = [c.ref for c in bound.companions if c.role == "inductor"]
    assert inds, "tps546c23 recipe must bind an inductor"

    import re
    checked = False
    for seed in range(6):
        # cluster_output_caps tucks the VOUT caps at the inductor output (the gallery
        # buck route plan) — the placement that strands them far from the IC pin.
        res = build_project(spec, tmp_path / f"s{seed}", project_name="tps546c23",
                            place_board=True, layout_recipes=[rec], refine_seed=seed,
                            cluster_output_caps=True, schematic=False)
        pcb = Path(res["files"]["pcb"])
        pads = _parse_pads(sexpr.load(pcb))
        sc = score_datasheet_intent(pcb, bound, circuit, part="tps546c23")
        prox = next((c for c in sc.checks
                     if c.archetype == "proximity" and c.applicable), None)
        if prox is None:
            continue
        for c in bound.companions:
            if c.role != "output" or not c.ic_pin:
                continue
            li = next((x for x in inds if _ref_pad_on_net(circuit, c.net, x)), None)
            if li is None:
                continue
            cpad = pads.get((c.ref, str(_ref_pad_on_net(circuit, c.net, c.ref))))
            icpad = pads.get((bound.ic_ref, str(c.ic_pin)))
            ipad = pads.get((li, str(_ref_pad_on_net(circuit, c.net, li))))
            if not (cpad and icpad and ipad):
                continue
            d_ic = _dist(cpad.world_at, icpad.world_at)
            d_ind = _dist(cpad.world_at, ipad.world_at)
            m = re.search(rf"\b{c.ref}:([\d.]+)", prox.detail)
            if d_ind < d_ic - 1.0 and m:        # rescued cap, and it's an offender
                reported = float(m.group(1))
                assert abs(reported - d_ind) < abs(reported - d_ic), (
                    f"{c.ref} graded to the IC pin ({d_ic:.1f}), not the nearer "
                    f"inductor ({d_ind:.1f}); reported {reported:.1f}")
                checked = True
    if not checked:
        pytest.skip("no rescued output-cap offender across seeds (placement-dependent)")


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
