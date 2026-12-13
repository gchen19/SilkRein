---
name: render-outputs
description: Where render PNGs go and how to find the latest. Mandatory convention for every render in this repo — PCB boards, schematics, footprints. Use whenever you render a board/schematic/footprint, save eyeball evidence, or go looking for prior render results.
---

# Render output convention

Renders pile up fast and become un-searchable ("which folder is the latest bq
placement?"). One layout fixes that. **Follow it for every render you write.**

## The formula

```
kicad_mcp/renders/<category>/<YYYY-MM-DD>/<label>/
```

- **`<category>`** — exactly one of:
  - `pcb` — board copper / placement / routing renders (`render_pcb`)
  - `schematic` — sch_gd eyeball renders (`render_schematic`)
  - `footprint` — land-pattern renders (`render_part` / footprint plots)
- **`<YYYY-MM-DD>`** — the date generated. This is what makes "find the latest"
  a simple sort. **Never omit it.**
- **`<label>`** — what this snapshot is (`bq25622`, `intent-vs-hpwl`,
  `keepout-fix`). Names the change, not the date (the date is the parent dir).

Example: `kicad_mcp/renders/pcb/2026-06-20/bq25622-placed/F.Cu.png`.

## Always resolve the path through the helper — don't hardcode

```python
from kicad_mcp.render_dir import category_render_dir
out = category_render_dir("pcb", "bq25622-placed")   # …/renders/pcb/2026-06-20/bq25622-placed/
render_pcb(pcb_path, out / "board.png", crop=True, per_layer=True)
```

`category_render_dir(category, label, *, date=None)` creates the dated dir on
demand and rejects unknown categories. Pass `date=` only for deterministic tests.

## The PCB review tool (use this to eyeball a board)

```
python kicad_mcp/scripts/review_board.py <board.kicad_pcb> [--label L] [--dpi 300]
python kicad_mcp/scripts/review_board.py --recipe bq25622 [--label L]   # build placed board, then render
```

It emits a cropped composite + **one PNG per copper layer** (`F.Cu` / `In*.Cu` /
`B.Cu`) + an `INDEX.md` into `renders/pcb/<date>/<label>/`. A net routed only on
top leaves `B.Cu` empty — that makes the via story explicit. DRC-clean ≠ legible
copper: **open the PNGs**, per the CLAUDE.md render-and-eyeball loop.

## Archiving (don't let it pile up again)

Old/bulk renders go into a **zipped** `archive/` under each render root, and the
unzipped originals are deleted:

```
kicad_mcp/renders/archive/renders-legacy-<date>.zip
renders/archive/renders-legacy-<date>.zip          # legacy repo-root tree
```

When the live category dirs get crowded with stale snapshots, zip the old ones
into the `archive/` zip (`zip -r -0` — store mode; PNGs don't compress) and
delete the originals. Archives are gitignored — they're local history, not
committed artifacts. To retrieve, `unzip -l` then extract what you need.

## Don't

- ❌ Write renders to the repo-root `renders/` tree — that's **legacy** (the old
  `render_dir(phase, label)` helper). New work uses `category_render_dir`.
- ❌ Omit the date subfolder, or bury the date inside the label only.
- ❌ Reuse a label across days expecting separate snapshots — different days
  already separate via the date dir; within a day, use distinct labels.
- ❌ Commit render PNGs or archive zips (all gitignored). Renders are
  reproducible; reference them by path in notes, don't check them in.
