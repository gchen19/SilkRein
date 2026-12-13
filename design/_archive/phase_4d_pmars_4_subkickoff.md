# Phase 4d-pmars-4 sub-kickoff — Adapt operations

Companion to `design/phase_4d_pmars_strategy.md`. Pmars-2/-1/-6/-3
shipped. This slice ships **adapt operations**: when a matched
template doesn't fit the candidate exactly, edit the template's
netlist + layout to bridge the gap.

## Why this slice

`find_best_match` returns the closest template, but "close" rarely
means "identical." The adapter converts the matcher's `Issue` list
into a script of `EditOperation`s, applies them to a copy of the
template, and returns an `AdaptedTemplate` whose netlist matches the
candidate exactly. Stitch (pmars-5) consumes adapted templates as
laid-out blocks.

## Module surface

`kicad_mcp/authoring/pmars/adapt.py`:

```python
from enum import Enum

class EditKind(str, Enum):
    ADD_PIN = "add_pin"
    REMOVE_PIN = "remove_pin"
    ADD_CONNECTION = "add_connection"
    REMOVE_CONNECTION = "remove_connection"
    RENAME_BOX = "rename_box"

@dataclass(frozen=True)
class EditOperation:
    kind: EditKind
    payload: tuple    # interpretation depends on `kind`

@dataclass(frozen=True)
class AdaptedTemplate:
    template: Template          # the source template (immutable)
    edits: tuple[EditOperation, ...]
    netlist: InputNetlist       # post-edit, byte-identical to candidate's netlist
    layout: CircuitBuilder      # post-edit, may have new boxes at default (0, 0)

def compute_edit_operations(
    candidate: InputNetlist,
    template: Template,
) -> tuple[EditOperation, ...]: ...

def apply_edit(
    netlist: InputNetlist,
    layout: CircuitBuilder,
    edit: EditOperation,
) -> tuple[InputNetlist, CircuitBuilder]: ...

def adapt_template_to_target(
    candidate: InputNetlist,
    template: Template,
) -> AdaptedTemplate: ...
```

## EditOperation catalogue (v1 minimal)

The strategy doc lists 7 edit kinds; v1 ships the 5 needed for the
seed corpus + first solar_charger pass. Per-pin-side reassignment
and passive-orientation swap are deferred — they need `lib_symbol`
pin-info that pmars-3 didn't ship.

| Kind | payload | What it does |
|---|---|---|
| `ADD_PIN` | `(box_id, pin_number, side)` | Bumps the box's per-side pin count + records the new pin (no connection yet). |
| `REMOVE_PIN` | `(box_id, pin_number)` | Decrements the box's per-side pin count for the inferred side; removes any connection that names this pin. |
| `ADD_CONNECTION` | `(connected_ports: tuple[PortRef, ...])` | Appends a Connection. |
| `REMOVE_CONNECTION` | `(connection_signature: tuple[tuple[str, str], ...])` | Drops the first matching connection by canonical signature. |
| `RENAME_BOX` | `(old_box_id, new_box_id)` | Renames a box + propagates to every PortRef in connections. |

Pin "side" inference for ADD_PIN: default to `"left"` for v1 (matches the conservative IC pin-side derivation from pmars-2 Decision #2). REMOVE_PIN scans the box's per-side pin counts and decrements whichever side is non-zero; ties broken left → right → top → bottom.

## compute_edit_operations algorithm

Given a candidate + template, derive the minimal edit script that
makes the template's netlist equal to the candidate's:

1. **Box pairing** — reuse pmars-3's greedy shape-sort to map
   `template_box_id → candidate_box_id`. Emit `RENAME_BOX` edits for
   every paired box where the IDs differ.
2. **Per-pin diff** — for each box, compare candidate pins against
   template pins (after rename). Emit `ADD_PIN` for each candidate-
   only pin; `REMOVE_PIN` for each template-only pin.
3. **Per-connection diff** — compute connection signatures (after
   rename) on both sides. Emit `ADD_CONNECTION` for candidate-only,
   `REMOVE_CONNECTION` for template-only.

Box-count mismatch (Issue from pmars-3) is **not** automatically
adapted — `compute_edit_operations` returns an empty tuple if box
counts differ, and `adapt_template_to_target` raises. Box add/remove
deferred to pmars-4-followup.

## apply_edit (immutable)

Each `apply_edit` returns NEW `(netlist, layout)` tuple — doesn't
mutate. Required for backtracking / multi-template tournament if we
ever add it (Decision #5 of pmars-4 sub-kickoff, generalizes
strategy-doc Decision #5).

## Decisions locked

| # | Decision |
|---|---|
| 1 | **5 edit kinds in v1** (ADD/REMOVE pin, ADD/REMOVE connection, RENAME_BOX). ADD_BOX / REMOVE_BOX / CHANGE_PASSIVE_ORIENTATION deferred. |
| 2 | **Box-count mismatch is NOT adapted automatically.** Caller must filter via `find_best_match` before calling adapt. |
| 3 | **`apply_edit` is pure / immutable** — returns new netlist + layout. |
| 4 | **ADD_PIN defaults side to `"left"`.** Per-pin-side overrides need `lib_symbol` info; deferred. |
| 5 | **Layout edits are conservative.** New boxes from ADD_PIN don't move existing layout positions; new pins get default placement. RENAME_BOX preserves the renamed box's grid position. |
| 6 | **Failure mode: `adapt_template_to_target` raises ValueError** if it can't produce a netlist equivalent to the candidate (e.g. box-count mismatch). Stitch is responsible for falling back to generative for unadaptable candidates. |

## Tests

- `test_adapt_identical_no_edits` — candidate = template netlist. Edit list is empty; adapted netlist equals candidate.
- `test_adapt_rename_box` — same shape, different box_id (R1 vs X9). Single RENAME_BOX edit; adapted netlist matches candidate.
- `test_adapt_add_connection` — candidate has one extra connection. Single ADD_CONNECTION; adapted netlist matches.
- `test_adapt_remove_connection` — candidate is missing a connection. REMOVE_CONNECTION; matches.
- `test_adapt_add_pin` — candidate has an extra pin not in template. ADD_PIN; box's left_pin_count incremented; matches.
- `test_adapt_remove_pin` — candidate is missing a pin. REMOVE_PIN; box's left_pin_count decremented; matches.
- `test_adapt_multi_edit` — candidate differs by 3 simultaneous changes. All edits applied; final adapted netlist matches.
- `test_adapt_box_count_mismatch_raises` — candidate has more boxes than template → `adapt_template_to_target` raises ValueError.
- `test_apply_edit_immutable` — calling apply_edit on a netlist doesn't mutate the original.
- `test_adapt_layout_preserves_unedited_positions` — RENAME_BOX moves the renamed box's position to the new id; other boxes' positions unchanged.

## Out of scope

- ADD_BOX / REMOVE_BOX (deferred until pmars-5 finds we need them).
- CHANGE_PASSIVE_ORIENTATION (deferred until lib_symbol pin-info lands).
- Layout-aware adaptation (i.e. moving boxes during adapt) — adapt only edits the netlist; layout stays as-is except for renames.
- Validation that the adapted template is "good enough" — that's stitch's body-overlap audit.

## Exit criteria

- [ ] `adapt_template_to_target` produces a netlist byte-identical to the candidate when the candidate and template have the same box count.
- [ ] All canary tests pass.
- [ ] No regression on existing 560-test suite.
