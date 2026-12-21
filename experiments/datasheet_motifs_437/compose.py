"""One comparison PNG per part: the datasheet figure, the shipped sheet, the
datasheet-symbol drawing and the vendor-symbol + template drawing, stacked
and captioned. Reads ``data/results.json`` for the paths.

    python compose.py
"""
from __future__ import annotations

import json
from pathlib import Path

from common import HERE, REPO
from PIL import Image, ImageDraw

ROWS = (("figure_crop", "datasheet figure"), ("shipped", "SHIPPED sheet (fixture symbol)"),
        ("datasheet", "DATASHEET-shaped symbol + template"),
        ("vendor", "VENDOR symbol + template"))


def compose(part: str, res: dict) -> Path:
    tiles = []
    for key, caption in ROWS:
        path = res["figure_crop"] if key == "figure_crop" else res["drawings"][key].get("render")
        if not path or not (REPO / path).is_file():
            continue
        img = Image.open(REPO / path).convert("RGB")
        if key != "figure_crop":
            d = res["drawings"][key]
            caption += (f"   ERC errors {d['erc']['errors']}   netlist identical "
                        f"{d['netlist_identical']}   eyeball lex {d['score']['lex']}")
        tiles.append((caption, img))
    width = max(img.width for _, img in tiles)
    height = sum(img.height + 24 for _, img in tiles)
    sheet = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(sheet)
    y = 0
    for caption, img in tiles:
        draw.text((6, y + 5), f"{part}: {caption}", fill="black")
        sheet.paste(img, (0, y + 24))
        y += img.height + 24
    out = (REPO / res["figure_crop"]).with_name(f"{part}_comparison.png")
    sheet.save(out)
    return out


if __name__ == "__main__":
    results = json.loads((HERE / "data" / "results.json").read_text())
    for part, res in results.items():
        print(compose(part, res))
