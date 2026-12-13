"""Issue SR-1182 — the SR-767 gate grades the board the FILE describes.

`emit_ifa_board` writes `(loss_tangent 0.02)` into the stackup, KiCad writes it
for any real board, and `parse_stackup` read `epsilon_r` while dropping the
`loss_tangent` sitting beside it. So the gate was not choosing a conservative
default — it was discarding the board's own statement of what it is made of and
verdicting a board-shaped vacuum.

That reframes the `needs-decision`: not "should the gate be lossy?" but "should
the gate honour the file?" — and the second question answers itself.

Two things this pins that were previously invisible:

* **the bias is not one-signed.** "Efficiency is an upper bound" is the half
  that happens to be conservative. Loss adds series resistance, so it walks R
  TOWARD the port: on the under-matched sub-GHz case a lossless solve grades
  |S11| HARDER than reality (a wrong REFUSE), and on an over-matched one
  EASIER (a wrong PASS). |S11| is what this gate grades.
* **a recipe change used to be invisible to a stored verdict.** Sidecars are
  keyed by board SHA-256 and f0, so flipping the laminate left every recorded
  verdict looking current.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.analysis.impedance import parse_stackup
from kicad_mcp.openems.antenna_gate import (
    RECIPE_DEFAULTS,
    _declared_tan_delta,
    _loss_caveat,
    _loss_model_stale,
    check_antenna_verdicts,
    recipe_for,
    write_verdict_sidecar,
)
from kicad_mcp.openems.export import _resolve_loss_tangent

REPO = Path(__file__).resolve().parents[2]
#: SR-1345: a CURRENT verdict also names its copper — the gate grades σ = 5.8e7
#: by default, so the fixtures below that assert "current" record it. The
#: conductor side has its own tests in test_openems_1345_gate_copper.py.
SIGMA = RECIPE_DEFAULTS["copper_conductivity_s_per_m"]
COUPON = (REPO / "kicad_mcp" / "examples" / "phase_7c_openems"
          / "microstrip_50ohm.kicad_pcb")


# --- the board declares a laminate, and we now read it ----------------------

def test_parse_stackup_keeps_the_declared_loss_tangent():
    """The value was in the file all along, one token from `epsilon_r`."""
    diels = [sl for sl in parse_stackup(COUPON) if sl.kind == "dielectric"]
    assert diels, "fixture lost its dielectric layer"
    assert diels[0].eps_r == pytest.approx(4.4)
    assert diels[0].loss_tangent == pytest.approx(0.02), (
        "the stackup declares (loss_tangent 0.02) — dropping it is what made "
        "every gate verdict a lossless one")


def test_resolve_loss_tangent_sentinel():
    st = parse_stackup(COUPON)
    # "stackup" takes what the board says…
    assert _resolve_loss_tangent("stackup", st) == (0.02, 0.02)
    # …None stays lossless (every non-gate caller is unchanged), but the
    # declared value is still reported, so a lossless run is legible as a
    # CHOICE rather than as missing data.
    assert _resolve_loss_tangent(None, st) == (None, 0.02)
    # …an explicit 0 is a deliberate lossless and survives a default flip.
    assert _resolve_loss_tangent(0.0, st) == (0.0, 0.02)
    # …an explicit number wins over the board.
    assert _resolve_loss_tangent(0.03, st) == (0.03, 0.02)
    # …and a board with no stackup declares nothing.
    assert _resolve_loss_tangent("stackup", []) == (None, None)
    with pytest.raises(ValueError, match="loss_tangent"):
        _resolve_loss_tangent("lossy", st)


def test_the_gate_defaults_to_the_boards_declared_laminate():
    assert RECIPE_DEFAULTS["loss_tangent"] == "stackup"
    # SR-1183: constant_kappa is the measured choice — all models coincide at f0
    # where the verdict is graded, and it gets the LEVEL right to ~1 % where
    # the dispersive fits carry a ~10 % realized-loss bias.
    assert RECIPE_DEFAULTS["dielectric_model"] == "constant_kappa"
    assert recipe_for(915e6)["loss_tangent"] == "stackup"
    # …and a deliberate lossless run is still one keyword away.
    assert recipe_for(915e6, loss_tangent=0)["loss_tangent"] == 0


def test_declared_tan_delta_reads_the_board_and_tolerates_a_missing_one(tmp_path):
    assert _declared_tan_delta(COUPON) == pytest.approx(0.02)
    assert _declared_tan_delta(tmp_path / "nope.kicad_pcb") is None
    bare = tmp_path / "bare.kicad_pcb"
    bare.write_text("(kicad_pcb (version 20241229))")
    assert _declared_tan_delta(bare) is None


# --- the caveat names BOTH directions of the bias ---------------------------

def test_lossless_caveat_names_the_direction_that_is_not_conservative():
    c = _loss_caveat({"declared_loss_tangent": 0.02})
    assert "LOSSLESS" in c and "DECLARES" in c
    # the half that flatters…
    assert "UPPER BOUND" in c.upper()
    # …and the half that does not, which is the one the gate grades on.
    assert "wrong REFUSE" in c and "wrong PASS" in c
    assert "S11" in c

    # A board that declares nothing says so differently — the reader needs to
    # know whether a lossless verdict ignored data or had none.
    bare = _loss_caveat({})
    assert "declares no loss tangent" in bare
    assert "DECLARES" not in bare


def test_lossy_caveat_says_where_the_number_came_from():
    from_board = _loss_caveat({"loss_tangent": 0.02, "declared_loss_tangent": 0.02,
                               "dielectric_model": "constant_kappa"})
    assert "the board's declared stackup" in from_board
    from_recipe = _loss_caveat({"loss_tangent": 0.03, "declared_loss_tangent": 0.02,
                                "dielectric_model": "constant_kappa"})
    assert "the recipe" in from_recipe


# --- a recipe change no longer hides behind the board SHA -------------------

def test_a_lossless_verdict_on_a_laminate_board_is_stale():
    assert _loss_model_stale({"loss_model": {}}, 0.02)
    # A verdict recorded before `loss_model` existed carries no key at all —
    # it WAS lossless, so it must go stale rather than look current.
    assert _loss_model_stale({}, 0.02)
    # Matching laminate is current; a board that declares nothing and a
    # lossless verdict agree.
    assert _loss_model_stale({"loss_model": {
        "loss_tangent": 0.02, "copper_conductivity_s_per_m": SIGMA}}, 0.02) is None
    assert _loss_model_stale({"loss_model": {
        "copper_conductivity_s_per_m": SIGMA}}, None) is None
    # A different tan δ is stale in either direction.
    assert _loss_model_stale({"loss_model": {"loss_tangent": 0.02}}, 0.01)
    assert _loss_model_stale({"loss_model": {"loss_tangent": 0.02}}, None)


def test_check_antenna_verdicts_reports_the_laminate_staleness(tmp_path):
    """End to end through the sidecar: a stored lossless PASS on a board that
    declares a laminate must not read as `passed`."""
    board = tmp_path / "ant.kicad_pcb"
    board.write_text(COUPON.read_text())          # declares tan δ 0.02
    from kicad_mcp.openems.antenna_gate import pcb_sha256

    report = {
        "antenna_ref": "AE1", "f0_hz": 915e6, "pcb_sha256": pcb_sha256(board),
        "passed": True, "stage": "verdict",
        "s11": {"in_band_max_db": -12.0}, "resonance": {"detuning_pct": 0.3},
        "loss_model": {"lossless": True},          # measured on vacuum
    }
    write_verdict_sidecar(board, report)
    out = check_antenna_verdicts(board, [{"ref": "AE1", "f0_hz": 915e6}])
    row = out["antennas"][0]
    assert row["status"] == "stale", row
    assert "LOSSLESS" in row["detail"] and "0.02" in row["detail"]
    assert out["ok"] is False

    # Re-record it on the declared laminate and it goes current again.
    report["loss_model"] = {"loss_tangent": 0.02, "lossless": False,
                            "copper_conductivity_s_per_m": SIGMA}
    write_verdict_sidecar(board, report)
    row2 = check_antenna_verdicts(board, [{"ref": "AE1", "f0_hz": 915e6}])["antennas"][0]
    assert row2["status"] == "passed", row2


def test_laminate_staleness_warns_fab_rather_than_blocking_it(tmp_path):
    """Blast radius of the default flip, pinned.

    Every verdict recorded before SR-1182 was measured lossless, so this change
    turns all of them stale at once. That must land in ``warnings`` — telling
    the user to re-gate — and NOT in ``errors``, which is what
    ``export_fab_package`` refuses on. A correctness fix that bricks existing
    fab bundles would be its own bug.
    """
    from kicad_mcp.openems.antenna_gate import pcb_sha256

    board = tmp_path / "ant.kicad_pcb"
    board.write_text(COUPON.read_text())          # declares tan δ 0.02
    write_verdict_sidecar(board, {
        "antenna_ref": "AE1", "f0_hz": 915e6, "pcb_sha256": pcb_sha256(board),
        "passed": True, "s11": {"in_band_max_db": -12.0},
        "resonance": {"detuning_pct": 0.3}, "loss_model": {"lossless": True},
    })
    out = check_antenna_verdicts(board, [{"ref": "AE1", "f0_hz": 915e6}])
    assert any("stale" in w for w in out["warnings"]), out["warnings"]
    assert out["errors"] == [], (
        "a stale laminate must warn, not refuse — errors are what fab blocks on")


def test_sidecar_keeps_the_loss_model(tmp_path):
    """The staleness check can only work if the sidecar stores what it needs."""
    board = tmp_path / "ant.kicad_pcb"
    board.write_text(COUPON.read_text())
    write_verdict_sidecar(board, {
        "antenna_ref": "AE1", "f0_hz": 915e6, "passed": True,
        "loss_model": {"loss_tangent": 0.02, "lossless": False},
    })
    doc = json.loads(next(tmp_path.glob("*antenna_verdict.json")).read_text())
    assert doc["antennas"]["AE1"]["loss_model"]["loss_tangent"] == 0.02
