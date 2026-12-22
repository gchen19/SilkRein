"""#597 — the record of which part was chosen, from which comparison, and by whom.

``record_selection`` writes ``<project>.part_selection.<slot>.json`` beside the project::

    {"schema": "kicad_mcp.part_selection/1", "slot": "U3", "refs": ["U3"],
     "chosen": {"mpn": "TLV9062", "manufacturer": "...", "status": "meets", "rank": 1, ...},
     "reason": "...",                       # the caller's; null when it was simply first
     "rejected": [{"mpn": "OPA333", "status": "fails", "rank": null,
                   "reasons": ["..."], "change": ["..."]}],
     "requirement": {...}, "operating_point": {...}, "ranking": {...},
     "candidates": ["LM358B", ...],
     "decided_by": "...",                   # as the caller stated it; nobody checked it
     "decided_at": "2026-12-22T10:00:00+00:00",
     "supply_data": {"retrieved": {"DigiKey": ["2026-12-20"]}, "compared_at": "..."},
     "comparison": {"file": "opamps.json", "sha256": "..."},
     "warnings": [...], "replaces": null}

It is made only from a saved comparison, which holds nothing of a vendor whose data may not
be stored; the caller's own words are held to the same rule. The record's name
``part_selection.<slot>``, its hash over the file's bytes and its times have the form of the
design-record index (#471), so an index can point at the file as it is.

``check_selections`` compares the part numbers in a design with the records.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from silkroute.core.pin_limits import MPN_PROPERTIES, normalize_mpn
from silkroute.core.schematic import describe_project, origin_schematic
from silkroute.parts.footprints.supply_dates import now_utc

from .display_only import names_vendor
from .files import write_text
from .model import SCHEMA as COMPARISON
from .words import listed, new_figures

SCHEMA = "kicad_mcp.part_selection/1"
_SLOT = re.compile(r"[A-Za-z0-9_-]{1,64}")
_MAX_TEXT = 2000


class SelectionError(ValueError):
    """A selection that cannot be recorded or read."""


def _refuse(msg: str) -> None:
    raise SelectionError(msg)


# --- the files --------------------------------------------------------------

def project_of(path: str | Path) -> tuple[Path, str]:
    """``(folder, project name)``; a routed board's project is the one it was routed from."""
    p = Path(path)
    if p.suffix not in (".kicad_pro", ".kicad_sch"):
        _refuse(f"project_path must be a .kicad_pro or .kicad_sch file, not {p.name!r}")
    origin = origin_schematic(p) if p.suffix == ".kicad_pro" else None
    return p.parent, (origin or p).stem


def _load(path: Path, schema: str) -> tuple[dict, bytes]:
    try:
        raw = path.read_bytes()
        d = json.loads(raw)
    except (OSError, ValueError) as e:
        _refuse(f"{path.name} cannot be read: {type(e).__name__}")
    if not isinstance(d, dict) or d.get("schema") != schema:
        _refuse(f"{path.name} is not a {schema} file")
    return d, raw


def _load_record(path: Path) -> dict:
    record, _ = _load(path, SCHEMA)
    chosen, refs = record.get("chosen"), record.get("refs")
    if not isinstance(chosen, dict) or not normalize_mpn(str(chosen.get("mpn") or "")) \
            or not isinstance(refs, list) or not refs or not all(isinstance(r, str) for r in refs):
        _refuse(f"{path.name} names no chosen part or no reference")
    return record


# --- the caller's words -----------------------------------------------------

def _words(name: str, text: Any, comparison: dict, mine: Iterable[str]) -> str:
    """A text of the caller's that may be stored."""
    if not isinstance(text, str) or not text.strip():
        _refuse(f"{name} must be a text")
    text = " ".join(text.split())
    if len(text) > _MAX_TEXT:
        _refuse(f"{name} is longer than {_MAX_TEXT} characters")
    if names_vendor(text):
        _refuse(f"{name} names Mouser: what Mouser says may not be stored, here or in any file. "
                f"Say it without that vendor and its figures")
    if comparison.get("withheld") and (new := new_figures(text, comparison, mine)):
        _refuse(f"{name} has figures that the saved comparison does not have "
                f"({', '.join(new)}). That comparison left out data that may not be stored, so "
                f"they may be from there; leave them out")
    return text


# --- recording --------------------------------------------------------------

def _pick(comparison: dict, chosen: str) -> dict:
    key = normalize_mpn(str(chosen or ""))
    hit = [c for c in comparison["candidates"] if key and normalize_mpn(c["mpn"]) == key]
    if len(hit) != 1:
        _refuse(f"{chosen!r} is not one part of the comparison, which has "
                f"{listed([c['mpn'] for c in comparison['candidates']])}")
    return hit[0]


def _needs_reason(comparison: dict, part: dict) -> str | None:
    best = comparison["verdict"]["best"]
    if part["status"] == "fails":
        return f"{part['mpn']} fails the requirement"
    if not part["best"]:
        return f"{part['mpn']} is not the comparison's first choice, {listed(best, 'or')}"
    if len(best) > 1:
        return f"the comparison has no single first choice: {listed(best)}"
    return None


def _rejected(comparison: dict, part: dict, reason: str | None) -> list[dict]:
    out = []
    for c in comparison["candidates"]:
        if c is part:
            continue
        reasons = list(c["why"])
        if c["best"]:
            reasons.insert(0, f"Among the comparison's first choices; {part['mpn']} was chosen "
                              f"instead: {reason}")
        out.append({"mpn": c["mpn"], "manufacturer": c.get("manufacturer"),
                    "status": c["status"], "rank": c["rank"], "reasons": reasons,
                    "change": list(c["change"])})
    return out


def _checked_refs(refs: Any, slot: Any) -> tuple[list[str], str]:
    refs = [refs] if isinstance(refs, str) else refs
    if not isinstance(refs, (list, tuple)) or not refs or not all(
            isinstance(r, str) and _SLOT.fullmatch(r) for r in refs):
        _refuse(f"refs must be the part's reference(s) in the design, like ['U3'], not {refs!r}")
    refs = list(dict.fromkeys(refs))
    slot = slot or refs[0]
    if not isinstance(slot, str) or not _SLOT.fullmatch(slot):
        _refuse(f"slot {slot!r}: letters, digits, _ and - only")
    if names_vendor(slot) or any(map(names_vendor, refs)):
        _refuse("slot and refs may not name Mouser")
    return refs, slot


def _previous(path: Path, refs: list[str], stem: str, *, replace: bool) -> dict | None:
    """The record this one replaces. One reference has one record."""
    for other in sorted(path.parent.glob(f"{_glob(stem)}.part_selection.*.json")):
        if other != path and (double := set(refs) & set(_load_record(other)["refs"])):
            _refuse(f"{listed(sorted(double))} already has a selection, in {other.name}")
    if not path.exists():
        return None
    if not replace:
        _refuse(f"{path.name} exists; pass replace=True to replace the selection in it")
    old, raw = _load_record(path), path.read_bytes()
    return {"mpn": old["chosen"]["mpn"], "decided_by": old.get("decided_by"),
            "decided_at": old.get("decided_at"), "sha256": hashlib.sha256(raw).hexdigest()}


def _glob(text: str) -> str:
    return re.sub(r"([*?\[])", r"[\1]", text)


def _warnings(part: dict, comparison: dict) -> list[str]:
    out = [f"{part['mpn']} fails: {t}" for t in part["why"]] if part["status"] == "fails" else []
    if part["status"] == "marginal":
        out.append(f"{part['mpn']} was not shown to meet every requirement")
    if not comparison["requirement"].get("constraints"):
        out.append("the comparison had no requirement to check a part against")
    if not comparison["supply_dates"]:
        out.append("the comparison had no distributor data that may be stored")
    out += [f"{who}: figures without a retrieval date" for who, days in
            comparison["supply_dates"].items() if "unknown" in days]
    return out


def record_selection(comparison_path: str | Path, chosen: str, *, project_path: str | Path,
                     refs: Any, decided_by: str, reason: str | None = None,
                     slot: str | None = None, replace: bool = False) -> dict:
    """Write the selection record; ``{"ok", "path", "record", "sha256", ...}``.

    ``decided_by`` is stored as given: it may be a person, an agent or a rule, and nothing
    here takes it for one or another. A ``reason`` is needed where the comparison itself
    does not give one: the part fails, is not first, or shares the first place.

    Never raises for bad input: ``{"ok": False, "error"}``."""
    try:
        return _record(Path(comparison_path), chosen, project_path=project_path, refs=refs,
                       decided_by=decided_by, reason=reason, slot=slot, replace=replace)
    except (SelectionError, OSError) as e:
        return {"ok": False, "error": str(e) if isinstance(e, SelectionError)
                else f"nothing was written: {type(e).__name__}"}


def _record(path: Path, chosen: str, *, project_path: str | Path, refs: Any, decided_by: str,
            reason: str | None, slot: str | None, replace: bool) -> dict:
    comparison, raw = _load(path, COMPARISON)
    if names_vendor(raw.decode("utf-8", "replace")):
        _refuse(f"{path.name} names Mouser, whose data may not be stored; compare again")
    folder, stem = project_of(project_path)
    if not folder.is_dir():
        _refuse("the project's folder does not exist")
    refs, slot = _checked_refs(refs, slot)
    part = _pick(comparison, chosen)
    mine = [*(c["mpn"] for c in comparison["candidates"]), *refs, slot]
    who = _words("decided_by", decided_by, comparison, mine)
    if reason is not None:
        reason = _words("reason", reason, comparison, mine)
    elif why := _needs_reason(comparison, part):
        _refuse(f"a reason is needed: {why}")
    target = folder / f"{stem}.part_selection.{slot}.json"
    before = _previous(target, refs, stem, replace=replace)
    requirement = {k: v for k, v in comparison["requirement"].items() if k != "operating_point"}
    record = {
        "schema": SCHEMA, "slot": slot, "refs": refs,
        "chosen": {k: part.get(k) for k in ("mpn", "manufacturer", "status", "rank", "best",
                                            "meets", "links")},
        "reason": reason, "rejected": _rejected(comparison, part, reason),
        "candidates": sorted(c["mpn"] for c in comparison["candidates"]),
        "requirement": requirement,
        "operating_point": comparison["requirement"].get("operating_point"),
        "ranking": comparison["ranking"], "decided_by": who, "decided_at": now_utc(),
        "supply_data": {"retrieved": comparison["supply_dates"],
                        "compared_at": comparison["created_at"]},
        "comparison": {"file": path.name, "sha256": hashlib.sha256(raw).hexdigest(),
                       "withheld": bool(comparison.get("withheld"))},
        "warnings": _warnings(part, comparison), "replaces": before}
    text = json.dumps(record, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    if names_vendor(text):
        _refuse("nothing was written: a file name in it names Mouser")
    write_text(target, text)
    return {"ok": True, "path": str(target), "chosen": part["mpn"], "refs": refs,
            "rejected": record["rejected"], "warnings": record["warnings"], "replaces": before,
            "index_entry": {"record": f"part_selection.{slot}", "kind": "intent",
                            "path": target.name, "hash_of": "bytes",
                            "sha256": hashlib.sha256(text.encode()).hexdigest()}}


# --- checking ---------------------------------------------------------------

def _mpns(properties: Any, *more: Any) -> list[str]:
    props = properties if isinstance(properties, dict) else {}
    said = [*more, *(props.get(k) for k in MPN_PROPERTIES)]
    return [str(v).strip() for v in said if v is not None]


def _by_ref(found: Iterable[tuple[Any, list[str]]]) -> dict[str, list[str]]:
    """Every part number that any entry of a reference carries: a part of several units has
    an entry for each, and one of them may have been changed alone."""
    out: dict[str, set[str]] = {}
    for ref, mpns in found:
        out.setdefault(str(ref), set()).update(mpns)
    # one of each spelling, whatever the order of the entries
    return {ref: list({normalize_mpn(v): v for v in sorted(said, reverse=True)
                       if normalize_mpn(v)}.values())[::-1] for ref, said in out.items()}


def _design(spec_or_project: Any) -> dict[str, list[str]]:
    """``{reference: the part numbers it carries}`` of a spec or a project's schematic."""
    if isinstance(spec_or_project, dict):
        parts = spec_or_project.get("parts")
        if not isinstance(parts, list):
            _refuse("the spec has no parts")
        return _by_ref((p["ref"], _mpns(p.get("properties"), p.get("mpn")))
                       for p in parts if isinstance(p, dict) and p.get("ref"))
    try:
        found = describe_project(spec_or_project)
    except Exception as e:  # no KiCad, no schematic, a broken one: not checked
        _refuse(f"the schematic could not be read, so nothing was checked: {e}")
    return _by_ref((c.get("ref"), _mpns(c.get("properties")))
                   for c in found.get("components") or ())


def _judge(chosen: str, ref: str, design: dict[str, list[str]]) -> dict:
    out = {"ref": ref, "chosen": chosen}
    if ref not in design:
        return {**out, "found": None, "status": "missing",
                "message": f"{ref} is not in the design; {chosen} was chosen for it"}
    found, want = design[ref], normalize_mpn(chosen)
    if not found:
        return {**out, "found": None, "status": "unknown",
                "message": f"{ref} has no part number in the design, so it is not known whether "
                           f"it is still {chosen}"}
    others = [m for m in found if normalize_mpn(m) != want]
    if not others:
        return {**out, "found": found[0], "status": "unchanged"}
    text = f"{ref} is {listed(others)} in the design, but {chosen} was chosen"
    if len(others) < len(found):
        text += "; its part numbers do not agree"
    elif len(others) == 1 and (normalize_mpn(others[0]).startswith(want)
                               or want.startswith(normalize_mpn(others[0]))):
        text += "; the two differ in their ending, which may be a package, a grade or a reel"
    return {**out, "found": listed(others), "status": "changed", "message": text}


def _other_comparison(path: Path, record: dict) -> list[str]:
    """A warning when the comparison file of a record has been written anew since."""
    made_from = record.get("comparison")
    made_from = made_from if isinstance(made_from, dict) else {}
    name = Path(str(made_from.get("file") or "")).name
    try:
        now = hashlib.sha256((path.parent / name).read_bytes()).hexdigest() if name else None
    except OSError:
        return []                   # it is kept elsewhere, or not at all
    if now in (None, made_from.get("sha256")):
        return []
    return [(f"{path.name} was made from another {name} than the one beside it: that file has "
             f"been replaced or changed since")]


def check_selections(spec_or_project: Any, records_dir: str | Path | None = None) -> dict:
    """Does the design still use the chosen parts?

    ``spec_or_project`` is a circuit spec, or a ``.kicad_pro`` / ``.kicad_sch`` whose records
    lie beside it; for a spec give ``records_dir``. ``ok`` is true only when at least one
    record was read and every reference in it carries the chosen part number. A comparison
    that lies beside its record and is not the one it was made from gives a warning."""
    try:
        if isinstance(spec_or_project, dict):
            if records_dir is None:
                _refuse("a spec does not say where the records are: give records_dir")
            folder, stem = Path(records_dir), "*"
        else:
            folder, stem = project_of(spec_or_project)
            folder, stem = Path(records_dir) if records_dir else folder, _glob(stem)
        files = sorted(folder.glob(f"{stem}.part_selection.*.json"))
        if not files:
            _refuse("no part selection record was found, so nothing was checked")
        design = _design(spec_or_project)
    except SelectionError as e:
        return {"ok": False, "checked": 0, "error": str(e)}
    parts, problems, warnings = [], [], []
    for f in files:
        try:
            record = _load_record(f)
        except SelectionError as e:
            problems.append(str(e))
            continue
        warnings += _other_comparison(f, record)
        about = {"record": f.name,
                 **{k: record.get(k) for k in ("decided_by", "decided_at", "supply_data")}}
        parts += [{**_judge(record["chosen"]["mpn"], ref, design), **about}
                  for ref in record["refs"]]
    messages = [p["message"] for p in parts if "message" in p]
    return {"ok": bool(parts) and not messages and not problems, "checked": len(parts),
            "changed": [p["ref"] for p in parts if p["status"] == "changed"],
            "parts": parts, "messages": [*messages, *problems], "warnings": warnings}


__all__ = ["SCHEMA", "SelectionError", "check_selections", "project_of", "record_selection"]
