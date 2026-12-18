"""#338 — ``orchestrator.autoroute`` reads the board's own routing constraints.

The SR-544 impedance widths, the SR-547 ``allow_nets`` keep-out corridors and the
SR-751 isolation rules used to reach the router only through the MCP tools,
which read them off the project. Every library caller (a backend's
``route_pcb``, the routability oracle, a script) routed without them. The
orchestrator now reads any set its caller left ``None``; ``[]`` still means none.
The readers moved to core so route may call them; analysis re-exports them.

The router itself is never launched: these pin what reaches it.
"""
from __future__ import annotations

import re

import pytest
from silkroute.route.autorouter import board_constraints, orchestrator

from tests.test_reader_net_dialects_1931 import _keepout_project


class _Reached(Exception):
    """Raised by the stand-in pass: the router would have started here."""


def _capture_pass(monkeypatch) -> dict:
    seen: dict = {}

    def fake_pass(pcb, backend, options, out_pcb, timeout_s, verify,
                  si_crosstalk_rules, si_keepout_areas, edge_mm,
                  si_impedance_widths, isolation_rules, isolation_certified_barriers,
                  board_keepouts, *rest, **kw):
        seen.update(si_impedance_widths=si_impedance_widths,
                    isolation_rules=isolation_rules, board_keepouts=board_keepouts)
        raise _Reached
    monkeypatch.setattr(orchestrator, "_AutoroutePass", fake_pass)
    return seen


def test_a_library_call_routes_under_the_boards_keepout_corridors(tmp_path, monkeypatch):
    pcb = _keepout_project(tmp_path)
    seen = _capture_pass(monkeypatch)

    with pytest.raises(_Reached):
        orchestrator.autoroute(pcb, backend=None, verify=False)

    (corridor,) = seen["board_keepouts"]
    assert corridor["name"] == "ANTENNA" and corridor["allow_nets"] == ["RF_ANT"]
    # Nothing declared ⇒ None, the byte-identical DSN path, exactly as before.
    assert seen["si_impedance_widths"] is None and seen["isolation_rules"] is None


def test_an_explicit_empty_set_is_kept(tmp_path, monkeypatch):
    pcb = _keepout_project(tmp_path)
    seen = _capture_pass(monkeypatch)

    with pytest.raises(_Reached):
        orchestrator.autoroute(pcb, backend=None, verify=False, board_keepouts=[])

    assert seen["board_keepouts"] is None


def test_isolation_rules_are_read_when_the_caller_passes_none(tmp_path, monkeypatch):
    pcb = _keepout_project(tmp_path)
    rule = object()
    monkeypatch.setattr(
        "silkroute.route.autorouter.isolation_dsn.isolation_rules_from_project",
        lambda p: [rule])
    seen = _capture_pass(monkeypatch)

    with pytest.raises(_Reached):
        orchestrator.autoroute(pcb, backend=None, verify=False)

    assert seen["isolation_rules"] == [rule]


def test_a_board_whose_nets_cannot_be_read_is_refused_before_routing(
        tmp_path, monkeypatch):
    pcb = _keepout_project(tmp_path)
    pcb.write_text(re.sub(r'\(net \d+ "[^"]*"\)', "", pcb.read_text()))
    _capture_pass(monkeypatch)

    res = orchestrator.autoroute(pcb, backend=None, verify=False)

    assert res["ok"] is False
    assert res["stage"] == "read_board_nets"
    assert res["error"] == "board_nets_not_readable"


def test_fill_from_board_reads_only_the_missing_sets(tmp_path):
    pcb = _keepout_project(tmp_path)
    given = [object()]
    got = board_constraints.fill_from_board(pcb, given, [], None)
    assert got["si_impedance_widths"] == given
    assert got["isolation_rules"] == []
    assert [k["name"] for k in got["board_keepouts"]] == ["ANTENNA"]
    assert board_constraints.read_board_constraints(pcb)["board_keepouts"] == \
        got["board_keepouts"]


def test_the_moved_readers_are_the_same_objects_through_the_old_paths():
    from silkroute.analysis.analysis import (
        layout_rules,
        layout_rules_impedance,
        layout_rules_keepout,
    )
    from silkroute.core import board_route_rules as core
    for mod in (layout_rules, layout_rules_impedance):
        assert mod.ImpedanceWidthRule is core.ImpedanceWidthRule
        assert mod.impedance_rules_from_dru is core.impedance_rules_from_dru
    for mod in (layout_rules, layout_rules_keepout):
        assert mod.board_keepouts_from_project is core.board_keepouts_from_project
        assert mod.board_keepout_allow_nets_from_dru is core.board_keepout_allow_nets_from_dru
        assert mod._board_pad_centres_by_net is core._board_pad_centres_by_net
