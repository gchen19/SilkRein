"""One block of a sheet: drawn by the rule layout, finished by :mod:`.passes`, as text."""

from __future__ import annotations

import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from ..rule_layout.counts import metrics
from ..rule_layout.document import ink_boxes
from ..rule_layout.outside import STAND_IN, Outside
from ..sch.rule_bridge import draw_sheet, layout_spec
from .passes import Facts, finished
from .sections import UNTITLED, on_its_paper
from .stand_ins import name_bare_rails, names_for_stand_ins, with_stand_ins
from .verdict import text_faults

EFFORT = {"full": 14000, "preview": 3000}  # drawings tried for each group of joined parts
_GLYPH = re.compile(r'\(lib_id "power:[^"]*"\)\s*\(at (\S+) (\S+)')
_PORT = re.compile(r'\(hierarchical_label "([^"]+)"')


@dataclass(frozen=True)
class Block:
    """What the drawing of a block needs: ``spec`` (its parts and nets alone), ``around`` (its
    ports and the rest of its surroundings), ``facts`` for its comments, and what it may cost."""

    sheet: str
    title: str
    spec: Mapping
    around: Outside
    facts: Facts = field(default_factory=Facts)
    max_evals: int = EFFORT["full"]
    max_seconds: float = 120.0


def draw_block(block: Block, out: Path) -> dict:
    """The drawn block as a row for the report, with the sheet file as ``text`` and the ``ink`` it
    covers; or ``result`` ``declined`` or ``crashed`` with a ``why``. ``out`` is a file that this
    may write; it is gone afterwards."""
    start, ports, last = time.monotonic(), block.around.ports, {}
    row = {
        "sheet": block.sheet, "block": block.title,
        "parts": len({p["ref"] for p in block.spec["parts"]}),
        "ports": sum(v is not None for v in ports.values()),
        "near": sum(v is None for v in ports.values()),
    }  # fmt: skip

    def finish(drawing, doc):
        drawing, done = finished(names_for_stand_ins(drawing), block.facts)
        name_bare_rails(drawing)
        if got := on_its_paper(drawing):
            drawing, paper = got
            doc = replace(doc, paper=paper)
        last.update(drawing=drawing, done=done)
        return drawing, doc

    def seconds():
        return round(time.monotonic() - start, 1)

    try:
        got = draw_sheet(
            layout_spec(with_stand_ins(block.spec, block.around)), out,
            sheet_uuid=_NO_UUID, project="block", max_parts=None, max_seconds=block.max_seconds,
            max_evals=block.max_evals, finish=finish,
        )  # fmt: skip
        if got.drawing is None:
            return {**row, "seconds": seconds(), "result": "declined", "why": got.report.declined}
        text = out.read_text(encoding="utf-8")
    except Exception as e:  # one block that fails must not cost the others
        why = f"{type(e).__name__}: {e}"[:300]
        return {**row, "seconds": seconds(), "result": "crashed", "why": why}
    finally:
        out.unlink(missing_ok=True)
    drawing, done, report = last["drawing"], last["done"], got.report
    # the writer adds a flag of its own at times, which the drawing does not know
    flags = [(float(x), float(y)) for x, y in _GLYPH.findall(text)]
    ink = [*ink_boxes(drawing), *((x - 3, y - 6, x + 3, y + 4) for x, y in flags)]
    shown = set(_PORT.findall(text))
    return {
        **row,
        "seconds": seconds(),
        "result": "drawn",
        "text": text,
        "faults": {k: v for k, v in metrics(drawing)["counts"].items() if v},
        "missed": [m.id for m in report.missed],
        "rules_missed": _missed(report),
        "symbols_replaced": [
            f"{s.ref}: {s.old or 'none'} -> {s.new or s.how} ({s.why})"
            for s in report.substitutions
            if not s.ref.startswith(STAND_IN)
        ],
        "cut_short": report.cut_short,
        "ink": [pick(b[i] for b in ink) for i, pick in enumerate((min, min, max, max))],
        "ports_without_label": sorted({n for n, v in ports.items() if v} - shown),
        "tidied": {k: v for k, v in done.items() if v and not k.startswith(UNTITLED)},
        "texts": text_faults(drawing),
        "titles_not_drawn": [
            f"{unit}: {title}"
            for unit, title in sorted(block.facts.titles.items())
            if title not in {n[0] for n in drawing.notes}
        ],
        "sections_without_title": sorted(
            k.removeprefix(UNTITLED) for k in done if k.startswith(UNTITLED)
        ),
    }


def _missed(report) -> list[str]:
    """The rules that the drawing breaks, without what is said of the stand-ins for ports."""
    out = []
    for rule in report.missed:
        said = [f for f in rule.findings if STAND_IN not in f]
        if said or not rule.findings:
            out.append(f"{rule.id}: {'; '.join(said[:3]) or rule.text}")
    return out


# the page of the block's sheet replaces both (page.page_text)
_NO_UUID = "00000000-0000-0000-0000-000000000000"
