#!/usr/bin/env python3
"""Per-fixture evaluation reports for the sch_gd pipeline outputs.

For every hand-authored reference fixture this:
  1. runs the sch_gd pipeline (``run_on_spec``),
  2. serializes its OWN geometry to ``<fixture>.kicad_sch`` + renders ``<fixture>.png``,
  3. writes ``<fixture>.md`` with the full statistics for evaluation:
       - per-stage scorecard metrics (group / place / pack_snap / templates /
         classify / route / power / serialize) with the hand-GOLD reference,
       - the production-scored violation breakdown of the serialized artifact
         (by tier + kind + location + description) — the actionable "what to fix",
       - the diagnostics decision trace (counts + fragile/near-threshold calls).
  4. writes ``INDEX.md`` — the cross-fixture summary table + gap-to-gold.

Outputs under ``renders/sch_gd_eval_<YYYYMMDD>/`` (date-stamped per repo rule).

Usage:
    python3 scripts/sch_gd_eval_report.py [--no-render] [--fixture NAME]
"""
from __future__ import annotations

import argparse
import collections
import json
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
_PKG = _REPO / "kicad_mcp"
if str(_PKG) not in sys.path:
    sys.path.insert(0, str(_PKG))

from kicad_mcp.authoring.pcb_writer import parse_spec                       # noqa: E402
from kicad_mcp.authoring.sch.boundary_score import score_schematic          # noqa: E402
from kicad_mcp.authoring.sch_gd.glue import run_on_spec                     # noqa: E402
from kicad_mcp.authoring.sch_gd.scorecard import (                          # noqa: E402
    hand_reference_metrics, score_stages,
)
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file          # noqa: E402

FIXTURES = _PKG / "tests" / "datasets" / "hand_authored_references"
FIXTURE_NAMES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]

_STAGE_ORDER = ["group", "place", "pack_snap", "templates",
                "classify", "route", "power", "serialize"]


def _find_kicad_cli() -> str | None:
    for c in ("kicad-cli",
              "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"):
        if shutil.which(c) or Path(c).exists():
            return c
    return None


def _render(kcli: str, sch: Path, out_png: Path) -> bool:
    """sch → PDF (kicad-cli) → PNG (sips). Best-effort; returns success."""
    pdf = out_png.with_suffix(".pdf")
    try:
        subprocess.run([kcli, "sch", "export", "pdf", "-o", str(pdf), str(sch)],
                       check=True, capture_output=True, timeout=120)
        if shutil.which("sips"):
            subprocess.run(["sips", "-s", "format", "png", "--out", str(out_png), str(pdf)],
                           check=True, capture_output=True, timeout=60)
            return out_png.exists()
    except Exception:
        return False
    return False


def _fmt_metrics(m: dict) -> list[str]:
    out = []
    for k, v in m.items():
        if k == "by_kind":
            continue  # rendered separately
        out.append(f"    - {k}: {v}")
    return out


def _violation_section(score) -> list[str]:
    """Markdown for the production-scored violations, grouped by tier."""
    lines: list[str] = []
    lines.append(f"**lex (lethal, hard, soft, cosmetic) = {score.lex_tuple()}**")
    lines.append("")
    for tier_name, bucket in (("LETHAL", score.lethal), ("HARD", score.hard),
                              ("SOFT", score.soft), ("COSMETIC", score.cosmetic)):
        lines.append(f"### {tier_name} ({len(bucket)})")
        if not bucket:
            lines.append("_none_")
            lines.append("")
            continue
        by_kind = collections.Counter(v.kind.value for v in bucket)
        lines.append("by kind: " + ", ".join(f"`{k}`×{c}" for k, c in by_kind.most_common()))
        lines.append("")
        # Full detail for lethal/hard (actionable); summary-only for soft/cosmetic.
        if tier_name in ("LETHAL", "HARD"):
            for v in bucket:
                loc = f"({v.location[0]:.1f}, {v.location[1]:.1f})"
                lines.append(f"- `{v.kind.value}` @ {loc} — {v.description}")
        else:
            for v in sorted(bucket, key=lambda v: v.kind.value)[:12]:
                loc = f"({v.location[0]:.1f}, {v.location[1]:.1f})"
                lines.append(f"- `{v.kind.value}` @ {loc} — {v.description}")
            if len(bucket) > 12:
                lines.append(f"- … (+{len(bucket) - 12} more)")
        lines.append("")
    return lines


def _diag_section(diag) -> list[str]:
    lines: list[str] = []
    summary = diag.summary()
    lines.append("Decision counts by (component, rule, decision):")
    lines.append("")
    for (comp, rule, dec), n in sorted(summary.items()):
        lines.append(f"    - {comp} / {rule} / {dec}: {n}")
    anomalies = diag.anomalies()
    lines.append("")
    lines.append(f"Fragile / near-threshold decisions ({len(anomalies)}):")
    if not anomalies:
        lines.append("    (none)")
    for r in anomalies[:15]:
        lines.append(f"    - {r.component}:{r.subject} {r.decision} ({r.rule}) "
                     f"frag={r.fragility():.2f} — {r.rationale}")
    return lines


def _fixture_report(name: str, outdir: Path, kcli: str | None) -> dict:
    """Build one fixture's artifacts + report. Returns a summary row for INDEX."""
    spec = json.loads((FIXTURES / name / "spec.json").read_text())
    circuit = parse_spec(spec, strict=False)
    hand = FIXTURES / name / "hand_wired.kicad_sch"
    res = run_on_spec(spec)

    sch_path = outdir / f"{name}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, sch_path, paper="A4")
    score = score_schematic(sch_path, spec=circuit, detect_net_merge=True)
    stages = {s.stage: s for s in score_stages(res, spec, hand_sch=hand if hand.exists() else None)}
    gold = hand_reference_metrics(circuit, hand) if hand.exists() else None

    png_ok = False
    if kcli is not None:
        png_ok = _render(kcli, sch_path, outdir / f"{name}.png")

    ser_lex = score.lex_tuple()
    light_lex = stages["serialize"].metrics.get("light_pool_lex")
    gold_lex = gold["serialized_lex"] if gold else None
    gap = stages["serialize"].metrics.get("fidelity_gap")

    # ---- write per-fixture markdown ----
    L: list[str] = []
    L.append(f"# sch_gd evaluation — {name}")
    L.append("")
    L.append(f"- date: {date.today()}")
    L.append(f"- parts: {len(res.positions)}  ·  nets: {len(res.net_render)}")
    L.append(f"- artifact: `{name}.kicad_sch`" + (f"  ·  render: `{name}.png`" if png_ok else "  ·  (render skipped)"))
    L.append("")
    L.append("## Summary")
    L.append(f"- **serialized lex** (production scorer, what SHIPS): `{ser_lex}`")
    L.append(f"- light-pool lex (what the pipeline GATES on): `{light_lex}`")
    L.append(f"- fidelity gap (serialized − light; HARD the gate is blind to): `{gap}`")
    if gold_lex is not None:
        beats = ser_lex <= gold_lex
        L.append(f"- hand **GOLD** lex (target): `{gold_lex}`  →  beats gold: **{'yes' if beats else 'no'}**")
        L.append(f"- gap to gold (per tier): `{tuple(s - g for s, g in zip(ser_lex, gold_lex))}`")
    L.append("")

    L.append("## Per-stage metrics")
    for st in _STAGE_ORDER:
        s = stages.get(st)
        if s is None:
            continue
        L.append(f"### {st}")
        L.extend(_fmt_metrics(s.metrics))
        if s.reference:
            L.append(f"    - _reference_: {s.reference}")
        if s.notes:
            L.append(f"    - _note_: {s.notes}")
    L.append("")

    L.append("## Violations (production scorer on the serialized artifact)")
    L.extend(_violation_section(score))

    by_kind = stages["serialize"].metrics.get("by_kind") or {}
    if by_kind:
        L.append("### all-tier kind histogram")
        for k, c in sorted(by_kind.items(), key=lambda kv: -kv[1]):
            L.append(f"    - {k}: {c}")
        L.append("")

    L.append("## Diagnostics (decision trace)")
    L.extend(_diag_section(res.diag))
    L.append("")

    (outdir / f"{name}.md").write_text("\n".join(L) + "\n")

    return {
        "name": name, "parts": len(res.positions),
        "ser": ser_lex, "light": light_lex, "gold": gold_lex,
        "gap_hard": gap[1] if gap else None,
        "beats": (ser_lex <= gold_lex) if gold_lex is not None else None,
        "png": png_ok,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-render", action="store_true", help="skip PNG rendering")
    ap.add_argument("--fixture", help="single fixture by name")
    args = ap.parse_args()

    outdir = _REPO / "renders" / f"sch_gd_eval_{date.today():%Y%m%d}"
    outdir.mkdir(parents=True, exist_ok=True)
    kcli = None if args.no_render else _find_kicad_cli()
    if not args.no_render and kcli is None:
        print("(kicad-cli not found — rendering skipped; stats still written)")

    names = [args.fixture] if args.fixture else FIXTURE_NAMES
    rows = []
    for name in names:
        if not (FIXTURES / name / "spec.json").exists():
            print(f"{name}: no spec.json — skipped")
            continue
        row = _fixture_report(name, outdir, kcli)
        rows.append(row)
        print(f"{row['name']:22} ser={str(row['ser']):>16} gold={str(row['gold']):>16} "
              f"gap(hard)={row['gap_hard']} beats={row['beats']} "
              f"{'render✔' if row['png'] else ''}")

    # ---- INDEX.md ----
    idx: list[str] = [f"# sch_gd evaluation index — {date.today()}", ""]
    idx.append("Per-fixture reports: each `<fixture>.md` has per-stage metrics, the "
               "production-scored violation breakdown, and the diagnostics trace.")
    idx.append("")
    idx.append("| fixture | parts | serialized lex | GOLD (hand) | gap·hard | beats |")
    idx.append("|---|--:|---|---|--:|:--:|")
    for r in rows:
        idx.append(f"| [{r['name']}]({r['name']}.md) | {r['parts']} | `{r['ser']}` | "
                   f"`{r['gold']}` | {r['gap_hard']} | {'✅' if r['beats'] else '—'} |")
    idx.append("")
    idx.append("Columns: **serialized lex** = production score of the shipped artifact "
               "(lethal, hard, soft, cosmetic); **GOLD** = the hand_wired reference "
               "(the target); **gap·hard** = HARD violations the light-pool gate is "
               "blind to; **beats** = serialized ≤ GOLD.")
    (outdir / "INDEX.md").write_text("\n".join(idx) + "\n")
    print(f"\nreports written to {outdir}")


if __name__ == "__main__":
    main()
