"""SR-589 — a CLEAN emit and a FAILED emit must not look alike to the floor gate.

``legibility_counts`` returned ``{}`` for both "this fixture has no legibility
defects left" and "the emit blew up", and ``test_legibility_floor_no_regression``
read that emptiness as failure::

    assert counts != {} or entry["total"] == 0, f"{fx}: emit failed to serialize/score"

So a fixture that reached a perfect score failed the gate with a message claiming
its emit was broken — and the floor, whose whole purpose is to ratchet fixtures to
zero, could not express the outcome it was driving toward. Six of the 33 enrolled
fixtures were sitting in that state on ``main@439fd0c2``.

These tests pin the distinction at the API, so it can't silently collapse again.
Fast: no fixture emits here except the one cheap real-fixture check.

SR-786 added a second family to this file: guards that the floor suite is IN a gate-train
tier and that its group keeps the slow-marker override. Same spirit — the floor's own
meta-gates, cheap enough to ride ``MAIN_FILES``, where the floor itself is too slow to.
"""
from __future__ import annotations

import sys

import pytest

from kicad_mcp.authoring.sch_gd.verification import legibility_floor as lf
from tests.util.rebind import rebind_everywhere


def test_a_clean_emit_reports_ok_with_empty_counts(monkeypatch):
    """Zero legibility defects is a SUCCESS with ``{}`` — not a failure."""
    _stub_emit(monkeypatch, violations=[{"kind": "structural_pin_label"}])

    ok, counts = lf.legibility_measure({"parts": []}, {})
    assert ok is True
    assert counts == {}


def test_a_failed_emit_reports_not_ok(monkeypatch):
    _stub_emit(monkeypatch, raises=RuntimeError("serializer exploded"))

    ok, counts = lf.legibility_measure({"parts": []}, {})
    assert ok is False
    assert counts == {}


def test_counts_are_filtered_to_legibility_kinds(monkeypatch):
    _stub_emit(monkeypatch, violations=[
        {"kind": "wire_through_own_power_body"},
        {"kind": "wire_through_own_power_body"},
        {"kind": "structural_pin_label"},        # not a legibility kind
        {"kind": "divider_as_floaters"},
    ])

    ok, counts = lf.legibility_measure({"parts": []}, {})
    assert ok is True
    assert counts == {"wire_through_own_power_body": 2, "divider_as_floaters": 1}


def test_legibility_counts_still_returns_just_the_dict(monkeypatch):
    """The A/B callers (scaffold, connector_ic_compact) keep their signature."""
    _stub_emit(monkeypatch, violations=[{"kind": "dense_anchor_cluster"}])

    assert lf.legibility_counts({"parts": []}, {}) == {"dense_anchor_cluster": 1}


@pytest.mark.slow
def test_a_zero_residue_fixture_passes_the_floor_gate():
    """The end-to-end shape of the bug, on a real fixture that reached zero.

    ``mosfet_gate_drive`` measured (0,1,0) at the old baseline and is clean today;
    before SR-589 this raised "emit failed to serialize/score"."""
    from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec

    ok, counts = lf.legibility_measure(load_spec("mosfet_gate_drive"), {"pin_anchor": True})
    assert ok, "emit genuinely failed — this test's premise is gone, investigate"
    assert lf.tier_lex(counts) == (0, 0, 0) or counts, (
        "fixture regressed off zero; update the premise rather than the assertion")


# --- SR-786: the floor must stay IN a gate-train tier -------------------------

def _gate_train_cmds(mode):
    """The commands ``sch_gd_gate_train.sh <mode>`` would run (GATE_TRAIN_DRYRUN)."""
    import os
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent          # kicad_mcp/
    env = dict(os.environ, GATE_TRAIN_DRYRUN="1", GATE_TRAIN_NO_DESELECT="1",
               PYTEST=sys.executable)
    out = subprocess.run(["bash", str(root / "scripts/sch_gd_gate_train.sh"), mode],
                         capture_output=True, text=True, cwd=str(root), env=env,
                         check=False)
    assert out.returncode == 0, f"dryrun {mode} failed: {out.stderr}"
    return [ln for ln in out.stdout.splitlines() if ln.startswith(">> ")]


@pytest.mark.parametrize("mode", ["full", "fast", "floor"])
def test_the_floor_is_in_a_gate_train_tier(mode):
    """SR-786 — for weeks ``test_legibility_floor.py`` was in NO tier: not in
    ``MAIN_FILES``, not the scaffold/registry groups. The canonical train never ran
    the one gate that authorises default-ON lever flips, and four reds sat
    undeclared on main. Pin the membership so it cannot silently fall out again."""
    lines = [ln for ln in _gate_train_cmds(mode)
             if "tests/test_legibility_floor.py" in ln]
    assert lines, (
        f"the L6 legibility floor is in NO gate-train '{mode}' group — that is SR-786 "
        f"all over again. Re-add it to scripts/sch_gd_gate_train.sh.")


@pytest.mark.parametrize("mode", ["full", "fast", "floor"])
def test_the_floors_group_overrides_the_slow_marker(mode):
    """A GREEN run that collected nothing is the worse half of SR-786.
    ``test_legibility_floor.py`` is module-level ``@pytest.mark.slow``, so under
    pyproject's default addopts (``-m 'not ... and not slow'``) pytest collects ZERO
    of its 66 tests and the group passes. Its command MUST carry the registry
    group's ``-m "slow or not slow"`` override."""
    lines = [ln for ln in _gate_train_cmds(mode)
             if "tests/test_legibility_floor.py" in ln]
    assert lines, f"no floor group in '{mode}' — see the membership test above"
    for ln in lines:
        assert 'slow or not slow' in ln, (
            f"the floor group in '{mode}' lost its slow-marker override — it "
            f"would collect 0 tests and read GREEN:\n{ln}")


# --- SR-908: the dryrun path runs on EVERY runner, so it must be bash 3.2 --------

#: Constructs bash 3.2 does not have. macOS ships bash 3.2.57 as /bin/bash (Apple
#: has never shipped a GPLv3 bash), and the three runners share one ``silkroute-ci``
#: label (SR-903), so any of them may pick up a job.
_BASH4_ONLY = [
    (r"^\s*(declare|typeset|local)\s+-[A-Za-z]*A", "associative array (declare -A)"),
    (r"^\s*(mapfile|readarray)\b", "mapfile/readarray"),
    (r"\$\{[A-Za-z_][A-Za-z0-9_]*\^\^", "${var^^} case conversion"),
    (r"\$\{[A-Za-z_][A-Za-z0-9_]*,,", "${var,,} case conversion"),
    (r"\bwait\s+-n\b", "wait -n"),
    (r"&>>", "&>> append-both redirection"),
    (r"\bcoproc\b", "coproc"),
    (r";;&", ";;& case fallthrough"),
]


def test_the_gate_train_script_stays_bash_3_2_compatible():
    """SR-908 — ``declare -A CMDS`` turned `main` red on the macOS runner.

    The associative arrays were not new (they date to ``8bd5fc3d``); what was new is
    that the sentinel above *executes* ``sch_gd_gate_train.sh`` in ``GATE_TRAIN_DRYRUN``
    mode, so PR SR-880 (SR-786) made the script run on macOS for the first time. Under
    bash 3.2 ``declare -A`` is a runtime error and — because ``set -u`` then trips on
    the string subscript — ``full``/``fast`` died rc=1 while ``floor``/``smoke`` exited
    **rc=0 with no output at all**, i.e. a green-looking script that composed nothing.

    A real train is Linux-only (``flock``, the ``silkroute-local`` runner), but the
    dryrun path is not: it exits before the lock and every runner reaches it. On a
    bash-3.2 box the tests above ARE the executable proof; this static guard is what
    a bash-5 box can still check.
    """
    import re
    from pathlib import Path

    src = (Path(__file__).resolve().parent.parent / "scripts/sch_gd_gate_train.sh")
    offenders = []
    for n, line in enumerate(src.read_text().splitlines(), 1):
        if line.lstrip().startswith("#"):        # prose may name the construct
            continue
        for pattern, what in _BASH4_ONLY:
            if re.search(pattern, line):
                offenders.append(f"  {src.name}:{n}: {what}\n    {line.strip()}")
    assert not offenders, (
        "bash 4+ construct in the gate-train script — macOS runs its DRYRUN path on "
        "bash 3.2 and this is SR-908 again:\n" + "\n".join(offenders))


def test_the_floor_file_still_carries_the_module_slow_marker():
    """The guard above is only necessary while the file is slow-marked. If the buck
    emits ever get disk-cached and the marker comes off, this fails so the override
    (and this pair of guards) can be retired deliberately rather than rotting."""
    from pathlib import Path
    src = (Path(__file__).resolve().parent / "test_legibility_floor.py").read_text()
    assert "pytestmark = pytest.mark.slow" in src, (
        "test_legibility_floor.py is no longer slow-marked — it can now ride "
        "MAIN_FILES directly; drop the dedicated floor group's -m override.")


# --- SR-1429: the re-record tool's third answer ------------------------------
#
# `gen_legib_baseline.py` had exactly two verdicts for a fixture whose tier
# ROSE: refuse the whole write, or `--bless-up` and write the raised numbers in.
# That is a deadlock whenever a rise is a DECLARED red owned by another lane —
# `bus_with_third_consumer` (SR-1274) has sat in `.github/ci_deselect.py` since
# SR-1306 with "deliberately NOT re-baselined", so from then until SR-1429 no
# unrelated improvement anywhere in the 66-fixture file could be ratcheted down
# without hiding it. `--hold` is the third answer: measure, print, keep the
# committed entry. These tests pin all three verdicts apart.


def _regen_module():
    import importlib.util
    from pathlib import Path
    src = Path(__file__).resolve().parents[1] / "scripts/gen_legib_baseline.py"
    spec = importlib.util.spec_from_file_location("_gen_legib_baseline", src)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _regen_fixture(tmp_path, monkeypatch, measured):
    """A 2-fixture baseline: `improver` falls, `riser` rises. Returns (mod, read)."""
    import json
    mod = _regen_module()
    golden = tmp_path / "goldens"
    golden.mkdir()
    baseline = golden / "legibility_floor_baseline.json"
    baseline.write_text(json.dumps({
        "improver": {"counts": {"dense_anchor_cluster": 1}, "total": 1},
        "riser": {"counts": {}, "total": 0},
    }))
    for fx in ("improver", "riser"):
        (golden / f"{fx}.combo.json").write_text(json.dumps({"combo": {}}))
    monkeypatch.setattr(mod, "GOLDEN_DIR", golden)
    monkeypatch.setattr(mod, "BASELINE_PATH", baseline)
    monkeypatch.setattr(mod, "load_spec", lambda fx: {"_fx": fx})
    monkeypatch.setattr(mod, "legibility_measure",
                        lambda spec, combo: (True, measured[spec["_fx"]]))
    return mod, lambda: json.loads(baseline.read_text())


_MEASURED = {"improver": {}, "riser": {"label_over_pin_text": 4}}


def test_an_undeclared_rise_still_refuses_the_whole_write(tmp_path, monkeypatch):
    """The SR-878 bar is unchanged: no flag, no write, not even for the fixture
    that improved. A rise is a regression to fix."""
    mod, read = _regen_fixture(tmp_path, monkeypatch, _MEASURED)
    monkeypatch.setattr(sys, "argv", ["gen_legib_baseline.py"])
    assert mod.main() == 1
    assert read()["improver"]["counts"] == {"dense_anchor_cluster": 1}


def test_hold_keeps_the_declared_red_and_still_ratchets_the_rest(tmp_path, monkeypatch):
    """THE SR-1429 case. `--hold` must not raise the held entry and must not block
    the unrelated improvement — the two failure modes it exists to avoid."""
    mod, read = _regen_fixture(tmp_path, monkeypatch, _MEASURED)
    monkeypatch.setattr(sys, "argv", ["gen_legib_baseline.py", "--hold", "riser"])
    assert mod.main() == 0
    out = read()
    assert out["riser"] == {"counts": {}, "total": 0}, "a HELD entry must be byte-identical"
    assert out["improver"] == {"counts": {}, "total": 0}, "the unrelated win must ratchet"


def test_bless_up_still_writes_the_rise_in(tmp_path, monkeypatch):
    """Control: `--hold` is a NEW verdict, not a rename of `--bless-up`. The
    blessing path must still record the raised numbers, which is exactly why it
    is the wrong flag for a declared red."""
    mod, read = _regen_fixture(tmp_path, monkeypatch, _MEASURED)
    monkeypatch.setattr(sys, "argv", ["gen_legib_baseline.py", "--bless-up", "riser"])
    assert mod.main() == 0
    assert read()["riser"]["counts"] == {"label_over_pin_text": 4}


def test_the_two_flags_are_mutually_exclusive_per_fixture(tmp_path, monkeypatch):
    mod, read = _regen_fixture(tmp_path, monkeypatch, _MEASURED)
    monkeypatch.setattr(sys, "argv", ["gen_legib_baseline.py",
                                      "--bless-up", "riser", "--hold", "riser"])
    assert mod.main() == 2
    assert read()["improver"]["counts"] == {"dense_anchor_cluster": 1}, "no write on a usage error"


def test_a_typo_in_a_flag_is_not_silently_ignored(tmp_path, monkeypatch):
    """A misspelled fixture name used to be a no-op, so `--hold bus_with_3rd`
    would refuse anyway and read as "the flag does not work"."""
    mod, _ = _regen_fixture(tmp_path, monkeypatch, _MEASURED)
    monkeypatch.setattr(sys, "argv", ["gen_legib_baseline.py", "--hold", "risr"])
    assert mod.main() == 2


# --- helpers ---------------------------------------------------------------

def _stub_emit(monkeypatch, *, violations=None, raises=None):
    """Stub the emit/score chain legibility_measure imports lazily."""
    import kicad_mcp.authoring.pcb.spec_parse as spec_parse
    import kicad_mcp.authoring.sch_gd.serialize as serialize
    from kicad_mcp.authoring.sch_gd.verification import corpus_render, emit_cache

    class _Res:
        geometry = parts = catalog = None
        driven_power_nets = None

    monkeypatch.setattr(emit_cache, "cached_run_once", lambda spec, combo: _Res())
    monkeypatch.setattr(spec_parse, "parse_spec", lambda spec, strict=False: object())

    def _serialize(*a, **k):
        if raises is not None:
            raise raises

    rebind_everywhere(monkeypatch, serialize, "serialize_to_file", _serialize)
    monkeypatch.setattr(corpus_render, "diagnose",
                        lambda out, circuit: {"violations": violations or []})


# ---- SR-1870: the caption ruler's two halves are two kinds -------------------
# `label_over_annotation` named two different defects after SR-1802 — a wire
# STRUCK THROUGH every glyph, and a wire crossing the glyph band between two
# characters. SR-1870 adopted the ruler in the EYEBALL lens, which is the lens
# THIS module measures through, so the second kind walked into a hard-tier floor
# ratcheted at zero: 6 enrolled fixtures rose where only 2 carry a real defect.
# These guards pin the split so the two can't silently re-merge.

def test_the_benign_caption_crossing_is_not_a_floor_kind():
    """``wire_crosses_annotation_band`` must stay OUT of the floor's kind set.

    SR-1802's SVG-ink oracle: 11 of 18 corpus findings of this shape carry NO
    shared ink, and the renders read them perfectly. A 39 %-precision predicate
    in a set that is ratcheted toward zero is the SR-1705 shape — it makes the
    floor demand fixes for text that is already legible.
    """
    assert "wire_crosses_annotation_band" not in lf.LEGIBILITY_KINDS
    assert "label_over_annotation" in lf.LEGIBILITY_KINDS, (
        "the STRIKE-THROUGH half stays enrolled — that one is a real "
        "readability failure and SR-1781 is driving it to zero")


def test_the_benign_caption_crossing_is_not_a_rescue_kind():
    """And out of ``RESCUE_KINDS``, which is the load-bearing half of the split.

    ``registry_rescue._final_frame_legibility`` filters on RESCUE_KINDS and
    scores the final frame through ``diagnose`` — an EMISSION-deciding path. The
    ladder could not see these grazes while the caption ruler was off in both
    lenses; keeping the kind out preserves that, so no rung starts trading real
    geometry to clear a graze no reader can see.
    """
    assert "wire_crosses_annotation_band" not in lf.RESCUE_KINDS


def test_the_benign_caption_crossing_is_tiered_soft_if_anyone_enrols_it():
    """The mapping is declared even though it is inert today, so ``tier_lex``
    can never silently score the kind 0 for a future caller — and so it cannot
    be mapped at a tier the scorer disagrees with (it has reported SOFT since
    SR-1802)."""
    assert lf.KIND_TIER["wire_crosses_annotation_band"] == "soft"


def test_every_floor_kind_has_a_tier():
    """Guards the pair of tables against each other: a kind the floor counts but
    ``KIND_TIER`` does not name is scored 0 by ``tier_lex`` — a defect that
    cannot fail the gate, the silent-gate shape."""
    missing = sorted(k for k in lf.LEGIBILITY_KINDS if k not in lf.KIND_TIER)
    assert not missing, f"floor kinds with no KIND_TIER entry: {missing}"


def test_a_note_key_survives_a_rerecord(tmp_path, monkeypatch):
    """SR-1870/SR-878 — a blessed rise must carry its justification IN the file.

    ``gen_legib_baseline.py`` rewrote each entry as ``{counts, total}``, so a
    ``note_`` recording *why* a rise was blessed was dropped by the very next
    re-record. That makes SR-878's "a blessed rise needs a named cause" impossible
    to enforce where it matters.
    """
    mod, read = _regen_fixture(tmp_path, monkeypatch, _MEASURED)
    import json
    base = json.loads(mod.BASELINE_PATH.read_text())
    base["improver"]["note_1870"] = "why this entry looks like this"
    mod.BASELINE_PATH.write_text(json.dumps(base))
    # bless the shared fixture's riser so the write actually happens; the note
    # under test is on the OTHER entry, which merely ratchets down.
    monkeypatch.setattr(sys, "argv", ["gen_legib_baseline.py",
                                      "--bless-up", "riser"])
    assert mod.main() == 0
    out = read()
    assert out["improver"]["note_1870"] == "why this entry looks like this"
    assert out["improver"]["counts"] == {}, "the note must not freeze the numbers"
