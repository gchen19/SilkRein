"""#143: one table of router dials, and a channel that carries them to every router."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.route import dials as d
from silkrein.route import router_settings as rs
from silkrein.route.autorouter import trouting_launch
from silkrein.route.autorouter.base import list_backends
from silkrein.route.autorouter.engines import known_engines
from silkrein.route.autorouter.external import BUILTIN_SPECS, make_backend
from silkrein.route.autorouter.freerouting import freerouting_cli_args
from silkrein.route.intent import intent_from_dict, validate_intent
from silkrein.route.intent_route import route_with_intent

EMPTY = '(kicad_pcb (version 20241229) (generator "t")\n (net 0 "")\n (net 1 "A")\n)\n'


def _codes(block) -> dict[str, str]:
    return {e["path"]: e["code"] for e in validate_intent({"dials": block})[1]}


# --- the table ------------------------------------------------------------------

def test_every_dial_names_a_known_cause_and_a_known_router():
    for dial in d.DIALS:
        assert set(dial.treats) <= set(d.CAUSES), dial.set
        assert dial.routers, dial.set
        assert set(dial.routers) <= set(d.ROUTERS), dial.set
    assert len({x.set for x in d.DIALS}) == len(d.DIALS)


def test_the_table_and_the_intent_have_the_same_run_dials():
    assert {x.name for x in d.DIALS if x.set.startswith("dials.")} == set(d.RUN_DIALS)


def test_every_field_the_table_names_is_accepted_by_the_intent():
    region = {"name": "r", "layer": "*", "polygon_mm": [[0, 0], [1, 0], [1, 1]]}
    example = {"objective": {"vias": 2, "bends": 2}, "net_order": ["A"], "corridors": [
        {**region, "nets": ["A"], "cost": 1}], "keepouts": [{**region, "hard": True}],
        "net_classes": [{"name": "c", "nets": ["A"], "clearance_mm": 0.2, "priority": 1,
                         "via_diameter_mm": 0.5, "via_drill_mm": 0.3}]}
    assert validate_intent(example)[1] == []
    for dial in d.DIALS:
        if not dial.set.startswith("dials."):
            assert dial.set.split("[")[0].split(".")[0] in example, dial.set


def test_every_cause_an_agent_can_act_on_has_a_dial():
    # a covered pad is the footprint's fault: no dial treats it
    assert {c for c in d.CAUSES if not d.treating(c)} == {"covered_pad"}
    assert [x.set for x in d.treating("plane_layer", "gridless")] == []
    assert "dials.confirm_pour" in [x.set for x in d.treating("pour_gap", "krt")]


def test_router_backends_serves_the_table():
    rows = {r["name"]: r for r in list_backends() if "capabilities" in r}
    assert rows["kicad-routing-tools"]["engine"] == "krt"
    fr = {x["set"]: x for x in rows["freerouting"]["dials"]}
    assert fr["objective.vias"]["native"] == {
        "native": "--router.scoring.via_costs", "default": 50, "unit": "router units"}
    assert "objective.bends" not in fr and "net_order" not in fr
    assert all(x["what"] and x["set"] for r in rows.values() for x in r["dials"])
    assert len(json.dumps([r["dials"] for r in rows.values()])) < 40_000


# --- the intent's dials block ---------------------------------------------------

def test_a_full_block_is_accepted_and_survives_json():
    block = {"engine": "best", "best_arms": ["krt", "trouting"], "timeout_s": 900, "tries": 2,
             "allow_plane_layer_routing": True, "confirm_pour": 0.2, "fanout": "bga",
             "via_in_pad": True}
    intent = intent_from_dict({"dials": block})
    assert intent.dials.given() == {**block, "best_arms": ("krt", "trouting")}
    assert intent_from_dict(json.loads(intent.to_json())) == intent
    assert not intent.is_empty()
    assert intent.dials.route_kwargs() == {
        "timeout_s": 900.0, "allow_plane_layer_routing": True, "fanout": "bga",
        "confirm_pour": True, "confirm_width_mm": 0.2,
        "fanout_options": {"allow_via_in_pad": True}}


@pytest.mark.parametrize("block,errors", [
    ({"via_cost": 3}, {"dials.via_cost": "unknown_field"}),
    ({"engine": "autorouter9"}, {"dials.engine": "not_a_choice"}),
    ({"best_arms": ["krt", "best"]}, {"dials.best_arms[1]": "not_a_choice"}),
    ({"timeout_s": 5}, {"dials.timeout_s": "out_of_range"}),
    ({"timeout_s": "900"}, {"dials.timeout_s": "not_a_number"}),
    ({"tries": 99}, {"dials.tries": "out_of_range"}),
    ({"tries": 1.5}, {"dials.tries": "not_an_int"}),
    ({"confirm_pour": -1}, {"dials.confirm_pour": "not_positive"}),
    ({"allow_plane_layer_routing": 1}, {"dials.allow_plane_layer_routing": "not_a_bool"}),
    ({"fanout": "all of it"}, {"dials.fanout": "not_a_choice"}),
    ({"via_in_pad": True}, {"dials.via_in_pad": "needs_fanout"}),
    ([1], {"dials": "not_an_object"}),
])
def test_a_bad_dial_is_refused_by_name(block, errors):
    assert _codes(block) == errors


def test_an_empty_block_is_no_block():
    assert intent_from_dict({"dials": {}}).is_empty()
    assert intent_from_dict({"dials": {"tries": None}}).dials is None


def test_each_engine_is_a_legal_dial_value():
    for e in known_engines():
        assert _codes({"engine": e}) == {}


# --- prices on each command line --------------------------------------------------

def _settings(objective: dict | None = None, dials: dict | None = None):
    data = {k: v for k, v in (("objective", objective), ("dials", dials)) if v}
    return rs.compile_settings(intent_from_dict(data))


def test_freerouting_gets_the_price_and_its_own_report_is_read_back(tmp_path):
    settings, ign = _settings({"vias": 5.0})
    assert (settings.via_price, ign) == (5.0, [])
    with rs.settings_active(settings) as log, rs.running("best"):
        opts = rs.freerouting_options({"extra": ["--x"]}, (2, 6, 0))
        args = freerouting_cli_args("2.6.0", tmp_path / "a.dsn", tmp_path / "a.ses", tmp_path, opts)
        assert args[-2:] == ["--x", "--router.scoring.via_costs=250"]
        (snap,) = rs.freerouting_snapshot_args(tmp_path, (2, 6, 0))
        Path(snap.split("=", 1)[1]).write_text(json.dumps(
            {"settings_snapshot": {"scoring": {"via_costs": 250}}}))
        rs.freerouting_read_back(tmp_path)
    assert log == [{"router": "freerouting", "arm": "best", "set": "objective.vias",
                    "native": "--router.scoring.via_costs", "sent": 250, "confirmed": 250}]


def test_freerouting_without_a_report_or_too_old_says_so(tmp_path):
    with rs.settings_active(_settings({"vias": 5.0})[0]) as log:
        assert rs.freerouting_snapshot_args(tmp_path, (2, 5, 0)) == []
        rs.freerouting_options({}, (2, 5, 0))
        rs.freerouting_read_back(tmp_path)
        assert rs.freerouting_options({"a": 1}, (2, 2, 4)) == {"a": 1}
    assert (log[0]["sent"], log[0]["confirmed"]) == (250, None)
    assert log[1]["sent"] is None and "older than 2.5" in log[1]["ignored"]


@pytest.mark.parametrize("objective", [None, {"vias": 2.0, "length": 2.0}])
def test_no_price_changes_no_command_line(tmp_path, objective):
    argv = ["python", "/x/trouting.py", "in"]
    with rs.settings_active(_settings(objective)[0]) as log:
        assert rs.freerouting_options({"a": 1}, (2, 6, 0)) == {"a": 1}
        assert rs.freerouting_snapshot_args(tmp_path, (2, 6, 0)) == []
        assert rs.external_argv("trouting", Path("/x/trouting.py"), argv, tmp_path) == argv
        assert rs.external_argv("gridless", Path("/x/g"), argv, tmp_path) == argv
        assert rs.external_options("trouting", {}, ["{tries}"]) == {}
    assert log == []


def test_outside_an_intent_nothing_is_sent(tmp_path):
    assert rs.freerouting_options({"a": 1}, (2, 6, 0)) == {"a": 1}
    assert rs.external_argv("trouting", Path("/x/t.py"), ["/x/t.py"], tmp_path) == ["/x/t.py"]
    rs.freerouting_read_back(tmp_path)
    rs.external_read_back("trouting", "best: via cost 8.0")


def test_a_price_nobody_tried_is_clamped_and_reported():
    settings, ign = _settings({"vias": 1000.0})
    assert settings.via_price == d.PRICE_RANGE[1]
    assert [i["field"] for i in ign] == ["objective.vias"]
    assert _settings({"vias": 0.0})[0].via_price == d.PRICE_RANGE[0]
    settings, ign = _settings({"length": 0.0, "bends": 2.0})
    assert settings.via_price is None
    assert {i["field"] for i in ign} == {"objective.length", "objective.bends"}


def _trouting(tmp_path: Path) -> Path:
    """A stand-in Trouting: prints the setups and options it was left with."""
    root = tmp_path / "src"
    (root / "trouting").mkdir(parents=True)
    (root / "trouting" / "__init__.py").write_text("")
    (root / "trouting" / "router.py").write_text("class Options:\n    spoke_cost = 0.0\n")
    (root / "trouting" / "cli.py").write_text(
        "import sys\nfrom trouting import router\nSETUPS = [(8.0, 2.5), (11.0, 2.5)]\n"
        "def main():\n"
        "    for v, _ in SETUPS: print(f'  setup via {v}, plane 1: 0 unrouted')\n"
        "    print(f'best: via cost {SETUPS[0][0]}, plane cost 1')\n"
        "    print('spoke', router.Options.spoke_cost, sys.argv)\n")
    exe = root / "trouting.py"
    exe.write_text("")
    return exe


def test_trouting_runs_through_the_launcher_with_every_setup_repriced(tmp_path):
    exe = _trouting(tmp_path)
    argv = [sys.executable, str(exe), "in.kicad_pcb", "--tries", "2"]
    settings, _ = _settings({"vias": 5.0}, {"tries": 2})
    with rs.settings_active(settings) as log:
        assert rs.external_options("trouting", {"jobs": 4}, ["--tries", "{tries}"]) == {
            "jobs": 4, "tries": 2}
        new = rs.external_argv("trouting", exe, argv, tmp_path)
        run = subprocess.run(new, capture_output=True, text=True, check=True, cwd=tmp_path)
        rs.external_read_back("trouting", run.stdout)
    assert "setup via 40.0" in run.stdout and "setup via 55.0" in run.stdout
    assert f"['{exe}', 'in.kicad_pcb', '--tries', '2']" in run.stdout
    rows = {r["set"]: (r["sent"], r["confirmed"]) for r in log}
    assert rows == {"dials.tries": (2, 2), "objective.vias": (5.0, "via cost 40 won")}


def test_the_launcher_refuses_a_setting_trouting_does_not_have(tmp_path):
    exe = _trouting(tmp_path)
    settings = tmp_path / "s.json"

    def run(options):
        settings.write_text(json.dumps({"options": options}))
        return subprocess.run([sys.executable, trouting_launch.__file__, exe, settings, "x"],
                              capture_output=True, text=True, check=False)
    assert "spoke 3.0" in run({"spoke_cost": 3.0}).stdout
    bad = run({"nope": 1})
    assert bad.returncode != 0 and "no setting 'nope'" in bad.stderr


def test_a_trouting_that_is_not_a_checkout_keeps_its_prices_and_says_so(tmp_path):
    exe = tmp_path / "wrapper.py"
    argv = ["python", str(exe), "in"]
    with rs.settings_active(_settings({"vias": 5.0})[0]) as log:
        assert rs.external_argv("trouting", exe, argv, tmp_path) == argv
    assert log[0]["sent"] is None and "not a plain checkout" in log[0]["ignored"]


def test_gridless_gets_a_settings_file(tmp_path):
    with rs.settings_active(_settings({"vias": 0.5})[0]) as log:
        argv = rs.external_argv("gridless", Path("/g"), ["/g", "route"], tmp_path)
    assert argv[:3] == ["/g", "route", "-c"]
    assert Path(argv[3]).read_text() == "[via]\ncost = 6.000\n"
    assert (log[0]["sent"], log[0]["confirmed"]) == (6.0, None)


def test_the_external_backend_uses_the_channel(tmp_path, monkeypatch):
    """The product's own runner, not only the helpers: Trouting's real argv template."""
    exe = _trouting(tmp_path)
    monkeypatch.setenv("TROUTING", str(exe))
    spec = next(s for s in BUILTIN_SPECS if s.name == "trouting")
    backend = make_backend(spec)
    seen = {}

    def run_router(argv, **kw):
        seen["argv"] = argv
        return {"rc": 0, "timed_out": False, "secs": 0.1,
                "log": "  setup via 40.0, plane 1000.0: x\nbest: via cost 40.0, plane cost 1000.0"}
    monkeypatch.setattr("silkrein.route.autorouter.external.run_router", run_router)
    board = tmp_path / "b.kicad_pcb"
    board.write_text(EMPTY)
    with rs.settings_active(_settings({"vias": 5.0}, {"tries": 1})[0]) as log:
        backend._run(board, tmp_path / "o.kicad_pcb", tmp_path, {}, 600.0)
    argv = seen["argv"]
    assert argv[1] == trouting_launch.__file__ and argv[2] == str(exe)
    assert argv[argv.index("--tries") + 1] == "1"
    assert {r["set"]: r["confirmed"] for r in log} == {
        "dials.tries": 1, "objective.vias": "via cost 40 won"}


# --- route_with_intent ------------------------------------------------------------

def _route(tmp_path, intent, inside=None, result=None, **kw):
    board = tmp_path / "b.kicad_pcb"
    board.write_text(EMPTY)
    board.with_suffix(".kicad_pro").write_text(json.dumps({"net_settings": {"classes": [
        {"name": "Default", "clearance": 0.2, "track_width": 0.2,
         "via_diameter": 0.6, "via_drill": 0.3}]}}))
    calls = []

    def route_fn(pcb, *, out_pcb, engine, best_arms, **k):
        calls.append({"engine": engine, "best_arms": best_arms, **k})
        if inside:
            inside()
        return {"ok": True, "engine": engine, **(result or {})}
    return route_with_intent(str(board), intent, route_fn=route_fn, **kw), calls


def test_the_intents_dials_win_over_the_arguments(tmp_path):
    res, (call,) = _route(
        tmp_path, {"dials": {"engine": "best", "best_arms": ["krt"], "timeout_s": 900,
                             "confirm_pour": True}},
        engine="krt", best_arms=["freerouting"], timeout_s=60, verify=True)
    assert call == {"engine": "best", "best_arms": ["krt"], "timeout_s": 900.0,
                    "confirm_pour": True, "verify": True}
    assert res["intent_arms"] == ["krt"]
    used = {r["set"]: (r["sent"], r["confirmed"]) for r in res["dials_used"]}
    assert used["dials.engine"] == ("best", "best")
    assert used["dials.timeout_s"] == (900.0, None)


def test_a_dial_the_engine_does_not_have_is_named_once(tmp_path):
    res, _ = _route(tmp_path, {"dials": {"tries": 3, "allow_plane_layer_routing": True},
                               "objective": {"vias": 2}}, engine="gridless")
    rows = [(e["field"], e["arm"]) for e in res["intent_ignored"]]
    assert sorted(rows) == [("dials.allow_plane_layer_routing", "gridless"),
                            ("dials.tries", "gridless")]
    res, _ = _route(tmp_path, {"dials": {"best_arms": ["krt"]}}, engine="krt")
    assert [e["field"] for e in res["intent_ignored"]] == ["dials.best_arms"]


def test_krt_and_the_others_take_the_same_price(tmp_path):
    res, _ = _route(tmp_path, {"objective": {"vias": 4}}, engine="best")
    assert res["intent_ignored"] == []
    res, _ = _route(tmp_path, {"objective": {"vias": 4, "bends": 2}}, engine="best")
    assert {(e["field"], e["arm"]) for e in res["intent_ignored"]} == {
        ("objective.bends", "freerouting"), ("objective.bends", "trouting")}


def test_freeroutings_krt_finish_gets_the_intent_and_is_reported(tmp_path):
    """The default Freerouting run lets KRT close what is left; it used to run without the
    intent, and nothing said so."""
    from silkrein.route import intent_krt as ik

    def finish():
        entry = ik.krt_route_args(tmp_path / "x.kicad_pcb", None, lambda flag: True)
        ik.krt_read_back(entry, "CMD: python route.py b --via-cost 300 --nets A\nmore\n")
    res, _ = _route(tmp_path, {"objective": {"vias": 4}, "net_order": ["A"]}, finish)
    (run,) = res["intent_applied"]["krt"]
    assert run["arm"] == "freerouting"
    assert run["flags"] == ["--via-cost", "300", "--ordering", "original"]
    assert {"router": "krt", "arm": "freerouting", "set": "objective.vias",
            "native": "--via-cost", "sent": 300, "confirmed": 300} in res["dials_used"]


def test_a_refused_intent_routes_nothing(tmp_path):
    res, calls = _route(tmp_path, {"dials": {"via_cost": 120}})
    assert calls == [] and res["error"] == "invalid_intent"
    assert res["errors"][0]["path"] == "dials.via_cost"


def test_a_net_the_board_does_not_have_is_named_for_every_engine(tmp_path):
    for engine in ("krt", "freerouting", "trouting"):
        res, _ = _route(tmp_path, {"net_order": ["A", "/A"], "net_classes": [
            {"name": "c", "nets": ["a"], "clearance_mm": 0.3}]}, engine=engine)
        rows = [e for e in res["intent_ignored"] if e["target"] == "board"]
        assert [e["field"] for e in rows] == ["net_classes[0].nets[0]", "net_order[1]"], engine
        assert "did you mean 'A'" in rows[1]["reason"]
        assert len({e["field"] for e in res["intent_ignored"]
                    if e["field"].startswith("net_classes")}) == 1


# --- what was sent, and what was done ---------------------------------------------------

def test_the_freerouting_backend_sends_the_price_and_reads_it_back(tmp_path, monkeypatch):
    """The product's own ``route()``, not only the helpers."""
    from silkrein.route.autorouter.freerouting import FreeroutingJarBackend
    backend = FreeroutingJarBackend()
    backend.version = "2.6.0"
    backend._java = backend._jar = Path("/x")
    monkeypatch.setattr(backend, "available", lambda: (True, None))
    seen = []

    def run(cmd, *_a):
        seen.extend(cmd)
        path = next(c.split("=", 1)[1] for c in cmd if c.startswith("--router.result_json="))
        Path(path).write_text(json.dumps({"settings_snapshot": {"scoring": {"via_costs": 250}}}))
        return SimpleNamespace(stdout="", stderr="", returncode=1, fatal=None, timed_out=False,
                               elapsed_s=1, stats={}, partial=False)
    monkeypatch.setattr(backend, "_run_jar", run)
    dsn = tmp_path / "a.dsn"
    dsn.write_text("(pcb a)")
    with rs.settings_active(_settings({"vias": 5.0})[0]) as log:
        backend.route(dsn, tmp_path)
    assert "--router.scoring.via_costs=250" in seen
    assert [(r["sent"], r["confirmed"]) for r in log] == [(250, 250)]


def test_each_arm_of_best_is_logged_under_its_own_name(monkeypatch):
    from silkrein.route.autorouter import engines
    seen = []
    monkeypatch.setattr(engines, "_route_with_engine",
                        lambda *_a, **_k: seen.append(rs.current_arm()) or {"ok": True})
    with rs.running("best"):
        engines._route_arm(Path("b"), "krt", {}, out_pcb=Path("o"), confirm_pour=None)
    assert seen == ["krt"]


ALL_DIALS = {"engine": "best", "timeout_s": 900, "allow_plane_layer_routing": True,
             "confirm_pour": True, "fanout": "bga", "via_in_pad": True}


@pytest.mark.parametrize("did,confirmed", [
    ({"engine_chosen": "krt", "budget_s": 450.0,
      "arm_budgets": {"trouting": {"budget_s": 900.0}, "krt": {"budget_s": 450.0}},
      "pour_confirm": {"checked": True, "confirmed": ["GND"], "unconfirmed": [],
                       "track_complete": [], "width_mm": 0.127},
      "fanout": {"mode": "bga", "copper": {"vias": 4}, "via_in_pad": {"consented": True},
                 "routed_board": "fanned copy"}},
     ["krt", 900.0, True, {"confirmed": ["GND"], "unconfirmed": [], "track_complete": [],
                           "width_mm": 0.127}, "bga", True]),
    # steps that ran and laid nothing are not confirmed
    ({"engine": "trouting_then_krt", "budget_s": 450.0, "budget": {"timeout_s": 900.0},
      "pour_confirm": {"checked": False, "confirmed": [], "width_mm": 0.2},
      "fanout": {"mode": "bga", "copper": {"vias": 0, "segments": 0},
                 "via_in_pad": {"consented": True}}},
     ["trouting_then_krt", 900.0, True, None, None, None]),
    # the fanned copy could not be used, and the board was routed without it
    ({"engine": "krt", "budget_s": 900.0,
      "fanout": {"mode": "bga", "copper": {"vias": 40}, "via_in_pad": {"consented": True},
                 "routed_board": "input (the fanout was not used)"}},
     ["krt", 900.0, True, None, None, None]),
])
def test_confirmed_is_what_the_route_did(tmp_path, did, confirmed):
    res, _ = _route(tmp_path, {"dials": ALL_DIALS}, result={
        "plane_layers": {"allow_plane_layer_routing": True}, **did}, inside=lambda: rs._log(
            "trouting", "objective.vias", "via cost", None, ignored="not here"))
    assert [r["confirmed"] for r in res["dials_used"] if r["router"] == "run"] == confirmed
    assert "not here" in [e["reason"] for e in res["intent_ignored"]]


def test_a_freerouting_run_names_itself(tmp_path):
    res, _ = _route(tmp_path, {"dials": {"engine": "freerouting"}}, result={
        "engine": None, "backend_result": {"backend": "freerouting-jar"}})
    assert res["dials_used"][0]["confirmed"] == "freerouting"


def test_what_freeroutings_krt_finish_does_not_hold_is_said(tmp_path):
    from silkrein.route import intent_krt as ik
    wall = {"name": "w", "layer": "*", "polygon_mm": [[0, 0], [1, 0], [1, 1]], "hard": True}
    intent = {"keepouts": [wall], "objective": {"bends": 2}}
    res, _ = _route(tmp_path, intent)
    assert "keepouts[0]" not in {e["field"] for e in res["intent_ignored"]}
    res, _ = _route(tmp_path, intent, lambda: ik.krt_route_args(
        tmp_path / "x.kicad_pcb", None, lambda _flag: True))
    said = {e["field"]: e["reason"] for e in res["intent_ignored"]}
    assert set(said) == {"keepouts[0]", "objective.bends"}
    assert "KRT finish" in said["keepouts[0]"] and "only the KRT finish" in said["objective.bends"]


@pytest.mark.parametrize("arm,held,rows", [
    ("freerouting", True, 1), ("freerouting", False, 0), ("trouting_then_fr", False, 0),
    ("topola", True, 0), ("gridless_then_trouting", True, 0), ("krt_then_fr", True, 0)])
def test_the_krt_finish_is_named_only_where_freerouting_held_the_field(arm, held, rows):
    from silkrein.route.intent_route import _finish_rows
    wall = {"field": "keepouts[0]", "target": "krt", "reason": "no hard keep-out"}
    said = [] if held else [{**wall, "arm": "freerouting"}]
    assert len(_finish_rows([{"arm": arm}], [wall], said)) == rows


@pytest.mark.parametrize("krt_ok", [True, False])
def test_krt_then_fr_reports_the_time_of_the_whole_call(tmp_path, monkeypatch, krt_ok):
    from silkrein.route.autorouter import engines
    from silkrein.route.intent_route import _time_used
    board = tmp_path / "b.kicad_pcb"
    board.write_text(EMPTY)

    def krt(_pcb, *, out_pcb, **_kw):
        Path(out_pcb).write_text(EMPTY)
        return {"ok": krt_ok, "timed_out": not krt_ok, "unconnected_after": 1, "reason": "cut"}
    monkeypatch.setattr(engines, "route_krt", krt)
    monkeypatch.setattr(engines, "fr_fit_for_locked_copper", lambda _v: (True, ""))
    monkeypatch.setattr(engines, "KiCadCli", object)
    res = engines.route_krt_then_fr(
        board, out_pcb=tmp_path / "o.kicad_pcb", timeout_s=900.0, verify=False,
        fr_route=lambda _a, _b, t: {"ok": False, "stage": "x", "budget_s": t, "budget": {"n": 1}})
    assert _time_used(res) == 900.0 and bool(res.get("timed_out")) is not krt_ok


def test_setups_trouting_cut_short_count_as_tried():
    log = "  setup via 8, plane 1: 0 unrouted\n(stopped 3 setups: a full route is in)\nbest: x"
    with rs.settings_active(_settings(dials={"tries": 4})[0]) as rows:
        rs.external_options("trouting", {}, ["{tries}"])
        rs.external_read_back("trouting", log)
        assert rs.external_options("trouting", {}, ["run", "{in}"]) == {}
    assert rows[0]["confirmed"] == 4 and "no number of tries" in rows[1]["ignored"]


def test_a_guarded_krt_and_a_declared_router_have_their_dials(monkeypatch):
    dials = d.RunDials(tries=6)
    assert [r["arm"] for r in d.ignored_dials(dials, ["krt_guarded"], "krt_guarded")] == [
        "krt_guarded"]
    assert d.catalogue_for("krt_guarded") == d.catalogue_for("krt")
    names = {r["set"] for r in d.catalogue_for("myrouter")}
    assert names == {"dials.engine", "dials.best_arms", "dials.timeout_s", "dials.confirm_pour",
                     "dials.pad_spokes", "dials.fanout", "dials.via_in_pad"}
    monkeypatch.setattr("silkrein.route.autorouter.external_arm.registered_engines",
                        lambda: ("myrouter",))
    assert "net_order" not in {x.set for x in d.treating("order", "myrouter")}
    assert "net_order" in {x.set for x in d.treating("order", "trouting_then_krt")}
    assert "dials.allow_plane_layer_routing" not in {r["set"] for r in d.catalogue_for("topola")}


def test_a_pipeline_whose_first_stage_ran_out_of_time_says_so(tmp_path, monkeypatch):
    from silkrein.route import run_record
    from silkrein.route.autorouter import engines, hybrid
    board = tmp_path / "b.kicad_pcb"
    board.write_text(EMPTY)
    monkeypatch.setattr(engines, "route_with_engine",
                        lambda *_a, **_k: {"ok": False, "timed_out": True, "reason": "cut"})
    monkeypatch.setattr(hybrid, "_unavailable", lambda *_a: None)     # Trouting is an extra
    res = hybrid.route_hybrid(board, "trouting_then_krt", out_pcb=tmp_path / "o.kicad_pcb",
                              fr_route=None, krt_backend=None, krt_options=None, route_nets=None,
                              timeout_s=900.0, verify=False, cli=None, fr_version=None,
                              allow_plane_layer_routing=False)
    assert (res["stage"], res["timed_out"]) == ("first", True)
    assert run_record._facts({**res, "engines": {"krt": {"ok": False, "stage": "x"}}})["arms"] == [
        {"engine": "krt", "ok": False, "stage": "x"}]
