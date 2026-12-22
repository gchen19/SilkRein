# #489: Freerouting gets the derived pad clearance as a pin clearance class

#446 stages a per-pad `(clearance N)` override so no other net's copper lands in a
pad's solder-mask opening. KRT and Trouting read it from the board; Freerouting
reads a Specctra DSN, and pcbnew's export carries no per-pad clearance, so the
default engine never saw the rule.

Freerouting 2.5.0 does honour a clearance class per pin in the placement scope:

```
(place J1 1000 2000 front 0 (PN "x") (pin 1 (clearance_class padclr210)))
```

A clearance class exists for every net class that has its own clearance rule, so
`pad_clearance_dsn.apply` adds, per distinct override, an empty net class
`padclr<µm>` plus a `class_class` pair with every other class (the larger of the
two clearances), and marks each overridden pin. An override that is not wider than
the pin's own net-class clearance is skipped. A board with no override leaves the
DSN byte-identical. `SILKROUTE_PAD_CLEARANCE_DSN=off` is the A/B switch.

## Result

All 50 `pr50` boards through the `autoroute` tool with `engine="freerouting"`, one
route each, graded by `router_bench.grade` under the original rules and net of the
stripped board. Clean = 0 unconnected and 0 net-new errors. 27 boards derive a
rule; the other 23 take the unchanged path and are counted once.

| arm | clean | fully connected | unconnected | net-new errors | `solder_mask_bridge` | route time |
|---|---|---|---|---|---|---|
| derived rules off | 36 (72 %) | 46 | 27 | 283 | 146 | 1325 s |
| on, no pin classes (before this change) | 35 (70 %) | 47 | 11 | 174 | 142 | 1441 s |
| on, with pin classes | **40 (80 %)** | 46 | 21 | **36** | **0** | 1839 s |

The via-ring clamp is what moved the middle row (`annular_width` 135 to 48); the
pad clearance did nothing there, which is the gap this change closes.

Boards whose counts differ between arms (unconnected / net-new errors):

| board | off | on, no pins | on, pins | note |
|---|---|---|---|---|
| 0004 | 0 / 3 | 0 / 3 | **0 / 0** | |
| 0021 | 0 / 8 | 0 / 8 | **0 / 0** | |
| 0075 | 0 / 2 | 0 / 2 | **0 / 0** | |
| 0144 | 0 / 4 | 0 / 4 | **0 / 0** | |
| 0376 | 0 / 47 | 0 / 47 | **0 / 0** | |
| 0520 | 0 / 0 | 0 / 2 | 0 / 0 | the 2 are `track_width` (0.1524 under a 0.2032 minimum) |
| 0065 | 0 / 0 | 0 / 0 | 0 / 3 | **clean before, not after**: 3 `copper_edge_clearance`, one net 0.296 mm from the edge |
| 0344 | 0 / 9 | 0 / 9 | 0 / 10 | 3 mask bridges gone; `copper_edge_clearance` 6 to 10 |
| 0496 | 8 / 122 | 9 / 13 | 17 / 3 | #490: errors traded for open nets |
| 0599 | 17 / 71 | 0 / 69 | 2 / 3 | 69 mask bridges gone; 3 `track_width` 0.1 µm under the minimum; 2 open |

## What this does not fix

- **Edge clearance.** One board that was clean (0065) is not: the detour round a
  wider pad clearance runs 0.3 mm from the board edge. Freerouting did this on
  0344 with the rule off as well; it is the edge-clearance defect in #491, and the
  wider pad clearance exposes it on one more board.
- **Track width.** 0496 and 0599 with pins, 0520 without, carry tracks under the
  board minimum. Seen in both arms, so not from the pin classes; also #491.
- **Connections.** Total unconnected is 21 against 11 without the pin classes,
  all of it on 0496 (+8) and 0599 (+2). The wider clearance closes channels on
  the two densest boards.
- Route time is 28 % up over the no-pin arm, nearly all of it on 0496 and 0599.

## Reproduce

Three arms per board: `derived_rules=False`; `derived_rules=True` with
`SILKROUTE_PAD_CLEARANCE_DSN=off`; `derived_rules=True`. `placement_preflight="warn"`,
`timeout_s=600`, the boards and baseline censuses from the #141 bench's work
directory. One Freerouting at a time, on a machine other work kept loaded (load
average 13 and up); the longest route took 470 s of its 600 s budget.
