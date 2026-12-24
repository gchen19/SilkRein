# Rules for each type of component

One file per type. Each turns evidence (datasheets, measurements, simulations, failures) into
rules for choosing that type of part. `SKILL.md` has the steps; these files have the judgement.

| File | Type | State |
|---|---|---|
| [`opamp.md`](opamp.md) | op-amps | template, examples only |
| [`buck.md`](buck.md) | step-down converters | template, examples only |
| [`ldo.md`](ldo.md) | LDOs and other linear regulators | template, examples only |
| [`_template.md`](_template.md) | copy this for any other type | blank |

## How to fill one in

1. **Evidence first.** One row per fact, with its source and the conditions it holds at. Never
   change a row's ID; strike out a row that turns out wrong and say why.
2. **Then rules.** Each rule names the evidence it rests on. A rule that rests on one part is a
   `draft`; say in "Holds for" how far you trust it.
3. **Then the check.** Say whether a tool checks the rule. If none does, the agent has to, by hand.
4. A person sets a rule to `accepted`. Nobody else does.

**Strength of evidence**, strongest first: `guaranteed` (a datasheet min or max), `measured` (on a
bench; say how many parts), `typical` (a datasheet typical or curve), `simulated`, `calculated`,
`experience` (somebody's word; say whose role, not their name).

**What a rule does:** `reject` (the part is out), `ask` (it stays, and a person is told why), `prefer`
(it ranks higher).

## For an agent that reads these

- Follow `accepted` rules. Mention a `draft` when it would change the choice, and call it a draft.
- An empty cell or `TODO` means nobody knows yet. Never fill it with a guess.
- A rule here never overrides the part's own datasheet or the person's requirements.

## This repository is public

Do not put DigiKey or Mouser prices, stock or part numbers here, nor anything under an NDA, nor
customer names. Quote a datasheet's figure and its page, not its pages.

A **new** file here needs `git add -f`, because the repository ignores `.claude/`; changes to a file
that is already in are picked up as usual. Add it to the table above too.
