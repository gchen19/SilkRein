# U3 C5 single-decap stranding — CONFIRMED congestion-bound (item B)

**Session 15 · branch `greenfield-sch-motifs` · NEXT_SESSION_2026-06-29 item B.** Re-investigated with
two independent oracle sweeps. Verdict unchanged from session 14: **congestion-bound, no net-positive
fix.** No code shipped. This doc records the root-cause geometry so item B is not re-attempted blind.

## The case
C5 is a private bypass decap (net `Net-(C5-Pad1)`: C5.1 ↔ U3.2), anchored at **U3 pin 2** — a LEFT-edge
pin at (143.51, 25.4), second from the top of a 9-pin column (pins 1–9, y = 22.9 … 43.2). The fan
places C5's body at (104.14, −30.48) → **68 mm from pin 2** (> the 20 mm decoupler threshold → 1
`critical_attach_far` soft).

## Root cause — the up-half stack is full, inflated by the LED indicator
The left edge splits at `mid_y = 33.0`. The **up-half** (pins ≤ mid_y) holds FOUR tall blocks:

| pin | block | kind | REACH |
|---|---|---|---|
| 4 | R1 | pull | 11.4 |
| 3 | (indicator) | indicator | **20.3** |
| 3 | R9 | pull | 11.4 |
| 2 | **C5** | decap | 8.9 |

Slot-packing (`motif_blocks.py` ~L1300) accumulates each block's reach from the midline outward, so the
half needs ≈ Σreach + gaps ≈ **67 mm** of vertical space and fans from y=33 up to y≈−30. C5 is the
OUTERMOST pin (farthest from mid_y), so it packs LAST = at the very top (y≈−30), 55 mm above its own
pin. The LED **indicator (reach 20.3)** is the stack inflater — without it C5 would sit far closer.

## Two oracle sweeps prove no fix
1. **`half_split="gravity"`** (move gravity-down decaps to the other half): brings C5 to d=**19.0 mm**
   (clears the soft!) but reshuffles the whole edge → **(14, 5, 7, 9)** — 14 lethal. Confirms the
   kickoff's "net-negative globally."
2. **Targeted `block_offsets` relocation of C5 alone** (the relocator's actuator; swept dslot 20–60,
   dlane ±19): every nudge that pulls C5 toward pin 2 lands it in the R1/indicator/R9 stack →
   **≥2 lethal** at every in-range spot. Outboard baseline `(0,0,6,7)` is strictly better.

## Conclusion
The top-left edge genuinely cannot host C5 near pin 2: 67 mm of blocks (incl. a 20 mm indicator) on
pins 2–4 leave no clear lane within C5's 20 mm threshold. The single `critical_attach_far` is inherent
to this dense cluster. **Same class as item A** (`U3_PMID_BANK_PIN_ADJACENT_2026-06-29.md`). A real fix
would need a structurally different fan (e.g. drain the LED indicator to a top-left corner so it leaves
the column) — a deliberate fan-packing redesign with high byte-identity risk across all builds, not
worth one residual soft on a private bypass cap.

**Corpus status:** clean (oracle lethal 0 / hard 0, every cluster netlist-whole). The residual softs are
all `critical_attach_far` (the 2 banked PMID + C5, all congestion-bound) plus dense-area text grazes.
The motif-blocks corpus is at its clean floor; the remaining track is item C (production integration,
see `PRODUCTION_INTEGRATION_SCOPING_2026-06-29.md`).

**Lesson (re-confirmed):** a part stranded far from its pin is often stranded to dodge a full stack;
both global (`half_split`) and targeted (`block_offsets`) relocation just trade the SOFT for lethals.
See [[greenfield_vconf_relocation_20260627]].
