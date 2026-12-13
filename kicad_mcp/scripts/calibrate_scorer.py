"""SR-1553 — calibrate the legibility scorer against a vision judge (loop 1 of epic SR-1555).

Every scorer gap found in 2026-09 (SR-1534, SR-1535, SR-1536, SR-1547, SR-1552) was found the
same way: a human looked at a render, saw two things printed on top of each other,
and a pool census showed the pair was in the scorer's OWN obstacle pool, priced
cosmetic or not at all. This script turns that loop into an instrument:

1. ``sheet``  — for each corpus fixture (at its recorded combo) and each hand-authored
   reference, build the obstacle pool, enumerate every INK pair whose bboxes overlap
   by more than ``--min-area`` mm², and record the scorer's verdict for that pair
   under each lens (kind + tier, or ``unpriced``). Render the sheet once and cut one
   crop per pair — raw ink on the left, the two obstacles outlined on the right —
   then write a judgment sheet (JSONL) with an empty ``vlm`` slot per row.
2. ``judge``  — optional: fill the empty slots through the Anthropic API when a key
   is configured. Without one, any vision judge (a person, an agent reading the
   PNGs) fills ``vlm`` by hand in the fixed schema below; ``judge --export`` writes
   the BLIND batch files for that (crop + neutral pair description, no scorer verdict).
3. ``report`` — ingest a filled sheet and print, per lens: the confusion matrix
   scorer-tier × VLM-tier, band agreement (the number a gate ratchets on with
   ``--assert-agreement``), the disagreement classes ranked by count, and the top
   fixtures.

Re-runs are incremental: ``sheet --prev <old.jsonl>`` carries a judgment forward for
every pair whose GEOMETRY is unchanged (``row["geom"]``) — the judge only ever saw the
crop, and the crop did not move. So an emission change re-judges exactly the pairs
that moved on the sheet, while a scorer RULE edit re-judges nothing: it changes the
verdicts, the carried judgments stay, and the agreement number moves — which is the
readout a rule edit wants. Pairs whose verdict changed since ``--prev`` are flagged
``verdict_moved`` (``row["key"]`` hashes geometry + verdict) and ``report`` prints
their agreement before and after; ``--rejudge-moved`` drops their carried judgment
instead, for a judge to look again.

A judge is noisy. ``report --second-judge`` takes an independent re-judge of a
sample and prints the inter-judge ceiling (first pass, 2026-09-10: 0.86 band
agreement on 100 random pairs) — the scorer is not expected to beat it.

The judge's schema (``vlm`` slot)::

    {"readable": "yes" | "no",
     "tier": "lethal" | "hard" | "soft" | "cosmetic" | "none",
     "reason": "<one phrase>"}

Tiers follow :data:`JUDGE_RUBRIC`. The VLM stays OFFLINE — this script never feeds a
judgment back into emission; each disagreement class becomes its own scorer issue.

Usage (from ``kicad_mcp/``)::

    python scripts/calibrate_scorer.py sheet [--fixtures a,b] [--no-hand] [--prev OLD.jsonl]
    python scripts/calibrate_scorer.py judge --export SHEET.jsonl [--batch 40]
    python scripts/calibrate_scorer.py judge --ingest SHEET.jsonl BATCH_ANSWERS.jsonl ...
    python scripts/calibrate_scorer.py report SHEET.jsonl [--lens production] [--assert-agreement 0.8]
    python scripts/calibrate_scorer.py ledger SHEET.jsonl        # -> tests/goldens/calibrate_scorer/

The committed ledger is what CI ratchets on (``tests/test_calibrate_scorer.py``): the
hand-reference census and verdicts are recomputed from the tree, the judgments carried
by geometry, and the band agreement asserted against a floor.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable, Optional

TIERS = ("lethal", "hard", "soft", "cosmetic")
VLM_TIERS = (*TIERS, "none")
# Scorer tier (or "unpriced") and VLM tier map onto three BANDS; agreement is
# measured on bands because the question the calibration answers is "does the
# scorer make the solver FIX what a reader cannot read", not whether it splits
# lethal from hard the way a judge would.
BAND = {"lethal": "fix", "hard": "fix", "soft": "soft",
        "cosmetic": "ok", "none": "ok", "unpriced": "ok"}
BANDS = ("fix", "soft", "ok")
TIER_RANK = {"lethal": 0, "hard": 1, "soft": 2, "cosmetic": 3}

# The lenses a verdict is recorded under. ``production`` / ``eyeball`` are
# ``schematic_inspect``'s named lenses; ``selector`` is the frame the lever
# selector and every in-memory refine pass optimise (``score_pool``: ink-overlap
# rules, the overlay short and the text eclipse OFF) — the blind frame SR-1548
# adopts away from.
LENSES = ("production", "eyeball", "selector")

JUDGE_RUBRIC = """\
You are judging ONE crop of a KiCad schematic. The left panel is the raw drawing;
the right panel is the same area with two items outlined: A in BLUE, B in MAGENTA.
The outlines are the scorer's bounding boxes, which can be larger than the ink.
Judge ONLY whether the INK of A and the INK of B collide, and how much that costs a
reader. Ignore everything else in the crop.

tier:
  lethal   - the collision makes the circuit READ WRONG: a power glyph or wire
             appears connected to a pin/net it is not on, two different nets appear
             joined, a label appears to name the wrong wire.
  hard     - a reader cannot read one of the two: text printed over text or over a
             symbol body so characters are lost, a glyph drawn inside a part body.
  soft     - both still readable but they touch or crowd enough to slow a reader
             down or look like a mistake.
  cosmetic - the ink barely grazes; a careful reader would not notice.
  none     - the inks do not actually touch (only the boxes overlap).
readable: "no" if any character or pin of A or B cannot be read, else "yes".
reason: one short phrase naming what collides, e.g. "net label over pin name".

Answer with JSON only: {"readable": "yes|no", "tier": "...", "reason": "..."}
"""

DEFAULT_DPI = 600          # >= 4x the 150-dpi sheet render the eyeball loop uses
WINDOW_MM = 12.0           # minimum crop window, centred on the overlap
MAX_WINDOW_MM = 40.0       # cap for long items (a 84 mm connector stand-in)
PANEL_PX = 520             # each panel is resized to at least this many px wide


# --------------------------------------------------------------------------- census

def _ink_kinds():
    from kicad_mcp.authoring.sch.obstacle_pool import Kind
    return {Kind.BODY, Kind.LABEL, Kind.GLOBAL_LABEL, Kind.HIER_LABEL,
            Kind.FREE_TEXT, Kind.PIN_TEXT, Kind.POWER_SYMBOL}


def _overlap_rect(a, b):
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1, y1)


def _parent(uuid: str) -> str:
    """The owning object's uuid: ``<body>/prop/value`` and ``<label>/0`` both
    belong to their prefix, and a body's pin text is ``<body>...``-prefixed."""
    return uuid.split("/", 1)[0].split(":", 1)[0]


def census_pairs(sch_path, *, min_area: float = 0.05) -> list[dict]:
    """Every foreign ink pair in the scorer's own pool whose bboxes overlap by more
    than ``min_area`` mm². The pool is the one ``score_schematic`` builds by default
    (hidden pin names dropped — KiCad draws no text for them). Pairs that belong to
    the same object (a body and its own pin text or properties, two pieces of one
    label) are excluded: they are one drawing, not a collision."""
    from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch

    ink = _ink_kinds()
    pool = build_pool_from_sch(sch_path, drop_hidden_pin_names=True)
    items = [o for o in pool.iter_obstacles() if o.kind in ink]
    rows = []
    for i in range(len(items)):
        a = items[i]
        for j in range(i + 1, len(items)):
            b = items[j]
            if _parent(a.uuid) == _parent(b.uuid):
                continue
            r = _overlap_rect(a.bbox, b.bbox)
            if r is None:
                continue
            area = (r[2] - r[0]) * (r[3] - r[1])
            if area <= min_area:
                continue
            # canonical order so the geometry hash is order-free
            if (a.kind.value, a.name, a.bbox) > (b.kind.value, b.name, b.bbox):
                a_, b_ = b, a
            else:
                a_, b_ = a, b
            rows.append({
                "a": _item(a_), "b": _item(b_),
                "overlap": [round(c, 3) for c in r],
                "area": round(area, 3),
            })
    rows.sort(key=lambda r: -r["area"])
    return rows


def _item(o) -> dict:
    return {"uuid": o.uuid, "kind": o.kind.value, "name": o.name,
            "bbox": [round(c, 3) for c in o.bbox]}


def _lens_kwargs(lens: str) -> dict:
    from kicad_mcp import schematic_inspect
    if lens == "selector":
        kw = schematic_inspect._lens_kwargs("production", detect_net_merge=True,
                                            detect_annotation_stack=False)
        kw.update(detect_ink_overlaps=False, detect_overlay_short=False,
                  detect_text_eclipse=False)   # SR-1559 kept OFF in selection
        return kw
    return schematic_inspect._lens_kwargs(lens, detect_net_merge=True,
                                          detect_annotation_stack=False)


def lens_verdicts(sch_path, spec, lenses: Iterable[str]) -> dict:
    """``{lens: {"lex": [...], "index": {frozenset(items): (tier, kind)}}}`` — the
    most severe violation per item pair."""
    from kicad_mcp.authoring.sch.boundary_score import score_schematic

    out = {}
    for lens in lenses:
        sc = score_schematic(sch_path, spec=spec, **_lens_kwargs(lens))
        idx: dict = {}
        for v in sc.all():
            key = frozenset(v.items)
            tier = v.tier.name.lower()
            cur = idx.get(key)
            if cur is None or TIER_RANK[tier] < TIER_RANK[cur[0]]:
                idx[key] = (tier, v.kind.value)
        out[lens] = {"lex": list(sc.lex_tuple()), "index": idx}
    return out


def verdict_for(pair: dict, lens_idx: dict) -> dict:
    tk = lens_idx.get(frozenset((pair["a"]["uuid"], pair["b"]["uuid"])))
    if tk is None:
        return {"tier": "unpriced", "kind": None}
    return {"tier": tk[0], "kind": tk[1]}


def _pair_geometry(pair: dict) -> str:
    return "".join(f"|{it['kind']}|{it['name']}|{','.join(f'{c:.2f}' for c in it['bbox'])}"
                   for it in (pair["a"], pair["b"]))


def geometry_key(fixture: str, pair: dict) -> str:
    return hashlib.sha1(f"{fixture}{_pair_geometry(pair)}".encode()).hexdigest()[:16]


def twin_key(pair: dict) -> str:
    """The pair's geometry with the sheet name left out. Hand references ship as
    ``good_placement`` + ``good_placement_wip`` twins and several corpus fixtures
    are byte-identical to their reference, so ~28 % of a corpus pass is the same
    overlap seen twice; the judge sees each twin once and the answer fans out."""
    return hashlib.sha1(_pair_geometry(pair).encode()).hexdigest()[:16]


def row_key(geom: str, verdicts: dict) -> str:
    v = ";".join(f"{lens}={verdicts[lens]['tier']}/{verdicts[lens]['kind']}"
                 for lens in sorted(verdicts))
    return hashlib.sha1(f"{geom}|{v}".encode()).hexdigest()[:16]


# --------------------------------------------------------------------------- crops

def crop_window(pair: dict) -> tuple[float, float, float, float]:
    """Sheet-mm window centred on the overlap: at least ``WINDOW_MM`` square, grown
    to hold the overlap rectangle plus a 3 mm margin, capped at ``MAX_WINDOW_MM``."""
    x0, y0, x1, y1 = pair["overlap"]
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    half = max(WINDOW_MM / 2, (x1 - x0) / 2 + 3.0, (y1 - y0) / 2 + 3.0)
    half = min(half, MAX_WINDOW_MM / 2)
    return (cx - half, cy - half, cx + half, cy + half)


def cut_crop(sheet_img, pair: dict, out_png: Path, *, dpi: int) -> None:
    """Side-by-side crop: raw ink | A (blue) and B (magenta) outlined."""
    from PIL import Image, ImageDraw

    s = dpi / 25.4
    wx0, wy0, wx1, wy1 = crop_window(pair)
    box = tuple(int(round(v * s)) for v in (wx0, wy0, wx1, wy1))
    raw = sheet_img.crop(box)           # PIL pads out-of-range with black; fine
    k = max(1.0, PANEL_PX / raw.width)
    size = (int(raw.width * k), int(raw.height * k))
    raw = raw.resize(size, Image.LANCZOS)
    ann = raw.copy()
    d = ImageDraw.Draw(ann)

    def px(x, y):
        return ((x - wx0) * s * k, (y - wy0) * s * k)

    for side, col in (("a", (30, 90, 230)), ("b", (220, 0, 200))):
        bx0, by0, bx1, by1 = pair[side]["bbox"]
        d.rectangle([*px(bx0, by0), *px(bx1, by1)], outline=col, width=3)
    gap = 12
    out = Image.new("RGB", (raw.width * 2 + gap, raw.height), (128, 128, 128))
    out.paste(raw, (0, 0))
    out.paste(ann, (raw.width + gap, 0))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    out.save(out_png)


# --------------------------------------------------------------------------- sheet

def _corpus_jobs(fixtures: Optional[list[str]]) -> list[tuple[str, str]]:
    from kicad_mcp.authoring.sch_gd.verification.golden import GOLDEN_DIR, list_fixtures
    routine = set(list_fixtures())
    names = sorted(p.name[:-len(".combo.json")] for p in GOLDEN_DIR.glob("*.combo.json"))
    names = [n for n in names if n in routine]
    if fixtures:
        names = [n for n in names if n in fixtures]
    return [("corpus", n) for n in names]


HAND_DIR = Path(__file__).resolve().parents[1] / "tests" / "datasets" / "hand_authored_references"


def _hand_jobs(fixtures: Optional[list[str]]) -> list[tuple[str, str]]:
    jobs = []
    for d in sorted(p for p in HAND_DIR.iterdir() if p.is_dir()):
        if fixtures and d.name not in fixtures:
            continue
        for sch in sorted(d.glob("*.kicad_sch")):
            if sch.name.startswith("good_placement") or sch.name == "hand_wired.kicad_sch":
                jobs.append(("hand", f"{d.name}/{sch.name}"))
    return jobs


def _materialise(source: str, name: str, sheets_dir: Path) -> tuple[Path, Optional[dict], dict]:
    """Return ``(sch_path, spec, meta)`` for one job, emitting corpus sheets."""
    if source == "corpus":
        from kicad_mcp.authoring.sch_gd.verification.golden import GOLDEN_DIR, emit_fixed, load_spec
        combo = json.loads((GOLDEN_DIR / f"{name}.combo.json").read_text())["combo"]
        sch = sheets_dir / "corpus" / f"{name}.kicad_sch"
        sch.parent.mkdir(parents=True, exist_ok=True)
        if not sch.exists():
            sch.write_text(emit_fixed(name, combo))
        return sch, load_spec(name), {"combo": combo}
    d, fname = name.split("/", 1)
    sch = HAND_DIR / d / fname
    spec_p = HAND_DIR / d / "spec.json"
    spec = json.loads(spec_p.read_text()) if spec_p.exists() else None
    return sch, spec, {}


def build_sheet(args) -> int:
    import kicad_mcp
    from kicad_mcp.rendering import render_schematic

    out_dir = Path(args.out) if args.out else _default_out()
    out_dir.mkdir(parents=True, exist_ok=True)
    sheets_dir = out_dir / "sheets"
    crops_dir = out_dir / "crops"
    fixtures = args.fixtures.split(",") if args.fixtures else None
    lenses = args.lenses.split(",")
    jobs = ([] if args.no_corpus else _corpus_jobs(fixtures)) + \
           ([] if args.no_hand else _hand_jobs(fixtures))

    prev: dict = {}
    if args.prev:
        for r in _read_jsonl(Path(args.prev)):
            if _valid_vlm(r.get("vlm")):
                prev[r["geom"]] = r
    print(f"kicad_mcp from {kicad_mcp.__path__[0]}; {len(jobs)} sheets; lenses={lenses}; "
          f"prev judgments={len(prev)}", flush=True)

    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    rows, summary, t0 = [], [], time.time()
    for source, name in jobs:
        t1 = time.time()
        try:
            sch, spec, meta = _materialise(source, name, sheets_dir)
            pairs = census_pairs(sch, min_area=args.min_area)
            verdicts = lens_verdicts(sch, spec, lenses)
        except Exception as e:  # noqa: BLE001 — one bad sheet must not sink a pass
            print(f"[SKIP] {source}:{name}: {type(e).__name__}: {e}", flush=True)
            summary.append({"source": source, "fixture": name, "error": f"{type(e).__name__}: {e}"})
            continue
        fx_rows, need_crop = [], []
        for i, p in enumerate(pairs):
            v = {lens: verdict_for(p, verdicts[lens]["index"]) for lens in lenses}
            geom = geometry_key(name, p)
            key = row_key(geom, v)
            row = {"key": key, "geom": geom, "twin": twin_key(p), "source": source, "fixture": name,
                   "sch": str(sch), "a": p["a"], "b": p["b"], "overlap": p["overlap"],
                   "area": p["area"], "scorer": v, "crop": None, "vlm": None}
            old = prev.get(geom)
            moved = old is not None and old["key"] != key
            if moved:
                row["verdict_moved"], row["prev_scorer"] = True, old["scorer"]
            if old is not None and not (moved and args.rejudge_moved):
                row["vlm"], row["crop"], row["carried"] = old["vlm"], old.get("crop"), True
            else:
                safe = name.replace("/", "__").replace(".kicad_sch", "")
                row["crop"] = str(crops_dir / source / safe / f"{i:03d}_{geom}.png")
                need_crop.append(row)
            fx_rows.append(row)
        if need_crop and not args.no_render:
            png = sheets_dir / "png" / source / (name.replace("/", "__").replace(".kicad_sch", "") + ".png")
            png.parent.mkdir(parents=True, exist_ok=True)
            try:
                res = render_schematic(sch, png, dpi=args.dpi)
                if not res.get("ok", True):
                    raise RuntimeError(res.get("reason", "render_schematic returned ok=False"))
                img = Image.open(res.get("png_path") or png).convert("RGB")
            except Exception as e:  # noqa: BLE001 — an unrenderable sheet loses its crops only
                err = f"render failed: {type(e).__name__}: {e}"
                print(f"[NO-CROP] {source}:{name}: {err}", flush=True)
                for row in need_crop:
                    row["crop"], row["crop_error"] = None, err
            else:
                for row in need_crop:
                    cut_crop(img, row, Path(row["crop"]), dpi=args.dpi)
        rows.extend(fx_rows)
        summary.append({"source": source, "fixture": name, "pairs": len(fx_rows),
                        "new": len(need_crop),
                        "lex": {lens: verdicts[lens]["lex"] for lens in lenses}})
        print(f"[{source}] {name:<48} pairs={len(fx_rows):3d} new={len(need_crop):3d} "
              f"({time.time() - t1:.1f}s)", flush=True)

    sheet_path = out_dir / "judgments.jsonl"
    _write_jsonl(sheet_path, rows)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=1))
    n_new = sum(1 for r in rows if not r.get("carried"))
    n_moved = sum(1 for r in rows if r.get("verdict_moved"))
    print(f"\n{len(rows)} pairs over {len(summary)} sheets, {n_new} need judging, "
          f"{len(rows) - n_new} carried forward ({n_moved} with a moved verdict); "
          f"{time.time() - t0:.0f}s -> {sheet_path}")
    return 0


def _default_out() -> Path:
    from kicad_mcp.render_dir import category_render_dir
    return category_render_dir("schematic", "1553-calibrate-scorer")


# --------------------------------------------------------------------------- judge

def _blind_description(row: dict) -> str:
    a, b = row["a"], row["b"]
    return (f"A (blue) = {a['kind'].replace('_', ' ')} '{a['name']}'; "
            f"B (magenta) = {b['kind'].replace('_', ' ')} '{b['name']}'")


def _valid_vlm(v) -> bool:
    return (isinstance(v, dict) and v.get("tier") in VLM_TIERS
            and v.get("readable") in ("yes", "no"))


def _unjudged_twins(rows: list[dict]) -> list[dict]:
    """One representative row per unjudged twin group that has a crop."""
    seen, todo = set(), []
    for r in rows:
        tw = r.get("twin", r["key"])
        if _valid_vlm(r.get("vlm")) or not r.get("crop") or tw in seen \
                or not Path(r["crop"]).exists():
            continue
        seen.add(tw)
        todo.append(r)
    return todo


def _apply_answers(rows: list[dict], answers: dict) -> int:
    """Write each answer (keyed by row key) into its row and every unjudged twin."""
    by_twin = {}
    for r in rows:
        if r["key"] in answers:
            by_twin[r.get("twin", r["key"])] = answers[r["key"]]
    n = 0
    for r in rows:
        a = answers.get(r["key"]) or (None if _valid_vlm(r.get("vlm"))
                                      else by_twin.get(r.get("twin", r["key"])))
        if a is not None:
            r["vlm"], n = dict(a), n + 1
    return n


def judge(args) -> int:
    sheet = Path(args.sheet)
    rows = _read_jsonl(sheet)
    if args.export:
        todo = _unjudged_twins(rows)
        bdir = sheet.parent / "batches"
        bdir.mkdir(exist_ok=True)
        for old in bdir.glob("batch_*.json"):
            old.unlink()
        for i in range(0, len(todo), args.batch):
            chunk = [{"key": r["key"], "crop": r["crop"], "pair": _blind_description(r)}
                     for r in todo[i:i + args.batch]]
            (bdir / f"batch_{i // args.batch:03d}.json").write_text(json.dumps(chunk, indent=1))
        (bdir / "RUBRIC.txt").write_text(JUDGE_RUBRIC)
        print(f"{len(todo)} unjudged pairs (twins folded) -> {bdir} "
              f"({-(-len(todo) // args.batch)} batches)")
        return 0
    if args.ingest:
        answers = {}
        for p in args.ingest:
            for r in _read_jsonl(Path(p)):
                answers[r["key"]] = {k: r[k] for k in ("readable", "tier", "reason") if k in r}
        bad = sum(1 for a in answers.values() if not _valid_vlm(a))
        n = _apply_answers(rows, {k: a for k, a in answers.items() if _valid_vlm(a)})
        _write_jsonl(sheet, rows)
        print(f"ingested {len(answers) - bad} judgments ({bad} malformed skipped), "
              f"filled {n} rows incl. twins, into {sheet}")
        return 0
    return _judge_api(sheet, rows, args)


def _judge_api(sheet: Path, rows: list[dict], args) -> int:
    import base64
    import os
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY not set: use `judge --export` and fill the batches by hand "
              "or with an agent, then `judge --ingest`.", file=sys.stderr)
        return 2
    import anthropic
    client = anthropic.Anthropic()
    todo = _unjudged_twins(rows)[: args.limit or None]
    for i, r in enumerate(todo):
        data = base64.standard_b64encode(Path(r["crop"]).read_bytes()).decode()
        msg = client.messages.create(
            model=args.model, max_tokens=200, system=JUDGE_RUBRIC,
            messages=[{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                             "data": data}},
                {"type": "text", "text": _blind_description(r)}]}])
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        try:
            v = json.loads(text[text.index("{"): text.rindex("}") + 1])
        except ValueError:
            v = None
        if _valid_vlm(v):
            r["vlm"] = {k: v[k] for k in ("readable", "tier", "reason") if k in v}
        if (i + 1) % 25 == 0:
            _write_jsonl(sheet, rows)
            print(f"  {i + 1}/{len(todo)}", flush=True)
    _apply_answers(rows, {r["key"]: r["vlm"] for r in todo if _valid_vlm(r.get("vlm"))})
    _write_jsonl(sheet, rows)
    print(f"judged {len(todo)} rows via {args.model}")
    return 0


# --------------------------------------------------------------------------- report

def pair_class(row: dict) -> str:
    kinds = sorted((row["a"]["kind"], row["b"]["kind"]))
    return " x ".join(kinds)


def agreement(rows: list[dict], lens: str) -> dict:
    """Band agreement and the confusion matrix for one lens over judged rows."""
    judged = [r for r in rows if _valid_vlm(r.get("vlm"))]
    cm: Counter = Counter()
    per_class: dict = defaultdict(lambda: [0, 0])
    disagree: Counter = Counter()
    by_fixture: Counter = Counter()
    under = over = 0
    for r in judged:
        st = r["scorer"][lens]["tier"]
        vt = r["vlm"]["tier"]
        cm[(st, vt)] += 1
        cls = pair_class(r)
        ok = BAND[st] == BAND[vt]
        per_class[cls][0] += ok
        per_class[cls][1] += 1
        if not ok:
            direction = ("UNDER" if BANDS.index(BAND[vt]) < BANDS.index(BAND[st]) else "OVER")
            under += direction == "UNDER"
            over += direction == "OVER"
            disagree[(direction, cls, r["scorer"][lens]["kind"] or "unpriced",
                      BAND[st], BAND[vt])] += 1
            by_fixture[r["fixture"]] += 1
    n = len(judged)
    agreed = sum(c for (st, vt), c in cm.items() if BAND[st] == BAND[vt])
    exact = sum(c for (st, vt), c in cm.items()
                if st == vt or (st == "unpriced" and vt == "none"))
    return {"lens": lens, "judged": n, "unjudged": len(rows) - n,
            "band_agreement": agreed / n if n else 0.0,
            "exact_agreement": exact / n if n else 0.0,
            "under_priced": under, "over_priced": over,
            "confusion": cm, "per_class": dict(per_class),
            "disagreements": disagree, "by_fixture": by_fixture}


def format_report(ag: dict, *, top: int = 15) -> str:
    L = []
    L.append(f"== lens {ag['lens']}: {ag['judged']} judged ({ag['unjudged']} unjudged) — "
             f"band agreement {ag['band_agreement']:.3f}, exact {ag['exact_agreement']:.3f}; "
             f"under-priced {ag['under_priced']}, over-priced {ag['over_priced']}")
    rows_t = (*TIERS, "unpriced")
    L.append("confusion (rows = scorer, cols = VLM):")
    L.append(f"{'':>10} " + " ".join(f"{t:>8}" for t in VLM_TIERS))
    for st in rows_t:
        L.append(f"{st:>10} " + " ".join(f"{ag['confusion'].get((st, vt), 0):>8}" for vt in VLM_TIERS))
    L.append("per pair class (agreed/judged):")
    for cls, (ok, n) in sorted(ag["per_class"].items(), key=lambda kv: -kv[1][1]):
        L.append(f"  {cls:<34} {ok:>4}/{n:<4} {ok / n:.2f}")
    L.append("top disagreement classes (direction, pair, scorer kind, scorer band -> VLM band):")
    for (d, cls, kind, sb, vb), c in ag["disagreements"].most_common(top):
        L.append(f"  {c:>4}  {d:<5} {cls:<30} {kind:<32} {sb} -> {vb}")
    L.append("top fixtures by disagreement:")
    for fx, c in ag["by_fixture"].most_common(top):
        L.append(f"  {c:>4}  {fx}")
    return "\n".join(L)


def interjudge(rows: list[dict], answers: list[dict]) -> dict:
    """Agreement between the sheet's judge and a SECOND independent judge on the
    pairs both judged — the noise ceiling for the scorer-vs-judge number: a scorer
    cannot be expected to agree with a judge more often than two judges agree."""
    first = {r["key"]: r["vlm"] for r in rows if _valid_vlm(r.get("vlm"))}
    both = [(first[a["key"]]["tier"], a["tier"]) for a in answers
            if _valid_vlm(a) and a["key"] in first]
    n = len(both)
    return {"n": n,
            "band": sum(BAND[x] == BAND[y] for x, y in both) / n if n else 0.0,
            "exact": sum(x == y for x, y in both) / n if n else 0.0,
            "pairs": Counter((x, y) for x, y in both if x != y)}


def report(args) -> int:
    rows = _read_jsonl(Path(args.sheet))
    lenses = args.lens.split(",")
    worst = 1.0
    for lens in lenses:
        ag = agreement(rows, lens)
        print(format_report(ag, top=args.top))
        moved = [r for r in rows if r.get("verdict_moved") and _valid_vlm(r.get("vlm"))
                 and lens in r.get("prev_scorer", {})]
        if moved:
            before = sum(BAND[r["prev_scorer"][lens]["tier"]] == BAND[r["vlm"]["tier"]]
                         for r in moved)
            after = sum(BAND[r["scorer"][lens]["tier"]] == BAND[r["vlm"]["tier"]] for r in moved)
            print(f"verdict moved since --prev on {len(moved)} judged pairs: "
                  f"agreed {before} before -> {after} after")
        print()
        worst = min(worst, ag["band_agreement"])
    if args.second_judge:
        ij = interjudge(rows, [a for f in args.second_judge for a in _read_jsonl(Path(f))])
        print(f"== inter-judge ceiling: {ij['n']} pairs judged twice — band agreement "
              f"{ij['band']:.3f}, exact {ij['exact']:.3f}")
        for (t1, t2), c in ij["pairs"].most_common(8):
            print(f"  {c:>4}  {t1} -> {t2}")
    if args.assert_agreement is not None and worst < args.assert_agreement:
        print(f"FAIL: band agreement {worst:.3f} < {args.assert_agreement}", file=sys.stderr)
        return 1
    return 0


# --------------------------------------------------------------------------- ledger

LEDGER = (Path(__file__).resolve().parents[1] / "tests" / "goldens" / "calibrate_scorer"
          / "judgments.jsonl")
_LEDGER_FIELDS = ("key", "geom", "twin", "source", "fixture", "area", "scorer", "vlm")


def ledger(args) -> int:
    """Strip a judged sheet to the committable ledger: no crop/sheet paths (they are
    per-box), no uuids, one row per judged pair. ``sheet --prev LEDGER`` carries it."""
    rows = [r for r in _read_jsonl(Path(args.sheet)) if _valid_vlm(r.get("vlm"))]
    out = Path(args.out) if args.out else LEDGER
    out.parent.mkdir(parents=True, exist_ok=True)
    slim = []
    for r in rows:
        d = {k: r[k] for k in _LEDGER_FIELDS if k in r}
        d["a"] = {k: r["a"][k] for k in ("kind", "name")}
        d["b"] = {k: r["b"][k] for k in ("kind", "name")}
        slim.append(d)
    slim.sort(key=lambda d: (d["source"], d["fixture"], d["geom"]))
    _write_jsonl(out, slim)
    print(f"{len(slim)} judged pairs -> {out}")
    return 0


# --------------------------------------------------------------------------- io

def _read_jsonl(p: Path) -> list[dict]:
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]


def _write_jsonl(p: Path, rows: list[dict]) -> None:
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    tmp.replace(p)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("sheet", help="census + verdicts + crops -> judgments.jsonl")
    s.add_argument("--out", help="output dir (default renders/schematic/<date>/1553-calibrate-scorer)")
    s.add_argument("--fixtures", help="comma list (corpus names or hand-ref dir names)")
    s.add_argument("--no-corpus", action="store_true")
    s.add_argument("--no-hand", action="store_true")
    s.add_argument("--no-render", action="store_true", help="census + verdicts only")
    s.add_argument("--lenses", default=",".join(LENSES))
    s.add_argument("--min-area", type=float, default=0.05)
    s.add_argument("--dpi", type=int, default=DEFAULT_DPI)
    s.add_argument("--prev", help="previous judgments.jsonl to carry judgments from (by geometry)")
    s.add_argument("--rejudge-moved", action="store_true",
                   help="with --prev: do not carry a judgment whose scorer verdict moved")

    j = sub.add_parser("judge", help="fill vlm slots (API, or export/ingest for a manual judge)")
    j.add_argument("sheet")
    j.add_argument("--export", action="store_true", help="write blind batches for a manual judge")
    j.add_argument("--batch", type=int, default=40)
    j.add_argument("--ingest", nargs="+", help="answer JSONL files: {key, readable, tier, reason}")
    j.add_argument("--model", default="claude-opus-5")
    j.add_argument("--limit", type=int, default=0)

    r = sub.add_parser("report", help="agreement report over a filled sheet")
    r.add_argument("sheet")
    r.add_argument("--lens", default="production", help="comma list of lenses")
    r.add_argument("--top", type=int, default=15)
    r.add_argument("--assert-agreement", type=float, default=None)
    r.add_argument("--second-judge", nargs="+",
                   help="answer JSONL(s) from an independent re-judge: prints the inter-judge ceiling")

    g = sub.add_parser("ledger", help="write the committable judgment ledger from a judged sheet")
    g.add_argument("sheet")
    g.add_argument("--out", help="default tests/goldens/calibrate_scorer/judgments.jsonl")

    a = ap.parse_args(argv)
    return {"sheet": build_sheet, "judge": judge, "report": report, "ledger": ledger}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
