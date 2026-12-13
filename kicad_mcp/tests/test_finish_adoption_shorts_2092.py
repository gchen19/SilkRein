"""SR-2092 — one short, a variable number of DRC rows: the cooperative finish is
not refused for "adding" a short the Freerouting board already has.

rp2040 ``tools_3`` forced to a 0.655 mm edge band: Freerouting writes CC1 over
USB_CONN_DM. The KRT finish over that fixed board was geometry-identical in 3
runs, yet kicad-cli graded it 6 or 7 ``shorting_items`` (by its fresh uuids
alone; and 6, 7, 6, 6 on four DRCs of the same bytes). The Freerouting board
graded 6, so the per-type count refused the finish in one run of three.
"""
from __future__ import annotations

from kicad_mcp.autorouter.finish_adoption import adoption_verdict, short_net_pairs


def _v(kind, a, b):
    return {"type": kind, "severity": "error", "items": [
        {"description": f"Track [{a}] on F.Cu, length 0.2954 mm", "pos": {"x": 53.1, "y": 19.1}},
        {"description": f"Track [{b}] on F.Cu, length 0.2956 mm", "pos": {"x": 53.2, "y": 19.8}}]}


def _report(n_short, *, crossing=1, unconnected=0, extra=()):
    vs = [_v("shorting_items", "USB_CONN_DM", "CC1") for _ in range(n_short)]
    vs += [_v("tracks_crossing", "USB_CONN_DM", "CC1") for _ in range(crossing)]
    vs += [{"type": "clearance", "severity": "error", "items": []}, *extra]
    return {"violations": vs, "unconnected_items": [{}] * unconnected}


FR = _report(6, unconnected=4)


def test_the_same_short_listed_once_more_is_not_an_added_error():
    v = adoption_verdict(FR, _report(7))
    assert v["adopt"] and v["errors_added_by_type"] == {}
    # … nor when DRC moves a row from one short type to the other
    v = adoption_verdict(FR, _report(7, crossing=0))
    assert v["adopt"]


def test_a_short_between_new_nets_is_still_refused():
    v = adoption_verdict(FR, _report(6, extra=[_v("shorting_items", "CC1", "GND")]))
    assert not v["adopt"] and v["errors_added_by_type"] == {"shorting_items": 1}
    # a short on a board that had none is added, however few rows
    v = adoption_verdict(_report(0, crossing=0, unconnected=4), _report(1, crossing=0))
    assert not v["adopt"] and v["errors_added_by_type"] == {"shorting_items": 1}


def test_other_types_still_count_and_a_netless_short_falls_back_to_counts():
    v = adoption_verdict(FR, _report(6, extra=[{"type": "clearance", "severity": "error"}]))
    assert not v["adopt"] and v["errors_added_by_type"] == {"clearance": 1}
    netless = {"type": "shorting_items", "severity": "error",
               "items": [{"description": "Zone on F.Cu"}]}
    v = adoption_verdict(FR, _report(6, extra=[netless]))
    assert not v["adopt"] and v["errors_added_by_type"] == {"shorting_items": 1}
    assert short_net_pairs(_report(6, extra=[netless])) is None
    assert short_net_pairs(FR) == {frozenset({"CC1", "USB_CONN_DM"})}
