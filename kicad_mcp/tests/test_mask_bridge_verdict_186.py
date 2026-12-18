"""#186 — routing verdicts read a pad-only ``solder_mask_bridge`` as a WARNING
and one that exposes routed copper (track / arc / via of another net in a pad's
opening) as an ERROR. One rule, ``route_verdict.is_routing_error``, used by every
routing tally; these tests pin each one to it."""
from __future__ import annotations

import pytest
from silkroute.route.autorouter import finish_adoption, hybrid, neck_repair
from silkroute.route.autorouter.engines import m5_key
from silkroute.route.autorouter.orchestrator import _errors_by_type, drc_verdict
from silkroute.route.autorouter.route_verdict import (
    is_pad_only_mask_bridge,
    is_routing_error,
    pad_only_mask_bridges,
)


def _bridge(*items: str, severity: str = "error") -> dict:
    return {"type": "solder_mask_bridge", "severity": severity,
            "description": "Front solder mask aperture bridges items with different nets",
            "items": [{"description": d} for d in items]}


PAD_PAD = _bridge("Pad 1 [/TDI] of U2 on B.Cu", "Pad 2 [N2] of U2 on B.Cu")
PTH_PTH = _bridge("PTH pad 3 [A] of Q1", "PTH pad 2 [B] of Q1")
NPTH = _bridge("NPTH pad of J4", "NPTH pad of J5")
TRACK = _bridge("Track [GND] on F.Cu, length 1.98 mm", "PTH pad 12 [N12] of J1")
ARC = _bridge("Arc [GND] on F.Cu, length 0.3 mm", "Pad 1 [N1] of C1 on F.Cu")
VIA = _bridge("Via [RX] on F.Cu - B.Cu", "Pad 2 [TX] of J1 on B.Cu")
CLEARANCE = {"type": "clearance", "severity": "error",
             "items": [{"description": "Pad 1 [A] of U1 on F.Cu"},
                       {"description": "Pad 2 [B] of U1 on F.Cu"}]}


@pytest.mark.parametrize(("v", "error"), [
    (PAD_PAD, False), (PTH_PTH, False), (NPTH, False),
    (TRACK, True), (ARC, True), (VIA, True),
    (CLEARANCE, True),                                  # other rules are untouched
    (_bridge("Track [A] on F.Cu, length 1 mm", "Pad 1 [B] of U1 on F.Cu",
             severity="warning"), False),               # a warning stays a warning
])
def test_is_routing_error(v, error):
    assert is_routing_error(v) is error


def test_pad_only_bridge_is_classified_on_the_items_not_the_message():
    assert is_pad_only_mask_bridge(PAD_PAD)
    assert not is_pad_only_mask_bridge(TRACK)
    assert not is_pad_only_mask_bridge(CLEARANCE)
    assert "Track" not in TRACK["description"]          # the message never names it


REPORT = {"violations": [PAD_PAD, PTH_PTH, TRACK, VIA, CLEARANCE], "unconnected_items": []}


def test_orchestrator_tally_and_verdict():
    assert _errors_by_type(REPORT) == {"clearance": 1, "solder_mask_bridge": 2}
    res = drc_verdict({"violations": [PAD_PAD]}, REPORT, None)["result"]
    assert res["drc_errors_by_type"] == {"clearance": 1, "solder_mask_bridge": 2}
    assert res["drc_errors_added_by_type"] == {"clearance": 1, "solder_mask_bridge": 2}
    assert res["mask_bridge_pad_only"] == 2 == pad_only_mask_bridges(REPORT)


def test_a_board_with_only_pad_bridges_is_drc_clean():
    res = drc_verdict({}, {"violations": [PAD_PAD, NPTH]}, None)["result"]
    assert res["drc_clean"] is True and res["drc_errors_by_type"] == {}
    assert res["mask_bridge_pad_only"] == 2


def test_finish_adoption_tally():
    assert finish_adoption.errors_by_type(REPORT) == {"clearance": 1, "solder_mask_bridge": 2}


def test_m5_key_fallback_on_raw_violations():
    key = m5_key({"ok": True, "drc_after": REPORT, "vias": 0, "track_mm": 0.0})
    assert key is not None and key[1] == 3


def test_hybrid_does_not_rip_nets_of_a_pad_only_bridge():
    assert hybrid.new_error_nets({}, {"violations": [PAD_PAD]}) == []
    assert hybrid.new_error_nets({}, {"violations": [TRACK]}) == ["GND", "N12"]


def test_neck_repair_tally():
    assert [v["type"] for v in neck_repair._errors({"violations": [PAD_PAD, VIA]})] \
        == ["solder_mask_bridge"]
