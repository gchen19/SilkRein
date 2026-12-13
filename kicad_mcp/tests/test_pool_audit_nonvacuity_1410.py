"""SR-1410 — the audit suites must not pass on a pool that cannot answer them.

`test_audit_label_placement` and `test_audit_trace_vs_body` assert overlap
*bars*: `actual = overlaps.get(pair, 0)` then `actual > target`. On a pool with
none of the relevant kinds every bar reads 0 and the row passes having examined
nothing — which is how two xfail rows came to XPASS while their fixtures were
broken:

* `density_grid_4x4_clustered` auto-splits into four sub-sheets and
  `build_and_pool` reads only the top one, so its pool is entirely empty;
* `mcu_dense_left_bus` emits zero labels, global labels and power symbols,
  while the same build warns that 8 label items still overlap.

`assert_bars_are_answerable` refuses both. These tests pin it, because a
non-vacuity guard that is itself vacuous would be the same defect one level up.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch.obstacle_pool import Kind

from .util.pool_audit import assert_bars_are_answerable

_ANNOTATION = {Kind.LABEL, Kind.GLOBAL_LABEL, Kind.POWER_SYMBOL}


class _FakeObstacle:
    def __init__(self, kind: Kind) -> None:
        self.kind = kind


class _FakePool:
    """Only `iter_obstacles` is used by the guard."""

    def __init__(self, kinds) -> None:
        self._obs = [_FakeObstacle(k) for k in kinds]

    def iter_obstacles(self):
        return iter(self._obs)


def test_an_empty_pool_is_refused():
    """The `density_grid_4x4_clustered` case — auto-split leaves nothing."""
    with pytest.raises(pytest.fail.Exception, match="EMPTY"):
        assert_bars_are_answerable(_FakePool([]), require_any=_ANNOTATION, fixture="fx")


def test_a_pool_without_the_suites_subject_is_refused():
    """The `mcu_dense_left_bus` case — 9 bodies and 21 wires, zero annotations.

    ⚠ This is the one a bars-derived check misses: `(BODY, WIRE_SEGMENT)` is in
    the bars, so "some barred kind is present" is TRUE here and lets the
    label-less fixture through. The requirement has to be the suite's SUBJECT.
    """
    pool = _FakePool([Kind.BODY] * 9 + [Kind.WIRE_SEGMENT] * 21)
    with pytest.raises(pytest.fail.Exception, match="none of"):
        assert_bars_are_answerable(pool, require_any=_ANNOTATION, fixture="fx")


def test_a_healthy_pool_passes():
    """`mcu_left_side_bus`-shaped: 8 labels. Must not fire."""
    pool = _FakePool([Kind.LABEL] * 8 + [Kind.WIRE_SEGMENT] * 8 + [Kind.BODY])
    assert_bars_are_answerable(pool, require_any=_ANNOTATION, fixture="fx")


def test_power_symbols_alone_satisfy_the_annotation_requirement():
    """⚠ `power_symbol_dense` legitimately has 0 labels and 10 power symbols.

    Requiring a LABEL specifically would fail an honest fixture, which is why
    the label suite asks for any of the three annotation kinds.
    """
    pool = _FakePool([Kind.POWER_SYMBOL] * 10 + [Kind.WIRE_SEGMENT] * 10)
    assert_bars_are_answerable(pool, require_any=_ANNOTATION, fixture="fx")


def test_the_trace_suite_requirement_admits_a_label_free_fixture():
    """⚠ `bus_with_clearance` has 0 labels / 0 power symbols but 20 wires.

    The trace suite audits geometry, so requiring an annotation there would
    fail honest rows — the two suites need DIFFERENT requirements.
    """
    pool = _FakePool([Kind.WIRE_SEGMENT] * 20 + [Kind.BODY] * 3)
    assert_bars_are_answerable(
        pool, require_any={Kind.WIRE_SEGMENT, Kind.BODY}, fixture="fx")
    with pytest.raises(pytest.fail.Exception):
        assert_bars_are_answerable(pool, require_any=_ANNOTATION, fixture="fx")
