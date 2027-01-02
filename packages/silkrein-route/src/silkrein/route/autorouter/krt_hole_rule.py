"""Hand KRT the board's hole clearance as a ``.kicad_dru`` rule, the form it holds (#1018).

KiCad keeps copper off a hole at Board Setup's ``min_hole_clearance``. KRT 0.25 holds that
value at NPTH holes and mostly between a new via and other nets' pads, but not between a via
and a track. The same value written as a ``hole_clearance`` rule it holds everywhere
(``hole_rule_routing.py`` in KRT). So for the length of a run the rules file beside the board
KRT routes carries one rule more, and afterwards it is put back byte for byte: the rule never
reaches the caller's file, and the route is graded without it.

The rule has no condition and stands first. In both KiCad and KRT a later rule that matches
replaces an earlier one, so a rule of the board's own still decides wherever it did.

A run has it unless :func:`off_because` gives a reason. It is a trade on some boards:
``design/router_bench/2026-12-29-1018-krt-hole-rule.md`` has the figures. The boards whose
hole clearance KRT already kept come out the same, copper for copper; the two it broke by
the hundred lose every such error and leave two more nets open. The owner chose the open
nets: a result reports them, and a hole too close to a track fails at the fab.

Every KRT run that reads the rules has it (#1285): ``route_pcb``, the pair router, the plane
steps, and the probe of ``diagnose_routability``, which must not call a net routable that the
route then leaves open. The dial ``hole_clearance_rule`` (:mod:`..dials`) holds the default.
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import re
from collections.abc import Iterator
from pathlib import Path

from ..dials import default_of
from .routability_board_rules import board_hole_rules

#: The dial, and the key of a run's own ``options``.
KEY = "hole_clearance_rule"
#: What the intent of the route under way says of it (:func:`asked`).
_ASKED: contextvars.ContextVar[bool | None] = contextvars.ContextVar(
    "silkrein_krt_hole_rule", default=None)
RULE_NAME = "silkrein_board_hole_clearance"
_HEADER = "(version 1)\n"
#: The ``(version N)`` a rules file starts with, blank and comment lines before it allowed.
#: A line end is matched one way only (a comment takes its own ``\r``), so no backtracking.
_VERSION = re.compile(r"\A(?:[ \t\r]*(?:#[^\n]*)?\n)*[ \t]*\(\s*version\s+[^\s()]+\s*\)")

#: The rule as :func:`with_rule` writes it.
_OURS = re.compile(rf'\n\(rule "{RULE_NAME}"\n\t\(constraint hole_clearance '
                   r'\(min [^()\s]+mm\)\)\)\n')


@contextlib.contextmanager
def asked(value: bool | None) -> Iterator[None]:
    """While in force, a KRT run whose own options do not name the rule has it or not as
    ``value`` says; ``None`` is the dial's default."""
    token = _ASKED.set(value)
    try:
        yield
    finally:
        _ASKED.reset(token)


def off_because(options: dict | None, guard: dict | None = None) -> str | None:
    """Why a KRT run with these options goes without the rule; ``None`` when it has it: the
    run's own option, then the intent's dial, then the dial's default. ``guard`` is what the
    hole guard said of the run, if it was asked for."""
    options = options or {}
    said = options.get(KEY)
    if said is None:
        said = _ASKED.get()
    if said is not None:
        return None if said else "turned off for this run"
    if not default_of(KEY):
        return "not asked for on this run"
    if guard and guard.get("applied"):
        return "the hole guard keeps the clearance on this run"
    if options.get("relax_drc_settings"):
        return "KRT writes the rules file itself on this run (relax_drc_settings)"
    return None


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


def without_ours(summary: dict | None) -> dict | None:
    """KRT's ``summary`` with the added rule taken out of ``design_rules.held_open``. KRT
    names every rule there next to every open net, whether or not it was in the way, and
    this one is not in the user's file."""
    rules = (summary or {}).get("design_rules")
    if isinstance(rules, dict) and isinstance(rows := rules.get("held_open"), list):
        kept = [r for r in rows if not (isinstance(r, dict) and r.get("rule") == RULE_NAME)]
        if kept:
            rules["held_open"] = kept
        else:
            del rules["held_open"]
    return summary


def _not_checked(rules_from: Path) -> bool:
    """Whether the project tells KiCad to ignore ``hole_clearance`` errors."""
    try:
        doc = json.loads(rules_from.with_suffix(".kicad_pro").read_text(encoding="utf-8-sig"))
        return doc["board"]["design_settings"]["rule_severities"]["hole_clearance"] == "ignore"
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _callers_rules(dru: Path, rules_from: Path) -> bytes | None:
    """The rules file as the caller wrote it, ``None`` when there is none. A process killed
    during a run leaves the rule in the file, where a later run would take it for the
    caller's; it is removed here, on disk too. A file that run had made is replaced by what the
    board has now: whoever staged the copy saw a file there and left it."""
    if not dru.is_file():
        return None
    raw = dru.read_bytes()
    text = _decode(raw)
    clean = _OURS.sub("", text)
    if clean == text:
        return raw
    if clean.strip() == _HEADER.strip():             # the killed run had made the file
        own = rules_from.with_suffix(".kicad_dru")
        if dru.resolve() == own.resolve() or not own.is_file():
            dru.unlink()
            return None
        clean = _OURS.sub("", _decode(own.read_bytes()))
    raw = clean.encode("utf-8", "surrogateescape")
    dru.write_bytes(raw)
    return raw


@contextlib.contextmanager
def held(pcb_out: Path | str, rules_from: Path | str, *, off: str | None = None,
         reads_rules: bool = True) -> Iterator[dict]:
    """The rules file beside ``pcb_out``, the copy KRT routes in place, with the hole
    clearance of the project beside ``rules_from`` in it as a rule, unless ``off`` says why
    not (:func:`off_because`). Yields what was done: ``{applied, hole_clearance, reason?}``."""
    dru = Path(pcb_out).with_suffix(".kicad_dru")
    before = _callers_rules(dru, Path(rules_from))
    mm = board_hole_rules(rules_from)["hole_clearance"]
    text = with_rule(_decode(before), mm)
    reason = None
    if off is not None:
        reason = off
    elif not reads_rules:
        reason = "this KRT does not route to hole_clearance rules"
    elif not Path(rules_from).with_suffix(".kicad_pro").is_file():
        reason = "no project beside the board to read the hole clearance from"
    elif mm <= 0:
        reason = "the board asks for no hole clearance"
    elif _not_checked(Path(rules_from)):
        reason = "the project ignores hole_clearance errors"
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
