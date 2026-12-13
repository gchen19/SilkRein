"""SR-985 rung 1 — the ``interior_pin_labels`` lever (interior-pin label leaders).

A pin label anchored at a pin whose glyph overlaps its OWN body outline is the
``structural_pin_label`` demotion class (``label_inside_body`` HARD when SR-984
revokes the demotion) — DB9s, transistor circles and valve envelopes place pin
anchors inside/on the outline, so the at-pin label cannot help landing on it.
The lever re-anchors each such label at the outside end of a leader wire
walked along the pin's outward axis, as a LAST geometry actor with a per-move
ship-frame gate (serialize → diagnose; accept iff the target count strictly
drops and neither the legibility tier nor the full boundary lex rises).

Two measured creation-time versions preceded this shape (2026-08-23,
pic_programmer): the first was landing-zone blind (+2 crossing LETHALs,
+8 label_over_pin_text); the second priced pins/wires/labels statically and
still bought +2 crossings because moved labels reshaped the occupancy the
later wire routing flowed around. The first per-move gate then measured the
A4-basic frame and accepted ecc83 valve moves the SHIP frame scored +3
wire_over_pin_text on — the ``sch_gd_two_emit_frames`` trap — so the gate
serializes with the ship kwargs (SR-954's lesson).

The toy carrier drives the committed pic_programmer demo lib (DB9 + BC237 +
axial R — real interior-pin symbols) through ``run_on_spec``. Both arms pin
the single-pass path (any kwarg bypasses lever auto-selection, so a bare OFF
arm on a small design would measure selection, not the lever).
"""
from __future__ import annotations

import tempfile
from collections import Counter
from pathlib import Path

FIX = Path(__file__).resolve().parent / "fixtures/demo_regen/pic_programmer"

_TOY_SPEC = {
    "parts": [
        {"ref": "J1", "value": "DB9", "symbol": "pic_programmer:DB9",
         "footprint": ("Connector_Dsub:DSUB-9_Socket_Horizontal_P2.77x2.84mm"
                       "_EdgePinOffset7.70mm_Housed_MountingHolesOffset9.12mm")},
        {"ref": "Q1", "value": "BC237", "symbol": "pic_programmer:BC237",
         "footprint": "footprints:TO-92"},
        {"ref": "R1", "value": "10K", "symbol": "pic_programmer:R",
         "footprint": "Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P10.16mm_Horizontal"},
        {"ref": "R2", "value": "4.7K", "symbol": "pic_programmer:R",
         "footprint": "Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P10.16mm_Horizontal"},
    ],
    # ≥3-node nets render as LABELS (2-node nets draw wires and would bypass
    # the class under test). DB9 pins and the BC237 base are interior-anchored.
    "nets": [
        {"name": "SIG_A", "nodes": [["J1", "2"], ["R1", "1"], ["Q1", "1"]]},
        {"name": "SIG_B", "nodes": [["J1", "3"], ["R2", "1"], ["Q1", "3"]]},
        {"name": "BASE", "nodes": [["Q1", "2"], ["R1", "2"], ["R2", "2"]]},
    ],
}

_TARGET_KINDS = ("label_inside_body", "structural_pin_label")


def _stage(monkeypatch):
    monkeypatch.setenv("KICAD_SYMBOL_DIR", str(FIX / "lib"))
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(FIX / "lib"))


def _build(spec: dict, **kw):
    """Single-pass build + ship-frame serialize + diagnose kind census."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose

    circuit = parse_spec(spec, strict=False)
    res = run_on_spec(spec, **kw)
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "toy.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, out,
                          paper="auto", horizontal_fields=True,
                          hide_placeholder_pin_numbers=True, pierce_clear=True,
                          driven_power_nets=getattr(res, "driven_power_nets",
                                                    frozenset()))
        d = diagnose(out, circuit)
        n_wires = out.read_text().count("(wire")
    counts = Counter(v.get("kind") for v in d.get("violations", []))
    return res, tuple(d["lex"]), counts, n_wires


def test_toy_interior_pin_labels_off_carries_the_class(monkeypatch):
    """The negative control: with the lever OFF the toy ships the interior-pin
    label class. A zero here means the toy stopped exercising the lever —
    rebuild the fixture, don't weaken the ON assertions."""
    _stage(monkeypatch)
    _, _lex, counts, _ = _build(_TOY_SPEC, interior_pin_labels=False)
    assert sum(counts.get(k, 0) for k in _TARGET_KINDS) > 0, (
        f"toy no longer carries the target class (kinds {dict(counts)}) — "
        "the lever's carrier is gone")


def test_toy_interior_pin_labels_on_clears_without_collateral(monkeypatch):
    """ON strictly reduces the target class, adds leader wires, and holds the
    full boundary lex (the per-move gate's contract, asserted end-to-end).

    SR-2209: measured with the ship-time struck-label flip held off in both arms. The
    flip turns the toy's left-pin label away from the body on its own (the OFF arm's
    ``label_inside_body`` goes with it), which is a different pass's win; this test
    pins what the LEVER clears."""
    import kicad_mcp.authoring.sch_gd.glue as _glue
    monkeypatch.setattr(_glue, "_ship_label_flip", lambda spec, res, diag=None: res)
    _stage(monkeypatch)
    _, lex_off, c_off, wires_off = _build(_TOY_SPEC, interior_pin_labels=False)
    _, lex_on, c_on, wires_on = _build(_TOY_SPEC, interior_pin_labels=True)

    tgt_off = sum(c_off.get(k, 0) for k in _TARGET_KINDS)
    tgt_on = sum(c_on.get(k, 0) for k in _TARGET_KINDS)
    assert tgt_on < tgt_off, (
        f"lever did not reduce the target class ({tgt_off}→{tgt_on}; "
        f"off={dict(c_off)}, on={dict(c_on)})")
    assert wires_on > wires_off, "no leader wires emitted"
    assert lex_on <= lex_off, (
        f"full lex rose under the lever: {lex_off}→{lex_on}")


def test_toy_netlist_partitions_exact_both_arms(monkeypatch):
    """Leaders must never bond or split nets — the in-process partition must
    equal the spec's in BOTH arms."""
    from kicad_mcp.authoring.sch_gd.verification import netlist as NL

    _stage(monkeypatch)
    for flag in (False, True):
        from kicad_mcp.authoring.sch_gd.glue import run_on_spec
        res = run_on_spec(_TOY_SPEC, interior_pin_labels=flag)
        ok = NL.compare(NL.emitted_netlist_inprocess(res, _TOY_SPEC),
                        NL.spec_netlist(_TOY_SPEC))[0]
        assert ok, f"netlist partition moved with interior_pin_labels={flag}"


def test_lever_default_off_is_inert(monkeypatch):
    """Default OFF ⇒ byte-identical serialized artifact to an explicit False —
    the lever must cost nothing when not asked for."""
    _stage(monkeypatch)
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file

    outs = []
    for kw in ({}, {"interior_pin_labels": False}):
        res = _run_once(_TOY_SPEC, **kw)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "t.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out,
                              paper="A4")
            outs.append(out.read_text())
    assert outs[0] == outs[1]


# --- the walk itself ---------------------------------------------------------


def test_exterior_label_anchor_walks_past_the_body():
    from kicad_mcp.authoring.sch_gd._util import exterior_label_anchor

    body = (0.0, 0.0, 10.16, 10.16)
    def glyph(a):
        return (a[0], a[1] - 0.65, a[0] + 6.0, a[1] + 0.65)

    got = exterior_label_anchor((5.08, 5.08), (1.0, 0.0), body, glyph)
    assert got is not None
    gx, gy = got
    assert gx > 10.16 and abs(gy - 5.08) < 1e-6
    # On-grid (the walk steps one wire grid at a time from a grid anchor).
    assert abs(gx / 1.27 - round(gx / 1.27)) < 1e-6


def test_exterior_label_anchor_no_move_when_clear():
    from kicad_mcp.authoring.sch_gd._util import exterior_label_anchor

    body = (0.0, 0.0, 10.16, 10.16)
    def glyph(a):
        return (a[0], a[1] - 0.65, a[0] + 6.0, a[1] + 0.65)

    assert exterior_label_anchor((20.32, 5.08), (1.0, 0.0), body, glyph) is None


def test_exterior_label_anchor_accept_steps_further():
    """A vetoed body-clear spot keeps walking; the accepted anchor is the
    first CLEAN one (the pic lesson: the first body-clear spot often sits on
    a neighbour pin's text band)."""
    from kicad_mcp.authoring.sch_gd._util import exterior_label_anchor

    body = (0.0, 0.0, 10.16, 10.16)
    def glyph(a):
        return (a[0], a[1] - 0.65, a[0] + 6.0, a[1] + 0.65)

    vetoed: list = []

    def accept(cand, gb):
        if cand[0] < 15.24:
            vetoed.append(cand)
            return False
        return True

    got = exterior_label_anchor((5.08, 5.08), (1.0, 0.0), body, glyph,
                                accept=accept)
    assert got is not None and got[0] >= 15.24
    assert vetoed, "accept was never consulted on the earlier spots"


def test_exterior_label_anchor_gives_up_at_the_cap():
    from kicad_mcp.authoring.sch_gd._util import exterior_label_anchor

    body = (0.0, 0.0, 200.0, 10.16)   # too wide to exit within the cap
    def glyph(a):
        return (a[0], a[1] - 0.65, a[0] + 6.0, a[1] + 0.65)

    assert exterior_label_anchor((5.08, 5.08), (1.0, 0.0), body, glyph) is None
