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

A root is every ``.kicad_sch`` and ``.kicad_pcb`` directly in that directory
— hierarchical sub-sheets included, since KiCad keeps them beside the root
sheet. The report re-globs each root, so a sheet ADDED after the check is a
change too. ``.kicad_pro`` / ``.kicad_prl`` are not hashed: KiCad rewrites
them on open (window and view settings), which is not a design change.

What it does not know: a library symbol or footprint changed in a global
library, a design file in a sub-directory of a root, or a design that was
edited and edited back (same bytes = same hash = unchanged, correctly).
"""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from silkroute.analysis.traceability import model

__all__ = ["DESIGN_SUFFIXES", "collect", "design_problems"]

DESIGN_SUFFIXES = (".kicad_sch", ".kicad_pcb")
_ROOT_SUFFIXES = (".kicad_pro",)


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
            "files": [model.artifact_row(f, trace_dir, category="design")
                      for f in sorted(files)]}


def design_problems(check: dict, trace_dir: Path) -> list[dict]:
    """``design_changed`` problems: a recorded design file that is modified
    or gone, or a design file now in a recorded root that was not there."""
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
        actual = model.sha256_file(path)
        if actual != row["sha256"]:
            out.append({"reason": "design_changed", "change": "modified",
                        "design_file": row["path"], "expected_sha256": row["sha256"],
                        "actual_sha256": actual})
    for stored in inputs["roots"]:
        root = model.resolve_path(stored, trace_dir)
        if not root.is_dir():
            continue
        out += [{"reason": "design_changed", "change": "added",
                 "design_file": model.stored_path(f, trace_dir),
                 "actual_sha256": model.sha256_file(f)}
                for f in _root_files(root) if f.resolve() not in known]
    return out
