"""A named person's acceptance of ONE check a project weakened on purpose (#967).

:mod:`silkrein.core.ignored_checks` names every ERC or DRC check a project turned off or
down. Such a run is no pass, and without a waiver it never becomes one. A waiver is
``{check, by, reason}``: which one, who accepts it, and why.

**What it covers.** The one weakening it names, as that stood when it was accepted: the
check at that severity, or the custom rule with that text. A second weakened check, the same
check turned down another way and a rule somebody edited since are all named again. It never
covers a violation: an error KiCad reports stays an error.

**Where it lives.** In the project's design record, where a review's row waivers are kept:
the ``design_review`` entry of ``<project>.kicad_mcp.records/index/``, under
``outcome.waived_checks``. ``design_review`` is the only writer. Every reader comes through
:func:`~silkrein.core.ignored_checks.ignored_fields`, which reads the record itself, so
``verify``, the command line and the fab package cannot disagree with the review.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from silkrein.core.schematic import origin_schematic
from silkrein.core.workspace import confine

#: The key of the accepted checks, in a result and in the design record.
WAIVED = "waived_checks"
RECORDS_SUFFIX = ".kicad_mcp.records"
#: How a custom rule is named, so that it is never taken for a check of the same name.
RULE = "rule "
_WHO = ("by", "reason")
#: What must be as it was accepted for a waiver to hold.
_HELD = ("check", "severity", "rule_hash")


class WaiverRefusedError(ValueError):
    """A waiver that names nothing this project weakened."""


def said_by(waiver: Any) -> bool:
    """Whether ``waiver`` says who gives it and why."""
    return isinstance(waiver, dict) and all(
        isinstance(waiver.get(k), str) and waiver[k].strip() for k in _WHO)


def records_home(path: Path | str) -> tuple[Path, str]:
    """``(directory, stem)`` of the project whose design records ``path`` belongs to. A
    routed copy with no index of its own belongs to the project it was routed from."""
    p = Path(path)

    def has_index(home: Path, stem: str) -> bool:
        return (home / f"{stem}{RECORDS_SUFFIX}" / "index").is_dir()

    if not has_index(p.parent, p.stem) and p.suffix in (".kicad_pro", ".kicad_pcb"):
        sch = origin_schematic(p)
        if sch and has_index(sch.parent, sch.stem):
            return sch.parent, sch.stem
    return p.parent, p.stem


def recorded(design: Path | str, kind: str) -> list[dict]:
    """The accepted ``kind`` (``"erc"`` / ``"drc"``) checks in the design record of
    ``design``. An entry with no name or no reason was not given by anybody: it is left out."""
    home, stem = records_home(design)
    try:
        path = home / f"{stem}{RECORDS_SUFFIX}" / "index" / "design_review.json"
        node = json.loads(confine(path.resolve()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    for key in ("outcome", WAIVED, kind):
        node = node.get(key) if isinstance(node, dict) else None
    rows = node if isinstance(node, list) else []
    return [r for r in rows if said_by(r) and all(isinstance(r.get(k), str) for k in _HELD[:2])]


def rule_hash(nodes: list) -> str:
    """The identity of a custom rule: its parsed text, so that spacing and comments are free
    and a changed limit, condition or severity is another rule."""
    return hashlib.sha256(json.dumps(nodes).encode()).hexdigest()[:16]


def merged(old: Iterable[dict], new: Iterable[dict]) -> list[dict]:
    """``old`` with ``new``, one entry per check; the later acceptance of a check stands."""
    return list({r["check"]: r for r in (*old, *new)}.values())


def _bound(weakened: dict[str, dict], given: list[dict], kind: str) -> list[dict]:
    """``given`` tied to what is weakened now, or a refusal that names what is."""
    out = []
    for waiver in given:
        name = waiver["check"].strip()
        if name not in weakened:
            now = ", ".join(map(repr, weakened)) or "none"
            msg = (f"waivers[{kind!r}]: {name!r} is not a check this project weakens, so there "
                   f"is nothing to accept; weakened now: {now}")
            raise WaiverRefusedError(msg)
        out.append({"check": name, **weakened[name], **{k: waiver[k].strip() for k in _WHO}})
    return out


def accepted(weakened: dict[str, dict], design: Path | str | None, kind: str,
             given: list[dict] | None = None) -> list[dict]:
    """Those of ``weakened`` (``{check: {severity, rule_hash?}}``) somebody accepted as they
    stand. ``given`` are waivers handed in now: they join the recorded ones, and an empty
    list withdraws those. One that names nothing weakened raises ``WaiverRefusedError``."""
    old = recorded(design, kind) if design is not None and (given or given is None) else []
    rows = merged(old, _bound(weakened, given or [], kind))
    return [{k: r[k] for k in (*_HELD, *_WHO) if k in r} for r in rows
            if {k: r[k] for k in _HELD[1:] if k in r} == weakened.get(r["check"])]
