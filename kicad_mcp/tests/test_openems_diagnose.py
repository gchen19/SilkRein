"""Issue SR-301 — pre-solve rasterized-connectivity gate.

Tiers per the repo's openEMS conventions:

* **Default suite (no bindings):** the ``PEC_dump.vtp`` parser on a
  synthetic dump (pins the two-b64-chunk format knowledge), union-find,
  preflight wiring (abort-before-solve, stage mapping) via monkeypatch.
* **Bindings-gated (no timestepping):** the microstrip coupon through the
  full gate (~2 s), stitch-coverage census + loud-warning semantics.
* **Solver tier (``@pytest.mark.openems``):** the known-answer controls on
  solar (~40 s setup-only each — no timestepping, but a full export + mesh
  + operator build): the shipped model must PASS; the end-cap-disabled
  iteration-3 reconstruction must FAIL with bridges at the measured
  bend-wedge clusters — on ``pour_geometry="outline"``, where the carve
  path exists (SR-1136); its fill-mode twin must PASS, because SR-1073 draws
  the pours from their fill and the bridge class never happens.
"""
from __future__ import annotations

import base64
import struct
import zlib
from pathlib import Path

import numpy as np
import pytest

import kicad_mcp.openems.export_stages as export_stages  # named by module, moved in SR-3088
from kicad_mcp.openems.diagnose import (
    check_net_connectivity,
    check_rasterized_connectivity,
    parse_pec_dump,
    pec_component_labels,
)
from tests.conftest import requires_openems_bindings
from tests.util.rebind import rebind_everywhere

REPO = Path(__file__).resolve().parents[2]
EX = REPO / "kicad_mcp" / "examples" / "phase_7c_openems"
MICROSTRIP = EX / "microstrip_50ohm.kicad_pcb"
SOLAR = REPO / "solar_charger" / "solar_charger.kicad_pcb"
NET = "/MCU_Touch_Display_GDEY0213B74-T11/MCU_LPUART_TX"

#: SR-1177 — the shared bindings gate. This was a module-local
#: ``pytest.mark.skipif(not <bindings>, …)``, and a ``skipif`` can only ever
#: *skip*: on a runner that is supposed to carry CSXCAD these tests vanished
#: silently and the lane read green. Absence is now a hard FAILURE under
#: ``KICAD_MCP_OPENEMS_REQUIRED=1`` (SR-1112's convention).
requires_openems = requires_openems_bindings


# ===========================================================================
# PEC dump parsing + graph (pure python)
# ===========================================================================

def _appended_block(payload: bytes) -> bytes:
    """One VTK appended block: b64(header) + b64(zlib data) as SEPARATE
    chunks — the format gotcha the parser must honor."""
    comp = zlib.compress(payload)
    header = struct.pack("<4I", 1, len(payload), len(payload), len(comp))
    return base64.b64encode(header) + base64.b64encode(comp)


def _synthetic_vtp(tmp_path: Path, points_m: np.ndarray,
                   lines: np.ndarray) -> Path:
    blocks = []
    offsets = {}
    pos = 0
    # document order: Points, then 4 sections' connectivity+offsets
    arrays = [("Points", points_m.astype("<f4").tobytes())]
    for section in ("Verts", "Lines", "Strips", "Polys"):
        conn = (lines.astype("<i8").tobytes() if section == "Lines" else b"")
        arrays.append(("connectivity", conn))
        arrays.append(("offsets", b""))
    xml_arrays = []
    for name, payload in arrays:
        block = _appended_block(payload)
        offsets[len(xml_arrays)] = pos
        xml_arrays.append(f'<DataArray Name="{name}" offset="{pos}"/>')
        blocks.append(block)
        pos += len(block)
    body = ("<VTKFile>" + "".join(xml_arrays)
            + '<AppendedData encoding="base64">_').encode()
    body += b"".join(blocks) + b"</AppendedData></VTKFile>"
    out = tmp_path / "PEC_dump.vtp"
    out.write_bytes(body)
    return out


def test_parse_pec_dump_synthetic_roundtrip(tmp_path):
    pts_m = np.array([[0.0, 0.0, 0.0], [1e-3, 0.0, 0.0],
                      [2e-3, 0.0, 0.0], [5e-3, 5e-3, 1e-4]])
    lines = np.array([[0, 1], [1, 2]])
    vtp = _synthetic_vtp(tmp_path, pts_m, lines)
    d = parse_pec_dump(vtp)
    assert d["points_mm"].shape == (4, 3)
    # metres → mm
    assert d["points_mm"][1, 0] == pytest.approx(1.0)
    assert d["points_mm"][3, 2] == pytest.approx(0.1)
    assert d["edges"].tolist() == [[0, 1], [1, 2]]


def test_pec_component_labels_unions_chains():
    edges = np.array([[0, 1], [1, 2], [3, 4]])
    labels = pec_component_labels(6, edges)
    assert labels[0] == labels[1] == labels[2]
    assert labels[3] == labels[4]
    assert labels[0] != labels[3]
    assert labels[5] not in (labels[0], labels[3])   # isolated point


def test_parse_pec_dump_rejects_garbage(tmp_path):
    bad = tmp_path / "x.vtp"
    bad.write_bytes(b"<VTKFile>no appended data</VTKFile>")
    with pytest.raises(ValueError):
        parse_pec_dump(bad)


# ===========================================================================
# Preflight wiring (no bindings — everything monkeypatched)
# ===========================================================================

_PORTS = [{"at": [5.0, 5.0], "width_mm": 0.33, "axis": "y"},
          {"at": [45.0, 5.0], "width_mm": 0.33, "axis": "y"}]


def test_simulate_ports_preflight_needs_signal_net():
    from kicad_mcp.openems.run import simulate_ports
    r = simulate_ports(MICROSTRIP, _PORTS, preflight={})
    assert r["ok"] is False
    assert "signal_net" in r["error"]


def test_simulate_ports_preflight_failure_aborts_before_solve(monkeypatch):
    import kicad_mcp.openems.diagnose as diagnose
    from kicad_mcp.openems import run

    calls = []

    def fake_gate(pcb, net, **kw):
        calls.append((net, kw))
        return {"ok": True, "passed": False, "ports_connected": True,
                "ref_isolated": {"GND": False},
                "bridges": [{"layer": "B.Cu", "at": [1.0, 2.0],
                             "n_edges": 8}]}
    monkeypatch.setattr(diagnose, "check_rasterized_connectivity", fake_gate)

    def boom(*a, **kw):                       # the solve must NOT be reached
        raise AssertionError("preflight failure must abort before _prepare_sim")
    rebind_everywhere(monkeypatch, run, "_prepare_sim", boom)

    r = run.simulate_ports(MICROSTRIP, _PORTS,
                           preflight={"signal_net": "RF"})
    assert r["ok"] is False
    assert "preflight" in r and r["preflight"]["passed"] is False
    assert "FAILED" in r["error"]
    (net, kw), = calls
    assert net == "RF"
    assert kw["ref_nets"] == ("GND",)          # default reference set
    assert kw["ports"] == _PORTS               # graded on the SAME ports


def test_simulate_ports_preflight_pass_continues(monkeypatch):
    import kicad_mcp.openems.diagnose as diagnose
    from kicad_mcp.openems import run

    monkeypatch.setattr(diagnose, "check_rasterized_connectivity",
                        lambda *a, **kw: {"ok": True, "passed": True})
    sentinel = {"ok": False, "error": "reached-prepare"}
    rebind_everywhere(monkeypatch, run, "_prepare_sim", lambda *a, **kw: dict(sentinel))
    r = run.simulate_ports(MICROSTRIP, _PORTS,
                           preflight={"signal_net": "RF"})
    assert r["error"] == "reached-prepare"     # gate passed → solve proceeds


def test_simulate_net_preflight_bool_fills_net_and_refs(monkeypatch):
    from kicad_mcp.openems import run

    # simulate_net gates on backend availability before anything else —
    # stub it so this wiring test runs on binding-less hosts (CI) too
    class _FakeBackend:
        def available(self):
            return {"available": True}
    rebind_everywhere(monkeypatch, run, "OpenEMSBackend", _FakeBackend)

    calls: list[dict] = []
    rebind_everywhere(monkeypatch, run, "auto_ports", lambda *a, **kw: list(_PORTS))

    def fake_sim(pcb, ports, **kw):
        calls.append(kw)
        return {"ok": False, "error": "stop-here"}
    rebind_everywhere(monkeypatch, run, "simulate_ports", fake_sim)

    run.simulate_net(MICROSTRIP, "RF", preflight=True)
    assert calls[-1]["preflight"] == {"signal_net": "RF",
                                      "ref_nets": ("GND",)}

    run.simulate_net(MICROSTRIP, "RF",
                     preflight={"ref_nets": ("GND", "VCC")})
    assert calls[-1]["preflight"] == {"signal_net": "RF",
                                      "ref_nets": ("GND", "VCC")}

    run.simulate_net(MICROSTRIP, "RF", preflight=False)
    assert "preflight" not in calls[-1]        # only added when truthy


def test_rf_net_sparams_preflight_stage(monkeypatch):
    from kicad_mcp.openems import sparams

    monkeypatch.setattr(
        sparams, "plan_region_mesh",
        lambda *a, **kw: {"ok": True, "resolution_mm": 0.2,
                          "mesh_lines": {}, "mesh_keep": {},
                          "min_gap_mm": 0.03})
    monkeypatch.setattr(
        sparams, "simulate_net",
        lambda *a, **kw: {"ok": False, "error": "preflight ... FAILED",
                          "preflight": {"passed": False}})
    r = sparams.rf_net_sparams(SOLAR, NET, f_max_hz=5e9, preflight=True)
    assert r["ok"] is False
    assert r["stage"] == "preflight"
    assert r["preflight"]["passed"] is False


# ===========================================================================
# Per-net netclass assignments in the carve fallback (kickoff lane D)
# ===========================================================================

def _write_pro(tmp_path, net_settings):
    import json
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    (tmp_path / "b.kicad_pro").write_text(
        json.dumps({"net_settings": net_settings}))
    return pcb


def test_net_class_clearances_parses_assignments_and_patterns(tmp_path):
    from kicad_mcp.openems.export import _net_class_clearances

    pcb = _write_pro(tmp_path, {
        "classes": [{"name": "Default", "clearance": 0.1},
                    {"name": "RF", "clearance": 0.3},
                    {"name": "bad", "clearance": 0}],       # non-positive out
        "netclass_assignments": {"/rf_in": "RF",
                                 "/rf_out": ["RF"],          # list form
                                 "/junk": []},
        "netclass_patterns": [{"pattern": "/hs_*", "netclass": "RF"},
                              {"pattern": 3, "netclass": "RF"}],
    })
    clearances, assignments, patterns = _net_class_clearances(pcb)
    assert clearances == {"Default": 0.1, "RF": 0.3}
    assert assignments == {"/rf_in": "RF", "/rf_out": "RF"}
    assert patterns == [("/hs_*", "RF")]


def test_net_class_clearances_missing_project(tmp_path):
    from kicad_mcp.openems.export import _net_class_clearances

    pcb = tmp_path / "nope.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    assert _net_class_clearances(pcb) == ({}, {}, [])


def test_net_class_clearances_solar_has_no_assignments():
    """Solar's project uses only the Default class — the lane-D fold-in must
    be byte-neutral there (its zones also all carry explicit clearances, so
    the fallback path never even fires on the gate net)."""
    from kicad_mcp.openems.export import _net_class_clearances

    clearances, assignments, patterns = _net_class_clearances(SOLAR)
    assert assignments == {} and patterns == []
    assert clearances.get("Default") == pytest.approx(0.1)


# ===========================================================================
# Bindings-gated: the coupon through the real gate (~2 s, no timestepping)
# ===========================================================================

@requires_openems
def test_microstrip_gate_passes():
    r = check_net_connectivity(MICROSTRIP, "RF", f_max_hz=10e9,
                               anchor="open_ends", ref_layer="B.Cu")
    assert r["ok"], r.get("error")
    assert r["passed"] is True
    assert r["ports_connected"] is True
    assert r["port_on_metal"] == [True, True]
    assert r["ref_isolated"] == {"GND": True}
    assert r["bridges"] == []
    assert r["plan"]["ok"] is True
    assert r["n_pec_edges"] > 1000


@requires_openems
def test_stitch_zero_sites_warns_loud_when_applicable(monkeypatch):
    """Scope 3: a stitch request that yields ZERO barrels on a multi-layer
    pour system is the measured series-capacitor setup — the census must say
    so loudly. (Monkeypatched site generator = the dense-perimeter veto.)"""
    import kicad_mcp.openems.export as export
    from kicad_mcp.openems.region import region_of_net

    reg = region_of_net(SOLAR, NET, margin_mm=2.0)
    # SR-1671: the stitch stage lives in export_stages and binds _crop_stitch_points itself —
    # a rebind on the façade alone would leave the real site generator in the call path
    patched = rebind_everywhere(monkeypatch, export, "_crop_stitch_points", lambda *a, **kw: [])
    assert export_stages.__name__ in patched          # the seam the caller resolves
    model = export.export_to_csxcad(SOLAR, region_mm=reg,
                                    stitch_crop_nets=["GND"])
    assert any("ZERO" in w for w in model.warnings), model.warnings
    assert model.summary["crop_stitch_census"] == {"GND": {}}


@requires_openems
def test_stitch_single_layer_zero_is_not_a_failure():
    """The microstrip's GND pours on ONE layer — nothing to stitch, zero is
    correct, no loud warning."""
    from kicad_mcp.openems.export import export_to_csxcad
    from kicad_mcp.openems.region import region_of_net

    reg = region_of_net(MICROSTRIP, "RF", margin_mm=2.0)
    model = export_to_csxcad(MICROSTRIP, region_mm=reg,
                             stitch_crop_nets=["GND"])
    assert model.summary["crop_stitch_vias"] == 0
    assert not any("ZERO" in w for w in model.warnings)


# ===========================================================================
# Solver tier: the issue's known-answer controls on solar (~40 s each)
# ===========================================================================

def _solar_gate(**kw):
    from kicad_mcp.openems.region import plan_region_mesh, region_of_net

    reg = region_of_net(SOLAR, NET, margin_mm=2.0)
    plan = plan_region_mesh(SOLAR, reg, f_max_hz=5e9, resolve_traces=True,
                            draw_pads=True, corridor_net=NET,
                            corridor_cells=3)
    assert plan["ok"], plan
    return check_rasterized_connectivity(
        SOLAR, NET, ref_nets=("GND",), anchor="pads", ref_layer="In2.Cu",
        f_max_hz=5e9, resolution_mm=plan["resolution_mm"],
        mesh_override=plan["mesh_lines"], mesh_keep=plan["mesh_keep"],
        min_gap_mm=plan["min_gap_mm"], region_mm=reg,
        stitch_crop_nets=["GND"], **kw)


@pytest.mark.openems
@requires_openems
def test_solar_shipped_model_passes_gate():
    """Negative control (issue SR-301): the shipped solar model — end-cap
    carves + pad lattice, the SR-288-converged geometry — must PASS."""
    r = _solar_gate()
    assert r["ok"], r.get("error")
    assert r["passed"] is True, r
    assert r["ports_connected"] is True
    assert r["ref_isolated"] == {"GND": True}
    assert r["bridges"] == []


@pytest.mark.openems
@requires_openems
def test_solar_iteration3_model_fails_gate_with_localized_bridges(monkeypatch):
    """Positive control (issue SR-301): disabling the carve end-cap extension
    reconstructs the SR-288 iteration-3 model — the gate must FAIL it and
    put bridge clusters at the measured bend-wedge/pad sites (the B.Cu
    45° jogs around x≈138–140/y≈108 and the pad ring at x≈145.2).

    Pins ``pour_geometry="outline"`` (SR-1136): the end-cap carve only exists
    on the outline-reconstruction path — since SR-1073 the default draws the
    pours from their fill, where these bridges honestly no longer exist
    (that case is the twin below)."""
    import kicad_mcp.openems.export as export

    patched = rebind_everywhere(monkeypatch, export, "_CARVE_END_CAP_EXTENSION", False)
    assert export_stages.__name__ in patched          # SR-1671: the track stage's binding
    r = _solar_gate(pour_geometry="outline")
    assert r["ok"], r.get("error")
    assert r["pour_geometry"]["mode"] == "outline", r["pour_geometry"]
    assert r["passed"] is False
    assert r["ports_connected"] is True        # the net itself is whole …
    assert r["ref_isolated"] == {"GND": False}  # … but shorted to the pour
    assert r["bridges"], "bridge localization must name the clusters"
    xs = [b["at"][0] for b in r["bridges"]]
    assert any(138.0 <= x <= 140.0 for x in xs) or \
        any(144.5 <= x <= 146.0 for x in xs), r["bridges"]


@pytest.mark.openems
@requires_openems
def test_solar_iteration3_fill_model_passes_gate(monkeypatch):
    """The SR-1073 twin (SR-1136): the SAME end-cap-disabled model PASSES under
    the default ``pour_geometry="auto"``, because the pours draw from their
    ``filled_polygon`` islands and the carve reconstruction (end-cap
    included) never runs — the iteration-3 bridge class is an artifact of
    the outline path, not of the board."""
    import kicad_mcp.openems.export as export

    patched = rebind_everywhere(monkeypatch, export, "_CARVE_END_CAP_EXTENSION", False)
    assert export_stages.__name__ in patched          # SR-1671: the track stage's binding
    r = _solar_gate()
    assert r["ok"], r.get("error")
    assert r["pour_geometry"]["mode"] == "fill", r["pour_geometry"]
    assert r["passed"] is True, r
    assert r["ports_connected"] is True
    assert r["ref_isolated"] == {"GND": True}
    assert r["bridges"] == []
