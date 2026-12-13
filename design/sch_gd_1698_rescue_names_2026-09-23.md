# SR-1698 — the floor rescue does not drop the names. The LETHAL floor does, and it is right

Measured on `main` @ 36aa1144 with `SELECTOR_INK_RULER = True`, the arm SR-1548
proposes to adopt. Tools: `scripts/probe_1698_stages.py` (new — traces every
selector tail stage plus the dropped port nets of every built combo),
`scripts/probe_1661_why.py`, `scripts/probe_1661_names.py`.

**Verdict: nothing to fix in the rescue.** The kickoff's step A
(`design/sch_gd_selector_naming_kickoff_2026-09-20.md` §2) asked for a naming
term in the floor rescue's comparison. There is no rescue-stage name loss to
price: the one fixture that loses names to a fallback loses them to the
SR-1596/SR-1679 ship-frame LETHAL floor, which is refusing a sheet that draws wires
through an IC body. The remaining names are an EMISSION problem with one root
cause (SR-1637), not a selection-lex gap.

---

## 1. lm2662 — the stage was misattributed

The issue reads the empty pick as the absolute-floor rescue's, whose diag-lex
comparison has no term for a net name. Traced, the rescue is the stage that gets
it RIGHT: re-folding from the orient seed it reaches
`{connection_aware_orient, port_labels}`, which drops **zero** names.

```
base_runs                  {} {decap_anchor} {align_decaps} {align_decaps,decap_anchor} {joint_power_annotation}
_fold seed {}              -> {}
_fold seed {orient}        -> {connection_aware_orient, port_labels}   # the rescue adopts it
_fold seed {pin_anchor}    -> {pin_anchor}
_pick_raises_shorts        -> False
_default_is_lethal_cleaner -> True   => {}                              # the names go HERE
```

`_default_is_lethal_cleaner` is the SR-1596 ship-frame LETHAL floor, which landed
in SR-1679 — **after** the trace quoted in the issue was taken. That is also the
seam SR-1692 is widening, so the two lanes read the same code.

## 2. The floor is right — every naming closure ships a real defect

Ship frame, ink ruler, **after** the SR-102 rescue ladder
(`scratchpad/probe_1698_rescue.py`, `probe_1698_diag.py`):

| combo | diagnose lex (ink) | LETHAL-floor kinds | names dropped |
|---|---|---|---|
| `{}` (ships) | (0,1,1,3) | — | N_CAPM N_CAPP VOUT |
| `{connection_aware_orient, port_labels}` | (0,2,2,2) | `wire_on_body ×2` — the ladder does NOT clear it | — |
| `{comb_planner, port_labels}` | (0,5,1,4) | — | — |

Rendered to `kicad_mcp/renders/schematic/2026-09-21/1698-lm2662-ink/` and looked
at (the CLAUDE.md step 3 loop — the lex alone would not have shown this):

* `{orient, port_labels}` runs the N_CAPP and N_CAPM wires from U1's left-side
  pins **straight through the IC body** to C1 on the right, and prints both VIN
  labels over their own pin stubs.
* `{comb_planner, port_labels}` prints N_CAPM over C1's body AND over the
  connector strip, with three labels eclipsing pin numbers.

A naming term that out-ranked this floor would ship wires drawn through an IC.
That is exactly what the kickoff's own precedence — a recovered name may cost
soft/cosmetic, never a shipped lethal/HARD — forbids.

## 3. tps7h4012 (kickoff step B) — not the rescue, and not a phantom

No tail stage moves its pick at all: the fold lands on `{pin_anchor}`, the rescue
keeps it, both floors decline, and the SR-102 ladder adds `fb_divider`. LDOCAP and
RT are lost INSIDE the fold, where `port_labels` is declined over a defect that
survives into the final frame:

```
port_labels  decline  improvement=True guard=False
    dropped chosen=['LDOCAP','RT','SS_TR'] cand=[]
    cand kinds: HARD label_on_connector_strip — label 'LDOCAP' printed over
                connector strip 'Connector_Generic:Conn_01x45' (4.65 mm² of text)
    FINAL lex chosen=(0,7,6,17) cand=(0,9,7,17)
```

So SR-1661's lens is correct not to open (it opens only where the artifact holds).
There is no second phantom to find; step B is answered.

## 4. One root cause for all five names: SR-1637

| fixture | names lost | why the naming closure is refused | symbol |
|---|---|---|---|
| lm2662 | N_CAPM N_CAPP VOUT | wires through the IC body; the alternative labels over C1 | `Connector_Generic:Conn_01x08` |
| tps7h4012 | LDOCAP RT | label printed over the connector strip (HARD) | `Connector_Generic:Conn_01x45` |

Both ICs are one-column `Connector_Generic` strips — SR-1637's population (48 of
120 corpus ICs, 41 fixtures). On a pin wall there is no label position that is
not on the strip, and any part on the other side needs a wire across the body.
The selector is choosing correctly between two bad sheets; the sheets are bad
because of the symbol.

**The acceptance moves**: `probe_1661_names.py` reporting 0 names lost over
SR-1548's seven movers belongs to SR-1637 (4-side IC synth), re-measured there.

## 5. Incidental, and it invalidates a whole class of census

`SELECTOR_INK_RULER` changes the **shipped build**, not only the selector's
scoring — sch_gd's in-pipeline scorer passes read the flag. Under ink, lm2662's
naming closure ships `wire_on_body ×2`; with the flag off, the same combo ships
`wire_over_power_glyph ×2` instead. Any ruler-arm comparison must set the flag
BEFORE building, and two arms' "same combo" rows are not the same sheet.

## 6. What this lane should do next

1. SR-1698: closed, measured — no selection-side change.
2. SR-1548 step C (the ink half) is unblocked as far as naming goes.
3. SR-1637 carries the five names. Re-run `probe_1661_names.py` after 4-side synth.
4. Anyone touching the selector tail: `scripts/probe_1698_stages.py` names the
   stage before you theorise about it. Blaming the wrong stage cost this issue
   its entire premise.
