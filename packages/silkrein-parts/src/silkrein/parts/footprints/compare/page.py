"""#597 — the comparison as one HTML file that needs no network.

Every text from a distributor or a datasheet is escaped where it enters the page. The page's
own style and script are allowed by their hash and nothing else is (Content-Security-Policy),
so a text that slipped through could still not run or fetch anything. The figures the script
reads are JSON in which ``<``, ``>`` and ``&`` are written as escapes; the script puts text
into the page as text only.
"""
from __future__ import annotations

import base64
import hashlib
import json
from functools import cache
from html import escape
from importlib import resources
from itertools import groupby

from .model import WITHHELD
from .plot_svg import _DASH, axes_of, draw
from .words import STATUS, label, low, number, sentence

_ICON = {"meets": "\u2713", "marginal": "?", "fails": "\u2715"}
_MODES = {"lexicographic": "in turn", "weighted": "by a weighted score",
          "pareto": "by which part no other beats"}


def esc(text: object) -> str:
    return escape(str(text), quote=True)


@cache
def _asset(name: str) -> str:
    return resources.files(__package__).joinpath(name).read_text(encoding="utf-8")


def _hash(text: str) -> str:
    return f"'sha256-{base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()}'"


def inline_json(data: object) -> str:
    """JSON that cannot end the element it stands in."""
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    for c in "<>&\u2028\u2029":
        text = text.replace(c, f"\\u{ord(c):04x}")
    return text


def _is_solutions(m: dict) -> bool:
    """Does the page compare whole solutions (#595) and not parts?"""
    return m.get("about") == "solutions"


def _items(texts: list[str], cls: str) -> str:
    return f'<ul class="{cls}">{"".join(f"<li>{esc(t)}</li>" for t in texts)}</ul>' \
        if texts else ""


def _mark(status: str) -> str:
    return f'<span class="mark {esc(status)}">{_ICON[status]} {STATUS[status]}</span>'


# --- the answer -------------------------------------------------------------

def _answer(m: dict) -> str:
    v = m["verdict"]
    held = f'<p class="held">{esc(WITHHELD)}</p>' if m["withheld"] else ""
    return (f'<section class="answer"><p class="head">{esc(v["headline"])}</p>'
            f'{_items(v["notes"], "")}</section>{held}')


def _others(m: dict) -> str:
    several = len(m["verdict"]["best"]) > 1
    rows = [c for c in m["candidates"] if not c["best"] or (several and c["why"])]
    if not rows:
        return ""
    out = []
    for c in rows:
        rank = f"ranked {c['rank']}" if c["rank"] else "not ranked"
        why = "".join(f"<p>{esc(t)}</p>" for t in c["why"])
        change = "".join(f"<p>{esc(t)}</p>" for t in c["change"])
        if change:
            change = f'<p class="key">What would change it</p>{change}'
        out.append(
            f'<div><div><p class="name">{esc(c["mpn"])}</p>'
            f'<p class="small">{_mark(c["status"])}<span class="soft">, {rank}</span></p></div>'
            f'<div><p class="key">Why not first</p>{why}</div>'
            f'<div>{change}</div></div>')
    return ('<section><h2>Why the others are not first</h2><div class="others">'
            f'<div class="top"><span>{"Solution" if _is_solutions(m) else "Part"}</span>'
            '<span>Why not first</span>'
            f'<span>What would change it</span></div>{"".join(out)}</div></section>')


# --- the table --------------------------------------------------------------

def _notes(cell: dict) -> str:
    notes = cell["notes"]
    if not notes:
        return ""
    if cell["state"] != "value" or cell.get("status") in ("marginal", "fails"):
        first, rest = notes[0], notes[1:]
        lead = f'<span class="sub">{esc(sentence(first))}</span>'
    else:
        lead, rest = "", notes
    if not rest:
        return lead
    word = "more" if lead else "note" if len(rest) == 1 else "notes"
    return (f'{lead}<details><summary>{len(rest)} {word}</summary>'
            f'{_items([sentence(t) for t in rest], "")}</details>')


def _cell(cell: dict) -> str:
    word = "" if cell["state"] == "value" else " word"
    out = [f'<span class="v{word}">{esc(cell["text"])}</span>']
    if cell.get("status"):
        out.append(f' {_mark(cell["status"])}')
    if cell.get("row"):
        out.append(f'<span class="sub">{esc(cell["row"])}</span>')
    if about := [cell[k] for k in ("kind", "at") if cell.get(k)]:
        out.append(f'<span class="sub">{esc("; ".join(about))}</span>')
    if cell.get("from"):
        checked = {True: ", reviewed", False: ", not reviewed"}.get(cell.get("reviewed"), "")
        out.append(f'<span class="sub">{esc(cell["from"])}{checked}</span>')
    return f'<td>{"".join(out)}{_notes(cell)}</td>'


def _head(c: dict) -> str:
    links = " ".join(f'<a href="{esc(u)}" rel="noopener noreferrer">{esc(k)}</a>'
                     for k, u in c["links"].items())
    place = "first choice" if c["best"] else f"ranked {c['rank']}" if c["rank"] else "not ranked"
    return (f'<th scope="col"><span class="name">{esc(c["mpn"])}</span>'
            f'<span class="sub">{esc(c["manufacturer"] or "maker not stated")}</span>'
            f'<span class="sub">{_mark(c["status"])}, {place}</span>'
            f'{f"<span class=sub>{links}</span>" if links else ""}</th>')


def _table(m: dict) -> str:
    parts = m["candidates"]
    body = []
    for group, rows in groupby(m["rows"], key=lambda r: r["group"]):
        lines = []
        for r in rows:
            asked = f'<span class="sub">asked: {esc(r["asked"])}</span>' if r.get("asked") else ""
            lines.append(f'<tr><th scope="row">{esc(r["label"])}{asked}</th>'
                         f'{"".join(map(_cell, r["cells"]))}</tr>')
        body.append(f'<tbody><tr class="group"><th colspan="{len(parts) + 1}" scope="rowgroup">'
                    f'<span>{esc(group)}</span></th></tr>{"".join(lines)}</tbody>')
    silent = (f'<p class="small soft gap">Stated for none of these parts: '
              f'{esc(", ".join(m["not_stated"]))}.</p>') if m["not_stated"] else ""
    solutions = _is_solutions(m)
    return (
        '<section><h2>Values</h2><p class="small soft legend-words">'
        '<i>Unknown</i>: no source given here states it. '
        + ('<i>At least</i>: a part of the sum is unknown, so the real figure is this or more '
           '(a stock: <i>at most</i>, this or less). '
           '<i>Not shown</i>: what is unknown may still break the limit.' if solutions else
           '<i>Not published</i>: the reviewed datasheet table has no such row. <i>Not shown</i>: '
           'the value is near the limit, missing, typical or measured elsewhere.')
        + '</p><div class="scroll" tabindex="0" role="region" '
        f'aria-label="Values of each {"solution" if solutions else "part"}">'
        f'<table class="values"><thead><tr><th scope="col">Parameter</th>'
        f'{"".join(map(_head, parts))}</tr></thead>{"".join(body)}</table></div>{silent}</section>')


# --- the curves -------------------------------------------------------------

def _swatch(s: dict) -> str:
    dash = _DASH[min(s["nth"], len(_DASH) - 1)]
    style = f' stroke-dasharray="{dash}"' if dash else ""
    return (f'<svg viewBox="0 0 26 18" aria-hidden="true"><line x1="1" x2="25" y1="9" y2="9" '
            f'class="line c{s["slot"]}"{style}/></svg>')


def _legend(chart: dict) -> str:
    out = []
    for s in chart["series"]:
        how = f"{s['origin']}, {'reviewed' if s['reviewed'] else 'not reviewed'}"
        out.append(f'<li>{_swatch(s)}<span><b class="name">{esc(s["mpn"])}</b> '
                   f'<span class="soft">{esc(s["name"])}; {esc(how)}</span></span></li>')
    out += [f'<li><span></span><span><b class="name">{esc(a["mpn"])}</b> <i>{esc(a["word"])}</i> '
            f'<span class="soft">{esc(a["why"])}</span></span></li>' for a in chart["absent"]]
    if chart["not_drawn"]:
        out.append(f'<li><span></span><span class="soft">Not drawn, for room: '
                   f'{esc("; ".join(chart["not_drawn"]))}</span></li>')
    return f'<ul class="legend">{"".join(out)}</ul>'


def _short_names(chart: dict) -> list[str]:
    """A part's name, with its curve's where it has several."""
    many = {s["mpn"] for s in chart["series"] if s["nth"]}
    return [f"{s['mpn']}, {s['name']}" if s["mpn"] in many else s["mpn"] for s in chart["series"]]


def _value(v: float | None, unit: str) -> str:
    return "no value" if v is None else number(v, unit)


def _twin(chart: dict) -> str:
    """The chart's values as a table, at its ticks and at the project's own point."""
    ref = chart["reference"]
    places = set(axes_of(chart)[0].ticks) | ({ref["x"]} if ref else set())
    rows = []
    for i, x in enumerate(chart["x_at"]):
        if x in places:
            mine = " (yours)" if ref and x == ref["x"] else ""
            rows.append(f'<tr><th scope="row">{esc(number(x, chart["x"]["unit"]))}{mine}</th>'
                        + "".join(f'<td>{esc(_value(s["read"][i], chart["y"]["unit"]))}</td>'
                                  for s in chart["series"]) + "</tr>")
    heads = "".join(f'<th scope="col">{esc(n)}</th>' for n in _short_names(chart))
    return (f'<details><summary>Values as a table</summary><div class="twin"><table><thead><tr>'
            f'<th scope="col">{esc(chart["x"]["label"])}</th>{heads}</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div></details>')


def _at(conditions: str) -> str:
    head = "" if conditions.startswith("no condition") else "at "
    return f"{sentence(head + conditions)} Typical curves."


def _figure(chart: dict, n: int) -> str:
    return (f'<figure><h3>{esc(chart["title"])}</h3>'
            f'<p class="small soft">{esc(_at(chart["at"]))}</p>'
            f'<div class="plot">{draw(chart, n)}{draw(chart, n, narrow=True)}'
            f'<div class="tip" aria-hidden="true"></div></div>{_legend(chart)}{_twin(chart)}'
            f'</figure>')


def _curves(m: dict) -> str:
    if _is_solutions(m):
        return ""
    if not m["charts"] and not m["not_compared"]:
        return ('<section><h2>Curves</h2><p class="soft">No curves were given for any of these '
                'parts.</p></section>')
    n = len(m["not_compared"])
    rest = (f'<details class="rest"><summary>{n} {"curve" if n == 1 else "curves"} not drawn: no '
            f'other part has one at the same conditions, or its conditions or what it shows are '
            f'not known'
            f'</summary>{_items(m["not_compared"], "plain")}</details>') if n else ""
    return (f'<section><h2>Curves</h2><div class="charts">'
            f'{"".join(_figure(c, i) for i, c in enumerate(m["charts"]))}</div>{rest}</section>')


def _chart_data(m: dict) -> list[dict]:
    """What the script needs: the places along x and each curve's value there, as text."""
    return [{"x": c["x_at"], "x_text": [f"{c['x']['label']} {number(x, c['x']['unit'])}"
                                        for x in c["x_at"]],
             "series": [{"name": n, "slot": s["slot"], "dash": _DASH[min(s["nth"], 3)],
                         "read": [_value(v, c["y"]["unit"]) for v in s["read"]]}
                        for n, s in zip(_short_names(c), c["series"], strict=True)]}
            for c in m["charts"]]


# --- the page ---------------------------------------------------------------

def _asked(m: dict) -> list[str]:
    req, out = m["requirement"], []
    for key, q in (req.get("operating_point") or {}).items():
        unit = q.get("unit", "")
        span = f"{q['value']:g} {unit}" if q.get("value") is not None else \
            f"{q['min']:g} to {q['max']:g} {unit}"
        room = f" ±{q['tolerance_pct']:g} %" if q.get("tolerance_pct") else ""
        out.append(f"{label(key)}: {span}{room}")
    if b := req.get("build"):
        each = "" if _is_solutions(m) else f", {b['qty_per_board']:g} per board"
        out.append(f"Build: {b['boards']:,} boards{each}"
                   + (f", {b['attrition_pct']:g} % spare" if b["attrition_pct"] else ""))
    by = ", ".join(low(p) for p in m["ranking"]["by"])
    if m["ranking"]["weights"]:
        by = ", ".join(f"{low(k)} {w:g}" for k, w in m["ranking"]["weights"].items())
    return [*out, f"Ranked {_MODES[m['ranking']['mode']]}: {by}"]


def _sources(m: dict) -> str:
    dates = [f"{who}: retrieved {', '.join(days)}" for who, days in m["supply_dates"].items()]
    blocks = [("Warnings", m["warnings"]), ("Asked for", _asked(m)),
              ("Prices and stock", dates or ["No distributor data was given."]),
              ("Assumed and read" if _is_solutions(m) else "Datasheets", m["sources"] or [
                  "Nothing was assumed." if _is_solutions(m) else
                  "No datasheet table and no curves were given."])]
    return ('<section><h2>What this rests on</h2><div class="cols">' + "".join(
        f'<div><h3>{esc(t)}</h3>{_items(rows, "plain small")}</div>' for t, rows in blocks if rows)
        + '</div></section>')


def render_page(m: dict) -> str:
    style, script = _asset("page_style.css"), _asset("page_script.js")
    policy = (f"default-src 'none'; style-src {_hash(style)}; script-src {_hash(script)}; "
              f"base-uri 'none'; form-action 'none'")
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{policy}">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="referrer" content="no-referrer">'
        f'<title>{esc(m["title"])}</title><style>{style}</style></head><body><main>'
        f'<header><h1>{esc(m["title"])}</h1><p class="meta">{len(m["candidates"])} '
        f'{"solutions" if _is_solutions(m) else "parts"}, '
        f'compared {esc(m["created_at"][:10])}</p></header>'
        f'{_answer(m)}{_others(m)}{_table(m)}{_curves(m)}{_sources(m)}</main>'
        f'<script type="application/json" id="chart-data">{inline_json(_chart_data(m))}</script>'
        f'<script>{script}</script></body></html>\n')


__all__ = ["esc", "inline_json", "render_page"]
