# Sub-kickoff brief — Phase 4c-keepout-6 (Group C, role inference)

This brief is **handed to a subagent verbatim** by the
4c-keepout orchestrator. The subagent works in an isolated git
worktree (created via `Agent(isolation: "worktree")`).

You are implementing **Phase 4c-keepout-6 — keepout-aware role
inference**. New file, no edits to existing modules. Largest
payoff for the inference path: closes the visual half of K20.

---

## Context you need

You are working on the kicad_mcp project at
`~/SilkRoute` (your worktree is a copy on a
fresh branch).

**Why this matters**: Phase 4c-text-3 (subsystem inference,
shipped 2026-04-25) gave the project a way to assign
`PartSpec.subsystem` automatically via Louvain on the net graph
— scoring 100 % on the solar_charger corpus. But the round-trip
render (see
`renders/phase_4c_text_3/round_trip_solar_charger/subsystem_1.png`)
showed the 57-part subsystem rendered as a **tight upper-left
cramp**. Reason: the placer's role-driven layout (`_role_zone_*`
helpers, K11 decoupler-following, K14 lane-X zones) only fires
when parts have `role` tags. Auto-inferred specs lack those, so
the K-series passes can't engage.

This sub-kickoff infers role from `lib_id` + net-membership
patterns, mirroring how subsystem inference works but at the
per-part role granularity. With roles populated, the existing
K-series passes work on auto-inferred specs.

## Read in order

1. `design/phase_4c_keepout_strategy.md` — full strategy. Pay
   attention to:
   - **§ 4c-keepout-6** — the implementation sketch.
   - **Locked decisions** — 6 invariants. Most relevant for
     this brief:
       - #1: body bbox computation (you don't compute bboxes
         here, but understand it)
       - #2/#3: pinned / hard-cued parts win over inference
         (i.e. don't infer a role for a part that already has
         one)
2. `design/phase_4c_known_issues.md` — K20 visual half (which
   you close) and K22-K26 (which the other Group A/B subagents
   close — for context on what runs alongside).
3. `kicad_mcp/kicad_mcp/authoring/pcb_writer.py` — read:
   - `ROLE_ENUM` (line **109**, the curated set of accepted
     roles you'll predict from)
   - `default_symbol_for` (line **488**, the existing
     ref-prefix → symbol mapping that serves as a partial
     model for your role-from-lib_id mapping)
4. `kicad_mcp/kicad_mcp/authoring/subsystem_inference.py` —
   model your module's API + naming after this. Your module
   should feel like its sibling.
5. `solar_charger/extracted_with_purposes.json` — the
   115-part annotated corpus. Use it as your evaluation
   ground truth (compare inferred roles vs the descriptive
   `purpose` strings; the prose makes the role obvious in
   most cases).

## What `ROLE_ENUM` accepts

From `pcb_writer.py` line **109**:

```python
ROLE_ENUM = frozenset({
    "power_in",      # external input rail
    "power_mgmt",    # LDO, switching reg, charger IC, supervisor
    "decoupling",    # cap glued to a power pin
    "filter",        # RC/LC filter passive
    "mcu",           # processor / FPGA / large digital
    "sensor",        # ADC-attached or I²C/SPI peripheral
    "connector",     # USB, header, DC jack, screw terminal
    "test_pad",      # TP_*, scope hooks
    "indicator",     # LED, buzzer
    "protection",    # TVS, fuse, ESD diode
    "passive",       # generic R/C/L without a more specific role
    "digital", "analog",  # explicit catch-alls
})
```

Don't add new roles. Your inference predicts values from this
set or returns `None` (placer-fallback).

## Deliverables

### New module `kicad_mcp/authoring/role_inference.py`

Mirrors the shape of `subsystem_inference.py`:

```python
"""Phase 4c-keepout-6 — Rule-based role inference from lib_id +
net topology.

Lets the placer's K-series passes engage on auto-inferred specs
that lack manual role tags. Closes the visual half of K20.

Pure stdlib + networkx (already a hard dep). No torch / no
embedding model required.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .pcb_writer import (
    CircuitSpec, NetSpec, PartSpec, ROLE_ENUM,
)


@dataclass
class RoleInferenceResult:
    """Output of :func:`infer_roles_from_topology`.

    ``roles`` maps each part ref to its inferred role (a value
    from ``ROLE_ENUM``) or to ``None`` when no rule fires.
    ``confidence_by_ref`` is "high" (lib_id matched a curated
    list) or "low" (heuristic fired). ``unrouted_refs`` lists
    refs that didn't match any rule — caller can decide whether
    to flag them or accept the placer fallback.
    """
    roles: dict[str, Optional[str]]
    confidence_by_ref: dict[str, str]  # "high" | "low"
    unrouted_refs: list[str]


def infer_roles_from_topology(
    circuit: CircuitSpec,
) -> RoleInferenceResult:
    """Per-part rule-based role inference.

    Rules in priority order (first match wins):

    1. **Connector**: lib_id starts with ``Connector:`` or
       ``Connector_Generic:`` or matches ``USB_C_Receptacle*``.
       Confidence: high.
    2. **Test point**: ref matches ``TP*`` or value is
       ``"TestPoint"``. Confidence: high.
    3. **Indicator (LED)**: lib_id is ``Device:LED`` or value
       contains "LED" / "Yellow" / "Red" / "Green". Confidence:
       high for ``Device:LED``, low for value-only match.
    4. **MCU**: lib_id matches one of a curated MCU list (see
       ``MCU_LIB_ID_PATTERNS`` below). Confidence: high.
    5. **Power management**: lib_id matches one of a curated
       regulator/charger/converter list (see
       ``POWER_MGMT_LIB_ID_PATTERNS`` below). Confidence: high.
    6. **Decoupling cap**: ref starts with ``C`` AND has exactly
       2 net memberships AND one endpoint is on a power net
       (matches ``+V*`` / ``VCC`` / ``VDD`` / ``+3V3`` / ...)
       AND the other endpoint is on GND. Confidence: low.
    7. **Filter passive**: ref starts with ``L`` (inductor) AND
       has exactly 2 net memberships AND one endpoint is on a
       power net. Confidence: low.
    8. **Generic passive**: ref starts with ``R`` / ``C`` / ``L``
       AND no other rule fired. Confidence: low.
    9. Otherwise: ``None`` (placer fallback). Confidence: N/A.

    The author's pre-set role on ``PartSpec.role`` always wins
    — the inference doesn't override explicit annotations
    (Decision #2 generalized to: explicit author intent wins
    over inference).
    """
    ...


# Curated lib_id substring patterns. Conservative on purpose;
# the strategy doc says "deliberately conservative — high
# precision, low recall." Adding patterns is cheap; un-adding
# them after a misclassification surfaces in production is
# costly.
MCU_LIB_ID_PATTERNS = (
    "STM32",        # ST microcontrollers
    "ATmega", "ATtiny", "ATSAM",  # Atmel/Microchip
    "PIC18", "PIC32",  # Microchip PIC
    "RP2040",       # Raspberry Pi
    "ESP32", "ESP8266",  # Espressif
    "nRF52", "nRF53",  # Nordic
    "MSP430",       # TI
    # Add more as testbeds surface them.
)

POWER_MGMT_LIB_ID_PATTERNS = (
    "TPS",          # TI power family
    "LM78", "LM79", "LM2", "LM3", "LM4", "LM7", "LM9",  # TI linears (broad)
    "BQ25",         # TI battery chargers
    "MAX38",        # Maxim chargers
    "MCP73",        # Microchip chargers
    "MIC2",         # Microchip linears
    "AP", "AMS1", "AMS2", "AMS3",  # Diodes Inc / common AMS
    "AOZ",          # Alpha & Omega DCDC
    "ADP", "ADM",   # Analog Devices linear / supervisors
    # Add more as testbeds surface them.
)


__all__ = [
    "infer_roles_from_topology",
    "RoleInferenceResult",
    "MCU_LIB_ID_PATTERNS",
    "POWER_MGMT_LIB_ID_PATTERNS",
]
```

### Implementation notes

- **Net-membership classification**: a part is "on a power net"
  if any net it touches has a name matching `^\+` or starts
  with `VCC`, `VDD`, `VSYS`, `VBUS`, `VBAT`, `VBATT`. A net is
  "GND" if its name is `GND` or `GROUND` (case-insensitive).
  Reuse the same matchers `subsystem_inference.py` uses — DRY.
- **Decoupling cap detection** specifically requires
  `ref.startswith("C")` AND exactly 2 nets touched AND one
  power + one GND. R6 (which says R/C/L on power+GND →
  decoupling) generalizes but inductors don't go between power
  and GND in practice; keep the rule cap-only.
- **Lib_id substring matching is case-sensitive** by default in
  KiCad lib_ids (`STM32` vs `stm32`). Don't lowercase before
  matching unless you're sure.
- **Returning `None`** for unmatched parts is intentional —
  don't predict `passive` for a 12-pin IC just because the
  ref starts with `U` and no other rule fired. The placer
  fallback handles unroled parts; bad role guesses hurt more
  than missing role guesses.

### Public API

Just two exports:
- `infer_roles_from_topology(circuit) -> RoleInferenceResult`
- `RoleInferenceResult` (dataclass)

Plus the `MCU_LIB_ID_PATTERNS` / `POWER_MGMT_LIB_ID_PATTERNS`
constants for the orchestrator (or future agents) to extend
without forking the module.

### `__init__.py` export

Add to `kicad_mcp/kicad_mcp/authoring/__init__.py`:

```python
from .role_inference import (
    RoleInferenceResult, infer_roles_from_topology,
    MCU_LIB_ID_PATTERNS, POWER_MGMT_LIB_ID_PATTERNS,
)
```

And add to `__all__`.

## Tests

Add to a **new test file** `kicad_mcp/tests/test_role_inference.py`.

- `test_connector_role_assigned` — `Connector:USB_C_Receptacle_USB2.0_16P`
  → `connector` (high confidence).
- `test_test_point_role_assigned` — `ref="TP1"`, value=`"TestPoint"`
  → `test_pad`.
- `test_led_role_assigned_by_lib_id` — `Device:LED` → `indicator`
  (high).
- `test_led_role_assigned_by_value` — `value="Red LED"` →
  `indicator` (low confidence).
- `test_mcu_role_assigned` — `lib_id="MCU_ST_STM32L4:STM32L451CET6TR"`
  → `mcu`.
- `test_power_mgmt_role_assigned` — `BQ25622RYKR:BQ25622RYKR` →
  `power_mgmt`.
- `test_decoupling_cap_detected` — Cap with 2 nets, one is
  `+3V3`, other is `GND` → `decoupling`.
- `test_decoupling_cap_NOT_detected_for_signal_cap` — Cap with
  2 nets, both are signal nets → `passive`.
- `test_filter_inductor_detected` — Inductor with 2 nets, one
  is power → `filter`.
- `test_explicit_role_preserved` — Part with `role="mcu"` set
  by the author. Inference returns the existing role unchanged
  (or `None` from inference; the **caller** preserves the
  existing role).
- `test_solar_charger_corpus_coverage` — load
  `solar_charger/extracted_with_purposes.json`, run inference,
  assert ≥ 80 % role coverage on the 115 parts. Skip the test
  with `pytest.skipif` if the corpus file isn't present (matches
  the pattern in `test_subsystem_inference.py::test_solar_charger_corpus_100pct`).

## Exit criteria

- ≥ 80 % of solar_charger's 115 parts get a non-`None` role
  (per `test_solar_charger_corpus_coverage`).
- All test cases pass.
- All existing tests pass (`pytest tests/
  --ignore=tests/test_phase_10b_corpus.py
  --ignore=tests/test_phase_10b_scorer.py`). Currently 344
  pass; you should land at 344 + (your new tests).
- The new module is **pure** (no I/O, no random, deterministic
  output for given input). Required for caching + reproducibility.
- The new module's only deps are `pcb_writer` (already
  imported) and Python stdlib. No torch, no embedding model,
  no networkx (the role rules don't need a graph; net-
  membership lookup via dict is enough).

## Don't touch

- `_place_parts` — Group A subagent works there; don't touch.
- `build_sch` emission tail — Group B subagent works there;
  don't touch.
- `kicad_mcp/authoring/subsystem_inference.py` — your module is
  the sibling, not a successor. Don't refactor or import from
  it (you don't need its Louvain logic).
- `ROLE_ENUM` itself — your module *predicts* values from this
  set; doesn't add new roles.
- `infer_and_partition_subsystems_to_sheets` — the
  orchestrator integrates your module into this function as a
  follow-up. You don't wire it in.

## What to return

Your final summary should include:

1. **What landed** — `role_inference.py` module + tests +
   `__init__.py` exports
2. **Test results** — pytest output (one line)
3. **Solar_charger coverage number** — what % of the 115 parts
   got a role assigned, with the per-role breakdown (e.g. "47
   passive, 16 decoupling, 8 connector, 7 power_mgmt, 4 mcu,
   2 indicator, 31 None")
4. **Worktree path + branch name** — for the orchestrator's
   merge step
5. **Any Decision conflicts** — surface explicitly if you had
   to make a call the strategy doc didn't pre-resolve
6. **Pattern-list candidates surfaced during testing** — if
   solar_charger's corpus contains lib_ids that obviously
   should be MCU / power_mgmt but didn't match your starter
   patterns, list them. The orchestrator can decide whether to
   add them in this slice or defer.

## Final sanity check before returning

- All 344+ existing tests pass.
- Your new tests in `tests/test_role_inference.py` pass.
- `git status` in the worktree shows only your intended
  changes (new module file, new test file, `__init__.py` edit).
- `git diff main` is reviewable in under 300 lines (new
  module is the bulk; the rest is small).

---

## Companion files referenced

- `design/phase_4c_keepout_strategy.md` — strategy doc + locked
  decisions
- `design/phase_4c_known_issues.md` — K20 visual half (which
  you close)
- `kicad_mcp/kicad_mcp/authoring/pcb_writer.py` — `ROLE_ENUM`,
  `default_symbol_for`
- `kicad_mcp/kicad_mcp/authoring/subsystem_inference.py` — API
  shape model
- `kicad_mcp/tests/test_subsystem_inference.py` — test pattern
  reference (especially the corpus skipif)
- `solar_charger/extracted_with_purposes.json` — 115-part
  evaluation corpus
