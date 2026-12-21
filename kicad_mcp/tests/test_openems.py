"""Phase 7c — openEMS backend + KiCad→CSXCAD exporter tests.

The geometry assertions need the CSXCAD bindings, so they skip cleanly where
openEMS isn't installed (CI, a fresh machine). Where the bindings are present
they run for real — building a ContinuousStructure from the shipped 50 Ω
microstrip validation board and checking the z-stack / materials / extent match
the board's stackup + copper.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.openems import OpenEMSBackend, export_to_csxcad
from tests._fdtd_gate_health import assert_run_healthy
from tests.conftest import requires_openems_bindings

REPO = Path(__file__).resolve().parents[2]
MICROSTRIP = REPO / "kicad_mcp" / "examples" / "phase_7c_openems" / "microstrip_50ohm.kicad_pcb"

#: SR-1177 — the shared bindings gate. This was a module-local
#: ``pytest.mark.skipif(not <bindings>, …)``, and a ``skipif`` can only ever
#: *skip*: on a runner that is supposed to carry CSXCAD these tests vanished
#: silently and the lane read green. Absence is now a hard FAILURE under
#: ``KICAD_MCP_OPENEMS_REQUIRED=1`` (SR-1112's convention).
requires_openems = requires_openems_bindings


# --- backend discovery (no bindings needed) --------------------------------


def test_backend_available_shape():
    """available() is always a structured dict, never raises."""
    info = OpenEMSBackend().available()
    assert isinstance(info, dict) and "available" in info
    if info["available"]:
        assert "solver_binary" in info        # may be None, key present
    else:
        assert "reason" in info and "update_openEMS" in info["reason"]


def test_backend_solver_hint_resolution(tmp_path):
    fake = tmp_path / "openEMS"
    fake.write_text("#!/bin/sh\n")
    assert OpenEMSBackend(solver_hint=str(fake)).resolve_solver() == str(fake)


# --- exporter geometry (needs CSXCAD) --------------------------------------


@requires_openems
def test_export_microstrip_geometry():
    assert MICROSTRIP.is_file(), "run examples/phase_7c_openems/make_microstrip.py"
    m = export_to_csxcad(MICROSTRIP)

    # z-stack from the board's stackup (bottom-up, z=0 at B.Cu):
    #   B.Cu 0.035 | dielectric 0.2 | F.Cu 0.035  → total 0.27 mm
    assert set(m.layer_z_mm) == {"F.Cu", "B.Cu"}
    assert m.layer_z_mm["B.Cu"] == pytest.approx((0.0, 0.035))
    assert m.layer_z_mm["F.Cu"] == pytest.approx((0.235, 0.27))
    assert m.total_height_mm == pytest.approx(0.27)

    # one dielectric gap, εr 4.4, filling the 0.2 mm between the planes
    assert len(m.dielectrics) == 1
    eps, zb, zt = m.dielectrics[0]
    assert eps == pytest.approx(4.4)
    assert (zb, zt) == pytest.approx((0.035, 0.235))

    # per-net metals; the board's copper extent
    assert m.net_metals == {"RF": "metal_RF", "GND": "metal_GND"}
    assert m.board_bbox_mm == pytest.approx((0.0, 0.0, 50.0, 10.0))

    # one trace (RF), one ground pour (GND), one substrate box, no vias
    s = m.summary
    assert s["traces"] == 1 and s["pour_polys"] == 1
    assert s["substrate_boxes"] == 1 and s["vias"] == 0 and s["metals"] == 2
    assert not m.warnings

    # CSX carries them: 2 metals + 1 substrate = 3 properties / 3 primitives
    assert m.csx.GetQtyProperties() == 3
    assert m.csx.GetQtyPrimitives() == 3


@requires_openems
def test_export_no_stackup_falls_back(tmp_path):
    """A board with no (stackup) still exports via a default 2-layer model,
    with a warning. SR-2554: that model is the emitter's default stack (1.53 mm
    FR4 εr 4.5) every other tool assumes, not a 0.2 mm εr 4.4 guess."""
    pcb = tmp_path / "bare.kicad_pcb"
    pcb.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))\n'
        '\t(paper "A4")\n'
        '\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))\n'
        '\t(net 0 "") (net 1 "SIG") (net 2 "GND")\n'
        '\t(segment (start 1 1) (end 11 1) (width 0.3) (layer "F.Cu") (net 1) '
        '(uuid "00000000-0000-0000-0000-000000000001"))\n'
        '\t(zone (net 2) (net_name "GND") (layer "B.Cu") '
        '(uuid "00000000-0000-0000-0000-000000000002")\n'
        '\t\t(polygon (pts (xy 0 0) (xy 12 0) (xy 12 5) (xy 0 5))))\n)\n'
    )
    m = export_to_csxcad(pcb)
    assert any("stackup" in w for w in m.warnings)
    assert set(m.layer_z_mm) == {"F.Cu", "B.Cu"}
    assert m.layer_z_mm["B.Cu"][0] == 0.0          # bottom reference at z=0
    assert m.layer_z_mm["F.Cu"][0] > m.layer_z_mm["B.Cu"][1]   # signal above
    assert m.dielectrics[0][0] == pytest.approx(4.5)   # assumed-default εr
    _eps, z0, z1 = m.dielectrics[0]
    assert z1 - z0 == pytest.approx(1.53)
    assert m.summary["stackup_source"] == "assumed_default"
    assert m.net_metals == {"SIG": "metal_SIG", "GND": "metal_GND"}


@requires_openems
def test_export_empty_board_raises(tmp_path):
    pcb = tmp_path / "empty.kicad_pcb"
    pcb.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))\n'
        '\t(paper "A4")\n'
        '\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))\n'
        '\t(net 0 "")\n)\n'
    )
    with pytest.raises(RuntimeError):
        export_to_csxcad(pcb)


# --- full-wave FDTD validation (slow: runs the solver, ~10 s) --------------


@pytest.mark.openems
@requires_openems
def test_microstrip_fdtd_recovers_z0():
    """The 7c validation milestone: a full-wave FDTD run on the 50 Ω microstrip
    must recover Z0 + εeff + delay, cross-checking the closed-form
    analyze_impedance. Runs the openEMS engine (~10 s)."""
    from kicad_mcp.openems import simulate_microstrip
    r = simulate_microstrip(MICROSTRIP, f_max_hz=10e9, lambda_frac=50,
                            nr_timesteps=30000, end_criteria=1e-4, n_freq=401)
    assert r["ok"], r.get("error")
    assert_run_healthy(r)                       # #257: grade the run first
    # FDTD agrees with the IPC-2141 closed form to within a few percent.
    assert r["agreement"]["within_5pct"] is True
    assert 47.0 <= r["z0_ohm"] <= 53.0          # ~50 Ω line
    assert 3.0 <= r["eps_eff"] <= 3.6           # FR4 microstrip εeff
    assert 235.0 <= r["delay_ps"] <= 250.0      # ~242 ps over 40 mm
    assert r["s11_db_max"] < -15.0              # well-matched → low reflection


# --- MCP sub-server (openems.server) ---------------------------------------
# Registration + the degrade-gracefully path need no bindings; the geometry /
# FDTD tool paths need CSXCAD/openEMS and so carry @requires_openems.

def test_register_attaches_tools_to_fastmcp():
    """register(mcp) attaches the openEMS tools to a FastMCP server and returns
    their names — no bindings needed (registration is just decoration).

    SR-719: this used to assert against a hand-maintained ``EXPECTED_TOOLS``
    literal — the SECOND of two lists a tool author had to remember, and the one
    SR-583 missed while correctly updating the first. The list is gone; the test
    now asserts the PROPERTIES that actually matter and cannot go stale:

    * every returned name is genuinely attached to the server,
    * no duplicates (a double-registration is a real bug the literal caught),
    * the returned order matches the attach order (the surface is ordered),
    * everything registered here is namespaced ``openems_``.

    The "did you mean to add this tool?" signal is NOT lost — it moved to
    ``evals/tool_groups.json``, whose partition guard now runs as a ~1 s canary
    on every push (``report.py --check-tool-groups``). That list is the one
    worth keeping by hand, because a human classifies each tool into a coverage
    group; this one was pure restatement.
    """
    from mcp.server.fastmcp import FastMCP

    from kicad_mcp.openems import register

    mcp = FastMCP("test-openems")
    names = register(mcp)
    assert names, "register() attached no tools"
    assert len(names) == len(set(names)), \
        f"duplicate registrations: {sorted({n for n in names if names.count(n) > 1})}"
    registered = {t.name for t in mcp._tool_manager.list_tools()}
    assert set(names) <= registered, \
        f"returned but not attached: {sorted(set(names) - registered)}"
    assert all(n.startswith("openems_") for n in names), \
        f"un-namespaced: {[n for n in names if not n.startswith('openems_')]}"


def test_main_server_registers_openems_tools():
    """Importing the real server wires the openEMS tools onto its mcp instance —
    proves the register() call in server.py runs at import (no bindings needed).

    Derives the expected set from ``register()`` itself rather than a literal
    (SR-719): the claim under test is "the real server ran the same registration",
    which is exactly a comparison between the two surfaces — a hand-copied list
    only added a way for it to go stale.
    """
    from mcp.server.fastmcp import FastMCP

    from kicad_mcp.openems import register
    from kicad_mcp.server import mcp

    expected = set(register(FastMCP("probe-openems")))
    registered = {t.name for t in mcp._tool_manager.list_tools()}
    missing = expected - registered
    assert not missing, f"server.py did not register: {sorted(missing)}"


def test_status_tool_shape():
    """openems_status() mirrors the backend probe: always a dict with 'available',
    never raises — works with or without the engine installed."""
    from kicad_mcp.openems.server import openems_status
    info = openems_status()
    assert isinstance(info, dict) and "available" in info


def test_tools_degrade_gracefully_without_bindings(monkeypatch):
    """When the bindings are absent the run/export tools return a structured
    {ok: False, error} carrying the install hint — not an exception. Forced via
    monkeypatch so the guarantee holds even on a host that *does* have openEMS."""
    from kicad_mcp.openems import backend as backend_mod
    from kicad_mcp.openems.server import (
        openems_export_summary,
        openems_simulate,
        openems_simulate_microstrip,
        openems_simulate_net,
    )
    monkeypatch.setattr(
        backend_mod.OpenEMSBackend, "bindings_available", lambda self: False
    )
    ports = [{"at": [5.0, 5.0], "width_mm": 0.33, "axis": "y"}]
    for res in (
        openems_export_summary(str(MICROSTRIP)),
        openems_simulate_microstrip(str(MICROSTRIP)),
        openems_simulate(str(MICROSTRIP), ports),
        openems_simulate_net(str(MICROSTRIP), "RF"),
    ):
        assert res["ok"] is False
        assert "update_openEMS" in res["error"]


@requires_openems
def test_export_summary_tool_serializable():
    """openems_export_summary returns JSON-serializable geometry metadata that
    matches the microstrip board's stackup + copper (the no-solve sanity tool)."""
    import json

    from kicad_mcp.openems.server import openems_export_summary

    res = openems_export_summary(str(MICROSTRIP))
    assert res["ok"] is True
    json.dumps(res)        # must round-trip (no CSX object leaked in)
    assert res["summary"]["metals"] == 2
    assert res["summary"]["substrate_boxes"] == 1
    assert res["summary"]["traces"] == 1 and res["summary"]["pour_polys"] == 1
    assert res["net_metals"] == {"RF": "metal_RF", "GND": "metal_GND"}
    assert res["board_bbox_mm"] == pytest.approx([0.0, 0.0, 50.0, 10.0])
    assert res["total_height_mm"] == pytest.approx(0.27)


@pytest.mark.openems
@requires_openems
def test_simulate_microstrip_tool_recovers_z0():
    """The full-wave run reached through the MCP tool wrapper reproduces the
    validation result (Z0 ~50 Ω, within-5% agreement). Runs the engine (~5 s)."""
    from kicad_mcp.openems.server import openems_simulate_microstrip

    r = openems_simulate_microstrip(str(MICROSTRIP), f_max_hz=10e9,
                                    lambda_frac=50, nr_timesteps=30000,
                                    end_criteria=1e-4, n_freq=401)
    assert r["ok"], r.get("error")
    assert_run_healthy(r)                       # #257: grade the run first
    assert r["agreement"]["within_5pct"] is True
    assert 47.0 <= r["z0_ohm"] <= 53.0


# --- general N-port path (simulate_ports / openems_simulate) ---------------

MICROSTRIP_PORTS = [
    {"at": [5.0, 5.0], "width_mm": 0.33, "axis": "y"},
    {"at": [45.0, 5.0], "width_mm": 0.33, "axis": "y"},
]


@requires_openems
def test_simulate_ports_validates_inputs():
    """Fast guard checks (before any engine run): empty ports and an
    out-of-range driven_port return structured errors, not exceptions."""
    from kicad_mcp.openems import simulate_ports
    assert simulate_ports(MICROSTRIP, [])["ok"] is False
    bad = simulate_ports(MICROSTRIP, MICROSTRIP_PORTS, driven_port=9)
    assert bad["ok"] is False and "driven_port" in bad["error"]


@pytest.mark.openems
@requires_openems
def test_simulate_ports_reproduces_microstrip_through_line():
    """The 7c generalization milestone: the general lumped-port + general-mesh
    pipeline, driven through the openems_simulate tool, reproduces the known
    50 Ω microstrip — a matched through-line whose S21 phase encodes the 242 ps
    delay. Runs the engine (~15 s).

    Validation observables (robust to the lumped-port Z discontinuity):
      * |S21| ≈ 0 dB across the band  → lossless line passes power through,
      * S11 well matched (< −12 dB)   → ports see ~50 Ω,
      * S21 phase at 1 GHz ≈ −87°     → matches expected.json's 242 ps delay
        (−360·1e9·242.012e-12 = −87.12°).

    A ZERO-THICKNESS comparison (SR-3491). This rig is the board export, which
    draws the 35 um copper as a slab one mesh cell thick; the reference is the
    t = 0 closed form (eps_eff 3.29, 242.012 ps, −87.12°). The 35 um form is
    eps_eff 3.1596, 237.169 ps, −85.381°, 1.74° away in an 8° window, and the
    mesh (0.29 mm cells on the 0.33 mm trace, one cell in the copper) cannot
    tell the two apart: a pass here is not evidence for either form.
    """
    import json

    from kicad_mcp.openems.server import openems_simulate

    expected = json.loads((MICROSTRIP.parent / "expected.json").read_text())
    phase_1ghz = expected["known_answer"]["s21_phase_deg_at_1ghz"]   # −87.12, t = 0

    r = openems_simulate(str(MICROSTRIP), MICROSTRIP_PORTS, f_max_hz=10e9,
                         lambda_frac=40, nr_timesteps=30000, end_criteria=1e-4,
                         n_freq=401)
    assert r["ok"], r.get("error")
    assert_run_healthy(r)                       # #257: grade the run first
    assert r["n_ports"] == 2 and set(r["s_db"]) == {"S11", "S21"}

    f = r["freq_hz"]
    mid = [i for i, fi in enumerate(f) if 2e9 <= fi <= 8e9]
    assert max(r["s_db"]["S11"][i] for i in mid) < -12.0       # matched
    s21_mid = [r["s_db"]["S21"][i] for i in mid]
    assert -1.0 < (sum(s21_mid) / len(s21_mid)) <= 0.2          # |S21| ≈ 0 dB

    i1 = min(range(len(f)), key=lambda i: abs(f[i] - 1e9))
    assert abs(r["s_deg"]["S21"][i1] - phase_1ghz) < 8.0        # 242 ps delay (t = 0)
    assert 30.0 < r["z_in_ohm"]["re"] < 55.0                    # real, ~line Z


# --- port auto-placement (auto_ports / simulate_net) -----------------------


def test_auto_ports_finds_microstrip_trace_ends():
    """Pure geometry (no engine): auto_ports derives both open ends of the RF
    trace as ports — width/axis/layers from the segment. Runs in CI."""
    from kicad_mcp.openems import auto_ports
    ports = auto_ports(MICROSTRIP, "RF")
    assert len(ports) == 2
    ats = sorted(tuple(p["at"]) for p in ports)
    assert ats == [(5.0, 5.0), (45.0, 5.0)]
    for p in ports:
        assert p["width_mm"] == pytest.approx(0.33)
        assert p["axis"] == "y"                  # transverse to the x-running trace
        assert p["signal_layer"] == "F.Cu" and p["ref_layer"] == "B.Cu"
        assert p["z0"] == 50.0


def test_auto_ports_unknown_net_raises():
    from kicad_mcp.openems import auto_ports
    with pytest.raises(ValueError):
        auto_ports(MICROSTRIP, "NOPE")


@pytest.mark.openems
@requires_openems
def test_simulate_net_named_net_reproduces_through_line():
    """openems_simulate_net('RF') auto-places the two trace-end ports and
    reproduces the matched microstrip through-line — same answer as the
    hand-specified ports, with zero caller-supplied coordinates. (~15 s).

    A ZERO-THICKNESS comparison (SR-3491), like
    ``test_simulate_ports_reproduces_microstrip_through_line``: the solve
    draws the 35 um copper one cell thick, the reference is the t = 0 closed
    form (eps_eff 3.29, 242.012 ps, −87.12°), and the mesh cannot tell it from
    the 35 um form (3.1596, 237.169 ps, −85.381°)."""
    import json

    from kicad_mcp.openems.server import openems_simulate_net

    expected = json.loads((MICROSTRIP.parent / "expected.json").read_text())
    phase_1ghz = expected["known_answer"]["s21_phase_deg_at_1ghz"]   # −87.12, t = 0

    r = openems_simulate_net(str(MICROSTRIP), "RF", lambda_frac=40,
                             nr_timesteps=30000, n_freq=401)
    assert r["ok"], r.get("error")
    assert_run_healthy(r)                       # #257: grade the run first
    assert r["signal_net"] == "RF" and r["n_ports"] == 2
    assert len(r["auto_ports"]) == 2
    f = r["freq_hz"]
    mid = [i for i, fi in enumerate(f) if 2e9 <= fi <= 8e9]
    assert max(r["s_db"]["S11"][i] for i in mid) < -12.0
    i1 = min(range(len(f)), key=lambda i: abs(f[i] - 1e9))
    assert abs(r["s_deg"]["S21"][i1] - phase_1ghz) < 8.0


@pytest.mark.openems     # #284: it runs the engine twice (~30 s)
@requires_openems
def test_simulate_net_full_matrix_is_reciprocal():
    """full_matrix=True returns the full 2×2 S-matrix; a passive reciprocal net
    makes it symmetric (S21 ≈ S12, S11 ≈ S22). Runs the engine once per port
    (~30 s)."""
    from kicad_mcp.openems import simulate_net

    r = simulate_net(MICROSTRIP, "RF", full_matrix=True, lambda_frac=40,
                     nr_timesteps=30000, n_freq=401)
    assert r["ok"], r.get("error")
    assert_run_healthy(r)                       # #257: grade the run first
    assert set(r["s_db"]) == {"S11", "S21", "S12", "S22"}
    f = r["freq_hz"]
    mid = [i for i, fi in enumerate(f) if 2e9 <= fi <= 8e9]
    assert max(abs(r["s_db"]["S21"][i] - r["s_db"]["S12"][i]) for i in mid) < 1.0
    # S11 vs S22 in LINEAR magnitude, not dB: the line is matched, so both sit
    # near nulls where a 0.002 linear difference is 3.7 dB. The old 3 dB bar
    # held only because the sweep was strided to 60 points (SR-2197) and the
    # −60 dB null at 6.09 GHz fell between them. Measured on the full 401-
    # point grid: max linear |S11|−|S22| = 0.0017, |S11| up to 0.107.
    assert max(abs(10 ** (r["s_db"]["S11"][i] / 20) - 10 ** (r["s_db"]["S22"][i] / 20))
               for i in mid) < 0.01
