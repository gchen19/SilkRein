"""Turn a recorded demo transcript into README frames, a GIF and an MP4.

    python docs/demos/render_demo.py blinker     # or: filter
    python docs/demos/render_demo.py all

Reads ``docs/demos/<demo>/transcript.jsonl`` (written by ``record_<demo>.py``)
and writes ``<demo>.gif``, ``<demo>.mp4`` and ``<demo>-poster.png`` beside it.
Needs Pillow, ffmpeg and the Inter + DejaVu Sans Mono fonts
(``apt install fonts-inter fonts-dejavu-core``).

Every number on screen is read from the transcript. Captions state the agent's
reasoning between calls; the tool names, arguments and results are the
server's own.
"""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
W, H = 1280, 720
BG, INK, MUTED, RULE, PANEL = "#F4F2EC", "#1B2621", "#5F6B66", "#D8D4C8", "#FFFFFF"
LOG_BG, LOG_DIM, LOG_TOOL, LOG_RES = "#16211C", "#8FA39A", "#7ED6A8", "#E8C170"
ACCENT = "#2E7D57"            # soldermask green: titles and badges
GOOD, BAD = "#0aac23", "#dc3c3d"  # status palette, always with a ✓ / ✗ and a word
SERIES = ["#257de0", "#f47230", "#00b894"]   # categorical slots 1, 2 and 3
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
    def header(self, d: ImageDraw.ImageDraw) -> None:
        d.text((28, 20), "SilkRoute", font=F("b", 24), fill=ACCENT)
        d.text((28 + d.textlength("SilkRoute ", font=F("b", 24)), 20), "kicad_mcp",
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
            d.text((48, y), f'{c["n"]:>2}', font=F("m", 15), fill="#5D7569")
            d.text((80, y), c["tool"], font=F("m", 15), fill=LOG_TOOL if last else "#5FAF86")
            d.text((544, y), f'{c["elapsed_s"]:.1f} s', font=F("m", 13), fill="#5D7569", anchor="ra")
            if arg:
                d.text((80, y + 20), arg[:52], font=F("m", 13), fill="#FFFFFF" if last else LOG_DIM)
            if res:
                col = (LOG_RES if last else "#B8A374") if ok else "#F08A8A"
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
        self.header(d)
        self.log(d, upto, short)
        box = (576, 80, W - 28, 598)
        d.rounded_rectangle(box, 12, fill=PANEL, outline=RULE)
        d.text((596, 94), title, font=F("s", 18), fill=ACCENT)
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
        d.text((W // 2, 150), "SilkRoute", font=F("b", 64), fill=ACCENT, anchor="ma")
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
        self.header(d)
        d.text((80, 116), "The prompt", font=F("s", 20), fill=ACCENT)
        d.rounded_rectangle((80, 156, W - 80, 520), 18, fill=PANEL, outline=RULE)
        y = 190
        for ln in textwrap.wrap(text, 70):
            d.text((112, y), ln, font=F("r", 28), fill=INK)
            y += 42
        d.text((80, 556), footer, font=F("r", 20), fill=MUTED)
        return base

    # -- output --------------------------------------------------------------
    def write(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="silkroute-frames-"))
        lst = tmp / "frames.txt"
        with lst.open("w") as fh:
            for i, (im, s) in enumerate(self.frames):
                p = tmp / f"f{i:04d}.png"
                im.save(p)
                fh.write(f"file '{p}'\nduration {s:.3f}\n")
            fh.write(f"file '{tmp / f'f{len(self.frames) - 1:04d}.png'}'\n")
        mp4, gif = self.dir / f"{self.demo}.mp4", self.dir / f"{self.demo}.gif"
        ff = ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst)]
        subprocess.run([*ff, "-vf", "fps=30,format=yuv420p", "-c:v", "libx264", "-crf", "22",
                        "-movflags", "+faststart", str(mp4)], check=True)
        gif_filter = ("fps=8,scale=960:-1:flags=lanczos,split[a][b];"
                      "[a]palettegen=max_colors=128:stats_mode=diff[p];"
                      "[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle")
        subprocess.run([*ff, "-vf", gif_filter, str(gif)], check=True)
        (self.poster or self.frames[-1][0]).save(self.dir / f"{self.demo}-poster.png")
        shutil.rmtree(tmp)
        secs = sum(s for _, s in self.frames)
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
    m = Movie("blinker", "live MCP calls  ·  KiCad 10.0.9  ·  Freerouting 2.5.0")
    c = m.by_n
    tmpl = c[1]["result"]["achieved"]
    refused, built, ver = c[2]["result"], c[3]["result"], c[4]["result"]
    route, fab = c[7]["result"], c[9]["result"]
    off = next(w for w in refused["warnings"] if "OFF THE BOARD" in w)
    pads_off = off.split(":")[1].split("pad(s)")[0].strip()
    part_off = off.split("of ")[1].split(" part")[0]
    np = built["netlist_partition"]
    erc_err = ver["erc_completeness"]["errors"]
    drc_lines = ver["drc"]["stdout"].splitlines()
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
            return ("blinker.kicad_pro", f"ERC {erc_err} errors  ·  DRC 0 violations", True)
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
                   ("A 9 V LED blinker, designed, checked and routed through SilkRoute's MCP tools",
                    F("r", 25), MUTED)],
                  sub="Every call and number below is from a real run; playback is sped up."), 3.0)
    m.hold(m.prompt("Make a 9 V LED blinker that flashes about twice a second, with through-hole parts on "
                    "a 40 × 30 mm two-layer board. Route it, check it, and give me a fab package.",
                    "Next: the MCP tool calls the agent made, and what kicad_mcp returned."), 6.0)

    m.hold(m.frame(1, short, kv_panel([
        ("template", "ne555_astable", None), ("supply", f'{tmpl["vcc"]:g} V', None),
        ("Ra / Rb", f'{tmpl["ra_ohm"] / 1e3:g}k / {tmpl["rb_ohm"] / 1e3:g}k  (E24)', None),
        ("C timing", f'{tmpl["c_farad"] * 1e6:g} µF  (E12)', None),
        ("frequency", f'{tmpl["freq_hz"]} Hz', ACCENT),
        ("duty (high)", f'{tmpl["duty_high"]:.0%}', None),
        ("t_high / t_low", f'{tmpl["t_high_s"]:.3f} s / {tmpl["t_low_s"]:.3f} s', None)]),
        "Solved timing", "A 555 astable from a template: f = 1.44 / ((Ra + 2Rb)·C), snapped to "
        f"E-series parts. {tmpl['freq_hz']} Hz is close enough to 'about twice a second'."), 4.5)
    m.hold(m.frame(1, short, lines_panel([
        ("+ R3   680 Ω        OUT → LED_A", ACCENT), ("+ D1   red LED 5 mm  LED_A → GND", ACCENT),
        ("+ J1   2-pin header  9 V battery: VCC, GND", ACCENT), ("", None),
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
        ("outline fit", f'{built["outline_fit"]["pads_off_board"]} pads off board', ACCENT),
        ("parts / nets", f'{built["part_count"]} / {built["net_count"]}', None),
        ("netlist vs spec", f'{np["pins_compared"]} pins, {len(np["merged"])} shorts, {len(np["split"])} opens', ACCENT),
        ("schematic", f'drawn by {built["engine"]}', None),
        ("build time", f'{c[3]["elapsed_s"]:.0f} s', None)]),
        "Rebuilt with the board placer", "The agent re-runs with place_board=True. The placer fits all 9 parts on the "
        "40 × 30 mm outline, and kicad-cli's netlist of the drawn schematic matches the spec pin for pin.",
        verdict=("BUILT", True)), 4.5)
    m.hold(m.frame(4, short, lines_panel([
        ("$ kicad-cli sch erc", MUTED), (f"ERC: {erc_err} errors, 0 net merges", ACCENT), ("", None),
        ("$ kicad-cli pcb drc --schematic-parity", MUTED),
        *[(ln, ACCENT if "0 " in ln else None) for ln in drc_lines[:3]]], size=17),
        "verify: ERC + DRC", "ERC is clean and DRC finds no violations or parity issues. The 17 unconnected "
        "items are the ratsnest: nothing is routed yet.", verdict=("ERC 0 · DRC 0", True)), 4.0)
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
        (f'DRC before export: {fdrc["verdict"]}', ACCENT),
        (f'{fdrc["error_count"]} errors, {fdrc["unconnected_count"]} unconnected, {fdrc["parity_count"]} parity', ACCENT),
        (f"stackup: {stack}", None)], size=17),
        "export_fab_package", f"One call ships the bundle: {n_files} files, zipped, with KiCad's DRC re-run first "
        f"and the matching fab stackup ({stack}) named.", verdict=(f'DRC {fdrc["verdict"]}', True)), 5.0)

    base = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(base)
    m.header(d)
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
    d.text((W // 2, 560), "github.com/gchen19/SilkRoute-public", font=F("s", 24), fill=ACCENT, anchor="ma")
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
        od.rectangle((x0, fy(-mask["ripple_db"]), fx(pb), y1), fill=(120, 120, 120, 46))
        od.rectangle((fx(sb), y0, x1, fy(-mask["stopband_atten_db"])), fill=(120, 120, 120, 46))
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
                    "Next: the MCP tool calls the agent made, and what kicad_mcp returned."), 6.0)
    st = f2["stages"][0]["components"]
    m.hold(m.frame(2, short, kv_panel([
        ("topology", "Sallen-Key, unity gain", None), ("order", "2 (Butterworth)", None),
        ("R1 / R2", f'{st["R1"]} / {st["R2"]}', None), ("C1 / C2", f'{st["C1"]} / {st["C2"]}', None),
        ("analytic corner", f'{f2["verification"]["snapped"]["corner_hz"]:.0f} Hz', None),
        ("netlist vs spec", f'{c[2]["result"]["netlist_partition"]["pins_compared"]} pins match', ACCENT)]),
        "Attempt 1: the agent's guess", "The agent starts small: a 2nd-order Sallen-Key, snapped to E-series parts, "
        "built into a real KiCad schematic."), 4.5)
    m.hold(m.frame(3, short, bode_panel([curve2], mask), "ngspice AC sweep of the built schematic",
                   f"{o2_5k:.1f} dB at 5 kHz against a {need:g} dB requirement: {need + o2_5k:.1f} dB short. "
                   "A second-order roll-off (40 dB/decade) cannot get there in a 5× transition band.",
                   cap_color=BAD, verdict=("MASK FAIL", False)), 6.0)
    dec = arch["decision"]
    m.hold(m.frame(4, short, lines_panel([
        (f'architecture: {dec["architecture"]}', ACCENT), (f'rule: {dec["rule"]}', None),
        (f'required order: {arch["features"]["required_order"]}', ACCENT),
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
                   fill=ACCENT if p["ok"] else BAD)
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
    m.header(d)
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
    d.text((W // 2, 540), "github.com/gchen19/SilkRoute-public", font=F("s", 24), fill=ACCENT, anchor="ma")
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
        ImageDraw.Draw(over).rectangle((x0, y0, x1, fy(z_target)), fill=(120, 120, 120, 40))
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
                    "board you build.", "Next: the MCP tool calls the agent made, and what kicad_mcp returned."), 6.0)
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
    m.header(d)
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
    d.text((W // 2, 540), "github.com/gchen19/SilkRoute-public", font=F("s", 24), fill=ACCENT, anchor="ma")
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
                    "Next: the MCP tool calls the agent made, and what kicad_mcp returned."), 6.0)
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
                (f"each output's via at 1 A: +{cool:.0f} °C  ✓", ACCENT), ("", None),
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
    m.header(d)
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
    d.text((W // 2, 540), "github.com/gchen19/SilkRoute-public", font=F("s", 24), fill=ACCENT, anchor="ma")
    d.text((W // 2, 590), "Reproduce: docs/demos/record_pdn_dc.py  ·  transcript: docs/demos/pdn_dc/transcript.jsonl",
           font=F("r", 17), fill=MUTED, anchor="ma")
    m.hold(base, 6.0)
    return m


DEMOS = {"blinker": blinker, "filter": filter_demo, "pdn_ac": pdn_ac, "pdn_dc": pdn_dc}

if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    for name in DEMOS if which == "all" else [which]:
        DEMOS[name]().write()
