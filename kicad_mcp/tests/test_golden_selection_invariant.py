"""SR-630 — the golden harness's central invariant, as an executable gate.

``verification/golden.py`` is built on one claim: the FAST tier's
``emit_fixed(fx, recorded_combo)`` reproduces the SLOW tier's ``emit_auto(fx)``
byte-for-byte, so a ~1-9 s re-emit can gate the ~40-120 s artifact that
``build_project`` actually ships.

That claim was false. ``_auto_select_levers`` runs TWO steps — the registry
selector, then the SR-102 ``rescue_levers`` legibility fallback, which composes a
kind-matched lever onto the pick — while ``select_combo`` recorded only the
first. On ``tps25810`` the registry picks ``{decap_anchor, port_labels}`` and
the rescue ships ``+label_outward_justify``; re-emitting under the pre-rescue
combo produced a different sheet (label justify/angle), so the fast tier gated
a serialization nothing ships. Measured 4 of 5 affected on the SR-602 fixtures.

The fix is for ``select_combo`` to mirror both steps. This file is the guard
that keeps it mirrored: it is deliberately NOT a golden-file comparison, so it
cannot be silenced by a re-baseline — it re-derives both sides from the spec
and demands they agree.

Marked ``slow``: each case pays one ``emit_auto`` sweep plus the selection.
"""
from __future__ import annotations

import difflib

import pytest

from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.registry import (
    rescue_levers,
    select_lever_combo_registry,
)
from kicad_mcp.authoring.sch_gd.selection import (
    _AUTO_LEVER_MAX_PARTS,
    _design_is_small,
)
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)

# The SR-630 report's fixtures: four where the fast tier diverged, plus
# ``tps56a37`` as the CONTROL — it passed before the fix and must still pass
# after, so a "fix" that simply perturbs every fixture is caught here too.
INVARIANT_FIXTURES = [
    "tps25810",
    "bq25622",
    "tps61088",
    "mcu_decoupling_congestion",
    "tps56a37",
]


def _available(fx: str) -> bool:
    return (gh.CORPUS / fx / "spec.json").is_file()


@pytest.mark.slow
@pytest.mark.parametrize("fx", INVARIANT_FIXTURES)
def test_emit_fixed_under_recorded_combo_reproduces_emit_auto(fx):
    """The harness premise: fixed(select_combo(fx)) is byte-identical to auto."""
    if not _available(fx):
        pytest.skip(f"{fx} not in the corpus on this tree")

    combo = gh.select_combo(fx)
    fixed = gh.emit_fixed(fx, combo)
    auto = gh.emit_auto(fx)

    if fixed != auto:
        diff = "\n".join(
            difflib.unified_diff(
                auto.splitlines(), fixed.splitlines(),
                fromfile=f"{fx}: emit_auto (SHIPPED)",
                tofile=f"{fx}: emit_fixed(select_combo) (FAST TIER)",
                lineterm="", n=2,
            )
        )
        pytest.fail(
            f"SR-630 regression on {fx}: the fast tier no longer reproduces the "
            f"shipped emit under the recorded combo {combo}.\n"
            f"The usual cause is a NEW post-selection step in "
            f"`_auto_select_levers` that `golden.select_combo` does not mirror "
            f"(the original was `rescue_levers`).\n\n{diff[:4000]}"
        )


#: Marks ``open_lanes.after_rescue`` adds once the SR-102 ladder has answered.
_POST_LADDER_MARKS = ("open_lanes", "slide_salvage")


def _without_post_ladder_marks(combo: dict) -> dict:
    return {k: v for k, v in dict(combo).items() if k not in _POST_LADDER_MARKS}


@pytest.mark.slow
@pytest.mark.parametrize("fx", INVARIANT_FIXTURES)
def test_select_combo_records_the_post_rescue_combo(fx):
    """``select_combo`` must return what the rescue ships, not the registry pick.

    The direct statement of the root cause: whenever ``rescue_levers`` changes
    the combo, the recorded one has to be the CHANGED one. Asserting this
    separately from byte-identity means a regression names its own cause
    instead of surfacing as an opaque sheet diff.
    """
    if not _available(fx):
        pytest.skip(f"{fx} not in the corpus on this tree")

    spec = gh.load_spec(fx)
    pre = dict(select_lever_combo_registry(spec))
    try:
        post, _ = rescue_levers(spec, dict(pre), _run_once(spec, **pre))
    except Exception:  # mirrors production's swallow — then pre IS the ship
        post = pre

    # SR-3166 / SR-3535: ``open_lanes`` and ``slide_salvage`` are written after the
    # ladder (``open_lanes.after_rescue``), not by it, so compare the two with
    # those marks left out. A registry pick can already carry ``open_lanes``
    # (it then rides through the ladder), so it comes off both sides.
    recorded = gh.select_combo(fx)
    assert _without_post_ladder_marks(recorded) == _without_post_ladder_marks(post), (
        f"{fx}: select_combo must record the POST-rescue combo.\n"
        f"  registry pick (pre-rescue): {pre}\n"
        f"  rescue ships (post-rescue): {post}\n"
        f"  select_combo returned:      {recorded}"
    )


# ---------------------------------------------------------------------------
# SR-826 — the SIZE GATE is the third frame this recorder has to mirror
# ---------------------------------------------------------------------------
#
# SR-630 was pre- vs post-rescue; SR-742 was registry- vs recorder-frame; this is
# selected vs UNSELECTED. A bare ``run_on_spec`` only reaches
# ``_auto_select_levers`` when ``_design_is_small`` holds. Above the SR-708
# ceiling it ships one plain ``_run_once`` — no registry pick, no rescue — so
# the shipped combo is ``{}``. ``select_combo`` used to call the registry
# selector unconditionally, and on ``tps65263`` (31 parts, ceiling 30) recorded
# ``{connection_aware_orient}`` against a production emit of ``{}``. Measured
# before the fix: ``emit_auto(tps65263) == emit_fixed(tps65263, {})`` byte-for-
# byte, and NEITHER matched the committed ``canon.sch``, which had been written
# from the selected combo — i.e. the fast tier gated a sheet nobody receives.

OVER_CEILING_FIXTURES = sorted(
    fx for fx in gh.list_fixtures(tier="all")
    if len(gh.load_spec(fx).get("parts", [])) > _AUTO_LEVER_MAX_PARTS
)


def test_the_corpus_still_exercises_the_size_gate():
    """Negative control for the two gates below.

    They are only meaningful while the corpus actually carries a design above
    the ceiling. If ``_AUTO_LEVER_MAX_PARTS`` is ever raised past the largest
    fixture, both go vacuously green and the SR-826 frame stops being guarded —
    so fail loudly and ask for a bigger fixture rather than pass on an empty
    parametrization.
    """
    assert OVER_CEILING_FIXTURES, (
        f"no corpus fixture exceeds _AUTO_LEVER_MAX_PARTS="
        f"{_AUTO_LEVER_MAX_PARTS} — the SR-826 size-gate frame is unguarded; "
        f"enrol a larger fixture or lower the ceiling"
    )


def test_the_DEFAULT_tier_still_exercises_the_size_gate():
    """SR-980 — the control above draws from ``tier="all"``, so the SR-801 large
    fixtures alone keep it green. But several gates pick their over-ceiling
    subject by scanning the DEFAULT tier and ``pytest.skip`` when nothing is
    over the line (``_large_fixture`` in test_sch_gd_lever_selection_report),
    and today ``adp5052`` (34 parts) is the only default-tier fixture above
    the ceiling. If it is ever dropped, shrunk, or re-tiered — or the ceiling
    raised past it — those gates turn into silent skips while the tier="all"
    control stays green. Fail loudly here instead.

    Recomputed at call time (not import time) so a ceiling change is caught
    even under module caching, and so this control can itself be sabotage-
    tested by editing ``_AUTO_LEVER_MAX_PARTS``.

    Note for any future ceiling change (SR-852's measurement): a raise is never
    a one-line edit — at ceiling 31 the tps65263 pick composes
    ``multi_channel_repeat`` (tripping ``test_mcr_body_width::
    test_the_pose_ships_on_no_fixture_today``) and puts a measured ~7.7 h
    ``select_combo`` sweep into each of the two routine gates that currently
    short-circuit on this fixture.
    """
    default_tier_over = sorted(
        fx for fx in gh.list_fixtures()
        if len(gh.load_spec(fx).get("parts", [])) > _AUTO_LEVER_MAX_PARTS
    )
    assert default_tier_over, (
        f"no DEFAULT-tier (routine) fixture exceeds _AUTO_LEVER_MAX_PARTS="
        f"{_AUTO_LEVER_MAX_PARTS} — the default tier's size-gate tests now "
        f"skip instead of asserting (SR-980); enrol a routine fixture above the "
        f"ceiling or lower the ceiling"
    )


@pytest.mark.parametrize("fx", OVER_CEILING_FIXTURES)
def test_select_combo_mirrors_the_size_gate(fx):
    """Above the ceiling the recorded combo must be what ships: no registry
    pick, only ``ABOVE_GATE_LEVERS`` (SR-2264; ``{}`` before it).

    Cheap by construction: the mirrored gate short-circuits before any build,
    which is also why this can be parametrized over the SR-801 large fixtures (a
    single selected pass on the 115-part one is hours).
    """
    spec = gh.load_spec(fx)
    assert not _design_is_small(spec), "fixture list built on a stale predicate"
    from kicad_mcp.authoring.sch_gd.selection import above_gate_levers
    assert gh.select_combo(fx) == above_gate_levers(spec), (
        f"{fx}: {len(spec.get('parts', []))} parts is above the SR-708 ceiling "
        f"({_AUTO_LEVER_MAX_PARTS}), so a bare run_on_spec ships an UNSELECTED "
        f"pass — select_combo must record ABOVE_GATE_LEVERS, not the registry pick "
        f"{gh.select_combo(fx)!r}. Recording the pick golden-locks a sheet no "
        f"user receives (SR-826)."
    )


@pytest.mark.slow
def test_emit_fixed_above_the_ceiling_reproduces_emit_auto():
    """The harness premise again, on the size-gated side of the branch.

    ``tps65263`` is pinned rather than parametrized: it is the smallest
    over-ceiling fixture (31 parts, ~1 min/emit) and the one whose golden the
    old frame actually corrupted. The three SR-801 large fixtures would cost
    minutes-to-hours per emit for the same one-bit claim.
    """
    fx = "tps65263"
    if not _available(fx):
        pytest.skip(f"{fx} not in the corpus on this tree")
    combo = gh.select_combo(fx)
    fixed = gh.emit_fixed(fx, combo)
    auto = gh.emit_auto(fx)
    if fixed != auto:
        diff = "\n".join(
            difflib.unified_diff(
                auto.splitlines(), fixed.splitlines(),
                fromfile=f"{fx}: emit_auto (SHIPPED)",
                tofile=f"{fx}: emit_fixed(select_combo={combo})",
                lineterm="", n=2,
            )
        )
        pytest.fail(
            f"SR-826 regression on {fx}: above the SR-708 size gate the fast tier "
            f"no longer reproduces the shipped emit. The usual cause is "
            f"`select_combo` selecting where `run_on_spec` does not.\n\n"
            f"{diff[:4000]}"
        )
