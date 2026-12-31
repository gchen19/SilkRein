"""#366 — the rule layout hands over what it has when its time is up, and draws what it dropped.

* The clock, or a request to stop (#619), ends the search: the best arrangement so far is
  finished, checked and marked. Before, everything found was thrown away.
* A supply bar ends where a pin of another supply bar stands, and a wire that joins two pins of
  one side runs past an open pin between them. Before, such a chip failed in every try.
* A capacitor whose chip takes the rail on its underside stands near that pin, and what stands
  next to a group keeps clear of the group's outer wires.
"""
from __future__ import annotations

import functools
import itertools
import random
import time
from types import SimpleNamespace

import pytest
from silkrein.authoring.authoring import rule_sheet_stage
from silkrein.core import build_status, build_stop
from silkrein.core.authoring.netlist_partition import check_netlist_partition
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import clock, cost, draw, layout, search, sheet_text
from silkrein.schematic.authoring.rule_layout.builder import Builder
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.cost import ONE_ROW, _many_tracks, _track_pair
from silkrein.schematic.authoring.rule_layout.grid import G
from silkrein.schematic.authoring.rule_layout.model import Model
from silkrein.schematic.authoring.rule_layout.page_rows import clear_of
from silkrein.schematic.authoring.rule_layout.reading import Reading
from silkrein.schematic.authoring.rule_layout.search import DEADLINE, REQUESTED, Stop, improve
from silkrein.schematic.authoring.rule_layout.solver import Solver, _Rows
from silkrein.schematic.authoring.rule_layout.underside import _spot
from silkrein.schematic.authoring.sch_gd import build_deadline
from silkrein.schematic.authoring.sch_gd.verification.netlist import KICAD_CLI

pytestmark = pytest.mark.skipif("Device:R" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")
_kicad = pytest.mark.skipif(KICAD_CLI is None, reason="kicad-cli")


_FOOTPRINT = {"R": "Resistor_SMD:R_0402_1005Metric", "C": "Capacitor_SMD:C_0402_1005Metric",
              "J": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical", "K": "",
              "U": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"}


def _part(ref, value, symbol):
    return {"ref": ref, "value": value, "symbol": symbol, "footprint": _FOOTPRINT[ref[0]]}


def _nets(**nets):
    """``{"OUT": "U1.1 R2.2"}`` as the nets of a spec."""
    return [{"name": n, "nodes": [q.split(".") for q in ends.split()]} for n, ends in nets.items()]


def _filters(count=3):
    """Low-pass filters in a row between two headers: more to try than the least effort does."""
    pin = {1: "J1.1"} | {i: f"C{i - 1}.1 R{i - 1}.2" for i in range(2, count + 2)}
    parts = [_part(f"R{i}", f"{i}k", "Device:R") for i in range(1, count + 1)]
    parts += [_part(f"C{i}", f"{i}nF", "Device:C") for i in range(1, count + 1)]
    parts += [_part(j, "IO", "Connector_Generic:Conn_01x02") for j in ("J1", "J2")]
    nets = {f"N{i}": f"{pin[i]} R{i}.1" for i in range(1, count + 1)}
    nets[f"N{count + 1}"] = f"{pin[count + 1]} J2.1"
    ground = " ".join(f"C{i}.2" for i in range(1, count + 1))
    return {"parts": parts, "nets": _nets(**nets, GND=f"{ground} J1.2 J2.2")}


def _lines():
    """A chip on a header symbol: it is drawn as a box, in a pin order of the layout's."""
    return {"parts": [_part("U1", "ABC123", "Connector_Generic:Conn_01x06"),
                      _part("J1", "IO", "Connector_Generic:Conn_01x04"),
                      _part("R1", "1k", "Device:R")],
            "nets": _nets(**{f"D{i}": f"U1.{i} J1.{i}" for i in range(1, 5)},
                          LOAD="U1.5 R1.1", GND="U1.6 R1.2")}


def _symbol(name, below, above=()):
    """A symbol with these pins, ``(number, name)``, on its underside and on its top."""
    def pin(k, number, label, down):
        y, turn = (-10.16, 90) if down else (10.16, 270)
        return (f'(pin passive line (at {k * 2.54:.2f} {y} {turn}) (length 2.54) '
                f'(name "{label}") (number "{number}"))')
    pins = [pin(k, *p, True) for k, p in enumerate(below)]
    pins += [pin(k, *p, False) for k, p in enumerate(above)]
    wide = 2.54 * max(len(below), len(above))
    return {f"Own:{name}": f'''(symbol "Own:{name}"
  (pin_names (offset 0.5)) (in_bom yes) (on_board yes)
  (property "Reference" "K" (at 0 12 0)) (property "Value" "{name}" (at 0 14 0))
  (symbol "{name}_0_1" (rectangle (start -2.54 7.62) (end {wide:.2f} -7.62)
    (stroke (width 0.254) (type default)) (fill (type background))))
  (symbol "{name}_1_1" {" ".join(pins)}))'''}


def _panel():
    """A display with all its pins in one row: grounds on both sides of two supplies."""
    row = ["GND", "+12V", "+12V", "GND", "GND", "+3V3", "+3V3", "GND", "D0", "GND"]
    on = {n: " ".join(f"K1.{i}" for i, k in enumerate(row, 1) if k == n) for n in row}
    return {"parts": [_part("K1", "PANEL", "Own:PANEL"),
                      _part("J1", "IO", "Connector_Generic:Conn_01x02")],
            "nets": _nets(**on | {"D0": on["D0"] + " J1.1", "GND": on["GND"] + " J1.2"}),
            "_lib_symbols": _symbol("PANEL", [(i, k) for i, k in enumerate(row, 1)])}


def _contacts(between="7"):
    """A relay that switches one line with both its contacts; an open pin lies between them."""
    top = [("4", "NO1"), (between, "NC2"), ("5", "NO2")]
    return {"parts": [_part("K1", "RELAY", "Own:RELAY"), _part("R1", "1k", "Device:R"),
                      _part("J1", "IO", "Connector_Generic:Conn_01x02")],
            "nets": _nets(LINE="K1.4 K1.5 R1.1", FAR="R1.2 J1.1", COM="K1.1 J1.2"),
            "_lib_symbols": _symbol("RELAY", [("1", "COM")], top)}


def _faultless(result, spec, tmp_path):
    """Drawn, right by the layout's own check and by KiCad's, and without a wire on a body."""
    assert result.drawing is not None, result.report.declined
    assert not netcheck(result.drawing)
    faults = result.report.faults
    assert not {"wire_through_body", "wire_on_foreign_pin", "body_overlap", "unplaced"} & {
        k for k, v in faults.items() if v}, faults
    if KICAD_CLI is not None:
        sheet = tmp_path / "s.kicad_sch"
        sheet.write_text(sheet_text(result.drawing))
        got = check_netlist_partition(sheet, [(n["name"], n["nodes"]) for n in spec["nets"]])
        assert got["checked"] and got["ok"], got


# --- the time ---------------------------------------------------------------------------------


@pytest.mark.parametrize(("limits", "why"), [
    ({"max_seconds": 0}, DEADLINE), ({"asked": lambda: True}, REQUESTED)])
def test_what_was_found_is_handed_over_when_the_search_is_ended(tmp_path, limits, why):
    spec = _filters()
    result = draw(spec, **limits)
    _faultless(result, spec, tmp_path)
    assert result.report.cut_short == why
    assert result.report.evaluated < 1000


def test_a_search_nobody_ends_does_not_look_at_the_clock():
    spec, looked = _filters(2), []
    whole = draw(spec, max_evals=1500, max_seconds=None)
    timed = draw(spec, max_evals=1500, max_seconds=600, asked=lambda: looked.append(1))
    assert looked
    assert whole.report.cut_short == timed.report.cut_short == ""
    assert sheet_text(whole.drawing) == sheet_text(timed.drawing)


def _best_after(looks, spec):
    """The cost of what the search hands over when it is ended at its ``looks``-th look."""
    reading = Reading(spec)
    model = Model(reading.source, reading)
    builder = Builder(model)
    left = iter(range(looks))
    stop = Stop()
    stop.__class__ = type("Counted", (Stop,), {"__call__": lambda _s: next(left, None) is None})
    return improve(Solver(model, builder, list(model.nodes)), 5000, stop).cost


def test_more_time_never_gives_a_worse_arrangement():
    costs = [_best_after(n, _filters()) for n in (0, 200, 1000, 5000)]
    assert costs == sorted(costs, reverse=True)
    assert costs[-1] < costs[0]


def test_a_wrong_first_drawing_gets_a_short_second_try_after_the_deadline(monkeypatch):
    spec, seen = _filters(), []
    real = layout.netcheck

    def once_wrong(d):
        seen.append(1)
        return {"N2"} if len(seen) == 1 else real(d)

    monkeypatch.setattr(layout, "netcheck", once_wrong)
    result = draw(spec, max_seconds=0)
    assert result.drawing is not None, result.report.declined
    assert result.report.cut_short == DEADLINE
    assert len(seen) == 2


def test_the_reason_for_no_drawing_names_the_clock(monkeypatch):
    monkeypatch.setattr(layout, "netcheck", lambda _d: {"N2"})
    report = draw(_filters(), max_seconds=0).report
    assert "time ran out" in report.declined
    assert "N2" in report.declined


def test_a_request_is_looked_for_now_and_then_only():
    asked = []
    stop = Stop(asked=lambda: asked.append(1))
    assert not any(stop() for _ in range(1000))
    assert len(asked) < 10


def test_a_sheet_that_cannot_be_finished_in_time_is_declined(monkeypatch):
    monkeypatch.setattr(clock, "LEAST", -1.0)
    report = draw(_filters(), max_seconds=0).report
    assert report.declined == "the time ran out before the drawing was finished"
    assert draw(_filters(2), max_evals=100, max_seconds=None).drawing is not None


def test_many_parts_do_not_overrun_the_clock():
    """It took over a minute: every four nets were tried as a bridge, with no look at the clock."""
    begun = time.monotonic()
    draw(_filters(50), max_parts=None, max_seconds=1)
    assert time.monotonic() - begun < 30


# --- a build ----------------------------------------------------------------------------------


def _build(out, spec, monkeypatch=None, **kw):
    """One MCP build; with ``monkeypatch`` it is asked to stop while the rule layout draws."""
    from silkrein.server.tools.build_control import stop_build

    from kicad_mcp.tools import authoring
    if monkeypatch is not None:
        real = build_stop.asked

        def asked():
            rec = build_status.open_record()
            if rec.data["stop"] is None and rec.data["stage"] == "schematic":
                assert stop_build(str(out))["ok"]
            return real()
        monkeypatch.setattr(build_stop, "asked", asked)
    return authoring.build_project(spec, str(out), project_name="p", strict_footprints=False, **kw)


@_kicad
def test_a_stop_while_the_rule_layout_draws_ships_its_sheet(tmp_path, monkeypatch):
    monkeypatch.setattr(build_status, "_RECORDS", [])
    with monkeypatch.context() as m:
        got = _build(tmp_path, _filters(), m)
    assert got["ok"], got
    assert got["sheet_layout"]["drawn_by"] == "rule", got["sheet_layout"]
    assert got["sheet_layout"]["cut_short"] == REQUESTED
    did = got["stopped_on_request"]
    assert did["search_cut_short"] is True
    assert did["stopped"] == ["rule_layout"]
    assert any("stopped on request" in w for w in got["warnings"])
    assert (tmp_path / "p.kicad_sch").is_file()
    assert not list(tmp_path.glob("*.reuse.json"))


@_kicad
def test_a_sheet_the_clock_cut_short_is_marked_and_drawn_again(tmp_path, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(rule_sheet_stage, "MAX_SECONDS", 0.0)
        m.setattr(rule_sheet_stage, "_MIN_SECONDS", -1.0)
        first = _build(tmp_path, _filters())
    assert first["sheet_layout"]["drawn_by"] == "rule", first["sheet_layout"]
    assert first["sheet_layout"]["cut_short"] == DEADLINE
    assert any("the rule layout ran out" in w for w in first["warnings"])
    assert not list(tmp_path.glob("*.reuse.json"))
    again = _build(tmp_path, _filters())
    assert again["schematic_reuse"]["how"] == "drawn"
    assert "cut_short" not in again["sheet_layout"]


@_kicad
def test_the_budget_block_and_the_sheet_block_agree(tmp_path, monkeypatch):
    monkeypatch.setattr(rule_sheet_stage, "_SHARE", 0.05)
    got = _build(tmp_path, _filters(4), build_budget_seconds=60)
    assert got["sheet_layout"]["cut_short"] == DEADLINE, got["sheet_layout"]
    assert got["build_budget"]["search_cut_short"] is True
    assert got["build_budget"]["stopped"] == ["rule_layout"]
    (said,) = [w for w in got["warnings"] if "best found so far" in w]
    assert "5% of what the schematic has" in said
    assert "build_budget_seconds=60" in said


@_kicad
def test_a_stop_after_the_clock_does_not_call_the_sheet_complete(tmp_path, monkeypatch):
    """The clock cut the layout, and the stop came while its sheet was checked."""
    from silkrein.server.tools.build_control import stop_build
    monkeypatch.setattr(rule_sheet_stage, "_SHARE", 0.05)
    real = rule_sheet_stage._faults

    def faults(*args):
        assert stop_build(str(tmp_path))["ok"]
        return real(*args)

    monkeypatch.setattr(rule_sheet_stage, "_faults", faults)
    got = _build(tmp_path, _filters(4), build_budget_seconds=60)
    assert got["sheet_layout"]["cut_short"] == DEADLINE, got["sheet_layout"]
    assert got["stopped_on_request"]["search_cut_short"] is False
    assert not [w for w in got["warnings"] if "complete build" in w]
    assert [w for w in got["warnings"] if "a stop was requested" in w and "ended early" in w]


# --- cut short, dropped by a check, then what -------------------------------------------------


def test_a_refused_drawing_lets_the_search_go_on_where_it_was():
    """With time enough the result is that of a search nobody interrupted."""
    spec, shown = _filters(2), []
    whole = draw(spec, max_evals=1500, max_seconds=None)
    went_on = draw(spec, max_evals=1500, max_seconds=None, asked=lambda: True,
                   accept=shown.append)
    assert [r.report.cut_short for r in shown] == [REQUESTED]
    assert shown[0].report.evaluated < whole.report.evaluated
    assert went_on.report.cut_short == ""
    assert sheet_text(went_on.drawing) == sheet_text(whole.drawing)


def test_the_search_goes_on_for_a_bounded_time_and_asks_once(monkeypatch):
    monkeypatch.setattr(search, "GRACE", 0.3)
    shown = []
    last = draw(_filters(), max_seconds=None, asked=lambda: True,
                accept=shown.append)
    assert len(shown) == 1
    assert last.report.cut_short == REQUESTED
    assert last.report.evaluated > shown[0].report.evaluated


def test_no_time_for_a_second_finishing_ends_it_with_the_first(monkeypatch):
    """The finishing took so long that another one would end too late after the request."""
    monkeypatch.setattr(search, "WHOLE", 1.0)
    shown = []

    def slow(result):
        shown.append(result)
        time.sleep(0.6)

    last = draw(_filters(), max_seconds=None, asked=lambda: True, accept=slow)
    assert len(shown) == 1
    assert last.drawing is shown[0].drawing
    assert last.report.cut_short == REQUESTED


def test_an_accepted_drawing_is_the_one_handed_over():
    shown = []
    got = draw(_filters(), asked=lambda: True, accept=lambda r: shown.append(r) or True)
    assert len(shown) == 1
    assert got.drawing is shown[0].drawing


def _dropping(monkeypatch, times):
    """Let a check drop the first ``times`` rule-drawn sheets; the list of all that were checked."""
    seen, real = [], rule_sheet_stage._faults

    def faults(*args):
        seen.append(1)
        return ("a made-up fault", [], {}) if len(seen) <= times else real(*args)

    monkeypatch.setattr(rule_sheet_stage, "_faults", faults)
    return seen


@_kicad
def test_a_stopped_sheet_that_a_check_drops_gets_a_second_chance(tmp_path, monkeypatch):
    seen = _dropping(monkeypatch, 1)
    monkeypatch.setattr(search, "GRACE", 1.0)
    got = _build(tmp_path, _filters(), monkeypatch)
    assert got["ok"], got
    assert got["sheet_layout"]["drawn_by"] == "rule"
    assert got["stopped_on_request"]["search_cut_short"] is True
    assert len(seen) == 2


@_kicad
def test_a_stopped_sheet_that_fails_twice_is_refused_without_a_search(tmp_path, monkeypatch):
    first = _build(tmp_path, _filters(2))
    assert first["ok"], first
    old = (tmp_path / "p.kicad_sch").read_bytes()
    seen = _dropping(monkeypatch, 99)
    monkeypatch.setattr(search, "GRACE", 0.3)
    monkeypatch.setattr(rule_sheet_stage, "_searched", lambda *_a: pytest.fail("it searched"))
    got = _build(tmp_path, _filters(3), monkeypatch)
    assert got["ok"] is False
    assert got["error"]["code"] == "stopped_on_request"
    assert "drawn by the drafting rules" in got["error"]["message"]
    assert "a made-up fault" in got["error"]["message"]
    assert "search engine" in got["error"]["hint"]
    assert len(seen) == 2
    assert (tmp_path / "p.kicad_sch").read_bytes() == old


@_kicad
def test_a_refusal_without_time_for_a_second_sheet_checks_once(tmp_path, monkeypatch):
    seen = _dropping(monkeypatch, 99)
    monkeypatch.setattr(search, "WHOLE", 0.0)
    got = _build(tmp_path, _filters(), monkeypatch)
    assert got["error"]["code"] == "stopped_on_request"
    assert "a made-up fault" in got["error"]["message"]
    assert len(seen) == 1


@_kicad
def test_a_sheet_the_clock_cut_short_and_a_check_dropped_leaves_the_search_its_time(
        tmp_path, monkeypatch):
    """The search engine starts under the deadline the budget set, not a new one, and unstopped."""
    seen, left = _dropping(monkeypatch, 99), []
    monkeypatch.setattr(rule_sheet_stage, "_SHARE", 0.05)
    monkeypatch.setattr(rule_sheet_stage, "_MIN_SECONDS", 0.1)  # a slow machine leaves under 2 s
    real = rule_sheet_stage._searched

    def searched(*args):
        scope, d = args[5], build_deadline.active()
        left.append((d.end - scope.start - scope.search_end(), list(d.stopped),
                     scope.search_seconds()))
        return real(*args)

    monkeypatch.setattr(rule_sheet_stage, "_searched", searched)
    got = _build(tmp_path, _filters(), build_budget_seconds=60)
    assert got["sheet_layout"]["drawn_by"] == "search", got
    assert "a made-up fault" in got["sheet_layout"]["reason"]
    ((moved, stopped, seconds),) = left
    assert abs(moved) < 0.1
    assert stopped == []
    assert 0 < seconds < 57
    assert len(seen) == 1


@_kicad
@pytest.mark.parametrize("stopped", [False, True])
def test_a_kept_sheet_still_says_that_it_was_cut_short(tmp_path, monkeypatch, stopped):
    with monkeypatch.context() as m:
        assert _build(tmp_path, _filters(), m)["sheet_layout"]["cut_short"] == REQUESTED
    with monkeypatch.context() as m:
        kept = _build(tmp_path, _filters(), m if stopped else None, reuse_schematic=True)
    assert kept["schematic_reused"]["schematic_reused"] is True
    assert kept["sheet_layout"]["cut_short"] == REQUESTED
    assert any("cut short by a stop request" in w for w in kept["warnings"])
    assert not [w for w in kept["warnings"] if "complete build" in w]
    whole = _build(tmp_path, _filters())
    assert "cut_short" not in whole["sheet_layout"]
    again = _build(tmp_path, _filters(), reuse_schematic=True)
    assert "cut_short" not in again["sheet_layout"]


# --- the bars ---------------------------------------------------------------------------------


def test_supply_bars_of_one_side_do_not_run_into_each_other(tmp_path):
    spec = _panel()
    result = draw(spec, max_evals=300)
    _faultless(result, spec, tmp_path)


@pytest.mark.parametrize("open_pin", ["7", "17"])
def test_a_wire_between_two_pins_runs_past_an_open_one(tmp_path, open_pin):
    spec = _contacts(open_pin)
    result = draw(spec, max_evals=300)
    _faultless(result, spec, tmp_path)


def _around(symbol_net, up):
    """One symbol with a supply or ground pin between two pins of net ``A``, all on a header."""
    row, one = [("1", "A"), ("2", symbol_net), ("3", "A")], [("5", "X")]
    nets = {"A": "K1.1 K1.3 J1.1", symbol_net: "K1.2 J1.2", "X": "K1.5 J1.3"}
    return {"parts": [_part("K1", "RELAY", "Own:RELAY"),
                      _part("J1", "IO", "Connector_Generic:Conn_01x04")],
            "nets": _nets(**nets),
            "_lib_symbols": _symbol("RELAY", *((one, row) if up else (row, one)))}


@pytest.mark.parametrize(("net", "up"), [("+5V", True), ("GND", False)])
def test_no_signal_runs_through_the_symbol_of_a_pin(tmp_path, monkeypatch, net, up):
    """The search names the net. On the finished sheet it gets a wire round the symbol."""
    spec = _around(net, up)
    result = draw(spec, max_evals=300)
    _faultless(result, spec, tmp_path)
    assert not result.report.faults.get("wire_on_glyph")
    assert not result.report.joined_by_name
    monkeypatch.setattr(layout, "wire_named", lambda _d, _m, _short: set())
    result = draw(spec, max_evals=300)
    _faultless(result, spec, tmp_path)
    assert not result.report.faults.get("wire_on_glyph")
    assert "A" in {n for n, *_ in result.drawing.labels}


@pytest.mark.parametrize(("outer", "up"), [("GND", False), ("+5V", True)])
def test_a_bar_does_not_run_through_the_symbol_of_a_single_pin(tmp_path, outer, up):
    """One other supply pin between two pins of a supply or a ground, as on many modules."""
    row, one = [("1", outer), ("2", "+3V3"), ("3", outer)], [("5", "X")]
    spec = {"parts": [_part("K1", "CHIP", "Own:CHIP"),
                      _part("J1", "IO", "Connector_Generic:Conn_01x04")],
            "nets": _nets(**{outer: "K1.1 K1.3 J1.1", "+3V3": "K1.2 J1.2", "X": "K1.5 J1.3"}),
            "_lib_symbols": _symbol("CHIP", *((one, row) if up else (row, one)))}
    result = draw(spec, max_evals=300)
    _faultless(result, spec, tmp_path)
    assert not {"glyph_on_glyph", "wire_on_glyph"} & set(result.report.faults)


def test_a_supply_that_fails_with_its_rails_off_gets_a_symbol_at_each_pin(monkeypatch):
    """The last resort for a net whose drawing nobody foresaw."""
    seen, real = [], layout._draw

    def tries(*args):
        seen.append((set(args[6]), set(args[7])))
        return real(*args)

    monkeypatch.setattr(layout, "_draw", tries)
    monkeypatch.setattr(layout, "netcheck", lambda _d: set() if seen[-1][1] else {"GND"})
    result = draw(_panel(), max_evals=200)
    assert seen == [(set(), set()), (set(), set()), ({"GND"}, set()), ({"GND"}, {"GND"})]
    pins = [q.at for q in result.drawing.pins("K1") if q.net == "GND"]
    assert sum(1 for n, at, _r in result.drawing.powers if n == "GND" and at in pins) == len(pins)


def test_a_try_that_would_repeat_the_last_one_is_not_made(monkeypatch):
    seen, real = [], layout._draw
    monkeypatch.setattr(layout, "_draw", lambda *a: (seen.append(1), real(*a))[1])
    wrong = {"counts": {}, "wire_on_foreign_pin": [("LINE", "K1.7")]}
    monkeypatch.setattr(layout, "metrics", lambda _d: wrong)
    assert "wire on foreign pin" in draw(_contacts(), max_evals=100).report.declined
    assert len(seen) == 3


# --- the places -------------------------------------------------------------------------------


def test_a_capacitor_on_an_underside_rail_stands_near_its_pin(tmp_path):
    spec = _panel()
    spec["parts"].append(_part("C1", "10uF", "Device:C"))
    for n in spec["nets"]:
        n["nodes"] += {"+12V": [["C1", "1"]], "GND": [["C1", "2"]]}.get(n["name"], [])
    reading = Reading(spec)
    model = Model(reading.source, reading)
    assert model.bank == []
    assert model.under == {"C1": ("K1", "+12V")}
    result = draw(spec, max_evals=300)
    _faultless(result, spec, tmp_path)
    d = result.drawing
    pin = next(q.at for q in d.pins("K1") if q.net == "+12V")
    cap = next(q.at for q in d.pins("C1") if q.net == "+12V")
    assert abs(pin[0] - cap[0]) + abs(pin[1] - cap[1]) < 50


@pytest.mark.parametrize(("free", "chosen"), [
    ({(4, 2), (0, -6)}, (4, 2)),  # equally near: below the pin, though further to the side
    ({(0, 6), (0, -5)}, (0, -5))])  # the nearer one, though above the pin
def test_of_two_places_equally_near_a_pin_the_one_below_is_taken(free, chosen):
    """``free``: where the upper end of the capacitor may go, in grid steps from the pin."""
    half, pin = 2, (50, 40)
    body = SimpleNamespace(xl=1, up=half, xr=1, dn=half)

    def clear(box, _pad):
        x, top = (box[0] + box[2]) / 2, box[1]
        return (round(x / G) - pin[0], round(top / G) - pin[1]) in free

    x, y = _spot(None, SimpleNamespace(clear=clear), body, half, pin)
    assert (x - pin[0], y - half - pin[1]) == chosen


def _bypassed(count):
    """A chip with its supply on the underside, and ``count`` capacitors on that rail."""
    caps = range(1, count + 1)
    return {"parts": [_part("K1", "CHIP", "Own:CHIP"), *(_part(f"C{i}", "100nF", "Device:C")
                                                         for i in caps),
                      _part("J1", "IO", "Connector_Generic:Conn_01x02")],
            "nets": _nets(**{"+3V3": "K1.1 " + " ".join(f"C{i}.1" for i in caps)},
                          GND="K1.2 " + " ".join(f"C{i}.2" for i in caps),
                          D0="K1.3 J1.1", D1="K1.4 J1.2"),
            "_lib_symbols": _symbol("CHIP", [("1", "+3V3"), ("2", "GND")],
                                    [("3", "D0"), ("4", "D1")])}


@pytest.mark.parametrize(("count", "banked"), [(2, False), (3, True), (6, True)])
def test_many_capacitors_of_one_rail_stay_in_one_bank(tmp_path, count, banked):
    spec = _bypassed(count)
    reading = Reading(spec)
    model = Model(reading.source, reading)
    assert (len(model.bank), len(model.under)) == ((count, 0) if banked else (0, count))
    result = draw(spec, max_evals=300)
    _faultless(result, spec, tmp_path)
    if banked:
        assert len({result.drawing.parts[f"C{i}"].at_mm[1] for i in range(1, count + 1)}) == 1


def test_a_neighbour_keeps_clear_of_the_outer_wires_of_a_group():
    clear = functools.partial(clear_of, [(0, 0, 20, 30), (20, 10, 28, 20)])
    assert clear(25, [(0, 21, 0, 40)]) == 25  # beside the box, below the wires
    assert clear(25, [(0, 5, 0, 15)]) == 29  # level with the wires
    assert clear(28, [(0, 5, 0, 15)]) == 29  # its name would end on the wire
    assert clear(25, [(0, 21, 0, 40)], [(-8, 25, 0, 28)]) == 29  # its own wires reach the box


# --- the same prices, sooner ------------------------------------------------------------------


@pytest.mark.parametrize("loops", [set(), {"n1", "n4"}])
def test_the_price_of_many_tracks_is_that_of_every_pair(loops):
    rng = random.Random(366)
    for _ in range(40):
        info = {}
        for k in range(rng.randint(6, 12)):
            left, right = (sorted({float(rng.randint(0, 25)) for _ in range(rng.randint(1, 3))})
                           for _side in "LR")
            info[f"n{k}"] = (left, right, min(left + right), max(left + right))
        nets = [n for n in info if info[n][2] != info[n][3]]
        price = {(a, b): _track_pair(info[a], info[b]) * (4 if loops & {a, b} else 1)
                for a, b in itertools.permutations(nets, 2)}
        order = sorted(nets, key=lambda a, c=price, ns=nets: sum(c[a, b] - c[b, a]
                                                                for b in ns if b != a))
        rough = sum(price[q] for q in itertools.combinations(order, 2))
        assert _many_tracks(info, nets, loops) == (rough, tuple(order))
        more, tracks = _many_tracks(info, nets, loops, apart=True)
        assert sorted(tracks) == sorted(nets)
        assert more == sum(price[q] for q in itertools.combinations(tracks, 2))
        # two wires may be on one row: another order is taken where it costs less (#1006)
        assert tracks == tuple(order) or more < rough >= ONE_ROW


def test_what_never_changes_is_priced_once(monkeypatch):
    """The cost of a pin order and the weight of a wire pair are the same in every arrangement."""
    reading = Reading(_lines())
    model = Model(reading.source, reading)
    solver = Solver(model, Builder(model), list(model.nodes))
    orders, weights = [], []
    ribbon, weight = cost._ribbon, _Rows._weight
    monkeypatch.setattr(cost, "_ribbon", lambda sv, pl, k: (
        orders.append((id(pl), k)), ribbon(sv, pl, k))[1])
    monkeypatch.setattr(_Rows, "_weight", lambda rows, n, ends, loop: (
        weights.append((n, ends)), weight(rows, n, ends, loop))[1])
    improve(solver, 300)
    assert orders
    assert weights
    assert len(orders) == len(set(orders))
    assert len(weights) == len(set(weights))


def test_a_right_sheet_stays_when_the_time_ends_in_a_try_for_its_texts(monkeypatch):
    """Its faults were counted once more at the end, which needs time as well (review of #1123)."""
    one, tries = layout._Tries._one, []

    def _one(self, *args):
        tries.append(self.again)
        if len(tries) > 1:
            monkeypatch.setattr(clock, "check", _late)
            monkeypatch.setattr(layout, "metrics", _late)
            raise clock.OutOfTimeError
        bad, _faults, d, m = one(self, *args)
        return bad, {"text_on_body": ["R1"], "counts": {}}, d, m

    monkeypatch.setattr(layout._Tries, "_one", _one)
    assert draw(_filters(), max_seconds=600).drawing is not None
    assert tries == [0, 1]


def _late(*_args):
    raise clock.OutOfTimeError


def test_what_makes_a_sheet_nicer_has_a_share_of_the_time_and_ends_on_request():
    assert clock.share_of_rest(0.5) == float("inf")
    with clock.limit(time.monotonic(), 60):
        assert 30 < clock.share_of_rest(0.5) - time.monotonic() < 40
        assert not layout._enough(Stop())()
        assert layout._enough(Stop(asked=lambda: True))()
    with clock.limit(time.monotonic() - 100, 60):
        assert layout._enough(Stop())()
