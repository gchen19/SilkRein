# SR-2733: does SR-2692's canonical DRC report make the solar cooperative finish repeat? Yes.

**2026-11-26.** Branch `feat/2733-…`, off `origin/main` @ `31b085e9`. That commit includes SR-2692 (PR SR-2714, canonical anchors for KRT's oracle DRC), SR-2970 (PR SR-2973, `budget_spent`) and SR-2971 (PR SR-2974, pass-cap memo pinning).

- Setup: KRT v0.22.1 at pin `2c56cd5f`, provisioned with `.github/provision_krt.py`. kicad-cli 10.0.
- The arm is the SR-2478 **batch** arm: the orchestrator's whole-residual cooperative finish (`krt_finish_residual` + `judge_finish_off_planes`), run on one saved Freerouting solar board. That board is the SR-2478 one, the router_bench cache `solar_charger-95056f64e1b99703/fr.rep0.kicad_pcb`, with pre_sha `cffa1e4a05541ef5`. Its SR-2478 canonical sha is `4ed1d7ffda8553d9`, 223 items, and its sha by this record's hasher is `7112b22ec41390e5`.
- **No Freerouting runs in this arm**, so the pass-cap memo cannot reach it. It was pinned off anyway (`SILKROUTE_FR_PASS_CAPS=off`; `fr_pass_cap.state()` = `off` is recorded in each row).
- The SR-2692 shim was on, which is the default (`SILKROUTE_DRC_ANCHOR_CANON` unset). There was one job on the box at a time. The two runs were about 11 h apart.
- `budget_spent` / `partial`: these are `autoroute()` result fields, and this arm calls the finish directly, so they do not exist here. The finish's own ledger reads `stage = krt_finished`, `timed_out = false` on both runs, with the 1800 s finish budget. No stage was cut.
- Copper hash: the sorted multiset of `segment` / `via` / `arc` blocks, uuids dropped, coordinates rounded to 1e-4, and each segment's endpoints put in a fixed order, as in SR-2796 (`script_copper.py.txt`).
- Raw rows, drivers and logs are in `2026-11-26-2733-coop-finish-repeat/`.

## Runs

| run | load start → end (mean / max) | wall s (probe / KRT finish) | finish copper | shipped copper | shipped u | shipped DRC errors | vias · track | adopted |
|---|---|---|---|---|---|---|---|---|
| B1 | 4.7 → 13.0 (7.6 / 14.6) | 453.8 (155.9 / 243.7) | `746a581aa71a02e7` · 2276 | `a09f33ead9cda43f` · 2144 | 66 | `starved_thermal` 11 | 250 · 2253.1 mm | yes |
| B2 | 6.4 → 62.2 (30.8 / 63.7) | 913.0 (266.6 / 546.5) | `746a581aa71a02e7` · 2276 | `a09f33ead9cda43f` · 2144 | 66 | `starved_thermal` 11 | 250 · 2253.1 mm | yes |

The DRC errors come from a refill and DRC of the shipped board under the pre board's rules. The Freerouting board alone has `starved_thermal` 14. "added" was `{}` in both runs.

Shipped opens, kicad-cli's report as written (unconnected_items descriptions):

| run | raw | raw, sorted | after `drc_anchor_canon.canonicalize` |
|---|---|---|---|
| B1 | `89636f072317563b` | `679670b00a4a90bd` | `1bee82f18087eb3e` (62 of 66 canonical, 4 kept raw: `same_cluster_in_our_model`) |
| B2 | `aa4e6df49d085ec7` | `a8645695e9af78cc` | `1bee82f18087eb3e` (same) |

**Verdict: identical copper.** The finish board and the shipped board match block for block, at load 7 and at load 31–64, and the canonical open list matches. The two `.kicad_pcb` files are not byte-identical, because items are written in a different order. The same finish net list was used in both runs: 61 nets, with `needs_placement = [BQ25622_CE]`. The same 16 closures were rolled back.

Compare SR-2478's "after" rows: the same saved board, 4 runs before SR-2692, gave 3 distinct boards (221–225 vias, 1991–2052 mm) at the same 66 unconnected. The KRT pin is newer here, so that is context, not a control arm.

## Where KiCad still varies, call by call

Every `pcb drc` that KRT made through the shim was teed (`script_teecli.sh.txt` stands in as the shim's "real" kicad-cli). The tee kept kicad-cli's raw report and the refilled board it graded. `script_teecmp.py.txt` then re-ran the canonicaliser on each pair (`teecmp_B1_B2.jsonl`). There were five calls per run: 000–001 belong to the diagnosis probe, and 002–004 are the finish's plane-finalize oracle on `fin.kicad_pcb`.

| call | graded copper | stored fills | raw opens | canonical opens |
|---|---|---|---|---|
| 000 (probe) | same | **differ** | differ | **differ: 1 of 147** |
| 001 (probe) | **differ: 1 block (+VSYS / GND)** | differ | differ | **differ: 1 of 144** |
| 002 (finish) | same | same | same | same |
| 003 (finish) | same | same | differ | same |
| 004 (finish) | same | same | differ | same |

- **In the finish, SR-2692 does its job.** At calls 003 and 004, kicad-cli's raw report differs between the runs on the same graded board, and the canonical report is identical. Those are the calls that fed KRT's repair links, and the finish copper did not fork.
- **In the probe, the leak is one GND fill-to-fill open.** At call 000 the graded copper was the same, but KiCad's refill wrote different fills (SR-2698): 2 289 446 vs 2 291 733 bytes, the same 101 polygons. The canonicaliser keeps that entry raw. It read `Zone [GND] on In1.Cu ↔ Zone [GND] on F.Cu` in B1 and `In2.Cu ↔ F.Cu` in B2. The probe's repair then differed by one block, and at call 001 the probe's own raw GND entry came back with its sides swapped.
- The probe's verdict did not move (same 61 finish nets), so nothing downstream saw this. It is filed as **SR-2983**: put raw entries' sides in a fixed order, anchor fill↔fill entries by island, or keep plane-net fill↔fill entries out of the probe's repair list.
- **The judge's own grade also shows refill noise.** The raw finish was graded with a refill and DRC of byte-equal copper, and it read `hole_clearance` 29 in B1 and 28 in B2. Those errors sit in closures that the judge rolls back in both runs, so the shipped board and its census are unaffected. This is SR-2698 again, on our side of the oracle.

## Not run

- **The end-to-end `autoroute(cooperative=True)` repeat** (Freerouting plus the finish). The batch arm isolates the finish from Freerouting's own run-to-run behaviour, and the memo pin (SR-2971) is what governs that side. For a repeat of the Freerouting side, see SR-2971's audit.
- **A shim-off control** (`SILKROUTE_DRC_ANCHOR_CANON=0`) on this pin. SR-2692's PR measured the forks with the shim off, and SR-2478 measured them with the old pin.
- **No code changed**, so there is no test, gate train or ratchet delta.
