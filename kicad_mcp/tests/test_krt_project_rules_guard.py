"""SR-1108 — KRT's post-route ``.kicad_pro`` writeback, on the ROUTING path.

SR-1074/SR-1088 caught this on the *diagnostic* path and disarmed it there. The
routing path was deliberately left alone, and it reaches real user boards:
every KRT routing front-end ends its run with
``fix_kicad_drc_settings.fix_project_for_output``, which lowers the OUTPUT
board's sibling ``.kicad_pro`` — constraint floors, Default *and* non-Default
net classes — to whatever the run actually laid, and demotes eight DRC
categories to ``ignore``. The file it rewrites is the one the caller ships
next to the board and the one ``kicad-cli pcb drc`` grades against, so the
board comes back clean because the acceptance criteria moved underneath it.

Measured on this box against KRT v0.18.2 before the fix:

* ``solar_charger`` (a real 115-part board, hand-tuned rules) — its own
  project rewritten IN PLACE: ``min_hole_clearance`` 0.19 -> 0.1 mm, and seven
  severities flipped, four ``error`` -> ``ignore`` (``annular_width``,
  ``courtyards_overlap``, ``malformed_courtyard``, ``lib_footprint_mismatch``)
  plus ``starved_thermal`` ``error`` -> ``warning``. The routed board DRC'd
  **33 violations / 1 error** with the shipped project and **134 / 9** against
  the board's own rules.
* the T8 ``boxed_pad`` toy — Default net class 0.2 mm clearance -> 0.1818 and
  via 0.6/0.3 -> 0.25/0.15, so a via three sizes under the board's rule graded
  clean: **1 violation** shipped vs **4** against the board's rules.

``fanout_prepass.fanout_then_krt`` is the sharpest edge, because it stages the
user's real project AT the routing output path and returns the pair as the
deliverable — nothing downstream undoes the rewrite. The other wrappers only
escape by re-copying the input's sidecars afterwards, which is an ordering
accident, not a contract. So the contract lives in the backend, where every
KRT run passes through, in two layers:

1. ``--no-fix-drc-settings`` when the resolved checkout speaks it, and
2. a snapshot/restore that puts the bytes back regardless — because KRT
   v0.15.11 has no ``fix_kicad_drc_settings.py`` at all (an unknown flag is an
   argparse hard error, so the flag cannot simply be passed unconditionally),
   and because a flag a future KRT ignores must not be the only thing standing
   between a user and a laundered DRC verdict.

Hermetic: a stub checkout + a fake ``subprocess.run`` that performs exactly the
writeback KRT performs. The live-KRT end-to-end gate is
``test_pcb_toys.py::test_krt_route_does_not_degrade_the_boards_project``.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.autorouter import routability as r
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend

#: SR-1615 — these fake checkouts run under the test interpreter; see the fixture.
pytestmark = pytest.mark.usefixtures("fake_krt_interpreter_deps_ok")

# The severities KRT demotes; a subset is enough to prove the rewrite landed.
_DEGRADED = {
    "board": {"design_settings": {
        "rules": {"min_clearance": 0.1818, "min_via_diameter": 0.25},
        "rule_severities": {"annular_width": "ignore",
                            "courtyards_overlap": "ignore",
                            "starved_thermal": "warning"}}},
    "net_settings": {"classes": [{"name": "Default", "clearance": 0.1818,
                                  "via_diameter": 0.25, "via_drill": 0.15}]},
}
_USER_PRO = {
    "board": {"design_settings": {
        "rules": {"min_clearance": 0.2, "min_via_diameter": 0.5},
        "rule_severities": {"annular_width": "error",
                            "starved_thermal": "error"}}},
    "net_settings": {"classes": [{"name": "Default", "clearance": 0.2,
                                  "via_diameter": 0.6, "via_drill": 0.3}]},
}

_SUMMARY = ('JSON_SUMMARY: {"routed_single": ["A"], "failed_single": [], '
            '"min_clearance_used": 0.15, '
            '"rescue": {"attempted": 1, "recovered": ["A"], "improved": [], '
            '"unchanged": [], "time": 0.4}}\n')


def _fake_krt(tmp_path: Path, *, speaks_flag: bool = True) -> Path:
    """A checkout that passes ``available()``. ``speaks_flag`` mirrors the real
    version split: 0.18.2's front-ends read ``args.no_fix_drc_settings``;
    0.15.11 ships no ``fix_kicad_drc_settings.py`` and reads no such attr."""
    d = tmp_path / "krt"
    (d / "rust_router").mkdir(parents=True)
    body = "# stub\n" + ("if not args.no_fix_drc_settings:\n"
                         if speaks_flag else "")
    for script in ("route.py", "route_diff.py", "route_planes.py",
                   "route_disconnected_planes.py"):
        (d / script).write_text(body)
    (d / "rust_router/grid_router.so").write_text("")
    return d


def _backend(tmp_path: Path, **kw) -> KiCadRoutingToolsBackend:
    return KiCadRoutingToolsBackend(krt_dir=_fake_krt(tmp_path, **kw),
                                    python=sys.executable)


def _patch_run(monkeypatch, calls: list, *, writeback: bool = True,
               stdout: str = _SUMMARY):
    """Stand in for KRT: record the argv and (optionally) perform the same
    ``.kicad_pro`` rewrite the real ``fix_project_for_output`` performs on the
    OUTPUT board's sibling — including seeding one where none existed, which is
    what it does when neither input nor output has a project."""
    def fake_run(cmd, **kw):
        calls.append(cmd)
        if writeback:
            out_pcb = Path(cmd[2])
            out_pcb.with_suffix(".kicad_pro").write_text(
                json.dumps(_DEGRADED, indent=2) + "\n")
        return SimpleNamespace(returncode=0, stdout=stdout, stderr="")
    monkeypatch.setattr(r.subprocess, "run", fake_run)


def _board(tmp_path: Path, name: str = "in", *, pro: dict | None = None) -> Path:
    p = tmp_path / f"{name}.kicad_pcb"
    p.write_text("(kicad_pcb)")
    if pro is not None:
        p.with_suffix(".kicad_pro").write_text(json.dumps(pro, indent=2) + "\n")
    return p


# --- layer 1: the flag ------------------------------------------------------

@pytest.mark.parametrize("method,script,extra", [
    ("route_pcb", "route.py", {}),
    ("route_diff_pairs", "route_diff.py", {}),
    ("route_planes", "route_planes.py",
     {"nets": ["GND"], "plane_layers": ["B.Cu"]}),
    ("repair_planes", "route_disconnected_planes.py", {}),
])
def test_every_krt_routing_front_end_suppresses_the_writeback(
        tmp_path, monkeypatch, method, script, extra):
    """All four front-ends call ``fix_project_for_output``; all four must be
    told not to. Missing one leaves that tool degrading project files."""
    calls: list = []
    _patch_run(monkeypatch, calls, writeback=False)
    b = _backend(tmp_path)
    getattr(b, method)(_board(tmp_path), tmp_path / "out.kicad_pcb", **extra)
    assert calls, f"{method} never ran"
    assert "--no-fix-drc-settings" in calls[0], (method, calls[0])
    assert str(b.dir / script) in calls[0]


def test_the_flag_precedes_the_nets_list(tmp_path, monkeypatch):
    """``--nets`` is ``nargs="+"``; a flag emitted after it is one argparse
    quirk away from being swallowed as a net pattern."""
    calls: list = []
    _patch_run(monkeypatch, calls, writeback=False)
    _backend(tmp_path).route_pcb(_board(tmp_path), tmp_path / "out.kicad_pcb",
                                 nets=["*", "!GND"])
    cmd = calls[0]
    assert cmd.index("--no-fix-drc-settings") < cmd.index("--nets")


def test_a_checkout_that_cannot_take_the_flag_is_not_given_it(tmp_path,
                                                              monkeypatch):
    """KRT v0.15.11 has no ``fix_kicad_drc_settings.py``; passing an unknown
    flag is an argparse hard error, which would turn every route on that
    checkout into a failure. Sniff, don't assume."""
    calls: list = []
    _patch_run(monkeypatch, calls, writeback=False)
    b = _backend(tmp_path, speaks_flag=False)
    b.route_pcb(_board(tmp_path), tmp_path / "out.kicad_pcb")
    assert "--no-fix-drc-settings" not in calls[0]


# --- layer 2: the restore ---------------------------------------------------

def test_a_staged_user_project_survives_byte_for_byte(tmp_path, monkeypatch):
    """The ``fanout_then_krt`` shape: the caller's real project is already at
    the OUTPUT path when KRT runs, so KRT edits it in place. Byte equality is
    the assertion — a value-by-value comparison would miss a key KRT added."""
    calls: list = []
    _patch_run(monkeypatch, calls)
    pcb = _board(tmp_path, pro=_USER_PRO)
    out = tmp_path / "out.kicad_pcb"
    staged = out.with_suffix(".kicad_pro")
    staged.write_bytes(pcb.with_suffix(".kicad_pro").read_bytes())
    original = staged.read_bytes()

    res = _backend(tmp_path).route_pcb(pcb, out)
    assert staged.read_bytes() == original
    # ...and the caller is TOLD the checkout did it anyway.
    assert res.stats["design_rules_rewritten"] is True
    assert res.stats["design_rules_preserved"] is True


def test_an_output_with_no_project_gets_the_inputs_rules_not_krts(
        tmp_path, monkeypatch):
    """KRT seeds the output project by COPYING the input's and lowering it.
    The routed board must still ship with rules — just the input's, verbatim."""
    _patch_run(monkeypatch, [])
    pcb = _board(tmp_path, pro=_USER_PRO)
    out = tmp_path / "out.kicad_pcb"
    _backend(tmp_path).route_pcb(pcb, out)
    assert out.with_suffix(".kicad_pro").read_bytes() \
        == pcb.with_suffix(".kicad_pro").read_bytes()


def test_a_project_krt_invented_from_nothing_is_removed(tmp_path, monkeypatch):
    """Neither board had a project, so KRT seeds a minimal one carrying its
    ignore-severities. No project at all is the honest pre-state (KiCad
    defaults apply); a fabricated floor is not."""
    _patch_run(monkeypatch, [])
    pcb = _board(tmp_path)                     # no .kicad_pro
    out = tmp_path / "out.kicad_pcb"
    _backend(tmp_path).route_pcb(pcb, out)
    assert not out.with_suffix(".kicad_pro").exists()


def test_an_old_krt_still_cannot_degrade_the_project(tmp_path, monkeypatch):
    """Belt gone (no flag), braces hold. This is the whole reason the restore
    exists rather than trusting the flag alone."""
    calls: list = []
    _patch_run(monkeypatch, calls)
    pcb = _board(tmp_path, pro=_USER_PRO)
    out = tmp_path / "out.kicad_pcb"
    out.with_suffix(".kicad_pro").write_bytes(
        pcb.with_suffix(".kicad_pro").read_bytes())
    original = out.with_suffix(".kicad_pro").read_bytes()

    res = _backend(tmp_path, speaks_flag=False).route_pcb(pcb, out)
    assert "--no-fix-drc-settings" not in calls[0]
    assert out.with_suffix(".kicad_pro").read_bytes() == original
    assert res.stats["design_rules_rewritten"] is True


def test_a_timed_out_run_does_not_leave_a_degraded_project(tmp_path,
                                                           monkeypatch):
    """A kill mid-run must not be an escape hatch for the rewrite."""
    pcb = _board(tmp_path, pro=_USER_PRO)
    out = tmp_path / "out.kicad_pcb"
    out.with_suffix(".kicad_pro").write_bytes(
        pcb.with_suffix(".kicad_pro").read_bytes())
    original = out.with_suffix(".kicad_pro").read_bytes()

    def boom(cmd, **kw):
        Path(cmd[2]).with_suffix(".kicad_pro").write_text(json.dumps(_DEGRADED))
        raise r.subprocess.TimeoutExpired(cmd, 1)
    monkeypatch.setattr(r.subprocess, "run", boom)

    res = _backend(tmp_path).route_pcb(pcb, out, timeout_s=1)
    assert res.ok is False
    assert out.with_suffix(".kicad_pro").read_bytes() == original


# --- the deliberate opt-in --------------------------------------------------

def test_relax_drc_settings_is_the_only_way_to_get_the_writeback(
        tmp_path, monkeypatch):
    """A caller who genuinely wants KiCad's Board Setup lowered to the routed
    floors asks for it in code, and the result reports that it happened."""
    calls: list = []
    _patch_run(monkeypatch, calls)
    pcb = _board(tmp_path, pro=_USER_PRO)
    out = tmp_path / "out.kicad_pcb"
    out.with_suffix(".kicad_pro").write_bytes(
        pcb.with_suffix(".kicad_pro").read_bytes())

    res = _backend(tmp_path).route_pcb(
        pcb, out, options={"relax_drc_settings": True})
    assert "--no-fix-drc-settings" not in calls[0]
    assert json.loads(out.with_suffix(".kicad_pro").read_text()) == _DEGRADED
    assert res.stats["design_rules_preserved"] is False
    assert res.stats["design_rules_rewritten"] is False   # nothing was undone


# --- the disclosure ---------------------------------------------------------

def test_the_sub_rule_rescue_is_reported_not_just_silently_left_on_the_board(
        tmp_path, monkeypatch):
    """With the writeback gone, rescue copper the run laid below its own
    geometry now (correctly) reds in the caller's DRC. Naming the nets is what
    turns that from an unexplained violation list into a decision — the
    ``sub_rule_rescued`` half of SR-1108's bar."""
    _patch_run(monkeypatch, [])
    res = _backend(tmp_path).route_pcb(_board(tmp_path),
                                       tmp_path / "out.kicad_pcb")
    assert res.stats["sub_rule_rescued"] == ["A"]
    assert res.stats["rescue"]["attempted"] == 1
    assert res.stats["min_clearance_used"] == 0.15
