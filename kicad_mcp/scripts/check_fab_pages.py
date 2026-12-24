#!/usr/bin/env python3
"""Compare the fab data files with the manufacturers' pages. Reports; never edits.

Every published figure in ``fab_data/*.toml`` can carry a ``quote``, the page's own
wording. This script fetches each source page once and looks for the quotes in its
text. A quote that is gone means that the row was reworded, moved or changed: a
person reads the page and updates the file, value and date.

  python kicad_mcp/scripts/check_fab_pages.py                  # every built-in file
  python kicad_mcp/scripts/check_fab_pages.py --fab jlcpcb
  python kicad_mcp/scripts/check_fab_pages.py --pages DIR      # saved pages, no network
  python kicad_mcp/scripts/check_fab_pages.py --dir MY_FABS    # user files

``--pages DIR`` reads ``<source name>.html``. Exit status: 0 every quote found, 1 a
quote is gone, 2 a page could not be read (its figures were not compared).

A found quote shows that the words are still there, not that the value beside it in
the file was copied correctly.
"""
from __future__ import annotations

import argparse
import re
import sys
import tomllib
import urllib.request
from collections.abc import Iterator
from html.parser import HTMLParser
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FAB_DATA = REPO / "packages/silkrein-core/src/silkrein/core/authoring/fab_data"
MAX_BYTES = 5_000_000
_BLOCKS = {"tr", "p", "div", "li", "br", "section", "h1", "h2", "h3", "h4"}
_SKIPPED = {"script", "style", "svg"}


class _Text(HTMLParser):
    """The page's visible text; table cells are separated by ``|``."""

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, _attrs) -> None:
        self._skip += tag in _SKIPPED
        if tag in _BLOCKS:
            self.parts.append(" ")
        elif tag in ("td", "th"):
            self.parts.append(" | ")

    def handle_endtag(self, tag: str) -> None:
        self._skip -= tag in _SKIPPED and self._skip > 0

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def normalised(text: str) -> str:
    """One line, single spaces, and no trace of how cells were laid out."""
    return re.sub(r"[\s|]+", " ", text).strip()


def page_text(html: str) -> str:
    parser = _Text()
    parser.feed(html)
    return normalised("".join(parser.parts))


def fetch(url: str) -> str:
    if not url.startswith("https://"):
        msg = f"not an https address: {url}"
        raise ValueError(msg)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read(MAX_BYTES).decode("utf-8", errors="replace")


def figures(doc: dict) -> Iterator[tuple[str, dict]]:
    """``(where, entry)`` of every figure in a file."""
    for group, caps in doc.get("capabilities", {}).items():
        for name, entry in caps.items():
            yield f"{group}.{name}", entry
    for key, prof in doc.get("profiles", {}).items():
        for name, entry in prof.get("capabilities", {}).items():
            yield f"{key}.{name}", entry


def check_file(path: Path, pages: Path | None) -> dict[str, list[str]]:
    """``{gone, unread, unquoted, found}`` for one fab file, as printable lines."""
    doc = tomllib.loads(path.read_text(encoding="utf-8"))
    out: dict[str, list[str]] = {"gone": [], "unread": [], "unquoted": [], "found": []}
    texts: dict[str, str | None] = {}
    for key, src in doc.get("sources", {}).items():
        try:
            html = ((pages / f"{key}.html").read_text(encoding="utf-8", errors="replace")
                    if pages else fetch(src["url"]))
            texts[key] = page_text(html)
        except (OSError, ValueError) as exc:
            texts[key] = None
            out["unread"].append(f"{key}: {src['url']}: {exc}")
    for where, entry in figures(doc):
        if "published" not in entry or "source" not in entry:
            continue
        line = f"{where} = {entry['published']} [{entry['source']}]"
        if "quote" not in entry:
            out["unquoted"].append(line)
        elif (text := texts[entry["source"]]) is not None:
            found = normalised(entry["quote"]) in text
            out["found" if found else "gone"].append(f"{line}: {entry['quote']!r}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fab", help="one file, by manufacturer key")
    ap.add_argument("--dir", type=Path, default=FAB_DATA, help="directory of fab files")
    ap.add_argument("--pages", type=Path, help="read saved pages from here instead")
    args = ap.parse_args(argv)
    files = sorted(p for p in args.dir.glob("*.toml")
                   if p.stem != "template" and args.fab in (None, p.stem))
    if not files:
        print(f"no fab file to check in {args.dir}", file=sys.stderr)
        return 2
    status = 0
    for path in files:
        got = check_file(path, args.pages)
        print(f"{path.name}: {len(got['found'])} quotes found, {len(got['gone'])} gone, "
              f"{len(got['unquoted'])} figures without a quote, "
              f"{len(got['unread'])} pages not read")
        for kind, label in (("gone", "GONE"), ("unread", "NOT READ"), ("unquoted", "no quote")):
            for line in got[kind]:
                print(f"  {label}: {line}")
        status = max(status, 1 if got["gone"] else 0, 2 if got["unread"] else 0)
    return status


if __name__ == "__main__":
    sys.exit(main())
