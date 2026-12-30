"""The project an ERC runs under, when it is there and cannot be read (#1061).

``kicad-cli sch erc`` takes a cut-off ``.kicad_pro`` for an empty one, with exit code 0 and
no word about it: the severities and the pin map the project declares are gone, and the
counts are not this design's. :func:`require_readable_erc_project` refuses it, as DRC does.

A schematic with no project of its name is another matter: KiCad's own severities are the
only ones there are, and it is graded under them.
"""
from __future__ import annotations

from pathlib import Path

from .drc import UnreadableProjectError
from .kicad_files import project_error


def require_readable_erc_project(sch: Path | str) -> None:
    """Raise :class:`UnreadableProjectError` when the ``.kicad_pro`` KiCad would read for
    ``sch`` is damaged. That is the one of the same name; any other in the folder is not read."""
    sch = Path(sch)
    if why := project_error(sch.with_suffix(".kicad_pro")):
        refusal = (f"ERC on {sch.name}: {str(why).rstrip('.')}. kicad-cli would take it for an "
                   "empty project, without the ERC severities and pin map this one declares. "
                   "Restore it, or move it away if KiCad's own severities are what you want.")
        raise UnreadableProjectError(refusal)


def refused_erc(sch: Path | str, exc: UnreadableProjectError) -> dict:
    """What a tool returns in place of the ERC result: ``detached_board_result``'s shape."""
    return {"ok": False, "stage": "design_rules", "error": exc.code, "sch_in": str(sch),
            "reason": str(exc), "fix": exc.fix}


__all__ = ["refused_erc", "require_readable_erc_project"]
