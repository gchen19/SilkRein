"""SR-1454 — the Freerouting single-slot guard must not match the caller.

Freerouting is a shared, one-at-a-time resource, so every bench refuses to start
while a job is running. The naive predicate for that (`pgrep -f
"java.*freerouting"`) matches the WHOLE command line of every process — including
the shell launching the bench. The documented way to bench a specific jar is

    FREEROUTING_JAVA=.../java router_bench.py ... --fr-jar .../freerouting-2.4.1.jar

so `router_bench` refused *itself* on every `fr_jar` invocation. SR-1064 hit the
same class from the other side (a pytest `-m "not freerouting"`) and hardened
`pcb_bench._fr_busy`; that hardening living in one script is why the other
shipped the naive copy. There is now one predicate, and these are its cases.
"""
from __future__ import annotations

import os

import pytest

from kicad_mcp.autorouter.freerouting import (
    _FR_JOB_RE,
    _is_fr_bench_runner,
    _self_and_ancestors,
    freerouting_busy,
)

REAL_JOBS = [
    "java -jar /opt/freerouting-2.4.1.jar -de b.dsn -do b.ses",
    "/home/g/.local/opt/jdk25/bin/java -Xmx4g -jar /o/freerouting-2.2.4.jar",
    "/tmp/freerouting/jre/jdk-25/bin/java -jar /p/jar/freerouting-2.2.4.jar -mt 1",
]

#: Every one of these mentions freerouting AND (mostly) java, and none is a job.
NOT_JOBS = [
    # the caller's own shell — the SR-1454 defect
    "bash -c FREEROUTING_JAVA=/o/jdk25/bin/java router_bench.py --fr-jar /o/freerouting-2.4.1.jar",
    # a sibling agent's terminal that typed the same command
    "-bash router_bench.py run bq25622 --fr-jar /o/freerouting/freerouting-2.4.1.jar",
    # the SR-1064 defect: a pytest deselect expression
    '.venv/bin/python -m pytest -m "slow and not freerouting and not bbox"',
    # editing notes about the jar
    "vim /home/g/notes/freerouting-2.4.1.jar.md",
    # a download that has not been started
    "curl -O https://example.invalid/freerouting-2.4.1.jar",
]


@pytest.mark.parametrize("cmd", REAL_JOBS)
def test_a_running_jvm_on_the_jar_is_a_job(cmd):
    assert _FR_JOB_RE.search(cmd), f"should be seen as a job: {cmd}"


@pytest.mark.parametrize("cmd", NOT_JOBS)
def test_merely_naming_the_jar_is_not_a_job(cmd):
    assert not _FR_JOB_RE.search(cmd), (
        f"false positive — this would make a bench refuse to start: {cmd}")


def test_dash_jar_must_be_a_flag_not_a_suffix():
    """`--fr-jar` contains `-jar`; only a whitespace-preceded `-jar` counts."""
    assert not _FR_JOB_RE.search("java x --fr-jar /o/freerouting-2.4.1.jar")
    assert _FR_JOB_RE.search("java x -jar /o/freerouting-2.4.1.jar")


def test_self_and_ancestors_includes_this_process_and_its_parent():
    """A bench must never be able to see itself as the conflict.

    ⚠ SR-1454: self and the PARENT must not depend on `/proc` being readable. The
    CI runner has a hardened `/proc` where the first `/proc/<pid>/stat` read
    raises, and the original walk returned only self there
    (`assert '13800' in {'13802'}`) — which would have un-excluded the launching
    shell, i.e. reinstated the exact bug this guard exists to prevent. The
    parent is the process carrying the `--fr-jar …freerouting….jar` argv.
    """
    mine = _self_and_ancestors()
    assert str(os.getpid()) in mine, "self must always be excluded"
    assert str(os.getppid()) in mine, "the launching shell must always be excluded"
    assert len(mine) < 30, "the walk must be bounded, never a cycle"


def test_ancestors_survive_an_unreadable_proc(monkeypatch):
    """Simulate the hardened-/proc runner: the walk fails, self+parent hold."""
    import kicad_mcp.autorouter.freerouting as fr

    class _Boom(fr.Path):          # every read_text() raises
        def read_text(self, *a, **k):
            raise PermissionError("hidepid")

    monkeypatch.setattr(fr, "Path", _Boom)
    mine = fr._self_and_ancestors()
    assert mine == {str(os.getpid()), str(os.getppid())}


def test_busy_returns_a_string_and_does_not_flag_this_test_run():
    """pytest's own command line may well contain the word 'freerouting'
    (that is SR-1064); the guard must still report this box as free."""
    out = freerouting_busy()
    assert isinstance(out, str)
    for ln in out.splitlines():
        # SR-1993: the second kind of job is a KRT `bench/run_fr.py` run, told by
        # what is executing — `"fr_bench" in ln` let any line naming it through.
        cmd = ln.partition(" ")[2]
        assert _FR_JOB_RE.search(cmd) or _is_fr_bench_runner(cmd)


# ---------------------------------------------------------------------------
# SR-1454 — the SMD fanout pre-pass has NO CLI flag
# ---------------------------------------------------------------------------
#
# `router.fanout.enabled` is a nullable `java.lang.Boolean` that Freerouting's
# constructor leaves null (its own default config serialises `router.fanout` as
# `{}`).
#
# ⚠ CORRECTED: null does NOT mean off — it behaves as ON. Measured on 2.4.1,
# same DSN: key absent and `true` both run the pre-pass ("Fanout stage" x2,
# out.ses 6432); only `false` suppresses it (x0, 6298). The nullable field makes
# it look opt-in; it is opt-OUT. So the control arm is an explicit `False`, and
# an A/B of absent-vs-True measures nothing. These pin all three states.

def _cfg(tmp_path, **kw):
    import json

    from kicad_mcp.autorouter.freerouting import _write_headless_config
    _write_headless_config(tmp_path, "2.4.1", **kw)
    return json.loads((tmp_path / "freerouting.json").read_text())


def test_fanout_default_leaves_the_key_out(tmp_path):
    """2.2.4 has no such setting — an absent key must stay absent."""
    assert "fanout" not in (_cfg(tmp_path).get("router") or {})


def test_fanout_true_enables_the_prepass(tmp_path):
    assert _cfg(tmp_path, fanout=True)["router"]["fanout"]["enabled"] is True


def test_fanout_false_is_explicit_not_absent(tmp_path):
    """An explicit OFF is the control arm; it must be written, not omitted."""
    assert _cfg(tmp_path, fanout=False)["router"]["fanout"]["enabled"] is False


@pytest.mark.parametrize("fanout", [None, True, False])
def test_the_gui_stays_suppressed_whatever_fanout_does(tmp_path, fanout):
    """Merging into `router` must not disturb the headless settings — a GUI
    that comes back turns a bench into a hung process."""
    cfg = _cfg(tmp_path, fanout=fanout)
    assert cfg["gui"]["enabled"] is False
    assert cfg["version"] == "2.4.1"


# ---------------------------------------------------------------------------
# SR-1454 — 2.3+'s copper-to-edge clearance override is unreachable by default
# ---------------------------------------------------------------------------
#
# `RouterSettings.copperToEdgeClearanceUm` is a nullable `java.lang.Double` and
# the constructor never assigns it (`javap` shows it instantiating only
# optimizer/scoring/fanout), so the override is null — exactly the shape that
# hid the fanout pre-pass. This is the setting SR-1051's DSN keep-out ring works
# around, so a comparison between the two is only honest if the key is written.

def test_copper_to_edge_is_absent_by_default(tmp_path):
    """2.2.4 has no such key and must not receive one."""
    assert "copper_to_edge_clearance_um" not in (_cfg(tmp_path).get("router") or {})


def test_copper_to_edge_is_written_as_a_number(tmp_path):
    router = _cfg(tmp_path, copper_to_edge_um=250)["router"]
    assert router["copper_to_edge_clearance_um"] == 250.0
    assert isinstance(router["copper_to_edge_clearance_um"], float), (
        "the jar's field is a Double; an int would deserialize differently")


def test_zero_is_a_real_override_not_an_absence(tmp_path):
    """0 um is a legitimate value (no extra edge keep-out) and must survive the
    `is not None` test rather than being dropped as falsey."""
    router = _cfg(tmp_path, copper_to_edge_um=0)["router"]
    assert router["copper_to_edge_clearance_um"] == 0.0


def test_fanout_and_copper_to_edge_coexist(tmp_path):
    """Both merge into one `router` object; neither clobbers the other."""
    router = _cfg(tmp_path, fanout=True, copper_to_edge_um=125)["router"]
    assert router["fanout"]["enabled"] is True
    assert router["copper_to_edge_clearance_um"] == 125.0


def test_gui_survives_the_copper_to_edge_merge(tmp_path):
    cfg = _cfg(tmp_path, copper_to_edge_um=125)
    assert cfg["gui"]["enabled"] is False
    assert cfg["userProfileSettings"]["allow_telemetry"] is False


def test_absent_and_true_are_the_same_arm_false_is_the_control(tmp_path):
    """The three states, as the jar actually behaves (SR-1454, measured).

    This is the shape that misled the first bench: `absent` reads like "off"
    but is the same arm as `true`. A bench comparing absent-vs-true is
    comparing a thing with itself; `False` is the only control.
    """
    absent = _cfg(tmp_path / "a").get("router", {})
    on = _cfg(tmp_path / "b", fanout=True)["router"]["fanout"]
    off = _cfg(tmp_path / "c", fanout=False)["router"]["fanout"]

    assert "fanout" not in absent, "absent must stay absent (2.2.4 has no key)"
    assert on["enabled"] is True
    assert off["enabled"] is False
    # The asymmetry worth encoding: only `False` changes the jar's behaviour
    # away from the default. `True` is a no-op that documents intent.
    assert on["enabled"] is not off["enabled"]
