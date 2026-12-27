"""``board.enforce_antenna_corners``: a production board's antenna has to hold at the fab's
tolerance corners (#968).

``openems_antenna_gate(corners=True)`` grades an antenna at the ends of the fab's
tolerances as well. A corner that fails is a warning, unless the spec says ``true`` here:
then the verdict is refused, and so is one whose corners were not run.

The antenna gate and ``export_fab_package`` are handed a board, not the spec, so the build
records the key in the project's ``text_variables`` (:func:`text_variables`) and they read it
back beside the board (:func:`required_by_project`). KiCad keeps the variable, and a board
copied with its project carries it. Nothing is written for a spec without the key.
"""
from __future__ import annotations

import json
from pathlib import Path

#: The ``.kicad_pro`` ``text_variables`` key.
CORNERS_VAR = "SILKREIN_ANTENNA_CORNERS"
_REQUIRED = "required"
#: What a person may write there in KiCad to say no. Any other text means yes: a word
#: nobody knows must not switch the requirement off.
_OFF = frozenset({"", "0", "false", "no", "off"})


def parse(raw) -> bool:
    """The spec's value: ``true`` / ``false``, or absent for ``false``."""
    if raw is None or isinstance(raw, bool):
        return bool(raw)
    msg = f"board.enforce_antenna_corners must be true or false, got {raw!r}"
    raise ValueError(msg)


def text_variables(board) -> dict[str, str]:
    """The project's record of a ``BoardSpec`` that asks for it; else ``{}``."""
    return {CORNERS_VAR: _REQUIRED} if getattr(board, "enforce_antenna_corners", False) else {}


def required_by_project(pcb: Path | str) -> bool:
    """Whether the project beside ``pcb`` asks for the corners. ``False`` without a readable
    project file."""
    try:
        doc = json.loads(Path(pcb).with_suffix(".kicad_pro").read_text(encoding="utf-8"))
        said = doc["text_variables"][CORNERS_VAR]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return str(said).strip().lower() not in _OFF
