"""Opt-in land-pattern check pass for the Phase 10b footprint extractor (SR-3176).

After :func:`.extractor.extract_footprint_dims` returns, a second call shows
the model its own extracted land pattern (as JSON) beside the same datasheet
pages the first pass read, and asks it to confirm or correct every dimension
against the printed values. The reply is structured output
(:class:`.wire.WireLandPatternCheck`): the corrected geometry plus the list of
fields it changed and why. It is not a corrected :class:`FootprintExtraction`:
that schema is over the API's limits (#576). A dimension the reply leaves out
keeps its first-pass value.

Only the land-pattern geometry is taken from the reply (:data:`GEOMETRY_FIELDS`
— body, pitch, pads, exposed pad, ball grid, or the package drawing the lands
are calculated from). Pin names / classifications and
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

import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from silkrein.parts.extraction.datasheet_pages import SentPages, load_datasheet_pages
from silkrein.parts.extraction.evidence import check_citations
from silkrein.parts.extraction.extractor import document_message
from silkrein.parts.extraction.model_config import (
    DEFAULT_EXTRACTION_EFFORT,
    DEFAULT_EXTRACTION_MODEL,
)
from silkrein.parts.extraction.model_reply import ask
from silkrein.parts.extraction.models import FootprintExtraction
from silkrein.parts.extraction.pad_frame import normalize_extraction_dict
from silkrein.parts.extraction.pdf_text import PdfText
from silkrein.parts.extraction.wire import (
    WireExposedPad,
    WireGeometry,
    WireLandPatternCheck,
    citations,
    drawing_dimensions,
    geometry_fields,
    mask_opening,
)

__all__ = [
    "CHECK_SYSTEM_PROMPT", "GEOMETRY_FIELDS", "FieldCorrection",
    "LandPatternCheck", "LandPatternCheckResult", "check_land_pattern",
    "diff_geometry",
]

DEFAULT_CHECK_MAX_TOKENS = 32000

# The FootprintExtraction fields a check pass may change.
GEOMETRY_FIELDS: tuple[str, ...] = (
    "body_mm", "pitch_mm", "pads", "exposed_pad", "ball_grid", "package_drawing",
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
- exposed_pad and ball_grid, when present. An exposed pad's size_mm is its copper; \
mask_opening_mm is the smaller solder mask opening of a "solder mask defined" pad
- package_drawing's min / nom / max, when there are no pads

COORDINATE FRAME
- Millimetres, 3 decimals, typical (nominal) value of a min/typ/max range.
- Origin at the package centre, viewed from the top: +X to the right, +Y DOWN. \
Do not rotate the figure to make X the long axis.
- position_mm is the pad CENTRE; size_mm is [extent along X, extent along Y] \
in that same frame.
- The reply writes a pad as x, y (its position_mm) and w, h (its size_mm), and \
an exposed pad's mask_opening_mm as mask_opening. [] says that all its copper is \
open, and removes an opening the extraction has; repeat one you confirmed.
- In a dual-row package (DIP, SOIC, SOP, TSSOP, DFN) the rows sit at -X and \
+X however the datasheet draws them, pin 1 is the top pin of the left row, and \
pins count down the left row and back up the right row. In a quad package pin 1 is the top \
pin of the left side and pins count counter-clockwise.

RULES
- Change a value only when the datasheet prints a different one, or when the \
value breaks the frame above. Never change a value because it looks unusual.
- Keep every pad the extraction has unless the datasheet shows it does not \
exist; keep pad numbers as the datasheet labels them.
- Do not touch pin names or pin functions — they are not part of this check.
- Return every pad, every exposed pad and the ball grid, identical to the input \
wherever you confirmed them, and one dimensions entry for each printed value you \
checked, with its text exactly as printed and its page in the attached file. A \
dimension you leave out keeps its value.
- List one entry in changes for every value you changed, with the field path \
(e.g. "pitch_mm", "body_mm.width", "pads[1].position_mm", \
"exposed_pad.size_mm"), the old and new value as text, and a one-line reason \
naming the datasheet page or table.
- If you confirmed everything, return the geometry unchanged and an empty \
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
    """A check reply holding a whole extraction. No longer what the model is asked
    for (:class:`.wire.WireLandPatternCheck` is); still accepted from a client."""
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
    # The printed text and page behind each checked dimension, and what a person
    # should look at. Same shape as ExtractionResult's.
    citations: list[dict] = field(default_factory=list)
    review_reasons: list[str] = field(default_factory=list)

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
            "citations": self.citations, "review_reasons": self.review_reasons,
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
                    claimed: list[Any]) -> list[dict]:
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


def _user_prompt(original: FootprintExtraction, hint: str | None,
                 sent: SentPages | None = None) -> str:
    text = (
        "Check this land-pattern extraction against the datasheet above. "
        "Confirm or correct every dimension.\n\n"
        "EXTRACTION (JSON):\n"
        + json.dumps(original.model_dump(), indent=1, sort_keys=True)
    )
    if hint:
        text += f"\n\nThe part is: {hint}. Check against that variant's package."
    return text + (sent.note() if sent else "")


def _evidence(parsed: Any, sent: SentPages | None, pdf_path: Path | str) -> dict[str, Any]:
    """Citations and review reasons of a reply, with the datasheet's own pages."""
    if sent is None or not isinstance(parsed, WireLandPatternCheck):
        return {}
    cited = [{**c, "page": sent.original(c["page"])} for c in citations(parsed.corrected)]
    cited, reasons = check_citations(cited, PdfText(pdf_path), sent.pages)
    return {"citations": cited, "review_reasons": reasons}


def _merge(original: FootprintExtraction,
           corrected: FootprintExtraction) -> FootprintExtraction:
    """The original with only its geometry fields taken from ``corrected``,
    re-validated so a bad combination fails here rather than downstream."""
    merged = original.model_dump()
    fixed = corrected.model_dump()
    for name in GEOMETRY_FIELDS:
        merged[name] = fixed.get(name)
    if merged["package_drawing"] is None and not (merged["pads"] or merged["ball_grid"]):
        merged["package_drawing"] = original.model_dump()["package_drawing"]
    return FootprintExtraction.model_validate(merged)


def _checked_opening(before: list[float] | None, reply: WireExposedPad,
                     notes: list[str]) -> list[float] | None:
    """The exposed pad's solder mask opening after a check that read ``before``.

    Every reply has the field, so an empty or full-copper opening is an answer:
    there is none (#789). Only one that cannot be read leaves ``before`` in place,
    where the checked copper still holds it, and ``notes`` says which.
    """
    unusable: list[str] = []
    opening = mask_opening(reply, unusable)
    if not unusable or not before:
        return opening
    fits = all(o <= c + _SAME_MM for o, c in zip(before, (reply.w, reply.h), strict=True))
    outcome = "was kept" if fits else "does not fit it either, and all the copper was left open"
    notes.append(
        f"the opening of {before[0]:g} x {before[1]:g} mm of the first reading {outcome}")
    return before if fits else None


def _corrected(original: FootprintExtraction, geometry: WireGeometry
               ) -> tuple[FootprintExtraction, list[str]]:
    """The original with every dimension and land the reply gives."""
    fields, notes = geometry_fields(geometry, original.pins, original.pin_count)
    out = original.model_dump()
    out["body_mm"] = {**(out["body_mm"] or {}), **fields.pop("body_mm", {})} or None
    out["pads"] = [p.model_dump() for p in fields["pads"]]
    ep = fields["exposed_pad"]
    if ep is not None:
        # a reply that is only about sizes must not lose the pad's number and net
        first = out["exposed_pad"] or {}
        ep = {k: first.get(k) if v is None else v for k, v in ep.model_dump().items()}
        ep["mask_opening_mm"] = _checked_opening(
            first.get("mask_opening_mm"), geometry.exposed_pad[0], notes)
    out["exposed_pad"] = ep
    grid = fields["ball_grid"]
    if grid is not None:
        out["ball_grid"] = grid.model_dump()
    elif geometry.ball_grid and out["ball_grid"]:
        # the reply confirmed the matrix without repeating pitch and ball size
        notes.clear()
        out["ball_grid"] |= geometry.ball_grid[0].model_dump()
    elif not geometry.ball_grid:
        out["ball_grid"] = None
    if "pitch_mm" in fields:
        out["pitch_mm"] = fields["pitch_mm"]
    if out["package_drawing"] and not out["pads"]:
        out["package_drawing"] |= {k: v.model_dump()
                                   for k, v in drawing_dimensions(geometry).items()}
    return FootprintExtraction.model_validate(out), notes


def _apply(original: FootprintExtraction, parsed: LandPatternCheck | WireLandPatternCheck,
           base: dict) -> LandPatternCheckResult:
    """Turn a parsed reply into a result, refusing one that dropped the land
    pattern outright (no pads and no ball grid where the original had one)."""
    if isinstance(parsed, WireLandPatternCheck):
        corrected, dropped = _corrected(original, parsed.corrected)
        base = {**base, "review_reasons": [*base.get("review_reasons", []), *dropped]}
    else:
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
        claimed_changes=claimed, notes=parsed.notes or None, **base)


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
    otherwise they are rebuilt as the first pass built them, from the same
    ``part_number_hint`` (:func:`.datasheet_pages.load_datasheet_pages`). ``client`` is an
    ``anthropic.Anthropic``; built lazily from the environment when omitted.
    """
    started = time.monotonic()
    base: dict[str, Any] = {"model": model}
    sent: SentPages | None = None
    try:
        if pdf_bytes is None:
            sent = load_datasheet_pages(pdf_path, slice_pdf=slice_pdf,
                                        part_number=part_number_hint)
            pdf_bytes = sent.data
    except Exception as e:      # pypdf raises many types on a broken page
        return LandPatternCheckResult(
            ok=False, extraction=original, model=model,
            error=f"{type(e).__name__}: {e}", wall_seconds=time.monotonic() - started)
    reply = ask(
        client,
        model=model,
        max_tokens=max_tokens,
        thinking={"type": "adaptive"},
        output_config={"effort": effort},
        system=[{"type": "text", "text": CHECK_SYSTEM_PROMPT,
                 "cache_control": {"type": "ephemeral"}}],
        messages=document_message(
            pdf_bytes, _user_prompt(original, part_number_hint, sent)),
        output_format=WireLandPatternCheck,
    )
    base.update(reply.usage, wall_seconds=time.monotonic() - started)
    parsed, error = reply.parsed, reply.error
    if error is None and not isinstance(parsed, (LandPatternCheck, WireLandPatternCheck)):
        error = f"the reply is not a LandPatternCheck but a {type(parsed).__name__}"
    if error is not None:
        return LandPatternCheckResult(ok=False, extraction=original, error=error, **base)
    try:
        return _apply(original, parsed, {**base, **_evidence(parsed, sent, pdf_path)})
    except Exception as e:
        return LandPatternCheckResult(
            ok=False, extraction=original, **base,
            error=f"check reply could not be applied: {type(e).__name__}: {e}")
