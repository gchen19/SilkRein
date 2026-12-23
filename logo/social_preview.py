#!/usr/bin/env python3
"""Draw silkrein-social-preview.png: the README banner and GitHub social preview (1280 x 640).

Usage: python3 social_preview.py [outdir]     (default: beside this file)
Needs: cairosvg, and the Inter font installed (any other sans-serif changes the text widths)
"""
import os, sys
import cairosvg
from silkrein_flat import THEMES, mark

FONT = "Inter, Helvetica, Arial, sans-serif"
LINES = ("An MCP server that lets AI agents", "design, verify and manufacture", "real PCBs through KiCad.")
def svg():
    tile, cu, _, ink = THEMES["light"][:4]
    text = "".join(f'<text x="640" y="{366 + i*46}" font-size="33" fill="{ink}">{t}</text>' for i, t in enumerate(LINES))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 640" width="1280" height="640" font-family="{FONT}">'
            f'<rect width="1280" height="640" fill="{tile}"/><g transform="translate(-6 13) scale(6.1)">{mark("light")}</g>'
            f'<text x="634" y="296" font-size="124" font-weight="700" letter-spacing="-4" fill="{cu}">SilkRein</text>{text}</svg>')
if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__))
    cairosvg.svg2png(bytestring=svg().encode(), write_to=os.path.join(out, "silkrein-social-preview.png"))
