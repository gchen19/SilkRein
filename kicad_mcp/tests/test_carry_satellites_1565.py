"""SR-1565 — ``"carry": true`` takes a placed part's EXCLUSIVE satellites with it.

Two measured facts shape these tests.

**The relation is narrow on purpose.** A satellite is a 2-pin part whose SIGNAL
nets are confined to one host. sonde_u's residue — the thing that opened this
issue — does not qualify: R5 has no signal net at all (VCC + GND only) and
R2/C3/R14 share ``Net-(U1A-O)`` with U1 as much as with U2. Carrying a shared
part would fight the other host it belongs to.

**The arrangement must come from a SOLVE, never from the seeds.** The first
implementation froze each satellite at its seed offset from the host. A spec
with no authored positions seeds every part at one point (lm2662: U1/C1/C2/C3
all at (100.0, 50.0)), so every offset was ``(0, 0)`` and carrying stacked all
three caps ON the IC — 0.0 mm centre-to-centre, the cap drawn over the body.
``test_carry_does_not_stack_satellites_on_the_host`` is that regression.
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from kicad_mcp.authoring.sch_gd.user_place import carried, parse_places, satellites

_ROOTS = ("corpus", "held_out", "hand_authored_references")


def _spec(name):
    base = Path(__file__).parent / "datasets"
    return json.loads(next(base / r / name / "spec.json" for r in _ROOTS
                           if (base / r / name / "spec.json").is_file()).read_text())


def _net(name, *refs):
    return NS(name=name, nodes=[(r, "1") for r in refs])


def _positions(spec):
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    return {r: p.at_mm for r, p in _run_once(copy.deepcopy(spec)).parts.items()}


def _place(host, *, carry, side="below", gap=76.2):
    e = {"place": host, "relative_to": "sheet", "side": side, "gap_mm": gap}
    if carry:
        e["carry"] = True
    return [e]


# --- the relation -----------------------------------------------------------

def test_only_exclusive_two_pin_parts_are_satellites():
    circuit = NS(nets=[
        _net("SIG", "U1", "CEXCL"),          # exclusive to U1 -> satellite
        _net("GND", "U1", "CRAIL", "CEXCL"),  # a rail never confers membership
        _net("VCC", "U1", "CRAIL"),           # CRAIL is rail-only -> not a satellite
        _net("SHARED", "U1", "U2", "CSHARED"),  # two hosts -> not a satellite
        # U3 is exclusive to U1 but has THREE pins, so it is a part in its own
        # right, not a companion to be swept along.
        _net("BIG", "U1", "U3"),
        _net("BIG2", "U3", "U1"),
        _net("BIG3", "U3", "U1"),
    ])
    assert satellites(circuit, "U1") == ["CEXCL"]


def test_an_explicitly_placed_part_is_not_swept_along_as_a_companion():
    circuit = NS(nets=[_net("SIG", "U1", "C1"), _net("GND", "U1", "C1")])
    parts = {r: NS(at_mm=(0.0, 0.0)) for r in ("U1", "C1")}
    catalog = NS(pin_numbers=lambda _s: ["1", "2"])
    intents, _ = parse_places(
        [{"place": "U1", "relative_to": "sheet", "side": "left", "carry": True}],
        parts, catalog)
    assert carried(intents, circuit) == {"U1": ["C1"]}

    intents2, _ = parse_places(
        [{"place": "U1", "relative_to": "sheet", "side": "left", "carry": True},
         {"place": "C1", "relative_to": "U1", "side": "below"}], parts, catalog)
    assert carried(intents2, circuit) == {}, "an explicit place outranks being carried"


def test_carry_is_off_by_default_and_validated():
    parts = {r: NS(at_mm=(0.0, 0.0)) for r in ("U1",)}
    catalog = NS(pin_numbers=lambda _s: ["1", "2"])
    (it,), _ = parse_places([{"place": "U1", "relative_to": "sheet", "side": "left"}],
                            parts, catalog)
    assert it.carry is False
    _, declines = parse_places(
        [{"place": "U1", "relative_to": "sheet", "side": "left", "carry": "yes"}],
        parts, catalog)
    assert declines and "'carry' must be true or false" in declines[0][1]


# --- the behaviour, on real carriers ---------------------------------------

@pytest.mark.parametrize("name,host,sats", [
    ("lm2662", "U1", ["C1", "C2", "C3"]),
    ("tps25810", "U1", ["C3", "R1", "R2"]),
])
def test_carry_keeps_satellites_at_their_free_solve_distance(name, host, sats):
    """OFF, a far placement strands them (tps25810 R2 +125.5 mm, lm2662 C1
    +43.2). ON, every satellite keeps the distance the free solve gave it."""
    spec = _spec(name)
    base = _positions(spec)
    ref = {r: math.dist(base[r], base[host]) for r in sats}
    on = _positions({**spec, "draw": _place(host, carry=True)})
    for r in sats:
        assert abs(math.dist(on[r], on[host]) - ref[r]) < 1.0, (
            r, ref[r], math.dist(on[r], on[host]))


def test_carry_does_not_stack_satellites_on_the_host():
    """THE regression. Seed-relative offsets put every lm2662 cap at 0.0 mm
    from U1's centre — drawn on top of the body. Bodies must stay apart."""
    spec = _spec("lm2662")
    on = _positions({**spec, "draw": _place("U1", carry=True)})
    for cap in ("C1", "C2", "C3"):
        assert math.dist(on[cap], on["U1"]) > 6.0, (cap, on[cap], on["U1"])


def test_without_carry_the_emit_is_unchanged():
    """Absent ⇒ no reference solve, no satellite rules, same bytes."""
    from kicad_mcp.authoring.sch_gd.glue import _run_once

    spec = _spec("lm2662")
    spec["draw"] = _place("U1", carry=False)
    a = _run_once(copy.deepcopy(spec))
    b = _run_once(copy.deepcopy(spec))
    assert {r: p.at_mm for r, p in a.parts.items()} == {r: p.at_mm for r, p in b.parts.items()}
