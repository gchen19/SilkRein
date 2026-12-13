# renders/ — LEGACY render root

**New renders do not go here.** The current convention is the categorized tree
at `kicad_mcp/renders/<category>/<YYYY-MM-DD>/<label>/` — see the `render-outputs`
skill (`.claude/skills/render-outputs/SKILL.md`) and `kicad_mcp/renders/README.md`.

This directory was the original repo-root scratchpad (the old
`render_dir(phase, label)` helper still resolves here, kept only for existing
schematic-audit test callers). Its historical contents were archived into
`archive/renders-legacy-2026-06-20.zip` (gitignored, local only) and removed.
Contents are gitignored; only this README + `.gitkeep` are tracked.

To browse the archive: `unzip -l renders/archive/renders-legacy-2026-06-20.zip`.
