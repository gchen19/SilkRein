"""SR-277 dangling-label gate — measured ERC ``label_dangling`` model + drop loop.

The model must implement EXACTLY the measured kicad-cli 10.0.0 semantics
(scratchpad/erc_label_attach_groundtruth.py, 2026-07-16): a label attaches iff
its anchor lies ON a wire/stub segment (endpoint or interior) or sits exactly
on a connectable pin point (part pin TIP or a power symbol's own pin), AND its
bonded component reaches ≥1 pin. A pin-less wire island dangles every label on
it; a 0.24 mm near-miss dangles; a pin-lead interior point does NOT connect.
Wider would drop live labels (the partition guard is the belt, not the model);
narrower would ship ERC reds.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, PowerSym, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry.net_fuse import (
    predicted_dangling_labels,
)

_IDENT = lambda v: v  # noqa: E731 — grid-free coordinates in these fixtures


def _dangling(geometry, pin_tips):
    return predicted_dangling_labels(geometry, pin_tips=pin_tips, snap=_IDENT)


# --- the attach truth table (must match the measured ERC) --------------------

def test_label_on_pinned_wire_endpoint_attached():
    g = Geometry(wires=[WireSeg((0.0, 0.0), (10.0, 0.0), "A")],
                 labels=[LabelGlyph(at=(10.0, 0.0), net="A")])
    assert _dangling(g, {("P", "1"): (0.0, 0.0)}) == []


def test_label_on_pinned_wire_interior_attached():
    g = Geometry(wires=[WireSeg((0.0, 0.0), (10.0, 0.0), "A")],
                 labels=[LabelGlyph(at=(5.0, 0.0), net="A")])
    assert _dangling(g, {("P", "1"): (0.0, 0.0)}) == []


def test_label_exactly_on_pin_tip_no_wire_attached():
    # measured case F: label directly on a pin tip, wire-less — attached.
    g = Geometry(labels=[LabelGlyph(at=(3.0, 4.0), net="A")])
    assert _dangling(g, {("P", "1"): (3.0, 4.0)}) == []


def test_label_near_miss_dangles():
    # measured cases C/D: 0.24 mm (and 0.01 mm) off the wire — DANGLING.
    g = Geometry(wires=[WireSeg((0.0, 0.0), (10.0, 0.0), "A")],
                 labels=[LabelGlyph(at=(5.0, 0.24), net="A")])
    assert _dangling(g, {("P", "1"): (0.0, 0.0)}) == [0]


def test_label_on_pinless_wire_island_dangles():
    # measured: a wire reaching no pin dangles its labels (both of them).
    g = Geometry(wires=[WireSeg((0.0, 0.0), (10.0, 0.0), "A")],
                 labels=[LabelGlyph(at=(0.0, 0.0), net="A"),
                         LabelGlyph(at=(10.0, 0.0), net="A")])
    assert _dangling(g, {("P", "1"): (50.0, 50.0)}) == [0, 1]


def test_label_floating_dangles():
    g = Geometry(wires=[WireSeg((0.0, 0.0), (10.0, 0.0), "A")],
                 labels=[LabelGlyph(at=(20.0, 20.0), net="A")])
    assert _dangling(g, {("P", "1"): (0.0, 0.0)}) == [0]


def test_label_on_power_stub_attached_via_symbol_pin():
    # measured: a power symbol's own pin keeps its component's labels attached.
    ps = PowerSym(at=(0.0, 0.0), net="GND", stub=((0.0, 0.0), (0.0, 5.0)),
                  sym_at=(0.0, 5.0))
    g = Geometry(power_symbols=[ps],
                 labels=[LabelGlyph(at=(0.0, 2.5), net="GND")])
    assert _dangling(g, {}) == []


def test_label_chained_to_pin_through_shared_vertex():
    # bond graph transitivity: label on wire 2, wire 2 shares a vertex with
    # wire 1, wire 1 reaches the pin — attached (F1 chaining).
    g = Geometry(wires=[WireSeg((0.0, 0.0), (10.0, 0.0), "A"),
                        WireSeg((10.0, 0.0), (10.0, 8.0), "A")],
                 labels=[LabelGlyph(at=(10.0, 8.0), net="A")])
    assert _dangling(g, {("P", "1"): (0.0, 0.0)}) == []


def test_junctionless_T_does_not_chain_to_pin():
    # the fuse semantics apply to the bond graph: a junction-less perpendicular
    # T does NOT bond two wires, so a label on the T'd island still dangles.
    g = Geometry(wires=[WireSeg((0.0, 0.0), (10.0, 0.0), "A"),
                        WireSeg((5.0, -4.0), (5.0, 0.0), "A")],
                 labels=[LabelGlyph(at=(5.0, -4.0), net="A")])
    # NOTE: same-net-STRING T predicts a serializer junction (F3) which bonds —
    # so use DIFFERENT strings (template-qualified names occur in real emits).
    g.wires[1] = WireSeg((5.0, -4.0), (5.0, 0.0), "X:U1")
    assert _dangling(g, {("P", "1"): (0.0, 0.0)}) == [0]


# --- the glue gate: drop + partition guard + no-op-by-construction -----------

def _emit_ctx(n_nets=4):
    """Toy emit + the context the gate helper needs (circuit, pin_tips)."""
    from kicad_mcp.authoring.sch.geometry import pin_world_position
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from tests.test_sch_gd_track_touch import _toy_spec

    spec = _toy_spec(n_nets)
    run = _run_once(spec)
    circuit = parse_spec(spec, strict=False)
    pin_tips = {}
    for net in circuit.nets:
        for r, pad in net.nodes:
            part = run.parts.get(r)
            if part is not None:
                pin_tips[(r, str(pad))] = pin_world_position(
                    part, str(pad), run.catalog)
    return spec, run, circuit, pin_tips


def test_gate_is_noop_on_dangler_free_build():
    """Zero danglers ⇒ BYTE-identical with the gate on vs off — the
    no-op-by-construction contract (the fuse gate's test, dualled)."""
    from kicad_mcp.authoring.sch_gd import serialize as ser
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from tests.test_sch_gd_track_touch import _toy_spec

    spec = _toy_spec(4)
    a = _run_once(spec, dangling_label_gate=True)
    b = _run_once(spec, dangling_label_gate=False)
    ta = ser.serialize(a.geometry, a.parts, a.catalog,
                       driven_power_nets=a.driven_power_nets)
    tb = ser.serialize(b.geometry, b.parts, b.catalog,
                       driven_power_nets=b.driven_power_nets)
    assert ta == tb


def test_gate_drops_injected_dangler_and_records_diag():
    """A floating label injected into the emitted geometry is dropped by the
    gate helper (diag-recorded); live labels survive."""
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.glue import _apply_dangling_label_gate

    spec, run, circuit, pin_tips = _emit_ctx()
    g = run.geometry
    g.labels.append(LabelGlyph(at=(400.0, 400.0), net="SIG1"))  # binds nothing
    n_before = len(g.labels)
    diag = Diagnostics()
    dropped = _apply_dangling_label_gate(
        g, circuit, run.catalog, run.parts, spec, pin_tips, diag)
    assert dropped == 1
    assert len(g.labels) == n_before - 1
    assert all(l.at != (400.0, 400.0) for l in g.labels)
    recs = [r for r in diag.records if r.component == "dangling_label_gate"]
    assert len(recs) == 1 and recs[0].decision == "dropped"


def test_gate_clears_real_erc_label_dangling():
    """Close the ground-truth loop: an injected dangler SHIPS the ERC
    ``label_dangling`` error without the gate; running the gate removes
    exactly that error from the real kicad-cli report."""
    import json
    import subprocess
    import tempfile
    from pathlib import Path

    from kicad_mcp.authoring.sch_gd import serialize as ser
    from kicad_mcp.authoring.sch_gd.glue import _apply_dangling_label_gate
    from kicad_mcp.authoring.sch_gd.verification.netlist import KICAD_CLI

    def _erc_dangling(sch_text: str, td: Path, tag: str) -> int:
        sch = td / f"{tag}.kicad_sch"
        sch.write_text(sch_text)
        rep = td / f"{tag}.json"
        proc = subprocess.run([KICAD_CLI, "sch", "erc", "--format", "json",
                               "-o", str(rep), str(sch)],
                              capture_output=True, text=True, timeout=120)
        # SR-907: do NOT go straight to rep.read_text(). When kicad-cli fails
        # (or never runs) this raised FileNotFoundError naming a temp path,
        # which is how a macOS-only CI red spent two runs looking like a
        # mystery. `sch erc` exits non-zero when it FINDS violations, so the
        # return code alone is not the gate — the report file is. Report both.
        assert rep.exists(), (
            f"kicad-cli wrote no ERC report at {rep}\n"
            f"  exists(td)={td.exists()} exists(sch)={sch.exists()}\n"
            f"  tmpdir={td} (len {len(str(td))})\n"
            f"  rc={proc.returncode}\n  stdout={proc.stdout!r}\n"
            f"  stderr={proc.stderr!r}")
        data = json.loads(rep.read_text())
        return sum(1 for sh in data.get("sheets", [])
                   for v in sh.get("violations", [])
                   if v.get("type") == "label_dangling")

    spec, run, circuit, pin_tips = _emit_ctx()
    g = run.geometry
    g.labels.append(LabelGlyph(at=(400.0, 400.0), net="SIG1"))
    td = Path(tempfile.mkdtemp(prefix="dangling_gate_erc_"))
    before = ser.serialize(g, run.parts, run.catalog,
                           driven_power_nets=run.driven_power_nets)
    n_before = _erc_dangling(before, td, "before")
    assert n_before >= 1, "injected dangler did not report label_dangling"

    dropped = _apply_dangling_label_gate(
        g, circuit, run.catalog, run.parts, spec, pin_tips, None)
    assert dropped == 1
    after = ser.serialize(g, run.parts, run.catalog,
                          driven_power_nets=run.driven_power_nets)
    assert _erc_dangling(after, td, "after") == n_before - 1


def test_partition_guard_reverts_load_bearing_label():
    """If the model (wrongly) flags a live label, the partition guard must
    revert the drop — a load-bearing label can never be lost. Forced by
    passing EMPTY pin_tips: the model then predicts every label dangling
    (no pinned components), but dropping a live label moves the in-process
    partition, so the guard keeps them all."""
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.glue import _apply_dangling_label_gate

    spec, run, circuit, pin_tips = _emit_ctx()
    g = run.geometry
    import pytest
    if not g.labels:
        pytest.skip("toy emit produced no labels to guard")
    labels_before = [(l.at, l.net) for l in g.labels]
    diag = Diagnostics()
    _apply_dangling_label_gate(
        g, circuit, run.catalog, run.parts, spec, {}, diag)
    assert [(l.at, l.net) for l in g.labels] == labels_before
    kept = [r for r in diag.records if r.component == "dangling_label_gate"
            and r.decision == "kept"]
    assert kept, "expected partition-guard reverts to be diag-recorded"
