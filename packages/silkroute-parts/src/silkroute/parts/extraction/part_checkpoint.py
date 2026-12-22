"""The saved extraction of a part: finding the right one, and its verdict (#576).

A checkpoint is filed under the number it was asked for. The extraction inside
carries the number the datasheet prints, which is often only the family: a
checkpoint made for ``LM358DR`` says ``LM358``, so a later request for ``LM358``
must be told which package it is getting.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from silkroute.parts.extraction.generate_part_result import (
    GeneratePartResult,
    _slugify_part_number,
)

_SUFFIX = ".extraction.json"


@dataclass(frozen=True)
class Checkpoint:
    """One checkpoint file that matches a part number."""
    path: Path
    data: dict[str, Any]
    by_request: bool   # it was made for this number, not just named so inside

    @property
    def contradicted(self) -> str | None:
        """Why the part built from it was refused, or None."""
        verdict = self.data.get("verification") or {}
        if verdict.get("status") != "contradicted":
            return None
        return "; ".join(verdict.get("reasons") or []) or "contradicted"

    def name_warning(self, part_number: str) -> str | None:
        """What to say when only the extraction's own number matches."""
        if self.by_request:
            return None
        ext = self.data["extraction"]
        made_for = self.data.get("requested_part_number")
        return (
            f"checkpoint {self.path.name} matches {part_number!r} only by the number "
            f"in its extraction" + (f" (it was made for {made_for!r})" if made_for else "")
            + f": its package is {ext.get('package_family')!r}, check that this is the "
            f"package you want, or ask for the full order code")


def _same(a: Any, b: str) -> bool:
    return str(a or "").upper().strip() == b.upper().strip()


def find_checkpoints(corpus: Path, part_number: str) -> list[Checkpoint]:
    """Every checkpoint for ``part_number``, best first: made for this number,
    then a successful extraction, then the newest."""
    ckpt_dir = corpus / "extraction_checkpoints"
    if not ckpt_dir.is_dir() or not part_number.strip():
        return []
    slug = _slugify_part_number(part_number)
    found: list[Checkpoint] = []
    for path in ckpt_dir.glob(f"*{_SUFFIX}"):
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        asked = data.get("requested_part_number")
        ext = data.get("extraction") or {}
        # Before #576 only the file name kept the request.
        by_request = (_same(asked, part_number) if asked
                      else path.name.removesuffix(_SUFFIX).upper() == slug.upper())
        if by_request or _same(ext.get("part_number"), part_number):
            found.append(Checkpoint(path, data, by_request))
    found.sort(key=lambda c: (c.by_request, bool(c.data.get("ok")), c.path.stat().st_mtime),
               reverse=True)
    return found


def write_checkpoint(corpus: Path, part_number: str, data: dict[str, Any]) -> Path:
    """File ``data`` under ``part_number``."""
    ckpt_dir = corpus / "extraction_checkpoints"
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    path = ckpt_dir / f"{_slugify_part_number(part_number)}{_SUFFIX}"
    path.write_text(json.dumps({**data, "requested_part_number": part_number}, indent=2))
    return path


def record_verdict(path: Path, result: GeneratePartResult) -> None:
    """Add what became of the part to its checkpoint, so that a contradicted one
    is never served again. The extraction itself stays: it was paid for."""
    try:
        data = json.loads(path.read_text())
        data["verification"] = result.verification
        if result.error:
            data["build_error"] = result.error
        path.write_text(json.dumps(data, indent=2))
    except (OSError, ValueError) as exc:
        result.warnings.append(f"could not store the verdict in {path}: {exc}")


__all__ = ["Checkpoint", "find_checkpoints", "record_verdict", "write_checkpoint"]
