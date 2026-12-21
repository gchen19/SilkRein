"""#364 — what the schematic writer reads off a spec's ``sheets`` block.

The block (parsed by ``spec_parse`` into ``CircuitSpec.sheets``) says, per AUTHORED
sheet, its place in the root's page order, a ``title`` and a fixed ``paper``. The
writer meets it in two places, and every helper here is a no-op on a spec without
the block, so such a build is byte-identical:

* the hierarchy (:func:`.hierarchy.build_multi_sheet_project`) orders the root's
  boxes by the block (:func:`block_page_order`) instead of first appearance in
  ``parts``, hands each sub-sheet a spec whose block is narrowed to that page's own
  entry (:func:`narrow_sheets_block` — a page ``X_p2`` carved out of ``X`` gets
  ``X``'s entry, its title suffixed ``(2/3)``), and captions the box with the title;
* the sheet writer (:mod:`.gd_bridge`) reads that one entry back as the sheet's
  ``(paper …)`` (:func:`sheet_paper`) and its title block's title
  (:func:`sheet_metadata`). A one-sheet spec reaches it with its own one-entry
  block, so the same two lines serve it.

The ``split`` policy is the build's business (``authoring.sheet_split_policy``),
not the writer's: by the time a sheet is drawn its pages are decided.
"""
from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

from .root_layout import split_page_suffix


def _authored_of(spec: dict, part_sheet: dict) -> dict[str, str]:
    """``{page: authored sheet}`` from the dict spec's own ``parts[].sheet`` (the
    planner renames a page in the circuit, never in the dict)."""
    out: dict[str, str] = {}
    for p in spec.get("parts") or ():
        if not isinstance(p, dict) or p.get("sheet") is None:
            continue
        page = part_sheet.get(str(p.get("ref")))
        if page is not None:
            out.setdefault(page, str(p["sheet"]))
    return out


def block_page_order(spec: dict | None, part_sheet: dict) -> dict[str, int] | None:
    """``{page: index of its authored sheet in the block}`` — the root's ``spec_order``
    — or ``None`` when the spec has no block (first appearance stays the rule)."""
    block = (spec or {}).get("sheets")
    if not block:
        return None
    index = {str(e["name"]): i for i, e in enumerate(block)}
    return {page: index[a] for page, a in _authored_of(spec, part_sheet).items()
            if a in index}


def _page_suffix(page: str, authored: str, pages_of: dict) -> str:
    pages = sorted(pages_of.get(authored, ()),
                   key=lambda n: (split_page_suffix(n)[1] or 0, n))
    if len(pages) < 2:
        return ""
    return f" ({pages.index(page) + 1}/{len(pages)})"


def narrow_sheets_block(sub_spec: dict, spec: dict, page: str, part_sheet: dict) -> dict:
    """``sub_spec`` (one page's slice of ``spec``) with the block cut to that page's
    authored sheet — a sub-sheet's own spec must parse, and a block naming sheets
    with no part on the page would not. The page's title carries ``(i/n)`` when its
    authored sheet was split into ``n`` pages. ``sub_spec`` unchanged when the spec
    has no block."""
    block = spec.get("sheets")
    if not block:
        return sub_spec
    authored_of = _authored_of(spec, part_sheet)
    authored = authored_of.get(page)
    entries = [dict(e) for e in block if authored is not None and e.get("name") == authored]
    if entries and entries[0].get("title"):
        pages_of: dict[str, list[str]] = {}
        for pg, a in authored_of.items():
            pages_of.setdefault(a, []).append(pg)
        entries[0]["title"] += _page_suffix(page, authored, pages_of)
    out = {k: v for k, v in sub_spec.items() if k != "sheets"}
    if entries:
        out["sheets"] = entries
    return out


def sheet_title(sub_spec: dict) -> str | None:
    """The title of a sub-sheet spec's one block entry (the root box caption)."""
    block = sub_spec.get("sheets") or ()
    return block[0].get("title") if len(block) == 1 else None


def _own_entry(circuit):
    block = getattr(circuit, "sheets", None)
    return block[0] if block and len(block) == 1 else None


def sheet_paper(circuit) -> str:
    """The sheet's ``(paper …)`` request: the block entry's ``paper``, else ``auto``."""
    entry = _own_entry(circuit)
    return entry.paper if entry is not None and entry.paper else "auto"


def sheet_metadata(circuit):
    """``circuit.metadata`` with the block entry's ``title`` as the title-block title;
    the metadata unchanged when there is no entry title."""
    metadata = getattr(circuit, "metadata", None)
    entry = _own_entry(circuit)
    if entry is None or not entry.title:
        return metadata
    if metadata is None:
        from silkroute.core.authoring.pcb.spec_model import ProjectMetadata
        return ProjectMetadata(title=entry.title)
    return replace(metadata, title=entry.title)


_PAPER = re.compile(r'^\s*\(paper\s+"([^"]+)"', re.MULTILINE)


def _paper_of(sch_file: Path) -> str | None:
    try:
        m = _PAPER.search(sch_file.read_text(encoding="utf-8"))
    except OSError:
        return None
    return m.group(1) if m else None


def sheets_block_from_netlist(nl, files: dict[str, str], root_dir: Path, parts: list[dict],
                              join: str) -> list[dict] | None:
    """The ``sheets`` block ``schematic_to_spec`` writes, read off KiCad's netlist
    ``nl``: one entry per sheet that holds a part, in KiCad's page order, with the
    sheet's title-block ``title`` (when it is not the root's) and its ``paper`` (when
    it is not ``A4``, the page ``auto`` gives anything that fits it — writing ``A4``
    would pin a sheet the author let grow). ``None`` when a part sits on the root or
    the sheet names do not match the parts' (nothing a rebuild could take).
    ``files`` is :func:`.sch_to_spec.sheet_files`; ``join`` its ``SHEET_JOIN``."""
    used = {p.get("sheet") for p in parts}
    if not parts or None in used:
        return None
    root_title, block = "", []
    for sh in nl.findall(".//design/sheet"):
        path = sh.get("name") or "/"
        title = (sh.findtext("title_block/title") or "").strip()
        inner = path.strip("/")
        if not inner:
            root_title = title
            continue
        name = join.join(inner.split("/"))
        if name not in used or any(e["name"] == name for e in block):
            continue
        entry: dict = {"name": name}
        if title and title != root_title:
            entry["title"] = title
        paper = _paper_of(root_dir / files[path]) if path in files else None
        if paper and paper != "A4":
            entry["paper"] = paper
        block.append(entry)
    return block if {e["name"] for e in block} == used else None
