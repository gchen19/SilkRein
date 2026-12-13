"""SR-1756 — KRT must see the inner-layer copper of an ``F&B.Cu`` through-hole pad.

KiCad flashes a plated through-hole pad on every copper layer unless
``remove_unused_layers yes``, whichever of ``*.Cu`` / ``F&B.Cu`` it declares
(kicad-cli DRC, measured: identical clearance hits on In2.Cu for both). KRT
reads ``F&B.Cu`` as front+back only and routed +3V0 through solar_charger J7
on In2.Cu. The pinned fork carries no engine patches, so the backend shows KRT
the copper on its staged copy and restores the declaration afterwards.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.autorouter import krt_pth_layers as K
from kicad_mcp.autorouter import routability_backend as r
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend


def _pad(num, kind="thru_hole", token='"F&B.Cu"', remove="(remove_unused_layers no)"):
    drill = "(drill 0.5) " if kind == "thru_hole" else ""
    return (f'\t\t(pad "{num}" {kind} rect (at 0 {num}) (size 0.85 0.85) {drill}'
            f'(layers {token} "*.Mask") {remove} (net 1 "A") (uuid "u-{num}"))\n')


def _board(*pads) -> str:
    return ('(kicad_pcb (version 20241229)\n\t(footprint "t:J" (layer "F.Cu") (at 100 100)\n'
            + "".join(pads) + "\t)\n)\n")


# --- which pads are rewritten ------------------------------------------------

@pytest.mark.parametrize("pad, rewritten", [
    (_pad("1"), True),                                             # the J7 case
    (_pad("1", remove=""), True),                                  # no token: default keeps layers
    (_pad("1", remove="(remove_unused_layers yes)"), False),       # really front+back
    (_pad("1", remove="(remove_unused_layers)"), False),           # bare token = yes (KiCad 7)
    (_pad("1", token='"*.Cu"'), False),                            # already all layers
    (_pad("1", kind="smd", remove=""), False),                     # an SMD pad has no barrel
    (_pad("1", token="F&B.Cu"), True),                             # v5/v6 unquoted token
])
def test_only_a_pth_pad_that_keeps_its_unused_layers_is_rewritten(tmp_path, pad, rewritten):
    f = tmp_path / "b.kicad_pcb"
    f.write_text(_board(pad))
    changed = K.normalize(f)
    assert bool(changed) is rewritten
    assert ('(layers "*.Cu"' in f.read_text()) is (rewritten or '"*.Cu"' in pad)


def test_normalize_then_restore_is_byte_identical(tmp_path):
    src = _board(_pad("1"), _pad("2", remove="(remove_unused_layers yes)"),
                 _pad("3", token="F&B.Cu"), _pad("4", kind="smd", remove=""))
    f = tmp_path / "b.kicad_pcb"
    f.write_text(src)
    changed = K.normalize(f)
    assert [(k, n) for k, n, _ in changed] == [(0, "1"), (2, "3")]
    assert f.read_text() != src
    assert K.restore(f, changed) == 2
    assert f.read_text() == src


def test_restore_survives_routed_copper_added_after_the_footprints(tmp_path):
    """The router appends tracks and vias; it never adds or reorders pads."""
    f = tmp_path / "b.kicad_pcb"
    src = _board(_pad("1"), _pad("2"))
    f.write_text(src)
    changed = K.normalize(f)
    routed = f.read_text().replace(
        "\n)\n", '\n\t(segment (start 0 0) (end 1 0) (width 0.2) (layer "In2.Cu") (net 2))\n)\n')
    f.write_text(routed)
    assert K.restore(f, changed) == 2
    assert f.read_text() == src.replace(
        "\n)\n", '\n\t(segment (start 0 0) (end 1 0) (width 0.2) (layer "In2.Cu") (net 2))\n)\n')


def test_a_pad_that_no_longer_matches_is_left_alone(tmp_path):
    f = tmp_path / "b.kicad_pcb"
    f.write_text(_board(_pad("1")))
    changed = K.normalize(f)
    f.write_text(f.read_text().replace('(pad "1"', '(pad "9"'))
    assert K.restore(f, changed) == 0          # number mismatch: not guessed at


def test_a_board_without_the_token_is_not_rewritten(tmp_path):
    f = tmp_path / "b.kicad_pcb"
    f.write_text(_board(_pad("1", token='"*.Cu"')))
    before = f.stat().st_mtime_ns
    assert K.normalize(f) == []
    assert f.stat().st_mtime_ns == before


# --- the backend seam: KRT sees *.Cu, the caller gets F&B.Cu back ------------

def _fake_krt(tmp_path: Path) -> Path:
    d = tmp_path / "krt"
    (d / "rust_router").mkdir(parents=True)
    (d / "route.py").write_text("# stub\n")
    (d / "rust_router/grid_router.so").write_text("")
    return d


def test_route_pcb_shows_krt_all_layers_and_restores_the_output(tmp_path, monkeypatch):
    src = _board(_pad("1"), _pad("2"))
    pcb_in = tmp_path / "in.kicad_pcb"
    pcb_in.write_text(src)
    seen = {}

    def fake_run(cmd, **kw):
        if cmd[1] == "-c":                     # the backend's deps probe
            return SimpleNamespace(returncode=0, stdout="KRT_DEPS_MISSING=\n", stderr="")
        if str(cmd[1]).endswith("route.py"):
            seen["krt_saw"] = Path(cmd[2]).read_text()
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(r.subprocess, "run", fake_run)
    b = KiCadRoutingToolsBackend(krt_dir=_fake_krt(tmp_path), python=sys.executable)
    out = tmp_path / "out.kicad_pcb"
    res = b.route_pcb(pcb_in, out, options={"refill": False})
    assert seen["krt_saw"].count('(layers "*.Cu"') == 2
    assert '"F&B.Cu"' not in seen["krt_saw"]
    assert out.read_text() == src                       # the declaration comes back
    assert pcb_in.read_text() == src                    # the caller's file untouched
    assert res.stats["pth_layers_normalized"] == 2


def test_the_output_is_restored_even_when_krt_times_out(tmp_path, monkeypatch):
    src = _board(_pad("1"))
    pcb_in = tmp_path / "in.kicad_pcb"
    pcb_in.write_text(src)

    def fake_run(cmd, **kw):
        if cmd[1] == "-c":
            return SimpleNamespace(returncode=0, stdout="KRT_DEPS_MISSING=\n", stderr="")
        assert '(layers "*.Cu"' in Path(cmd[2]).read_text()   # KRT saw the rewrite
        raise subprocess.TimeoutExpired(cmd, 1, output=b"", stderr=b"")

    monkeypatch.setattr(r.subprocess, "run", fake_run)
    b = KiCadRoutingToolsBackend(krt_dir=_fake_krt(tmp_path), python=sys.executable)
    out = tmp_path / "out.kicad_pcb"
    res = b.route_pcb(pcb_in, out, timeout_s=1)
    assert res.ok is False
    assert out.read_text() == src


def test_the_diagnose_probe_sees_the_copper_and_never_edits_the_callers_board(
        tmp_path, monkeypatch):
    from kicad_mcp.autorouter import routability_diagnose as D

    src = _board(_pad("1"))
    pcb = tmp_path / "in.kicad_pcb"
    pcb.write_text(src)
    seen = {}

    def fake_run(cmd, **kw):
        if cmd[1] == "-c":
            return SimpleNamespace(returncode=0, stdout="KRT_DEPS_MISSING=\n", stderr="")
        seen["path"], seen["text"] = Path(cmd[2]), Path(cmd[2]).read_text()
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(D.subprocess, "run", fake_run)
    monkeypatch.setattr(r.subprocess, "run", fake_run)
    b = KiCadRoutingToolsBackend(krt_dir=_fake_krt(tmp_path), python=sys.executable)
    D.diagnose_routability(pcb, backend=b)
    assert seen["path"] != pcb                          # a staged copy, not the board
    assert '(layers "*.Cu"' in seen["text"]
    assert pcb.read_text() == src
