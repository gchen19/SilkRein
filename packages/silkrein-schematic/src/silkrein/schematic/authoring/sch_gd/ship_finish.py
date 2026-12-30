"""The sheet a pick would ship FINISHED, for the last guard's comparison with the refused pick.

:mod:`ship_guard` reads every candidate before two steps the shipped sheet still
takes: the glyph pass of :mod:`glyph_clear_for_flip` (off in its ``candidate_frame``) and
the lane search that follows the legibility ladder (``open_lanes.after_rescue``). Both help
some sheets more than others. On ``tps546c25`` with #914's label fix the refused pick read 5
HARD and the replacement 6, so the refused pick shipped, 1 HARD in the plain score; finished,
the replacement is the cleaner of the two.

So the question "is this replacement worse than the pick it replaces" is asked here of the
two finished sheets. Only that question: which candidates are offered, their order, and the
comparison with the default sheet still read the unfinished ones, because the glyph pass is
polish and re-ranked ``lt3045`` and ``tps61088`` to sheets that read worse (#438).

**Cost.** The lane search of the sheet that is taken is the one ``after_rescue`` would run
anyway: its answer is remembered and served there. What is added is the lane search of a
sheet that is not taken. The replacement is read first, and one that finishes with no LETHAL
and no HARD cannot be worse, so the refused pick is finished only when it can matter.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from . import build_deadline

#: ``(spec key, combo items, metered)`` -> ``(ink lex, production lex)`` of the finished sheet.
FINISHED_LEX_CACHE: dict = {}
#: ``(spec key, INPUT combo items)`` -> ``(combo after the ladder, metered)`` of a refused
#: pick, recorded by ``ship_guard.guard_fires`` when it fires.
REFUSED: dict = {}

_CLEAN = (0, 0)


def finished_lexes(spec, combo: dict, *, metered: bool = False):
    """``(ink lex, production lex)`` of the sheet ``combo`` (after the ladder) ships once
    its lanes are opened and every ship pass has run; ``None`` when it cannot be measured,
    or when a build deadline cut the lane search short. ``metered``: the build that ships
    opens no lanes under a budget, so none are opened here."""
    from .selection import _spec_key
    key = (_spec_key(spec), tuple(sorted(combo.items())), bool(metered))
    if key[0] is not None and key in FINISHED_LEX_CACHE:
        return FINISHED_LEX_CACHE[key]
    from . import open_lanes
    try:
        out = combo if metered else open_lanes.finished_combo(spec, combo)
    except Exception:
        return None
    if build_deadline.cut_short():
        return None
    val = _read(spec, out)
    if key[0] is not None:
        FINISHED_LEX_CACHE[key] = val
    return val


def _read(spec, combo: dict):
    """The two lexes of the shipped sheet of ``combo``, the glyph pass included."""
    try:
        from silkrein.parts.authoring.pcb.spec_parse import parse_spec

        from ..sch.boundary_score import score_schematic
        from .verification.corpus_render import diagnose
        from .verification.emit_cache import cached_run_once
        from .verification.golden import shipped_text
        circuit = parse_spec(spec, strict=False)
        text = shipped_text(spec, cached_run_once(spec, combo), combo,
                            omit_invented_titles=False)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "finished.kicad_sch"
            out.write_text(text)
            return (tuple(diagnose(out, circuit, ink_overlaps=True)["lex"]),
                    tuple(score_schematic(out, spec=circuit).lex_tuple()))
    except Exception:
        return None


def worse_than_pick(spec, pick_key, combo: dict) -> bool | None:
    """Does ``combo``'s finished sheet carry more ``(lethal, hard)`` than the refused pick's,
    in the ink lens or the production one? ``None`` when either sheet cannot be finished: the
    caller then compares what it has read already."""
    if pick_key not in REFUSED:
        return None
    pick_combo, metered = REFUSED[pick_key]
    mine = finished_lexes(spec, combo, metered=metered)
    if mine is None:
        return None
    if all(tuple(lex[:2]) == _CLEAN for lex in mine):
        return False
    pick = finished_lexes(spec, pick_combo, metered=metered)
    if pick is None:
        return None
    return any(tuple(p[:2]) < tuple(m[:2]) for m, p in zip(mine, pick, strict=True))
