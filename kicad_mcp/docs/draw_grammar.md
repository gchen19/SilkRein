# The spec `draw` field — anchor-relative poses (the schemdraw-style surface)

Epic SR-1203 (v0 SR-693; corpus SR-1204; gates SR-1205/SR-1191; verbs SR-1207; retraction
SR-1192; captions SR-1211; part placement SR-1556). This is the reference for the **user/agent-facing
drawing vocabulary**: how a spec says *how a sub-circuit is drawn*, what the
engine guarantees about it, and how to decide whether a pose actually helped.

A spec passed to `build_project` (any engine resolution that lands on
`sch_gd`) may carry a top-level `draw` list. Each entry is one **pose**: a
chain of parts laid out relative to one anchor pin, resolved through the same
grid-native machinery the internal motif library uses (`PoseFrame`, SR-688 —
snap-before-wires, pin positions queried, never inverse-rotated), then treated
exactly like a Layer-2 emission: the group is placed as drawn, the generic
placer fills in around it, and ERC + netlist-equivalence + the geometric
diagnosis still gate the output.

```json
"draw": [
  {"anchor": "U1.6", "override": true,
   "chain": [{"gap_mm": 7.62}, {"shunt_down": "C2"}, {"series": "R11"}]},

  {"anchor": "J1.2", "override": true,
   "chain": [{"series": "R7"}, {"label": true}]}
]
```

## The entry

| field | meaning |
|---|---|
| `anchor` | `"REF.PIN"` — the consumer pin the pose hangs off. The frame's axis is that pin's outward direction, quantized to ±X; a pin whose outward direction is vertical **declines** (the canonical drawings this vocabulary serves need a horizontal entry). |
| `chain` | the steps, walked **schemdraw-sequentially**: the node starts at the anchor pin tip and moves as steps consume it. A shunt on the input node is written *before* the series part that carries the node away. |
| `override` | opt-in (SR-1205). A pose whose parts a **fired recognizer** already posed declines by default — measured: on `crystal_load_caps` the oscillator motif's own emit (0,0,0,2) beats the hand gold, and a partial pose over it landed (0,4,1,10). Pass `true` to retract the recognizer's emission and take the trade; `draw_ab` tells you whether it paid. |
| `mirror` / `face` | `"mirror": "x"\|"y"` flips the **anchor part** before the frame is read (SR-1237); `"face": "left"\|"right"` says the same thing in the frame's terms — *make this pin's outward axis point that way* — and resolves to the flip that reverses screen X, or to nothing when the pin already faces that way. Mutually exclusive; `face` declines on a part an earlier emission already mirrored (un-mirroring somebody else's part is not this surface's call). Reversing the axis is how the two halves of a cross-coupled pair are made to face each other; the flip ships through `LocalLayout.placed_mirror` (the op-amp gate's plumbing) and reaches `ctx.part_at` immediately, so the generic router that wires the part's OTHER nets sees the geometry that ships. |
| `captions` | opt-in (SR-1211). Also anchor the posed parts' Reference/Value captions (stacked ±1.905 mm; a series part above/below its body, a shunt on the frame's outward side), emitted only where the band is provably clear of the pose's own geometry. Opt-in because on dense carriers every default-on variant **raised HARD** — the pose frame cannot see the anchor connector's pin text or the router's per-pin labels; the serializer's occupancy search can. Ask for captions where the pose is the whole neighbourhood. `build_project`'s caption pass (`place_captions`, on by default) places every Reference/Value again at the end, these included; pass `place_captions=False` to keep the pose's own. |

## The verbs

Every chain step is a one-key object (plus optional tuning keys):

| step | effect |
|---|---|
| `{"gap_mm": G}` | advance the node `G` mm along the axis with a bare wire. A gap does not wire **into** a pin that is already on the sheet: a run that ends on (or runs across) the tip of a placed part's pin declines even when that pin is on the run's own net (SR-2016 — the reason then says `of its own net`, not `foreign`). Stop the run short of the pin, or end the chain with `to`. |
| `{"series": "R7", "gap_mm": G?}` | a 2-pin part lies **along** the axis, its nearer pad wired toward the node; the node advances to its far pad (and onto the far pad's net). `gap_mm` (default 6.35) is the wire run before it. Rotation comes from the part's **measured** native pad axis, so `Device:D` / `Device:Crystal` (natively horizontal) lie flat instead of standing upright. |
| `{"shunt_down": "C2", "drop_mm": D?}` | a 2-pin part hangs **+Y** (down) from the current node; default drop = its own measured half-span, so the near pad lands on the node row. `drop_mm` is the distance from the node to the part's pad **midpoint** (SR-1859 — the symbol's origin does not enter), so anything short of the half-span straddles the run, and two straddling shunts off one node stack pad on pad: that entry is **declined** (SR-1955, `posed pad … lands on posed pad …`). A spec written with `drop_mm: 0` to compensate for the pre-SR-1859 origin placement must drop that key. The far pad's net is *touched but not covered* — a GND pad gets its glyph from the generic power pass. |
| `{"shunt_up": "C5", ...}` | the same, −Y. On a DIP-style box whose next pin row sits one cap-height below, `shunt_up` is often the only geometry the occupancy check will accept. |
| `{"label": true}` | **must be last.** End the chain here on a net label. What that means depends on what the chain drew of the net it stops on (SR-1857): **nothing** (`series R7` then `label` — the label comes straight off the pad) ⇒ the net is forced to label rendering and every member gets its own label, the connector fan-out `J1.n → 100 Ω → label`; **a run** (a `gap_mm` or a shunt before the `label`) ⇒ the run is kept and carries **one** label at the node the chain stopped on. If that run reaches every pin of the net the net is claimed as usual and the label only names it; if it does not, the pins the chain did not reach get per-pin labels and connect by name — "wire the local members, label the far one". The result's `draw.entries[i]` lists such nets under `partial` / `labelled`. **On a power rail** (`+3V3`, `GND`, … — any net that renders as power symbols) a `label` never produces a net label (SR-1967): the rail's name *is* its power symbols, and a local label would rename it `/+3V3` while the board keeps `+3V3`. The run ends on the rail's own power symbol instead, and the pins the chain did not reach keep theirs. |
| `{"branch": [[...], [...]]}` | **must be last.** The node splits: each sub-chain continues from this node with the same frame (the first usually runs on along the axis, the others start with a shunt). |
| `{"to": "REF.PIN"}` | **must be last.** End the chain by wiring the node into an **existing pin** (SR-1237) — the other half of `label`'s choice. The target pad joins the chain's net membership, so the claim rule can claim a net whose far member the pose never placed; the target part is then **frozen where it stands** (a wire has been drawn onto it) and reported as `adopted`. Declines if the pin is not on the chain's net. The run is drawn only when the net is then **claimed** — the chain reached every pin of it. On a net with pins the chain did not reach (a rail, almost always) nothing of the run is drawn and nobody is adopted: the entry is still `posed` (its parts are placed) and its record lists the net under `undrawn` (SR-2018). `"corner": "hv"\|"vh"` picks which axis the long leg lies on — the default arrives along the pin's own outward axis when the node is on that side, perpendicular otherwise, and falls back to the other knee when the preferred one is blocked. `"jog_mm": D` displaces that long leg (down for `hv`, right for `vh`; negative the other way), turning the run into three legs — the only way past a row both ends share. |
| `"mirror": "x"\|"y"` on a **step** | flip that part (SR-1237). On a 2-pin passive the pads do not move: the graphic turns around (a diode's cathode bar, a polarized cap's `+`). |

## Placing a part — the `place` entry (v3, SR-1556)

A chain poses what hangs off a pin; it cannot say where the IC or connector
itself goes. A `place` entry can:

```json
"draw": [
  {"place": "U2", "relative_to": "U1", "side": "right", "gap_mm": 12.7,
   "align": "pin:U1.4=U2.1", "rotation": 0},
  {"place": "J1", "relative_to": "sheet", "side": "left", "rotation": 90}
]
```

| field | meaning |
|---|---|
| `place` | the part to pose — any ref in the spec; built for the multi-pin parts no chain can move. One `place` per ref. |
| `relative_to` | another part's ref, or `"sheet"`. Entries resolve **leader-first** whatever order they are written in; a cycle declines every entry on it. |
| `side` | `left` \| `right` \| `above` \| `below`. |
| `gap_mm` | the gap between the two **ink boxes** (body + every pin tip), default 12.7; rounded *up* to the 1.27 grid. With `sheet`: the gap beyond the extreme of every other part on that side. |
| `align` | `"pin:REF.N=PLACED.M"` — put that pin pair on one row (`left`/`right`) or one column (`above`/`below`): the fan-out case, U1's output row level with U2's input. Default: the two boxes are centred. Not with `sheet`. |
| `rotation` / `mirror` | `0`/`90`/`180`/`270` and `"x"`/`"y"`, applied before anything reads the part's extent. |
| `carry` | opt-in (SR-1565): take the part's **exclusive satellites** with it — the 2-pin parts whose signal nets are confined to this host. Default off. |
| `override` | as on chains (SR-1205) — see below. |

Where it acts, and why there:

1. **Before placement** the rotation/mirror is applied, so the keepout the
   placer reserves is the placed part's own.
2. **Inside the solve** the part is a *fixed* node riding rigidly on its
   reference (or held beyond the sheet extreme): the generic placer fills
   around it — not a post-solve shove of whatever was there.
3. **Before Layer-2** the exact pose is re-asserted on the grid from the
   reference's final position (block packing and the snap are not
   rigid-aware), and a true body overlap left over is settled with the SR-951
   repair — the placed part stays, the other body yields.
4. **In Layer-2** the recognizers and every chain run against the placed
   frame, so a chain anchored on a placed part hangs off where the part now
   *is*. The placement is emitted as a net-less pose: frozen against every
   downstream mover (0 drift, reported in `draw_ab`'s honoured tier like any
   posed ref), and gated like one — a recognizer that re-places the part
   wins unless the entry says `"override": true`, in which case that
   recognizer's nets through the part are retracted to the router (SR-1192).
   A place the gate declines is re-run *without* the entry, because it was
   already applied before the solve: a declined `place` emits exactly the
   no-`place` sheet, neighbours included.

A placement moves a part and never draws a wire, so it cannot short or open a
net. The reference part is not frozen *while the pass is still posing*: a chain
(or a recognizer) may re-pose it after the placement was resolved. Since SR-1858 the placement **follows** — it
is re-resolved, with the same offset, from the reference's final position, and
its record says `followed R6 to its posed position` (`leader_moved` in
`result["draw"]["entries"][i]`). Two cases stay where they were, loudly:

* the spot beside the moved reference is taken (another part's ink box, or a
  drawn wire) — nothing here may move anybody else;
* a chain *reads* the placed part (anchors on it, or runs `to` it) and is
  listed at or before the chain that poses its reference: the part has to stand
  before the reading chain runs, so it stands off the reference's earlier
  position. If the reading chain is not the posing chain, list it after the
  posing chain (the record names both); if it is the same chain, pose the part
  from the chain, or place it relative to a part no chain moves.

Both add a `draw: N placement(s) did not follow a leader that moved` warning.

**Once an entry has resolved, what it was measured from is held** (SR-1976). The
reference is free until then — a recognizer or a chain may pose it, and the
placement follows — but from the moment the `place` runs, its reference is
frozen against the downstream movers exactly like a part a pose placed, and so
is the **anchor part** of a chain that placed or drew anything. Before this, a
`place` followed a decoupler-posed cap, `legibility_refine` then nudged the cap
up to 19 mm, and the placed part shipped at the wrong offset (asked *above*,
drawn 12.7 mm to the left) with a record that still said `followed`; a chain
anchored on such a cap had the cap walked off its wire and shipped the net open.
The record carries `reference: {ref: [[x, y], rot]}` (where a part that some
entry *poses* is concerned, the pose is the hold `draw.drift` measures against,
not another entry's `reference` — SR-2010: a `place` that had to run before the
chain posing its reference records the pre-chain spot), a held cap gets a
`decoupler_decollide` record (`held`, rule `user_pose_reference`), and the
decap spread treats it as an obstacle — the free caps move off it, not it off
them. If a held reference still ends on another part's body or pin stub the
record is `held_on_foreign`, an anomaly and a warning: give the reference a
`place` of its own. The measured way to get there (SR-2012): the decoupler stacks
two bypass caps each over the other's pin stub and relies on the spread to part
them; measure one entry from **each** and both are held, so neither can be moved
off the other and both are flagged. What is given up is the cap pass's freedom to tidy that one
part; on the toy carrier that is cosmetic-tier (see SR-1976 for the per-row lex).

Following is transitive (`place U4 left of R8`, `place J1 left of U4`,
`place U3 above J1` all move when a chain poses R8), and a chain anchored on a
part that followed — or on a part an earlier chain posed — starts from the pin
where that part stands **now** (SR-1965), so what the chain places and draws
travels with its anchor. In the loud cases above the chain still hangs off the
part where it stayed; a chain's parts are never left behind.

### Does the order of the list matter?

Almost never, and where it does the result says so.

* `place` entries resolve leader-first and run before every chain, whatever
  order they are written in (a placement that follows a chain-posed reference
  runs right after that chain, and before any later chain that anchors on it).
* Chains run in list order and each sees what ran before it. A chain that
  declines in its turn is **tried once more after every other entry has run**
  (SR-1858) — so a chain blocked by geometry a later `override` entry removes no
  longer needs reordering by hand. Its record reads `posed … ORDER-BOUND:
  declined in list order …` and carries the first decline's reason
  (`order_bound`).
* **A retry that moves a part re-runs every entry that had already read it**
  (SR-2150). The retry runs after entries listed later than it, and those may
  have resolved against the part's provisional position: a chain that ended
  `to` one of its pins (and adopted it there), a chain anchored on it, a
  `place` measured from it. Each such entry is withdrawn — its wires, parts
  and record — and run again behind the retry, in list order, against where
  the part stands now; a `place` follows its leader (SR-1858) and a chain whose
  re-run moves something cascades the same way. The re-run's record reads
  `posed … RE-RUN: draw[12] was posed ORDER-BOUND after this entry had run and
  moved ['R31'], which this entry wired to R31 …` and carries
  `order_bound_rerun: {"after": 12, "moved": ["R31"]}`; a re-run that declines
  keeps that decline (`declined … RE-RUN: …`) rather than a wire left where
  the part used to be. The retry does not need `override` to re-pose a part a
  LATER entry merely wired `to` — in list order it would have posed the part
  first — but an EARLIER entry's `to` still holds the part, as before. The net
  effect is what the list would have given written in the working order; until
  SR-2150 the retry moved the part and left the earlier wire or offset at the
  old position (`drift` 136–315 mm, a wire through an op-amp body).
* What is still order-dependent: two chains that want the same space. The
  earlier one gets it and the later one declines with the collision it hit.

### Rebuilding into the same directory

`build_project` keeps a sidecar `<name>.kicad_mcp.lock.json` and, by default
(`preserve_edits=True`), pins every part nobody hand-moved to the position the
**previous** build gave it. A `draw` entry outranks that pin for the parts it
holds — the parts it placed or adopted and the part it is measured from — so a
changed `place` or chain lands where the current spec says (SR-2151); the result
lists those parts under `lock_yielded_to_draw`. Parts no entry holds keep the
previous build's position until you move them in the file or pass
`preserve_edits=False`.

A changed `at_mm` or `rotation_deg` outranks the pin too (SR-3278). Those two
fields seed the whole solve, so the rebuild is laid out again from the new
spec; only a part you moved by hand, whose own `at_mm` / `rotation_deg` did
not change, stays where it is. The result lists the parts under
`lock_yielded_to_spec` (`changed`, `released`, `hand_edits_kept`).

⚠ **A placement moves the part, not its neighbourhood** (SR-1565). Parts that
are only spring-connected to it — its decaps, its pull-ups — stay where the
free solve put them, so a placed part can ship with its own satellites 90+ mm
away (measured on sonde_u; see the worked example below). Pose them too, or
hang them off the placed part with a chain, and read the render: the
legibility lex prices a long label-connected net cheaply and will not warn you.

The **engine** does, since SR-1565: every **signal** net a placement leaves
spanning more than 50.8 mm is recorded on the final frame (`component:
"user_pose"`, `decision: "stretched"`) naming the net and the member that
ended furthest, and `scripts/draw_ab.py` prints them per arm. Rails are
excluded — a sheet-spanning GND is normal and ships as a glyph per pin, not
as a cross-sheet connection, so reporting it is noise (on sonde_u it was
three of four lines). It reports and never repairs —
a `place` legitimately stretches one net to shorten another (on sonde_u it
buys six DB25 fan-out nets at ~100 mm → 6.4 mm and pays ~90 mm on three
P1/J2 nets), so the trade is the author's to judge, not the engine's to undo.

## Drawing a net — the `rail` entry (#442)

`place` and the chains say where parts go. When the parts already stand where
they will ship — pinned with `sch_at_mm` (#405), or posed by an earlier entry or
motif — a `rail` entry says how one of their nets is **drawn**:

```json
"draw": [{"rail": "VIN"}, {"rail": "VOUT", "axis": "h"}, {"rail": "FB", "axis": "v", "at_mm": 127.0}]
```

| field | meaning |
|---|---|
| `rail` | the net's name. |
| `axis` | `"h"` (a horizontal trunk) or `"v"`. Default: both are searched. |
| `at_mm` | the trunk's y (`h`) or x (`v`), in mm. Needs `axis`. Default: searched — each pin row (or column), grid steps between them, and up to 8 pitches past the group. |

The engine draws a **comb**: one straight trunk, and from each pin tip a tap that
leaves the pin along its own outward direction and turns at most once onto the
trunk. The trunk is split at every tap, so every pin and tap meets the rail at a
wire end. Of the clean combs the shortest wins, with each bend counted as two pin
pitches.

* **Clean** means no segment runs through a part body, touches a pin line
  (tip to body edge) other than its own pin's tip, or touches a wire an earlier
  entry or motif drew; and no trunk point takes taps from both sides (a 4-way
  junction).
* **All or nothing.** The rail reaches every pin of the net and claims it, so the
  router does not label it as well. With no clean comb the entry is `declined`
  with the segment that failed, and the router owns the net as before.
* **Named at an end.** The rail carries its net's name at one end of the trunk,
  the text pointing away from the rail, when that spot is clear of bodies, pins
  and wires. Otherwise the net is named like any wired net. A name in the middle
  of the trunk would have its text drawn along its own wire.
* **Not a detour.** The best clean comb is still declined when its wire is longer
  than 1.5x the half-perimeter of its pins' bounding box plus two pitches per pin:
  a loop round the parts reads worse than the labels it replaces.
* **Declines:** a part on the net that is neither pinned nor posed (a rail through
  a part the solver still moves would be drawn where it was); a net drawn with
  power symbols (`GND`, `+3V3`); a net an earlier motif or entry already drew.
* **Runs last.** Rail entries resolve after every `place` and chain, whatever their
  list position, so they see where the parts finally stand. Rails resolve in list
  order among themselves: a later rail routes around an earlier one, so list the
  rail that should run straightest first.
* **One sheet.** A rail names a net, not a part, so a hierarchical build cannot
  assign it to a sheet and declines it.

What it is for: a reference-design template (#437) places every part where the
datasheet figure does, but its rails (VIN across the input caps, VOUT across the
output caps, the FB node) have more than three pins, and the router labels any
net that size. `experiments/template_rails_442/` measures the effect on two
regulators.

## On a hierarchical build (SR-2432)

When the parts carry `sheet`, each `draw` entry runs on the **one** sheet the
parts it names live on — the placed part and its `relative_to`, a chain's
anchor and every part it poses or wires `to` — in list order within that
sheet. An entry whose parts span two sheets is `declined` before any sheet
runs, with a reason naming each part's sheet (`R1 on 'sheet_a', U2 on
'sheet_b'`); one that names no part of the spec is declined likewise, never
dropped. `result["draw"]` is the merge over the sheets in the spec's own index
space — every row (`entries`, `retracted`, `anomalies`, `rewritten_wires`,
`stretched`) carries `sheet`, `drift` is the union, `counts` sums — and the
`draw:` warnings read that merge. Each `sub_sheets[i]` also carries its own
`draw` report exactly as `build_sch` returned it (indices into the sheet's own
slice, whose spec indices are `sub_sheets[i]["draw_indices"]`; `None` when no
entry names a part of that sheet). A spec without `draw` has none of these
keys, as before.

## Naming a multi-unit part (SR-1862)

A dual/quad op-amp, a hex buffer, a twin triode: one physical part, drawn as
one body **per unit**. Each body has its own ref inside `draw`:

| spelling | means |
|---|---|
| `U1#u2` | unit 2's body — the explicit per-unit ref (`<ref>#u<unit>`). Use it wherever a **part** is named: `place`, `relative_to`. |
| `U1#u2.7` | pin 7 on unit 2's body. |
| `U1.7` | the same pin: **the unit that owns pin 7**. Accepted wherever a pin is named — `anchor`, `to`, both sides of `align`'s `pin:A.n=B.m`. A common pin drawn on every unit resolves to the lowest placed unit, the same body the netlist binds it to. |
| `U1` (no pin) | accepted in `place` / `relative_to` **only** when the entry's own `align` names a pin of `U1` — that pin picks the unit. Otherwise there is no unit to mean and the entry declines, listing the per-unit refs. |

Net nodes never change: `["U1", "7"]` is right in either form of the spec.

The spec may list such a part once, the way a netlist does. When its nets wire
units that cannot be drawn as one body, `build_project` rewrites the entry to
one entry per wired unit (same ref, distinct `"unit"`) and says so in
`warnings`, naming the per-unit refs it created:

```json
"parts": [{"ref": "U1", "symbol": "Amplifier_Operational:MCP6004", ...}],
"draw":  [{"place": "U1#u2", "relative_to": "U1#u1", "side": "below", "gap_mm": 27.94},
          {"anchor": "U1.7", "chain": [{"series": "R8", "gap_mm": 5.08}]}]
```

One gate plus its supply unit (the usual single op-amp) is left as one entry
and one body, as before; `U1.<pin>` there is simply `U1`'s pin.

## The contracts (what the engine guarantees)

* **Default-absent ⇒ byte-identical.** No `draw`, no change — gated by the
  corpus (`tests/datasets/draw_corpus/`, regenerated by
  `scripts/build_draw_corpus.py`; never hand-edit the JSON).
* **A pose can never short or open a net.** A net is **claimed** (drawn by
  the pose, skipped by the router) only when the pose wired *every* member
  pin; a net it merely touches stays the router's. The one exception is
  asked for explicitly (SR-1857): a chain that **ends a net on `label`** keeps
  what it drew of that net, with one label on the run, and the pins it did
  not reach are labelled one by one — the run is connected by its wires, the
  rest by name, so the net is whole either way. The terminal fuse /
  declash / netlist gates keep their authority regardless.
* **A run that is not kept is named** (SR-2018). When a chain walks a wire along
  a net it neither claims nor ends on `label`, the wire is dropped with the
  rest of the router's net — the entry is `posed`, because its parts are
  placed, and `draw.entries[i]` carries `undrawn: [nets]`, the rationale says
  `run NOT drawn on […]`, and `warnings` gets `draw: N posed entr… drew no wire
  of a net the chain ran along`. A net the chain only *touches* (a shunt's far
  pad on GND) is not listed: no wire was walked along it. To keep a run on a
  net with far members, stop it on `label`.
* **Declines are loud, never partial.** An entry that cannot resolve emits
  *nothing* and records why in the diagnostics (`component: "user_pose"`,
  `decision: "declined"`): an **unknown key** on the entry or on any chain
  step (SR-2138 — `at_mm`, `offset_mm`, a misspelt `gap`; the reason names the
  key and the accepted set for that entry or step kind, and the tables live in
  `kicad_mcp/authoring/sch_gd/draw_keys.py`), unknown ref/pin, non-2-pin part, part not on the
  chain's net, vertical anchor, `label`/`branch` not last, a fired
  recognizer without `override` (SR-1205), or an **occupancy collision**
  (SR-1191: a posed pad on a foreign pin tip, a posed body over one, a posed
  wire across one or through a foreign 2-pin body, a foreign wire through a
  posed body; a posed wire onto a pin tip of its **own** net declines too, and
  says so — SR-2016). A `place` entry declines on an unknown ref or reference, a
  bad `side`/`gap_mm`/`rotation`/`mirror`, an `align` whose pins are not a
  pin of each of the two parts, a second `place` of one ref, a cycle of
  relative placements, or the SR-1205 gate — and the corpus asserts an
  all-declined `draw` list ships byte-identical to no `draw` at all.
* **An earlier emission a pose overrides is retracted per net** (SR-1192):
  only nets whose members were re-posed are withdrawn; every other net —
  and every part the pose did not touch — stays drawn. Re-posing one cap
  does not un-draw a whole bypass rail.
* **Poses ship where they were drawn.** Posed refs — and the parts a pose is
  measured from: a `place`'s reference, a chain's anchor part (SR-1976) — are
  frozen against the downstream movers (`legibility_refine`, the decoupler spread and pin-field
  eviction and the SR-951 snapped-resistor settle — SR-1853: each posed cap they
  leave alone gets a `decoupler_decollide` record, `held`, or `held_on_foreign`
  (an anomaly) when the pose itself put its body on another part's body or pin
  stub — and the
  declash nudge prefers other parts); the corpus asserts 0 drift, and `run_on_spec` (production
  auto-selection) emits the same positions as a single pass.

## The ruler — is the pose an improvement?

```
.venv/bin/python scripts/draw_ab.py <spec.json> [--draw sidecar.json] [--render DIR]
```

emits A (no `draw`) and B (with) and reads, in precedence: **(1)** ERC +
kicad-cli netlist partition — a gate, B must hold what A held or the card is
REFUSED; **(2)** the ship-frame diag lex, lexicographic with a lethal/hard
veto; **(3) drawn-ness** — the fraction of signal nets rendered as
wire/template rather than per-pin labels (the thing a pose is *for*);
**(4) honoured** — max drift of posed refs at ship. Verdicts:
REFUSED / WORSE / IMPROVED / NEUTRAL, always with the deltas.

Working example: `tests/datasets/held_out/sonde_u/draw_example.json` (an
example, **not** a golden — held-out specs stay frozen). Nine legs — three RC
output legs on the 74LS125 plus the six-resistor DB25 fan-out via `label` —
take the board from **(10,45,12,34)** to **(2,29,13,35)**, netlist-exact,
0 drift, drawn 12→13, and the emit *drops* from ~85 s to ~35 s because posed
nets skip the router.

Placing the parts too (SR-1556) — `draw_place_example.json` is the same nine
legs plus two `place` entries: U2 left of U1, mirrored so its Net-(U1A-O) pin
faces U1's, with `align` putting that pin pair on one row; J1 above U2,
mirrored so the DB25 fan-out column runs right, toward U1. Against the no-draw
sheet: **(9,39,12,36) → (0,23,2,27)**, netlist-exact, 0 drift, drawn 12/24
both arms (measured 2026-09-09 on the post-SR-1546 ruler, where the nine legs
alone read (2,31,5,28)). A 20-candidate sweep chose it; three things it taught:
a placement that lands on a chain's path makes that LEG decline (SR-1191 — the
placed part is foreign geometry to every chain), so pose the parts and the
legs together and read the declines; `j1m` (J1 left of U1, mirrored) alone is
the best J1-only pose at (0,26,1,29); and the residuals left are R1 across the
fan-out labels and the pull-ups R2/R5/R14, which ship 90-110 mm from U2.

That last one was first written up here as "a packer decision, not a placement
one". **It is not** (SR-1565, measured afterwards by probing `solve_layout`'s raw
output instead of reading the render): the three resistors are already 60-76 mm
from U2 when the SOLVE ends, against 27-29 mm in the no-draw arm, and the SR-279
block packer's row-wrap then adds ~20-30 mm on top. The cause is the placement
— a `place` moves ONE part, and parts merely spring-connected to it stay where
the free solve would have put them, the more so because the rigid body resists
being dragged back by them. C3, wired into the same net, does follow U2;
R2/R5/R14 each also tie to P1/J2 on the far side of the sheet, and those win.
The lex cannot see it (sonde_u still reads (0,23,2,27), an IMPROVED card)
because long label-connected nets are cheap — only the render shows it.

Second worked example — `tests/datasets/hand_authored_references/flasher_astable/`
(the SR-1237 carrier, a cross-coupled 2-BJT astable). A = no `draw` = (3,2,0,4),
2/6 signal nets drawn. `draw_face_example.json` (one `"face": "right"`) →
(0,1,0,3), 4/6. `draw_example.json` (`to` + `jog_mm` + a `mirror` on the `to`
step) → (1,0,0,4) with **6/6 nets drawn and zero net labels** — what a
label-only grammar could not say — for **one** `inter_net_wire_crossing`. That
crossing is placement, not vocabulary: the generic placer left the two halves
~74 mm apart on one row, so the cross-couplings had to traverse it and each
other (a 144-combination jog sweep finds the crossing in every fully drawn
variant). The hand gold avoids it by stacking the halves — a recognizer job,
not a pose job, and SR-1251's `cross_coupled_pair` now does it: the bare emit is
(0,0,0,4) with 6/6 drawn, so on that carrier BOTH sidecars now decline over
the fired recognizer and the card reads NEUTRAL. That is the rule at the top
of Practice, measured once more: pose what the library gets wrong.

## Practice

* Pose what the library gets wrong; leave what it gets right. The
  recognizers beat a partial pose on their own carriers (that is why
  `override` exists and is explicit).
* When a leg declines, read the rationale — the two measured authoring
  errors are hanging a shunt across a pin field (use a bigger `gap_mm`) and
  landing one leg's geometry on another's (stagger gaps, or `shunt_up`).
* Iterate with `draw_ab`, not by eye alone: a −1 hard that buys +30 soft is
  visible in the card, and a pose the pipeline undid shows up as drift.
* `to` where the target is REACHABLE; `label` where it is far. Measured on
  sonde_u: swapping the six DB25 fan-out `label`s for `to`s is worse on every
  single leg (the run crosses the connector's own pin field and the leg
  declines) — a name is the right drawing for a part on the other side of the
  sheet. `to` earns its keep on a net whose members the pose can see.
* A `to` FREEZES what it wires into (`adopted` in the diagnostics, 0 drift in
  the card). That is the price of drawing onto a pin the pose did not place —
  and it is why an entry that `to`s a part a later entry re-poses is caught
  by the same `override` gate as any other overlap.
