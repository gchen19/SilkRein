"""#366 — the spec-check rules that read keys, LED polarity and strip pinouts.

* a key nothing reads is named, with the key it was probably meant to be;
* the known-key lists hold every field the spec model has;
* over the dataset specs the rules find exactly the defects known to be there: three
  reversed LEDs, one pair of LDOs wired to the wrong pads, and no unread key but
  ``board.name``.
"""
from __future__ import annotations

import copy
import dataclasses
import json
from collections import Counter
from pathlib import Path

import pytest
from silkrein.authoring.authoring import spec_check_pinout, spec_check_values
from silkrein.authoring.authoring.spec_check import RULES, check_spec
from silkrein.core.authoring.board_spec import BoardSpec
from silkrein.core.authoring.isolation import IsolationSpec
from silkrein.core.authoring.pcb import spec_model
from silkrein.parts.authoring import stock_symbols

DATASETS = Path(__file__).parent / "datasets"
REFS = DATASETS / "hand_authored_references"
CORPUS = sorted({*DATASETS.rglob("spec.json"), *DATASETS.rglob("*.spec.json")})
NEW_RULES = {"spec.unknown_key": "warning", "parts.polarity_suspect": "warning",
             "parts.pinout_mismatch": "warning"}


def _ref(name: str) -> dict:
    return json.loads((REFS / name / "spec.json").read_text())


def _hits(spec: dict, rule: str) -> list[dict]:
    return [f for f in check_spec(spec, forecast=False)["findings"] if f["rule"] == rule]


SPEC = {
    "parts": [
        {"ref": "J1", "value": "IN", "footprint": "PinHeader_1x2",
         "symbol": "Connector_Generic:Conn_01x02", "at_mm": [40, 50]},
        {"ref": "R1", "value": "1k", "footprint": "0603", "at_mm": [70, 50]},
        {"ref": "D1", "value": "LED", "footprint": "0603", "symbol": "Device:LED",
         "at_mm": [100, 50]},
    ],
    "nets": [
        {"name": "+5V", "nodes": [["J1", "1"], ["R1", "1"]]},
        {"name": "LED_A", "nodes": [["R1", "2"], ["D1", "2"]]},
        {"name": "GND", "nodes": [["J1", "2"], ["D1", "1"]]},
    ],
}


def _spec(**parts_or_nets) -> dict:
    return {**copy.deepcopy(SPEC), **parts_or_nets}


def test_the_new_rules_are_registered_with_their_severity():
    assert {r: RULES[r] for r in NEW_RULES} == NEW_RULES


# --- spec.unknown_key --------------------------------------------------------------

def _mistyped(level: str, key: str) -> dict:
    spec = _spec(board={"layers": 2}, metadata={"title": "t"},
                 placement_prefs={"density": "compact"},
                 annotations=[{"text": "t", "at_mm": [1, 2]}])
    at = {"top": spec, "part": spec["parts"][1], "net": spec["nets"][1],
          "annotations": spec["annotations"][0]}.get(level)
    (spec[level] if at is None else at)[key] = "x"
    return spec


@pytest.mark.parametrize(("level", "key", "meant"), [
    ("top", "placement_pref", "placement_prefs"), ("part", "purpos", "purpose"),
    ("part", "vlaue", "value"), ("part", "rotation", "rotation_deg"),
    ("net", "diretcion", "direction"), ("net", "net_stlye", "net_style"),
    ("board", "fab_profil", "fab_profile"), ("metadata", "titel", "title"),
    ("placement_prefs", "densty", "density"), ("annotations", "styel", "style")])
def test_a_misspelt_key_is_named_with_the_key_it_was_meant_to_be(level, key, meant):
    hits = _hits(_mistyped(level, key), "spec.unknown_key")
    assert len(hits) == 1, hits
    assert repr(key) in hits[0]["message"] and f"Did you mean {meant!r}?" in hits[0]["message"]
    assert hits[0]["refs"] == (["R1"] if level == "part" else [])
    assert hits[0]["nets"] == (["LED_A"] if level == "net" else [])
    assert hits[0]["severity"] == "warning"


def test_a_key_like_no_other_gets_no_guess_and_an_underscore_key_is_a_comment():
    spec = _spec(zzzz=1, _comment="why")
    spec["parts"][0]["_note"] = spec["nets"][0]["_note"] = "why"
    hits = _hits(spec, "spec.unknown_key")
    assert len(hits) == 1 and "Did you mean" not in hits[0]["message"]


def test_a_key_on_many_parts_is_one_finding():
    spec = _spec()
    for p in spec["parts"]:
        p["vlaue"] = "x"
    (hit,) = _hits(spec, "spec.unknown_key")
    assert hit["refs"] == ["D1", "J1", "R1"]


def test_the_typo_is_named_when_the_parser_refuses_the_spec_for_it():
    spec = _spec()
    spec["parts"][1]["footprnt"] = spec["parts"][1].pop("footprint")
    got = check_spec(spec)
    rules = [f["rule"] for f in got["findings"]]
    assert got["ok"] is False and "structure.parse_error" in rules, rules
    assert any("Did you mean 'footprint'?" in f["message"] for f in got["findings"])


def test_the_known_keys_hold_every_field_of_the_spec_model():
    """A field added to a spec dataclass is a key somebody will write. It goes in the
    known keys, or here when no spec key fills it."""
    v = spec_check_values

    def fields(cls, *, derived=()):
        names = {f.name for f in dataclasses.fields(cls)}
        assert names >= set(derived), "a derived field is gone: drop it here"
        return names - set(derived)
    assert fields(spec_model.PartSpec, derived=(
        "layout_group", "layout_group_invented", "mirror", "extra_units",
        "sch_rotation_keyed")) <= v.PART_KEYS
    assert fields(spec_model.NetSpec, derived=("direction_by_sheet",)) <= v.NET_KEYS
    assert fields(spec_model.CircuitSpec) <= v.TOP_KEYS
    assert fields(BoardSpec, derived=("fab_profile_requested", "layers_declared")) \
        <= v.BLOCK_KEYS["board"]
    assert fields(spec_model.PlacementPrefs) == v.BLOCK_KEYS["placement_prefs"]
    assert fields(spec_model.ProjectMetadata) == v.BLOCK_KEYS["metadata"]
    assert fields(spec_model.Annotation) == v.BLOCK_KEYS["annotations"]
    assert fields(IsolationSpec) == v.BLOCK_KEYS["isolation"]


# --- parts.polarity_suspect ---------------------------------------------------------

def _led(k: str, a: str, *, symbol="Device:LED", value="LED") -> dict:
    """An LED with its cathode on ``k`` and its anode on ``a``; ``R:NET`` puts a 1 k
    resistor of its own between that pin and NET."""
    parts = [{"ref": "D1", "value": value, "footprint": "0603", "symbol": symbol,
              "at_mm": [100, 50]},
             {"ref": "J1", "value": "IN", "footprint": "PinHeader_1x4",
              "symbol": "Connector_Generic:Conn_01x04", "at_mm": [40, 50]}]
    nets: dict[str, list] = {}
    for i, (pad, end) in enumerate((("1", k), ("2", a))):
        net = end.removeprefix("R:")
        if net != end:
            ref = f"R{i + 1}"
            parts.append({"ref": ref, "value": "1k", "footprint": "0603",
                          "at_mm": [70, 50 + 20 * i]})
            nets[f"MID{i}"] = [["D1", pad], [ref, "1"]]
            nets.setdefault(net, []).append([ref, "2"])
        else:
            nets.setdefault(net, []).append(["D1", pad])
        nets[net].append(["J1", str(i + 1)])
    return {"parts": parts, "nets": [{"name": n, "nodes": v} for n, v in nets.items()]}


@pytest.mark.parametrize(("k", "a"), [
    ("STAT", "GND"), ("STAT", "R:GND"), ("R:+3V3", "GND"), ("+12V", "DRAIN"),
    ("R:VDD_3V3", "GPIO5"), ("5V", "GND"), ("R:VOUT", "GND"), ("STAT", "0V"), ("5V", "R:0V")])
def test_a_reversed_led_is_found(k, a):
    (hit,) = _hits(_led(k, a), "parts.polarity_suspect")
    assert hit["refs"] == ["D1"]


@pytest.mark.parametrize(("k", "a"), [
    ("GND", "R:+3V3"), ("R:GND", "GPIO5"), ("STAT", "R:+3V3"), ("ROW1", "COL1"),
    ("+3V3", "+12V"), ("+3V3", "VLED_BOOST"), ("-12V", "GND"), ("VEE", "GND"),
    ("GND", "AGND"), ("0V", "R:+3V3"), ("R:0V", "GPIO5"), ("0V", "AGND")])
def test_a_led_that_can_light_is_not_flagged(k, a):
    assert _hits(_led(k, a), "parts.polarity_suspect") == []


@pytest.mark.parametrize("rail", [
    "-12V", "5V_NEG", "N5V", "N12V", "12VN", "VOUT_NEG", "VDD_NEG", "MINUS_12V", "AVEE",
    "VCC-", "VS-", "VOUT-", "VOUT_-5V", "VGL", "VBB", "VOFF", "USB_5V"])
def test_an_indicator_on_a_rail_that_may_be_negative_is_not_flagged(rail):
    assert _hits(_led(f"R:{rail}", "GND"), "parts.polarity_suspect") == []
    # and a rail named so keeps the rule quiet about a cathode net that says nothing
    if spec_check_values.is_below_ground(rail):
        spec = _led("SINK", "GND")
        spec["nets"].append({"name": rail, "nodes": [["J1", "3"]]})
        assert _hits(spec, "parts.polarity_suspect") == []


@pytest.mark.parametrize("rail", [
    "24V", "12V0", "USB_5V", "PP5V", "BOOST_OUT", "CPOUT", "BAT", "SYS", "PVIN", "LED+",
    "LED_ANODE"])
def test_an_anode_that_may_be_on_a_higher_rail_is_not_flagged(rail):
    for a in (rail, f"R:{rail}"):
        assert _hits(_led("+5V", a), "parts.polarity_suspect") == []


def test_a_resistor_to_a_higher_rail_excuses_a_shared_anode_net():
    spec = _led("+5V", "R:+12V")
    assert _hits(spec, "parts.polarity_suspect") == []
    next(n for n in spec["nets"] if n["name"] == "MID1")["nodes"].append(["J1", "4"])
    assert _hits(spec, "parts.polarity_suspect") == []


@pytest.mark.parametrize(("k", "a", "shared"), [("+5V", "TOP", "TOP"), ("AC", "GND", "AC")])
@pytest.mark.parametrize("other", ["L1", "D2"])
def test_a_net_an_inductor_or_another_diode_can_lift_is_not_judged(k, a, shared, other):
    spec = _led(k, a)
    assert _hits(spec, "parts.polarity_suspect")
    spec["parts"].append({"ref": other, "value": "X", "footprint": "0603", "at_mm": [130, 50]})
    next(n for n in spec["nets"] if n["name"] == shared)["nodes"].append([other, "1"])
    assert _hits(spec, "parts.polarity_suspect") == []


@pytest.mark.parametrize(("k", "a", "symbol", "value"), [
    ("+12V", "GND", "Device:D", "1N4148"), ("+12V", "GND", "Device:D_Zener", "5V1"),
    ("+12V", "GND", "Device:D_TVS", "SMBJ5.0A"), ("+12V", "GND", "Device:D_Schottky", "SS14"),
    ("+12V", "GND", "Device:D_Zener", "LED OVP 24V"), ("+12V", "GND", "Device:D_TVS", "TVS VLED"),
    ("+12V", "DRAIN", "Device:D_Schottky", "SS14 LED boost"),
    ("+12V", "DRAIN", "Device:D_Schottky", "B340A SEALED"),
    ("+12V", "GND", "Device:D_Zener", "LED"), ("+12V", "GND", "Device:D", "LED OVP 24V"),
    ("+12V", "GND", "Device:D", "B340A SEALED"), ("+12V", "GND", None, "SS14 LED boost")])
def test_a_reverse_biased_diode_is_no_led(k, a, symbol, value):
    assert _hits(_led(k, a, symbol=symbol, value=value), "parts.polarity_suspect") == []


@pytest.mark.parametrize("value", ["LED", "RED LED", "LED_0603_GREEN"])
def test_a_plain_diode_symbol_that_is_called_an_led_is_one(value):
    assert _hits(_led("+12V", "GND", symbol="Device:D", value=value), "parts.polarity_suspect")
    spec = _led("+12V", "GND", symbol="Device:D", value="IND1")
    spec["parts"][0]["footprint"] = "LED_SMD:LED_0603_1608Metric"
    assert _hits(spec, "parts.polarity_suspect")


def test_two_leds_that_face_each_other_light_either_way():
    spec = _led("+5V", "R:GND", symbol="Device:LED_Dual_Bidirectional", value="RED/GRN LED")
    assert _hits(spec, "parts.polarity_suspect") == []


def _symbol(name: str, *pins: str) -> str:
    drawn = "".join(f'(pin passive line (at 0 {i} 0) (length 1) (name "{n}") (number "{i}"))'
                    for i, n in enumerate(pins, 1))
    return f'(symbol "{name}" (symbol "{name}_1_1" {drawn}))'


@pytest.mark.parametrize(("name", "pins", "found"), [
    ("LED_RED", "KA", True), ("LED_RED", "AK", False), ("LED_DUO", ("KA", "AK"), False),
    ("ZENER", "KA", False)])
def test_the_pins_of_a_symbol_the_spec_carries_are_read(name, pins, found):
    spec = _led("+12V", "GND", symbol=f"mine:{name}", value="X")
    spec["_lib_symbols"] = {f"mine:{name}": _symbol(name, *pins)}
    assert bool(_hits(spec, "parts.polarity_suspect")) is found


def test_the_leds_the_rule_knows_have_kicads_pins():
    from silkrein.parts.authoring.symbol_lib import (
        SymbolNotFound,
        extract_symbol_block,
        parse_pins_from_symbol_block,
    )
    for name in (*spec_check_values._DEVICE_LEDS, "D"):
        try:
            pins = parse_pins_from_symbol_block(extract_symbol_block(f"Device:{name}"))
        except SymbolNotFound:
            pytest.skip("KiCad's symbol libraries are not installed")
        assert {p["number"]: p["name"] for p in pins} == {"1": "K", "2": "A"}, name


def test_a_resistor_that_shares_its_net_is_not_walked():
    """A pull-down on the node an LED also hangs from says nothing about the LED."""
    spec = _led("STAT", "R:GND")
    next(n for n in spec["nets"] if n["name"] == "MID1")["nodes"].append(["J1", "4"])
    assert _hits(spec, "parts.polarity_suspect") == []


# --- parts.pinout_mismatch ----------------------------------------------------------

def _stock_installed() -> bool:
    return "Regulator_Linear:MCP1700x-330xxTT" in stock_symbols.stock_index()


needs_stock = pytest.mark.skipif(not _stock_installed(),
                                 reason="KiCad's symbol libraries are not installed")


def _ldo(pads: dict[str, str], **part) -> dict:
    nets: dict[str, list] = {n: [["J1", p]] for p, n in
                             (("1", "+5V"), ("2", "GND"), ("3", "+3V3"))}
    for pad, net in pads.items():
        nets[net].append(["U1", pad])
    return {"parts": [{"ref": "U1", "value": "MCP1700-3.3", "footprint": "SOT-23-3",
                       "symbol": "Connector_Generic:Conn_01x03", "at_mm": [60, 50], **part},
                      {"ref": "J1", "value": "IO", "footprint": "PinHeader_1x3",
                       "symbol": "Connector_Generic:Conn_01x03", "at_mm": [30, 50]}],
            "nets": [{"name": n, "nodes": v} for n, v in nets.items()]}


CROSSED = {"1": "+3V3", "2": "GND", "3": "+5V"}
RIGHT = {"1": "GND", "2": "+3V3", "3": "+5V"}


@needs_stock
def test_a_strip_wired_against_the_stock_pinout_is_found():
    (hit,) = _hits(_ldo(CROSSED), "parts.pinout_mismatch")
    assert hit["refs"] == ["U1"] and "1=GND, 2=VO, 3=VI" in hit["message"]
    assert "MCP1700x-330xxTT" in hit["message"]           # the 3.3 V variant, not the first
    assert '"symbol"' not in hit["message"]               # named, never offered as a swap


@needs_stock
@pytest.mark.parametrize(("pads", "found"), [(CROSSED, True), (RIGHT, False)])
def test_zero_volts_is_the_ground_of_a_pinout(pads, found):
    spec = json.loads(json.dumps(_ldo(pads)).replace('"GND"', '"0V"'))
    assert bool(_hits(spec, "parts.pinout_mismatch")) is found


@needs_stock
@pytest.mark.parametrize(("pads", "part"), [
    (RIGHT, {}),                                          # wired as the symbol says
    (CROSSED, {"footprint": "SOT-23-5"}),                 # no stock symbol in this package
    (CROSSED, {"value": "LDO"}),                          # names no part
    (CROSSED, {"value": "MCP170"}),                       # a shorter number is another part
    (CROSSED, {"symbol": "Regulator_Linear:MCP1700x-330xxTT"}),      # not a strip
    ({"1": "GND", "2": "+5V", "3": "+3V3"}, {})])         # rails swapped, ground right
def test_the_pinout_rule_is_silent_without_proof(pads, part):
    assert _hits(_ldo(pads, **part), "parts.pinout_mismatch") == []


def test_no_symbol_library_means_no_pinout_finding(monkeypatch):
    monkeypatch.setattr(stock_symbols, "stock_roots", list)
    assert _hits(_ldo(CROSSED), "parts.pinout_mismatch") == []


_LDO_LIB = '''(kicad_symbol_lib
  (version 20211014)
  (symbol "MCP1700-3302E"
    (property "Footprint" "{package}")
    (symbol "MCP1700-3302E_1_1"
      (pin power_in line (at 0 0 0) (length 1) (name "GND") (number "1"))
      (pin power_out line (at 0 1 0) (length 1) (name "VO") (number "2"))
      (pin power_in line (at 0 2 0) (length 1) (name "VI") (number "3"))
    )
  )
)'''


@pytest.mark.parametrize("text", [
    '(kicad_symbol_lib (version 20241209) (generator "kicad_symbol_editor"))', "", "\xff\x00",
    '(kicad_symbol_lib\n\t(symbol "MCP1700" (property "Footprint" "a:SOT-23") (pin power_in',
    _LDO_LIB.format(package="Package_TO_SOT_SMD:SOT-23-5"), None])
def test_a_library_that_cannot_be_read_costs_no_finding(monkeypatch, tmp_path, text):
    """``KICAD_SYMBOL_DIR`` may hold anything; the other rules must still speak, and
    KiCad's own libraries are still compared with."""
    if text is None:
        (tmp_path / "gone.kicad_sym").symlink_to(tmp_path / "nowhere")
    else:
        (tmp_path / "v.kicad_sym").write_text(text, encoding="latin-1")
    monkeypatch.setenv("KICAD_SYMBOL_DIR", str(tmp_path))
    spec = _ldo(CROSSED)
    spec["parts"][0]["vlaue"] = "x"
    rules = [f["rule"] for f in check_spec(spec, forecast=False)["findings"]]
    assert "spec.unknown_key" in rules
    if _stock_installed() and not (text or "").startswith("(kicad_symbol_lib\n\t"):
        assert "parts.pinout_mismatch" in rules


def test_a_library_indented_with_spaces_is_read(monkeypatch, tmp_path):
    (tmp_path / "Mine.kicad_sym").write_text(_LDO_LIB.format(package="x:SOT-23"))
    monkeypatch.setenv("KICAD_SYMBOL_DIR", str(tmp_path))
    monkeypatch.setattr(stock_symbols, "stock_roots", lambda: [tmp_path])
    (hit,) = _hits(_ldo(CROSSED), "parts.pinout_mismatch")
    assert "Mine:MCP1700-3302E" in hit["message"]


# --- the corpus ----------------------------------------------------------------------

def _with_pads_swapped(name: str, *refs: str) -> dict:
    """A reference with pads 1 and 2 of ``refs`` exchanged: the mistake it was first
    committed with (#366). The specs are corrected, so the tests make it again."""
    return _swapped(_ref(name), *refs)


def _swapped(spec: dict, *refs: str) -> dict:
    swap = {"1": "2", "2": "1"}
    for net in spec["nets"]:
        net["nodes"] = [[r, swap.get(pad, pad) if r in refs else pad] for r, pad in net["nodes"]]
        if net.get("driver"):
            r, pad = net["driver"].split("/")
            net["driver"] = f"{r}/{swap.get(pad, pad) if r in refs else pad}"
    return spec


@pytest.mark.parametrize("name", ["bq25622_charger", "regulator_with_fb_and_indicator",
                                  "mosfet_gate_drive"])
def test_a_reversed_led_in_a_reference_is_found(name):
    (hit,) = _hits(_with_pads_swapped(name, "D1"), "parts.polarity_suspect")
    assert hit["refs"] == ["D1"]
    assert _hits(_ref(name), "parts.polarity_suspect") == []


@needs_stock
def test_the_dual_ldo_reference_on_the_wrong_pads_is_found():
    """On header strips, as the reference was: only a strip can sit on the wrong pads."""
    path = DATASETS / "strip_symbols_366" / "dual_ldo_power_tree.spec.json"
    hits = _hits(_swapped(json.loads(path.read_text()), "U1", "U2"), "parts.pinout_mismatch")
    assert [h["refs"] for h in hits] == [["U1"], ["U2"]]
    assert _hits(json.loads(path.read_text()), "parts.pinout_mismatch") == []
    assert _hits(_ref("dual_ldo_power_tree"), "parts.pinout_mismatch") == []


def _rows(path: Path) -> list[tuple]:
    """The new warnings of one spec, from the rules alone (the whole check is a second
    a spec on the large ones)."""
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec
    spec = json.loads(path.read_text())
    circuit = parse_spec(spec, strict=False, allow_pad_conflicts=True)
    rows = [*spec_check_values.unknown_keys(spec),
            *spec_check_values.polarity_suspects(circuit, spec.get("_lib_symbols") or {}),
            *spec_check_pinout.pinout_mismatches(circuit)]
    return [(r["rule"], path.parent.name, *r["refs"]) for r in rows
            if not (r["rule"] == "spec.unknown_key" and "board key 'name'" in r["message"])]


@pytest.mark.filterwarnings("ignore::UserWarning")
def test_no_false_alarm_over_the_dataset_specs():
    """The five real defects this found are corrected (#366). A new spec that adds a hit is
    either wrong or shows a false alarm: look before you list it here."""
    assert len(CORPUS) > 200
    assert Counter(row for path in CORPUS for row in _rows(path)) == Counter()
