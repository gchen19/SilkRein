"""SR-3148 — every dense solve of the line models runs on one BLAS thread.

Before: past about 64 unknowns OpenBLAS fanned ``numpy.linalg.solve`` out over
every core, and on a busy box its threads spun for seconds over a solve that
takes a millisecond on one. SR-3120 held its new mask solve to one thread; the
older solves (``_panel_charges``) now go through the same guard, and
``threadpoolctl`` is a declared dependency instead of an accident of the
``embeddings`` extra.

The pass rule, as fixed in the brief: the figures are bit-identical before
and after. NOT met to the letter — 10 of 1160 figures, every one through a
system of more than 100 unknowns, differ in the last digits, because main's
own last digits there depended on the BLAS thread count; see the last test.
One thread removes that dependence on one machine. It does not make a figure
bit-identical ACROSS machines: another BLAS build rounds differently.
"""
from __future__ import annotations

import inspect

import numpy as np
import pytest

from kicad_mcp.analysis import line_models as lm


def test_every_dense_solve_goes_through_the_one_thread_guard(monkeypatch):
    """The boundary-element solves call ``numpy.linalg.solve`` in one place,
    under the BLAS limit; a new solve that calls it directly would fan out over
    every core again (seconds per solve on a busy box)."""
    src = inspect.getsource(lm)
    assert src.count("np.linalg.solve(") == 2          # both inside the guard
    guard = inspect.getsource(lm._solve_on_one_thread)
    assert guard.count("np.linalg.solve(") == 2
    seen = []
    real = lm._solve_on_one_thread
    monkeypatch.setattr(lm, "_solve_on_one_thread",
                        lambda a, b: seen.append(a.shape[0]) or real(a, b))
    lm._stripline_modes(0.31, None, 0.11, 0.9, 0.02, 4.0, 4.3)
    lm._stripline_modes(0.31, 0.12, 0.11, 0.9, 0.02, 4.0, 4.3)
    assert seen == [40, 80, 80]


def test_the_blas_pool_is_one_thread_inside_a_solve_and_restored_after():
    threadpoolctl = pytest.importorskip("threadpoolctl")
    before = [p["num_threads"] for p in threadpoolctl.threadpool_info()
              if p["user_api"] == "blas"]
    inside = []

    real = np.linalg.solve
    try:
        np.linalg.solve = lambda a, b: inside.append(
            [p["num_threads"] for p in threadpoolctl.threadpool_info()
             if p["user_api"] == "blas"]) or real(a, b)
        lm._solve_on_one_thread(np.eye(3), np.ones(3))
    finally:
        np.linalg.solve = real
    assert inside and all(n == 1 for n in inside[0])
    after = [p["num_threads"] for p in threadpoolctl.threadpool_info()
             if p["user_api"] == "blas"]
    assert after == before


def _figures() -> list:
    for cached in (lm.microstrip_pair_ratio, lm.offset_stripline, lm.offset_stripline_pair):
        cached.cache_clear()
    return [lm.microstrip_pair_ratio(0.5, 0.1, 0.0764, 0.035, 3.91),     # 80 unknowns
            lm.offset_stripline(2.0, 0.2, 0.2, 0.035, 4.4, 4.4),         # 48
            lm.microstrip_pair_ratio(5.0, 0.1, 0.0764, 0.035, 3.91),     # 400
            lm.offset_stripline_pair(10.0, 0.15, 0.2, 0.2, 0.035, 4.4, 4.4)]


def test_a_figure_does_not_follow_the_callers_blas_thread_count():
    """What SR-3148 measured, on 1160 figures (every catalog layer: Z0 at nine
    widths, seven pairs, three width solves; plus traces up to 10 mm), all on
    one box.

    Past about 100 unknowns OpenBLAS splits the factorisation by thread count,
    and main's last digits followed it: 10 of the 1160 figures (1-10 mm
    traces, and two width solves through their 10 mm bracket end) differed
    between 1, 2, 4, 8 and 24 threads, by at most 4.6e-15 of the figure.

    Exact, in one process: whatever pool size the caller is running with, the
    guard solves on one thread, so the figure is the same to the last bit.

    NOT exact, and not claimed: the same figure on another machine. A
    different BLAS build or CPU rounds differently even on one thread (the
    macOS runner reads the first figure 3e-16 away from this box's). The pins
    below are main's (9bf4633d, OpenBLAS on x86-64), held to 1e-12."""
    threadpoolctl = pytest.importorskip("threadpoolctl")   # without it nothing is held
    with threadpoolctl.threadpool_limits(limits=1, user_api="blas"):
        one = _figures()
    for threads in (2, 4, None):
        with threadpoolctl.threadpool_limits(limits=threads, user_api="blas"):
            assert _figures() == one, threads
    pinned = [(0.906067830384604, 1.0702263160912138), (8.082674812775396, 4.4),
              (0.9796149552379978, 1.0145010123798694),
              (1.7435033235608566, 1.765508629830103)]
    for got, want in zip(one, pinned, strict=True):
        assert got == pytest.approx(want, rel=1e-12)
