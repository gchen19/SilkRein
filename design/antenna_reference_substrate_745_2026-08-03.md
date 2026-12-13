# SR-745 — the substrate an antenna footprint was drawn for

**Status: SHIPPED.** `analysis/antenna_substrate.py` (convention + parser +
seed table + stamper), rule D1 `antenna_reference_substrate` in
`analysis/antenna_rules.py`, enrolled into `check_rf_structure_layout` and its
MCP tool. Closes the gap SR-583 slice C's closeout named and could not fill
(`design/openems_583_antenna_keepout_rules_2026-07-31.md` §7).

---

## 1. The number nobody had

`experiments/asset_tag_ble_2026-07-25` selected `RF_Antenna:Texas_SWRA117D_2.4GHz_Left`
— TI's reference inverted-F — and put it on a 0.6 mm two-layer stack chosen for
an unrelated reason. Field-solved: **2.787 GHz against a 2.45 GHz target**,
in-band |S11| −1.2 dB, ~75 % of offered power reflected
(`design/pcb_antenna_verification_2026-07-28.md`).

SWRA117D §4.3 warns about exactly this, and then declines to give the number:

> It is also recommended to use the same thickness and type of PCB material as
> used in the reference design. **Information about the PCB can be found in a
> separate readme file included in the reference design.** To compensate for a
> thicker/thinner PCB the antenna could be made slightly shorter/longer.

So the check "you are using this antenna on a 0.58 mm stack; it was drawn for
X" needed two things that did not exist: somewhere to put X, and X.

## 2. X, sourced

**X = 1.14 mm of 4-layer FR4, εr 4.5.** Not recalled, not inferred — followed
to the document §4.3 points at, with `curl` + `pdftotext -layout` (the repo has
a standing finding that WebFetch fabricates datasheet values).

The chain, each link re-runnable:

1. `swra117d.pdf` §4.3 names the antenna artwork files `IFA_USB.spl` /
   `IFA_USB.dxf` and says they ship in the **CC2511 USB dongle reference
   design**.
2. That design is **SWRC062**, now at `ti.com/tool/download/SWRC062` →
   `swrc062c.zip` (sha256 `554fc9527ba4ad0b35172b1771f4ba9f188725a3e7618560daa51b2f746c2689`).
   The zip **contains `IFA_USB.spl` and `IFA_USB.dxf`** — that is what confirms
   it is the right dongle.
3. `CC2511_USB_Dongle_Reference_Design_readme_1_3.txt`, PCB DESCRIPTION block:

   ```
   PCB DESCRIPTION:1-2 LAYER PCB 0.25 MM NOMINAL
                   2-3 LAYER PCB 0.50 MM NOMINAL
                   3-4 LAYER PCB 0.25 MM NOMINAL
                   THICKNESS FR4 WITH 35um Cu PER LAYER
                   Dimensions in mil (0.001 inch)
                   ...
                   Dielectric constant for FR4 is 4.5
   ```

   Dielectric total 0.25 + 0.50 + 0.25 = **1.00 mm**; + 4 × 35 µm Cu =
   **1.14 mm** board.
4. Design frequency from SWRA117D rev D §3: *"The IFA was designed to match an
   impedance of 50 ohm at 2.45 GHz."*

**⚠ The near miss.** `SWRC143` (CC2511 **Nano**/Bean dongle) is the obvious hit
for "CC2511 dongle reference design", downloads cleanly, and its readme states
a crisp `4 LAYER PCB 0.6 MM` with `Dielectric constant for 3.8 and 3.4`. It is
the **wrong board** — it contains no `IFA_USB.spl`, and a TI E2E thread is
literally titled *"CC2511 USB Nano Dongle reference: antenna not found in
design files"*. Taking that readme would have produced a confidently wrong
0.6 mm reference, and the asset tag's 0.58 mm stack would have come back
**PASS**. The artwork-file check is what separated them.

## 3. The convention

KiCad footprints carry arbitrary `(property "name" "value")`, so no format
change is needed — only an agreed key set, written down in
`analysis/antenna_substrate.py`:

| property | meaning |
|---|---|
| `Antenna_Ref_Board_mm` | total thickness of the reference PCB (copper + dielectric, mask excluded) |
| `Antenna_Ref_Dielectric_mm` | dielectric only, when the reference itemises its stackup |
| `Antenna_Ref_Eps_R` | permittivity of that dielectric |
| `Antenna_Ref_Stackup` | free text describing the stack |
| `Antenna_Design_F0_Hz` | the frequency it was designed/matched at |
| `Antenna_Ref_Source` | the document these came from |

Populate with `stamp_reference_substrate()` (idempotent, deterministic UUIDs,
verified against `kicad-cli fp upgrade` and pad-for-pad identical geometry), or
seed by `Lib:Footprint` id in
`analysis/data/antenna_reference_substrates.json`. A footprint's own property
beats the seed — a designer who stamped a corrected reference has said
something more specific than our table.

## 4. Four decisions worth recording

### 4.1 `unverified` is a status, not a silence

An antenna whose reference stackup nobody recorded is **not a pass** and not a
board defect either. So D1 has a fourth status, and — the load-bearing part —
an `unverified` result still emits a **finding**. A rule that goes quiet when
it cannot check anything is indistinguishable from one that checked and was
happy, which is precisely how the asset tag shipped.

`counts` grew `rules_unverified` alongside pass/fail/skipped. Only D1 can
produce it, so every pre-SR-745 board reads identical numbers; the four buckets
now sum to the rule count, which a test asserts.

### 4.2 Nothing is inferred from the copper

Back-solving a design frequency from the radiator geometry would give a
plausible, unfalsifiable number — the exact failure mode SR-583 spent three
slices learning to distrust. Every value is either read from a vendor document
(named in `Antenna_Ref_Source`) or **declared unknown**. There is no third path,
and `test_seed_table_is_wellformed` enforces it on future entries.

`RF_Antenna:Texas_SWRA416_868MHz_915MHz` is the worked example of a partial
honest entry: SWRA416 §3.1 prints a 0.8 mm board thickness, names the material
only as "FR4", and never publishes a permittivity or a layer breakdown. So
board thickness is sourced and **εr and the dielectric total are declared
unknown** rather than 0.8-minus-a-guessed-foil-thickness.

### 4.3 Direction, never a predicted Δf

Less dielectric — a thinner slab, a lower εr — means less loading, a shorter
electrical length for the same copper, and resonance **moving up**. That
direction has no free parameters. A *magnitude* would need a model of an IFA on
a finite slab that this module does not have, and slice A/B can measure one in
~2 min on a synthetic rig if a number is genuinely wanted. So the rule reports
Δthickness, Δεr, and the direction; it never prints a predicted frequency.

### 4.4 Which thickness

The primary axis is **total board thickness**, because that is the quantity
vendors publish and the one §4.3 names. Dielectric total is a second axis when
the reference itemises its stack, and it is the physically cleaner one: C1
`antenna_keepout_declared` *requires* all-layer clearance under the radiator,
so there is no reference plane beneath it and what loads it is the slab, not a
core-to-plane gap.

Note this cuts the opposite way to the issue's assumed arithmetic. SR-745 guessed
the reference was *thicker* than 0.51 mm and that the asset tag's core-to-plane
gap was the comparable. On the sourced numbers the asset tag's **core** (0.51 mm)
is in fact *thicker* than the reference's L1–L2 gap (0.25 mm) — which, taken as
the comparable, would predict resonance moving **down** and contradict the
measurement. The slab is the right comparable, it is 49 % thinner, and it
predicts **up**. The measurement is up.

## 5. Validated against the board it was written for

| | measured by hand / field solve (2026-07-28) | rule output |
|---|---|---|
| board thickness | 0.58 mm stack vs a reference nobody had | `board_thickness_mm` 0.580531 vs 1.14, **−49.1 %** |
| direction | 2.787 GHz vs 2.45 GHz — **up** | `resonance_shift = "up"` |
| εr | (never suspected) | `eps_r` 4.5 vs 4.5 — **pass** |

The εr row is the one that makes this a diagnosis rather than an alarm: the
rule names *which* parameter was wrong and clears the one that was not.

## 6. Honest scope

* **The rule grades substrate, not stack topology.** A 2-layer 1.14 mm board
  passes against a 4-layer 1.14 mm reference. Layer count changes where the
  counterpoise is, and that is C1/C2's department, not this one.
* **A pass is not "this antenna works."** It says the substrate matches what
  the vendor drew on. Whether the result resonates in band is slice A/B or a
  VNA.
* **`Antenna_Ref_Board_mm` for SWRA117D is 1.14 ± 0.07 mm.** The readme quotes
  layer-*pair* separations and does not state whether "0.25 MM NOMINAL"
  includes the foil. The ambiguity is ±4 × 35 µm and is recorded in the entry's
  source string rather than smoothed away. It is far inside the 10 % default
  tolerance, so it changes no verdict.
* **Three seeded footprints.** Only SWRA117D Left is actually used in this repo
  today; Right is its mirrored twin and SWRA416 is the next one anybody would
  reach for. Everything else in KiCad's `RF_Antenna` library is still
  `unverified` — correctly, and now visibly.
