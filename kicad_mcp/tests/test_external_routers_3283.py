"""SR-3283 — external routers as plugins: specs, discovery, the two adapters,
Topola's dialect hooks, and ``engine=`` accepting any registered router.

Hermetic: the routers here are small Python scripts written into ``tmp_path``;
the real Topola / GridLess / Trouting runs are the router-bench record
(``design/router_bench/2026-12-06-3283-external-routers.md``).
"""
from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import pytest
from silkroute.route.autorouter import base, engines, external, external_arm

BOARD = """(kicad_pcb
\t(version 20241229)
\t(net 0 "")
\t(net 1 "A")
)
"""


def _script(tmp_path: Path, body: str, name: str = "fake_router.py") -> Path:
    p = tmp_path / name
    p.write_text("import sys, time, pathlib\n" + body)
    return p


def _spec(tmp_path: Path, script: Path, *, kind="kicad_pcb", name="fake", **kw):
    return external.RouterSpec(
        name=name, kind=kind, exe_env="FAKE_ROUTER_BIN",
        argv=(sys.executable, "{exe}", "{input}", "{output}"), **kw)


# --------------------------------------------------------------------- specs

def test_spec_refuses_an_unknown_kind_and_an_argv_without_io():
    with pytest.raises(ValueError, match="kind must be one of"):
        external.RouterSpec(name="x", kind="gerber", argv=("{input}", "{output}"), exe_env="X")
    with pytest.raises(ValueError, match=r"\{input\} and \{output\}"):
        external.RouterSpec(name="x", kind="dsn", argv=("{exe}", "{input}"), exe_env="X")


def test_user_spec_file_registers_good_entries_and_reports_bad_ones(tmp_path):
    f = tmp_path / "routers.json"
    f.write_text(json.dumps({"routers": [
        {"name": "myrouter", "kind": "dsn", "argv": ["{exe}", "{input}", "{output}"]},
        {"name": "typo", "kind": "dsn", "argv": ["{exe}", "{input}", "{output}"], "argvv": []},
        {"name": "badcap", "kind": "dsn", "argv": ["{exe}", "{input}", "{output}"],
         "capabilities": {"teleport": True}},
    ]}))
    specs, errors = external.load_user_specs(f)
    assert [s.name for s in specs] == ["myrouter"]
    assert specs[0].exe_env == "MYROUTER_BIN"          # defaulted from the name
    assert any("unknown keys ['argvv']" in e for e in errors)
    assert any("unknown capabilities ['teleport']" in e for e in errors)


def test_user_spec_file_that_does_not_parse_is_an_error_not_a_crash(tmp_path):
    f = tmp_path / "routers.json"
    f.write_text("{not json")
    specs, errors = external.load_user_specs(f)
    assert specs == [] and errors and "routers.json" in errors[0]


def test_a_user_spec_may_not_take_a_built_in_engine_name(tmp_path, monkeypatch):
    f = tmp_path / "routers.json"
    f.write_text(json.dumps([{"name": "best", "kind": "dsn",
                              "argv": ["{exe}", "{input}", "{output}"]}]))
    names = external.register_external_routers(f)
    assert "best" not in names
    assert any("reserved" in e for e in external.LOAD_ERRORS)
    external.register_external_routers()             # restore the plain registry


# ----------------------------------------------------------------- discovery

def test_exe_env_wins_and_a_wrong_env_path_is_named(tmp_path, monkeypatch):
    script = _script(tmp_path, "")
    spec = _spec(tmp_path, script, exe_names=("python3",))
    monkeypatch.setenv("FAKE_ROUTER_BIN", str(script))
    assert external.resolve_exe(spec) == (script, "$FAKE_ROUTER_BIN")
    monkeypatch.setenv("FAKE_ROUTER_BIN", str(tmp_path / "nope"))
    exe, why = external.resolve_exe(spec)
    assert exe is None and "does not exist" in why


def test_absent_router_lists_unavailable_with_where_it_looked(monkeypatch):
    monkeypatch.delenv("TOPOLA_BIN", raising=False)
    monkeypatch.setenv("PATH", "/nonexistent")
    spec = next(s for s in external.BUILTIN_SPECS if s.name == "topola")
    spec = external.RouterSpec(**{**spec.__dict__, "search_paths": ()})
    ok, why = external.make_backend(spec).available()
    assert not ok and "$TOPOLA_BIN" in why


def test_builtins_are_registered_engines_and_list_in_router_backends():
    names = external_arm.registered_engines()
    assert {"topola", "gridless", "trouting"} <= set(names)
    assert "freerouting" not in names and "kicad-routing-tools" not in names
    assert set(names) <= set(engines.known_engines())
    rows = {r["name"]: r for r in base.list_backends()}
    assert rows["gridless"]["router"]["kind"] == "kicad_pcb"
    assert rows["topola"]["capabilities"]["native_format"] == "dsn"


def test_unknown_engine_is_refused_with_the_registered_ones_named(tmp_path):
    with pytest.raises(ValueError, match="gridless"):
        engines.route_with_engine(tmp_path / "b.kicad_pcb", "no_such_router",
                                  out_pcb=tmp_path / "o.kicad_pcb", fr_route=None)


# ------------------------------------------------------------------ adapters

def test_pcb_adapter_runs_beside_the_project_and_copies_the_result(tmp_path, monkeypatch):
    script = _script(tmp_path, (
        "inp, out = map(pathlib.Path, sys.argv[1:3])\n"
        "assert inp.with_suffix('.kicad_pro').exists(), 'project not beside the input'\n"
        "out.write_text(inp.read_text().replace('\\n)', '\\n\\t(segment (start 0 0) (end 3 4)"
        " (width 0.2) (layer \"F.Cu\") (net 1))\\n)'))\n"))
    monkeypatch.setenv("FAKE_ROUTER_BIN", str(script))
    pcb = tmp_path / "in" / "b.kicad_pcb"
    pcb.parent.mkdir()
    pcb.write_text(BOARD)
    pcb.with_suffix(".kicad_pro").write_text("{}")
    out = tmp_path / "out" / "b.routed.kicad_pcb"
    res = external.make_backend(_spec(tmp_path, script)).route_pcb(pcb, out, nets=["A"])
    assert res.ok, res.reason
    assert "(segment" in out.read_text()
    assert out.with_suffix(".kicad_pro").exists()
    assert res.stats["nets_arg_ignored"] == ["A"]
    assert engines._count_copper(out) == (0, 5.0)


def test_pcb_adapter_reports_a_router_that_writes_nothing(tmp_path, monkeypatch):
    script = _script(tmp_path, "sys.exit(3)\n")
    monkeypatch.setenv("FAKE_ROUTER_BIN", str(script))
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(BOARD)
    res = external.make_backend(_spec(tmp_path, script)).route_pcb(pcb, tmp_path / "o.kicad_pcb")
    assert not res.ok and "exit 3" in res.reason


def test_timeout_kills_the_router_and_its_children(tmp_path, monkeypatch):
    marker = tmp_path / "child_alive"
    script = _script(tmp_path, (
        "import subprocess\n"
        f"subprocess.Popen([sys.executable, '-c', 'import time,pathlib; time.sleep(2);"
        f" pathlib.Path(r\"{marker}\").write_text(\"x\")'])\n"
        "time.sleep(30)\n"))
    monkeypatch.setenv("FAKE_ROUTER_BIN", str(script))
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(BOARD)
    t0 = time.time()
    res = external.make_backend(_spec(tmp_path, script)).route_pcb(
        pcb, tmp_path / "o.kicad_pcb", timeout_s=1.0)
    assert time.time() - t0 < 10
    assert not res.ok and "timed out" in res.reason and res.stats["timed_out"]
    time.sleep(2.5)
    assert not marker.exists(), "the router's child outlived the timeout"


def test_dsn_adapter_route_runs_the_router_and_returns_the_ses(tmp_path, monkeypatch):
    script = _script(tmp_path, "pathlib.Path(sys.argv[2]).write_text('(session x)')\n")
    monkeypatch.setenv("FAKE_ROUTER_BIN", str(script))
    dsn = tmp_path / "b.dsn"
    dsn.write_text("(pcb b)")
    be = external.make_backend(_spec(tmp_path, script, kind="dsn"))
    assert isinstance(be, base.DsnRouterBackend)
    res = be.route(dsn, tmp_path / "work")
    assert res.ok and res.ses_path.read_text() == "(session x)"


def test_extra_args_and_jobs_reach_the_argv(tmp_path, monkeypatch):
    script = _script(tmp_path, "pathlib.Path(sys.argv[2]).write_text(' '.join(sys.argv[3:]))\n")
    monkeypatch.setenv("FAKE_ROUTER_BIN", str(script))
    spec = external.RouterSpec(name="fake", kind="dsn", exe_env="FAKE_ROUTER_BIN",
                               argv=(sys.executable, "{exe}", "{input}", "{output}",
                                     "--jobs", "{jobs}", "--minutes", "{minutes}"))
    dsn = tmp_path / "b.dsn"
    dsn.write_text("(pcb b)")
    res = external.make_backend(spec).route(dsn, tmp_path / "w", {"jobs": 2, "extra_args": ["-v"]},
                                            timeout_s=600)
    assert res.ses_path.read_text() == "--jobs 2 --minutes 8 -v"



# SR-3297: a portfolio router (Trouting) runs its setups --jobs at a time and
# writes nothing until the last wave is done; every wave after the deadline
# still costs a whole round. This fake does the same: one wave per --jobs
# setups, WAVE_S each, then the board.
PORTFOLIO = (
    "import math\n"
    "a = sys.argv\n"
    "jobs, tries = int(a[a.index('--jobs') + 1]), int(a[a.index('--tries') + 1])\n"
    "time.sleep(float(a[a.index('--wave-s') + 1]) * math.ceil(tries / jobs))\n"
    "pathlib.Path(a[2]).write_text(pathlib.Path(a[1]).read_text())\n")


def _portfolio_spec(wave_s: float):
    return external.RouterSpec(
        name="fakeportfolio", kind="kicad_pcb", exe_env="FAKE_ROUTER_BIN",
        argv=(sys.executable, "{exe}", "{input}", "{output}", "--jobs", "{jobs}",
              "--tries", "{tries}", "--wave-s", str(wave_s)))


def test_trouting_is_asked_for_one_wave_of_setups():
    """SR-3297: the built-in Trouting spec passes --tries, and it defaults to --jobs."""
    spec = external.external_spec("trouting")
    assert spec.argv[spec.argv.index("--tries") + 1] == "{tries}"
    be = external.make_backend(spec)
    p = Path("b.kicad_pcb")
    vals = be._values(p, p, Path(), {}, 900.0)
    assert vals["tries"] == vals["jobs"] == spec.default_jobs
    assert be._values(p, p, Path(), {"jobs": 6}, 900.0)["tries"] == 6
    assert be._values(p, p, Path(), {"jobs": 4, "tries": 10}, 900.0)["tries"] == 10


def test_one_wave_of_setups_finishes_where_three_waves_time_out(tmp_path, monkeypatch):
    """SR-3297 on solar_charger: 10 setups at --jobs 4 ran three waves past the
    budget and left no board; one wave wrote it in time."""
    script = _script(tmp_path, PORTFOLIO)
    monkeypatch.setenv("FAKE_ROUTER_BIN", str(script))
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(BOARD)
    be = external.make_backend(_portfolio_spec(wave_s=2.5))
    three = be.route_pcb(pcb, tmp_path / "three.kicad_pcb", timeout_s=5.0,
                         options={"jobs": 4, "tries": 10})
    assert not three.ok and three.stats["timed_out"]
    assert not (tmp_path / "three.kicad_pcb").exists()
    one = be.route_pcb(pcb, tmp_path / "one.kicad_pcb", timeout_s=5.0, options={"jobs": 4})
    assert one.ok, one.reason
    assert one.stats["argv"][-4:-2] == ["--tries", "4"]
    assert (tmp_path / "one.kicad_pcb").exists()


# ------------------------------------------- SR-3324: headroom under the kill

# Trouting reads its clock only between rounds, then still runs an endgame,
# an apply and a DRC: it overruns its own --max-minutes and writes nothing
# when killed. This fake does the same: it works for its own limit plus a
# fixed OVERRUN, then writes the board.
OVERRUNNER = (
    "a = sys.argv\n"
    "time.sleep(60.0 * float(a[a.index('--max-minutes') + 1]) * float(a[a.index('--scale') + 1])"
    " + float(a[a.index('--overrun-s') + 1]))\n"
    "pathlib.Path(a[2]).write_text(pathlib.Path(a[1]).read_text())\n")


def _overrunner_spec(overrun_s: float, scale: float, headroom_s: float):
    return external.RouterSpec(
        name="fakeoverrun", kind="kicad_pcb", exe_env="FAKE_ROUTER_BIN",
        argv=(sys.executable, "{exe}", "{input}", "{output}", "--max-minutes", "{minutes}",
              "--scale", str(scale), "--overrun-s", str(overrun_s)),
        deadline_headroom_s=headroom_s)


@pytest.mark.parametrize(("timeout_s", "plain", "with_headroom"), [
    (600, 8, 7), (750, 10, 9), (900, 12, 12), (1800, 24, 24), (3600, 48, 48),
    (240, 3, 1), (60, 1, 1)])
def test_headroom_only_shortens_the_limit_below_900s(timeout_s, plain, with_headroom):
    """SR-3324: 80 % is kept; the 180 s headroom bites only where 20 % < 180 s,
    and the router still gets a minute on a budget smaller than the headroom."""
    assert external._minutes(timeout_s) == plain
    assert external._minutes(timeout_s, 180.0) == with_headroom


def test_trouting_keeps_its_measured_headroom_and_reports_it():
    spec = external.external_spec("trouting")
    assert spec.deadline_headroom_s >= 180.0
    be = external.make_backend(spec)
    p = Path("b.kicad_pcb")
    assert be._values(p, p, Path(), {}, 600.0)["minutes"] == 7
    assert be._values(p, p, Path(), {"minutes": 9}, 600.0)["minutes"] == 9
    assert external._deadline(600.0, 7, 180.0) == {
        "timeout_s": 600.0, "router_minutes": 7, "headroom_s": 180.0,
        "spare_s": 180.0, "tight": False}
    assert external._deadline(600.0, 9, 180.0)["tight"]
    assert not external._deadline(600.0, 9, 0.0)["tight"]


def test_a_json_spec_may_declare_its_headroom(tmp_path):
    f = tmp_path / "r.json"
    f.write_text(json.dumps([{"name": "slowpoke", "kind": "kicad_pcb",
                              "argv": ["{exe}", "{input}", "{output}", "{minutes}"],
                              "deadline_headroom_s": 90}]))
    specs, errors = external.load_user_specs(f)
    assert not errors and specs[0].deadline_headroom_s == 90


def test_headroom_lets_an_overrunning_router_write_before_the_kill(tmp_path, monkeypatch):
    """SR-3324 in miniature, the clock scaled 100x (a 600 s budget is 6 s): a
    router that overruns its own limit by 200 s is killed with no board under
    the plain 80 % rule, and writes it when the headroom covers the overrun."""
    script = _script(tmp_path, OVERRUNNER)
    monkeypatch.setenv("FAKE_ROUTER_BIN", str(script))
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(BOARD)
    scale = 0.01
    be = external.make_backend(_overrunner_spec(200.0 * scale, scale, 0.0))
    budget = 600.0 * scale
    plain = be.route_pcb(pcb, tmp_path / "plain.kicad_pcb", timeout_s=budget,
                         options={"minutes": external._minutes(600.0)})        # 4.8 + 2 s
    assert not plain.ok and plain.stats["timed_out"]
    assert not (tmp_path / "plain.kicad_pcb").exists()
    kept = be.route_pcb(pcb, tmp_path / "kept.kicad_pcb", timeout_s=budget,
                        options={"minutes": external._minutes(600.0, 240.0)})  # 3.6 + 2 s
    assert kept.ok, kept.reason
    assert (tmp_path / "kept.kicad_pcb").exists()
    assert kept.stats["deadline"]["router_minutes"] == 6
    assert plain.stats["deadline"]["tight"] is False      # no headroom declared


def test_the_adapter_derives_the_limit_from_the_spec_headroom(tmp_path, monkeypatch):
    """No ``options["minutes"]``: the spec's headroom shapes ``{minutes}`` and
    the stats say what the router was told against the kill."""
    script = _script(tmp_path, "pathlib.Path(sys.argv[2]).write_text(sys.argv[-1])\n")
    monkeypatch.setenv("FAKE_ROUTER_BIN", str(script))
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(BOARD)
    spec = external.RouterSpec(name="fake", kind="kicad_pcb", exe_env="FAKE_ROUTER_BIN",
                               argv=(sys.executable, "{exe}", "{input}", "{output}", "{minutes}"),
                               deadline_headroom_s=180.0)
    res = external.make_backend(spec).route_pcb(pcb, tmp_path / "o.kicad_pcb", timeout_s=600.0)
    assert res.ok, res.reason
    assert (tmp_path / "o.kicad_pcb").read_text() == "7"
    assert res.stats["deadline"] == {"timeout_s": 600.0, "router_minutes": 7,
                                     "headroom_s": 180.0, "spare_s": 180.0, "tight": False}


# -------------------------------------------------------------- Topola hooks

KICAD_DSN = """(pcb b
  (structure
    (layer F.Cu (type signal))
    (layer B.Cu (type signal))
    (rule (width 250) (clearance 150.1))
  )
  (network
    (net A (pins U1-1 R1-2))
    (class kicad_default "" A
      (circuit
        (use_layer F.Cu B.Cu)
        (use_via "Via[0-1]_600:300_um")
      )
    )
  )
  (wiring
    (wire (path F.Cu 400  1 2  3 4)(net A)(type fix))
    (via "Via[0-1]_600:300_um"  1 2 (net A)(type fix))
  )
)
"""


def test_topola_dialect_drops_via_types_and_use_layer_but_keeps_wire_types():
    out = external.topola_dsn_text(KICAD_DSN)
    assert "(use_layer" not in out
    assert '(via "Via[0-1]_600:300_um"  1 2 (net A))' in out
    assert "(net A)(type fix))" in out.split("(via")[0]      # the wire keeps its type


def test_topola_command_selects_every_pin_on_every_signal_layer_at_the_board_rule():
    cmd = external.topola_command(external.topola_dsn_text(KICAD_DSN))
    sel, opts = cmd["done"][0]["MultilayerAutoroute"]
    assert {(s["pin"], s["layer"]) for s in sel} == {
        (p, layer) for p in ("R1-2", "U1-1") for layer in ("F.Cu", "B.Cu")}
    assert opts["planar"]["router"]["routed_band_width"] == 250.0
    assert opts["anterouter"]["fanout_clearance"] == 150.1


def test_topola_finish_drops_zero_width_wires_only(tmp_path):
    ses = tmp_path / "b.ses"
    ses.write_text("""(session ID (routes (network_out (net A
        (wire
          (path F.Cu 0 1 2 3 4)
        )
        (wire
          (path F.Cu 0.0 1 2 3 4)
        )
        (wire
          (path F.Cu 200 1 2 3 4)
        )
))))""")
    stats: dict = {}
    external._topola_finish(ses, stats)
    assert stats["zero_width_wires_dropped"] == 2
    assert ses.read_text().count("(wire") == 1 and "F.Cu 200" in ses.read_text()


# ------------------------------------------------------------ arc length key

def test_count_copper_measures_arcs():
    r = 2.0
    s = math.sqrt(0.5) * r
    # a quarter circle of radius 2 centred on the origin: start (2,0) mid (s,s) end (0,2)
    assert engines._arc_length(r, 0.0, s, s, 0.0, r) == pytest.approx(math.pi * r / 2)
    # the long way round: mid on the far side
    assert engines._arc_length(r, 0.0, -s, -s, 0.0, r) == pytest.approx(3 * math.pi * r / 2)
    # collinear points fall back to the chord sum
    assert engines._arc_length(0, 0, 1, 0, 2, 0) == pytest.approx(2.0)


def test_route_external_grades_a_registered_router(tmp_path, monkeypatch):
    """The arm calls the backend, copies sidecars and hands the board to the
    KRT arm's grader (faked here: DRC is the live tests' business)."""
    script = _script(
        tmp_path, "pathlib.Path(sys.argv[2]).write_text(pathlib.Path(sys.argv[1]).read_text())\n")
    monkeypatch.setenv("FAKE_ROUTER_BIN", str(script))
    spec = _spec(tmp_path, script, name="fake3283")
    base.register_backend(spec.name, lambda: external.make_backend(spec))
    seen = {}

    def fake_grade(pcb_in, pcb_out, cli, *, workdir):
        seen["graded"] = (Path(pcb_in).name, Path(pcb_out).exists())
        return {"unconnected_after": 0, "drc_errors_by_type": {}, "drc_after": {}}

    monkeypatch.setattr(engines, "grade_routed", fake_grade)
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(BOARD)
    try:
        res = engines.route_with_engine(pcb, "fake3283", out_pcb=tmp_path / "o.kicad_pcb",
                                        fr_route=None, cli=object())
    finally:
        base._REGISTRY.pop(spec.name, None)
    assert res["ok"] and res["engine"] == "fake3283"
    assert seen["graded"] == ("b.kicad_pcb", True)
    assert res["router"]["external"] is True


def test_route_external_unavailable_is_a_census_row(tmp_path, monkeypatch):
    monkeypatch.setenv("TOPOLA_BIN", str(tmp_path / "missing"))
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(BOARD)
    res = external_arm.route_external(pcb, "topola", out_pcb=tmp_path / "o.kicad_pcb",
                                      route_nets=None, timeout_s=5, verify=False, cli=None)
    assert res["ok"] is False and res["stage"] == "unavailable"
    assert "TOPOLA_BIN" in res["reason"]



# --------------------------------------------- the Trouting provisioner (SR-3283)

def _provisioner():
    import importlib.util
    path = Path(__file__).resolve().parents[2] / ".github" / "provision_trouting.py"
    spec = importlib.util.spec_from_file_location("provision_trouting_3283", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_python_paths_are_searched_when_the_env_var_is_unset(tmp_path, monkeypatch):
    launcher = tmp_path / "bin" / "trouting-python"
    launcher.parent.mkdir()
    launcher.write_text("#!/bin/sh\n")
    spec = external.RouterSpec(name="x", kind="kicad_pcb", exe_env="X_BIN",
                               argv=("{python}", "{input}", "{output}"),
                               python_env="X_PYTHON",
                               python_paths=(str(tmp_path / "nope"), str(launcher)))
    monkeypatch.delenv("X_PYTHON", raising=False)
    assert external.resolve_python(spec) == str(launcher)
    monkeypatch.setenv("X_PYTHON", "/env/python")
    assert external.resolve_python(spec) == "/env/python"        # the env var still wins
    launcher.unlink()
    monkeypatch.delenv("X_PYTHON")
    assert external.resolve_python(spec) == sys.executable


def test_the_provisioner_installs_where_the_trouting_spec_looks():
    prov = _provisioner()
    pin = prov.read_pin()
    assert pin["PINNED_TROUTING_COMMIT"] == external.PINNED_TROUTING_COMMIT
    assert len(pin["PINNED_TROUTING_COMMIT"]) == 40
    home = pin["TROUTING_HOME_DEFAULT"]
    spec = external.external_spec("trouting")
    assert spec.search_paths == (f"{home}/src/trouting.py",)
    assert spec.python_paths == (f"{home}/bin/trouting-python",)
    assert set(prov.IMPORTS.replace(" ", "").split(",")) == set(
        spec.python_requires.replace(" ", "").split(","))


def test_the_provisioner_launcher_bootstraps_deps_for_c_m_and_scripts(tmp_path):
    prov = _provisioner()
    (tmp_path / "deps").mkdir()
    (tmp_path / "deps" / "depmod_3283.py").write_text("VALUE = 42\n")
    launcher = prov.write_launcher(tmp_path, sys.executable)
    script = tmp_path / "s.py"
    script.write_text("import sys, depmod_3283; print(depmod_3283.VALUE, sys.argv[1:])\n")
    run = __import__("subprocess").run
    out = run([str(launcher), "-c", "import sys, depmod_3283; print(depmod_3283.VALUE, sys.argv)",
               "a"], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "42 ['-c', 'a']"
    out = run([str(launcher), str(script), "--x"], capture_output=True, text=True,
              check=True).stdout
    assert out.strip() == "42 ['--x']"
    out = run([str(launcher), "-m", "depmod_3283"], capture_output=True, text=True)
    assert out.returncode == 0


def test_the_provisioner_names_the_core_as_trouting_does(tmp_path):
    """``core_so`` must name the build ``trouting/core.py::_lib`` loads, or the
    pre-build is ignored and Trouting compiles under KiCad's environment."""
    prov = _provisioner()
    pkg = tmp_path / "trouting"
    pkg.mkdir()
    (pkg / "core.c").write_bytes(b"int x;\r\n")
    (pkg / "gpu.h").write_bytes(b"\n")
    import hashlib
    h = hashlib.sha1(b"int x;\n\n").hexdigest()[:12]
    ext = ".dylib" if sys.platform == "darwin" else ".so"     # trouting/core.py's EXT
    assert prov.core_so(tmp_path).name == f"core-{h}{ext}"
    home = Path(external.TROUTING_HOME_DEFAULT).expanduser()
    if (home / "src" / "trouting" / "_build").exists():           # installed on this box
        assert prov.core_so(home / "src").exists()


def test_the_provisioner_asks_pip_for_wheels_kicads_python_can_load():
    prov = _provisioner()
    plats = prov.pip_platforms({"ver": "311", "platform": "linux-x86_64", "machine": "x86_64"})
    assert "manylinux2014_x86_64" in plats and all(p.endswith("x86_64") for p in plats)


def test_trouting_is_a_default_best_arm():
    assert "trouting" in engines.DEFAULT_BEST_ARMS
    assert engines.DEFAULT_BEST_ARMS[:3] == ("freerouting", "krt", "krt_then_fr")


def _best_fixture(tmp_path, monkeypatch):
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text(BOARD)
    pcb.with_suffix(".kicad_pro").write_text("{}")

    def graded(out, unconnected, vias):
        Path(out).write_text(BOARD)
        return {"ok": True, "pcb_out": str(out), "unconnected_after": unconnected,
                "drc_errors_by_type": {}, "vias": vias, "track_mm": 10.0}

    monkeypatch.setattr(engines, "route_krt",
                        lambda pcb_in, *, out_pcb, **kw: graded(out_pcb, 2, 9))
    monkeypatch.setattr(engines, "route_krt_then_fr",
                        lambda pcb_in, *, out_pcb, **kw: graded(out_pcb, 2, 9))
    monkeypatch.setattr(engines, "KiCadCli", object)
    return pcb, (lambda pcb_in, out, timeout_s=None: graded(out, 3, 9))


def test_default_best_without_trouting_installed_is_an_unavailable_census_row(
        tmp_path, monkeypatch):
    monkeypatch.setenv("TROUTING", str(tmp_path / "not_installed.py"))
    pcb, fake_fr = _best_fixture(tmp_path, monkeypatch)
    res = engines.route_with_engine(pcb, "best", out_pcb=tmp_path / "o.kicad_pcb",
                                    fr_route=fake_fr)
    assert res["engine_chosen"] == "krt"
    row = res["engines"]["trouting"]
    assert row["stage"] == "unavailable" and "not_installed.py" in row["reason"]


def test_default_best_picks_trouting_when_it_wins_the_fab_key(tmp_path, monkeypatch):
    pcb, fake_fr = _best_fixture(tmp_path, monkeypatch)
    calls = []

    def fake_external(pcb_in, engine, *, out_pcb, **kw):
        calls.append(engine)
        Path(out_pcb).write_text(BOARD.replace("(net 1", "(net 2"))
        return {"ok": True, "engine": engine, "pcb_out": str(out_pcb), "unconnected_after": 0,
                "drc_errors_by_type": {}, "drc_after": {}, "vias": 9, "track_mm": 10.0}

    monkeypatch.setattr(external_arm, "route_external", fake_external)
    monkeypatch.setattr(engines, "_warn_plane_tracks", lambda result: None)
    out = tmp_path / "o.kicad_pcb"
    res = engines.route_with_engine(pcb, "best", out_pcb=out, fr_route=fake_fr)
    assert calls == ["trouting"]      # SR-3389: trouting_then_krt starts from this arm's board
    assert res["engine_chosen"] == "trouting"
    assert "(net 2" in out.read_text()
