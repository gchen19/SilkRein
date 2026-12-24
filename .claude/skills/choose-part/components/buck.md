# Step-down (buck) converters

State: **template**. Every rule below is a draft until a person accepts it.
How to fill this in, and what the words mean: [`README.md`](README.md).

## 1. Scope

- **Covers:** converters with the switches inside.
- **Does not cover:** controllers with outside MOSFETs, modules with the inductor inside, boost. TODO
- **`part_class` for `triage_parts`:** `buck`; `kind` for `compare_solutions`: `buck`

## 2. From the circuit to limits

What the circuit needs, and the limit that follows. "Field" is the name `triage_parts` takes;
"none" means that it has to be checked by hand.

| Circuit gives | Limit on the part | Field | Margin to add |
|---|---|---|---|
| input, lowest and highest | works over the whole range, with room for transients | `input_voltage_min`, `input_voltage_max` | TODO |
| load current | rated output current at the real temperature | `output_current` | TODO |
| load current and ripple | current limit, minimum: against the peak or the valley, as the part senses it | `current_limit` in `compare_solutions` | TODO |
| ambient, board, load | junction temperature from the loss at this input, output and load | `junction_temperature` with a `board` | TODO |
| output ripple | inductance, frequency and effective capacitance | `targets.output_ripple` in `compare_solutions` | TODO |
| light load | ripple and noise in its light-load mode | `light_load_mode`; the ripple by simulation | TODO |
| load step | capacitance and loop speed | `targets.load_step` in `compare_solutions` | TODO |
| smallest duty cycle | minimum on-time at the highest input | none | TODO |
| TODO | | | |

## 3. What to read in the datasheet

- **Current limit**: the minimum over temperature, and whether the text says peak (high side) or valley (low side).
- **Recommended components**: the table's least and most inductance and capacitance for this output.
  Give them as `inductance_range` and `output_capacitance_range`; without them ripple alone decides.
- **Efficiency plot**: the one for this output voltage, read at this load and input. It is typical, at 25 °C.
- **Thermal**: θJA is for the maker's test board, not for this one.
- TODO

## 4. Evidence

| ID | Part or family | What was found | Value | Conditions | Strength | Source |
|---|---|---|---|---|---|---|
| BK-E01 | TPS562201 | current limit senses the valley: the load can be half the ripple above it | 2.4 A min | TI's text on current protection | guaranteed | SLVSD91D p. 10; limit in the characteristics table |
| BK-E02 | TPS562201 | inductors the maker allows at 3.3 V | 3.3 to 4.7 µH | output capacitors 20 to 68 µF | guaranteed | SLVSD91D p. 13, table 7-2 |
| BK-E03 | TPS562201 | inductor for 30 % ripple, worked out | 7.2 µH | 14 V in, 3.3 V, 2 A | calculated | outside BK-E02 |
| BK-E04 | TPS563201 | inductors the maker allows at 3.3 V | 2.2 to 4.7 µH | output capacitors 20 to 68 µF | guaranteed | SLVSD90B, table 7-2 |
| BK-E05 | TPS563201 | loss at full load, from the efficiency plot | about 0.8 W | 12 V in, 3.3 V, 2 A, 25 °C | typical | figure 5-12, read by an agent; check it |
| BK-E__ | | | | | | |
| BK-E__ | | | | | | |
| BK-E__ | | | | | | |

**Data sets** too large for a table (bench runs, sweeps, spreadsheets):

| ID | What it is | Where it is | Parts, lots | Set-up | Date |
|---|---|---|---|---|---|
| BK-D__ | | | | | |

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
| BK-R01 | Find out whether the current limit is a peak or a valley limit before holding anything to it. | *example; TODO* | ask | BK-E01 | yes: `current_limit.senses` | draft |
| BK-R02 | Stay inside the datasheet's table of inductors and output capacitors, whatever a ripple formula gives. | *parts with an internal loop; TODO* | reject | BK-E02 to E04 | yes, if `inductance_range` and `output_capacitance_range` are given | draft |
| BK-R03 | Take the loss from the efficiency plot of this output voltage, not from the on-resistance alone. | *example; TODO* | ask | BK-E05 | yes, with `curves_dir`; without it the loss is called an estimate | draft |
| BK-R__ | | | | | | draft |
| BK-R__ | | | | | | draft |
| BK-R__ | | | | | | draft |

## 7. Exceptions and traps

- **"3 A" on the first page** can be a switch rating or hold only with a cool junction. Check the conditions.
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
