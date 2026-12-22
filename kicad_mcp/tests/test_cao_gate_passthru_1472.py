"""SR-1472 — the connection_aware_orient gate must forward every caller parameter.

`_run_once` dispatches to `_gate_connection_aware_orient`, which **re-enters
`_run_once`** for each candidate and for the build it returns. That inner call
is the frame that SHIPS, so anything missing from the passthru is honoured at
depth 1 and silently reverted to the module default at depth 2 — on the 14
corpus fixtures whose recorded combo carries this lever.

The passthru used to be a hand-typed `dict(...)` of 48 keys against a
63-parameter signature. The 10 it missed were real levers, `wire_net_names` and
`pinned_refs` among them. A hand-maintained mirror of a signature that long
cannot stay correct; the fix derives it, and this test is what keeps it derived.

The assertion is deliberately on the EXCLUSIONS, not on a key count: a count
drifts silently every time a parameter is added, which is the failure being
fixed.
"""
from __future__ import annotations

import inspect

import pytest

from kicad_mcp.authoring.sch_gd import glue as G
from kicad_mcp.authoring.sch_gd.verification import golden
from tests._stat_led_parallel import bq25622_with_led_parallel_to_stat

#: The only parameters the gate may withhold, each for a structural reason.
#: Adding to this set is a decision; adding a parameter to `_run_once` is not.
_EXPECTED_EXCLUDES = {
    "spec",                     # positional
    "diag",                     # passed separately
    "connection_aware_orient",  # re-passing it would recurse into the gate
    "_orient_overrides",        # the gate sets it per candidate — the leaf marker
    "_declash_seed",            # the declash gate's own re-entry markers,
    "_declash_round",           # not this gate's to forward
}


def _captured_passthru() -> dict:
    """The dict the gate is actually handed, from a real dispatch."""
    seen: dict = {}
    orig = G._gate_connection_aware_orient

    def spy(spec, passthru, diag=None):
        seen.update(passthru)
        raise _Stop

    class _Stop(Exception):
        pass

    G._gate_connection_aware_orient = spy
    try:
        G._run_once(golden.load_spec("signal_bus_crossing"),
                    connection_aware_orient=True)
    except _Stop:
        pass
    finally:
        G._gate_connection_aware_orient = orig
    assert seen, "the gate was never dispatched — fixture or lever name changed"
    return seen


def test_the_gate_forwards_every_parameter_but_the_declared_exclusions():
    params = set(inspect.signature(G._run_once).parameters)
    missing = params - set(_captured_passthru())
    assert missing == _EXPECTED_EXCLUDES, (
        f"the gate drops {sorted(missing - _EXPECTED_EXCLUDES)} and withholds "
        f"nothing for {sorted(_EXPECTED_EXCLUDES - missing)}. Every parameter "
        f"not in _EXPECTED_EXCLUDES must reach the inner _run_once — that is "
        f"the frame that ships (SR-1472).")


@pytest.mark.parametrize("lever", ["wire_net_names", "pinned_refs",
                                   "interior_pin_labels", "lane_arbiter"])
def test_the_levers_that_were_being_dropped_now_arrive(lever):
    """Four of the ten by name, so a regression names itself rather than
    showing up as a set-difference the reader has to decode."""
    assert lever in _captured_passthru(), (
        f"{lever} is not forwarded — it was one of the 10 SR-1472 found "
        f"silently reverting to the module default in the shipped frame.")


def test_a_caller_value_survives_to_the_inner_run():
    """The end-to-end shape of the bug: set a lever at depth 1, assert the gate
    is handed that value rather than the module default."""
    seen = {}
    orig = G._gate_connection_aware_orient

    class _Stop(Exception):
        pass

    def spy(spec, passthru, diag=None):
        seen.update(passthru)
        raise _Stop

    G._gate_connection_aware_orient = spy
    try:
        G._run_once(golden.load_spec("signal_bus_crossing"),
                    connection_aware_orient=True, wire_net_names=True)
    except _Stop:
        pass
    finally:
        G._gate_connection_aware_orient = orig
    assert seen.get("wire_net_names") is True, (
        f"caller set wire_net_names=True; gate received "
        f"{seen.get('wire_net_names')!r}")


def test_a_lever_on_a_cao_combo_reaches_the_shipped_frame():
    """The behavioural end of the bug: a lever composed onto
    `connection_aware_orient` must move the shipped (depth-2) emit.

    `timer_555_pwm` recorded `stat_fanout` on top of `connection_aware_orient`.
    Under the hand-typed passthru the lever never reached the inner `_run_once`,
    so the emit with and without it was BYTE-IDENTICAL — which is also why the
    selector "accepted" it: a no-op candidate never fails the guard. With the
    passthru derived, the lever applied in the shipped frame, the emit moved
    (measured: `(0,0,9,9)` → `(0,1,9,10)` on the production lex, a HARD), and
    the selector declined it.

    SR-2157: that carrier was itself a false motif — the timer's "indicator" was
    its 1N4148 steering diode. With the indicator required to be an LED,
    `stat_fanout` is a correct no-op on the timer, so the probe moved to
    `bq25622_charger`, the STAT LED chain the lever was built for (its recorded
    combo is `{}`, so the CAO frame is composed explicitly here).

    #366: that fixture's spec had the LED wired parallel to the STAT pin and is now
    corrected, so the probe builds the first wiring itself (`_stat_led_parallel`).

    Two fixed emits, ~40 s. Asserts only that the lever is visible in the
    shipped frame; the selection itself is the registry tier's lock."""
    from kicad_mcp.authoring.sch_gd.layer3_judgment.detectors import (
        _has_indicator_motif,
    )
    spec = bq25622_with_led_parallel_to_stat()
    assert _has_indicator_motif(spec), (
        "the probe needs a circuit where stat_fanout has a motif to act on")
    cao = {"connection_aware_orient": True}
    with_lever = dict(cao, stat_fanout=True)
    a = golden.canonicalize(golden.emit_shipped(spec, cao))
    b = golden.canonicalize(golden.emit_shipped(spec, with_lever))
    assert a != b, (
        "stat_fanout on top of connection_aware_orient produced a byte-identical "
        "emit — the lever is being dropped by the gate's passthru again (SR-1472)")
