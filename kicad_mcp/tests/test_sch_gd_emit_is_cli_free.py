"""SR-624 — the sch_gd emitter must never shell out to ``kicad-cli``.

``_run_once`` is contracted to be a pure function of ``(spec, combo)``; the
two-tier golden harness, the cross-process determinism test and the emit memo
(``verification/emit_cache.py``) all rest on that. The PWR_FLAG de-stack
score-gate used to break it by comparing ``kicad-cli sch erc`` error counts
between the de-stacked and coincident emits. Measured on the macOS runner
(kicad-cli 10.0.1, 2026-07-27), that count is NOT reproducible for the same
input file — 22 of 600 invocations returned 0 where the rest returned 1, all
with returncode 0 and a complete report — so the gate reverted every flag on
~3-5 % of emits and the golden went red at random.

``kicad-cli`` belongs in the VERIFICATION tier (``verification/netlist.py``,
the ERC/DRC gates the agent loop runs after a build), never in the emitter.
This test pins that boundary: it spies on the one chokepoint every CLI call
goes through, ``KiCadCli._run``, and asserts the emit makes none.

``opamp_noninverting`` is the fixture the regression was found on — under
``{pin_anchor}`` its GND rail carries a de-stacked flag, so it exercises the score-gate rather than
skipping it (asserted below, or the test would pass vacuously).
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch_gd.verification import golden as gh

FIXTURE = "opamp_noninverting"
PINNED_COMBO = {"pin_anchor": True}


@pytest.fixture
def cli_spy(monkeypatch):
    """Record every ``kicad-cli`` invocation instead of running it."""
    import kicad_mcp.cli as cli_mod

    calls: list[tuple] = []

    def _spy(self, *args: str):
        calls.append(args)
        raise AssertionError(
            "the sch_gd emitter shelled out to kicad-cli: " + " ".join(args))

    monkeypatch.setattr(cli_mod.KiCadCli, "_run", _spy)
    return calls


def test_run_once_never_shells_out_to_kicad_cli(cli_spy):
    from kicad_mcp.authoring.sch_gd.glue import _run_once

    # #129: pinned, not read off the combo golden. The recorded pick moved to
    # {connection_aware_orient, pin_anchor}, which de-stacks no flag; this combo
    # (the pick before #129) still reaches the de-stack score-gate.
    combo = PINNED_COMBO
    res = _run_once(gh.load_spec(FIXTURE), **combo)

    assert cli_spy == [], f"emit invoked kicad-cli {len(cli_spy)}x: {cli_spy}"
    # Guard against a vacuous pass: this fixture must actually reach the
    # PWR_FLAG de-stack score-gate, which only runs when some flag de-stacked.
    assert any(ps.flag_at is not None for ps in res.geometry.power_symbols), (
        f"{FIXTURE} no longer de-stacks any PWR_FLAG — pick a fixture that does, "
        "or this test stops covering the score-gate")
