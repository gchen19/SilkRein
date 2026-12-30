"""A buck's hot-loop INPUT (VIN) caps are re-seated tight against the IC's VIN pin
after placement settles — the input-side analogue of the output-cap re-snap.

The VIN input caps bind to the IC VIN pin, but the legalize/refine sweeps drift
them off it (measured tps546c23: C1 ended 8.2 mm, C2 6.7 mm from VIN pin 21, vs a
2.5 mm budget — they columned off the crowded 40-pin edge ring). The post-settle
input-cap re-snap (cluster path, no half-bridge) re-clusters them at the IC's VIN
pin, leaning toward each cap's recipe ``side_hint`` octant so a side-graded
multi-rail board keeps them on its datasheet edge. Gated on ``cluster_output_caps``
⇒ the gold corpus stays byte-identical.
"""
import json
import math
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.analysis.pdn import _parse_pads
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import bind_recipe, library_recipe
from kicad_mcp.authoring.recipes.datasheet_intent import _ref_pad_on_net

_SPEC = (Path(__file__).parent
         / "datasets/hand_authored_references/tps546c23/spec.json")


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _vin_caps(bound):
    """Hot-loop input caps: caps on a hot-loop net (VIN) that anchor to an IC pin."""
    hot = set(bound.hot_loop_nets)
    return [c for c in bound.companions
            if c.net in hot and c.ref.startswith("C") and c.ic_pin]


def test_input_caps_resnap_tight_to_vin_pin_on_integrated_buck(tmp_path):
    """The input caps drift to 6.7-8.2 mm off the VIN pin during legalize/refine.
    The re-snap re-clusters them — every input cap ends within a couple cap-bodies
    of the IC VIN pin (well under the strand it fixes).

    SR-1522: on the corrected LQFN-40_RVF land (SR-1463) the board re-basined, the FB/RT
    divider column filled the corridor along the VIN pin's edge normal, and the
    re-snap, which searched only that direction with the row centred on the pin,
    could seat the caps no nearer than 6.24 mm. Pin 21 is a CORNER pin, so the
    re-snap now also searches the other edge's normal and slides the row along
    the edge. It takes the closest feasible seat in whatever basin the board lands
    in (2.77/3.33 mm here). Board-only build: the schematic does not touch the
    board (SR-1728), and the full build cost ~14 min for the same number."""
    spec = json.loads(_SPEC.read_text())
    rec = library_recipe("tps546c23")
    circuit = parse_spec(spec, strict=True)
    bound = bind_recipe(circuit, rec)[0]
    caps = _vin_caps(bound)
    assert caps, "tps546c23 recipe must bind hot-loop input caps"

    res = build_project(spec, tmp_path / "b", project_name="tps546c23",
                        schematic=False, place_board=True, layout_recipes=[rec],
                        refine_seed=5, cluster_output_caps=True)
    _assert_input_caps_tight(res["files"]["pcb"], circuit, bound, caps)


def _assert_input_caps_tight(pcb, circuit, bound, caps, label=""):
    pads = _parse_pads(sexpr.load(Path(pcb)))
    seen = False
    for c in caps:
        cnum = _ref_pad_on_net(circuit, c.net, c.ref)
        cpad = pads.get((c.ref, str(cnum))) if cnum else None
        icpad = pads.get((bound.ic_ref, str(c.ic_pin)))
        if not (cpad and icpad):
            continue
        seen = True
        d = _dist(cpad.world_at, icpad.world_at)
        assert d < 5.0, (
            f"{label}{c.ref} stranded {d:.1f} mm from the VIN pin (re-snap failed)")
    assert seen, f"{label}expected hot-loop input caps anchored to the IC VIN pin"


def test_input_caps_tight_across_the_nuisance_ensemble(tmp_path):
    """SR-1522 + SR-1720: the same gate over the k=8 nuisance ensemble. Three spacing
    knobs a designer would call equivalent re-basin this board. Before the
    two-direction, sliding re-snap, 4 of 8 members stranded a cap at 5.2-6.7 mm
    (worst 6.72). After it, the worst member is 3.5 mm. A gate that holds on one
    placement says little about the next footprint fix, so every member must
    hold."""
    from kicad_mcp.authoring.recipes.place_nuisance import nuisance_members
    spec = json.loads(_SPEC.read_text())
    rec = library_recipe("tps546c23")
    circuit = parse_spec(spec, strict=True)
    bound = bind_recipe(circuit, rec)[0]
    caps = _vin_caps(bound)
    for i, m in enumerate(nuisance_members(8)):
        res = build_project(spec, tmp_path / f"n{i}", project_name="tps546c23",
                            schematic=False, place_board=True, layout_recipes=[rec],
                            refine_seed=5, cluster_output_caps=True,
                            placer_overrides=None if i == 0 else dict(m))
        _assert_input_caps_tight(res["files"]["pcb"], circuit, bound, caps,
                                 label=f"member {i} {m}: ")


def test_input_cap_resnap_is_drc_clean_no_cap_shorts(tmp_path):
    """The re-snap must not seat an input cap ON the IC body / exposed pad or atop a
    neighbour (the GOODHART the clearance guard closes: tps546c23's VIN pin is on the
    SE CORNER, so the recipe ``side_hint`` N pushed C1 onto U1's exposed pad and C2
    onto the BP cap — scorer up, DRC broken). Build the placed board and assert NO
    ``shorting_items``/``clearance`` violation names an input cap. The residual
    intra-U1 synthetic-footprint pad shorts (adjacent IC pads ~0.5 mm apart) are a
    land-pattern data issue, not placement, and are explicitly out of scope here."""
    from kicad_mcp.cli import KiCadCli

    spec = json.loads(_SPEC.read_text())
    rec = library_recipe("tps546c23")
    circuit = parse_spec(spec, strict=True)
    bound = bind_recipe(circuit, rec)[0]
    cap_refs = {c.ref for c in _vin_caps(bound)}
    assert cap_refs, "tps546c23 recipe must bind hot-loop input caps"

    res = build_project(spec, tmp_path / "b", project_name="tps546c23",
                        place_board=True, layout_recipes=[rec], refine_seed=5,
                        cluster_output_caps=True, schematic=False)
    rep = KiCadCli().drc(Path(res["files"]["pcb"]),
                         schematic_parity=False).report or {}
    offending = []
    for v in rep.get("violations", []):
        if v.get("type") not in ("shorting_items", "clearance"):
            continue
        descs = [i.get("description", "") for i in v.get("items", [])]
        if any(f"of {r} " in (d + " ") for r in cap_refs for d in descs):
            offending.append((v.get("type"), descs))
    assert not offending, (
        f"input cap involved in a DRC short/clearance (guard failed): {offending}")


def test_input_cap_resnap_off_without_cluster_flag(tmp_path):
    """Without ``cluster_output_caps`` the re-snap never runs ⇒ the gold-path build
    is unaffected (the input caps stay wherever the default cascade/legalize put
    them, which is the drifted position the re-snap exists to fix)."""
    spec = json.loads(_SPEC.read_text())
    rec = library_recipe("tps546c23")
    circuit = parse_spec(spec, strict=True)
    bound = bind_recipe(circuit, rec)[0]
    caps = _vin_caps(bound)

    res = build_project(spec, tmp_path / "b", project_name="tps546c23",
                        place_board=True, layout_recipes=[rec], refine_seed=5, schematic=False)
    pads = _parse_pads(sexpr.load(Path(res["files"]["pcb"])))
    # at least one input cap is NOT pulled tight (the drift the flag-on path fixes)
    dists = []
    for c in caps:
        cnum = _ref_pad_on_net(circuit, c.net, c.ref)
        cpad = pads.get((c.ref, str(cnum))) if cnum else None
        icpad = pads.get((bound.ic_ref, str(c.ic_pin)))
        if cpad and icpad:
            dists.append(_dist(cpad.world_at, icpad.world_at))
    assert dists, "expected input caps on the VIN net"
    assert max(dists) > 5.0, (
        "flag-off build unexpectedly tight — the re-snap may be leaking into the "
        "default/gold path")
