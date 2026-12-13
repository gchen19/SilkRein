"""SR-3535 — a label-slide pass over the salvage cap, salvaged when the shipped sheet gains.

The guarded label slide (``glue_stages_labels._stage_guarded_label_slide``)
moves each per-pin net label off its pin, scores the sheet once and reverts
every slide when the tuple rose. The per-label salvage that follows
(``wire_label._greedy_keep_slides``, SR-985) is skipped for a pass of more than
``_SLIDE_GREEDY_CAP`` moves, so one bad stub in a thirteen-move pass leaves
every label on its pin tip (tps61088 with a lane opened for FSW: "FB" on R1's
value, "SW" beside U1's pin names).

The guard cannot decide this by itself. It scores mid-pipeline, on a frame
without annotation destacking, and half the stages run after it. Measured on
the sheets whose pass is over the cap (issue SR-3535): lifting the cap, dropping
only the moves that raise a tier alone, and scoring the salvage with net merge
on each put a LETHAL or a HARD on a shipped sheet (tps546c25 a ``net_merge``,
adp5052 and tps61088 a ``label_over_annotation``) while the guard's own tuple
fell.

So the salvage over the cap is a build option, ``slide_salvage``, and the
sheet that ships decides:

* ``_run_once(slide_salvage=True)`` runs the per-label salvage up to
  ``_SLIDE_GREEDY_CAP_ECLIPSE`` moves (:func:`cap`). A pass that reverted whole
  over its cap says so in the build's diagnostics (:func:`note`).
* :func:`last_word` is asked once, at the end of selection
  (``open_lanes.after_rescue``). When the sheet the combo ships carries that
  note it builds the combo with the option on and keeps it only if
  :func:`refusal` finds nothing: no net more on labels, nothing a lane step
  would be refused for (``open_lanes.step_refusal``: no LETHAL, HARD or short
  gained in any lens, no port name or floor tier lost), and the shipped lex
  no higher in any lens and lower in at least one.

The option is recorded in the lever combo, so the sheet a user receives is one
build of the recorded combo.
"""
from __future__ import annotations

#: A/B switch. ``False``: the selector never asks (a recorded option still applies).
ENABLED = True
#: The build option and combo key.
KEY = "slide_salvage"
_RULE = "slide_guard_over_cap"
#: Set to a list to collect what :func:`last_word` decided: one dict per sheet
#: asked (``combo``, ``outcome``). ``None`` (the default) collects nothing.
TRACE: list | None = None


def cap(opts) -> int:
    """How many moves the per-label salvage may re-score in this build."""
    from .layer1_geometry.wire_label import _SLIDE_GREEDY_CAP, _SLIDE_GREEDY_CAP_ECLIPSE
    # SR-985 rung 2: under the eclipse lever the salvage IS the repair, so that
    # lever raised the bound first (tps546c25: 31 moves).
    wide = opts.label_eclipse_slides or getattr(opts, KEY, False)
    return _SLIDE_GREEDY_CAP_ECLIPSE if wide else _SLIDE_GREEDY_CAP


def note(diag, moves: int, limit: int) -> None:
    """Record that a reverted pass of ``moves`` slides was over ``limit`` and
    so was not salvaged per label."""
    if diag is not None and moves > limit:
        diag.record(component="label_slide", subject="(sheet)",
                    decision="not_salvaged", rule=_RULE,
                    rationale=f"{moves} slides reverted whole: over the "
                              f"{limit}-move salvage cap")


def reverted_over_cap(res) -> bool:
    """The build reverted a whole slide pass because it was over the cap."""
    records = getattr(getattr(res, "diag", None), "records", None) or ()
    return any(getattr(r, "rule", None) == _RULE for r in records)


def refusal(ctx, trial, current) -> str | None:
    """Why the salvaged sheet is NOT kept, or ``None`` when it is. ``trial`` and
    ``current`` are ``(combo, shipped build)``."""
    from . import open_lanes
    from . import ship_guard as sg
    if not open_lanes._labels(trial[1]) <= open_lanes._labels(current[1]):
        return "puts a net on labels"
    why = open_lanes.step_refusal(ctx, trial, current, open_lanes.ink_area(current[1]))
    if why is not None:
        return why
    fell = False
    for lens in (sg.shipped_diag_lex, sg.shipped_ink_lex, sg.shipped_prod_lex):
        t, c = lens(ctx.spec, trial[0]), lens(ctx.spec, current[0])
        if t is None or c is None or tuple(t) > tuple(c):
            return "shipped lex rises in a lens"
        fell = fell or tuple(t) < tuple(c)
    return None if fell else "shipped lex falls in no lens"


def last_word(spec, combo: dict) -> dict:
    """``combo``, with :data:`KEY` set when the sheet it ships reverted a slide
    pass over the cap and the salvaged sheet passes :func:`refusal`."""
    from types import SimpleNamespace

    from . import open_lanes
    if not ENABLED or combo.get(KEY):
        return combo
    cur = open_lanes.shipped(spec, combo)
    if cur is None or not reverted_over_cap(cur):
        return combo
    trial_combo = {**combo, KEY: True}
    trial = open_lanes.shipped(spec, trial_combo)
    if trial is None:
        why = "no build"
    else:
        from silkroute.parts.authoring.pcb.spec_parse import parse_spec
        ctx = SimpleNamespace(spec=spec, circuit=parse_spec(spec, strict=False))
        why = refusal(ctx, (trial_combo, trial), (combo, cur))
    if TRACE is not None:
        TRACE.append({"combo": dict(combo), "outcome": why or "kept"})
    return trial_combo if why is None else combo
