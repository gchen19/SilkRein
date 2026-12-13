"""SR-748 / SR-749 — isolation-domain spec primitives + the netlist topology checker.

Toy fixtures per concern (the fixture-per-concern convention): a two-domain
opto-coupled pair as the passing case, then one mutation per failure class —
a plain resistor bridging the barrier, an under-rated opto, a chain bridge no
single part exhibits, a net claimed by two domains.
"""
import pytest

from kicad_mcp.authoring import parse_spec
from kicad_mcp.authoring.isolation import (
    check_isolation_topology,
    insulation_covers,
)


def _spec(parts=None, nets=None, isolation=None):
    obj = {"parts": parts or [], "nets": nets or []}
    if isolation is not None:
        obj["isolation"] = isolation
    return obj


def _opto(ref="U1", insulation="1xMOOP", working_voltage_v=250,
          sides=None, **extra):
    rating = {
        "type": "optocoupler",
        "insulation": insulation,
        "working_voltage_v": working_voltage_v,
        "sides": sides if sides is not None else [["1", "2"], ["3", "4"]],
    }
    rating.update(extra)
    return {"ref": ref, "value": "TLP785", "footprint": "SOIC-8",
            "isolation_rating": rating}


def _r(ref, domain=None):
    p = {"ref": ref, "value": "10k", "footprint": "0402"}
    if domain is not None:
        p["isolation_domain"] = domain
    return p


def _two_domain_pair(pair=None, extra_parts=None, extra_nets=None):
    """R1 in PRI feeding the opto LED; opto detector feeding R2 in SEC."""
    parts = [_r("R1", "PRI"), _r("R2", "SEC"), _opto()]
    nets = [
        {"name": "PRI_DRV", "nodes": [["R1", "1"], ["U1", "1"]]},
        {"name": "PRI_RTN", "nodes": [["R1", "2"], ["U1", "2"]]},
        {"name": "SEC_OUT", "nodes": [["U1", "3"], ["R2", "1"]]},
        {"name": "SEC_RTN", "nodes": [["U1", "4"], ["R2", "2"]]},
    ]
    isolation = {"pairs": [pair if pair is not None else {
        "domain_a": "PRI", "domain_b": "SEC",
        "working_voltage_v": 250, "insulation": "1xMOOP",
    }]}
    return _spec(parts + (extra_parts or []), nets + (extra_nets or []),
                 isolation)


# --- byte-identical default -------------------------------------------------


def test_spec_without_isolation_parses_to_none_and_checker_stays_out():
    spec = parse_spec(_spec(
        [_r("R1")], [{"name": "N1", "nodes": [["R1", "1"]]}]))
    assert spec.isolation is None
    assert spec.parts[0].isolation_domain is None
    assert spec.parts[0].isolation_rating is None
    assert spec.nets[0].isolation_domain is None
    result = check_isolation_topology(spec)
    assert result == {"checked": False, "ok": True,
                      "reason": "no isolation domains declared in the spec"}


# --- parse-time validation (SR-748) -------------------------------------------


def test_pair_table_rejects_unknown_domain():
    obj = _spec([_r("R1", "PRI")], [], {"pairs": [{
        "domain_a": "PRI", "domain_b": "SEC",
        "working_voltage_v": 250, "insulation": "1xMOOP"}]})
    with pytest.raises(ValueError, match="names domain 'SEC'"):
        parse_spec(obj)


def test_pair_missing_insulation_is_refused():
    obj = _two_domain_pair()
    del obj["isolation"]["pairs"][0]["insulation"]
    with pytest.raises(ValueError, match="missing required field 'insulation'"):
        parse_spec(obj)


def test_pair_same_domain_is_refused():
    obj = _spec([_r("R1", "PRI")], [], {"pairs": [{
        "domain_a": "PRI", "domain_b": "PRI",
        "working_voltage_v": 250, "insulation": "1xMOOP"}]})
    with pytest.raises(ValueError, match="domain_a == domain_b"):
        parse_spec(obj)


def test_bad_insulation_level_is_refused():
    obj = _two_domain_pair()
    obj["isolation"]["pairs"][0]["insulation"] = "3xMOPP"
    with pytest.raises(ValueError, match="INSULATION_ENUM"):
        parse_spec(obj)


def test_barrier_sides_must_be_disjoint():
    obj = _spec([_opto(sides=[["1", "2"], ["2", "3"]])], [])
    with pytest.raises(ValueError, match="repeats pad"):
        parse_spec(obj)


def test_barrier_needs_at_least_two_sides():
    obj = _spec([_opto(sides=[["1", "2", "3", "4"]])], [])
    with pytest.raises(ValueError, match=">= 2 pad groups"):
        parse_spec(obj)


def test_part_cannot_be_both_domain_member_and_barrier():
    part = _opto()
    part["isolation_domain"] = "PRI"
    with pytest.raises(ValueError, match="BOTH isolation_domain and"):
        parse_spec(_spec([part], []))


# --- insulation_covers ordering ---------------------------------------------


def test_mopp_substitutes_for_moop_never_the_reverse():
    assert insulation_covers("1xMOPP", "1xMOOP")
    assert insulation_covers("2xMOPP", "2xMOOP")
    assert not insulation_covers("2xMOOP", "1xMOPP")
    assert not insulation_covers("1xMOOP", "1xMOPP")
    assert not insulation_covers("1xMOPP", "2xMOPP")
    assert insulation_covers("functional", "functional")
    assert not insulation_covers("functional", "1xMOOP")
    assert insulation_covers("1xMOOP", "functional")


# --- the checker (SR-749) ------------------------------------------------------


def test_opto_pair_passes_and_records_the_crossing():
    result = check_isolation_topology(parse_spec(_two_domain_pair()))
    assert result["checked"] is True
    assert result["ok"] is True, result["violations"]
    assert result["domains"] == ["PRI", "SEC"]
    assert result["barrier_parts"] == ["U1"]
    [crossing] = result["crossings"]
    assert crossing["domains"] == ["PRI", "SEC"]
    assert crossing["ok"] is True
    assert result["counts"]["errors"] == 0


def test_resistor_across_the_barrier_is_a_named_bridge():
    obj = _two_domain_pair(
        extra_parts=[_r("R3")],
        extra_nets=[])
    # R3 straddles the barrier: one pad on a PRI net, one on a SEC net.
    obj["nets"][0]["nodes"].append(["R3", "1"])
    obj["nets"][2]["nodes"].append(["R3", "2"])
    result = check_isolation_topology(parse_spec(obj))
    assert result["ok"] is False
    bridges = [v for v in result["violations"]
               if v["type"] == "part_bridges_domains"]
    assert [b["part"] for b in bridges] == ["R3"]
    assert set(bridges[0]["domains"]) == {"PRI", "SEC"}


def test_chain_bridge_is_caught_at_component_level():
    # PRI_DRV — R3 — MID — R4 — SEC_OUT: no single part touches both
    # domains, but the component merges them.
    obj = _two_domain_pair(extra_parts=[_r("R3"), _r("R4")], extra_nets=[
        {"name": "MID", "nodes": [["R3", "2"], ["R4", "1"]]}])
    obj["nets"][0]["nodes"].append(["R3", "1"])
    obj["nets"][2]["nodes"].append(["R4", "2"])
    result = check_isolation_topology(parse_spec(obj))
    assert result["ok"] is False
    comp = [v for v in result["violations"]
            if v["type"] == "domains_galvanically_connected"]
    assert len(comp) == 1
    assert sorted(comp[0]["domains"]) == ["PRI", "SEC"]
    assert "R3" in comp[0]["bridge_parts"]
    assert "R4" in comp[0]["bridge_parts"]


def test_under_rated_barrier_fails_with_both_numbers():
    obj = _two_domain_pair(pair={
        "domain_a": "PRI", "domain_b": "SEC",
        "working_voltage_v": 250, "insulation": "2xMOPP"})
    result = check_isolation_topology(parse_spec(obj))
    assert result["ok"] is False
    [v] = [v for v in result["violations"] if v["type"] == "barrier_under_rated"]
    assert v["part"] == "U1"
    assert v["rating"]["insulation"] == "1xMOOP"
    assert v["required"]["insulation"] == "2xMOPP"
    [crossing] = result["crossings"]
    assert crossing["ok"] is False


def test_working_voltage_alone_can_under_rate():
    obj = _two_domain_pair(pair={
        "domain_a": "PRI", "domain_b": "SEC",
        "working_voltage_v": 400, "insulation": "1xMOOP"})
    result = check_isolation_topology(parse_spec(obj))
    assert result["ok"] is False
    assert any(v["type"] == "barrier_under_rated"
               for v in result["violations"])


def test_mopp_rated_barrier_covers_moop_requirement():
    obj = _two_domain_pair()
    obj["parts"][2]["isolation_rating"]["insulation"] = "1xMOPP"
    result = check_isolation_topology(parse_spec(obj))
    assert result["ok"] is True, result["violations"]


def test_net_claimed_by_two_domains_is_a_conflict():
    obj = _spec(
        [_r("R1", "PRI"), _r("R2", "SEC")],
        [{"name": "N1", "nodes": [["R1", "1"], ["R2", "1"]]}])
    result = check_isolation_topology(parse_spec(obj))
    assert result["ok"] is False
    assert any(v["type"] == "net_domain_conflict" and v["net"] == "N1"
               for v in result["violations"])


def test_undeclared_crossing_is_a_warning_not_an_error():
    obj = _two_domain_pair()
    del obj["isolation"]  # domains tagged, but no pair table at all
    result = check_isolation_topology(parse_spec(obj))
    assert result["ok"] is True
    assert any(v["type"] == "undeclared_crossing" and v["severity"] == "warning"
               for v in result["violations"])


def test_barrier_with_netted_pad_on_no_side_is_an_error():
    obj = _two_domain_pair()
    obj["parts"][2]["isolation_rating"]["sides"] = [["1", "2"], ["3"]]
    # pad 4 is netted (SEC_RTN) but belongs to no declared side.
    result = check_isolation_topology(parse_spec(obj))
    assert result["ok"] is False
    [v] = [v for v in result["violations"]
           if v["type"] == "barrier_side_unmapped"]
    assert v["part"] == "U1" and v["pads"] == ["4"]


def test_barrier_crossing_nothing_is_a_warning():
    # Opto wired entirely inside PRI — a barrier that isolates nothing.
    obj = _spec(
        [_r("R1", "PRI"), _opto()],
        [{"name": "A", "nodes": [["R1", "1"], ["U1", "1"]]},
         {"name": "B", "nodes": [["R1", "2"], ["U1", "2"]]}])
    result = check_isolation_topology(parse_spec(obj))
    assert result["ok"] is True
    assert any(v["type"] == "barrier_not_crossing"
               for v in result["violations"])


def test_explicit_net_tag_reaches_the_checker():
    # Connector-only mains input: no part tag, the NET carries the domain.
    obj = _two_domain_pair()
    obj["parts"][0].pop("isolation_domain")
    obj["nets"][0]["isolation_domain"] = "PRI"
    obj["nets"][1]["isolation_domain"] = "PRI"
    result = check_isolation_topology(parse_spec(obj))
    assert result["ok"] is True, result["violations"]
    assert result["net_domains"]["PRI_DRV"] == "PRI"


def test_multi_unit_entries_must_agree_on_isolation_domain():
    parts = [
        {"ref": "U2", "value": "LM358", "footprint": "SOIC-8", "unit": 1,
         "isolation_domain": "PRI"},
        {"ref": "U2", "value": "LM358", "footprint": "SOIC-8", "unit": 2,
         "isolation_domain": "SEC"},
    ]
    with pytest.raises(ValueError, match="contradictory isolation_domain"):
        parse_spec(_spec(parts, []))


# --- the gate placement (SR-749) ----------------------------------------------
#
# The SR-543 lesson: a completeness check that is merely *available* does not
# exist. These pin the checker's placement ON the build path — not its logic
# (covered above), but the fact that ``build_project`` consults it, refuses on
# it, and ships its verdict.


def _buildable_pair(bridge=False):
    """``_two_domain_pair`` with footprints ``build_pcb`` can actually place.

    The checker-only fixtures above use nominal footprint strings; the gate
    tests go all the way through emit, so they need catalog entries.
    """
    obj = _two_domain_pair()
    for p in obj["parts"]:
        if p["ref"].startswith("R"):
            p["footprint"] = "0603"
    if bridge:
        # R3 straddles the barrier with no isolation_rating of its own.
        obj["parts"].append({"ref": "R3", "value": "0R", "footprint": "0603"})
        obj["nets"][0]["nodes"].append(["R3", "1"])
        obj["nets"][2]["nodes"].append(["R3", "2"])
    return obj


def test_build_project_refuses_a_domain_bridge_by_default(tmp_path):
    """A galvanic path across the barrier is the one error in this family that
    no spacing rule can fix, so it refuses BEFORE any file lands. Default-on
    (unlike its ``strict_*`` siblings) because no corpus fixture declares a
    domain — nothing existing can break — and a spec that went to the trouble
    of declaring isolation intent is asking to be held to it."""
    from kicad_mcp.authoring import build_project
    with pytest.raises(ValueError, match="isolation-topology violation"):
        build_project(_buildable_pair(bridge=True), tmp_path,
                      project_name="iso", strict_footprints=False)
    assert not list(tmp_path.glob("*.kicad_pcb"))
    assert not list(tmp_path.glob("*.kicad_sch"))


def test_the_bridge_verdict_still_ships_when_strict_is_off(tmp_path):
    """Report-only mode still puts the full violation list in the delta —
    refusing and reporting are the same check, not two."""
    from kicad_mcp.authoring import build_project
    res = build_project(_buildable_pair(bridge=True), tmp_path,
                        project_name="iso", strict_footprints=False,
                        strict_isolation=False)
    assert res["isolation_ok"] is False
    types = {v["type"] for v in res["isolation"]["topology"]["violations"]}
    assert types & {"part_bridges_domains", "domains_galvanically_connected"}


def test_a_clean_domain_spec_ships_its_verdict_in_the_delta(tmp_path):
    from kicad_mcp.authoring import build_project
    res = build_project(_buildable_pair(), tmp_path, project_name="iso",
                        strict_footprints=False)
    iso = res["isolation"]
    assert res["isolation_ok"] is True
    assert iso["checked"] is True and iso["ok"] is True
    assert iso["topology"]["barrier_parts"] == ["U1"]
    assert iso["topology"]["crossings"][0]["ok"] is True


def test_a_domain_free_spec_is_not_consulted(tmp_path):
    """The checker asserts nothing on an ordinary design, and the result says
    so explicitly rather than reporting a meaningless ``ok``."""
    from kicad_mcp.authoring import build_project
    spec = _spec([{"ref": "R1", "value": "10k", "footprint": "0603"},
                  {"ref": "R2", "value": "10k", "footprint": "0603"}],
                 [{"name": "VIN", "nodes": [["R1", "1"]]},
                  {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"]]},
                  {"name": "GND", "nodes": [["R2", "2"]]}])
    res = build_project(spec, tmp_path, project_name="plain",
                        strict_footprints=False)
    assert res["isolation"]["checked"] is False
    assert res["isolation_ok"] is True
