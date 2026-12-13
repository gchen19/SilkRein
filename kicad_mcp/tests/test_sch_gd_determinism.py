"""Phase 0a — sch_gd ``run_on_spec -> serialize`` is cross-process-deterministic.

Complements the within-process-only ``test_build_sch_determinism.py`` (which
tests the LEGACY ``build_sch`` and only compares emits generated inside ONE
process, hiding the id()-ordered drift) by exercising the sch_gd emit path
ACROSS processes.

Phase 0a fixed the sole output-reaching id()-ordered iteration
(``wire_cleanup._build_runs`` indexed segments by ``id()`` = allocation address,
which drifts across processes). The property it delivers — and the property these
tests gate — is CROSS-PROCESS determinism:

  1. CROSS-PROCESS BYTE-IDENTITY: two ``PYTHONHASHSEED=random`` subprocesses on the
     SAME spec emit byte-identically. This is exactly the id()-allocation drift the
     in-process flow cannot exhibit (allocation addresses differ across processes,
     not within one), so a subprocess pair is the discriminating test.
  2. WIRE-COUNT + UUID-SET stability across those processes: the count must never
     change (a count change would be a latent CONNECTIVITY bug a sort would mask),
     and the UUID set must be identical (UUIDs are identity-derived; the
     edit-preservation contract compares them).

⚠ The STRUCTURAL audit ("no id()-ordered iteration reaches output/selection";
FINDINGS — the sole site was ``wire_cleanup._build_runs``) is the real gate; this
sampling test is CONFIRMATION. It does NOT prove the absence of an intermittent
bug — keep the audit as the DoD.

NOTE — input-order (spec parts/nets reorder) independence is a SEPARATE property
and is NOT yet delivered: routing chains pins in ``net.nodes`` order (no canonical
pin sort), so reordering a spec's nets can change the wire COUNT. That secondary
pin-order fix is out of Phase-0a scope (cross-process determinism only); when it
lands, add an input-order-shuffle property gated by the 0c netlist-equivalence
harness (a behavior change, not a byte-golden).

Run: pytest -q kicad_mcp/tests/test_sch_gd_determinism.py
"""
from __future__ import annotations

import os
import random
import re
import subprocess
import sys
from pathlib import Path

import pytest

_FIXTURES = Path(__file__).parent / "datasets" / "hand_authored_references"
_HELPER = Path(__file__).parent / "_emit_sch_gd_subprocess.py"
_PKG_ROOT = Path(__file__).resolve().parents[1]
_UUID_RE = re.compile(r'\(uuid "[^"]*"\)')

# Fast fixtures for the per-PR inner loop. The 3 slow auto-select fixtures
# (mcu_quad_decoupling, four_sided_chip, bq25622_charger) go behind the `slow`
# marker — they exercise the SAME _build_runs code path, so the structural fix
# covers them; subprocess-sampling them is belt-and-braces.
_FAST = [
    "same_net_doubled_wire", "opamp_inverter", "crystal_load_caps",
    "crystal_rotated", "diff_pair_mirror", "signal_bus_crossing",
    "i2c_bidir_ports", "mosfet_gate_drive", "indicator_not_anchored",
    "bus_with_third_consumer", "signal_chain_3block",
    "regulator_with_fb_and_indicator", "dual_ic_star_ground",
    "dual_ldo_power_tree",
]
_SLOW = ["mcu_quad_decoupling", "four_sided_chip", "bq25622_charger"]


def _wire_count(txt: str) -> int:
    return len(re.findall(r'^\s*\(wire\b', txt, re.M))


def _uuid_set(txt: str) -> frozenset:
    return frozenset(_UUID_RE.findall(txt))


def _emit_subprocess(fixture: str, out_dir: Path) -> str:
    """Emit ``fixture`` in a fresh ``PYTHONHASHSEED=random`` subprocess. The seed
    only takes effect at interpreter start, and the allocation addresses differ
    from this process and from any sibling subprocess — so a pair of these is the
    discriminating cross-process determinism probe."""
    out = out_dir / f"{fixture}_{random.random()}.kicad_sch"
    env = {**os.environ, "PYTHONHASHSEED": "random",
           "PYTHONPATH": os.pathsep.join(
               [str(_PKG_ROOT), os.environ.get("PYTHONPATH", "")]).rstrip(os.pathsep)}
    proc = subprocess.run([sys.executable, str(_HELPER), fixture, str(out)],
                          capture_output=True, text=True, env=env, timeout=300)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return out.read_text()


def _assert_cross_process_stable(fixture: str, out_dir: Path) -> None:
    a = _emit_subprocess(fixture, out_dir)
    b = _emit_subprocess(fixture, out_dir)
    assert _wire_count(a) == _wire_count(b), (
        f"{fixture}: wire COUNT differs across processes "
        f"({_wire_count(a)} != {_wire_count(b)}) — latent connectivity bug, "
        f"NOT a cosmetic reorder.")
    assert _uuid_set(a) == _uuid_set(b), (
        f"{fixture}: UUID set drifted across processes — UUIDs must be "
        f"identity-derived (the edit-preservation contract compares them).")
    assert a == b, (
        f"{fixture}: cross-process emit differs — an id()-ordered iteration "
        f"(allocation-address dependent) reached output (see _build_runs).")


@pytest.mark.parametrize("fixture", _FAST)
def test_emit_is_cross_process_deterministic(fixture: str, tmp_path: Path) -> None:
    """Two PYTHONHASHSEED=random subprocesses emit the SAME spec byte-identically
    (and with identical wire count + UUID set)."""
    _assert_cross_process_stable(fixture, tmp_path)


@pytest.mark.slow
@pytest.mark.parametrize("fixture", _SLOW)
def test_emit_is_cross_process_deterministic_slow(fixture: str, tmp_path: Path) -> None:
    """The slow auto-select fixtures, same cross-process property."""
    _assert_cross_process_stable(fixture, tmp_path)
