"""Density-driven back-side relocation policy (authoring.pcb.backside).

The ALGORITHM that decides — by CRITICALITY / priority, not by hand — which parts
may move to the board's back to free top-side routing channels for the critical
nets (design/auto_backside_density_scope_2026-06-23.md). These tests pin the
eligibility verdicts on the max38641 buck (the motivating board) and the
via-preservation count's monotonicity. Pure functions, no placer/router.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from kicad_mcp.authoring.pcb_writer import parse_spec        # noqa: E402
from kicad_mcp.authoring.recipes import bind_recipe, library_recipe  # noqa: E402
from kicad_mcp.authoring.pcb.backside import (                # noqa: E402
    classify_backside, select_backside_relocations, preservation_via_count,
)

CORPUS = Path(__file__).parent / "datasets/hand_authored_references"


def _max38641():
    import max38641_build as mod
    if hasattr(mod, "_register"):
        mod._register()
    spec = mod._spec() if hasattr(mod, "_spec") else mod.spec()
    circ = parse_spec(spec, strict=True)
    bound = bind_recipe(circ, library_recipe("max38641"))[0]
    return circ, bound


def test_classifier_keeps_critical_parts_top():
    """The IC, inductor, hot-loop input decap, and output caps must NOT relocate —
    their loop/short-path is the whole point of staying top-side beside the IC."""
    circ, bound = _max38641()
    cls = classify_backside([bound], circ)
    # U1 IC, L1 inductor, C1 input decap, C2/C3 output caps stay top.
    for ref in ("U1", "L1", "C1", "C2", "C3"):
        assert ref in cls and not cls[ref].eligible, \
            f"{ref} should be critical: {cls.get(ref)}"
    assert "inductor" in cls["L1"].reason
    assert cls["U1"].criticality > cls["C1"].criticality  # IC most critical


def test_classifier_relocates_noncritical_resistors():
    """The config/strap resistors (RSEL select, EN pull-up) carry ~no current and
    need no short trace — they are the eligible parts, even though one (RSEL) is a
    keepout victim (a DC strap; moving it to the back only *increases* its SW
    isolation). R2 is not even a recipe companion — eligibility is inferred from
    the ref prefix when the recipe doesn't cover a part."""
    circ, bound = _max38641()
    cls = classify_backside([bound], circ)
    for ref in ("R1", "R2"):
        assert cls[ref].eligible, f"{ref} should be eligible: {cls[ref]}"
    sel = select_backside_relocations([bound], circ)
    assert set(sel) == {"R1", "R2"}, sel
    # ordered least-critical-first, deterministic
    assert sel == sorted(sel, key=lambda r: (cls[r].criticality, r))


def test_select_respects_max_parts_budget():
    circ, bound = _max38641()
    assert len(select_backside_relocations([bound], circ, max_parts=1)) == 1
    assert select_backside_relocations([bound], circ, max_parts=0) == []


def test_sensitive_net_blocks_relocation():
    """A resistor on an AC-sensitive net (FB/SET/SENSE) stays top — a layer hop +
    via stub adds pickup. Synthesised by renaming a resistor's net to FB."""
    from dataclasses import replace
    circ, bound = _max38641()
    # rename the RSEL net to FB on the circuit so R1 now sits on a sensitive node.
    new_nets = []
    for n in circ.nets:
        new_nets.append(replace(n, name="FB") if n.name == "RSEL" else n)
    circ2 = replace(circ, nets=new_nets)
    cls = classify_backside([bound], circ2)
    assert not cls["R1"].eligible and "sensitive" in cls["R1"].reason.lower()


def test_preservation_via_count_monotonic():
    """Signal/strap → 1 via; current-bearing → ceil(I / per-via ampacity), floored
    at 2, non-decreasing in current (the user's 'multiple vias to preserve trace
    thickness')."""
    assert preservation_via_count(None) == 1
    assert preservation_via_count(0.0) == 1
    assert preservation_via_count(0.35) == 2          # small current → floor 2
    assert preservation_via_count(3.2) == 4           # 3.2 A @1A/via → 4
    seq = [preservation_via_count(i * 0.5) for i in range(1, 8)]
    assert seq == sorted(seq), seq                    # monotonic non-decreasing


# --- output-cap clustering (the inductor-orientation lever) -------------------
#
# cluster_output_caps places a buck's VOUT caps at the INDUCTOR output node (a
# local SW->L->VOUT->Cout chain) instead of the IC VOUT (sense) pin, so VOUT does
# not have to cross the board (design/inductor_orientation_result_2026-06-24.md).

def _max38641_outcap_dists(cluster):
    import tempfile, json
    from kicad_mcp.authoring import build_project
    from kicad_mcp import sexpr
    from kicad_mcp.analysis.pdn import _parse_pads
    import math
    import max38641_build as mod
    if hasattr(mod, "_register"):
        mod._register()
    spec = mod._spec() if hasattr(mod, "_spec") else mod.spec()
    lib = getattr(mod, "LIB_SYMBOLS", None)
    LIBDIR = Path(__file__).parent.parent / ("../packages/silkroute-layout/src/"
                                             "silkroute/layout/authoring/recipes/library")
    rec = json.loads((LIBDIR / "max38641.json").read_text())
    with tempfile.TemporaryDirectory() as td:
        res = build_project(spec, Path(td) / "f", project_name="max38641",
                            place_board=True, layout_recipes=[rec],
                            extra_lib_symbols=lib, refine_seed=0,
                            cluster_output_caps=cluster)
        pads = _parse_pads(sexpr.load(Path(res["files"]["pcb"])))
    lv = pads[("L1", "2")].world_at          # inductor VOUT pad
    uv = pads[("U1", "5")].world_at          # IC VOUT (sense) pin
    d = lambda a, b: math.hypot(a[0] - b[0], a[1] - b[1])
    # nearest output-cap VOUT pad distance to inductor vs to IC pin
    cap_to_ind = min(d(pads[(c, "1")].world_at, lv) for c in ("C2", "C3"))
    cap_to_ic = min(d(pads[(c, "1")].world_at, uv) for c in ("C2", "C3"))
    return cap_to_ind, cap_to_ic


def test_cluster_output_caps_groups_at_inductor():
    """With the flag ON the output caps sit at the INDUCTOR output (a local node);
    OFF they sit by the IC VOUT pin (the across-the-board default)."""
    on_ind, on_ic = _max38641_outcap_dists(True)
    off_ind, off_ic = _max38641_outcap_dists(False)
    assert on_ind < on_ic, (on_ind, on_ic)        # ON: caps hug the inductor
    assert on_ind < off_ind - 2.0, (on_ind, off_ind)  # ON pulls them much closer
    assert off_ic < off_ind, (off_ic, off_ind)    # OFF: caps by the IC pin
