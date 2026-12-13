"""SR-2869 — a net a nested finalize sub-run routed, that a LATER reconciliation
lap reports open again, is counted once: open.

route.py's in-run plane finalize can reconnect a zone net with a nested
``batch_route`` (``scope: "nested"``, routed_single: [+3V3]) and then say
"oracle link(s) unroutable without rip authority on +3V3 -- joining the final
reconciliation"; the lap retries it and leaves it in ``failed_single``. KRT's
``JSON_SUMMARY_MIN`` reads the lap's word (``_fold_nested``'s ``later`` set).
Our reader kept the nested "routed" AND took the lap's failure, so
``diagnose_routability`` reported 33 classifications for 32 nets on the
UFBGA-81 fixture. The stdout below is the shape of that live run (KRT 0.22.1),
cut to four nets.
"""
from __future__ import annotations

import json

from kicad_mcp.autorouter import routability as r


def _line(**summary) -> str:
    return "JSON_SUMMARY: " + json.dumps(summary)


STDOUT = "\n".join([
    _line(scope="run", successful=2, failed=2,
          routed_single=["VDDA", "PB9"], failed_single=["PD1"],
          failed_multipoint=[{"net_name": "+3V3", "failed_pads": []}]),
    "Plane finalize (#562): repairing 1 zone net(s) in-run (rip authority over blockers): +3V3",
    _line(scope="nested", successful=1, failed=0,
          routed_single=["+3V3"], failed_single=[], failed_multipoint=[]),
    ("  Plane finalize: 1 oracle link(s) unroutable without rip authority on +3V3"
     " -- joining the final reconciliation"),
    ("Final reconciliation: retrying 2 incomplete/custody net(s) against the"
     " finished board: PD1, +3V3"),
    _line(scope="reconciliation-subset", successful=0, failed=2,
          routed_single=[], failed_single=["PD1", "+3V3"], failed_multipoint=[]),
    "Note: the JSON_SUMMARY above covers only the reconciliation subset",
])
NETS = {"VDDA", "PB9", "PD1", "+3V3"}


def test_a_later_lap_outranks_the_nested_routed_verdict():
    s = r._reconciled_summary(STDOUT)
    assert set(s["routed_single"]) == {"VDDA", "PB9"}
    assert set(s["failed_single"]) == {"PD1", "+3V3"}
    assert not s.get("failed_multipoint")


def test_every_net_is_classified_exactly_once():
    s = r._reconciled_summary(STDOUT)
    routed = list(s["routed_single"])
    failed = r._summary_net_names(s, failed_only=True)
    assert len(routed) == len(set(routed))
    assert not set(routed) & failed
    assert set(routed) | failed == NETS


def test_a_nested_route_no_later_lap_reopens_still_counts():
    """The SR-2805 shape: the lap does not re-classify the nested net, so the
    nested sub-run's word stands."""
    stdout = STDOUT.replace('"failed_single": ["PD1", "+3V3"]',
                            '"failed_single": ["PD1"]')
    s = r._reconciled_summary(stdout)
    assert set(s["routed_single"]) == {"VDDA", "PB9", "+3V3"}
    assert r._summary_net_names(s, failed_only=True) == {"PD1"}


def test_a_lap_recovery_still_moves_a_net_to_routed():
    stdout = STDOUT.replace(
        '"successful": 0, "failed": 2, "routed_single": [], '
        '"failed_single": ["PD1", "+3V3"]',
        '"successful": 1, "failed": 1, "routed_single": ["PD1"], '
        '"failed_single": ["+3V3"]')
    assert stdout != STDOUT
    s = r._reconciled_summary(stdout)
    assert set(s["routed_single"]) == {"VDDA", "PB9", "PD1"}
    assert r._summary_net_names(s, failed_only=True) == {"+3V3"}
