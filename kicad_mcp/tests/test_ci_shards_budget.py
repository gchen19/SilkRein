"""The hosted shard plan's time budget (``.github/ci_shards.py``).

The plan packs a lane by measured time into jobs that each fit a hosted
runner's 6 h cap with headroom. These tests pin the packing arithmetic on
synthetic tables, so they collect nothing and run in milliseconds. In this
repo the script lives in the public-release overlay; in the exported tree it
is ``.github/ci_shards.py``.
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CANDIDATES = (ROOT / ".github" / "ci_shards.py",
              ROOT / ".github" / "public_release" / "overlay" / ".github" / "ci_shards.py")
SCRIPT = next((p for p in CANDIDATES if p.exists()), None)

pytestmark = pytest.mark.skipif(SCRIPT is None, reason="no ci_shards.py in this tree")


@pytest.fixture(scope="module")
def cs(tmp_path_factory):
    # The script finds pyproject.toml beside ``.github/``; the overlay copy has
    # none there, so load it from a tree that does.
    root = tmp_path_factory.mktemp("tree")
    (root / ".github").mkdir()
    (root / "kicad_mcp").mkdir()
    shutil.copy(SCRIPT, root / ".github" / "ci_shards.py")
    shutil.copy(ROOT / "kicad_mcp" / "pyproject.toml", root / "kicad_mcp" / "pyproject.toml")
    spec = importlib.util.spec_from_file_location("ci_shards_under_test",
                                                  root / ".github" / "ci_shards.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod      # dataclasses look the module up by name
    try:
        spec.loader.exec_module(mod)
        yield mod
    finally:
        sys.modules.pop(spec.name, None)


def test_pack_puts_every_test_in_exactly_one_job(cs):
    times = {f"tests/test_{i % 7}.py::t{i}": float(i * 13 % 400) for i in range(60)}
    ids = sorted(times)
    jobs, walls = cs.pack(ids, 3, times, workers=4)
    assert sorted(n for j in jobs for n in j) == ids
    assert len(walls) == 3


def test_loadfile_keeps_a_file_in_one_job(cs):
    # Module state (the selection memo) is shared within a file, and xdist's
    # loadfile schedules a file as one piece: the plan must not split it.
    times = {f"tests/test_{f}.py::t{i}": 600.0 for f in "abcdef" for i in range(5)}
    jobs, _ = cs.pack(sorted(times), 3, times, workers=2, dist="loadfile")
    for job in jobs:
        files = {n.split("::")[0] for n in job}
        for f in files:
            assert all(n in job for n in times if n.startswith(f + "::"))


def test_a_job_wall_is_its_busiest_worker(cs):
    times = {"tests/test_a.py::long": 1000.0, "tests/test_a.py::s1": 10.0,
             "tests/test_a.py::s2": 10.0}
    _, walls = cs.pack(sorted(times), 1, times, workers=4)
    assert walls == [1000.0]
    _, walls = cs.pack(sorted(times), 1, times, workers=1)
    assert walls == [1020.0]


def test_auto_parts_fits_the_target(cs):
    hour = 3600.0
    times = {f"tests/test_x.py::t{i}": hour for i in range(16)}
    # 16 one-hour tests, 4 workers a job, 3 h target -> 12 per job -> 2 jobs.
    parts = cs.auto_parts(sorted(times), times, 4, "load", target_min=180)
    assert parts == 2
    assert max(cs.pack(sorted(times), parts, times, 4)[1]) <= 3 * hour


def test_auto_parts_stops_at_a_single_long_test(cs):
    # A test longer than the target alone cannot be split further: packing
    # stops at the fewest jobs that reach it instead of a job per test.
    times = {"tests/test_x.py::huge": 5 * 3600.0,
             **{f"tests/test_x.py::t{i}": 60.0 for i in range(20)}}
    assert cs.auto_parts(sorted(times), times, 4, "load", target_min=180) == 1


def test_the_seed_never_overrides_a_hosted_time(cs, tmp_path, monkeypatch):
    seed, hosted = tmp_path / "seed.json", tmp_path / "hosted.json"
    seed.write_text(json.dumps({"tests/a.py::t": 100.0, "tests/b.py::t": 50.0}))
    hosted.write_text(json.dumps({"tests/a.py::t": 7.0}))
    monkeypatch.setattr(cs, "SEED", seed)
    monkeypatch.setattr(cs, "DURATIONS", hosted)
    times = cs.load_durations()
    assert times["tests/a.py::t"] == 7.0
    assert times["tests/b.py::t"] == pytest.approx(50.0 * cs.SEED_FACTOR, abs=0.1)


def test_the_budget_has_headroom_under_the_cap(cs):
    assert cs.TARGET_MIN < cs.BUDGET_MIN < cs.MAX_MINUTES < 360
    for lane in cs.LANES.values():
        for s in lane.shards:
            assert s.target_min <= cs.TARGET_MIN
            if s.parts == cs.AUTO:
                assert s.balance, s.name


def test_over_cap_tests_are_deselected_from_the_heavy_lanes(cs):
    for name in ("slow", "openems", "sch-gd-heavy"):
        assert set(cs.OVER_CAP) <= set(cs.LANES[name].deselect), name


def test_the_lane_that_installs_krt_runs_the_krt_tests(cs):
    """#356: the routing lane installed KRT and never collected the tests that
    read the KRT ledger, because they carry neither of its two markers."""
    ids = cs.collect(cs.LANES["routing"].markers, [str(ROOT / "kicad_mcp/tests/test_pcb_toys.py")])
    assert any("test_krt_ledger_block_still_holds[" in i for i in ids), ids


def test_the_default_lane_matrix_needs_no_collection(cs, monkeypatch):
    # ci.yml's plan job runs ``matrix default`` with no project install.
    monkeypatch.setattr(cs, "collect", lambda *a, **k: pytest.fail("collected"))
    monkeypatch.delenv(cs.ONLY_ENV, raising=False)  # a scoped PR run's file list
    m = cs.matrix("default")
    assert len(m["include"]) == cs.LANES["default"].shards[0].parts


def test_the_warm_sweeps_get_a_job_each_with_one_worker(cs):
    # SR-3573: each tps546c25 auto-select test spreads its own builds over the
    # runner's cores, so it must be the only pytest worker in its job.
    shard = next(s for s in cs.LANES["sch-gd-heavy"].shards if s.name == "warm-sweeps")
    assert shard.files == cs.WARM_SWEEPS and shard.workers == "1"
    assert shard.parts == len(cs.WARM_SWEEPS) and shard.plan_workers() == 1
    assert not set(cs.WARM_SWEEPS) & set(cs.OVER_CAP)


def test_a_node_id_named_by_one_shard_is_not_collected_by_another(cs, monkeypatch):
    calls = []
    monkeypatch.setattr(cs, "collect",
                        lambda markers, paths=None, ignores=None, deselects=(): calls.append(
                            (paths, deselects)) or [])
    lane = cs.LANES["sch-gd-heavy"]
    rest = next(s for s in lane.shards if s.name == "sch-gd-heavy")
    cs.shard_nodeids(lane, rest)
    assert set(cs.WARM_SWEEPS) <= set(calls[-1][1])
    warm = next(s for s in lane.shards if s.name == "warm-sweeps")
    cs.shard_nodeids(lane, warm)
    assert not set(cs.WARM_SWEEPS) & set(calls[-1][1])


def test_the_longest_sweep_has_one_worker_to_itself(cs, monkeypatch):
    # #524: it started last in the ``sweeps`` job, and the job hit its time cap.
    calls = []
    monkeypatch.setattr(cs, "collect",
                        lambda markers, paths=None, ignores=None, deselects=(): calls.append(
                            (paths, deselects)) or [])
    lane = cs.LANES["slow"]
    solo, sweeps = (next(s for s in lane.shards if s.name == n)
                    for n in ("solo-sweep", "sweeps"))
    assert solo.files == (*cs.WALL_CLOCK, cs.SOLO_SWEEP) and solo.parts == 1
    cs.shard_nodeids(lane, sweeps)
    assert cs.SOLO_SWEEP in calls[-1][1]
    cs.shard_nodeids(lane, solo)
    assert calls[-1][0] == [*cs.WALL_CLOCK, cs.SOLO_SWEEP] and cs.SOLO_SWEEP not in calls[-1][1]


def test_a_wall_clock_budget_is_measured_with_nothing_beside_it(cs, monkeypatch):
    # #567: timed beside three other builds, a 100 s budget took 133 s.
    ignored = []
    monkeypatch.setattr(cs, "collect",
                        lambda markers, paths=None, ignores=None, deselects=(): ignored.append(
                            ignores or []) or [])
    lane = cs.LANES["slow"]
    alone, files = (next(s for s in lane.shards if s.name == n) for n in ("solo-sweep", "files"))
    assert set(cs.WALL_CLOCK) <= set(alone.files) and alone.plan_workers() == 1 and alone.parts == 1
    cs.shard_nodeids(lane, files)
    assert set(cs.WALL_CLOCK) <= set(ignored[-1])
