"""SR-2746 — stop a cycling Freerouting run on its first occurrence via 2.5.0's API server.

The driver (:mod:`kicad_mcp.autorouter.fr_api`) is exercised against a fake
API server (``_fake_fr_api_server.py``) that reproduces what the real 2.5.0
jar was measured to do: ``/output`` serves the LIVE board while the job runs,
refuses after a cancel, and the job record names the crc32 of the best board
Freerouting restored. The ``freerouting`` test routes the measured bga100
board on the real jar.
"""
from __future__ import annotations

import json
import sys
import time
import zlib
from pathlib import Path

import pytest

from kicad_mcp.autorouter import fr_api

FAKE = Path(__file__).with_name("_fake_fr_api_server.py")
#: bga100 through the API job, run to Freerouting's own stop (2026-11-23): a
#: repeat at pass 3, an IMPROVEMENT at pass 5, a period-2 cycle from pass 8.
API_BGA100 = [725.46, 286.21, 725.46, 292.44, 737.92, 298.67, 737.92, 737.92, 298.67,
              737.92, 298.67, 737.92, 298.67, 737.92, 298.67, 737.92, 298.67, 737.92]
#: bga100 through the CLI, same day: best at pass 3, then A B A B.
CLI_BGA100 = [750.38, 267.52, 787.77, 267.52, 787.77, 267.52, 787.77, 787.77, 267.52]
#: SR-2700's bga100 log: best at pass 1, a period-4 cycle from pass 8.
LOG_2700 = [742.72, 280.95, 280.95, 293.18, 280.95, 287.07, 280.95, 742.72, 287.07, 274.83,
            287.07, 742.72, 287.07, 274.83, 287.07, 742.72, 287.07, 274.83]
BGA100 = API_BGA100


def _passes(scores):
    return [{"pass": i + 1, "seconds": 30.0, "score": s, "unrouted": 21}
            for i, s in enumerate(scores)]


def _first_stop(scores):
    """The pass after which the detector first fires, run online."""
    return next((n for n in range(1, len(scores) + 1)
                 if fr_api.periodic_cycle(_passes(scores[:n]))), None)


@pytest.mark.parametrize("scores,stop,cap,period", [
    (API_BGA100, 10, 5, 3),      # not at pass 4, where SR-2700's detector fired
    (CLI_BGA100, 6, 3, 2),
    (LOG_2700, 15, 1, 4),
    ([273.14, 279.81, 286.48, 273.14, 279.81, 273.14], None, None, None),
    ([100.0, 200.0, 300.0, 400.0], None, None, None),
    ([300.0, 250.0, 250.0, 250.0, 250.0], 5, 1, 1),
    ([], None, None, None),
])
def test_periodic_cycle_on_the_measured_runs(scores, stop, cap, period):
    assert _first_stop(scores) == stop
    if stop:
        got = fr_api.periodic_cycle(_passes(scores[:stop]))
        assert (got["cap"], got["period"]) == (cap, period)


def test_the_2700_detector_would_have_stopped_before_the_improvement():
    from kicad_mcp.autorouter.fr_pass_cap import cycle_cap
    assert cycle_cap(_passes(API_BGA100[:4]))["cap"] == 1     # pass 5 beats it
    assert fr_api.periodic_cycle(_passes(API_BGA100[:4])) is None


def _run(tmp_path, monkeypatch, scores, *, stop_s=None, timeout_s=30.0, midpass=False,
         stream=True):
    monkeypatch.setenv("FAKE_FR_SCORES", json.dumps(scores))
    monkeypatch.setenv("FAKE_FR_MIDPASS", "1" if midpass else "0")
    monkeypatch.setenv("FAKE_FR_NOSTREAM", "0" if stream else "1")
    dsn = tmp_path / "b.dsn"
    dsn.write_text("(pcb b)")
    ses = tmp_path / "b.ses"
    run = fr_api.run_api([sys.executable, str(FAKE)], ["-de", str(dsn), "-do", str(ses),
                                                       "-mt", "1"],
                         dsn, ses, timeout_s, stop_s, poll_s=0.01, ready_s=20.0)
    return run, ses


def test_a_cycle_cancels_at_its_first_occurrence_and_ships_the_best_board(
        tmp_path, monkeypatch):
    run, ses = _run(tmp_path, monkeypatch, BGA100)
    rec = run.stats["cycle_stop"]
    # the improvement at pass 5 is kept; passes 5-10 repeat a period of 3
    assert rec["reason"] == "cycle" and rec["stopped_after_pass"] == 10
    assert rec["cycle"]["cap"] == 5 and rec["state"] == "CANCELLED"
    assert ses.read_bytes() == b"(session board-pass-5)"       # not pass 10's board
    assert rec["shipped"] is True and run.returncode == 0
    assert "Auto-routing pass #10 " in run.stdout and "pass #12 " not in run.stdout
    assert run.stats["budget_cancel"] is False


def test_a_run_that_keeps_improving_completes_with_its_own_output(tmp_path, monkeypatch):
    run, ses = _run(tmp_path, monkeypatch, [100.0, 200.0, 300.0, 400.0])
    rec = run.stats["cycle_stop"]
    assert rec["state"] == "COMPLETED" and rec["cycle"] is None
    assert rec["stopped_after_pass"] is None
    assert ses.read_bytes() == b"(session board-pass-4)"


def test_the_budget_point_cancels_and_ships_a_partial_board(tmp_path, monkeypatch):
    run, ses = _run(tmp_path, monkeypatch, [100.0, 200.0, 300.0, 400.0, 500.0], stop_s=0.0)
    rec = run.stats["cycle_stop"]
    assert rec["reason"] == "budget" and run.stats["budget_cancel"] is True
    assert ses.exists() and rec["shipped"] is True


def test_the_stream_delivers_a_restored_board_the_poll_never_saw(tmp_path, monkeypatch):
    """The live board moved on before every poll (the bga100 miss): the SSE
    stream still sends the board restored on cancel before it closes."""
    run, ses = _run(tmp_path, monkeypatch, BGA100, midpass=True)
    rec = run.stats["cycle_stop"]
    assert rec["reason"] == "cycle" and rec["shipped"] is True
    assert ses.read_bytes() == b"(session board-pass-5)"


def test_a_restored_board_never_served_is_not_guessed(tmp_path, monkeypatch):
    """No stream and the live board moved on before every poll: the board
    Freerouting restored was never seen, so nothing is shipped (no stale board)."""
    run, ses = _run(tmp_path, monkeypatch, BGA100, midpass=True, stream=False)
    rec = run.stats["cycle_stop"]
    assert rec["reason"] == "cycle" and rec["shipped"] is False
    assert "never served" in rec["shipped_how"]
    assert not ses.exists() and run.returncode == 1


def test_a_server_that_never_comes_up_returns_none(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_FR_EXIT", "1")
    run, _ = _run(tmp_path, monkeypatch, BGA100)
    assert run is None


def test_the_driver_gives_up_at_the_hard_timeout(monkeypatch):
    class Stuck:
        def start_job(self, dsn, name, settings=None):
            return "j"

        def job(self, jid):
            return {"state": "RUNNING", "output": None}

        def logs(self, jid):
            return []

        def output(self, jid):
            return None

        def cancel(self, jid):
            self.cancelled = True

        def stream_outputs(self, jid, sink):
            pass
    t = [0.0]
    c = Stuck()
    w, hard = fr_api.drive_job(c, b"", "b", timeout_s=10.0, stop_s=5.0,
                               clock=lambda: t[0],
                               sleep=lambda s: t.__setitem__(0, t[0] + 1.0))
    assert hard is True and w.cancelled == "budget" and c.cancelled


def test_server_args_keep_the_load_bearing_flags_and_drop_the_job_files():
    cli = ["-de", "a.dsn", "-do", "a.ses", "--user_data_path=/cfg", "-host", "kicad-mcp",
           "-mt", "1", "--router.optimizer.max_threads=1", "--router.job_timeout=00:10:00"]
    got = fr_api.server_args(cli, 4242)
    assert "-de" not in got and "-do" not in got and "a.dsn" not in got
    assert not any(a.startswith("--router.job_timeout") for a in got)
    for keep in ("--user_data_path=/cfg", "-host", "kicad-mcp", "-mt", "1",
                 "--router.optimizer.max_threads=1"):
        assert keep in got
    assert "--api_server.enabled=true" in got
    assert "--api_server.endpoints=http://127.0.0.1:4242" in got
    assert "--api_server.authentication.enabled=false" in got


def test_the_api_path_is_opt_in_and_2_5_only(monkeypatch):
    monkeypatch.delenv(fr_api.ENV, raising=False)
    assert not fr_api.wants_api({}, (2, 5, 0))
    assert fr_api.wants_api({"cycle_stop": True}, (2, 5, 0))
    assert not fr_api.wants_api({"cycle_stop": True}, (2, 4, 1))
    assert not fr_api.wants_api({"cycle_stop": True}, (2, 2, 4))
    monkeypatch.setenv(fr_api.ENV, "1")
    assert fr_api.wants_api({}, (2, 5, 0))
    assert not fr_api.wants_api({"cycle_stop": False}, (2, 5, 0))


# ------------------------------------------------------- through the backend

@pytest.fixture
def fake_backend(tmp_path, monkeypatch):
    from kicad_mcp.autorouter.freerouting import FreeroutingJarBackend
    java = tmp_path / "java"
    java.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
    java.chmod(0o755)
    jar = tmp_path / "freerouting-2.5.0.jar"
    jar.write_bytes(b"")
    argv = tmp_path / "argv.jsonl"
    monkeypatch.setenv("FAKE_FR_ARGV", str(argv))
    monkeypatch.setenv("FAKE_FR_SCORES", json.dumps(BGA100))
    monkeypatch.setattr(fr_api, "POLL_S", 0.01)
    dsn = tmp_path / "b.dsn"
    dsn.write_text("(pcb b)")

    def route(options, jar_path=jar):
        be = FreeroutingJarBackend(jar_path=jar_path, java_path=str(java))
        return be.route(dsn, tmp_path / "out", options=options, timeout_s=60.0), \
            [a for a in map(json.loads, argv.read_text().splitlines()) if "-jar" in a]
    return route, tmp_path


def test_the_backend_routes_through_the_api_when_asked(fake_backend):
    route, _ = fake_backend
    res, argvs = route({"cycle_stop": True})
    assert res.ok, res.reason
    assert res.ses_path.read_bytes() == b"(session board-pass-5)"
    assert res.stats["cycle_stop"]["reason"] == "cycle"
    (argv,) = argvs
    assert "--api_server.enabled=true" in argv and "-de" not in argv
    assert any(a.startswith("--user_data_path=") for a in argv)
    assert "--router.optimizer.max_threads=1" in argv
    cfg = Path(next(a for a in argv if a.startswith("--user_data_path="))
               .split("=", 1)[1]) / "freerouting.json"
    assert json.loads(cfg.read_text())["gui"]["enabled"] is False


def test_the_backend_keeps_the_cli_by_default_and_on_older_jars(fake_backend, tmp_path):
    route, _ = fake_backend
    res, argvs = route({})
    assert res.ok and "-de" in argvs[-1] and "cycle_stop" not in res.stats
    old = tmp_path / "freerouting-2.4.1.jar"
    old.write_bytes(b"")
    res, argvs = route({"cycle_stop": True}, jar_path=old)
    assert res.ok and "-de" in argvs[-1] and "cycle_stop" not in res.stats


def test_the_backend_falls_back_to_the_cli_when_the_server_fails(fake_backend, monkeypatch):
    route, _ = fake_backend
    monkeypatch.setenv("FAKE_FR_EXIT", "1")
    res, argvs = route({"cycle_stop": True})
    assert res.ok and "-de" in argvs[-1]
    assert res.stats["cycle_stop"] == {
        "engine": "cli", "fallback": "the API server did not come up or refused the job"}


def test_a_job_refused_before_it_starts_falls_back(tmp_path, monkeypatch):
    """2.5.0 refuses a session whose host header is not '<Tool>/<Version>':
    the driver normalises it, and a refusal before the job starts returns None
    (CLI fallback) rather than a failed route."""
    assert fr_api.FrApiClient("http://x").headers[
        "Freerouting-Environment-Host"] == "kicad-mcp/1.0"
    assert fr_api.FrApiClient("http://x", host="KiCad/10.0").headers[
        "Freerouting-Environment-Host"] == "KiCad/10.0"
    monkeypatch.setattr(fr_api.FrApiClient, "__init__", _bad_host_init)
    run, _ = _run(tmp_path, monkeypatch, BGA100)
    assert run is None


_real_init = fr_api.FrApiClient.__init__


def _bad_host_init(self, base, timeout_s=30.0, host="kicad-mcp"):
    _real_init(self, base, timeout_s, host)
    self.headers["Freerouting-Environment-Host"] = "kicad-mcp"


def test_the_crc_the_driver_keys_on_is_zlib_crc32():
    # the real job record's output.crc32 equals zlib.crc32 of the SES bytes
    # (bga100, 2026-11-23: crc32 3542092711 for the 26729-byte restored board)
    w = fr_api._Watch()
    w.see_board(b"(session x)")
    assert list(w.boards) == [zlib.crc32(b"(session x)")]


# ------------------------------------------------------------- the real jar

@pytest.mark.freerouting
@pytest.mark.slow
def test_bga100_first_route_stops_on_its_cycle(tmp_path):
    """The measured board: the first run stops on its cycle, ships the board
    Freerouting restored, and that board is graded by KiCad's DRC."""
    from kicad_mcp.authoring import project_builder as pb
    from kicad_mcp.autorouter.freerouting import FreeroutingJarBackend
    from kicad_mcp.autorouter.orchestrator import autoroute
    be = FreeroutingJarBackend()
    ok, why = be.available()
    if not ok or be.version not in ("2.5.0", "2.6.0"):
        pytest.skip(why or f"measured on 2.5.0, not {be.version}")
    name = "bga100_stm32f103"
    spec = json.loads((Path(__file__).parent / "datasets" / "bga_2549"
                       / f"{name}.spec.json").read_text())
    assert pb.build_project(spec, tmp_path / "b", project_name=name, schematic=False)["ok"]
    t = time.monotonic()
    res = autoroute(tmp_path / "b" / f"{name}.kicad_pcb", be,
                    out_pcb=tmp_path / "r.kicad_pcb", timeout_s=900.0,
                    options={"cycle_stop": True})
    wall = time.monotonic() - t
    rec = res["cycle_stop"]
    assert res["ok"], res.get("reason")
    assert rec["engine"] == "api" and rec["shipped"] is True, rec
    assert res["unconnected_after"] is not None
    if rec["reason"] == "cycle":
        assert rec["cycle"]["period"] >= 1
    assert wall < 900.0
