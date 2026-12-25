"""#471 — the design-record index: what a project's records are, and whether they agree.

A project's intent lives in several files, each owned by the tool that writes it: the
circuit spec, ``.constraints.json``, the requirements trace, the schematic, the rules in
``.kicad_pro`` / ``.kicad_dru``, the fab profile, the lock. Its results (the last build,
ERC, DRC, route, fab package) say nothing about which of those they were computed from.
This module keeps pointers and hashes to all of them, never their content, in one
directory beside the project::

    <project>.kicad_mcp.records/
        index/<record>.json      one entry per record   (kicad_mcp.design_record/1)
        changes/<id>.json        one file per change    (kicad_mcp.design_change/1)

**One entry per file, no lock.** Several agents work on one project at once. Two tools
that update two records write two files, so neither can lose the other's write, on one
machine or across two git branches; a single index file would need a lock, which a merge
does not honour. Each file is written whole to a private temporary name and moved into
place, so a reader never sees half of one. Two writers of the SAME record leave the
last one's entry, complete.

**Who writes what.** An entry is rewritten only by the tool that wrote the record, or by
``record_design_change``, where somebody says why it changed. ``changes/`` is
append-only: nothing here edits or deletes a file in it.

The format, field by field, is in ``design/design_record_index_471.md``.
"""
from __future__ import annotations

import contextlib
import glob
import json
import os
import re
import secrets
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple

from silkrein.analysis.traceability import design_inputs, model
from silkrein.core.constraints import CONSTRAINTS_SUFFIX

ENTRY_SCHEMA = "kicad_mcp.design_record/1"
CHANGE_SCHEMA = "kicad_mcp.design_change/1"
DIR_SUFFIX = ".kicad_mcp.records"

INTENT = "intent"
RESULT = "result"


class Known(NamedTuple):
    """A record this repository's tools write: its kind, the file it is by convention
    (``<project><suffix>``; None = no conventional file) and what its hash is of.
    ``expected``: a result every project is to have, so the checker names it when it was
    never recorded. ``slots``: the suffix of a record of which there are several,
    ``<record>.<slot>``, each a file of its own that says it exists by lying there."""
    kind: str
    suffix: str | None
    hash_of: str = "bytes"
    expected: bool = False
    slots: str | None = None


#: ``bytes``: the file. ``canonical_json``: the parsed JSON, so a spec passed as a dict and
#: the same spec in a file hash alike. ``grading_settings``: the part of a ``.kicad_pro``
#: ERC and DRC read (KiCad rewrites the rest on open). ``fab_profile``: the catalog's
#: floors for the named profile, so a changed floor shows.
KNOWN: dict[str, Known] = {
    "spec": Known(INTENT, None, "canonical_json"),
    "constraints": Known(INTENT, CONSTRAINTS_SUFFIX),
    "requirements_trace": Known(INTENT, ".trace.json"),
    "schematic": Known(INTENT, ".kicad_sch"),
    "project_rules": Known(INTENT, ".kicad_pro", "grading_settings"),
    "custom_rules": Known(INTENT, ".kicad_dru"),
    "fab_profile": Known(INTENT, None, "fab_profile"),
    "lock": Known(INTENT, ".kicad_mcp.lock.json"),
    "part_selection": Known(INTENT, None, slots=".part_selection.{}.json"),     # #597
    "build": Known(RESULT, ".build_result.json", expected=True),
    "erc": Known(RESULT, ".erc.json", expected=True),
    "drc": Known(RESULT, ".drc.json", expected=True),
    "placement_plan": Known(RESULT, ".placement.json"),
    "route": Known(RESULT, None),
    "design_review": Known(RESULT, None),
    "antenna_verdict": Known(RESULT, ".antenna_verdict.json"),
    "fab_package": Known(RESULT, None),
    "pin_map": Known(RESULT, None),        # pin_map.<format>, one per exported format
}
_HASHES = frozenset({"bytes", "canonical_json", "grading_settings", "fab_profile"})
_NAME = re.compile(r"[a-z][a-z0-9_]*(\.[A-Za-z0-9_.-]+)?")
_SLOT = re.compile(r"[A-Za-z0-9_-]+")


def known(record: str) -> Known:
    """What ``record`` is. ``lock.<sheet>`` is a ``lock``, ``custom_rules.<board>`` a
    ``custom_rules``, ``pin_map.<format>`` a ``pin_map``; a name not in :data:`KNOWN`
    is an intent file hashed by its bytes."""
    return KNOWN.get(record.partition(".")[0], Known(INTENT, None))


@dataclass(frozen=True)
class Project:
    """A project's directory and stem: all the index is named after."""
    home: Path
    stem: str

    @property
    def root(self) -> Path:
        return self.home / f"{self.stem}{DIR_SUFFIX}"

    @property
    def index(self) -> Path:
        return self.root / "index"

    @property
    def changes(self) -> Path:
        return self.root / "changes"

    def conventional(self, record: str) -> Path | None:
        name, _, slot = record.partition(".")
        what = KNOWN.get(name)
        if what is None:
            return None
        suffix = what.slots and what.slots.format(slot) if slot else what.suffix
        return self.home / f"{self.stem}{suffix}" if suffix else None

    def slotted(self) -> list[str]:
        """The records with a slot (``part_selection.U3``) whose files lie here."""
        out = []
        for name, what in KNOWN.items():
            if what.slots:
                start, end = f"{self.stem}{what.slots}".split("{}")
                slots = (f.name[len(start):-len(end)]
                         for f in self.home.glob(f"{glob.escape(start)}*{end}"))
                out += [f"{name}.{slot}" for slot in slots if _SLOT.fullmatch(slot)]
        return sorted(out)

    def stored(self, path: Path | str) -> str:
        """``path`` as an entry stores it: relative to the project directory when under it."""
        return model.stored_path(Path(path), self.home)

    def resolve(self, stored: str) -> Path:
        return model.resolve_path(stored, self.home)


def project_of(path: Path | str) -> Project:
    """The project ``path`` (``.kicad_pro`` / ``.kicad_sch`` / ``.kicad_pcb``) belongs to.
    A routed copy with no index of its own belongs to the project it was routed from."""
    from silkrein.core.schematic import origin_schematic
    p = Path(path)
    own = Project(p.parent, p.stem)
    if own.index.is_dir() or p.suffix not in (".kicad_pro", ".kicad_pcb"):
        return own
    sch = origin_schematic(p)
    origin = Project(Path(sch).parent, Path(sch).stem) if sch else own
    return origin if origin.index.is_dir() else own


# --- hashes -------------------------------------------------------------------

def spec_sha256(spec: Any) -> str:
    return model.sha256_json(spec)


def fab_profile_sha256(key: str) -> str:
    """Hash of the catalog's data for ``key``; ``ValueError`` when it is not in it.
    Where and when a figure was read is left out: reading a page again and finding
    the same value changes no board."""
    from silkrein.core.authoring.board_spec import list_fab_profiles
    return model.sha256_json([{k: v for k, v in row.items() if k != "figures"}
                              for row in list_fab_profiles(key)])


def _file_sha256(path: Path, hash_of: str) -> str | None:
    """``path``'s hash, or None when there is no such file."""
    if not path.is_file():
        return None
    if hash_of == "canonical_json":
        with contextlib.suppress(ValueError):
            return spec_sha256(json.loads(path.read_text(encoding="utf-8")))
        # not JSON (any more): its bytes, which match no canonical hash
    return design_inputs.file_row(path, path.parent)["sha256"]


def current_sha256(project: Project, record: str, entry: dict | None) -> str | None:
    """The record's hash now: of its file, of the catalog, or, for a record that is
    in no file, what its entry says. None = it does not exist."""
    if entry is None:
        path = project.conventional(record)
        return _file_sha256(path, known(record).hash_of) if path else None
    if entry["hash_of"] == "fab_profile":
        with contextlib.suppress(ValueError):
            return fab_profile_sha256(entry["value"]) if entry.get("value") else None
        return None
    if entry["path"] is None:
        return entry["sha256"]
    return _file_sha256(project.resolve(entry["path"]), entry["hash_of"])


# --- files --------------------------------------------------------------------

def _write_json(path: Path, doc: dict) -> None:
    """Write ``doc`` whole: a temporary name no other writer has, then a rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    try:
        tmp.write_text(json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n",
                       encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _text_or_none(value: Any) -> bool:
    return value is None or isinstance(value, str)


def _bad_entry(doc: Any, record: str) -> str | None:
    """Why ``doc`` is not a usable entry for ``record``, or None."""
    if not isinstance(doc, dict) or doc.get("schema") != ENTRY_SCHEMA:
        return f"not a {ENTRY_SCHEMA} document"
    if doc.get("record") != record:
        return f"names the record {doc.get('record')!r}, not its file's {record!r}"
    if not all(k in doc and _text_or_none(doc[k]) for k in ("path", "sha256")):
        return "path and sha256 must each be a string or null"
    if doc.get("hash_of") not in _HASHES or doc.get("kind") not in (INTENT, RESULT):
        return "unknown hash_of or kind"
    if not _text_or_none(doc.get("value")):
        return "value must be a string or null"
    return _bad_basis(doc.get("computed_from", {}))


def _bad_basis(basis: Any) -> str | None:
    if not isinstance(basis, dict) or not isinstance(basis.get("records", {}), dict):
        return "computed_from is malformed"
    design = basis.get("design")
    if design is None:
        return None
    rows = design.get("files") if isinstance(design, dict) else None
    good = (isinstance(rows, list) and isinstance(design.get("roots"), list)
            and all(isinstance(r, str) for r in design["roots"])
            and all(isinstance(r, dict) and isinstance(r.get("path"), str)
                    and isinstance(r.get("sha256"), str) for r in rows))
    return None if good else "computed_from.design is malformed"


def _bad_change(doc: Any, change_id: str) -> str | None:
    if not isinstance(doc, dict) or doc.get("schema") != CHANGE_SCHEMA:
        return f"not a {CHANGE_SCHEMA} document"
    if doc.get("id") != change_id:
        return f"carries the id {doc.get('id')!r}, not its file's"
    rows, covers = doc.get("records"), doc.get("covers")
    good = (isinstance(rows, list) and isinstance(covers, list)
            and all(isinstance(r, dict) and isinstance(r.get("record"), str)
                    and {"path", "before", "after"} <= set(r) for r in rows))
    return None if good else "records or covers is malformed"


def _read_dir(folder: Path, bad) -> tuple[dict[str, dict], list[dict]]:
    """``({file stem: document}, problems)`` of one directory, sorted by name. A file
    that cannot be used is a problem, never a reason not to read the others."""
    docs: dict[str, dict] = {}
    problems: list[dict] = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        if path.name.startswith("."):
            continue
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            why = bad(doc, path.stem)
        except (OSError, ValueError) as exc:
            why = f"unreadable: {exc}"
        if why:
            problems.append({"file": f"{folder.name}/{path.name}", "problem": why})
        else:
            docs[path.stem] = doc
    return docs, problems


def read_index(project: Project) -> tuple[dict[str, dict], list[dict]]:
    return _read_dir(project.index, _bad_entry)


def read_changes(project: Project) -> tuple[dict[str, dict], list[dict]]:
    return _read_dir(project.changes, _bad_change)


# --- writing ------------------------------------------------------------------

def entry(project: Project, record: str, *, path: Path | str | None, written_by: str,
          sha256: str | None = None, **extra: Any) -> dict:
    """A new entry for ``record``. ``sha256`` defaults to the file's hash now; give it
    when what was USED is known better than what is on disk (a spec). ``extra``:
    ``value``, ``outcome``, ``computed_from``."""
    if not _NAME.fullmatch(record):
        msg = f"record name {record!r}: use lower case letters, digits and _ (then .<part>)"
        raise ValueError(msg)
    what = known(record)
    if sha256 is None and path is not None:
        sha256 = _file_sha256(Path(path), what.hash_of)
    return {"schema": ENTRY_SCHEMA, "record": record, "kind": what.kind,
            "path": project.stored(path) if path is not None else None,
            "hash_of": what.hash_of, "sha256": sha256, "written_by": written_by,
            "recorded_at": model.now(), **extra}


def put_entry(project: Project, new: dict) -> bool:
    """Write one entry, touching no other. False when the index already says the same:
    the entry then keeps the time and the tool that first said it."""
    path = project.index / f"{new['record']}.json"
    old = _read_one(path, new["record"])
    ignore = {"recorded_at", "written_by"} if new["kind"] == INTENT else set()
    if old and {k: v for k, v in old.items() if k not in ignore} == {
            k: v for k, v in new.items() if k not in ignore}:
        return False
    _write_json(path, new)
    return True


def _read_one(path: Path, record: str) -> dict | None:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return None if _bad_entry(doc, record) else doc


def add_change(project: Project, *, tool: str, request: str | None, records: list[dict],
               covers: Iterable[str] = (), checks: Iterable[dict] = ()) -> str:
    """Append one change record; returns its id. The id is the UTC time and 8 random
    bytes, so parallel writers take different names and a listing is in time order."""
    stamp = datetime.now(timezone.utc)
    change_id = f"{stamp:%Y%m%dT%H%M%S%fZ}-{secrets.token_hex(8)}"
    _write_json(project.changes / f"{change_id}.json", {
        "schema": CHANGE_SCHEMA, "id": change_id, "at": stamp.isoformat(timespec="seconds"),
        "tool": tool, "request": request, "records": records, "covers": list(covers),
        "checks": list(checks)})
    return change_id


def snapshot(project: Project) -> dict[str, dict]:
    """Every record before a tool runs: ``{record: {indexed, on_disk}}`` hashes."""
    entries, _problems = read_index(project)
    return {name: {"indexed": (entries.get(name) or {}).get("sha256"),
                   "on_disk": current_sha256(project, name, entries.get(name))}
            for name in sorted({*KNOWN, *entries, *project.slotted()})}


def _change_row(new: dict, was: dict | None) -> dict | None:
    """The change row for ``new``, or None when it says nothing new. ``before`` is what
    the index said (the file, when it said nothing); a file that differed from the
    index before the tool ran was edited unannounced, and ``on_disk_before`` keeps its
    hash."""
    was = was or {"indexed": None, "on_disk": None}
    before = was["indexed"] or was["on_disk"]
    row = {"record": new["record"], "path": new["path"], "before": before,
           "after": new["sha256"]}
    if was["on_disk"] != before:
        row["on_disk_before"] = was["on_disk"]
    changed = before != new["sha256"] or "on_disk_before" in row
    return row if changed else None


def _gone(new: dict) -> bool:
    """``new`` says the record's file is there no longer: a tool removed it. (A result
    may be kept nowhere, and a fab profile is in no file.)"""
    return (new["kind"] == INTENT and new["hash_of"] == "bytes"
            and new["path"] is None and new["sha256"] is None)


def record_run(project: Project, entries: list[dict], before: dict[str, dict],
               tool: str) -> dict:
    """What a wired tool calls when it has written its records: update their entries,
    and append one change when an intent record is not what the index said. A record whose
    file the tool removed (an entry with no path and no hash) leaves the index."""
    updated = [e["record"] for e in entries if not _gone(e) and put_entry(project, e)]
    rows = [row for e in entries if e["kind"] == INTENT
            if (row := _change_row(e, before.get(e["record"])))]
    change = add_change(project, tool=tool, request=None, records=rows) if rows else None
    for name in (e["record"] for e in entries if _gone(e)):
        (project.index / f"{name}.json").unlink(missing_ok=True)
        updated.append(name)
    return {"recorded": True, "index": str(project.root), "updated": updated,
            "change": change}


# --- checking -----------------------------------------------------------------

def _state(project: Project, record: str, ent: dict | None) -> dict:
    """One row of the report: the entry against what is there now."""
    now = current_sha256(project, record, ent)
    if ent is None:
        path = project.conventional(record)
        return {"record": record, "kind": known(record).kind, "state": "not_indexed",
                "path": project.stored(path), "actual_sha256": now}
    row = {k: ent[k] for k in ("record", "kind", "path", "written_by", "recorded_at")
           if k in ent}
    row |= {k: ent[k] for k in ("value", "outcome") if k in ent}
    if ent["path"] is None and ent["hash_of"] != "fab_profile":
        return {**row, "state": "not_on_disk"}
    if now == ent["sha256"]:
        return {**row, "state": "match"}
    return {**row, "state": "missing" if now is None else "modified",
            "expected_sha256": ent["sha256"], "actual_sha256": now}


def stale_problems(project: Project, entries: dict[str, dict], ent: dict) -> list[dict]:
    """Why a result no longer stands: a record it was computed from changed, or
    the design it graded did (the trace's own rule: :func:`design_inputs.design_problems`)."""
    basis = ent.get("computed_from") or {}
    out = []
    for name, used in sorted((basis.get("records") or {}).items()):
        now = current_sha256(project, name, entries.get(name))
        if now != used:
            out.append({"reason": "record_changed", "record": name,
                        "expected_sha256": used, "actual_sha256": now})
    if basis.get("design"):
        out += design_inputs.design_problems(
            {"evidence": {"design_inputs": basis["design"]}}, project.home)
    return out


def check(project: Project) -> dict:
    """The index against the disk, and each result against what it was computed from.
    Reads only."""
    if not project.index.is_dir():
        return {"ok": False, "indexed": False, "index": str(project.root),
                "reason": ("no design-record index beside this project; build_project "
                           "starts one, or record_design_change for a project it did "
                           "not build")}
    entries, problems = read_index(project)
    changes, change_problems = read_changes(project)
    unreadable = {Path(p["file"]).stem for p in problems}
    loose = [n for n in [*KNOWN, *project.slotted()]
             if known(n).kind == INTENT and n not in entries and n not in unreadable
             and current_sha256(project, n, None) is not None]
    rows = [_state(project, n, entries.get(n)) for n in [*entries, *loose]]
    stale = [{"record": n, "written_by": e.get("written_by"), "outcome": e.get("outcome"),
              "problems": why}
             for n, e in entries.items() if (why := stale_problems(project, entries, e))]
    drift = [r for r in rows if r["state"] in ("modified", "missing", "not_indexed")]
    asked = {c for doc in changes.values() if doc.get("request") for c in doc["covers"]}
    dangling = sorted({c for doc in changes.values() for c in doc["covers"]} - set(changes))
    problems += change_problems
    problems += [{"file": f"changes/{c}.json", "problem": "covered by a change, but absent"}
                 for c in dangling]
    return {"ok": not (drift or stale or problems), "indexed": True,
            "index": str(project.root), "records": rows, "drift": drift, "stale": stale,
            "no_result": [n for n, k in KNOWN.items()
                          if k.expected and n not in entries],
            "changes": {"count": len(changes), "without_request": [
                c for c, doc in changes.items() if not doc.get("request") and c not in asked]},
            "problems": problems}


def referenced_files(project: Project) -> list[Path]:
    """Every file a check or a snapshot of this project reads because an entry names
    it: what a caller confined to a workspace must clear first."""
    entries, _problems = read_index(project)
    out = {project.resolve(e["path"]) for e in entries.values() if e["path"]}
    for ent in entries.values():
        design = (ent.get("computed_from") or {}).get("design")
        if design:
            out.update(project.resolve(r["path"]) for r in design["files"])
            out.update(project.resolve(r) for r in design["roots"])
            out.update(design_inputs.watched_files(design, project.home))
    return sorted(out)


# --- a change somebody asked for ------------------------------------------------

def _check_evidence(project: Project) -> list[dict]:
    """The result entries as they stand, each with whether it still holds. Read from the
    index: the caller cannot say a check passed."""
    entries, _problems = read_index(project)
    out = []
    for name, ent in entries.items():
        if ent["kind"] != RESULT:
            continue
        kept = _state(project, name, ent)["state"] in ("match", "not_on_disk")
        design = (ent.get("computed_from") or {}).get("design") or {}
        out.append({
            "record": name, "path": ent["path"], "sha256": ent["sha256"],
            "recorded_at": ent.get("recorded_at"), "outcome": ent.get("outcome"),
            "current": kept and not stale_problems(project, entries, ent),
            "design": [{"path": r["path"], "sha256": r["sha256"]}
                       for r in design.get("files", [])]})
    return out


def _plan_reindex(project: Project, record: str, path: Path | None,
                  tool: str) -> tuple[dict, dict | None]:
    """``(change row, new entry)`` that bring ``record`` in line with its file. No entry:
    the file is gone, and the entry goes too. Writes nothing."""
    if known(record).kind == RESULT:
        msg = f"{record!r} is a result: run the tool that writes it, which records it"
        raise ValueError(msg)
    if path is not None and not path.is_file():
        msg = f"record_files[{record!r}]: no such file: {path}"
        raise FileNotFoundError(msg)
    old = read_index(project)[0].get(record)
    row = {"record": record, "path": old["path"] if old else None,
           "before": old["sha256"] if old else None, "after": None}
    if path is None and old and old["path"] is None:            # a value, or kept nowhere
        now = current_sha256(project, record, old)
        return {**row, "after": now}, {**old, "sha256": now, "written_by": tool,
                                       "recorded_at": model.now()}
    path = path or (project.resolve(old["path"]) if old else project.conventional(record))
    if path is not None and path.is_file():
        new = entry(project, record, path=path, written_by=tool)
        return {**row, "path": new["path"], "after": new["sha256"]}, new
    if old is None:
        names = ", ".join(f"{n}.<slot>" if k.slots else n for n, k in KNOWN.items())
        msg = (f"{record!r} is not in the index and no file was found for it; name the "
               f"file in record_files (known records: {names})")
        raise ValueError(msg)
    return row, None


def _covered_rows(project: Project, covers: list[str]) -> dict[str, dict]:
    """The rows of the covered changes, one per record: first ``before``, last ``after``."""
    changes, _problems = read_changes(project)
    absent = [c for c in covers if c not in changes]
    if absent:
        msg = f"covers: no change record {absent} in {project.changes}"
        raise ValueError(msg)
    rows: dict[str, dict] = {}
    for change_id in sorted(covers):
        for row in changes[change_id]["records"]:
            first = rows.get(row["record"], row)
            rows[row["record"]] = {"record": row["record"], "path": row["path"],
                                   "before": first["before"], "after": row["after"]}
    return rows


def record_request(project: Project, request: str, *, records: Iterable[str] = (),
                   files: dict[str, Path] | None = None, covers: Iterable[str] = (),
                   tool: str = "record_design_change") -> dict:
    """Append the change somebody asked for: ``request``, the records it changed and the
    checks as they stand. ``records`` / ``files`` are re-indexed from disk; ``covers``
    names earlier changes (a build's) this request explains."""
    if not request or not request.strip():
        msg = "request must say what was asked for"
        raise ValueError(msg)
    covers = list(dict.fromkeys(covers))
    rows = _covered_rows(project, covers)
    named = dict.fromkeys(records) | dict(files or {})
    plans = {r: _plan_reindex(project, r, path, tool) for r, path in named.items()}
    for record, (row, new) in plans.items():        # every name was good: now write
        rows[record] = {**row, "before": rows.get(record, row)["before"]}
        if new is None:
            (project.index / f"{record}.json").unlink(missing_ok=True)
        else:
            put_entry(project, new)
    checks = _check_evidence(project)
    project.index.mkdir(parents=True, exist_ok=True)
    change = add_change(project, tool=tool, request=request.strip(),
                        records=list(rows.values()), covers=covers, checks=checks)
    return {"ok": True, "index": str(project.root), "change": change,
            "records": list(rows.values()), "checks": checks,
            "checks_not_current": [c["record"] for c in checks if not c["current"]]}
