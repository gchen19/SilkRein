"""S1 — the opt-in ``power_glyph_avoid_pierce`` lever (default OFF).

``_run_once(power_glyph_avoid_pierce=True)`` extends the last-actor
``refine_power_glyphs`` honest-cost descent to also minimise
``wire_through_own_power_body`` — a power glyph pierced by ITS OWN pin→glyph
stub. The descent PREFERS the ``_pwr_stub_candidates`` relocation / rotation
that puts the glyph body OFF its own stub (lexicographic ``(pierce, cost)``
objective), and a FINAL-serialized-frame guard in ``glue._run_once`` reverts the
whole pass unless the EMITTED pierce count strictly drops with no
``(lethal, hard, soft)`` tier rise (invariant #1 — the in-memory pool the descent
gates on diverges from the serialized frame after ``relocate_crossing_stubs`` /
centering).

Toy fixture: a synthetic IC with a VCC+GND power pin on BOTH lateral (left+right)
sides. Lateral power pins get the conventional rot-0 glyph, so each own stub runs
horizontally THROUGH its triangle body — four structural own-pierces.

SR-824 — why the CONTROL moved off the toy.

The toy used to also be where the lever was observed working: the comment said
"ringed on two sides, an in-place re-face collides, so these survive the
DEFAULT-ON ``glyph_pierce_refine``". That stopped being true. The refine got
better and now clears all four on its own, measured on main@2b723947:

    _run_once(toy, glyph_pierce_refine=False)   lex (0,4,0,3)  pierce 4
    _run_once(toy)                        DEFAULT lex (0,0,0,4)  pierce 0
    _run_once(toy, power_glyph_avoid_pierce=True) lex (0,0,0,4)  pierce 0

With nothing left to drop the lever cannot fire, so ``base_p > 0`` and
``on != off`` both failed — an improvement wearing a red hat, and two ledger
entries. Making the toy harder does NOT fix it: crowding it with a second decap
pair, or ringing power on all four sides, leaves a residual the DEFAULT refine
misses AND the lever cannot clear either (base p=1 → lever p=1 on both
variants), so a synthetic re-anchor would have swapped one dead control for a
differently dead one.

The corpus already had live controls. Measured the three fixtures the ledger
records the rescue composing this lever on:

    debug_header_cortex10   base (0,1,0,4) p=1  ->  lever (0,0,0,3) p=0   LIVE
    tps25810                base (1,2,3,1) p=2  ->  lever (1,0,3,1) p=0   live
    indicator_not_anchored  base (0,0,0,9) p=0  ->  lever (0,0,0,9) p=0   dead

``debug_header_cortex10`` was the one enshrined here: lethal-free in both
frames, the lever took its pierce 1→0 and its HARD 1→0. SR-1954 retired it: its
one residual pierce was a wire 1.27 mm beside a PWR_FLAG's stem — inside the
glyph's keep-out box, 0.52 mm clear of the diamond KiCad draws — and the
eyeball lens now prices the drawn ink, so the control went dead (base p=0).
``tps25810`` is the live one now: two REAL pierces (the GND flag's own L-stub
through its diamond, pens overlapping), base (1,6,3,2) p=2 → lever (1,4,3,2)
p=0. It carries a standing LETHAL in both frames, which the contract tolerates
(lethal may not RISE). A real corpus fixture is a stronger anchor than a
synthetic toy anyway — it is a sheet users actually receive.

The toy stays, for the two things it is still good at: the no-leak byte-identity
check, and a guard that its four structural pierces still EXIST pre-refine, so
"the toy generates no pierces at all" can never again be mistaken for "the lever
works".

Contract asserted (not exact magnitudes, so it survives cost-weight tuning):
  (a) on the LIVE control, the lever strictly DROPS the emitted
      ``wire_through_own_power_body`` count with no lethal/HARD/SOFT tier rise
      (final serialized frame — invariant #1);
  (b) the lever emit is ERC-error-clean (kicad-cli sch erc);
  (c) DEFAULT OFF is byte-identical to the flag explicitly False (no silent leak
      into the default), and on the live control the lever ON genuinely fires
      (emitted bytes differ);
  (d) the toy still carries its structural pierces with the default-ON refine
      disabled — the toy's own reason to exist.
"""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.serialize import serialize, serialize_to_file
from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
from kicad_mcp.authoring.sch_gd.verification.legibility_floor import LEGIBILITY_KINDS

_PIERCE = "wire_through_own_power_body"


def _pin(num: str, name: str, x: float, y: float, ang: int) -> str:
    return (f'\t\t\t(pin passive line (at {x} {y} {ang}) (length 2.54)'
            f'\n\t\t\t\t(name "{name}" (effects (font (size 1.27 1.27))))'
            f'\n\t\t\t\t(number "{num}" (effects (font (size 1.27 1.27)))))')


_SYM = (
    '\t(symbol "TOY6_SYM:TOY6"\n\t\t(pin_names (offset 1.016) (hide yes))\n'
    '\t\t(exclude_from_sim no) (in_bom yes) (on_board yes)\n'
    '\t\t(property "Reference" "U" (at 0 9 0) (effects (font (size 1.27 1.27))))\n'
    '\t\t(property "Value" "TOY6" (at 0 -9 0) (effects (font (size 1.27 1.27))))\n'
    '\t\t(property "Footprint" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
    '\t\t(property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) (hide yes)))\n'
    '\t\t(symbol "TOY6_0_1"\n\t\t\t(rectangle (start -5.08 -6.35) (end 5.08 6.35)'
    ' (stroke (width 0.254) (type default)) (fill (type background))))\n'
    '\t\t(symbol "TOY6_1_1"\n'
    + _pin("1", "VCC_L", -7.62, 3.81, 0) + "\n"
    + _pin("2", "GND_L", -7.62, 1.27, 0) + "\n"
    + _pin("3", "IO_L", -7.62, -3.81, 0) + "\n"
    + _pin("4", "VCC_R", 7.62, 3.81, 180) + "\n"
    + _pin("5", "GND_R", 7.62, 1.27, 180) + "\n"
    + _pin("6", "IO_R", 7.62, -3.81, 180) + "\n"
    + '\t\t)\n\t\t(embedded_fonts no)\n\t)')


def _part(ref, val, sym, fp, at, rot=0.0, extra=None):
    d = {"ref": ref, "value": val, "symbol": sym, "footprint": fp,
         "subsystem": "toy", "sheet": "main", "at_mm": at, "rotation_deg": rot}
    if extra:
        d.update(extra)
    return d


def _toy_spec() -> dict:
    """Fresh (mutation-safe) copy of the two-sided-power-pierce toy spec."""
    return json.loads(json.dumps({
        "_lib_symbols": {"TOY6_SYM:TOY6": _SYM},
        "parts": [
            _part("U1", "TOY6", "TOY6_SYM:TOY6", "QFN-6", [110.0, 95.0]),
            _part("C1", "100nF", "Device:C", "0402", [95.0, 100.0], 90.0, {"decouples": "U1.1"}),
            _part("C2", "100nF", "Device:C", "0402", [125.0, 100.0], 270.0, {"decouples": "U1.4"}),
            _part("R1", "10K", "Device:R", "0402", [95.0, 88.0]),
            _part("R2", "10K", "Device:R", "0402", [125.0, 88.0]),
        ],
        "nets": [
            {"name": "VCC", "nodes": [["U1", "1"], ["U1", "4"], ["C1", "1"],
                                       ["C2", "1"], ["R1", "1"], ["R2", "1"]]},
            {"name": "GND", "nodes": [["U1", "2"], ["U1", "5"], ["C1", "2"], ["C2", "2"]]},
            {"name": "IOL", "nodes": [["U1", "3"], ["R1", "2"]]},
            {"name": "IOR", "nodes": [["U1", "6"], ["R2", "2"]]},
        ],
    }))


def _emit_text(res) -> str:
    """The public serialized artifact text (centered + stub-relocated), used for
    byte-identity comparisons."""
    return serialize(res.geometry, res.parts, res.catalog, center_on_page=True,
                     relocate_crossing_stubs=True,
                     driven_power_nets=res.driven_power_nets)


def _diag_measure_spec(spec, res):
    """(full (lethal,hard,soft,cosmetic) lex, own-pierce count, legibility counts)
    of the TRUE emitted frame — production path (serialize_to_file → diagnose), NO
    try/except so a real exception is distinguishable from a genuine zero
    (invariant #4). ``spec`` is the spec ``res`` was built from."""
    circuit = parse_spec(spec, strict=False)
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "toy.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                          hide_placeholder_pin_numbers=True,
                          driven_power_nets=res.driven_power_nets)
        diag = diagnose(out, circuit)
    pierce = sum(1 for v in diag.get("violations", [])
                 if v.get("kind") == _PIERCE)
    counts = {}
    for v in diag.get("violations", []):
        k = v.get("kind")
        if k in LEGIBILITY_KINDS:
            counts[k] = counts.get(k, 0) + 1
    return tuple(diag.get("lex", ())), pierce, counts


def _diag_measure(res):
    """``_diag_measure_spec`` bound to the toy — the toy's own frame."""
    return _diag_measure_spec(_toy_spec(), res)


# SR-824: the LIVE control — a real corpus fixture where the lever demonstrably
# fires. See the module docstring for the measurement that retired the toy from
# this role and for why a harder synthetic was not the answer.
LIVE_CONTROL = "tps25810"   # SR-1954: debug_header_cortex10's pierce was a box phantom


def _live_spec() -> dict:
    from kicad_mcp.authoring.sch_gd.verification.golden import load_spec
    return load_spec(LIVE_CONTROL)


def test_lever_drops_own_pierce_on_the_live_control():
    """(a) The opt-in lever strictly DROPS the emitted own-pierce count and never
    raises the (lethal, hard, soft) tier — scored on the FINAL serialized frame.

    A failure here is NOT automatically a lever regression: the emitter may have
    improved until this fixture, like the toy before it, has nothing left to
    drop. Check ``glyph_pierce_refine=False`` first — if the structural pierce is
    gone, the control has gone dead and needs re-pointing (``debug_header_cortex10``
    went dead that way under SR-1954), not the assertion weakened.
    """
    spec = _live_spec()
    base_lex, base_p, _ = _diag_measure_spec(spec, _run_once(spec))
    lev_lex, lev_p, _ = _diag_measure_spec(
        spec, _run_once(spec, power_glyph_avoid_pierce=True))

    assert base_p > 0, (
        f"{LIVE_CONTROL} no longer carries a residual own-pierce (base={base_p}) "
        f"— the control has gone dead; re-point it at a fixture that still does")
    assert lev_p < base_p, f"lever did not drop own-pierce: {base_p}->{lev_p}"
    assert lev_lex[0] <= base_lex[0], f"lethal rose {base_lex}->{lev_lex}"
    assert lev_lex[1] <= base_lex[1], f"HARD rose {base_lex}->{lev_lex}"
    assert lev_lex[2] <= base_lex[2], f"SOFT rose {base_lex}->{lev_lex}"


def test_toy_still_carries_its_structural_pierces():
    """(d) With the default-ON ``glyph_pierce_refine`` disabled, the toy's four
    lateral power pins still each pierce their own glyph.

    This is the toy's remaining job. Its pierces being CLEARED by the default
    refine is fine — that is the improvement SR-824 recorded — but the toy going
    pierce-free at the source would mean it stopped modelling the shape this
    lever exists for, and that must not pass silently.
    """
    _lex, pierce, _counts = _diag_measure(
        _run_once(_toy_spec(), glyph_pierce_refine=False))
    assert pierce > 0, (
        "the two-sided-power toy no longer generates ANY own-pierce even with "
        "glyph_pierce_refine disabled — it has stopped modelling the defect "
        "shape; re-anchor the toy geometry (see the module docstring)")


@pytest.mark.parametrize("name", ["toy", LIVE_CONTROL])
def test_lever_emit_is_erc_error_clean(name):
    """(b) The lever emit passes kicad-cli sch erc with ZERO errors (warnings such
    as the synthetic symbol's lib_symbol_issues / isolated_pin_label are expected).

    SR-824: run on the live control as well as the toy. On the toy the lever is
    currently inert, so that case only re-checks the default emit; the
    ``tps25810`` case is the one that actually validates a sheet the
    lever MOVED. Measured on main@2b723947: zero errors, `lib_symbol_issues`
    warnings only.
    """
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not available")
    from kicad_mcp.cli import KiCadCli
    cli = KiCadCli()
    spec = _toy_spec() if name == "toy" else _live_spec()
    res = _run_once(spec, power_glyph_avoid_pierce=True)
    with tempfile.TemporaryDirectory() as td:
        sch = Path(td) / "s.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, sch, paper="A4",
                          driven_power_nets=res.driven_power_nets)
        report = cli.erc(sch, Path(td) / "s.erc.json").report or {}
    errors = [v.get("type")
              for sheet in report.get("sheets", [])
              for v in sheet.get("violations", [])
              if v.get("severity") == "error"]
    assert errors == [], f"ERC errors on the {name} lever emit: {errors}"


def test_default_off_byte_identical():
    """(c1) Default OFF is byte-identical to the flag explicitly False — no silent
    leak of the opt-in pass into the default path.

    Scored on the TOY, deliberately: this half is about the flag plumbing, not
    about the lever doing work, and a synthetic fixture is the cheapest place to
    catch a leak.
    """
    default = _emit_text(_run_once(_toy_spec()))
    off = _emit_text(_run_once(_toy_spec(), power_glyph_avoid_pierce=False))
    assert default == off, "power_glyph_avoid_pierce=False perturbed the default emit"


def test_lever_fires_on_the_live_control():
    """(c2) On the live control the lever ON genuinely changes the emit — so the
    pierce drop above is a real move, not a measurement artifact.

    SR-824: this used to be scored on the toy, where the lever had gone inert
    because the default-ON refine already cleared everything. "The lever no-op'd"
    is only evidence of a bug when there is something left to do.
    """
    spec = _live_spec()
    off = _emit_text(_run_once(spec, power_glyph_avoid_pierce=False))
    on = _emit_text(_run_once(spec, power_glyph_avoid_pierce=True))
    assert on != off, (
        f"lever ON did not change the {LIVE_CONTROL} emit — it silently no-op'd")
