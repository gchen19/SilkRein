"""The last guard's second look: before a refused pick ships, compare it FINISHED.

:mod:`ship_guard` reads every candidate before two steps the shipped sheet still
takes: the glyph pass of :mod:`glyph_clear_for_flip` (off in its ``candidate_frame``) and
the lane search that follows the legibility ladder (``open_lanes.after_rescue``). Both help
some sheets more than others. On ``tps546c25`` with #914's label fix the refused pick read 5
HARD and the replacement 6, so the refused pick shipped with 4; the replacement ships with 0.

So when the guard refused a pick and every replacement was vetoed for reading worse than it,
:func:`second_look` reads the finished sheets, and a replacement that finishes cleaner than
the refused pick ships instead of it. Everything else still reads the unfinished sheets, the
first veto included: a replacement that passes it is taken as before. Asking the finished
question of every replacement instead was measured on ``tps61088``: it let an earlier
replacement through (3 HARD in the ink lens) where the first veto walks on to a sheet with 1,
and it finished two sheets, minutes each, that did not ship.

A build with a context (pinned poses, hex label nets, wire net names) opens no lanes, and the
selection does not know of it: :func:`without_lanes` takes the look again for such a build.

**Cost.** Nothing unless the refused pick is about to ship. Then the lane search of the
sheet that is taken is the one ``after_rescue`` would run anyway: its answer is remembered and
served there. What is added is the lane search of each sheet compared and not taken: the
refused pick's when it loses, else those of the replacements that lost to it. Under a
build deadline a sheet is finished only while there is room for it beside the last repair and
the written builds (``build_deadline.no_room_to_ship``, as for every comparison of sheets
as they ship). Without room the search ends there, the sheet is on record as not measured
and the refused pick stays. It ships with the lanes already found for it
(``open_lanes._found_in_time``, #1326).
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from . import build_deadline, search_stops

#: ``(spec key, combo items, metered)`` -> ``(ink lex, production lex)`` of the finished sheet.
FINISHED_LEX_CACHE: dict = {}
#: ``(spec key, INPUT combo items)`` -> ``(combo after the ladder, metered)`` of a refused
#: pick, recorded by ``ship_guard.guard_fires`` when it fires.
REFUSED: dict = {}
#: ``(spec key, combo items)`` of the pick a second look answered -> what it was asked:
#: ``(refused pick, vetoed, fires)``.
LOOKS: dict = {}

_CLEAN = (0, 0)


def finished_lexes(spec, combo: dict, *, metered: bool = False, why: list | None = None,
                   built: dict | None = None):
    """``(ink lex, production lex)`` of the sheet ``combo`` (after the ladder) ships once
    its lanes are opened and every ship pass has run. ``metered``: the build that ships opens
    no lanes under a budget, so none are opened here.

    ``None`` when it cannot be measured, or when a build deadline cut the lane search short or
    has no room left for the sheet; ``why`` then gets one line that says so, and nothing is
    remembered. ``built``: the combo the selection built this candidate as, before the ladder,
    whose build time says what its sheet will take. A TypeError or
    NameError is raised (``RESCUE_BUG_EXCEPTIONS``): that is a bug here, not a hard sheet."""
    from . import open_lanes
    from .registry_rescue import RESCUE_BUG_EXCEPTIONS
    from .selection import _spec_key
    key = (_spec_key(spec), tuple(sorted(combo.items())), bool(metered))
    if key[0] is not None and key in FINISHED_LEX_CACHE:
        return FINISHED_LEX_CACHE[key]
    why = [] if why is None else why
    name = _name(combo)
    sheet = (_key(spec, combo if built is None else built),)
    try:
        if build_deadline.no_room_to_ship(sheet):
            why.append(f"{name}: no time left to finish and read it")
            return None
        with search_stops.only_compared():
            out = combo if metered else open_lanes.finished_combo(spec, combo)
        if build_deadline.cut_short():
            why.append(f"{name}: the lane search was cut short")
            return None
        if build_deadline.no_room_to_ship(sheet):        # the lane search took its time
            why.append(f"{name}: no time left to read it")
            return None
        val = _read(spec, out)
    except RESCUE_BUG_EXCEPTIONS:
        raise
    except Exception as exc:
        why.append(f"{name}: {type(exc).__name__}: {exc}")
        return None
    if key[0] is not None:
        FINISHED_LEX_CACHE[key] = val
    return val


def _read(spec, combo: dict):
    """The two lexes of the shipped sheet of ``combo``, the glyph pass included."""
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec

    from ..sch.boundary_score import score_schematic
    from .verification.corpus_render import diagnose
    from .verification.emit_cache import cached_run_once
    from .verification.golden import shipped_text
    circuit = parse_spec(spec, strict=False)
    text = shipped_text(spec, cached_run_once(spec, combo), combo, omit_invented_titles=False)
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "finished.kicad_sch"
        out.write_text(text)
        return (tuple(diagnose(out, circuit, ink_overlaps=True)["lex"]),
                tuple(score_schematic(out, spec=circuit).lex_tuple()))


def finishes_cleaner(mine, pick) -> bool:
    """Does the finished sheet read ``mine`` carry less ``(lethal, hard)`` than ``pick`` in the
    ink lens or the production one, and no more in the other? A tie is not cleaner, at zero
    either: the lane search or the glyph pass can clear the refused pick too."""
    pairs = [(tuple(m[:2]), tuple(p[:2])) for m, p in zip(mine, pick, strict=True)]
    return all(m <= p for m, p in pairs) and any(m < p for m, p in pairs)


def second_look(spec, pick: dict, vetoed, fires) -> dict:
    """The combo that ships instead of the refused ``pick``: the first of ``vetoed`` (``(combo,
    its combo after the ladder)``, in the guard's order) that finishes cleaner and passes the
    guard (``fires(combo)`` is False), else ``pick``. A tie stays vetoed: it is no evidence
    that the first reading was wrong, and it would move a sheet for nothing. So does a
    sheet that cannot be finished, which leaves a :mod:`search_stops` note. The question is
    kept for :func:`without_lanes`."""
    from .selection import _spec_key
    taken = _look(spec, pick, vetoed, fires)
    if _spec_key(spec) is not None:
        LOOKS[_key(spec, taken)] = (dict(pick), list(vetoed), fires)
    return taken


def without_lanes(spec, combo: dict) -> dict:
    """``combo``, the selection's pick, for a build that opens no lanes because it carries a
    context (``open_lanes.after_rescue``: pinned poses, hex label nets, wire net names). The
    selection is context-free and its answer is shared, so a second look it took compared
    sheets with their lanes open; here that look is taken again without them."""
    asked = LOOKS.get(_key(spec, combo))
    return combo if asked is None else _look(spec, *asked, lanes=False)


def _look(spec, pick: dict, vetoed, fires, lanes: bool = True) -> dict:
    why: list[str] = []
    taken = _compare(spec, pick, vetoed, fires, lanes, why)
    if why:
        # not the same as sheets compared and the pick kept: ``stopped_early`` says so
        search_stops.note("ship_guard", "finished_sheet_not_measured", count=len(why),
                          unit="sheets", detail="; ".join(why))
    return taken


def _compare(spec, pick: dict, vetoed, fires, lanes: bool, why: list) -> dict:
    refused = REFUSED.get(_key(spec, pick))
    if refused is None:
        why.append("the refused pick has no record")
        return pick
    ladder, metered = refused
    metered = metered or not lanes
    # the refused pick first: one that finishes clean cannot be beaten, and nothing else is read
    bar = finished_lexes(spec, ladder, metered=metered, why=why, built=pick)
    if bar is None or all(tuple(lex[:2]) == _CLEAN for lex in bar):
        return pick
    for combo, shipped in vetoed:
        if build_deadline.cut_short():      # ``fires`` would walk a ladder that is cut too
            why.append(f"{_name(combo)}: the search was cut short")
            continue
        if fires(combo):
            continue
        mine = finished_lexes(spec, shipped, metered=metered, why=why, built=combo)
        if mine is not None and finishes_cleaner(mine, bar):
            return combo
    return pick


def _name(combo: dict) -> str:
    return "+".join(sorted(combo)) or "{}"


def _key(spec, combo: dict):
    from .selection import _spec_key
    return (_spec_key(spec), tuple(sorted((combo or {}).items())))
