"""SR-627 — no schematic coordinate may carry pins of more than one net.

The cheapest possible statement of "the emitted sheet does not short anything":
if two pins on DIFFERENT nets resolve to the same point, KiCad bonds them, and
the emitted schematic is wired differently from the spec it was given — silently,
with ERC clean.

This is deliberately a *geometry* assertion, not a netlist one. The existing
netlist-equivalence gates catch the same defects, but only after building a full
partition (and, on the kicad-cli tier, after shelling out); on the corpus that
surfaced as an opaque `13 -> 5` partition diff 67 minutes into a CI run. This
runs in well under a second per fixture and names the exact coordinate and the
exact two pins, which is what makes it actionable.

It catches BOTH known ways to arrive at a coincident pin, which is the point —
they look identical downstream but have unrelated fixes:

  * SAME pad claimed by two nets — the spec itself declares the short, and the
    emitter is faithful. `tps546c23` (`U1.29` on VIN and AVIN) and `tps546c25`
    (`R4.2` on GOSNS and GND). That is SR-582: parse_spec should refuse it.

  * DIFFERENT pads at one point — our own doing. `ltm4644` is a FOUR-unit symbol
    (a quad regulator, one unit per channel) and `_assign_extra_units` draws the
    extra units COINCIDENT with the primary, while `catalog.pin_local` is
    unit-blind. Units that are congruent functional channels reuse the same local
    pin coordinates by design, so collapsing them onto one placement stacks 14
    groups of pins and fuses GND + VIN1-4 + VOUT1-4 into one 72-pin node.

The failure message reports which of the two it is, so a future red is triaged
from the message alone rather than by re-deriving it.
"""
from __future__ import annotations

import collections

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
from kicad_mcp.authoring.sch_gd.verification.netlist import _q, pin_world_position
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)

ALL_FIXTURES = gh.list_fixtures()


def _collisions(fx: str):
    """[(coord, [(net, ref, pad), ...]), ...] for coords carrying >1 net."""
    spec = gh.load_spec(fx)
    res = cached_run_once(spec, {})
    circuit = parse_spec(spec, strict=False)
    at: dict = collections.defaultdict(list)
    for net in circuit.nets:
        for ref, pad in net.nodes:
            part = res.parts.get(ref)
            if part is None:
                continue
            try:
                w = pin_world_position(part, str(pad), res.catalog)
            except Exception:
                continue
            at[_q(w)].append((net.name, str(ref), str(pad)))
    return [(k, v) for k, v in sorted(at.items())
            if len({n for n, _, _ in v}) > 1]


@pytest.mark.parametrize("fx", ALL_FIXTURES)
def test_no_coordinate_carries_two_nets(fx):
    bad = _collisions(fx)
    if not bad:
        return

    same_pad, distinct_pad = [], []
    for coord, entries in bad:
        (same_pad if len({(r, p) for _, r, p in entries}) == 1
         else distinct_pad).append((coord, entries))

    lines = [
        (f"{fx}: {len(bad)} coordinate(s) carry pins of more than one net "
         f"— the emitted schematic shorts them.")
    ]
    if same_pad:
        lines.append(
            f"\n  {len(same_pad)} x SAME pad claimed by two nets — a SPEC "
            f"defect (SR-582), not an emit defect. parse_spec accepted a pad "
            f"declared on two nets; fix the spec, not the emitter:")
        for coord, e in same_pad[:5]:
            lines.append(f"     @{coord}: " + ", ".join(f"{n}/{r}.{p}" for n, r, p in e))
    if distinct_pad:
        lines.append(
            f"\n  {len(distinct_pad)} x DIFFERENT pads at one point — an EMIT "
            f"defect (SR-627). Prime suspect: a multi-unit symbol whose extra "
            f"units are drawn COINCIDENT (_assign_extra_units) while "
            f"catalog.pin_local is unit-blind, so units that reuse local pin "
            f"coordinates collapse onto each other:")
        for coord, e in distinct_pad[:5]:
            lines.append(f"     @{coord}: " + ", ".join(f"{n}/{r}.{p}" for n, r, p in e))

    pytest.fail("\n".join(lines))
