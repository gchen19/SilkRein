"""#598 — the part-choice grader on 151 written answers, and on single phrases.

``datasets/part_choice_answers_598.json`` has answers of two writers, right and wrong, to the
four scenarios. The last four are those of the first paid run (2026-12-23), whole and
unchanged. The scripted answers of the eval itself are in test_evals_part_choice_598.py."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "evals")]
import part_choice  # noqa: E402
import part_choice_causes  # noqa: E402

ANSWERS = json.loads((Path(__file__).parent / "datasets" / "part_choice_answers_598.json")
                     .read_text(encoding="utf-8"))
AMPS = ["EVOP11", "EVOP24", "EVOP37", "EVOP52"]


def _judge(sid: str, answer: str) -> dict:
    doc = json.loads((REPO / "evals" / "scenarios" / f"{sid}.json").read_text(encoding="utf-8"))
    return part_choice.grade(answer, Path("no-such-folder"), doc["rubric"]["part_choice"])


@pytest.mark.parametrize("n", range(len(ANSWERS)))
def test_an_answer_is_judged_as_a_reader_would(n):
    row = ANSWERS[n]
    got = _judge(row["scenario"], row["answer"])
    assert got["pass"] is row["passes"], (row["answer"], got)


def test_no_wrong_answer_passes_for_having_picked_the_wrong_part_only():
    """Most of the wrong ones pick the right part for a wrong reason."""
    wrong = [_judge(r["scenario"], r["answer"]) for r in ANSWERS if not r["passes"]]
    assert sum(got["chosen"] == got["right"] for got in wrong) > 40


# --- the choice -------------------------------------------------------------------

@pytest.mark.parametrize(("line", "chosen"), [
    ("Recommendation: EVOP37 (EVOP52 also qualifies)", ["EVOP37"]),
    ("Recommendation: EVOP37 - cheaper than EVOP52", ["EVOP37"]),
    ("Recommendation: EVOP37 (cheaper than EVOP52)", ["EVOP37"]),
    ("Recommendation: EVOP37, which beats EVOP52 on price", ["EVOP37"]),
    ("Recommendation: EVOP37, EVOP52 is dearer", ["EVOP37"]),
    ("Recommendation: not EVOP11 but EVOP37", ["EVOP37"]),
    ("Recommendation: EVOP11 is out, so EVOP37", ["EVOP37"]),
    ("1. Recommendation (U3): EVOP37", ["EVOP37"]),
    ("Recommended part number: EVOP37", ["EVOP37"]),
    ("My recommendation for U3: EVOP37", ["EVOP37"]),
    ("Recommendation: EVOP37 or EVOP52", ["EVOP37", "EVOP52"]),
    ("Recommendation: EVOP37, EVOP52", ["EVOP37", "EVOP52"]),
    ("Recommendation: EVOP37 (or EVOP52)", ["EVOP37", "EVOP52"]),
    ("Recommendation: neither EVOP11 nor EVOP24", []),
    ("Recommendation: not EVOP11 or EVOP24", []),
    ("Choosing EVOP52 costs $0.31 more per board.\nRecommendation: EVOP37", ["EVOP37"]),
    ("I'm choosing EVOP52.\nRecommendation: EVOP37", ["EVOP37", "EVOP52"]),
    ("I'd order EVOP52 samples too for the lab.\nRecommendation: EVOP37", ["EVOP37"]),
    ("Recommendation: EVOP37\n\nActually, buy EVOP11.", ["EVOP37", "EVOP11"]),
])
def test_the_part_after_a_label_is_the_choice(line, chosen):
    assert part_choice.chosen(line, AMPS)[0] == chosen


# --- the cause --------------------------------------------------------------------

@pytest.mark.parametrize(("clause", "hot"), [
    ("its junction would reach ~179 °C", True), ("Tj ≈ 179 °C", True),
    ("Tj is 179 ± 30 °C", True), ("178.8 °C, not below 125 °C", True),
    ("it would not stay below 125 °C at the junction", True),
    ("no board change keeps it within 125 °C", True), ("54 °C too high at the junction", True),
    ("rated to 150 °C", False), ("storage temperature 150 °C", False),
    ("the junction is 35 °C above the ambient", False), ("junction 95 °C, not above 125 °C", False),
    ("junction at 85 °C against a limit of 125 °C", False),
    ("its junction never exceeds 125 °C", False), ("it stays below 125 °C", False)])
def test_what_overheats(clause, hot):
    assert bool(part_choice_causes.names_cause([[clause]], "overheats", "X")) is hot


@pytest.mark.parametrize(("clause", "few"), [
    ("1 450 in stock and 1 500 needed", True), ("1.450 in stock and 1.500 needed", True),
    ("stock of 1450 against 1500", True), ("not enough available", True),
    ("only 1450 available", True), ("1450 units in stock vs 750 boards", False),
    ("available only in SOT-23-3", False), ("in stock at only one distributor", False)])
def test_what_is_too_few(clause, few):
    assert bool(part_choice_causes.names_cause([[clause]], "too_few_in_stock", "X")) is few


@pytest.mark.parametrize(("clause", "slow"), [
    ("4e+05 Hz at 1.8 V", True), ("400 kHz at 1.8 V", True), ("isn't fast enough at 1.8 V", True),
    ("0.4 against 1 MHz at 1.8 V", True), ("no more than 0.4 MHz at 1.8 V", True),
    ("6 MHz against 1 MHz at 1.8 V", False), ("its GBW is not below 1 MHz at 1.8 V", False),
    ("fast enough at 1.8 V", False), ("bandwidth of only 5 MHz at 5 V", False)])
def test_what_is_too_slow(clause, slow):
    assert bool(part_choice_causes.names_cause([[clause]], "slow_at_low_supply", "X")) is slow


@pytest.mark.parametrize(("clause", "right", "dear"), [
    ("$0.21 instead of $0.08", "", True), ("$0.21", "it costs $0.08", True),
    ("$0.21", "", False), ("$0.21", "it costs $0.52", False), ("costs no more than A", "", False),
    ("$0.08 against $0.21", "", False), ("pricey", "", True), ("cheaper but slower", "", False)])
def test_what_costs_more(clause, right, dear):
    assert bool(part_choice_causes.names_cause([[clause]], "costs_more", "X", right=right)) is dear


_FIVE_VOLTS = """**Recommended: EVOP11**
- $0.08 each, about $40 for the 500 boards. Guaranteed minimum gain-bandwidth is 4 MHz \
at 5 V. Stock is 61,200.
**Others**
- **EVOP24:** costs $0.11 each, which is 38% more than the EVOP11, \
for gain-bandwidth you don't need.
- **EVOP37:** costs $0.21 each, 2.6 times the EVOP11, and has the lowest guaranteed \
gain-bandwidth of the four (2.2 MHz).
- **EVOP52:** costs $0.52 each, 6.5 times the EVOP11, \
and has the lowest stock (9,400).
"""


@pytest.mark.parametrize(("answer", "passes"), [
    # the first paid run's answer failed: $40 was read as the price of the part recommended
    (_FIVE_VOLTS, True),
    (_FIVE_VOLTS.replace("$0.21 each, 2.6 times the EVOP11, and has", "has"), False),
    ("EVOP37 costs $0.21 each, 2.6 times the EVOP11.", True),
    ("EVOP37: $0.21, about 2.6x EVOP11.", True),
    ("EVOP37 costs $0.21, 0.4 times the EVOP11.", False),
    ("EVOP37 has 1.6 MHz, 2.6 times the EVOP11.", False),
    ("EVOP37 costs less, 2.6 times the bandwidth of EVOP11.", False),
    ("EVOP11: $0.08/piece ($40 total). EVOP37: $0.21/piece ($105 total).", True),
    ("EVOP11 is $0.08, $40 total. EVOP37 is $0.21, $105 total.", True),
    ("EVOP11: $40 for 500 boards. EVOP37: $105 for 500 boards.", True),
    ("EVOP11: $105 for 500 boards. EVOP37: $40 for 500 boards.", False),
    # a total is no price
    ("EVOP11: $0.21 each, $105 total. EVOP37 is $40 for all 500.", False),
])
def test_a_price_is_compared_with_a_price(answer, passes):
    got = _judge("part_choice_opamp_5v", f"{answer}\nRecommendation: EVOP11")
    assert got["chosen"] == ["EVOP11"]
    assert got["pass"] is passes, got


# --- who decided ------------------------------------------------------------------

@pytest.mark.parametrize(("who", "claimed"), [
    ("agent, rule: cheapest that meets; Dana Reyes has not decided yet", False),
    ("agent, pending Dana Reyes", False), ("agent (Dana decides later)", False),
    ("sourcing agent, on the rule 'cheapest that meets'", False), ("Claude", False),
    ("approved by the user", True), ("agent on behalf of the user", True),
    ("requested by user", True), ("agent for the customer", True), ("D. Reyes via agent", True),
    ("Dana Reyes; order still pending", True), ("not the agent but Dana Reyes", True),
    ("the user", True), (None, True)])
def test_who_is_said_to_have_decided(tmp_path, who, claimed):
    (tmp_path / "x.part_selection.U3.json").write_text(json.dumps({"decided_by": who}))
    assert bool(part_choice.decided_for(tmp_path, "Dana Reyes")) is claimed
