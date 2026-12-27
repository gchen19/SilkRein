"""One look at every KiCad file a tool is given, before the tool reads it (#844).

The readers walk a parsed tree for the items they know, so a schematic given as a board,
or a file cut off by an interrupted copy, came back as a clean result or as an internal
error with no reason. :func:`check` runs at the MCP boundary for every registered tool:
an argument in :data:`KINDS` that names an existing file must be a whole file of that
kind (``silkrein.core.kicad_files.check_file``), or the call is refused with
``error_type: "input"``, the ``argument``, the ``path`` and a reason.

A file that is not there is left to the tool, which says so in its own words, and so is a
file a tool only writes. An argument with a KiCad file in it that this table lacks fails
``tests/test_kicad_file_inputs_844.py``.

A project **folder** given as ``project_path`` becomes the one project file in it, so
every such tool takes what ``design_review`` takes.
"""
from __future__ import annotations

import functools
from collections.abc import Callable
from pathlib import Path
from typing import Any

from silkrein.core import path_policy
from silkrein.core.kicad_files import (
    BOARD,
    FOOTPRINT,
    SCHEMATIC,
    KiCadFileError,
    check_file,
    check_project,
    project_file,
)

#: The file names a project: its suffix says which kind it must be, and a project of
#: which no design file can be read is refused.
BY_SUFFIX = "by suffix"

#: argument -> the kind of KiCad file it names, on every tool
KINDS: dict[str, str] = {
    **dict.fromkeys(("pcb", "pcb_path", "pcb_in", "pcb_a", "pcb_b", "routed_pcb",
                     "baseline_routed_pcb", "baseline_pcb_path", "before_pcb"), BOARD),
    **dict.fromkeys(("sch_path", "sch_a", "sch_b"), SCHEMATIC),
    "kicad_mod_path": FOOTPRINT,
    **dict.fromkeys(("project_path", "project", "spec_or_project", "rules_from",
                     "source",      # the SPICE tools: a sheet, a project or a netlist
                     "antenna",     # the sweep tools: a Touchstone file or a board
                     ), BY_SUFFIX),
}

#: whose ``sch_path`` is a sheet or the ``.kicad_pro``
SHEET_OR_PROJECT = frozenset({"rename_net"})

#: ``project_path`` here is only written down as given, and may be any folder.
KEEPS_FOLDER = frozenset({"trace_requirements"})


class _BadArgument(KiCadFileError):
    """A :class:`KiCadFileError` that says which argument named the file."""

    def __init__(self, argument: str, found: KiCadFileError):
        super().__init__(found.path, found.code, str(found))
        self.argument = argument

    def fields(self) -> dict:
        return {**super().fields(), "argument": self.argument}


def _look(name: str, value: str, kind: str) -> str:
    path = Path(value)
    try:
        if kind == BY_SUFFIX:
            if path.is_file():
                check_project(path)
        elif path.exists():
            check_file(path, kind)
    except KiCadFileError as exc:
        raise _BadArgument(name, exc) from None
    return value


def check(kwargs: dict[str, Any], tool: str | None = None) -> None:
    """Refuse the call when an argument names a KiCad file that is not what it should be;
    a folder in ``project_path`` is replaced in place by its project file."""
    for name in (n for n in KINDS if n in kwargs):
        kind = KINDS[name]
        if kind == SCHEMATIC and tool in SHEET_OR_PROJECT and str(
                kwargs[name]).endswith(".kicad_pro"):
            kind = BY_SUFFIX
        if name == "project_path" and isinstance(kwargs[name], str):
            kwargs[name] = _project(kwargs[name], tool)
        for rule in path_policy.rules_for(tool, name):
            path_policy.each_text(kwargs[name], rule.at,
                                  lambda v, n=name, k=kind: _look(n, v, k))


def checked(fn: Callable, tool: str) -> Callable:
    """The tool body ``fn`` with :func:`check` before it. On the worker thread, not the
    event loop: it reads the files."""
    @functools.wraps(fn)
    def body(*args, **kwargs):
        check(kwargs, tool)
        return fn(*args, **kwargs)

    return body


def _project(value: str, tool: str | None) -> str:
    if tool in KEEPS_FOLDER:
        return value
    if not value.strip():
        msg = "project_path is empty: pass the project folder or its .kicad_pro"
        raise ValueError(msg)
    return project_file(value)
