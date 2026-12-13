# RALPH LOOP — Item B1: parse name-only net refs (lvds → 0 nets) + corpus parser audit

Every iteration, FIRST read (your memory + rules):
1. `…/krt_kickoffs_2026-06-15/loops/_SHARED.md`
2. `…/krt_kickoffs_2026-06-15/02_extract_nets_parser.md` (your spec — authority)
3. `loops/LEDGER.md` row **B1**, and recent `git log` on silkroute.

Then shared setup (§1) and continue B1's iteration plan. Reproduce the bug first
(spec §Setup: `lvds_converter_dualclk_gnd.kicad_pcb` → currently 0 nets / 0 vias).
Add a **pure additive** fallback in `extract_nets` (`kicad_parser.py:904`): when no
`(net <id> "name")` table exists, synthesize stable ids from name-only `(net "name")`
refs (sort names, id=index+1, keep ""→0); make `extract_vias`/`extract_segments`/pad
resolution use the synthesized map. Then add the **whole-corpus audit** (parsed via
count == raw balanced-paren `(via` block count on every `kicad_files/*.kicad_pcb`)
wired as a test.

**Anti-goal (critical):** do NOT change behaviour for standard `(net <id> "name")`
boards — verify **byte-stable** parse on interf_u / kit / sonde first. If a board's
net form is so irregular that synthetic ids could collide / mis-net copper, STOP
and document the exact form (mis-netting is worse than dropping) — then promise.

**DONE** (spec §DONE): lvds board → `extract_nets` returns 9 named nets,
`extract_vias` returns 9 (== raw block count), `check_connected`/`check_drc` run on
it without dropping copper; new `tests/test_name_only_nets.py` pins name-only +
numeric + mixed; whole-corpus audit passes; `pytest tests/ -q` green; no regression.
→ finish flow (_SHARED §5), ledger+doc, promise.

When DONE or honest STOP is recorded per _SHARED §5/§6:
<promise>B1 LOOP COMPLETE</promise>
