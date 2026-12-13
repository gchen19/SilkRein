"""SR-3423 — every ``kicad-cli pcb drc`` we run names every colliding pair.

Without ``--all-track-errors`` KiCad's copper test leaves a track or via at the
first clearance / short it finds on it (kicad-cli 10.0.0): a via whose ring meets
two pads of two nets is reported against one, a track inside the clearance of two
pads against one. An agent fixes violations from that list, so the board-level
verdict was short by the other.

Held here:

* both raw invocations (``_drc_raw``, ``_refill_zones_raw``) carry the flag, from
  one constant;
* through ``run_drc`` a via between two pads is two ``shorting_items`` and a
  track beside two pads two ``clearance`` errors, each pair once;
* the SR-3400 de-duplication with and without the flag: KiCad's entry is the one
  kept, ours fills in only what KiCad left out, and the total is the same;
* KiCad's own early exit, so a release that drops it is noticed;
* a board with no copper error gains nothing.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from silkroute.core import cli as cli_mod

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
NETS = ["", "A", "B", "C", "E"]
VIA = "Via [E] on F.Cu - B.Cu"
TRACK = "Track [A] on F.Cu, length 10.0000 mm"


def _uu(kind: int, n: int) -> str:
    return f"00000000-0000-0000-{kind:04d}-{n:012d}"


def _pad(i: int, x: float, y: float, net: int) -> str:
    return (f'\t(footprint "probe:P{i}" (layer "F.Cu") (uuid "{_uu(1, i)}") (at {x} {y})\n'
            f'\t\t(property "Reference" "P{i}" (at 0 -1 0) (layer "F.SilkS") (uuid "{_uu(2, i)}") '
            '(effects (font (size 0.5 0.5) (thickness 0.1))))\n\t\t(attr smd)\n'
            f'\t\t(pad "1" smd rect (at 0 0) (size 0.5 0.5) (layers "F.Cu") '
            f'(net {net} "{NETS[net]}") (uuid "{_uu(3, i)}"))\n\t)')


def _seg(i: int, a: tuple[float, float], b: tuple[float, float], net: int) -> str:
    return (f'\t(segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width 0.25) (layer "F.Cu") '
            f'(net {net}) (uuid "{_uu(4, i)}"))')


def _board(items: list[str]) -> str:
    edges = [f'\t(gr_line (start {a} {b}) (end {c} {d}) (stroke (width 0.1) (type solid)) '
             f'(layer "Edge.Cuts") (uuid "{_uu(5, k)}"))'
             for k, (a, b, c, d) in enumerate(((0, 0, 40, 0), (40, 0, 40, 30), (40, 30, 0, 30),
                                               (0, 30, 0, 0)))]
    return "\n".join([
        "(kicad_pcb", "\t(version 20241229)", '\t(generator "probe_3423")',
        "\t(general (thickness 1.6))", '\t(paper "A4")', "\t(layers", '\t\t(0 "F.Cu" signal)',
        '\t\t(2 "B.Cu" signal)', '\t\t(5 "F.SilkS" user)', '\t\t(25 "Edge.Cuts" user)', "\t)",
        *(f'\t(net {n} "{name}")' for n, name in enumerate(NETS)), *items, *edges, ")"]) + "\n"


def _via_between_two_pads() -> list[str]:
    """A 0.6 mm via of net E between pad P1 (A) and pad P2 (B), 0.9 mm apart: its ring
    overlaps both. Net E reaches its own pad P3 on the bottom-free side."""
    return [_pad(1, 10, 10, 1), _pad(2, 10.9, 10, 2), _pad(3, 10.45, 14, 4),
            ('\t(via (at 10.45 10) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 4) '
             f'(uuid "{_uu(6, 1)}"))')]


def _track_beside_two_pads() -> list[str]:
    """A net-A track between its own two pads, passing 0.05 mm from pad P9 (B) and
    pad P19 (C)."""
    return [_pad(8, 20, 10, 1), _pad(18, 20, 20, 1), _seg(8, (20, 10), (20, 20), 1),
            _pad(9, 20.425, 13, 2), _pad(19, 20.425, 17, 3)]


def _project(tmp_path: Path, name: str, items: list[str]) -> Path:
    from kicad_mcp.project_file import ensure_project_file
    p = tmp_path / f"{name}.kicad_pcb"
    p.write_text(_board(items))
    assert ensure_project_file(p, fab_profile=None)["ok"]
    return p


def _pairs(report: dict, kind: str) -> list[list[str]]:
    return sorted(sorted(i["description"] for i in v["items"])
                  for v in report["violations"] if v["type"] == kind and v["severity"] == "error")


def _bare(pcb: Path, out: Path) -> dict:
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(out), str(pcb)], capture_output=True, text=True, timeout=300,
                   check=False)
    return json.loads(out.read_text())


# -- the argv, no kicad-cli needed ------------------------------------------------
def test_every_raw_drc_invocation_carries_the_flag(tmp_path):
    assert cli_mod.DRC_COMPLETENESS_ARGS == ("--all-track-errors",)
    seen: list[tuple[str, ...]] = []

    class Recorder(cli_mod.KiCadCli):
        def __init__(self):
            self.binary = "kicad-cli"

        def _run(self, *args: str) -> cli_mod.CliResult:
            seen.append(args)
            return cli_mod.CliResult(returncode=0, stdout="", stderr="")

    pcb = tmp_path / "b.kicad_pcb"
    rec = Recorder()
    rec._drc_raw(pcb, report_path=tmp_path / "r.json")
    rec._drc_raw(pcb, report_path=tmp_path / "r.json", severity="error",
                 schematic_parity=False, refill_zones=True)
    rec._refill_zones_raw(pcb)
    assert len(seen) == 3
    for args in seen:
        assert args[:2] == ("pcb", "drc")
        assert args.count("--all-track-errors") == 1
    assert "--save-board" in seen[2] and "--save-board" not in seen[0] + seen[1]


def test_the_drc_surfaces_have_no_second_argv():
    """``pcb drc`` is spelled in one product module: a new raw invocation would run
    without the flag (and without the SR-1202 rule staging)."""
    from tests.util.product_tree import product_files
    files = product_files()
    assert len(files) > 300 and "cli.py" in files
    hits = sorted(rel for rel, path in files.items()
                  if '"pcb", "drc"' in path.read_text(encoding="utf-8", errors="replace"))
    # the KRT shim parses KRT's own argv; it builds none
    assert hits == ["cli.py", "drc_canon_shim.py"]



def test_the_krt_shim_adds_the_flag_to_krts_own_drc_argv(tmp_path, monkeypatch):
    """SR-3436: KiCadRoutingTools spells its own ``pcb drc`` argv, without the flag;
    the wrapper on its PATH adds it, once, and leaves every other call alone."""
    from silkroute.core import drc_canon_shim as shim
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb\n\t(version 20241229)\n)\n")
    seen: list[list[str]] = []
    monkeypatch.setenv(shim.REAL_ENV, "/nonexistent/kicad-cli")
    monkeypatch.setattr(shim.subprocess, "call", lambda cmd, **kw: seen.append(cmd) or 0)
    krt = ["pcb", "drc", str(pcb), "--format", "json", "-o", str(tmp_path / "o.json"),
           "--severity-all", "--refill-zones"]           # kicad_oracle.kicad_unconnected
    shim.main(krt)
    shim.main([*krt, "--all-track-errors"])
    shim.main(["pcb", "export", "gerbers", str(pcb)])
    assert [c.count("--all-track-errors") for c in seen] == [1, 1, 0]
    assert all(flag in seen[0] for flag in cli_mod.DRC_COMPLETENESS_ARGS)


# -- through kicad-cli ------------------------------------------------------------
@needs_cli
def test_a_bare_kicad_cli_leaves_a_track_or_via_at_its_first_error(tmp_path):
    """The early exit, pinned on kicad-cli 10.0.0. If this fails KiCad names every
    pair by default: re-measure and retire ``DRC_COMPLETENESS_ARGS``."""
    via = _bare(_project(tmp_path, "via", _via_between_two_pads()), tmp_path / "via.json")
    assert _pairs(via, "shorting_items") == [sorted([VIA, "Pad 1 [A] of P1 on F.Cu"])]
    trk = _bare(_project(tmp_path, "trk", _track_beside_two_pads()), tmp_path / "trk.json")
    assert _pairs(trk, "clearance") == [sorted(["Pad 1 [B] of P9 on F.Cu", TRACK])]


@needs_cli
@pytest.mark.parametrize("refill", [False, True], ids=["stored", "refilled"])
def test_run_drc_names_both_pads_under_a_via_once_each(tmp_path, refill):
    from kicad_mcp.drc import run_drc
    res = run_drc(_project(tmp_path, "via", _via_between_two_pads()), schematic_parity=False,
                  refill_zones=refill)
    assert _pairs(res.report, "shorting_items") == [
        sorted([VIA, "Pad 1 [A] of P1 on F.Cu"]), sorted([VIA, "Pad 1 [B] of P2 on F.Cu"])]
    assert not any(v.get("silkroute_note") for v in res.report["violations"])
    assert res.track_shorts["shorts"] == 0 and res.track_shorts["already_reported"] == 2
    assert "--all-track-errors" in res.command


@needs_cli
def test_run_drc_names_both_pads_a_track_runs_too_close_to(tmp_path):
    from kicad_mcp.drc import run_drc
    res = run_drc(_project(tmp_path, "trk", _track_beside_two_pads()), schematic_parity=False)
    assert _pairs(res.report, "clearance") == [
        sorted(["Pad 1 [B] of P9 on F.Cu", TRACK]), sorted(["Pad 1 [C] of P19 on F.Cu", TRACK])]
    # a clearance error is not a contact: the declared-net check has nothing to add
    assert res.track_shorts["shorts"] == 0 and res.track_shorts["already_reported"] == 0


@needs_cli
def test_the_short_list_is_the_same_two_pairs_with_and_without_the_flag(tmp_path, monkeypatch):
    """De-duplication (SR-3400) on both sides of the flag: without it KiCad names one
    pad and the declared-net check supplies the other; with it KiCad names both and
    the check supplies none. Either way two pairs, neither doubled, neither lost."""
    from kicad_mcp.drc import run_drc
    pcb = _project(tmp_path, "via", _via_between_two_pads())
    want = [sorted([VIA, "Pad 1 [A] of P1 on F.Cu"]), sorted([VIA, "Pad 1 [B] of P2 on F.Cu"])]
    on = run_drc(pcb, schematic_parity=False, report_path=tmp_path / "on.json")
    monkeypatch.setattr(cli_mod, "DRC_COMPLETENESS_ARGS", ())
    with pytest.warns(UserWarning, match="between tracks, vias and pads"):
        off = run_drc(pcb, schematic_parity=False, report_path=tmp_path / "off.json")
    assert "--all-track-errors" not in off.command
    assert _pairs(on.report, "shorting_items") == _pairs(off.report, "shorting_items") == want
    assert (on.track_shorts["shorts"], on.track_shorts["already_reported"]) == (0, 2)
    assert (off.track_shorts["shorts"], off.track_shorts["already_reported"]) == (1, 1)


@needs_cli
def test_a_board_with_no_copper_error_reads_the_same_with_the_flag(tmp_path, monkeypatch):
    """The flag adds entries only for a track or via that already has one: a routed
    board with none has the same violations either way."""
    from kicad_mcp.drc import run_drc
    items = [_pad(1, 10, 10, 1), _pad(2, 10, 20, 1), _seg(1, (10, 10), (10, 20), 1),
             _pad(3, 12, 10, 2), _pad(4, 12, 20, 2), _seg(2, (12, 10), (12, 20), 2)]
    pcb = _project(tmp_path, "clean", items)

    def census(res) -> list[tuple[str, str]]:
        return sorted((v["type"], v["severity"]) for v in res.report["violations"])

    on = run_drc(pcb, schematic_parity=False, report_path=tmp_path / "on.json")
    monkeypatch.setattr(cli_mod, "DRC_COMPLETENESS_ARGS", ())
    off = run_drc(pcb, schematic_parity=False, report_path=tmp_path / "off.json")
    assert census(on) == census(off)
    assert not [v for v in on.report["violations"] if v["severity"] == "error"]
    assert on.report["unconnected_items"] == off.report["unconnected_items"] == []
