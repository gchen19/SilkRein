"""SR-2644 — the design a check was run against, hashed, so the report can say
the design changed after the check.

SR-2591's report re-hashed EVIDENCE files only. A DRC recorded against a board
that was then edited stayed ``verified`` unless the caller had listed the
``.kicad_pcb`` under ``artifacts``. Now every recorded check carries
``evidence.design_inputs``: the design files as they were when the check was
recorded, each with the manifest's SHA-256 row (category ``design``).

Which files, first source that names any:

1. ``design_files=[…]`` given to ``record_trace_check``;
2. the paths in the check's ``parameters`` (top level, and one level into a
   dict or list): a ``.kicad_sch`` / ``.kicad_pcb`` is that file alone; a
   ``.kicad_pro`` or a project directory is a *root*;
3. the trace's ``project.path`` (set when the trace was created), as a root.

A root is every ``.kicad_sch`` and ``.kicad_pcb`` directly in that directory.
The report re-globs each root, so a sheet ADDED after the check is a change
too.

From each of those files the record then follows what decides a verdict on it
(#256; ``covers`` in the record names this):

* a schematic: every sheet it reaches through ``Sheetfile``, in any directory;
* a board: the same-stem ``.kicad_dru`` (custom rules);
* either: the same-stem ``.kicad_pro`` — not its bytes, because KiCad rewrites
  the file on open, but the settings that grade the design
  (:func:`grading_settings`): board rules, severities and exclusions, net
  classes, ERC settings.

The report follows them again, so a rule file or sub-sheet that appears later
is ``added``. A record made before this has no ``covers``: it is compared on
its own files exactly as before, never staled for a rule file it did not know
about, and the report lists it under ``design_rules_not_recorded``.

What it does not know: a library symbol or footprint changed in a global
library, or a design that was edited and edited back (same bytes = same hash =
unchanged, correctly).
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from silkroute.analysis.traceability import model
from silkroute.core import sexpr

__all__ = ["COVERS", "DESIGN_SUFFIXES", "collect", "design_problems", "file_row",
           "grading_settings", "watched_files"]

DESIGN_SUFFIXES = (".kicad_sch", ".kicad_pcb")
_ROOT_SUFFIXES = (".kicad_pro",)
#: The same-stem files that grade a design file, by its suffix.
_RULE_SUFFIXES = {".kicad_sch": (".kicad_pro",), ".kicad_pcb": (".kicad_pro", ".kicad_dru")}
#: What a record made now follows from its design files (``design_inputs.covers``).
COVERS = ["rules", "sub_sheets"]

# "Sheet file" is the KiCad 6 spelling.
_SHEETFILE = re.compile(r'\(property\s+"Sheet ?file"\s+"((?:[^"\\]|\\.)*)"')

# Sections of a .kicad_pro that grade the design, each with the keys inside it
# that do not: presets for new items, drawing styles, format versions.
_GRADING = {
    ("board", "design_settings"): {
        "meta", "defaults", "track_widths", "via_dimensions", "diff_pair_dimensions",
        "tuning_pattern_settings", "teardrop_options", "teardrop_parameters"},
    ("net_settings",): {"meta", "net_colors", "pcb_color", "schematic_color",
                        "line_style", "wire_width", "bus_width"},
    ("erc",): {"meta"},
    ("schematic", "connection_grid_size"): set(),       # ERC endpoint_off_grid
    ("component_class_settings",): {"meta"},            # custom rules match on it
    ("tuning_profiles",): {"meta"},                     # net-class length rules
}


def _tidy(value: Any, drop: set[str]) -> Any:
    """``value`` without the ``drop`` keys, with numbers as floats and empty
    values removed: a default KiCad writes out as ``[]`` is not a change."""
    if isinstance(value, dict):
        out = {k: _tidy(v, drop) for k, v in value.items() if k not in drop}
        return {k: v for k, v in out.items() if v not in (None, "", [], {})}
    if isinstance(value, list):
        return [_tidy(v, drop) for v in value]
    if isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    return value


def grading_settings(project: Any) -> dict:
    """The part of a parsed ``.kicad_pro`` that ERC and DRC read."""
    out: dict = {}
    for keys, drop in _GRADING.items():
        value = project
        for key in keys:
            value = value.get(key) if isinstance(value, dict) else None
        value = _tidy(value, drop)
        if value not in (None, "", [], {}):
            out[".".join(keys)] = value
    return out


def file_row(path: Path, trace_dir: Path) -> dict:
    """The manifest row of one recorded file. A ``.kicad_pro`` is hashed as its
    grading settings; one that does not parse, as its bytes."""
    if path.suffix != ".kicad_pro":
        return model.artifact_row(path, trace_dir, category=(
            "design" if path.suffix in DESIGN_SUFFIXES else "design_rules"))
    raw = path.read_bytes()
    with contextlib.suppress(ValueError):
        raw = model.canonical_json(grading_settings(json.loads(raw))).encode("utf-8")
    return {"path": model.stored_path(path, trace_dir), "size_bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(), "category": "design_rules"}


def _sheets_of(sch: Path) -> list[Path]:
    """The sheet files ``sch`` draws. ``Sheetfile`` is relative to the sheet
    that names it; ``${KIPRJMOD}`` is the nearest project directory above."""
    out = []
    for m in _SHEETFILE.finditer(sch.read_text(encoding="utf-8", errors="replace")):
        name = sexpr.unescape(m.group(1))
        if "${KIPRJMOD}" in name:
            home = next((d for d in sch.parents if any(d.glob("*.kicad_pro"))), sch.parent)
            name = name.replace("${KIPRJMOD}", str(home))
        child = (sch.parent / name).resolve()
        if child.suffix == ".kicad_sch":
            out.append(child)
    return out


def _follow(files: Iterable[Path]) -> set[Path]:
    """``files`` plus every existing sub-sheet and rule file they lead to."""
    seen: set[Path] = set()
    todo = list(files)
    while todo:
        path = todo.pop()
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        todo += [path.with_suffix(s) for s in _RULE_SUFFIXES.get(path.suffix, ())]
        if path.suffix == ".kicad_sch":
            todo += _sheets_of(path)
    return seen


def _candidate_strings(parameters: dict) -> list[str]:
    out: list[str] = []
    for value in parameters.values():
        items = (value.values() if isinstance(value, dict) else
                 value if isinstance(value, list) else [value])
        out += [v for v in items if isinstance(v, str)]
    return out


def _classify(raw: str) -> tuple[str, Path] | None:
    """``('file', p)`` / ``('root', dir)`` for a path that exists, else None."""
    if not raw or len(raw) > 4096 or "\n" in raw:
        return None
    p = Path(raw).expanduser()
    try:
        if p.suffix in DESIGN_SUFFIXES and p.is_file():
            return "file", p
        if p.suffix in _ROOT_SUFFIXES and p.is_file():
            return "root", p.parent
        if p.is_dir() and any(p.glob("*.kicad_pro")):
            return "root", p
    except OSError:
        return None
    return None


def _root_files(root: Path) -> list[Path]:
    return sorted(f for suffix in DESIGN_SUFFIXES for f in root.glob(f"*{suffix}")
                  if f.is_file())


def collect(trace: dict, trace_path: Path, parameters: dict | None,
            design_files: Iterable[str] | None = None) -> dict | None:
    """``{source, roots, files}`` for a check about to be recorded, or None
    when nothing names a design."""
    trace_dir = Path(trace_path).parent
    if design_files is not None:
        source, raws = "design_files", list(design_files)
        found = [(raw, _classify(raw)) for raw in raws]
        missing = [raw for raw, hit in found if hit is None]
        if missing:
            msg = (f"design_files: {missing} is not a .kicad_sch / .kicad_pcb file, a "
                   f".kicad_pro or a project directory that exists")
            raise model.TraceError(msg)
        hits = [hit for _raw, hit in found]
    else:
        source = "parameters"
        hits = [h for h in map(_classify, _candidate_strings(parameters or {})) if h]
        if not hits and (trace.get("project") or {}).get("path"):
            source = "trace project"
            raw = trace["project"]["path"]          # as given at creation: cwd or trace dir
            hit = _classify(raw) or _classify(str(model.resolve_path(raw, trace_dir)))
            hits = [hit] if hit else []
    if not hits:
        return None
    roots = sorted({p.resolve() for kind, p in hits if kind == "root"})
    files = {p.resolve() for kind, p in hits if kind == "file"}
    for root in roots:
        files.update(f.resolve() for f in _root_files(root))
    return {"source": source,
            "roots": [model.stored_path(r, trace_dir) for r in roots],
            "covers": list(COVERS),
            "files": [file_row(f, trace_dir) for f in sorted(_follow(files))]}


def watched_files(inputs: dict, trace_dir: Path) -> set[Path]:
    """Every existing file a record's report looks at: the recorded ones, what
    its roots hold now, and (with ``covers``) what those lead to now."""
    files = {model.resolve_path(row["path"], trace_dir).resolve() for row in inputs["files"]}
    for stored in inputs["roots"]:
        root = model.resolve_path(stored, trace_dir)
        if root.is_dir():
            files.update(f.resolve() for f in _root_files(root))
    return _follow(files) if inputs.get("covers") else {f for f in files if f.is_file()}


def design_problems(check: dict, trace_dir: Path) -> list[dict]:
    """``design_changed`` problems: a recorded file that is modified or gone,
    or one the design has now that was not there when the check was recorded."""
    inputs = check["evidence"].get("design_inputs")
    if not inputs:
        return []
    out: list[dict] = []
    known: set[Path] = set()
    for row in inputs["files"]:
        path = model.resolve_path(row["path"], trace_dir)
        known.add(path.resolve())
        if not path.is_file():
            out.append({"reason": "design_changed", "change": "missing",
                        "design_file": row["path"], "expected_sha256": row["sha256"]})
            continue
        actual = file_row(path, trace_dir)["sha256"]
        if actual != row["sha256"]:
            out.append({"reason": "design_changed", "change": "modified",
                        "design_file": row["path"], "expected_sha256": row["sha256"],
                        "actual_sha256": actual})
    out += [{"reason": "design_changed", "change": "added",
             "design_file": model.stored_path(f, trace_dir),
             "actual_sha256": file_row(f, trace_dir)["sha256"]}
            for f in sorted(watched_files(inputs, trace_dir) - known)]
    return out
