"""SR-2747 — the Freerouting pass-cap memo is bounded, LRU-evicted, safe under
concurrent writers, and tolerant of a corrupt or pre-SR-2747 file.

Before: ``fr_pass_caps.json`` grew one entry per distinct job forever, and two
sessions settling at once each read the memo, added their entry and replaced
the file — the second replace dropped the first session's entry.
"""
from __future__ import annotations

import json
import multiprocessing as mp
from pathlib import Path

import pytest

from kicad_mcp.autorouter import fr_pass_cap as fpc

#: A cycling log: pass 1 is the best, three passes after it repeat a score.
CYCLE_LOG = "\n".join(
    f"INFO Auto-routing pass #{n} on board 'x' was completed in 1.00 seconds "
    f"with score {s} (21 unrouted and 0 violations)"
    for n, s in enumerate([742.72, 287.07, 274.83, 287.07], 1))


def _entry(cap=1, score=742.72, **extra):
    return {"cap": cap, "best_score": score, "best_unrouted": 21,
            "passes_seen": 4, "after_best": 3, "wasted_s": 3.0, **extra}


@pytest.fixture
def memo(tmp_path, monkeypatch):
    path = tmp_path / "caps" / "memo.json"
    monkeypatch.setenv(fpc.ENV, str(path))
    monkeypatch.delenv("SILKROUTE_FR_PASS_CAPS_MAX", raising=False)
    return path


def _dsn(tmp_path: Path, n: int) -> Path:
    p = tmp_path / f"b{n}.dsn"
    p.write_text(f"(pcb b{n}) (net N{n})")
    return p


def _learn(tmp_path, n):
    pc = fpc.PassCap(_dsn(tmp_path, n), "2.5.0", (2, 5, 0), {})
    assert pc.applied is None
    assert pc.settle(CYCLE_LOG)["learned"]["cap"] == 1
    return pc.key


def test_the_memo_never_holds_more_than_the_cap(tmp_path, memo, monkeypatch):
    monkeypatch.setenv(fpc.MAX_ENV, "3")
    keys = [_learn(tmp_path, n) for n in range(5)]
    got = json.loads(memo.read_text())
    assert len(got) == 3
    assert set(got) == set(keys[2:])              # the two oldest went
    assert all(isinstance(e["last_used"], float) for e in got.values())


def test_a_reproduced_hit_refreshes_its_entry_so_lru_keeps_it(tmp_path, memo, monkeypatch):
    monkeypatch.setenv(fpc.MAX_ENV, "2")
    k0 = _learn(tmp_path, 0)
    k1 = _learn(tmp_path, 1)
    before = json.loads(memo.read_text())[k0]["last_used"]
    hit = fpc.PassCap(_dsn(tmp_path, 0), "2.5.0", (2, 5, 0), {})
    assert hit.applied is not None
    assert hit.settle(CYCLE_LOG.split("\n")[0])["reproduced"] is True
    got = json.loads(memo.read_text())
    assert got[k0]["last_used"] >= before
    k2 = _learn(tmp_path, 2)                       # evicts k1, the least recent
    assert set(json.loads(memo.read_text())) == {k0, k2}
    assert k1 not in json.loads(memo.read_text())


def test_evict_orders_by_last_used_and_ages_old_format_entries_from_learned_at():
    memo = {
        "old": _entry(learned_at="2026-01-01T00:00:00"),        # pre-SR-2747
        "older": _entry(learned_at="2025-01-01T00:00:00"),
        "bare": _entry(),                                       # no stamp at all
        "new": _entry(last_used=4e9),
    }
    assert set(fpc._evict(dict(memo), 2)) == {"new", "old"}
    assert fpc._evict(dict(memo), 10) == memo


@pytest.mark.parametrize("text", ["", "{not json", "[1, 2, 3]", '"a string"', "null"])
def test_a_corrupt_memo_reads_as_empty_and_is_healed_by_the_next_write(
        tmp_path, memo, text):
    memo.parent.mkdir(parents=True)
    memo.write_text(text)
    pc = fpc.PassCap(_dsn(tmp_path, 0), "2.5.0", (2, 5, 0), {})
    assert pc.key is not None and pc.applied is None
    pc.settle(CYCLE_LOG)
    assert list(json.loads(memo.read_text())) == [pc.key]


def test_malformed_entries_are_dropped_and_never_applied(tmp_path, memo):
    key = fpc.job_key(_dsn(tmp_path, 0), "2.5.0", {})
    memo.parent.mkdir(parents=True)
    memo.write_text(json.dumps({key: {"cap": "x"}, "b": 7, "c": {"best_score": 1},
                                "good": _entry()}))
    assert fpc.PassCap(_dsn(tmp_path, 0), "2.5.0", (2, 5, 0), {}).applied is None
    assert set(fpc._load(memo)) == {"good"}


def test_a_pre_2747_memo_is_still_applied(tmp_path, memo):
    key = fpc.job_key(_dsn(tmp_path, 0), "2.5.0", {})
    memo.parent.mkdir(parents=True)
    memo.write_text(json.dumps({key: _entry(cap=4, learned_at="2026-11-01T10:00:00")}))
    pc = fpc.PassCap(_dsn(tmp_path, 0), "2.5.0", (2, 5, 0), {})
    assert pc.options({})["passes"] == 4


def test_a_bad_cap_env_falls_back_to_the_default(monkeypatch):
    monkeypatch.setenv(fpc.MAX_ENV, "lots")
    assert fpc._max_entries() == fpc.MAX_ENTRIES
    monkeypatch.setenv(fpc.MAX_ENV, "0")
    assert fpc._max_entries() == 1


def test_a_failed_write_leaves_no_temp_file_and_never_raises(tmp_path, memo, monkeypatch):
    memo.parent.mkdir(parents=True)

    def boom(*a, **k):
        raise OSError(28)
    monkeypatch.setattr(fpc.os, "replace", boom)
    fpc._update(memo, "k", _entry())
    assert sorted(p.name for p in memo.parent.iterdir()) == ["memo.json.lock"]


def _writer(tmp: str, n: int, start) -> None:
    start.wait()
    for i in range(20):
        _learn(Path(tmp), n * 100 + i)            # a real settle, per session


def test_concurrent_writers_do_not_lose_each_others_entries(tmp_path, memo, monkeypatch):
    monkeypatch.setenv("SILKROUTE_FR_PASS_CAPS_MAX", "1000")
    pytest.importorskip("fcntl")
    ctx = mp.get_context("fork")
    start = ctx.Event()
    procs = [ctx.Process(target=_writer, args=(str(tmp_path), n, start)) for n in range(4)]
    for p in procs:
        p.start()
    start.set()
    for p in procs:
        p.join(60)
        assert p.exitcode == 0
    got = json.loads(memo.read_text())
    assert len(got) == 80
    assert not [p for p in memo.parent.iterdir() if p.suffix == ".tmp"]
