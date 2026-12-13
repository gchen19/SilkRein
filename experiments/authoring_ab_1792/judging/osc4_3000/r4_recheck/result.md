# Round 4 re-check after the main merge (SR-3000)

Rule: `../r4/rule.md` (issuecomment-7338318931), unchanged, every clause as written.

- Measured, judged and gated tree: **0f71a496a** = merge of main e45239c31 into the branch
  (78ed8a581) + an import-sort-only commit. Base M: main **e45239c31** (with SR-3274, SR-3293,
  SR-3295, SR-3233, SR-3253, SR-3169). Detached control worktree `ctl-3000-r4recheck` at M.
- Merge: the branch's sch / sch_gd changes re-applied at `packages/silkroute-schematic`
  (the old paths are main's aliases). serialize_grid / serialize_emit (SR-3295 snap) and
  struck_label_flip (SR-3155 tier compare) are main's; the branch keeps glue_stages_place's
  `_drop_stranded_stubs`.
- Builds: both arms rebuilt, all 43 sheets, the round-4 harness unchanged (`bld.py`,
  `runset.sh`: default `build_project`, `SILKROUTE_FR_PASS_CAPS=off`, PYTHONHASHSEED unset,
  nice 8, 8 h `timeout` from each build's start, 11 jobs per arm, same box).
  `done_base.txt` / `done_head.txt` hold rc and wall per sheet.
- Unfinished / refused: base ft2232hl hit the 8 h cutoff (rc 124) again; base enc424j600
  refuses again (NET-MERGE D2_A/GND). Head finished all 43 (longest 6.1 h), no refusal.

| clause | result |
|---|---|
| 1 refusals / partition / ERC | met on all 43: no head refusal, partition ok wherever base is ok, no ERC kind base lacks (head drops base's `unconnected_wire_endpoint` on esp32c3, nrf52810, stm32g431) |
| 2 crystal `critical_attach_far` 0 | met: the only head entry is nrf52832's excluded AE1 (C10 36.7 mm from AE1) |
| 3 LETHAL / `inter_net_wire_overlap` | met: no sheet rises in either lens; `inter_net_wire_overlap` is 0 on every sheet in both arms. ft2232hl / enc424j600 (no base): head LETHAL 0 |
| 4 eyeball HARD rises on no sheet | met: no compared sheet rises. dp83848 5 -> 0 (was 5 -> 7), ksz8081 4 -> 3 (was 4 -> 9) |
| 5 HARD sums | met. Tuning (30 paired): production 171 -> 53, eyeball 255 -> 113. Fresh (11 paired): production 54 -> 7, eyeball 75 -> 14 |
| 6 goldens / train / ratchets | met: full train GREEN on WSL2 on 0f71a496a (main 1132 passed, floor 66, scaffold 250, registry 104; golden harness in main); size, lint and layer ratchets pass vs origin/main |
| 7 judge | met: head 9, tie 1, base 1 over 11 pairs, U = 1 (enc424j600): 9 > 1 + 1; 5 identical controls, 0 preferences; sign test 9 v 1, p = 0.021 two-sided. $0.40 |

Every fresh-sheet render is pixel-identical to round 4's in both arms (base and head), so the
judge saw the same 11 stimuli as round 4 and returned the same tally.

Per-kind changes, both directions: `scores_tuning.txt`, `scores_fresh.txt` (`cmp.py`);
clause checks: `clauses.py`.
