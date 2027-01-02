"""The rule layout: a small circuit drawn by the drafting rules of the repository's owner (#366).

    result = draw(spec)
    if result.drawing:
        text = sheet_text(result.drawing)       # a complete .kicad_sch
    result.report.declined                      # why there is no drawing, else ""
    result.report.rules                         # the owner's rules O1 to O14, met or missed

Every part is identified before anything is placed (:mod:`..part_identity`), and it is placed by
the convention of its kind. The order of the work: :mod:`.reading` (what the parts are, and which
get another symbol), :mod:`.model` and :mod:`.graph` (what lies, what hangs, which rails are
drawn), :mod:`.search` over :mod:`.solver` and :mod:`.cost` (where everything goes), :mod:`.paint`
and the finishing passes, :mod:`.rules` (the check), :mod:`.emission` (the file).
:mod:`.held` puts a part back where somebody moved it on the finished sheet.

Nothing here writes a file, changes its input or keeps state between calls. The same spec gives
the same drawing on every machine and hash seed: the effort is counted in drawings tried. The
clock, or a request to stop, can only end the search; the report of such a drawing says so
(``report.cut_short``).
"""

from __future__ import annotations

from .board_names import named_in_board_block
from .counts import edge_riders, metrics
from .document import Document, shifted
from .emission import page, sheet_text, undriven_nets
from .entry import MAX_PARTS, MAX_SECONDS, Report, Result, draw
from .held import CannotHoldError, hold
from .layout import MAX_EVALS
from .outside import Outside, outside
from .pairing import drawn_pairs
from .reading import Substitution
from .rules import Rule
from .search import DEADLINE
from .sheet import Drawing
from .units import listed_units, unit_letters

__all__ = [
    "DEADLINE",
    "MAX_EVALS",
    "MAX_PARTS",
    "MAX_SECONDS",
    "CannotHoldError",
    "Document",
    "Drawing",
    "Outside",
    "Report",
    "Result",
    "Rule",
    "Substitution",
    "draw",
    "drawn_pairs",
    "edge_riders",
    "hold",
    "listed_units",
    "metrics",
    "named_in_board_block",
    "outside",
    "page",
    "sheet_text",
    "shifted",
    "undriven_nets",
    "unit_letters",
]
