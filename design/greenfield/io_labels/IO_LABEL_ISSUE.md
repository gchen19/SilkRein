# IO / pull-up net-label placement — how it works, and why the boxed cases are stuck

*greenfield-sch-motifs, 2026-06-21. Companion renders in `./renders/`.*

This documents the **pull-up / IO net-label** crowding that remains after the
clutter-reduction work, so a layout-level solution can be chosen. It describes the
full pipeline (how a signal pin gets a net label drawn next to it), then the three
concrete failure instances, then the dead-ends that were measured. The label-level
fix is exhausted; the remaining lever is **placement**, which is why this is a
write-up rather than another code change.

---

## 1. TL;DR

A pulled-up signal pin (e.g. an I²C `SDA`, an `EN`, a USB-C `CC1`) gets a **net
label** drawn at the pin naming its net. The label text already grows **outward**
off the pin (away from the IC body). The residual problem is a pin that is
**boxed in**: the IC body is on one side and the pin's own pull resistor is on the
other, so there is nowhere for the label to go.

- **Outward** → runs into the pull resistor body → `label_inside_body` (**HARD**).
- **Inward** → runs into the IC body + over the pin name → also hard.
- **Perpendicular** (a stub up/down) → crosses an adjacent pin/wire → an electrical
  **short**, or (when made crossing-safe) finds no clear side → no change.

It is also partly an artifact of **auto-generated net names**: `Net-(U5-Pad11)` is
14 characters; a real design names that net `CC1` (3 chars) and it would fit.

---

## 2. The three instances (open the renders)

### (a) HARD — `label_inside_body` — `renders/u5_cc_label_inside_body.png`
`cluster_u5` (TPS25810 USB-C controller). The `CC1`/`CC2` pins are on the **right**
edge; their pull/divider resistors `R22`/`R23` sit immediately to the right. The
net labels are auto-named `Net-(U5-Pad11)` / `Net-(U5-Pad13)`. Growing outward
(right), the long label runs straight through `R22`/`R23`'s bodies:

```
label 'Net-(U5-Pad13)' overlaps body 'Device:R' (0.62 mm²)
label 'Net-(U5-Pad11)' overlaps body 'Device:R' (3.72 mm²)
label 'Net-(U5-Pad11)' overlaps body 'Device:R' (1.63 mm²)
```

This is the worst class (a label buried inside a component body). Count: **u5 = 3,
u3 = 2** corpus-wide; everything else is 0.

### (b) SOFT — `label_over_pin_text` — `renders/u4_rsel_en_label_over_pin.png`
`cluster_u4` (MAX38641 buck). `RSEL/NC` and `EN` are on the **right** edge with
`R12`/`R13` just outboard. The outward label clears the resistor bodies here but
its anchor still grazes the pin-name text:

```
label 'Net-(R12-Pad1)' overlaps pin_text 'RSEL/NC' (2.27 mm²)
label 'Net-(C23-Pad1)' overlaps pin_text 'EN' (2.27 mm²)
```

### (c) SOFT residual — `renders/i2c_sda_scl_int_graze.png`
`i2c_bidir_ports`. The connector pins exit **left** to the `R1`/`R2`/`R3` pull-ups.
The labels `SDA`/`SCL`/`INT` **already grow left (outward)** correctly and read
cleanly — but a fixed ~2.27 mm² graze remains where the label's anchor / connection
pad sits on top of the connector's own pin-name (`Pin_3` etc.):

```
label 'SDA' overlaps pin_text 'Pin_3' (2.27 mm²)
label 'SCL' overlaps pin_text 'Pin_4' (2.27 mm²)
label 'INT' overlaps pin_text 'Pin_5' (2.27 mm²)
```

This is the "already-solved, irreducible tail" — the label is placed correctly; the
graze is intrinsic to anchoring a label *at* a pin whose name occupies the same spot.

---

## 3. How the system functions (the pipeline)

A signal pin becomes a labelled pull-up through five stages. All paths below are in
`experiments/greenfield_sch/`.

```
spec (nets) ──▶ analyze() ──▶ place_*() ──▶ pullup_vertical() ──▶ serialize() ──▶ diagnose()
              recognise R     choose lane    draw R + label        emit .kicad_sch   score it
```

**1. Recognise (`auto.py` `analyze`).** A 2-pin resistor from a rail (or GND) to a
net that lands on an IC pin is classified as a `pullup` appendage:
`{"kind":"pullup", "ref":R, "pin":io_pin, "rail":rail_net, "io":io_net}`
(`auto.py:473-480`). A pull-up and a pull-down are the *same* motif — only `rail`
differs (VCC vs GND).

**2. Choose a placement strategy (`auto.py` dispatch, ~`auto.py:780`).** Pull-ups on
one IC are grouped and routed to one of three placers by topology:
- consecutive same-rail pins → `place_pullup_bank` (fan into an outward lane),
- I²C twin on a single-sided connector → `twin_pullup`,
- lone / far-apart → `place_pull_resistors` (each shifted off its neighbour decap).

**3. Place the resistor + emit the label (`placer.py` → `motifs.py`).**
- `place_pullup_bank` (`placer.py:295`) and `place_pull_resistors` (`placer.py:225`,
  vertical branch) both call **`pullup_vertical`** (`motifs.py`, ~line 1280).
- `pullup_vertical` stands the resistor vertically one `gap` outboard of the pin,
  draws `pin → R` wire, puts the rail glyph at the R's far end, and finally emits the
  **IO net label at the pin tip `T`**:
  ```python
  rot_l, just_l = _io_label_orient(o)
  geom.labels.append(LabelGlyph(at=T, net=io_net, rotation=rot_l, justify=just_l))
  ```

**4. Orient the label outward (`motifs.py` `_io_label_orient`, line 23).** This is the
piece that already does the "easy" half of the fix — it returns a justify/rotation so
the **text grows away from the IC body**:
- left-edge pin (`o = −x`) → `justify="right"` (text grows −X, leftward/outward),
- right-edge pin (`o = +x`) → `justify="left"` (text grows +X, rightward/outward),
- top/bottom pin → `rot 90/270`.
The label's **anchor stays at the pin tip `T`** (it must, to connect electrically);
only the text-growth direction is chosen.

**5. Serialize + score.** `serialize()` writes the `.kicad_sch` honoring
`LabelGlyph.justify`/`rotation`. `corpus_render.diagnose()` runs the production
`score_schematic` with every eyeball-truth detector on; the relevant kinds are
`label_inside_body` (HARD), `label_over_pin_text` (SOFT). The sandbox ratchet
`clutter_floor.py` reads those counts and forbids regressions.

**Key geometric fact.** For a *right-edge* pin, the pull resistor is placed at
`T + o·(gap)` — i.e. **directly on the outward axis**, the same direction the label
text grows. So "grow outward" and "where the resistor is" are the same place. That
collision is the whole problem.

---

## 4. Why it is stuck (measured dead-ends — do not re-try these)

For a right-edge boxed pin, every direction is blocked:

| direction | what happens | result |
|-----------|--------------|--------|
| **outward** (current) | text grows into the pull-resistor body | HARD `label_inside_body` (u5) / soft graze (u4) |
| **inward** (flip justify) | text grows over the pin name AND into the IC body | hard — strictly worse |
| **perpendicular stub** (label on a short up/down tab off the pin) | the stub lands on / crosses an adjacent pin or wire | **electrical SHORT** |

Evidence:
- The naive perpendicular stub (body-clearance only) introduced shorts:
  **u4 shorts 0→1, u3 0→3** — reverted.
- A *crossing-aware* perpendicular stub (reject any stub that lands on a foreign pin
  or crosses a different-net wire) was **byte-identical** to the baseline: for every
  boxed pin, **no perpendicular side was clear**, so it always fell back. Zero gain,
  zero harm — confirming the space is genuinely full.

The labels **already grow outward**, so there is no label-orientation win left. The
i2c/mcu grazes (case c) are intrinsic to anchoring a label at a pin and are not worth
the byte-stability risk of relocating the anchor off the synthetic showcase builds.

---

## 5. How it's tracked

`clutter_floor.py` ratchets three per-fixture metrics (debt may only shrink):
- **`label_in_body`** — HARD; only `u3 = 2`, `u5 = 3` (the boxed cases above).
- **`label_over_pin`** — SOFT; the at-pin grazes, spread thin.
- **`value_overlap`** — separate (cap value/ref text, mostly serializer field placement).

(These were split out this session — the old single `label_on_pin` lumped the HARD and
SOFT kinds and hid hard↔soft shifts.)

---

## 6. Where a solution must live (for discussion)

The label has nowhere to go **given the current placement**, so the fix has to change
the placement or the name:

1. **Give the boxed pin's resistor more standoff** — place the pull resistor farther
   outboard (bigger `gap` in `pullup_vertical`/`place_pull_resistors`) so the label
   fits in the gap *between* the pin and the R. Cost: wider schematic; needs measuring
   against the synthetic showcase (i2c/mcu/bq use the same placers).
2. **Relocate the resistor off the pin's outward axis** — e.g. stand it on a
   *perpendicular* lane (above/below the pin block) so the pin's outward axis is free
   for the label. This is closer to how a hand layout would draw a divider on a busy
   edge. Bigger change to the placers.
3. **Shorter net names** — much of the HARD overlap is `Net-(U5-Pad11)` being 14 chars.
   If the cluster cut preserved/derived a short net name (`CC1`), the outward label
   would fit. This is a spec/extraction concern, not a layout one, but it would erase
   most of `label_in_body` for free.
4. **Accept the SOFT grazes** — case (c) is a correctly-placed label with an intrinsic
   anchor graze; arguably not worth chasing.

My recommendation is **(1) for the HARD cases** (smallest change, directly opens the
gap the label needs) and **(3) if the net-naming is in our control**, leaving the SOFT
grazes (c) alone. But the trade-offs (schematic width vs. legibility) are a judgement
call — hence this write-up.
