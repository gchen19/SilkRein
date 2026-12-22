"""``drawn_edits`` — the hand edits to a sheet that a rebuild redrew (#494).

``build_project`` keeps a part's hand-edited position through the lock, and redraws
everything around the parts. A ``refine_region`` rotation, a label or power glyph
moved by hand and a wire redrawn by hand are therefore gone after a rebuild that
emits the sheet; :mod:`silkroute.schematic.authoring.drawn_edits` finds which, and
this wraps ``build_project`` so its result names them (``drawn_edits``) and warns.
"""
from __future__ import annotations

import contextlib
import functools

from silkroute.schematic.authoring import drawn_edits

__all__ = ["reports_drawn_edits", "warning_for"]


def _plural(n: int, what: str) -> str:
    return f"{n} {what}{'s' if n != 1 else ''}"


def _summary(row: dict) -> str:
    kinds: dict[str, int] = {}
    reverted = 0
    for it in row["items"]:
        kinds[it["kind"]] = kinds.get(it["kind"], 0) + 1
        reverted += "rebuilt" in it
    if row["wires"]:
        kinds["wire"] = row["wires"]
    parts = [_plural(n, k.replace("_", " ")) for k, n in sorted(kinds.items())]
    if reverted:
        parts.append(f"{reverted} of them turned back to the emitted rotation")
    if row["restored"]:
        parts.append(_plural(row["restored"], "deleted item") + " drawn again")
    return ", ".join(parts)


def warning_for(row: dict) -> str:
    """The one warning a sheet's dropped edits get."""
    return (f"{row['sheet']}: this rebuild redrew edits made to the sheet since the last "
            f"build ({_summary(row)}). The lock keeps only part positions; labels, power "
            "glyphs and wires are derived again on every emit, so a refine_region pass or a "
            "hand edit of them must be re-applied after a rebuild. drawn_edits names them.")


def _apply(result, dropped: list[dict], unchecked: list[str]):
    if not isinstance(result, dict) or not (dropped or unchecked):
        return result
    result["drawn_edits"] = {"dropped": dropped, "unchecked": unchecked}
    if dropped:
        result["warnings"] = [*(result.get("warnings") or []),
                              *(warning_for(r) for r in dropped)]
    return result


def reports_drawn_edits(fn):
    """Wrap ``build_project(spec, out_dir, ...)``: read the sheets in ``out_dir``
    before it runs, then name the drawn edits it redrew and record what each
    rewritten sheet now ships with — the record is written on a refusal too, so the
    next build compares against the sheet that is on disk."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        out_dir = kwargs.get("out_dir", args[1] if len(args) > 1 else None)
        if out_dir is None:
            return fn(*args, **kwargs)
        snap = drawn_edits.take(out_dir)
        try:
            result = fn(*args, **kwargs)
        except BaseException:
            with contextlib.suppress(Exception):   # never mask the build's own refusal
                snap.settle()
            raise
        return _apply(result, *snap.settle())
    return wrapper
