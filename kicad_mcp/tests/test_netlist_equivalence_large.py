"""SR-801 — netlist equivalence for the LARGE corpus fixtures (47 / 68 / 115 parts).

Companion to ``test_netlist_equivalence.py``, split into its own file for two
reasons:

* **Cost.** A single fixed-combo emit is MEASURED at 133.9 s (47 p), 479.3 s
  (68 p) and 1897.1 s (115 p) — cost goes ~N^3.0 over this range, steeper than
  the N^2.4 fitted below 68 parts. The whole file is therefore behind
  ``@pytest.mark.slow`` and never runs in a routine tier. ``--dist=loadfile``
  (what the nightly-heavy ``slow-regression`` job uses) pins a file to ONE xdist
  worker, so keeping these out of the 99-fixture file stops them from serialising
  behind that file's own auto-select sweep.
* **Tier.** ``golden.list_fixtures()`` excludes ``_tier: large`` by default, so
  the fixtures are invisible to every other whole-corpus enumerator. This file is
  the one place that opts in, via ``list_fixtures("large")``.

Why these fixtures exist at all: the rest of the corpus tops out at 34 parts
against a SR-708 size-gate ceiling of 30, which left SR-708 slice 3 ("validate a
raised ceiling against larger fixtures") with nothing to validate against and
SR-710's criterion 3 unfinalisable. See ``kicad_mcp/scripts/gen_solar_charger_fixtures.py``.

⚠ These run the FIXED-COMBO (``_run_once``) path — which is what production
actually does at this size today, because the SR-708 size gate fires on all three
and switches the lever selector off. The auto-select path is deliberately NOT
gated here: at a selection multiplier of x14 (measured @ 8 parts and rising with
lever-richness) a selected 115-part pass is a >=7 h run. When SR-708 slice 3 lands
a budgeted mode, that is where the selected tier belongs.

All three were netlist-GREEN on both tiers when recorded (2026-08-02) — the
first time sch_gd has been observed reproducing a spec's net partition at
whole-board (115-part) scale.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.verification import netlist as N
from kicad_mcp.authoring.sch_gd.verification.golden import list_fixtures, load_spec

_OUT = Path(__file__).resolve().parent / "_work_netlist_large"

LARGE = list_fixtures("large")

# Part counts are asserted, not assumed: these fixtures are generated from
# solar_charger, and a donor edit that quietly changed the size would otherwise
# turn the whole point of the file (scale) into a lie.
EXPECTED_PARTS = {
    "solar_mcu_display": 47,
    "solar_charger_pd": 68,
    "solar_charger_full": 115,
}


def test_large_tier_is_populated():
    """The large tier must not silently empty out (a rename or a dropped
    ``_tier`` key would leave every test below trivially passing on zero
    parametrisations)."""
    assert sorted(LARGE) == sorted(EXPECTED_PARTS), (
        f"large tier is {sorted(LARGE)}, expected {sorted(EXPECTED_PARTS)}; "
        "regenerate with kicad_mcp/scripts/gen_solar_charger_fixtures.py")


@pytest.mark.parametrize("name", sorted(EXPECTED_PARTS))
def test_large_fixture_size(name):
    """Cheap (no emit): the fixture is still the size that makes it 'large'."""
    spec = load_spec(name)
    assert len(spec["parts"]) == EXPECTED_PARTS[name]
    assert len(spec["parts"]) > 34, (
        "the whole point of these fixtures is to exceed the corpus's previous "
        "34-part ceiling")


@pytest.mark.parametrize("name", sorted(EXPECTED_PARTS))
def test_large_fixture_nets_reference_present_parts(name):
    """Cheap (no emit): no net node may name a part the fixture does not carry.

    A dangling node would make the netlist gates below compare the emit against
    a partition it could never reproduce — the failure would look like an
    emitter bug rather than a broken fixture."""
    spec = load_spec(name)
    refs = {p["ref"] for p in spec["parts"]}
    dangling = sorted({r for n in spec["nets"] for r, _ in n["nodes"]} - refs)
    assert not dangling, f"{name}: net nodes reference absent parts {dangling}"


@pytest.mark.slow
@pytest.mark.parametrize("name", sorted(EXPECTED_PARTS))
def test_large_netlist_equiv_kicadcli(name):
    """The authoritative gate: kicad-cli's netlist of the emitted sheet equals the
    spec's net partition, at 47 / 68 / 115 parts.

    This is criterion 3 of epic SR-710 expressed as a test. SR-796 measured it by
    hand on the two solar_charger sheets; this keeps it measured."""
    spec = load_spec(name)
    # SR-2124: over the size gate ``run_on_spec`` ships this single pass WITH the
    # own-member-body repair (the ship frame); gate what ships.
    run = _run_once(spec, _ship_member_body_repair=True)
    nl, meta = N.emitted_netlist_kicadcli(run, _OUT, name, with_pro=True)
    assert meta["raw_net_count"] > 0, f"{name}: kicad-cli returned 0 nets ({meta})"
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, f"{name}: kicad-cli netlist != spec partition\n{json.dumps(diff, indent=2)}"
