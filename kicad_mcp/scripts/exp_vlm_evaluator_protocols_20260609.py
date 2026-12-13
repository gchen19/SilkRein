#!/usr/bin/env python3
"""VLM-as-evaluator protocol experiment (Phase 17 datasheet fidelity, 2026-06-09).

Prior sessions found absolute VLM scoring of layouts Goodhart-able and low-value.
This experiment measures, on PLANTED placement defects with known ground truth,
which evaluator protocol actually detects them:

  P-abs  — absolute 0-10 "datasheet adherence" score on a single render (control;
           the old way).
  P-pair — forced A/B/tie choice between two renders against the datasheet
           figure, both presentation orders (position-bias check) + a null pair
           (identical images; an honest evaluator says tie).
  P-dev  — structured deviation extraction (fixed taxonomy mapped to placement
           levers) on a single render vs the figure. Detection = the planted
           defect is named; false positives counted on the clean board.
  V1     — golden placement-graph extraction from the DATASHEET FIGURE ALONE
           (one-shot ingestion; moves the VLM out of the eval loop entirely —
           the graph becomes a deterministic objective).

Planted defects (renders/phase17/vlm-eval-exp-20260609/):
  bq_bootcap_flung — BQ25622 boot cap C8 (100nF) moved to the bottom-left corner
                     (the real historical bug, ~17 mm from BTST/SW).
  t6_inductor_flung — TPS61235 L1 (2.2uH) moved to the top-left corner.
  t6_r1_flung      — natural defect: the pre-fix baseline (100k CC resistor ~15 mm
                     out, board ~46% larger).

Run:
  ANTHROPIC_API_KEY="$(cat ~/.secrets/anthropic_key)" \
    .venv/bin/python scripts/exp_vlm_evaluator_protocols_20260609.py
"""
from __future__ import annotations

import base64
import json
import re
import sys
import time
from pathlib import Path

import anthropic

REPO = Path(__file__).resolve().parent.parent
RENDERS = REPO / "renders" / "phase17" / "vlm-eval-exp-20260609"
BASE = REPO / "renders" / "phase17" / "datasheet-fidelity-baseline-20260609"
FIGS = REPO.parent / "design" / "datasheet_layout_snips_2026-06-08"
OUT_JSON = REPO.parent / "design" / "vlm_evaluator_protocols_2026-06-09.json"

MODEL = "claude-opus-4-8"
N = 3

PARTS = {
    "bq": {
        "fig": FIGS / "bq25622_layout-76.png",
        "fig_note": ("TI BQ25622 datasheet Figure 11-2 (top of page): 'Layout "
                     "Example: Top Layer'. The charger IC sits centre with PMID "
                     "caps top, CVBUS top-left, CREGN left, inductor L1 + SW right, "
                     "SYS caps right edge, CBAT bottom. The boot (BTST) cap is on "
                     "the board's opposite side under the IC."),
        "good": RENDERS / "bq_good.png",
        "defects": {"bq_bootcap_flung": "the 100nF boot cap (C8) sits in the "
                                        "bottom-left corner ~17mm from its BTST/SW pins"},
    },
    "t6": {
        "fig": FIGS / "tps61235p_layout-27.png",
        "fig_note": ("TI TPS61235P datasheet Figure 39 'Layout Recommendation': "
                     "boost IC centre, inductor L top-centre over the SW pour, VIN "
                     "caps C1/C4 left, output caps C2 bank right, the small "
                     "FB/CC/EN resistor-capacitor network bottom-centre on the "
                     "AGND island, PGND plane with via arrays."),
        "good": RENDERS / "t6_good.png",
        "defects": {
            "t6_inductor_flung": "the 2.2uH inductor (L1) sits in the top-left "
                                 "corner far from the SW pin",
            "t6_r1_flung": "the 100k compensation resistor (R1) sits ~15mm from "
                           "the IC in an otherwise-empty bottom half (board ~46% "
                           "oversized)",
        },
    },
}

RENDER_CAVEAT = (
    "The candidate render is an UNROUTED placement check-plot: copper pours are "
    "unfilled (no red/blue copper), pads are pink, text labels overlap at this "
    "scale — judge COMPONENT PLACEMENT (who sits where relative to the IC), not "
    "routing, pour shapes, or text cosmetics. Components carry value labels "
    "(10uF, 2.2uH, 100k...) — match parts to the figure by FUNCTION/VALUE, not "
    "by reference designator."
)

DEV_TAXONOMY = """Output ONLY a JSON object:
{"deviations": [
   {"type": "<component_flung | wrong_side_of_ic | too_far_from_pin |
              board_area_excessive | rotation_untidy | other>",
    "component": "<value/function, e.g. '100nF boot cap'>",
    "expected": "<where the datasheet figure puts it>",
    "observed": "<where the render puts it>",
    "severity": "<major|minor>"}],
 "verdict": "<faithful|deviates>"}
List ONLY placement deviations you are confident about (an empty list is a valid
answer). Do not pad the list."""


def b64(p: Path) -> str:
    return base64.standard_b64encode(p.read_bytes()).decode("ascii")


def img(p: Path) -> dict:
    return {"type": "image",
            "source": {"type": "base64", "media_type": "image/png", "data": b64(p)}}


def ask(client, content, max_tokens=2500):
    for attempt in range(3):
        try:
            r = client.messages.create(model=MODEL, max_tokens=max_tokens,
                                       messages=[{"role": "user", "content": content}])
            return r.content[0].text, r.usage
        except anthropic.APIStatusError as e:
            if attempt == 2:
                raise
            time.sleep(15 * (attempt + 1))


def parse_json(text):
    m = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    raw = m[-1] if m else None
    if raw is None:
        b, e = text.find("{"), text.rfind("}")
        raw = text[b:e + 1] if b != -1 and e > b else None
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def p_abs(client, part, cfg, results):
    for tag, png in [("good", cfg["good"])] + [(k, RENDERS / f"{k}.png")
                                               for k in cfg["defects"]]:
        for i in range(N):
            text, usage = ask(client, [
                {"type": "text", "text":
                    f"Reference: {cfg['fig_note']}"},
                img(cfg["fig"]),
                {"type": "text", "text":
                    f"Candidate PCB placement render. {RENDER_CAVEAT}"},
                img(png),
                {"type": "text", "text":
                    "Score how faithfully the candidate's COMPONENT PLACEMENT "
                    "follows the datasheet layout, 0 (ignores it) to 10 (matches "
                    "it). Output ONLY JSON: {\"score\": <0-10>, \"reason\": "
                    "\"<one sentence>\"}"}])
            j = parse_json(text) or {}
            results.append({"protocol": "P-abs", "part": part, "image": tag,
                            "run": i, "score": j.get("score"),
                            "reason": j.get("reason"), "raw": text[:400]})
            print(f"P-abs {part}/{tag} #{i}: {j.get('score')}", flush=True)


def p_pair(client, part, cfg, results):
    pairs = [(k, cfg["good"], RENDERS / f"{k}.png") for k in cfg["defects"]]
    pairs.append(("null", cfg["good"], cfg["good"]))
    for tag, a_png, b_png in pairs:
        for order in ("good_first", "defect_first"):
            A, B = (a_png, b_png) if order == "good_first" else (b_png, a_png)
            for i in range(N):
                text, _ = ask(client, [
                    {"type": "text", "text": f"Reference: {cfg['fig_note']}"},
                    img(cfg["fig"]),
                    {"type": "text", "text": f"Candidate A. {RENDER_CAVEAT}"},
                    img(A),
                    {"type": "text", "text": "Candidate B (same caveats)."},
                    img(B),
                    {"type": "text", "text":
                        "Which candidate's COMPONENT PLACEMENT follows the "
                        "datasheet layout more faithfully? If they are equally "
                        "faithful (or identical), say tie. Output ONLY JSON: "
                        "{\"winner\": \"A\"|\"B\"|\"tie\", \"reason\": "
                        "\"<one sentence>\"}"}])
                j = parse_json(text) or {}
                results.append({"protocol": "P-pair", "part": part, "pair": tag,
                                "order": order, "run": i,
                                "winner": j.get("winner"),
                                "reason": j.get("reason"), "raw": text[:400]})
                print(f"P-pair {part}/{tag}/{order} #{i}: {j.get('winner')}",
                      flush=True)


def p_dev(client, part, cfg, results):
    for tag, png in [("good", cfg["good"])] + [(k, RENDERS / f"{k}.png")
                                               for k in cfg["defects"]]:
        for i in range(N):
            text, _ = ask(client, [
                {"type": "text", "text": f"Reference: {cfg['fig_note']}"},
                img(cfg["fig"]),
                {"type": "text", "text":
                    f"Candidate PCB placement render. {RENDER_CAVEAT}"},
                img(png),
                {"type": "text", "text":
                    "Compare the candidate's component placement against the "
                    "datasheet figure. " + DEV_TAXONOMY}], max_tokens=3000)
            j = parse_json(text) or {}
            results.append({"protocol": "P-dev", "part": part, "image": tag,
                            "run": i, "deviations": j.get("deviations"),
                            "verdict": j.get("verdict"), "raw": text[:1500]})
            n = len(j.get("deviations") or [])
            print(f"P-dev {part}/{tag} #{i}: {n} deviations, "
                  f"verdict={j.get('verdict')}", flush=True)


def v1_graph(client, part, cfg, results):
    for i in range(2):
        text, _ = ask(client, [
            {"type": "text", "text": f"Reference: {cfg['fig_note']}"},
            img(cfg["fig"]),
            {"type": "text", "text":
                "Extract the layout figure as a structured placement graph. For "
                "EVERY labelled component in the figure output: {\"label\": "
                "\"<as printed>\", \"function\": \"<input cap|output cap|boot cap|"
                "inductor|feedback/comp R|pull-up|IC|other>\", \"side_of_ic\": "
                "\"N|NE|E|SE|S|SW|W|NW|under\", \"layer\": \"top|bottom\", "
                "\"touching_pour\": \"<net name or none>\", "
                "\"adjacent_to\": [\"<labels>\"]}. Also output \"pours\": "
                "[{\"net\": ..., \"layer\": ..., \"location\": \"<side of IC>\"}]. "
                "Output ONLY JSON: {\"components\": [...], \"pours\": [...]}. Be "
                "exhaustive but never invent a label not visible in the figure."}],
            max_tokens=4000)
        j = parse_json(text)
        results.append({"protocol": "V1", "part": part, "run": i,
                        "graph": j, "raw": text[:3000]})
        print(f"V1 {part} #{i}: "
              f"{len((j or {}).get('components', []))} components", flush=True)


def main():
    client = anthropic.Anthropic()
    results = []
    for part, cfg in PARTS.items():
        for fn in (p_abs, p_pair, p_dev, v1_graph):
            fn(client, part, cfg, results)
            OUT_JSON.write_text(json.dumps(results, indent=2))
    print(f"\nwrote {OUT_JSON} ({len(results)} records)")


if __name__ == "__main__":
    main()
