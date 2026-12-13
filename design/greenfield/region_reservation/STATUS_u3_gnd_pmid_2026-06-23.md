# Status — u3 item 4 (GND pin 15 + PMID decaps) DONE

**2026-06-23, `greenfield-sch-motifs`.** Item 4 of `NEXT_SESSION_u3_buck_topology.md` is landed
and gate-green, on top of item 1 (`STATUS_u3_buck_sw_reconcile_2026-06-23.md`). Both sub-bugs were
the same class of extraction artifact item 1 fixed (a pin's wire split from its real net).

## 4a — GND pin 15 not connected to GND

`Net-(U3-Pad15)` = `[U3.15]` alone in the full extraction — the BQ's GND pin (pin 15) split into a
single-node stub, so the `gnd` recogniser (keys off `_is_gnd(net)`) never glyphed it and it drew as
a bare `Net-(U3-Pad15)` exit port.

**Fix:** `reconcile_ground_pin_nets` — merge any isolated single-node `Net-(<ref>-Pad<n>)` stub whose
IC pin NAME is a ground name (GND/VSS/AGND/PGND/…) into the cluster's GND rail. u3:
`Net-(U3-Pad15)` → `GND`. The pin now gets its GND symbol. Conservative — only an isolated
ground-named pin merges; a GND pin already on the rail is untouched.

## 4b — PMID decaps C2/C3 missing (mis-clustered + split net)

C2 (10µF) + C3 (0.1µF) carry the extracted purpose *"decoupling cap on U3's PMID voltage"* but were
(1) assigned to `cluster_j1`, and (2) on the orphan net `Net-(C2-Pad1)` — disconnected from PMID
(`U3.17`, itself the isolated stub `Net-(U3-Pad17)`).

**Fix (three parts):**
1. `cluster_assignments.json`: C2, C3 → `cluster_u3` (the D4-style reassignment so the cut includes
   them). `cluster_j1` (the J1 input connector) keeps C1/J1/R14/R15/R5.
2. `reconcile_decap_purpose_nets`: parse `(ic_ref, pin_function)` from each cap's PURPOSE; when the
   IC pin is itself a split stub AND the cap's non-GND net is an orphan, merge them. u3: C2/C3
   (PMID) → `Net-(U3-Pad17)` = {U3.17, C2.1, C3.1}. The purpose is the binding authority (the
   netlist alone can't tell PMID from VBUS — both are isolated power stubs).
3. **Placement — a PMID decoupling stack BELOW the IC (like the SYS C7/C8 stack):** left on the
   right edge, C2/C3 pushed it 4→6 appendages → into the saturated fan, which crossed the i2c pull
   bank (a new `inter_net_wire_crossing` lethal). So a new `decap_band` plan diverts a ≥2-cap bypass
   stack on an INTERNAL-rail pin (auto-named `Net-(...)` node) to a vertical stack just below the IC
   near the pin (`_crowded_vout_cap_band`, local-gap + dogleg — not the global `free_band` that
   sinks it past the remote indicators), tied to the pin by the `Net-(U3-Pad17)` label. `decap_band`
   is excluded from the edge saturation/oversubscription counts so the right edge stays a clean
   staircase.

Also surfaced + fixed a latent pad-exactness gap: the decap plan never recorded WHICH cap pad sits
on the supply net, so the saturated fan's `_place_two_pin` pad-swapped C2/C3 (GND pad → PMID). Added
`rail_r_pin` to the decap plan (`decap_vertical` ignores it; the corpus pad1=rail convention is
unchanged → byte-identical for the others).

## Result

u3 right edge now: GND pin 15 glyph, PMID labelled and decoupled by the C2/C3 stack below-right, no
fan crossing. **lex (0,3,6,29)** — 0 lethal; hard 3 (≤ baseline 4) and soft 6 (< baseline 7) both
*improved*. erc `unconnected` 1→0, clutter `value_overlap` 3→1; netlist whole.

Gates green: erc/clutter/oracle floors (u3 improved, u2/u4/u5 unchanged), golden harness 18
synthetic byte-identical / 17 pre-existing missing-canon, 8 toys netlist-whole. Renders:
`kicad_mcp/renders/schematic/2026-06-23/u3-item4-gnd-pmid/`.

## Remaining (independent)

#2 (SYS C7/C8 — already in the cut-SW below-band, label-bound) and #3 (balance the left-edge fan
UP/DOWN) are the legibility follow-ons. The `decap_band` mechanism is generic (any internal-rail
multi-cap bypass), so a future packed edge gets the below-band stack automatically.
