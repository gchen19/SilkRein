"""SR-2472 — when the whole-residual cooperative finish is refused, finish the
residual one net at a time.

On solar_charger under Freerouting 2.5.0 the batch finish closes 114 -> 51 and
is refused for 10 ``starved_thermal`` errors no rollback can attribute; SWDIO
alone was adoptable. Route-free: the order, the adopt/refuse rule against the
CURRENT accepted board, the rollback, the caps, the off switch, and the
orchestrator / ``cooperative_route`` wiring, all driven by a scripted router
and a scripted DRC.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from kicad_mcp.autorouter import cooperative as coop_mod
from kicad_mcp.autorouter import orchestrator
from kicad_mcp.autorouter import per_net_finish as pnf

from .test_finish_adoption_1864 import BOARD, GOOD_FINISH, ScriptedCli, StubBackend, _rep
from .test_finish_adoption_1864 import board as board


def _open(net: str, a: tuple[float, float], b: tuple[float, float]) -> dict:
    return {"items": [{"description": f"Pad 1 [{net}] of R1", "pos": {"x": a[0], "y": a[1]}},
                      {"description": f"Pad 2 [{net}] of R2", "pos": {"x": b[0], "y": b[1]}}]}


def _report(opens: list[dict] | int, errors: dict | None = None) -> dict:
    rep = _rep(errors or {}, 0)
    rep["unconnected_items"] = (opens if isinstance(opens, list)
                                else [_open(f"PAD{i}", (0, 0), (1, 0)) for i in range(opens)])
    return rep


def _seg(net: str, tag: str) -> str:
    return (f'\t(segment\n\t\t(start 1 1)\n\t\t(end 2 2)\n\t\t(width 0.2)\n'
            f'\t\t(layer "F.Cu")\n\t\t(net "{net}")\n\t\t(uuid "{tag}")\n\t)\n')


def _append(src: Path, dst: Path, blocks: str) -> None:
    text = src.read_text()
    end = text.rstrip().rfind(")")
    dst.write_text(text[:end] + blocks + ")\n")


class FakeRouter:
    """``route_one`` that appends one segment of the routed net, unless told the
    net fails or adds nothing. Records the board each net was routed FROM."""

    def __init__(self, fail=(), empty=()):
        self.fail, self.empty, self.calls = set(fail), set(empty), []

    def __call__(self, board, out, net, timeout_s):
        self.calls.append((net, Path(board).read_text(), timeout_s))
        if net in self.fail:
            return False, "boom"
        _append(Path(board), Path(out), "" if net in self.empty else _seg(net, f"krt-{net}"))
        return True, None


def _grader(by_net: dict[str, dict]):
    """Grade a candidate by the newest ``krt-<net>`` segment it carries."""
    seen = []

    def grade(board):
        text = Path(board).read_text()
        seen.append(Path(board).name)
        net = max((n for n in by_net if f'"krt-{n}"' in text),
                  key=lambda n: text.index(f'"krt-{n}"'))
        return by_net[net]
    grade.seen = seen
    return grade


@pytest.fixture
def pcb(tmp_path):
    p = tmp_path / "in" / "vd.kicad_pcb"
    p.parent.mkdir()
    shutil.copy(BOARD, p)
    p.with_suffix(".kicad_pro").write_text('{"rules": "input"}')
    return p


# --------------------------------------------------------------------------
# order + settings
# --------------------------------------------------------------------------

def test_open_items_are_counted_and_measured_per_net():
    rep = _report([_open("A", (0, 0), (3, 4)), _open("A", (0, 0), (0, 1)),
                   _open("B", (0, 0), (10, 0))])
    assert pnf.open_items_by_net(rep) == {"A": {"opens": 2, "ratsnest_mm": 6.0},
                                          "B": {"opens": 1, "ratsnest_mm": 10.0}}


def test_order_is_batch_closed_then_shortest_mean_open_then_most_opens_then_name():
    rep = _report([_open("LONG", (0, 0), (30, 0)), _open("SHORT", (0, 0), (2, 0)),
                   _open("TWO", (0, 0), (2, 0)), _open("TWO", (0, 0), (2, 0)),
                   _open("B2", (0, 0), (2, 0)), _open("UNCLOSED", (0, 0), (0.5, 0)),
                   *[_open("RAIL", (0, 0), (1, 0)) for _ in range(16)]])
    rows = pnf.order_nets(["LONG", "UNCLOSED", "TWO", "SHORT", "B2", "SHORT", "ZERO", "RAIL"],
                          rep, batch_closed=["LONG", "TWO", "SHORT", "B2", "ZERO", "RAIL"])
    # RAIL: 16 opens, 16 mm in all but 1 mm each — it goes before the single
    # 2 mm opens. TWO, B2 and SHORT are all 2 mm each: more opens first, then name.
    assert [r["net"] for r in rows] == ["ZERO", "RAIL", "TWO", "B2", "SHORT", "LONG", "UNCLOSED"]
    assert rows[1]["mean_open_mm"] == 1.0 and rows[1]["ratsnest_mm"] == 16.0
    assert rows[0]["opens"] == 0 and rows[-1]["batch_closed"] is False
    # deterministic: same inputs, same order, whatever the candidate order
    again = pnf.order_nets(["RAIL", "SHORT", "B2", "ZERO", "TWO", "LONG", "UNCLOSED"], rep,
                           batch_closed=["B2", "SHORT", "LONG", "TWO", "ZERO", "RAIL"])
    assert again == rows


@pytest.mark.parametrize("option, expect", [
    (None, {"max_nets": pnf.DEFAULT_MAX_NETS, "budget_s": pnf.DEFAULT_BUDGET_S}),
    (True, {"max_nets": pnf.DEFAULT_MAX_NETS, "budget_s": pnf.DEFAULT_BUDGET_S}),
    ({"max_nets": 3}, {"max_nets": 3, "budget_s": pnf.DEFAULT_BUDGET_S}),
    ({"budget_s": 5.0, "max_nets": None}, {"max_nets": pnf.DEFAULT_MAX_NETS, "budget_s": 5.0}),
])
def test_settings_are_on_by_default_and_a_dict_overrides(option, expect):
    cfg = pnf.settings(option)
    assert {k: cfg[k] for k in expect} == expect


@pytest.mark.parametrize("option", [False, {"enabled": False}])
def test_the_off_switch(option, pcb, tmp_path):
    assert pnf.settings(option) is None
    router = FakeRouter()
    fin = {"classification": {"finish": ["A"]}, "closed": ["A"]}
    out = pnf.after_refusal(pcb, pcb, fin, base_report=_report([_open("A", (0, 0), (1, 0))]),
                            grade=_grader({}), workdir=tmp_path, option=option,
                            route_one=router)
    assert out == (None, None) and router.calls == []


def test_nothing_to_try_is_not_a_run(pcb, tmp_path):
    router = FakeRouter()
    assert pnf.after_refusal(pcb, pcb, {"closed": []}, base_report=_report(1),
                             grade=_grader({}), workdir=tmp_path, route_one=router) == (None, None)
    assert router.calls == []


# --------------------------------------------------------------------------
# the loop: rule, rollback, caps
# --------------------------------------------------------------------------

def _opens(*nets):
    return [_open(n, (0, 0), (i + 1, 0)) for i, n in enumerate(nets)]


def test_each_net_is_judged_against_the_current_accepted_board_and_refusals_roll_back(
        pcb, tmp_path):
    """SWDIO closes cleanly (5 -> 4). MCU_RESET closes but adds a starved
    thermal — refused, and its copper is gone from every later board. DISP
    gets to 4: fewer than the ORIGINAL 5 but not fewer than the accepted 4 —
    refused. VBAT closes to 3, adopted on top of SWDIO."""
    base = _report(_opens("SWDIO", "MCU_RESET", "DISP", "VBAT", "X"), {"clearance": 1})
    grade = _grader({
        "SWDIO": _report(4, {"clearance": 1}),
        "MCU_RESET": _report(3, {"clearance": 1, "starved_thermal": 1}),
        "DISP": _report(4, {"clearance": 1}),
        "VBAT": _report(3, {"clearance": 1}),
    })
    router = FakeRouter(fail={"X"})
    before = pcb.read_bytes()
    board, s = pnf.run_per_net_finish(pcb, pcb, base_report=base,
                                      candidates=["SWDIO", "MCU_RESET", "DISP", "VBAT", "X"],
                                      grade=grade, route_one=router, workdir=tmp_path)
    rows = {r["net"]: r for r in s["nets"]}
    assert [r["net"] for r in s["nets"]] == ["SWDIO", "MCU_RESET", "DISP", "VBAT", "X"]
    assert rows["SWDIO"]["outcome"] == "adopted"
    assert rows["MCU_RESET"]["outcome"] == "refused"
    assert rows["MCU_RESET"]["errors_added_by_type"] == {"starved_thermal": 1}
    assert "ADDS DRC errors" in rows["MCU_RESET"]["reason"]
    assert rows["DISP"]["outcome"] == "refused" and "routes no more" in rows["DISP"]["reason"]
    assert (rows["DISP"]["unconnected_before"], rows["DISP"]["unconnected_after"]) == (4, 4)
    assert rows["VBAT"]["outcome"] == "adopted"
    assert rows["X"]["outcome"] == "refused" and rows["X"]["reason"] == "router failed: boom"
    assert rows["X"]["unconnected_after"] is None
    # what each net was routed FROM: the accepted board, never a refused one
    routed_from = {net: text for net, text, _ in router.calls}
    assert '"krt-SWDIO"' in routed_from["MCU_RESET"]
    assert '"krt-MCU_RESET"' not in routed_from["DISP"]
    assert '"krt-MCU_RESET"' not in routed_from["VBAT"]
    shipped = board.read_text()
    assert '"krt-SWDIO"' in shipped and '"krt-VBAT"' in shipped
    assert '"krt-MCU_RESET"' not in shipped and '"krt-DISP"' not in shipped
    assert s["adopted_nets"] == ["SWDIO", "VBAT"]
    assert (s["tried"], s["adopted"], s["refused"], s["not_tried"]) == (5, 2, 3, 0)
    assert (s["unconnected_before"], s["unconnected_after"]) == (5, 3)
    assert s["errors_by_type_before"] == s["errors_by_type_after"] == {"clearance": 1}
    assert s["stopped_by"] is None
    assert pcb.read_bytes() == before                     # the input is never written
    assert board.parent == tmp_path


def test_a_net_the_router_adds_nothing_to_is_refused_without_a_drc(pcb, tmp_path):
    grade = _grader({"A": _report(0)})
    board, s = pnf.run_per_net_finish(pcb, pcb, base_report=_report(_opens("A")),
                                      candidates=["A"], grade=grade,
                                      route_one=FakeRouter(empty={"A"}), workdir=tmp_path)
    assert board is None and grade.seen == []
    assert s["nets"][0]["outcome"] == "refused"
    assert s["nets"][0]["reason"] == "router added no copper"


def test_no_adoption_returns_no_board(pcb, tmp_path):
    grade = _grader({"A": _report(1, {"starved_thermal": 1})})
    board, s = pnf.run_per_net_finish(pcb, pcb, base_report=_report(_opens("A")),
                                      candidates=["A"], grade=grade, route_one=FakeRouter(),
                                      workdir=tmp_path)
    assert board is None and s["adopted_nets"] == [] and s["unconnected_after"] == 1


def test_a_net_with_no_open_item_is_reported_and_not_routed(pcb, tmp_path):
    router = FakeRouter()
    _, s = pnf.run_per_net_finish(pcb, pcb, base_report=_report(_opens("A")),
                                  candidates=["GHOST"], grade=_grader({}), route_one=router,
                                  workdir=tmp_path)
    assert router.calls == [] and s["tried"] == 0
    assert s["nets"][0]["outcome"] == "not_tried" and "no open item" in s["nets"][0]["reason"]


def test_the_net_count_cap(pcb, tmp_path):
    grade = _grader({"A": _report(2), "B": _report(1), "C": _report(0)})
    router = FakeRouter()
    board, s = pnf.run_per_net_finish(pcb, pcb, base_report=_report(_opens("A", "B", "C")),
                                      candidates=["A", "B", "C"], grade=grade,
                                      route_one=router, workdir=tmp_path, max_nets=2)
    assert [c[0] for c in router.calls] == ["A", "B"]
    assert [r["outcome"] for r in s["nets"]] == ["adopted", "adopted", "not_tried"]
    assert s["stopped_by"] == "max_nets" and s["not_tried"] == 1
    assert s["nets"][2]["reason"] == "budget: stopped by max_nets"
    assert s["unconnected_after"] == 1 and '"krt-C"' not in board.read_text()


def test_the_wall_clock_cap_starts_no_new_net_and_bounds_the_router(pcb, tmp_path):
    now = [0.0]

    def clock():
        return now[0]

    class SlowRouter(FakeRouter):
        def __call__(self, board, out, net, timeout_s):
            now[0] += 40.0
            return super().__call__(board, out, net, timeout_s)

    grade = _grader({"A": _report(2), "B": _report(1), "C": _report(0)})
    router = SlowRouter()
    _, s = pnf.run_per_net_finish(pcb, pcb, base_report=_report(_opens("A", "B", "C")),
                                  candidates=["A", "B", "C"], grade=grade, route_one=router,
                                  workdir=tmp_path, budget_s=70.0, net_timeout_s=50.0,
                                  clock=clock)
    assert [c[0] for c in router.calls] == ["A", "B"]          # B starts at 40 s < 70 s
    assert [c[2] for c in router.calls] == [50.0, 30.0]       # B gets what is left
    assert s["stopped_by"] == "budget_s" and s["nets"][2]["outcome"] == "not_tried"


# --------------------------------------------------------------------------
# wiring: autoroute(cooperative=True) and cooperative_route
# --------------------------------------------------------------------------

def _refused_batch(monkeypatch, *, classification=("VIN", "VOUT")):
    """A batch finish that is refused (adds a starved thermal no rollback can
    name), with a classification so the fallback has candidates."""
    def finish(pcb_in, *, out_pcb, route_nets, sidecar_src, cli, timeout_s):
        _append(Path(pcb_in), Path(out_pcb), GOOD_FINISH)
        return {"stage": "krt_finished", "backend": "krt-stub", "finished": True,
                "pcb_out": str(out_pcb), "closed": ["VIN", "VOUT"], "needs_placement": [],
                "classification": {"finish": list(classification), "needs_placement": [],
                                   "detail": {}}}
    monkeypatch.setattr(coop_mod, "krt_finish_residual", finish)


def _wire_router(monkeypatch, router):
    monkeypatch.setattr(pnf, "krt_route_one", lambda backend, opts: router)
    monkeypatch.setattr("kicad_mcp.autorouter.routability.KiCadRoutingToolsBackend",
                        lambda *a, **k: object())


_TWO_OPENS = [_open("VIN", (0, 0), (1, 0)), _open("VOUT", (0, 0), (5, 0))]


def test_autoroute_falls_back_per_net_when_the_batch_is_refused(board, monkeypatch, tmp_path):
    _refused_batch(monkeypatch)
    router = FakeRouter()
    _wire_router(monkeypatch, router)
    ScriptedCli.reports = {
        "routed.coopcount.kicad_pcb": _report(_TWO_OPENS),
        "finished.coopcount.kicad_pcb": _report(0, {"starved_thermal": 3}),
        "pernet.000.coopcount.kicad_pcb": _report(1),                       # VIN: clean
        "pernet.001.coopcount.kicad_pcb": _report(0, {"starved_thermal": 1}),  # VOUT: no
        "vd.routed.kicad_pcb": _report(1),
    }
    out = tmp_path / "ship" / "vd.routed.kicad_pcb"
    r = orchestrator.autoroute(board, StubBackend(), cooperative=True, out_pcb=out)
    c = r["cooperative"]
    assert c["adopted"] is False                         # the batch verdict is unchanged
    pn = c["per_net_finish"]
    assert pn["adopted_nets"] == ["VIN"] and pn["unconnected_after"] == 1
    shipped = out.read_text()
    assert '"krt-VIN"' in shipped and '"krt-VOUT"' not in shipped
    assert "krt-good" not in shipped                     # the refused batch copper
    assert r["unconnected_after"] == 1 and r["drc_errors_by_type"] == {}
    assert r.get("adopted_with_violations") is None
    graded = {rf for n, rf in ScriptedCli.seen if "pernet" in n and not n.startswith("refill")}
    assert graded == {board.resolve()}                   # against the input's rules


def test_autoroute_off_switch_leaves_the_refused_result_alone(board, monkeypatch, tmp_path):
    _refused_batch(monkeypatch)
    router = FakeRouter()
    _wire_router(monkeypatch, router)
    ScriptedCli.reports = {"routed.coopcount.kicad_pcb": _report(_TWO_OPENS),
                           "finished.coopcount.kicad_pcb": _report(0, {"starved_thermal": 3})}
    out = tmp_path / "ship" / "vd.routed.kicad_pcb"
    r = orchestrator.autoroute(board, StubBackend(), cooperative=True, out_pcb=out,
                               options={"per_net_finish": False})
    assert "per_net_finish" not in r["cooperative"] and router.calls == []
    assert "krt-" not in out.read_text()


def test_an_adopted_batch_never_runs_the_fallback(board, monkeypatch, tmp_path):
    _refused_batch(monkeypatch)
    router = FakeRouter()
    _wire_router(monkeypatch, router)
    ScriptedCli.reports = {"routed.coopcount.kicad_pcb": _report(_TWO_OPENS),
                           "finished.coopcount.kicad_pcb": _report(0)}
    out = tmp_path / "ship" / "vd.routed.kicad_pcb"
    r = orchestrator.autoroute(board, StubBackend(), cooperative=True, out_pcb=out)
    assert r["cooperative"]["adopted"] is True and "per_net_finish" not in r["cooperative"]
    assert router.calls == [] and "krt-good" in out.read_text()


def test_cooperative_route_falls_back_per_net_too(tmp_path, monkeypatch):
    from kicad_mcp.autorouter.base import AutorouterResult
    pcb = tmp_path / "vd.kicad_pcb"
    shutil.copy(BOARD, pcb)

    class FR:
        name, version = "fr", "x"

        def available(self):
            return True, None

        def route_pcb(self, pcb_in, out, options=None, timeout_s=0):
            shutil.copy(pcb_in, out)
            return AutorouterResult(ok=True, backend="fr", stats={})

    class KRT:
        name, version = "krt", "y"

        def available(self):
            return True, None

        def route_pcb(self, pcb_in, out, nets=None, locked_nets=None, options=None,
                      timeout_s=0):
            _append(Path(pcb_in), Path(out), GOOD_FINISH)
            return AutorouterResult(ok=True, backend="krt", stats={})

    reports = {"routed.coopcount.kicad_pcb": _report(_TWO_OPENS),
               "finished.coopcount.kicad_pcb": _report(0, {"starved_thermal": 2}),
               "pernet.000.coopcount.kicad_pcb": _report(1),
               "pernet.001.coopcount.kicad_pcb": _report(1, {"starved_thermal": 1})}

    class Cli:
        def drc(self, board, schematic_parity=False, rules_from=None, report_path=None):
            from types import SimpleNamespace
            name = Path(board).name
            return SimpleNamespace(report=next(
                (r for s, r in reports.items() if name.endswith(s)), _report(0)))

        def refill_zones(self, board, rules_from=None):
            pass

    router = FakeRouter()
    monkeypatch.setattr(pnf, "krt_route_one", lambda backend, opts: router)
    monkeypatch.setattr(coop_mod, "list_unrouted_nets",
                        lambda b, cli=None: {"nets": [{"name": "VIN"}, {"name": "VOUT"}]})
    monkeypatch.setattr(coop_mod, "diagnose_routability",
                        lambda *a, **k: {"ok": True, "placement_bound": [], "failed": []})
    out = tmp_path / "out" / "routed.kicad_pcb"
    r = coop_mod.cooperative_route(pcb, out_pcb=out, fr_backend=FR(), krt_backend=KRT(),
                                   cli=Cli())
    assert r["stage"] == "per_net_finished"
    assert r["adoption"]["adopted"] is False
    assert r["adoption"]["per_net_finish"]["adopted_nets"] == ["VIN"]
    shipped = Path(r["pcb_out"])
    assert shipped.name == "routed.per_net.kicad_pcb" and '"krt-VIN"' in shipped.read_text()
    assert Path(r["adoption"]["rejected_pcb"]).read_text().count("krt-good") == 1
    off = coop_mod.cooperative_route(pcb, out_pcb=tmp_path / "off" / "routed.kicad_pcb",
                                     fr_backend=FR(), krt_backend=KRT(), cli=Cli(),
                                     per_net_finish=False)
    assert off["stage"] == "krt_finish_rejected" and "per_net_finish" not in off["adoption"]


def test_track_copper_on_a_plane_layer_is_refused_without_a_drc(pcb, tmp_path):
    """SR-1824: solar's VBUS came back from KRT on the In1.Cu GND plane."""
    class OnPlane(FakeRouter):
        def __call__(self, board, out, net, timeout_s):
            self.calls.append((net, "", timeout_s))
            _append(Path(board), Path(out), _seg(net, f"krt-{net}").replace('"F.Cu"', '"In1.Cu"'))
            return True, None

    grade = _grader({"VBUS": _report(0)})
    board, s = pnf.run_per_net_finish(pcb, pcb, base_report=_report(_opens("VBUS")),
                                      candidates=["VBUS"], grade=grade, route_one=OnPlane(),
                                      workdir=tmp_path, plane_layers=["In1.Cu"])
    assert board is None and grade.seen == []
    assert s["nets"][0]["reason"] == (
        "router laid track copper on plane layer(s) {'In1.Cu': 1}")
    # the same copper with no plane layer named is graded (and here adopted)
    board, s = pnf.run_per_net_finish(pcb, pcb, base_report=_report(_opens("VBUS")),
                                      candidates=["VBUS"], grade=grade, route_one=OnPlane(),
                                      workdir=tmp_path)
    assert board is not None and s["adopted_nets"] == ["VBUS"]
