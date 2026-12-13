# sch_gd SR-1661 — a net's only name vs the ink ruler: what actually vetoes the label (2026-09-20)

SR-1548 step 2 found the selector dropping `port_labels` from 5 of 7 moved picks under
the adopted ink ruler, and read it as "a label is text, text is ink, so naming costs".
**That reading is wrong, and this is what the veto really is.** Also: the fix that
follows from the real mechanism recovers most of the names, and surfaces a second,
deeper gap it does not fix.

Nothing ships on by default: everything here is inert until `SELECTOR_INK_RULER`
(SR-1548) goes on, which it does not.

## 1. Measured, not judged: the names really are lost

`scripts/probe_1661_names.py` asks the selector's own metric — `_dropped_port_nets`,
the external-interface nets a build emitted no label for — instead of asking a judge.
Over SR-1548's seven movers, ink ruler ON, no lens:

| fixture | names the ink pick loses | labels off → on |
|---|---|---|
| tps7h4012 | COMP, LDOCAP, RT, SS_TR, VIN | 18 → 13 |
| max38641 | SW | 10 → 8 |
| i2c_bidir_ports | SCL | 5 → 4 |
| same_net_doubled_wire | A | 2 → 1 |
| mcu_decoupling_congestion | IO3 | 8 → 6 |
| lm2662, regulator_with_fb_and_indicator | — | — |

**5 of 7 movers, 9 net names.** The blind judge's "loses the SCL net label" on
i2c_bidir_ports (SR-1548) was not an artefact of one render.

## 2. The veto is a PHANTOM, not the label's ink

`scripts/probe_1661_why.py` traces the lever's accept path and prints both arms'
numbers on every guarded dimension. On `i2c_bidir_ports`, ink ON:

```
port_labels   decline   improvement=True  guard=False
   dims (chosen, cand): lethal [0,1]  hard [0,1]  soft [0,0]  cosmetic [5,5]
                        overlay [0,1]  xnet [0,0]  crossing [0,0]
   dropped chosen=['SCL']  cand=[]
   cand kinds: LETHAL wire_over_power_glyph  wire '' across '+3V3'
               HARD   label_over_label       'SDA' overprints 'SDA' (same net, 61%)
   FINAL lex  chosen=(0,3,1,5)   cand=(0,3,1,5)
```

The candidate that recovers SCL is refused on **lethal + HARD + overlay**, and the
**final emits of the two combos are identical**. The defects are in the sweep's
candidate frame only — a crossing stub that the final emit's `relocate_crossing_stubs`
removes (SR-628's frame split). Lethal/HARD are never declinable, so the selector's only
way to satisfy the guard is to drop the name.

`same_net_doubled_wire` is the same shape and sharper: same `wire_over_power_glyph`
phantom, and the declined candidate's final frame is **strictly better** (cosmetic
2 → 1). So the name was traded away for a defect that never ships, to get a sheet that
is worse.

⚠ This is NOT the SR-1536 "unknown net is not a different net" case — that guard is
already in the rule, and these wires are genuinely coloured foreign in the candidate
frame. It is a FRAME defect, not a detector defect.

## 3. The fix: the name lens

`GuardPolicy.lethal_final_frame` (opt-in, declared on `port_labels` only). When a
declined candidate **recovers a net's only name** and the case against it is exactly
the dimensions the phantom trips, those dimensions are re-judged on the FINAL emits of
both combos — the SR-734/SR-954 lens one tier up:

* tiers are **re-framed, not relaxed**: the artifact must hold on (lethal, HARD, soft)
  and on the final overlay, and an unmeasurable frame keeps the incumbent;
* all three dimensions together, because one phantom trips all three — a lens that
  re-framed only lethal+HARD never opened (measured on i2c_bidir_ports);
* `_override_holds` gains `lethal=`/`hard=` switches with **exactly one caller**,
  pinned by an AST test;
* gated on `SELECTOR_INK_RULER`, so under today's pinned ruler the branch never runs
  and no pick can move (`test_name_lens_1661` pins that; emit goldens confirm).

## 4. What the lens buys — and what it costs

Re-probed, ink ON, lens ON, all 7 movers:

| fixture | without lens | with lens |
|---|---|---|
| i2c_bidir_ports | loses SCL | **keeps every name** (pick `{align_decaps, pin_anchor, port_labels}`) |
| same_net_doubled_wire | loses A, ruler lex (0,0,1,5) | **keeps A**, back to the recorded pick's (0,0,1,4) |
| max38641 | loses SW | **keeps SW** |
| mcu_decoupling_congestion | loses IO3 | **keeps IO3** (back to the recorded pick) |
| tps7h4012 | loses 5 names | loses 2 (LDOCAP, RT) |
| regulator_with_fb_and_indicator | — | — |
| **lm2662** | — | **loses 3 (N_CAPM, N_CAPP, VOUT); 7 labels → 0** |

Net on the measured set: **9 names lost → 5**. Four fixtures fully recovered
(i2c_bidir_ports, same_net_doubled_wire, max38641, mcu_decoupling_congestion),
tps7h4012 improved 5 → 2, and one fixture newly broken.

### The lm2662 regression is a SECOND naming gap, one level up

Its trace shows the lens working correctly — one candidate refused because its
artifact was worse, another accepted. The empty pick comes from the **floor rescue**
afterwards, which falls back to `{}` and ships a sheet with **no labels at all**. The
rescue compares diag lex tuples, and a lex has no term for a name either, so "drop
every label" reads as an improvement there exactly as it did in the lever guard.

Fixing the guard does not fix the rescue. That is the remaining half of SR-1661 and it
needs its own measurement pass.

## 5. Where this leaves SR-1548

The ink half still cannot land: names are better but not whole, and the rescue can
still trade all of them away. The order stands — finish the naming term (rescue
included), then re-run SR-1548's probe + adjudication.

## Re-run

```bash
cd kicad_mcp
python scripts/probe_1661_names.py --rows design/sch_gd_1548_flip_2026-09-19/probe_full.jsonl
python scripts/probe_1661_why.py --fixture i2c_bidir_ports --ruler ink
python scripts/probe_1548_flip.py --fixture i2c_bidir_ports --arm full --out lens_rows.jsonl
python scripts/probe_1661_names.py --rows lens_rows.jsonl
```
