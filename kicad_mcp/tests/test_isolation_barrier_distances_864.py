"""#864 — a barrier part is held to the distances and the voltage its pair needs.

``isolation_rating.creepage_mm`` / ``clearance_mm`` were parsed and never compared,
and a rating in volts peak was compared as a bare number with a requirement in volts
r.m.s. MAINS / SELV at 2xMOPP, 250 V r.m.s. needs 8 mm creepage and 5 mm clearance.
"""
import asyncio
import copy
import json

import pytest

from kicad_mcp.authoring import build_project, parse_spec
from kicad_mcp.authoring.isolation import check_isolation_topology
from kicad_mcp.authoring.isolation_rules import check_isolation


def _spec(pair=None, **rating):
    base = {"type": "optocoupler", "insulation": "2xMOPP", "working_voltage_v": 250,
            "working_voltage_basis": "rms", "creepage_mm": 8.0, "clearance_mm": 5.0,
            "sides": [["1", "2"], ["3", "4"]]}
    rating = {k: v for k, v in {**base, **rating}.items() if v is not None}
    pair = {"domain_a": "MAINS", "domain_b": "SELV", "working_voltage_v": 250,
            "working_voltage_basis": "rms", "insulation": "2xMOPP", **(pair or {})}
    pair = {k: v for k, v in pair.items() if v is not None}
    return {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603", "isolation_domain": "MAINS"},
            {"ref": "R2", "value": "10k", "footprint": "0603", "isolation_domain": "SELV"},
            {"ref": "U1", "value": "OPTO", "footprint": "SOIC-8", "isolation_rating": rating}],
        "nets": [
            {"name": "ML", "nodes": [["R1", "1"], ["U1", "1"]]},
            {"name": "MN", "nodes": [["R1", "2"], ["U1", "2"]]},
            {"name": "SO", "nodes": [["U1", "3"], ["R2", "1"]]},
            {"name": "SG", "nodes": [["U1", "4"], ["R2", "2"]]}],
        "isolation": {"pairs": [pair]}}


def _check(spec):
    return check_isolation(parse_spec(copy.deepcopy(spec), strict=False))


def _of(got, kind):
    return [v for v in got["violations"] if v["type"] == kind]


# --- the package's distances ---------------------------------------------------


def test_a_barrier_that_covers_its_pair_is_clean():
    got = _check(_spec())
    assert got["ok"] is True and got["violations"] == []
    [crossing] = got["crossings"]
    assert crossing["ok"] is True
    assert (crossing["required"]["creepage_mm"], crossing["required"]["clearance_mm"]) == (8, 5)
    assert crossing["required"]["standard"] == "iec60601-1"


@pytest.mark.parametrize(("field", "stated", "needed"), [
    ("creepage_mm", 1.0, 8.0), ("creepage_mm", 7.99, 8.0), ("clearance_mm", 1.0, 5.0),
])
def test_a_short_package_distance_is_an_error(field, stated, needed):
    got = _check(_spec(**{field: stated}))
    assert got["ok"] is False and got["crossings"][0]["ok"] is False
    [v] = _of(got, "barrier_under_rated")
    assert v["severity"] == "error" and v["short_of"] == [field]
    assert v["rating"][field] == stated and v["required"][field] == needed
    name = field.removesuffix("_mm")
    assert f"states {name} {stated:g} mm" in v["detail"]
    assert f"needs {needed:g} mm (2xMOPP, 250 V rms, iec60601-1)" in v["detail"]


def test_both_short_distances_are_in_one_error():
    [v] = _of(_check(_spec(creepage_mm=1.0, clearance_mm=1.0)), "barrier_under_rated")
    assert v["short_of"] == ["creepage_mm", "clearance_mm"]


@pytest.mark.parametrize("missing", [
    ("creepage_mm",), ("clearance_mm",), ("creepage_mm", "clearance_mm")])
def test_a_distance_nobody_stated_is_a_warning_naming_the_field(missing):
    got = _check(_spec(**dict.fromkeys(missing)))
    assert got["ok"] is True
    [v] = got["violations"]
    assert v["type"] == "barrier_spacing_not_stated" and v["severity"] == "warning"
    assert v["fields"] == list(missing) and all(f in v["detail"] for f in missing)


def test_one_missing_distance_does_not_hide_the_other_being_short():
    got = _check(_spec(creepage_mm=1.0, clearance_mm=None))
    assert got["ok"] is False
    assert _of(got, "barrier_under_rated")[0]["short_of"] == ["creepage_mm"]
    assert _of(got, "barrier_spacing_not_stated")[0]["fields"] == ["clearance_mm"]


def test_a_pair_the_tables_do_not_cover_is_said_to_be_not_compared():
    """400 V is above the sourced band: no distance to hold the part to, and that is
    not a pass."""
    got = _check(_spec({"working_voltage_v": 400}, working_voltage_v=400))
    [v] = _of(got, "barrier_spacing_not_compared")
    assert v["severity"] == "warning" and "exceeds the highest sourced" in v["detail"]
    assert got["crossings"][0]["required"]["creepage_mm"] is None


def test_functional_insulation_asks_for_no_distance():
    got = _check(_spec({"insulation": "functional"}, creepage_mm=0.2, clearance_mm=None))
    assert got["ok"] is True and got["violations"] == []


def test_the_core_check_alone_says_it_compared_no_distance():
    """The tables live in a package core may not import; without them the check must
    not look like it held the part to one."""
    got = check_isolation_topology(parse_spec(_spec(creepage_mm=1.0), strict=False))
    assert _of(got, "barrier_spacing_not_compared")


# --- r.m.s., peak and d.c. -------------------------------------------------------


@pytest.mark.parametrize(("rating", "need", "covers"), [
    ((250, "peak"), (250, "rms"), False),      # 250 V r.m.s. is 353.6 V peak
    ((353, "peak"), (250, "rms"), False),
    ((354, "peak"), (250, "rms"), True),
    ((250, "rms"), (250, "peak"), True),
    ((250, "rms"), (353, "peak"), True),
    ((250, "rms"), (354, "peak"), False),
    ((250, "rms"), (250, "rms"), True),
    ((249, "rms"), (250, "rms"), False),
    ((250, "peak"), (250, "peak"), True),
    ((250, "dc"), (250, "rms"), False),        # the a.c. peak is above it
    ((354, "dc"), (250, "rms"), True),
    ((250, "rms"), (250, "dc"), True),
    ((250, "rms"), (300, "dc"), False),        # 300 V d.c. is 300 V r.m.s.
    ((250, "peak"), (250, "dc"), False),       # 177 V r.m.s.
])
def test_both_voltages_are_compared_on_one_basis(rating, need, covers):
    got = _check(_spec({"working_voltage_v": need[0], "working_voltage_basis": need[1]},
                       working_voltage_v=rating[0], working_voltage_basis=rating[1]))
    under = _of(got, "barrier_under_rated")
    assert got["ok"] is covers and got["crossings"][0]["ok"] is covers
    assert bool(under) is not covers
    if under:
        assert under[0]["short_of"] == ["working_voltage_v"]
        assert f"{rating[0]} V {rating[1]}" in under[0]["detail"]
        assert f"{need[0]} V {need[1]}" in under[0]["detail"]


def test_a_converted_voltage_that_covers_keeps_its_note():
    """sqrt(2) is right for a sine only, so the conversion is said."""
    got = _check(_spec(working_voltage_v=1414, working_voltage_basis="peak"))
    assert got["ok"] is True
    [v] = got["violations"]
    assert v["type"] == "barrier_voltage_basis_mismatch" and v["severity"] == "warning"
    assert "sine" in v["detail"]


@pytest.mark.parametrize(("rating", "need", "said"), [
    ((250, None), (250, "rms"), True),         # 250 V peak would not cover
    ((354, None), (250, "rms"), False),        # covers however it is read
    ((250, None), (250, None), True),
])
def test_an_undeclared_basis_that_could_change_the_answer_is_said(rating, need, said):
    got = _check(_spec({"working_voltage_v": need[0], "working_voltage_basis": need[1]},
                       working_voltage_v=rating[0], working_voltage_basis=rating[1]))
    assert got["ok"] is True
    assert bool(_of(got, "barrier_voltage_basis_undeclared")) is said


# --- where it is used -------------------------------------------------------------


def test_the_tool_and_the_build_use_the_distances(tmp_path):
    from kicad_mcp.server import mcp
    out = asyncio.run(mcp.call_tool("check_isolation_topology_tool",
                                    {"spec": _spec(creepage_mm=1.0, clearance_mm=1.0)}))
    got = json.loads((out[0] if isinstance(out, tuple) else out)[0].text)
    assert got["ok"] is False
    assert _of(got, "barrier_under_rated")
    with pytest.raises(ValueError, match="states creepage 1 mm"):
        build_project(_spec(creepage_mm=1.0), tmp_path, project_name="iso",
                      strict_footprints=False)
    assert not list(tmp_path.glob("*.kicad_pcb"))


def test_the_design_review_row_uses_the_distances():
    from types import SimpleNamespace

    from silkrein.server import design_review_rows as rows
    spec = _spec(creepage_mm=1.0)
    row = rows.isolation_topology(
        SimpleNamespace(spec=spec, circuit=lambda: parse_spec(spec, strict=False)))
    assert row["status"] == "findings", row
