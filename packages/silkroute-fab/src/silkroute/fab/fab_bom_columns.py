"""Resolve a generic BOM's column sources against the schematic (issue #506).

``bom_columns`` maps an output header to a *source*. A caller should not need
KiCad's field spellings to write one, and a source that names nothing must not
become a silently empty column. So a source is resolved, in order:

1. a plain word for a computed field — ``quantity`` / ``qty`` /
   ``${QUANTITY}`` → ``Quantity``; ``reference`` / ``references`` /
   ``designator`` / ``designators`` → ``Reference``; ``item`` /
   ``${ITEM_NUMBER}`` → ``Item``;
2. a logical field of :mod:`silkroute.fab.fab_bom_vendor` (``MPN``,
   ``DigiKey``, ``Package`` …), any case;
3. another kicad-cli text variable (``${DNP}`` …), verbatim;
4. a property some symbol in the schematic carries — exact spelling first,
   then any case, provided only one property matches.

Anything else is refused with the list of fields the schematic has.
"""
from __future__ import annotations

from pathlib import Path

from silkroute.core import sexpr

_WORDS: dict[str, str] = {
    "quantity": "Quantity", "qty": "Quantity", "${quantity}": "Quantity",
    "reference": "Reference", "references": "Reference",
    "designator": "Reference", "designators": "Reference",
    "item": "Item", "${item_number}": "Item",
}


def schematic_fields(sch: Path) -> list[str]:
    """Every property name on a placed symbol of ``sch`` and its sub-sheets,
    in first-seen order (library definitions and sheet properties left out)."""
    seen: dict[str, None] = {}
    todo, done = [Path(sch)], set()
    while todo:
        path = todo.pop(0).resolve()
        if path in done or not path.is_file():
            continue
        done.add(path)
        root = sexpr.load(path)
        for node in root[1:]:
            tag = sexpr.tag_of(node)
            if tag == "symbol":
                for prop in sexpr.find_all(node, "property"):
                    if len(prop) > 1 and isinstance(prop[1], str):
                        seen.setdefault(prop[1], None)
            elif tag == "sheet":
                todo.extend(path.parent / str(prop[2])
                            for prop in sexpr.find_all(node, "property")
                            if len(prop) > 2 and prop[1] in ("Sheetfile", "Sheet file"))
    return list(seen)


def resolve_source(source: str, logical: list[str], fields: list[str]) -> str | None:
    """The field ``source`` names, or ``None`` when it names none."""
    low = source.strip().lower()
    if low in _WORDS:
        return _WORDS[low]
    for name in logical:
        if name.lower() == low:
            return name
    if source.startswith("${") and source.endswith("}"):
        return source
    if source in fields:
        return source
    hits = [f for f in fields if f.lower() == low]
    return hits[0] if len(hits) == 1 else None


def resolve_columns(columns: list[tuple[str, str]], logical: list[str],
                    fields: list[str]) -> list[tuple[str, str]]:
    """``columns`` with every source resolved; ``ValueError`` names each source
    that matched nothing and the fields that do exist."""
    out: list[tuple[str, str]] = []
    bad: list[str] = []
    for header, source in columns:
        field = resolve_source(source, logical, fields)
        if field is None:
            bad.append(f"{source!r} (header {header!r})")
        else:
            out.append((header, field))
    if bad:
        msg = (f"no symbol field matches {', '.join(bad)}; the schematic's fields are "
               f"{', '.join(fields) or '(none)'}, and the named fields "
               f"(any case) are {', '.join(sorted(logical))}")
        raise ValueError(msg)
    return out


def empty_columns(header: list[str], rows: list[list[str]]) -> list[str]:
    """Headers whose cell is empty on every row (none when there are no rows)."""
    if not rows:
        return []
    return [h for i, h in enumerate(header) if not any(r[i] for r in rows)]
