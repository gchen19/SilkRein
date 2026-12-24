# Op-amps

State: **template**. Every rule below is a draft until a person accepts it.
How to fill this in, and what the words mean: [`README.md`](README.md).

## 1. Scope

- **Covers:** voltage-feedback op-amps on one supply or two.
- **Does not cover:** comparators, instrumentation, current-sense and current-feedback amplifiers. TODO
- **`part_class` for `triage_parts`:** `opamp`

## 2. From the circuit to limits

What the circuit needs, and the limit that follows. "Field" is the name `triage_parts` takes;
"none" means that it has to be checked by hand.

| Circuit gives | Limit on the part | Field | Margin to add |
|---|---|---|---|
| signal bandwidth and noise gain | gain-bandwidth ≥ bandwidth × noise gain × loop-gain margin | `gain_bandwidth_hz` | TODO |
| largest output swing and its frequency | slew rate ≥ 2π × f × peak output | `slew_rate_v_per_us` | TODO |
| error budget at the input | offset + drift + common-mode error + supply error ≤ budget | `input_offset_voltage` for the first term; the sum by hand | TODO |
| input voltage range | the input range covers it at the lowest supply | `input_headroom_low`, `input_headroom_high` | TODO |
| output range and load | the swing reaches it at that load, near each rail | `output_swing_headroom` (one figure for both rails) | TODO |
| source resistance | bias current × resistance within the budget | `input_bias_current` | TODO |
| capacitive load | stable with it, at this gain | none | TODO |
| supply, lowest and highest | works over the whole range | `supply_voltage_v` | TODO |
| TODO | | | |

## 3. What to read in the datasheet

- **Offset**: the maximum, and at which temperature, supply and input voltage it was measured.
- **Drift**: a line of its own, often under the offset. Take the widest distance from 25 °C.
  Save it without a `quantity`, in µV/°C: with `ambient` stated the offset check says what it adds.
- **Common-mode rejection**: the minimum, and for which input range. It usually gets worse near a rail.
- **Bandwidth and slew rate**: mostly typical only, so ask for margin.
- TODO

## 4. Evidence

| ID | Part or family | What was found | Value | Conditions | Strength | Source |
|---|---|---|---|---|---|---|
| OA-E01 | OPA376 | offset, guaranteed | 25 µV max | 25 °C, input at half the supply | guaranteed | SBOS406G p. 8 |
| OA-E02 | OPA376 | drift | 1 µV/°C max | −40 to 85 °C | guaranteed | SBOS406G p. 8 |
| OA-E03 | OPA376 | common-mode rejection | 76 dB min | input from V− to 1.3 V below V+ | guaranteed | SBOS406G p. 8 |
| OA-E04 | OPA376 | input 1.65 V away from where offset is given: 1.65 V / 10^(76/20) | 261 µV more | 3.3 V supply, input at ground | calculated | OA-E03 |
| OA-E05 | OPA320 | offset and drift: 150 µV + 5 µV/°C × 65 °C | 475 µV | −40 to 85 °C | calculated | SBOS513F p. 7 |
| OA-E__ | | | | | | |
| OA-E__ | | | | | | |
| OA-E__ | | | | | | |

**Data sets** too large for a table (bench runs, sweeps, spreadsheets):

| ID | What it is | Where it is | Parts, lots | Set-up | Date |
|---|---|---|---|---|---|
| OA-D__ | | | | | |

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
| OA-R01 | Add offset, drift × the largest distance from 25 °C, common-mode error and supply error. Hold the sum to the budget, not the offset alone. | *example; TODO* | ask | OA-E01 to E05 | in part: the note on the offset adds the drift, if its row is saved and `ambient` is stated | draft |
| OA-R02 | The input range must cover the real input voltage at the lowest supply. | *example; TODO* | reject | | yes, in `warnings`, if both are in the saved table and `input_common_mode` is stated | draft |
| OA-R__ | | | | | | draft |
| OA-R__ | | | | | | draft |
| OA-R__ | | | | | | draft |

## 7. Exceptions and traps

- **An excellent offset "at half the supply"** says little about an input at ground (OA-E01, OA-E04).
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
