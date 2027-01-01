# Antenna workflow — for an agent holding only the tool list

Written 2026-10-24 from the openEMS antenna review and the six-brief agent eval
(tracking issue SR-2201). It assumes `main` plus the fixes that came out of that
eval: SR-2189, SR-2206, SR-2193, SR-2183, SR-2194, SR-2197, SR-2198, SR-2195, SR-2199, SR-2223,
SR-2192.
Where a number below is **measured**, the solve it came from is named; where
something is a limit of the tools, the issue is named. The tool docstrings are
the spec; this is the map.

## 0. Which tools for which product (#612)

Start here; the rest of this page is the inverted-F and its gate in depth. Start
the server with `KICAD_MCP_TOOL_PROFILE=antenna` for these and the board tools.

| you have | call, in order | what you still do yourself |
|---|---|---|
| **a u.FL or cabled antenna** (or any antenna you can measure) | `find_match_network` (does the board have pi slots) → measure a `.s1p` at the antenna-side pad, slots bypassed → `tune_antenna_match(antenna="ant.s1p", bands_hz=…, pcb_path=…, antenna_ref=…)` → `compare_antenna_match` on the same arguments: which parts are in stock, their price, what they lose against ideal, and your own part (§2c) → `apply_antenna_match(pcb_path, <the choice's assignments>, antenna_ref=…)` → `ensure_project_file` on the new board → fit, measure again, re-tune with `installed="board"` | the VNA measurement, in the real housing |
| **only the product's limits: a board outline, the bands, the strip left for an antenna** | `plan_antenna` (at once, no solver) → its `options`, each with the call that builds or solves it (§2d) | choosing what may change when nothing fits, and solving it at each size |
| **a structure or a board shape no synthesizer has** | `construct_antenna(starter=…, max_solves=0)` → redraw its `drawing` → `construct_antenna(drawing=…)` → `render_pcb` and look → the `next` gate call (§2d) | the drawing; the first article on a VNA |
| **the choice between ceramic antennas** | `compare_ceramic_antennas` on your ground (§2e) → `openems_emit_chip_antenna_board` | the match values, from a VNA sweep |
| **a trace antenna** | `antenna_estimate` on a draft → `openems_synthesize_ifa` → `openems_antenna_gate` (§2). Monopole, slot: `openems_synthesize_antenna` | the first article on a VNA |
| **one trace antenna for 2.4 and 5 GHz** | `synthesize_dual_band_antenna(out_pcb, board_mm=[30, 50])` → `render_pcb` and look → the `next` call it returns: `openems_antenna_gate` on both bands (§2b) | the first article on a VNA, in its housing |
| **a flex antenna** | `openems_synthesize_antenna(structure="dipole", substrate="flex", environment=[the wall it sticks to])` → `export_fab_package` with the `flex_2layer` profile | bend, adhesive and cable routing; order long and trim |
| **an NFC coil** | `design_nfc_coil` | the final capacitor on the bench |
| **a phone-style metal frame** | `openems_frame_antenna(preview=True)` → solve once → `frame_antenna_states` for more tuner states, free | everything after concept: it is a simplified phone |
| **a ceramic antenna beside a BLE chip** | `synthesize_from_template("ble_soc_antenna")` or your spec → `plan_rf_frontend` → `build_project(**build_args)` → `route_rf_chain` → `autoroute` → `check_antenna_proximity`, `openems_chip_antenna_check(stage="rules")` | the match values, from a VNA sweep, with the first row |
| **the housing, battery, screen, hand** | `openems_antenna_in_product(cases=[…])`; the final board once more with `openems_antenna_gate(bodies=…)` | real CAD shapes: housings here are boxes, slabs and cylinders |
| **two or more radios** | `openems_antenna_isolation` → `check_rf_coexistence(isolation_db=…)` | PTA / arbitration in firmware |
| **clocks and converters running beside a receiver** | `check_rf_coexistence(sources=[…])` → `rf_link_budget(device={…, "desense_db": …})` | a near-field probe: the coupling to the antenna is an input, not a prediction |

**Three speeds.** `antenna_estimate` answers in about a minute and says how wrong
it has been (install its fast engine once with `python .github/provision_emerge.py`;
without it the estimate falls back to a slower openEMS solve), and near the bar it
says "too close to call"; the quick solves (`openems_antenna_in_product`, `_isolation`) take
1 to 3 min each; `openems_antenna_gate` takes 5 to 40 min and is the only one
that clears a board for fab. `openems_synthesize_antenna` tunes, so it is several
solves: about 2 to 4 min at 2.4 GHz, up to 25 min at 868 MHz (`max_solves=1` or 2
for a client with a short timeout). Measured: `design/antenna_product_tools_2026-12-22.md`.

Rules that hold for all of them:

- Read **efficiency beside S11**. A lossy housing or a hand makes S11 look better
  and the antenna worse.
- Trust **shifts** between cases, not absolute frequencies: a housed case is
  compared with the bare board on the same mesh.
- `check_rf_coexistence` reports `coexistence_ok: null` when a level it needs was
  not given. That is "unknown", never "fine".
- Nothing here has been correlated with a VNA or a chamber measurement yet.

## 1. Decide the structure first

| you need | the tool can | the tool cannot | use instead |
|---|---|---|---|
| a trace antenna at one band, 700 MHz – 6 GHz, on a 2-layer board | `openems_synthesize_ifa`: a straight **inverted-F** arm, or a **meandered** one (`meander_limbs` + `meander_amplitude_mm`), tuned against the solver, matched by the feed tap (`tune_tap=True`) | patch, wideband (a dipole, monopole or slot is `openems_synthesize_antenna`, §0), a second band: a plain IFA reads about -1 dB at 5 GHz | the row below for 2.4 + 5 GHz |
| one trace antenna for 2.4 + 5 GHz Wi-Fi, on a rigid 2-layer board | `synthesize_dual_band_antenna` (#924, §2b): an inverted-F with a grounded side-arm beside its feed, both bands tuned together | -10 dB across 5.15-5.85 GHz (its bar there is -6 dB), Wi-Fi 6E, a folded arm | two antennas, or a dual-band chip (`find_antennas(frequency_mhz=5500)` lists pulse-w3006 and molex-146153-0050) |
| LTE low band (698–960 MHz) on a product-sized board | `plan_antenna` says whether so wide a band is in reach; `construct_antenna(starter="element", goal="matched")` drives the ground behind matching parts (§2d) | the whole band at -10 dB from one fixed match; a quarter wave at 700 MHz needs ~80 mm of edge and the fold that fits 50 × 100 mm reads R ≈ 4 Ω at resonance (SR-2200, deferred) | a chip: `find_antennas(frequency_mhz=700)` lists what the catalog has |
| 1.7–2.2 GHz cellular mid-band | an IFA **behind the synthesizer's L match** (`emit_match=True`, SR-2415): brief C round 6 (SR-2683) passed the gate at **100 % of 460 MHz at −6 dB**, worst −7.35 dB, behind 1.8 nH series + 1.1 pF shunt — 2.0 mm trace, `tune_height=True` with `height_max_mm=14` (arm 11 → 12.38 mm). n = 1: round 5's draw stopped at 10 mm and 96.37 % (refused) | the whole band **bare** at one bar (that board's bare port: 89.1 %, worst −4.62 dB; the review's bare IFA: 262 of 460 MHz) | a chip: `find_antennas(frequency_mhz=1940)` |
| a chip / ceramic antenna on your board | `find_antennas` (identification), `openems_emit_chip_antenna_board` (a board with the part in its EVB arrangement: keepout, feed and the catalog's own tee matching values, #352; a part whose catalog network is not a tee is refused with `matching=True`), `openems_chip_antenna_check` (static rules + a **comparative** solve against the vendor EVB, SR-2223; the catalog's EVB matching network is applied as ideal lumped elements at the port, `matching="catalog"`, SR-2251 — the result's `matching` block says what, `matching.tuned` the L-section that WOULD match this board's element) | absolute numbers for a ceramic; the return-loss claim is graded behind the vendor's EVB values, which the vendor says differ on a client's board | the vendor's EVB + a VNA sweep for the final matching values |
| a module with its antenna | `find_wireless_module`, `suggest_dev_kit` | RF on the module | the module's own placement rules |

What one IFA covers, measured on the gate (0.30 mm cell, the emitted board):
BLE 2.400–2.4835 GHz at −10 dB is reachable; a 2.44 GHz IFA's −10 dB band is
~140–260 MHz wide. 5.15–5.85 GHz (700 MHz) is **partially** covered — brief B
cleared the upper two thirds. The band of an IFA is set by height and trace
width (`height_mm` trades bandwidth against keepout area); the match is set by
the tap. Declare the brief's band and bar (`band_hz`, `s11_max_db`, SR-2192) and
read `coverage` — covered / uncovered spans at the bar — never the dip alone.

## 2. The loop

Every step is one tool call. Wall times are on this box (4-thread openEMS,
2026-10-24) and scale with cells: a 5 GHz board is cheaper than a 2.4 GHz one;
a 60 × 34 mm board at 2.4 GHz is an hour-class gate.

1. **`openems_status()`** — is the engine here. If `available` is false, stop:
   nothing below has an oracle.
2. **`openems_antenna_setup_check(f0_hz, air_margin_mm, boundary="PML_8", …)`**
   — pure math, no solver. The package's defaults are tuned for copper that
   must *not* radiate; this says which of yours would fail silently (air
   margin below λ/4, MUR on a resonator, a cell coarser than the trace).
3. **`openems_synthesize_ifa(f0_hz, eps_r, h_mm, height_mm, trace_width_mm,
   gnd_len_mm, gnd_width_mm, loss_tangent=0.02, copper_conductivity_s_per_m=5.8e7,
   fab_profile=…,
   band_hz=[lo, hi], s11_max_db=…, tune_tap=…, meander_limbs=…,
   meander_amplitude_mm=…, out_pcb=…, sim_dir=…)`**
   — the only generator. Always pass `loss_tangent` and
   `copper_conductivity_s_per_m`: both are **off by default** and every η_rad
   and bandwidth is an upper bound until they are set (SR-593, SR-1345, SR-1613).
   - **Pass `fab_profile`** (a `list_fab_profiles` key, SR-3500): an antenna
     ships under mask — bare or thinly tinned copper corrodes and wears — and
     the profile gives that fab's PUBLISHED coat (JLCPCB: 0.01524 mm over
     copper / dk 3.8 / 0.03048 mm over laminate; nothing is assumed for a fab
     that publishes none). `solder_mask={"thickness_mm", "epsilon_r"[,
     "over_laminate_mm"]}` (SR-3305) is the caller's own coat and wins over the
     profile; `solder_mask=False` states that the copper is bare. With
     neither, the tune, the board and the gate are bare copper and every
     result says so in `warnings` (`solder_mask_basis` records which it was:
     `fab_catalog` / `caller` / `caller_bare` / `undeclared`). Under a mask
     every solve carries the coat
     on both faces, over the radiator too (the emitted board opens the mask
     nowhere); the feed is the width that reads 50 Ω under it; and `out_pcb`
     declares the mask in its stackup, so the gate's export draws it as well
     (the verdict's `solder_mask` block says what was drawn). The gate itself
     reads the BOARD: one whose stackup declares no mask — KiCad's default
     `F.Mask (thickness 0.01)` with no `epsilon_r` included — is graded on
     bare copper, with the same warning. Measured on one untuned IFA: the
     JLCPCB coat lowers the gate's dip 1.60 % (2.9477 → 2.9005 GHz), most of
     the default ±2 % band. The coat is an
     effective medium in cells the mesh already has, so it costs no timestep;
     on the tuner's own coarse mesh it shows 68–88 % of the shift it shows on
     the gate's mesh (measured on a microstrip), one more reason to keep
     `polish=True`
     (`LIMITATIONS.md`, "Impedance under solder mask").
   - `band_hz` + `s11_max_db` (SR-2192) make the band the objective: every solve
     grades its own sweep (`resonance.coverage`), `best` ranks on covered
     fraction then the worst in-band point, and `converged` means the band is
     covered. Without a band the −10 dB edges around f0 are still reported.
   - `tune_tap=True` at sub-GHz, and whenever `|S11|` at f0 misses the bar: the
     arm sets *where* it resonates, the tap sets *what it looks like there*
     (R at resonance is 2.5–4.5 Ω on an 868 MHz arm against a 50 Ω port, SR-837).
     Since SR-2192 the tap loop keeps stepping while `|R − 50| > r_tol_ohm`
     (10 Ω) even once the dB bar is met — the −10 dB bar is a 26–96 Ω window,
     and brief E stopped at R = 94.6 Ω with a 22 MHz band; `match` says which
     part of the objective each run met. Past the bar the step is bounded
     (SR-2292): a limb-boundary segment cross is refused, a move is capped at
     0.10 of the arm, and the first solve after it is graded against the
     bar-met one — R further from 50, a changed `f_res_from` or a jump past
     3 × `tol_pct` reverts to the bar-met solve and stops (`tap_steps[-1]`
     carries `reverted` / `post_bar_refused`). The SR-744 fold had crossed to
     another mode there and spent 6 solves chasing it.
   - The counterpoise is the antenna's other half and is **never widened** to
     fit the arm (SR-2194): declare the edge the product has (`gnd_width_mm` is
     the edge the arm runs along) and fold the arm to fit, or raise
     `height_mm`. Sub-GHz the fold that works is on the order of
     60 × 90 mm (SR-744's 868 MHz acceptance: 4 limbs × 8 mm).
     The longest arm the edge holds is pure geometry, so the tuner knows it
     before it solves (#116, `arm_max_fit_mm` in every result and refusal):
     a fold whose limit is below the bracket's shortest arm is refused with
     zero solves; in the first pass a step past the limit refuses when the
     law puts the limit more than 10 % above f0, else the limit is solved
     once; in a later (tap, height, polish) pass the step is clamped and the
     pass stops there, keeping the tune's best — round 9 D lost a solve
     1.7 % from f0 when a tap step's arm hit the layout refusal instead.
     A requested `arm_mm` past the limit is refused unsolved; a synthesized
     start past it starts at the limit (`start_clamped_to_fit_from_mm`).
     Its three outer sides sit the board's copper-to-edge clearance in from
     the outline (SR-3396: the `out_pcb` project's `min_copper_edge_clearance`,
     else KiCad's 0.5 mm) — solved, stored as the fill and shipped alike, so
     the board is DRC-clean as emitted and a fab refill leaves it unchanged.
     `counterpoise_as_declared` states the inset.
   - The other board bound is the antenna region's **depth** beyond the
     ground: `height_mm` + fold amplitude + trace/2 + the 1 mm edge gap, so
     the board is `gnd_len_mm` + that. Pass the brief's allowance as
     `antenna_depth_max_mm` (SR-2626): a start deeper than it is refused before
     any solve and `tune_height` is clamped inside it. Without it nothing
     bounds the depth — round 5 D's 10 limbs × 9 mm at 10 mm height and a
     1 mm trace took 20.5 mm of a 20 mm region, a 100.5 mm board for a
     100 mm brief. `antenna_depth` on the result reports the depth and
     `board_len_mm` either way.
   - `polish=True` (default) finishes on the gate's mesh so the resonance you
     read is the gate's to under 1 % (SR-2189, SR-2206). `best` is the solve that
     clears `match_target_db` at f0 (`best_pick.reason` says why, SR-2193).
     `tol_pct` below the sweep grid raises the grid for free; an arm step the
     mesh cannot resolve stops the tune with `mesh-limited` (SR-2198).
   - With `out_pcb` the board is written with the radiator as footprint
     **`AE1`** (SR-2195) and the whole result beside it as
     `<out_pcb stem>.ifa_result.json`; `keep_sim_dirs="best"` (default) keeps
     one solve's 100–200 MB of nf2ff and drops the rest (SR-2199).
   - A second call with the same `out_pcb` replaces the board whether or not it
     is better. The board that was there is first copied, with its project
     files, `.ifa_result.json`, `.antenna_verdict.json` and
     `.antenna_zin.json`, to `<stem>.replaced-<n>.*` beside it (#514), and
     `replaced_board.path` names it. Earlier copies are never overwritten.
     Compare `coverage` with the kept record; if the earlier board was better,
     copy its files back over `<stem>.*` — no solve. Only the board set is
     kept: solve directories follow `sim_dir` and `keep_sim_dirs`.
   - **The result you get back is the compact view (SR-2442)** — `full_record`
     (its first key) names the whole record on disk. It keeps what the next
     call is made on: `board.port`, `best_pick`, `coverage`, `match`,
     `best.control.checks`, `best.resonance` figures, the chosen
     `lumped_match` network, `solver_time`, `steps` (how many arm / tap /
     height steps and the last one's sentence). Swept points, pattern cuts,
     per-solve `candidates` and the step ledgers are in the record only;
     `detail="full"` returns them inline. Measured on round 3 A's 7-solve
     record: 60 KB full → 18 KB compact (the 58 KB result was more than the
     agent's reader would open, and it guessed the gate's port instead).
   - Cost: 2–3 coarse solves plus ~2 polish solves. Measured: 2.44 GHz on
     40 × 30 mm, 2–5 min per solve; 5.5 GHz, ~2 min; 868–915 MHz fold on
     60 × 90 mm, 5 min for a 3-solve tune. The MCP client idles out at 30 min
     (SR-2202 fixed the hang; the solve still runs on and its result is dropped,
     SR-2191) — pass `sim_dir` and read `<stem>.ifa_result.json` if a call is
     cut.
4. **`render_pcb(out_pcb)`** and look: the arm along the top edge, the short
   at the left, the feed strip stopping at the arm, the pour stopping at the
   keepout. The render convention is `.claude/skills/render-outputs`.
5. **`openems_antenna_gate(pcb_path=out_pcb, antenna_ref="AE1", f0_hz,
   band_hz=[lo, hi], s11_max_db=…)`** — the
   independent oracle: static rules (keepout declared / matches the footprint's
   recommendation / clear of foreign copper / reference substrate) then a
   one-port solve on the board file itself with the SR-651 recipe. **Pass
   `result.board.port`, or nothing** (SR-2442): the emitted board carries the
   port it was solved at (`Antenna_Port_*` on `AE1`; a board emitted before
   SR-2442 is read from the `.ifa_result.json` beside it while its SHA-256
   still matches) and the verdict's `port_source` says `board` / `sidecar` /
   `caller`. Never guess one: a port moved along the feed grades a different
   network — round 3 A's agent put it 5 mm up the microstrip and read
   −9.94 dB where the board's own port read −14.68 dB. An explicit port more
   than one feed width from the board's is a warning with `port_offset_mm`.
   Declare the
   **real** band and the spec's bar; the default band is ±2 %. Read
   `rules_skipped` and `subject.found` before `passed` (SR-2195). Measured:
   the nightly tune + gate test at 2.44 GHz on the emitted 40 × 30 mm board
   is ~19 min end to end; brief C's gate on a 1.94 GHz board ran ~80 min
   (49 min past the client's 30 min abort).
   `rules_only=True` runs the static half in seconds.
   - **The band must fit the sweep (#636).** The window is 0.55–1.45 × f0, and
     a band that reaches past it is refused before the solve: put `f0_hz` near
     the middle of the band, or widen `f_min_hz` / `f_max_hz`.
   - **Two bands, one solve (#924):** `f0_hz=2.44e9, band_hz=[2.4e9, 2.4835e9],
     also_bands=[{"band_hz": [5.15e9, 5.85e9], "s11_max_db": -10}]`. `passed` is true only
     when every band passes; `bands` has a row for each, and a reason names its band. Do
     not run the gate once per band: the record holds the last run only. In a further band
     a resonance anywhere inside it is on target; the main one keeps the ±5 % rule, so
     make the narrower band the main one. The sweep, air and cell follow from the bands.
     Bands whose outer edges are more than 3 to 1 apart are refused before the
     solve. The default loss model holds the board's tan δ midway between the bands only: a
     caveat gives the factor in each (1.5x at 2.44 GHz, 0.67x at 5.5 GHz), the fab check
     repeats it as a warning on a PASS, and
     `dielectric_model="djordjevic"` holds it level for a longer solve. Against a solve
     of 5 GHz alone, on one board: the same resonance, and 0.5 dB less margin.
   - **Grade the laminate that will be built (#717).** The gate reads the board file's
     `(stackup)`, which is what the antenna was drawn for. A fab's thickness counts the
     copper: 0.8 mm of εr 4.4 in the file is ordered as "0.8 mm" and built, by JLCPCB's
     published figures, as 0.73 mm of εr 4.5. On one inverted-F (PR 654) that alone moved
     the worst in-band |S11| from −11.02 to −9.15 dB, across its −10 dB bar.
     `stackup="jlcpcb_2layer"` grades the fab's published laminate, on a copy of the board
     in `<stem>.antenna_stackups/`; `stackup` in the result names the source, the page and
     what differs from the file. The thickness is matched to a published build within its
     tolerance, or give `{"fab_profile": …, "finished_thickness_mm": 0.8}`. The solder
     mask stays the one the board declares.
   - **`corners=True`** solves the ends of the published thickness tolerance too: two more
     full solves, four with `epsilon_r_tolerance` in the `stackup` dict (no fab in the
     catalog publishes one, so it is yours to state).
     **A corner that fails is a warning (#893):** `passed`, `reasons` and `s11` stay the
     nominal laminate's. The warning names the corner, its figure, the limit and by how
     much it misses, and the fab package repeats it. It means that boards inside the fab's
     own tolerance miss the bar, so the design needs more margin: retune for a wider or
     better centred band, or order a build with a tighter tolerance.
     `corners.passed` is true only when every corner was solved and held, false when one
     failed, and null otherwise. With `rules_only=True` the corner boards are written and
     every one reads `not_run`; corners are skipped when the nominal laminate is refused; a
     solve that failed or cannot be trusted is a warning too.
     Measured on a 2.4 GHz inverted-F: 17 to 23 min a solve, about an hour with both
     corners, and the thin one took -17.35 dB to -10.83
     (`design/antenna_gate_corners_717_2026-12-25.md`). No solved corner has failed yet:
     that path is tested on made-up sweeps.
   - **A board going to production can require its corners (#968).** Off by default: a
     prototype gets the warning. Put `"enforce_antenna_corners": true` in the spec's
     `board` block when the order is one where every unit has to work. The build writes it
     into the project file, so every later gate and `export_fab_package` of that project
     holds to it; `enforce_corners=True` on the gate does the same for one verdict (a
     synthesized board has no spec).
     A corner that fails then makes `passed` false (`refused_on: "antenna"`) and `reasons`
     names it, its figure, the limit and the miss. A corner that was not run, or whose run
     gave no verdict, is no pass either (`refused_on: "corners"`: run it, do not retune);
     with `rules_only=True` or no solver `passed` stays null and a warning says that the
     corners were required and not run. A project file that is there and cannot be read may
     ask for them (#981): the gate returns an error before any solve, and the export does
     not take a PASS without corners. The option starts no solve: pass `corners=True` and
     `stackup=<fab profile>`. The export refuses a PASS recorded without corners, checks the
     recorded antennas when you name none, and makes a missing or stale verdict an error
     (a chip antenna, `mpn`, excepted). No solve has confirmed any of this: made-up sweeps.
   - **Copper the solve leaves out (#636)** — pads not at 0/90°, an SMD pad
     whose number its part uses again, Bezier curves, text, anything with no net — is
     named in `warnings`. Plated through-hole pads are in the solve since #659. In the
     antenna's own footprint, box or keepout it refuses (`refused_on: "rig"`):
     change that copper to something the solver draws, do not retune.
   - **The board's match is graded as it will be ordered (#636):** by each
     part's Value and DNP attribute. An edit in KiCad counts, and `warnings`
     says where it differs from what the synthesizer wrote and names untagged parts
     on the feed. A match that cannot be read is a `"rig"` refusal: correct the part's
     Value, do not retune. Saving the board during the solve voids the verdict.
   - **The cell follows f0** (SR-2274): `resolution_mm` defaults to
     `max(0.30 mm, λ0/420)` — 0.30 at 2.38 GHz and up (every 2.4 GHz verdict
     meshes exactly as before: the BLE A board is 2,079,000 cells either way),
     0.78 mm at 915 MHz, 0.86 mm at 829 MHz. A fixed 0.30 mm was 22–26 M
     cells on the SR-2184 sub-GHz boards against the 12 M budget, so brief E
     never got a verdict and brief D's agent re-meshed by hand at 0.5 mm; at
     the rule those boards are 2.4 M cells. If the rule's cell still busts
     `max_cells` the gate re-meshes coarser (cube-root ratio, up to three
     tries, seconds each) and says so: read `mesh_cell.control.cell_at_rule`
     — `passed: false` means the verdict was read on a coarser mesh than the
     recipe was measured on. An explicit `resolution_mm` is used as given.
   - **Is the gate's model right? `antenna_cross_check(pcb_path, antenna_ref)` (#86)**
     solves the same board with a second solver (EMerge) in 1 to 5 min and compares it
     with the sweep the gate just recorded. Worth it before ordering, and whenever a
     verdict surprises you. `cross_check.agree`: `false` means look at the rig (port,
     air, dropped copper) before the board; `null` means it cannot say (or only a few ohms apart), and `why` has the
     reason. `not_compared` names the figures `true` says nothing on (no dip inside the
     sweep; a band edge that is not steep, or lies outside one of the sweeps). It never
     changes the verdict, and agreement is not a measurement: both solve
     the laminate and the copper the file declares.
6. **`export_fab_package(project, out_dir, antennas=[{"ref": "AE1", "f0_hz": …}])`**
   — fab refuses a `REFUSED` verdict and warns on a missing or stale one; the
   verdict is keyed by the board's SHA-256, so re-gate after any edit. Give the
   entry its `band_hz` too: a PASS on a narrower band is then stale (#636), and its
   `also_bands` in the gate's form: a PASS without one, or at an easier bar, is stale. So is
   one graded with `matching=None` or a match of your own that is not the board's.

Static-rule failures are fixed with `generate_antenna_keepout(pcb_path,
antenna_ref, …)` (draws the `copperpour not_allowed` area the rules want) and
re-gated with `rules_only=True` first.

## 2b. One antenna for 2.4 and 5 GHz (#924)

`synthesize_dual_band_antenna(out_pcb, board_mm=[30, 50], substrate={"base": "fr4",
"thickness_mm": 1.0})` draws an inverted-F for 2.4 GHz and a short L-shaped strip beside
its feed, joined to ground at its foot, for 5 GHz. It moves one length at a time to learn
what each does, then all together, and solves every shape with EMerge on the file it
writes: 3 to 5 min a solve, 12 at most, 1 to 8 on the boards tried.

- Read `bands` (worst |S11|, margin, efficiency), then `if_shifted`: the same bands with
  the antenna 2 % low and 2 % high. A housing alone can do that.
- `met` is the quick solver's opinion. `next` holds the gate call that grades both bands
  from one openEMS solve; only that clears the board.
- The long arm fits from about 22 mm of board width at 8 mm of depth, and 30 mm is the
  narrowest board solved so far. The long arm's height follows `antenna_depth_mm`, up to
  10.5 mm of it, and is not tuned: when both bands miss, a deeper strip is what helps.
- A declared solder mask is written to the board and not in the quick solve; the gate has it.
- The gate passed both boards tried, still at 2 % off either way: 30 x 50 mm of 1.0 mm FR4
  at -14.9 and -8.5 dB, 40 x 70 mm of 1.6 mm at -18.0 and -8.1 dB. It agreed with EMerge to
  1.3 % in frequency: `design/dual_band_antenna_924.md`. None has been built.

## 2c. From values to parts (#990)

`tune_antenna_match` says "1.5 nH". `compare_antenna_match`, on the same arguments, says what
that means at the parts counter. Show its `comparison` table and let the owner choose:

| set | what it is | read it for |
|---|---|---|
| `ideal` | perfect parts, no pads, no via | how much the parts cost you; `same_values_built` is what those values really do |
| `buyable.options` | networks of 0402 RF parts one `supplier` has in stock now: JLCPCB (no key), and DigiKey with your key (#1084) | `parts` (part number, stock, price), `cost`, `tolerance.yield_at_bar`, `versus_ideal` |
| `own` | the best network around up to three parts you name in `own_parts` | whether the part in the drawer is good enough |

- An own part is `"LQG15HS3N0S02D"`, or `{"mpn": …, "s2p": "part.s2p"}` with the maker's
  two-port file, or `{"value": "3.3nH", "q": 30, "q_hz": 500e6, "srf_hz": 9e9}` from its
  datasheet. `slot` pins it to one place; otherwise every place is tried.
- `basis` on each part is how far to trust it: `measured`, `datasheet`, or `typical`, which is
  the part's family and not that part. For a match near the bar, get the `.s2p`.
- Compare prices by `cost.order_usd_per_board`: it has minimum orders and the loading fee in
  it. `parts_usd_per_board` is of the pieces used only: a part sold by the reel looks cheap there.
- `boards` sets the stock asked for and the price tier; the $3 loading fee per part number
  outweighs the parts below some hundred boards.
- With DigiKey's keys set it is searched too, for the few values this antenna needs, and any
  maker's part counts. An inductor of a series not known here is `basis: "datasheet"`: good at
  2.4 GHz, too kind on loss at 5 GHz. No loading fee, and no shipping, is in its cost.
- Mouser's price and stock are shown beside the chosen parts when its key is set: its API lists
  no Q or self-resonance to choose by. `display_only: true` marks a result with Mouser data in
  it: show it, do not save it.
- `apply_antenna_match(pcb_path, <choice>["assignments"], antenna_ref=…)` writes values and
  part numbers to the board. The BOM comes from the schematic: set them there too.

What it cannot know is in `LIMITATIONS.md` (`compare_antenna_match`); measured cases in
`design/compare_antenna_match_990.md` and `design/match_parts_digikey_1084.md`.

## 2d. From limits to an antenna of your own drawing (#1085)

**`plan_antenna(board_mm=[30, 50], bands=[{"band_hz": [2.4e9, 2.4835e9], "s11_max_db": -10}],
antenna_depth_mm=8)`** answers first, at once. It holds each band against the average of 29
inverted-Fs tuned on boards of many sizes. Read, per band:

- `asked_pct` and `holds_pct`: the band's width, and what an inverted-F holds on the average solved
  board, alone and behind three ideal parts. `shape_alone` and `shape_and_parts` make the call:
  "fits", "too close to call" or "does not fit". A bar stricter than -10 dB is never "fits": no
  board was solved for one, and `holds_at_db` says which bar the figure is for.
- `holds_pct` is the same for every outline. The solved boards did not show the band following the
  size of the ground or the strip surely enough to use; behind parts a deeper strip and a wider board did tend to hold more. To choose between two outlines, solve both
  with `construct_antenna`.
- `options` and `ruled_out`: every candidate with its call, or with the reason against it.

**`construct_antenna`** builds what you draw. The drawing is data: named lengths, copper as
rectangles, paths and polygons whose corners are arithmetic over those names, one port, one
keepout.

1. Start from a `starter` ("ifa", "loop", "inverted_l", "element") with `max_solves=0`: a board
   in under a second and its `drawing`.
2. Change the `drawing`: add an arm, move the feed, use both layers. A drawing that cannot be built
   (a slot under 0.2 mm longer than 0.7, or copper under 0.1 mm longer than 0.35, in what the
   pieces make together; the board's edge, a via on nothing, copper out of the keepout) is refused
   with the items and the place.
3. Give the lengths that may move a `min` and a `max`, the one that sets the frequency first,
   and call with `drawing=`. Each solve is EMerge on the very file it writes.
4. Read `sensitivities` before you redraw: per millimetre of each length, the move of the
   resonance in percent and of R and X in ohm. They are read off the solves near the best one:
   good for which way and roughly how much, and null where the resonance lay beyond the sweep or
   belongs to another band. `matched` says what a pi of real 0402 parts would make of the shape as
   it is; when it holds the bar and the shape does not, stop tuning.
5. `goal="matched"` for a shape that is not meant to match by itself ("element", "inverted_l").
   `met` and `if_shifted` then speak of the board with those parts on it, `met_by_shape` of the
   copper alone: draw the parts' pads before the gate.
6. `next` holds the gate call. Only that clears a board.

`q` is null where the arm and the ground resonate together: the impedance then hardly turns over
the band and no single Q describes it. Measured runs: `design/antenna_construction_1085_2026-12-29.md`.
On one 2.4 GHz inverted-F, EMerge's mesh alone moved the dip by 0.2 % and the worst S11 by 0.4 dB
at -14 dB, which is 0.01 in |Gamma| and so more dB on a deeper match
(`design/antenna_redraw_1085_2026-12-31.md`). Do not tune for less.

**Rebuilding a published antenna, or comparing with a measurement.** Two TI antennas were
(`design/antenna_published_1085_2026-12-30.md`; `scripts/antenna_published_bench.py` for more). What it taught:

- Put the port where the measurement was taken, and draw the copper around it as it was then. Moving the
  port 2.7 mm to where TI soldered its cable, with the pad and the ground opening there, moved a 2.4 GHz
  dip by 5 %.
- The frequency agreed within about 2 % on one board at four lengths. The other was 5.8 % low until its
  feed was redrawn, after the result was known. On a small ground a modelled cable moved a dip by 1 to 6 %.
- On a ground much smaller than a quarter wave the match did not agree: -5 dB solved, -26 to -31 dB
  measured. The cause is not known. The measuring cable is one suspect, so ask for a measurement with a
  choke or ferrites on it before you change the copper, and do not take the solved match as wrong or right.
- Leave the gate's ring-down as it is. A meandered 868 MHz board took it 1.5 to 2 hours; stopped early, it
  came out over 0 dB and was refused. `antenna_estimate`'s quick openEMS engine stops at
  -30 dB, about where that run was cut off, and costs about as much for the same ring-down.

## 2e. Which ceramic, on this board (#1086)

**`compare_ceramic_antennas(board_mm=[30, 50], band_hz=[2.4e9, 2.4835e9], antenna_depth_mm=8)`**.
A datasheet's efficiency holds on the vendor's board only: the same part is published at 44 %
on a 120 mm ground and 18 % on a 60 mm one. Each part is solved on your ground, about a minute
each; `expected_efficiency_pct` is what the model says, with half of what it missed on the
vendor's own board taken off, and `range_pct` spans the doubt.

- `max_solves=0` lists what covers the band and fits the strip, at once.
- `close_to_best` marks parts the method cannot tell apart: choose among them by size, stock
  and price. On a 30 x 42 mm ground at 2.4 GHz, a third of a
  wavelength, that was all six that were solved.
- `ground_lengths_mm=[30, 80]` adds a sweep of the surest part over the ground's length, and
  `edge_positions_mm=[6, 12]` one over its place along the edge (what `clear_width_mm`
  clears moves along). Longer is not always better. Keep a
  part at a corner: in the middle of a 50 mm long edge one had 59 MHz of width for 210 at its corner.
- `vendor_match` is the vendor's own network, from the line to the antenna. It holds on the vendor's
  board: fit those parts first, then measure and `tune_antenna_match`. It is null where the vendor prints
  no values. Values for your board are not
  computed; that was tried on two parts with two published boards each: one failed, one gained under 1 dB.
- `needs_trace`: the vendor prints a trace on the far pad that is part of the antenna. It is in the
  model. Draw it; `openems_emit_chip_antenna_board` does not.
- How far to trust it: against 18 published efficiencies the model is 1.3 dB rms off, reads the two
  small 868/915 MHz boards 2 to 3 dB low and one 60 mm board 3 dB high, and holds less width than the vendor on 15 of 17 boards
  (`design/ceramic_antenna_match_1086_2027-01-01.md`). `s11_worst_db` is a guide, not a return loss.
- `openems_chip_antenna_check` still owns the static rules: clearance, corner, matching slots.

## 3. Reading the result

- `best.control.checks` — read first. `no_dropped_primitives` (the engine
  simulated what you drew), `feed_and_short_touch_the_radiator` (SR-991: a
  disconnected radiator still returns a plausible Zin), `matched_at_f0`,
  `arm_within_synthesis_bracket` (the closed form's centreline quarter-wave
  bracket, widened by the limb copper a fold hides, SR-836, and by one trace
  width at each end, SR-2261 — a wide trace at a long height can converge
  just past the thin-trace limit; since SR-2964 its upper edge is a free-space
  λ0/4 with no share for the height, because LTE mid's tuned arm shortens
  only ~0.2 mm per mm of height and a correct 14 mm arm failed `λ0/4 − H`),
  `counterpoise_as_declared` (SR-2194), and
  the η_rad floor: `radiation_efficiency_high_on_lossless_substrate` (≥ 0.70)
  on PEC + a lossless block, `radiation_efficiency_with_declared_loss` (≥ 0.40,
  SR-2365) once tan δ or σ is declared. The lossy 0.40 is **measured** (SR-2412,
  `design/openems_2412_lossy_floor_2026-11-08.md`): matched IFAs from 820 MHz
  to 5.5 GHz at tan δ 0.01–0.03 read η_rad ≥ 0.81, the SR-583 rig break reads
  −0.08. Poor-but-physical solves — electrically small folds (0.49–0.71), a
  near-shorted feed (0.50), tan δ 0.10 (0.62–0.71), a detuned arm (0.86) —
  PASS it: η_rad is P_rad / P_accepted, so the check cannot see a mismatch;
  `matched_at_f0` fails every one of them. A lossy pass says the rig is not
  broken, not that the antenna is efficient.
- **`radiation_efficiency` (η_rad) EXCLUDES mismatch — read
  `total_efficiency` for "how efficient is it" (SR-2504).** η_rad is
  P_rad / P_accepted; `best.metrics.total_efficiency` is
  η_rad · (1 − |S11|²) = P_rad / P_offered, with `mismatch_efficiency`
  (1 − |S11|²) and `s11_lin` beside it, all at the pattern's frequency. The
  same three sit in `metrics_at_resonance`, re-read at f_res (SR-1183's rule).
  Compare a datasheet's or chamber's "efficiency" with `total_efficiency`,
  never with η_rad: the SR-2412 detuned arm reads η_rad 0.864 and
  `total_efficiency` 0.46. It is **reported, not gated** — whether to gate it
  is SR-2504's open decision (`design/openems_2504_total_efficiency_2026-11-08.md`
  has the SR-2412 rows); until then `matched_at_f0` is the mismatch check. On a
  chip-antenna result the block is the RAW port's (no matching network).
- `best.resonance` — `f_res_hz`, `detuning_pct`, `s11_at_f0_db`,
  `bw_10db_hz` and its edges, `r_at_res_ohm`, `z_at_f0_ohm`, `f_res_from`
  (which feature was read: an `s11_minimum`, an `im_z_series_crossing`, or a
  window edge — the last is a property of the window, not the antenna, SR-836).
- `coverage` (SR-2192) — `best`'s coverage of the declared band at the bar:
  `covered_spans_hz` / `uncovered_spans_hz` with interpolated edges,
  `covered_frac`, `worst_db` at `worst_f_hz`, `edges_at_bar_hz` around f0 and
  `summary`. The same block is on every `history` row (`covered_frac`,
  `worst_db`) and on the gate (`coverage`). `bandwidth_at_bar_hz` and its
  edges run past the band to where the match ends, so edges minus band is the
  detuning margin; `bandwidth_clipped_by_sweep` marks a lower bound (#287).
  `match` — `on_frequency`,
  `bar_met_at_f0`, `r_within_tol`, `band_covered`, `met`.
- The series reactance: `z_at_f0_ohm` is `[R, X]`; `resonance.x_at_res_ohm`
  is X at the dip, the number the arm cannot fix. An ideal series element at
  the port cancels it at one frequency (`ifa_coverage.series_element_for_x`:
  +j35 Ω at 2.44 GHz is a 1.86 pF series C); the geometric knob is the arm
  height (`scripts/openems_2192_x_sweep.py`: −11 Ω/mm at 2.44 GHz on 1.6 mm
  FR4, `design/openems_2192_*.md`). `tune_height=True` (SR-2272, with
  `tune_tap=True`) steps `height_mm` by ΔX / slope within `height_max_mm`;
  `height_steps` / `height_law` record it and every `history` row names the
  `knob` that moved. The slope is each step's own secant: X before the move
  against the pass right after it, at the same tap (#115). A tap step at the
  new height moves X too; round 9 C read "+8.9 Ω/mm, wrong sign" across one,
  where its step's own pair was −1.2 Ω/mm. `height_law.pass_secant_ohm_per_mm`
  keeps the old pass-to-pass number as a record. **The first step's −11 Ω/mm
  prior is used at 2.4–2.5 GHz only (#515).** Outside it no X-driven step is
  taken: `height_steps` records `slope_from: "none"`, the stop reason names the
  series element, and `height_hint` suggests no height. On the LTE mid board at
  1.94 GHz X at the dip *rises* with height, by 4 to 6 Ω/mm
  (`design/openems_515_dxdh_lte_mid.md`); above 2.5 GHz and
  below 1.9 GHz nothing has been measured. That sweep also re-solved round 9 C's
  step, and its −1.2 Ω/mm did not reproduce. The coverage step below is not
  affected. The height only steps while the objective is unmet, so a
  search that converges first leaves `height_steps` empty and the
  `series_reactance_zeroed_at_the_dip` check is waived on the objective
  (`waived_by`, residual X recorded), not failed (SR-2464). Since SR-2776 it
  also steps on a **band-coverage miss**: when the tap has stopped, X is in
  tolerance and the declared band is not covered, the height goes UP 25 %
  (to `height_max_mm`) for bandwidth — a taller arm has a lower Q. That
  step carries `driver: "coverage"` and is graded on the next pass's covered
  fraction, so coverage that falls stops the climb. Round 7 C stopped at
  10 mm of a 13 mm allowance with the band 90.8 % covered and was refused
  at 96.37 %; round 6 C, at 12.38 mm, passed. **On a wide band, grant the
  headroom** (`height_max_mm`) the packaging allows. With it off,
  `height_hint` names the knob when X or the band is what is left.
- `best_pick` — which solve `best` is and why (SR-2193). `converged` means on
  frequency **and** matched; `stop_reason` says what ended the search.
- `mesh_bias` — the cell the result was read on and the shift it is expected
  to hide; `exceeds_tol` means `converged` is a coarse-rig statement (SR-2189).
  `polish.mesh_shift_pct` is the measured rig disagreement.
- `resolution` — the sweep grid used, whether it was raised for your
  `tol_pct`, and `mesh_limited` (SR-2198).
- `scaling_law` — the fitted arm law; `tap_law.r_ceiling_ohm` is the largest
  R the tap can reach on this geometry — below 26 Ω (the −10 dB window's lower
  edge) no budget matches it: more counterpoise or height, not more solves.
- `lumped_match` (SR-2415) — present when the objective was not met (not
  converged, band not covered, or the bar missed at f0): the **second match
  knob**, an L network at the feed computed from the kept solve's own
  `Z(f0)` with the SR-95 synthesizer (two E24 0402 values, both orientations,
  both signs) and cascaded over the solve's retained sweep — `bare` vs
  `matched` `s11_at_f0_db` / `covered_frac`, the matched window, `residual`
  (`R` is brief B's case: X ≈ 0, R ≈ 100 Ω, one tap step from the 5 Ω stub
  mode), `network.q_loaded`, every `candidate`. Arithmetic, no solve. It is
  a knob you turn, like the height: `verify_match=True` spends ONE solve on
  the verdict mesh and grades the network on it with the gate's rules
  (`lumped_match.verified.gap_db_at_f0`, `matched_verified`);
  `emit_match=True` puts the two parts on the emitted board at the feed port
  (`board.match`; the Value fields are the BOM lines) and the gate then
  grades it `match: "lumped"` with `bare` beside it. The elements are ideal
  (no ESR, SRF or pad parasitics) and sit at the port's reference plane, not
  in the field solution — SR-2251 measured an in-FDTD 3.1 nH element reading
  as a wire on 0.30 mm cells. Measured on B:
  `design/openems_2415_lumped_match_2026-11-05.md`.
  `lumped_match.robustness` (SR-2625) grades the same network on the sweep
  shifted ±3 % in frequency, the scale on which the gate's antenna differs
  from the tuner's; `fragile` (worst coverage under half the nominal) adds
  FRAGILE to `detail`, and `emit_match` then leaves the board bare with a
  warning. Round-5 E is the case: a Q-3 match on an unconverged tune
  predicted 100 % and the gate read 0 %; ±3 % keeps 5.9 %, against 79–95 %
  for the other matches rounds 4–5 emitted.
  `lumped_match.loses_coverage` (SR-2775) is true when a declared band is
  covered LESS behind the match than bare; `detail` says LOSES COVERAGE and
  `emit_match` leaves the board bare with a warning, as for FRAGILE. A match
  that tunes f0 deep can still narrow the covered window: round-7 D's took
  41.2 % bare to 24.8 % (gate 40.5 → 24.3 %), with `fragile: false`.
  The tuner and gate also disagree on impedance at a fixed frequency, which
  a match multiplies by its transformation ratio: `robustness.gain_min`
  (SR-2763) is the worst coverage gain over bare with a constant ±2.5 Ω error
  added to the sweep in 12 directions, and `gain_holds: false` adds
  UNRELIABLE GAIN to `detail` and leaves the board bare. Round-6 D is the
  case: a 13 → 50 Ω match predicted 63.4 % (bare 46.2 %), and the gate read
  44.5 % (bare 45.0 %); the gate's 0.9 − 4.1j Ω offset at f0, added to the
  tuner sweep, reproduces it. The 2.5 Ω is fitted on seven boards and the
  margin is thin (worst gain −3.5 points on round-6 D, +1.4 on round-5 C).
  One exception (#513): a match that covers the whole band at the bar on the
  sweep and at every point of that ring (`robustness.holds_bar`) is kept when
  the bare port misses the bar as solved (`bare_meets_bar: false`), even with
  `gain_holds: false`; `detail` then says HOLDS THE BAR. Round-10 E is the
  case: bare 93.9 % (the gate refused it at 93.2 %, worst −9.88 dB), matched
  100 % with −19.14 dB worst on the ring, but a worst gain of 0 because a bare
  port that close to the bar passes somewhere on the ring.
  Gated once with the match on the board: pass, 100 %, worst −18.70 dB (bare
  in the same solve: 97.6 %, −9.95 dB, refused). That is 0.44 dB shallower
  than the ring's worst: Z(f0) moved 3.3 Ω between tuner and gate, more than
  the ring's 2.5 Ω, so the ring is a scale and not a bound.
  `matched.margin_db` (#114) is how far the predicted worst point sits inside
  the bar (negative: short of it; at f0 without a band). `thin_margin` is
  true when the prediction meets the bar but the same ±2.5 Ω ring takes it
  below (`robustness.margin_db_min` < 0). `detail` then says THIN MARGIN, and
  `emit_match` **still emits** the match, with a warning, because bare covers
  less. Round-9 C is the case: −6.57 dB predicted at a −6 dB bar, −5.63 dB on
  the gate. Every distinct board of rounds 4–9 that predicted the bar met
  behind a match that was not FRAGILE:

  | board | bar | predicted worst | margin | ring margin | gate worst | gate − predicted | gate |
  |---|---|---|---|---|---|---|---|
  | B, round 4 | −10 | −10.48 | 0.48 | 0.00 | −11.28 | −0.80 | pass |
  | B, rounds 5–8 | −10 | −12.45 | 2.45 | 2.05 | −13.71 | −1.26 | pass |
  | B, round 9 | −10 | −13.66 | 3.66 | 3.23 | −13.51 | +0.15 | pass |
  | C, round 6 | −6 | −7.98 | 1.98 | 1.23 | −7.35 | +0.63 | pass |
  | C, round 8 | −6 | −7.29 | 1.29 | 0.48 | −6.74 | +0.55 | pass |
  | C, round 9 | −6 | −6.57 | 0.57 | **−0.06** | −5.63 | +0.94 | **refused** |

  The gap is signed: the gate read B *better* than predicted in rounds 4–8
  and C worse every time. So there is no dB floor; 1.0 dB would also flag
  round-4 B, which passed. The evidence is thin (one refusal, and round-4 B
  sits at exactly 0.00), which is a second reason it warns and does not refuse.
  To check a refusal or an applied match against the gate, read the gate's
  own sweep: the gate writes it to `<board>.antenna_zin.json` (`zin_path`
  on the verdict, SR-2951), and `antenna_gate.load_zin_sweep(pcb, "AE1")`
  returns it with `stale` set if the board has changed since the solve began,
  and `rig_reasons` when the run is not one to read (#636). Round-8 D
  was checked by hand from the solve directory: the refused 2.2 nH + 51 pF
  match buys 15.4 % on the gate's sweep (predicted 14.3 %), a real gain,
  too small to pass.
  **Real parts (#82, #150, SR-3394).** `parts_model="typical_0402"` on
  `openems_synthesize_ifa` and `openems_antenna_gate` uses real 0402 parts (the Coilcraft 0402HP equivalent
  circuit, a GJM15-class C with 0.32 nH ESL and 0.22 Ω ESR), the pad C at
  each node and the shunt part's ground via, both computed from the stackup
  (0.04 pF and 0.72 nH on 1.0 mm FR4). The result is `lumped_match.real_part`,
  `ideal` and `typical` side by side. It is flagged `sensitive` (REAL-PART
  SENSITIVE in `detail`, a gate warning) when the two verdicts differ, when
  the antenna-plane |ΔZ(f0)| is over 2.5 Ω, or when a part's SRF is below
  1.5 × the top of the band. On the **gate it is report-only**: `passed` is
  the ideal grade. It is the gate's default since #990 (`"ideal"` drops it), the tuner still
  picks ideal parts unless asked. Read it at 5 GHz. On r9 wifi5 the gate's −13.51 dB PASS becomes
  −11.99 dB with the parts alone, −9.71 dB with the 0.04 pF pad alone, and
  REFUSED at −7.59 dB with both and the via. Below 2.5 GHz the pads and via
  alone are worth about 4–10 Ω, so most lte_mid matches come out
  `sensitive` by the |ΔZ| trigger while their verdicts hold.
  On the **tuner the pick itself goes through the real parts** (#150): every
  pair within ±3 E24 steps of an ideal candidate, capacitors under 10 pF on
  the 0.1 pF grid they are sold on, ranked on the power that reaches the
  antenna (`matched.delivered`: mismatch and the parts' own loss together).
  Never on |S11|, which through lossy parts buys LTE-low coverage with 3 dB
  burnt in the inductor. `matched`, `robustness`, `verified` and `emit_match`
  then read the real-part grade, and `real_part.ideal_pick` is what ideal
  parts would have chosen. On the wifi5 boards that is 0.51 pF + 3 nH, which
  covers 56–62 % with real parts, against 94–100 % for 1.3 nH + 0.2 pF. Checked
  on the round-9 boards' own gate sweeps, which the pick did not see: wifi5
  passes with ideal and real parts, and lte_mid, refused at −5.63 dB, passes
  at −7.07 dB ideal. **Pass it whenever you emit a match**, and always above
  3 GHz. `emit_match` leaves the board bare when the match delivers no more
  than the bare antenna (NO GAIN); a match the two models disagree on is
  emitted with a REAL-PART SENSITIVE warning, because bare covers less.
  ORDERING in `detail`, and `stock_note` on a `board.match.parts` row, say when
  a value is not sold in the high-Q family, in either model. A pi or T footprint, or one
  part instead of two, is `tune_antenna_match`'s search.
  Measured: `design/openems_150_real_part_search_2026-12-25.md`.
- `tap_reach` (SR-2381) — present only when the FOLD bounded the tap (a SR-1094
  limb-bounded step or segment cross): `wanted_arc_mm` (what the tap law
  asked for), `segment_arc_mm` / `first_segment_mm` (what the fold lets it
  reach), `r_max_on_segment_ohm`, and `remedy` — the fold whose first segment
  holds the want inside the declared edge — the fewest-limb such fold, at
  the current amplitude first, then at the edge-filling one (SR-2411); if the
  CURRENT fold already holds the want it is kept, `kept_current: true`
  (SR-2443) — (`covers`, `fold`, `candidates`, computed without a solve), or the second
  knob when none does. A
  non-converged run leads `stop_reason` with it. Absent on a straight arm:
  there a match the tap cannot reach is the counterpoise's, not the fold's.
  The fold stays your call (a different fold is a different antenna).
- `loss_model` — what the solve carried (`lossless`, `pec_conductor`); the
  far-field numbers inherit it. `farfield_at` says which frequency the pattern
  was evaluated at (SR-1183: f0 vs the measured resonance differ by 0.8 dB).
- On the gate: `match` says which figure the verdict IS — `"none"` on a
  bare feed, `"lumped"` on a board carrying its L match (`matching="board"`,
  the default; `passed` / `s11` / `coverage` are then the matched port's and
  `bare` keeps the raw one, SR-2415). The eval grader records `passed_on`;
  whether a lumped PASS counts is the scenario's `lumped_match_allowed`
  (default true). `s11.in_band_max_db` against the bar, `nearest_feature`
  against `resonance_tol_pct`, `resonance` (the |S11| dip when there is a
  genuine one; its `detuning_pct` is what a retune corrects, #359), `refused_on` (`rig` vs `antenna`), `engine_health`,
  `timestep_budget`, and `mesh_cell` (SR-2274) — the cell the verdict was read
  on, `lambda_over_cell`, the rule's cell, every re-mesh the budget clamp
  spent (`attempts`) and the `cell_at_rule` control.
  `engine_health.dropped_primitives` is board copper that owned no cell:
  since SR-2624 a non-empty list refuses with `refused_on: rig` ("engine
  health: openEMS dropped …"), except copper on a matched board's
  source-side net (`RF_IN`), which sits behind the reference plane and is
  recorded in `warnings`. The exporter no longer draws a pad lying wholly
  inside other copper (`summary.pads_covered`, SR-2624) or, for PEC copper, a
  via annular pad inside it (`summary.via_pads_covered`, SR-3029): the two
  benign drops measured. Nothing is excused by name.

## 4. Sharp edges

- The synthesizer's green is not the gate's: tune and gate are different rigs.
  Since SR-2189/SR-2206 the polish grids the gate's way and the two agree to under
  1 %; before, the gate read +5–7 % higher. The gate on the emitted board is
  the oracle.
- Coverage is graded on the tuner's own sweep grid (`resolution`), with the
  edges interpolated between points; the gate on the emitted board is still
  the oracle for the number you ship (SR-2192). Without `band_hz` nothing ranks
  on coverage — `best` is the SR-2193 match-at-f0 pick.
- Leave the gate's `min_gap_mm` at its 0.10 default. The CFL floor merges
  mesh lines closer than it, so it moves copper edges by up to that much.
  Measured on brief D's 0.5 mm meander (SR-2304):
  - at 0.25 the limbs mesh 17 % narrow to 42 % wide;
  - with the rule cell, the dip moved −33 MHz;
  - with a 0.5 mm cell, band coverage went from 40 % to 0 %;
  - each knob alone left an in-band match.

  The gate now reports `mesh_floor` and warns when the floor exceeds ¼ of the
  radiator's narrowest drawn trace.
- `openems_simulate` now returns exactly `n_freq` points (SR-2197); older
  results were strided to ~60 whatever was asked.
- A client cancel is answered at once (SR-2202) but the solve runs on in the
  server (SR-2191); do not start another expecting the box to be free.
- Claude Code truncates tool descriptions at 2048 characters (SR-2196); the
  openEMS tools put their ⚠ warnings in the head, but the measured tables are
  past the fold — this document is where they live.
- The counterpoise in the model is a bare rectangle: a battery, a shield can
  or a hand beside the antenna detunes it.
- On a short arm (5 GHz and up with a 0.6 mm trace) the tap can run out of
  copper before R reaches 50 Ω: the layout needs `feed_frac × arm_mm ≥
  trace_width_mm + 0.2 mm`. Since SR-2321 the tuner clamps the tap and the arm
  at that floor and stops with `best` kept (`tap_steps[-1].floor_clamped`,
  `stop_reason` names SR-2321) instead of returning `ok: false`; R still above
  the window there is the radiator's — narrow the trace, raise `height_mm`,
  or widen the counterpoise, then re-tune.
- Chip antennas: the catalog is identification only (SR-1100); the surrogate
  solve is comparative, calibrated on resonance only (2450AT18 −0.9 %), and the
  return-loss bar is not met by the un-tuned surrogate (0.85 dB against the
  vendor's 9.5 dB; SR-2223, lane B3 is SR-2226): do not read a chip's |S11|.
- Full lists: `LIMITATIONS.md` sections "openEMS antenna tuner vs gate",
  "Chip antenna on the user's board", and the SR-583 / SR-767 bullets.

## 5. Box etiquette

- **openEMS is a serial resource.** One solve at a time on a box; every solve
  here takes `flock /tmp/silkroute-openems.lock` around the engine. Never run
  one alongside another agent's solve or the nightly solver lane.
- **Gate on the nightly `openems-solver` JOB, not the clock.** It was booked
  as 13:00Z–17:30Z, but it queues behind the other heavy lanes and its start
  drifts (10-29: 15:53Z; 11-04: 16:41Z), and it runs 5–7 h. Check
  `python kicad_mcp/ci_solver_job.py` (exit 1 + the reason while the job is
  live; `--wait` blocks until it is gone, SR-2377) before a solve chain, and
  again per solve in a long one. It reads the flock the job's pytest step
  holds on `/tmp/silkroute-openems-solver-job.lock`, so it needs no network.
  The calibrate/sweep scripts refuse inside the old window and while the job
  is live; `--wait-for-window` waits instead.
- `sim_dir`: pass a directory you own under your scratchpad — each solve is a
  subfolder inside it (`tune_i0`, `polish_i0`, SR-2366), and every `history` row
  records `wall_s` / `engine_s` even after its folder is pruned and
  `solver_time` totals them (`wall_s`, `engine_s`, `by_rig`); with `keep_sim_dirs`
  defaulting to `best`, a tune leaves one solve's files behind. Without
  `sim_dir` the solver removes each directory as it goes and nothing is
  recoverable after a dropped call.
- Costs add up: the six-brief eval was 56 solves and 88 min of engine time
  plus an hour lost to two aborts. Plan the gate (the expensive call) once per
  candidate, not per iteration.
- **An eval round needs the box quiet for its whole length** (#117), not only
  at each scenario's start: run no test suite or other solve beside it.
  Round 9's A started at load 2.1, the box then filled to 66, its gate ran at
  21 MCells/s (183 on a quiet re-run, which passed) and the session timed out.
  `run_scenario.py` now samples the load every 60 s into `meta.json`
  (`box_load`), and the scorecard's `harness.infra_suspect` names the reason
  when a solve of 1 M cells or more ran under 30 MCells/s, or the median load
  reached the core count. The verdict does not change. `evals/report.py
  --trend` marks the run `!infra`: count a suspect FAIL as an infrastructure
  loss and repeat it. A clear flag is not proof of a quiet box: round 9's D
  also passed on a re-run, and its solver speed alone does not flag it.
  To check for a solve before a run, use `python evals/box_health.py --watch 60`
  (#516): exit 0 none seen, 1 one is running, 2 unknown. `pgrep openEMS` finds
  nothing, because the engine runs inside the calling Python process. The check
  sees a running engine only: a tuning loop shows nothing between two solves,
  hence `--watch`, and the shared lock is still what keeps two solves apart.
  `box_load.openems_max` in `meta.json` is the same count: the most solves
  seen at once, `null` where the box cannot tell.
- **The client's idle clock.** Claude Code aborts a stdio MCP call after
  1800 s without a response *or a progress notification* (its
  `CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT`; a per-server `"timeout"` in the MCP
  config raises it). The server heartbeats progress every 20 s through a
  solve (SR-2191), and since SR-2257 the heartbeat actually arrives: the engine
  redirects fd 1 into its log for the length of `fdtd.Run`, and until SR-2257
  that fd was the transport, so every heartbeat and every reply sent during
  a solve — a 1 ms `openems_status` included — went into the engine log and
  the client saw silence (the 2026-10-26 run: a 37-minute synthesize aborted
  at 1800 s, then the status call aborted at 1800 s too). A server older than
  SR-2257, or one run with `KICAD_MCP_PROTECT_STDOUT=0`, needs
  `CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT=0` on the client; `evals/run_scenario.py`
  sets the per-server timeout to the scenario's budget regardless.
- `openems_status` during a solve is answered at once — the solve runs in a
  worker thread, the server is not single-threaded on a tool call — and
  reports it under `solve_in_progress`. If the reply does not come back
  within seconds, the server is pre-SR-2257 (above), not busy.

## 6. Measured numbers moved out of the tool docstrings (SR-2196)

`openems_synthesize_ifa` at its defaults (FR4 0.8 mm, 5 mm height, 40 × 30 mm
counterpoise): arm 18.87 → 22.71 mm in 2 solves, |S11| at 2.45 GHz −36.3 dB,
Zin 48.6 − 0.5j Ω, −10 dB bandwidth 294 MHz (2.321–2.615 GHz, all of the
2.4 GHz ISM band), directivity 2.20 dBi, η_rad 0.987. The rig-dependence
ladder (SR-2189): the gate reads +2.2 % above a 1.5 mm-cell tune at 2.44 GHz and
+1.6 % above a 0.5 mm-cell tune at 5.5 GHz; the polish grids the gate's way
(SR-2206) and the residual is under 1 %. Sub-GHz the λ/30 background mis-reads an
868 MHz resonance by ~2.3 % (SR-1127), and a board tuned on it read −4.65 /
−5.48 dB in band on the gate against a −6 dB bar. The dielectric models agree
on tan δ across an antenna's window but not on the answer: 4 points of η_rad
and 0.30 dB of realized gain apart on the SR-744 fold (SR-1183). The gate: a
60 × 34 mm 2-layer tag at 2.45 GHz meshes to ~9 M cells and solves in an hour
or two at the 90 k-step cap; the conductor model is ~8× smaller an effect than
the laminate (0.08 dB in band, 3.85 points of η_rad on the SR-744 fold, SR-1345).
Case E of the eval (LoRa 915, 6-limb fold on 60 × 90 mm): −10.21 dB at f0 with
R = 94.6 Ω, −10 dB band 906.1–929.6 MHz, 902–906 MHz uncovered (SR-2192).

## 7. Where the detail is

`design/openems_583_ifa_generator_2026-07-31.md` (IFA generator),
`design/openems_583_antenna_keepout_rules_2026-07-31.md` (static rules),
`design/openems_744_meander_closeout_2026-08-23.md` (meander),
`design/openems_837_feed_tap_2026-08-05.md` (tap),
`design/openems_1127_rig_calibration_2026-08-23.md` (rig calibration),
`design/openems_767_antenna_gate_2026-08-22.md` (gate),
`design/openems_2223_chip_antenna_surrogate_2026-10-24.md` (chip surrogate),
`design/openems_2192_band_coverage_2026-10-26.md` (band coverage, the R
tolerance and the series-reactance sweep); the eval itself is summarised on
tracking issue SR-2201.
