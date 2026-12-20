"""#364 — parse and check a spec's optional top-level ``sheets`` block.

::

    "sheets": [
      {"name": "power", "title": "Power input", "paper": "A3", "split": "never"},
      {"name": "mcu", "split": "auto"}
    ]

Refused at parse, with the offending names: a block that is not a list of objects,
an entry without a string ``name``, a name listed twice, an unknown key, a ``paper``
or ``split`` outside its vocabulary, a listed sheet no part names, a part naming a
sheet the block does not list, and a part naming no sheet at all (a block describes
a partition, so every part must be on one of its sheets; a multi-unit entry may
leave ``sheet`` out when another unit of its ref names one).
"""
from __future__ import annotations

from silkroute.core.authoring.pcb.sheet_spec import (
    SHEET_PAPERS,
    SPLIT_POLICIES,
    SheetSpec,
)

_KEYS = frozenset({"name", "title", "paper", "split"})


def _entry(raw, i: int) -> SheetSpec:
    is_object = isinstance(raw, dict)     # a ValueError, like every other parse refusal
    if not is_object:
        msg = f"sheets[{i}] must be an object, got {type(raw).__name__}"
        raise ValueError(msg)
    unknown = sorted(set(raw) - _KEYS)
    if unknown:
        msg = f"sheets[{i}] has unknown key(s) {unknown}; accepted: {sorted(_KEYS)}"
        raise ValueError(msg)
    name = raw.get("name")
    if not isinstance(name, str) or not name:
        msg = f"sheets[{i}] needs a non-empty string 'name', got {name!r}"
        raise ValueError(msg)
    title = raw.get("title")
    if title is not None and not isinstance(title, str):
        msg = f"sheets[{i}] ({name!r}) title must be a string, got {type(title).__name__}"
        raise ValueError(msg)
    paper, split = raw.get("paper"), raw.get("split")
    if paper is not None and paper not in SHEET_PAPERS:
        msg = f"sheets[{i}] ({name!r}) paper {paper!r} not in {list(SHEET_PAPERS)}"
        raise ValueError(msg)
    if split is not None and split not in SPLIT_POLICIES:
        msg = f"sheets[{i}] ({name!r}) split {split!r} not in {list(SPLIT_POLICIES)}"
        raise ValueError(msg)
    return SheetSpec(name=name, title=title or None, paper=paper, split=split)


def _check_against_parts(sheets: list[SheetSpec], parts) -> None:
    listed = [s.name for s in sheets]
    used = {p.sheet for p in parts if p.sheet is not None}
    named_refs = {p.ref for p in parts if p.sheet is not None}
    unsheeted = sorted({p.ref for p in parts if p.sheet is None} - named_refs)
    if unsheeted:
        msg = (f"sheets: with a 'sheets' block every part names one of its sheets "
               f"{listed}; part(s) with no 'sheet': {unsheeted}")
        raise ValueError(msg)
    stray = {}
    for p in parts:
        if p.sheet is not None and p.sheet not in listed:
            stray.setdefault(p.sheet, []).append(p.ref)
    if stray:
        named = "; ".join(f"{s!r} (parts {sorted(set(r))})" for s, r in sorted(stray.items()))
        msg = f"sheets: part sheet(s) not listed in the 'sheets' block {listed}: {named}"
        raise ValueError(msg)
    unused = [n for n in listed if n not in used]
    if unused:
        msg = (f"sheets: listed sheet(s) {unused} are named by no part's 'sheet' "
               f"(the parts name {sorted(used)})")
        raise ValueError(msg)


def parse_sheets_block(obj: dict, parts) -> list[SheetSpec] | None:
    """``obj["sheets"]`` as a list of :class:`SheetSpec`, checked against ``parts``
    (the parsed ``PartSpec`` list); ``None`` when the key is absent."""
    raw = obj.get("sheets")
    if raw is None:
        return None
    if not isinstance(raw, list) or not raw:
        msg = f"'sheets' must be a non-empty list, got {raw!r}"
        raise ValueError(msg)
    sheets = [_entry(e, i) for i, e in enumerate(raw)]
    seen: set[str] = set()
    dupes = sorted({s.name for s in sheets if s.name in seen or seen.add(s.name)})
    if dupes:
        msg = f"sheets: name(s) listed more than once: {dupes}"
        raise ValueError(msg)
    _check_against_parts(sheets, parts)
    return sheets
