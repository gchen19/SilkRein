"""Phase 19 — datasheet PDF → draft :class:`~.schema.LayoutRecipe` extractor.

The sensitivity study (design/datasheet_intent_sensitivity_program_2026-06-17.md)
found the **datasheet→recipe** step is the highest-leverage stage of the
placement pipeline, and the two-part extraction prototype mapped exactly what is
recoverable from where:

* **text** (PIN FUNCTIONS / APPLICATIONS) → the *mechanical* fields (pin_map,
  companions, currents, GND pour) — ~100% reliable;
* the **layout figure** → ``side_hint`` octants (only when the figure is a
  *labelled* placement diagram, TI-style) and the guard/keepout *structure*
  (any figure); an *unlabelled* copper-artwork figure (ADI-style) yields
  structure but NOT per-component sides.

So this orchestrator asks one vision+text pass for a :class:`RecipeExtraction`
that carries both, plus a self-reported ``figure_type`` gate so the consumer
knows whether to trust the sides. It mirrors the established dual-mode pattern
(:mod:`.datasheet_extract`): pass ``payload=`` and the **agent acts as the VLM**
(hermetic, no API — used by the tests and the agent-in-the-loop path), or leave
it ``None`` to call the model live on the PDF.

The parser (:func:`recipe_from_payload`) and the grader (:func:`grade_recipe`)
are pure — no API, no board — so an extraction can be assembled and scored
against a hand recipe entirely offline.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field
from silkroute.layout.authoring.recipes.schema import SIDE_OCTANTS, LayoutRecipe

DEFAULT_MODEL = "claude-opus-4-8"

# Layout-section patterns for page slicing (the figure + layout-guidelines text).
# Reuses the page_finder primitives; kept here so page_finder stays untouched.
LAYOUT_OUTLINE_PATTERNS: tuple[str, ...] = (
    r"\bpcb\s+layout\b", r"\bboard\s+layout\b", r"\blayout\s+guidelines?\b",
    r"\blayout\s+example\b", r"\blayout\s+recommendations?\b",
    r"\blayout\s+considerations?\b", r"\brecommended\s+layout\b",
    r"\blayout\s+and\s+", r"\bpower\s+supply\s+layout\b",
)
LAYOUT_TEXT_MARKERS: tuple[str, ...] = (
    "PCB Layout", "Board Layout", "Layout Guidelines", "Layout Example",
    "Layout Recommendation", "Layout Considerations", "Recommended Layout",
    "Recommended DFN Layout", "Recommended PCB Layout",
)


def find_recipe_pages(pdf_path: "str | Path") -> Optional[list[int]]:
    """0-indexed pages a recipe needs: PIN FUNCTIONS (pin_map) ∪ APPLICATIONS
    (companions, currents) ∪ LAYOUT (the figure + layout guidelines). Reuses
    page_finder's outline+text heuristics; returns ``None`` if nothing matches
    (caller falls back to the naive front+back slice)."""
    from pypdf import PdfReader
    from silkroute.parts.extraction.page_finder import (
        find_application_pages,
        find_pinout_pages,
        find_section_ranges_from_outline,
        find_section_ranges_from_text,
        merge_overlapping_ranges,
        ranges_to_page_indices,
    )
    pdf_path = Path(pdf_path)
    pages: set[int] = set()
    for finder in (find_pinout_pages, find_application_pages):
        got = finder(pdf_path)
        if got:
            pages.update(got)
    try:
        reader = PdfReader(str(pdf_path))
        lr = find_section_ranges_from_outline(reader, LAYOUT_OUTLINE_PATTERNS)
        if not lr:
            lr = find_section_ranges_from_text(reader, LAYOUT_TEXT_MARKERS,
                                               follow_pages=3)
        pages.update(ranges_to_page_indices(merge_overlapping_ranges(lr)))
    except Exception:  # noqa: BLE001
        pass
    return sorted(pages) or None

# Net-role synonyms: the figure/text often names the pin (IN/OUT) where a recipe
# uses the rail role (VIN/VOUT). Normalised on BOTH sides of the grader so a
# naming difference is not scored as an error.
_ROLE_SYNONYMS = {"IN": "VIN", "OUT": "VOUT", "VDD": "VIN", "VCC": "VIN"}


def _norm_role(r: Optional[str]) -> Optional[str]:
    if r is None:
        return None
    return _ROLE_SYNONYMS.get(r.upper(), r.upper())


# --- the VLM/agent output schema --------------------------------------------

class CompanionSlot(BaseModel):
    net_role: str = Field(description="role of the net the part sits on, e.g. "
                          "VIN, VOUT, SET, SW, FB, BST")
    role: str = Field(description="what the part IS: decouple | bulk | output | "
                      "boot | inductor | pullup | resistor")
    side_hint: Optional[str] = Field(
        default=None,
        description="side of the IC the FIGURE places it on — one of "
        "N NE E SE S SW W NW (board frame, up=N). ONLY set this when the figure "
        "is a LABELLED placement diagram you can actually read the side from; "
        "leave null for unlabelled copper-artwork figures (honest null).")
    max_dist_mm: Optional[float] = Field(
        default=None, description="proximity budget in mm if the text demands "
        "'as close as possible'/'directly at the pin'; else null")
    gnd_stitch: bool = Field(
        default=False, description="true if its ground ties to the GND plane / "
        "star ground / via field")


class KeepoutSlot(BaseModel):
    aggressor: str = Field(description="the noisy/high-current net to keep away")
    victims: list[str] = Field(default_factory=list,
                               description="sensitive nets kept clear of it")


class GuardRingSlot(BaseModel):
    net: str = Field(description="the net the equipotential ring is held at "
                     "(the shield potential, e.g. VOUT/OUT)")
    encircle: str = Field(description="the high-impedance role being encircled "
                          "(e.g. SET)")
    both_sides: bool = Field(default=True)


class PourSlot(BaseModel):
    net_role: str
    shape: str = Field(default="plane", description="plane | island | split | slot")


class RecipeExtraction(BaseModel):
    """The complete recipe read off a datasheet's text + layout figure."""
    part_value_regex: str = Field(description="regex matching the IC part value, "
                                  "e.g. 'LT3045' or 'BQ2562[02]'")
    pin_map: dict[str, str] = Field(
        default_factory=dict,
        description="net_role → IC pin NUMBER, from the PIN FUNCTIONS table")
    companions: list[CompanionSlot] = Field(default_factory=list)
    keepout: Optional[KeepoutSlot] = None
    guard_ring: Optional[GuardRingSlot] = None
    pours: list[PourSlot] = Field(default_factory=list)
    currents: dict[str, float] = Field(
        default_factory=dict,
        description="net_role → stated load/output current in AMPS (from the "
        "electrical table); omit a role if no current is stated")
    figure_type: str = Field(
        default="none",
        description="the layout figure's kind: 'labelled' (refdes/net labels "
        "printed → sides trustworthy), 'artwork' (unlabelled copper → sides NOT "
        "recoverable), or 'none' (no layout figure found)")
    notes: str = Field(default="", description="ambiguities, figure-vs-text "
                       "mismatches, low-confidence fields")


# --- pure: payload → LayoutRecipe -------------------------------------------

def recipe_from_payload(payload: "dict | RecipeExtraction", *,
                        name: str = "extracted") -> LayoutRecipe:
    """Pure: a VLM/agent payload → a :class:`LayoutRecipe`. Hermetic (no API).

    Drops a ``side_hint`` that isn't a valid octant, and — the honest gate —
    strips ALL side_hints when ``figure_type`` is not ``'labelled'`` (an
    artwork/none figure cannot give trustworthy sides; the study's finding,
    enforced mechanically so a hopeful model can't leak guesses through).
    """
    if isinstance(payload, RecipeExtraction):
        payload = payload.model_dump()
    p = dict(payload)
    trust_sides = str(p.get("figure_type", "none")).lower() == "labelled"

    companions = []
    for c in p.get("companions", []):
        sh = c.get("side_hint")
        if not trust_sides or sh not in SIDE_OCTANTS:
            sh = None
        comp = {"net_role": c["net_role"], "role": c.get("role", "decouple")}
        if sh is not None:
            comp["side_hint"] = sh
        if c.get("max_dist_mm") is not None:
            comp["max_dist_mm"] = c["max_dist_mm"]
        if c.get("gnd_stitch"):
            comp["gnd_stitch"] = True
        companions.append(comp)

    d: dict[str, Any] = {
        "part_match": {"value_regex": p.get("part_value_regex", "")},
        "name": name,
        "pin_map": {str(k): str(v) for k, v in (p.get("pin_map") or {}).items()},
        "companions": companions,
        "pours": [{"net_role": q["net_role"], "shape": q.get("shape", "plane")}
                  for q in p.get("pours", [])],
    }
    if p.get("keepout"):
        d["keepout"] = {"aggressor": p["keepout"]["aggressor"],
                        "victims": list(p["keepout"].get("victims", []))}
    if p.get("guard_ring"):
        g = p["guard_ring"]
        d["guard_ring"] = {"net": g["net"], "encircle": g["encircle"],
                           "both_sides": bool(g.get("both_sides", True))}
    # currents → wide_nets carrying current_a (where the conductor check reads it)
    wn = [{"net_role": r, "current_a": float(a)}
          for r, a in (p.get("currents") or {}).items()]
    if wn:
        d["wide_nets"] = wn
    return LayoutRecipe.from_dict(d)


# --- live (or payload) extraction -------------------------------------------

@dataclass
class RecipeExtractionResult:
    ok: bool
    pdf_path: str
    recipe: Optional[LayoutRecipe] = None
    figure_type: str = "none"
    notes: str = ""
    error: Optional[str] = None
    sliced_pages: Optional[list[int]] = None   # 1-indexed pages sent (None=naive slice)
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = DEFAULT_MODEL


def _pdf_block(data: bytes) -> dict:
    b64 = base64.standard_b64encode(data).decode("ascii")
    return {"type": "document", "source": {"type": "base64",
            "media_type": "application/pdf", "data": b64}}


def _sliced_pdf_bytes(pdf: Path) -> tuple[bytes, Optional[list[int]]]:
    """Slice the PDF to the recipe-relevant pages (pinout ∪ applications ∪
    layout), falling back to the naive front+back slice. Returns (bytes,
    pages_1indexed_or_None) so the caller can report what it sent."""
    from silkroute.parts.extraction.pdf_slicer import slice_datasheet, slice_to_pages
    pages = find_recipe_pages(pdf)
    if pages:
        return slice_to_pages(pdf, pages), [p + 1 for p in pages]
    return slice_datasheet(pdf), None


def build_recipe_prompt(part: str, components: "list[str]") -> str:
    comp = ", ".join(components) if components else "every passive around the IC"
    return (
        f"This is the datasheet for {part}. Produce a placement LayoutRecipe.\n"
        f"Companions to locate: {comp}.\n\n"
        "Do the TEXT extraction FIRST and UNCONDITIONALLY — it does not depend on "
        "any figure. Even if there is no usable layout figure, you MUST still return "
        "the full text-derived recipe:\n"
        "  • pin_map — REQUIRED: from the PIN FUNCTIONS / PIN CONFIGURATION table, map "
        "EVERY functional net role to its IC pin NUMBER (e.g. VIN→1, SET→7). Never "
        "leave pin_map empty when a pin table is present.\n"
        "  • companions — each part's net_role + role + gnd_stitch, + max_dist_mm when "
        "the text demands 'as close as possible' / 'directly at the pin'.\n"
        "  • pours (GND plane, exposed-pad) and per-net load CURRENTS in amps from the "
        "electrical table.\n"
        "  • GUARD RING (equipotential ring around a high-Z node: the net it's held at "
        "+ what it encircles) and KEEPOUT (a noisy net to keep sensitive nets away "
        "from) — both from the layout-guidelines TEXT.\n"
        "THEN, separately, handle the FIGURE for side_hints only. Classify it: "
        "figure_type='labelled' ONLY if refdes/net names are printed on it so you can "
        "read which part sits where; 'artwork' if it is unlabelled copper; 'none' if "
        "absent. If 'labelled', set each companion's side_hint octant (N/NE/E/SE/S/SW/"
        "W/NW, as drawn, up=N). If NOT 'labelled', leave every side_hint null — but "
        "this NEVER reduces the text extraction above; still return pin_map, "
        "companions, pours, currents, guard_ring, keepout in full.\n"
        "Be honest: null/omit only what the datasheet genuinely does not state."
    )


def extract_recipe(
    pdf_path: "str | Path", part: str, components: "list[str]", *,
    name: str = "extracted", client: Any = None, model: str = DEFAULT_MODEL,
    max_tokens: int = 12000, payload: "dict | RecipeExtraction | None" = None,
) -> RecipeExtractionResult:
    """Extract a draft :class:`LayoutRecipe` from a datasheet PDF.

    Two modes (mirroring :func:`.datasheet_extract.extract_datasheet_ref`):
    * ``payload=`` given — the agent acted as the VLM; parse it, no API call;
    * otherwise — call the model live on ``pdf_path`` (an ``anthropic.Anthropic``
      ``client`` is built if not supplied, reading ``ANTHROPIC_API_KEY``).
    Never raises: failures come back as ``ok=False`` with ``error`` set.
    """
    pdf = Path(pdf_path)
    sliced_pages = None
    try:
        if payload is None:
            import anthropic  # local: only the live path needs it
            if client is None:
                client = anthropic.Anthropic()
            pdf_bytes, sliced_pages = _sliced_pdf_bytes(pdf)
            resp = client.messages.parse(
                model=model, max_tokens=max_tokens,
                thinking={"type": "adaptive"},   # reason over figure+text before emitting
                messages=[{"role": "user", "content": [
                    _pdf_block(pdf_bytes),
                    {"type": "text", "text": build_recipe_prompt(part, components)},
                ]}],
                output_format=RecipeExtraction,
            )
            payload = (resp.parsed_output if hasattr(resp, "parsed_output")
                       else resp.parsed)
            usage = getattr(resp, "usage", None)
            in_tok = getattr(usage, "input_tokens", 0) if usage else 0
            out_tok = getattr(usage, "output_tokens", 0) if usage else 0
        else:
            in_tok = out_tok = 0
        if isinstance(payload, RecipeExtraction):
            ft, notes = payload.figure_type, payload.notes
        else:
            ft = str(payload.get("figure_type", "none"))
            notes = str(payload.get("notes", ""))
        recipe = recipe_from_payload(payload, name=name)
        return RecipeExtractionResult(
            ok=True, pdf_path=str(pdf), recipe=recipe, figure_type=ft,
            notes=notes, sliced_pages=sliced_pages,
            input_tokens=in_tok, output_tokens=out_tok, model=model)
    except Exception as e:  # noqa: BLE001 — never-raises contract
        return RecipeExtractionResult(
            ok=False, pdf_path=str(pdf), error=f"{type(e).__name__}: {e}",
            model=model)


# --- round-trip: extracted recipe → board → score --------------------------

def evaluate_recipe(spec: dict, recipe: LayoutRecipe, out_dir: "str | Path", *,
                    project_name: str = "extracted",
                    extra_lib_symbols: "Optional[dict]" = None,
                    placer: Any = None) -> dict:
    """Close the loop: BUILD a board from ``spec`` driven by ``recipe`` and SCORE
    it with the datasheet-intent rubric. Answers "does this (possibly auto-
    extracted) recipe actually produce a sane board?".

    Returns ``{ok, placement_score, copper_score, has_copper, guard_ring,
    drc_errors, pcb}``. Heavy imports are local so importing this module stays
    light. Never raises — failures come back as ``{ok: False, error: ...}``.
    """
    from pathlib import Path as _P

    from silkroute.authoring.authoring import build_project
    from silkroute.layout.authoring.pcb_writer import parse_spec
    from silkroute.layout.authoring.recipes import bind_recipe
    from silkroute.layout.authoring.recipes.datasheet_intent import score_datasheet_intent
    try:
        circ = parse_spec(spec, strict=True)
        bound = bind_recipe(circ, recipe)[0]
        kw: dict[str, Any] = dict(place_board=True, layout_recipes=[recipe])
        if extra_lib_symbols:
            kw["extra_lib_symbols"] = extra_lib_symbols
        if placer is not None:
            kw["placer"] = placer
        res = build_project(spec, _P(out_dir), project_name=project_name, **kw)
        pcb = _P(res["files"]["pcb"])
        sc = score_datasheet_intent(pcb, bound, circ)
        guard = next((c for c in sc.checks if c.archetype == "guard_ring"), None)
        # DRC via kicad-cli, best-effort (skip if cli unavailable)
        drc_errors = None
        try:
            from silkroute.core.cli import KiCadCli
            rep = KiCadCli().drc(pcb, schematic_parity=False, rules_from=pcb)
            viol = rep.report.get("violations", [])
            drc_errors = sum(1 for v in viol if v.get("severity") == "error")
        except Exception:  # noqa: BLE001
            pass
        def _r(v):  # tolerate None scores (e.g. an empty/degenerate recipe)
            return round(v, 3) if isinstance(v, (int, float)) else None
        return {"ok": True, "placement_score": _r(sc.placement_score),
                "copper_score": _r(sc.copper_score),
                "has_copper": sc.has_copper,
                "guard_ring": (_r(guard.margin) if guard else None),
                "drc_errors": drc_errors, "pcb": str(pcb)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


# --- grading: draft recipe vs a hand recipe ---------------------------------

def grade_recipe(draft: LayoutRecipe, gold: LayoutRecipe) -> dict:
    """Field-by-field accuracy of an extracted recipe vs a hand recipe.

    Normalises role synonyms (IN↔VIN, OUT↔VOUT) so naming isn't scored as error.
    Splits the scorecard the way the prototype found the work splits: MECHANICAL
    fields (pin_map, companion identity, currents, pours) vs FIGURE/JUDGMENT
    fields (side_hint, keepout, guard_ring). Returns per-field hit/total + lists.
    """
    out: dict[str, Any] = {}

    # pin_map (mechanical)
    dp = {_norm_role(k): str(v) for k, v in draft.pin_map.items()}
    gp = {_norm_role(k): str(v) for k, v in gold.pin_map.items()}
    pin_hit = sum(1 for k, v in gp.items() if dp.get(k) == v)
    out["pin_map"] = {"hit": pin_hit, "total": len(gp),
                      "missing": [k for k, v in gp.items() if dp.get(k) != v]}

    # companion identity = (net_role, role) (mechanical)
    dco = {(_norm_role(c.net_role), c.role) for c in draft.companions}
    gco = {(_norm_role(c.net_role), c.role) for c in gold.companions}
    out["companions"] = {"hit": len(dco & gco), "total": len(gco),
                         "extra": sorted(map(str, dco - gco)),
                         "missed": sorted(map(str, gco - dco))}

    # side_hint (figure) — over the gold companions that carry one
    dsh = {_norm_role(c.net_role): c.side_hint for c in draft.companions}
    gsh = [(_norm_role(c.net_role), c.side_hint)
           for c in gold.companions if c.side_hint]
    sh_hit = sum(1 for nr, sh in gsh if dsh.get(nr) == sh)
    out["side_hint"] = {"hit": sh_hit, "total": len(gsh),
                        "draft_emitted": sum(1 for c in draft.companions
                                             if c.side_hint)}

    # keepout (judgment)
    if gold.keepout:
        gk_v = {_norm_role(v) for v in gold.keepout.victims}
        dk = draft.keepout
        out["keepout"] = {
            "aggressor_ok": bool(dk) and _norm_role(dk.aggressor) == _norm_role(gold.keepout.aggressor),
            "victim_hit": len({_norm_role(v) for v in dk.victims} & gk_v) if dk else 0,
            "victim_total": len(gk_v)}

    # guard_ring (judgment / figure-structure)
    if gold.guard_ring:
        dg = draft.guard_ring
        out["guard_ring"] = {
            "present": bool(dg),
            "net_ok": bool(dg) and _norm_role(dg.net) == _norm_role(gold.guard_ring.net),
            "encircle_ok": bool(dg) and _norm_role(dg.encircle) == _norm_role(gold.guard_ring.encircle)}

    # pours (mechanical-ish)
    dpo = {_norm_role(p.net_role) for p in draft.pours}
    gpo = {_norm_role(p.net_role) for p in gold.pours}
    out["pours"] = {"hit": len(dpo & gpo), "total": len(gpo),
                    "extra": sorted(map(str, dpo - gpo))}

    return out
