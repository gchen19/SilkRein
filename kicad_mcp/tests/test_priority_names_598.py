"""#598 — a wrong name for a priority is met with the right one.

In the first paid runs of the part-choice eval two agents of two asked triage to rank on
``unit_price``. They were told that the field is unknown and no more, left the priority out, and
got the dearer part first without a word on why."""
from __future__ import annotations

import pytest
from silkrein.parts.footprints.compare.surface import compare_parts
from silkrein.parts.footprints.triage import triage_parts


def _said(res: dict) -> str:
    return " ".join(w for w in res.get("warnings", []) if "no priorities were given" in w)


SPEC = {"part_class": "ldo", "build": {"boards": 500, "qty_per_board": 1},
        "constraints": [{"field": "output_current", "op": ">=", "value": 500, "unit": "mA"}]}


def _ldo(mpn: str, amps: str, price: float | None) -> dict:
    return {"mpn": mpn, "manufacturer": "X", "quantity_available": 9000, "unit_price": price,
            "currency": "USD", "lifecycle": "Active", "parameters": {"Current - Output": amps}}


DEAR, CHEAP = _ldo("DEAR", "1.5A", 0.47), _ldo("CHEAP", "1A", 0.19)


@pytest.mark.parametrize(("name", "meant"), [
    ("unit_price", "price"), ("cost", "price"), ("cost_per_board", "price"),
    ("Unit Price", "price"),
    ("lowest_price", "price"), ("price_at_500", "price"), ("in_stock", "stock"),
    ("quantity_available", "stock"), ("availability", "stock"), ("package_size", "package"),
    ("lifecycle_status", "lifecycle"), ("dropout", "dropout_voltage"),
    ("output_curent", "output_current")])
def test_the_name_meant_is_given(name, meant):
    for res in (triage_parts({**SPEC, "priorities": [name]}, [DEAR, CHEAP]),
                triage_parts(SPEC, [DEAR, CHEAP], ranking="weighted", weights={name: 1})):
        assert res["ok"] is False
        assert res["did_you_mean"] == {name: meant}
        assert f"Did you mean {meant}?" in res["error"]
        assert res["unknown_fields"] == [name]
        assert "output_current" in res["vocabulary"]["fields"]


@pytest.mark.parametrize("name", ["bogus", "colour", "priceless", "stockholm"])
def test_nothing_is_guessed_for_a_name_like_no_field(name):
    res = triage_parts({**SPEC, "priorities": [name]}, [DEAR])
    assert res["ok"] is False
    assert "did_you_mean" not in res
    assert "(fields: package, stock, price, lifecycle, " in res["error"]


def test_weights_with_the_wrong_mode_are_still_told_so():
    res = triage_parts(SPEC, [DEAR], weights={"unit_price": 1})
    assert res["error"] == "weights apply only to ranking='weighted' or 'pareto'"


def test_a_field_as_a_key_of_the_spec_is_sent_to_the_constraints():
    res = triage_parts({**SPEC, "junction_temperature": {"op": "<=", "value": 125}}, [DEAR])
    assert "unknown key(s) junction_temperature" in res["error"]
    assert '"field": "junction_temperature"' in res["error"]
    res = triage_parts({**SPEC, "colour": 1}, [DEAR])
    assert "constraints, [" not in res["error"]


def test_a_default_order_that_puts_the_dearer_part_first_says_so():
    res = triage_parts(SPEC, [CHEAP, DEAR])
    assert res["best"]["mpn"] == "DEAR"
    assert "CHEAP costs less than DEAR" in _said(res)
    assert 'priorities ["price"]' in _said(res)
    res = triage_parts({**SPEC, "priorities": ["price"]}, [CHEAP, DEAR])
    assert res["best"]["mpn"] == "CHEAP"
    assert not _said(res)


@pytest.mark.parametrize(("parts", "why"), [
    ([_ldo("A", "1.5A", 0.19), _ldo("B", "1A", 0.47)], "the first is the cheapest too"),
    ([_ldo("A", "1.5A", 0.47)], "one part"), ([], "none"),
    ([_ldo("A", "1.5A", 0.47), _ldo("B", "0.1A", 0.05)], "the cheaper one fails"),
    ([_ldo("A", "1.5A", None), _ldo("B", "1A", 0.19)], "no price to compare"),
    ([_ldo("A", "1.5A", 0.47), _ldo("B", "1A", None)], "no price to compare"),
])
def test_there_is_no_such_warning(parts, why):
    assert not _said(triage_parts(SPEC, parts)), why


def test_compare_parts_hands_the_hint_on(tmp_path):
    res = compare_parts({**SPEC, "priorities": ["unit_price"]}, [DEAR, CHEAP], out_dir=tmp_path)
    assert res["ok"] is False
    assert "Did you mean price?" in res["error"]
    assert "CHEAP costs less than DEAR" in _said(compare_parts(SPEC, [DEAR, CHEAP]))
