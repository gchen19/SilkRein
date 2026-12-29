"""Hand KRT the board's hole clearance as a ``.kicad_dru`` rule, the form it holds (#1018).

KiCad keeps copper off a hole at Board Setup's ``min_hole_clearance``. KRT 0.25 holds that
value at NPTH holes and mostly between a new via and other nets' pads, but not between a via
and a track. The same value written as a ``hole_clearance`` rule it holds everywhere
(``hole_rule_routing.py`` in KRT). So for the length of a run the rules file beside the board
KRT routes carries one rule more, and afterwards it is put back byte for byte: the rule never
reaches the caller's file, and the route is graded without it.

The rule has no condition and stands first. In both KiCad and KRT a later rule that matches
replaces an earlier one, so a rule of the board's own still decides wherever it did.

It is off unless asked for (:data:`ON_BY_DEFAULT`), because it is a trade on some boards.
``design/router_bench/2026-12-29-1018-krt-hole-rule.md`` has the figures: the boards whose
hole clearance KRT already kept come out the same, copper for copper; the two it broke by
the hundred lose every such error and leave two more nets open.

``route.py`` runs only. The pair router, the plane steps and the routability probe are given
the board as before: what the rule does to them was not measured.
"""
from __future__ import annotations

import contextlib
import re
from collections.abc import Iterator
from pathlib import Path

from .routability_board_rules import board_hole_rules

#: Whether a run that says nothing (``options["hole_clearance_rule"]``) has the rule.
ON_BY_DEFAULT = False
RULE_NAME = "silkrein_board_hole_clearance"
_HEADER = "(version 1)\n"
#: The ``(version N)`` a rules file starts with, blank and comment lines before it allowed.
#: A line end is matched one way only (a comment takes its own ``\r``), so no backtracking.
_VERSION = re.compile(r"\A(?:[ \t\r]*(?:#[^\n]*)?\n)*[ \t]*\(\s*version\s+[^\s()]+\s*\)")


def with_rule(text: str, min_mm: float) -> str | None:
    """``text`` of a rules file with the rule put before all its others, or ``None`` for a
    file that does not start with its version: KiCad drops such a file whole."""
    head = _VERSION.match(text)
    if head is None:
        return None
    rule = f'\n(rule "{RULE_NAME}"\n\t(constraint hole_clearance (min {min_mm:g}mm)))\n'
    return text[:head.end()] + rule + text[head.end():]


def _decode(raw: bytes | None) -> str:
    return _HEADER if raw is None else raw.decode("utf-8", "surrogateescape")


def reads_hole_rules(route_script: Path | None) -> bool:
    """Whether this KRT routes to ``hole_clearance`` rules at all (0.25 and later)."""
    return route_script is not None and Path(route_script).with_name(
        "hole_rule_routing.py").is_file()


@contextlib.contextmanager
def held(pcb_out: Path | str, rules_from: Path | str, *, enabled: bool = True,
         reads_rules: bool = True) -> Iterator[dict]:
    """The rules file beside ``pcb_out``, the copy KRT routes in place, with the hole
    clearance of the project beside ``rules_from`` in it as a rule. Yields what was done:
    ``{applied, hole_clearance, reason?}``."""
    dru = Path(pcb_out).with_suffix(".kicad_dru")
    before = dru.read_bytes() if dru.is_file() else None
    mm = board_hole_rules(rules_from)["hole_clearance"]
    text = with_rule(_decode(before), mm)
    reason = None
    if not enabled:
        reason = "not asked for on this run"
    elif not reads_rules:
        reason = "this KRT does not route to hole_clearance rules"
    elif not Path(rules_from).with_suffix(".kicad_pro").is_file():
        reason = "no project beside the board to read the hole clearance from"
    elif mm <= 0:
        reason = "the board asks for no hole clearance"
    elif text is None:
        reason = f"{dru.name} does not start with (version 1), so KiCad drops it whole"
    if reason is not None or text is None:
        yield {"applied": False, "hole_clearance": mm, "reason": reason}
        return
    dru.write_bytes(text.encode("utf-8", "surrogateescape"))
    try:
        yield {"applied": True, "hole_clearance": mm}
    finally:
        if before is None:
            dru.unlink(missing_ok=True)
        else:
            dru.write_bytes(before)
