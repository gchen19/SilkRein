"""SR-2891 — Freerouting 2.5.0's API job must route the board its CLI job routes.

Both paths run through ``RoutingJobScheduler``, which loads the board with the
job's settings AS THEY ARE at that moment and merges defaults + DSN + CLI only
afterwards; the board-level overrides (copper-to-edge and hole clearance,
clearance tolerance, plane nets, plane-as-obstacle) are applied at that load
and never again. The CLI job holds its merged settings before it is queued; an
API job held a bare ``RouterSettings``, so its board was loaded without them —
a different board from the first pass on. :func:`fr_api.load_time_settings`
posts them to the job before start. The ``freerouting`` test checks the
verification signal on the real jar: the same fanout board hash and the same
pass-1 score through both paths on bga100.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from kicad_mcp.autorouter import fr_api

FAKE = Path(__file__).parent / "_fake_fr_api_server.py"


def test_load_time_settings_are_the_jar_defaults_without_overrides():
    assert fr_api.load_time_settings(["-mt", "1"]) == {
        "copper_to_edge_clearance_um": 250.0, "hole_clearance_um": 0.0,
        "clearance_tolerance_um": 1.0, "plane_nets": [], "plane_as_obstacle": False}


def test_load_time_settings_follow_the_cli_merge_order(tmp_path):
    """DefaultSettings < freerouting.json ``router`` < ``--router.*`` argv."""
    (tmp_path / "freerouting.json").write_text(json.dumps({"router": {
        "copper_to_edge_clearance_um": 300.0, "hole_clearance_um": 150.0,
        "fanout": {"enabled": True}}}))
    got = fr_api.load_time_settings([f"--user_data_path={tmp_path}",
                                     "--router.hole_clearance_um=200",
                                     "--router.plane_nets=GND, VCC",
                                     "--router.plane_as_obstacle=true"])
    assert got["copper_to_edge_clearance_um"] == 300.0         # from the json
    assert got["hole_clearance_um"] == 200.0                   # argv beats json
    assert got["plane_nets"] == ["GND", "VCC"]
    assert got["plane_as_obstacle"] is True
    assert "fanout" not in got                                 # not a load-time key


def test_the_defaults_are_not_shared_between_calls():
    fr_api.load_time_settings([])["plane_nets"].append("X")
    assert fr_api.load_time_settings([])["plane_nets"] == []


def test_the_api_job_gets_its_load_time_settings_before_it_starts(tmp_path, monkeypatch):
    rec = tmp_path / "settings.json"
    monkeypatch.setenv("FAKE_FR_SETTINGS", str(rec))
    monkeypatch.setenv("FAKE_FR_SCORES", json.dumps([100.0, 200.0]))
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "freerouting.json").write_text(json.dumps(
        {"router": {"copper_to_edge_clearance_um": 127.0}}))
    dsn, ses = tmp_path / "b.dsn", tmp_path / "b.ses"
    dsn.write_text("(pcb b)")
    run = fr_api.run_api([sys.executable, str(FAKE)],
                         ["-de", str(dsn), "-do", str(ses), f"--user_data_path={cfg}",
                          "-mt", "1"], dsn, ses, 30.0, None, poll_s=0.01, ready_s=20.0)
    assert run is not None and run.returncode == 0
    # the fake refuses POST /settings once the job has started, so a record
    # means the settings were in place before the board was loaded
    posted = json.loads(rec.read_text())
    assert posted == {**fr_api.LOAD_TIME_DEFAULTS, "copper_to_edge_clearance_um": 127.0}


# ---------------------------------------------------------------------------
# live: the verification signal on the real 2.5.0 jar

_HASH = re.compile(r"Fanout stage started on board '([0-9a-f]+)'")


def _first_pass(log: str) -> tuple[str | None, dict | None]:
    from kicad_mcp.autorouter.fr_budget import passes_from_log
    h = _HASH.search(log or "")
    passes = passes_from_log(log)
    return (h.group(1) if h else None), (passes[0] if passes else None)


@pytest.mark.freerouting
def test_bga100_api_job_routes_the_cli_jobs_board(tmp_path):
    """Same DSN, same flags, one pass: the API job's fanout board hash and its
    pass-1 score are the CLI job's. Measured 2026-11-24 on the board
    ``autoroute`` exports: CLI ``9ebb2b19…`` 800.23 / 16; API before the fix
    ``def45115…`` (its own board), after it ``9ebb2b19…``. The pass-1 score
    happened to agree there before the fix too, so the HASH is the signal."""
    from kicad_mcp.authoring import project_builder as pb
    from kicad_mcp.autorouter.dsn import export_dsn
    from kicad_mcp.autorouter.freerouting import (
        FreeroutingJarBackend,
        _write_headless_config,
        freerouting_cli_args,
    )
    be = FreeroutingJarBackend()
    ok, why = be.available()
    if not ok or be.version not in ("2.5.0", "2.6.0"):
        pytest.skip(why or f"measured on 2.5.0, not {be.version}")
    name = "bga100_stm32f103"
    spec = json.loads((Path(__file__).parent / "datasets" / "bga_2549"
                       / f"{name}.spec.json").read_text())
    assert pb.build_project(spec, tmp_path / "b", project_name=name, schematic=False)["ok"]
    dsn = tmp_path / f"{name}.dsn"
    export_dsn(tmp_path / "b" / f"{name}.kicad_pcb", dsn)
    java_jar = [str(be._java), "-jar", str(be._jar)]
    opts = {"passes": 1, "neck_width_um": 127.0}

    cfg_cli, cfg_api = tmp_path / "cfg_cli", tmp_path / "cfg_api"
    for cfg in (cfg_cli, cfg_api):
        _write_headless_config(cfg, be.version)
    cli = subprocess.run(
        [*java_jar, *freerouting_cli_args(be.version, dsn, tmp_path / "cli.ses",
                                          cfg_cli, opts)],
        capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=600, check=False)
    api = fr_api.run_api(java_jar, freerouting_cli_args(
        be.version, dsn, tmp_path / "api.ses", cfg_api, {**opts, "job_timeout_s": None}),
        dsn, tmp_path / "api.ses", 600.0, None)
    assert api is not None and api.returncode == 0, api and api.stderr

    cli_hash, cli_pass = _first_pass(cli.stdout + cli.stderr)
    api_hash, api_pass = _first_pass(api.stdout)
    assert cli_hash and cli_pass, cli.stdout[-2000:]
    assert api_hash == cli_hash
    assert (api_pass["score"], api_pass["unrouted"]) == (cli_pass["score"],
                                                         cli_pass["unrouted"])
