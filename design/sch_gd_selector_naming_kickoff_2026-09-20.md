# sch_gd selector / naming lane — kickoff, 2026-09-20

Where the SR-1548 adoption arc stands after SR-1554 (baseline), SR-1548 step 2 (the flip,
measured), SR-1662 (the eclipse half, declined) and SR-1661 (the name lens). **Nothing in
this lane is on by default**: `SELECTOR_INK_RULER` and `SELECTOR_TEXT_ECLIPSE` are both
`False`, so `main`'s emission is unchanged by all of it.

Everything below was measured; each claim names the script that produced it. Re-check
before acting — four agents are working adjacent code right now (§5).

---

## 0. State, 2026-09-20

| issue | state | what it is |
|---|---|---|
| SR-1555 | OPEN epic | VLM-in-the-loop: calibrate → adopt → steer |
| SR-1553, SR-1554, SR-1559, SR-1547, SR-1552, SR-1560, SR-1571, SR-1596, SR-1662 | CLOSED | the calibration tier and its rule fixes |
| **SR-1548** | OPEN `priority:high` | adopt the ink ruler in the selector — **blocked**, see §2 |
| **SR-1661** | OPEN `priority:high` | naming: lens landed, acceptance not met |
| **SR-1698** | OPEN | the floor rescue can drop every label — **the next step** |
| SR-1626, SR-1605, SR-1625 | OPEN | blind spots + the broken tps56a37 hand reference |
| SR-126 | OPEN | the HARD-only legibility guard, last in the order |
| SR-1572, SR-1594 | OPEN `known-red`, claims EXPIRED | reds that pre-date this lane |
| SR-1640 | OPEN epic | **"why the output is still miserable" — reframes this lane, §6** |

Merged from here: PR SR-1627 (baseline + ledger), SR-1660 (switch + flip measured),
SR-1701 (name lens). Records: `design/sch_gd_1548_vlm_baseline_2026-09-14.md`,
`design/sch_gd_1548_flip_measured_2026-09-19.md`,
`design/sch_gd_1661_name_lens_2026-09-20.md`.

---

## 1. The three findings that constrain everything after this

1. **The selector's frame is not the artifact's, and the difference vetoes good
   picks.** Under the ink ruler, `port_labels` is refused on a
   `wire_over_power_glyph` LETHAL + a same-net `label_over_label` HARD + an overlay
   short that exist ONLY in the sweep's candidate frame — a crossing stub the final
   emit's `relocate_crossing_stubs` removes — while both combos' final emits are
   identical (`probe_1661_why.py --fixture i2c_bidir_ports --ruler ink`). Lethal/HARD
   are never declinable, so the selector's only legal answer was to drop the name.
2. **Nothing prices a net's NAME.** Not the lever guard (fixed for one lever by
   SR-1661's lens), not the floor rescue (SR-1698, open), not the objective. A lex counts
   defects; deleting a label removes defects; so "stop naming nets" is an improvement
   everywhere a lex decides. Measured: 9 names lost over 7 movers
   (`probe_1661_names.py`), lm2662 shipping **zero** labels under the rescue.
3. **Half a ruler moves picks into the other half's blind spot** (SR-1662, PR SR-1689).
   The eclipse half alone moves tps56a37 into a `power_glyph_on_label` the ink half
   would have priced, and both judges prefer the old sheet. Detectors cannot be
   adopted one at a time — and a detector that moves none of the fixtures ANOTHER
   detector moves is not thereby quiet (that sampling error is mine, from SR-1548 step 2).

---

## 2. The critical path

```
SR-1698  rescue names ──► SR-1661 acceptance ──► SR-1548 ink half ──► SR-126 guard
       (next)            (tps7h4012's 2)      (+ adjudication)   (HARD-only)
```

### Step A — SR-1698: give the floor rescue a naming term (**start here**)

The rescue is selection's last word: whatever the lever fold protects, the rescue can
undo. On lm2662 it falls back to `{}` and ships a sheet with no labels at all.

- The metric already exists: `_dropped_port_nets(res, circuit)`
  (`layer3_judgment/detectors.py`), the same one SR-1661's lens uses.
- Decide the precedence deliberately, in SR-1661's shape: a recovered name may cost
  soft/cosmetic, never a *shipped* lethal/HARD. "Re-frame, don't relax" is the idiom
  the three existing lenses (SR-734, SR-954, SR-1661) all use.
- ⚠ **Measure first**: the rescue is the path that clears real lethal/HARD floors, so
  a naming term that blocks it will strand fixtures the floor exists to rescue. Probe
  how often the rescue's winner drops a name at all before writing the rule.
- Acceptance: `probe_1661_names.py --rows <lens rows>` reports **0** names lost across
  SR-1548's seven movers, lm2662 included (today: 5).

### Step B — SR-1661's remainder: tps7h4012 still loses LDOCAP and RT

Not diagnosed. Run `probe_1661_why.py --fixture tps7h4012 --ruler ink` (≈19 min) and
read which step refuses: a second phantom, a genuinely worse artifact, or the rescue
again (in which case step A covers it).

### Step C — SR-1548's ink half, re-measured

Only once names survive. Re-run the 20-fixture probe, then adjudicate every moved pick
blind (`adjudicate_1548_movers.py`, two judges, second mirrored). The bar from the
baseline: the judges' pick-vs-`{}` preference must not fall below **0.731**, and no row
may flip to `{}` at confidence ≥ medium without an adjudication note. The last run was
3 new / 2 old / 2 contested — not good enough to ship.

### Step D — SR-126, last

The HARD-only legibility guard lands **on top of** an adopted ruler, per the epic.

---

## 3. The tools, and what each answers

| script | question |
|---|---|
| `probe_1548_flip.py --fixture F --arm full\|ink\|eclipse\|overlay` | does the pick move, and which detector moves it |
| `probe_1661_names.py --rows R.jsonl` | which net NAMES a pick loses (`_dropped_port_nets`) |
| `probe_1661_why.py --fixture F --ruler ink` | which acceptance step says no, with both arms' numbers and the candidate-frame KINDS |
| `adjudicate_1548_movers.py sheet\|judge\|report` | do two blind judges prefer the new pick |
| `audit_selector_vlm.py sheet --prev tests/goldens/audit_selector_vlm/baseline.jsonl` | corpus-wide preference vs the 09-14 baseline; carries judgments for unchanged sheets |

The baseline ledger carries forward: on 09-19 a fresh `sheet --prev` run reused
**113 of 113** judgments, so only picks that actually move need a judge.

---

## 4. Costs, measured — plan around these

| | |
|---|---|
| tps59124 selection | **2 h 17 m** (and its pick did not move) |
| mcu_decoupling_congestion selection | **2 h 01 m** |
| tps7h4012 selection | 19 m |
| everything else in the 20-set | seconds to 4 min |
| full 101-fixture selection sweep | ~a day of box time ⇒ **nightly, not interactive** |
| corpus emit+render for the audit | ~21 min cold, seconds warm (emits and panels cache) |
| gate train `fast` | 21 min on the Windows box, ~45 min local |

**The local gate-train flock is frequently held for hours** by another agent's `full`
train (SR-1484). The `gate-train-windows` skill is the way around it and it works: SR-1661's
train ran GREEN there in 21 min while the local lock was held. Say where a train ran.

---

## 5. Who is next to you right now (check before you start)

| lane | why it touches this one |
|---|---|
| **SR-1692** (claimed, alive) | the ship-frame LETHAL floor only compares against `{}`. Same seam as SR-1661's lens — both are "judge the artifact, not the candidate frame". Coordinate rather than both editing `Lever.accept` / the floor. |
| **SR-1699** (claimed, alive) | argues the junction-free `inter_net_wire_crossing` LETHAL is **inverted** — 45 % of the hand references' LETHALs. If that lands, some phantoms this lane measured stop being lethal at all, and SR-1548's numbers move. |
| **PR SR-1654** (SR-1634) | adds a wire-quality term to the selection objective, default OFF, explicitly deferring to SR-1548 for pricing. The naming term from step A belongs in the same conversation. |
| **SR-1663** | the new size ratchet: an oversized module may not grow (+20 lines). `registry.py` is already over. Put new logic in a sibling module — `name_lens.py` is the worked example. |

---

## 6. ⚠ Read SR-1640 before committing to this path

SR-1640 ("why the output is still miserable") argues the picture cannot improve by lever
selection at all: the objective, the router, the placement model and the symbol catalog
are the causes, and three months of overlap-rule tuning did not touch them. Its own
number: the 101 recorded goldens re-emitted under today's ruler score
**16 lethal / 41 hard / 494 soft / 541 cosmetic**.

That is a claim about THIS lane's ceiling, and it is plausible. Two honest readings:

- the naming work (steps A–B) is worth doing either way — a sheet that does not name
  its nets is unreadable no matter how well it is routed, and the term is small;
- the ink adoption (step C) may be optimising a ruler whose blind spots are not what
  makes the output bad. If SR-1640's diagnosis holds, step C should wait behind its
  router/objective work rather than lead.

Decide that explicitly at the top of the session rather than inheriting the order.

---

## 7. Traps this arc has already paid for

1. **A swallowed `NameError` changes emission.** sch_gd's in-pipeline scorer calls sit
   inside broad `except Exception`; a missing import silently changed 16 emit goldens
   and read exactly like a real regression. Import-check a scorer edit before running a
   45-minute suite; control on clean `main`, then bisect **per file**.
2. **Control every red on clean `main` first.** Three of SR-1660's CI failures were
   pre-existing (SR-1632) and cost a control run to prove.
3. **A test double must give `cand` and `chosen` DIFFERENT combos**, or the
   final-frame stubs compare an arm with itself and the test passes vacuously.
4. **"Does not close #N" still closes #N.** GitHub parses the keyword anywhere in a PR
   body. Write `Refs #N`, and check the issue state after merging.
5. **Don't call a detector quiet from a sample another detector selected** (§1.3).
6. A lens that re-frames only some of the dimensions one phantom trips never opens.

---

## 8. First hour

```bash
cd kicad_mcp
gh issue view 1698 --json body | head -40
python scripts/probe_1661_why.py --fixture lm2662 --ruler ink      # the rescue in the act
python scripts/probe_1661_names.py --rows design/sch_gd_1661_2026-09-20/probe_lens.jsonl
python .github/claim.py claim 1698 --ttl 600
```
