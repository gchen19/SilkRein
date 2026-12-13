"""Opt-in land-pattern check pass for the Phase 10b footprint extractor (SR-3176).

After :func:`.extractor.extract_footprint_dims` returns, a second call shows
the model its own extracted land pattern (as JSON) beside the same datasheet
pages the first pass read, and asks it to confirm or correct every dimension
against the printed values. The reply is structured output
(:class:`LandPatternCheck`): a corrected :class:`FootprintExtraction` plus the
list of fields it changed and why.

Only the land-pattern geometry is taken from the reply (:data:`GEOMETRY_FIELDS`
— body, pitch, pads, exposed pad, ball grid). Pin names / classifications and
the other metadata stay as the first pass wrote them, so a check pass can
never regress the pin score. The list of changed fields is computed here by
diffing the two extractions, not trusted from the model; the model's reasons
are attached to the paths it named.

Never raises: any failure (no client, API error, refusal, malformed reply)
returns ``ok=False`` with the ORIGINAL extraction, so a caller can always use
``result.extraction``.

Why the frame paragraph in the prompt: on the last recorded bench
(``tests/datasets/phase_10b/extraction_report.md``) the two geometry failures
— SN7400_DIP14 54 %, LM358_SOIC8 57 % — read the right numbers but put the
pad rows on ±Y (the first-pass prompt's "X along the length") where the
groundtruth and :mod:`.generate` put them on ±X, as the datasheet's
land-pattern figure draws them. The check pass states that frame explicitly.
"""
from __future__ import annotations

import base64
import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from silkroute.parts.extraction.model_config import (
    DEFAULT_EXTRACTION_EFFORT,
    DEFAULT_EXTRACTION_MODEL,
)
from silkroute.parts.extraction.models import FootprintExtraction
from silkroute.parts.extraction.pad_frame import normalize_extraction_dict

__all__ = [
    "CHECK_SYSTEM_PROMPT", "GEOMETRY_FIELDS", "FieldCorrection",
    "LandPatternCheck", "LandPatternCheckResult", "check_land_pattern",
    "diff_geometry",
]

DEFAULT_CHECK_MAX_TOKENS = 16000

# The FootprintExtraction fields a check pass may change.
GEOMETRY_FIELDS: tuple[str, ...] = (
    "body_mm", "pitch_mm", "pads", "exposed_pad", "ball_grid",
)

# Values closer than this (mm) count as unchanged — the extractor rounds to
# 3 decimals and the scorer's tightest tolerance is 0.02 mm.
_SAME_MM = 5e-4


CHECK_SYSTEM_PROMPT = """\
You check a PCB land-pattern extraction against the manufacturer datasheet it \
came from. An automated footprint generator builds copper from your answer, \
so a wrong dimension is a wrong board.

You get the datasheet pages and a JSON extraction made from them. For EVERY \
dimension in the extraction, find the printed value in the datasheet's \
recommended land pattern (or, if there is none, its mechanical drawing) and \
either confirm it or correct it:
- body_mm width / length / height
- pitch_mm
- each pad's position_mm, size_mm, shape and drill_mm
- exposed_pad and ball_grid, when present

COORDINATE FRAME
- Millimetres, 3 decimals, typical (nominal) value of a min/typ/max range.
- Origin at the package centre, viewed from the top: +X to the right, +Y DOWN. \
Do not rotate the figure to make X the long axis.
- position_mm is the pad CENTRE; size_mm is [extent along X, extent along Y] \
in that same frame.
- In a dual-row package (DIP, SOIC, SOP, TSSOP, DFN) the rows sit at -X and \
+X however the datasheet draws them, pin 1 is the top pin of the left row, and \
pins count down the left row and back up the right row.

RULES
- Change a value only when the datasheet prints a different one, or when the \
value breaks the frame above. Never change a value because it looks unusual.
- Keep every pad the extraction has unless the datasheet shows it does not \
exist; keep pad numbers as the datasheet labels them.
- Do not touch pin names or pin functions — they are not part of this check.
- Return the full corrected extraction, identical to the input wherever you \
confirmed it.
- List one entry in changes for every value you changed, with the field path \
(e.g. "pitch_mm", "body_mm.width", "pads[1].position_mm", \
"exposed_pad.size_mm"), the old and new value as text, and a one-line reason \
naming the datasheet page or table.
- If you confirmed everything, return the extraction unchanged and an empty \
changes list.
"""


class FieldCorrection(BaseModel):
    """One value the check pass changed, as the model reports it."""
    field: str = Field(description=(
        'Field path, e.g. "pitch_mm", "body_mm.width", "pads[1].size_mm".'))
    old_value: str | None = Field(default=None, description="Value before, as text.")
    new_value: str | None = Field(default=None, description="Value after, as text.")
    reason: str = Field(description=(
        "One line: why, naming the datasheet page / table / figure."))


class LandPatternCheck(BaseModel):
    """Structured reply of the check pass."""
    corrected: FootprintExtraction = Field(description=(
        "The full extraction after checking — identical to the input wherever "
        "the datasheet confirms it."))
    changes: list[FieldCorrection] = Field(default_factory=list, description=(
        "One entry per changed value; empty when everything was confirmed."))
    notes: str | None = Field(default=None, description="Anything the checker could not verify.")


@dataclass
class LandPatternCheckResult:
    """Outcome of one check pass. ``extraction`` is always usable: the
    corrected one on success, the original on any failure."""
    ok: bool
    extraction: FootprintExtraction
    changed_fields: list[dict] = field(default_factory=list)
    claimed_changes: list[dict] = field(default_factory=list)
    notes: str | None = None
    error: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    wall_seconds: float = 0.0
    model: str = DEFAULT_EXTRACTION_MODEL

    def to_dict(self) -> dict:
        """JSON-ready form for checkpoints and the bench report."""
        return {
            "ok": self.ok, "error": self.error, "model": self.model,
            "changed_fields": self.changed_fields,
            "claimed_changes": self.claimed_changes, "notes": self.notes,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_creation_tokens": self.cache_creation_tokens,
            "wall_seconds": round(self.wall_seconds, 2),
            "extraction": self.extraction.model_dump(),
        }


# --- diffing ----------------------------------------------------------------


def _flatten(value: Any, path: str, out: dict[str, Any]) -> None:
    """Leaf paths of one geometry field. Pads are keyed by their number so a
    re-ordered list is not a change; coordinate pairs stay one leaf."""
    if isinstance(value, dict):
        for k, v in value.items():
            _flatten(v, f"{path}.{k}", out)
    elif isinstance(value, list) and value and all(
            isinstance(x, dict) and "number" in x for x in value):
        for item in value:
            _flatten({k: v for k, v in item.items() if k != "number"},
                     f"{path}[{item['number']}]", out)
    else:
        out[path] = value


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, abs_tol=_SAME_MM)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b, strict=True))
    return a == b


def _pad_paths(flat: dict[str, Any]) -> set[str]:
    return {p.split("]")[0] + "]" for p in flat if p.startswith("pads[")}


def diff_geometry(before: FootprintExtraction,
                  after: FootprintExtraction) -> list[dict]:
    """``[{field, before, after}]`` for every geometry leaf that differs.

    A pad that appears or disappears is one entry ``pads[<n>]`` with the
    whole pad (or ``None``) on each side, not one entry per leaf."""
    flat_b: dict[str, Any] = {}
    flat_a: dict[str, Any] = {}
    dump_b, dump_a = before.model_dump(), after.model_dump()
    for name in GEOMETRY_FIELDS:
        _flatten(dump_b.get(name), name, flat_b)
        _flatten(dump_a.get(name), name, flat_a)
    pads_b = {str(p["number"]): p for p in dump_b.get("pads") or []}
    pads_a = {str(p["number"]): p for p in dump_a.get("pads") or []}
    whole = {f"pads[{n}]" for n in set(pads_b) ^ set(pads_a)}
    changes = [
        {"field": f"pads[{n}]", "before": pads_b.get(n), "after": pads_a.get(n)}
        for n in sorted(set(pads_b) ^ set(pads_a))
    ]
    for path in sorted(set(flat_b) | set(flat_a)):
        if path.split("]")[0] + "]" in whole:
            continue
        old, new = flat_b.get(path), flat_a.get(path)
        if not _same(old, new):
            changes.append({"field": path, "before": old, "after": new})
    return changes


def _attach_reasons(changes: list[dict],
                    claimed: list[FieldCorrection]) -> list[dict]:
    """Give each real change the reason the model gave for the same path (or
    a parent path, e.g. ``pads[1]`` for ``pads[1].size_mm``)."""
    by_path = {c.field.replace(" ", ""): c.reason for c in claimed}
    out = []
    for ch in changes:
        path, reason = ch["field"], None
        while path and reason is None:
            reason = by_path.get(path)
            cut = max(path.rfind("."), path.rfind("["))
            path = path[:cut] if cut > 0 else ""
        out.append({**ch, "reason": reason})
    return out


# --- the call ---------------------------------------------------------------


def _user_prompt(original: FootprintExtraction, hint: str | None) -> str:
    text = (
        "Check this land-pattern extraction against the datasheet above. "
        "Confirm or correct every dimension.\n\n"
        "EXTRACTION (JSON):\n"
        + json.dumps(original.model_dump(), indent=1, sort_keys=True)
    )
    if hint:
        text += f"\n\nThe part is: {hint}. Check against that variant's package."
    return text


def _usage(response: Any) -> dict[str, int]:
    u = getattr(response, "usage", None)
    return {
        "input_tokens": getattr(u, "input_tokens", 0) or 0,
        "output_tokens": getattr(u, "output_tokens", 0) or 0,
        "cache_read_tokens": getattr(u, "cache_read_input_tokens", 0) or 0,
        "cache_creation_tokens": getattr(u, "cache_creation_input_tokens", 0) or 0,
    }


def _merge(original: FootprintExtraction,
           corrected: FootprintExtraction) -> FootprintExtraction:
    """The original with only its geometry fields taken from ``corrected``,
    re-validated so a bad combination fails here rather than downstream."""
    merged = original.model_dump()
    fixed = corrected.model_dump()
    for name in GEOMETRY_FIELDS:
        merged[name] = fixed.get(name)
    return FootprintExtraction.model_validate(merged)


def _apply(original: FootprintExtraction, parsed: LandPatternCheck,
           base: dict) -> LandPatternCheckResult:
    """Turn a parsed reply into a result, refusing one that dropped the land
    pattern outright (no pads and no ball grid where the original had one)."""
    corrected = parsed.corrected
    had_pattern = bool(original.pads) or original.ball_grid is not None
    if had_pattern and not corrected.pads and corrected.ball_grid is None:
        return LandPatternCheckResult(
            ok=False, extraction=original, **base,
            error="check pass returned no pads and no ball grid; kept the original")
    # SR-3184: the same frame as the first pass, whichever way the figure is drawn
    fixed, note = normalize_extraction_dict(corrected.model_dump())
    merged = _merge(original, corrected if note is None
                    else FootprintExtraction.model_validate(fixed))
    if note is not None:
        # SR-3200: _merge takes geometry only, so the normalizer's note is
        # appended to the first-pass notes here rather than lost
        prior = merged.notes
        merged = merged.model_copy(
            update={"notes": f"{prior} | {note}" if prior else note})
    claimed = [c.model_dump() for c in parsed.changes]
    return LandPatternCheckResult(
        ok=True, extraction=merged,
        changed_fields=_attach_reasons(diff_geometry(original, merged), parsed.changes),
        claimed_changes=claimed, notes=parsed.notes, **base)


def check_land_pattern(
    pdf_path: Path | str,
    original: FootprintExtraction,
    *,
    client: Any = None,
    model: str = DEFAULT_EXTRACTION_MODEL,
    effort: str = DEFAULT_EXTRACTION_EFFORT,
    max_tokens: int = DEFAULT_CHECK_MAX_TOKENS,
    part_number_hint: str | None = None,
    pdf_bytes: bytes | None = None,
    slice_pdf: bool = True,
) -> LandPatternCheckResult:
    """Run the check pass on one extraction. Never raises.

    ``pdf_bytes`` lets the caller pass exactly the bytes the first pass sent;
    otherwise they are rebuilt with :func:`.extractor.load_datasheet_bytes`
    (same slice as the first pass by default). ``client`` is an
    ``anthropic.Anthropic``; built lazily from the environment when omitted.
    """
    started = time.monotonic()
    base: dict[str, Any] = {"model": model}
    try:
        if pdf_bytes is None:
            from silkroute.parts.extraction.extractor import load_datasheet_bytes
            pdf_bytes = load_datasheet_bytes(pdf_path, slice_pdf=slice_pdf)
        if client is None:
            import anthropic
            client = anthropic.Anthropic()
        response = client.messages.parse(
            model=model,
            max_tokens=max_tokens,
            thinking={"type": "adaptive"},
            output_config={"effort": effort},
            system=[{"type": "text", "text": CHECK_SYSTEM_PROMPT,
                     "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": [
                {"type": "document", "source": {
                    "type": "base64", "media_type": "application/pdf",
                    "data": base64.standard_b64encode(pdf_bytes).decode("ascii")}},
                {"type": "text", "text": _user_prompt(original, part_number_hint)},
            ]}],
            output_format=LandPatternCheck,
        )
    except Exception as e:
        return LandPatternCheckResult(
            ok=False, extraction=original, model=model,
            error=f"{type(e).__name__}: {getattr(e, 'message', e)}",
            wall_seconds=time.monotonic() - started)
    base.update(_usage(response))
    base["wall_seconds"] = time.monotonic() - started
    parsed = getattr(response, "parsed_output", None)
    if not isinstance(parsed, LandPatternCheck):
        stop = getattr(response, "stop_reason", "?")
        return LandPatternCheckResult(
            ok=False, extraction=original, **base,
            error=("parsed_output is not a LandPatternCheck — the model refused "
                   f"or was cut off (stop_reason {stop})"))
    try:
        return _apply(original, parsed, base)
    except Exception as e:
        return LandPatternCheckResult(
            ok=False, extraction=original, **base,
            error=f"check reply could not be applied: {type(e).__name__}: {e}")
