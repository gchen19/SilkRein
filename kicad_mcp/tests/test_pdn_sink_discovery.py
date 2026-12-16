"""SR-653 — rail-sink auto-discovery for the DC PDN analyzer.

The claim under test is narrow and worth stating: given a net *pattern* and a
current, discovery must find the rail's load pads on the board, split the
current across them by a documented rule, and **fail loudly** every way it can
find nothing. A silent pass — a PDN report with an empty sink list that
therefore reports "within budget" — is the failure mode this feature exists to
prevent, so most of these tests are about the failure side.

The load-pad definition is exercised against ``solar_charger`` rather than only
synthetic boards: the interesting exclusions (eight decoupling caps, a ferrite,
ten pull-up resistors, a test point, a regulator output pin, an enable pin) all
exist there and none of them exist on a fixture you would think to write.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from kicad_mcp.analysis.pdn import analyze_all_power_rails, analyze_pdn
from kicad_mcp.analysis.pdn_sinks import (
    _assign_currents,
    _refdes_prefix,
    _resolve_net_pattern,
    _resolve_nets,
    discover_rail_sinks,
)

REPO = Path(__file__).resolve().parents[2]
SOLAR_PCB = REPO / "solar_charger" / "solar_charger.kicad_pcb"


def _pdn_board(
    path: Path, *, pads: list[tuple[str, str, str, float, float, str]],
    tracks: list[tuple],
    net: str = "VOUT", track_width_mm: float = 1.0,
) -> Path:
    """A board with real footprints so pad discovery has something to find.

    ``pads`` rows are ``(ref, value, pad_number, x, y, net)``; each ref becomes
    its own footprint at the pad's coordinates. ``tracks`` rows are
    ``(x1, y1, x2, y2[, net])``, defaulting to ``net``. Uses the inline
    ``(net "NAME")`` encoding ``project_writer`` emits, so ``_parse_pcb``'s
    no-net-table path runs — the same path an agent-emitted board takes.

    Note the analyzer only builds graph nodes at track *endpoints*, so a pad
    that is meant to be reachable has to sit on one. Fixtures here chain
    segments pad-to-pad for that reason.
    """
    by_ref: dict[str, list[tuple]] = {}
    values: dict[str, str] = {}
    for ref, value, num, x, y, netname in pads:
        by_ref.setdefault(ref, []).append((num, x, y, netname))
        values[ref] = value
    fps = []
    for ref, rows in by_ref.items():
        pad_sexprs = "\n".join(
            f'\t\t(pad "{num}" smd rect (at {x} {y}) (size 0.6 0.6) '
            f'(layers "F.Cu" "F.Mask" "F.Paste") (net "{nn}"))'
            for num, x, y, nn in rows)
        fps.append(
            f'\t(footprint "test:FP"\n\t\t(layer "F.Cu")\n\t\t(at 0 0)\n'
            f'\t\t(property "Reference" "{ref}" (at 0 -1 0) '
            f'(layer "F.SilkS"))\n'
            f'\t\t(property "Value" "{values[ref]}" (at 0 1 0) '
            f'(layer "F.SilkS"))\n{pad_sexprs}\n\t)')
    segs = "\n".join(
        f'\t(segment (start {t[0]} {t[1]}) (end {t[2]} {t[3]}) '
        f'(width {track_width_mm}) (layer "F.Cu") '
        f'(net "{t[4] if len(t) > 4 else net}"))'
        for t in tracks)
    path.write_text(
        "(kicad_pcb\n\t(version 20241229)\n\t(generator \"test\")\n"
        "\t(general (thickness 1.6))\n"
        '\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal) '
        '(5 "F.SilkS" user "F.Silkscreen") (13 "F.Mask" user) '
        '(9 "F.Paste" user))\n'
        + "\n".join(fps) + "\n" + segs + "\n)\n")
    return path


def _simple_rail(path: Path, *, width_mm: float = 1.0, length: float = 20.0):
    """U1 sources VOUT at x=0; C1/R1/TP1 hang off it; J1 loads it at x=length.

    Segments chain through every pad so all five are electrically reachable —
    which is what lets ``worst_case_pad`` actually rank them.
    """
    xs = [0.0, length * 0.25, length * 0.5, length * 0.75, length]
    return _pdn_board(
        path,
        pads=[("U1", "REG", "1", xs[0], 0.0, "VOUT"),
              ("C1", "10uF", "1", xs[1], 0.0, "VOUT"),
              ("R1", "10k", "1", xs[2], 0.0, "VOUT"),
              ("TP1", "TP", "1", xs[3], 0.0, "VOUT"),
              ("J1", "CONN", "1", xs[4], 0.0, "VOUT")],
        tracks=[(xs[i], 0.0, xs[i + 1], 0.0) for i in range(4)],
        track_width_mm=width_mm)


# --- pattern resolution -----------------------------------------------------


def test_pattern_resolution_matches_grade_semantics():
    """`re.search`, author flags honoured — the same contract as the eval
    layer's `_resolve_nets`, so a rubric pattern behaves identically here."""
    names = ["+3V0", "+5V", "VBUS", "GND", "/sheet/VOUT"]
    assert _resolve_nets(r"^\+5V$", names) == ["+5V"]
    assert _resolve_nets("(?i)vbus", names) == ["VBUS"]
    assert _resolve_nets(r"(?i)^/?(v?out|\+?5v0?)$", names) == ["+5V"]
    assert _resolve_nets("VOUT", names) == ["/sheet/VOUT"]
    assert _resolve_nets("NOPE", names) == []


def test_refdes_prefix_split():
    assert _refdes_prefix("U12") == "U"
    assert _refdes_prefix("TP3") == "TP"
    assert _refdes_prefix("FB1") == "FB"


# --- loud failure -----------------------------------------------------------


def test_pattern_matching_no_net_fails_loudly(tmp_path):
    """A rail that is not on the board is an error carrying the board's net
    list — not a clean report that happens to have no sinks in it."""
    pcb = _simple_rail(tmp_path / "b.kicad_pcb")
    got = discover_rail_sinks(pcb, "^VCORE_0V85$", total_current_a=1.0)
    assert not got["ok"]
    assert got["matched_nets"] == []
    assert "matched none" in got["error"]
    assert "VOUT" in got["error"]           # the board's actual nets are named
    assert got["board_nets"] == ["VOUT"]


def test_rail_with_no_load_pad_fails_loudly(tmp_path):
    """Caps, sense resistors, and a test point are not DC loads. A rail made
    only of those has nothing to sink into, and saying "within budget" about
    it would be measuring nothing."""
    pcb = _pdn_board(
        tmp_path / "b.kicad_pcb",
        pads=[("U1", "REG", "1", 0.0, 0.0, "VOUT"),
              ("C1", "10uF", "1", 5.0, 0.0, "VOUT"),
              ("R1", "10k", "1", 10.0, 0.0, "VOUT"),
              ("TP1", "TP", "1", 15.0, 0.0, "VOUT")],
        tracks=[(0.0, 0.0, 5.0, 0.0), (5.0, 0.0, 10.0, 0.0),
                (10.0, 0.0, 15.0, 0.0)])
    got = discover_rail_sinks(pcb, "^VOUT$", total_current_a=2.0)
    assert not got["ok"]
    assert "none of them is a load" in got["error"]
    # The reason for every exclusion is in the error, so it is debuggable.
    assert "C1.1" in got["error"] and "TP1.1" in got["error"]


def test_load_with_no_current_fails_loudly(tmp_path):
    pcb = _simple_rail(tmp_path / "b.kicad_pcb")
    got = discover_rail_sinks(pcb, "^VOUT$")
    assert not got["ok"]
    assert "no current stated" in got["error"]
    assert "J1" in got["error"]


def test_unresolvable_source_fails_loudly(tmp_path):
    """No power tree and no source-like refdes on the rail ⇒ error, not a
    guess. (D1/C1 are neither a regulator nor a connector nor a battery.)"""
    pcb = _pdn_board(
        tmp_path / "b.kicad_pcb",
        pads=[("D1", "LED", "1", 0.0, 0.0, "VOUT"),
              ("C1", "1uF", "1", 5.0, 0.0, "VOUT")],
        tracks=[(0.0, 0.0, 5.0, 0.0)])
    got = discover_rail_sinks(pcb, "^VOUT$", total_current_a=1.0)
    assert not got["ok"]
    assert "could not resolve a source pad" in got["error"]


def test_unknown_strategy_is_rejected(tmp_path):
    pcb = _simple_rail(tmp_path / "b.kicad_pcb")
    got = discover_rail_sinks(pcb, "^VOUT$", total_current_a=1.0,
                              strategy="vibes")
    assert not got["ok"]
    assert "unknown strategy" in got["error"]


# --- the load-pad rule ------------------------------------------------------


def test_refdes_fallback_picks_consumers_and_names_the_weaker_rule(tmp_path):
    """With no schematic to annotate, the refdes rule runs — and says so.

    U1 is the source (prefix U beats J in the source ladder); J1 is the only
    consumer-prefixed pad left. C1/R1/TP1 are excluded, and each carries the
    reason it was excluded.
    """
    pcb = _simple_rail(tmp_path / "b.kicad_pcb")
    got = discover_rail_sinks(pcb, "^VOUT$", total_current_a=2.0)
    assert got["ok"], got
    rail = got["rails"][0]
    assert rail["source"] == {"ref": "U1", "pad": "1",
                              "method": "refdes_prefix"}
    assert rail["discovery_method"] == "refdes_prefix"
    assert rail["sinks"] == [{"ref": "J1", "pad": "1", "current_a": 2.0}]
    roles = {(p["ref"], p["role"]) for p in rail["pads"]}
    assert ("U1", "source") in roles
    assert ("J1", "load") in roles
    assert {("C1", "excluded"), ("R1", "excluded"),
            ("TP1", "excluded")} <= roles
    # The weaker rule is warned about, not silently substituted.
    assert any("refdes prefix" in w for w in rail["warnings"])


def test_include_and_exclude_refs_override_the_rule(tmp_path):
    pcb = _simple_rail(tmp_path / "b.kicad_pcb")
    got = discover_rail_sinks(pcb, "^VOUT$", per_load_current_a=0.5,
                              include_refs=("R1",), exclude_refs=("J1",))
    assert got["ok"], got
    rail = got["rails"][0]
    assert [s["ref"] for s in rail["sinks"]] == ["R1"]
    reasons = {p["ref"]: p["reason"] for p in rail["pads"]}
    assert reasons["J1"] == "ref in exclude_refs"


@pytest.mark.skipif(not SOLAR_PCB.is_file(), reason="solar_charger absent")
def test_solar_charger_3v0_finds_the_consumers_not_the_bypass_caps():
    """The real-board test of the load-pad definition.

    +3V0 carries 38 pads. Nine are loads: the STM32's five VDD/VBAT pins, the
    USB PD controller's AUX, the load switch's VIN, a logic gate's VCC, and the
    debug header's VTref. The other 29 are eight decoupling caps, four diodes,
    thirteen pull-up/sense resistors, a ferrite, a test point, a bare header,
    and the LDO output that *produces* the rail — none of which draw DC load
    current, and one of which is the source.
    """
    got = discover_rail_sinks(SOLAR_PCB, r"(?i)^\+3V0$", total_current_a=0.5)
    assert got["ok"], got
    assert got["matched_nets"] == ["+3V0"]
    rail = got["rails"][0]
    assert rail["discovery_method"] == "power_in_pins"
    assert rail["source"]["method"] == "power_tree"
    assert rail["source"]["ref"] == "U4"          # the LDO feeding the rail

    loads = {c["ref"] for c in rail["load_components"]}
    assert loads == {"U1", "U5", "U7", "U8", "J4"}, loads
    # Not a load: bypass caps, pulls, the ferrite, the test point.
    assert not loads & {"C19", "C35", "R10", "R33", "L3", "TP6"}
    # U4.5 is the LDO output — a source pin, not a sink, even though it is on
    # the rail and would be picked up by any "every pad" rule.
    assert "U4" not in loads

    # per_component: the five-VDD MCU takes one component's share, spread over
    # its five pads — not five times a single-VDD part's share.
    mcu = next(c for c in rail["load_components"] if c["ref"] == "U1")
    assert len(mcu["pads"]) == 5
    assert mcu["current_a"] == pytest.approx(0.1)
    assert sum(s["current_a"] for s in rail["sinks"]) == pytest.approx(0.5)
    assert all(s["current_a"] == pytest.approx(0.02)
               for s in rail["sinks"] if s["ref"] == "U1")


@pytest.mark.skipif(not SOLAR_PCB.is_file(), reason="solar_charger absent")
def test_solar_charger_5v_excludes_the_enable_pin():
    """U5 has four pads on +5V: three IN pins and an EN pin. EN is annotated
    `enable`, not `power_in`, so it is not a load — the pin-function whitelist
    is doing real work here, not just filtering passives."""
    got = discover_rail_sinks(SOLAR_PCB, r"^\+5V$", total_current_a=1.0)
    assert got["ok"], got
    rail = got["rails"][0]
    u5 = next(c for c in rail["load_components"] if c["ref"] == "U5")
    assert sorted(u5["pads"]) == ["2", "3", "4"]
    en = next(p for p in rail["pads"] if (p["ref"], p["pad"]) == ("U5", "6"))
    assert en["role"] == "excluded"
    assert en["pin_function"] == "enable"


# --- current distribution ---------------------------------------------------


def test_total_splits_per_component_then_across_that_components_pads():
    loads = [("U1", ["1", "9", "24"]), ("U2", ["5"])]
    by_ref, warns, err = _assign_currents(
        loads, {}, total_current_a=1.0, per_load_current_a=None,
        current_hints=None, distribution="per_component")
    assert err is None and warns == []
    assert by_ref == {"U1": 0.5, "U2": 0.5}


def test_per_pad_distribution_weights_by_pad_count():
    loads = [("U1", ["1", "9", "24"]), ("U2", ["5"])]
    by_ref, _, err = _assign_currents(
        loads, {}, total_current_a=1.0, per_load_current_a=None,
        current_hints=None, distribution="per_pad")
    assert err is None
    assert by_ref["U1"] == pytest.approx(0.75)
    assert by_ref["U2"] == pytest.approx(0.25)


def test_per_load_current_ignores_the_total():
    loads = [("U1", ["1"]), ("U2", ["1"]), ("J1", ["1"])]
    by_ref, _, err = _assign_currents(
        loads, {}, total_current_a=None, per_load_current_a=0.25,
        current_hints=None, distribution="per_component")
    assert err is None
    assert by_ref == {"U1": 0.25, "U2": 0.25, "J1": 0.25}


def test_hints_match_refdes_or_value_and_the_total_covers_the_remainder():
    loads = [("U1", ["1"]), ("U2", ["1"]), ("U3", ["1"])]
    values = {"U1": "STM32L451CETx", "U2": "SN74LVC1G00", "U3": "TPS22917"}
    by_ref, warns, err = _assign_currents(
        loads, values, total_current_a=1.0, per_load_current_a=None,
        current_hints={"(?i)stm32": 0.6, "^U3$": 0.1},
        distribution="per_component")
    assert err is None and warns == []
    assert by_ref["U1"] == pytest.approx(0.6)     # matched by value
    assert by_ref["U3"] == pytest.approx(0.1)     # matched by refdes
    assert by_ref["U2"] == pytest.approx(0.3)     # the remainder


def test_hints_exceeding_the_total_is_an_error_not_a_clamp():
    loads = [("U1", ["1"]), ("U2", ["1"])]
    by_ref, _, err = _assign_currents(
        loads, {}, total_current_a=0.5, per_load_current_a=None,
        current_hints={"^U1$": 0.9}, distribution="per_component")
    assert by_ref == {}
    assert "exceeds total_current_a" in err


def test_fully_hinted_rail_warns_about_the_unassigned_remainder():
    loads = [("U1", ["1"])]
    by_ref, warns, err = _assign_currents(
        loads, {}, total_current_a=1.0, per_load_current_a=None,
        current_hints={"^U1$": 0.4}, distribution="per_component")
    assert err is None
    assert by_ref == {"U1": 0.4}
    assert any("unassigned" in w for w in warns)


# --- worst_case_pad strategy ------------------------------------------------


def test_worst_case_pad_picks_the_highest_resistance_pad(tmp_path):
    """The remotest pad is chosen by *resistance*, from a real solve — the far
    end of the run, not the first pad that happens to be a consumer."""
    pcb = _simple_rail(tmp_path / "b.kicad_pcb", length=20.0)
    got = discover_rail_sinks(pcb, "^VOUT$", total_current_a=2.0,
                              strategy="worst_case_pad")
    assert got["ok"], got
    rail = got["rails"][0]
    assert rail["discovery_method"] == "worst_case_pad"
    assert rail["worst_case_pad"]["ref"] == "J1"    # x=20, the far end
    assert rail["worst_case_pad"]["candidates_probed"] == 4
    assert rail["sinks"] == [{"ref": "J1", "pad": "1", "current_a": 2.0}]
    # It says what it is. A worst-case probe is not a consumer inventory.
    assert any("WORST-CASE PROBE" in w for w in rail["warnings"])


def test_worst_case_pad_beats_the_consumer_rule_on_a_load_less_rail(tmp_path):
    """The reason `buck_5v_2a` uses it: a regulator board whose 5 V goes
    nowhere on-board has no annotated consumer, so the consumer rule cannot
    measure it — but there is still copper whose IR drop is worth grading."""
    pads = [("U1", "REG", "1", 0.0, 0.0, "VOUT"),
            ("C1", "22uF", "1", 25.0, 0.0, "VOUT")]
    pcb = _pdn_board(tmp_path / "b.kicad_pcb", pads=pads,
                     tracks=[(0.0, 0.0, 25.0, 0.0)], track_width_mm=0.15)
    assert not discover_rail_sinks(pcb, "^VOUT$", total_current_a=2.0)["ok"]
    got = discover_rail_sinks(pcb, "^VOUT$", total_current_a=2.0,
                              strategy="worst_case_pad")
    assert got["ok"], got
    assert got["rails"][0]["sinks"][0]["ref"] == "C1"


def test_worst_case_pad_needs_a_current(tmp_path):
    pcb = _simple_rail(tmp_path / "b.kicad_pcb")
    got = discover_rail_sinks(pcb, "^VOUT$", strategy="worst_case_pad")
    assert not got["ok"]
    assert "needs the rail current" in got["error"]


def test_worst_case_pad_on_an_unrouted_rail_fails_loudly(tmp_path):
    """No copper ⇒ no reachable pad ⇒ error. Drop-on-an-unrouted-rail is
    zero, which would otherwise pass every budget ever written."""
    pcb = _pdn_board(
        tmp_path / "b.kicad_pcb",
        pads=[("U1", "REG", "1", 0.0, 0.0, "VOUT"),
              ("J1", "CONN", "1", 20.0, 0.0, "VOUT")],
        tracks=[])
    got = discover_rail_sinks(pcb, "^VOUT$", total_current_a=2.0,
                              strategy="worst_case_pad")
    assert not got["ok"]
    assert "unrouted" in got["error"]


# --- analyze_pdn / analyze_all_power_rails wiring ---------------------------


def test_analyze_pdn_discover_mode_end_to_end(tmp_path):
    """Thin trace fails the budget, fat trace passes — same rail, same current,
    so the assertion is monotone in how much copper the board gave it."""
    thin = _simple_rail(tmp_path / "thin.kicad_pcb", width_mm=0.15)
    fat = _simple_rail(tmp_path / "fat.kicad_pcb", width_mm=2.0)
    spec = {"net_pattern": "^VOUT$", "total_current_a": 2.0,
            "rail_voltage_v": 5.0, "max_drop_pct": 2.0}
    bad = analyze_pdn(thin, discover=spec)
    good = analyze_pdn(fat, discover=spec)
    assert bad["ok"] and good["ok"]
    assert not bad["all_within_budget"]
    assert good["all_within_budget"]
    assert bad["worst"]["voltage_drop_mv"] > good["worst"]["voltage_drop_mv"]
    # The classification travels with the result, so the verdict is auditable.
    assert bad["discovery"]["rails"][0]["pads"]


def test_analyze_pdn_rejects_both_load_and_discover(tmp_path):
    pcb = _simple_rail(tmp_path / "b.kicad_pcb")
    got = analyze_pdn(pcb, {"net": "VOUT", "sinks": []},
                      discover={"net_pattern": "^VOUT$"})
    assert not got["ok"]
    assert "not both" in got["error"]


def test_analyze_pdn_needs_one_of_them(tmp_path):
    pcb = _simple_rail(tmp_path / "b.kicad_pcb")
    got = analyze_pdn(pcb)
    assert not got["ok"]
    assert "either load=" in got["error"]


def test_analyze_pdn_discover_refuses_an_ambiguous_pattern(tmp_path):
    """One rail per call. A pattern hitting two rails is an error naming both,
    because silently analyzing the first would grade the wrong net."""
    pcb = _pdn_board(
        tmp_path / "b.kicad_pcb",
        pads=[("U1", "REG", "1", 0.0, 0.0, "VOUT"),
              ("J1", "CONN", "1", 20.0, 0.0, "VOUT"),
              ("U2", "REG", "1", 0.0, 5.0, "VOUT2"),
              ("J2", "CONN", "1", 20.0, 5.0, "VOUT2")],
        tracks=[(0.0, 0.0, 20.0, 0.0), (0.0, 5.0, 20.0, 5.0, "VOUT2")])
    got = analyze_pdn(pcb, discover={"net_pattern": "VOUT.*",
                                     "total_current_a": 1.0})
    assert not got["ok"]
    assert "analyzes one rail" in got["error"]
    assert "VOUT2" in got["error"]


def test_explicit_sink_path_is_unchanged(tmp_path):
    """The pre-SR-653 API, byte for byte: no discovery block, same numbers."""
    pcb = _simple_rail(tmp_path / "b.kicad_pcb")
    load = {"net": "VOUT", "source": {"ref": "U1", "pad": "1"},
            "sinks": [{"ref": "J1", "pad": "1", "current_a": 2.0}],
            "rail_voltage_v": 5.0, "max_drop_pct": 2.0}
    got = analyze_pdn(pcb, load)
    assert got["ok"] and "discovery" not in got
    disc = analyze_pdn(pcb, discover={"net_pattern": "^VOUT$",
                                      "total_current_a": 2.0,
                                      "rail_voltage_v": 5.0,
                                      "max_drop_pct": 2.0})
    assert (disc["worst"]["voltage_drop_mv"]
            == got["worst"]["voltage_drop_mv"])


def test_all_power_rails_discover_expands_one_pattern_to_many(tmp_path):
    pcb = _pdn_board(
        tmp_path / "b.kicad_pcb",
        pads=[("U1", "REG", "1", 0.0, 0.0, "VOUT"),
              ("J1", "CONN", "1", 20.0, 0.0, "VOUT"),
              ("U2", "REG", "1", 0.0, 5.0, "VOUT2"),
              ("J2", "CONN", "1", 20.0, 5.0, "VOUT2")],
        tracks=[(0.0, 0.0, 20.0, 0.0), (0.0, 5.0, 20.0, 5.0, "VOUT2")])
    got = analyze_all_power_rails(
        pcb, discover={"net_pattern": "^VOUT2?$", "per_load_current_a": 1.0,
                       "rail_voltages": {"VOUT": 5.0, "VOUT2": 5.0}})
    assert got["ok"], got
    assert [r["net"] for r in got["rails"]] == ["VOUT", "VOUT2"]
    assert all(r["ok"] for r in got["rails"])
    assert len(got["discovery"]) == 1


def test_all_power_rails_discovery_failure_is_a_failed_rail(tmp_path):
    """A pattern matching nothing must sink `all_within_budget`, not vanish
    from the batch leaving a clean roll-up behind."""
    pcb = _simple_rail(tmp_path / "b.kicad_pcb")
    got = analyze_all_power_rails(
        pcb, discover={"net_pattern": "^VCORE$", "total_current_a": 1.0})
    assert got["ok"]                      # the batch call itself ran
    assert not got["all_within_budget"]
    assert got["rails"] and not got["rails"][0]["ok"]
    assert "matched none" in got["rails"][0]["error"]


def test_all_power_rails_needs_currents_or_discover(tmp_path):
    pcb = _simple_rail(tmp_path / "b.kicad_pcb")
    got = analyze_all_power_rails(pcb)
    assert not got["ok"]
    assert "either currents=" in got["error"]


def test_all_power_rails_explicit_currents_win_over_discovery(tmp_path):
    """A net declared both ways is analyzed once, from the explicit sinks, and
    the dropped discovery says so rather than disappearing."""
    pcb = _simple_rail(tmp_path / "b.kicad_pcb")
    got = analyze_all_power_rails(
        pcb,
        {"VOUT": [{"ref": "J1", "pad": "1", "current_a": 0.1}]},
        discover={"net_pattern": "^VOUT$", "total_current_a": 2.0},
        rail_voltages={"VOUT": 5.0})
    assert got["ok"], got
    assert len([r for r in got["rails"] if r.get("net") == "VOUT"]) == 1
    dropped = got["discovery"][0]["rails"][0]["warnings"]
    assert any("explicit sinks win" in w for w in dropped)


# --- #160: a net's own name is a usable pattern ------------------------------


def _plus_rail_board(path: Path) -> Path:
    """`+3V3`, `+5V` and two `VDD*` rails, each a source and one connector."""
    rows = [("+3V3", 0.0), ("+5V", 5.0), ("VDD_A", 10.0), ("VDD_B", 15.0)]
    pads, tracks = [], []
    for i, (net, y) in enumerate(rows, start=1):
        pads += [(f"U{i}", "REG", "1", 0.0, y, net),
                 (f"J{i}", "CONN", "1", 20.0, y, net)]
        tracks.append((0.0, y, 20.0, y, net))
    return _pdn_board(path, pads=pads, tracks=tracks)


def _call(tool: str, args: dict) -> dict:
    import kicad_mcp.server as S
    res = asyncio.run(S.mcp._tool_manager.call_tool(tool, args))
    if not isinstance(res, dict):                     # content-block form
        res = json.loads(res[0].text)
    return res


def test_resolve_net_pattern_modes():
    names = ["+3V3", "+3V3_AUX", "+5V", "/power/+1V8", "A+B", "AB", "VOUT",
             "VOUT2"]
    # not a regex, and a net: that net only — not +3V3_AUX
    assert _resolve_net_pattern("+3V3", names) == (
        ["+3V3"], "exact_name", None)
    # not a regex, not a whole net name: literal text, re.search
    assert _resolve_net_pattern("+1V8", names)[:2] == (
        ["/power/+1V8"], "literal")
    # a regex whose own reading misses the net it spells: the net
    assert _resolve_net_pattern("/power/+1V8", names) == (
        ["/power/+1V8"], "exact_name", None)
    assert _resolve_net_pattern("A+B", names) == (["A+B"], "exact_name", None)
    # a net's own name wins over its regex reading when no mode is given
    assert _resolve_net_pattern("VOUT", names) == (
        ["VOUT"], "exact_name", None)
    # ... and a string that is no net's whole name keeps re.search semantics
    assert _resolve_net_pattern("VOU", names) == (
        ["VOUT", "VOUT2"], "regex", None)
    assert _resolve_net_pattern(r"^\+3V3$", names) == (["+3V3"], "regex", None)
    # neither
    got, mode, err = _resolve_net_pattern("VDD(", names)
    assert got == [] and mode == "literal" and err


def test_resolve_net_pattern_explicit_modes():
    names = ["+3V3", "+3V3_AUX", "/power/+3V3", "VOUT", "VOUT_FB"]
    assert _resolve_net_pattern("VOUT", names, "regex") == (
        ["VOUT", "VOUT_FB"], "regex", None)
    assert _resolve_net_pattern("VOUT", names, "exact_name") == (
        ["VOUT"], "exact_name", None)
    assert _resolve_net_pattern("VOUT", names, "literal") == (
        ["VOUT", "VOUT_FB"], "literal", None)
    # literal is a substring search even when the string is a net's name
    assert _resolve_net_pattern("+3V3", names, "literal") == (
        ["+3V3", "+3V3_AUX", "/power/+3V3"], "literal", None)
    # exact_name never widens: a fragment of a name is no net
    assert _resolve_net_pattern("VOU", names, "exact_name") == (
        [], "exact_name", None)
    # an explicit regex that does not compile is not quietly read as text
    got, mode, err = _resolve_net_pattern("+3V3", names, "regex")
    assert got == [] and mode == "regex" and "nothing to repeat" in err


def _vout_and_feedback_board(path: Path) -> Path:
    """`VOUT` and `VOUT_FB`: the rail and a net whose name starts with it."""
    return _pdn_board(
        path,
        pads=[("U1", "REG", "1", 0.0, 0.0, "VOUT"),
              ("J1", "CONN", "1", 20.0, 0.0, "VOUT"),
              ("U2", "REG", "1", 0.0, 5.0, "VOUT_FB"),
              ("J2", "CONN", "1", 20.0, 5.0, "VOUT_FB")],
        tracks=[(0.0, 0.0, 20.0, 0.0), (0.0, 5.0, 20.0, 5.0, "VOUT_FB")])


def test_exact_net_name_wins_over_the_regex_reading(tmp_path):
    """`VOUT` on a board with `VOUT` and `VOUT_FB` is `VOUT`, not an
    ambiguity (#160, owner decision): the caller typed a net's name."""
    pcb = _vout_and_feedback_board(tmp_path / "b.kicad_pcb")
    spec = {"net_pattern": "VOUT", "total_current_a": 1.0,
            "strategy": "worst_case_pad"}
    got = analyze_pdn(pcb, discover=spec)
    assert got["ok"], got
    assert got["net"] == "VOUT"
    assert got["discovery"]["matched_nets"] == ["VOUT"]
    assert got["discovery"]["pattern_mode"] == "exact_name"
    batch = analyze_all_power_rails(pcb, {}, discover=spec)
    assert [r["net"] for r in batch["rails"]] == ["VOUT"]


def test_explicit_regex_mode_still_matches_both(tmp_path):
    """`pattern_mode="regex"` is the way to ask for every net the name
    matches: the batch analyzes both, the one-rail entry point refuses."""
    pcb = _vout_and_feedback_board(tmp_path / "b.kicad_pcb")
    spec = {"net_pattern": "VOUT", "pattern_mode": "regex",
            "total_current_a": 1.0, "strategy": "worst_case_pad"}
    found = discover_rail_sinks(pcb, "VOUT", pattern_mode="regex",
                                total_current_a=1.0,
                                strategy="worst_case_pad")
    assert found["matched_nets"] == ["VOUT", "VOUT_FB"]
    assert found["pattern_mode"] == "regex"
    batch = analyze_all_power_rails(pcb, {}, discover=spec)
    assert [r["net"] for r in batch["rails"]] == ["VOUT", "VOUT_FB"]
    one = analyze_pdn(pcb, discover=spec)
    assert not one["ok"]
    assert "analyzes one rail" in one["error"]
    assert "VOUT_FB" in one["error"]


def test_explicit_regex_mode_through_the_tool(tmp_path):
    pcb = _vout_and_feedback_board(tmp_path / "b.kicad_pcb")
    base = {"net_pattern": "VOUT", "total_current_a": 1.0,
            "strategy": "worst_case_pad"}
    auto = _call("analyze_all_power_rails_tool", {
        "pcb_path": str(pcb), "discover": base})
    assert [r["net"] for r in auto["rails"]] == ["VOUT"]
    both = _call("analyze_all_power_rails_tool", {
        "pcb_path": str(pcb), "discover": {**base, "pattern_mode": "regex"}})
    assert [r["net"] for r in both["rails"]] == ["VOUT", "VOUT_FB"]


def test_unknown_pattern_mode_is_refused(tmp_path):
    pcb = _vout_and_feedback_board(tmp_path / "b.kicad_pcb")
    got = analyze_pdn(pcb, discover={
        "net_pattern": "VOUT", "pattern_mode": "glob",
        "total_current_a": 1.0})
    assert not got["ok"]
    assert "unknown pattern_mode 'glob'" in got["error"]
    assert "exact_name" in got["error"]


def test_hint_that_is_not_a_regex_is_read_literally():
    """`current_hints` keys take the same reading: a value such as `C++` or a
    `+`-leading name must not raise out of the current assignment."""
    by_ref, _w, err = _assign_currents(
        [("U1", ["1"]), ("U2", ["1"])], {"U1": "+AMP", "U2": "MCU"},
        total_current_a=1.0, per_load_current_a=None,
        current_hints={"+AMP": 0.75}, distribution="per_component")
    assert err is None
    assert by_ref == pytest.approx({"U1": 0.75, "U2": 0.25})


@pytest.mark.parametrize("pattern,nets,mode", [
    ("+3V3", ["+3V3"], "exact_name"),
    ("+5V", ["+5V"], "exact_name"),
    ("VDD.*", ["VDD_A", "VDD_B"], "regex"),
])
def test_all_power_rails_tool_takes_a_rail_name_or_a_pattern(
        tmp_path, pattern, nets, mode):
    """Through the MCP tool: the issue's repro returned `error_type:
    internal` / "nothing to repeat at position 0" for `+3V3`."""
    pcb = _plus_rail_board(tmp_path / "b.kicad_pcb")
    got = _call("analyze_all_power_rails_tool", {
        "pcb_path": str(pcb),
        "discover": {"net_pattern": pattern, "total_current_a": 0.3,
                     "strategy": "worst_case_pad"}})
    assert got["ok"], got
    assert "error_type" not in got
    assert [r["net"] for r in got["rails"]] == nets
    assert all(r["ok"] for r in got["rails"])
    assert all(r["worst"]["voltage_drop_mv"] > 0 for r in got["rails"])


def test_analyze_pdn_tool_takes_an_unescaped_plus_rail(tmp_path):
    pcb = _plus_rail_board(tmp_path / "b.kicad_pcb")
    got = _call("analyze_pdn_tool", {
        "pcb_path": str(pcb),
        "discover": {"net_pattern": "+3V3", "total_current_a": 0.3,
                     "strategy": "worst_case_pad"}})
    assert got["ok"], got
    assert got["net"] == "+3V3"
    assert got["discovery"]["pattern_mode"] == "exact_name"


@pytest.mark.parametrize("tool", ["analyze_all_power_rails_tool",
                                  "analyze_pdn_tool"])
def test_invalid_pattern_is_a_clean_refusal_through_the_tool(tmp_path, tool):
    """Neither a regex nor a net: `ok: false` with a reason naming the
    pattern and the board's nets — not `error_type: "internal"`."""
    pcb = _plus_rail_board(tmp_path / "b.kicad_pcb")
    got = _call(tool, {
        "pcb_path": str(pcb),
        "discover": {"net_pattern": "VDD(", "total_current_a": 0.3}})
    assert got.get("error_type") != "internal", got
    if tool == "analyze_pdn_tool":
        assert not got["ok"]
        error = got["error"]
    else:
        assert not got["all_within_budget"]
        failed = [r for r in got["rails"] if not r["ok"]]
        assert len(failed) == len(got["rails"]) == 1
        error = failed[0]["error"]
    assert "'VDD('" in error
    assert "not a valid regular expression" in error
    assert "+3V3" in error and "VDD_A" in error
