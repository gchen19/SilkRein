"""SR-766 — a declared intent field cannot land without declaring its consumers.

The SR-544 defect class is declared intent silently dropped at a stage boundary:
SR-544 (impedance width dropped before routing — 50 ohm net routed at 116 ohm, no
warning), SR-548 (rotation honoured by PCB, dropped by the schematic emitter),
SR-547 (keep-out exception dropped at DSN export), SR-719/SR-754 (a tool missing from
two hand-maintained lists). Five occurrences, five point fixes, nothing stopping
the sixth.

This is the CI diff-guard SR-766 asks for: the matrix in
``authoring/intent_consumers.py`` is diffed against the actual dataclasses, so a
new field on the spec surface fails CI until somebody says who reads it.

⚠ The guard deliberately does NOT verify that the declared consumers are
correct — only that a declaration exists. Verifying reach is SR-766's item 3 (a
per-field harness asserting observably different output at the terminal
consumer), which trails per subsystem. A gate that claimed to check reach while
only checking presence would be the "gate that passes without asserting its
thing" bug this repo treats as priority:high.
"""
from __future__ import annotations

import dataclasses as dc

import pytest

from kicad_mcp.authoring import pcb_writer as P
from kicad_mcp.authoring.intent_consumers import (
    INTENT_CONSUMERS,
    declared_fields,
    single_stage_fields,
)

#: The spec surface the matrix covers.
_SPEC_CLASSES = ("PartSpec", "NetSpec", "CircuitSpec", "BoardSpec")


def _actual_fields() -> set[str]:
    out: set[str] = set()
    for name in _SPEC_CLASSES:
        T = getattr(P, name, None)
        assert T is not None and dc.is_dataclass(T), (
            f"{name} is no longer a dataclass on pcb_writer — the matrix's "
            f"scope has moved and this guard is measuring nothing")
        out |= {f"{name}.{f.name}" for f in dc.fields(T)}
    return out


def test_every_spec_field_declares_its_consumers():
    """THE guard. A new intent field with no matrix entry fails here."""
    missing = sorted(_actual_fields() - declared_fields())
    assert not missing, (
        "these spec fields have no entry in authoring/intent_consumers.py — "
        "declare which stages read them (an empty list is allowed, and is "
        "itself the SR-544 shape worth commenting):\n  " + "\n  ".join(missing))


def test_the_matrix_has_no_stale_entries():
    """The other direction: a removed field must not linger in the matrix, or
    the count stops meaning anything."""
    stale = sorted(declared_fields() - _actual_fields())
    assert not stale, (
        "authoring/intent_consumers.py declares fields that no longer exist:\n  "
        + "\n  ".join(stale))


def test_the_guard_is_scoped_to_the_real_spec_surface():
    """A guard over an empty or tiny set would pass while asserting nothing.
    The spec surface was 68 fields when this landed; hold a floor well under
    that so a genuine shrink is still allowed, but an empty scan is not."""
    actual = _actual_fields()
    assert len(actual) >= 50, (
        f"only {len(actual)} spec fields discovered — the matrix's scope has "
        f"collapsed and this guard would pass vacuously")
    assert len(INTENT_CONSUMERS) >= 50


@pytest.mark.parametrize("cls", _SPEC_CLASSES)
def test_each_spec_class_is_represented(cls):
    """Catches the scope regressing one CLASS at a time — a whole dataclass
    dropping out would otherwise still satisfy the floor above."""
    assert any(k.startswith(cls + ".") for k in INTENT_CONSUMERS), (
        f"no {cls} field is declared; the matrix has lost a whole class")


def test_single_stage_fields_are_reported_not_forbidden():
    """A field reaching exactly one stage is where SR-544 bites — but several are
    single-stage BY DESIGN (``sch_rotation_deg`` is schematic-only on purpose),
    so this reports rather than fails. It exists so the list is visible in a
    test run and cannot quietly grow to cover everything."""
    lone = single_stage_fields()
    assert len(lone) < len(INTENT_CONSUMERS) / 2, (
        f"{len(lone)} of {len(INTENT_CONSUMERS)} fields reach at most one "
        f"stage — the matrix has stopped distinguishing anything")
