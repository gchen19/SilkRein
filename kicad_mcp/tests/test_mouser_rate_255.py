"""#255 — the Mouser call ceilings hold across backends, threads and restarts.

No network (``_http_post_json`` is patched), no real sleep (fake clock), and no
write outside ``tmp_path``.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from unittest.mock import patch

import pytest
from silkroute.parts.footprints import mouser_rate as rate

from kicad_mcp.footprints.mouser import MouserBackend, MouserRateLimitError

KEY = "not-a-real-key-0001"


class _Clock:
    def __init__(self):
        self.now = 1_000_000.0
        self.slept: list[float] = []

    def time(self):
        return self.now

    def sleep(self, s):
        self.slept.append(s)
        self.now += s


@pytest.fixture
def clock(monkeypatch):
    c = _Clock()
    monkeypatch.setattr(rate, "_now", c.time)
    monkeypatch.setattr(rate, "_sleep", c.sleep)
    rate._WINDOWS.clear()
    return c


@pytest.fixture
def post():
    with patch("kicad_mcp.footprints.mouser._http_post_json",
               return_value={"Errors": [], "SearchResults": {
                   "NumberOfResult": 0, "Parts": []}}) as p:
        yield p


@pytest.fixture
def state(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv(rate.STATE_ENV, str(tmp_path / "rate"))
    return tmp_path / "rate"


def _restart():
    rate._WINDOWS.clear()


def test_the_suite_does_not_use_the_real_cache():
    assert os.environ[rate.STATE_ENV] == "off"
    assert rate.shared_window(KEY).path is None


def test_the_31st_call_in_a_minute_waits_across_backends(clock, post):
    for _ in range(30):
        MouserBackend(api_key=KEY).search_parts("x")
    assert clock.slept == []
    late = MouserBackend(api_key=KEY)
    late.search_parts("x")
    assert clock.slept == [pytest.approx(60.0)]
    assert late.rate_limit_waited_s == pytest.approx(60.0)
    assert post.call_count == 31


def test_call_1001_in_a_day_is_refused_across_backends(clock, post):
    for _ in range(1000):
        MouserBackend(api_key=KEY).search_parts("x")
        clock.now += 3
    with pytest.raises(MouserRateLimitError, match="1000 calls"):
        MouserBackend(api_key=KEY)._acquire()
    _, meta = MouserBackend(api_key=KEY).search_parts("x")
    assert meta["rate_limited"] is True and post.call_count == 1000
    clock.now += 86400                              # ... and the day slides
    assert "error" not in MouserBackend(api_key=KEY).search_parts("x")[1]


def test_two_keys_do_not_share_a_window(clock, post):
    for _ in range(30):
        MouserBackend(api_key=KEY).search_parts("x")
    MouserBackend(api_key=KEY + "-other").search_parts("x")
    assert clock.slept == []


def test_the_ceiling_is_the_callers_the_count_is_the_keys(clock, post):
    for _ in range(5):
        MouserBackend(api_key=KEY).search_parts("x")
    _, meta = MouserBackend(api_key=KEY, calls_per_day=5).search_parts("x")
    assert meta["rate_limited"] is True


def test_the_mcp_tool_says_it_waited(clock, post, monkeypatch):
    from kicad_mcp.server import find_parts_mouser
    monkeypatch.setenv("MOUSER_API_KEY", KEY)
    outs = [find_parts_mouser("x") for _ in range(31)]
    assert all("rate_limit_waited_s" not in o for o in outs[:30])
    assert outs[30]["ok"] and outs[30]["rate_limit_waited_s"] == 60.0


def test_threads_cannot_overshoot_the_minute():
    """40 threads, one key, a clock that only moves when somebody sleeps."""
    lock, now = threading.Lock(), [0.0]

    def sleep(s):
        with lock:
            now[0] += s

    def work():
        lim = rate._RateLimiter(per_minute=10, per_day=1000, time_fn=lambda: now[0],
                                sleep_fn=sleep, window=rate.shared_window(KEY))
        lim.acquire()

    threads = [threading.Thread(target=work) for _ in range(40)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    taken = rate.shared_window(KEY)._calls
    assert len(taken) == 40
    for t in taken:
        assert sum(1 for u in taken if 0 <= t - u < 60) <= 10


# --- the state file ---------------------------------------------------------

def test_a_restart_keeps_the_count_and_the_file_holds_no_key(clock, post, state):
    for _ in range(30):
        MouserBackend(api_key=KEY).search_parts("x")
    _restart()
    MouserBackend(api_key=KEY).search_parts("x")
    assert len(clock.slept) == 1
    (saved,) = state.glob("*.json")
    assert list(json.loads(saved.read_text())) == ["calls"]
    for f in state.iterdir():
        assert KEY not in f.name and KEY not in f.read_text()


def test_two_processes_count_each_other(clock, state):
    one, two = (rate._CallWindow(state / "w.json") for _ in range(2))
    assert [w.take(clock.now, 2, 9) for w in (one, two)] == [0.0, 0.0]
    assert one.take(clock.now, 2, 9) == pytest.approx(60.0)


@pytest.mark.parametrize("text", ["{not json", "[]", '{"calls": [NaN]}', '{"calls": 3}'])
def test_a_corrupt_file_neither_blocks_nor_forgets(clock, state, text):
    w = rate._CallWindow(state / "w.json")
    w.take(clock.now, 2, 9)
    w.path.write_text(text)
    assert w.take(clock.now, 2, 9) == 0.0           # the second of two
    assert w.take(clock.now, 2, 9) > 0
    assert len(json.loads(w.path.read_text())["calls"]) == 2


def test_an_unwritable_directory_falls_back_to_memory(clock, tmp_path):
    (tmp_path / "file").write_text("")
    w = rate._CallWindow(tmp_path / "file" / "w.json")
    assert w.take(clock.now, 1, 9) == 0.0
    assert w.path is None and w.take(clock.now, 1, 9) > 0


def test_a_clock_set_back_does_not_hold_the_window(clock, state):
    w = rate._CallWindow(state / "w.json")
    w.take(clock.now, 1, 9)
    back = clock.now - 7200
    assert w.take(back, 1, 9) == pytest.approx(60.0)
    assert w.take(back + 61, 1, 9) == 0.0


def test_the_default_directory_follows_xdg(monkeypatch, tmp_path):
    monkeypatch.delenv(rate.STATE_ENV)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    assert rate._state_dir() == tmp_path / "kicad_mcp" / "mouser_rate"


def test_without_a_key_nothing_is_shared_or_written(state):
    assert rate.shared_window(None).path is None
    assert rate.shared_window("") is not rate.shared_window("")
