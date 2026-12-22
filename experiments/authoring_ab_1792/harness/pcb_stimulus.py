"""SR-2540 / SR-2541 / SR-2544 / SR-2559 — the PCB judge stimulus: one labelled panel stack per board.

usage: pcb_stimulus.py <board.kicad_pcb> <out_dir>        (render only: no ERC, no DRC, no routing)
       pcb_stimulus.py --restack <out_dir>                (re-compose pcb_stack.png from the panels in it)

A side of a PCB pair is a vertical stack of panels of ONE board, all seen from the top:

    FRONT VIEW   front-side footprints, silk and fab drawing over every copper layer, pours tinted (SR-2146);
                 back-side footprints are NOT drawn here (SR-2544)
    F.Cu         top copper
    In1.Cu ...   every inner copper layer the board has, in stackup order (SR-2541)
    B.Cu         bottom copper as seen through the board from the top — not mirrored; back-side
                 footprints are drawn here with their silk and courtyard outline

Scale (SR-2559). A pair is reduced whole to the API's vision limit — 2576 px on the long edge and
4784 visual tokens of 28 x 28 px, about 3.75 MP — which is an AREA budget. With every panel at
full scale (`pcb_stack_v1`) a 4-layer pair carries ten panels and reaches the judge at 0.42 of
the 400 dpi render (6.6 px/mm); its outer-layer planted defects are named on 7 of 36 ballots.
LAYOUTS registers two denser layouts that draw some copper panels of a board WITH inner layers at
half scale, two to a row, each saying so in its label (a 2-layer stack is the same image under
every kind). Both were measured against v1 on the planted 4-layer pairs and neither is the
production stimulus: they trade inner-layer detection for outer-layer detection about one for
one (RESULTS_STACK_SCALE_2559.md). They stay selectable so that can be re-measured. Verdicts of
different kinds are never pooled: the kind is in every stack and pair PNG and in api_run.json.

Each panel carries its label in the image. The stack PNG carries a `silkroute_stimulus` text chunk
({kind, panels, back_footprints}); `compose_pairs.py --modality pcb` refuses a side image without it,
copies it into the pair PNG per side, and `judge_api.py` refuses a PCB pair that lacks it or a
`judge_pcb.md` that does not describe this layout (SR-2540: rounds 5-7 told the judge "a vertical
stack: all layers, then F.Cu, then B.Cu" and sent the composite alone).

Rounds 5-7 called `render_pcb` from evaluate.py and copied `_eval/pcb.png`; they now go through
`render()` here and copy `_eval/pcb_stack.png`. `compose.pcb_panel` (three unlabelled panels, the
rounds 1-4 stimulus) is unchanged for callers that still build it.
"""
import json
import os
import sys

# kind -> the panels drawn at HALF scale on a board that has inner layers. `pcb_stack_v1` is SR-2560's
# stack and the production stimulus. The others were measured against it on the planted 4-layer
# pairs and not adopted (SR-2559, RESULTS_STACK_SCALE_2559.md: outer-layer defects named on 12 and 10
# of 36 ballots against 7, inner-layer ones on 14 and 15 of 18 against 17).
# $SILKREIN_PCB_STIMULUS_KIND selects a registered kind for a re-measurement.
LAYOUTS = {
    "pcb_stack_v1": lambda name: False,
    "pcb_stack_v2a": lambda name: is_inner(name),        # inner layers at half scale
    "pcb_stack_v2b": lambda name: name != FRONT,         # every copper layer at half scale
}
DEFAULT_KIND = "pcb_stack_v1"
_OLD_KIND = os.environ.get("SILKROUTE_PCB_STIMULUS_KIND")  # legacy-name
STIMULUS_KIND = os.environ.get("SILKREIN_PCB_STIMULUS_KIND") or _OLD_KIND or DEFAULT_KIND
if STIMULUS_KIND not in LAYOUTS:
    raise SystemExit(f"pcb_stimulus: unknown stimulus kind {STIMULUS_KIND!r}; registered: {sorted(LAYOUTS)}")
HALF = 0.5
META_KEY = "silkroute_stimulus"
FRONT = "FRONT VIEW"
# Phrases judge_pcb.md / judge_pcb_absolute.md must contain for this stimulus kind. They are the
# three facts a reader of the image cannot guess: what the first panel is, that the panel count
# follows the board, and which way up the bottom copper is drawn.
PROMPT_MARKERS = (FRONT, "one panel per copper layer", "not mirrored")
PCB_POUR_ALPHA = 0.35        # SR-2146: opacity of filled zones in the judged panels
MIN_TRACK_VISIBILITY = 0.8   # SR-2146: control — the judged front view must show its tracks
GAP = 30                     # px between panels, as compose.pcb_panel


def is_inner(name):
    return name.startswith("In") and name.endswith(".Cu")


def stack_rows(names, kind=None):
    """[[(name, scale), ...], ...] — the rows of a stack of `names`, top to bottom. A full-scale
    panel is a row of its own; consecutive half-scale panels go two to a row. A board without
    inner layers has no half-scale panel under any kind."""
    half = LAYOUTS[kind or STIMULUS_KIND] if any(is_inner(n) for n in names) else LAYOUTS["pcb_stack_v1"]
    rows = []
    for n in names:
        if half(n) and rows and rows[-1][0][1] == HALF and len(rows[-1]) < 2:
            rows[-1].append((n, HALF))
        else:
            rows.append([(n, HALF if half(n) else 1.0)])
    return rows


def panel_label(name, back_footprints=0, scale=1.0):
    tail = ", half scale" if scale != 1.0 else ""
    if name == FRONT:
        return f"{FRONT}: front-side parts over all copper layers"
    if name == "F.Cu":
        return "F.Cu: top copper" + tail
    if name == "B.Cu":
        if tail:        # the half-width band has no room for the long form; the prompt carries it
            return "B.Cu: bottom copper, from the top (not mirrored)" + (
                f"; {back_footprints} back-side parts" if back_footprints else "") + tail
        return "B.Cu: bottom copper, seen from the top (not mirrored)" + (
            f"; {back_footprints} back-side parts drawn here" if back_footprints else "")
    if is_inner(name):
        return f"{name}: inner copper layer {name[2:-3]}" + tail
    return name


def _font(size):
    from PIL import ImageFont
    try:
        return ImageFont.load_default(size=size)
    except TypeError:      # Pillow < 10.1: fixed-size bitmap font
        return ImageFont.load_default()


def _label_band(text, width, size=None):
    """A white band `width` px wide with `text` in black, as large as fits (`size`, about width / 40)."""
    from PIL import Image, ImageDraw
    size = size or max(14, width // 40)
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    while size > 10 and probe.textlength(text, font=_font(size)) > width - 12:
        size -= 1
    band = Image.new("RGB", (width, int(size * 1.7)), "white")
    ImageDraw.Draw(band).text((6, int(size * 0.25)), text, fill="black", font=_font(size))
    return band


def stack_image(panels, back_footprints=0):
    """(image, meta) for `panels` = [(name, PIL image), ...]: FRONT VIEW first, then the copper
    layers in stackup order. Refuses anything else — a stack is what the prompt says it is.
    `stack_rows` says which panels the active kind draws at half scale (SR-2559)."""
    from PIL import Image
    names = [n for n, _ in panels]
    if len(names) < 3 or names[0] != FRONT or names[1] != "F.Cu" or names[-1] != "B.Cu" or any(
            not is_inner(n) for n in names[2:-1]):
        raise SystemExit(f"pcb_stimulus: not a panel stack ({FRONT}, F.Cu, In*.Cu..., B.Cu): {names}")
    by = {n: im.convert("RGB") for n, im in panels}
    w = max(im.width for im in by.values())
    hgap, strips, half = GAP // 2, [], []
    for row in stack_rows(names):
        cells = []
        for n, k in row:
            im = by[n]
            if k != 1.0:
                im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.LANCZOS)
                half.append(n)
            # one font size down the stack; a full-width row is as wide as the stack, as in v1
            band = _label_band(panel_label(n, back_footprints, k), w if len(row) == 1 and k == 1.0 else im.width,
                               max(14, w // 40))
            cell = Image.new("RGB", (max(band.width, im.width), band.height + im.height), "white")
            cell.paste(band, (0, 0))
            cell.paste(im, (0, band.height))
            cells.append(cell)
        strip = Image.new("RGB", (sum(c.width for c in cells) + hgap * (len(cells) - 1),
                                  max(c.height for c in cells)), "white")
        x = 0
        for c in cells:
            strip.paste(c, (x, 0))
            x += c.width + hgap
        strips.append(strip)
    out = Image.new("RGB", (max(s.width for s in strips), sum(s.height for s in strips) + GAP * (len(strips) - 1)),
                    "white")
    y = 0
    for s in strips:
        out.paste(s, (0, y))
        y += s.height + GAP
    meta = {"kind": STIMULUS_KIND, "panels": names, "back_footprints": back_footprints}
    if half:
        meta["half_scale"] = half
    return out, meta


def save_png(im, path, meta):
    """Save `im` with `meta` in its `silkroute_stimulus` text chunk."""
    from PIL.PngImagePlugin import PngInfo
    info = PngInfo()
    info.add_text(META_KEY, json.dumps(meta, sort_keys=True))
    im.save(path, "PNG", pnginfo=info)


def read_meta(path):
    """The `silkroute_stimulus` dict of a PNG, or None when it has none."""
    from PIL import Image
    with Image.open(path) as im:
        raw = im.info.get(META_KEY)
    try:
        meta = json.loads(raw) if raw else None
    except ValueError:
        return None
    return meta if isinstance(meta, dict) else None


def require_stack(path):
    """The meta of a stack side image; SystemExit when `path` is anything else."""
    meta = read_meta(path)
    if not meta or meta.get("kind") != STIMULUS_KIND or not meta.get("panels"):
        raise SystemExit(
            f"REFUSED: {path} is not a {STIMULUS_KIND} panel stack (no {META_KEY} chunk). The PCB judge "
            f"prompt describes a labelled stack, {FRONT} then one panel per copper layer; a bare "
            "composite such as _eval/pcb.png is not that (SR-2540), and a stack of another kind is a "
            "different instrument (SR-2559). Use _eval/pcb_stack.png from evaluate.py, or "
            "harness/pcb_stimulus.py <board> <out_dir>.")
    return meta


def pair_meta(left, right):
    return {"kind": STIMULUS_KIND, "LEFT": left["panels"], "RIGHT": right["panels"]}


def require_pair(path):
    """The meta of a composed PCB pair image ({kind, LEFT, RIGHT}); SystemExit otherwise."""
    meta = read_meta(path)
    if not meta or meta.get("kind") != STIMULUS_KIND or not (meta.get("LEFT") and meta.get("RIGHT")):
        raise SystemExit(
            f"REFUSED: {path} is not a pair of {STIMULUS_KIND} panel stacks. judge_pcb.md describes "
            "that layout and nothing else; compose the pair with compose_pairs.py --modality pcb "
            "from stack side images (SR-2540).")
    return meta


def pair_note(meta):
    """The per-pair sentence that names each side's panels (the layer count varies with the board)."""
    def side(names):
        return ", ".join(" and ".join(n for n, _ in row) + (" (half scale, side by side)" if row[0][1] != 1.0 else "")
                         for row in stack_rows(names, meta["kind"]))
    return f"Panels, top to bottom — LEFT: {side(meta['LEFT'])}. RIGHT: {side(meta['RIGHT'])}."


def check_prompt(text, name="judge_pcb.md"):
    missing = [m for m in PROMPT_MARKERS if m not in text]
    if missing:
        raise SystemExit(f"REFUSED: {name} does not describe the {STIMULUS_KIND} stimulus — missing "
                         f"{missing}. The prompt and the composed image must agree (SR-2540).")


def render(pcb, ev, dpi=400):
    """Render `pcb` into `ev`: pcb.png (front view), pcb_<layer>.png, pcb_stack.png. Returns the
    fields evaluate.py puts in summary.json, plus `refuse` (a reason, or None) — an image that
    hides its routing (SR-2146) or draws both sides' parts over each other (SR-2544) is not judged."""
    from PIL import Image
    from kicad_mcp import rendering
    rr = rendering.render_pcb(pcb, f"{ev}/pcb.png", crop=True, dpi=dpi, per_layer=True,
                              pour_alpha=PCB_POUR_ALPHA, track_check=True, front_only=True,
                              side_check=True)
    if not rr.get("ok"):
        raise SystemExit(f"pcb_stimulus: render_pcb failed: {rr.get('reason')}")
    tv, so = rr.get("track_visibility") or {}, rr.get("side_overlap") or {}
    panels = [(FRONT, Image.open(rr["png_path"]))] + [(n, Image.open(p)) for n, p in rr["layers"].items()]
    im, meta = stack_image(panels, so.get("back_footprints", 0))
    save_png(im, f"{ev}/pcb_stack.png", meta)
    refuse = None
    # `fraction` = pixels the tracks change in the front view / the same on a plot with every pour
    # removed. The solid-pour render scored 0.12-0.21 on the round-5 afe4ch boards; the
    # translucent one 0.96-0.99. A board with no tracks has fraction None.
    if tv.get("fraction") is not None and tv["fraction"] < MIN_TRACK_VISIBILITY:
        refuse = (f"{ev}/pcb.png hides the routing — track_visibility {tv} < {MIN_TRACK_VISIBILITY} "
                  "(SR-2146). Do not judge this image.")
    elif so.get("front_back_overlaps") and so.get("back_px"):
        refuse = (f"{ev}/pcb.png draws back-side parts over front-side parts — side_overlap {so} "
                  "(SR-2544). Do not judge this image.")
    return {"pcb_render": rr["png_path"], "pcb_render_pour_alpha": rr.get("pour_alpha"),
            "pcb_track_visibility": tv, "pcb_side_overlap": so, "pcb_stack": f"{ev}/pcb_stack.png",
            "pcb_stimulus": {**meta, "px": list(im.size), "dpi": dpi}, "refuse": refuse}


def restack(ev):
    """Re-compose `ev`/pcb_stack.png under the active kind from the panel PNGs `render` left there
    (same pixels, another layout — how two kinds are compared on one render). Returns the meta."""
    from PIL import Image
    with open(f"{ev}/pcb_stimulus.json") as fh:
        rec = json.load(fh)
    old = rec["pcb_stimulus"]
    panels = [(n, Image.open(f"{ev}/pcb.png" if n == FRONT else f"{ev}/pcb_{n.replace('.', '_')}.png"))
              for n in old["panels"]]
    im, meta = stack_image(panels, old.get("back_footprints", 0))
    save_png(im, f"{ev}/pcb_stack.png", meta)
    rec["pcb_stimulus"] = {**meta, "px": list(im.size), "dpi": old.get("dpi")}
    with open(f"{ev}/pcb_stimulus.json", "w") as fh:
        json.dump(rec, fh, indent=1)
    return rec["pcb_stimulus"]


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--restack":
        print(json.dumps(restack(os.path.abspath(sys.argv[2]))))
        sys.exit(0)
    if len(sys.argv) != 3:
        sys.exit(__doc__.split("\n\n")[1])
    os.makedirs(sys.argv[2], exist_ok=True)
    out = render(os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2]))
    with open(os.path.join(sys.argv[2], "pcb_stimulus.json"), "w") as fh:
        json.dump(out, fh, indent=1)
    print(json.dumps({k: out[k] for k in ("pcb_stimulus", "pcb_track_visibility", "pcb_side_overlap")}))
    if out["refuse"]:
        sys.exit("pcb_stimulus.py: " + out["refuse"])
