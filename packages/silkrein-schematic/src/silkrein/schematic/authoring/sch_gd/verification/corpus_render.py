"""Render the sch_gd corpus to PNG WITH per-fixture diagnostics sidecars.

Promoted from scratch/render_corpus_20260610.py after the 2026-06-10 review:
the corpus renders were being eyeballed with no way to tell whether a visible
defect (wire-on-body, wire-on-pin, wire-on-wire) was a detector blind spot, a
tolerated soft-tier finding, or an ungated lethal. Every render now ships with
the scorer's verdict on the EXACT emitted artifact, so the next review can
pair each PNG with what the pipeline knew about it.

For each corpus fixture: emit via the recorded auto-select combo (reproduces
production byte-identically, fast), write .kicad_sch + .kicad_pro, render to
PNG, then score the emitted file with the production boundary scorer and write:

- ``<fixture>.diag.json`` — combo, lex tuple, and EVERY violation (tier, kind,
  location, overlap area, description). Machine-readable, diffable run-to-run.
- ``DIAG.md`` — one summary table for the whole run (fixture | combo | lex |
  defect kinds), the first thing to read alongside the PNGs.

Usage (from the repo's kicad_mcp/ dir, venv python):

    python -m silkrein.schematic.authoring.sch_gd.verification.corpus_render [label]

``label`` defaults to a YYYYMMDD-HHMMSS timestamp (CLAUDE.md: date-stamp every
render folder; same-label re-runs overwrite history). Output goes under
``kicad_mcp/renders/streamline/corpus-<label>/``.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path


def _violation_record(tier_name: str, v) -> dict:
    return {
        "tier": tier_name,
        "kind": getattr(v.kind, "value", str(v.kind)),
        "items": list(v.items),
        "overlap_area_mm2": round(v.overlap_area_mm2, 4),
        "location": list(v.location) if v.location else None,
        "description": v.description,
    }


def diagnose(sch_path: Path, spec, *, ink_overlaps: bool = True,
             plain_crossing_soft: bool = False) -> dict:
    """Score one emitted .kicad_sch with the production boundary scorer and
    return the JSON-ready diagnostics dict (lex + full violation list).

    EVERY opt-in eyeball-truth detector is ON here (annotation stacks,
    overlay shorts, pin-text piles, glyph piercing) — the diag sidecar's
    whole job is to show what a human reviewer flags, even where the
    production lex (selection/floor) doesn't consult those kinds yet
    (2026-06-12 review: 'clean' renders hid exactly these classes). The
    diag lex is therefore a SUPERSET of the production lex — compare
    same-flag runs, not diag-vs-production.

    ``plain_crossing_soft`` (#966) is for a reader of a finished sheet that the rule
    layout drew (``sch/plain_crossing.py``); the search engine never passes it."""
    from silkrein.schematic.authoring.sch.boundary_score import score_schematic

    # SR-1534-SR-1536: ``ink_overlaps=False`` is the EMIT pipeline's frame (the
    # in-_run_once rescue/lever guards in glue pass it) — see
    # glue._ship_frame_lex_cost. Passed only when False so the default call's
    # kwargs stay exactly ``schematic_inspect.EYEBALL_SCORE_KWARGS``.
    # SR-1605 / SR-2036 / SR-2165 / SR-2177 / SR-2059: the wire-detour, wire-across-flag,
    # caption-crowding, struck-label and glyph-into-own-pin reporters ride the
    # same switch — OFF in that frame.
    pinned = ({} if ink_overlaps
              else {"detect_ink_overlaps": False, "detect_wire_detours": False,
                    "detect_wire_across_flag": False,
                    "detect_label_crossed_by_foreign_wire": False,
                    "detect_caption_crowding": False,
                    "detect_label_struck_by_own_wire": False,
                    "detect_glyph_into_own_pin": False,
                    "detect_frame_through_body": False,
                    "detect_wire_along_own_pin": False,
                    # SR-3383: follows ``wire_through_lead.IN_SHIP_FRAMES``.
                    "detect_wire_through_lead": None,
                    "detect_lead_through_label": False,
                    "detect_split_wire_crossings": False})
    if plain_crossing_soft:
        pinned["plain_crossing_soft"] = True
    sc = score_schematic(sch_path, spec=spec,
                         detect_net_merge_pins=True,
                         detect_overlay_short=True,
                         detect_annotation_stack=True,
                         detect_pin_text_pile=True,
                         detect_glyph_pierce=True,
                         detect_divider_floaters=True,
                         detect_text_eclipse=True,
                         detect_outside_sheet=True,
                         # SR-1870: the caption ruler (SR-1289), honest since SR-1802
                         # — 4 HARD + 17 SOFT over the 101 routine goldens,
                         # zero phantoms at HARD. EYEBALL-only; the production/
                         # selector lens keeps ``score_schematic``'s False
                         # default until SR-1781. Mirrored in
                         # ``schematic_inspect.EYEBALL_SCORE_KWARGS``, which
                         # ``test_schematic_inspect_lens_1439`` ties to this
                         # call. NOTE this function is also the legibility
                         # floor's AND the rescue ladder's measurement lens
                         # (``legibility_floor`` / ``registry_rescue`` import
                         # it), so a flag added here moves those gates — which
                         # is why SR-1870 split the benign half of the caption
                         # ruler into its own kind; see the kwargs dict in
                         # ``schematic_inspect`` for the full warning.
                         detect_wire_through_caption=True,
                         # SR-1626 reporter: ink frame only (pinned calls skip it).
                         detect_unnamed_glyph_short=True,
                         faithful_pin_text=True,
                         # SR-2036 reporter: rides the same switch as the detours.
                         # SR-2165 reporter: a caption crowding another part.
                         **{"detect_wire_detours": True,
                            "detect_wire_across_flag": True,
                            # SR-2461 reporter: a foreign wire across a plain
                            # label's text, perpendicular to it.
                            "detect_label_crossed_by_foreign_wire": True,
                            "detect_caption_crowding": True,
                            # SR-2177 reporter: a label struck by its own wire.
                            "detect_label_struck_by_own_wire": True,
                            # SR-2015/SR-2059 reporter: a power glyph drawn back
                            # along the pin it sits on.
                            "detect_glyph_into_own_pin": True,
                            # SR-2599 reporter: a frame border through a body.
                            "detect_frame_through_body": True,
                            # SR-2755 reporter: a wire drawn back along its
                            # own pin line to the body edge.
                            "detect_wire_along_own_pin": True,
                            # SR-3383 reporter: a foreign wire across a small
                            # part's lead.
                            "detect_wire_through_lead": True,
                            # #559 reporter: a two-pin part's lead through a label.
                            "detect_lead_through_label": True,
                            # SR-3140 reporter: a crossing with one wire split
                            # AT the crossing point.
                            "detect_split_wire_crossings": True, **pinned})
    violations = []
    for tier_name in ("lethal", "hard", "soft", "cosmetic"):
        violations.extend(_violation_record(tier_name, v)
                          for v in getattr(sc, tier_name))
    return {"lex": list(sc.lex_tuple()), "violations": violations}


def render_corpus(label: str | None = None) -> Path:
    from silkrein.core.authoring.project_writer import build_pro
    from silkrein.core.rendering import render_schematic
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec
    from silkrein.schematic.authoring.sch_gd.verification import golden
    from silkrein.schematic.authoring.sch_gd.verification.netlist import _sheet_uuid_from_sch

    label = label or datetime.now().strftime("%Y%m%d-%H%M%S")
    # anchor at <repo>/kicad_mcp/renders regardless of cwd
    renders_root = golden.PKG_ROOT / "renders" / "streamline"
    out = renders_root / f"corpus-{label}"
    out.mkdir(parents=True, exist_ok=True)

    fixtures = golden.list_fixtures()
    print(f"rendering {len(fixtures)} fixtures -> {out}")
    rows, fail = [], []
    for fx in fixtures:
        try:
            combo = json.loads(golden._combo_path(fx).read_text()).get("combo", {})
            sch_text = golden.emit_fixed(fx, combo)
            sch_path = out / f"{fx}.kicad_sch"
            sch_path.write_text(sch_text)
            uuid = _sheet_uuid_from_sch(sch_text) or "00000000-0000-0000-0000-000000000000"
            build_pro(out / f"{fx}.kicad_pro", sheet_uuid=uuid, project_name=fx)

            spec = parse_spec(golden.load_spec(fx), strict=False)
            diag = {"fixture": fx, "combo": combo, **diagnose(sch_path, spec)}
            (out / f"{fx}.diag.json").write_text(json.dumps(diag, indent=2) + "\n")

            r = render_schematic(sch_path, out / f"{fx}.png", dpi=150)
            ok = bool(r.get("ok"))
            lex = tuple(diag["lex"])
            kinds: dict[str, int] = {}
            for v in diag["violations"]:
                k = f"{v['tier']}:{v['kind']}"
                kinds[k] = kinds.get(k, 0) + 1
            rows.append((fx, combo, lex, kinds, ok))
            marker = "OK " if ok else "REND-FAIL"
            print(f"  {marker} {fx:34s} lex={lex} combo={combo or '{}'}")
            if not ok:
                fail.append(fx)
        except Exception as e:
            print(f"  ERR  {fx:34s} {e!r}")
            fail.append(fx)

    lines = [
        f"# Corpus render diagnostics — {label}",
        "",
        "Scored on the EXACT emitted artifact next to each PNG (production",
        "boundary scorer, default detector flags = the canonical lethal surface).",
        "Full per-violation detail in each `<fixture>.diag.json`.",
        "",
        "| fixture | combo | lex (L,H,S,C) | defects |",
        "|---|---|---|---|",
    ]
    for fx, combo, lex, kinds, ok in rows:
        kind_str = "; ".join(f"{k} x{n}" for k, n in sorted(kinds.items())) or "clean"
        combo_str = ",".join(sorted(combo)) or "default"
        note = "" if ok else " **(render failed)**"
        lines.append(f"| {fx}{note} | {combo_str} | {lex} | {kind_str} |")
    (out / "DIAG.md").write_text("\n".join(lines) + "\n")

    print(f"\nDONE: {len(rows)} scored, {len(fail)} failed -> {out}")
    if fail:
        print("failed:", fail)
    return out


if __name__ == "__main__":
    render_corpus(sys.argv[1] if len(sys.argv) > 1 else None)
