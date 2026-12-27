# SilkRein logo

Artwork for **SilkRein**, the MCP server in this repo.

![Every version](silkrein-sheet.png)

## What it shows

- **LGA with gold lands:** the model. The gold tones stand for weights.
- **Crossing ratsnest:** the unrouted, chaotic output.
- **The plait:** four traces braided over and under into one S-shaped ribbon. It is the silk:
  Gleipnir, which bound Fenrir, and Nezha's red sash.
- **Matching end pads:** the controlled, connected result.

## Files

| Path | What it is |
| --- | --- |
| `silkrein_flat.py` | Draws everything in `svg/` and the sheet. Edit this, not the SVGs |
| `svg/silkrein-logo-*.svg` | The logo, for 48 px and up. Use `light` unless the background rules it out |
| `svg/silkrein-small-*.svg` | A plain S, for 32 px and below: favicons, avatars, tabs |
| `svg/silkrein-board-*.svg` | The same S with a layer change through interlaced vias in place of the plait |
| `silkrein-social-preview.png` | The banner in the main README, 1280 x 640. Also sized for GitHub's social preview |
| `social_preview.py` | Draws that banner. Needs the Inter font installed |
| `../mcpb/icon.png` | The desktop extension's icon: `rsvg-convert -w 512 -h 512 svg/silkrein-logo-light.svg` |
| `v6/` | The detailed version, built as a real KiCad board. Suited to a README header or website |
| `archive/` | Earlier flat revisions: 1 (dots), 2 (cream ribbon) and 3 (parallel traces with vias) |

Themes: `light` (cream tile), `red`, `dark`, `black`, `white`. The last two have no
background, and their gaps and via holes are real cut-outs, so they suit engraving or a
silkscreen layer.

## Rebuild

```sh
pip install shapely cairosvg pillow
python3 logo/silkrein_flat.py
python3 logo/social_preview.py
```

GitHub does not read the social preview from the repo. After changing it, upload the PNG again
under Settings > General > Social preview.

## Design rules

- Flat fills only: no gradients, shadows or opacity.
- The S keeps the v6 geometry: a 45-degree diagonal, two concentric 135-degree arcs
  and constant pitch.
- The plait stays on the straight diagonal. Braiding around the tight bends tangles.
- The logo is a picture of a board, not a layout. It shows no vias where strands pass under
  each other. The `board` version is the one meant to be laid out for real.
- The small mark is only the S. Do not add pads, gaps or a chip to it.
- Nothing may depend on colour. Check the black version after every change.

## The v6 board

`v6/silkrein-v6.kicad_pcb` is the source of `v6/silkrein-v6.svg`, in KiCad 7 format. Its DRC
report (`v6/silkrein-v6-drc.rpt`) is not empty, and is not meant to be:

- 10 unconnected items (errors): the four sash signals and six header nets that the artwork
  shows as ratsnest.
- 4 dangling tracks (warnings): the loose ends of those four signals.
- No clearance, width, annular ring, mask or silkscreen violations.

Do not route these nets to clear the report. The unrouted end is the point of the drawing.

## Open items

- The flat versions, `board` included, are drawings. Only v6 is a KiCad board that has been
  through DRC.
- Still missing from `v6/`: the board's `.kicad_pro`, `.kicad_dru` and `.meta.json`, the icon
  board, and the `silkrein.pretty` footprints. `v6/render_silkrein_v6.py` needs the
  `.meta.json`. `v6/build_silkrein_v6.py` regenerates all of them with KiCad 7's Python.
