"""SR-1229 — ``autoroute``'s verdict is honest about DRC: errors by type, errors the route
ADDED, ``drc_clean``, and ``ok: False`` when an adopted cooperative finish added them."""
from __future__ import annotations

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
