"""Phase 19 D2 — derive a :class:`~.datasheet_placement.DatasheetRef` from a
datasheet *layout figure* with a VLM (the "derive layout from a datasheet" half).

A datasheet's "Layout Recommendation" figure (SLVSCK4A Fig 39) shows where each
companion sits around the IC. This module reads that figure and emits the same
relative placement (component → angle + normalized radius from the IC) the
hand-encoded reference carries — so the placement driver (D1) and the oracle can
consume an *extracted* reference, not just a hand-typed one.

Design (opt-in + verifiable, per the kickoff):
* the VLM **proposes** the reference from the image;
* :func:`verify_extraction` scores it against a known-good reference up to a
  global rotation (the figure may be drawn rotated — only the *relative*
  arrangement matters, since the same reference drives placement AND scoring);
* a human render-check is the final confirm.

The VLM call mirrors the established extractor pattern
(:mod:`kicad_mcp.extraction.circuit_extractor`): an ``anthropic.Anthropic``
client + ``messages.parse`` with a Pydantic ``output_format``. The pure parser
(:func:`ref_from_payload`) and the verifier are hermetic — they need no API, so
the agent can act as the VLM (supply ``payload=`` directly) and still verify.

Angle convention matches the oracle: 0°=East, 90°=North (up), 180°=West,
270°=South (down), measured in the figure **as drawn** (don't mentally rotate).
"""
from __future__ import annotations

import base64
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from .datasheet_placement import DatasheetRef, DatasheetSlot, _wrap180

DEFAULT_MODEL = "claude-opus-4-8"

_MEDIA = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
          ".gif": "image/gif", ".webp": "image/webp"}


class FigureSlot(BaseModel):
    """One component's position read off the layout figure."""
    net_role: str = Field(description="the role of the net it sits on, e.g. "
                          "VOUT, VIN, SW, FB, CC, EN — match the role names given")
    role: str = Field(description="what the component IS: output | bulk | "
                      "decouple | inductor | resistor | pullup | boot")
    angle_deg: float = Field(description="angle from the IC centre, degrees: "
                             "0=right(East), 90=up(North), 180=left(West), "
                             "270=down(South), measured in the figure as drawn")
    radius_norm: float = Field(default=1.5, description="distance from the IC "
                               "centre as a multiple of the IC's half-size "
                               "(~1.5-2.5 for a hugging companion)")


class FigureExtraction(BaseModel):
    name: str = Field(description="a short id for this reference")
    source: str = Field(description="the figure this encodes, e.g. "
                        "'SLVSCK4A Figure 39'")
    slots: list[FigureSlot] = Field(default_factory=list)


def build_extraction_prompt(part: str, components: "list[str]") -> str:
    """The user prompt: identify each companion's angle + radius off the IC."""
    comp = ", ".join(components) if components else "every passive around the IC"
    return (
        f"This is a PCB layout-recommendation figure for {part}. The large part "
        f"in the middle is the IC. For each companion component ({comp}), report "
        "its position RELATIVE TO THE IC CENTRE as it is drawn in this figure:\n"
        "  - angle_deg: 0=right (East), 90=up (North), 180=left (West), "
        "270=down (South). Measure the figure AS DRAWN — do not rotate it.\n"
        "  - radius_norm: distance from the IC centre as a multiple of the IC's "
        "own half-size (a cap hugging the IC is ~1.5-2.5).\n"
        "  - net_role + role: which power/signal net it's on and what it is.\n"
        "Return one slot per companion. If several components share a role "
        "(e.g. three output caps), report each — they may sit at slightly "
        "different angles/radii."
    )


def ref_from_payload(payload: "dict | FigureExtraction", *,
                     name: Optional[str] = None,
                     source: Optional[str] = None) -> DatasheetRef:
    """Pure: a VLM payload (dict or :class:`FigureExtraction`) → a
    :class:`DatasheetRef`. Hermetic — no API. ``name``/``source`` override the
    payload's."""
    if isinstance(payload, FigureExtraction):
        payload = payload.model_dump()
    d = dict(payload)
    if name is not None:
        d["name"] = name
    if source is not None:
        d["source"] = source
    return DatasheetRef.from_dict(d)


def _image_block(path: Path) -> dict:
    suffix = path.suffix.lower()
    media = "application/pdf" if suffix == ".pdf" else _MEDIA.get(suffix)
    if media is None:
        raise ValueError(f"unsupported figure type {suffix!r} "
                         f"(use {', '.join(_MEDIA)} or .pdf)")
    data = base64.standard_b64encode(path.read_bytes()).decode("ascii")
    block_type = "document" if suffix == ".pdf" else "image"
    return {"type": block_type, "source": {"type": "base64",
            "media_type": media, "data": data}}


def extract_datasheet_ref(
    figure: "str | Path", part: str, components: "list[str]", *,
    name: str = "extracted", source: str = "",
    client: Any = None, model: str = DEFAULT_MODEL, max_tokens: int = 4096,
    payload: "dict | FigureExtraction | None" = None,
) -> DatasheetRef:
    """Read a layout figure and return a :class:`DatasheetRef`.

    Two modes:
    * ``payload=`` given — parse it (the agent acted as the VLM); no API call.
    * otherwise — call the VLM on ``figure`` (a PNG/JPG image or a PDF page).
      ``client`` is an optional pre-built ``anthropic.Anthropic`` (else one is
      constructed, reading ``ANTHROPIC_API_KEY``).
    """
    if payload is not None:
        return ref_from_payload(payload, name=name, source=source)

    import anthropic  # local: only needed for the live path
    if client is None:
        client = anthropic.Anthropic()
    fig = Path(figure)
    resp = client.messages.parse(
        model=model, max_tokens=max_tokens,
        messages=[{"role": "user", "content": [
            _image_block(fig),
            {"type": "text", "text": build_extraction_prompt(part, components)},
        ]}],
        output_format=FigureExtraction,
    )
    parsed = resp.parsed_output if hasattr(resp, "parsed_output") else resp.parsed
    return ref_from_payload(parsed, name=name, source=source)


def verify_extraction(extracted: DatasheetRef, gold: DatasheetRef,
                      *, step_deg: float = 1.0) -> dict:
    """Score an extracted reference against a known-good one **up to a global
    rotation** (the figure may be drawn rotated; only the relative arrangement
    matters). Grid-searches the rotation offset that best aligns the extraction's
    angles to the gold's over the slots they share, and reports the residual.

    Returns ``{matched, best_rotation_deg, mean_residual_deg, max_residual_deg,
    per_slot:[...]}``. A small ``mean_residual_deg`` (≲15°) ⇒ the extraction
    faithfully reproduced the figure's arrangement."""
    pairs = []
    for s in extracted.slots:
        g = gold.slot(s.net_role, s.role)
        if g is not None:
            pairs.append((s, g))
    if not pairs:
        return {"matched": 0, "best_rotation_deg": 0.0,
                "mean_residual_deg": None, "max_residual_deg": None,
                "per_slot": []}

    best = None
    n = int(round(360.0 / step_deg))
    for k in range(n):
        theta = k * step_deg
        errs = [_wrap180(s.angle_deg + theta - g.angle_deg) for s, g in pairs]
        mean = sum(errs) / len(errs)
        if best is None or mean < best[1]:
            best = (theta, mean, errs)
    theta, mean, errs = best
    return {
        "matched": len(pairs),
        "best_rotation_deg": round(theta % 360.0, 1),
        "mean_residual_deg": round(mean, 1),
        "max_residual_deg": round(max(errs), 1),
        "per_slot": [
            {"net_role": s.net_role, "role": s.role,
             "extracted_angle": s.angle_deg, "gold_angle": g.angle_deg,
             "residual_deg": round(e, 1)}
            for (s, g), e in zip(pairs, errs)],
    }
