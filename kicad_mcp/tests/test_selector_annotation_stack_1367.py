"""SR-1367 — ``SELECTOR_ANNOTATION_STACK``: the caption-mash kind in the selection lens.

The greedy fold reads its lex off ``scoring._serialized_lex``, which scores through
``selection_lens_kwargs()``. ``detect_annotation_stack`` is opt-in in
``score_schematic`` and the lens never opted in, so the fold was blind to
``annotation_over_annotation`` while the rescue ladder's ``tier_lex`` saw it.

What is pinned here is the switch's contract (mirroring SR-1662's eclipse flag), not
the adoption decision — that is the census in
``design/sch_gd_1367_annotation_stack_census_2026-09-27.md``:

* OFF is byte-identical to the lens before the switch existed — the key is ABSENT,
  not ``False``, so every splatting call site passes exactly what it did;
* ON adds ``detect_annotation_stack=True`` and touches nothing else;
* it is independent of the ink switch in both directions;
* the selector's own lex (``_serialized_lex``, both its selection and emit frames)
  actually hands the flag to ``score_schematic`` — a switch the scorer never
  receives is a switch that measures nothing.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch import boundary_score
from kicad_mcp.authoring.sch_gd import scoring
from kicad_mcp.authoring.sch_gd import serialize as sch_gd_serialize
from tests.util.rebind import rebind_everywhere

_PINNED = {"detect_ink_overlaps": False, "detect_text_eclipse": False,
           "detect_overlay_short": False}


@pytest.fixture
def switches_off():
    saved = (scoring.SELECTOR_INK_RULER, scoring.SELECTOR_TEXT_ECLIPSE,
             scoring.SELECTOR_ANNOTATION_STACK)
    scoring.SELECTOR_INK_RULER = False
    scoring.SELECTOR_TEXT_ECLIPSE = False
    scoring.SELECTOR_ANNOTATION_STACK = False
    yield
    (scoring.SELECTOR_INK_RULER, scoring.SELECTOR_TEXT_ECLIPSE,
     scoring.SELECTOR_ANNOTATION_STACK) = saved


def test_default_is_off():
    assert scoring.SELECTOR_ANNOTATION_STACK is False, (
        "adopting the caption kind re-ranks the fold — it is a measured decision "
        "(SR-1367 census), not a default")


def test_off_is_byte_identical_to_the_pre_switch_lens(switches_off):
    kw = scoring.selection_lens_kwargs()
    assert kw == _PINNED
    assert "detect_annotation_stack" not in kw, (
        "OFF must not even emit the key: a present-but-False key is equal in "
        "effect today but is not the dict every call site was measured with")
    for flag in (True, False):
        assert "detect_annotation_stack" not in scoring.selection_lens_kwargs(
            overlay_short=flag)


def test_on_adds_only_the_annotation_stack_detector(switches_off):
    scoring.SELECTOR_ANNOTATION_STACK = True
    assert scoring.selection_lens_kwargs() == {**_PINNED,
                                               "detect_annotation_stack": True}
    assert scoring.selection_lens_kwargs(overlay_short=True) == {
        **_PINNED, "detect_overlay_short": True, "detect_annotation_stack": True}


def test_independent_of_the_ink_switch(switches_off):
    scoring.SELECTOR_INK_RULER = True
    assert "detect_annotation_stack" not in scoring.selection_lens_kwargs(), (
        "the ink ruler must not drag the caption kind in (or the SR-1548 A/B "
        "stops saying which half moved a sheet)")
    scoring.SELECTOR_ANNOTATION_STACK = True
    kw = scoring.selection_lens_kwargs()
    assert kw["detect_annotation_stack"] is True and kw["detect_ink_overlaps"] is True
    scoring.SELECTOR_INK_RULER = False
    kw = scoring.selection_lens_kwargs()
    assert kw["detect_annotation_stack"] is True and kw["detect_ink_overlaps"] is False


class _Res:
    geometry = parts = catalog = None
    driven_power_nets = frozenset()


class _Sc:
    def lex_tuple(self):
        return (0, 0, 0, 0)


@pytest.mark.parametrize("emit_frame", [False, True])
@pytest.mark.parametrize("on", [False, True])
def test_serialized_lex_hands_the_flag_to_the_scorer(monkeypatch, switches_off,
                                                     emit_frame, on):
    """The fold's lex is what SR-1367 is about: prove the switch reaches the
    ``score_schematic`` call ``_serialized_lex`` makes, in both of its frames,
    and that OFF passes no such kwarg at all."""
    seen: list[dict] = []

    def _fake_serialize(geometry, parts, catalog, out, **kw):
        out.write_text("")

    def _fake_score(path, **kw):
        seen.append(kw)
        return _Sc()

    rebind_everywhere(monkeypatch, sch_gd_serialize, "serialize_to_file", _fake_serialize)
    monkeypatch.setattr(boundary_score, "score_schematic", _fake_score)
    scoring.SELECTOR_ANNOTATION_STACK = on
    assert scoring._serialized_lex(_Res(), None, emit_frame=emit_frame) == (0, 0, 0, 0)
    assert len(seen) == 1
    if on:
        assert seen[0].get("detect_annotation_stack") is True
    else:
        assert "detect_annotation_stack" not in seen[0]
