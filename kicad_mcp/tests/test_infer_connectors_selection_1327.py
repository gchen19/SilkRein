"""SR-1327 follow-up — ``infer_connectors`` as a per-board ARM, not a global default.

PR SR-1354 shipped the inference behind ``BoardPlacerConfig.infer_connectors=False``
"until the corpus blast radius is measured". Measured on every spec in the tree
carrying a J-class ref (30 specs, 22 placeable, both arms):

* **No new failure mode** — 8 specs raise, all 8 identically in BOTH arms
  (pre-existing footprint-catalog errors thrown before placement runs). Zero
  raises introduced by the flag.
* **The win is real where the defect exists** — connector edge gap improves on
  14 boards, unchanged on 7, and the boards that had the reported defect move a
  long way: ``pwm555`` 12.42 -> 2.04 mm, ``bus_with_third_consumer`` 9.66 ->
  2.04, ``usb_front_end_micro`` 7.69 -> 4.43.
* **But some boards pay for nothing.** Where the connector was ALREADY
  edge-adjacent, the gap does not improve and the board still re-places, because
  ``_is_conn`` pulls the part out of the interior cluster:

      debug_header_updi3   gap 2.04 -> 2.04 (unchanged)   HPWL +33.3 %
      usb_c_breakout       gap 3.72 -> 3.73 (unchanged)   HPWL +36.5 %

HPWL over the 22 is a wash (mean +2.1 %) with a −36.7 %…+50.6 % spread. Splitting
at "buried" (gap > 4 mm) gives −1.8 % for the buried 5 vs +3.4 % for the other
15 — directionally right, but n=5 with one −36.7 % outlier carrying it, so that
is NOT a correlation to derive a threshold from, and none is invented here.

So the default question is the wrong question: the right arm is **per board**.
This adds ``infer_connectors`` as a candidate axis to ``place_best_by_rules``,
the same way SR-308 resolved routability by selection rather than by a fixed rule.
Selection stays strict ``>`` with the OFF arm first, so the inferred arm must WIN
outright — a board that gains nothing keeps its main-default placement.
"""
from __future__ import annotations

import json
import pathlib
import tempfile

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig

_LDO = "tests/datasets/hand_authored_references/ldo_3v3_board/spec.json"


def _spec():
    return json.loads(pathlib.Path(_LDO).read_text())


def _build(**kw):
    d = pathlib.Path(tempfile.mkdtemp())
    return build_project(_spec(), d / "b", project_name="b", schematic=False,
                         place_board=True, **kw)


# --- the plumbing ------------------------------------------------------------

def test_the_flag_reaches_the_placer_through_build_project():
    """SR-1354 added the config field; nothing carried it from `build_project`, so
    the only way to reach it was to hand-build a whole BoardPlacerConfig."""
    assert _build(infer_connectors=True)["placement"]["connectors"] == ["J1", "J2"]


@pytest.mark.parametrize("kw", [{}, {"infer_connectors": False},
                                {"infer_connectors": None}])
def test_unset_and_false_are_both_the_main_default(kw):
    """`None` must mean "the config's own default", not "off" by accident — the
    same contract `infer_decouples` has on this seam."""
    assert _build(**kw)["placement"]["connectors"] == []


def test_the_shipped_default_is_still_off():
    """The blast radius above is why this is not flipped here."""
    assert BoardPlacerConfig().infer_connectors is False


def test_unset_is_byte_identical_to_the_pre_change_build():
    """The plumbing must not perturb a board that never asks for it."""
    a = pathlib.Path(_build()["files"]["pcb"]).read_text()
    b = pathlib.Path(_build(infer_connectors=False)["files"]["pcb"]).read_text()
    assert a == b


# --- the selection axis ------------------------------------------------------

class _Rec:
    """Records the arms `place_best_by_rules` actually builds."""

    def __init__(self, scores):
        self.seen, self._scores = [], scores

    def __call__(self, spec, out_dir, **kw):
        self.seen.append(kw.get("infer_connectors"))
        p = pathlib.Path(out_dir)
        p.mkdir(parents=True, exist_ok=True)
        f = p / "b.kicad_pcb"
        f.write_text("(kicad_pcb)")
        return {"files": {"pcb": str(f)}}


def _patch(monkeypatch, rec, scores):
    import kicad_mcp.authoring as A
    from kicad_mcp.authoring.recipes import place_best as PB

    monkeypatch.setattr(A, "build_project", rec, raising=False)
    monkeypatch.setattr(PB, "parse_spec", lambda *a, **k: object())
    monkeypatch.setattr(PB, "_physical_quality", lambda *a, **k: True)

    class _S:
        def __init__(self, m):
            self.placement_mean = m
    it = iter(scores)
    monkeypatch.setattr(PB, "score_layout_considerations",
                        lambda *a, **k: _S(next(it)))
    return PB


def test_off_by_default_the_candidate_set_is_unchanged(monkeypatch):
    rec = _Rec(None)
    PB = _patch(monkeypatch, rec, [0.5, 0.5, 0.5])
    PB.place_best_by_rules({}, [], None, out_dir=pathlib.Path(tempfile.mkdtemp()),
                           project_name="p", part="x", n_seeds=3)
    assert rec.seen == [None, None, None], "no arm may be passed when unselected"


def test_selecting_doubles_the_candidate_set(monkeypatch):
    rec = _Rec(None)
    PB = _patch(monkeypatch, rec, [0.5] * 6)
    PB.place_best_by_rules({}, [], None, out_dir=pathlib.Path(tempfile.mkdtemp()),
                           project_name="p", part="x", n_seeds=3,
                           select_infer_connectors=True)
    assert rec.seen == [False, True] * 3


def test_a_tie_breaks_toward_the_main_default(monkeypatch):
    """The whole point: a board the inference does not help must NOT re-place.
    Equal scores ⇒ strict `>` keeps the OFF arm."""
    rec = _Rec(None)
    PB = _patch(monkeypatch, rec, [0.9, 0.9])
    best = PB.place_best_by_rules({}, [], None,
                                  out_dir=pathlib.Path(tempfile.mkdtemp()),
                                  project_name="p", part="x", n_seeds=1,
                                  select_infer_connectors=True)
    assert best.infer_connectors is False


def test_the_inferred_arm_wins_when_it_scores_strictly_better(monkeypatch):
    rec = _Rec(None)
    PB = _patch(monkeypatch, rec, [0.80, 0.95])
    best = PB.place_best_by_rules({}, [], None,
                                  out_dir=pathlib.Path(tempfile.mkdtemp()),
                                  project_name="p", part="x", n_seeds=1,
                                  select_infer_connectors=True)
    assert best.infer_connectors is True
    assert best.placement_mean == pytest.approx(0.95)


def test_the_winning_arm_is_reported(monkeypatch):
    """A selection nobody can audit is how SR-1354's default got argued in the
    abstract in the first place."""
    rec = _Rec(None)
    PB = _patch(monkeypatch, rec, [0.80, 0.95])
    best = PB.place_best_by_rules({}, [], None,
                                  out_dir=pathlib.Path(tempfile.mkdtemp()),
                                  project_name="p", part="x", n_seeds=1,
                                  select_infer_connectors=True)
    assert (0, False, 0.8) in best.all_seed_means
    assert (0, True, 0.95) in best.all_seed_means
