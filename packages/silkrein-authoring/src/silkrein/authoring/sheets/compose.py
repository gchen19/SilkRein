"""``compose_sheets``: draw the divided spec, have KiCad check it, and say what is left to do."""

from __future__ import annotations

import collections
import json
import re
import tempfile
from collections.abc import Sequence
from pathlib import Path

from silkrein.core import rendering
from silkrein.core.authoring.netlist_partition import check_netlist_partition
from silkrein.core.cli import KiCadCli
from silkrein.schematic.authoring.block_sheets import Options, Store, compose_pages
from silkrein.schematic.authoring.block_sheets.circuit import without_paths

from ..authoring.decoupling import KEY as PAIRS
from ..authoring.decoupling import paired
from .check import report
from .division import DivisionError, divided_spec, load, repaired_division
from .files import put_in_place, sheets_before

EFFORTS = ("full", "preview")
_LISTED = 20


def compose_sheets(
    spec_path,
    out_dir,
    project_name: str,
    *,
    sheets: Sequence[str] | None = None,
    effort: str = "full",
    jobs: int | None = None,
    render: bool = True,
) -> dict:
    """Draw the project of the spec file into ``out_dir``. ``ok``: every part is drawn and KiCad's
    netlist is the spec's. See the ``compose_sheets`` tool for the rest of the answer."""
    try:
        _known(effort)
        spec, parsed, said = load(spec_path)
        division, circuit = repaired_division(spec, parsed)
        only = _asked(sheets, division)
    except DivisionError as e:
        return {"ok": False, "errors": e.errors, "next": "correct these, then call again; nothing "
                "was drawn"}  # fmt: skip
    out = Path(out_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    checked = report(division, circuit, said, spec.get("annotations") or ())
    # #1305: worked out from the blocks as they are drawn, as the board of `spec_as_drawn` has it
    pairs, unread = paired(divided_spec(spec, division))
    shared = {k: v for k, v in pairs.items() if k == PAIRS}
    with tempfile.TemporaryDirectory(prefix="silkrein_sheets_") as td:
        made = Path(td)
        got = compose_pages(
            {k: v for k, v in spec.items() if k not in ("clusters", "sheets")} | shared,
            division, made,
            project=project_name,
            options=Options(effort=effort, jobs=jobs, only=only,
                            kept=sheets_before(out, project_name)),
            store=Store(out / f"{project_name}.kicad_mcp.blocks"),
        )  # fmt: skip
        netlist = _netlist(made / f"{project_name}.kicad_sch", got)
        erc = _erc(made / f"{project_name}.kicad_sch", Path(td).with_suffix(".erc.json"))
        there = sorted({got["further_sheets"].get(s["name"], s["name"]) for s in got["sheets"]})
        placed = put_in_place(made, out, project_name, there, wrong=not netlist.get("ok"))
    adjusted = out / f"{project_name}.sheets.json"
    drawn = divided_spec(spec, division)
    adjusted.write_text(json.dumps(drawn, indent=1, ensure_ascii=False), encoding="utf-8")
    shown = zip(drawn["nets"], without_paths(drawn)["nets"], strict=True)
    shorter = {a["name"]: b["name"] for a, b in shown if a["name"] != b["name"]}
    root = out / f"{project_name}.kicad_sch"
    missing = got["parts_not_drawn"]
    return {
        "ok": bool(netlist.get("ok")) and not missing,
        "root": str(root),
        "spec_as_drawn": str(adjusted),
        "sheets": _sheets(got, {s["name"] for s in division["sheets"]}, root if render else None),
        "parts": got["parts"],
        "parts_not_drawn": missing[:_LISTED] + ([f"and {len(missing) - _LISTED} more"]
                                                if len(missing) > _LISTED else []),
        "netlist": netlist,
        "erc": erc,
        "warnings": [*checked["warnings"],
                     *({"code": "decoupling_not_read", "message": w, "about": []} for w in unread),
                     *_unverified(netlist), *_file_warnings(placed)],
        "moves": checked["moves"],
        "moves_count": checked["moves_count"],
        "names_on_pages": dict(list(shorter.items())[:_LISTED]),
        "names_on_pages_count": len(shorter),
        "seconds": got["seconds"],
        "next": _next(got, netlist, erc),
    }  # fmt: skip


def _known(effort: str) -> None:
    if effort not in EFFORTS:
        raise DivisionError([{"code": "effort", "message": f"effort is one of {EFFORTS}"}])


def _asked(sheets, division) -> tuple[str, ...]:
    known = [s["name"] for s in division["sheets"]]
    if stray := sorted(set(sheets or ()) - set(known)):
        raise DivisionError(
            [{"code": "sheet", "message": f"no sheet {stray}; the spec has {known}"}]
        )
    return tuple(sheets or ())


# --- what KiCad says
def _netlist(root: Path, got: dict) -> dict:
    """The comparison of the nets, without the parts that are missing already."""
    gone = set(got["parts_not_drawn"])
    nets = [(n, [x for x in nodes if x[0] not in gone]) for n, nodes in got["nets"]]
    return check_netlist_partition(root, [n for n in nets if n[1]])


def _erc(root: Path, to: Path) -> dict:
    try:
        ran = KiCadCli().erc(root, to)
    except (FileNotFoundError, RuntimeError) as e:
        return {"checked": False, "reason": str(e)}
    if not ran.ok or ran.report is None:
        return {
            "checked": False,
            "reason": (ran.stderr or ran.stdout or "no report").strip()[-300:],
        }
    to.unlink(missing_ok=True)
    found = [
        (
            v["severity"],
            v["type"],
            s.get("path"),
            v.get("description"),
            [i.get("description") for i in v.get("items") or ()],
        )
        for s in ran.report.get("sheets") or ()
        for v in s.get("violations") or ()
    ]
    kinds = collections.Counter((severity, kind) for severity, kind, *_ in found)
    said = [(severity == "error", f"{path} {kind}: {text}: {'; '.join(map(str, items))}")
            for severity, kind, path, text, items in found]  # fmt: skip
    errors, warned = ([text for e, text in said if e is bad] for bad in (True, False))
    return {
        "checked": True, "errors": len(errors), "error_list": errors[:_LISTED],
        "warnings": {k: n for (s, k), n in sorted(kinds.items()) if s != "error"},
        "warning_list": warned[:_LISTED],
    }  # fmt: skip


# --- the answer
def _sheets(got: dict, names, root: Path | None) -> list[dict]:
    """A row for the top page and for every sheet, with its picture and its blocks. ``part_of``: the
    sheet of the spec, one of ``names``, that did not fit on one page."""
    rows = [{"name": "(top page)", "file": got["root"]["file"], "paper": got["root"]["paper"],
             "joined_by": got["root"]["joined_by"]}]  # fmt: skip
    for s in got["sheets"]:
        blocks = [_block(b) for b in got["blocks"] if b["sheet"] == s["name"]]
        asked = re.sub(r"_p\d+$", "", s["name"])
        part = {"part_of": asked} if s["name"] not in names and asked in names else {}
        rows.append({**s, **part, "blocks": blocks})
    if root is not None:
        try:
            pages = rendering.render_schematic(root, root.with_suffix(".png"), dpi=110)
        except (rendering.RenderError, RuntimeError, FileNotFoundError) as e:
            pages = {"reason": str(e)}
        shown = pages.get("pages") or ()
        at = {"(top page)": 1} | got["root"]["pages"]  # the top page may order them otherwise
        for row in rows:
            if at[row["name"]] <= len(shown):
                row["png"] = str(shown[at[row["name"]] - 1])
        if "pages" not in pages:
            rows[0]["not_rendered"] = str(pages.get("reason"))
    return rows


def _block(b: dict) -> dict:
    """One line about a block: how it was drawn, and what is still wrong with it."""
    row = {"title": b["block"], "result": b["result"]}
    if b["result"] != "drawn":
        return {**row, "why": b.get("why") or ""}
    if b.get("reused"):
        row["reused"] = True
    if b.get("cut_short"):
        row["cut_short"] = b["cut_short"]
    # a ground or supply symbol close to a text counts as one on it, also where nothing touches
    flaws = {k: v for k, v in b["faults"].items() if v and k != "glyph_on_text"}
    if flaws:
        row["flaws"] = flaws
    for k in ("texts", "symbols_replaced", "rules_missed", "titles_not_drawn"):
        if b.get(k):
            row[k] = b[k][:5] + ([f"and {len(b[k]) - 5} more"] if len(b[k]) > 5 else [])
    return row


def _unverified(netlist: dict) -> list[dict]:
    count = netlist.get("unverified_pins")
    if not count:
        return []
    return [
        {
            "code": "unverified_pins",
            "message": "the spec wires pins that KiCad's netlist does not have, and ok says "
            "nothing about them: does the symbol have these pin numbers?",
            "about": [f"{count} pins"],
        }
    ]


def _file_warnings(placed: dict) -> list[dict]:
    told = (
        (
            "backed_up",
            "copies of files changed by hand, or whose new nets are wrong or could not be compared",
        ),
        ("left_over", "sheets of an earlier call that are no longer part of the project"),
    )
    return [{"code": k, "message": text, "about": placed[k]} for k, text in told if placed[k]]


def _next(got, netlist, erc) -> str:
    """What to do about the first of these that is so. A short comes before all; a net in two parts
    may lack only the port on a block that is not drawn."""
    results = {b["result"] for b in got["blocks"]}
    wrong = (
        "do not use this schematic: its nets are not the spec's, or could not be compared; "
        "warnings name the copies of an earlier one"
    )
    todo = (
        (netlist.get("merged"), wrong),
        (
            results - {"drawn", "not asked for"},
            (
                "divide the blocks that were not drawn into smaller ones (clusters), then call "
                "again; the others are kept"
            ),
        ),
        (
            "not asked for" in results,
            "look at the sheets, then call without 'sheets' for the whole project",
        ),
        (not netlist.get("ok"), wrong),
        (
            not erc.get("checked"),
            "ERC did not run (erc.reason): have it run before you rely on the circuit",
        ),
        (erc.get("errors"), "read erc.error_list and correct the circuit in the spec"),
    )
    look = "look at every page once; change the division only where a page reads badly"
    return next((text for so, text in todo if so), look)
