"""SR-2852 — KRT's kicad-cli calls see the legacy ``F&B.Cu`` NPTH holes on In1/In2.

KRT's plane-finalize oracle runs ``kicad-cli pcb drc --refill-zones`` through
:mod:`kicad_mcp.drc_canon_shim`, on a private copy of the board. kicad-cli 10.0.0
reads ``(pad "" np_thru_hole … (layers "F&B.Cu" …))`` with no inner-layer hole, so
that refill poured straight across solar_charger's J1/J2 peg holes and DRC said
nothing. SR-2727 fixed ``run_drc`` / ``run_refill_zones`` / the plot-time refill with
:mod:`kicad_mcp.npth_layers`; the shim bypassed it. The shim's copy now carries the
``*.Cu`` form, and the caller's board is still never written.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp import drc_canon_shim as shim
from kicad_mcp import npth_layers

from .test_npth_legacy_layers_2727 import _PADS, SOLAR_NPTH, _copy_solar


def test_the_shim_hands_kicad_cli_the_star_cu_form(tmp_path: Path, monkeypatch):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(f"(kicad_pcb\n\t(version 20241229)\n\t(footprint \"x\"{_PADS}\t)\n)\n")
    before = pcb.read_bytes()
    seen: list[list[str]] = []

    def call(cmd, **kw):
        board = next(a for a in cmd if a.endswith(".kicad_pcb"))
        seen.append([board, Path(board).read_text()])
        return 0
    monkeypatch.setenv(shim.REAL_ENV, "/nonexistent/kicad-cli")
    monkeypatch.setattr(shim.subprocess, "call", call)
    rc = shim.main(["pcb", "drc", str(pcb), "--format", "json", "-o",
                    str(tmp_path / "o.json"), "--refill-zones"])
    assert rc == 0 and len(seen) == 1
    staged, text = seen[0]
    assert staged != str(pcb)
    assert npth_layers.normalize_text(text)[1] == []      # no legacy NPTH token left
    assert '(uuid "pth-legacy")' in text and text.count('"F&B.Cu"') == 1  # plated: as is
    assert pcb.read_bytes() == before                     # the caller's board untouched


def test_non_drc_calls_pass_through_untouched(tmp_path: Path, monkeypatch):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(f"(kicad_pcb\n\t(version 20241229)\n\t(footprint \"x\"{_PADS}\t)\n)\n")
    seen: list[list[str]] = []
    monkeypatch.setenv(shim.REAL_ENV, "/nonexistent/kicad-cli")
    monkeypatch.setattr(shim.subprocess, "call", lambda cmd, **kw: seen.append(cmd) or 0)
    shim.main(["pcb", "export", "gerbers", str(pcb)])
    assert seen == [["/nonexistent/kicad-cli", "pcb", "export", "gerbers", str(pcb)]]
    assert npth_layers.legacy_npth_pads(pcb) == ["np-legacy", "np-bare"]


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_shim_drc_sees_the_pours_through_solar_chargers_peg_holes(tmp_path: Path,
                                                                   monkeypatch):
    """Real kicad-cli on the legacy (pre-SR-2851) solar_charger fill: through the shim the
    In1/In2 pours across J1/J2's four peg holes are ``hole_clearance`` errors. On
    main the shim's report had none of them."""
    pcb = _copy_solar(tmp_path)  # the legacy, pre-SR-2851 testbed
    before = pcb.read_bytes()
    out = tmp_path / "drc.json"
    monkeypatch.delenv(shim.REAL_ENV, raising=False)
    rc = shim.main(["pcb", "drc", str(pcb), "--format", "json", "-o", str(out),
                    "--severity-all"])
    assert rc in (0, 5)
    rep = json.loads(out.read_text())
    hit = {i.get("uuid") for v in rep["violations"] if v["type"] == "hole_clearance"
           for i in v["items"]}
    assert hit >= SOLAR_NPTH, sorted(hit)
    assert pcb.read_bytes() == before


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_the_oracles_refill_carves_the_peg_holes(tmp_path: Path, monkeypatch):
    """The fill KRT's oracle grades (the shim's refilled, saved private copy) stands
    clear of the four holes: a plain DRC of that copy shows no ``hole_clearance`` at
    them. On main the copy kept the pours across the holes (kicad-cli's save writes
    the pads ``*.Cu``, so the same DRC then reports them)."""
    from kicad_mcp.drc import run_drc

    pcb = _copy_solar(tmp_path)  # the legacy, pre-SR-2851 testbed
    priv = tmp_path / "private"
    priv.mkdir()
    monkeypatch.delenv(shim.REAL_ENV, raising=False)
    with monkeypatch.context() as m:        # the shim's alone: run_drc makes a folder too (#1022)
        m.setattr(shim.tempfile, "mkdtemp", lambda **kw: str(priv))
        m.setattr(shim.shutil, "rmtree", lambda *a, **kw: None)
        rc = shim.main(["pcb", "drc", str(pcb), "--format", "json", "-o",
                        str(tmp_path / "drc.json"), "--severity-all", "--refill-zones"])
    assert rc in (0, 5)
    graded = priv / pcb.name
    assert npth_layers.legacy_npth_pads(graded) == []
    res = run_drc(graded, schematic_parity=False)
    hit = {i.get("uuid") for v in res.report["violations"] if v["type"] == "hole_clearance"
           for i in v["items"]}
    assert not hit & SOLAR_NPTH, sorted(hit & SOLAR_NPTH)
