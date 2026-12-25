"""One custom rule that a build owns inside a ``.kicad_dru`` it may share.

A fab profile can call for one rule of its own (:mod:`.via_hole_rule`,
:mod:`.pad_hole_rule`). The same directory can then be rebuilt on a profile that
wants the rule at another value or not at all, while the file also holds rules
from other modules and from the user. :class:`OwnedRule` writes, rewrites or
removes that one rule and leaves every other byte of the file alone.

A rule is the build's when it has exactly the name, constraint and condition the
build writes, at any value. A rule of the same name that differs in anything else
is the user's: it is never changed, and the build then adds none of its own.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

HEADER = "(version 1)\n"


def _read(path: Path) -> str | None:
    """The file with its line endings and any non-UTF-8 byte intact."""
    try:
        return path.read_bytes().decode("utf-8", "surrogateescape")
    except FileNotFoundError:
        return None


def _write(path: Path, text: str) -> None:
    path.write_bytes(text.encode("utf-8", "surrogateescape"))


def empty_rules_file(pcb: Path | str) -> Path | None:
    """The ``.kicad_dru`` beside ``pcb`` when it is there and holds the header alone,
    which is what taking out the last rule leaves (KiCad reads it as no rules).

    The build names such a file as its own. It is not deleted, because the design
    records follow it and would report it missing; and left unnamed, the next build
    would take it for a file the user made and keep a backup of it."""
    dru = Path(pcb).with_suffix(".kicad_dru")
    text = _read(dru)
    return dru if text is not None and text.strip() == HEADER.strip() else None


@dataclass(frozen=True)
class OwnedRule:
    """``(rule "name" (constraint <constraint> (min <x>mm)) (condition "…"))``."""
    name: str
    constraint: str
    condition: str

    def block(self, min_mm: float) -> str:
        """The rule as the build writes it, with no newline after it."""
        return (f'(rule "{self.name}"\n'
                f'\t(constraint {self.constraint} (min {min_mm:g}mm))\n'
                f'\t(condition "{self.condition}"))')

    def _ours(self) -> re.Pattern[str]:
        # from the start of a line: a rule the user commented out is not ours
        return re.compile(
            rf'(?m)^[ \t]*\(rule "{re.escape(self.name)}"\s+'
            rf'\(constraint {re.escape(self.constraint)} \(min [\d.]+mm\)\)\s+'
            rf'\(condition "{re.escape(self.condition)}"\)\)(?:\r?\n)?')

    def _named(self) -> re.Pattern[str]:
        return re.compile(rf'\(rule\s+"?{re.escape(self.name)}"?[\s)]')

    def merge(self, dru: Path, min_mm: float | None) -> str | None:
        """Make ``dru`` hold the rule at ``min_mm``, or not at all for ``None``.

        Returns ``"created"``, ``"appended"``, ``"rewritten"`` (at its place in the
        file: KiCad lets a later rule win), ``"kept_existing"``, ``"removed"``, or
        ``None`` for nothing to remove. A file whose last rule goes keeps its header:
        see :func:`empty_rules_file`."""
        if min_mm is None:
            return self._remove(dru)
        text, block = _read(dru), self.block(min_mm) + "\n"
        if text is None:
            _write(dru, HEADER + block)
            return "created"
        ours = list(self._ours().finditer(text))
        kept = self._ours().sub("", text)
        if self._named().search(kept) or [m.group(0).strip() for m in ours] == [block.strip()]:
            return "kept_existing"
        if ours:
            at = ours[0].start()
            _write(dru, text[:at] + block + self._ours().sub("", text[at:]))
            return "rewritten"
        head = "" if text.strip() else HEADER
        sep = "" if not text or text.endswith("\n") else "\n"
        _write(dru, text + sep + head + block)
        return "appended"

    def _remove(self, dru: Path) -> str | None:
        text = _read(dru)
        kept = None if text is None else self._ours().sub("", text)
        if kept == text:
            return None
        _write(dru, kept)
        return "removed"
