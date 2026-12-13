## Round 4: rule, sheet sets and variant budget, posted before any round-4 variant is built

Branch merged with main 933d1f1fc (3bf487560). The 12 fresh specs are committed at a0d053975 (pushed); nothing in them changes after this comment, and no head render or head score of them is looked at before the final tree. The only things run on them so far are the motif detector (it finds the oscillator on all 12, with the damping R on the three series-R sheets) and the base builds below.

**Fresh sheets (12, newly authored, 18-20 parts, 64-88 connected pins):** `experiments/authoring_ab_1792/judging/osc4_3000/r4/specs/`
- series R on a crystal leg: `stm32g431` (220R on PF1), `max14830` (100R on XOUT), `mcp2517fd` (100R on OSC2)
- SPI / UART / reset pins beside the crystal pins: `atmega1284p` (~RESET, PD0/PD1), `esp32c3` (U0RXD/U0TXD), `mcp2517fd` (~INT, SPI), `max14830` (TX3, VEXT), `sx1276` (VR_DIG, ~RESET, DIO0)
- Ethernet PHY / MAC: `dp83825i`, `enc424j600`
- the rest: `atsamd21e` (32.768 kHz), `cy7c68013a`, `nrf52810`, `tusb2036`

No chip or pin layout here was used in rounds 1-3.

**Tuning sheets (31):** the 17 of round 3 plus round 3's 14 fresh ones, which are now seen.

**Arms.** Base = main commit M, head = the final tree, which contains M; both are default `build_project` calls on this box. M is fixed when the final tree is. Base builds of all 43 sheets are started now on 933d1f1fc; if main's `sch` / `sch_gd` code moves before the final tree, both arms of all 43 sheets are rebuilt on the new M. The measured, judged and gated tree is one commit.

**Unfinished builds** (as round 3). Every build gets 8 h of wall clock from its own start.
- Base not finished (or refused) at its cutoff: the sheet is not a pair and is listed. Its base LETHAL counts as 0 in clause 3 (the head must be 0). It is left out of the HARD sums and of clause 4, and it counts as a **base win** in clause 7. A later finish changes none of this and is reported as an extra.
- Head not finished while base is: a refusal under clause 1. Neither finished: listed, and a base win in clause 7.
- Tuning sheets: the same cutoff.

**Variant budget: at most 5.** A variant is a tree whose tuning sheets are built by default `build_project` and scored. Instrumented or single-pass runs on tuning sheets to find a cause are not variants. The fresh sheets are built on head once, on the final tree.

**Pass rule (all of it; round 3's seven clauses unchanged, clause 3 gains a per-kind part):**
1. All 43 sheets: no build refusal that base does not have, netlist partition as clean as base, no ERC kind (type and severity) that base does not have.
2. Crystal `critical_attach_far` is 0: no HARD `critical_attach_far` of the oscillator or load-cap roles on any head sheet, except entries whose part is the 2.4 GHz antenna AE1 on nrf52832 (the scorer reads the antenna as a crystal; base has it too). No other exclusion.
3. LETHAL does not rise on any of the 43 sheets, in the production or in the eyeball lens. **Added:** `inter_net_wire_overlap` (wire over another net's wire) does not rise on any sheet in either lens, even where the LETHAL total holds.
4. Eyeball HARD does not rise on any of the 43 sheets.
5. HARD does not rise summed over the 31 tuning sheets, nor summed over the 12 fresh sheets, in either lens.
6. No emit golden moves; `sch_gd_gate_train.sh` full is green on the judged commit; `size_ratchet` and `lint_ratchet --vs-base origin/main` pass.
7. Blind judge, once, final commit, Opus both orders, sealed sides, >= 4 pixel-identical controls, fresh sheets only: 0 control preferences, at least 8 judged pairs, and **head wins > base wins + U**, U being the fresh sheets with no pair because an arm was unfinished or refused. A sheet whose two PNGs are identical in pixels is listed, not judged, and adds to neither side. The two-sided sign-test p is reported, not gated.

Reported, never deciding: every kind per sheet in both directions, which kinds carry the SOFT change, and the rounds 2-4 pooled tally. No re-judge, no tuning against the verdict, judge spend at most $5. A failure of any clause is reported as a failure and the rule is not restated.

**Round-3 failures this round goes after first** (root causes, not masks): mcp25625's dangling SPLIT stub, sc16is752's RTSB-over-TXB overlap, dp83848's struck J1 labels after the selection moved.
