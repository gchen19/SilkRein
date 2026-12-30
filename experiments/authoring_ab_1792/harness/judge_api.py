"""SR-2082 — blind judges through the Claude API (Message Batches), instead of in-session sub-agents.

usage: judge_api.py <batch_dir> --max-usd N [--out DIR] [--judges j1=MODEL,j2_mirrored=MODEL,j3=MODEL]
                    [--effort high] [--max-tokens 8000] [--key-file PATH] [--limit N] [--dry-run] [--no-wait]
                    [--tiles] [--design pair|rubric|absolute|context] [--targeted]

batch_dir holds compose_r3.py's output: manifest.json ({pair id: "schematic"|"pcb"}), <pair>.png and the
side-swapped <pair>_m.png. Writes <out>/{j1,j2_mirrored,j3}.json (+ .reasons.json, .model.txt) in the shape
analyze_r3.py / analyze_r4.py read (out defaults to <batch_dir>/judges), and <out>/api_run.json with the
per-ballot usage and dollar cost.

What differs from the in-session judges, on purpose:
  * one request per (judge, pair) — a judge never sees another pair, so there is no order or calibration
    effect across the batch;
  * the model is the exact ID in the request, never a session default, and there is NO refusal fallback:
    a fallback would silently swap the judge. A refused, truncated or malformed ballot is left missing;
  * a mirrored judge (name ends `_mirrored`) is sent <pair>_m.png and its LEFT/RIGHT is recorded as seen —
    the analyzer flips it, as it always did;
  * an image over the API's vision limit is downscaled HERE (Lanczos) and the size sent is recorded, so
    the stimulus is a fact of the run rather than a server-side detail. With --tiles such a pair is
    ALSO sent as full-resolution crops of each side (cut at the composer's black divider, then into
    bands that fit the limit), each labelled LEFT/RIGHT, after the whole-pair overview.

SR-2108 judge DESIGNS (--design), all writing the same <judge>.json / .reasons.json so the analyzers read them:
  * pair      — the SR-2082 protocol: one pair image, holistic LEFT/RIGHT/TIE (default; byte-identical ask);
  * rubric    — the same image; the judge first gives LEFT/RIGHT/TIE for EACH of the prompt's three
                priorities, then the overall verdict. Per-criterion verdicts go to <judge>.rubric.json;
  * absolute  — each SIDE is cut out at the composer's divider and scored ALONE (1-10 per priority and
                overall, prompts/judge_<modality>_absolute.md). Scores go to <judge>.scores.json; the pair's
                verdict is the higher overall score, TIE when equal. Two requests per (judge, pair);
  * context   — ALL of a batch's pairs in ONE request, labelled by id, both modality prompts in the system
                prompt (the in-session judges' setup): one request per (judge, batch).

The run is idempotent. Ballots already in <out>/<judge>.json are never re-bought; a submitted batch is
recorded in <out>/api_state.json BEFORE polling, so a re-run collects it instead of paying twice; missing
ballots (errored, refused, truncated) are what the next run submits. Exit 0 = every ballot present,
1 = some missing (re-run), 2 = refused to submit (budget, key, unknown model).

PCB pairs (SR-2540): judge_pcb.md describes one stimulus — pcb_stimulus.py's labelled panel stack per
side — so a PCB pair image that is not a composed pair of such stacks is REFUSED (exit 2), and so is
a judge_pcb.md that no longer describes it. The request names each side's panels after the image (the
layer count varies with the board), and api_run.json records `stimulus_kind` per modality beside the
prompt hash.

SR-3180 --targeted (PCB pairs, 'pair' design, off by default): the same request also asks two narrower
questions the layout rulers cannot see — which side puts the crystal(s) closer to and better routed to
their MCU, and which keeps its connectors at the board edge with sensible clearance — each LEFT/RIGHT/TIE
with a one-line reason. The holistic verdict is still the first field of the reply. The answers go to
<judge>.targeted.json ({pair: {"crystal": v, "connector": v}}) and <judge>.targeted.reasons.json, recorded
AS SEEN like the holistic ballot (judge_report.py flips the mirrored judge and holds the controls to the
same rule). Schematic pairs never get it. A targeted request is a different ask, so the holistic ballots it
returns are not pooled with untargeted ones: an --out that holds a run of the other kind is REFUSED.

--dry-run calls nothing (not even to collect a batch an earlier run submitted) and prints the worst-case
bound and an ESTIMATE: per ballot, the measured cost where one is recorded (MEASURED_USD_PER_BALLOT, with
its source), else a token estimate from the image sizes actually sent; plus, for --targeted, an assumed
allowance for the two extra reasons (unmeasured).

Never reads key.json or forfeits.json: the sealed side assignment is not this script's business.
The API key comes from --key-file or $ANTHROPIC_API_KEY set for THIS process only — do not export it in
a shell profile, every interactive Claude Code session on the box would start billing the API.
"""
import argparse
import base64
import hashlib
import io
import json
import math
import os
import sys
import time
from pathlib import Path

# $ per million tokens (input, output), first-party list prices as of 2026-10-06 (Opus 5.6: 2026-12-10).
# Batches bill at half.
PRICES = {
    "claude-fable-5-1": (10.00, 50.00),
    "claude-opus-5-6": (4.00, 20.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}
BATCH_DISCOUNT = 0.5
DEFAULT_JUDGES = "j1=claude-opus-5-6,j2_mirrored=claude-sonnet-5-5,j3=claude-fable-5-1"
MAX_EDGE_PX, MAX_AREA_PX, MAX_IMAGE_TOKENS = 2576, 3_750_000, 4784   # high-resolution vision tier
PROMPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "prompts")
FILE_OUTPUT_CLAUSE = "Write your answer as JSON"   # the in-session prompts end by naming a file to write
VERDICT_SCHEMA = {
    "type": "object",
    "properties": {"verdict": {"type": "string", "enum": ["LEFT", "RIGHT", "TIE"]},
                   "reason": {"type": "string"}},
    "required": ["verdict", "reason"],
    "additionalProperties": False,
}
ASK = "Compare LEFT and RIGHT in this image. Give your verdict and a one-line reason."
# SR-3180: the targeted PCB questions. Appended to the pair's ask; the holistic verdict stays first.
TARGETED_FIELDS = ("crystal", "connector")
ASK_TARGETED = (" Then answer two narrower questions about the same two boards, each LEFT, RIGHT or TIE with its "
                "own one-line reason. Crystal: which side places the crystal(s) closer to their MCU and routes "
                "them to it better (short, direct tracks, load caps tight)? Connector: which side keeps its "
                "connectors at the board edge with sensible clearance? Answer TIE to a question when there is no "
                "real difference, or when neither board has a crystal (or a connector).")
TARGETED_SCHEMA = {
    "type": "object",
    "properties": {"verdict": {"type": "string", "enum": ["LEFT", "RIGHT", "TIE"]},
                   "reason": {"type": "string"},
                   **{f"{f}_{k}": ({"type": "string", "enum": ["LEFT", "RIGHT", "TIE"]} if k == "verdict"
                                   else {"type": "string"})
                      for f in TARGETED_FIELDS for k in ("verdict", "reason")}},
    "required": ["verdict", "reason", *(f"{f}_{k}" for f in TARGETED_FIELDS for k in ("verdict", "reason"))],
    "additionalProperties": False,
}
# Measured $ per ballot (batch price, holistic ask) where a run log records one, with its source. Used
# only for the --dry-run estimate; anything not here is token-estimated. Key: (model, modality, tiles sent).
MEASURED_USD_PER_BALLOT = {
    ("claude-opus-5-5", "schematic", False): (
        0.0125, "judge-schematic skill: $0.025 per pair in both orders (SR-2108)"),
    ("claude-opus-5-5", "pcb", False): (
        0.015, "Opus stack ballots, afe4ch/rp2040_min/daq_node: $0.013-0.015 "
               "(experiments/judge_planted_defects_2542/judging/stack_v1*/*/*/batch1/api_run.json)"),
    ("claude-opus-5-5", "pcb", True): (
        0.060, "Opus tiles ballots, daq_node: $0.060 (judge_planted_defects_2542/judging/stack_v1_tiles*; "
               "skill: $0.12 per 4-layer pair in both orders, SR-2803)"),
}
EST_OUTPUT_TOKENS = 400          # token-estimate fallback: about the Opus PCB ballots above (190-390 out)
TARGETED_EXTRA_OUTPUT_TOKENS = 250   # ASSUMED allowance for the two targeted verdicts + reasons; unmeasured
DESIGNS = ("pair", "rubric", "absolute", "context")
CRITERIA = {"schematic": ("connectivity", "text", "flow"), "pcb": ("manufacturable", "electrical", "craft")}
ASK_RUBRIC = ("Compare LEFT and RIGHT in this image. First give LEFT, RIGHT or TIE for each priority on its own "
              "({names}: priorities 1, 2 and 3), then your overall verdict weighing the priorities in order, "
              "and a one-line reason.")
ASK_ABSOLUTE = ("Score this one drawing: an integer 1-10 for each priority ({names}: priorities 1, 2 and 3), "
                "an overall score 1-10, and a one-line reason.")
ASK_CONTEXT = ("Above are {n} pairs, each labelled with its id and whether it is a schematic or a PCB. "
               "For EVERY pair give a verdict (LEFT, RIGHT or TIE) and a one-line reason, keyed by its id.")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pcb_stimulus  # noqa: E402

STIMULUS_KIND = {"pcb": pcb_stimulus.STIMULUS_KIND, "schematic": "sheet"}
PAIR_TOP_PX = 60   # compose.pair_image pastes the drawings below a 60 px label band
ASK_TILES = ("The first image is the whole pair, reduced to fit. The images after it are full-resolution "
             "crops of the SAME two drawings, each labelled with its side; use them to read detail the "
             "overview blurs. Compare LEFT and RIGHT. Give your verdict and a one-line reason.")


def rubric_schema(modality):
    names = CRITERIA[modality]
    return {"type": "object",
            "properties": {"criteria": {"type": "object",
                                        "properties": {n: {"type": "string", "enum": ["LEFT", "RIGHT", "TIE"]}
                                                       for n in names},
                                        "required": list(names), "additionalProperties": False},
                           "verdict": {"type": "string", "enum": ["LEFT", "RIGHT", "TIE"]},
                           "reason": {"type": "string"}},
            "required": ["criteria", "verdict", "reason"], "additionalProperties": False}


def absolute_schema(modality):
    names = CRITERIA[modality]
    # No minimum/maximum: the structured-output API rejects them on integers (every request of the first
    # absolute batch errored on exactly that), so the 1-10 range lives in the prompt and is checked on read.
    score = {"type": "integer"}
    return {"type": "object",
            "properties": {"scores": {"type": "object", "properties": {n: score for n in names},
                                      "required": list(names), "additionalProperties": False},
                           "overall": score, "reason": {"type": "string"}},
            "required": ["scores", "overall", "reason"], "additionalProperties": False}


def context_schema(pids):
    one = {"type": "object", "properties": {"verdict": {"type": "string", "enum": ["LEFT", "RIGHT", "TIE"]},
                                            "reason": {"type": "string"}},
           "required": ["verdict", "reason"], "additionalProperties": False}
    return {"type": "object",
            "properties": {"verdicts": {"type": "object", "properties": {p: one for p in pids},
                                        "required": list(pids), "additionalProperties": False}},
            "required": ["verdicts"], "additionalProperties": False}


def system_prompt(modality):
    """The committed judge prompt, minus its write-to-a-file sentence (the reply is structured here)."""
    text = Path(PROMPTS, f"judge_{modality}.md").read_text()
    head, sep, _ = text.partition(FILE_OUTPUT_CLAUSE)
    if not sep:
        raise SystemExit(f"judge_{modality}.md no longer ends with {FILE_OUTPUT_CLAUSE!r} — re-check the prompt cut")
    return head.rstrip()


def system_prompt_absolute(modality):
    return Path(PROMPTS, f"judge_{modality}_absolute.md").read_text().rstrip()


def check_stimulus(batch_dir, manifest, judges, design):
    """SR-2540: the PCB prompt and every PCB image this run would send must be the same stimulus kind.
    Returns {pair id: {suffix: pair meta}} for the PCB pairs; SystemExit('REFUSED: …') otherwise."""
    pcb = sorted(p for p, m in manifest.items() if m == "pcb")
    if not pcb:
        return {}
    if design == "absolute":
        pcb_stimulus.check_prompt(system_prompt_absolute("pcb"), "judge_pcb_absolute.md")
    else:
        pcb_stimulus.check_prompt(system_prompt("pcb"))
    suffixes = sorted({"_m" if j.endswith("_mirrored") else "" for j in judges})
    return {p: {s: pcb_stimulus.require_pair(os.path.join(batch_dir, f"{p}{s}.png")) for s in suffixes}
            for p in pcb}


def system_prompt_context(modalities):
    """Both committed prompts under headings, as the in-session judge brief laid them out."""
    parts = ["You are a judge in a blind A/B comparison of electronics design drawings. Each image is one pair "
             "(LEFT vs RIGHT), labelled with its id. Some pairs are schematics and some are PCB layouts; use the "
             "matching instructions for each. Judge only from the images."]
    for m in sorted(modalities):
        parts.append(f"## Instructions for {m.upper()} pairs\n{system_prompt(m)}")
    return "\n\n".join(parts)


def resized_size(width, height, max_edge=MAX_EDGE_PX, max_tokens=MAX_IMAGE_TOKENS):
    """The size the API resizes an image to before it reads it — the reference implementation in
    Anthropic's vision docs ("How Claude resizes and pads images", read 2026-11-16): the largest
    aspect-preserving size whose 28 px patches fit the edge AND number at most `max_tokens`.
    SR-2559: this script used to reduce to 2576 px / 3.75 MP, which is not that rule — a 2534 x 2004
    pair went out at 2177 x 1722 = 78 x 62 = 4836 patches, over the 4784 budget, so the server
    resized it once more and the size recorded as sent was not the size judged."""
    def fits(w, h):
        return (math.ceil(w / 28) * 28 <= max_edge and math.ceil(h / 28) * 28 <= max_edge
                and math.ceil(w / 28) * math.ceil(h / 28) <= max_tokens)
    if fits(width, height):
        return width, height
    if height > width:
        h, w = resized_size(height, width, max_edge, max_tokens)
        return w, h
    aspect, lo, hi = width / height, 1, width      # lo always fits; hi never fits
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if fits(mid, max(round(mid / aspect), 1)):
            lo = mid
        else:
            hi = mid
    return lo, max(round(lo / aspect), 1)


def encode_image(path):
    """(base64 png, [w, h] sent, [w, h] on disk). Downscales only when over the vision limit, and
    then to exactly the size the API would have resized it to (`resized_size`)."""
    from PIL import Image
    im = Image.open(path) if isinstance(path, (str, os.PathLike)) else path
    w, h = im.size
    sw, sh = resized_size(w, h)
    if (sw, sh) == (w, h):
        if isinstance(path, (str, os.PathLike)):
            return base64.standard_b64encode(Path(path).read_bytes()).decode(), [w, h], [w, h]
        return png_block(im)["source"]["data"], [w, h], [w, h]
    buf = io.BytesIO()
    im.convert("RGB").resize((sw, sh), Image.LANCZOS).save(buf, "PNG")
    return base64.standard_b64encode(buf.getvalue()).decode(), [sw, sh], [w, h]


def png_block(im):
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                        "data": base64.standard_b64encode(buf.getvalue()).decode()}}


def find_divider(im):
    """(x0, x1) of compose.pair_image's full-height black rule between LEFT and RIGHT."""
    import numpy as np
    dark = (np.asarray(im.convert("L")).max(axis=0) < 80).nonzero()[0]
    runs = [r for r in np.split(dark, (np.diff(dark) > 1).nonzero()[0] + 1) if len(r) >= 2]
    if len(runs) != 1:
        raise SystemExit(f"expected one LEFT|RIGHT divider, found {len(runs)} — not a compose.py pair image?")
    return int(runs[0][0]), int(runs[0][-1])


def side_tiles(im):
    """[(label, crop box)] — each side of the pair cut into bands that fit the vision limit unscaled."""
    w, h = im.size
    x0, x1 = find_divider(im)
    tiles = []
    for side, (a, b) in (("LEFT", (0, x0)), ("RIGHT", (x1 + 1, w))):
        cols = math.ceil((b - a) / MAX_EDGE_PX)
        cw = math.ceil((b - a) / cols)
        rows = math.ceil(h / min(MAX_EDGE_PX, MAX_AREA_PX // cw))
        rh = math.ceil(h / rows)
        n = rows * cols
        for r in range(rows):
            for c in range(cols):
                box = (a + c * cw, r * rh, min(b, a + (c + 1) * cw), min(h, (r + 1) * rh))
                tiles.append((f"{side} — crop {r * cols + c + 1} of {n}"
                              + (", top to bottom" if rows > 1 and cols == 1 else ""), box))
    return tiles


def side_image(path, side):
    """One side of a compose.py pair image, without the LEFT/RIGHT label band."""
    from PIL import Image
    im = Image.open(path).convert("RGB")
    w, h = im.size
    x0, x1 = find_divider(im)
    a, b = (0, x0) if side == "LEFT" else (x1 + 1, w)
    return im.crop((a, min(PAIR_TOP_PX, h), b, h))


def image_block(data):
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}}


def user_content(path, tiles):
    """(content blocks, info) for one pair image; tiles only when the overview had to be reduced."""
    from PIL import Image
    data, sent, disk = encode_image(path)
    overview = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}}
    if not tiles or sent == disk:
        return [overview, {"type": "text", "text": ASK}], {"px_sent": sent, "px_disk": disk, "images": 1}
    im = Image.open(path).convert("RGB")
    content, boxes = [overview], []
    for label, box in side_tiles(im):
        content += [{"type": "text", "text": label}, png_block(im.crop(box))]
        boxes.append([label, list(box)])
    content.append({"type": "text", "text": ASK_TILES})
    return content, {"px_sent": sent, "px_disk": disk, "images": 1 + len(boxes), "tiles": boxes}


def parse_judges(spec):
    judges = dict(item.split("=", 1) for item in spec.split(","))
    unknown = sorted(set(judges.values()) - set(PRICES))
    if unknown:
        raise SystemExit(f"no price for {unknown}: add it to PRICES in {os.path.basename(__file__)} "
                         "(a judge whose cost cannot be bounded is not submitted)")
    return judges


def usd(model, input_tokens, output_tokens):
    pin, pout = PRICES[model]
    return (input_tokens * pin + output_tokens * pout) / 1e6 * BATCH_DISCOUNT


def worst_case_usd(model, system, max_tokens, images=1):
    """An upper bound, not an estimate: the largest image the tier bills, generous text, output at the cap
    (thinking counts toward max_tokens, so the cap bounds everything billed as output)."""
    text = (len(system) + len(ASK_TILES)) // 2 + 500 + 50 * images
    return usd(model, MAX_IMAGE_TOKENS * images + text, max_tokens)


def image_tokens(m):
    """Visual tokens of the images one request sends, from the sizes recorded in its meta."""
    sizes = [m["px_sent"]] if "px_sent" in m else [sent for _, sent, _ in m.get("px", [])]
    sizes += [[x1 - x0, y1 - y0] for _, (x0, y0, x1, y1) in m.get("tiles", [])]
    if not sizes:
        return MAX_IMAGE_TOKENS * m.get("images", 1)
    return sum(math.ceil(w / 28) * math.ceil(h / 28) for w, h in sizes)


def estimate_usd(m):
    """(estimated $, basis) for one ballot: measured where recorded, else from its tokens. The targeted
    allowance is added either way, because no measurement covers that ask."""
    extra = usd(m["model"], 0, TARGETED_EXTRA_OUTPUT_TOKENS) if m.get("targeted") else 0.0
    hit = MEASURED_USD_PER_BALLOT.get((m["model"], m.get("modality"), m.get("images", 1) > 1))
    if hit:
        return hit[0] + extra, "measured"
    text = m.get("system_chars", 0) // 4 + 200
    return usd(m["model"], image_tokens(m) + text, EST_OUTPUT_TOKENS) + extra, "tokens"


def print_estimate(meta):
    """The dry-run estimate, per judge, with its basis. Returns the total."""
    total, basis = 0.0, {}
    for m in meta.values():
        cost, how = estimate_usd(m)
        total += cost
        basis.setdefault(how, set()).add((m["model"], m.get("modality"), m.get("images", 1) > 1))
    n_targeted = sum(1 for m in meta.values() if m.get("targeted"))
    print(f"estimate ${total:.2f} for {len(meta)} ballots ({len(meta) and total / len(meta):.4f} per ballot)")
    for model, modality, tiled in sorted(basis.get("measured", ())):
        print(f"  measured: {model} {modality}{' tiles' if tiled else ''} — "
              f"{MEASURED_USD_PER_BALLOT[(model, modality, tiled)][1]}")
    if basis.get("tokens"):
        print(f"  token-estimated (no measurement): {sorted(str(k) for k in basis['tokens'])}; "
              f"{EST_OUTPUT_TOKENS} output tokens assumed")
    if n_targeted:
        print(f"  + {n_targeted} targeted ballots carry an ASSUMED {TARGETED_EXTRA_OUTPUT_TOKENS} extra output "
              "tokens each: the targeted ask's cost is not measured")
    return total


def load_json(path, default):
    return json.loads(Path(path).read_text()) if os.path.exists(path) else default


def dump_json(obj, path):
    tmp = path + ".tmp"
    Path(tmp).write_text(json.dumps(obj, indent=1, sort_keys=True))
    os.replace(tmp, path)


def build_requests(batch_dir, manifest, judges, have, effort, max_tokens, tiles=False, design="pair",
                   scores=None, targeted=False):
    """The requests not already answered, by design. Returns (requests, meta by custom_id).
    targeted (SR-3180): PCB pairs of the 'pair' design also get ASK_TARGETED and TARGETED_SCHEMA."""
    requests, meta = [], {}
    stimulus = check_stimulus(batch_dir, manifest, judges, design)

    def add(cid, model, system, content, schema, info, **extra):
        meta[cid] = {"judge": extra["judge"], "model": model, **extra, **info, "system_chars": len(system),
                     "worst_case_usd": worst_case_usd(model, system, max_tokens, info["images"])}
        requests.append({"custom_id": cid, "params": {
            "model": model, "max_tokens": max_tokens, "system": system,
            "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": schema}},
            "messages": [{"role": "user", "content": content}]}})

    for judge, model in judges.items():
        suffix = "_m" if judge.endswith("_mirrored") else ""
        if design == "context":
            pids = sorted(manifest)
            if all(p in have[judge] for p in pids):
                continue
            content, px = [], []
            for pid in pids:
                data, sent, disk = encode_image(os.path.join(batch_dir, f"{pid}{suffix}.png"))
                content += [{"type": "text", "text": f"{pid} ({manifest[pid]})"}, image_block(data)]
                px.append([pid, sent, disk])
            content.append({"type": "text", "text": ASK_CONTEXT.format(n=len(pids))})
            system = system_prompt_context(set(manifest.values()))
            add(f"{judge}__ctx__{os.path.basename(os.path.normpath(batch_dir))}", model, system, content,
                context_schema(pids), {"images": len(pids), "px": px}, judge=judge, pairs=pids,
                modality="mixed", image=f"*{suffix}.png")
            continue
        for pid, modality in sorted(manifest.items()):
            image = f"{pid}{suffix}.png"
            if design == "absolute":
                for side in ("LEFT", "RIGHT"):
                    if side in (scores or {}).get(judge, {}).get(pid, {}):
                        continue
                    data, sent, disk = encode_image(side_image(os.path.join(batch_dir, image), side))
                    system = system_prompt_absolute(modality)
                    ask = ASK_ABSOLUTE.format(names=", ".join(CRITERIA[modality]))
                    add(f"{judge}__{pid}__{side}", model, system, [image_block(data), {"type": "text", "text": ask}],
                        absolute_schema(modality), {"px_sent": sent, "px_disk": disk, "images": 1},
                        judge=judge, pair=pid, side=side, modality=modality, image=image)
                continue
            if pid in have[judge]:
                continue
            content, info = user_content(os.path.join(batch_dir, image), tiles)
            system = system_prompt(modality)
            if pid in stimulus:     # name each side's panels, as this judge sees the sides
                panels = stimulus[pid][suffix]
                content.insert(len(content) - 1, {"type": "text", "text": pcb_stimulus.pair_note(panels)})
                info = {**info, "panels": {s: panels[s] for s in ("LEFT", "RIGHT")}}
            extra = {}
            if design == "rubric":
                content[-1] = {"type": "text", "text": ASK_RUBRIC.format(names=", ".join(CRITERIA[modality]))}
                schema = rubric_schema(modality)
            elif targeted and modality == "pcb":
                content[-1] = {"type": "text", "text": content[-1]["text"] + ASK_TARGETED}
                schema, extra = TARGETED_SCHEMA, {"targeted": True}
            else:
                schema = VERDICT_SCHEMA
            add(f"{judge}__{pid}", model, system, content, schema, info,
                judge=judge, pair=pid, modality=modality, image=image, **extra)
    return requests, meta


def read_ballot(result):
    """(verdict, reason, usage dict, failure or None) from one batch result."""
    if result.result.type != "succeeded":
        return None, None, {}, result.result.type
    msg = result.result.message
    usage = {"input_tokens": msg.usage.input_tokens, "output_tokens": msg.usage.output_tokens}
    if msg.stop_reason != "end_turn":
        return None, None, usage, f"stop_reason={msg.stop_reason}"
    text = next((b.text for b in msg.content if b.type == "text"), "")
    try:
        d = json.loads(text)
    except ValueError:
        return None, None, usage, "unparseable reply"
    if not isinstance(d, dict):
        return None, None, usage, "unparseable reply"
    if "overall" in d:                      # absolute: one side's scores; the caller derives the verdict
        vals = [d["overall"], *d.get("scores", {}).values()]
        if not all(isinstance(v, int) and 1 <= v <= 10 for v in vals):
            return None, None, usage, f"score out of range: {vals}"
        return d, None, usage, None
    if "verdicts" in d:                     # context: the caller unpacks it
        return d, None, usage, None
    try:
        verdict, reason = d["verdict"], d["reason"]
    except (KeyError, TypeError):
        return None, None, usage, "unparseable reply"
    if verdict not in ("LEFT", "RIGHT", "TIE"):
        return None, None, usage, f"verdict={verdict!r}"
    if "crystal_verdict" in d:              # targeted (SR-3180): every field must be a verdict too
        bad = [f for f in TARGETED_FIELDS if d.get(f"{f}_verdict") not in ("LEFT", "RIGHT", "TIE")]
        if bad:
            return None, None, usage, f"{bad[0]}_verdict={d.get(bad[0] + '_verdict')!r}"
    return (d if "criteria" in d or "crystal_verdict" in d else verdict), reason, usage, None


def absolute_verdict(sides):
    """LEFT/RIGHT by the higher overall score, TIE when equal; None until both sides are scored."""
    if not {"LEFT", "RIGHT"} <= set(sides):
        return None, None
    l, r = sides["LEFT"]["overall"], sides["RIGHT"]["overall"]
    verdict = "LEFT" if l > r else "RIGHT" if r > l else "TIE"
    return verdict, f"overall L {l} vs R {r}; L: {sides['LEFT']['reason']} R: {sides['RIGHT']['reason']}"


def collect(client, batch_id, meta, out, judges, log):
    """Fold one ended batch into the judge files and the run log."""
    ballots = {j: load_json(f"{out}/{j}.json", {}) for j in judges}
    reasons = {j: load_json(f"{out}/{j}.reasons.json", {}) for j in judges}
    rubric = {j: load_json(f"{out}/{j}.rubric.json", {}) for j in judges}
    scores = {j: load_json(f"{out}/{j}.scores.json", {}) for j in judges}
    targeted = {j: load_json(f"{out}/{j}.targeted.json", {}) for j in judges}
    targeted_why = {j: load_json(f"{out}/{j}.targeted.reasons.json", {}) for j in judges}
    for result in client.messages.batches.results(batch_id):
        m = meta.get(result.custom_id)
        if m is None:
            continue
        verdict, reason, usage, failure = read_ballot(result)
        entry = {**m, "batch": batch_id, **usage, "failure": failure,
                 "usd": usd(m["model"], usage.get("input_tokens", 0), usage.get("output_tokens", 0))}
        log["ballots"].append(entry)
        if failure is not None:
            continue
        j = m["judge"]
        if "side" in m:                                   # absolute: one side's scores
            if not isinstance(verdict, dict) or "overall" not in verdict:
                entry["failure"] = "no overall score"
                continue
            scores[j].setdefault(m["pair"], {})[m["side"]] = verdict
            v, why = absolute_verdict(scores[j][m["pair"]])
            if v:
                ballots[j][m["pair"]], reasons[j][m["pair"]] = v, why
        elif "pairs" in m:                                # context: every pair in one reply
            got = verdict.get("verdicts", {}) if isinstance(verdict, dict) else {}
            for pid in m["pairs"]:
                d = got.get(pid)
                if isinstance(d, dict) and d.get("verdict") in ("LEFT", "RIGHT", "TIE"):
                    ballots[j][pid], reasons[j][pid] = d["verdict"], d.get("reason", "")
            missing = [p for p in m["pairs"] if p not in got]
            if missing:
                entry["failure"] = f"{len(missing)} pairs unanswered"
        elif m.get("targeted"):                           # SR-3180: holistic + the targeted fields
            if not isinstance(verdict, dict) or "crystal_verdict" not in verdict:
                entry["failure"] = "no targeted fields"
                continue
            ballots[j][m["pair"]], reasons[j][m["pair"]] = verdict["verdict"], reason
            targeted[j][m["pair"]] = {f: verdict[f"{f}_verdict"] for f in TARGETED_FIELDS}
            targeted_why[j][m["pair"]] = {f: verdict[f"{f}_reason"] for f in TARGETED_FIELDS}
        elif isinstance(verdict, dict):                   # rubric
            ballots[j][m["pair"]], reasons[j][m["pair"]] = verdict["verdict"], reason
            rubric[j][m["pair"]] = verdict["criteria"]
        else:
            ballots[j][m["pair"]], reasons[j][m["pair"]] = verdict, reason
    for j, model in judges.items():
        dump_json(ballots[j], f"{out}/{j}.json")
        dump_json(reasons[j], f"{out}/{j}.reasons.json")
        if rubric[j]:
            dump_json(rubric[j], f"{out}/{j}.rubric.json")
        if scores[j]:
            dump_json(scores[j], f"{out}/{j}.scores.json")
        if targeted[j]:
            dump_json(targeted[j], f"{out}/{j}.targeted.json")
            dump_json(targeted_why[j], f"{out}/{j}.targeted.reasons.json")
        for name in {j, j.removesuffix("_mirrored")}:   # analyze_r4.py looks for j2.model.txt
            Path(f"{out}/{name}.model.txt").write_text(model + "\n")


def wait(client, batch_id, poll_s):
    while True:
        b = client.messages.batches.retrieve(batch_id)
        if b.processing_status == "ended":
            return
        print(f"  {batch_id}: {b.processing_status}, {b.request_counts.processing} processing", flush=True)
        time.sleep(poll_s)


def make_client(key_file):
    import anthropic
    key = Path(key_file).read_text().strip() if key_file else os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise SystemExit("no API key: pass --key-file, or set ANTHROPIC_API_KEY for this process only")
    return anthropic.Anthropic(api_key=key)


def main(argv=None, client=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("batch_dir")
    ap.add_argument("--out")
    ap.add_argument("--judges", default=DEFAULT_JUDGES)
    ap.add_argument("--effort", default="high", choices=("low", "medium", "high", "xhigh", "max"))
    ap.add_argument("--max-tokens", type=int, default=8000)
    ap.add_argument("--max-usd", type=float, required=True,
                    help="refuse to submit when the WORST-CASE cost of the batch exceeds this")
    ap.add_argument("--key-file")
    ap.add_argument("--limit", type=int, help="judge only the first N pairs (a smoke run)")
    ap.add_argument("--dry-run", action="store_true", help="print the plan and the cost bound; submit nothing")
    ap.add_argument("--no-wait", action="store_true", help="submit and exit; a re-run collects")
    ap.add_argument("--poll-s", type=float, default=30)
    ap.add_argument("--tiles", action="store_true",
                    help="also send full-resolution crops of each side when the pair had to be reduced")
    ap.add_argument("--design", default="pair", choices=DESIGNS, help="SR-2108 judge design (see the docstring)")
    ap.add_argument("--targeted", action="store_true",
                    help="SR-3180: PCB pairs also get the crystal and connector questions (off by default)")
    a = ap.parse_args(argv)
    if a.tiles and a.design != "pair":
        raise SystemExit("--tiles is a 'pair' design option")
    if a.targeted and a.design != "pair":
        raise SystemExit("--targeted is a 'pair' design option")

    out = a.out or os.path.join(a.batch_dir, "judges")
    judges = parse_judges(a.judges)
    manifest = load_json(os.path.join(a.batch_dir, "manifest.json"), None)
    if a.limit:
        manifest = dict(sorted(manifest.items())[:a.limit])
    os.makedirs(out, exist_ok=True)
    state_path, log_path = f"{out}/api_state.json", f"{out}/api_run.json"
    log = load_json(log_path, {"ballots": []})

    mixed = [r["batch"] for r in log.get("runs", []) if bool(r.get("targeted")) != a.targeted]
    if mixed:
        print(f"REFUSED: {out} holds ballots bought {'without' if a.targeted else 'with'} --targeted "
              f"(batches {', '.join(mixed)}); a different ask is a different instrument — use a fresh --out")
        return 2
    # A batch submitted by an earlier run is paid for: collect it before deciding what is missing.
    state = load_json(state_path, None)
    if state and a.dry_run:     # a dry run calls nothing, not even to collect
        print(f"batch {state['batch']} submitted by an earlier run is pending; a real run collects it first")
    elif state:
        client = client or make_client(a.key_file)
        print(f"collecting batch {state['batch']} submitted by an earlier run")
        wait(client, state["batch"], a.poll_s)
        collect(client, state["batch"], state["meta"], out, state["judges"], log)
        dump_json(log, log_path)
        os.remove(state_path)

    have = {j: load_json(f"{out}/{j}.json", {}) for j in judges}
    if a.targeted:      # a PCB pair is answered only when its targeted fields are in too
        for j in judges:
            tf = load_json(f"{out}/{j}.targeted.json", {})
            have[j] = {p: v for p, v in have[j].items() if manifest.get(p) != "pcb" or p in tf}
    scores = {j: load_json(f"{out}/{j}.scores.json", {}) for j in judges}
    try:
        requests, meta = build_requests(a.batch_dir, manifest, judges, have, a.effort, a.max_tokens, a.tiles,
                                        a.design, scores, a.targeted)
    except SystemExit as refusal:
        if not str(refusal).startswith("REFUSED"):
            raise
        print(f"{refusal}\nnothing submitted")
        return 2
    bound = sum(m["worst_case_usd"] for m in meta.values())
    print(f"{len(requests)} ballots to buy ({len(manifest)} pairs x {len(judges)} judges, "
          f"{sum(len(h) for h in have.values())} already answered); worst case ${bound:.2f}, cap ${a.max_usd:.2f}")
    for j, model in judges.items():
        n = sum(1 for m in meta.values() if m["judge"] == j)
        print(f"  {j}: {model}, {n} ballots, worst case ${sum(m['worst_case_usd'] for m in meta.values() if m['judge'] == j):.2f}")
    if a.dry_run:
        print_estimate(meta)
    if requests and bound > a.max_usd:
        print(f"REFUSED: worst case ${bound:.2f} exceeds --max-usd {a.max_usd:.2f}; nothing submitted")
        return 2
    if requests and not a.dry_run:
        client = client or make_client(a.key_file)
        batch = client.messages.batches.create(requests=requests)
        log.setdefault("runs", []).append({
            "batch": batch.id, "judges": judges, "effort": a.effort, "max_tokens": a.max_tokens,
            "requests": len(requests), "worst_case_usd": bound, "tiles": a.tiles, "design": a.design,
            "targeted": a.targeted, "ask_targeted": ASK_TARGETED if a.targeted else None,
            "ask": {"pair": ASK_TILES if a.tiles else ASK, "rubric": ASK_RUBRIC, "absolute": ASK_ABSOLUTE,
                    "context": ASK_CONTEXT}[a.design],
            "stimulus_kind": {m: STIMULUS_KIND[m] for m in sorted(set(manifest.values()))},
            "system_sha256": {m: hashlib.sha256(
                (system_prompt_absolute(m) if a.design == "absolute" else system_prompt(m)).encode()).hexdigest()
                              for m in sorted(set(manifest.values()))}})
        dump_json({"batch": batch.id, "meta": meta, "judges": judges}, state_path)
        dump_json(log, log_path)
        print(f"submitted batch {batch.id}")
        if a.no_wait:
            return 1
        wait(client, batch.id, a.poll_s)
        collect(client, batch.id, meta, out, judges, log)
        os.remove(state_path)

    log["usd_total"] = sum(b["usd"] for b in log["ballots"])
    log["usd_by_judge"] = {j: sum(b["usd"] for b in log["ballots"] if b["judge"] == j) for j in judges}
    if not a.dry_run:
        dump_json(log, log_path)
    missing = {j: sorted(set(manifest) - set(load_json(f"{out}/{j}.json", {}))) for j in judges}
    for b in log["ballots"]:
        pairs_of = b["pairs"] if "pairs" in b else [b["pair"]]
        if b["failure"] and any(p in missing.get(b["judge"], ()) for p in pairs_of):
            print(f"  failed: {b['judge']} {b.get('pair', 'context')} — {b['failure']}")
    n_missing = sum(len(v) for v in missing.values())
    print(f"spent ${log['usd_total']:.2f} so far; {n_missing} ballots missing"
          + ("" if not n_missing else " — re-run the same command to buy them"))
    return 1 if n_missing else 0


if __name__ == "__main__":
    sys.exit(main())
