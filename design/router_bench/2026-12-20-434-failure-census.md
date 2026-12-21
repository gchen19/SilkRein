# #434: why the D3 `pr50` misses miss

A census of the saved DRC reports from the #141 run
(`2026-12-14-141-pcbworld-d3-pr50.md`: 50 boards, four arms, one route each), then a
small re-route probe. Nothing in the bench was re-run for the census.

## Result

- **Most net-new errors are copper the board's own rules permit.** Each net-new error
  on routed copper was put in one class:

  | arm | rule gap | router defect | open items | rule-gap share of errors |
  |---|---|---|---|---|
  | `ext:trouting` | 290 | 6 | 0 | 98 % |
  | `krt_pin` | 315 | 85 | 8 | 79 % |
  | `trouting_then_krt` | 323 | 96 | 5 | 77 % |
  | `fr` | 144 | 93 | 37 | 61 % |

  - **Rule gap**: the router kept every rule it was given and KiCad still flags the
    copper. Two causes cover all of it:
    - `solder_mask_bridge`: a track or via keeps its net-class clearance to a pad of
      another net and sits inside that pad's solder-mask opening, because the opening's
      margin is wider than the clearance (typically 0.2 mm against 0.15 mm). 870 of the
      886 routed-copper bridges have no clearance error on the same pair of items; the
      other 16 are one hybrid run on one board.
    - `annular_width`: a via built to its net class, where the class's own ring is
      under the board's minimum (0496: 0.46 / 0.30 mm via, 0.08 mm ring, minimum 0.1).
  - **Router defect**: a rule the board states and the router or its adapter broke:
    hole clearance (KRT 45, hybrid 50), clearance (KRT 34 on two boards), board-edge
    clearance (Freerouting 28 on seven boards), a via smaller than its net class.
- **All seven boards no arm routes clean are rule-gap boards.** On every one, at least
  one arm has rule gaps as its only miss.

  | board | mask margin (mm) | min class clearance (mm) | pad-local margins (mm) | arms whose only miss is a rule gap |
  |---|---|---|---|---|
  | 0004 | 0.200 | 0.152 | 0.508 x3 | all four |
  | 0021 | 0.200 | 0.006 | none | Trouting, Freerouting |
  | 0144 | 0.150 | 0.200 | 3.0 x1 (battery clip) | all four |
  | 0344 | 0.200 | 0.200 | 1.0 x3 (pads with no net) | Trouting, KRT |
  | 0376 | 0.200 | 0.152 | none | all four |
  | 0496 | 0.100 (+0.1 web) | 0.152 | 0.2 on one IC | Trouting |
  | 0599 | 0.203 | 0.150 | none | Trouting, hybrid |

- **Closing the gap with a net-class clearance turns four of the seven clean.** The
  probe routes each board through `route_with_intent` with an empty intent (`base`)
  and with net classes whose clearance is raised to the mask margin + 0.01 mm and
  whose via ring is raised to the board minimum (`rulefix`). Both are graded under
  the board's **original** rules, net of the stripped board. Cells are
  unconnected / net-new errors.

  | board | KRT base | KRT rulefix | Trouting base | Trouting rulefix | intent clearance |
  |---|---|---|---|---|---|
  | 0004 | 0 / 2 | **0 / 0** | 0 / 2 | **0 / 0** | 0.21 |
  | 0021 | 0 / 8 | 0 / 1 | 0 / 5 | **0 / 0** | 0.21 |
  | 0376 | 0 / 14 | **0 / 0** | 0 / 52 | **0 / 0** | 0.21 |
  | 0599 | 1 / 149 | **0 / 0** | 0 / 129 | **0 / 0** | 0.22 |
  | 0344 | 0 / 8 | 0 / 11 | 0 / 8 | 0 / 10 | 0.21 |
  | 0496 | 7 / 150 | 55 / 58 | 0 / 92 | 55 / 0 | 0.31 |
  | 0144 | not run: its bridges come from one 3 mm pad-local opening | | | | |

  - Track length moves by under 3 % on the four boards that turn clean; 0599 gains
    14 to 18 vias.
  - 0599 is one of the two boards the #141 note lists as leaving nets open for every
    arm. Trouting had already connected it; with the clearance raised it is clean on
    both arms.
  - If those four counted, the virtual best over `pr50` would be 47 of 50, against 43.
    This is a projection: the raised clearance was not run on the 43 boards that are
    already clean.
- **A class-wide clearance is the wrong tool for the other three.** The opening that
  matters belongs to a few pads: 1 mm on three no-net pads (0344), 0.2 mm + web on one
  IC (0496), 3 mm on a battery clip (0144). Raising every net's clearance to that
  either does nothing (0344, where the class was already at the global margin) or
  leaves the board unroutable (0496: 55 open at 0.31 mm). What these need is the
  opening itself as an obstacle for other nets, per pad.

## What this means for #143 and #144

- **The largest gain needs no LLM and no tuning.** The mask opening of every pad and
  the board's minimum annular ring are in the board file. A deterministic pre-route
  step can hand them to each router (pad shapes grown to their openings for other
  nets; class vias clamped to the minimum ring). The probe did this crudely through a
  net class and already recovers four boards.
- **#143's report should name the class of each error.** A patch loop is the wrong
  place to rediscover, board by board, that the clearance is under the mask margin.
  With the rule gap closed upstream, what is left for a patch loop on `pr50` is small:
  open nets on two boards and the router defects below.
- **#144 cannot move the rule-gap errors.** No cost or pass-count knob tells a router
  about an opening it is never shown. Its headroom on `pr50` is the open nets
  (Freerouting 37 items on four boards, KRT 8 on two).
- **Router and adapter defects are their own fixes**, none of them intent:
  hole clearance on KRT (six boards) and Trouting (four), KRT's clearance errors on
  0048 and 0069, Freerouting's board-edge clearance on seven boards, and vias smaller
  than their class.

## Limits

- One route per arm, both in the bench and in the probe. The probe's `base` arm
  reproduces the bench's error kinds on every board, but its KRT arm is
  `engine="krt"` through `route_with_intent`, not the bench's `krt_pin`.
- The probe ran KRT and Trouting only (no Freerouting), on a loaded machine; no route
  hit its 600 s budget.
- "Rule gap" for a bridge is read off the report: no clearance, short or crossing
  error on the same two items. Distances were not re-measured from geometry.
- The 0.01 mm added to the margin and the choice to add the mask web are guesses that
  worked on four boards, not a derived bound.
- 0021's net classes are not credible (0.006 mm clearance, a 0.013 mm via drill, which
  is also the board's stated minimum hole). They look like a unit slip in the source
  board or its conversion; that was not investigated.

## Method

    route_failure_census.py census --work <the #141 run's work dir> --json census.json
    route_failure_census.py probe  --work <same> --out <dir> \
        --boards 0004,0021,0344,0376,0496,0599 --engines krt,trouting

Net-new means a violation whose (type, item uuids) is absent from the stripped
board's report and that names a track, arc or via. Per-board classes and the probe
rows: `2026-12-20-434-failure-census/`. KRT 0.22.1 at fork pin 2b2e1514, Trouting 0.5.1,
KiCad 10.0.
