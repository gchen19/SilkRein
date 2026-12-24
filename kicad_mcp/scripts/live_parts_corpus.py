"""Prepare the reading test: the hand-checked live parts as a corpus for ``bench`` (#680).

    python scripts/live_parts_corpus.py --out DIR
    python -m kicad_mcp.extraction bench --corpus-root DIR --dry-run
    python -m kicad_mcp.extraction bench --corpus-root DIR --max-usd N

This script is free: it downloads each part's datasheet, writes its ground truth and
says which pages the model would be sent. Only the last command calls a model.

A datasheet counts when it is the very file the ground truth was read from, or
another file of the same document and drawing revision (TI rebuilds its PDFs with a
new order table). Anything else is set aside as ``datasheet.rejected.pdf`` and its
part is left out: a new revision may print other numbers. Where a download is
refused, save the PDF as ``DIR/live/<part>/datasheet.pdf`` and run this again.

LM358P is not among the parts: its datasheet prints no land pattern. AO3400A is left
out for the same reason (AOS prints its drawings in a document of their own).
DIR holds vendor PDFs. Keep it out of the repository.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import re
import sys
import urllib.request
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import kicad_mcp  # noqa: E402,F401  puts packages/*/src on the path in a plain install
from silkrein.parts.extraction.datasheet_pages import load_datasheet_pages  # noqa: E402
from silkrein.parts.extraction.pdf_text import PdfText  # noqa: E402

from tests import _live_parts as live  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
_TIMEOUT_S = 60
_WORKERS = 4


@dataclass(frozen=True)
class Source:
    """One row of the table of sources in ``live_parts/REPORT.md``."""
    parts: str
    document: str
    sha256: str
    url: str


@dataclass
class Prepared:
    part: str
    ready: bool
    note: str
    missing_pages: dict[str, list[int]] | None = None   # None: not compared
    pages_sent: int = 0


def sources() -> list[Source]:
    rows = [[c.strip() for c in line.strip().strip("|").split("|")]
            for line in (live.ROOT / "REPORT.md").read_text().splitlines()]
    return [Source(r[0], r[1], r[3], r[4]) for r in rows
            if len(r) == 5 and re.fullmatch(r"[0-9a-f]{64}", r[3])]


def source_of(part: str) -> Source:
    """The document ``part``'s pins and order code were read from."""
    number = live.load_truth(part)["datasheet"].get("doc_number")
    table = sources()
    return next((s for s in table if number and s.document.startswith(number)), None) or next(
        s for s in table if part in re.split(r",\s*", s.parts))


def rejection(pdf: Path, part: str, source: Source) -> str | None:
    """Why ``pdf`` is not the document the ground truth was read from, or None."""
    if hashlib.sha256(pdf.read_bytes()).hexdigest() == source.sha256:
        return None
    truth = live.load_truth(part)
    number = truth["datasheet"].get("doc_number")
    drawings = re.findall(r"\b\d{7}(?:-\d+)?/[A-Z]\b", truth["package"]["drawing_number"] or "")
    if not number or not drawings:
        return "another file than the recorded one, and no printed number to compare it by"
    text = PdfText(pdf)
    pages = "\n".join(text.plain(i) for i in range(text.total))
    missing = [mark for mark in (number, *drawings) if mark not in pages]
    return f"another revision: it does not print {', '.join(missing)}" if missing else None


def missing_pages(part: str, sent: list[int] | None) -> dict[str, list[int]]:
    """Pages the hand reading used that the model would not be sent."""
    truth = live.load_truth(part)
    drawing = truth["package"]
    if own := live.own_drawing(part):       # the truth's drawing is in another document
        drawing = {"land_pattern_pages": [own["land_pattern_page"]],
                   "outline_pages": [own["outline_page"]]}
    needed = {"land pattern": drawing["land_pattern_pages"],
              "outline": drawing["outline_pages"],
              "pins": sorted({p["page"] for p in truth["pins"] if p.get("page")})}
    if sent is None:            # the file was sent whole
        return {}
    return {kind: gone for kind, pages in needed.items()
            if (gone := [p for p in pages if p not in sent])}


def download(url: str, to: Path) -> str | None:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_S) as reply:
            data = reply.read()
    except (OSError, ValueError, http.client.HTTPException) as e:
        return f"not downloaded ({e})"
    if not data.startswith(b"%PDF"):
        return "not downloaded (the site did not answer with a PDF)"
    to.write_bytes(data)
    return None


def prepare(part: str, out: Path, *, fetch: bool = True) -> Prepared:
    folder = out / "live" / part
    folder.mkdir(parents=True, exist_ok=True)
    truth = live.truth_groundtruth(part)
    (folder / "groundtruth.json").write_text(json.dumps(truth, indent=2) + "\n")
    (folder / "meta.json").write_text(json.dumps({
        "part_number": truth["part_number"], "package_family": truth["package_family"],
        "pin_count": truth["pin_count"], "tier": "live"}, indent=2) + "\n")
    if not live.load_truth(part)["package"]["land_pattern_pages"]:
        return Prepared(part, False, "its datasheet prints no land pattern to read")
    pdf, source = folder / "datasheet.pdf", source_of(part)
    if not pdf.is_file():
        problem = download(source.url, pdf) if fetch else "no datasheet on disk"
        if problem:
            return Prepared(part, False, f"{problem}: {source.url}")
    if problem := rejection(pdf, part, source):
        pdf.replace(folder / "datasheet.rejected.pdf")
        return Prepared(part, False, problem)
    sent = load_datasheet_pages(pdf, part_number=truth["part_number"])
    count = len(sent.pages or [])
    if hashlib.sha256(pdf.read_bytes()).hexdigest() != source.sha256:
        return Prepared(part, True, "same document and drawing, rebuilt file: pages not compared",
                        None, count)
    return Prepared(part, True, "the recorded file", missing_pages(part, sent.pages), count)


def prepare_safely(part: str, out: Path, *, fetch: bool = True) -> Prepared:
    """:func:`prepare`, where a datasheet that breaks it leaves out that part alone."""
    try:
        return prepare(part, out, fetch=fetch)
    except Exception as e:      # any type: pypdf raises many on an odd file
        return Prepared(part, False, f"could not be prepared ({type(e).__name__}: {e})")


def outside_the_repository(out: Path) -> bool:
    return not out.resolve().is_relative_to(REPO)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    ap.add_argument("--out", type=Path, required=True, help="corpus folder, outside the repository")
    ap.add_argument("--part", action="append", choices=sorted(live.PACKAGES),
                    help="only this part (may repeat); default: all")
    ap.add_argument("--no-fetch", action="store_true", help="use only the PDFs already in DIR")
    args = ap.parse_args(argv)
    if not outside_the_repository(args.out):
        ap.error("--out must be outside the repository: vendor PDFs are not committed")
    parts = args.part or sorted(live.PACKAGES)
    args.out.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(_WORKERS) as pool:
        done = list(pool.map(partial(prepare_safely, out=args.out, fetch=not args.no_fetch), parts))
    (args.out / "corpus.json").write_text(json.dumps({
        "tiers": {"live": "hand-checked live parts (#570)"},
        "parts": [{"path": f"live/{d.part}"} for d in done if d.ready]}, indent=2) + "\n")
    for d in done:
        gone = "; ".join(f"{k} p.{', '.join(map(str, v))}"
                         for k, v in (d.missing_pages or {}).items())
        print(f"{'ready  ' if d.ready else 'LEFT OUT'} {d.part:<18} {d.note}"
              + (f"; {d.pages_sent} pages to send" if d.ready else "")
              + (f"; NOT SENT: {gone}" if gone else ""))
    ready = sum(d.ready for d in done)
    print(f"{ready} of {len(done)} parts ready. No model was called.")
    print(f"Next: python -m kicad_mcp.extraction bench --corpus-root {args.out} --dry-run")
    return 0 if ready else 1


if __name__ == "__main__":
    sys.exit(main())
