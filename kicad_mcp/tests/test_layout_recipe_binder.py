"""Phase 17 D1 — recipe schema + binder, against the bq25622_charger fixture.

The binder is pure deterministic graph matching (no board, no oracle), so these
are exact-value assertions. The fixture is the simplified BQ25622 charger
(decouple caps on VBUS/PMID/SYS/REGN, no SW/BAT/BTST net) — which makes it the
ideal case for proving graceful degradation: the SW/BAT/BTST recipe elements must
report *unresolved with a reason*, never raise.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.recipes import (
    RecipeSchemaError,
    bind_recipe,
    library_recipe,
    load_recipe,
)

FIXTURE = (Path(__file__).parent / "datasets/hand_authored_references"
           / "bq25622_charger/spec.json")


def _fixture_spec() -> dict:
    return json.loads(FIXTURE.read_text())


def _bq() -> "object":
    return library_recipe("bq25622")


# --- schema ----------------------------------------------------------------


def test_library_recipe_loads():
    r = _bq()
    assert r.part_match.value_regex == "BQ2562[02]"
    assert r.pin_map["PMID"] == "17"
    assert {c.net_role for c in r.companions} >= {"PMID", "VBUS", "SYS", "REGN"}
    assert r.keepout and r.keepout.aggressor == "SW"


def test_schema_rejects_missing_part_match():
    with pytest.raises(RecipeSchemaError):
        load_recipe({"companions": [{"net_role": "PMID"}]})


def test_schema_rejects_empty_part_match():
    with pytest.raises(RecipeSchemaError):
        load_recipe({"part_match": {}})


# --- binding the fixture ---------------------------------------------------


def test_binds_exactly_one_ic():
    binds = bind_recipe(_fixture_spec(), _bq())
    assert len(binds) == 1
    assert binds[0].ic_ref == "U1"
    assert "BQ25622" in binds[0].ic_value


def test_roles_resolve_to_expected_nets():
    b = bind_recipe(_fixture_spec(), _bq())[0]
    assert b.net_for_role["PMID"] == "PMID"
    assert b.net_for_role["VBUS"] == "VBUS"
    assert b.net_for_role["SYS"] == "SYS"
    assert b.net_for_role["REGN"] == "REGN"
    # PGND has no pin and no net literally named PGND → ground-alias fallback.
    assert b.net_for_role["PGND"] == "GND"


def test_companions_resolve_to_fixture_caps():
    b = bind_recipe(_fixture_spec(), _bq())[0]
    by_role: dict[str, set[str]] = {}
    for bc in b.companions:
        by_role.setdefault(bc.net_role, set()).add(bc.ref)
    assert by_role["VBUS"] == {"C1", "C2"}   # two decaps fan out
    assert by_role["PMID"] == {"C3"}
    assert by_role["SYS"] == {"C4"}
    assert by_role["REGN"] == {"C5"}


def test_companion_carries_anchor_pin():
    # Every bound companion knows the IC pad it should be placed near (D2 input).
    b = bind_recipe(_fixture_spec(), _bq())[0]
    pmid = next(bc for bc in b.companions if bc.net_role == "PMID")
    assert pmid.ic_ref == "U1"
    assert pmid.ic_pin == "17"
    assert pmid.gnd_stitch is True


def test_hot_loop_resolves_with_ground_alias():
    b = bind_recipe(_fixture_spec(), _bq())[0]
    assert b.hot_loop_nets == ["VBUS", "PMID", "GND"]


def test_pours_resolve_present_nets_and_flag_absent():
    b = bind_recipe(_fixture_spec(), _bq())[0]
    poured = {ps.net_role: net for ps, net in b.pours}
    assert poured["PGND"] == "GND"
    # Route-flow fix 2026-06-16: SYS is now a POST-route local_power_pour island,
    # not a build-time pour, so it no longer appears in b.pours.
    assert "SYS" not in poured
    assert "SYS" in _bq().local_power_pours
    assert "SW" not in poured                  # no SW net on the fixture
    assert any(u.kind == "pour" and u.role == "SW" for u in b.unresolved)


def test_missing_nets_degrade_gracefully():
    b = bind_recipe(_fixture_spec(), _bq())[0]
    unresolved_roles = {u.role for u in b.unresolved}
    assert {"SW", "BAT", "BTST"} <= unresolved_roles
    # keepout aggressor SW is unresolved ⇒ no keepout pair, but it didn't raise.
    assert b.keepout_nets is None
    # every unresolved entry carries a human reason.
    assert all(u.reason for u in b.unresolved)


def test_no_false_conflict_warnings_on_fixture():
    # pin_map and the role-named nets agree everywhere on this fixture.
    b = bind_recipe(_fixture_spec(), _bq())[0]
    assert b.warnings == []


# --- dual-resolution behaviour --------------------------------------------


def _synth_spec(ic_value: str = "BQ25622") -> dict:
    """Minimal catalog-valid spec: one IC + two caps on two distinct nets."""
    return {
        "parts": [
            {"ref": "U9", "value": ic_value, "footprint": "QFN-20"},
            {"ref": "C9", "value": "1uF", "footprint": "0402"},
            {"ref": "C8", "value": "1uF", "footprint": "0402"},
        ],
        "nets": [
            {"name": "RAILA", "nodes": [["U9", "5"], ["C9", "1"]]},
            {"name": "PMID", "nodes": [["U9", "6"], ["C8", "1"]]},
            {"name": "GND", "nodes": [["U9", "15"], ["C9", "2"], ["C8", "2"]]},
        ],
    }


def test_pin_map_name_conflict_warns_and_prefers_pin_map():
    # pin_map says PMID is on pin 5 (→ net RAILA), but a net is *also* named
    # PMID (on pin 6). The binder must keep the pin_map answer and warn.
    recipe = load_recipe({
        "part_match": {"value_regex": "BQ25622"},
        "pin_map": {"PMID": "5"},
        "companions": [{"net_role": "PMID", "role": "decouple"}],
    })
    b = bind_recipe(_synth_spec(), recipe)[0]
    assert b.net_for_role["PMID"] == "RAILA"          # pin_map wins
    assert b.companions[0].ref == "C9"                # the cap on RAILA
    assert any("pin_map" in w and "PMID" in w for w in b.warnings)


def test_name_only_binding_without_pin_map():
    # No pin_map at all → resolution falls back to role-named nets.
    recipe = load_recipe({
        "part_match": {"value_regex": "BQ25622"},
        "companions": [{"net_role": "PMID", "role": "decouple"}],
    })
    b = bind_recipe(_synth_spec(), recipe)[0]
    assert b.net_for_role["PMID"] == "PMID"
    assert b.companions[0].ref == "C8"
    assert b.warnings == []


def test_no_match_returns_empty():
    recipe = load_recipe({"part_match": {"value_regex": "TPS61235"}})
    assert bind_recipe(_fixture_spec(), recipe) == []


def test_footprint_regex_narrows_match():
    recipe = load_recipe({
        "part_match": {"value_regex": "BQ25622", "footprint_regex": "QFN"},
    })
    assert len(bind_recipe(_synth_spec(), recipe)) == 1
    recipe_no = load_recipe({
        "part_match": {"value_regex": "BQ25622", "footprint_regex": "SOIC"},
    })
    assert bind_recipe(_synth_spec(), recipe_no) == []
