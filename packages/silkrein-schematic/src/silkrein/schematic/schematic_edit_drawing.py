"""What a symbol edit does to the DRAWING, and the half of it that can be mended (#1168).

``schematic_edit`` moves a part's Reference and Value rigidly with it, so a caption can land on
the neighbour. :func:`finish_drawing` then places the captions of that part alone with the pass
``build_project`` ends on (``authoring.sch.caption_place``), and says in words which LETHAL and
HARD findings the edit adds.

It reads the eyeball lens: the default one leaves out a wire through the symbol of its own
supply. A finding counts as new when the sheet had fewer of its kind between the same items.
"""
from __future__ import annotations

import tempfile
from collections import Counter
from pathlib import Path

from .schematic_edit_verify import _SCORE_LOCK

_WORST = ("lethal", "hard")
_LISTED = 6


def _findings(sch: Path, text: str) -> list[dict] | None:
    """The LETHAL, HARD and SOFT findings of ``sch`` holding ``text``: ``{tier, key, on, items}``,
    with ``on`` the uuids of the symbols whose captions take part and ``items`` those of
    everything that does. ``None``: it cannot be scored."""
    from .authoring.sch.plain_crossing import drawn_by_rule
    from .schematic_inspect import score_schematic_report
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_symedit_") as td, _SCORE_LOCK:
        probe = Path(td) / sch.name
        probe.write_text(text)
        rep = score_schematic_report(str(probe), lens="eyeball", composition=False,
                                     by_rule=drawn_by_rule(sch))
    if not rep["ok"]:
        return None
    return [{"tier": tier,
             "key": (v["kind"], *sorted(str(i["name"] or "wire") for i in v["items_named"])),
             "on": {i["uuid"].split("/prop/")[0] for i in v["items_named"]
                    if "/prop/" in i["uuid"]},
             "items": {i["uuid"].split("/")[0] for i in v["items_named"]}}
            for tier in (*_WORST, "soft") for v in rep["violations"][tier]]


def _added(before: list[dict], after: list[dict]) -> list[dict]:
    had, out = Counter(f["key"] for f in before), []
    for f in after:
        if had[f["key"]]:
            had[f["key"]] -= 1
        else:
            out.append(f)
    return out


def _tiers(findings: list[dict]) -> list[int]:
    return [sum(f["tier"] == t for f in findings) for t in (*_WORST, "soft")]


def _free_captions(sch: Path, had: list[dict], got: list[dict], after: str,
                   uuids: set[str]) -> tuple[str, list[dict], list[str]]:
    """``(text, its findings, notes)`` with the captions of the symbols ``uuids`` at a free
    place when the edit put one of them on something, else as they came. A sheet the pass does
    not make better keeps the captions where the edit left them."""
    from .authoring.sch.caption_place import retext_symbols
    if not any(f["on"] & uuids for f in _added(had, got)):
        return after, got, []
    try:
        text = retext_symbols(after, uuids)
    except Exception as exc:              # the edit stands; its captions are where they landed
        return after, got, [f"a caption of the part lies on something and was left there: {exc}"]
    now = _findings(sch, text)
    if now is None or _tiers(now) >= _tiers(got):
        return after, got, ["a caption of the part lies on something: no better place was found"]
    note = ("the Reference / Value of the part were placed anew: moved along with it, one lay "
            "on something")
    return text, now, [note]


def _named(new: list[dict]) -> list[str]:
    """One line that names the LETHAL and HARD findings among ``new``; none when it has none."""
    new = [f for f in new if f["tier"] in _WORST]
    if not new:
        return []
    named = [f"{f['tier'].upper()} {f['key'][0]} ({' / '.join(f['key'][1:])})" for f in new]
    more = f" and {len(new) - _LISTED} more" if len(new) > _LISTED else ""
    line = (f"the drawing is worse: the edit adds {len(new)} LETHAL / HARD finding(s) in the "
            f"eyeball lens: {'; '.join(named[:_LISTED])}{more}. Try another pose")
    return [line]


def finish_drawing(sch: Path, before: str, after: str, uuids: set[str]) -> tuple[str, list[str]]:
    """``(the edited sheet, warnings)``: ``after`` with the captions of the edited parts
    ``uuids`` (none for a power symbol) off what they landed on, and what is still worse
    than in ``before``."""
    had, got = _findings(sch, before), _findings(sch, after)
    if had is None or got is None:
        return after, ["the drawing was not checked: the sheet could not be scored"]
    text, now, notes = _free_captions(sch, had, got, after, uuids)
    return text, notes + _named(_added(had, now))
