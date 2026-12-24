"""SR-3256 — the eval grader's pin-role intent layer and schematic-to-board parity.

Two new layers, each proven both ways: it PASSES a good project and FAILS a
planted wrong one, and the failure names the assertion that should catch it.

* ``L2_roles`` (``evals/intent_roles.py``) — pure over a netlist, so the good
  side is the connectivity of six designs that passed (``evals/fixtures/
  intent_roles/netlists.json``, one per role file) and the wrong side is the
  same netlist with one wire moved: SWDIO and SWCLK swapped at the header, FB
  tied to the output, D+ on the bridge's D- pin, a rail with no capacitor.
* ``parity`` (``evals/board_parity.py``) — the pure comparison on SR-1905's
  one-board-two-dialects pair, then the real thing through kicad-cli on the
  committed ``repair_drc`` seed project and on copies with a pad re-netted and
  a footprint deleted.
"""
from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
EVALS = REPO_ROOT / "evals"
sys.path.insert(0, str(EVALS))

import board_parity  # noqa: E402 — evals/ is not a package; imported off sys.path
import grade  # noqa: E402 — same
import intent_roles  # noqa: E402 — same

from kicad_mcp.authoring.pcb import board_schematic_sync as bss  # noqa: E402
from kicad_mcp.authoring.pcb import schematic_parity_sync as sps  # noqa: E402

NETLISTS = json.loads((EVALS / "fixtures" / "intent_roles" / "netlists.json").read_text())
DATA = Path(__file__).parent / "datasets" / "net_dialects_1905"
PAIR = pytest.mark.parametrize(
    "pcb", [DATA / "boxed_pad_routed.emitted.kicad_pcb",
            DATA / "boxed_pad_routed.kicad10.kicad_pcb"], ids=["emitted", "kicad10"])
SEED = EVALS / "fixtures" / "repair_drc_seed" / "project"
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")


# --- netlist fixtures -----------------------------------------------------------

def _root(nets: dict[str, str]) -> ET.Element:
    """``{net: "REF.PIN|name|type ..."}`` as the ``kicadxml`` tree KiCad exports."""
    root = ET.Element("export")
    comps, nets_el = ET.SubElement(root, "components"), ET.SubElement(root, "nets")
    seen = set()
    for name, tokens in nets.items():
        net = ET.SubElement(nets_el, "net", name=name)
        for token in tokens.split():
            pin, pname, ptype = [*token.split("|"), "", ""][:3]
            ref, num = pin.split(".", 1)
            if ref not in seen:
                seen.add(ref)
                ET.SubElement(comps, "comp", ref=ref)
            ET.SubElement(net, "node", ref=ref, pin=num, pinfunction=pname,
                          pintype=ptype or "passive")
    return root


def _move(nets: dict, pin: str, dst: str) -> dict:
    """``nets`` with the token of ``pin`` (``"J2.4"``) moved onto net ``dst``."""
    out, token = {}, None
    for name, tokens in nets.items():
        keep = []
        for t in tokens.split():
            if t.split("|")[0] == pin:
                token = t
            else:
                keep.append(t)
        out[name] = " ".join(keep)
    assert token is not None, f"{pin} is not in the fixture"
    out[dst] = (out.get(dst, "") + " " + token).strip()
    return {n: t for n, t in out.items() if t}


def _drop(nets: dict, *refs: str) -> dict:
    """``nets`` without the parts ``refs``."""
    out = {name: " ".join(t for t in tokens.split()
                          if t.split(".", 1)[0] not in refs)
           for name, tokens in nets.items()}
    return {n: t for n, t in out.items() if t}


def _swap(nets: dict, a: str, b: str) -> dict:
    """``nets`` with pins ``a`` and ``b`` exchanged between their nets."""
    where = {t.split("|")[0]: n for n, ts in nets.items() for t in ts.split()}
    return _move(_move(nets, a, where[b]), b, where[a])


def _rename(nets: dict, old: str, new: str) -> dict:
    return {(new if n == old else n): t for n, t in nets.items()}


def _roles(name: str) -> list[dict]:
    return intent_roles.load_roles(f"goldens/{name}.roles.json", EVALS)


def _failed(name: str, nets: dict) -> set[str]:
    result = intent_roles.evaluate(_root(nets), _roles(name))
    assert result["pass"] is not bool(result["failed"])
    return {f["id"] for f in result["failed"]}


# --- every role file passes the design it was written against --------------------

@pytest.mark.parametrize("name", sorted(n for n in NETLISTS if n != "_comment"))
def test_role_file_passes_a_good_design_with_nothing_skipped(name):
    result = intent_roles.evaluate(_root(NETLISTS[name]), _roles(name))
    assert result["failed"] == []
    assert result["pass"] is True
    assert result["not_assessed"] == [], "a good fixture exercises every assertion"
    assert result["asserted"] == len(_roles(name))
    assert result["ground_nets"] == ["GND"]


@pytest.mark.parametrize("name", sorted(n for n in NETLISTS if n != "_comment"))
def test_role_files_use_only_keys_a_check_reads(name):
    assert intent_roles.lint_roles(_roles(name)) == []


def test_the_seven_scenarios_carry_a_role_file_and_lint_clean():
    wanted = {"mcu_blink_swd", "buck_5v_2a", "ldo_breakout", "connector_constrained",
              "connector_elicited", "usb_hs_si", "soc_bringup_straps"}
    for sid in sorted(wanted):
        scenario = json.loads((EVALS / "scenarios" / f"{sid}.json").read_text())
        roles = scenario["rubric"]["intent"]["roles"]
        assert (EVALS / roles).is_file(), sid
        assert "parity" in scenario["rubric"], sid
        assert grade.validate_scenario(scenario) == [], sid


def test_every_scenario_with_parity_lints_clean_and_seeded_ones_say_why():
    """Parity is on wherever a schematic AND a board are delivered. The seeded
    scenarios allow ``renamed`` because their seed project predates SR-1974 (the
    seed's own board says ``DISCH`` where its schematic says ``/DISCH``); a
    merged or split net, or a part on one side only, still fails them."""
    with_parity = {}
    for path in sorted((EVALS / "scenarios").glob("*.json")):
        scenario = json.loads(path.read_text())
        assert grade.validate_scenario(scenario) == [], path.name
        if "parity" in scenario["rubric"]:
            with_parity[scenario["id"]] = scenario["rubric"]["parity"]
    assert {s for s, p in with_parity.items() if p} == {"repair_drc", "fab_release_jlcpcb"}
    assert all(p == {"allow": ["renamed"]} for p in with_parity.values() if p)
    assert len(with_parity) == 16


# --- mcu_blink_swd ---------------------------------------------------------------

MCU = NETLISTS["mcu_blink_swd"]


def test_mcu_swapped_swd_lines_fail_both_swd_assertions():
    assert _failed("mcu_blink_swd", _swap(MCU, "J2.2", "J2.4")) == {
        "swdio_on_header", "swclk_on_header"}


def test_mcu_one_cap_per_supply_pin_but_no_bulk_fails_decoupling():
    assert _failed("mcu_blink_swd", _drop(MCU, "C3", "C4")) == {
        "mcu_supply_pins_decoupled"}


def test_mcu_led_without_a_resistor_fails_even_with_a_pulldown_on_ground():
    """GPIO -> LED -> GND. R2 (the BOOT0 pull-down) still shares GND with the
    LED's cathode; a search that walked through ground would find it."""
    nets = _move(_drop(MCU, "R1"), "D1.2", "LED_DRV")
    assert _failed("mcu_blink_swd", nets) == {"led_has_series_resistor"}


def test_mcu_led_not_on_the_mcu_fails():
    assert _failed("mcu_blink_swd", _move(MCU, "U1.10", "PA4_FLOATING")) == {
        "led_on_a_gpio"}


def test_mcu_reset_and_vtref_off_the_header_fail():
    assert _failed("mcu_blink_swd", _move(MCU, "J2.10", "NC_RST")) == {"nrst_on_header"}
    assert _failed("mcu_blink_swd", _move(MCU, "J2.1", "NC_VTREF")) == {
        "header_vtref_on_mcu_supply"}


def _generic_header(nets: dict) -> dict:
    """The SWD header drawn with a generic 2x5 symbol: pin names ``Pin_N``."""
    return {n: " ".join(re.sub(r"^(J2\.(\d+))\|[^|]*", r"\1|Pin_\2", t)
                        for t in ts.split()) for n, ts in nets.items()}


def test_mcu_generic_2x5_header_is_graded_by_cortex_debug_pin_number():
    good = _generic_header(MCU)
    assert _failed("mcu_blink_swd", good) == set()
    assert _failed("mcu_blink_swd", _swap(good, "J2.2", "J2.4")) == {
        "swdio_on_header", "swclk_on_header"}


def test_mcu_without_a_ten_pin_connector_fails_rather_than_skips():
    failed = _failed("mcu_blink_swd", _drop(MCU, "J2"))
    assert {"swdio_on_header", "swclk_on_header", "nrst_on_header",
            "header_vtref_on_mcu_supply", "header_ground"} <= failed


# --- buck_5v_2a ------------------------------------------------------------------

BUCK = NETLISTS["buck_5v_2a"]


def test_buck_fb_tied_straight_to_the_output_fails_the_divider():
    assert _failed("buck_5v_2a", _move(BUCK, "U1.5", "VOUT")) == {
        "feedback_divider_bottom"}


def test_buck_divider_top_on_the_input_rail_fails():
    assert _failed("buck_5v_2a", _move(BUCK, "R1.1", "VIN")) == {
        "feedback_divider_top_on_output"}


def test_buck_without_output_capacitors_fails():
    """C9 (feed-forward, VOUT to FB) stays: a capacitor on the net that does
    not go to ground is not an output capacitor."""
    assert _failed("buck_5v_2a", _drop(BUCK, "C6", "C7", "C8")) == {"output_capacitor"}


def test_buck_undecoupled_vcc_and_misplaced_bootstrap_fail():
    assert _failed("buck_5v_2a", _drop(BUCK, "C5")) == {
        "ic_supply_pins_decoupled", "input_pins_decoupled_by_name"}
    assert _failed("buck_5v_2a", _move(BUCK, "C4.2", "GND")) == {
        "bootstrap_capacitor_to_switch_node"}


def test_buck_inductor_off_the_ic_fails_the_structural_anchor():
    assert "inductor_on_switch_node" in _failed("buck_5v_2a", _move(BUCK, "U1.8", "NC_SW"))


def test_buck_part_that_names_fb_differently_is_skipped_not_failed():
    """The pin vocabulary is open; an unrecognised name must not fail a design
    that follows the prompt. It is reported, and the anchors still assert."""
    nets = {n: t.replace("U1.5|FB|", "U1.5|ERRAMP|") for n, t in BUCK.items()}
    result = intent_roles.evaluate(_root(nets), _roles("buck_5v_2a"))
    assert result["pass"] is True
    assert result["not_assessed"] == ["feedback_divider_bottom",
                                      "feedback_divider_top_on_output"]
    assert result["asserted"] == 5


# --- ldo_breakout ----------------------------------------------------------------

LDO = NETLISTS["ldo_breakout"]


def test_ldo_missing_cc_pulldown_and_floating_vbus_pin_fail():
    assert _failed("ldo_breakout", _drop(LDO, "R1")) == {"usb_cc_terminated"}
    assert _failed("ldo_breakout", _move(LDO, "J1.B9", "NC_VBUS")) == {
        "usb_vbus_feeds_an_ic"}


def test_ldo_output_header_wired_to_vbus_fails():
    """The header carries 5 V straight from the receptacle, bypassing the LDO."""
    assert _failed("ldo_breakout", _move(LDO, "J2.1", "VBUS")) == {
        "output_header_fed_by_an_ic"}


def test_ldo_without_its_output_capacitor_fails():
    assert _failed("ldo_breakout", _drop(LDO, "C2")) == {
        "ic_supply_pins_decoupled", "regulator_caps_by_name"}


# --- usb_uart (connector_constrained / connector_elicited) ------------------------

UART = NETLISTS["usb_uart"]


def test_uart_data_lines_swapped_at_the_bridge_fail():
    assert _failed("usb_uart", _swap(UART, "U1.5", "U1.6")) == {
        "usb_dp_not_on_a_dm_pin", "usb_dm_not_on_a_dp_pin"}


def test_uart_one_dp_pin_of_the_receptacle_unwired_fails():
    assert _failed("usb_uart", _move(UART, "J1.B6", "NC_DP")) == {"usb_dp_reaches_an_ic"}


def test_uart_cts_not_broken_out_fails_by_count_and_by_name():
    assert _failed("usb_uart", _move(UART, "J2.5", "GND")) == {
        "four_signals_on_header", "bridge_cts_on_header"}


def test_uart_bridge_regulator_pin_without_a_capacitor_fails():
    assert _failed("usb_uart", _drop(UART, "C4")) == {"ic_supply_pins_decoupled"}


# --- usb_hs_si -------------------------------------------------------------------

USB_HS = NETLISTS["usb_hs_si"]


def test_usb_hs_bus_bit_missing_from_the_header_fails_the_named_net():
    """J3's seven strobe pins keep the pin COUNT above eight, so only the
    named-net assertion sees that D3 no longer reaches a header."""
    assert _failed("usb_hs_si", _move(USB_HS, "J2.4", "GND")) == {"bus_nets_named_d0_d7"}


def test_usb_hs_misnamed_bus_net_fails():
    assert _failed("usb_hs_si", _rename(USB_HS, "D7", "DATA7")) == {"bus_nets_named_d0_d7"}


def test_usb_hs_pair_named_the_wrong_way_round_fails_both_name_assertions():
    nets = _rename(_rename(_rename(USB_HS, "USB_DP", "X"), "USB_DM", "USB_DP"), "X", "USB_DM")
    assert _failed("usb_hs_si", nets) == {"usb_dp_net_named", "usb_dm_net_named"}


def test_usb_hs_pair_swapped_at_the_controller_fails():
    assert {"usb_dp_not_on_a_dm_pin", "usb_dm_not_on_a_dp_pin"} <= _failed(
        "usb_hs_si", _swap(USB_HS, "U1.6", "U1.7"))


def test_usb_hs_core_rail_without_its_capacitor_fails():
    assert _failed("usb_hs_si", _drop(USB_HS, "C8")) == {"ic_supply_pins_decoupled"}


# --- soc_bringup_straps ----------------------------------------------------------

SOC = NETLISTS["soc_bringup_straps"]


def test_soc_en_without_a_pullup_fails():
    assert _failed("soc_bringup_straps", _drop(SOC, "R3")) == {"en_pulled_up"}


def test_soc_buttons_on_the_wrong_pins_fail():
    assert _failed("soc_bringup_straps", _move(SOC, "SW1.1", "NC_BOOT")) == {
        "boot_button_on_io0"}
    assert _failed("soc_bringup_straps", _move(SOC, "SW2.1", "BOOT_IO0")) == {
        "reset_button_on_en"}


def test_soc_rail_without_capacitors_and_unterminated_cc_fail():
    assert _failed("soc_bringup_straps", _drop(SOC, "C7", "C8", "C9")) == {
        "ic_supply_pins_decoupled"}
    assert _failed("soc_bringup_straps", _drop(SOC, "R2")) == {"usb_cc_terminated"}


# --- the engine ------------------------------------------------------------------

def test_a_role_file_with_nothing_assessed_fails_never_passes_vacuously():
    roles = [{"id": "x", "check": "tied", "kinds": ["capacitor"], "if_absent": "skip",
              "pin": {"kind": "ic", "pin": "^NO_SUCH_PIN$"}}]
    result = intent_roles.evaluate(_root(BUCK), roles)
    assert result["pass"] is False
    assert result["not_assessed"] == ["x"] and result["asserted"] == 0
    assert "no assertion could be assessed" in result["error"]


def test_an_absent_subject_fails_unless_the_assertion_says_skip():
    absent = {"check": "on_ground", "pin": {"kind": "ic", "pin": "^NO_SUCH_PIN$"}}
    assert intent_roles.evaluate(_root(BUCK), [absent])["pass"] is False
    present = {"check": "on_ground", "pin": {"kind": "ic", "pin": "^GND$"}}
    result = intent_roles.evaluate(_root(BUCK), [present, {**absent, "if_absent": "skip"}])
    assert result["pass"] is True and result["asserted"] == 1


def test_series_search_does_not_continue_through_ground_or_a_rail():
    nl = intent_roles.Netlist(_root(MCU))
    through = {"kinds": ["resistor", "capacitor"], "max": 3}
    assert nl.reach("GND", through) == {"GND"}
    assert nl.reach("+3V3", through) == {"+3V3"}
    assert nl.reach("LED_A", {"kinds": ["resistor"], "max": 1}) == {"LED_A", "LED_DRV"}


def test_lint_names_a_misspelt_key_and_grade_roles_refuses_the_file(tmp_path):
    roles = [{"id": "x", "check": "tied", "kinds": ["capacitor"],
              "pin": {"kind": "ic", "pin_typ": ["power_in"]}, "quantifer": "any"},
             {"id": "y", "check": "conected"}]
    assert intent_roles.lint_roles(roles) == [
        "[0:x].quantifer", "[0:x].pin.pin_typ", "[1:y].check='conected'"]
    result = intent_roles.grade_roles(tmp_path / "x.kicad_sch", {"roles": roles}, EVALS)
    assert result["pass"] is False and result["unknown_keys"]


def test_grade_roles_fails_on_a_missing_role_file(tmp_path):
    result = intent_roles.grade_roles(tmp_path / "x.kicad_sch",
                                      {"roles": "goldens/nope.roles.json"}, EVALS)
    assert result["pass"] is False and "role file unreadable" in result["error"]


# --- parity: the pure comparison, both board dialects -----------------------------

def _board_pins(text: str) -> dict:
    """The board's own netted pads as a schematic would give them: in sync."""
    return {k: next(iter(v)) for k, v in sps.read_board_pad_nets(text).items()
            if next(iter(v))}


def _netlist(pin_nets: dict, single: dict | None = None) -> dict:
    single = single or {}
    every = {**pin_nets, **single}
    return {"identity": {"fields": {}, "single_pin_nets": single, "pin_nets": every},
            "comps": {r: {"value": None, "footprint": "", "sheet": None, "attrs": {}}
                      for r, _ in every},
            "duplicates": []}


def _counts(result: dict) -> dict:
    return {k: v for k, v in result["counts"].items() if v}


@PAIR
def test_parity_passes_a_board_that_carries_its_schematic(pcb):
    text = pcb.read_text()
    single = {("U1", "1"): "unconnected-(U1-Pad1)", ("U1", "3"): "unconnected-(U1-Pad3)"}
    result = board_parity.compare_parity(_netlist(_board_pins(text), single), text)
    assert result["pass"] is True and _counts(result) == {}
    assert result["pins_compared"] == 10
    assert result["single_pin_unnamed"] == 2, "an unnamed one-pin net is not a finding"


@PAIR
def test_parity_fails_a_net_the_schematic_renamed(pcb):
    text = pcb.read_text()
    pins = {k: {"Y": "Y_NEW"}.get(v, v) for k, v in _board_pins(text).items()}
    result = board_parity.compare_parity(_netlist(pins), text)
    assert result["pass"] is False and _counts(result) == {"renamed": 1}
    assert result["renamed"][0]["schematic_net"] == "Y_NEW"
    assert result["renamed"][0]["board_net"] == "Y"


@PAIR
def test_parity_fails_a_pin_the_board_has_on_another_net(pcb):
    """The schematic has R9.2 on W; the board still has it on Y. That is W
    split in two on the board AND Y holding a pin of W — an open and a short."""
    text = pcb.read_text()
    pins = {**_board_pins(text), ("R9", "2"): "W"}
    result = board_parity.compare_parity(_netlist(pins), text)
    assert result["pass"] is False
    assert _counts(result) == {"merged": 1, "split": 1, "renamed": 1}
    assert result["split"][0]["spec_net"] == "W"
    assert result["merged"][0]["emitted_net"] == "Y"


@PAIR
def test_parity_fails_a_part_on_one_side_only(pcb):
    text = pcb.read_text()
    pins = _board_pins(text)
    only_sch = board_parity.compare_parity(
        _netlist({**pins, ("C5", "1"): "Y", ("C5", "2"): "W"}), text)
    assert only_sch["pass"] is False and only_sch["missing_footprints"] == ["C5"]
    only_board = board_parity.compare_parity(
        _netlist({k: v for k, v in pins.items() if k[0] != "R9"}), text)
    assert only_board["pass"] is False and only_board["extra_footprints"] == ["R9"]


@PAIR
def test_parity_fails_a_connected_pin_its_footprint_has_no_pad_for(pcb):
    text = pcb.read_text()
    result = board_parity.compare_parity(
        _netlist({**_board_pins(text), ("U1", "99"): "Y"}), text)
    assert result["pass"] is False and result["pins_without_pad"] == ["U1.99"]


# --- parity and roles on a real project, through kicad-cli ------------------------

def _seed(tmp_path: Path) -> tuple[Path, Path]:
    work = tmp_path / "workdir"
    shutil.copytree(SEED, work)
    return work / "ne555_pwm.kicad_sch", work / "ne555_pwm.kicad_pcb"


def _renet_pad(pcb: Path, ref: str, to_net: str) -> None:
    """Move every pad of ``ref`` onto ``to_net`` — the edit an agent makes when
    it "fixes" a route by re-netting a pad on the board. The seed is in KiCad
    10's table-less dialect: a pad says ``(net "NAME")``."""
    text = pcb.read_text()
    assert f'(net "{to_net}")' in text, f"{to_net} is not a net of the seed board"
    fp = next(f for f in bss._footprints(text) if f["ref"] == ref)
    block, n = re.subn(r'\(net "[^"]+"\)', f'(net "{to_net}")',
                       text[fp["start"]:fp["end"]])
    assert n, f"{ref} has no netted pad"
    pcb.write_text(text[:fp["start"]] + block + text[fp["end"]:])


@needs_cli
def test_parity_on_the_seed_project_fails_only_on_names_it_predates(tmp_path):
    sch, pcb = _seed(tmp_path)
    strict = board_parity.grade_parity(sch, pcb)
    assert strict["checked"] is True and strict["pass"] is False
    assert _counts(strict) == {"renamed": 6}
    allowed = board_parity.grade_parity(sch, pcb, {"allow": ["renamed"]})
    assert allowed["pass"] is True and allowed["allowed"] == ["renamed"]
    assert not list(sch.parent.glob("*.net")), "grading left the workdir as it found it"


@needs_cli
def test_parity_fails_the_seed_with_a_pad_re_netted_even_with_names_allowed(tmp_path):
    sch, pcb = _seed(tmp_path)
    _renet_pad(pcb, "C2", "TIMING")
    result = board_parity.grade_parity(sch, pcb, {"allow": ["renamed"]})
    assert result["pass"] is False
    assert result["counts"]["merged"] >= 1 and result["counts"]["split"] >= 1


@needs_cli
def test_parity_fails_the_seed_with_a_footprint_deleted(tmp_path):
    sch, pcb = _seed(tmp_path)
    text = pcb.read_text()
    fp = next(f for f in bss._footprints(text) if f["ref"] == "C3")
    pcb.write_text(text[:fp["start"]] + text[fp["end"]:])
    result = board_parity.grade_parity(sch, pcb, {"allow": ["renamed"]})
    assert result["pass"] is False and result["missing_footprints"] == ["C3"]


def test_parity_reports_an_oracle_that_could_not_run_as_a_fail(tmp_path):
    result = board_parity.grade_parity(tmp_path / "nope.kicad_sch",
                                       tmp_path / "nope.kicad_pcb")
    assert result == {"pass": False, "checked": False, "error": result["error"]}


_NE555_ROLES = [
    {"id": "vcc_decoupled", "check": "tied", "kinds": ["capacitor"], "to": "ground",
     "pin": {"kind": "ic", "pin": "(?i)^VCC$"}},
    {"id": "output_on_header", "check": "connected",
     "from": {"kind": "ic", "pin": "^OUT$"}, "to": {"kind": "connector"}},
]


@needs_cli
def test_roles_run_on_a_real_schematic_through_kicad_cli(tmp_path):
    sch, _pcb = _seed(tmp_path)
    good = intent_roles.grade_roles(sch, {"roles": _NE555_ROLES}, EVALS)
    assert good["pass"] is True and good["asserted"] == 2, good
    wrong = copy.deepcopy(_NE555_ROLES)
    wrong[0]["kinds"] = ["inductor"]
    bad = intent_roles.grade_roles(sch, {"roles": wrong}, EVALS)
    assert bad["pass"] is False and [f["id"] for f in bad["failed"]] == ["vcc_decoupled"]


@needs_cli
def test_grade_run_adds_both_layers_and_a_planted_board_fails_the_card(tmp_path):
    rubric = {"process": {}, "intent": {"roles": _NE555_ROLES},
              "parity": {"allow": ["renamed"]}}
    good_dir = tmp_path / "good"
    good_dir.mkdir()
    _seed(good_dir)
    card = grade.grade_run(good_dir, {"id": "x", "rubric": rubric})
    assert card["layers"]["L2_roles"]["pass"] is True
    assert card["layers"]["parity"]["pass"] is True
    assert "L2_intent" in card["layers"], "the golden layer still reports (skipped)"

    bad_dir = tmp_path / "bad"
    bad_dir.mkdir()
    _sch, pcb = _seed(bad_dir)
    _renet_pad(pcb, "C2", "TIMING")
    card = grade.grade_run(bad_dir, {"id": "x", "rubric": rubric})
    assert card["layers"]["parity"]["pass"] is False
    assert card["pass"] is False


def test_a_rubric_without_the_new_keys_acquires_neither_layer(tmp_path):
    (tmp_path / "workdir").mkdir()
    card = grade.grade_run(tmp_path, {"id": "x", "rubric": {"process": {}}})
    assert "parity" not in card["layers"] and "L2_roles" not in card["layers"]


# --- #744: the ground-pin pattern ------------------------------------------------

@pytest.mark.parametrize(("name", "ground"), [
    ("GND", True), ("agnd", True), ("PGND1", True), ("VSSA", True), ("GND_EP", True),
    ("GNDA_2", True), ("GND_", True), ("EPAD", True), ("THERMAL_PAD", True),
    ("GNDX", False), ("GND_A!", False), ("VDD", False), ("SHIELDS", False)])
def test_ground_pin_names(name, ground):
    assert bool(intent_roles._GROUND_PIN.match(name)) is ground


def test_a_long_pin_name_does_not_hang_the_grader():
    """The old pattern doubled its time per underscore: 4 s at 26 of them. Run in
    a child so that a regression fails here instead of hanging the suite."""
    code = ("import intent_roles as r; "
            "assert not r._GROUND_PIN.match('GND' + '_' * 5000 + '!')")
    subprocess.run([sys.executable, "-c", code], cwd=EVALS, check=True, timeout=30)
