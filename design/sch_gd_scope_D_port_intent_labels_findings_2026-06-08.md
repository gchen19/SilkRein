# Scope D — boundary port labels: findings (2026-06-08)

Implements **Scope D** (express connection-point INTENT via port labels) for the
sch_gd opamp fixture. Branch `sch-gd-scope-d` (off `sch-gd-decrowd`).

## Root cause of the dropped `OUT` label (D1)

`OUT = [U1.1, Rf.2]` is a **2-pin** net. The wire-vs-label classifier
(`layer1_geometry/wire_label.py::classify_net`) only emits a `LABEL` for a net
with `fanout < 2` (the `single_pin_label` rule). A 2-pin net is classified
`WIRE` and drawn as a plain wire — **no label is emitted at all**. So the
amplifier's OUTPUT (a connection point to another system) renders as an unnamed
wire, and a reviewer cannot tell what it is. This is a **correctness-of-intent
gap**, not cosmetic: the metric is blind to a missing port label (a dropped label
costs nothing in lethal/HARD/soft/cosmetic), so nothing flagged it.

Verified on the current opamp (`_run_once`): `V_IN`/`PINV` (single-pin) → `label`;
`OUT`/`V+`/`V-` → `wire` (no label); `NINV` (fanout 3) → `wire`; `GND` → `power`.

## What changed

New module `layer1_geometry/port_label.py` + a default-OFF lever `port_labels` on
`_run_once`, auto-selected on opamp via a new override in `_select_lever_combo`.

**D1 — never drop a port label.** `detect_port_nets` computes the external-interface
(port) set deterministically: a net is a PORT iff it is **non-power** AND either
(a) single-pin (the `isolated_pin_label` set: `V_IN`, `PINV`), or (b) has ≤2 pins
with **exactly one** pin on a "main" IC (≥3 pins) — a signal entering/leaving the
IC through at most a series passive (`OUT`, `V+`, `V-`). A fanout-3+ net is an
internal multi-part junction (the opamp's `NINV` feedback node ties Rin+U1+Rf) and
is **excluded** — it has no boundary. Every dropped port now emits a label.

**D2 — boundary placement, oriented outward.** `place_port_labels` is a LAST-ACTOR
pass over the finished geometry (after routing/power/label-slide), so it can't
cascade into routing:
- single-pin ports: RELOCATE the at-pin label outward off the IC pin to the cluster
  edge (`_slide_clear_anchor`), at least one stub of standoff, far enough to clear
  foreign bodies + foreign pin-text zones + already-placed port labels; a same-net
  stub keeps connectivity/ERC. If a body blocks the outward path (e.g. PINV's
  leftward escape is blocked by the Cvn cap), it stops at the last body-clear
  position rather than cutting the body (no `wire_through_body` HARD).
- wire-rendered ports (the DROPPED case): add a NEW label at the wire endpoint
  FARTHEST from the IC (the boundary the net exits at). `_wire_port_candidates`
  ranks both the primary exit axis AND the perpendicular axis per endpoint, so a
  colliding primary placement falls back to the other side (this is how `V-` exits
  perpendicular when its leftward row is taken by `PINV`).

**D3 — directional intent.** Direction is derived from the port's **outward axis**:
a right-exiting port reads `justify left` / rot 0 (OUT exits right); a left-edge
input reads `justify right` / rot 180 (V_IN/PINV enter from the left). This is
exactly the **gold convention** — gold uses plain `(label …)` with `(justify
left|right)` + rotation 0/180, NOT global labels with a `(shape …)`. The
`LabelGlyph` IR gained a `justify` field (empty ⇒ serializer default "left", so
plain labels stay byte-identical) and an `is_port` flag; the serializer emits the
explicit justify.

A `pin_type` accessor was added to `SymbolCatalog` (the electrical type was already
parsed into the pin dict, just unexposed) and threaded into the port detection.

## Stale scope premise (documented)

The scope's D3 says "derive in/out from the pin's electrical type (an OUTPUT pin →
output port)." **That signal is unavailable on this fixture.** The opamp's U1 uses
`Connector_Generic:Conn_01x08` (a generic connector), whose pins are ALL declared
`passive` — there is no `output`/`input` electrical type to read. So direction
falls back to GEOMETRY (the outward axis), which is the documented fallback and is
exactly what the gold port convention encodes anyway (position + justify, not glyph
shape). The `pin_type` accessor + the port's `elec_type` field are plumbed so a
real-IC path (where pins ARE typed) can refine this later, but on the corpus the
geometric rule is what ships. Likewise, the scope's "KiCad global-label shape" idea
was considered and **rejected**: gold uses plain local labels (no shape), so
emitting global labels would diverge from gold.

## opamp tier deltas (serialized, production scorer)

| pass                         | lethal | HARD | SOFT | COSMETIC | ports | OUT labeled |
|------------------------------|:------:|:----:|:----:|:--------:|:-----:|:-----------:|
| default (`_run_once`)        |   0    |  0   |  8   |    3     |   0   |     no      |
| `port_labels` (alone)        |   0    |  0   |  8   |    1     |   5   |     yes     |
| `connection_aware_orient` (opamp's cheap pick) | 0 | 0 | 5 | 4 | 0 | no |
| **`orient` + `port_labels` (AUTO-SELECTED)**   | **0** | **0** | **5** | **4** | **5** | **yes** |

The auto-selected combo holds the `(0,0,5,4)` floor exactly. The port pass clears
the 2 at-pin `structural_pin_label` cosmetics (the V_IN/PINV crowding) and trades
them for 2 same-net stub `sub_threshold_graze` cosmetics — **count unchanged,
composition improved** — while recovering the dropped OUT port. No HARD, no wire
crossing, no visual short (overlay/crossing = 0,0).

## Auto-select gate (anti-Goodhart)

The PORT-LABEL OVERRIDE in `_select_lever_combo` fires LAZILY: only when the chosen
cheap pick actually DROPPED a port (`_dropped_port_nets` non-empty), and accepts
`port_labels` ONLY if it (a) recovers every dropped port AND (b) regresses NO tier —
lethal/HARD/SOFT/COSMETIC held, faithful visual shorts (overlay + diff-net crossing
incl. wire×stub) held, geometry-wires crossing held, and the exemption-free
wire-on-pin/-body family held. A tie on the lex tuple is accepted because it
strictly ADDS connection-point intent (the dropped OUT) at no metric cost.

## Residuals

- `PINV` can't fully escape to the boundary on the orient layout — the V- bypass cap
  (Cvn) sits directly left of U1.3, blocking the leftward stub. The pass safely
  keeps PINV near the pin (1 residual `label_over_pin_text`/graze) rather than cut
  the cap body. This is **placement-bound** (gold's layout positions Cvn to clear
  the path); a true fix is part-placement, out of Scope D's label-placement remit.
- `V+`/`V-` are local supply-bypass nets; gold labels them as ports too, so the pass
  includes them. They read fine but the orient combo's tighter cap layout crowds
  them slightly more than the no-orient layout would.

## Corpus byte-identity + the fixtures that legitimately gain ports

Default OFF ⇒ byte-identical (modulo the PRE-EXISTING opamp/bq nondeterminism in
soft/cosmetic ordering, documented in `_GD_FLOOR`). Verified the 7 deterministic
fixtures hash-identical to the `sch-gd-decrowd` baseline with the lever off, and
that no fixture emits an `is_port`/justify-bearing label by default
(`test_port_labels_default_off_no_ports`).

Through the auto-select override, THREE fixtures gain port labels — all CLEAN
(floor lethal/HARD/SOFT/COSMETIC held) and gold-faithful (gold labels exactly these
nets), so NO `_GD_FLOOR` re-baseline is needed:

| fixture     | combo                                   | ports recovered | floor delta |
|-------------|-----------------------------------------|-----------------|-------------|
| opamp       | `connection_aware_orient` + `port_labels` | OUT, V_IN, PINV, V+, V- | (0,0,5,4) held |
| four_sided  | `comb_planner` + `port_labels`          | IO1, IO2        | (0,0,12,1) held |
| mcu         | `comb_planner` + `pin_anchor` + `port_labels` | BOOT0, nRESET | (0,0,12,4) held |

The other 6 stay byte-identical:
- **bq25622**: `port_labels` REJECTED — labelling its 5 dense-QFN bridge ports
  introduces a LETHAL (port labels merge/short on the 0.4 mm-pitch column); the gate's
  `lethal held` check rejects it.
- **signal_bus**: REJECTED — cosmetic 9→10 regresses AND it only recovers 3 of 4
  ports (D0_T still dropped), so both the cosmetic-held gate AND the
  "recovers every dropped port" guard reject it.
- **crystal_load / crystal_rotated / dual_ldo / signal_chain**: no dropped ports →
  the override never fires.

This is exactly the scope's "a fixture legitimately gains a port label — verify it's
an improvement" case: the gate proves each gain is tier-neutral + recovers a real
gold port, so it's locked in without a floor bump.

## Tests

`tests/test_sch_gd_port_labels.py` — port set detection, OUT-never-dropped,
directional justify, no-HARD/crossing, auto-select picks port_labels on opamp,
default-off no-ports across the corpus.
