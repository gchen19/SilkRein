"""A project's schematic as titled blocks on several sheets (#719): who says what stands together,
and who draws it.

An agent, or whoever writes the spec, divides the circuit into sheets (``parts[].sheet``,
``sheets``) and blocks (``clusters``). :func:`check_sheets` says what is wrong with that division
and what the tool will move. :func:`compose_sheets` draws it: every position, wire, name, page size
and the top page are the tool's (``silkrein.schematic.authoring.block_sheets``), and KiCad checks
the result.
"""

from __future__ import annotations

from .check import check_sheets
from .compose import compose_sheets

__all__ = ["check_sheets", "compose_sheets"]
