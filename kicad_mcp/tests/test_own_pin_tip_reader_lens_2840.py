"""SR-2840, the decision (2026-11-24, "lens-only") — the own-pin-tip rule is a READER
LENS, not a ruler change.

``tests/test_own_pin_tip_termination_2840.py`` holds what the rule decides. This
file holds WHERE it is applied:

* ``score_schematic(own_pin_tip_ends_clear_of_name=True)`` (and ``score_pool``)
  turn it on for one call; the default is the pre-SR-2840 ruler.
* the corpus floors read through it — ``invariants.shipped_lex`` and
  ``score_schematic_lex`` pass ``READER_LENS_KWARGS``.
* no SELECTION frame passes it (nothing that decides which layout ships): turned on
  in an emission frame the rule moves 34 of 101 fixed-combo emits and ships
  LETHAL/HARD the goldens do not have (the census on the issue).
  ``IncrementalScorer`` cannot take it at all, the module switch stays OFF, and the
  kwarg may be named only in the files listed in ``_MAY_NAME_THE_LENS``.
* one pass that WRITES reads through it: ``flag_body_clear`` (#26), which moves a flag
  off a part on the finished sheet, after selection. It has to agree with the floors
  that a new stub ending on its own pin's tip is not over that pin's name.
* the MCP ``score_schematic`` report stays on the bare production frame, because
  ``refine_region`` gates on that frame and reports its lex in it.
"""
from __future__ import annotations

import inspect
import json
import tempfile
from collections import Counter
from pathlib import Path

import pytest

from kicad_mcp import schematic_inspect as SI
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch import boundary_score as bs
from kicad_mcp.authoring.sch import boundary_score_wires as wires
from kicad_mcp.authoring.sch.boundary_score import score_pool, score_schematic
from kicad_mcp.authoring.sch.boundary_score_model import ViolationKind
from kicad_mcp.authoring.sch.incremental_score import IncrementalScorer
from kicad_mcp.authoring.sch.obstacle_pool import Kind, make_wire_obstacle
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from kicad_mcp.authoring.sch_gd.verification import invariants as inv
from tests.util.product_tree import product_files

LENS = "own_pin_tip_ends_clear_of_name"
_USB_C = {"symbol": "Connector:USB_C_Receptacle_USB2.0_16P",
          "value": "USB_C_Receptacle_USB2.0_16P",
          "footprint": "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal"}
_SPEC = {"parts": [{"ref": "J2", **_USB_C}], "nets": [
    {"name": "GND", "nodes": [["J2", p] for p in ("A1", "A12", "B1", "B12")]},
    {"name": "VBUS", "nodes": [["J2", p] for p in ("A4", "A9", "B4", "B9")]},
    {"name": "SHIELD", "nodes": [["J2", "S1"]]},
]}
_PROBE = "probe-2840"


def test_the_every_frame_switch_ships_off():
    """ON it is a behaviour change (34 emits move); the decision was the lens."""
    assert wires.OWN_PIN_TIP_ENDS_CLEAR_OF_NAME is False


@pytest.fixture(scope="module")
def sheet() -> Path:
    res = run_on_spec(_SPEC)
    out = Path(tempfile.mkdtemp()) / "usbc.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets,
                      center_on_page=False, snap_wires=False,
                      relocate_crossing_stubs=False)
    return out


def _cc1(pool):
    """``(name obstacle, tip, unit vector pointing OUT of the body)`` of pin CC1."""
    text = next(ob for ob in pool.iter_kind(Kind.PIN_TEXT) if ob.name == "CC1")
    head, _sep, idx = text.uuid.rpartition("/pin/")
    tip = pool.get(f"{head}/pintip/{idx}").anchor
    dx, dy = tip[0] - text.anchor[0], tip[1] - text.anchor[1]
    n = (dx * dx + dy * dy) ** 0.5
    return text, tip, (dx / n, dy / n)


def _with_wire(sheet: Path, a, b) -> Path:
    """``sheet`` plus one drawn wire ``a -> b``, as a FILE — the frame the floors read."""
    text = sheet.read_text().rstrip()
    assert text.endswith(")")
    wire = (f'\t(wire (pts (xy {a[0]:.4f} {a[1]:.4f}) (xy {b[0]:.4f} {b[1]:.4f}))'
            f' (stroke (width 0) (type default))'
            f' (uuid "2840f00d-0000-4000-8000-000000000001"))\n')
    out = Path(tempfile.mkdtemp()) / "probe.kicad_sch"
    out.write_text(text[:-1] + "\n" + wire + ")\n")
    return out


def _kinds(score) -> Counter:
    return Counter(v.kind for v in score.all())


def test_score_schematic_default_is_the_old_ruler_and_the_kwarg_is_the_lens(sheet):
    """One wire ending on CC1's tip, as a file. Default: charged. Lens: not — and
    the lens removes that one finding and nothing else."""
    _text, tip, out = _cc1(build_pool_from_sch(sheet))
    probe = _with_wire(sheet, tip, (tip[0] + 5.08 * out[0], tip[1] + 5.08 * out[1]))
    assert inspect.signature(score_schematic).parameters[LENS].default is False
    assert inspect.signature(score_pool).parameters[LENS].default is False
    bare, lens = _kinds(score_schematic(probe)), _kinds(score_schematic(probe, **{LENS: True}))
    assert bare[ViolationKind.WIRE_OVER_PIN_TEXT] == 1, bare
    assert lens[ViolationKind.WIRE_OVER_PIN_TEXT] == 0, lens
    assert bare - lens == Counter({ViolationKind.WIRE_OVER_PIN_TEXT: 1}) and not lens - bare


def test_the_lens_still_charges_a_wire_across_the_word(sheet):
    text, _tip, out = _cc1(build_pool_from_sch(sheet))
    cx, cy = text.anchor
    probe = _with_wire(sheet, (cx - 5.0 * out[1], cy + 5.0 * out[0]),
                       (cx + 5.0 * out[1], cy - 5.0 * out[0]))
    for kw in ({}, {LENS: True}):
        hits = [v for v in score_schematic(probe, **kw).all()
                if v.kind is ViolationKind.WIRE_OVER_PIN_TEXT and text.uuid in v.items]
        assert len(hits) == 1, (kw, hits)


def test_the_incremental_scorer_cannot_take_the_lens(sheet):
    """``IncrementalScorer`` is an emission-time scorer (the refine descents). It
    reads the module switch only, so with the switch OFF it stays on the old ruler
    whatever a reader asks ``score_pool`` for."""
    pool = build_pool_from_sch(sheet)
    text, tip, out = _cc1(pool)
    pool.add(make_wire_obstacle(_PROBE, "PROBE", tip,
                                (tip[0] + 5.08 * out[0], tip[1] + 5.08 * out[1])))

    def hits(violations) -> int:
        return sum(1 for v in violations if v.kind is ViolationKind.WIRE_OVER_PIN_TEXT
                   and set(v.items) == {_PROBE, text.uuid})
    assert hits(score_pool(pool).soft) == 1
    assert hits(score_pool(pool, **{LENS: True}).soft) == 0
    assert hits(IncrementalScorer(pool)._assemble(None, None).soft) == 1


# --- who reads through it ----------------------------------------------------

def _spy(monkeypatch) -> list[dict]:
    calls: list[dict] = []
    real = bs.score_schematic

    def spy(path, **kw):
        calls.append(dict(kw))
        return real(path, **kw)

    monkeypatch.setattr(bs, "score_schematic", spy)
    return calls


@pytest.mark.parametrize("reader", ["shipped_lex", "score_schematic_lex"])
def test_the_floor_readers_pass_the_lens(reader, monkeypatch):
    assert inv.READER_LENS_KWARGS == {LENS: True}
    fx = "ams1117"
    spec = gh.load_spec(fx)
    calls = _spy(monkeypatch)
    lex = getattr(inv, reader)(spec, {})
    assert lex is not None and calls, f"{reader} never reached score_schematic"
    # The LAST call is the reader's own; any before it are emission's.
    assert calls[-1].get(LENS) is True, calls[-1]
    assert not any(LENS in kw for kw in calls[:-1]), (
        "a scorer call inside the emit passed the SR-2840 reader lens — that moves "
        "what ships")


def test_shipped_lex_is_the_lens_reading_of_the_shipped_sheet():
    """Value, not kwarg: ``shipped_lex`` == ``score_schematic(lens)`` of the golden's
    own text, and differs from the bare reading by SOFT only, downward."""
    fx = "boot_strap_pullup"
    spec = gh.load_spec(fx)
    combo = json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "s.kicad_sch"
        out.write_text(gh.emit_shipped(spec, combo))
        circuit = parse_spec(spec, strict=False)
        bare = score_schematic(out, spec=circuit).lex_tuple()
        lens = score_schematic(out, spec=circuit, **inv.READER_LENS_KWARGS).lex_tuple()
    assert inv.shipped_lex(spec, combo) == tuple(lens)
    assert tuple(lens[:2]) == tuple(bare[:2]) and lens[3] == bare[3] and lens[2] <= bare[2]


def test_a_callers_own_kwargs_win_in_score_schematic_lex(monkeypatch):
    calls = _spy(monkeypatch)
    assert inv.score_schematic_lex(gh.load_spec("ams1117"), {}, **{LENS: False}) is not None
    assert calls[-1][LENS] is False


# --- who must not ------------------------------------------------------------

#: The only package files that may NAME the lens kwarg or ``READER_LENS_KWARGS``:
#: the scorer that implements it, the floors' reader, one docstring that says why the
#: MCP report does not take it, and #26's flag polish, which runs on the finished sheet
#: and is in no selection frame (``test_flag_body_clear_26`` holds that). A new file
#: here is a new reader — fine if it reads a finished sheet, a behaviour change if it
#: decides what to emit (the ship guards, ``glue``, ``registry_frames``,
#: ``label_justify_guard``, the selector).
_MAY_NAME_THE_LENS = {
    "authoring/sch/boundary_score_api.py",
    "authoring/sch/boundary_score_pool.py",
    "authoring/sch/boundary_score_wires.py",
    "authoring/sch/flag_body_clear.py",
    "authoring/sch_gd/verification/invariants.py",
    "schematic_inspect.py",
}


def test_only_the_readers_name_the_lens():
    named = {rel for rel, p in product_files().items()      # moved code too (SR-3087)
             if LENS in (t := p.read_text()) or "READER_LENS_KWARGS" in t}
    assert named == _MAY_NAME_THE_LENS, sorted(named ^ _MAY_NAME_THE_LENS)


@pytest.mark.parametrize("lens", SI.LENSES)
def test_the_mcp_lens_kwargs_do_not_carry_it(lens):
    """``_lens_kwargs`` feeds ``one_global_label`` (emission) and the MCP report,
    whose production frame ``refine_region`` gates on and re-scores to."""
    kw = SI._lens_kwargs(lens, detect_net_merge=True, detect_annotation_stack=False)
    assert LENS not in kw
