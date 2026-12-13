# sch_gd legibility floor sweep — next-session handoff (2026-07-03)

> **UPDATE 2026-07-04 (eyeball close-out):** the recommendation-#1 eyeball caught a gate-blindness
> bug in the SR-79 host-nudge lever — 2 of 3 enrolled fixtures (adp5052, tps61088) were trading a HARD
> pierce for a LETHAL `wire_over_power_glyph` that the `tier_lex`-over-`LEGIBILITY_KINDS` gate could
> not see. Fixed by gating on the FULL boundary lex; re-baselined. **Honest floor is 57, not 55.**
> See `sch_gd_host_nudge_fulllex_gate_2026-07-04.md`. Numbers below marked 55 are pre-fix.

Supersedes `sch_gd_floor_sweep_next_session_2026-07-02.md` (its "not pushed / gate train not run"
lines are historical — all pushed since). Branch `greenfield-sch-motifs`, **HEAD `914c3453`,
0 unpushed, tree clean, corpus legibility floor = 55** (356→55 over the sweep). Issue SR-102.

## What landed (this + prior session), all PUSHED

- `aa0052c9` L4 caption/title Reference foreign-body escape (max38641, 76→75).
- `adfcd23f`+`1a58f356` **L1-soft**: hide QFN16 synthetic pin names (four_sided_chip 16 pin-text
  piles → 0, 75→59). `1a58f356` fixed a bug — the original commit staged ONLY spec.json (a bad
  batched `git add` pathspec silently dropped the golden + baseline; ⚠verify `git status` staged-set
  before commit).
- `4c8d9998`+`914c3453` **SR-79 host-part nudge** (59→55): `_nudge_pierced_hosts` in `glue._run_once`,
  combo-gated `host_nudge` (default OFF, kept OUT of `selection.py` `_DEFAULT`/`_AUTO_LEVER_CANDIDATES`
  so goldens are byte-identical for free). Nudge the small-passive HOST whose power glyph is pierced
  by a routed FOREIGN wire so host+glyph slide off it; final-frame-scored per candidate (deepcopy +
  serialize_to_file + diagnose); accept iff pierce↓ AND `legibility_floor.tier_lex` no-rise AND
  **netlist preserved** (the netlist gate was added in `914c3453` after tps59124's nudge silently
  broke connectivity — a re-stretched wire bonded a foreign net; the pierce+tier gate missed it).
  Enrolled winners: adp5052 4→2, lt3045 2→1, tps61088 3→2. Own-stub pierces are translation-invariant
  → skipped. Doc `design/sch_gd_host_nudge_79_2026-07-03.md`.
- 3 documented NEGATIVE results (design/*): re-score annotation escape (frame mismatch), glyph-relocation
  + wire-bump pierce levers (congestion). Don't re-attempt without the noted fixes.

## Current floor = 55 (19 golden-LOCKED, 36 byte-safely reachable)

| kind | total | golden-locked | reachable | tier |
|------|------:|-----:|-----:|------|
| wire_through_own_power_body | 38 | 18 | 20 | hard |
| annotation_over_foreign_body | 4 | 0 | 4 | hard |
| label_over_annotation | 4 | 0 | 4 | hard |
| dense_anchor_cluster | 3 | 0 | 3 | hard |
| wire_over_pin_stub | 3 | 0 | 3 | **LETHAL** |
| inter_net_wire_crossing | 2 | 0 | 2 | **LETHAL** |
| label_over_pin_text | 1 | 1 | 0 | soft |

## RECOMMENDED NEXT (priority order)

1. **Validate + merge (highest value, low effort).** NONE of the L1-soft/SR-79 commits went through
   the full `scripts/sch_gd_gate_train.sh` or a corpus-wide floor gate — they were validated
   per-fixture under heavy box contention. Run the gate train + `test_legibility_floor.py` on a quiet
   box (`cat /proc/loadavg` ≲6-8; ⚠it runs 100% pre-existing RED from unprovisioned vendor libs +
   `.canon.sch`-absent corpus fixtures — the 17 committed goldens must PASS). **Eyeball-render** the 3
   enrolled SR-79 fixtures (`python kicad_mcp/scripts/... corpus_render`, or category_render_dir) to
   confirm the nudges look right, not just score right. Then consider **merging the branch** —
   everything is combo-gated/default-OFF, so it's merge-safe.
2. **Final-frame re-score caption escape** — the ONLY clearly-tractable remaining draining lever
   (the 8 non-golden caption defects: annotation_over_foreign_body 4 + label_over_annotation 4).
   ~0-2 net (capped by an annotation↔label trade). Design in `design/sch_gd_L4_caption_title_2026-07-01.md`
   §"final-frame re-score": deepcopy geometry + serialize_to_file config + diagnose per candidate,
   combo-gated. Medium build, marginal payoff.
3. **Research-grade / defer:** the 20 non-golden pierces SR-79 can't reach (own-stub → needs a
   combined host-move + stub-reface; lethal-blocked fixtures tps546c25/tps7h4012/tps546c23 → clear
   the lethal FIRST to unblock SR-79; boxed multi-rail IC hosts). The 5 LETHALs are the hard tail of
   L2/L3 (placement-bound). The 18 golden-locked pierces can't be touched byte-safely.

## Verdict
The sweep is at ~85% drained with steep diminishing returns. My recommendation is
**validate → eyeball → merge**, treating the sweep as effectively complete at 55, rather than
chasing byte-locked/placement-bound defects. If one more lever is wanted, it's #2 (caption escape).

## Small SR-79 follow-ups (optional, quiet box)
- tps59124: does a NETLIST-SAFE gated nudge exist? (its obvious one broke connectivity → gate
  rejected it; there may be a safe alternative direction the gate would accept = +1.)
- Re-confirm tps65263 is a genuine net-zero trade (excluded).

## Gotchas (carried forward)
- `pkill/pgrep -f <pat>` SELF-MATCHES the launching shell (its cmdline contains the pattern) →
  SIGTERM (exit 144). Kill by PID or use `pgrep -x <procname>`.
- `git add` is non-atomic AND a bad pathspec can leave other files unstaged — always `git status`
  the staged set before commit (this bit `adfcd23f`).
- Score the FINAL frame (serialize_to_file: destack+relocate+center), NOT `_run_once` intermediate
  geometry — they diverge and goldens churn.
- Validate `legibility_floor.tier_lex` over LEGIBILITY_KINDS, NOT the full `boundary_score.lex_tuple`.
- A geometry-move lever's pierce/tier gate does NOT imply netlist preservation — gate netlist
  explicitly (tps59124 lesson).
- Box heavily contended by parallel sessions much of 2026-07-02/03; single-fixture emits survive,
  corpus sweeps/gate trains die — run them in quiet windows.
