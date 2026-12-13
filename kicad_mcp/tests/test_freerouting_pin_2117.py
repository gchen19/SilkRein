"""SR-2117 — the pinned Freerouting jar: resolution order, version-aware argv,
and the one-command provisioner. Hermetic: no network, no JVM.

Measured before the pin moved to 2.5.0 (`design/router_bench/2026-10-30-2117-fr250.md`):

* 2.5.0's ``-mt`` maps to ``router.max_threads`` (the autorouter pool) while
  the optimiser reads ``router.optimizer.max_threads`` — ``-mt 1`` alone logged
  ``optimizer.max_threads=23`` on the 24-core dev box, and adding
  ``--router.optimizer.max_threads=1`` logged ``=1``;
* 2.5.0 deprecates ``-mp`` for ``--router.autorouter.max_passes``, which 2.4.1
  rejects ("Unknown settings property").
"""
from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path

import pytest

from kicad_mcp.autorouter import freerouting as fr

_SCRIPT = Path(__file__).resolve().parents[2] / ".github/provision_freerouting.py"


@pytest.fixture(scope="module")
def pf():
    spec = importlib.util.spec_from_file_location("provision_freerouting", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def home(monkeypatch, tmp_path):
    """A fake $HOME with neither env override set."""
    monkeypatch.delenv("FREEROUTING_JAR", raising=False)
    monkeypatch.delenv("FREEROUTING_HOME", raising=False)
    monkeypatch.setattr(fr.Path, "home", staticmethod(lambda: tmp_path))
    return tmp_path


def _pcm_jar(home: Path, version: str = "2.2.4") -> Path:
    d = (home / ".local/share/kicad/10.0/3rdparty/plugins"
         / "app_freerouting_kicad-plugin/jar")
    d.mkdir(parents=True, exist_ok=True)
    (j := d / f"freerouting-{version}.jar").write_bytes(b"pcm")
    return j


def _provisioned(home: Path, version: str = fr.PINNED_FREEROUTING_VERSION) -> Path:
    d = home / ".local/opt/freerouting"
    d.mkdir(parents=True, exist_ok=True)
    (j := d / f"freerouting-{version}.jar").write_bytes(b"pinned")
    return j


# --------------------------------------------------------------------------
# resolution order
# --------------------------------------------------------------------------

def test_provisioned_pinned_jar_beats_the_pcm_jar(home):
    _pcm_jar(home)
    pinned = _provisioned(home)
    assert fr._find_jar() == pinned
    assert fr.FreeroutingJarBackend().version == fr.PINNED_FREEROUTING_VERSION


def test_pcm_jar_is_the_fallback_when_nothing_is_provisioned(home):
    pcm = _pcm_jar(home)
    assert fr._find_jar() == pcm


def test_freerouting_jar_env_overrides_the_pin(home, monkeypatch, tmp_path):
    _pcm_jar(home)
    _provisioned(home)
    explicit = tmp_path / "elsewhere" / "freerouting-2.4.1.jar"
    explicit.parent.mkdir()
    explicit.write_bytes(b"x")
    monkeypatch.setenv("FREEROUTING_JAR", str(explicit))
    assert fr._find_jar() == explicit


def test_a_missing_freerouting_jar_env_falls_through_to_the_pin(home, monkeypatch):
    pinned = _provisioned(home)
    monkeypatch.setenv("FREEROUTING_JAR", str(home / "nope.jar"))
    assert fr._find_jar() == pinned


def test_other_jars_beside_the_pin_are_never_picked(home):
    """~/.local/opt/freerouting also holds 2.1.0 (dies at export_dsn) and 2.4.1
    (kept for A/Bs) on the dev box — only the pinned file counts."""
    pcm = _pcm_jar(home)
    _provisioned(home, "2.1.0")
    _provisioned(home, "9.9.9")
    assert fr._find_jar() == pcm


def test_freerouting_home_moves_the_provisioned_dir(home, monkeypatch, tmp_path):
    custom = tmp_path / "custom"
    custom.mkdir()
    (pinned := custom / f"freerouting-{fr.PINNED_FREEROUTING_VERSION}.jar").write_bytes(b"x")
    monkeypatch.setenv("FREEROUTING_HOME", str(custom))
    assert fr.provisioned_jar_path() == pinned
    assert fr._find_jar() == pinned


def test_no_jar_anywhere_refuses_and_names_the_provisioner(home):
    b = fr.FreeroutingJarBackend()
    assert b._jar is None
    ok, why = b.available()
    assert not ok
    assert "provision_freerouting.py" in why and fr.PINNED_FREEROUTING_VERSION in why
    assert "FREEROUTING_JAR" in why


def test_pinned_jar_needs_java_25(tmp_path, monkeypatch):
    jar = tmp_path / f"freerouting-{fr.PINNED_FREEROUTING_VERSION}.jar"
    jar.write_bytes(b"")
    b = fr.FreeroutingJarBackend(jar_path=jar, java_path=str(tmp_path / "java"))
    monkeypatch.setattr(fr, "_java_major", lambda p: 21)
    ok, why = b.available()
    assert not ok and "Java 25" in why


# --------------------------------------------------------------------------
# argv
# --------------------------------------------------------------------------

def _argv(version, **opts):
    return fr.freerouting_cli_args(version, Path("b.dsn"), Path("b.ses"), Path("cfg"),
                                   {"threads": 1, "passes": 25, **opts})


def test_224_argv_is_unchanged():
    """The PCM jar keeps the exact invocation it was measured under."""
    assert _argv("2.2.4") == ["-de", "b.dsn", "-do", "b.ses", "--user_data_path=cfg",
                              "-host", "kicad-mcp", "-mt", "1", "-mp", "25"]


def test_241_pins_the_optimizer_threads_but_keeps_mp():
    a = _argv("2.4.1")
    assert "--router.optimizer.max_threads=1" in a
    assert a[-2:] == ["-mp", "25"]
    assert not any(x.startswith("--router.autorouter.") for x in a)


def test_250_pins_the_optimizer_threads_and_uses_the_new_passes_path():
    a = _argv("2.5.0")
    assert a[:9] == ["-de", "b.dsn", "-do", "b.ses", "--user_data_path=cfg",
                     "-host", "kicad-mcp", "-mt", "1"]
    assert "--router.optimizer.max_threads=1" in a
    assert "--router.autorouter.max_passes=25" in a
    assert "-mp" not in a


def test_threads_option_reaches_both_pools_and_extra_goes_last():
    a = _argv("2.5.0", threads=4, extra=["--router.fanout.enabled=false"])
    assert a[a.index("-mt") + 1] == "4"
    assert "--router.optimizer.max_threads=4" in a
    assert a[-1] == "--router.fanout.enabled=false"


def test_no_passes_option_means_no_passes_flag():
    a = fr.freerouting_cli_args("2.5.0", Path("b.dsn"), Path("b.ses"), Path("cfg"), {})
    assert "-mp" not in a and not any("max_passes" in x for x in a)


def test_unknown_version_gets_the_conservative_argv():
    assert _argv("unknown")[-2:] == ["-mp", "25"]
    assert "--router.optimizer.max_threads=1" not in _argv("unknown")


# --------------------------------------------------------------------------
# provisioner
# --------------------------------------------------------------------------

def test_provisioner_reads_the_same_pin_as_the_module(pf):
    pin = pf.read_pin()
    assert pin == {"version": fr.PINNED_FREEROUTING_VERSION,
                   "sha256": fr.PINNED_FREEROUTING_SHA256,
                   "url": fr.PINNED_FREEROUTING_URL}
    assert pin["url"].endswith(f"/v{pin['version']}/freerouting-{pin['version']}.jar")
    assert len(pin["sha256"]) == 64


def _fake_release(tmp_path: Path, payload: bytes = b"fake jar bytes"):
    src = tmp_path / "release" / "freerouting-1.2.3.jar"
    src.parent.mkdir(parents=True)
    src.write_bytes(payload)
    pin = {"version": "1.2.3", "sha256": hashlib.sha256(payload).hexdigest(),
           "url": src.as_uri()}
    return pin, src


def test_provision_downloads_verifies_and_installs(pf, tmp_path):
    pin, src = _fake_release(tmp_path)
    dest_dir = tmp_path / "opt"
    assert pf.provision(pin, dest_dir) == 0
    dest = dest_dir / "freerouting-1.2.3.jar"
    assert dest.read_bytes() == src.read_bytes()
    assert [p.name for p in dest_dir.iterdir()] == [dest.name]   # no .part left


def test_provision_is_idempotent_and_does_not_redownload(pf, tmp_path, monkeypatch):
    pin, _ = _fake_release(tmp_path)
    assert pf.provision(pin, tmp_path / "opt") == 0

    monkeypatch.setattr(pf, "download",
                        lambda *a, **k: pytest.fail("re-downloaded a verified jar"))
    assert pf.provision(pin, tmp_path / "opt") == 0


def test_provision_rejects_a_download_with_the_wrong_digest(pf, tmp_path):
    pin, _ = _fake_release(tmp_path)
    pin["sha256"] = "0" * 64
    dest_dir = tmp_path / "opt"
    assert pf.provision(pin, dest_dir) == 1
    assert list(dest_dir.iterdir()) == []                         # nothing installed


def test_provision_refuses_to_overwrite_a_different_file(pf, tmp_path):
    pin, _ = _fake_release(tmp_path)
    dest_dir = tmp_path / "opt"
    dest_dir.mkdir()
    (dest_dir / "freerouting-1.2.3.jar").write_bytes(b"somebody else's build")
    assert pf.provision(pin, dest_dir) == 2
    assert (dest_dir / "freerouting-1.2.3.jar").read_bytes() == b"somebody else's build"


def test_provision_force_moves_the_mismatch_aside(pf, tmp_path):
    pin, src = _fake_release(tmp_path)
    dest_dir = tmp_path / "opt"
    dest_dir.mkdir()
    (dest_dir / "freerouting-1.2.3.jar").write_bytes(b"old")
    assert pf.provision(pin, dest_dir, force=True) == 0
    assert (dest_dir / "freerouting-1.2.3.jar").read_bytes() == src.read_bytes()
    aside = [p for p in dest_dir.iterdir() if ".mismatch-" in p.name]
    assert len(aside) == 1 and aside[0].read_bytes() == b"old"


def test_check_mode_never_downloads(pf, tmp_path, monkeypatch):
    pin, _ = _fake_release(tmp_path)
    monkeypatch.setattr(pf, "download", lambda *a, **k: pytest.fail("downloaded"))
    assert pf.provision(pin, tmp_path / "opt", check_only=True) == 1
    (tmp_path / "opt").mkdir()
    (tmp_path / "opt" / "freerouting-1.2.3.jar").write_bytes(b"wrong")
    assert pf.provision(pin, tmp_path / "opt", check_only=True) == 1


def test_a_failed_download_installs_nothing(pf, tmp_path):
    pin, src = _fake_release(tmp_path)
    src.unlink()                                                  # 404 equivalent
    dest_dir = tmp_path / "opt"
    assert pf.provision(pin, dest_dir) == 1
    assert list(dest_dir.iterdir()) == []


def test_mirror_url_still_has_to_match_the_pin(pf, tmp_path):
    pin, _ = _fake_release(tmp_path)
    mirror = tmp_path / "mirror.jar"
    mirror.write_bytes(b"tampered")
    assert pf.provision(pin, tmp_path / "opt", url=mirror.as_uri()) == 1


# --------------------------------------------------------------------------
# via menu (2.4+ places a stamped blind microvia as a routing via)
# --------------------------------------------------------------------------

_DSN = """(pcb x.dsn
  (structure
    (layer F.Cu
      (type signal)
      (property (index 0)))
    (layer In1.Cu
      (type signal)
      (property (index 1)))
    (layer B.Cu
      (type signal)
      (property (index 2)))
    (via "Via[0-2]_600:300_um" "Via[0-1]_300:150_um")
    (rule (width 200) (clearance 150))
  )
  (placement)
  (library
    (padstack "Via[0-2]_600:300_um"
      (shape (circle F.Cu 600))
      (shape (circle In1.Cu 600))
      (shape (circle B.Cu 600))
      (attach off)
    )
    (padstack "Via[0-1]_300:150_um"
      (shape (circle F.Cu 300))
      (shape (circle In1.Cu 300))
      (attach off)
    )
  )
  (wiring
    (via "Via[0-1]_300:150_um"  142400 -100115 (net VIN)(type fix))
  )
)
"""


def test_blind_padstack_leaves_the_routing_via_menu_only():
    from kicad_mcp.autorouter.dsn import restrict_dsn_routing_vias_text
    new, info = restrict_dsn_routing_vias_text(_DSN)
    assert info["removed"] == ["Via[0-1]_300:150_um"]
    assert '    (via "Via[0-2]_600:300_um")\n' in new
    # the padstack and the fixed via that uses it are untouched
    assert '(padstack "Via[0-1]_300:150_um"' in new
    assert '(via "Via[0-1]_300:150_um"  142400 -100115 (net VIN)(type fix))' in new
    assert new.replace('(via "Via[0-2]_600:300_um")',
                       '(via "Via[0-2]_600:300_um" "Via[0-1]_300:150_um")') == _DSN


def test_all_through_menu_is_byte_identical():
    from kicad_mcp.autorouter.dsn import restrict_dsn_routing_vias_text
    text = _DSN.replace(' "Via[0-1]_300:150_um")\n    (rule', ')\n    (rule')
    new, info = restrict_dsn_routing_vias_text(text)
    assert new == text and info["removed"] == []


def test_a_menu_with_no_through_via_is_left_alone():
    from kicad_mcp.autorouter.dsn import restrict_dsn_routing_vias_text
    text = _DSN.replace('(via "Via[0-2]_600:300_um" "Via[0-1]_300:150_um")',
                        '(via "Via[0-1]_300:150_um")')
    new, info = restrict_dsn_routing_vias_text(text)
    assert new == text and info["kept"] == []


def test_file_form_does_not_touch_an_unchanged_file(tmp_path):
    from kicad_mcp.autorouter.dsn import restrict_dsn_routing_vias
    f = tmp_path / "b.dsn"
    f.write_text(_DSN)
    assert restrict_dsn_routing_vias(f)["removed"] == ["Via[0-1]_300:150_um"]
    assert '"Via[0-1]_300:150_um")\n    (rule' not in f.read_text()


# --------------------------------------------------------------------------
# what route() hands the jar (captured, no JVM)
# --------------------------------------------------------------------------

def _captured_route(tmp_path, monkeypatch, version, options=None):
    import json

    from kicad_mcp.autorouter import fr_watchdog
    jar = tmp_path / f"freerouting-{version}.jar"
    jar.write_bytes(b"")
    b = fr.FreeroutingJarBackend(jar_path=jar, java_path="/bin/true")
    monkeypatch.setattr(fr, "_java_major", lambda p: 25)
    seen = {}

    def fake(cmd, timeout_s, fatal_grace_s=0):
        seen["cmd"] = cmd
        cfg = next(a.split("=", 1)[1] for a in cmd if a.startswith("--user_data_path="))
        seen["cfg"] = json.loads((Path(cfg) / "freerouting.json").read_text())
        return fr_watchdog.WatchedRun(returncode=1, stdout="", stderr="",
                                      timed_out=False, fatal=None, grace_s=0.0,
                                      elapsed_s=0.0, stats={})
    monkeypatch.setattr(fr_watchdog, "run_watched", fake)
    dsn = tmp_path / "b.dsn"
    dsn.write_text("(pcb)")
    b.route(dsn, tmp_path / "out", options=options or {"threads": 1, "passes": 25})
    return seen


def test_route_leaves_the_fanout_prepass_at_the_jars_default(tmp_path, monkeypatch):
    """SR-2117 measured the pre-pass OFF on 2.5.0: 37 open on the bench vs 15 ON
    (2.2.4: 18). The jar's null == ON is kept; neck-down is turned off."""
    seen = _captured_route(tmp_path, monkeypatch, "2.5.0")
    assert "fanout" not in (seen["cfg"].get("router") or {})
    assert "--router.automatic_neckdown=false" in seen["cmd"]


def test_route_fanout_can_be_turned_off(tmp_path, monkeypatch):
    seen = _captured_route(tmp_path, monkeypatch, "2.5.0", {"fanout": False})
    assert seen["cfg"]["router"]["fanout"]["enabled"] is False


def test_route_fanout_is_still_opt_in(tmp_path, monkeypatch):
    seen = _captured_route(tmp_path, monkeypatch, "2.5.0", {"fanout": True})
    assert seen["cfg"]["router"]["fanout"]["enabled"] is True


def test_route_writes_no_router_section_for_224(tmp_path, monkeypatch):
    seen = _captured_route(tmp_path, monkeypatch, "2.2.4")
    assert "router" not in seen["cfg"]
    assert "--router.automatic_neckdown=false" not in seen["cmd"]


def test_neck_width_reaches_250_and_never_224():
    a = _argv("2.5.0", neck_width_um=127.0)
    assert "--router.neck_width_um=127" in a and "--router.automatic_neckdown=false" in a
    assert not any("neck" in x for x in _argv("2.2.4", neck_width_um=127.0))
    assert not any("neck_width" in x for x in _argv("2.5.0"))


def test_board_min_track_reads_the_project(tmp_path):
    import json
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    assert fr.board_min_track_um(pcb) is None                      # no .kicad_pro
    pcb.with_suffix(".kicad_pro").write_text(json.dumps(
        {"board": {"design_settings": {"rules": {"min_track_width": 0.127}}}}))
    assert fr.board_min_track_um(pcb) == 127.0
    pcb.with_suffix(".kicad_pro").write_text(json.dumps(
        {"board": {"design_settings": {"rules": {"min_track_width": 0}}}}))
    assert fr.board_min_track_um(pcb) is None
