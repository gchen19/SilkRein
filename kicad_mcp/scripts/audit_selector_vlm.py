"""SR-1554 — pairwise VLM audit of the lever selector's picks (loop 2 of epic SR-1555).

A vision judge is reliable at *preference* and poor at absolute scoring, and the
selector's job is a preference problem: of two emits of the same circuit, which
reads better. So this script asks exactly that question, side by side, and
reports where the judge and the ruler disagree:

1. ``sheet``  — for each corpus fixture with a recorded combo, emit the recorded
   combo and ``{}`` (both through ``golden.emit_fixed`` — ONE explicit
   ``_run_once``, never ``run_on_spec``'s empty-kwargs auto-select sweep, which
   would re-derive the pick and cost ~1 h on a heavy fixture, SR-1062/SR-126), and
   take the hand-authored ``good_placement`` reference where one exists. Render
   each sheet cropped to its ink at ONE dpi (so the two panels share a scale),
   and write one side-by-side image per comparison — ``pick`` vs ``{}``, ``pick``
   vs ``hand`` — with the left/right order drawn from a hash of the row (so it is
   random with respect to the arms but reproducible, and recorded). Each arm's
   lex is recorded under the ruler lenses. Two byte-identical emits (a fixture
   whose recorded combo is ``{}``, or a lever that changed nothing) are recorded
   as ``identical`` and never judged.
2. ``judge``  — ``--export`` writes BLIND batches (image paths + the rubric; no
   arm names, no lex), ``--ingest`` reads answers back; with ``ANTHROPIC_API_KEY``
   set, the bare subcommand judges through the API instead.
3. ``report`` — how often the selector's pick beats ``{}`` by preference, how
   often it beats or ties the hand reference, and the ruler's BLIND SPOTS: the
   comparisons where the judge prefers the arm the ruler ranked lower. Those feed
   back to loop 1 (``calibrate_scorer``) as new disagreement classes.

The judge's schema::

    {"prefer": "left" | "right" | "tie",
     "confidence": "high" | "medium" | "low",
     "reason": "<one phrase>"}

The VLM stays OFFLINE: nothing here is read by the selector or by emission.

Re-runs are incremental: ``sheet --prev OLD.jsonl`` carries a judgment forward for
every row whose two sheets are byte-identical to the ones judged (the row key
hashes both sheets' content plus the order), so an emission change re-judges only
the fixtures whose picture moved.

Usage (from ``kicad_mcp/``)::

    python scripts/audit_selector_vlm.py sheet [--fixtures a,b | --guard11] [--prev OLD.jsonl]
    python scripts/audit_selector_vlm.py judge SHEET.jsonl --export [--batch 20]
    python scripts/audit_selector_vlm.py judge SHEET.jsonl --ingest ANSWERS.jsonl ...
    python scripts/audit_selector_vlm.py report SHEET.jsonl [--lens production] \\
        [--assert-no-blind-spots --exceptions EXC.json] [--json OUT.json]

Acceptance (SR-1554): the blind-spot list is empty on the 11 fixtures SR-126's
legibility guard measured (``--guard11``), or each exception names a filed issue
in ``--exceptions`` (``{"<fixture>/<comparison>": "#NNNN"}``).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Optional

PREFER = ("left", "right", "tie")
CONFIDENCE = ("high", "medium", "low")
COMPARISONS = ("pick_vs_empty", "pick_vs_hand")
#: Judge slots. ``vlm`` sees the pair in the recorded left/right order; ``vlm_b``
#: sees it MIRRORED (right|left), so a judge with a position bias disagrees with
#: the other instead of agreeing with it by accident. Answers are stored in the
#: recorded order either way.
SLOTS = ("vlm", "vlm_b")
SWAPPED = {"vlm": False, "vlm_b": True}
LENSES = ("production", "eyeball")
DEFAULT_DPI = 150          # the eyeball loop's dpi; both panels of a pair share it
PANEL_GAP_PX = 24
HEADER_PX = 44

#: The 11 fixtures SR-126 measured the selector shipping a combo the diagnose lens
#: rates worse than ``{}`` (2026-09-06, 11 of 75). The acceptance set.
GUARD_11 = ("back_to_back_fet", "bjt_current_mirror", "current_source",
            "dual_ic_star_ground", "led_bank4", "max38641", "mcu_dec_bank",
            "mcu_decoupling_congestion", "mosfet_high_side_switch",
            "same_net_doubled_wire", "tps59124")

HAND_DIR = Path(__file__).resolve().parents[1] / "tests" / "datasets" / "hand_authored_references"

JUDGE_RUBRIC = """\
You are comparing TWO drawings of the SAME electronic circuit, as KiCad schematics.
The image shows LEFT and RIGHT side by side at the same scale (a larger panel is a
larger drawing, not a zoom). The circuit is identical; only the drawing differs.

Which one would an engineer rather read to understand the circuit? Weigh, in order:
  1. Does anything READ WRONG — a wire or power symbol that appears connected to a
     pin or net it is not on, two nets that look joined, a label naming the wrong wire?
  2. Can every label, pin name, reference and value be read, or is text printed over
     text, over a symbol body, or over a wire?
  3. Is the signal/power flow easy to follow — supply at the top, ground at the bottom,
     inputs left, outputs right, wires not crossing symbol bodies, related parts close?
  4. Only then: tidiness, compactness, alignment.

prefer: "left" or "right" for the better drawing, "tie" if neither is clearly better.
confidence: "high" if the difference is obvious, "medium" if you had to look, "low"
if it is close to a coin toss.
reason: one short phrase naming the deciding difference, e.g. "GND symbol over the VIN
label on the right".

Answer with JSON only: {"prefer": "left|right|tie", "confidence": "high|medium|low",
"reason": "..."}
"""


# --------------------------------------------------------------------------- arms

def _corpus_fixtures(fixtures: Optional[list[str]]) -> list[str]:
    from kicad_mcp.authoring.sch_gd.verification.golden import GOLDEN_DIR, list_fixtures
    routine = set(list_fixtures())
    names = sorted(p.name[:-len(".combo.json")] for p in GOLDEN_DIR.glob("*.combo.json"))
    names = [n for n in names if n in routine]
    if fixtures:
        missing = sorted(set(fixtures) - set(names))
        if missing:
            print(f"[WARN] no recorded combo for: {', '.join(missing)}", flush=True)
        names = [n for n in names if n in fixtures]
    return names


def hand_reference(fixture: str) -> Optional[Path]:
    """The hand-authored ``good_placement.kicad_sch`` for ``fixture``, if one exists
    (the ``_wip`` twin is the same drawing mid-edit and is never preferred)."""
    p = HAND_DIR / fixture / "good_placement.kicad_sch"
    return p if p.is_file() else None


def emit_arms(fixture: str, sheets_dir: Path) -> dict:
    """``{arm: {"sch": Path, "combo": dict|None}}`` for ``pick``, ``empty`` and (when
    it exists) ``hand``. Emits are written once and reused on a re-run."""
    from kicad_mcp.authoring.sch_gd.verification.golden import GOLDEN_DIR, emit_fixed
    combo = json.loads((GOLDEN_DIR / f"{fixture}.combo.json").read_text())["combo"]
    arms: dict = {}
    for arm, c in (("pick", combo), ("empty", {})):
        sch = sheets_dir / fixture / f"{arm}.kicad_sch"
        sch.parent.mkdir(parents=True, exist_ok=True)
        if not sch.exists():
            sch.write_text(emit_fixed(fixture, c))   # explicit combo: one _run_once, no sweep
        arms[arm] = {"sch": sch, "combo": c}
    hand = hand_reference(fixture)
    if hand is not None:
        arms["hand"] = {"sch": hand, "combo": None}
    return arms


def ruler_lex(sch: Path, spec: Optional[dict], lenses) -> dict:
    """``{lens: [lethal, hard, soft, cosmetic]}`` — the ruler's number per arm."""
    from kicad_mcp import schematic_inspect
    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    out = {}
    for lens in lenses:
        kw = schematic_inspect._lens_kwargs(lens, detect_net_merge=True,
                                            detect_annotation_stack=False)
        out[lens] = list(score_schematic(sch, spec=spec, **kw).lex_tuple())
    return out


def ruler_prefers(lex_a: list, lex_b: list, a: str, b: str) -> str:
    """The arm with the strictly smaller lex tuple, or ``"tie"``."""
    ta, tb = tuple(lex_a), tuple(lex_b)
    return a if ta < tb else b if tb < ta else "tie"


# --------------------------------------------------------------------------- keys + order

def _sha(path: Path) -> str:
    return hashlib.sha1(Path(path).read_bytes()).hexdigest()


def row_key(fixture: str, comparison: str, sha_a: str, sha_b: str) -> str:
    return hashlib.sha1(f"{fixture}|{comparison}|{sha_a}|{sha_b}".encode()).hexdigest()[:16]


def side_order(key: str, a: str, b: str) -> tuple[str, str]:
    """``(left_arm, right_arm)``: a coin flip drawn from the row key, so the order
    is independent of which arm is the pick but identical on every re-run."""
    return (a, b) if int(key[-1], 16) % 2 == 0 else (b, a)


# --------------------------------------------------------------------------- images

def render_panel(sch: Path, png: Path, *, dpi: int) -> Path:
    """Render ``sch`` cropped to its ink (no drawing sheet) at ``dpi``."""
    from kicad_mcp.rendering import render_schematic
    png.parent.mkdir(parents=True, exist_ok=True)
    if png.exists():
        return png
    res = render_schematic(sch, png, dpi=dpi, crop=True)
    if not res.get("ok", True):
        raise RuntimeError(res.get("reason", "render_schematic returned ok=False"))
    return Path(res.get("png_path") or png)


def compose_pair(left_png: Path, right_png: Path, out_png: Path) -> tuple[int, int]:
    """LEFT | RIGHT at a common scale: the panels are NOT resized (both came from the
    same dpi), only padded onto a shared canvas and captioned. Returns the size."""
    from PIL import Image, ImageDraw
    Image.MAX_IMAGE_PIXELS = None
    left = Image.open(left_png).convert("RGB")
    right = Image.open(right_png).convert("RGB")
    h = max(left.height, right.height)
    w = left.width + right.width + PANEL_GAP_PX
    out = Image.new("RGB", (w, h + HEADER_PX), (255, 255, 255))
    d = ImageDraw.Draw(out)
    for x0, img, cap in ((0, left, "LEFT"), (left.width + PANEL_GAP_PX, right, "RIGHT")):
        out.paste(img, (x0, HEADER_PX))
        d.rectangle([x0, HEADER_PX, x0 + img.width - 1, HEADER_PX + img.height - 1],
                    outline=(160, 160, 160), width=2)
        d.text((x0 + 8, 12), cap, fill=(0, 0, 0))
    d.rectangle([left.width, 0, left.width + PANEL_GAP_PX - 1, h + HEADER_PX],
                fill=(200, 200, 200))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    out.save(out_png)
    return out.size


# --------------------------------------------------------------------------- sheet

def _comparisons(arms: dict) -> list[tuple[str, str, str]]:
    rows = [("pick_vs_empty", "pick", "empty")]
    if "hand" in arms:
        rows.append(("pick_vs_hand", "pick", "hand"))
    return rows


def build_sheet(args) -> int:
    import kicad_mcp
    from kicad_mcp.authoring.sch_gd.verification.golden import load_spec

    out_dir = Path(args.out) if args.out else _default_out()
    out_dir.mkdir(parents=True, exist_ok=True)
    sheets_dir, panels_dir, pairs_dir = out_dir / "sheets", out_dir / "panels", out_dir / "pairs"
    wanted = (list(GUARD_11) if args.guard11
              else args.fixtures.split(",") if args.fixtures else None)
    fixtures = _corpus_fixtures(wanted)
    lenses = args.lenses.split(",")
    prev = {r["key"]: r for r in _read_jsonl(Path(args.prev))} if args.prev else {}
    print(f"kicad_mcp from {kicad_mcp.__path__[0]}; {len(fixtures)} fixtures; lenses={lenses}; "
          f"prev rows={len(prev)}", flush=True)

    rows, summary, t0 = [], [], time.time()
    for fx in fixtures:
        t1 = time.time()
        try:
            arms = emit_arms(fx, sheets_dir)
            spec = load_spec(fx)
        except Exception as e:  # noqa: BLE001 — one bad fixture must not sink a pass
            print(f"[SKIP] {fx}: {type(e).__name__}: {e}", flush=True)
            summary.append({"fixture": fx, "error": f"{type(e).__name__}: {e}"})
            continue
        arm_errors = {}
        for name, arm in list(arms.items()):
            try:
                arm["sha"] = _sha(arm["sch"])
                arm["lex"] = ruler_lex(arm["sch"], spec, lenses)
            except Exception as e:  # noqa: BLE001 — a bad HAND file loses only its comparison
                arm_errors[name] = f"{type(e).__name__}: {e}"
                print(f"[SKIP-ARM] {fx}/{name}: {arm_errors[name]}", flush=True)
                del arms[name]
        if "pick" not in arms or "empty" not in arms:
            summary.append({"fixture": fx, "error": arm_errors})
            continue
        for comparison, a, b in _comparisons(arms):
            key = row_key(fx, comparison, arms[a]["sha"], arms[b]["sha"])
            left, right = side_order(key, a, b)
            row = {"key": key, "fixture": fx, "comparison": comparison,
                   "left": left, "right": right, "combo": arms["pick"]["combo"],
                   "sch": {arm: str(arms[arm]["sch"]) for arm in (a, b)},
                   "sha": {arm: arms[arm]["sha"] for arm in (a, b)},
                   "lex": {arm: arms[arm]["lex"] for arm in (a, b)},
                   "ruler": {lens: ruler_prefers(arms[a]["lex"][lens], arms[b]["lex"][lens], a, b)
                             for lens in lenses},
                   "image": None, "vlm": None}
            if arms[a]["sha"] == arms[b]["sha"]:
                row["identical"] = True
            else:
                old = prev.get(key) or {}
                for slot in SLOTS:
                    if _valid_vlm(old.get(slot)):
                        row[slot], row["carried"] = old[slot], True
            if not row.get("identical") and not args.no_render:
                try:
                    lp, rp = (render_panel(arms[side]["sch"], panels_dir / fx / f"{side}.png",
                                           dpi=args.dpi) for side in (left, right))
                    img = pairs_dir / f"{fx}__{comparison}__{key}.png"   # key: order-safe cache
                    if not img.exists():
                        compose_pair(lp, rp, img)
                    row["image"], row["panels"] = str(img), {"left": str(lp), "right": str(rp)}
                except Exception as e:  # noqa: BLE001 — an unrenderable pair loses its image only
                    row["image_error"] = f"{type(e).__name__}: {e}"
                    print(f"[NO-IMAGE] {fx}/{comparison}: {row['image_error']}", flush=True)
            rows.append(row)
        summary.append({"fixture": fx, "combo": arms["pick"]["combo"],
                        "hand": "hand" in arms, "arm_errors": arm_errors or None,
                        "lex": {arm: arms[arm]["lex"] for arm in arms}})
        print(f"{fx:<40} arms={','.join(arms)} ({time.time() - t1:.1f}s)", flush=True)

    sheet = out_dir / "audit.jsonl"
    _write_jsonl(sheet, rows)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=1))
    todo = sum(1 for r in rows if not r.get("identical") and not _valid_vlm(r.get("vlm")))
    print(f"\n{len(rows)} comparisons over {len(summary)} fixtures; "
          f"{sum(1 for r in rows if r.get('identical'))} identical, "
          f"{sum(1 for r in rows if r.get('carried'))} carried, {todo} need judging; "
          f"{time.time() - t0:.0f}s -> {sheet}")
    return 0


def _default_out() -> Path:
    from kicad_mcp.render_dir import category_render_dir
    return category_render_dir("schematic", "1554-selector-vlm-audit")


# --------------------------------------------------------------------------- judge

def _valid_vlm(v) -> bool:
    return (isinstance(v, dict) and v.get("prefer") in PREFER
            and v.get("confidence") in CONFIDENCE)


def _todo(rows: list[dict], slot: str = "vlm") -> list[dict]:
    return [r for r in rows if not r.get("identical") and not _valid_vlm(r.get(slot))
            and r.get("image") and Path(r["image"]).exists()]


def _view(row: dict, slot: str, out_dir: Path) -> str:
    """The image ``slot``'s judge sees, at ``views_<slot>/<key>.png``: the recorded
    pair, or for a swapped slot the same two panels composed RIGHT|LEFT. The name is
    the opaque row key ONLY — the render path names the fixture and the comparison
    (``…__pick_vs_empty…``), which would tell the judge a pick is on the page."""
    img = out_dir / f"views_{slot}" / f"{row['key']}.png"
    if not img.exists():
        if SWAPPED[slot]:
            compose_pair(Path(row["panels"]["right"]), Path(row["panels"]["left"]), img)
        else:
            img.parent.mkdir(parents=True, exist_ok=True)
            img.write_bytes(Path(row["image"]).read_bytes())
    return str(img)


def _canonical(answer: dict, slot: str) -> dict:
    """An answer about the image ``slot`` saw, restated in the recorded order."""
    a = {k: answer[k] for k in ("prefer", "confidence", "reason") if k in answer}
    if SWAPPED[slot] and a.get("prefer") in ("left", "right"):
        a["prefer"] = "right" if a["prefer"] == "left" else "left"
    return a


def judge(args) -> int:
    sheet = Path(args.sheet)
    rows = _read_jsonl(sheet)
    slot = args.slot
    if args.export:
        todo = _todo(rows, slot)
        bdir = sheet.parent / ("batches" if slot == "vlm" else f"batches_{slot}")
        bdir.mkdir(exist_ok=True)
        for old in bdir.glob("batch_*.json"):
            old.unlink()
        for i in range(0, len(todo), args.batch):
            # BLIND: the image and the key, nothing that names an arm, a score, or
            # whether this view is mirrored
            chunk = [{"key": r["key"], "image": _view(r, slot, sheet.parent)}
                     for r in todo[i:i + args.batch]]
            (bdir / f"batch_{i // args.batch:03d}.json").write_text(json.dumps(chunk, indent=1))
        (bdir / "RUBRIC.txt").write_text(JUDGE_RUBRIC)
        print(f"{len(todo)} unjudged comparisons -> {bdir} ({-(-len(todo) // args.batch)} batches)")
        return 0
    if args.ingest:
        answers = {}
        for p in args.ingest:
            for a in _read_jsonl(Path(p)):
                answers[a["key"]] = _canonical(a, slot)
        good = {k: a for k, a in answers.items() if _valid_vlm(a)}
        n = 0
        for r in rows:
            if r["key"] in good and not r.get("identical"):
                r[slot], n = good[r["key"]], n + 1
        _write_jsonl(sheet, rows)
        print(f"ingested {len(good)} judgments ({len(answers) - len(good)} malformed skipped), "
              f"filled {n} rows of slot {slot} into {sheet}")
        return 0
    return _judge_api(sheet, rows, args)


def _judge_api(sheet: Path, rows: list[dict], args) -> int:
    import base64
    import os
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY not set: use `judge --export`, fill the batches with a "
              "person or an agent, then `judge --ingest`.", file=sys.stderr)
        return 2
    import anthropic
    client = anthropic.Anthropic()
    todo = _todo(rows, args.slot)[: args.limit or None]
    for i, r in enumerate(todo):
        data = base64.standard_b64encode(
            Path(_view(r, args.slot, sheet.parent)).read_bytes()).decode()
        msg = client.messages.create(
            model=args.model, max_tokens=300, system=JUDGE_RUBRIC,
            messages=[{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                             "data": data}},
                {"type": "text", "text": "Which drawing reads better?"}]}])
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        try:
            v = json.loads(text[text.index("{"): text.rindex("}") + 1])
        except ValueError:
            v = None
        if _valid_vlm(v):
            r[args.slot] = _canonical(v, args.slot)
        if (i + 1) % 10 == 0:
            _write_jsonl(sheet, rows)
            print(f"  {i + 1}/{len(todo)}", flush=True)
    _write_jsonl(sheet, rows)
    print(f"judged {len(todo)} comparisons via {args.model}")
    return 0


# --------------------------------------------------------------------------- report

def vlm_prefers(row: dict, slot: str = "vlm") -> Optional[str]:
    """The ARM the judge in ``slot`` preferred (``"tie"`` for a tie; ``"tie"`` for an
    identical pair, which needs no judge), or ``None`` when unjudged."""
    if row.get("identical"):
        return "tie"
    v = row.get(slot)
    if not _valid_vlm(v):
        return None
    return {"left": row["left"], "right": row["right"], "tie": "tie"}[v["prefer"]]


def consensus(row: dict, slots=SLOTS) -> Optional[dict]:
    """One verdict from several judges, or ``None`` until every slot has answered.
    Agreeing judges give their shared preference at the LOWER of their confidences
    and both reasons; judges that disagree give ``{"contested": True}``, which is
    judged (not missing) but carries no preference."""
    vs = [row.get(s) for s in slots]
    if not all(_valid_vlm(v) for v in vs):
        return None
    prefs = {v["prefer"] for v in vs}
    if len(prefs) > 1:
        return {"contested": True, "prefers": [v["prefer"] for v in vs],
                "reasons": [v.get("reason") for v in vs]}
    conf = max((v["confidence"] for v in vs), key=CONFIDENCE.index)
    # a mirrored slot's reason names sides as IT saw them — say so, or "left" in
    # the two reasons means opposite panels
    reasons = [f"{s}{' (mirrored view)' if SWAPPED[s] else ''}: {v.get('reason')}"
               for s, v in zip(slots, vs)]
    return {"prefer": prefs.pop(), "confidence": conf, "reason": " | ".join(reasons)}


def with_consensus(rows: list[dict], slots=SLOTS) -> list[dict]:
    """Copies of ``rows`` whose ``vlm`` slot is the consensus of ``slots`` — so the
    single-judge report runs unchanged on the agreed verdicts."""
    out = []
    for r in rows:
        c = consensus(r, slots)
        r2 = dict(r, vlm=None)
        if c is not None and c.get("contested"):
            r2["contested"] = c
        elif c is not None:
            r2["vlm"] = c
        out.append(r2)
    return out


def judge_agreement(rows: list[dict], a: str = "vlm", b: str = "vlm_b") -> dict:
    """Inter-judge agreement on preference, over rows both judges answered, plus each
    judge's LEFT rate in the view it actually saw (a position-bias readout: ``b``
    saw every pair mirrored, so an unbiased pair of judges has similar rates)."""
    both = [r for r in rows if not r.get("identical")
            and _valid_vlm(r.get(a)) and _valid_vlm(r.get(b))]
    agree = sum(1 for r in both if r[a]["prefer"] == r[b]["prefer"])
    strict = [r for r in both if r[a]["prefer"] != "tie" and r[b]["prefer"] != "tie"]

    def left_rate(slot):
        seen = []
        for r in rows:
            v = r.get(slot)
            if r.get("identical") or not _valid_vlm(v) or v["prefer"] == "tie":
                continue
            shown = v["prefer"]
            if SWAPPED[slot]:
                shown = "right" if shown == "left" else "left"
            seen.append(shown == "left")
        return round(sum(seen) / len(seen), 3) if seen else None

    return {"both_judged": len(both),
            "agreement": round(agree / len(both), 3) if both else None,
            "strict_agreement": (round(sum(1 for r in strict if r[a]["prefer"] == r[b]["prefer"])
                                       / len(strict), 3) if strict else None),
            "opposite": sum(1 for r in strict if r[a]["prefer"] != r[b]["prefer"]),
            "left_rate": {a: left_rate(a), b: left_rate(b)}}


def blind_spot(row: dict, lens: str, *, min_confidence: str = "medium") -> Optional[str]:
    """``"inverted"`` when the judge prefers the arm the ruler ranked strictly lower;
    ``"unseen"`` when the ruler ties and the judge prefers one; else ``None``.
    Judgments below ``min_confidence`` never count — a coin toss is not evidence."""
    pref = vlm_prefers(row)
    if pref in (None, "tie"):
        return None
    if CONFIDENCE.index(row["vlm"]["confidence"]) > CONFIDENCE.index(min_confidence):
        return None
    ruler = row["ruler"][lens]
    if ruler == "tie":
        return "unseen"
    return "inverted" if ruler != pref else None


def summarise(rows: list[dict], lens: str, *, min_confidence: str = "medium") -> dict:
    out: dict = {"lens": lens, "min_confidence": min_confidence}
    for comparison, other in (("pick_vs_empty", "empty"), ("pick_vs_hand", "hand")):
        rs = [r for r in rows if r["comparison"] == comparison]
        c = Counter()
        for r in rs:
            pref = vlm_prefers(r)
            c["identical" if r.get("identical") else
              "contested" if r.get("contested") else
              "unjudged" if pref is None else
              "pick" if pref == "pick" else "tie" if pref == "tie" else other] += 1
        judged = c["pick"] + c["tie"] + c[other]
        out[comparison] = {
            "rows": len(rs),
            **{k: c[k] for k in ("pick", "tie", other, "identical", "contested", "unjudged")},
            "pick_wins_rate": round(c["pick"] / judged, 3) if judged else None,
            "pick_wins_or_ties_rate": round((c["pick"] + c["tie"]) / judged, 3) if judged else None,
            "ruler_agrees_rate": _ruler_agreement(rs, lens),
        }
    spots = []
    for r in rows:
        kind = blind_spot(r, lens, min_confidence=min_confidence)
        if kind:
            spots.append({"id": f"{r['fixture']}/{r['comparison']}", "kind": kind,
                          "vlm_prefers": vlm_prefers(r), "ruler_prefers": r["ruler"][lens],
                          "lex": r["lex"], "combo": r.get("combo"),
                          "confidence": r["vlm"]["confidence"], "reason": r["vlm"].get("reason"),
                          "image": r.get("image")})
    out["blind_spots"] = spots
    return out


def _ruler_agreement(rows: list[dict], lens: str) -> Optional[float]:
    judged = [r for r in rows if not r.get("identical") and vlm_prefers(r) is not None]
    if not judged:
        return None
    return round(sum(1 for r in judged if r["ruler"][lens] == vlm_prefers(r)) / len(judged), 3)


def format_report(s: dict) -> str:
    lines = [f"## selector VLM audit — ruler lens `{s['lens']}` "
             f"(blind spots at confidence >= {s['min_confidence']})", ""]
    if s.get("judges"):
        j = s["judges"]
        lines += [f"judges {s['slots']}: both answered {j['both_judged']}, agreement "
                  f"{j['agreement']}, strict (no ties) {j['strict_agreement']}, opposite "
                  f"{j['opposite']}; LEFT rate as seen {j['left_rate']}", ""]
    lines.append("| comparison | rows | pick | tie | other | identical | contested | unjudged | "
                 "pick wins | pick wins or ties | ruler agrees |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for comparison, other in (("pick_vs_empty", "empty"), ("pick_vs_hand", "hand")):
        c = s[comparison]
        lines.append(f"| {comparison} | {c['rows']} | {c['pick']} | {c['tie']} | {c[other]} | "
                     f"{c['identical']} | {c['contested']} | {c['unjudged']} | "
                     f"{c['pick_wins_rate']} | "
                     f"{c['pick_wins_or_ties_rate']} | {c['ruler_agrees_rate']} |")
    lines += ["", f"### blind spots ({len(s['blind_spots'])})", ""]
    for b in s["blind_spots"]:
        lines.append(f"- **{b['id']}** [{b['kind']}] judge prefers `{b['vlm_prefers']}`, ruler "
                     f"`{b['ruler_prefers']}` — {b['reason']} ({b['confidence']}); "
                     f"lex {json.dumps({k: v[s['lens']] for k, v in b['lex'].items()})}")
    return "\n".join(lines)


def report(args) -> int:
    rows = _read_jsonl(Path(args.sheet))
    if args.fixtures:
        keep = set(args.fixtures.split(","))
        rows = [r for r in rows if r["fixture"] in keep]
    elif args.guard11:
        rows = [r for r in rows if r["fixture"] in GUARD_11]
    slots = tuple(args.judges.split(","))
    scored = rows if slots == ("vlm",) else with_consensus(rows, slots)
    rc = 0
    reports = []
    for lens in args.lens.split(","):
        s = summarise(scored, lens, min_confidence=args.min_confidence)
        if len(slots) == 2:
            s["slots"], s["judges"] = list(slots), judge_agreement(rows, *slots)
        reports.append(s)
        print(format_report(s), "\n")
        if args.assert_no_blind_spots:
            exceptions = json.loads(Path(args.exceptions).read_text()) if args.exceptions else {}
            unfiled = [b["id"] for b in s["blind_spots"] if b["id"] not in exceptions]
            unjudged = s["pick_vs_empty"]["unjudged"] + s["pick_vs_hand"]["unjudged"]
            if unfiled or unjudged:
                print(f"FAIL ({lens}): {len(unfiled)} blind spot(s) with no filed issue "
                      f"{unfiled}; {unjudged} comparison(s) unjudged", file=sys.stderr)
                rc = 1
    if args.json:
        Path(args.json).write_text(json.dumps(reports, indent=1))
    return rc


# --------------------------------------------------------------------------- ledger

#: Row keys that are machine-local paths or render metadata — never committed.
LOCAL_KEYS = ("sch", "image", "panels", "image_px", "image_error", "carried")


def ledger(args) -> int:
    """Write the committable baseline: every row with its judgments, minus local
    paths. ``sheet --prev <ledger>`` carries its judgments into a later run by key
    (both sheets' content), so a selector change re-judges only the moved picks."""
    rows = _read_jsonl(Path(args.sheet))
    out = Path(args.out) if args.out else (
        Path(__file__).resolve().parents[1] / "tests" / "goldens" / "audit_selector_vlm"
        / "baseline.jsonl")
    out.parent.mkdir(parents=True, exist_ok=True)
    _write_jsonl(out, [{k: v for k, v in r.items() if k not in LOCAL_KEYS} for r in rows])
    print(f"{len(rows)} rows -> {out}")
    return 0


# --------------------------------------------------------------------------- io + cli

def _read_jsonl(p: Path) -> list[dict]:
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]


def _write_jsonl(p: Path, rows: list[dict]) -> None:
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sheet", help="emit arms + render pairs -> audit.jsonl")
    s.add_argument("--out",
                   help="output dir (default renders/schematic/<date>/1554-selector-vlm-audit)")
    s.add_argument("--fixtures", help="comma list of corpus fixtures")
    s.add_argument("--guard11", action="store_true", help="the 11 fixtures SR-126 measured")
    s.add_argument("--lenses", default=",".join(LENSES))
    s.add_argument("--dpi", type=int, default=DEFAULT_DPI)
    s.add_argument("--no-render", action="store_true", help="emit + lex only, no images")
    s.add_argument("--prev", help="previous audit.jsonl to carry judgments from (by sheet content)")
    j = sub.add_parser("judge", help="fill vlm slots (API, or export/ingest for a manual judge)")
    j.add_argument("sheet")
    j.add_argument("--export", action="store_true", help="write blind batches for a manual judge")
    j.add_argument("--batch", type=int, default=20)
    j.add_argument("--ingest", nargs="+",
                   help="answer JSONL files: {key, prefer, confidence, reason}")
    j.add_argument("--slot", choices=SLOTS, default="vlm",
                   help="which judge: vlm (recorded order) or vlm_b (mirrored view)")
    j.add_argument("--model", default="claude-opus-5")
    j.add_argument("--limit", type=int, default=0)
    r = sub.add_parser("report", help="preference rates + the ruler's blind spots")
    r.add_argument("sheet")
    r.add_argument("--lens", default="production", help="comma list of ruler lenses")
    r.add_argument("--fixtures", help="restrict to a comma list")
    r.add_argument("--guard11", action="store_true", help="restrict to the SR-126 eleven")
    r.add_argument("--min-confidence", choices=CONFIDENCE, default="medium")
    r.add_argument("--assert-no-blind-spots", action="store_true")
    r.add_argument("--exceptions", help='JSON {"<fixture>/<comparison>": "#issue"}')
    r.add_argument("--json", help="write the report(s) as JSON")
    r.add_argument("--judges", default="vlm",
                   help="vlm (one judge) or vlm,vlm_b (consensus of both + agreement)")
    g = sub.add_parser("ledger", help="write the committable baseline (no local paths)")
    g.add_argument("sheet")
    g.add_argument("--out", help="default tests/goldens/audit_selector_vlm/baseline.jsonl")
    a = ap.parse_args(argv)
    return {"sheet": build_sheet, "judge": judge, "report": report,
            "ledger": ledger}[a.cmd](a)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    sys.exit(main())
