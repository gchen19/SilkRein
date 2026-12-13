# kicad_mcp/renders/ — categorized render tree

Current render output location. **Content is gitignored**; only the category
dirs, their `.gitkeep`, and this README are tracked. Full rules live in the
`render-outputs` skill (`.claude/skills/render-outputs/SKILL.md`).

## Convention

```
kicad_mcp/renders/<category>/<YYYY-MM-DD>/<label>/
```

- `<category>` ∈ `pcb` | `schematic` | `footprint`
- `<YYYY-MM-DD>` — date generated (makes "find the latest" a sort)
- `<label>` — what the snapshot is (`bq25622-placed`, `intent-vs-hpwl`)

Resolve via the helper, never hardcode:

```python
from kicad_mcp.render_dir import category_render_dir
out = category_render_dir("pcb", "bq25622-placed")   # …/pcb/<today>/bq25622-placed/
```

PCB eyeball tool: `python kicad_mcp/scripts/review_board.py --recipe bq25622`
(or pass a built `.kicad_pcb`) → composite + per-copper-layer PNGs + `INDEX.md`.

## archive/

Old/bulk renders are zipped into `archive/renders-legacy-<date>.zip` (store
mode) and the originals deleted. Archives are gitignored — local history only;
`unzip -l` to browse, extract what you need.

## Legacy

The repo-root `renders/` tree (old `render_dir(phase, label)` helper) is
**legacy**. New renders use the categorized tree here.
