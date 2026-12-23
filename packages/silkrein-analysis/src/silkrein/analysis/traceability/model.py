"""The requirements trace file: load, validate, update, record (SR-2591).

One JSON file is the source of truth::

    requirement (stable id) -> check (MCP tool + parameters) -> evidence
                                        (verdict, key numbers, files + SHA-256,
                                         tool version, timestamp)

Its shape is the versioned JSON Schema beside this module
(``schema/requirements_trace-1.2.schema.json``); :func:`load` and :func:`save`
both validate against it, plus the cross-references a schema cannot express
(unique ids, parents that exist and do not loop, checks that name real
requirements).

Two rules the rest of the package depends on:

* **Nothing here runs a check.** :func:`record_check` is handed the result dict
  of a tool somebody already ran. The verdict is *read out of that dict* at a
  named field — a caller cannot assert "pass"; a field that is not in the
  result is an error, and a non-boolean value with no ``pass_when`` is recorded
  as ``inconclusive``.
* **Evidence is files with hashes.** Each artifact is the ``path`` /
  ``size_bytes`` / ``sha256`` / ``category`` row ``export_fab_package`` writes
  into ``manifest.json`` (:class:`silkrein.core.fab_artifact.FabArtifact`,
  re-exported by :mod:`kicad_mcp.manufacturing`), hashed by the same function.
  The report re-hashes them; a file that changed is stale evidence.
"""
from __future__ import annotations

import datetime as _dt
import functools
import hashlib
import json
import os
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from silkrein.analysis.traceability import display_only
from silkrein.analysis.traceability.verdicts import pass_refusal
from silkrein.core import result_marker
from silkrein.core.fab_artifact import FabArtifact, sha256_file

SCHEMA_NAME = "kicad_mcp.requirements_trace"
SCHEMA_VERSION = "1.2"
SCHEMA_PATH = (Path(__file__).resolve().parent / "schema"
               / f"requirements_trace-{SCHEMA_VERSION}.schema.json")

METHODS = ("test", "analysis", "inspection", "demonstration")
PASS_OPS = ("eq", "ne", "lt", "le", "gt", "ge", "in", "truthy", "falsy")

_REQ_INPUT_KEYS = {"id", "text", "rationale", "source", "parent", "kind",
                   "verification_method", "parameters"}
_REQ_OPTIONAL = ("rationale", "source", "parent", "kind", "parameters")
_SAFE = re.compile(r"[^A-Za-z0-9_.-]+")


class TraceError(ValueError):
    """The trace file, or an update to it, is not valid. A ``ValueError`` so the
    MCP boundary reports it as an input error with its message intact."""


# --- small helpers ----------------------------------------------------------

def now() -> str:
    """UTC, seconds — the ``generated_at`` form of ``manifest.json``."""
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def canonical_json(obj: Any) -> str:
    """Sorted keys, compact separators: the byte form every hash here is of."""
    try:
        return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        msg = f"not JSON-serializable: {exc}"
        raise TraceError(msg) from exc


def sha256_json(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def requirement_hash(req: dict) -> str:
    """What a requirement's ``revision`` tracks: its text, its machine-readable
    parameters and how it is to be verified. Rationale, source, parent and kind
    can change without invalidating evidence."""
    return sha256_json([req["text"], req.get("parameters") or {},
                        req["verification_method"]])


# --- schema -----------------------------------------------------------------

@functools.lru_cache(maxsize=1)
def schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


@functools.lru_cache(maxsize=1)
def _validator():
    import jsonschema
    cls = jsonschema.validators.validator_for(schema())
    cls.check_schema(schema())
    return cls(schema())


def validate(trace: Any) -> None:
    """Raise :class:`TraceError` naming every violation (schema first, then the
    cross-references)."""
    errors = sorted(_validator().iter_errors(trace), key=lambda e: list(e.absolute_path))
    if errors:
        lines = [f"{'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}"
                 for e in errors[:20]]
        more = f" (+{len(errors) - 20} more)" if len(errors) > 20 else ""
        msg = ("trace does not match requirements_trace schema "
               f"{SCHEMA_VERSION}: " + "; ".join(lines) + more)
        raise TraceError(msg)
    problems = _cross_reference_problems(trace)
    if problems:
        msg = "trace is inconsistent: " + "; ".join(problems)
        raise TraceError(msg)


def _cross_reference_problems(trace: dict) -> list[str]:
    out: list[str] = []
    reqs: dict[str, dict] = {}
    for r in trace["requirements"]:
        if r["id"] in reqs:
            out.append(f"requirement id {r['id']!r} appears twice")
        reqs[r["id"]] = r
    for r in trace["requirements"]:
        parent = r.get("parent")
        if parent is not None and parent not in reqs:
            out.append(f"requirement {r['id']!r} names parent {parent!r}, which does not exist")
        seen, cur = {r["id"]}, parent
        while cur is not None and cur in reqs:
            if cur in seen:
                out.append(f"requirement {r['id']!r} is its own ancestor (via {cur!r})")
                break
            seen.add(cur)
            cur = reqs[cur].get("parent")
        if r["text_sha256"] != requirement_hash(r):
            out.append(f"requirement {r['id']!r}: text_sha256 does not match its text / "
                       "parameters / verification_method (edited by hand? update it "
                       "through trace_requirements so the revision is bumped)")
    ids: set[str] = set()
    for c in trace["checks"]:
        if c["id"] in ids:
            out.append(f"check id {c['id']!r} appears twice")
        ids.add(c["id"])
        out.extend(f"check {c['id']} names requirement {rid!r}, which does not exist"
                   for rid in c["requirement_ids"] if rid not in reqs)
        if set(c["requirement_revisions"]) != set(c["requirement_ids"]):
            out.append(f"check {c['id']}: requirement_revisions must have exactly the "
                       "keys of requirement_ids")
    return out


# --- file I/O ---------------------------------------------------------------

def new_trace(title: str, project: dict | None = None,
              generator: dict | None = None) -> dict:
    stamp = now()
    trace: dict = {"schema": SCHEMA_NAME, "schema_version": SCHEMA_VERSION,
                   "title": title}
    if project:
        trace["project"] = project
    trace.update(created_at=stamp, updated_at=stamp)
    if generator:
        trace["generator"] = generator
    trace.update(requirements=[], checks=[])
    return trace


def load(path: Path | str) -> dict:
    p = Path(path)
    try:
        trace = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        msg = f"{p.name} is not JSON: {exc}"
        raise TraceError(msg) from exc
    validate(trace)
    return trace


def save(trace: dict, path: Path | str) -> Path:
    """Validate, then write atomically (a reader never sees half a file)."""
    validate(trace)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(trace, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    return p


# --- requirements -----------------------------------------------------------

def _normalize_requirement(raw: Any) -> dict:
    if not isinstance(raw, dict):
        msg = f"a requirement must be an object, got {type(raw).__name__}"
        raise TraceError(msg)
    unknown = sorted(set(raw) - _REQ_INPUT_KEYS)
    if unknown:
        msg = (f"requirement {raw.get('id')!r}: unknown key(s) {unknown}; "
               f"allowed: {sorted(_REQ_INPUT_KEYS)}")
        raise TraceError(msg)
    for key in ("id", "text", "verification_method"):
        if not raw.get(key):
            msg = f"requirement {raw.get('id')!r} needs {key!r}"
            raise TraceError(msg)
    if raw["verification_method"] not in METHODS:
        msg = (f"requirement {raw['id']!r}: verification_method "
               f"{raw['verification_method']!r} is not one of {list(METHODS)}")
        raise TraceError(msg)
    out = {"id": raw["id"], "text": str(raw["text"]).strip()}
    for key in _REQ_OPTIONAL:
        if raw.get(key) not in (None, "", {}):
            out[key] = raw[key]
    out["verification_method"] = raw["verification_method"]
    return out


def upsert_requirements(trace: dict, requirements: Iterable[dict] = (),
                        retire: Iterable[str] = ()) -> dict:
    """Add or update requirements by id; retire the ids in ``retire``.

    Each given requirement is the WHOLE requirement (an omitted optional field
    is removed). A requirement the call does not mention is left alone — ids
    are stable, so absence never deletes. A change to text, parameters or
    verification_method bumps ``revision``; evidence recorded against the old
    revision is then reported stale. Returns the delta
    ``{added, changed, revised, unchanged, retired, reactivated}`` (id lists).
    """
    stamp = now()
    by_id = {r["id"]: r for r in trace["requirements"]}
    delta: dict[str, list] = {k: [] for k in
                              ("added", "changed", "revised", "unchanged",
                               "retired", "reactivated")}
    seen: set[str] = set()
    for raw in requirements:
        new = _normalize_requirement(raw)
        rid = new["id"]
        if rid in seen:
            msg = f"requirement id {rid!r} given twice in one call"
            raise TraceError(msg)
        seen.add(rid)
        new["text_sha256"] = requirement_hash(new)
        old = by_id.get(rid)
        if old is None:
            new.update(status="active", revision=1, created_at=stamp, updated_at=stamp)
            trace["requirements"].append(new)
            by_id[rid] = new
            delta["added"].append(rid)
            continue
        content_old = {k: old[k] for k in _REQ_INPUT_KEYS if k in old}
        content_new = {k: new[k] for k in _REQ_INPUT_KEYS if k in new}
        reactivated = old["status"] == "retired"
        if content_old == content_new and not reactivated:
            delta["unchanged"].append(rid)
            continue
        revised = old["text_sha256"] != new["text_sha256"]
        new.update(status="active",
                   revision=old["revision"] + (1 if revised else 0),
                   created_at=old.get("created_at", stamp), updated_at=stamp)
        old.clear()
        old.update(new)
        if reactivated:
            delta["reactivated"].append(rid)
        if content_old != content_new:
            delta["revised" if revised else "changed"].append(rid)
    for rid in retire:
        if rid in seen:
            msg = f"requirement {rid!r} is both given and retired in one call"
            raise TraceError(msg)
        req = by_id.get(rid)
        if req is None:
            msg = f"cannot retire {rid!r}: no such requirement"
            raise TraceError(msg)
        if req["status"] != "retired":
            req.update(status="retired", updated_at=stamp)
            delta["retired"].append(rid)
    if any(delta[k] for k in delta if k != "unchanged"):
        trace["updated_at"] = stamp
    return delta


# --- reading a tool result --------------------------------------------------

def read_field(result: Any, path: str) -> Any:
    """Read a dotted path out of a tool result. A numeric segment indexes a
    list; a final ``len()`` takes the length of a list / dict / string. Raises
    :class:`TraceError` naming the segment that is not there and what is.

    ``len()`` of a list the result's own ``truncated`` block names (a tool
    called with ``max_rows``; ``verify`` by default) is the number that block
    records, the count before the cut (#208). Where the block cannot be tied
    to the list, that is a :class:`TraceError` too: a cut list is never
    counted by its rows."""
    if not isinstance(path, str) or not path.strip():
        msg = "a result field path must be a non-empty string"
        raise TraceError(msg)
    cur, walked = result, []
    segments = path.split(".")
    for i, seg in enumerate(segments):
        where = ".".join(walked) or "<result>"
        if seg == "len()":
            if i != len(segments) - 1:
                msg = f"{path!r}: len() must be the last segment"
                raise TraceError(msg)
            if not isinstance(cur, (list, dict, str)):
                msg = f"{path!r}: {where} is {type(cur).__name__}, has no length"
                raise TraceError(msg)
            total = _cut_total(result, path)
            return len(cur) if total is None else total
        if isinstance(cur, dict):
            if seg not in cur:
                keys = sorted(str(k) for k in cur)[:30]
                msg = f"{path!r}: {where} has no key {seg!r} (keys: {keys})"
                raise TraceError(msg)
            cur = cur[seg]
        elif isinstance(cur, list):
            try:
                cur = cur[int(seg)]
            except (ValueError, IndexError):
                msg = (f"{path!r}: {where} is a list of {len(cur)}; "
                       f"{seg!r} is not an index into it")
                raise TraceError(msg) from None
        else:
            msg = (f"{path!r}: {where} is {type(cur).__name__}, "
                   f"cannot descend into {seg!r}")
            raise TraceError(msg)
        walked.append(seg)
    return cur


def _cut_total(result: Any, path: str) -> int | None:
    """The count before the cut for a ``….len()`` path into a list the result
    names in its ``truncated`` block; ``None`` for any other path."""
    field, dot, last = path.rpartition(".")
    if last != "len()" or not dot:
        return None
    try:
        return result_marker.cut_total(result, field)
    except result_marker.MarkerError as exc:
        msg = f"{path!r}: {exc}"
        raise TraceError(msg) from None


def cut_count_warnings(result: Any, paths: Iterable[str]) -> list[str]:
    """One warning, or none, naming each ``….len()`` path of ``paths`` whose
    value came from the result's ``truncated`` block and not from its rows."""
    told = []
    for path in dict.fromkeys(paths):
        total = _cut_total(result, path) if isinstance(path, str) else None
        if total is not None:
            rows = len(read_rows(result, path))
            told.append(f"{path} = {total} (the result holds {rows} rows)")
    if not told:
        return []
    return [f"the result is in summary form; read from its {result_marker.TRUNCATED} "
            "block, the count before the cut, not from the rows: " + "; ".join(told)]


def read_rows(result: Any, path: str) -> Any:
    """What a ``….len()`` path takes the length of."""
    return read_field(result, path.rpartition(".")[0])


def _scalar(value: Any, path: str) -> Any:
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    msg = (f"{path!r} holds a {type(value).__name__}, not a scalar; point at a "
           "scalar inside it (or append .len() for a count)")
    raise TraceError(msg)


def decide(value: Any, pass_when: dict | None) -> str:
    """``pass`` / ``fail`` / ``inconclusive`` for a verdict value.

    Without ``pass_when`` only a boolean decides. That is deliberate: a count,
    a margin or a status string means nothing until the caller states the
    criterion, and the criterion is then stored beside the value."""
    if pass_when is None:
        if isinstance(value, bool):
            return "pass" if value else "fail"
        return "inconclusive"
    if not isinstance(pass_when, dict) or pass_when.get("op") not in PASS_OPS:
        msg = f"pass_when must be {{'op': one of {list(PASS_OPS)}, 'value': ...}}"
        raise TraceError(msg)
    op = pass_when["op"]
    if op not in ("truthy", "falsy") and "value" not in pass_when:
        msg = f"pass_when op {op!r} needs a 'value'"
        raise TraceError(msg)
    ref = pass_when.get("value")
    if op == "in" and not isinstance(ref, list):
        msg = "pass_when op 'in' needs a list 'value'"
        raise TraceError(msg)
    met = _criterion_met(value, op, ref)
    if met is None:
        return "inconclusive"
    return "pass" if met else "fail"


def _criterion_met(value: Any, op: str, ref: Any) -> bool | None:
    """``None`` = the comparison cannot be made (an ordering op on something
    that is not a number: a missing number is not a failed number)."""
    if op in ("truthy", "falsy"):
        return bool(value) == (op == "truthy")
    if op == "in":
        return value in ref
    if op in ("eq", "ne"):
        # ``False == 0`` in Python; here a boolean never equals a number.
        same = (value == ref) and (isinstance(value, bool) == isinstance(ref, bool))
        return same == (op == "eq")
    numbers = all(isinstance(x, (int, float)) and not isinstance(x, bool)
                  for x in (value, ref))
    if not numbers:
        return None
    return {"lt": value < ref, "le": value <= ref,
            "gt": value > ref, "ge": value >= ref}[op]


# --- artifacts --------------------------------------------------------------

def manifest_files(path: Path) -> list[dict] | None:
    """The ``files`` rows of an ``export_fab_package`` ``manifest.json``, or
    ``None`` when ``path`` is not one."""
    if path.suffix != ".json":
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, list) or not files:
        return None
    if not all(isinstance(f, dict) and isinstance(f.get("path"), str)
               and isinstance(f.get("sha256"), str) for f in files):
        return None
    return files


def stored_path(path: Path, trace_dir: Path) -> str:
    """Relative (posix) to the trace's directory when the file is under it —
    so a trace travels with its evidence folder — absolute otherwise."""
    resolved = path.resolve()
    try:
        return resolved.relative_to(trace_dir.resolve()).as_posix()
    except ValueError:
        return str(resolved)


def resolve_path(stored: str, trace_dir: Path) -> Path:
    p = Path(stored)
    return p if p.is_absolute() else trace_dir / p


def artifact_row(path: Path | str, trace_dir: Path, category: str | None = None) -> dict:
    p = Path(path)
    if not p.is_file():
        msg = f"evidence file not found: {p}"
        raise FileNotFoundError(msg)
    listed = manifest_files(p) if category is None else None
    row = FabArtifact(path=stored_path(p, trace_dir), size_bytes=p.stat().st_size,
                      sha256=sha256_file(p),
                      category=category or ("fab_manifest" if listed else "file")).to_dict()
    if listed:
        row["manifest_files"] = len(listed)
    return row


# --- recording a check ------------------------------------------------------

def trace_stem(trace_path: Path) -> str:
    """``board.trace.json`` -> ``board``: what evidence and exports are named after."""
    name = trace_path.name
    for suffix in (".trace.json", ".json"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return trace_path.stem


def evidence_dir(trace_path: Path) -> Path:
    """Where saved tool results live: ``<trace stem>.evidence/`` beside the file."""
    return trace_path.parent / f"{trace_stem(trace_path)}.evidence"


def _linkable(by_id: dict[str, dict], requirement_ids: Iterable[str]) -> list[str]:
    """The ids, de-duplicated in order — each must exist and be active."""
    rids = list(dict.fromkeys(requirement_ids))
    for rid in rids:
        if rid not in by_id:
            msg = f"no requirement {rid!r} in this trace (have: {sorted(by_id)[:40]})"
            raise TraceError(msg)
        if by_id[rid]["status"] == "retired":
            msg = (f"requirement {rid!r} is retired; reactivate it through "
                   "trace_requirements before recording evidence against it")
            raise TraceError(msg)
    return rids


def _collect_design(trace: dict, trace_path: Path, parameters: dict | None,
                    design_files: Iterable[str] | None) -> dict | None:
    from silkrein.analysis.traceability.design_inputs import collect
    return collect(trace, trace_path, parameters, design_files)


def _verdict(tool: str, result: dict, field: str, pass_when: dict | None) -> dict:
    value = _scalar(read_field(result, field), field)
    outcome = decide(value, pass_when)
    refusal = pass_refusal(tool, result, field) if outcome == "pass" else None
    if refusal:
        raise TraceError(refusal)
    criterion = {} if pass_when is None else {"pass_when": pass_when}
    return {"field": field, "value": value, **criterion, "outcome": outcome}


def record_check(trace: dict, trace_path: Path | str, *, tool: str, result: Any,
                 verdict_field: str, requirement_ids: Iterable[str] = (),
                 parameters: dict | None = None, pass_when: dict | None = None,
                 key_fields: Iterable[str] = (), artifacts: Iterable[Path | str] = (),
                 note: str | None = None, save_result: bool = True,
                 tool_version: dict | None = None,
                 tool_registered: bool | None = None,
                 design_files: Iterable[str] | None = None,
                 design_inputs: dict | str | None = "auto") -> dict:
    """Append one check to ``trace`` and return it. Does not save the trace.

    ``result`` is the dict the tool returned. The verdict is ``result`` at
    ``verdict_field``; ``key_fields`` are more paths into the same dict. With
    ``save_result`` the dict itself is written under :func:`evidence_dir` and
    listed as the first artifact, so the numbers in the trace can be re-read
    and its hash re-checked later. A pass the result does not support is
    refused (:mod:`.verdicts`, #589). A result with data that may not be stored
    (Mouser's) is not written, and only a true/false is read from that data
    (:mod:`.display_only`).

    ``design_inputs`` (SR-2644): the design files the check was run against,
    hashed now so the report can say the design changed since. ``"auto"``
    collects them (:func:`design_inputs.collect`: ``design_files``, else the
    paths in ``parameters``, else the trace's project); a dict is used as
    given; ``None`` records none.
    """
    trace_path = Path(trace_path)
    trace_dir = trace_path.parent
    if not isinstance(tool, str) or not tool.strip():
        msg = "tool must be the name of the MCP tool that produced the result"
        raise TraceError(msg)
    if not isinstance(result, dict):
        msg = ("result must be the result object of the tool that was run, not "
               f"{type(result).__name__} — a verdict is read out of a result, never asserted")
        raise TraceError(msg)
    if parameters is not None and not isinstance(parameters, dict):
        msg = "parameters must be an object (the arguments the tool was run with)"
        raise TraceError(msg)
    by_id = {r["id"]: r for r in trace["requirements"]}
    rids = _linkable(by_id, requirement_ids)
    verdict = _verdict(tool, result, verdict_field, pass_when)
    numbers = {path: _scalar(read_field(result, path), path)
               for path in dict.fromkeys(key_fields)}
    for path, value in ((verdict_field, verdict["value"]), *numbers.items()):
        if why := display_only.refusal(result, path, value):
            raise TraceError(why)
    save_result = save_result and not display_only.holds(result)

    number = 1 + max((int(c["id"].split("-")[1]) for c in trace["checks"]), default=0)
    check_id = f"CHK-{number:04d}"
    rows: list[dict] = []
    extra = [Path(a) for a in artifacts]
    for a in extra:                      # fail before anything is written
        if not a.is_file():
            msg = f"evidence file not found: {a}"
            raise FileNotFoundError(msg)
    if design_inputs == "auto":
        design_inputs = _collect_design(trace, trace_path, parameters, design_files)

    if save_result:
        out = evidence_dir(trace_path)
        out.mkdir(parents=True, exist_ok=True)
        saved = out / f"{check_id}_{_SAFE.sub('_', tool)}.json"
        saved.write_text(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False)
                         + "\n", encoding="utf-8")
        rows.append(artifact_row(saved, trace_dir, category="tool_result"))
    rows.extend(artifact_row(a, trace_dir) for a in extra)

    stamp = now()
    check: dict = {
        "id": check_id,
        "requirement_ids": rids,
        "requirement_revisions": {rid: by_id[rid]["revision"] for rid in rids},
        "tool": tool,
    }
    if tool_registered is not None:
        check["tool_registered"] = tool_registered
    check["parameters"] = parameters or {}
    if note:
        check["note"] = note
    check["evidence"] = {
        "verdict": verdict,
        "key_numbers": numbers,
        "result_sha256": sha256_json(result),
        "artifacts": rows,
        "tool_version": tool_version or {"package": "kicad_mcp", "version": "unknown"},
        "recorded_at": stamp,
    }
    if design_inputs:
        check["evidence"]["design_inputs"] = design_inputs
        trace["schema_version"] = SCHEMA_VERSION      # 1.1 added the field, 1.2 its covers
    trace["checks"].append(check)
    trace["updated_at"] = stamp
    return check
