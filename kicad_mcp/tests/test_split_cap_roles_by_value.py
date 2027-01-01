"""SR-1226 — ``split_cap_roles_by_value``: a rail with a bulk/output spec AND a decouple
spec partitions its caps by capacitance instead of binding every cap to the first spec.

Opt-in (recipe flag). Off, the binder is byte-for-byte the old behaviour: both specs
see both caps and the compiler's first-spec-wins dedup binds them to one."""
from __future__ import annotations

from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from kicad_mcp.authoring.recipes import bind_recipe
from kicad_mcp.authoring.recipes.schema import LayoutRecipe


def _spec(c1="10uF", c7="100nF"):
    return {
        "board": {"layers": 2},
        "parts": [
            {"ref": "U1", "value": "TOYBUCK", "footprint": "SOIC-8"},
            {"ref": "C1", "value": c1, "footprint": "0805"},
            {"ref": "C7", "value": c7, "footprint": "0603"},
            {"ref": "C2", "value": "22uF", "footprint": "0805"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "1"], ["C1", "1"], ["C7", "1"]]},
            {"name": "VOUT", "nodes": [["U1", "8"], ["C2", "1"]]},
            {"name": "GND", "nodes": [["U1", "3"], ["C1", "2"], ["C7", "2"], ["C2", "2"]]},
        ],
    }


def _recipe(split: bool):
    return LayoutRecipe.from_dict({
        "name": "t", "part_match": {"value_regex": "^TOYBUCK$"},
        "pin_map": {"VIN": "1", "GND": "3", "VOUT": "8"},
        "companions": [
            {"net_role": "VIN", "role": "bulk", "max_dist_mm": 2.0, "order": 0},
            {"net_role": "VIN", "role": "decouple", "max_dist_mm": 1.0, "order": 1},
            {"net_role": "VOUT", "role": "output", "max_dist_mm": 2.0},
        ],
        "split_cap_roles_by_value": split,
    })


def _vin_bindings(spec, split):
    b = bind_recipe(parse_spec(spec), _recipe(split))[0]
    return sorted((bc.role, bc.ref) for bc in b.companions if bc.net_role == "VIN"), b


def test_off_is_the_old_fan_to_all():
    got, _ = _vin_bindings(_spec(), split=False)
    assert got == [("bulk", "C1"), ("bulk", "C7"), ("decouple", "C1"), ("decouple", "C7")]


def test_on_partitions_by_capacitance():
    got, b = _vin_bindings(_spec(), split=True)
    assert got == [("bulk", "C1"), ("decouple", "C7")]
    assert not any("split_cap_roles_by_value" in w for w in b.warnings)
    # the single-role rail is untouched
    assert [(bc.role, bc.ref) for bc in b.companions if bc.net_role == "VOUT"] == [("output", "C2")]


def test_rkm_values_parse_and_order():
    got, _ = _vin_bindings(_spec(c1="4u7", c7="100n"), split=True)
    assert got == [("bulk", "C1"), ("decouple", "C7")]


def test_tie_or_unparseable_falls_back_with_a_warning():
    for c1, c7 in (("10uF", "10uF"), ("10uF", "DNP")):
        got, b = _vin_bindings(_spec(c1=c1, c7=c7), split=True)
        assert got == [("bulk", "C1"), ("bulk", "C7"), ("decouple", "C1"), ("decouple", "C7")]
        assert any("split_cap_roles_by_value skipped" in w for w in b.warnings), b.warnings


def test_a_rating_behind_the_value_is_no_obstacle():
    """#1261: ``10uF 50V`` was read as no capacitance, and the rail was left unsplit."""
    for c1, c7 in (("10uF 50V", "100nF 50V X7R"), ("10uF/25V", "100nF")):
        got, b = _vin_bindings(_spec(c1=c1, c7=c7), split=True)
        assert got == [("bulk", "C1"), ("decouple", "C7")] and not b.warnings


def _three_on_vin(c1, c2, c7):
    spec = _spec(c1=c1, c7=c7)
    spec["parts"][3]["value"] = c2
    spec["nets"][0]["nodes"].append(["C2", "1"])
    del spec["nets"][1]["nodes"][1]
    return spec


def test_two_bulk_capacitors_of_one_value_are_no_tie():
    got, b = _vin_bindings(_three_on_vin("10uF", "10uF", "100nF"), split=True)
    assert got == [("bulk", "C1"), ("bulk", "C2"), ("decouple", "C7")]
    assert not [w for w in b.warnings if "skipped" in w]
    # nothing says which of two equal small ones belongs at the pin
    got, b = _vin_bindings(_three_on_vin("10uF", "100nF", "100nF"), split=True)
    assert len(got) == 6 and [w for w in b.warnings if "skipped" in w]


#: Library recipes that deliberately enrol the flag, and why. SR-1436: this used
#: to assert that NONE did, which was a snapshot of the state when SR-1226 landed
#: rather than an invariant — two recipes have since been ADDED with it already
#: set, and the guard fired correctly on a change that was, for one of them,
#: intended. An allow-list keeps what the guard was actually for: a third
#: recipe cannot enrol it silently.
#:
#: ⚠ The flag is not decorative on either. It bites only on a net carrying more
#: than one companion role, and both of these have `VIN roles=[bulk, decouple]`
#: — so it changes how VIN's caps bind, and it can fall back to fan-to-all with
#: a warning on a value tie or an unparseable value
#: (`test_tie_or_unparseable_falls_back_with_a_warning`).
_DECLARED_OPT_INS = {
    # `c121a237` (SR-1232 / PR SR-1270). Justified in the commit: the acceptance
    # names "(+ split_cap_roles_by_value)" with placement_mean 0.820.
    "TPS62130 3-A step-down converter",
    # `5908cc2f` (SR-1312 / PR SR-1329). ⚠ NO recorded rationale — the flag is not
    # mentioned in the commit, and its VIN pair is exactly the shape the flag
    # partitions. Declared here so the gate is honest about what is enrolled,
    # NOT because it has been adjudicated; SR-1436 carries that question.
    "TLV757P 1-A LDO (DBV / SOT-23-5)",
    # #1261: its first VIN spec took every capacitor in the order of the refs, so the 100 uF
    # one sat at the pin and the 220 nF one up to 16 mm away. SNVSAN3F 10.1 and Fig 10-2 put
    # the small one (CHF) at VIN and PGND. Measured in test_recipe_on_the_board_1169.
    "LMR33630 synchronous buck (HSOIC PowerPAD)",
}


def test_only_the_declared_library_recipes_opt_in():
    """A recipe may enrol the flag; it may not do so unnoticed.

    The original assertion ("no library recipe opts in") could only ever be
    true once. This one still fails on an undeclared enrolment — which is the
    thing worth catching — while letting a reviewed one through.
    """
    from kicad_mcp.authoring.recipes.schema import library_recipes
    opted = {r.name for r in library_recipes() if r.split_cap_roles_by_value}
    assert opted == _DECLARED_OPT_INS, (
        f"undeclared: {sorted(opted - _DECLARED_OPT_INS)}; "
        f"declared but no longer opting in: "
        f"{sorted(_DECLARED_OPT_INS - opted)}. Add it to _DECLARED_OPT_INS "
        f"with the commit that enrolled it and the measurement that justifies "
        f"it — the flag rebinds any net carrying >1 companion role.")


def test_the_declared_opt_ins_are_actually_reached_by_the_flag():
    """A declaration that names an inert recipe would be noise. Both of these
    have a multi-role net, so the flag really does change their binding —
    which is why enrolling one is a decision rather than a formality."""
    from kicad_mcp.authoring.recipes.schema import library_recipes
    for r in library_recipes():
        if r.name not in _DECLARED_OPT_INS:
            continue
        roles_by_net: dict[str, set[str]] = {}
        for c in r.companions:
            roles_by_net.setdefault(c.net_role, set()).add(c.role)
        assert any(len(v) > 1 for v in roles_by_net.values()), (
            f"{r.name} enrols split_cap_roles_by_value but has no net with "
            f"more than one companion role, so the flag cannot bite: "
            f"{ {k: sorted(v) for k, v in roles_by_net.items()} }")
