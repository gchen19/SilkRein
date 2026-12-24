"""#636: the match a board carries is graded with the parts it will be built with.

The gate, the estimate and the in-product tool read hidden footprint properties, so
a part edited in KiCad (another Value, DNP) was graded as the old one under the new
name, and a part they could not read was left out without a word."""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pytest
from silkrein.em.openems import antenna_estimate as est
from silkrein.em.openems.ifa_lumped_match import (
    behind_plane_nets,
    board_match_findings,
    match_network_from_board,
)
from silkrein.em.openems.match_tool import apply_antenna_match
from silkrein.em.openems.match_tuner import parse_part, read_value

FIXTURES = Path(__file__).parent / "fixtures"
MATCHED = FIXTURES / "openems_2624" / "wifi5_matched.kicad_pcb"      # C1 0.51pF in line, L1 3nH
F0, BAND = 5.5e9, [5.15e9, 5.85e9]


def _board(tmp_path, *swaps):
    text = MATCHED.read_text()
    for old, new in swaps:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    pcb = tmp_path / "edited.kicad_pcb"
    pcb.write_text(text)
    return pcb


def _value(ref_value, new):
    return (f'(property "Value" "{ref_value}"', f'(property "Value" "{new}"')


def _dnp(tmp_path, ref):
    """``ref`` marked do-not-populate, as KiCad's footprint properties do it."""
    head, tail = MATCHED.read_text().split(f'(property "Reference" "{ref}"')
    before, after = head.rsplit("(attr smd)", 1)
    pcb = tmp_path / "dnp.kicad_pcb"
    pcb.write_text(f'{before}(attr smd dnp){after}(property "Reference" "{ref}"{tail}')
    return pcb


def _says_nothing(found):
    return found["network"] is None and found["warnings"] == [] and found["problems"] == []


def _parts(found):
    return [(e["label"], e["value_si"]) for e in found["network"]["elements"]]


@pytest.mark.parametrize("board", ["openems_2624/wifi5_matched", "openems_2624/lora_matched",
                                   "openems_2759/wifi5_ifa", "openems_2762/lte_mid_ifa"])
def test_an_unedited_board_reads_its_recorded_values_and_says_nothing(board):
    found = board_match_findings(FIXTURES / f"{board}.kicad_pcb", "AE1")
    assert len(found["network"]["elements"]) == 2
    assert found["warnings"] == [] and found["problems"] == []


def test_a_value_edited_in_kicad_is_the_one_graded(tmp_path):
    """L1 3nH -> 8.2nH was labelled 8.2nH and computed with 3 nH."""
    pcb = _board(tmp_path, _value("3nH", "8.2nH"))
    found = board_match_findings(pcb, "AE1")
    assert _parts(found) == [("0.51pF", 5.1e-13), ("8.2nH", 8.2e-9)]
    [said] = found["warnings"]
    assert "L1" in said and "8.2nH" in said and "3nH" in said and found["problems"] == []
    assert match_network_from_board(pcb, "AE1") == found["network"]


@pytest.mark.parametrize(("value", "kind", "si", "warned"), [
    ("3.0 nH", "L", 3e-9, False), ("3n0", "L", 3e-9, False), ("3.1nH", "L", 3.1e-9, True),
    ("0.5pF", "C", 5e-13, True)])
def test_another_spelling_is_the_same_part_and_another_value_is_not(tmp_path, value, kind, si,
                                                                    warned):
    found = board_match_findings(_board(tmp_path, _value("3nH", value)), "AE1")
    el = found["network"]["elements"][1]
    assert (el["kind"], el["value_si"], el["label"]) == (kind, pytest.approx(si), value)
    assert bool(found["warnings"]) is warned


def test_a_part_number_leaves_the_recorded_value_and_the_label_says_which(tmp_path):
    """The label was the part number, over a 3 nH calculation, with no word of it."""
    found = board_match_findings(_board(tmp_path, _value("3nH", "LQW15AN3N0B00D")), "AE1")
    assert _parts(found)[1] == ("3nH", 3e-9) and "LQW15AN3N0B00D" in found["warnings"][0]


def test_a_blank_record_takes_the_value_and_both_blank_cannot_be_graded(tmp_path):
    """L1 was dropped and C1 graded as the whole network."""
    blank = ('"Antenna_Match_Value_SI" "3e-09"', '"Antenna_Match_Value_SI" ""')
    found = board_match_findings(_board(tmp_path, blank), "AE1")
    assert _parts(found)[1] == ("3nH", 3e-9) and "L1" in found["warnings"][0]
    found = board_match_findings(_board(tmp_path, blank, _value("3nH", "LQW15AN3N0B00D")), "AE1")
    assert found["network"] is None and "L1" in found["problems"][0]


@pytest.mark.parametrize("value", ["10R", "3nH or DNP", "8.2", "0nH", "", "TBD",
                                   "3nH/8.2nH", "8.2nHJ"])
def test_a_value_no_match_part_has_is_not_replaced_by_the_record(tmp_path, value):
    found = board_match_findings(_board(tmp_path, _value("3nH", value)), "AE1")
    assert found["network"] is None and "L1" in found["problems"][0]
    assert repr(value) in found["problems"][0]


@pytest.mark.parametrize("value", ["DNP", "3nH NC", "3nH (NF)", "3nH not mounted"])
def test_a_value_that_says_not_fitted_is_not_cascaded(tmp_path, value):
    """'3nH NC' was graded as 3 nH in silence, 'DNS' as 3 nH with a warning."""
    found = board_match_findings(_board(tmp_path, _value("3nH", value)), "AE1")
    assert _parts(found) == [("0.51pF", 5.1e-13)] and found["problems"] == []
    assert "L1 is not fitted" in found["warnings"][0] and value in found["warnings"][0]


def test_a_part_marked_dnp_is_not_cascaded(tmp_path):
    found = board_match_findings(_dnp(tmp_path, "L1"), "AE1")
    assert _parts(found) == [("0.51pF", 5.1e-13)] and "L1 is not fitted" in found["warnings"][0]
    found = board_match_findings(_dnp(tmp_path, "C1"), "AE1")          # the one in line
    assert found["network"] is None and "open" in found["problems"][0]


def test_a_0r_is_a_through_in_line_and_a_short_to_ground(tmp_path):
    found = board_match_findings(_board(tmp_path, _value("0.51pF", "0R")), "AE1")
    assert _parts(found) == [("3nH", 3e-9)] and "C1 is a 0R" in found["warnings"][0]
    found = board_match_findings(_board(tmp_path, _value("3nH", "0R")), "AE1")
    assert found["network"] is None and "shorted" in found["problems"][0]


def test_what_apply_antenna_match_leaves_out_on_purpose_is_quiet(tmp_path):
    done = apply_antenna_match(str(MATCHED), {"C1": "0R", "L1": "DNP"},
                               out_pcb=str(tmp_path / "a.kicad_pcb"))
    assert _says_nothing(board_match_findings(done["path"], "AE1"))
    done = apply_antenna_match(str(MATCHED), {"L1": "8.2nH"}, out_pcb=str(tmp_path / "b.kicad_pcb"))
    found = board_match_findings(done["path"], "AE1")
    assert _parts(found)[1] == ("8.2nH", 8.2e-9) and found["warnings"] == []


@pytest.mark.parametrize("dialect", ['(net 1 "RF_ANT")', '(net "RF_ANT")'])
def test_a_hand_drawn_part_in_the_feed_is_named(tmp_path, dialect):
    """Parts with no Antenna_Match_Of tag were graded as a bare feed, unsaid."""
    text = MATCHED.read_text().replace('"Antenna_Match_Of" "AE1"', '"Note" "AE1"', 1)
    pcb = tmp_path / "hand.kicad_pcb"
    pcb.write_text(text.replace('(net 1 "RF_ANT")', dialect))
    [said] = board_match_findings(pcb, "AE1")["warnings"]
    assert "not read as the board's match" in said and "C1 (0.51pF)" in said and "L1" not in said
    assert "Antenna_Match_Of" in said and "Antenna_Match_Role" in said
    # a reference with no footprint has no pads to look from
    assert _says_nothing(board_match_findings(pcb, "AE9"))


#: What a Value text on L1 reads as: the table over ``match_tuner.read_value``.
READS = {
    ("L", 3e-9): ["3nH", "3.0 nH", "3,0nH", "3n0", "3N0", "3n0H", "3nH 5%", "3nH (0402)",
                  "0402 3nH", "3nH_0402", "3nH-5%", "3nH ±0.1nH", "3.0nH+/-0.1nH",
                  "3nH, 2%, 0402", "3nH@100MHz", "3nH J", "3nH 300mA Murata", "3e0nH", "3 NH",
                  "3nH LQG15HN3N0S02D", "3nH LQG15HS8N2S02D", "3nH 0402CS-3N0XJLW",
                  "3nH 0402_1005Metric", "3nH Q=30", "3nH SRF 6GHz", "3nH (LQW15)", "L 3nH",
                  "3nH/0402", "3nH 0.05Ω", "3nH DO NOT CHANGE",
                  "3nH 1005M", "3nH 0402/1005M"],
    ("L", 8.2e-9): ["8n2", "8,2 nH", "8.2nH(0402)", "0402-8.2nH"],
    ("C", 3.3e-12): ["3p3", "3.3pF/50V/C0G/0402", "3.3pF-50V-NP0", "3,3pF 6V3", "3.3pF CH",
                    "3.3pF GJM1555C1H3R3", "3.3pF 6.3V", "C 3.3pF"],
    ("C", 3e-9): ["3nF", "3 NF"],                                 # not 'not fitted'
    ("C", 1e-7): ["0.1µF X7R 10%"],
    "DNP": ["DNP", "dnf", "NC", "N/C", "N.C.", "NF", "DNS", "NO STUFF", "NO FIT", "not mounted",
            "unpopulated", "do not fit", "NS", "3nH NC", "3nH NF", "3nH (NF)", "3nH OPEN",
            "3nH DNS",
            "3nH NOSTUFF", "3nH no stuff", "3nH not mounted", "3nH unpopulated", "3nH/DNP",
            "3nH_DNP", "DNP 3nH", "0R DNP", "10k (DNS)", "LQW15AN3N0B00D DNP", "3nH 5% DNP",
            "do not assemble", "not assembled", "REMOVED", "3nH removed"],
    "0R": ["0R", "0", "0 ohm", "0-ohm", "0Ω", "0R0", "0R 0402", "0R jumper", "0ohm jumper"],
    "refused": ["", " ", "?", "~", "-", "TBD", "TUNE", "N/A", "3nH?", "TBD 3nH", "NOT DNP", "DNP?",
                "10R", "2.2k", "10 Ω", "600R@100MHz", "8.2", "3,0", "3mH", "0nH", "-1pF",
                "3nH/8.2nH", "3nH or 8.2nH", "3nH 8.2nH", "3n0/8n2", "3.0/8.2", "10R/22R",
                "8.2nHJ", "8n2J", "~8.2nH", "L8.2nH", "3nH*", "1,000pF", "8.2 nanohenry",
                "3nH (was DNP)", "3nH or DNP", "3nH,8.2nH", "3nH-8.2nH", "3.0/8.2nH", "3nH/8.2",
                "0R/3nH", "3nH/10R", "3nH/12n", "3nH 10K", "3nH 10M", "0,5", "IND",
                "L", "nH", "see BOM", "spare"],
    None: ["LQW15AN3N0B00D", "LQG15HS10NH02D", "0402CS-3N0XJLW", "744784033", "744 784 030",
           "744784030A", "GJM1555C1H1R0BB01D", "MLG0603P3N3HT000", "HK1005-3N3S", "HK1005-3N3",
           "251R14S3R9BV4T", "AISC-0402-8N2J-T", "C1005C0G1H010C050BA", "LQW15AN3N0B00D 5%"],
}


@pytest.mark.parametrize(("want", "text"), [(w, t) for w, texts in READS.items() for t in texts])
def test_what_a_value_text_reads_as(want, text):
    if want == "refused":
        with pytest.raises(ValueError, match="part value") as err:
            read_value(text, hint="L")
        assert repr(text) in str(err.value)
        return
    part = read_value(text, hint="L")
    if not isinstance(want, tuple):
        assert (part and part.kind) == want
        return
    assert (part.kind, part.value_si) == (want[0], pytest.approx(want[1], rel=1e-6))
    assert parse_part(text, hint="L") == part


@pytest.mark.parametrize("text", ["3nH NC", "3nH/8.2nH", "LQW15AN3N0B00D", "TBD"])
def test_a_value_a_caller_passes_must_be_one(text):
    with pytest.raises(ValueError, match="part value"):
        parse_part(text)


# --- where the parts sit ----------------------------------------------------------

def _part(ref, value, nets, **tags):
    props = {"Reference": ref, "Value": value, **{f"Antenna_Match_{k}": v for k, v in tags.items()}}
    text = " ".join(f'(property "{k}" "{v}" (at 0 0) (layer "F.Fab"))' for k, v in props.items())
    pads = " ".join(f'(pad "{i}" smd rect (at {i} 0) (size 0.6 0.6) (layers "F.Cu" "F.Mask") {n})'
                    for i, n in enumerate(nets, 1))
    return f'(footprint "t:P" (layer "F.Cu") (at 20 8) {text} {pads})'


ANT, IN, GND = '(net 1 "RF_ANT")', '(net 3 "RF_IN")', '(net 2 "GND")'
FAR, VDD = '(net 7 "RF_RADIO")', '(net 8 "+3V3")'


def _with(tmp_path, *parts, text=None):
    text = (text or MATCHED.read_text()).rstrip()
    pcb = tmp_path / "with.kicad_pcb"
    pcb.write_text(text[:-1] + "\n".join(parts) + "\n)\n")
    return pcb


def _saved_by_kicad_10(text):
    """No net table, and the name alone on every item."""
    names = dict(re.findall(r'^\s*\(net (\d+) "([^"]*)"\)$', text, re.MULTILINE))
    text = re.sub(r'^\s*\(net \d+ "[^"]*"\)\n', "", text, flags=re.MULTILINE)
    text = re.sub(r'\(net \d+ ("[^"]*")\)', r"(net \1)", text)
    text = re.sub(r'\(net_name "[^"]*"\)', "", text)
    return re.sub(r"\(net (\d+)\)", lambda m: f'(net "{names[m[1]]}")', text)


def test_untagged_parts_further_along_the_chain_are_named(tmp_path):
    """The source leg of a pi, on RF_IN, was not mentioned."""
    pcb = _with(tmp_path, _part("C3", "1.5pF", [IN, GND]), _part("C4", "100pF", [IN, FAR]),
                _part("L4", "5.6nH", [FAR, GND]), _part("L5", "33nH", [FAR, VDD]),
                _part("C5", "1uF", [VDD, GND]), _part("C6", "DNP", [IN, '(net 9 "OTHER")']),
                _part("C7", "1pF", ['(net 9 "OTHER")', GND]))
    found = board_match_findings(pcb, "AE1")
    [said] = found["warnings"]
    assert found["problems"] == [] and len(found["network"]["elements"]) == 2
    assert all(f"{r} (" in said for r in ("C3", "C4", "L4", "L5"))
    assert not any(f"{r} (" in said for r in ("C1", "L1", "C5", "C6", "C7"))   # rail, open branch


@pytest.mark.parametrize("ref", ["D1", "JP1", "FL1", "NT1"])
def test_a_part_with_any_other_letter_is_named_and_walked_through(tmp_path, ref):
    """An ESD diode on the feed went unmentioned, and a jumper hid what is behind it."""
    [said] = board_match_findings(_with(tmp_path, _part(ref, "X", [ANT, GND])), "AE1")["warnings"]
    assert f"{ref} (X) on 'RF_ANT'" in said
    pcb = _with(tmp_path, _part(ref, "X", [IN, FAR]), _part("C9", "1.5pF", [FAR, GND]))
    [said] = board_match_findings(pcb, "AE1")["warnings"]
    assert f"{ref} (X)" in said and "C9 (1.5pF)" in said


def _rewired(tmp_path, ref, pad, net):
    """Pad ``pad`` of ``ref`` moved to ``net``."""
    head, tail = MATCHED.read_text().split(f'(property "Reference" "{ref}"')
    at = tail.index("(net ", tail.index(f'(pad "{pad}"'))
    end = tail.index(")", at) + 1
    return _with(tmp_path, text=f'{head}(property "Reference" "{ref}"{tail[:at]}{net}{tail[end:]}')


@pytest.mark.parametrize(("ref", "pad", "net", "says"), [
    ("L1", 1, FAR, "not on its feed"),                       # off the feed
    ("L1", 2, IN, "make it series"),                         # across C1
    ("L1", 2, FAR, "neither series nor shunt"),              # its far end on nothing
    ("L1", 2, "", "neither series nor shunt"),
    ("L1", 1, IN, "one after the other"),                    # the other side of C1
    ("C1", 1, GND, "make it shunt")])
def test_a_part_rewired_in_kicad_is_not_graded_by_its_record(tmp_path, ref, pad, net, says):
    """All of these were graded, and passed, as the network the emitter wrote."""
    found = board_match_findings(_rewired(tmp_path, ref, pad, net), "AE1")
    assert found["network"] is None
    assert any(ref in p and says in p for p in found["problems"]), found["problems"]


def test_a_tagged_copy_on_another_antennas_feed_is_not_this_ones(tmp_path):
    tags = {"Of": "AE1", "Role": "shunt", "Kind": "L", "Value_SI": "3e-09", "Order": "1"}
    pcb = _with(tmp_path, _part("L2", "3nH", ['(net 9 "RF_ANT2")', GND], **tags))
    found = board_match_findings(pcb, "AE1")
    assert found["network"] is None and "L2" in found["problems"][0]
    # one more on the same net is a second shunt, and a 0R beside C1 shorts it out
    pcb = _with(tmp_path, _part("L2", "3nH", [ANT, GND], **tags))
    assert len(board_match_findings(pcb, "AE1")["network"]["elements"]) == 3
    pcb = _with(tmp_path, _part("R2", "0R", [IN, ANT], **{**tags, "Role": "series", "Order": "0"}))
    assert "one after the other" in board_match_findings(pcb, "AE1")["problems"][0]


def test_parts_tagged_by_hand_are_in_the_order_of_the_boards_nets(tmp_path):
    tags = {"Of": "AE1"}
    text = MATCHED.read_text().replace('"Antenna_Match_Of" "AE1"', '"Note" "AE1"')
    pcb = _with(tmp_path, _part("L8", "3nH", [ANT, GND], Role="shunt", **tags),
                _part("C8", "0.51pF", [ANT, IN], Role="series", **tags), text=text)
    found = board_match_findings(pcb, "AE1")
    assert found["problems"] == [] and _parts(found) == [("0.51pF", 5.1e-13), ("3nH", 3e-9)]


def test_a_match_whose_antenna_has_no_net_to_start_from_is_graded_by_its_tags(tmp_path):
    """A radiator drawn as graphics has no footprint: its match read as off the feed."""
    pcb = _board(tmp_path, ('(property "Reference" "AE1"', '(property "Reference" "AE7"'))
    found = board_match_findings(pcb, "AE1")
    assert found["problems"] == [] and _parts(found) == [("0.51pF", 5.1e-13), ("3nH", 3e-9)]
    [said] = found["warnings"]
    assert "C1, L1" in said and "not checked" in said


def _pour(net):
    return (f'(zone {net} (net_name "{net.split(chr(34))[1]}") (layer "F.Cu") '
            '(polygon (pts (xy 0 0) (xy 1 0) (xy 1 1))))')


@pytest.mark.parametrize(("ground", "more"), [
    ("CHASSIS", ()), ("SGND", (_part("J9", "x", ['(net 77 "GND")']),)),
    ("GND", (_pour(ANT),)), ("GND", (_pour(IN),))])
def test_a_poured_net_is_ground_unless_it_is_the_feed(tmp_path, ground, more):
    """A ground no list knows beside a GND was a feed net, and L1 to it 'series'."""
    text = MATCHED.read_text().replace('"GND"', f'"{ground}"')
    assert f'(net_name "{ground}")' in text                          # it is poured
    found = board_match_findings(_with(tmp_path, *more, text=text), "AE1")
    assert found["problems"] == found["warnings"] == []
    assert _parts(found) == [("0.51pF", 5.1e-13), ("3nH", 3e-9)]


@pytest.mark.parametrize(("ground", "poured"), [("SGND", False), ("0V", False), ("RF_N", True)])
def test_a_shunt_across_the_antennas_own_two_pads_is_one(tmp_path, ground, poured):
    """Neither net is a known or poured ground, so the feed starts from both: L1 across
    them read as series, on a board that hides its ground and on a balanced antenna."""
    text = MATCHED.read_text().replace('"GND"', f'"{ground}"')
    assert text.count("(zone (net 2)") == 1
    text = text.replace("(zone (net 2)", "(was_zone (net 2)")
    more = [_pour('(net 77 "GND")')] if poured else []
    found = board_match_findings(_with(tmp_path, *more, text=text), "AE1")
    assert found["problems"] == found["warnings"] == []
    assert _parts(found) == [("0.51pF", 5.1e-13), ("3nH", 3e-9)]


def test_a_paste_only_pad_is_no_third_pad_of_a_match_part(tmp_path):
    paste = '(pad "" smd rect (at 0 0) (size 0.3 0.3) (layers "F.Paste"))'
    head, tail = MATCHED.read_text().split('(property "Reference" "L1"')
    text = f'{head}{paste} (property "Reference" "L1"{tail}'
    found = board_match_findings(_with(tmp_path, text=text), "AE1")
    assert found["problems"] == [] and len(found["network"]["elements"]) == 2


@pytest.mark.parametrize("ground", ["GND", "/rf/GND"])
def test_a_ground_only_the_match_parts_share_is_not_behind_the_plane(tmp_path, ground):
    """Copper openEMS dropped from it was excused as the match's own."""
    pcb = _rewired(tmp_path, "AE1", 2, "")
    pcb.write_text(pcb.read_text().replace('"GND"', f'"{ground}"'))
    assert behind_plane_nets(pcb, "AE1") == ["RF_IN"]


#: Z(f0) of an antenna, and the networks the synthesizer makes for it.
LOADS = {105: {"series shunt"}, 12 + 5j: {"shunt series"}, 50 + 30j: {"series", "series shunt"},
         25 + 25j: {"shunt", "shunt series"}}


@pytest.mark.parametrize("z", LOADS)
@pytest.mark.parametrize("saved", ["emitted", "kicad 10"])
def test_every_network_the_emitter_writes_reads_back_clean(tmp_path, z, saved):
    from silkrein.em.openems.ifa_geometry import emit_ifa_board
    from silkrein.em.openems.ifa_lumped_match import l_match_candidates

    from tests.test_openems_2415_lumped_match import _result
    f = np.linspace(2e9, 3e9, 101)
    seen = set()
    for c in l_match_candidates(f, np.full(101, z), f0_hz=2.45e9)["candidates"]:
        pcb = tmp_path / "m.kicad_pcb"
        emit_ifa_board(_result(), pcb, lumped_match={"elements": c["elements"]})
        if saved == "kicad 10":
            pcb.write_text(_saved_by_kicad_10(pcb.read_text()))
            assert not re.search(r"\(net \d", pcb.read_text())
        found = board_match_findings(pcb, "AE1")
        assert found["warnings"] == [] and found["problems"] == []
        roles = [e["role"] for e in found["network"]["elements"]]
        assert roles == [e["role"] for e in c["elements"]]
        assert behind_plane_nets(pcb, "AE1") == (["RF_IN"] if "series" in roles else [])
        seen.add(" ".join(roles))
    assert seen == LOADS[z]


# --- the estimate -----------------------------------------------------------------

def _estimate(pcb, monkeypatch):
    f = np.linspace(4e9, 7e9, 301)
    sweep = {"ok": True, "freq_hz": f.tolist(), "re": [50.0] * 301, "im": [0.0] * 301,
             "efficiency": {}, "warnings": ["3 pads skipped"]}
    monkeypatch.setitem(est.ENGINES, "emerge", (lambda: {"available": True, "why": None},
                                                lambda _ctx: sweep))
    monkeypatch.setitem(est.BENCH["emerge"], "trace", {"n": 3, "f_pct": 0.1, "s11_db": 0.1})
    monkeypatch.setattr(est, "structure_class", lambda *_a, **_k: "trace")
    return est.antenna_estimate(str(pcb), F0, band_hz=BAND, engine="emerge")


def test_an_estimate_without_the_boards_match_is_not_a_clear_pass(tmp_path, monkeypatch):
    out = _estimate(_dnp(tmp_path, "C1"), monkeypatch)
    assert out["ok"], out
    assert out["decision"] == est.TOO_CLOSE and "C1" in out["why"]
    assert any("C1" in w for w in out["warnings"]) and "3 pads skipped" in out["warnings"]
    bare = tmp_path / "bare.kicad_pcb"                         # the same sweep, no match
    bare.write_text(MATCHED.read_text().replace("Antenna_Match_Of", "Note"))
    assert _estimate(bare, monkeypatch)["decision"] == est.CLEAR_PASS


def test_an_estimate_says_which_value_it_used(tmp_path, monkeypatch):
    out = _estimate(_board(tmp_path, _value("3nH", "8.2nH")), monkeypatch)
    assert out["match"] == "board" and any("graded with the Value" in w for w in out["warnings"])


@pytest.mark.parametrize("kind", ["unnetted_tht_pad", "unnetted_track"])
def test_an_estimate_without_copper_of_the_antenna_is_not_a_clear_call(tmp_path, monkeypatch, kind):
    """It said 'clear pass' on a sweep the gate refuses as not of this board."""
    from tests.test_openems_omitted_copper_636 import GROUND, ITEMS
    x0, y0, x1, y1 = _radiator_box()
    for at, clear in ((((x0 + x1) / 2, (y0 + y1) / 2), False), (GROUND, True)):
        pcb = _with(tmp_path, ITEMS[kind](at))
        out = _estimate(pcb, monkeypatch)
        assert out["ok"], out
        assert (out["decision"] == est.TOO_CLOSE and "left out copper" in out["why"]) is not clear
        assert any("not drawn" in w for w in out["warnings"])


def _radiator_box():
    from silkrein.analysis.analysis.antenna_rules import antenna_keepout_report
    return antenna_keepout_report(MATCHED, antenna_ref="AE1")["geometry"]["radiator_bbox"]
