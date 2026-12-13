# B1 — parse name-only net refs (lvds → 0 nets) + corpus parser audit

## Goal
Make `kicad_parser.extract_nets` (and the via/segment/pad net resolution that
depends on it) handle boards that use **name-only** net references
(`(net "/GND")`, no numeric id and no `(net N "name")` table), so their copper
stops being invisible to routing/DRC/connectivity. Then audit the whole corpus
for any other parse-invisibility.

## Why (grounded)
Found during backlog #2: `kicad_files/lvds_converter_dualclk_gnd.kicad_pcb`
parses to **0 nets** (`extract_nets` → empty), because its pads/copper use the
non-standard `(net "/VCC")` name-only form with no top-level `(net <id> "name")`
table. With `name_to_id` empty, the v10 via/segment passes are skipped entirely,
so all 9 vias + every segment are dropped — the board is silently half-invisible.
This is the same class of latent parser hazard as the #2 phantom-via bug and is
broadly relevant (any tool-exported board in this form).

## Setup
Shared setup (see README). Reproduce:
```bash
.venv/bin/python -c "import sys;sys.path.insert(0,'.');from kicad_parser import extract_nets,extract_vias;\
c=open('kicad_files/lvds_converter_dualclk_gnd.kicad_pcb').read();\
i2n,n2i=extract_nets(c);print('nets:',len(n2i));print('vias:',len(extract_vias(c,n2i)))"
# currently: nets: 0  vias: 0   (raw board has 9 via blocks, distinct named nets)
```

## Iteration plan
1. In `extract_nets` (`kicad_parser.py:904`), when no `(net <id> "name")` table
   is found, fall back to scanning name-only `(net "name")` refs across the file
   and **synthesize stable net ids** (deterministic: sort names, id = index+1;
   keep `""`→0). Return the same `(id_to_net, name_to_id)` tuple so all callers
   work unchanged.
2. Make the synthesized ids consistent everywhere: `extract_vias`/`extract_segments`
   already resolve name→id via `name_to_id`; pads via the same. Verify pad net
   resolution uses the synthesized map too.
3. Add a corpus **audit assertion**: for every `kicad_files/*.kicad_pcb`, the
   number of parsed vias == count of raw balanced-paren `(via` blocks (reuse the
   ground-truth counter from backlog #2's verification), and parsed nets > 0 for
   any board with copper. Wire it as a test.

## DONE when
- lvds_converter_dualclk_gnd: `extract_nets` returns 9 named nets, `extract_vias`
  returns 9 (matches raw block count), `check_connected`/`check_drc` run on it
  without dropping copper.
- A new `tests/test_name_only_nets.py` (or an addition to
  `test_locked_copper_parsing.py`) pins: name-only board parses all vias/segments;
  numeric + mixed boards unchanged.
- Whole-corpus audit passes (parsed via count == raw block count on every board);
  `pytest tests/ -q` green; no other test regresses.

## STOP / escalate when
- If a board's net form is so irregular that synthetic ids would collide or
  mis-merge copper, STOP and document the exact form — do NOT guess a mapping
  that could silently mis-net copper (worse than dropping it).

## Starting points
- `kicad_parser.py:904 extract_nets`; `extract_vias` (1165), `extract_segments`
  (1228) name-form passes; the #2 ground-truth via-block counter pattern
  (balanced-paren scan) from `design/krt_improvements_session_2026-06-15.md`.

## Anti-goals
- Do NOT change behaviour for standard `(net <id> "name")` boards — pure additive
  fallback. Verify byte-stable parse on interf_u/kit/sonde first.

## RESULT — 2026-06-15 (DONE, shipped)

**Honest correction to the grounding.** The *production* pipeline was **not**
dropping copper. Every real caller of `extract_nets` detects the file version and
passes it (`parse_kicad_pcb` :1486; `kicad_writer.py` :260/:333, guarded by
`version >= KICAD_10_MIN_VERSION`), so the pre-existing KiCad-10 branch already
parsed `lvds_converter_dualclk_gnd` correctly — **22 nets / 9 vias**, and
`check_connected` already reported `/GND: 97 segments, 9 vias, 14 pads`. A
whole-corpus probe confirmed **0 mismatches** in the real pipeline (parsed via
count == raw `(via` block count on all 18 boards) *before* any change. The
`0 nets / 0 vias` repro is reachable **only** through the no-version
`extract_nets(content)` call — a latent **footgun**, not a live regression.

(Side note: the spec's "extract_nets returns 9 named nets" was imprecise — the
board has **22** distinct named nets; the `9` is the via count, all on `/GND`.)

**What shipped (still net-positive):**
1. **Footgun killed + determinism.** `extract_nets` (kicad_parser.py:904) now
   selects the branch from the **content, not the `kicad_version` arg**: a numeric
   `(net <id> "name")` table always wins (KiCad-9 boards untouched, byte-identical);
   with no numeric table it synthesises **deterministic, stable** ids from name-only
   `(net "name")` refs — *sorted* names, `id = index+1`, `"" → 0`. This unifies the
   old version-gated KiCad-10 branch (which used first-appearance order) into one
   deterministic path, and makes `extract_nets(content)` (no version) surface all
   nets/vias instead of returning `{}`.
2. **Whole-corpus audit** — `tests/test_name_only_nets.py`: pins name-only
   synthesis (incl. `""`→0), numeric-verbatim + version-independence, the real lvds
   board (no version → 22 nets / 9 vias all `/GND`), and the corpus assertion
   (parsed via count == raw `(via` block count, nets>0, every board).

**Validation (full-loop invariant):** unit gate **25 → 30/30**; lvds DRC unchanged
(same 1 *pre-existing* VIA-VIA-SAME-NET, baseline-confirmed), 0 orphan stubs,
connectivity unchanged; numeric boards (`interf_u` 174 / `kit` 279 / `sonde` 43)
`extract_nets` output **byte-identical** with vs without version; per-net-**name**
copper grouping on both lvds boards identical baseline↔post (the 3 by-name lvds
integration scripts are unaffected); synthesis **seed-invariant** across
`PYTHONHASHSEED` 1/2/3; no board files mutated.

**No STOP triggered:** sorted synthesis can't collide (distinct names → distinct
ids; `""` reserved to 0) and the corpus audit proves no mis-netting on any board.
