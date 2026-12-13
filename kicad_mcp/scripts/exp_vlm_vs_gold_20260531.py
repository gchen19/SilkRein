#!/usr/bin/env python3
"""VLM-vs-gold structured-defect audit of the sch_gd renders (legibility oracle).

For each hand-wired fixture: render OURS (default pipeline) and the GOLD (hand-drawn
reference) of the SAME netlist, crop each TIGHTLY to its circuit region (geometry
mm-bbox -> px, so the model sees the schematic, not 90% whitespace + frame), and ask
Claude (vision) to list the concrete, FIXABLE LAYOUT defects in ours RELATIVE to gold,
in a FIXED taxonomy mapped to generator levers. Output is structured (not a scalar) so
it's a correction signal + the raw material to distill consistent layout RULES.

Records a reviewable markdown report + JSON. Run with the file-only key:
  ANTHROPIC_API_KEY="$(cat ~/.secrets/anthropic_key)" \
    /home/user/SilkRoute/kicad_mcp/.venv/bin/python scripts/exp_vlm_vs_gold_20260531.py
"""
from __future__ import annotations

import base64
import json
import sys
import time
from pathlib import Path
from typing import List, Literal

from pydantic import BaseModel, Field

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from PIL import Image  # noqa: E402

from kicad_mcp.authoring.sch_gd.glue import run_on_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file  # noqa: E402
from kicad_mcp.rendering import render_schematic  # noqa: E402
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch  # noqa: E402
from kicad_mcp.scratch_dir import scratch_dir  # noqa: E402

FXD = REPO / "tests" / "datasets" / "hand_authored_references"
OUT_DOC = REPO.parent / "design" / "sch_gd_vlm_audit_2026-05-31.md"
OUT_JSON = REPO.parent / "design" / "sch_gd_vlm_audit_2026-05-31.json"
CROP_DIR = REPO.parent / "renders" / "sch_gd_review_2026-05-30" / "_vlm_crops"
MODEL = "claude-opus-4-8"
DPI = 220
PAD_MM = 4.0

FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]

# Fixed taxonomy — each maps to a generator lever / rule family.
DefectType = Literal[
    "diagonal_wire",            # non-orthogonal segment (hard)
    "power_symbol_orientation", # VCC not up / GND not down / glyph points wrong way
    "power_glyph_proliferation",# many power symbols where a rail/consolidation belongs
    "label_collision",          # net label overlaps pin text / body / other text
    "label_side",               # label on wrong side / extends into the body
    "annotation_collision",     # refdes/value text overlaps another glyph/text
    "annotation_placement",     # refdes/value far from part or ambiguous owner
    "part_alignment",           # parts/decaps not aligned (should share a row/column)
    "crowding",                 # elements jammed into a small area; needs spread
    "wire_crossing",            # avoidable inter-net wire crossing
    "wire_bends",               # convoluted / excessive-bend routing
    "pin_stub_rake",            # a wire runs along/over a chip's pin field
    "signal_flow",              # not left->right / inputs-left outputs-right
    "decap_placement",          # decoupling cap not adjacent to the pin it bypasses
    "other",
]


class Defect(BaseModel):
    type: DefectType = Field(description="defect category from the fixed taxonomy")
    severity: Literal["hard", "soft"] = Field(
        description="hard = categorically illegal/never-acceptable; soft = legibility")
    element: str = Field(description="the specific element(s): refdes, pin, net label, e.g. 'C5', 'U1 pin 3', 'VDD_3V3 label'")
    problem: str = Field(description="what is wrong in OURS, concretely")
    gold_does: str = Field(description="what the GOLD reference does instead for the same thing")
    fix: str = Field(description="a specific, actionable fix (a placement/orientation/routing move)")


class FixtureAudit(BaseModel):
    overall: str = Field(description="one-sentence gestalt of ours vs gold legibility")
    defects: List[Defect] = Field(description="the concrete fixable layout defects, most important first")


SYSTEM = """You are a senior PCB design reviewer auditing an AUTO-GENERATED schematic against a HAND-DRAWN reference ("gold") of the SAME circuit. Both render the IDENTICAL netlist — every part and connection is the same. The gold was drawn by a skilled engineer; treat it as the correct target.

Your job: identify concrete, FIXABLE LAYOUT defects in the generated schematic, judged RELATIVE to the gold. Focus ONLY on layout/legibility/convention — placement, orientation, routing, labels, annotation, crowding, flow. Do NOT report electrical or netlist differences (there are none). Do NOT invent defects; only report what you can see. Be specific about WHICH element and WHAT the gold does differently. Each defect must map to a fix an automated layout tool could apply. Order defects by importance. Prefer a few high-confidence defects over many speculative ones."""


def crop_circuit(sch: Path, out_png: Path) -> Path:
    """Render `sch` at DPI and crop tightly to its circuit region (geometry bbox)."""
    tmp = scratch_dir(prefix="exp_vlm_vs_gold_") / "full.png"
    r = render_schematic(sch, tmp, dpi=DPI)
    if not r.get("ok"):
        raise RuntimeError(f"render failed: {r.get('reason')}")
    pool = build_pool_from_sch(sch)
    boxes = [o.bbox for o in pool.iter_obstacles()]
    x0 = min(b[0] for b in boxes) - PAD_MM
    y0 = min(b[1] for b in boxes) - PAD_MM
    x1 = max(b[2] for b in boxes) + PAD_MM
    y1 = max(b[3] for b in boxes) + PAD_MM
    s = DPI / 25.4
    im = Image.open(tmp).convert("RGB")
    W, H = im.size
    box = (max(0, int(x0 * s)), max(0, int(y0 * s)), min(W, int(x1 * s)), min(H, int(y1 * s)))
    im.crop(box).save(out_png)
    return out_png


def b64(p: Path) -> str:
    return base64.standard_b64encode(Path(p).read_bytes()).decode("ascii")


def audit(client, name: str) -> dict:
    d = CROP_DIR / name
    d.mkdir(parents=True, exist_ok=True)
    spec = json.loads((FXD / name / "spec.json").read_text())
    res = run_on_spec(spec)
    ours_sch = d / "ours.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, ours_sch, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    ours_png = crop_circuit(ours_sch, d / "ours_crop.png")
    gold_png = crop_circuit(FXD / name / "hand_wired.kicad_sch", d / "gold_crop.png")

    started = time.monotonic()
    resp = client.messages.parse(
        model=MODEL, max_tokens=4000,
        system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
        messages=[{
            "role": "user",
            "content": [
                {"type": "text", "text": f"Circuit: {name}. FIRST image = GOLD (hand-drawn reference, correct). SECOND image = OURS (generated, under review). List the fixable layout defects in OURS relative to GOLD."},
                {"type": "text", "text": "GOLD (reference):"},
                {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64(gold_png)}},
                {"type": "text", "text": "OURS (under review):"},
                {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64(ours_png)}},
            ],
        }],
        output_format=FixtureAudit,
    )
    elapsed = time.monotonic() - started
    parsed: FixtureAudit = resp.parsed_output
    return {
        "fixture": name,
        "ok": parsed is not None,
        "overall": parsed.overall if parsed else None,
        "defects": [d.model_dump() for d in parsed.defects] if parsed else [],
        "wall_s": round(elapsed, 1),
        "in_tok": resp.usage.input_tokens,
        "out_tok": resp.usage.output_tokens,
    }


def main():
    import anthropic
    client = anthropic.Anthropic()
    results = []
    for name in FIXTURES:
        print(f"[{name}] auditing ...", flush=True)
        try:
            r = audit(client, name)
        except Exception as e:  # noqa
            r = {"fixture": name, "ok": False, "error": repr(e), "defects": []}
        results.append(r)
        n = len(r.get("defects", []))
        print(f"  -> {'OK' if r.get('ok') else 'FAIL'} {n} defects "
              f"({r.get('wall_s','?')}s, {r.get('out_tok','?')} out-tok)", flush=True)

    OUT_JSON.write_text(json.dumps(results, indent=2))

    # markdown report
    from collections import Counter
    lines = ["# sch_gd VLM-vs-gold layout audit — 2026-05-31",
             "",
             f"Model: `{MODEL}` · gold-anchored · tight-cropped @ {DPI}dpi · structured fixable defects.",
             "Both images per fixture render the identical netlist; defects are LAYOUT-only, judged vs the hand-drawn gold.",
             ""]
    tax = Counter()
    for r in results:
        lines.append(f"## {r['fixture']}")
        if not r.get("ok"):
            lines.append(f"- (audit failed: {r.get('error')})\n")
            continue
        lines.append(f"_{r['overall']}_  ({len(r['defects'])} defects, {r.get('wall_s')}s)\n")
        for i, d in enumerate(r["defects"], 1):
            tax[d["type"]] += 1
            lines.append(f"{i}. **[{d['severity']}] {d['type']}** — `{d['element']}`")
            lines.append(f"   - problem: {d['problem']}")
            lines.append(f"   - gold: {d['gold_does']}")
            lines.append(f"   - fix: {d['fix']}")
        lines.append("")
    lines.append("## Defect-type frequency (across fixtures)")
    for t, c in tax.most_common():
        lines.append(f"- {t}: {c}")
    OUT_DOC.write_text("\n".join(lines))
    print(f"\nwrote {OUT_DOC}\nwrote {OUT_JSON}")
    print("top defect types:", dict(tax.most_common()))


if __name__ == "__main__":
    main()
