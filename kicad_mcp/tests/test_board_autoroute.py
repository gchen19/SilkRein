"""Phase 14c: the board placer's place -> autoroute -> DRC routability loop.

The deterministic board placer (Phase 14b) must leave routing channels wide
enough that the emitted board routes DRC-clean. Phase 14c ties the placement
courtyard's routing margin to the board's resolved design rules
(``BoardPlacerConfig.routing_channel_mm``) so adjacent parts always reserve a
trace-width channel.

Two layers of coverage:

* **Fast invariants** (always run): the routing channel resolves from the
  netclass, and growing it removes the courtyard overlaps a dense cluster
  leaves under the bare V1 packing. No router needed.
* **End-to-end** (``@pytest.mark.freerouting``, skipped by default): place the
  canonical buck->MCU->LED board, autoroute it through Freerouting, and assert
  it routes to **0 unconnected + 0 clearance**. This is the board analog of the
  schematic side's real-emit-real-score discipline. Skip-guarded on both the
  Freerouting jar/JRE and a ``pcbnew``-capable Python for DSN export, so it is
  Linux-portable and never fails merely for missing tooling.

  (The Phase 6b ``test_phase_6b_autoroute.py`` end-to-end test hardcodes a
  macOS solar_charger path and skips here — this fixture is self-contained.)
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.pcb.board_placer import (
    BoardPlacerConfig, place_board, _min_cross_net_pad_gap, _pad_net_map,
)
from kicad_mcp.autorouter import FreeroutingJarBackend, autoroute
from kicad_mcp.autorouter import freerouting as _fr
from kicad_mcp.autorouter.dsn import find_kicad_python


# --- fixtures ---------------------------------------------------------------

def _buck_spec() -> dict:
    """A buck (U2/L1/C3) -> MCU (U1/C1) -> LED (R1/D1), connector J1 on the
    edge. The canonical Phase-14 smoke board (renders/phase14/autoroute-*)."""
    return {
        "parts": [
            {"ref": "J1", "value": "VBUS", "footprint": "0805", "role": "connector"},
            {"ref": "U2", "value": "buck", "footprint": "SOIC-8", "subsystem": "reg"},
            {"ref": "L1", "value": "4u7", "footprint": "1206", "subsystem": "reg"},
            {"ref": "C3", "value": "10u", "footprint": "0805", "subsystem": "reg"},
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "subsystem": "mcu"},
            {"ref": "C1", "value": "100n", "footprint": "0402",
             "subsystem": "mcu", "decouples": "U1.8"},
            {"ref": "R1", "value": "1k", "footprint": "0603", "subsystem": "led"},
            {"ref": "D1", "value": "LED", "footprint": "0603", "subsystem": "led"},
        ],
        "nets": [
            {"name": "VBUS", "nodes": [["J1", "1"], ["U2", "1"]]},
            {"name": "GND", "nodes": [["J1", "2"], ["U2", "4"], ["C3", "2"],
                                       ["U1", "5"], ["C1", "2"], ["D1", "2"]]},
            {"name": "SW", "nodes": [["U2", "2"], ["L1", "1"]]},
            {"name": "3V3", "direction": "out", "driver": "U2/5",
             "nodes": [["U2", "5"], ["L1", "2"], ["C3", "1"], ["U1", "1"]]},
            {"name": "VDD", "nodes": [["U1", "8"], ["C1", "1"]]},
            {"name": "GP", "direction": "out", "driver": "U1/4",
             "nodes": [["U1", "4"], ["R1", "1"]]},
            {"name": "LEDK", "nodes": [["R1", "2"], ["D1", "1"]]},
        ],
        "board": {"layers": 2, "fab_profile": "generic_2layer"},
    }


def _dense_spec() -> dict:
    """Two SOIC-8 ICs, each with three pin-snapped decouplers and two
    resistors, packed tight. Under the bare V1 courtyard (no routing margin)
    the legalize pass leaves a couple of decoupler/resistor courtyard overlaps;
    the routing channel margin removes them.

    SR-2657: the SOIC-8 courtyard grew to cover its 4.9 mm body (4.91 -> 5.40 mm
    tall), which loosened the old 0402-cap / 0603-resistor packing until the
    bare V1 no longer collided. One size up (0603 caps, 0805 resistors) packs
    tight again and reproduces the same two pairs, C12/R11 and C22/R21."""
    parts = [{"ref": "J1", "value": "PWR", "footprint": "0805", "role": "connector"}]
    nets = []
    for ic, sub in (("U1", "mcu"), ("U2", "out")):
        parts.append({"ref": ic, "value": ic, "footprint": "SOIC-8", "subsystem": sub})
        for k, pin in enumerate(("8", "7", "5")):
            cref = f"C{ic[-1]}{k}"
            parts.append({"ref": cref, "value": "100n", "footprint": "0603",
                          "subsystem": sub, "decouples": f"{ic}.{pin}"})
            nets.append({"name": f"{ic}V{k}", "nodes": [[ic, pin], [cref, "1"]]})
        for k in range(2):
            rref = f"R{ic[-1]}{k}"
            parts.append({"ref": rref, "value": "1k", "footprint": "0805", "subsystem": sub})
            nets.append({"name": f"{ic}R{k}", "nodes": [[ic, str(1 + k)], [rref, "1"]]})
    # SR-582: U2.2 is U2R1's pad (a pad is on exactly one net) — SIG lands on
    # the free U2.3 instead.
    nets.append({"name": "SIG", "direction": "out", "driver": "U1/3",
                 "nodes": [["U1", "3"], ["U2", "3"]]})
    nets.append({"name": "VIN", "nodes": [["J1", "1"], ["U1", "6"], ["U2", "6"]]})
    nets.append({"name": "GND", "nodes": [["J1", "2"], ["U1", "4"], ["U2", "4"],
                                           ["C10", "2"], ["C20", "2"]]})
    return {"parts": parts, "nets": nets,
            "board": {"layers": 2, "fab_profile": "generic_2layer"}}


# --- fast Track-1 invariants (no router) ------------------------------------

def test_routing_channel_derives_from_design_rules():
    """With a board block, the placement channel = clearance + track/2 of the
    resolved netclass (generic_2layer: 0.15 + 0.2/2 = 0.25 mm)."""
    pl = place_board(parse_spec(_buck_spec()))
    assert pl.report["routing_channel_mm"] == pytest.approx(0.25)


def test_routing_channel_removes_dense_courtyard_overlaps():
    """The routing margin (default-on) clears the courtyard overlaps the bare
    V1 packing leaves on a dense board; disabling it (channel=0) restores the
    old, overlapping behavior."""
    spec = parse_spec(_dense_spec())
    pl_on = place_board(spec)
    assert len(pl_on.score.courtyard_overlaps) == 0, (
        "routing channel should leave the dense board overlap-free")

    assert not pl_on.report.get("snap_repairs"), (
        "routing channel should leave the snap nothing to separate")

    pl_off = place_board(spec, config=BoardPlacerConfig(routing_channel_mm=0.0))
    # SR-2136: the bare-V1 packing still rounds C12/R11 and C22/R21 into each
    # other; the grid snap now steps them apart instead of shipping the overlap.
    assert len(pl_off.score.courtyard_overlaps) > 0 or pl_off.report.get("snap_repairs"), (
        "fixture no longer reproduces the bare-V1 overlap it guards against")


def test_routing_channel_keeps_board_compact():
    """Routability must not balloon the board: the channel-on outline area
    stays within ~1.5x of the bare packing on the dense fixture."""
    spec = parse_spec(_dense_spec())
    def area(pl):
        x0, y0, x1, y1 = pl.outline_bbox
        return (x1 - x0) * (y1 - y0)
    a_on = area(place_board(spec))
    a_off = area(place_board(spec, config=BoardPlacerConfig(routing_channel_mm=0.0)))
    assert a_on < 1.5 * a_off, f"channel ballooned area {a_off:.0f} -> {a_on:.0f}"


# --- Track 2: Pass G hill-climb refine (fast, no router) --------------------

def _min_gap(spec, pl):
    return _min_cross_net_pad_gap(
        spec.parts, pl.positions, pl.rotations, _pad_net_map(spec.nets))


def test_refine_is_opt_in_and_off_by_default():
    """Default cascade leaves the placement untouched; refine is opt-in."""
    spec = parse_spec(_buck_spec())
    base = place_board(spec)
    assert base.report["refine"]["enabled"] is False
    assert place_board(spec, refine=False).positions == base.positions


def test_refine_lowers_hpwl_without_trading_tiers():
    """Pass G reduces HPWL while keeping every hard tier at zero."""
    spec = parse_spec(_buck_spec())
    base = place_board(spec)
    ref = place_board(spec, refine=True)
    assert ref.score.lex_tuple() == (0, 0, 0, 0)
    assert ref.score.hpwl < base.score.hpwl
    assert ref.report["refine"]["accepted_moves"] > 0


def test_refine_preserves_routability_floor():
    """The refine never tightens the cascade seed's tightest cross-net channel
    — the guard that keeps the HPWL-greedy search from compressing the board
    into an unroutable layout."""
    spec = parse_spec(_buck_spec())
    base = place_board(spec)
    ref = place_board(spec, refine=True)
    assert _min_gap(spec, ref) >= _min_gap(spec, base) - 1e-6


def test_refine_is_deterministic():
    spec = parse_spec(_buck_spec())
    a = place_board(spec, refine=True)
    b = place_board(spec, refine=True)
    assert a.positions == b.positions and a.rotations == b.rotations


# --- backend Java/jar compatibility (fast, no router) -----------------------

def test_min_java_major_maps_jar_version():
    """Freerouting 2.2.x needs Java 25; earlier 2.x ran on Java 21."""
    assert _fr._min_java_major("2.2.4") == 25
    assert _fr._min_java_major("2.2.0") == 25
    assert _fr._min_java_major("2.1.0") == 21
    assert _fr._min_java_major("unknown") == 21  # lenient on unparseable


def test_available_rejects_incompatible_java(tmp_path, monkeypatch):
    """available() must reject a too-old runtime up front with an actionable
    message, instead of letting the route die on UnsupportedClassVersionError."""
    jar = tmp_path / "freerouting-2.2.4.jar"
    jar.write_bytes(b"")
    java = tmp_path / "java"
    java.write_bytes(b"")
    backend = FreeroutingJarBackend(jar_path=jar, java_path=str(java))

    monkeypatch.setattr(_fr, "_java_major", lambda p: 21)
    ok, reason = backend.available()
    assert not ok and "Java 25" in reason

    monkeypatch.setattr(_fr, "_java_major", lambda p: 25)
    assert backend.available() == (True, "")


def test_find_jar_globs_linux_plugin_path(monkeypatch, tmp_path):
    """The jar is auto-discovered under the Linux PCM path, not just macOS."""
    monkeypatch.delenv("FREEROUTING_JAR", raising=False)
    plugin = (tmp_path / ".local/share/kicad/10.0/3rdparty/plugins"
              / "app_freerouting_kicad-plugin/jar")
    plugin.mkdir(parents=True)
    (plugin / "freerouting-2.2.4.jar").write_bytes(b"")
    monkeypatch.setattr(_fr.Path, "home", staticmethod(lambda: tmp_path))
    found = _fr._find_jar()
    assert found is not None and found.name == "freerouting-2.2.4.jar"


# --- end-to-end place -> route -> DRC ---------------------------------------

def _require_route_loop():
    ok, reason = FreeroutingJarBackend().available()
    if not ok:
        pytest.skip(f"Freerouting unavailable: {reason}")
    try:
        find_kicad_python()
    except FileNotFoundError as exc:  # no pcbnew-capable Python for DSN export
        pytest.skip(f"DSN export unavailable: {exc}")


def _clearance_count(report: dict) -> int:
    counts = Counter(v.get("type") for v in (report.get("violations") or []))
    # lib_footprint_issues are cosmetic kicad_mcp inline-footprint noise.
    return counts.get("clearance", 0)


@pytest.mark.freerouting
@pytest.mark.parametrize("refine", [False, True])
def test_placed_board_routes_clean(tmp_path: Path, refine: bool):
    """Place the buck->MCU->LED board (cascade, and the Pass-G refined variant),
    autoroute it, and assert it routes to 0 unconnected + 0 clearance — the
    routability oracle for the placer. The refined case guards Track 2's
    routability-preservation: HPWL-greedy refine must not break routing."""
    _require_route_loop()
    res = build_project(_buck_spec(), tmp_path, project_name="buck",
                        place_board=True, refine_board=refine)
    pcb = Path(res["files"]["pcb"])

    out = autoroute(pcb, FreeroutingJarBackend(), options={"threads": 1},
                    timeout_s=300.0, out_pcb=tmp_path / "buck.routed.kicad_pcb")
    assert out.get("ok"), f"autoroute failed: {out.get('stage')} {out.get('reason')}"

    after = out.get("drc_after") or {}
    unconnected = len(after.get("unconnected_items") or [])
    clearance = _clearance_count(after)
    assert unconnected == 0, f"{unconnected} nets left unrouted"
    assert clearance == 0, f"{clearance} clearance violations after routing"


def test_pad_dsn_clearances_bumps_plain_rules_only(tmp_path):
    """Phase-A fix (2026-06-09): the routing-side clearance safety margin pads
    every bare ``(clearance N)`` by epsilon_um but leaves typed clearances
    (``(type smd_smd)`` — fine-pitch pin escapes) untouched; epsilon 0 is a
    byte-identical no-op."""
    from kicad_mcp.autorouter.dsn import pad_dsn_clearances

    dsn = tmp_path / "t.dsn"
    body = ("(pcb (structure (rule (width 250) (clearance 150)))\n"
            "  (network (class kicad_default (rule (clearance 150))\n"
            "    (rule (clearance 37.5 (type smd_smd))))))\n")
    dsn.write_text(body)

    r = pad_dsn_clearances(dsn, epsilon_um=5.0)
    out = dsn.read_text()
    assert r["ok"] and r["changed"] and r["padded"] == 2
    assert out.count("(clearance 155)") == 2
    assert "(clearance 37.5 (type smd_smd))" in out      # typed: untouched

    dsn2 = tmp_path / "t2.dsn"
    dsn2.write_text(body)
    r0 = pad_dsn_clearances(dsn2, epsilon_um=0)
    assert r0["ok"] and not r0["changed"] and dsn2.read_text() == body


# --- SR-614: via hole-clearance guard --------------------------------------

_HDI_DSN = (
    '(pcb (structure (rule (width 250) (clearance 150))\n'
    '    (via "Via[0-3]_600:300_um" "Via[0-1]_300:150_um"))\n'
    '  (library\n'
    '    (padstack "Via[0-3]_600:300_um"\n'
    '      (shape (circle F.Cu 600))\n'
    '      (shape (circle In1.Cu 600))\n'
    '      (shape (circle In2.Cu 600))\n'
    '      (shape (circle B.Cu 600))\n'
    '      (attach off)\n'
    '    )\n'
    '    (padstack "Via[0-1]_300:150_um"\n'
    '      (shape (circle F.Cu 300))\n'
    '      (shape (circle In1.Cu 300))\n'
    '      (attach off)\n'
    '    )\n'
    '  )\n'
    '  (network (class kicad_default (rule (clearance 150)))))\n'
)


def test_hole_clearance_guard_inflates_thin_annulus_padstack(tmp_path):
    """SR-614: Freerouting's clearance model is copper-only — a via padstack whose
    annulus is thinner than ``hole_clearance − clearance`` lets FR park its own
    copper inside KiCad's ``hole_clearance``. The guard inflates exactly those
    padstacks' DSN shapes (300:150 → 350 at 150 clearance / 250 hole rule) and
    leaves standard-annulus ones (600:300) byte-identical."""
    from kicad_mcp.autorouter.dsn import guard_dsn_via_hole_clearances

    dsn = tmp_path / "t.dsn"
    dsn.write_text(_HDI_DSN)
    r = guard_dsn_via_hole_clearances(dsn, hole_clearance_um=250.0)
    out = dsn.read_text()
    assert r["ok"] and r["changed"]
    assert r["inflated"] == {"Via[0-1]_300:150_um": 350.0}
    # the microvia's copper circles inflated on every layer it spans
    assert out.count("(circle F.Cu 350)") == 1
    assert out.count("(circle In1.Cu 350)") == 1
    # the standard via untouched (annulus 150 already covers 250-150)
    assert out.count("(circle F.Cu 600)") == 1
    assert out.count("(circle B.Cu 600)") == 1
    # padstack NAME untouched — SES round-trip keeps identifying it
    assert '"Via[0-1]_300:150_um"' in out


def test_hole_clearance_guard_noop_without_thin_annulus(tmp_path):
    """A board with only standard 600:300 vias (annulus 150 >= 250-150) must be
    BYTE-identical — the guard fires only where FR's model actually falls short."""
    from kicad_mcp.autorouter.dsn import guard_dsn_via_hole_clearances

    body = _HDI_DSN.replace(
        '    (padstack "Via[0-1]_300:150_um"\n'
        '      (shape (circle F.Cu 300))\n'
        '      (shape (circle In1.Cu 300))\n'
        '      (attach off)\n'
        '    )\n', '').replace(' "Via[0-1]_300:150_um"', '')
    dsn = tmp_path / "t.dsn"
    dsn.write_text(body)
    r = guard_dsn_via_hole_clearances(dsn, hole_clearance_um=250.0)
    assert r["ok"] and not r["changed"] and r["inflated"] == {}
    assert dsn.read_text() == body


def test_hole_to_hole_guard_inflates_when_fr_can_drill_under_the_floor(tmp_path):
    """SR-1386: FR has no concept of a drill. For two vias it guarantees centres
    ``>= od + C``, so the HOLE gap is only ``od + C - drill`` — 450 um for a
    stock 600:300 padstack at 150 um clearance, UNDER JLCPCB's 500 um floor.
    That is how the router itself drills a fab reject on a pre-route-clean
    board (tps61235_2layer, 3 nights).

    The guard inflates the padstack so FR's copper rule implies the drill rule:
    od >= drill + (floor - C) = 300 + (500 - 150) = 650."""
    from kicad_mcp.autorouter.dsn import guard_dsn_hole_to_hole

    dsn = tmp_path / "t.dsn"
    dsn.write_text(_HDI_DSN)
    r = guard_dsn_hole_to_hole(dsn, hole_to_hole_um=500.0)
    out = dsn.read_text()
    assert r["ok"] and r["changed"]
    # BOTH padstacks are short of the floor here, and by different amounts —
    # 600:300 reaches 450, the microvia 300:150 reaches only 300.
    assert r["inflated"] == {"Via[0-3]_600:300_um": 650.0,
                             "Via[0-1]_300:150_um": 500.0}
    assert "(circle F.Cu 650)" in out and "(circle B.Cu 650)" in out
    assert "(circle F.Cu 500)" in out and "(circle In1.Cu 500)" in out
    # names untouched so the SES round-trip still identifies them
    assert '"Via[0-3]_600:300_um"' in out and '"Via[0-1]_300:150_um"' in out
    # the property the guard exists to buy, stated as arithmetic
    for name, new_od in r["inflated"].items():
        drill = float(name.split(":")[1].split("_")[0])
        assert new_od + r["min_clearance_um"] - drill >= 500.0


def test_hole_to_hole_guard_noop_when_the_padstack_already_clears(tmp_path):
    """At KiCad's 250 um board default a stock 600:300 via already reaches 450,
    so the guard must be BYTE-identical — it fires only where FR's model
    actually falls short, which is what keeps boards that declare no fab floor
    untouched."""
    from kicad_mcp.autorouter.dsn import guard_dsn_hole_to_hole

    body = _HDI_DSN.replace(
        '    (padstack "Via[0-1]_300:150_um"\n'
        '      (shape (circle F.Cu 300))\n'
        '      (shape (circle In1.Cu 300))\n'
        '      (attach off)\n'
        '    )\n', '').replace(' "Via[0-1]_300:150_um"', '')
    dsn = tmp_path / "t.dsn"
    dsn.write_text(body)
    r = guard_dsn_hole_to_hole(dsn, hole_to_hole_um=250.0)
    assert r["ok"] and not r["changed"] and r["inflated"] == {}
    assert dsn.read_text() == body


def test_hole_to_hole_guard_zero_disables(tmp_path):
    """``hole_to_hole_um=0`` — and therefore a board declaring no floor — is the
    byte-identical no-op."""
    from kicad_mcp.autorouter.dsn import guard_dsn_hole_to_hole

    dsn = tmp_path / "t.dsn"
    dsn.write_text(_HDI_DSN)
    r = guard_dsn_hole_to_hole(dsn, hole_to_hole_um=0)
    assert r["ok"] and not r["changed"] and dsn.read_text() == _HDI_DSN


def test_hole_to_hole_floor_is_read_from_the_boards_own_kicad_pro(tmp_path):
    """The floor comes from the BOARD (SR-1255 writes the fab floors into the
    .kicad_pro), not a constant somebody has to remember to pass — that is what
    makes the guard fire on the boards that declare one and stay a no-op on the
    boards that do not."""
    import json

    from kicad_mcp.autorouter.dsn import hole_to_hole_floor_um

    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    assert hole_to_hole_floor_um(pcb) is None          # no .kicad_pro at all

    pro = tmp_path / "b.kicad_pro"
    pro.write_text(json.dumps({"board": {"design_settings": {"rules": {}}}}))
    assert hole_to_hole_floor_um(pcb) is None          # declares no floor

    pro.write_text(json.dumps({"board": {"design_settings": {
        "rules": {"min_hole_to_hole": 0.5}}}}))
    assert hole_to_hole_floor_um(pcb) == 500.0         # mm -> um

    pro.write_text("{not json")
    assert hole_to_hole_floor_um(pcb) is None          # unreadable != crash


def test_hole_clearance_guard_zero_disables(tmp_path):
    """``hole_clearance_um=0`` is the documented byte-identical no-op."""
    from kicad_mcp.autorouter.dsn import guard_dsn_via_hole_clearances

    dsn = tmp_path / "t.dsn"
    dsn.write_text(_HDI_DSN)
    r = guard_dsn_via_hole_clearances(dsn, hole_clearance_um=0)
    assert r["ok"] and not r["changed"] and dsn.read_text() == _HDI_DSN
