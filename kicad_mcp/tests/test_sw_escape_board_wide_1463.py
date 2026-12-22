"""SR-1463 — the SW escape's clearance guard must see the whole board, not one part.

`generate_sw_escape` stamps fixed copper from the IC's wide SW pad to the
inductor before routing. SR-1487 gave it a clearance rule, because the version
before it had none and stamped whatever its "bias away from the nearest pad"
heuristic produced. But that rule's obstacle set came from
``FOOTPRINT_CATALOG[ic.footprint]["pads"]`` — the IC's own land and nothing else
— and the run *terminates on the inductor*, so the inductor's OTHER pad is the
single obstacle it is most likely to cross.

On tps546c23's pre-route board it crossed exactly that: the stub ran the length
of L1 and through its VOUT pad, for two `shorting_items` and two
`solder_mask_bridge` errors — produced by the function whose stated job is to
refuse that. Measured on the merge-base, on the UNCORRECTED land, so it is
neither latent nor a side effect of the land fix in the same issue.

It read as innocent because the instrument that measured it split pad-shorts
from track-shorts with ``"Track" in violation["description"]``, and the DRC
JSON's `description` is only ``"Items shorting two nets (nets A and B)"`` — the
item kind lives in ``items[*].description``. It reported ``TRACK shorts: 0`` no
matter what the board did. Classify on the items and the same board at the same
commit reports two.

## Why the reproducer here is a REPLAY and not a fixture board

The crossing needs the inductor in a particular pose: on the checked-in
`good_placement_wip` L1 lies horizontally 17 mm north of where the placer puts
it, and the guard refuses that board with or without the fix. A test asserting
"it refuses tps546c23" would therefore have passed before the fix — a silent
gate. The board that reproduces it comes out of a ~1 h `build_project`.

So the geometry is tested where it lives: `_clear_escape_route` is called for
real on a real board, its arguments are captured, and the predicate is replayed
against them with and without an obstacle on its own output. That runs in
milliseconds and cannot go vacuous, because the no-obstacle arm asserts a run
exists before the obstacle arm asserts it is refused.
"""
from __future__ import annotations

import json
import sys
from itertools import pairwise
from pathlib import Path

import pytest
from silkroute.core.analysis.pdn_parse import pad_rect_of

import kicad_mcp
from kicad_mcp import sexpr
from kicad_mcp.analysis.pdn import _parse_pads
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe,
    generate_sw_escape,
    hot_loop,
    hot_loop_escape,
    library_recipe,
)
from tests.conftest import seeded_footprints

sys.path.insert(0, str(Path(__file__).parent))

FX = Path(kicad_mcp.__file__).parent.parent / "tests/datasets/hand_authored_references"


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    """Restore the RWL0009A catalog entry ``_tps61235()`` seeds once this module is
    done. #445 gave its sibling modules this fixture and missed this one: run before
    ``test_switcher_keepout_corpus_327`` in one worker, it moved that corpus's
    tps61235 hash (hosted CI, PR #545, shard 18/20; the same on main)."""
    with seeded_footprints("RWL0009A"):
        yield


def _bind(name: str, board: str):
    spec = json.loads((FX / name / "spec.json").read_text())
    circuit = parse_spec(spec)
    bound = bind_recipe(circuit, library_recipe(name))[0]
    return bound, circuit, FX / name / board


def _tps61235():
    """The wide-SW-pad boost this function was written for (its docstring's
    Fig-39 topology) — the one checked-in board that produces a run."""
    import test_sw_inner_layer as _t6

    _t6._register()
    return _bind("tps61235", "good_placement.kicad_pcb")


def _capture(bound, circuit, pcb):
    """Run the real thing, keeping the arguments the guard was called with."""
    seen: dict = {}
    # SR-1685: ``generate_sw_escape`` lives in ``hot_loop_escape`` now and looks the guard
    # up THERE. Rebinding it on the ``hot_loop`` façade is no longer in the call path —
    # the ``assert seen`` below is what caught that, rather than a vacuous pass.
    real = hot_loop_escape._clear_escape_route

    def spy(*a, **kw):
        seen["args"], seen["kwargs"] = a, dict(kw)
        return real(*a, **kw)

    hot_loop_escape._clear_escape_route = spy
    try:
        out = generate_sw_escape(bound, circuit, pcb)
    finally:
        hot_loop_escape._clear_escape_route = real
    assert seen, "the guard was never reached — the fixture stopped exercising it"
    return out, seen


def _segment_box(a, b, width_mm):
    half = width_mm / 2
    return (min(a[0], b[0]) - half, min(a[1], b[1]) - half,
            max(a[0], b[0]) + half, max(a[1], b[1]) + half)


def _overlaps(box, other):
    return (box[0] < other[2] and other[0] < box[2]
            and box[1] < other[3] and other[1] < box[3])


def _foreign_pad_boxes(pcb: Path, circuit, sw_net: str):
    """World-frame AABBs of every pad NOT on the SW net, keyed by (ref, num).

    The pad's own angle orients it — absolute in a board file (SR-3442). This
    used the FOOTPRINT's rotation, which is the same thing for our emitter and
    wrong for a library pad drawn at 90° inside its footprint (SR-3460)."""
    doc = sexpr.load(pcb)
    pad_net = {(r, str(pd)): n.name for n in circuit.nets for (r, pd) in n.nodes}
    out = {}
    for (ref, num), pad in _parse_pads(doc).items():
        if pad_net.get((ref, str(num))) == sw_net:
            continue
        w, h = pad.size_mm or (0.0, 0.0)
        if not (w and h):
            continue
        out[(ref, str(num))] = pad_rect_of(pad).aabb()
    return out


# --- the predicate ----------------------------------------------------------

def test_an_obstacle_on_the_runs_own_path_refuses_that_run():
    """THE gate. Replay the guard against the arguments it really got, once with
    no board obstacles and once with a pad sitting on the run it just returned.

    The first arm asserts a run exists, so the second arm cannot pass by the
    predicate simply failing for an unrelated reason — which is how a guard test
    goes quiet.
    """
    bound, circuit, pcb = _tps61235()
    _out, seen = _capture(bound, circuit, pcb)
    args, kwargs = seen["args"], seen["kwargs"]

    kwargs["board_obst"] = ()
    run = hot_loop._clear_escape_route(*args, **kwargs)
    assert run, "no run without obstacles — the fixture no longer exercises this"

    a, b = run[0], run[1]
    mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    blocker = (mid[0] - 0.3, mid[1] - 0.3, mid[0] + 0.3, mid[1] + 0.3)

    kwargs["board_obst"] = [(mid[0], mid[1], 0.3, 0.3)]
    blocked = hot_loop._clear_escape_route(*args, **kwargs)
    assert blocked is None or not any(
        _overlaps(_segment_box(p, q, kwargs["width_mm"]), blocker)
        for p, q in pairwise(blocked)), (
        "a pad sitting on the run must refuse it or route around it; the guard "
        "ignored board_obst")


def test_the_guard_is_handed_the_other_footprints_pads():
    """The obstacle set must actually contain non-IC copper.

    Checking only that a run comes back clean would pass a guard that was handed
    an empty list on a board with nothing in the way. This asserts the
    INFORMATION arrives — every foreign-net pad of every other footprint, in the
    world frame — which is the thing SR-1463 changed.
    """
    bound, circuit, pcb = _tps61235()
    _out, seen = _capture(bound, circuit, pcb)
    obst = seen["kwargs"]["board_obst"]
    assert obst, "board_obst is empty — the guard is back to IC pads only"

    ind = next(bc for bc in bound.companions
               if bc.net_role == "SW" and bc.role == "inductor")
    pads = _parse_pads(sexpr.load(pcb))
    pad_net = {(r, str(p)): n.name for n in circuit.nets for (r, p) in n.nodes}
    others = [pads[(r, n)] for (r, n) in pads
              if r == ind.ref and pad_net.get((r, n)) != ind.net]
    assert others, f"expected {ind.ref} to have a pad off the SW net"
    for pad in others:
        assert any(abs(cx - pad.world_at[0]) < 1e-6 and abs(cy - pad.world_at[1]) < 1e-6
                   for (cx, cy, _hx, _hy) in obst), (
            f"{ind.ref} pad at {pad.world_at} is not in the obstacle set — the "
            f"inductor the run TERMINATES on is exactly what must be visible")


# --- and it still does its job ---------------------------------------------

def test_a_legitimate_escape_still_resolves_and_clears_every_foreign_pad():
    """The other half, and the one that keeps the fix honest.

    A guard that refused everything would satisfy every assertion above and
    delete the feature — `generate_sw_escape` exists because a 0.4 mm SW trace
    cannot escape a fine-pitch package between its neighbours, and the boards
    that need it must still get it. tps61235 must still get its run, and now
    that the guard can see them, that run must clear every foreign pad on the
    board rather than merely the IC's.
    """
    bound, circuit, pcb = _tps61235()
    sw = generate_sw_escape(bound, circuit, pcb)
    assert len(sw) == 1, "the wide-SW-pad boost must still get its escape"

    run = sw[0]
    for (ref, num), box in _foreign_pad_boxes(pcb, circuit, run.net).items():
        for a, b in pairwise(run.points):
            assert not _overlaps(_segment_box(a, b, run.width_mm), box), (
                f"stamped SW escape overlaps {ref} pad {num} — the guard let "
                f"through the very thing it exists to refuse")


def test_the_overlap_probe_can_actually_fail():
    """The detector's own control: `_overlaps` + `_segment_box` carry every
    assertion above, and a broken pair would make this file green on a shorting
    board."""
    seg = _segment_box((0.0, 0.0), (10.0, 0.0), 0.4)
    assert _overlaps(seg, (5.0, -0.1, 5.5, 0.1))
    assert not _overlaps(seg, (5.0, 1.0, 5.5, 2.0))
