# #446: derived pre-route rules on the D3 `pr50` subset

`autoroute(derived_rules=True)` (the default) stages a copy of the board in which

- every pad whose solder-mask opening is wider than the clearance other nets keep to
  it carries a `(clearance N)` override, N = mask margin + mask web + 0.01 mm;
- every net-class via whose ring is under the board's minimum is built at the minimum.

The copy is routed, the overrides are taken back out of the routed board, the
caller's project is put beside it, and the verdict is re-taken under the board's own
rules. A board that derives neither rule is routed exactly as before. Why these two
rules: `2026-12-20-434-failure-census.md`.

## Result

All 50 `pr50` boards through the `autoroute` tool, `derived_rules` off and on, one
route each, graded by `router_bench.grade` under the original rules and net of the
stripped board. Clean = 0 unconnected and 0 net-new errors.

| arm | clean, off | clean, on | newly clean | clean before, not after | same counts | other change |
|---|---|---|---|---|---|---|
| `trouting` | 39 (78 %) | **45 (90 %)** | 6 | 0 | 43 | 1 |
| `krt` | 33 (66 %) | **38 (76 %)** | 5 | 0 | 41 | 4 |
| either of the two | 40 (80 %) | **46 (92 %)** | | 0 | | |

- 27 of the 50 boards derive at least one rule; the other 23 take the unchanged path.
- **No board that was clean is not clean with the rules on.**
- The `trouting` off column equals the #141 bench's `ext:trouting` (39 of 50).

The seven boards no #141 arm routed clean (unconnected / net-new errors):

| board | KRT off | KRT on | Trouting off | Trouting on | what was derived |
|---|---|---|---|---|---|
| 0004 | 0 / 2 | **0 / 0** | 0 / 2 | **0 / 0** | 24 pads at 0.21 mm, 3 at 0.52 |
| 0021 | 0 / 8 | 0 / 1 | 0 / 5 | **0 / 0** | 22 pads at 0.21 |
| 0144 | 0 / 12 | **0 / 0** | 0 / 2 | **0 / 0** | 1 pad at 3.01 (battery clip) |
| 0344 | 0 / 8 | **0 / 0** | 0 / 8 | **0 / 0** | 99 pads at 0.21, 3 fiducials at 1.01 |
| 0376 | 0 / 14 | **0 / 0** | 0 / 52 | **0 / 0** | 87 pads at 0.21 |
| 0496 | 7 / 150 | 14 / 5 | 0 / 92 | 5 / 0 | 167 pads (0.19 to 0.31), Default via 0.46 to 0.50 |
| 0599 | 1 / 149 | 1 / 0 | 0 / 129 | **0 / 0** | 269 pads at 0.22 |

Six of the seven are clean on at least one arm. 0144 and 0344 are the two a
class-wide clearance could not fix in #434: their wide openings belong to one and
three pads.

## What did not improve, or got worse

- **0496 (a dense watch board) trades errors for open nets.** Trouting goes from 0
  open / 92 errors to 5 open / 0 errors, KRT from 7 / 150 to 14 / 5. Re-routing it
  with the mask web left out of the pad clearance gave the same copper, so the web
  term is not the cause. The larger via (0.50 mm against 0.46) on a board this dense
  is the likely one; that was not isolated.
- **0045 on KRT: 3 hole-clearance errors become 9.** The board was not clean before
  and is not after. The rule there is a 0.09 mm override on two pads; KRT does not
  model hole clearance (#434), and a slightly different route grazes more holes.
- **0021 on KRT keeps one `annular_width`**, a via KRT builds smaller than its class.
- **0599 on KRT keeps its one open net** (0 errors, from 149).

## What it costs

Route time summed over the 27 boards that derive a rule: Trouting 608 s off, 838 s
on; KRT 568 s off, 760 s on. The run shared the machine with other jobs, so read the
ratio (about 1.35), not the seconds. Part of it is the second grade the stage takes
under the original rules.

## Limits

- **Freerouting does not see the pad rule.** The DSN it routes from carries no
  per-pad clearance, so only the via ring reaches it. `derived_rules.not_held` names
  every arm this is true of (`freerouting`, `krt_then_fr`, any two-stage arm with a
  Freerouting stage). Not run here.
- One route per arm and board. `engine="best"` and the hybrid arms were not run.
- Under `engine="best"` the arms are compared on the staged board, where a very wide
  override (the 3 mm battery clip) can put two pads inside each other's clearance and
  add the same pad-to-pad errors to every arm. The final verdict is re-taken on the
  restored board; the choice between arms is not.
- The mask web is added to the pad clearance as a conservative guess. The only board
  that sets one (0496) routes identically without it.
- A pad with no uuid cannot be matched after routing, so it gets no override and is
  counted in `pads_without_uuid` (none on these 50 boards).

## Method

Stripped boards and baselines are the #141 run's. Each board: `autoroute(pre,
engine=<arm>, derived_rules=<off|on>, placement_preflight="warn", timeout_s=600)`,
then `router_bench.grade` on a copy with no project beside it and
`rules_from=<pre>`. `placement_preflight="warn"` because ten of these boards have
placement errors the default pre-check refuses to route; the bench routes them. Rows:
`2026-12-20-446-derived-rules/rows.jsonl`. KRT 0.22.1 at fork pin 2b2e1514, Trouting
0.5.1, KiCad 10.0. The A/B harness is a scratch script, not committed.
