# LDOs and other linear regulators

State: **template**. Every rule below is a draft until a person accepts it.
How to fill this in, and what the words mean: [`README.md`](README.md).

## 1. Scope

- **Covers:** linear regulators, fixed and adjustable.
- **Does not cover:** voltage references, load switches. TODO
- **`part_class` for `triage_parts`:** `ldo`; `kind` for `compare_solutions`: `ldo`

## 2. From the circuit to limits

What the circuit needs, and the limit that follows. "Field" is the name `triage_parts` takes;
"none" means that it has to be checked by hand.

| Circuit gives | Limit on the part | Field | Margin to add |
|---|---|---|---|
| highest input, output, load | heat = (input − output) × load, and the junction temperature from it | `junction_temperature` with a `board` | TODO |
| lowest input and output | dropout, maximum, at full load and hot, below the difference | `dropout_voltage` | TODO |
| highest input with transients | rated input voltage | `input_voltage_max` | TODO |
| load current | rated output current | `output_current` | TODO |
| output tolerance | accuracy over line, load and temperature | `output_voltage_accuracy` | TODO |
| ripple on the input and its frequency | rejection at that frequency, this headroom and this load | `psrr_db` | TODO |
| noise the load can bear | output noise over the band that matters | none | TODO |
| output capacitor | value and series resistance (ESR) both inside the stable range | value: `min_output_capacitance`; ESR: none | TODO |
| battery life | current drawn with no load, and in dropout | `quiescent_current` | TODO |
| TODO | | | |

## 3. What to read in the datasheet

- **Dropout**: the maximum at full load over temperature. The headline is often typical, or at a small load.
- **Output capacitor**: the least *effective* capacitance, and the range of ESR. Older parts need some ESR.
- **Rejection**: a typical curve, good at low frequency and poor where a switching converter ripples.
- **Thermal**: work the heat out before reading anything else.
- TODO

## 4. Evidence

| ID | Part or family | What was found | Value | Conditions | Strength | Source |
|---|---|---|---|---|---|---|
| LD-E01 | any linear regulator | heat at 14 V in, 3.3 V out, 2 A | 21.4 W | highest input, full load | calculated | (14 − 3.3) × 2 |
| LD-E02 | LM1085 | dropout | 1.5 V max | see the datasheet's note 5 | guaranteed | SNVS038H p. 5 |
| LD-E03 | LM1085 | needs some series resistance at its output capacitor to be stable | tantalum or aluminium named | datasheet's stability section | guaranteed | SNVS038H p. 11, 7.4.2 |
| LD-E__ | | | | | | |
| LD-E__ | | | | | | |
| LD-E__ | | | | | | |

**Data sets** too large for a table (bench runs, sweeps, spreadsheets):

| ID | What it is | Where it is | Parts, lots | Set-up | Date |
|---|---|---|---|---|---|
| LD-D__ | | | | | |

## 5. What the evidence says together

One paragraph for each question that several rows answer. Say what agrees, what conflicts, and
how much spread there is between parts, makers or lots.

- **Question:** TODO
  - **Rows:**
  - **Pattern:**
  - **Where it stops holding:**
  - **What would settle it:**

## 6. Rules

| ID | Rule | Holds for | Does | Rests on | Checked by a tool? | State |
|---|---|---|---|---|---|---|
| LD-R01 | Work out the heat first. Above TODO W on this board and package, stop and use a switching converter. | *TODO: limit per package and copper* | reject | LD-E01 | yes, with a `board` and a limit on `junction_temperature` | draft |
| LD-R02 | If the datasheet asks for ESR, do not put a ceramic capacitor alone at the output. | *older parts; TODO* | reject | LD-E03 | no | draft |
| LD-R__ | | | | | | draft |
| LD-R__ | | | | | | draft |
| LD-R__ | | | | | | draft |

## 7. Exceptions and traps

- **Enough rated current is not enough**: a 3 A part in LD-E01 would overheat long before its current limit.
- TODO

## 8. Order of preference among parts that pass

What to weigh once every rule is met, most important first.

1. TODO
2. TODO

## 9. Open questions

- TODO

## 10. Changes

| Date | What changed | Why |
|---|---|---|
| 2026-12-24 | template with a few examples | first version |
