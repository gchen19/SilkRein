"""SR-1229 — ``autoroute``'s verdict is honest about DRC: errors by type, errors the route
ADDED, ``drc_clean``, and ``ok: False`` when an adopted cooperative finish added them."""
from __future__ import annotations

import pytest
from silkrein.route.autorouter import drc_tally, orchestrator

from kicad_mcp.autorouter.orchestrator import drc_verdict


def _rep(errors: dict[str, int], unconnected: int = 0, warnings: dict[str, int] | None = None):
    v = [{"type": t, "severity": "error"} for t, n in errors.items() for _ in range(n)]
    v += [{"type": t, "severity": "warning"} for t, n in (warnings or {}).items() for _ in range(n)]
    return {"violations": v, "unconnected_items": [{} for _ in range(unconnected)]}


def test_clean_route_is_clean():
    v = drc_verdict(_rep({}, 26), _rep({}, 0, warnings={"via_dangling": 15}), {"adopted": True})
    assert v["result"] == {"drc_errors_by_type": {}, "drc_errors_added_by_type": {},
                           "unconnected_after": 0, "drc_clean": True,
                           "mask_bridge_pad_only": 0}
    assert v["adopted_with_violations"] is None and v["reason"] is None and v["warning"] is None


def test_one_open_net_is_not_clean():
    """#1067: one is enough. The other cases here have none open, or an error as well."""
    v = drc_verdict(_rep({}, 26), _rep({}, 1), None)
    assert v["result"]["unconnected_after"] == 1 and v["result"]["drc_clean"] is False


def test_sub_rule_rescue_that_adds_errors_is_not_ok():
    coop = {"adopted": True, "sub_rule_rescued": ["VOUT"]}
    v = drc_verdict(_rep({}, 26), _rep({"track_width": 18}, 0), coop)
    assert v["adopted_with_violations"] == {"track_width": 18}
    assert "not fab-clean" in v["reason"] and "VOUT" in v["reason"]
    assert v["result"]["drc_clean"] is False


def test_pre_existing_errors_are_not_blamed_on_the_route():
    # 1 courtyard overlap existed before routing; the route added nothing.
    v = drc_verdict(_rep({"courtyards_overlap": 1}, 30), _rep({"courtyards_overlap": 1}, 0),
                    {"adopted": True})
    assert v["result"]["drc_errors_added_by_type"] == {}
    assert v["adopted_with_violations"] is None and v["result"]["drc_clean"] is False


def test_plain_fr_that_adds_errors_only_warns():
    v = drc_verdict(_rep({}, 5), _rep({"clearance": 2}, 0), {"adopted": False})
    assert v["adopted_with_violations"] is None
    assert v["warning"] and "clearance" in v["warning"]


@pytest.mark.parametrize("name", ["_errors_by_type", "_has_copper_pour", "drc_verdict"])
def test_orchestrator_still_hands_out_the_moved_helpers(name):
    # #9: six modules and several tests import these from ``orchestrator``.
    assert getattr(orchestrator, name) is getattr(drc_tally, name)


@pytest.mark.parametrize(("report", "want"), [
    (None, {}),                                             # a DRC with no report
    ({}, {}),
    (_rep({"clearance": 2, "annular_width": 1}, warnings={"via_dangling": 3}),
     {"annular_width": 1, "clearance": 2}),
])
def test_errors_by_type_counts_errors_only_in_type_order(report, want):
    got = drc_tally._errors_by_type(report)
    assert list(got.items()) == list(want.items())


@pytest.mark.parametrize(("zone", "poured"), [
    ('(zone (net 1) (net_name "GND") (layer "F.Cu"))', True),       # numeric net table
    ('(zone (net "GND") (layer "F.Cu"))', True),                    # SES import: name form
    ('(zone (net 0) (net_name "") (name "ant") (keepout))', False),  # rule area
    ('(zone (net "") (layer "F.Cu"))', False),
    ('(segment (net "GND") (layer "F.Cu"))', False),                # copper, not a zone
    ('(zone (net 0) (net_name "") (keepout)' + " " * 400 + ')(zone (net "GND"))', True),
])
def test_has_copper_pour_reads_both_zone_dialects(tmp_path, zone, poured):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(f"(kicad_pcb {zone})")
    assert drc_tally._has_copper_pour(pcb) is poured


def test_has_copper_pour_is_false_for_a_board_it_cannot_read(tmp_path):
    assert drc_tally._has_copper_pour(tmp_path / "absent.kicad_pcb") is False
