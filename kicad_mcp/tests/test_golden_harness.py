"""Phase 0b — two-tier golden harness + invariant units for the sch_gd corpus.

The committed golden for each of the 17 corpus fixtures is the canonicalized
fixed-combo emit (``_run_once(spec, **combo)`` → serialize(center_on_page=True,
relocate_crossing_stubs=True) → canonicalize) plus the recorded production combo
(``select_lever_combo_registry(spec)``). The FAST default gate re-emits under the recorded
combo, canonicalizes, and asserts byte-identity against the golden (~1-9 s/fixture);
this is the Phase-2 inner loop (Phase 2 changes no output).

Goldens live under ``tests/goldens/sch_gd_emit/<fixture>.canon.sch`` +
``<fixture>.combo.json``. Regenerate with ``SCH_GD_UPDATE_GOLDENS=1`` — but the
combo regen pays the slow O(N²) sweep, so the committed goldens are generated once
(see the module-level note) and the default gate never re-runs selection.

Also here:
  * the SLOW auto-select selection-golden (gates Phase 1/3) behind ``slow``;
  * the (B) lex-non-regression invariant unit.

The (E) cross-consumer tripwire and the (G) negative controls live in their own
files (``test_cross_consumer_lethal.py`` / ``test_phase0_negative_controls.py``).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.authoring.pcb_writer import _PASSIVE_FAMILIES, footprint_namespace_for
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from kicad_mcp.authoring.sch_gd.verification import invariants as inv
from tests._tps61235_assets import symbol_findable
from tests._warm_selection import warm

ALL_FIXTURES = gh.list_fixtures()


@pytest.fixture(scope="module", autouse=True)
def _tps61235_symbol():
    """The ``tps61235`` spec cites its symbol by library id; read the committed one."""
    with symbol_findable():
        yield


def _recorded_combo(fx: str) -> dict:
    cp = gh.GOLDEN_DIR / f"{fx}.combo.json"
    assert cp.exists(), (
        f"missing combo golden for {fx}: {cp}. "
        f"Generate goldens with SCH_GD_UPDATE_GOLDENS=1.")
    return json.loads(cp.read_text())["combo"]


# --- 0b FAST emit-golden (Phase 2 inner loop), ALL 17 fixtures ---------------

@pytest.mark.parametrize("fx", ALL_FIXTURES)
def test_emit_golden_fast(fx):
    """canonicalize(_run_once(spec, **recorded_combo)) == committed canonical
    golden. Phase 2 must keep this green (it changes no output)."""
    if not gh.updating():
        # surface a clear failure if the golden is missing rather than silently
        # writing it (the harness writes on update OR when missing).
        assert (gh.GOLDEN_DIR / f"{fx}.canon.sch").exists(), (
            f"missing canon golden for {fx}; run SCH_GD_UPDATE_GOLDENS=1")
    combo = _recorded_combo(fx) if (gh.GOLDEN_DIR / f"{fx}.combo.json").exists() else None
    r = gh.check_emit_golden(fx, combo=combo)
    assert r.ok, f"{r.detail}\n{r.diff}"


# --- 0b SLOW selection-golden (Phase 1/3 gate) ------------------------------

@pytest.mark.slow
@pytest.mark.parametrize("fx", ALL_FIXTURES)
def test_selection_golden_slow(fx):
    """Auto-select emit canonical-identical to the committed golden. Behavior-
    CHANGING phases re-baseline with SCH_GD_UPDATE_GOLDENS=1 and a reviewed diff."""
    # Skip fixtures with no committed selection golden (mirrors test_emit_golden_fast's
    # assert-exists guard). Without this, check_selection_golden AUTO-WRITES an ephemeral
    # golden and returns PASS — verifying NOTHING — after a 15-90 min big-IC auto-select
    # sweep. On CI (21 of 38 fixtures uncommitted) those vacuous sweeps dominate the heavy
    # nightly's wall time and destabilize its xdist workers. Regenerate with
    # SCH_GD_UPDATE_GOLDENS=1 to bring a fixture back under the gate.
    if not gh.updating() and not (gh.GOLDEN_DIR / f"{fx}.canon.sch").exists():
        pytest.skip(f"no committed selection golden for {fx}; run SCH_GD_UPDATE_GOLDENS=1")
    warm(fx, gh.load_spec(fx))  # SR-3573: time only; no record, no warm-up
    r = gh.check_selection_golden(fx)
    assert r.ok, f"{r.detail}\n{r.diff}"


# --- (B) lex non-regression invariant unit -----------------------------------

def test_B_lex_non_regression_unit():
    assert inv.lex_non_regression((1, 2, 3, 4), (1, 2, 3, 4))      # equal ok
    assert inv.lex_non_regression((1, 2, 3, 4), (1, 2, 3, 3))      # cosmetic better
    assert not inv.lex_non_regression((0, 0, 0, 0), (1, 0, 0, 0))  # lethal worse
    assert inv.lex_lt((0, 5, 9, 9), (1, 0, 0, 0))                  # lethal dominates


# --- chip-passive class invariant over the committed corpus (SR-417 / SR-505) ----

_PASSIVE_FP_RE = re.compile(r"^kicad_mcp:([A-Za-z])_(\S+)$")


def _stamped_passives(canon_path: Path):
    """Yield ``(ref, footprint, family)`` for every chip-passive footprint
    stamped in a canon golden. ``lib_symbols`` entries carry an empty Footprint
    and so never match."""
    tree = sexpr.loads(canon_path.read_text())
    for sym in sexpr.find_all(tree, "symbol"):
        props = {
            p[1]: p[2] for p in sexpr.find_all(sym, "property")
            if len(p) >= 3 and isinstance(p[1], str) and isinstance(p[2], str)
        }
        ref, fp = props.get("Reference"), props.get("Footprint")
        if not ref or not fp:
            continue
        m = _PASSIVE_FP_RE.match(fp)
        if m is not None and m.group(2) in _PASSIVE_FAMILIES:
            yield ref, fp, m.group(2)


def test_passive_footprint_class_matches_ref_prefix():
    """No committed golden may stamp a chip-passive footprint whose class letter
    contradicts the symbol's reference prefix — SR-417's invariant.

    A ``C1`` on an 0402 land is ``kicad_mcp:C_0402``, never ``kicad_mcp:R_0402``.
    Before this guard the invariant was only enforced *indirectly*, via whichever
    goldens happened to contain a passive, so a stale re-record could re-enshrine
    the bug silently — which is exactly what SR-505 was: two goldens left at the
    pre-SR-417 value, red on ``main`` and in no deselect list."""
    offenders: list[str] = []
    checked = 0
    goldens = sorted(gh.GOLDEN_DIR.glob("*.canon.sch"))
    assert goldens, f"no canon goldens under {gh.GOLDEN_DIR}"
    for gp in goldens:
        for ref, fp, family in _stamped_passives(gp):
            checked += 1
            expect = footprint_namespace_for(ref, family)
            if fp != expect:
                offenders.append(f"{gp.stem}: {ref} stamps {fp!r}, expected {expect!r}")
    assert checked, "guard scanned no chip passives — parser or corpus changed shape"
    assert not offenders, (
        f"{len(offenders)} chip-passive footprint(s) contradict their ref prefix "
        f"(of {checked} scanned); the goldens are stale vs SR-417 — re-record with "
        "SCH_GD_UPDATE_GOLDENS=1:\n  " + "\n  ".join(offenders)
    )
