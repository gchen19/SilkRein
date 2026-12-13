"""SR-2654 — what a SPICE deck reads, writes and runs stays inside
``KICAD_MCP_WORKSPACE_ROOT``.

``directives`` are text, so SR-2605's argument table never saw
``.include /etc/hosts``; nor a ``.cir`` that ``.include``\\ s a sibling of the
root, a schematic ``Sim.Library`` field, or a ``.control`` block's ``shell``.
:func:`kicad_mcp.spice_deck_guard.check_deck` scans the finished deck inside
``SpiceBackend.run``. These drive it through the MCP seam
(``server.mcp._tool_manager.call_tool``) as well as directly.
"""
from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

import pytest

import kicad_mcp.server as server
from kicad_mcp import workspace
from kicad_mcp.simulation import SpiceBackend
from kicad_mcp.spice_deck_guard import SpiceDeckRefused, check_deck

requires_ngspice = pytest.mark.skipif(
    not SpiceBackend().available()["available"], reason="ngspice not on PATH")
requires_kicad_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

DIVIDER = "* divider\nV1 vin 0 DC 10\nR1 vin vout 1k\nR2 vout 0 1k\n.end\n"
OP = {"kind": "op"}


def _call(name, args):
    return asyncio.run(server.mcp._tool_manager.call_tool(name, args))


@pytest.fixture
def ws(tmp_path, monkeypatch):
    """``(root, outside)``: a workspace root with a divider netlist in it, and
    a sibling directory holding a library that loads 1k onto ``vout``."""
    root, outside = tmp_path / "ws", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "div.cir").write_text(DIVIDER)
    (outside / "secret.lib").write_text("* outside\nRLEAK vout 0 1k\n")
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
    return root, outside


def _refused(res, needle):
    assert res["ok"] is False, res
    assert res["error_type"] == "input", res
    assert res["error"] == "SpiceDeckRefused", res
    assert needle in res["reason"], res["reason"]
    return res["reason"]


# --- through the MCP seam ---------------------------------------------------

def test_issue_acceptance_etc_hosts_is_refused(ws):
    root, _ = ws
    res = _call("spice_simulate", {"source": str(root / "div.cir"),
                                   "analysis": OP,
                                   "directives": [".include /etc/hosts"]})
    reason = _refused(res, "'.include /etc/hosts'")
    assert "escapes" in reason and "sim.cir:" in reason


@pytest.mark.parametrize("card", [
    ".include {o}", ".inc {o}", ".lib {o} typ", '.include "{o}"',
    ".include ../../outside/secret.lib",           # relative to .spice_tmp/
])
def test_every_include_spelling_is_refused(ws, card):
    root, outside = ws
    line = card.format(o=outside / "secret.lib")
    res = _call("spice_simulate", {"source": str(root / "div.cir"),
                                   "analysis": OP, "probes": ["vout"],
                                   "directives": [line]})
    reason = _refused(res, "secret.lib")
    assert f"card '{line.split()[0]} " in reason   # names the card


def test_netlist_source_include_is_refused(ws):
    """The ``.cir`` itself names the outside file — no directive at all."""
    root, outside = ws
    (root / "nested.cir").write_text(
        DIVIDER.replace(".end", f".include {outside / 'secret.lib'}\n.end"))
    res = _call("spice_simulate", {"source": str(root / "nested.cir"),
                                   "analysis": OP, "probes": ["vout"]})
    _refused(res, "secret.lib")


def test_in_root_library_cannot_launder_an_outside_one(ws):
    root, outside = ws
    (root / "inner.lib").write_text(f".include {outside / 'secret.lib'}\n")
    res = _call("spice_simulate", {"source": str(root / "div.cir"),
                                   "analysis": OP, "probes": ["vout"],
                                   "directives": [f".include {root / 'inner.lib'}"]})
    reason = _refused(res, "secret.lib")
    assert "inner.lib:1" in reason


def test_control_shell_is_refused_and_does_not_run(ws):
    root, outside = ws
    marker = outside / "pwned"
    res = _call("spice_simulate", {
        "source": str(root / "div.cir"), "analysis": OP, "probes": ["vout"],
        "directives": [".control", f"shell touch {marker}", ".endc"]})
    _refused(res, "'shell touch")
    assert not marker.exists()


@pytest.mark.parametrize("tool,extra", [
    ("spice_sweep_parameter", {"parameter": {"kind": "component", "ref": "R1",
                                             "values": ["1k", "2k"]}}),
    ("spice_monte_carlo", {"measure": {"probe": "vout", "stat": "value"},
                           "runs": 2}),
    ("spice_worst_case", {"measure": {"probe": "vout", "stat": "value"}}),
])
def test_refusal_is_top_level_on_the_multi_run_tools(ws, tool, extra):
    """These tools turn a per-run exception into a soft failure; the refusal
    must not be one of those — it refuses the request."""
    root, outside = ws
    res = _call(tool, {"source": str(root / "div.cir"), "analysis": OP,
                       "probes": ["vout"], **extra,
                       "directives": [f".include {outside / 'secret.lib'}"]})
    _refused(res, "secret.lib")


@requires_ngspice
def test_in_root_include_and_kicad_builtin_models_still_run(ws):
    root, _ = ws
    (root / "load.lib").write_text("RLOAD vout 0 1k\n")
    res = _call("spice_simulate", {"source": str(root / "div.cir"),
                                   "analysis": OP, "probes": ["vout"],
                                   "directives": [".include ../load.lib"]})
    assert res["ok"], res
    assert res["data"]["vout"] == pytest.approx(10 / 3, rel=1e-4)


@requires_ngspice
def test_no_root_is_unchanged(tmp_path, monkeypatch):
    """Unset, the outside include is read exactly as before (vout drops to
    10/3 V with the leaked 1k in parallel)."""
    monkeypatch.delenv(workspace.ENV_VAR, raising=False)
    (tmp_path / "div.cir").write_text(DIVIDER)
    lib = tmp_path / "elsewhere" / "secret.lib"
    lib.parent.mkdir()
    lib.write_text("RLEAK vout 0 1k\n")
    res = _call("spice_simulate", {"source": str(tmp_path / "div.cir"),
                                   "analysis": OP, "probes": ["vout"],
                                   "directives": [f".include {lib}"]})
    assert res["ok"], res
    assert res["data"]["vout"] == pytest.approx(10 / 3, rel=1e-4)


@requires_kicad_cli
def test_schematic_sim_library_field_outside_root_is_refused(ws):
    """A schematic's ``Sim.Library`` becomes kicad-cli's ``.include``."""
    from kicad_mcp.authoring import build_project
    root, outside = ws
    (outside / "diodes.lib").write_text(".model Dgen D(IS=1e-14)\n")
    spec = {
        "parts": [{"ref": "D1", "value": "Dgen", "footprint": "0402",
                   "symbol": "Device:D",
                   "spice": {"name": "Dgen",
                             "library": str(outside / "diodes.lib")}}],
        "nets": [{"name": "A", "nodes": [["D1", "1"]]},
                 {"name": "GND", "nodes": [["D1", "2"]]}],
    }
    built = build_project(spec, root / "proj", project_name="simlib")
    res = _call("spice_simulate", {"source": built["files"]["sch"],
                                   "analysis": OP})
    _refused(res, "diodes.lib")


# --- the scanner directly ---------------------------------------------------

def _deck(tmp_path, body: str) -> Path:
    p = tmp_path / "ws" / "deck.cir"
    p.parent.mkdir(exist_ok=True)
    p.write_text("* t\n" + body + "\n.end\n")
    return p


def test_without_a_root_reads_are_not_confined(tmp_path, monkeypatch):
    """SR-2736 split: reads are confined under a root only; writes into the
    deck's own (run) directory are fine either way (SR-2744)."""
    monkeypatch.delenv(workspace.ENV_VAR, raising=False)
    check_deck(tmp_path / "does_not_exist.cir")
    run = tmp_path / "ws"
    check_deck(_deck(tmp_path, ".include /etc/hosts\n"
                     ".model fs filesource (file=\"/etc/hosts\")\n"
                     f".control\nop\nwrdata {run}/x.dat v(1)\n"
                     f"print all > {run}/x.txt\nforeach v 1 2\necho $v\nend\n"
                     f"set rawfile = {run}/r.raw\nwrite\nprint all < /etc/hosts\n"
                     ".endc"))


@pytest.mark.parametrize("body,needle", [
    (".control\nsource /etc/hosts\n.endc", "'source /etc/hosts'"),
    (".control\npre_osdi /tmp/x.osdi\n.endc", "pre_osdi"),
    (".control\ncodemodel /tmp/x.cm\n.endc", "codemodel"),
    (".control\ncd /\n.endc", "'cd /'"),
    (".control\nset sourcepath = ( /etc )\n.endc", "sourcepath"),
    (".control\necho `shell id`\n.endc", "backquote"),
    (".control\nop ; shell id\n.endc", "'shell id'"),
    (".control\nwrdata /tmp/evil.dat v(1)\n.endc", "/tmp/evil.dat"),
    (".control\nprint all > /tmp/evil.txt\n.endc", "/tmp/evil.txt"),
    (".control\nprint all >/tmp/evil.txt\n.endc", "/tmp/evil.txt"),
    (".control\nwrdata $HOME/x v(1)\n.endc", "variable"),
    (".osdi /tmp/x.osdi", "'.osdi /tmp/x.osdi'"),
    (".model fs filesource (file=\"/etc/hosts\")", "/etc/hosts"),
    (".model ds d_source (input_file=/etc/hosts)", "/etc/hosts"),
    ("*ng_script\nshell id", "'shell id'"),
])
def test_scanner_refuses(tmp_path, monkeypatch, body, needle):
    monkeypatch.setenv(workspace.ENV_VAR, str(tmp_path / "ws"))
    deck = _deck(tmp_path, body)
    if body.startswith("*ng_script"):
        deck.write_text(body + "\n")
    with pytest.raises(SpiceDeckRefused, match=None) as ei:
        check_deck(deck)
    assert needle in str(ei.value), str(ei.value)


def test_scanner_accepts_the_servers_own_control_block(tmp_path, monkeypatch):
    monkeypatch.setenv(workspace.ENV_VAR, str(tmp_path / "ws"))
    deck = _deck(tmp_path, "")
    out = deck.parent / "out.dat"
    deck.write_text(f"* t\nR1 1 0 1k\n.control\nset filetype=ascii\n"
                    f"set wr_vecnames\nop\nprint all > {deck.parent / 'op.txt'}\n"
                    f"tran 1n 1u 0\nwrdata {out} v(1)\nfourier 1k v(1)\n"
                    f"setplot noise1\nquit\n.endc\n.end\n")
    check_deck(deck)


def test_scanner_reads_a_section_header_inside_a_library(tmp_path, monkeypatch):
    """``.lib typ`` inside an included library opens a section; it is not a
    path (and ``.endl`` is not a card)."""
    root = tmp_path / "ws"
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
    deck = _deck(tmp_path, ".lib models.lib typ")
    (root / "models.lib").write_text(".lib typ\nR9 1 0 1k\n.endl typ\n")
    check_deck(deck)


# --- SR-2736: running a program or loading code is refused with NO root -----

@pytest.fixture
def no_root(tmp_path, monkeypatch):
    monkeypatch.delenv(workspace.ENV_VAR, raising=False)
    (tmp_path / "div.cir").write_text(DIVIDER)
    return tmp_path


def test_2736_issue_acceptance_shell_refused_without_a_root(no_root):
    """Before SR-2736 this created the marker on the live server (no root)."""
    marker = no_root / "pwned"
    res = _call("spice_simulate", {
        "source": str(no_root / "div.cir"), "analysis": OP, "probes": ["vout"],
        "directives": [".control", f"shell touch {marker}", ".endc"]})
    reason = _refused(res, "'shell touch")
    assert "refused always" in reason and "sim.cir:" in reason
    assert not marker.exists()


@pytest.mark.parametrize("cmd,needle", [
    ("shell id", "'shell'"),
    ("SHELL id", "'shell'"),
    ('"shell" id', "'shell'"),
    ("op ; shell id", "'shell id'"),
    ("cd /", "'cd'"),
    ("load /tmp/x.raw", "'load'"),
    ("snload /tmp/x.snap", "'snload'"),
    ("alias s shell", "'alias'"),
    ("edit", "'edit'"),
    ("gnuplot /tmp/g v(1)", "'gnuplot'"),
    ("hardcopy /tmp/h v(1)", "'hardcopy'"),
    ("aspice x.cir", "'aspice'"),
    ("rspice x.cir", "'rspice'"),
    ("source /etc/hosts", "'source'"),
    ("pre_source /etc/hosts", "'source'"),
    ("mc_source", "'mc_source'"),
    ("circbyline .osdi /tmp/x.osdi", "'circbyline'"),
    ("echo `shell id`", "backquote"),
    ("$cmd touch x", "plain command name"),
    ("^op^shell", "plain command name"),
    ("!!", "plain command name"),
    ("sh{ell} id", "plain command name"),
    ("\\shell id", "plain command name"),
    ("set sourcepath = ( /etc )", "include search path"),
    ("setcs inputdir = /etc", "include search path"),
    ("codemodel /tmp/x.cm", "loads code"),
    ("pre_codemodel /tmp/x.cm", "loads code"),
    ("osdi /tmp/x.osdi", "loads code"),
    ("pre_osdi /tmp/x.osdi", "loads code"),
])
def test_2736_scanner_refuses_without_a_root(no_root, cmd, needle):
    deck = _deck(no_root, f".control\n{cmd}\n.endc")
    with pytest.raises(SpiceDeckRefused) as ei:
        check_deck(deck)
    assert needle in str(ei.value) and "refused always" in str(ei.value), \
        str(ei.value)
    assert "deck.cir:3" in str(ei.value)


def test_2736_osdi_card_and_ng_script_refused_without_a_root(no_root):
    with pytest.raises(SpiceDeckRefused, match="loads code"):
        check_deck(_deck(no_root, ".osdi /tmp/x.osdi"))
    script = no_root / "s.sp"
    script.write_text("*ng_script\nshell id\n")
    with pytest.raises(SpiceDeckRefused, match="'shell'"):
        check_deck(script)


def test_2736_included_file_cannot_hide_a_shell(no_root):
    """Without a root the include is not confined, but it is still scanned."""
    lib = no_root / "elsewhere" / "evil.lib"
    lib.parent.mkdir()
    lib.write_text("RX 1 0 1k\n.control\nshell id\n.endc\n")
    with pytest.raises(SpiceDeckRefused, match=r"evil\.lib:3"):
        check_deck(_deck(no_root, f".include {lib}"))


def test_2736_code_from_the_vendor_cache_is_allowed(no_root, monkeypatch):
    from kicad_mcp import spice_deck_guard
    cache = no_root / "cache"
    cache.mkdir()
    (cache / "m.osdi").write_bytes(b"\0")
    monkeypatch.setattr(spice_deck_guard, "_code_roots", lambda: [cache.resolve()])
    check_deck(_deck(no_root, f".osdi {cache / 'm.osdi'}\n"
                     f".control\npre_osdi {cache / 'm.osdi'}\n.endc"))


def test_2736_code_from_the_workspace_root_is_refused(ws):
    """The root is a READ root, not a CODE root: a client writes files there."""
    root, _ = ws
    (root / "m.osdi").write_bytes(b"\0")
    with pytest.raises(SpiceDeckRefused, match="loads code"):
        check_deck(_deck(root.parent, ".osdi m.osdi"))


@requires_ngspice
@pytest.mark.parametrize("tool,extra", [
    ("spice_simulate", {}),
    ("spice_sweep_parameter", {"parameter": {"kind": "component", "ref": "R1",
                                             "values": ["1k", "2k"]}}),
    ("spice_monte_carlo", {"measure": {"probe": "vout", "stat": "value"},
                           "runs": 2}),
    ("spice_worst_case", {"measure": {"probe": "vout", "stat": "value"}}),
])
def test_2736_legit_runs_unchanged_without_a_root(no_root, tool, extra):
    res = _call(tool, {"source": str(no_root / "div.cir"), "analysis": OP,
                       "probes": ["vout"], **extra})
    assert res["ok"], res


# --- SR-2744: with NO root a deck writes only inside its run directory -------

def test_2744_issue_acceptance_echo_outside_refused_without_a_root(no_root):
    """Before SR-2744 ``echo x > <outside>`` created the file (no root)."""
    outside = no_root / "outside"
    outside.mkdir()
    for spelling in ("echo x > {m}", "echo x >{m}", "print all>{m}",
                     "echo x >> {m}", "wrdata {m} v(vout)"):
        marker = outside / "marker"
        res = _call("spice_simulate", {
            "source": str(no_root / "div.cir"), "analysis": OP,
            "probes": ["vout"],
            "directives": [".control", spelling.format(m=marker), ".endc"]})
        reason = _refused(res, "outside the run directory")
        assert "refused always" in reason and "sim.cir:" in reason
        assert not marker.exists(), spelling


@pytest.mark.parametrize("cmd,needle", [
    ("echo x > ~/.profile", "outside the run directory"),
    ("echo x > ../escape.txt", "outside the run directory"),
    ("echo x > {run}/../escape.txt", "outside the run directory"),
    ("echo x > /tmp/kicad_mcp_2744_x", "outside the run directory"),
    ('echo x > "/tmp/a b"', "outside the run directory"),
    ("print all >& /tmp/x", "outside the run directory"),
    ("write /tmp/x.raw v(1)", "outside the run directory"),
    ("write", "rawspice.raw"),                 # default name, process cwd
    ("wrs2p", "s-param.s2p"),
    ("snsave /tmp/x.snap", "outside the run directory"),
    ("set rawfile = /tmp/x.raw", "outside the run directory"),
    ("set outputfile=/tmp/x", "outside the run directory"),
    ("echo x > {run}/link/pwned", "outside the run directory"),  # symlink
    ("echo x > $HOME/x", "variable or glob"),
    ("echo x > {run}/*", "variable or glob"),
    ("op ; echo x > /tmp/x", "outside the run directory"),
])
def test_2744_scanner_refuses_writes_without_a_root(no_root, monkeypatch,
                                                    cmd, needle):
    run = no_root / "ws"
    run.mkdir(exist_ok=True)
    (run / "link").symlink_to(no_root, target_is_directory=True)
    monkeypatch.chdir(no_root)               # the server's cwd: not the run dir
    deck = _deck(no_root, f".control\n{cmd.format(run=run)}\n.endc")
    with pytest.raises(SpiceDeckRefused) as ei:
        check_deck(deck)
    msg = str(ei.value)
    assert needle in msg and "refused always:" in msg, msg
    assert "deck.cir:3" in msg


def test_2744_relative_write_resolves_against_the_process_cwd(no_root,
                                                             monkeypatch):
    """ngspice opens a relative path against its cwd (the server's), not the
    deck's directory — so the same spelling is fine only when they agree."""
    run = no_root / "ws"
    deck = _deck(no_root, ".control\nop\nwrdata out.dat v(1)\n.endc")
    monkeypatch.chdir(no_root)
    with pytest.raises(SpiceDeckRefused, match="outside the run directory"):
        check_deck(deck)
    monkeypatch.chdir(run)
    check_deck(deck)


def test_2744_included_file_cannot_hide_a_write(no_root):
    lib = no_root / "elsewhere" / "evil.lib"
    lib.parent.mkdir()
    lib.write_text(".control\necho x > /tmp/kicad_mcp_2744_y\n.endc\n")
    with pytest.raises(SpiceDeckRefused, match=r"evil\.lib:2"):
        check_deck(_deck(no_root, f".include {lib}"))


@pytest.mark.parametrize("rooted", [False, True])
def test_2744_no_write_into_a_code_root(tmp_path, monkeypatch, rooted):
    """The vendor cache / stock dirs are where code may be LOADED from, so
    nothing may be written there — even when the run dir or root covers it."""
    from kicad_mcp import spice_deck_guard
    run = tmp_path / "ws"
    cache = run / "cache"
    cache.mkdir(parents=True)
    monkeypatch.setattr(spice_deck_guard, "_code_roots",
                        lambda: [cache.resolve()])
    if rooted:
        monkeypatch.setenv(workspace.ENV_VAR, str(tmp_path))
    else:
        monkeypatch.delenv(workspace.ENV_VAR, raising=False)
    deck = _deck(tmp_path, f".control\necho x > {cache}/m.osdi\n.endc")
    with pytest.raises(SpiceDeckRefused, match="SPICE code is loaded from"):
        check_deck(deck)


def test_2744_under_a_root_writes_still_reach_the_root(ws):
    root, outside = ws
    deck = _deck(root.parent, f".control\nop\nprint all > {root}/a.txt\n.endc")
    check_deck(deck)
    deck = _deck(root.parent, f".control\nop\nprint all > {outside}/a.txt\n.endc")
    with pytest.raises(SpiceDeckRefused, match="outside the run directory"):
        check_deck(deck)
