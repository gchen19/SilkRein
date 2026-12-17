"""#292 -- a via Freerouting places on a net carries that net class's padstack.

Freerouting 2.5's SMD fanout stage has ``router.fanout.fallback_to_board_vias``
(``true`` in the jar's defaults): ``RoutingBoard.fanout`` appends the vias of the
board's first via rule -- the structure-level ``(via ...)`` list, in the default
clearance class -- to the via rule of the pin's net class. A class that says
``(use_via "Via[0-1]_800:400_um")`` could therefore be fanned out through
``Via[0-1]_600:300_um``. ``pcbnew.ImportSpecctraSES`` sizes a via from the
padstack and drills it from the net class, so rs485_node shipped a ``+5V`` via of
0.645 mm copper on a 0.4 mm drill: a 0.1225 mm annulus against a 0.13 mm minimum.

The router-free tests pin the invocation; the ``freerouting`` one routes the
board's own DSN and reads the ``.ses``.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp.autorouter import fr_api, fr_pass_cap
from kicad_mcp.autorouter import freerouting as fr

FLAG = "--router.fanout.fallback_to_board_vias=false"
FIXTURE = Path(__file__).parent / "fixtures" / "fanout_class_via_292" / "rs485_node.dsn"


def _argv(version: str, **opts) -> list[str]:
    return fr.freerouting_cli_args(version, Path("b.dsn"), Path("b.ses"), Path("cfg"), opts)


# --------------------------------------------------------------------------
# the invocation
# --------------------------------------------------------------------------

def test_250_is_told_not_to_fall_back_to_the_board_vias():
    assert FLAG in _argv("2.5.0")


def test_the_flag_is_part_of_the_default_route_with_every_other_option():
    a = _argv("2.5.0", threads=1, passes=25, neck_width_um=127, job_timeout_s=600)
    assert a.count(FLAG) == 1
    # the flags it joins are still there
    assert "--router.automatic_neckdown=false" in a
    assert "--router.neck_width_um=127" in a
    assert "--router.optimizer.max_threads=1" in a


@pytest.mark.parametrize("version", ["2.2.4", "2.4.1", "unknown"])
def test_older_jars_keep_their_measured_argv(version):
    """The setting was read in 2.5.0's source and measured on 2.5.0 only."""
    assert not any("fallback_to_board_vias" in x for x in _argv(version))


def test_the_jar_default_is_one_option_away():
    """A control arm needs the old behaviour without editing the product."""
    a = _argv("2.5.0", fanout_fallback_to_board_vias=True)
    assert not any("fallback_to_board_vias" in x for x in a)


def test_a_caller_extra_still_goes_last():
    a = _argv("2.5.0", extra=["--router.fanout.enabled=false"])
    assert a[-1] == "--router.fanout.enabled=false" and FLAG in a


def test_the_api_server_gets_the_flag_too():
    """SR-2746's server is launched with the CLI's flags minus ``-de``/``-do``."""
    assert FLAG in fr_api.server_args(_argv("2.5.0"), 12345)


def test_a_pass_cap_learned_without_the_flag_does_not_cap_a_run_with_it(tmp_path, monkeypatch):
    """The memo is keyed on the DSN, the jar and the routing options. The flag
    changes the route under the same three, so ``route`` puts it in the options."""
    dsn = tmp_path / "b.dsn"
    dsn.write_text("(pcb b.dsn\n)\n")
    seen: list[dict] = []
    be = fr.FreeroutingJarBackend.__new__(fr.FreeroutingJarBackend)
    be.version = "2.5.0"
    monkeypatch.setattr(fr.FreeroutingJarBackend, "available", lambda self: (True, ""))
    monkeypatch.setattr(
        fr.FreeroutingJarBackend, "_route_jar",
        lambda self, d, o, options, t: seen.append(options) or fr.AutorouterResult(
            ok=True, backend="freerouting-jar", log=""))
    monkeypatch.setenv(fr_pass_cap.ENV, str(tmp_path / "memo.json"))
    be.route(dsn, tmp_path, {"threads": 1})
    be.route(dsn, tmp_path, {"threads": 1, "fanout_fallback_to_board_vias": True})
    assert [o["fanout_fallback_to_board_vias"] for o in seen] == [False, True]
    before = fr_pass_cap.job_key(dsn, "2.5.0", {"threads": 1})
    assert fr_pass_cap.job_key(dsn, "2.5.0", seen[0]) != before
    assert fr_pass_cap.job_key(dsn, "2.5.0", seen[0]) != fr_pass_cap.job_key(
        dsn, "2.5.0", seen[1])


# --------------------------------------------------------------------------
# the fixture: a board with two via classes
# --------------------------------------------------------------------------

def class_vias(dsn: str) -> dict[str, str]:
    """``{net: padstack}`` from each DSN class's ``(use_via ...)``, wherever it
    sits in the class's ``(circuit ...)`` (a 4-layer export puts ``use_layer``
    first). Net names may be quoted and may then hold parentheses."""
    out: dict[str, str] = {}
    pat = r'\(class\s+((?:"[^"]*"|[^()"])*)\(circuit((?:\s*\([^()]*\))*)'
    for m in re.finditer(pat, dsn):
        via = re.search(r'\(use_via\s+"?([^")]+)"?\)', m.group(2))
        if via:
            names = re.findall(r'"[^"]*"|\S+', m.group(1))[1:]
            out.update({n.strip('"'): via.group(1) for n in names})
    return out


def foreign_vias(dsn: str, ses: str) -> list[tuple[str, str, str]]:
    """``(net, placed padstack, class padstack)`` for every via in the session
    that is not the one its net's class names."""
    want = class_vias(dsn)
    bad = []
    for m in re.finditer(r"\(net\s+(\"[^\"]*\"|\S+)(.*?)(?=\n\s*\(net\s|\Z)", ses, re.DOTALL):
        net = m.group(1).strip('"')
        bad += [(net, v, want[net]) for v in re.findall(r'\(via\s+"?([^"\s)]+)"?', m.group(2))
                if net in want and v != want[net]]
    return bad


def test_the_fixture_has_two_via_classes():
    dsn = FIXTURE.read_text()
    want = class_vias(dsn)
    assert want["+5V"] == "Via[0-1]_800:400_um"
    assert want["GND"] == want["RS485_DE"] == "Via[0-1]_600:300_um"
    # both are on the structure-level list the fallback draws from
    assert re.search(r'\(via "Via\[0-1\]_600:300_um" "Via\[0-1\]_800:400_um"\)', dsn)


def test_the_reader_takes_use_via_from_its_own_class():
    """A class whose circuit starts with ``use_layer`` must not borrow the next
    class's via."""
    dsn = ('(class kicad_default A "unconnected-(U1-Pad1)"\n  (circuit\n'
           '    (use_layer F.Cu B.Cu)\n    (use_via "Via[0-3]_600:300_um")\n  )\n'
           '  (rule\n    (width 200)\n  )\n)\n'
           '(class DiffPair_USB USB_DP USB_DM\n  (circuit\n'
           '    (use_layer F.Cu B.Cu)\n    (use_via "Via[0-3]_560:300_um")\n  )\n)\n'
           '(class Bare X\n  (rule\n    (width 200)\n  )\n)\n')
    assert class_vias(dsn) == {
        "A": "Via[0-3]_600:300_um", "unconnected-(U1-Pad1)": "Via[0-3]_600:300_um",
        "USB_DP": "Via[0-3]_560:300_um", "USB_DM": "Via[0-3]_560:300_um"}


def test_the_reader_names_a_default_via_on_a_class_net():
    dsn = FIXTURE.read_text()
    ses = ('(session s\n  (routes\n    (network_out\n'
           '      (net +5V\n        (via "Via[0-1]_800:400_um" 1 2\n        )\n'
           '        (via "Via[0-1]_600:300_um" 3 4\n        )\n      )\n'
           '      (net GND\n        (via "Via[0-1]_600:300_um" 5 6\n        )\n      )\n'
           '    )\n  )\n)\n')
    assert foreign_vias(dsn, ses) == [
        ("+5V", "Via[0-1]_600:300_um", "Via[0-1]_800:400_um")]


def _route(tmp_path: Path, **options) -> str:
    be = fr.FreeroutingJarBackend()
    ok, why = be.available()
    if not ok:
        pytest.skip(why)
    if fr._jar_version_tuple(be.version) < (2, 5):
        pytest.skip(f"the fanout fallback setting is 2.5+, this jar is {be.version}")
    dsn = tmp_path / "rs485_node.dsn"
    shutil.copy(FIXTURE, dsn)
    with fr_pass_cap.pinned():
        res = be.route(dsn, tmp_path, {"neck_width_um": 127, **ROUTE_OPTIONS, **options},
                       timeout_s=900)
    assert res.ok, res.reason
    return res.ses_path.read_text()


#: The optimiser is most of this board's wall time and places no fanout via.
ROUTE_OPTIONS = {"extra": ["--router.optimizer.enabled=false"]}


@pytest.mark.freerouting
def test_every_routed_via_is_its_class_via(tmp_path):
    """Fails on the jar's default: ``+5V`` gets a ``Via[0-1]_600:300_um``."""
    ses = _route(tmp_path)
    assert "(via " in ses
    assert foreign_vias(FIXTURE.read_text(), ses) == []
    assert "Via[0-1]_800:400_um" in re.search(
        r"\(net \+5V(.*?)(?=\n\s*\(net\s|\Z)", ses, re.DOTALL).group(1)
