"""#857 — every check keeps finding the faults it found, and keeps quiet on a clean design.

The table is ``_planted_table.py``; how to add a row is at its top. A red row here says which
word to write there, if the change is meant.
"""
from __future__ import annotations

import asyncio
import functools
import json
import re
import shutil
import tempfile
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

import pytest
from silkrein.server.command import verdict as command_verdict

import kicad_mcp  # noqa: F401
from tests import _planted_boards as boards
from tests import _planted_table as table
from tests._planted_circuits import CIRCUITS, Circuit, clean
from tests._planted_table import FALSE_ALARM, FINDINGS, MISSED, NOT_ASSESSED, REFUSED, Row

pytestmark = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")

RUNS = [pytest.param(row, neutral, id=row.id + (" [neutral names]" if neutral else ""))
        for row in table.ROWS for neutral in ((False, True) if row.design in CIRCUITS
                                              else (False,))]


# --- running a check --------------------------------------------------------------------------

def _call(tool: str, args: dict) -> dict:
    """The tool through the MCP boundary, as a client gets it."""
    from silkrein.server import server  # noqa: F401 - registers the tools
    from silkrein.server.mcp_app import mcp
    got = asyncio.run(mcp.call_tool(tool, args))
    blocks = got[0] if isinstance(got, tuple) else got
    return json.loads("".join(getattr(b, "text", "") for b in blocks))


def _neutral(design: str) -> dict[str, str]:
    return {net: f"N{i}" for i, net in enumerate(clean(design).nets, 1)}


def _names(row: Row, neutral: bool) -> dict[str, str]:
    """Each net of the row's design -> what it is called in this run."""
    if row.design not in CIRCUITS:
        return {}
    names = _neutral(row.design) if neutral else dict(row.names)
    if neutral and row.plant:           # a net that only the fault has
        planted = clean(row.design)
        row.plant(planted)
        names |= {n: f"N{len(names) + i}" for i, n in enumerate(
            (n for n in planted.nets if n not in names), 1)}
    return names


def _circuit(row: Row, names: dict[str, str], planted: bool) -> Circuit:
    circuit = clean(row.design)
    if planted and row.plant:
        row.plant(circuit)
    circuit.tidy().respell(names)
    return circuit


def _filled(value: Any, files: dict[str, Any], names: dict[str, str]) -> Any:
    """The arguments of a row with the files and the net names of this run."""
    if isinstance(value, dict):
        return {names.get(k, k): _filled(v, files, names) for k, v in value.items()}
    if isinstance(value, list):
        return [_filled(v, files, names) for v in value]
    return files.get(value, names.get(value, value)) if isinstance(value, str) else value


def _run(row: Row, neutral: bool, *, planted: bool) -> dict:
    with tempfile.TemporaryDirectory(prefix="planted_") as tmp:
        folder = Path(tmp) / "p"
        names = _names(row, neutral)
        files: dict[str, Any] = {"$dir": str(folder), "$out": str(Path(tmp) / "out"),
                                 "$fab": str(folder / "fab")}
        if row.design in CIRCUITS:
            circuit = _circuit(row, names, planted)
            files |= {"$sch": str(circuit.write(folder)), "$spec": circuit.spec()}
        else:
            boards.BOARDS[row.design](folder)
            if planted and row.plant:
                row.plant(folder)
            pcb = boards.pcb_of(folder)
            files |= {"$pcb": str(pcb), "$sch": str(pcb.with_suffix(".kicad_sch"))}
        args = {**row.args, **(row.spoil if planted else {})}
        return _call(row.tool, _filled(args, files, names))


@functools.cache
def _clean_result(key: str) -> dict:
    row, neutral = _CLEAN_CALLS[key]
    return _run(row, neutral, planted=False)


_CLEAN_CALLS: dict[str, tuple[Row, bool]] = {}


def _clean(row: Row, neutral: bool) -> dict:
    """What the check says about the design without the fault; asked once per call."""
    key = json.dumps([row.design, row.tool, row.args, row.names if not neutral else None,
                      neutral], sort_keys=True)
    _CLEAN_CALLS.setdefault(key, (row, neutral))
    return _clean_result(key)


# --- reading its answer -------------------------------------------------------------------------

def _entries(result: Any, at: str) -> Iterator[Any]:
    """What stands at ``at``, lists taken apart."""
    if isinstance(result, list):
        for item in result:
            yield from _entries(item, at)
    elif at == "*":
        for key, value in result.items() if isinstance(result, dict) else ():
            yield from _entries(value, "" if key in COMPLAINT_LISTS else "*")
    elif at:
        key, _, rest = at.partition(".")
        if isinstance(result, dict) and key in result:
            yield from _entries(result[key], rest)
    elif result:
        yield result


def _is_there(result: Any, at: str) -> bool:
    """Whether the result has the field at all; a list with nothing in it counts."""
    key, _, rest = at.partition(".")
    if isinstance(result, list):
        return not result or any(_is_there(item, at) for item in result)
    return at in ("", "*") or (isinstance(result, dict) and key in result
                               and _is_there(result[key], rest))


COMPLAINT_LISTS = {"findings", "violations", "warnings", "critical", "errors", "contention"}
#: What KiCad says of any sheet that has no library table beside it.
NO_LIBRARY_TABLE = {"footprint_link_issues", "lib_symbol_issues", "lib_symbol_mismatch"}


def _is_complaint(entry: Any) -> bool:
    """Whether an entry says that something is wrong: a net or a row graded as good does not,
    nor does a note."""
    if not isinstance(entry, dict):
        return True
    graded = [entry[k] for k in ("within_budget", "within_tolerance", "continuous", "matched",
                                 "ok") if k in entry]
    if graded:
        return False in graded
    return (entry.get("status") not in ("ok", "pass", "partly_assessed", "not_assessed", "failed")
            and entry.get("severity") != "info" and entry.get("type") not in NO_LIBRARY_TABLE)


def _complaints(result: dict, at: str) -> list[Any]:
    return [e for e in _entries(result, at) if _is_complaint(e)]


def _matches(entries: Iterable[Any], says: str, names: dict[str, str]) -> bool:
    for net in sorted(names, key=len, reverse=True):
        says = re.sub(rf"(?<![\w+]){re.escape(re.escape(net))}(?!\w)",
                      lambda _, new=names[net]: re.escape(new), says)
    return any(all(re.search(part, text) for part in says.split(" & "))
               for text in (json.dumps(e, ensure_ascii=False) for e in entries))


def _refusal(result: dict, tool: str) -> str | None:
    word, why, _ = command_verdict.judge(tool, result)
    return why if word == "REFUSED" else None


def verdict(row: Row, neutral: bool = False) -> tuple[str, dict]:
    """The row's word as the check earns it now, and the check's whole answer."""
    got, names = _run(row, neutral, planted=True), _names(row, neutral)
    refused = _refusal(got, row.tool)
    if refused is not None:
        return (REFUSED if re.search(row.says, refused) else MISSED), got
    if row.expect != REFUSED and _matches(_complaints(got, row.at), row.says, names):
        before = _complaints(_clean(row, neutral), row.at)
        return (FALSE_ALARM if _matches(before, row.says, names) else FINDINGS), got
    where, says = row.gap
    if where and _matches(_entries(got, where), says, names):
        return NOT_ASSESSED, got
    return MISSED, got


def _expected(row: Row, neutral: bool) -> str:
    return (row.neutral or row.expect) if neutral else row.expect


def problem(row: Row, neutral: bool, now: str, got: dict) -> str | None:
    """What to tell whoever moved a row, or None."""
    want = _expected(row, neutral)
    if now == want:
        return None
    column = "neutral" if neutral else "expect"
    if now == MISSED or want in (FINDINGS, REFUSED):
        head = f"{row.tool} no longer says {want!r} for this fault: it is {now!r} now."
        todo = "Repair the check. Only if the change is meant, "
    else:
        head = f"{row.tool} says {now!r} for this fault now; the table has {want!r}."
        todo = "If that is the improvement you made, "
    said = json.dumps(_complaints(got, row.at), ensure_ascii=False)[:600]
    return (f"{row.fault}: {head}\n{todo}write {column}={now!r} in the row in "
            f"tests/_planted_table.py.\nLooked for {row.says!r} at {row.at or 'the refusal'!r}; "
            f"found there: {said}")


# --- the table ----------------------------------------------------------------------------------

@pytest.mark.parametrize(("row", "neutral"), RUNS)
def test_a_planted_fault_gets_the_verdict_in_the_table(row, neutral):
    now, got = verdict(row, neutral)
    said = problem(row, neutral, now, got)
    assert said is None, said
    assert now != MISSED or _refusal(got, row.tool) is not None or _is_there(got, row.at), (
        f"{row.tool} has no {row.at!r}: this row would call anything a miss")


CLEAN = {(r.design, r.tool, r.at, json.dumps([r.args, r.names if not n else {}]), n): (r, n)
         for r in table.ROWS for n in ((False, True) if r.design in CIRCUITS else (False,))}


@pytest.mark.parametrize(("row", "neutral"), [
    pytest.param(*case, id=f"{case[0].design} {'neutral ' * case[1]}{case[0].tool} {i}")
    for i, case in enumerate(CLEAN.values())])
def test_the_check_is_quiet_on_the_clean_design(row, neutral):
    """Else a check that always complains would pass the table."""
    got = _clean(row, neutral)
    assert _refusal(got, row.tool) is None
    if not row.at:                      # the fault is in the call; that it is taken is enough
        return
    found = [json.dumps(e, ensure_ascii=False) for e in _complaints(got, row.at)]
    known = table.ON_CLEAN.get((row.design, row.tool, row.at, neutral))
    if known is None:
        assert not found, f"{row.tool} on the clean {row.design}: {found}"
    else:
        assert len(found) == 1 and _matches(_complaints(got, row.at), known[0], {}), (
            f"ON_CLEAN has {known} for {row.tool} on {row.design}; it says {found}")


# --- the table itself -----------------------------------------------------------------------------

@pytest.mark.parametrize("row", [r for r in table.ROWS if r.plant], ids=lambda r: r.id)
def test_a_plant_changes_what_it_says_and_nothing_else(row, tmp_path):
    """A plant that changes two things proves nothing about either."""
    if row.design in CIRCUITS:
        before, after = clean(row.design).state(), _circuit(row, {}, planted=True).state()
        got = {ref for ref in before.keys() | after.keys() if before.get(ref) != after.get(ref)}
    else:
        for name in ("clean", "planted"):
            boards.BOARDS[row.design](tmp_path / name)
        row.plant(tmp_path / "planted")
        got = boards.changed(tmp_path / "clean", tmp_path / "planted")
    assert got == set(row.touches)


def test_the_table_is_filled_in():
    ids = [r.id for r in table.ROWS]
    assert len(ids) == len(set(ids))
    for row in table.ROWS:
        words = {row.expect, row.neutral or row.expect}
        assert words <= {FINDINGS, NOT_ASSESSED, REFUSED, FALSE_ALARM, MISSED}, row.id
        assert bool(row.issue) == bool(words & {MISSED, FALSE_ALARM}), (
            f"{row.id}: a miss or a false alarm names its issue, and nothing else does")
        assert row.plant or row.spoil, f"{row.id}: no fault"
        assert not row.neutral or row.design in CIRCUITS, f"{row.id}: a board has no neutral run"
        assert NOT_ASSESSED not in words or row.gap[0], f"{row.id}: say where the gap is named"


#: Issues that rows once cited and that are closed (#1290). When one closes with its fault still
#: passing, move its rows to an open issue and add it here.
CLOSED = {"#857", "#868"}


def test_no_row_cites_a_closed_issue():
    """A fault that passes is open work: a reader of the row has to find it in an open issue."""
    assert not [r.id for r in table.ROWS if r.issue in CLOSED]


#: The high-severity findings of the review, less B-01 (the command line, held by
#: test_command_line_875.py) and B-07 (a tool that was missing, not a fault that passed).
HIGH = {"B-02", "B-09", *(f"SCH-{i:02}" for i in range(1, 12)), "AN-01", "AN-02", "AN-03", "AN-05",
        "AN-06", "AN-08", "AN-09", "AN-10", "AN-11", "AN-12", "AN-14",
        *(f"BF-{i:02}" for i in range(1, 8))}


def test_every_high_severity_finding_of_the_review_has_a_row():
    assert not HIGH - {r.review for r in table.ROWS}


# --- the table notices --------------------------------------------------------------------------

def _row(fault: str, tool: str) -> Row:
    return next(r for r in table.ROWS if (r.fault, r.tool) == (fault, tool))


def test_a_check_that_stops_finding_its_fault_turns_its_row_red(monkeypatch):
    """The shown case: the strap check, broken so that it finds nothing."""
    from silkrein.server.tools import analysis
    row = _row("BOOT0 pulled high", "check_strap_conflicts_tool")
    now, got = verdict(row)
    assert (now, problem(row, False, now, got)) == (FINDINGS, None)
    whole = analysis.check_strap_conflicts
    monkeypatch.setattr(analysis, "check_strap_conflicts", lambda *a, **k: {
        **whole(*a, **k), "violations": [], "violation_count": 0})
    now, got = verdict(row)
    assert now == MISSED
    said = problem(row, False, now, got)
    assert "no longer says 'findings'" in said and "Repair the check" in said


def test_a_check_that_always_complains_catches_nothing(monkeypatch):
    row = _row("BOOT0 pulled high", "check_strap_conflicts_tool")
    _, got = verdict(row)
    monkeypatch.setattr(f"{__name__}._call", lambda *_: got)
    monkeypatch.setattr(f"{__name__}._clean", lambda *_: got)
    now, _ = verdict(row)
    assert now == FALSE_ALARM and problem(row, False, now, got)


def test_a_miss_that_is_caught_now_asks_for_its_row(monkeypatch):
    row = _row("inductor of 22 mH for 2.2 uH", "enhanced_erc_report")
    assert row.expect == MISSED
    found = {"ok": True, "findings": [{"severity": "warning", "refs": ["L1"], "message": "new"}]}
    monkeypatch.setattr(f"{__name__}._call", lambda *_: found)
    monkeypatch.setattr(f"{__name__}._clean", lambda *_: {"ok": True, "findings": []})
    now, got = verdict(row)
    assert now == FINDINGS
    assert "write expect='findings'" in problem(row, False, now, got)


# --- a design with nothing in it ----------------------------------------------------------------

#: Reads a design file and needs nothing else, but routes or moves things.
_WORKS_ON_IT = re.compile(r"^(auto|cooperative_|diagnose_)?rout")
_FILE_ARGUMENTS = {"pcb_path", "pcb", "project_path", "sch_path", "directory", "spec"}


def _checks_of_a_file() -> list[tuple[str, list[str]]]:
    """Every tool in the registry that passes a verdict on a design file alone."""
    from silkrein.server import server  # noqa: F401 - registers the tools
    from silkrein.server.mcp_app import mcp
    out = []
    for tool in asyncio.run(mcp.list_tools()):
        needs = tool.inputSchema.get("required", [])
        if needs and set(needs) <= _FILE_ARGUMENTS and not _WORKS_ON_IT.match(tool.name) and (
                not command_verdict.only_does(tool.name)):
            out.append((tool.name, needs))
    return out


@pytest.mark.parametrize(("tool", "needs"), _checks_of_a_file(), ids=str)
def test_no_check_calls_an_empty_design_clean(tool, needs, tmp_path):
    empty = clean("esp")
    empty.parts, empty.nets = {}, {}
    sch = empty.write(tmp_path / "p")
    boards.empty(tmp_path / "b")
    pcb = shutil.copy(boards.pcb_of(tmp_path / "b"), sch.with_suffix(".kicad_pcb"))
    files = {"pcb": str(pcb), "pcb_path": str(pcb), "sch_path": str(sch), "project_path": str(sch),
             "directory": str(sch.parent), "spec": empty.spec()}
    word, why, code = command_verdict.judge(tool, _call(tool, {n: files[n] for n in needs}))
    if tool in table.CLEAN_WITH_NOTHING:
        assert code == command_verdict.CLEAN, (
            f"{tool} says {word} now: take it out of CLEAN_WITH_NOTHING")
    else:
        assert code != command_verdict.CLEAN, f"{tool} judged nothing and says {word}: {why}"
