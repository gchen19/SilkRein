# The solder mask in the line rigs, and why the chip rig stays bare (#102)

2026-12-25. Follow-up of the SR-3305 work, which put the declared mask in every board
export and the antenna rigs. Three rigs were left on bare copper.

| rig | decision | why |
|---|---|---|
| `simulate_microstrip` | draws the declared mask; the closed form beside it follows | measured below; no recorded value depends on it |
| coupled pair / crosstalk (`run_coupled`, `xtalk`) | the same; the three coupling models stay bare and say so | measured below |
| chip-antenna surrogate (`2270-v1`) | stays bare; the result says so (`solder_mask`, a warning) | its record was fitted bare: a re-fit is over 2 hours of solving |

A board that declares no mask, and a buried stripline, build the rig they always did
(primitives and mesh lines compared in `tests/test_line_rigs_mask_102.py`).

## Method

The coat is `mask_coat.py`'s effective-medium one in a 35 um cell over sheet copper, with
air in the board's openings. JLCPCB's published coat (15.24 um on copper, 30.48 um on
laminate, dk 3.8), FR4 4.4, 40 mm lines. "Bare" is solved **on the coated rig's mesh**
(the same z lines, the coat's materials left out), so the difference is the coat alone;
the added z line by itself moves Z0 by +0.45 % (47.40 to 47.61 ohm).
"2-D" is the masked / bare ratio of the boundary-element solve at 35 um copper.

## Single line, `simulate_microstrip`, to 6 GHz

| w / h mm | Z0 bare | Z0 coated | change | 2-D | eps_eff change | 2-D |
|---|---|---|---|---|---|---|
| 0.37 / 0.2 | 47.61 | 46.54 | -2.26 % | -3.53 % | +4.65 % | +7.46 % |
| 1.5 / 0.8 | 51.34 | 50.94 | -0.78 % | -1.20 % | +1.55 % | +2.45 % |

The rig shows 62 to 65 % of the 2-D shift, the same way SR-3305 found 57 % on a stub:
sheet copper has no coated side wall, and the mesh is a quarter of the laminate wide at
the trace's edge. So the solve is still short of the coat, by about 1.3 % of Z0 at worst here,
where it was short by all of it. `not_modelled` in the result names the side walls.

`agreement` on the 0.2 mm laminate: the coated solve is 0.9 % (Z0) and 0.6 % (eps_eff) from
the masked closed form, 4.4 % and 6.8 % from the bare one. On 0.8 mm the rig's eps_eff was
already 12.3 % over the bare closed form, on this mesh and band, and is 11.3 % over the
masked one: `within_5pct` is false there with or without a mask. That gap is not the mask's.

## Coupled pair, `run_calibration_point`, to 10 GHz

| w / s / h mm | k (line-referenced) bare, coated | change | 2-D | FEXT peak bare, coated |
|---|---|---|---|---|
| 0.37 / 0.2 / 0.2 | 0.1001, 0.1081 | +7.9 % | +8.9 % | -5.95, -7.70 dB |
| 0.37 / 0.6 / 0.2 | 0.0363, 0.0398 | +9.9 % | +4.2 % | -11.21, -11.57 dB |

NEXT rises and FEXT falls: the coat fills the slot, so the odd mode slows towards the even
one. At 50 ohm ports the raw `k_fdtd` moves +3.0 % and -0.9 %: the port mismatch hides most
of it, so read the line-referenced figure. The second row is weak coupling, 7 times the
rig's NEXT floor, and its reciprocity goes from 0.96 to 1.09 dB, past the rig's 1 dB check
with the coat: take its change as a sign, not a size.

The shipped coupling models were fitted on bare pairs. A masked point carries
`solder_mask.coupling_over_bare` (the 2-D figure) and a caveat not to fit it with bare ones.
The committed calibration set is untouched, its boards declare no mask.

Cost: the coat itself adds nothing measurable on one mesh (9.1 s without, 8.8 s with, 0.2 mm
laminate). The 35 um cell it needs does: against the mesh a masked board had before, about
1.4 times the work on 0.2 mm and 2.5 times on 0.8 mm, by cells over time step, not timed.

## What the chip rig's re-fit needs

Not done. One rig version bump covers this issue and #71's item: draw the declared mask on
both sides of the comparison, size the coplanar feed with `solve_coplanar_width_for_z0`
instead of the frozen `chip_feed_rule.rig_rule_gcpw_width` (then delete that file), re-fit
and re-record the 2450AT18 entry. The estimate comes from the records in the tree: the
1.0 mm-gap record solve took 33 min, and the 2270 ladder 107 engine-minutes for one set.
Until then a chip solve on a board that declares a mask says that the mask is not in it.
Read the deltas: both sides are bare, so what the coat does to each largely cancels.
That it cancels is reasoned, not measured.
