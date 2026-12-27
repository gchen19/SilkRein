"""#335 — ``route_through_waypoints`` routes under the board's own constraints.

``autoroute`` reads the SR-751 isolation rules, the SR-547 ``allow_nets``
keep-out corridors and the SR-544 impedance widths off the board's project
before it routes. ``route_through_waypoints`` used to call the router with none
of them, so a steered net was routed with no isolation spacing in the DSN and
no isolation verdict. Both tools now read them through one helper, and
``waypoint_steer.route_through_waypoints`` forwards them to the orchestrator.

The router itself is stubbed: these pin what reaches it, not how it routes.
"""
from __future__ import annotations

import re

import pytest

from kicad_mcp.tools import routing as routing_tools
from tests.test_reader_net_dialects_1931 import _keepout_project

WAYPOINT = [{"net": "RF_ANT", "x": 12.0, "y": 8.0}]


def test_the_tool_hands_the_boards_corridors_and_rules_to_the_steer(
        tmp_path, monkeypatch):
    pcb = _keepout_project(tmp_path)
    iso_sentinel = [object()]
    monkeypatch.setattr(
        "silkrein.route.autorouter.isolation_dsn.isolation_rules_from_project",
        lambda p: iso_sentinel)
    seen: dict = {}

    def fake_steer(pcb_in, backend, wps, **kw):
        seen.update(kw)
        return {"ok": True, "pcb_out": None}
    monkeypatch.setattr(
        "silkrein.route.autorouter.waypoint_steer.route_through_waypoints", fake_steer)

    res = routing_tools.route_through_waypoints(str(pcb), WAYPOINT)

    assert seen["isolation_rules"] is iso_sentinel
    (corridor,) = seen["board_keepouts"]
    assert corridor["name"] == "ANTENNA" and corridor["allow_nets"] == ["RF_ANT"]
    assert res["board_keepout_corridors"] == [corridor]
    # The board declares no impedance rule: nothing is invented for it.
    assert seen["si_impedance_widths"] == [] and "impedance_widths" not in res


def test_the_tool_refuses_a_board_whose_nets_cannot_be_read(tmp_path, monkeypatch):
    pcb = _keepout_project(tmp_path)
    pcb.write_text(re.sub(r'\(net \d+ "[^"]*"\)', "", pcb.read_text()))

    def boom(*a, **k):
        pytest.fail("the router was launched for a board that was refused")
    monkeypatch.setattr(
        "silkrein.route.autorouter.waypoint_steer.route_through_waypoints", boom)

    res = routing_tools.route_through_waypoints(str(pcb), WAYPOINT)

    assert res["ok"] is False
    assert res["stage"] == "read_board_nets"
    assert res["error"] == "board_nets_not_readable"
    assert res["drc_clean"] is False


def test_the_steer_forwards_the_constraints_to_the_orchestrator(tmp_path, monkeypatch):
    """The library entry point, below the tool: what a caller passes is what
    ``orchestrator.autoroute`` receives (and its isolation verdict comes back)."""
    # before the patch below: a module first imported under it would keep the fake for every
    # test that runs after this one
    from silkrein.route.autorouter import engines, orchestrator, waypoint_steer  # noqa: F401

    pcb = _keepout_project(tmp_path)

    class FakeCli:
        def drc(self, *a, **k):
            return {"violations": [], "unconnected_items": []}
    monkeypatch.setattr("silkrein.core.cli.KiCadCli", FakeCli)
    seen: dict = {}

    def fake_autoroute(pcb_in, backend, **kw):
        seen.update(kw)
        return {"ok": False, "stage": "isolation_gate", "reason": "stub",
                "isolation": {"routed_gate": {"violations": ["x"]}}}
    monkeypatch.setattr("silkrein.route.autorouter.orchestrator.autoroute", fake_autoroute)
    iso, kos, imp = [object()], [{"name": "K"}], [object()]

    res = waypoint_steer.route_through_waypoints(
        pcb, backend=None, waypoints=[waypoint_steer.Waypoint(**WAYPOINT[0])],
        out_pcb=tmp_path / "out.kicad_pcb",
        isolation_rules=iso, board_keepouts=kos, si_impedance_widths=imp)

    assert seen["isolation_rules"] is iso
    assert seen["board_keepouts"] is kos
    assert seen["si_impedance_widths"] is imp
    assert res["ok"] is False and res["stage"] == "isolation_gate"
    assert res["isolation"] == {"routed_gate": {"violations": ["x"]}}
