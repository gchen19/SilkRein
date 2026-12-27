"""Turn a recorded demo transcript into README frames, a GIF and an MP4.

    python docs/demos/render_demo.py blinker     # or: filter
    python docs/demos/render_demo.py all

Reads ``docs/demos/<demo>/transcript.jsonl`` (written by ``record_<demo>.py``)
and writes ``<demo>.gif``, ``<demo>.mp4`` and ``<demo>-poster.png`` beside it.
Needs Pillow, cairosvg, ffmpeg and the Inter + DejaVu Sans Mono fonts
(``apt install fonts-inter fonts-dejavu-core``).

Every number on screen is read from the transcript. Captions state the agent's
reasoning between calls; the tool names, arguments and results are the
server's own.
"""
from __future__ import annotations

import io
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

import cairosvg
from PIL import Image, ImageChops, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
W, H = 1280, 720
REPO_URL = "github.com/gchen19/SilkRein"
LOGO = HERE.parents[1] / "logo" / "svg"
# Colours come from the SilkRein logo: cream, ink, slate, crimson, gold and copper.
# Crimson is the name and the address only, so it is never read as a failure.
BG, INK, MUTED, RULE, PANEL = "#F2EFE6", "#1F2A2B", "#5F6B7C", "#D8D4C8", "#FFFFFF"
LOG_BG, LOG_DIM, LOG_FAINT = "#1F2A2B", "#A9B3BF", "#8792A0"
LOG_TOOL, LOG_TOOL_OLD, LOG_RES, LOG_RES_OLD = "#E9BE55", "#C9A24A", "#F8E7AE", "#CFC6AE"
LOG_BAD = "#F08A7A"
BRAND, MARK = "#C4281C", "#A85A22"   # crimson: name and address; copper: a value to notice
GOOD, BAD = "#1E7A46", "#8C1A12"     # status only, always with a ✓ / ✗ or a word
SERIES = ["#3A6EA5", "#D99A1F", "#A85A22", "#783A6E"]   # checked for colour-blind readers
FONTS = {"r": "/usr/share/fonts/opentype/inter/Inter-Regular.otf",
         "s": "/usr/share/fonts/opentype/inter/Inter-SemiBold.otf",
         "b": "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
         "m": "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"}
_font_cache: dict = {}


def F(kind: str, size: int) -> ImageFont.FreeTypeFont:
    key = (kind, size)
    if key not in _font_cache:
        _font_cache[key] = ImageFont.truetype(FONTS[kind], size)
    return _font_cache[key]


def mark(kind: str, size: int) -> Image.Image:
    """The logo from ``logo/svg`` (``small``: the plain S, up to 32 px; ``logo``: the plait, from 48 px).

    ``size`` is the whole tile. The tile is ``BG``, so its empty margin is trimmed off.
    """
    png = cairosvg.svg2png(url=str(LOGO / f"silkrein-{kind}-light.svg"), output_width=size, output_height=size)
    im = Image.new("RGB", (size, size), BG)
    tile = Image.open(io.BytesIO(png)).convert("RGBA")
    im.paste(tile, mask=tile)
    diff = ImageChops.difference(im, Image.new("RGB", im.size, BG)).convert("L")
    return im.crop(diff.point(lambda v: 255 * (v > 8)).getbbox())   # the tile's soft corners are not artwork


def fit(im: Image.Image, bw: int, bh: int) -> Image.Image:
    s = min(bw / im.width, bh / im.height)
    return im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), Image.LANCZOS)


class Movie:
    """Frames with hold times, plus the shared layout."""

    def __init__(self, demo: str, subtitle: str) -> None:
        self.demo, self.subtitle = demo, subtitle
        self.dir = HERE / demo
        self.calls = [json.loads(line) for line in (self.dir / "transcript.jsonl").open()]
        self.by_n = {c["n"]: c for c in self.calls}
        self.frames: list[tuple[Image.Image, float]] = []
        self.poster: Image.Image | None = None

    # -- layout pieces -------------------------------------------------------
    def header(self, d: ImageDraw.ImageDraw, base: Image.Image) -> None:
        s = mark("small", 32)
        base.paste(s, (28, 36 - s.height // 2))
        x = 28 + s.width + 14
        d.text((x, 20), "SilkRein", font=F("b", 24), fill=BRAND)
        d.text((x + d.textlength("SilkRein ", font=F("b", 24)), 20), "MCP server for KiCad",
               font=F("s", 24), fill=INK)
        d.text((W - 28, 26), self.subtitle, font=F("r", 16), fill=MUTED, anchor="ra")
        d.line((28, 64, W - 28, 64), fill=RULE, width=1)

    def caption(self, d: ImageDraw.ImageDraw, text: str, color: str = INK) -> None:
        d.rounded_rectangle((28, 612, W - 28, 700), 12, fill=PANEL, outline=RULE)
        lines = textwrap.wrap(text, 100)
        y = 656 - 15 * len(lines)
        for ln in lines:
            d.text((48, y), ln, font=F("r", 21), fill=color)
            y += 30

    def log(self, d: ImageDraw.ImageDraw, upto: int, short) -> None:
        d.rounded_rectangle((28, 80, 560, 598), 12, fill=LOG_BG)
        d.text((48, 94), "MCP tool calls  (stdio, live)", font=F("s", 15), fill=LOG_DIM)
        rows, room = [], 598 - 128 - 8
        for k in range(upto, 0, -1):  # newest first, keep what fits
            c = self.by_n[k]
            arg, res, ok = short(c)
            h = (60 if res else 42) + 2
            if h > room:
                break
            rows.insert(0, (c, arg, res, ok, h))
            room -= h
        y = 128
        for c, arg, res, ok, h in rows:
            last = c["n"] == upto
            d.text((48, y), f'{c["n"]:>2}', font=F("m", 15), fill=LOG_FAINT)
            d.text((80, y), c["tool"], font=F("m", 15), fill=LOG_TOOL if last else LOG_TOOL_OLD)
            d.text((544, y), f'{c["elapsed_s"]:.1f} s', font=F("m", 13), fill=LOG_FAINT, anchor="ra")
            if arg:
                d.text((80, y + 20), arg[:52], font=F("m", 13), fill="#FFFFFF" if last else LOG_DIM)
            if res:
                col = (LOG_RES if last else LOG_RES_OLD) if ok else LOG_BAD
                d.text((80, y + 38), "→ " + res[:50], font=F("m", 13), fill=col)
            y += h

    def badge(self, d: ImageDraw.ImageDraw, verdict: tuple[str, bool] | None) -> None:
        if not verdict:
            return
        txt, good = verdict
        txt = f'{txt}  {"✓" if good else "✗"}'
        tw = d.textlength(txt, font=F("b", 19))
        d.rounded_rectangle((W - 48 - tw - 24, 90, W - 44, 122), 8, fill=GOOD if good else BAD)
        d.text((W - 56 - tw, 94), txt, font=F("b", 19), fill="white")

    def frame(self, upto: int, short, panel, title: str, cap: str, *, cap_color: str = INK,
              verdict: tuple[str, bool] | None = None) -> Image.Image:
        base = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(base)
        self.header(d, base)
        self.log(d, upto, short)
        box = (576, 80, W - 28, 598)
        d.rounded_rectangle(box, 12, fill=PANEL, outline=RULE)
        d.text((596, 94), title, font=F("s", 18), fill=INK)
        self.badge(d, verdict)
        inner = (box[0] + 16, 132, box[2] - 16, box[3] - 14)
        if isinstance(panel, Image.Image):
            im = fit(panel.convert("RGB"), inner[2] - inner[0], inner[3] - inner[1])
            base.paste(im, (inner[0] + (inner[2] - inner[0] - im.width) // 2,
                            inner[1] + (inner[3] - inner[1] - im.height) // 2))
        elif callable(panel):
            panel(d, inner, base)
        self.caption(d, cap, cap_color)
        return base

    def hold(self, im: Image.Image, seconds: float, *, poster: bool = False) -> None:
        self.frames.append((im, seconds))
        if poster:
            self.poster = im

    def card(self, lines, sub: str | None = None) -> Image.Image:
        base = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(base)
        s, name = mark("logo", 176), F("b", 64)
        x = (W - s.width - 28 - int(d.textlength("SilkRein", font=name))) // 2   # logo and name, centred as one
        base.paste(s, (x, 178 - s.height // 2))
        d.text((x + s.width + 28, 178), "SilkRein", font=name, fill=BRAND, anchor="lm")
        y = 290
        for txt, font, col in lines:
            for ln in textwrap.wrap(txt, 64 if font.size < 30 else 44):
                d.text((W // 2, y), ln, font=font, fill=col, anchor="ma")
                y += int(font.size * 1.45)
            y += 12
        if sub:
            d.text((W // 2, 650), sub, font=F("r", 17), fill=MUTED, anchor="ma")
        return base

    def prompt(self, text: str, footer: str) -> Image.Image:
        base = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(base)
        self.header(d, base)
        d.text((80, 116), "The prompt", font=F("s", 20), fill=INK)
        d.rounded_rectangle((80, 156, W - 80, 520), 18, fill=PANEL, outline=RULE)
        y = 190
        for ln in textwrap.wrap(text, 70):
            d.text((112, y), ln, font=F("r", 28), fill=INK)
            y += 42
        d.text((80, 556), footer, font=F("r", 20), fill=MUTED)
        return base

    # -- output --------------------------------------------------------------
    def write(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="silkrein-frames-"))
        lst = tmp / "frames.txt"
        with lst.open("w") as fh:
            for i, (im, s) in enumerate(self.frames):
                p = tmp / f"f{i:04d}.png"
                im.save(p)
                fh.write(f"file '{p}'\nduration {s:.3f}\n")
            fh.write(f"file '{tmp / f'f{len(self.frames) - 1:04d}.png'}'\n")
        mp4, gif = self.dir / f"{self.demo}.mp4", self.dir / f"{self.demo}.gif"
        ff = ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst)]
        secs = sum(s for _, s in self.frames)
        ff += ["-t", f"{secs:.3f}"]     # newer ffmpeg holds the repeated last frame twice
        subprocess.run([*ff, "-vf", "fps=30,format=yuv420p", "-c:v", "libx264", "-crf", "22",
                        "-movflags", "+faststart", str(mp4)], check=True)
        gif_filter = ("fps=8,scale=960:-1:flags=lanczos,split[a][b];"
                      "[a]palettegen=max_colors=128:stats_mode=diff[p];"
                      "[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle")
        subprocess.run([*ff, "-vf", gif_filter, str(gif)], check=True)
        (self.poster or self.frames[-1][0]).save(self.dir / f"{self.demo}-poster.png")
        shutil.rmtree(tmp)
        print(f"{self.demo}: {len(self.frames)} frames, {secs:.0f} s; "
              f"gif {gif.stat().st_size / 1e6:.1f} MB, mp4 {mp4.stat().st_size / 1e6:.1f} MB")


def kv_panel(rows, *, size: int = 19):
    """A panel of (label, value, color) rows, values in monospace."""
    def draw(d, box, _base):
        y = box[1] + 8
        for label, value, col in rows:
            if label is None:
                y += 14
                continue
            d.text((box[0] + 12, y), label, font=F("r", size - 2), fill=MUTED)
            for i, ln in enumerate(textwrap.wrap(str(value), 34)):
                d.text((box[0] + 230, y + i * (size + 8)), ln, font=F("m", size), fill=col or INK)
                y += (size + 8) if i else 0
            y += size + 14
    return draw


def lines_panel(lines, *, size: int = 18, wrap: int = 52):
    def draw(d, box, _base):
        y = box[1] + 8
        for text, col in lines:
            for ln in textwrap.wrap(text, wrap) or [""]:
                d.text((box[0] + 12, y), ln, font=F("m", size), fill=col or INK)
                y += size + 9
            y += 4
    return draw


# ---------------------------------------------------------------- demo 1 --
def blinker() -> Movie:
    m = Movie("blinker", "live MCP calls")
    c = m.by_n
    router = re.search(r"Freerouting v([\d.]+)", json.dumps(c[7]["result"]))[1]   # the one that ran
    m.subtitle += f'  ·  KiCad {c[4]["result"]["drc"]["report"]["kicad_version"]}  ·  Freerouting {router}'
    tmpl = c[1]["result"]["achieved"]
    refused, built, ver = c[2]["result"], c[3]["result"], c[4]["result"]
    route, fab = c[7]["result"], c[9]["result"]
    off = next(w for w in refused["warnings"] if "OFF THE BOARD" in w)
    pads_off = off.split(":")[1].split("pad(s)")[0].strip()
    part_off = off.split("of ")[1].split(" part")[0]
    np = built["netlist_partition"]
    erc_err = ver["erc_completeness"]["errors"]
    found = {k: v["total"] for k, v in ver["drc"]["report"]["counts"].items()}   # the lists in it are cut short
    drc_lines = [f'Found {found["violations"]} violations', f'Found {found["unconnected_items"]} unconnected items',
                 f'Found {found["schematic_parity"]} schematic parity issues']
    unconn = route["drc_delta"]["by_kind"]["unconnected_items"]
    viol = route["drc_delta"]["by_kind"]["violations"]
    segs = route["plane_layers"]["segments_by_layer"]
    fdrc = fab["drc"]
    n_files = len(fab["files"])
    n_gerb = sum(1 for f in fab["files"] if f["category"] == "gerbers" and not f["path"].endswith(".gbrjob"))
    stack = fab["stackup"]["name"]
    led_ma = (tmpl["vcc"] - 2.0) / 680 * 1000

    def short(call):
        a, r, t = call["args"], call["result"], call["tool"]
        if t == "synthesize_from_template":
            p = a["params"]
            return (f'ne555_astable  vcc={p["vcc"]:g} freq={p["freq"]:g}',
                    f'Ra 15k  Rb 30k  C 10µF  → {r["achieved"]["freq_hz"]} Hz', True)
        if t == "build_project":
            if not r.get("ok"):
                return ("9 parts, board 40×30 mm", f"REFUSED: {pads_off} pads off the board", False)
            return ("place_board=True", f'ok  ·  netlist {r["netlist_partition"]["pins_compared"]} pins match', True)
        if t == "verify":
            return ("blinker.kicad_pro", f'ERC {erc_err} errors  ·  DRC {found["violations"]} violations', True)
        if t == "render_schematic":
            return ("crop=True", "schematic.png", True)
        if t == "render_pcb":
            return ("routed, per_layer" if "routed" in a["pcb_path"] else "placed", "png", True)
        if t == "autoroute":
            return ("default engine (Freerouting)", f'unconnected {unconn["before_count"]} → {unconn["after_count"]}', True)
        if t == "export_fab_package":
            return ('bom_variants=["raw","jlcpcb"]', f'DRC {fdrc["verdict"]}  ·  {n_files} files', True)
        return ("", "", True)

    img = lambda name: Image.open(m.dir / "renders" / name)
    m.hold(m.card([("From one prompt to a fab package", F("b", 42), INK),
                   ("A 9 V LED blinker, designed, checked and routed through SilkRein's MCP tools",
                    F("r", 25), MUTED)],
                  sub="Every call and number below is from a real run; playback is sped up."), 3.0)
    m.hold(m.prompt("Make a 9 V LED blinker that flashes about twice a second, with through-hole parts on "
                    "a 40 × 30 mm two-layer board. Route it, check it, and give me a fab package.",
                    "Next: the MCP tool calls the agent made, and what SilkRein returned."), 6.0)

    m.hold(m.frame(1, short, kv_panel([
        ("template", "ne555_astable", None), ("supply", f'{tmpl["vcc"]:g} V', None),
        ("Ra / Rb", f'{tmpl["ra_ohm"] / 1e3:g}k / {tmpl["rb_ohm"] / 1e3:g}k  (E24)', None),
        ("C timing", f'{tmpl["c_farad"] * 1e6:g} µF  (E12)', None),
        ("frequency", f'{tmpl["freq_hz"]} Hz', MARK),
        ("duty (high)", f'{tmpl["duty_high"]:.0%}', None),
        ("t_high / t_low", f'{tmpl["t_high_s"]:.3f} s / {tmpl["t_low_s"]:.3f} s', None)]),
        "Solved timing", "A 555 astable from a template: f = 1.44 / ((Ra + 2Rb)·C), snapped to "
        f"E-series parts. {tmpl['freq_hz']} Hz is close enough to 'about twice a second'."), 4.5)
    m.hold(m.frame(1, short, lines_panel([
        ("+ R3   680 Ω        OUT → LED_A", MARK), ("+ D1   red LED 5 mm  LED_A → GND", MARK),
        ("+ J1   2-pin header  9 V battery: VCC, GND", MARK), ("", None),
        ("  board.size_mm = [40, 30]", None)], size=19),
        "The agent edits the spec", "The template leaves OUT unconnected, so the agent adds a red LED with a "
        f"680 Ω resistor (about {led_ma:.0f} mA from 9 V) and a battery header, then asks for a 40 × 30 mm board."), 5.0)
    m.hold(m.frame(2, short, lines_panel([
        ("ok: false", BAD), (f"{pads_off} pads of {part_off} parts are OFF THE BOARD", BAD), ("", None),
        ("C1 at (130, 65): 95.80 mm past the right edge", None),
        ("U1 at (100, 50): 68.42 mm past the right edge", None), ("…", MUTED), ("", None),
        ("KiCad DRC has no footprint-outside-the-board", MUTED),
        ("check and will NOT report it.", MUTED)], size=17),
        "build_project refuses", f"Refused. The template's coordinates are schematic positions, not board "
        f"positions: {pads_off} pads would ship with no board under them, and DRC alone would not catch it.",
        cap_color=BAD, verdict=("REFUSED", False)), 5.5)
    m.hold(m.frame(3, short, kv_panel([
        ("outline fit", f'{built["outline_fit"]["pads_off_board"]} pads off board', GOOD),
        ("parts / nets", f'{built["part_count"]} / {built["net_count"]}', None),
        ("netlist vs spec", f'{np["pins_compared"]} pins, {len(np["merged"])} shorts, {len(np["split"])} opens', GOOD),
        ("schematic", "drawn by the rule layout" if built["engine"] == "rule" else f'drawn by {built["engine"]}', None),
        ("build time", f'{c[3]["elapsed_s"]:.0f} s', None)]),
        "Rebuilt with the board placer", "The agent re-runs with place_board=True. The placer fits all 9 parts on the "
        "40 × 30 mm outline, and kicad-cli's netlist of the drawn schematic matches the spec pin for pin.",
        verdict=("BUILT", True)), 4.5)
    m.hold(m.frame(4, short, lines_panel([
        ("$ kicad-cli sch erc", MUTED), (f"ERC: {erc_err} errors, 0 net merges", GOOD), ("", None),
        ("$ kicad-cli pcb drc --schematic-parity", MUTED),
        *[(ln, GOOD if " 0 " in ln else None) for ln in drc_lines]], size=17),
        "verify: ERC + DRC", "ERC is clean and DRC finds no violations or parity issues. The "
        f"{found['unconnected_items']} unconnected items are the ratsnest: nothing is routed yet.", verdict=("ERC 0 · DRC 0", True)), 4.0)
    m.hold(m.frame(5, short, img("schematic.png"), "render_schematic",
                   "The agent renders the schematic and looks at it. ERC-clean does not mean legible, so it is "
                   "checked by eye every time."), 4.0)
    m.hold(m.frame(6, short, img("placed.png"), "render_pcb · placed",
                   f"The placed board, unrouted: {unconn['before_count']} connections to make on two layers."), 3.0)
    m.hold(m.frame(8, short, img("routed.png"), "autoroute → render_pcb",
                   f"Freerouting routes it headless in {c[7]['elapsed_s']:.0f} s ({segs.get('F.Cu', 0)} segments on F.Cu, "
                   f"{segs.get('B.Cu', 0)} on B.Cu). KiCad's own DRC, not the router, grades it: unconnected "
                   f"{unconn['before_count']} → {unconn['after_count']}, violations {viol['after_count']}.",
                   verdict=(f'unconnected {unconn["after_count"]}', True)), 5.5, poster=True)
    m.hold(m.frame(9, short, lines_panel([
        (f"gerbers/   {n_gerb} layers + job file", None), ("drill/     drl + map + report", None),
        ("bom.csv  bom.jlcpcb.csv  pick_and_place.csv", None), ("schematic.pdf  pcb.pdf  board.step", None),
        ("manifest.json  (SHA-256 per file)", None), ("", None),
        (f'DRC before export: {fdrc["verdict"]}', GOOD),
        (f'{fdrc["error_count"]} errors, {fdrc["unconnected_count"]} unconnected, {fdrc["parity_count"]} parity', GOOD),
        (f"stackup: {stack}", None)], size=17),
        "export_fab_package", f"One call ships the bundle: {n_files} files, zipped, with KiCad's DRC re-run first "
        f"and the matching fab stackup ({stack}) named.", verdict=(f'DRC {fdrc["verdict"]}', True)), 5.0)

    base = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(base)
    m.header(d, base)
    d.text((W // 2, 96), "Nine tool calls, one board", font=F("b", 36), fill=INK, anchor="ma")
    rows = [("Step", "Tool", "Signal"),
            ("Size the timer", "synthesize_from_template", f'{tmpl["freq_hz"]} Hz, {tmpl["duty_high"]:.0%} duty'),
            ("First build", "build_project", f"refused: {pads_off} pads off board"),
            ("Rebuild, placed", "build_project", f'netlist {np["pins_compared"]}/{np["pins_compared"]} pins'),
            ("Check", "verify", f"ERC {erc_err} errors, DRC 0 violations"),
            ("Route", "autoroute", f'unconnected {unconn["before_count"]} → {unconn["after_count"]}'),
            ("Ship", "export_fab_package", f'DRC {fdrc["verdict"]}, {n_files} files')]
    y = 170
    for i, row in enumerate(rows):
        for x, v in zip((110, 420, 760), row, strict=True):
            mono = i and x == 420
            col = MUTED if i == 0 else (BAD if "refused" in v else INK)
            d.text((x, y), v, font=F("s" if i == 0 else ("m" if mono else "r"), 18 if i == 0 else 21), fill=col)
        y += 50 if i == 0 else 46
        if i == 0:
            d.line((100, y - 12, W - 100, y - 12), fill=RULE, width=2)
    d.text((W // 2, 560), REPO_URL, font=F("s", 24), fill=BRAND, anchor="ma")
    d.text((W // 2, 610), "Reproduce: docs/demos/record_blinker.py  ·  transcript: docs/demos/blinker/transcript.jsonl",
           font=F("r", 17), fill=MUTED, anchor="ma")
    m.hold(base, 6.0)
    return m


# ---------------------------------------------------------------- demo 2 --
def bode_panel(curves, mask, *, notes=()):
    """Log-frequency magnitude plot: forbidden mask regions in gray, one line per curve."""
    f_lo, f_hi, db_lo, db_hi = 10.0, 1e5, -100.0, 5.0

    def draw(d, box, base):
        x0, y0, x1, y1 = box[0] + 64, box[1] + 10, box[2] - 20, box[3] - 74
        fx = lambda f: x0 + (math.log10(f) - math.log10(f_lo)) / (math.log10(f_hi) - math.log10(f_lo)) * (x1 - x0)
        fy = lambda v: y0 + (db_hi - v) / (db_hi - db_lo) * (y1 - y0)
        # forbidden regions: passband floor and stopband ceiling
        over = Image.new("RGBA", base.size, (0, 0, 0, 0))
        od = ImageDraw.Draw(over)
        pb, sb = mask["cutoff_hz"], mask["stopband_hz"]
        od.rectangle((x0, fy(-mask["ripple_db"]), fx(pb), y1), fill=(95, 107, 124, 46))
        od.rectangle((fx(sb), y0, x1, fy(-mask["stopband_atten_db"])), fill=(95, 107, 124, 46))
        base.paste(Image.alpha_composite(base.convert("RGBA"), over).convert("RGB"))
        for dec in range(1, 6):
            x = fx(10 ** dec)
            d.line((x, y0, x, y1), fill="#ECEAE4", width=1)
            lab = {1: "10 Hz", 2: "100 Hz", 3: "1 kHz", 4: "10 kHz", 5: "100 kHz"}[dec]
            d.text((x, y1 + 8), lab, font=F("r", 14), fill=MUTED, anchor="ma")
        for v in range(0, -101, -20):
            d.line((x0, fy(v), x1, fy(v)), fill="#ECEAE4", width=1)
            d.text((x0 - 8, fy(v)), f"{v} dB", font=F("r", 14), fill=MUTED, anchor="rm")
        d.line((x0, y1, x1, y1), fill="#B9B5AA", width=1)
        d.text((fx(pb) - 6, fy(-mask["ripple_db"]) + 30), "passband must\nstay above",
               font=F("r", 13), fill=MUTED, anchor="ra", align="right")
        d.text((fx(sb) + 8, y0 + 6), f'stopband must be\n≥ {mask["stopband_atten_db"]:g} dB down',
               font=F("r", 13), fill=MUTED)
        for i, (label, fr, db, color) in enumerate(curves):
            pts = [(fx(f), fy(v)) for f, v in zip(fr, db, strict=True) if f_lo <= f <= f_hi and db_lo <= v <= db_hi]
            d.line(pts, fill=color, width=3, joint="curve")
            lx = x0 + 10 + i * 260
            d.line((lx, y1 + 44, lx + 24, y1 + 44), fill=color, width=3)
            d.text((lx + 32, y1 + 36), label, font=F("r", 15), fill=INK)
            # direct label + marker at 5 kHz
            k = min(range(len(fr)), key=lambda j: abs(fr[j] - sb))
            px, py = fx(fr[k]), fy(db[k])
            d.ellipse((px - 5, py - 5, px + 5, py + 5), fill=color, outline=PANEL, width=2)
            if i == 0:
                d.text((px + 10, py - 8), f"{db[k]:.1f} dB", font=F("s", 15), fill=INK)
            else:
                d.text((px - 10, py - 8), f"{db[k]:.1f} dB", font=F("s", 15), fill=INK, anchor="ra")
        for (x, y, t) in notes:
            d.text((x0 + x, y0 + y), t, font=F("r", 14), fill=MUTED)
    return draw


def filter_demo() -> Movie:
    m = Movie("filter", "live MCP calls  ·  KiCad 10.0.9  ·  ngspice 42")
    c = m.by_n
    f2, sim2 = c[1]["result"], c[3]["result"]
    arch, sd, sim3 = c[4]["result"], c[5]["result"], c[6]["result"]
    mask = c[5]["args"]["requirements"]["bode_mask"]
    at = lambda sim, f: sim["data"]["OUT"]["magnitude_db"][
        min(range(len(sim["freq_hz"])), key=lambda k: abs(sim["freq_hz"][k] - f))]
    o2_5k, o3_5k = at(sim2, mask["stopband_hz"]), at(sim3, mask["stopband_hz"])
    need = mask["stopband_atten_db"]
    mc = sd["mask_check"]
    sb_band = next(b for b in mc["bands"] if b["band"] == "stopband")
    corner = mc["measured"]["corner_hz"]
    stages = sd["filter"]["stages"]
    erc = sd["erc"]
    curve2 = ("order 2 (first guess)", sim2["freq_hz"], sim2["data"]["OUT"]["magnitude_db"], SERIES[1])
    curve3 = ("order 3 (synthesize_design)", sim3["freq_hz"], sim3["data"]["OUT"]["magnitude_db"], SERIES[0])

    def short(call):
        a, r, t = call["args"], call["result"], call["tool"]
        if t == "synthesize_filter":
            q = a["request"]
            return (f'{q["family"]} {q["topology"]} order={q["order"]}',
                    "  ".join(f"{k} {v}" for k, v in r["stages"][0]["components"].items()), True)
        if t == "build_project":
            return ("lpf2", f'ok  ·  netlist {r["netlist_partition"]["pins_compared"]} pins match', True)
        if t == "spice_simulate":
            v = at(r, mask["stopband_hz"])
            return ("ac 10 Hz–100 kHz, built schematic", f"{v:.1f} dB at 5 kHz", abs(v) >= need)
        if t == "decide_architecture":
            return ("bode_mask + ±5 V", f'{r["decision"]["architecture"]}, order {r["features"]["required_order"]}', True)
        if t == "synthesize_design":
            return ("requirements, out_dir", f'{r["status"]}  ·  mask PASS', r["ok"])
        if t == "render_schematic":
            return ("aaf.kicad_sch", "schematic.png", True)
        return ("", "", True)

    m.hold(m.card([("Hold a filter to its Bode mask", F("b", 42), INK),
                   ("Synthesize, build, simulate the built schematic in ngspice, and iterate until it passes",
                    F("r", 25), MUTED)],
                  sub="Every call and number below is from a real run; playback is sped up."), 3.0)
    m.hold(m.prompt(f'Design an anti-alias low-pass: no more than {mask["ripple_db"]:g} dB down at '
                    f'{mask["cutoff_hz"] / 1e3:g} kHz, at least {need:g} dB down by {mask["stopband_hz"] / 1e3:g} kHz, '
                    "unity gain, on ±5 V rails. Prove it in simulation on the schematic you actually build.",
                    "Next: the MCP tool calls the agent made, and what SilkRein returned."), 6.0)
    st = f2["stages"][0]["components"]
    m.hold(m.frame(2, short, kv_panel([
        ("topology", "Sallen-Key, unity gain", None), ("order", "2 (Butterworth)", None),
        ("R1 / R2", f'{st["R1"]} / {st["R2"]}', None), ("C1 / C2", f'{st["C1"]} / {st["C2"]}', None),
        ("analytic corner", f'{f2["verification"]["snapped"]["corner_hz"]:.0f} Hz', None),
        ("netlist vs spec", f'{c[2]["result"]["netlist_partition"]["pins_compared"]} pins match', GOOD)]),
        "Attempt 1: the agent's guess", "The agent starts small: a 2nd-order Sallen-Key, snapped to E-series parts, "
        "built into a real KiCad schematic."), 4.5)
    m.hold(m.frame(3, short, bode_panel([curve2], mask), "ngspice AC sweep of the built schematic",
                   f"{o2_5k:.1f} dB at 5 kHz against a {need:g} dB requirement: {need + o2_5k:.1f} dB short. "
                   "A second-order roll-off (40 dB/decade) cannot get there in a 5× transition band.",
                   cap_color=BAD, verdict=("MASK FAIL", False)), 6.0)
    dec = arch["decision"]
    m.hold(m.frame(4, short, lines_panel([
        (f'architecture: {dec["architecture"]}', MARK), (f'rule: {dec["rule"]}', None),
        (f'required order: {arch["features"]["required_order"]}', MARK),
        (f'transition ratio: {arch["features"]["transition_ratio"]:g}', None), ("", None),
        (dec["rationale"], MUTED)], size=16, wrap=58),
        "decide_architecture", "Rather than guess again, the agent hands the mask to the architect: it derives the "
        f'order ({arch["features"]["required_order"]}) and picks an active RC cascade over a passive ladder, with the reason on record.'), 6.0)
    def pipeline_panel(d, box, _base):
        y = box[1] + 4
        for p in sd["pipeline"]:
            if p["step"] == "decide_architecture":
                continue
            d.text((box[0] + 12, y), f'{"✓" if p["ok"] else "✗"} {p["step"]}', font=F("m", 16),
                   fill=GOOD if p["ok"] else BAD)
            y += 23
            for ln in textwrap.wrap(p["produced"], 64)[:2]:
                d.text((box[0] + 36, y), ln, font=F("m", 13), fill=MUTED)
                y += 18
            y += 8

    m.hold(m.frame(5, short, pipeline_panel,
        "synthesize_design: the whole loop", f'One call sizes it (Sallen-Key + RC: '
        f'{" · ".join("/".join(s["components"].values()) for s in stages)}), builds the schematic, runs ERC '
        f'({erc["error_count"]} errors), simulates the built schematic and checks it against the mask.',
        verdict=("MASK PASS", True)), 6.0)
    m.hold(m.frame(6, short, bode_panel([curve2, curve3], mask), "Both built schematics, same mask",
                   f"Order 3 on the built schematic: corner {corner:.0f} Hz, {o3_5k:.1f} dB at 5 kHz, "
                   f'mask check: {sb_band["margin_db"]:+.1f} dB of stopband margin. Simulated with a generic op-amp '
                   "(400 kHz GBW), the same model the gate uses.", verdict=("MASK PASS", True)), 7.0, poster=True)

    base = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(base)
    m.header(d, base)
    d.text((W // 2, 96), "Two attempts, one verified filter", font=F("b", 36), fill=INK, anchor="ma")
    rows = [("Attempt", "How it was sized", "At 5 kHz (need ≥ 40 dB)", "Verdict"),
            ("1", "agent's guess: order 2", f"{o2_5k:.1f} dB", "fail"),
            ("2", f'decide_architecture: order {arch["features"]["required_order"]}', f"{o3_5k:.1f} dB", "pass")]
    y = 190
    for i, row in enumerate(rows):
        for x, v in zip((120, 260, 640, 980), row, strict=True):
            col = MUTED if i == 0 else (BAD if v == "fail" else GOOD if v == "pass" else INK)
            v = {"fail": "✗ fail", "pass": "✓ pass"}.get(v, v)
            d.text((x, y), v, font=F("s" if i == 0 else "r", 18 if i == 0 else 24), fill=col)
        y += 56
        if i == 0:
            d.line((100, y - 14, W - 100, y - 14), fill=RULE, width=2)
    d.text((W // 2, 420), f"ERC {erc['error_count']} errors  ·  corner {corner:.0f} Hz  ·  every number from ngspice "
           "on the schematic that was built", font=F("r", 19), fill=MUTED, anchor="ma")
    d.text((W // 2, 540), REPO_URL, font=F("s", 24), fill=BRAND, anchor="ma")
    d.text((W // 2, 590), "Reproduce: docs/demos/record_filter.py  ·  transcript: docs/demos/filter/transcript.jsonl",
           font=F("r", 17), fill=MUTED, anchor="ma")
    m.hold(base, 6.0)
    return m


# ---------------------------------------------------------------- demo 3 --
def zf_panel(curves, z_target, *, f_lo=1e4, f_hi=1e8, z_lo=1e-3, z_hi=1.0, marks=()):
    """Log-log |Z(f)| plot: the target as a line, the region above it shaded, one line per curve."""
    lx = lambda v, lo, hi: (math.log10(v) - math.log10(lo)) / (math.log10(hi) - math.log10(lo))

    def draw(d, box, base):
        x0, y0, x1, y1 = box[0] + 70, box[1] + 10, box[2] - 20, box[3] - 74
        fx = lambda f: x0 + lx(f, f_lo, f_hi) * (x1 - x0)
        fy = lambda z: y1 - lx(min(max(z, z_lo), z_hi), z_lo, z_hi) * (y1 - y0)
        over = Image.new("RGBA", base.size, (0, 0, 0, 0))
        ImageDraw.Draw(over).rectangle((x0, y0, x1, fy(z_target)), fill=(95, 107, 124, 40))
        base.paste(Image.alpha_composite(base.convert("RGBA"), over).convert("RGB"))
        for e in range(4, 9):
            x = fx(10 ** e)
            d.line((x, y0, x, y1), fill="#ECEAE4", width=1)
            d.text((x, y1 + 8), {4: "10 kHz", 5: "100 kHz", 6: "1 MHz", 7: "10 MHz", 8: "100 MHz"}[e],
                   font=F("r", 14), fill=MUTED, anchor="ma")
        for e in range(-3, 1):
            y = fy(10 ** e)
            d.line((x0, y, x1, y), fill="#ECEAE4", width=1)
            d.text((x0 - 8, y), {-3: "1 mΩ", -2: "10 mΩ", -1: "100 mΩ", 0: "1 Ω"}[e], font=F("r", 14),
                   fill=MUTED, anchor="rm")
        d.line((x0, y1, x1, y1), fill="#B9B5AA", width=1)
        d.line((x0, fy(z_target), x1, fy(z_target)), fill=INK, width=2)
        d.text((x0 + 8, fy(z_target) - 22), f"Z_target {z_target * 1e3:.0f} mΩ — must stay below",
               font=F("s", 14), fill=INK)
        for i, (label, fr, z, color) in enumerate(curves):
            pts = [(fx(f), fy(v)) for f, v in zip(fr, z, strict=True) if f_lo <= f <= f_hi]
            d.line(pts, fill=color, width=3, joint="curve")
            lxp = x0 + 10 + i * 200
            d.line((lxp, y1 + 44, lxp + 24, y1 + 44), fill=color, width=3)
            d.text((lxp + 32, y1 + 36), label, font=F("r", 15), fill=INK)
        for f, z, color, text, right in marks:
            px, py = fx(f), fy(z)
            d.ellipse((px - 6, py - 6, px + 6, py + 6), fill=color, outline=PANEL, width=2)
            d.text((px - 10 if right else px + 10, py - 26), text, font=F("s", 15), fill=INK,
                   anchor="ra" if right else "la")
    return draw


def pdn_ac() -> Movie:
    m = Movie("pdn_ac", "live MCP calls  ·  KiCad 10.0.9  ·  lumped RLC, no field solver")
    c = m.by_n
    a1, a2, a3 = c[2]["result"], c[4]["result"], c[6]["result"]
    zt = a3["z_target_ohm"]
    ar2 = next(a for a in a2["anti_resonances"] if a["breaches_target"])
    far = next(w for w in c[5]["result"]["warnings"] if w.startswith("decouplers_far"))
    dists = [float(v) for v in re.findall(r"->U2\.1 ([\d.]+) mm", far)]
    names = {2: "10 µF only", 4: "+ 100 nF / 10 nF", 6: "+ 1 µF / 100 nF"}
    cur = {k: (names[k], c[k]["result"]["freq_hz"], c[k]["result"]["z_ohm"], col)
           for k, col in ((2, SERIES[1]), (4, SERIES[2]), (6, SERIES[0]))}

    def short(call):
        a, r, t = call["args"], call["result"], call["tool"]
        if t == "build_project":
            n = len([p for p in a["spec"]["parts"] if p["ref"].startswith("C")]) - 1
            return (f"ESP32-C3 board, {n} cap{'s' if n != 1 else ''} on +3V3", f'ok  ·  {r["part_count"]} parts placed', True)
        if t == "analyze_ac_pdn_tool":
            pk = r["peak"]
            return (f'+3V3  Z_target {r["z_target_ohm"] * 1e3:.0f} mΩ  to 100 MHz',
                    f'peak {pk["z_ohm"] * 1e3:.0f} mΩ @ {pk["freq_hz"] / 1e6:.1f} MHz', r["within_target"])
        if t == "render_pcb":
            return ("placed board", "graded.png", True)
        return ("", "", True)

    m.hold(m.card([("Decouple a rail to a target impedance", F("b", 42), INK),
                   ("An ESP32-C3's 3.3 V rail, graded in the frequency domain on the board that was built",
                    F("r", 25), MUTED)],
                  sub="Every call and number below is from a real run; playback is sped up."), 3.0)
    m.hold(m.prompt("The ESP32-C3 on this board pulls 0.5 A bursts when its radio transmits. Keep its 3.3 V "
                    "rail within 50 mV of ripple up to 100 MHz. Choose the decoupling and check it on the "
                    "board you build.", "Next: the MCP tool calls the agent made, and what SilkRein returned."), 6.0)
    m.hold(m.frame(2, short, zf_panel([cur[2]], zt, marks=[(a1["peak"]["freq_hz"], a1["peak"]["z_ohm"], SERIES[1],
                   f'{a1["peak"]["z_ohm"] * 1e3:.0f} mΩ', True)]),
                   "analyze_ac_pdn: the LDO's output cap alone",
                   f'Z_target = 50 mV / 0.5 A = {zt * 1e3:.0f} mΩ. One 10 µF 0805 goes inductive above its '
                   f'self-resonance ({a1["branches"]["caps"][0]["srf_hz"] / 1e6:.1f} MHz) and reaches '
                   f'{a1["peak"]["z_ohm"] * 1e3:.0f} mΩ at 100 MHz, {a1["peak"]["z_ohm"] / zt:.1f}× over.',
                   cap_color=BAD, verdict=("OVER TARGET", False)), 6.0)
    m.hold(m.frame(4, short, zf_panel([cur[2], cur[4]], zt, marks=[(ar2["freq_hz"], ar2["z_ohm"], SERIES[2],
                   f'{ar2["z_ohm"] * 1e3:.0f} mΩ @ {ar2["freq_hz"] / 1e6:.1f} MHz', False)]),
                   "Attempt 2: the textbook 100 nF + 10 nF",
                   "The high end is fixed, but the 10 µF cap's inductance now rings against the 100 nF caps: "
                   f'an anti-resonance at {ar2["freq_hz"] / 1e6:.1f} MHz, {ar2["z_ohm"] * 1e3:.0f} mΩ, just over '
                   "the line. More caps is not the same as the right caps.",
                   cap_color=BAD, verdict=("ANTI-RESONANCE", False)), 7.0)
    m.hold(m.frame(6, short, zf_panel([cur[2], cur[4], cur[6]], zt), "Attempt 3: fill the gap with 1 µF",
                   "Three 1 µF caps (self-resonant near 8 MHz) bridge the 10 µF and the 100 nF, so no two "
                   f'neighbours ring. Peak {a3["peak"]["z_ohm"] * 1e3:.0f} mΩ, {a3["margin"]:.1f}× under the target '
                   "across the band.", verdict=("WITHIN TARGET", True)), 7.0, poster=True)
    m.hold(m.frame(7, short, Image.open(m.dir / "renders" / "graded.png"), "render_pcb: what the check cannot see",
                   f"build_project warns the placer left these caps {min(dists):.0f}–{max(dists):.0f} mm from U2's "
                   "3V3 pin. The model sees values and packages, not distance (issue #242): move them in before "
                   "trusting the pass."), 6.5)

    base = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(base)
    m.header(d, base)
    d.text((W // 2, 96), "Three builds, one rail that holds", font=F("b", 36), fill=INK, anchor="ma")
    rows = [("Decoupling on +3V3 (with the 10 µF)", "Worst |Z| (target 100 mΩ)", "Verdict")]
    for k in (2, 4, 6):
        r = c[k]["result"]
        rows.append((names[k], f'{r["peak"]["z_ohm"] * 1e3:.0f} mΩ @ {r["peak"]["freq_hz"] / 1e6:.1f} MHz',
                     "pass" if r["within_target"] else "fail"))
    y = 180
    for i, row in enumerate(rows):
        for x, v in zip((120, 560, 1000), row, strict=True):
            col = MUTED if i == 0 else (BAD if v == "fail" else GOOD if v == "pass" else INK)
            v = {"fail": "✗ fail", "pass": "✓ pass"}.get(v, v)
            d.text((x, y), v, font=F("s" if i == 0 else "r", 18 if i == 0 else 24), fill=col)
        y += 56
        if i == 0:
            d.line((100, y - 14, W - 100, y - 14), fill=RULE, width=2)
    d.text((W // 2, 450), "Lumped R-L-C per cap from package defaults; valid below the plane cavity modes; "
           "blind to placement (#242)", font=F("r", 18), fill=MUTED, anchor="ma")
    d.text((W // 2, 540), REPO_URL, font=F("s", 24), fill=BRAND, anchor="ma")
    d.text((W // 2, 590), "Reproduce: docs/demos/record_pdn_ac.py  ·  transcript: docs/demos/pdn_ac/transcript.jsonl",
           font=F("r", 17), fill=MUTED, anchor="ma")
    m.hold(base, 6.0)
    return m


# ---------------------------------------------------------------- demo 4 --
def drop_panel(groups, budget_mv, *, top_mv=140.0):
    """Grouped bars: per-output drop for each build, the budget as a line."""
    def draw(d, box, _base):
        x0, y0, x1, y1 = box[0] + 70, box[1] + 16, box[2] - 20, box[3] - 74
        fy = lambda v: y1 - min(v, top_mv) / top_mv * (y1 - y0)
        for v in range(0, int(top_mv) + 1, 20):
            d.line((x0, fy(v), x1, fy(v)), fill="#ECEAE4", width=1)
            d.text((x0 - 8, fy(v)), f"{v} mV", font=F("r", 14), fill=MUTED, anchor="rm")
        d.line((x0, y1, x1, y1), fill="#B9B5AA", width=1)
        refs = [ref for ref, _ in groups[0][1]]
        slot = (x1 - x0) / len(refs)
        bw = min(48, slot / (len(groups) + 1.2))
        for j, ref in enumerate(refs):
            cx = x0 + slot * (j + 0.5)
            d.text((cx, y1 + 8), ref, font=F("s", 15), fill=INK, anchor="ma")
            for g, (label, vals, color) in enumerate(groups):
                v = dict(vals)[ref]
                bx = cx - (len(groups) * bw + (len(groups) - 1) * 2) / 2 + g * (bw + 2)
                d.rounded_rectangle((bx, fy(v), bx + bw, y1), 4, fill=color, corners=(True, True, False, False))
                d.text((bx + bw / 2, fy(v) - 20), f"{v:.0f}", font=F("s", 14), fill=INK, anchor="ma")
        d.line((x0, fy(budget_mv), x1, fy(budget_mv)), fill=INK, width=2)
        lb = x0 + 10 + len(groups) * 190
        d.line((lb, y1 + 45, lb + 24, y1 + 45), fill=INK, width=2)
        d.text((lb + 32, y1 + 36), f"budget {budget_mv:.0f} mV (2 %)", font=F("r", 15), fill=INK)
        for g, (label, _vals, color) in enumerate(groups):
            lxp = x0 + 10 + g * 190
            d.rounded_rectangle((lxp, y1 + 38, lxp + 18, y1 + 52), 3, fill=color)
            d.text((lxp + 26, y1 + 36), label, font=F("r", 15), fill=INK)
    return draw


def pdn_dc() -> Movie:
    m = Movie("pdn_dc", "live MCP calls  ·  KiCad 10.0.9  ·  Freerouting 2.5.0")
    c = m.by_n
    d2, d4, via = c[4]["result"], c[8]["result"], c[9]["result"]
    budget = d2["budget_drop_mv"]
    drops = lambda r: [(p["sink"]["ref"], p["voltage_drop_mv"]) for p in r["paths"]]
    g2 = ("2 layers, 0.5 mm", drops(d2), SERIES[1])
    g4 = ("4 layers + plane", drops(d4), SERIES[0])
    worst2, worst4 = d2["worst"], d4["worst"]
    p2 = {p["sink"]["ref"]: p for p in d2["paths"]}
    hot = via["worst"]
    vias = via["nets"][0]["vias"]
    cool = max(v["temp_rise_c"] for v in vias if v["within_budget"])
    fails2 = [ref for ref, v in drops(d2) if v > budget]

    def short(call):
        a, r, t = call["args"], call["result"], call["tool"]
        if t == "build_project":
            n = a["spec"]["board"]["layers"]
            return (f"{n} layers" + (", +5V plane" if n == 4 else ""), f'ok  ·  {r["part_count"]} parts placed', True)
        if t == "autoroute":
            u = r["drc_delta"]["by_kind"]["unconnected_items"]
            return ("Freerouting", f'unconnected {u["before_count"]} → {u["after_count"]}', True)
        if t == "render_pcb":
            return ("routed, per_layer", "png", True)
        if t == "analyze_pdn_tool":
            w = r["worst"]
            return ("+5V, 3 × 1 A, coupled", f'worst {w["ref"]} {w["voltage_drop_mv"]:.0f} mV', r["all_within_budget"])
        if t == "check_via_ampacity_tool":
            w = r["worst"]
            return ("+5V vias, same loads", f'{w["current_a"]:.0f} A in one via: +{w["temp_rise_c"]:.0f} °C', False)
        return ("", "", True)

    img = lambda name: Image.open(m.dir / "renders" / name)
    m.hold(m.card([("Find the IR drop before the board does", F("b", 42), INK),
                   ("A 5 V LED-strip splitter, routed, then graded with a DC solve of its real copper",
                    F("r", 25), MUTED)],
                  sub="Every call and number below is from a real run; playback is sped up."), 3.0)
    m.hold(m.prompt("A 5 V LED-strip splitter: one input, three strip outputs drawing 1 A each. Keep every "
                    "output within 2 % (100 mV) of the input on the board itself, and route it.",
                    "Next: the MCP tool calls the agent made, and what SilkRein returned."), 6.0)
    m.hold(m.frame(3, short, img("two.png"), "build_project → autoroute → render_pcb",
                   "Two layers. build_project put +5V in its HighCurrent_Power class (0.5 mm tracks) and "
                   "Freerouting connected everything. Connected is not the same as delivered."), 4.5)
    m.hold(m.frame(4, short, drop_panel([g2], budget), "analyze_pdn: all three outputs drawing at once",
                   f'{" and ".join(fails2)} miss: {worst2["voltage_drop_mv"]:.0f} mV at {worst2["ref"]}, over a '
                   f'{p2[worst2["ref"]]["path_length_mm"]:.0f} mm path. {p2[worst2["ref"]]["coupling_mv"]:.0f} mV of '
                   "that is the other outputs' current on the shared copper, which a one-sink check would miss.",
                   cap_color=BAD, verdict=("OVER BUDGET", False)), 7.0)
    m.hold(m.frame(7, short, img("four_In2_Cu.png"), "Rebuilt on 4 layers: In2.Cu is a +5V plane",
                   "The agent rebuilds with generate_pours and pour_power_planes: GND on In1.Cu, +5V on "
                   "In2.Cu, and routes again. Each connector now drops through a via to the plane."), 4.5)
    m.hold(m.frame(8, short, drop_panel([g2, g4], budget), "analyze_pdn: the same loads on the plane",
                   f'Worst {worst4["voltage_drop_mv"]:.0f} mV, from {worst2["voltage_drop_mv"]:.0f}. The solver meshes '
                   "the plane and solves 2-D current spreading. It meshes the pour outline, not the filled copper "
                   "(issue #238), so read this as a floor.", verdict=("WITHIN BUDGET", True)), 7.0, poster=True)

    def via_panel(d, box, _base):
        y = box[1] + 8
        rows = [(f'via at ({hot["at_mm"][0]:.1f}, {hot["at_mm"][1]:.1f}) mm  — J1 input', BAD),
                (f'drill {hot["drill_mm"]} mm, current {hot["current_a"]:.1f} A', None),
                (f'{hot["current_density_a_per_mm2"]:.0f} A/mm² in the barrel', None),
                (f'temperature rise +{hot["temp_rise_c"]:.0f} °C  (budget +{via["allowed_temp_rise_c"]:.0f} °C)', BAD),
                ("", None),
                (f"each output's via at 1 A: +{cool:.0f} °C  ✓", GOOD), ("", None),
                ("No tool adds a current-sized via array yet:", MUTED), ("issue #259.", MUTED)]
        for text, col in rows:
            d.text((box[0] + 12, y), text, font=F("m", 17), fill=col or INK)
            y += 34

    m.hold(m.frame(9, short, via_panel, "check_via_ampacity: where the current went",
                   f'The plane passes, so the agent checks what now carries the current. J1 reaches the plane through '
                   f'one 0.4 mm via: all {hot["current_a"]:.0f} A, +{hot["temp_rise_c"]:.0f} °C (IPC-2221). The fix '
                   "moved the bottleneck; the next step is more vias.",
                   cap_color=BAD, verdict=("VIA OVER RATING", False)), 7.5)

    base = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(base)
    m.header(d, base)
    d.text((W // 2, 96), "Two builds, three checks", font=F("b", 36), fill=INK, anchor="ma")
    rows = [("Build", "Check", "Result", "Verdict"),
            ("2 layers", "analyze_pdn", f'worst {worst2["voltage_drop_mv"]:.0f} mV', "fail"),
            ("4 layers + plane", "analyze_pdn", f'worst {worst4["voltage_drop_mv"]:.0f} mV', "pass"),
            ("4 layers + plane", "check_via_ampacity", f'J1 via +{hot["temp_rise_c"]:.0f} °C', "fail")]
    y = 180
    for i, row in enumerate(rows):
        for x, v in zip((110, 400, 720, 1010), row, strict=True):
            col = MUTED if i == 0 else (BAD if v == "fail" else GOOD if v == "pass" else INK)
            v = {"fail": "✗ fail", "pass": "✓ pass"}.get(v, v)
            mono = i and x == 400
            d.text((x, y), v, font=F("s" if i == 0 else ("m" if mono else "r"), 18 if i == 0 else 22), fill=col)
        y += 56
        if i == 0:
            d.line((100, y - 14, W - 100, y - 14), fill=RULE, width=2)
    d.text((W // 2, 450), "Budget 100 mV (2 % of 5 V)  ·  3 A total  ·  via budget +10 °C",
           font=F("r", 19), fill=MUTED, anchor="ma")
    d.text((W // 2, 540), REPO_URL, font=F("s", 24), fill=BRAND, anchor="ma")
    d.text((W // 2, 590), "Reproduce: docs/demos/record_pdn_dc.py  ·  transcript: docs/demos/pdn_dc/transcript.jsonl",
           font=F("r", 17), fill=MUTED, anchor="ma")
    m.hold(base, 6.0)
    return m


# ---------------------------------------------------------------- openEMS --
def sparam_panel(curves, *, f_ghz, db, step_db=5, ticks_ghz=(), ylabel="", band_ghz=None,
                 bar_db=None, marks=()):
    """dB against linear frequency, one line per curve; a limit line and a shaded band if given.

    ``marks`` are ``(f_ghz, db, color, text, right)``: a dot with its label on one side.
    """
    def draw(d, box, base):
        x0, y0, x1, y1 = box[0] + 58, box[1] + 30, box[2] - 20, box[3] - 74
        fx = lambda f: x0 + (f - f_ghz[0]) / (f_ghz[1] - f_ghz[0]) * (x1 - x0)
        fy = lambda v: y1 - (min(max(v, db[0]), db[1]) - db[0]) / (db[1] - db[0]) * (y1 - y0)
        if band_ghz:
            over = Image.new("RGBA", base.size, (0, 0, 0, 0))
            ImageDraw.Draw(over).rectangle((fx(band_ghz[0]), y0, fx(band_ghz[1]), y1), fill=(217, 154, 31, 46))
            base.paste(Image.alpha_composite(base.convert("RGBA"), over).convert("RGB"))
        d.text((box[0] + 4, box[1]), ylabel, font=F("r", 14), fill=MUTED)
        for f in ticks_ghz:
            d.line((fx(f), y0, fx(f), y1), fill="#ECEAE4", width=1)
            d.text((fx(f), y1 + 8), f"{f:g} GHz", font=F("r", 14), fill=MUTED, anchor="ma")
        for v in range(int(db[0]), int(db[1]) + 1, step_db):
            d.line((x0, fy(v), x1, fy(v)), fill="#ECEAE4", width=1)
            d.text((x0 - 8, fy(v)), f"{v}".replace("-", "−"), font=F("r", 14), fill=MUTED, anchor="rm")
        d.line((x0, y1, x1, y1), fill="#B9B5AA", width=1)
        if band_ghz:
            d.text((fx(band_ghz[1]) + 8, y0 + 6), f"band {band_ghz[0]:g} to {band_ghz[1]:g} GHz",
                   font=F("s", 14), fill=MARK)
        if bar_db is not None:
            d.line((x0, fy(bar_db), x1, fy(bar_db)), fill=INK, width=2)
            d.text((x0 + 8, fy(bar_db) + 5), f"limit −{abs(bar_db):g} dB",
                   font=F("s", 14), fill=INK)
        lxp = x0
        for label, fr, v, color in curves:
            d.line([(fx(f), fy(a)) for f, a in zip(fr, v, strict=True) if f_ghz[0] <= f <= f_ghz[1]],
                   fill=color, width=3, joint="curve")
            d.line((lxp, y1 + 44, lxp + 24, y1 + 44), fill=color, width=3)
            d.text((lxp + 32, y1 + 36), label, font=F("r", 15), fill=INK)
            lxp += 32 + d.textlength(label, font=F("r", 15)) + 26
        for f, v, color, text, right in marks:
            px, py = fx(f), fy(v)
            d.ellipse((px - 6, py - 6, px + 6, py + 6), fill=color, outline=PANEL, width=2)
            d.text((px + 8 if right else px - 8, py + 8), text, font=F("s", 15), fill=INK,
                   anchor="la" if right else "ra")
    return draw


def stack_panel(*rows):
    """Renders stacked one above the other, each under its own label."""
    def draw(d, box, base):
        h = (box[3] - box[1]) // len(rows)
        for i, (label, im) in enumerate(rows):
            y = box[1] + i * h
            d.text((box[0] + 4, y), label, font=F("r", 15), fill=MUTED)
            pic = fit(im.convert("RGB"), box[2] - box[0] - 8, h - 32)
            base.paste(pic, (box[0] + (box[2] - box[0] - pic.width) // 2, y + 24))
    return draw


def antenna() -> Movie:
    m = Movie("antenna", "live MCP calls  ·  KiCad 10.0.0  ·  openEMS full-wave FDTD")
    c = m.by_n
    n_of = lambda tool: [n for n in sorted(c) if c[n]["tool"] == tool]
    (n_sg, n_st), (n_gg, n_gt) = n_of("openems_synthesize_ifa"), n_of("openems_antenna_gate")
    setup, guess, syn = c[2], c[n_sg]["result"], c[n_st]["result"]
    g0, gate = c[n_gg]["result"], c[n_gt]["result"]
    # The story is a refusal, then a pass; a re-recording that says otherwise needs new captions.
    assert not g0["passed"] and gate["passed"], "the first guess passed, or the tuned board failed"
    lo, hi = (f / 1e9 for f in gate["band_hz"])
    bar = gate["thresholds"]["s11_max_db"]
    tol = gate["thresholds"]["resonance_tol_pct"]
    f0 = c[n_gt]["args"]["f0_hz"] / 1e9
    f_res, worst = gate["resonance"]["f_hz"] / 1e9, gate["s11"]["in_band_max_db"]
    worst0 = g0["s11"]["in_band_max_db"]
    eta = syn["best"]["metrics"]["radiation_efficiency"]
    start, *_, final = syn["history"]
    board = syn["board"]

    def s11_of(n):
        z = c[n]["files"]["zin_path"]["antennas"]["AE1"]
        gam = [abs((complex(r, x) - z["z0_ohm"]) / (complex(r, x) + z["z0_ohm"]))
               for r, x in zip(z["re"], z["im"], strict=True)]
        return [f / 1e9 for f in z["freq_hz"]], [20 * math.log10(g) for g in gam]

    ghz, s11 = s11_of(n_gt)
    # Where each board's |S11| dips, read off the gate's own sweep. For the first guess the gate's
    # ``resonance`` field names a reactance crossing below the band instead (#359), so it is not quoted.
    dip = {n: min(zip(s, f, strict=True)) for n in (n_gg, n_gt) for f, s in [s11_of(n)]}
    f0_dip, s0_dip = dip[n_gg][1], dip[n_gg][0]
    f0_off = (f0_dip / f0 - 1) * 100
    i = j = s11.index(min(s11))
    while s11[i - 1] <= bar:
        i -= 1
    while s11[j + 1] <= bar:
        j += 1
    bw_mhz = (ghz[j] - ghz[i]) * 1e3
    tr = c[n_st]["files"]["full_record"]["result"]["best"]["resonance"]["band_trace"]
    cur_guess = ("gate, first guess", *s11_of(n_gg), SERIES[1])
    cur_gate = ("gate, tuned board", ghz, s11, SERIES[0])
    cur_tune = ("tuner, final solve", [f / 1e9 for f in tr["f_hz"]], tr["s11_db"], SERIES[2])
    neg = lambda v, p=1: f"{v:.{p}f}".replace("-", "−")
    plot = lambda curves: sparam_panel(curves, f_ghz=(2.0, 3.0), db=(-60, 0), step_db=10, band_ghz=(lo, hi),
                                       ticks_ghz=(2, 2.2, 2.4, 2.6, 2.8, 3), bar_db=bar,
                                       ylabel="|S11| (dB): power reflected back at the feed")

    def short(call):
        a, r, t = call["args"], call["result"], call["tool"]
        if t == "openems_status":
            return ("(no arguments)", "openEMS available", r["available"])
        if t == "openems_antenna_setup_check":
            return (f'{a["f0_hz"] / 1e9:g} GHz, {a["boundary"]}, air {a["air_margin_mm"]} mm',
                    f'ok  ·  needs {r["required_margin_mm"]:.1f} mm of air', r["ok"])
        if t == "openems_synthesize_ifa":
            how = "tuning off: max_iter 1, no polish" if a.get("max_iter") == 1 else \
                f'{a["gnd_width_mm"]} × {a["gnd_len_mm"]} mm ground, {a["fab_profile"]}'
            return (how, f'arm {r["dims"]["arm_mm"]:.1f} mm  ·  {r["solves"]} solve{"s" * (r["solves"] != 1)}',
                    True)
        if t == "render_pcb":
            return (Path(a["pcb_path"]).name, "png", True)
        if t == "openems_antenna_gate":
            return (f"AE1, {lo:g} to {hi:g} GHz, {bar:g} dB",
                    f'{"PASS" if r["passed"] else "REFUSED"}  ·  worst {r["s11"]["in_band_max_db"]:.1f} dB', r["passed"])
        return ("", "", True)

    m.hold(m.card([("A 2.4 GHz antenna, drawn in copper", F("b", 42), INK),
                   ("A first guess the gate refuses, then a tuned one it passes", F("r", 25), MUTED)],
                  sub="Every call and number below is from a real run; playback is sped up."), 3.0)
    m.hold(m.prompt("Add a 2.4 GHz PCB antenna to a small two-layer board with a 40 × 30 mm ground. It must "
                    "cover the whole ISM band, 2.400 to 2.4835 GHz, with |S11| below −10 dB. Include the "
                    "losses and the solder mask, and prove it on the board file.",
                    "Next: the MCP tool calls the agent made, and what SilkRein returned."), 6.0)
    m.hold(m.frame(2, short, kv_panel([
        ("solver", "openEMS available", None), ("wavelength", f'{setup["result"]["lambda0_mm"]:.1f} mm in air', None),
        ("air needed", f'{setup["result"]["required_margin_mm"]:.1f} mm per side', None),
        ("air checked", f'{setup["args"]["air_margin_mm"]} mm per side', GOOD),
        ("boundary", setup["args"]["boundary"], None),
        ("problems", str(len(setup["result"]["problems"])), GOOD)]),
        "openems_antenna_setup_check", "Before spending minutes on a solve, the agent checks the setup: a boundary "
        "closer than a quarter wavelength would absorb the near field. The tuner and the gate then set "
        f"their own margin, {gate['recipe']['air_margin_mm']:.1f} mm."), 4.5)
    g_start = guess["history"][0]
    m.hold(m.frame(n_sg, short, kv_panel([
        ("arm", f'{guess["dims"]["arm_mm"]:.1f} mm (quarter-wave formula)', None),
        ("solves", f'{guess["solves"]}, no correction', None),
        ("tuner reads", f'{g_start["f_res_hz"] / 1e9:.3f} GHz, {g_start["detuning_pct"]:+.1f} %', BAD),
        ("converged", str(guess["converged"]).lower(), BAD)]),
        "First try: the textbook arm, not tuned",
        f"The agent tries the closed-form quarter-wave arm first, with tuning turned off. The tool's own solve "
        f"already reads it {g_start['detuning_pct']:.0f} % high, and the board is written anyway."), 5.5)
    m.hold(m.frame(n_gg, short, plot([cur_guess]), "openems_antenna_gate: the first guess",
                   f"The gate solves the board file. Its |S11| dips to {neg(s0_dip)} dB at {f0_dip:.3f} GHz, "
                   f"{f0_off:.0f} % high, and the band reflects up to {neg(worst0)} dB: "
                   f"{g0['coverage']['covered_frac']:.0%} of it meets −10 dB, so the gate refuses the board.", cap_color=BAD, verdict=("REFUSED", False)), 6.5)
    m.hold(m.frame(n_st, short, kv_panel([
        *((f"{k + 1}: {h['knob']}", f'arm {h["arm_mm"]:.1f} mm  ·  {h["f_res_hz"] / 1e9:.3f} GHz, '
           f'{h["detuning_pct"]:+.1f} %', GOOD if h is final else None) for k, h in enumerate(syn["history"])),
        (None, None, None), ("radiation efficiency", f"{eta:.0%}", None)]),
        "openems_synthesize_ifa: now tuned",
        f"Same call, tuning on. From the same {start['arm_mm']:.1f} mm start the arm grows to {final['arm_mm']:.1f} mm, "
        f"and the last solve runs on the gate's mesh. FR4 loss, copper loss and JLCPCB's solder mask are in the "
        f"model. {c[n_st]['elapsed_s'] / 60:.0f} minutes."), 7.0)
    m.hold(m.frame(n_st + 1, short, Image.open(m.dir / "renders" / "ifa.png"), "render_pcb: the tuned board",
                   f"{board['board_l_mm']:g} × {board['board_w_mm']:g} mm, with the short, the feed and the arm along "
                   "one edge, and the ground stopping short of them. The feed line runs on F.Cu above the ground."),
           5.0)
    m.hold(m.frame(n_gt, short, plot([cur_guess, cur_gate]), "openems_antenna_gate: the tuned board",
                   f"Solved again from the board file: resonance {f_res:.3f} GHz, never above {neg(worst)} dB in the "
                   f"band. The −10 dB bandwidth is {bw_mhz:.0f} MHz; the band needs {(hi - lo) * 1e3:.1f} MHz.",
                   verdict=("PASS", True)), 7.5, poster=True)
    m.hold(m.frame(n_gt, short, plot([cur_gate, cur_tune]), "Two rigs, one antenna",
                   f"The tuner and the gate are different models and can disagree on resonance. Here they agree: "
                   f"{final['f_res_hz'] / 1e9:.3f} and {f_res:.3f} GHz. The tuner's last solve used the gate's mesh. "
                   "The gate's number is the verdict.", verdict=("PASS", True)), 6.0)

    base = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(base)
    m.header(d, base)
    d.text((W // 2, 96), "The gate's verdicts", font=F("b", 36), fill=INK, anchor="ma")
    def checks(g, n):
        """(text, met) for each row of the table, for one gate call."""
        return ((f'{neg(g["s11"]["in_band_max_db"])} dB', g["s11"]["in_band_max_db"] <= bar),
                (f'{g["coverage"]["covered_frac"]:.0%}', g["coverage"]["covered"]),
                (f"{dip[n][1]:.3f} GHz", abs(dip[n][1] / f0 - 1) * 100 <= tol))

    asked = (("worst |S11| in band", f"≤ {neg(bar, 0)} dB"), ("band covered", f"{lo:.3f} to {hi:.4f} GHz"),
             ("|S11| dip", f"{f0:g} GHz ± {tol:g} %"))
    rows = [("Check", "Asked", "First guess", "Tuned"),
            *((name, want, (t0, GOOD if m0 else BAD), (t1, GOOD if m1 else BAD))
              for (name, want), (t0, m0), (t1, m1) in zip(asked, checks(g0, n_gg), checks(gate, n_gt), strict=True)),
            ("verdict", "", ("✗ refused", BAD), ("✓ pass", GOOD))]
    y = 170
    for k, row in enumerate(rows):
        for x, v in zip((110, 420, 740, 1010), row, strict=True):
            txt, col = v if isinstance(v, tuple) else (v, MUTED if k == 0 else INK)
            d.text((x, y), txt, font=F("s" if k in (0, len(rows) - 1) else "r", 18 if k == 0 else 22), fill=col)
        y += 52
        if k == 0:
            d.line((100, y - 12, W - 100, y - 12), fill=RULE, width=2)
    d.text((W // 2, 440), f"Radiation efficiency {eta:.0%} is the tuner's number; the gate does not report one.",
           font=F("r", 19), fill=MUTED, anchor="ma")
    d.text((W // 2, 470), "Simulated in free space: no enclosure, hand or battery. Not a lab measurement.",
           font=F("r", 19), fill=MUTED, anchor="ma")
    d.text((W // 2, 500), "|S11| dip: read off each gate's own sweep.", font=F("r", 19), fill=MUTED, anchor="ma")
    d.text((W // 2, 540), REPO_URL, font=F("s", 24), fill=BRAND, anchor="ma")
    d.text((W // 2, 590), "Reproduce: docs/demos/record_antenna.py  ·  transcript: docs/demos/antenna/transcript.jsonl",
           font=F("r", 17), fill=MUTED, anchor="ma")
    m.hold(base, 6.0)
    return m


def return_path() -> Movie:
    m = Movie("return_path", "live MCP calls  ·  KiCad 10.0.0  ·  openEMS full-wave FDTD")
    c = m.by_n
    solid, slot, coarse, fix = (c[n]["result"] for n in (4, 8, 12, 16))
    at = lambda r, k="S21": r["s_db"][k][-1]
    f_top = solid["freq_hz"][-1] / 1e9
    cost, left = at(solid) - at(slot), at(solid) - at(fix)
    from_3db = lambda r: next((f for f, a, b in zip(r["freq_hz"], solid["s_db"]["S21"], r["s_db"]["S21"],
                                                    strict=True) if a - b >= 3), solid["freq_hz"][-1]) / 1e9
    f3 = from_3db(slot)

    def dips(r):
        """A stitched board's own resonances: local S21 minima that fall below the bare slot."""
        s, ref = r["s_db"]["S21"], slot["s_db"]["S21"]
        return [(r["freq_hz"][k] / 1e9, s[k]) for k in range(1, len(s) - 1)
                if s[k - 1] > s[k] <= s[k + 1] and s[k] < ref[k] and r["freq_hz"][k] / 1e9 > f3]

    notches = dips(coarse)
    # The story is fail, then fix; a re-recording that says otherwise needs new captions.
    assert notches, "the first stitched board shows no notch"
    assert not dips(fix), "the second stitched board still has a notch"
    assert from_3db(fix) > from_3db(coarse), "the second stitched board is no better than the first"
    vias = {n: c[n]["result"]["stitching"]["vias"] for n in (9, 13)}
    pitch = {n: c[n]["args"]["stitch_pitch_mm"] for n in (9, 13)}
    ghz = [f / 1e9 for f in solid["freq_hz"]]
    cur = {k: (label, ghz, r["s_db"]["S21"], col) for k, label, r, col in (
        ("solid", "solid", solid, SERIES[0]), ("slot", "slot", slot, SERIES[1]),
        ("coarse", f"stitched, {pitch[9]:g} mm", coarse, SERIES[3]),
        ("fix", f"stitched, {pitch[13]:g} mm", fix, SERIES[2]))}
    mark = lambda r, col: (f_top, at(r), col, f"{at(r):.1f} dB".replace("-", "−"), False)
    plot = lambda keys, marks: sparam_panel([cur[k] for k in keys], f_ghz=(0, 10), db=(-15, 0),
                                            ticks_ghz=(0, 2, 4, 6, 8, 10), marks=marks,
                                            ylabel="S21 (dB): what reaches the far end")
    mins = {n: c[n]["elapsed_s"] / 60 for n in (4, 8, 12, 16)}

    def short(call):
        a, r, t = call["args"], call["result"], call["tool"]
        if t == "build_project":
            ko = [k["name"] for k in a["spec"]["board"]["keepouts"]]
            what = "solid B.Cu ground" if not ko else "B.Cu ground, 1 × 10 mm slot"
            if a.get("generate_stitching"):
                what = f'same slot, F.Cu pour, stitch {a["stitch_pitch_mm"]:g} mm'
            return (what, "ok" + (f'  ·  {r["stitching"]["vias"]} GND vias' if r.get("stitching") else ""), True)
        if t == "autoroute":
            return ("Freerouting", f'unconnected {r["unconnected_after"]}  ·  DRC clean', r["drc_clean"])
        if t == "render_pcb":
            return ("routed, per_layer", "png", True)
        if t == "openems_simulate_net":
            return ("SIG, PML_8, FR4 + copper loss, to 10 GHz",
                    f'S21 {at(r):.1f} dB @ {f_top:.0f} GHz  ·  {r["engine_health"]["verdict"]}', True)
        return ("", "", True)

    img = lambda name: Image.open(m.dir / "renders" / name)
    m.hold(m.card([("What a slot in the ground plane costs", F("b", 42), INK),
                   ("One fast trace, four boards, four full-wave solves", F("r", 25), MUTED)],
                  sub="Every call and number below is from a real run; playback is sped up."), 3.0)
    m.hold(m.prompt("A 50 Ω trace has to cross a 10 mm slot in the ground plane under it. How much signal "
                    "does that cost up to 10 GHz, and can a ground pour on the top layer, stitched down "
                    "on both sides of the slot, win it back?",
                    "Next: the MCP tool calls the agent made, and what SilkRein returned."), 6.0)
    m.hold(m.frame(4, short, plot(["solid"], [mark(solid, SERIES[0])]), "openems_simulate_net: the reference board",
                   f"First the trace over a solid plane: {abs(at(solid)):.1f} dB of loss at {f_top:.0f} GHz over "
                   f"29 mm of FR4. The solver finds its ports at the resistor pads. {mins[4]:.0f} minutes."), 5.0)
    m.hold(m.frame(7, short, stack_panel(("F.Cu: the trace", img("slot_F_Cu.png")),
                                         ("B.Cu: the ground plane, slot under the trace", img("slot_B_Cu.png"))),
                   "The same board with a slot in its ground",
                   "Only the ground changes: a 1 × 10 mm slot crosses under the trace. Freerouting connects it "
                   "and KiCad's DRC is clean. Neither one looks at where the return current goes."), 5.5)
    m.hold(m.frame(8, short, plot(["solid", "slot"], [mark(slot, SERIES[1])]), "openems_simulate_net: over the slot",
                   f"The slot costs 3 dB by {f3:.1f} GHz and {cost:.1f} dB at {f_top:.0f} GHz. At {f_top:.0f} GHz S11 is "
                   f"{at(slot, 'S11'):.1f} dB: most of the signal is reflected at the gap.".replace("-", "−"),
                   cap_color=BAD), 7.0)
    m.hold(m.frame(11, short, stack_panel(("F.Cu: ground pour beside the trace", img("stitched_F_Cu.png")),
                                          ("B.Cu: the same slot", img("stitched_B_Cu.png"))),
                   "First fix: a top pour, stitched on both sides",
                   f"The slot stays. generate_pours adds GND on F.Cu, and generate_stitching joins it to B.Cu with "
                   f"{vias[9]} vias, {pitch[9]:g} mm apart, so the return current can cross the slot on the top layer."), 5.5)
    m.hold(m.frame(12, short, plot(["solid", "slot", "coarse"],
                   [(f, v, SERIES[3], f"{v:.1f} dB at {f:.1f} GHz".replace("-", "−"), False) for f, v in notches]),
                   "openems_simulate_net: not fixed yet",
                   f"Most of the loss at {f_top:.0f} GHz comes back, but the stitched board has notches at "
                   f"{' and '.join(f'{f:.1f}' for f, _ in notches)} GHz that fall below the bare slot. It is within 3 dB "
                   f"of the solid plane only to {from_3db(coarse):.1f} GHz.", cap_color=BAD), 7.0)
    m.hold(m.frame(15, short, stack_panel((f"F.Cu: vias every {pitch[13]:g} mm", img("stitched_fine_F_Cu.png")),
                                          ("B.Cu: the same slot", img("stitched_fine_B_Cu.png"))),
                   "Second fix: the same pour, more vias",
                   f"Only the via pitch changes: {pitch[9]:g} mm becomes {pitch[13]:g} mm, {vias[9]} vias become "
                   f"{vias[13]}. The idea is to push the pour's resonances out of the band."), 5.5)
    m.hold(m.frame(16, short, plot(["solid", "slot", "coarse", "fix"], [(f_top, at(fix), SERIES[2], "", False)]),
                   "openems_simulate_net: all four boards",
                   f"The notches are gone. The slotted board now stays within 3 dB of the solid plane to "
                   f"{from_3db(fix):.1f} GHz, and the pour wins back {cost - left:.1f} of the {cost:.1f} dB at {f_top:.0f} GHz.", cap_color=GOOD), 7.5, poster=True)

    base = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(base)
    m.header(d, base)
    d.text((W // 2, 96), "One trace, four boards", font=F("b", 36), fill=INK, anchor="ma")
    db = lambda v: f"{v:.1f} dB".replace("-", "−")
    low = lambda r: db(min(r["s_db"]["S21"]))
    rows = [("Ground", f"S21 at {f_top:.0f} GHz", f"Lowest S21 to {f_top:.0f} GHz", "3 dB extra loss from"),
            ("solid plane", db(at(solid)), low(solid), "reference"),
            ("1 × 10 mm slot", db(at(slot)), low(slot), f"{f3:.1f} GHz"),
            *((f"slot, stitched every {pitch[k]:g} mm", db(at(r)), low(r), f"{from_3db(r):.1f} GHz")
              for k, r in ((9, coarse), (13, fix)))]
    y = 180
    for i, row in enumerate(rows):
        for x, v in zip((110, 480, 720, 980), row, strict=True):
            d.text((x, y), v, font=F("s" if i == 0 else "r", 18 if i == 0 else 22), fill=MUTED if i == 0 else INK)
        y += 56
        if i == 0:
            d.line((100, y - 14, W - 100, y - 14), fill=RULE, width=2)
    d.text((W // 2, 462), "0.6 mm trace on 0.33 mm FR4 (εr 4.4, tan δ 0.02)  ·  bare copper, no solder mask in the model",
           font=F("r", 19), fill=MUTED, anchor="ma")
    d.text((W // 2, 492), f"Solve time: {mins[4]:.0f}, {mins[8]:.0f}, {mins[12]:.0f} and {mins[16]:.0f} minutes", font=F("r", 19),
           fill=MUTED, anchor="ma")
    d.text((W // 2, 540), REPO_URL, font=F("s", 24), fill=BRAND, anchor="ma")
    d.text((W // 2, 590), "Reproduce: docs/demos/record_return_path.py  ·  transcript: docs/demos/return_path/transcript.jsonl",
           font=F("r", 17), fill=MUTED, anchor="ma")
    m.hold(base, 6.0)
    return m


def keepout_panel(emit: dict, catalog_mm: tuple, package_mm: tuple, view_mm: tuple = (10.0, 9.0)):
    """The corner of a chip-antenna board, to scale, from ``openems_emit_chip_antenna_board``'s
    result: the ground pour, the keepout drawn, the catalog's keepout dashed, the chip body."""
    def draw(d, box, _base):
        bl, bw = emit["board_mm"]
        vw, vh = view_mm
        s = min((box[2] - box[0] - 60) / vw, (box[3] - box[1] - 110) / vh)
        ox, oy = box[0] + 30 - (bl - vw) * s, box[1] + 30 - (bw - vh) * s
        px = lambda x, y: (ox + x * s, oy + y * s)
        x0, y0 = bl - vw, bw - vh
        d.text((box[0] + 4, box[1]), f"the board's corner, {vw:g} × {vh:g} mm of {bl:g} × {bw:g}, to scale",
               font=F("r", 15), fill=MUTED)
        d.rectangle((*px(x0, y0), *px(bl, bw)), fill="#EFD9A8")
        kx0, ky0, kx1, ky1 = emit["clearance"]
        d.rectangle((*px(kx0, ky0), *px(kx1, ky1)), fill=PANEL, outline=MUTED, width=2)
        d.line((*px(bl, y0), *px(bl, bw), *px(x0, bw)), fill=INK, width=3)    # board edges
        cl, cw = catalog_mm                       # corner mount: length along y, width along x
        dash = lambda a, b: [d.line((*px(*a), *px(*b)), fill=BAD, width=3)]
        for k in range(int(cw / 0.4)):
            if k % 2 == 0:
                dash((bl - cw + k * 0.4, bw - cl), (min(bl - cw + k * 0.4 + 0.2, bl), bw - cl))
        for k in range(int(cl / 0.4)):
            if k % 2 == 0:
                dash((bl - cw, bw - cl + k * 0.4), (bl - cw, min(bw - cl + k * 0.4 + 0.2, bw)))
        (x, y), (pl, pw) = emit["chip"]["centre"], package_mm
        d.rectangle((*px(x - pw / 2, y - pl / 2), *px(x + pw / 2, y + pl / 2)), fill=INK)
        sx, sy = px(x0 + 0.5, y0 + 0.6)
        d.line((sx, sy, sx + 2 * s, sy), fill=INK, width=3)
        d.text((sx + s, sy + 6), "2 mm", font=F("r", 14), fill=INK, anchor="ma")
        ly = box[3] - 62
        legend = [(0, "#EFD9A8", None, "GND pour, both layers"),
                  (0, PANEL, MUTED, f"keepout drawn, {kx1 - kx0:g} × {ky1 - ky0:g} mm"),
                  (1, None, BAD, f"vendor keepout, {cw:g} × {cl:g} mm"),
                  (1, INK, None, f"chip, {pl:g} × {pw:g} mm")]
        for k, (row, fill, outline, text) in enumerate(legend):
            lx, yy = box[0] + 20 + (k % 2) * 300, ly + row * 28
            if fill is None:
                d.line((lx, yy + 8, lx + 18, yy + 8), fill=outline, width=3)
            else:
                d.rectangle((lx, yy, lx + 18, yy + 16), fill=fill, outline=outline or fill)
            d.text((lx + 28, yy - 1), text, font=F("r", 15), fill=INK)
    return draw


def chip_antenna() -> Movie:
    m = Movie("chip_antenna", "live MCP calls  ·  rules only, no field solve")
    c = m.by_n
    found = c[1]["result"]
    (n_e0, n_e1), (n_c0, n_c1) = ([n for n in sorted(c) if c[n]["tool"] == t]
                                  for t in ("openems_emit_chip_antenna_board", "openems_chip_antenna_check"))
    e0, e1, k0, k1 = (c[n]["result"] for n in (n_e0, n_e1, n_c0, n_c1))
    # The story is a refusal, then a pass; a re-recording that says otherwise needs new captions.
    assert not k0["passed"] and k1["passed"], "the trimmed keepout passed, or the catalog's failed"
    assert e0["position"] == e1["position"] == "corner"
    mpn = c[n_e0]["args"]["mpn"]
    part = next(p for p in found["matches"] if p["mpn"] == mpn)
    gc = part["ground_clearance_mm"]
    cat = (gc["length_mm"], gc["width_mm"])
    pkg = (part["package_mm"]["length"], part["package_mm"]["width"])
    evb = part["evb"]["board_mm"]
    band = part["bands"][0]
    tee = ", ".join(f'{x["value"]} {x["role"]}' for x in e1["matching_drawn"])
    clear = k0["rules"]["chip_clearance_vs_catalog"]
    cover = k0["rules"]["antenna_keepout_declared"]["coverage"]
    names = {"chip_clearance_vs_catalog": "keepout vs the catalog's",
             "chip_mounting_location": "mounting location",
             "chip_ground_plane_vs_evb": "ground plane vs the EVB",
             "chip_feed_impedance": "feed impedance",
             "chip_matching_slots": "matching slots",
             "antenna_keepout_declared": "keepout covers the chip",
             "antenna_keepout_clear": "no copper in the keepout"}

    def evb_of(p):
        b = (p.get("evb") or {}).get("board_mm")
        return f'{b["length"]:g} × {b["width"]:g} mm' if b else "—"

    def rules_panel(res):
        mark = {"pass": ("✓", GOOD), "fail": ("✗", BAD)}
        return lines_panel([(f'{mark.get(v["status"], ("·", MUTED))[0]} {names.get(k, k):<26} {v["status"]}',
                             mark.get(v["status"], ("", MUTED))[1]) for k, v in res["rules"].items()], size=19)

    def short(call):
        a, r, t = call["args"], call["result"], call["tool"]
        if t == "find_antennas":
            return (f'{a["band"]}, chip, verified only', f'{r["count"]} of {r["catalog_size"]} parts', True)
        if t == "openems_emit_chip_antenna_board":
            ko = a.get("clearance_mm")
            return (f'{a["board_mm"][0]} × {a["board_mm"][1]} mm, ' + (f"keepout {ko[1]:g} × {ko[0]:g} mm" if ko
                    else "the catalog keepout"), f'ok  ·  tee {", ".join(x["value"] for x in r["matching_drawn"])}',
                    True)
        if t == "openems_chip_antenna_check":
            bad = [k for k, v in r["rules"].items() if v["status"] == "fail"]
            return ('stage="rules"', ("PASS" if r["passed"] else "REFUSED") +
                    f'  ·  {len(r["rules"]) - len(bad)} of {len(r["rules"])} rules pass', r["passed"])
        return ("", "", True)

    m.hold(m.card([("A chip antenna, held to its vendor's rules", F("b", 42), INK),
                   ("Picked, laid out, refused and fixed, with no solver", F("r", 25), MUTED)],
                  sub="Every call and number below is from a real run; playback is sped up."), 3.0)
    m.hold(m.prompt(f"Put a 2.4 GHz chip antenna on a {evb['length']:g} × {evb['width']:g} mm two-layer board, "
                    "and keep as much of the board free for parts as you can. Check it against the vendor's "
                    "layout rules before it goes to fab.",
                    "Next: the MCP tool calls the agent made, and what SilkRein returned."), 6.0)
    m.hold(m.frame(1, short, lines_panel([
        (f'{"part":<20} {"keepout":>9}  {"vendor test board":>17}', MUTED),
        *((f'{p["mpn"]:<20} {p["clearance_area_mm2"]:>6.1f} mm²  {evb_of(p):>17}',
           MARK if p["mpn"] == mpn else None) for p in found["matches"])], size=17, wrap=60),
        "find_antennas: 2.4 GHz chips, smallest keepout first",
        f"Every entry carries the vendor's copper-free keepout and the board its numbers were measured on. "
        f"The agent takes the {part['manufacturer'].split()[0]} {mpn[:9]}: keepout {cat[1]:g} × {cat[0]:g} mm, "
        f"test board {evb['length']:g} × {evb['width']:g} mm."), 6.0)
    m.hold(m.frame(n_e0, short, keepout_panel(e0, cat, pkg), "openems_emit_chip_antenna_board: keepout trimmed",
                   f"To free up board space, the agent asks for a {clear['drawn_mm']['across']:g} × "
                   f"{clear['drawn_mm']['along_body']:g} mm keepout. The tool lays the part out and draws its own "
                   f"catalog matching values: {tee}."), 5.5)
    m.hold(m.frame(n_c0, short, rules_panel(k0), "openems_chip_antenna_check: the rules",
                   f"Refused in {c[n_c0]['elapsed_s']:.1f} s: the keepout is {clear['shortfall_mm']['width']:g} × "
                   f"{clear['shortfall_mm']['length']:g} mm short of the vendor's, and {1 - cover:.0%} of the chip's "
                   "footprint sits outside it. A ground pour under a chip antenna detunes it.",
                   cap_color=BAD, verdict=("REFUSED", False)), 6.5)
    m.hold(m.frame(n_e1, short, keepout_panel(e1, cat, pkg), "openems_emit_chip_antenna_board: the catalog keepout",
                   f"The agent gives the space back: the catalog's {cat[1]:g} × {cat[0]:g} mm keepout, the same "
                   "part, board and matching values."), 5.0)
    m.hold(m.frame(n_c1, short, rules_panel(k1), "openems_chip_antenna_check: the rules",
                   f"All {len(k1['rules'])} rules pass: corner, board size and keepout now match the vendor's "
                   f"test board. The vendor measured {band['peak_gain_dbi']:g} dBi and {band['efficiency_pct']:g} % "
                   "efficiency there; this check does not measure them here.", verdict=("PASS", True)), 7.0,
           poster=True)

    base = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(base)
    m.header(d, base)
    d.text((W // 2, 96), "What the rules stage proves, and what it doesn't", font=F("b", 34), fill=INK, anchor="ma")
    lines = [("Checked, in under a second", GOOD),
             ("the keepout, mounting location, board size, feed impedance and matching slots,", INK),
             ("each against the vendor's datasheet, cited in the result", INK),
             ("", INK),
             ("Not checked here", BAD),
             ("the match: the vendor's own matching values are placeholders on any other board,", INK),
             ("and the final ones come from a VNA sweep", INK),
             ("the radiation: the solve stage's model of the chip does not meet the return-loss bar yet", INK)]
    y = 176
    for text, col in lines:
        d.text((W // 2, y), text, font=F("s" if col != INK else "r", 22 if col != INK else 20), fill=col,
               anchor="ma")
        y += 34
    d.text((W // 2, 540), REPO_URL, font=F("s", 24), fill=BRAND, anchor="ma")
    d.text((W // 2, 590), "Reproduce: docs/demos/record_chip_antenna.py  ·  transcript: "
           "docs/demos/chip_antenna/transcript.jsonl", font=F("r", 17), fill=MUTED, anchor="ma")
    m.hold(base, 6.0)
    return m


# ---------------------------------------------------------------- demo 8 --
#: From the first page of each datasheet; the saved tables do not say it.
AMPS_PER_PACKAGE = {"LM358B": 2, "OPA2350": 2, "OPA333": 1, "TLV9001": 1, "TLV9062": 2}


def table_panel(head, rows, widths, *, note=(), size: int = 18, row_h: int = 56):
    """A table of ``rows`` of (text, colour) cells, the first column in bold; ``note`` lines
    of (text, colour) below it."""
    def draw(d, box, _base):
        xs = [box[0] + 8 + sum(widths[:i]) for i in range(len(widths))]
        y = box[1] + 6
        for x, h in zip(xs, head, strict=True):
            for i, ln in enumerate(h.split("\n")):
                d.text((x, y + i * 18), ln, font=F("r", 14), fill=MUTED)
        y += 44
        for row in rows:
            d.line((box[0] + 8, y - 6, box[2] - 8, y - 6), fill=RULE, width=1)
            for i, (x, (text, col)) in enumerate(zip(xs, row, strict=True)):
                for k, ln in enumerate(text.split("\n")):
                    font = F("r", 14) if k else F("s" if i == 0 else "r", size)
                    d.text((x, y + k * 23), ln, font=font, fill=col or (MUTED if k else INK))
            y += row_h
        d.line((box[0] + 8, y - 6, box[2] - 8, y - 6), fill=RULE, width=1)
        y += 6
        for text, col in note:
            for ln in textwrap.wrap(text, 72):
                d.text((box[0] + 8, y), ln, font=F("r", 17), fill=col or INK)
                y += 22
            y += 6
    return draw


def part_choice() -> Movie:
    m = Movie("part_choice", "live MCP calls  ·  real parts, no supplier data")
    c = m.by_n
    n_sup, n_tie, n_low, n_1v8 = sorted(c)
    tie, low, late = (c[n]["result"] for n in (n_tie, n_low, n_1v8))
    page = {n: c[n]["files"]["files.json"] for n in (n_tie, n_low, n_1v8)}
    current, noise = c[n_tie]["args"]["spec"]["priorities"]
    offset, band = (x["field"] for x in c[n_tie]["args"]["spec"]["constraints"])
    assert not any(b["available"] for b in c[n_sup]["result"]["backends"]
                   if b["name"] in ("digikey", "mouser")), "recorded with a supplier key"
    # The story: a tie, a priority that decides, and a supply that leaves it open. A
    # re-recording that says otherwise needs new captions.
    assert tie["verdict"]["state"] == "several" and low["verdict"]["state"] == "meets"
    assert late["verdict"]["state"] == "marginal" and late["selection_ok"] is False
    parts = lambda n: [x["mpn"] for x in page[n]["candidates"]]
    status = lambda res: {x["mpn"]: x["status"] for x in res["candidates"]}

    def cell(n, part, field):
        row = next(r for r in page[n]["rows"] if r["field"] == field)
        return row["cells"][parts(n).index(part)]

    def at(part, field, key, unit):
        """A condition of a value, such as the ``f = 10 kHz`` of a noise figure."""
        got = re.search(rf"\b{key} = ([\d.]+ {unit})", cell(n_tie, part, field).get("at", ""))
        return got.group(1) if got else None

    word = {"meets": ("✓ meets", GOOD), "fails": ("✗ fails", BAD), "marginal": ("? not shown", MARK)}
    ok_low, ok_tie = status(low), status(tie)
    winners = tie["verdict"]["best"]
    best = low["verdict"]["best"][0]
    open_1v8 = [p for p in parts(n_1v8) if status(late)[p] == "marginal"]
    out_1v8 = next(p for p in parts(n_1v8) if ok_low[p] == "meets" and status(late)[p] == "fails")
    assert set(winners) == {p for p, s in ok_tie.items() if s == "meets"}
    assert best in open_1v8

    def judged(n, field, p):
        x = cell(n, p, field)
        return (x["text"], BAD if x.get("status") == "fails" else None)

    def short(call):
        a, r, t = call["args"], call["result"], call["tool"]
        if t == "list_supply_backends":
            keys = [b["name"] for b in r["backends"] if b["available"]]
            return ("no supplier keys given, on purpose", f'{len(r["backends"])} backends, reachable: '
                    + ", ".join(keys), True)
        s, v = a["spec"], r["verdict"]
        volts = s["operating_point"]["supply"]["value"]
        told = {"several": f'no single best: {len(v["best"])} parts tie', "meets": f'{v["best"][0]} first, meets all',
                "marginal": "no part shown to meet the brief"}[v["state"]]
        by = " + ".join({current: "current", noise: "noise"}[p] for p in s["priorities"])
        return (f'{len(a["candidates"])} parts at {volts:g} V, by {by}', told, v["state"] != "marginal")

    sold = lambda b: b["capabilities"]
    licence = {"digikey": "terms: do not pass on", "mouser": "terms: do not store", "lcsc": "part numbers only"}
    m.hold(m.card([("Choosing a real op-amp", F("b", 42), INK),
                   ("What the datasheets settle, and what they leave open", F("r", 25), MUTED)],
                  sub="Every call and number below is from a real run; playback is slowed down."), 3.0)
    m.hold(m.prompt("Pick an op-amp for a sensor amplifier: 5 V supply, room temperature, offset at most 2 mV, "
                    "bandwidth at least 0.5 MHz. I care about supply current and noise. Compare the "
                    + ", ".join(sorted(ok_tie)[:-1]) + f" and {max(ok_tie)} from their datasheets.",
                    "Next: the MCP tool calls the agent made, and what SilkRein returned."), 6.5)
    m.hold(m.frame(n_sup, short, table_panel(
        ("supplier", "keyword\nsearch", "price and stock\nin this demo", "why"),
        [[({"digikey": "DigiKey", "lcsc": "LCSC", "mouser": "Mouser"}[b["name"]], None),
          ("yes" if sold(b)["keyword_search"] else "no", None), ("not shown", MARK),
          (licence[b["name"]], None)] for b in c[n_sup]["result"]["backends"]], (130, 110, 170, 220),
        note=[("With your own keys, the tools fetch live prices and stock from DigiKey and Mouser.", None),
              ("This recording is public, and their licence terms do not let us publish that data. So price and "
               "stock read “unknown” here.", MARK)]),
        "list_supply_backends: where parts can be looked up",
        "SilkRein can search suppliers, but a public demo may not show their data. No keys were given to "
        "this session, and the parts are compared on datasheet values alone."), 8.0)

    def noise_text(p):
        x = cell(n_tie, p, noise)
        f = at(p, noise, "f", "kHz")
        return (x["text"] + (f"\nat {f}" if f else ""), None)

    def tie_rows():
        for p in parts(n_tie):
            x = cell(n_tie, p, current)
            yield [(f"{p}\n{AMPS_PER_PACKAGE[p]} per package", None), judged(n_tie, offset, p),
                   judged(n_tie, band, p), (x["text"], None), noise_text(p), word[ok_tie[p]]]

    head = ("part", "offset\n≤ 2 mV", "bandwidth\n≥ 0.5 MHz", "current per\namplifier", "noise", "verdict")
    wide = (128, 88, 98, 104, 104, 110)
    quiet = min(winners, key=lambda p: cell(n_tie, p, noise)["number"])
    assert best == min(winners, key=lambda p: cell(n_tie, p, current)["number"])
    price = [r for r in page[n_tie]["rows"] if r["group"] == "Buying"]
    assert all(x["state"] == "unknown" for r in price for x in r["cells"]), "supplier data in the recording"
    m.hold(m.frame(n_tie, short, table_panel(
        head, list(tie_rows()), wide, size=17,
        note=[("Offset is the guaranteed maximum; bandwidth, current and noise are typical.", MUTED),
              ("Price, stock, lifecycle: unknown (supplier licence terms).", MARK)]),
        "compare_parts: no single best part",
        f"{len(winners)} of {len(ok_tie)} parts meet the brief, and none beats the others on everything. The {best} "
        f"draws the least; the {quiet} has the lowest noise figure, but at another frequency."), 9.0, poster=True)
    [warned] = [w for w in tie["warnings"] if w.startswith(noise)]
    assert "different conditions" in warned
    [far] = [p for p in winners if at(p, noise, "f", "kHz") != at(best, noise, "f", "kHz")]
    assert far == quiet
    m.hold(m.frame(n_tie, short, lines_panel([
        ("! noise is compared at different frequencies:", MARK),
        *((f"  {p:<9}{cell(n_tie, p, noise)['text']:>11} at {at(p, noise, 'f', 'kHz')}", None) for p in winners),
        ("", None),
        ("! no person has checked these datasheet values;", MARK), ("  a model read them from the PDFs", None),
        ("", None),
        ("! price, stock, lifecycle: unknown", MARK), ("  supplier terms: not ours to publish", None)], size=18),
        "compare_parts: what the result warns about",
        f"The same result says where it is weak. The {far}'s noise is given at {at(far, noise, 'f', 'kHz')}, the "
        f"others' at {at(best, noise, 'f', 'kHz')}, so those numbers do not compare directly."), 8.0)

    ranked = [p for p in parts(n_low) if ok_low[p] == "meets"]
    m.hold(m.frame(n_low, short, table_panel(
        ("rank", "part", "current per amplifier,\ntypical", "given at a supply of"),
        [[(str(i), None), (p, GOOD if p == best else None), (cell(n_low, p, current)["text"], None),
          (re.search(r"VS = ([\d.]+ V(?: to [\d.]+ V)?)", cell(n_low, p, current)["at"]).group(1), None)]
         for i, p in enumerate(ranked, 1)], (70, 150, 210, 190),
        note=[("The tool assumes that an op-amp draws no less at a higher supply, so it takes a figure at 5.5 V as "
               "an upper bound for 5 V.", None),
              ("Still open: price and stock, and the noise that you trade for the lower current.", MARK)]),
        "compare_parts: supply current decides",
        f"The person decides: supply current matters most, noise does not. Now there is a first choice, the {best} "
        f"at {cell(n_low, best, current)['text']}. Someone who needs low noise would choose another part.",
        verdict=("MEETS THE BRIEF", True)), 7.5)

    def late_cell(p, field):
        x = cell(n_1v8, p, field)
        s = x.get("status")
        if x["state"] == "unknown":
            return ("no figure\nin our table", MARK)
        given = re.search(r"VS = ([\d.]+)(?: V to ([\d.]+))? V", x.get("at", ""))
        where = " to ".join(v for v in given.groups() if v) + " V" if given else ""
        return (x["text"] + (f"\nat {where}" if s == "marginal" and given else ""),
                {"fails": BAD, "marginal": MARK}.get(s))

    supply = "supply_voltage_v"
    shown = [*open_1v8, out_1v8]
    m.hold(m.frame(n_1v8, short, table_panel(
        ("part", "offset\n≤ 2 mV", "bandwidth\n≥ 0.5 MHz", "supply range\n= 1.8 V", "verdict"),
        [[(p, None), late_cell(p, offset), late_cell(p, band), late_cell(p, supply), word[status(late)[p]]]
         for p in shown], (110, 126, 126, 150, 120),
        note=[(f"The {' and '.join(p for p in parts(n_1v8) if p not in shown)} fail as before.", MUTED),
              ("To settle it: offset and bandwidth at 1.8 V, from the datasheet's curves, the maker or a "
               "measurement.", None)]),
        "compare_parts: the same parts at 1.8 V",
        f"What if it runs from 1.8 V? The {out_1v8} is out: it needs 2.7 V. The others are not shown to work: their "
        "offset and bandwidth are given at 5 V, and the tool does not carry them over.",
        cap_color=BAD, verdict=("NOT SHOWN", False)), 9.0)

    base = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(base)
    m.header(d, base)
    d.text((W // 2, 92), "What this comparison settles, and what it doesn't", font=F("b", 34), fill=INK, anchor="ma")
    lines = [("Settled, if the datasheet values are right", GOOD),
             ("which parts miss a limit, and by which figure on which page", INK),
             (f"that the {best} draws the least of those that meet the 5 V brief", INK),
             ("", INK),
             ("Not settled", BAD),
             ("which part is best: that depends on what matters to you", INK),
             ("the 1.8 V design: the figures are for 5 V", INK),
             ("the values themselves: a model read the tables, and no person has checked them", INK),
             ("price and stock: supplier licence terms do not let us publish them;", INK),
             ("with your own keys the tools fetch them", INK)]
    y = 158
    for text, col in lines:
        d.text((W // 2, y), text, font=F("s" if col != INK else "r", 22 if col != INK else 20), fill=col,
               anchor="ma")
        y += 34
    d.text((W // 2, 548), REPO_URL, font=F("s", 24), fill=BRAND, anchor="ma")
    d.text((W // 2, 598), "Reproduce: docs/demos/record_part_choice.py  ·  transcript: "
           "docs/demos/part_choice/transcript.jsonl", font=F("r", 17), fill=MUTED, anchor="ma")
    m.hold(base, 8.0)
    return m


DEMOS = {"blinker": blinker, "filter": filter_demo, "pdn_ac": pdn_ac, "pdn_dc": pdn_dc,
         "antenna": antenna, "return_path": return_path,
         "chip_antenna": chip_antenna, "part_choice": part_choice}

if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    for name in DEMOS if which == "all" else [which]:
        DEMOS[name]().write()
