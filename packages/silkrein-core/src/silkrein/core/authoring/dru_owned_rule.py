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

from .board_record import write_bytes

HEADER = "(version 1)\n"


def _read(path: Path) -> str | None:
    """The file with its line endings and any non-UTF-8 byte intact."""
    try:
        return path.read_bytes().decode("utf-8", "surrogateescape")
    except FileNotFoundError:
        return None


def _write(path: Path, text: str) -> None:
    write_bytes(path, text.encode("utf-8", "surrogateescape"))


def rule_spans(text: str, blocks: list[str]) -> list[tuple[int, int]]:
    """Where ``blocks`` stand in ``text``, each from the start of a line to the end of
    its last. Either line ending: an editor may have changed it."""
    out = []
    for block in dict.fromkeys(blocks):
        lines = r"\r?\n".join(map(re.escape, block.split("\n")))
        out += [m.span() for m in re.finditer(rf"(?m)^{lines}[ \t]*(?:\r?\n|\Z)", text)]
    return out


def without(text: str, spans: list[tuple[int, int]]) -> str:
    """``text`` with ``spans`` cut out."""
    for start, end in sorted(set(spans), reverse=True):
        text = text[:start] + text[end:]
    return text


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

    def find(self, text: str) -> list[re.Match[str]]:
        """The build's copies of the rule in ``text``, each with its line ending."""
        return list(self._ours().finditer(text))

    def _named(self) -> re.Pattern[str]:
        return re.compile(rf'\(rule\s+"?{re.escape(self.name)}"?[\s)]')

    def merge(self, dru: Path, min_mm: float | None) -> str | None:
        """Make ``dru`` hold the rule at ``min_mm``, or not at all for ``None``.

        Returns ``"created"``, ``"appended"``, ``"rewritten"`` (at its place in the
        file: KiCad lets a later rule win), ``"kept_existing"``, ``"removed"``, or
        ``None`` for nothing to remove. A file whose last rule goes keeps its header;
        a build removes such a file (:mod:`.dru_build_rules`)."""
        if min_mm is None:
            return self._remove(dru)
        text, block = _read(dru), self.block(min_mm) + "\n"
        if text is None:
            _write(dru, HEADER + block)
            return "created"
        ours = self.find(text)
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
