"""#364 — one entry of a spec's optional top-level ``sheets`` block.

A spec states its sheet STRUCTURE through ``parts[i].sheet``; the block states the
facts about each sheet that no part can: its place in the root's page order (the
list order), the ``title`` its title block and root-box caption carry, a fixed
``paper`` and the sheet's own ``split`` policy. Absent, a build is byte-identical
to one before the block existed. Parsed by
:mod:`silkroute.parts.authoring.pcb.sheets_block_parse`.
"""
from __future__ import annotations

from dataclasses import dataclass

#: ``split`` values. ``auto``: the planner proposes pages and the SR-2460 gate decides;
#: ``never``: the authored sheet ships whole; ``force``: the planner's pages ship
#: without the measurement. ``None`` (omitted) takes ``build_project(auto_split=…)``.
SPLIT_POLICIES: tuple[str, ...] = ("auto", "never", "force")

#: ``paper`` values: ``auto`` (the smallest page holding the drawing, the default)
#: or one fixed landscape A-series page.
SHEET_PAPERS: tuple[str, ...] = ("auto", "A4", "A3", "A2", "A1", "A0")


@dataclass(frozen=True)
class SheetSpec:
    """``{"name", "title"?, "paper"?, "split"?}`` — see the module docstring."""
    name: str
    title: str | None = None
    paper: str | None = None
    split: str | None = None

    def as_dict(self) -> dict:
        """The JSON form, omitted fields left out (what ``schematic_to_spec`` writes)."""
        return {"name": self.name,
                **{k: v for k, v in (("title", self.title), ("paper", self.paper),
                                     ("split", self.split)) if v is not None}}
