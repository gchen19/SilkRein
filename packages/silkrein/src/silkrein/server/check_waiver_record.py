"""How ``design_review`` puts the weakened checks a named person accepted on record (#967).

They go into the review's own entry of the design-record index, beside the row waivers, and
``core.check_waivers`` reads them from there for every tool. So a review that is given one
must write that entry: it starts the index of a project that has none, and when it cannot
write, it is refused rather than answered with a verdict ``verify`` would contradict.
"""
from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from pathlib import Path

from silkrein.analysis import design_records as dr
from silkrein.core.check_waivers import WAIVED, merged, recorded
from silkrein.server.design_record_hooks import KEY, cleared
from silkrein.server.design_review_table import NOT_WAIVABLE, check_waivers


def _given(call: dict) -> set[str]:
    """The rows whose checks this call accepts, or withdraws the acceptance of."""
    waivers = call["waivers"]
    return {k for k in NOT_WAIVABLE if check_waivers(waivers, k) is not None} \
        if isinstance(waivers, dict) else set()


def accepted_checks(call: dict, result: dict, graded: dict[str, Path | None]) -> dict:
    """``{WAIVED: {"erc" | "drc": [...]}}`` for the review's entry: the checks accepted
    before, read now so that another review's are not lost, and those given to this one.
    ``waivers={"drc": []}`` withdraws the row's. ``{}`` when there is none."""
    out = {}
    for kind, design in graded.items():
        given = check_waivers(call["waivers"], kind)
        old = recorded(design, kind) if design and given != [] else []
        now = [*(result.get("waived") or {}).get(kind, ()),
               *result["checks"].get(kind, {}).get(WAIVED, ())] if given else []
        if rows := merged(old, now):
            out[kind] = rows
    return {WAIVED: out} if out else {}


def project_for(call: dict, path: str, sch: Path | None, pcb: Path | None) -> dr.Project | None:
    """The project that keeps the checks this review accepts; None when it accepts none. One
    without an index gets it here: the schematic's, where every routed copy looks too."""
    given = _given(call)
    if not given or not (sch or pcb):
        return None
    project = dr.project_of(path)
    if not project.index.is_dir():
        project = dr.project_of(sch or pcb)
    # each row's check is looked up from the file it graded: both must lead here
    others = [own for kind, file in (("erc", sch), ("drc", pcb)) if kind in given and file
              if (own := dr.project_of(file)).root != project.root
              and (kind == "erc" or own.index.is_dir())]
    if others:
        msg = (f"{others[0].stem} keeps design records of its own, apart from those of "
               f"{project.stem}: review {others[0].stem} itself to accept its checks")
        raise ValueError(msg)
    return cleared(project)


def kept_or_refused(keep: Callable) -> Callable:
    """``keep``, the decorator that records a review, for one that may accept checks."""
    def decorate(tool: Callable) -> Callable:
        kept, signature = keep(tool), inspect.signature(tool)

        @functools.wraps(kept)
        def wrapped(*args, **kwargs):
            result = kept(*args, **kwargs)
            call = signature.bind(*args, **kwargs)
            call.apply_defaults()
            if "checks" not in result or not _given(call.arguments):
                return result
            record = result.get(KEY) or {}
            if record.get("recorded"):
                return result
            return {"ok": False, "reason": (
                "waivers: the checks accepted here could not be put in the project's design "
                "record, where verify and the fab package read them: "
                f"{record.get('reason') or 'nothing was recorded'}")}

        return wrapped
    return decorate
