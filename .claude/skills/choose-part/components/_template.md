# TYPE OF COMPONENT

State: **template**. Every rule below is a draft until a person accepts it.
How to fill this in, and what the words mean: [`README.md`](README.md).

## 1. Scope

- **Covers:** TODO
- **Does not cover:** TODO (and where to look instead)
- **`part_class` for `triage_parts`:** TODO

## 2. From the circuit to limits

What the circuit needs, and the limit that follows. "Field" is the name `triage_parts` takes;
"none" means that it has to be checked by hand.

| Circuit gives | Limit on the part | Field | Margin to add |
|---|---|---|---|
| *example: load current* | *output current at the real temperature* | *`output_current`* | *TODO* |
| TODO | | | |

## 3. What to read in the datasheet

- **TODO row or plot**: what decides, at which conditions, and what is often misread.
- TODO

## 4. Evidence

| ID | Part or family | What was found | Value | Conditions | Strength | Source |
|---|---|---|---|---|---|---|
| XX-E01 | | | | | | |
| XX-E__ | | | | | | |
| XX-E__ | | | | | | |
| XX-E__ | | | | | | |

**Data sets** too large for a table (bench runs, sweeps, spreadsheets):

| ID | What it is | Where it is | Parts, lots | Set-up | Date |
|---|---|---|---|---|---|
| XX-D__ | | | | | |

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
| XX-R01 | | | | XX-E01 | | draft |
| XX-R__ | | | | | | draft |
| XX-R__ | | | | | | draft |
| XX-R__ | | | | | | draft |

## 7. Exceptions and traps

- **TODO trap**: what it looks like, and how to tell.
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
