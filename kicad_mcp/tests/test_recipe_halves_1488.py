"""SR-1488 — every LayoutRecipe field is classified, and a split arm still binds.

The census (SR-1362) scores a recipe as ONE number, which hides that its two
levers earn differently — adp5052 is placement −8.9 % but raw +16.5 %. Splitting
needs a classification that cannot silently go stale as levers are added, so the
guard is the same shape as SR-766's intent matrix: diff the DECLARED map against
the live dataclass.
"""
from __future__ import annotations

import dataclasses

import pytest

from kicad_mcp.authoring.recipes import halves as H
from kicad_mcp.authoring.recipes.schema import LayoutRecipe


def _declared() -> set[str]:
    return {f.name for f in dataclasses.fields(LayoutRecipe)}


def test_every_field_is_classified():
    """Fails the day a lever is added — which is the point. A census arm built
    from an incomplete map would quietly credit the wrong half."""
    missing = _declared() - set(H.RECIPE_HALVES)
    assert missing == set(), (
        f"unclassified LayoutRecipe field(s): {sorted(missing)}. Add them to "
        f"RECIPE_HALVES with the consumer that reads them (SR-1488).")


def test_the_map_has_no_fields_the_dataclass_dropped():
    stale = set(H.RECIPE_HALVES) - _declared()
    assert stale == set(), f"RECIPE_HALVES names removed field(s): {sorted(stale)}"


@pytest.mark.parametrize("kind", ["placement", "copper", "both", "identity"])
def test_each_kind_is_used(kind):
    """A classification with an empty bucket is a classification that has not
    been thought about."""
    assert any(v == kind for v in H.RECIPE_HALVES.values()), (
        f"no field classified {kind!r}")


def test_conditional_is_not_marked_unconsumed():
    """The near-miss this module documents: `conditional` appears only in
    schema.py to a field-name grep, but datasheet_intent.py reads it through
    getattr. Classifying it 'identity' (or dropping it) would have been wrong."""
    assert H.classify("conditional") == "both"


def test_an_unknown_field_raises_with_guidance():
    with pytest.raises(KeyError, match="no entry in RECIPE_HALVES"):
        H.classify("a_lever_added_tomorrow")


def test_both_fields_ride_in_BOTH_arms():
    """`hot_loop` is read by placement_suite AND stitching. If an arm dropped
    it, the census would attribute its whole margin to the other half."""
    both = [f for f, k in H.RECIPE_HALVES.items() if k == "both"]
    assert both, "no BOTH fields — see the module note before 'simplifying' this"
    for f in both:
        assert f in H.fields_for("placement")
        assert f in H.fields_for("copper")


def test_split_clears_the_other_half_and_keeps_identity():
    r = LayoutRecipe.from_dict({
        "name": "t", "part_match": {"value_regex": "^X$"},
        "pin_map": {"VIN": "1"},
        "companions": [{"net_role": "VIN", "role": "bulk", "max_dist_mm": 2.0}],
        "pours": [{"net_role": "GND", "layer": "B.Cu"}],
        "hot_loop": ["VIN", "GND"],
    })
    place = H.split_recipe(r, "placement")
    copper = H.split_recipe(r, "copper")

    assert place.companions and not place.pours
    assert copper.pours and not copper.companions
    # identity + BOTH survive on both sides
    for arm in (place, copper):
        assert arm.name == "t"
        assert arm.pin_map == {"VIN": "1"}
        assert arm.hot_loop == ["VIN", "GND"]


def test_a_split_arm_is_a_real_recipe():
    """Not a census-only shape: the arm must bind through the ordinary path."""
    from kicad_mcp.authoring.pcb.spec_parse import parse_spec
    from kicad_mcp.authoring.recipes import bind_recipe

    r = LayoutRecipe.from_dict({
        "name": "t", "part_match": {"value_regex": "^TOY$"},
        "pin_map": {"VIN": "1", "GND": "2"},
        "companions": [{"net_role": "VIN", "role": "bulk", "max_dist_mm": 2.0}],
        "pours": [{"net_role": "GND", "layer": "B.Cu"}],
    })
    spec = {"board": {"layers": 2},
            "parts": [{"ref": "U1", "value": "TOY", "footprint": "SOIC-8"},
                      {"ref": "C1", "value": "10uF", "footprint": "0805"}],
            "nets": [{"name": "VIN", "nodes": [["U1", "1"], ["C1", "1"]]},
                     {"name": "GND", "nodes": [["U1", "2"], ["C1", "2"]]}]}
    circ = parse_spec(spec)
    for half in H.HALVES:
        bound = bind_recipe(circ, H.split_recipe(r, half))
        assert bound, f"{half} arm did not bind"
