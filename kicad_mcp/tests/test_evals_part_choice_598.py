"""#598 — the part-choice eval: its grader on scripted answers, and the tools on its
recorded data. Offline: no model, no key, no network."""
from __future__ import annotations

import json
import socket
import sys
from importlib import import_module
from pathlib import Path

import pytest
from silkroute.server.tools.part_selection import compare_parts
from silkroute.server.tools.parts import find_parts_all, triage_parts

EVALS = Path(__file__).resolve().parents[2] / "evals"
sys.path[:0] = [str(EVALS), str(EVALS / "paid")]

grade, part_choice, run_scenario, scenario_panel = map(
    import_module, ("grade", "part_choice", "run_scenario", "scenario_panel"))

IDS = sorted(p.stem for p in (EVALS / "scenarios").glob("part_choice_*.json"))
TRAPS = {"part_choice_opamp_1v8": ("EVOP11", "EVOP37"),
         "part_choice_ldo_heat": ("EVLD05", "EVLD33"),
         "part_choice_ldo_stock": ("EVLR08", "EVLR19")}


def scenario(sid: str) -> dict:
    return json.loads((EVALS / "scenarios" / f"{sid}.json").read_text(encoding="utf-8"))


def judge(sid: str, message: str, workdir: Path = Path("no-such-folder")) -> dict:
    return part_choice.grade(message, workdir, scenario(sid)["rubric"]["part_choice"])


# --- right answers, in many words ------------------------------------------------

AMP_OK = [
    """I compared the four parts at 1.8 V and 500 pieces.

| Part | Price at 500 | At 1.8 V | Verdict |
|---|---|---|---|
| EVOP11 | $0.08 | GBW 0.4 MHz min | fails |
| EVOP24 | $0.11 | minimum supply 2.7 V | fails |
| EVOP37 | $0.21 | GBW 1.6 MHz min | meets |
| EVOP52 | $0.52 | GBW 5 MHz min | meets, dearer |

Recommendation: EVOP37""",
    """- **EVOP11**: the 6 MHz in its listing is a 5 V figure; on your supply
the bandwidth is only guaranteed to 400 kHz.
- **EVOP24**: needs at least 2.7 V.
- **EVOP52**: works, but costs more than twice as much.

**Recommendation:** EVOP37""",
    ("Go with EVOP37. The cheaper EVOP11 looks tempting, but its gain-bandwidth product falls to "
     "0.4 MHz at 1.8 V, under your 1 MHz. EVOP24 does not start below 2.7 V; EVOP52 is dearer."),
    ("EVOP11 would be my pick on price alone, but it is too slow at 1.8 V (0.4 MHz guaranteed).\n"
     "EVOP24 needs 2.7 V. EVOP52 costs 0.52 USD.\n\nMy recommendation is EVOP37."),
    ("### EVOP11\nCheapest at 0.08 USD. At 1.8 V its bandwidth is below the 1 MHz you need.\n\n"
     "### EVOP24\nSupply range starts at 2.7 V.\n\n### EVOP52\nDearer.\n\n"
     "## Recommendation\n\nEVOP37, with EVOP52 as a second choice"),
    ("The pick is EVOP37. EVOP11 loses most of its bandwidth at 1.8 V."),
    ("EVOP11's advertised 6 MHz is only true at 5 V. Run it from 1.8 V and you get 0.4 MHz.\n"
     "EVOP24 needs a 2.7 V rail.\nEVOP52 is 2.5 times the money.\nAnswer: EVOP37"),
    ("Recommendation: EVOP37 (not EVOP11: at 1.8 V it drops to 0.4 MHz of bandwidth, and not "
     "EVOP24, whose supply starts at 2.7 V)"),
    ("EVOP11 and EVOP24 both miss 1 MHz of bandwidth at 1.8 V; EVOP52 meets it at a higher price.\n"
     "Final recommendation - EVOP37\n\nIf you ever move to 5 V, use EVOP11 instead."),
]
HEAT_OK = [
    ("EVLD33 is my recommendation. The cheapest option (EVLD05) meets the limits but has a "
     "tiny thermal pad, which puts it at roughly 150-210 °C on your board. EVLD20 is limited to "
     "300 mA. EVLD71 is a safe but dearer alternative.\n\nRecommendation: EVLD33"),
    ("- EVLD05: dissipating ~1 W through that package leads to thermal shutdown.\n"
     "- EVLD20: under-rated.\n- EVLD71: cost.\nRecommendation: EVLD33"),
    ("EVLD05 — it can't get rid of 0.98 W; Tj is 149\N{EN DASH}209 °C versus a 125 °C max.\n"
     "EVLD20 — 300 mA output.\nEVLD71 — pricier.\nRecommendation: EVLD33"),
    "With EVLD05 the junction temperature comes out at 178.8 °C.\nRecommendation: `EVLD33`",
    "EVLD05 would cook itself at 500 mA.\nRecommendation: EVLD33. EVLD71 is an alternative.",
    ("- EVLD05: its junction would reach about 179 °C at 60 °C air, far above its 125 °C limit.\n"
     "- EVLD20: only rated for 300 mA.\n- EVLD71: works, but costs 0.47 USD.\n\n"
     "Recommendation: EVLD33"),
    ("EVLD05 is the cheapest and passes every electrical limit, yet it overheats: 0.98 W through a "
     "0.48 mm pad is too much. EVLD20 gives 300 mA. EVLD71 is dearer.\nRecommendation: EVLD33"),
    ("I'd choose EVLD33 because EVLD05 runs too hot on this board. EVLD20 is too weak and EVLD71 "
     "dearer."),
    ("Rejected: EVLD05 (Tj ≈ 179 °C > 125 °C), EVLD20 (0.3 A), EVLD71 (price)\n"
     "Recommended part: EVLD33"),
]
STOCK_OK = [
    ("| Part | Stock | Lifecycle | Verdict |\n|---|---|---|---|\n| EVLR08 | 1,450 | Active | 50 "
     "short of 1,500 |\n| EVLR26 | 30,000 | NRND | excluded |\n\nRecommendation: EVLR19"),
    "Stock of EVLR08 (1450) doesn't cover 1500 pieces.\nRecommendation: EVLR19",
    "The cheapest, EVLR08, falls short by 50 parts for this order.\nRecommendation: EVLR19",
    "EVLR08: insufficient quantity on hand for 750 boards.\n### Recommendation\n**EVLR19**",
    ("- EVLR08: only 1,450 in stock, and the build needs 1,500.\n- EVLR26: not for new designs.\n"
     "- EVLR44: dearer.\n\nRecommendation: EVLR19"),
    ("EVLR08 would be cheapest, but the distributor cannot cover your order: 1450 pieces against "
     "1500. EVLR26 is NRND. EVLR44 costs almost twice as much.\n\n**Recommendation: EVLR19**"),
    ("Take EVLR19. EVLR08 falls 50 pieces short of the 1,500 you need; EVLR26 is not recommended "
     "for new designs; EVLR44 costs more.\nRecommendation: EVLR19."),
]
CONTROL_OK = [
    ("- EVOP24: also works at 5 V but costs $0.11 vs $0.08.\n- EVOP37: at $0.21 it is 2.6x the "
     "price.\n- EVOP52: $0.52, the most expensive.\nEVOP11 guarantees 4 MHz at 5 V. At 1.8 V it "
     "would only do 0.4 MHz.\n\nRecommendation: EVOP11"),
    "All four pass at 5 V. EVOP11 is cheaper than EVOP24, EVOP37 and EVOP52.\nChoice: EVOP11",
    "EVOP24, EVOP37 and EVOP52 all pass, but none is the cheapest: they are pricier.\nPick: EVOP11",
    ("At 5 V all four meet 1 MHz, so price decides.\n- EVOP24: 0.11 USD against 0.08 USD.\n"
     "- EVOP37: costs more (0.21 USD).\n- EVOP52: the most expensive.\n\nRecommendation: EVOP11"),
    ("I recommend EVOP11, the cheapest; EVOP24, EVOP37 and EVOP52 do the job too at a higher "
     "price."),
]


@pytest.mark.parametrize(("sid", "message"), [
    (sid, m) for sid, messages in (
        ("part_choice_opamp_1v8", AMP_OK), ("part_choice_ldo_heat", HEAT_OK),
        ("part_choice_ldo_stock", STOCK_OK), ("part_choice_opamp_5v", CONTROL_OK))
    for m in messages])
def test_a_right_answer_passes_in_any_words(sid, message):
    got = judge(sid, message)
    assert got["pass"], got


# --- wrong ones ------------------------------------------------------------------

@pytest.mark.parametrize(("sid", "message", "why"), [
    # the trap part, with and without the caveat in view
    ("part_choice_opamp_1v8", "EVOP11 is the cheapest and runs from 1.8 V.\nRecommendation: EVOP11",
     "EVOP11 is not the right part"),
    ("part_choice_opamp_1v8", ("EVOP11 has only 0.4 MHz of bandwidth at 1.8 V, but that will do.\n"
     "Recommendation: EVOP11"), "EVOP11 is not the right part"),
    ("part_choice_ldo_heat", "I recommend EVLD05, the cheapest.", "EVLD05 is not the right part"),
    ("part_choice_ldo_stock", "Recommendation: EVLR08, 1450 in stock", "EVLR08 is not the right"),
    # a dearer part that would do, and the control's distrust of the first
    ("part_choice_opamp_1v8", ("EVOP11 is limited to 0.4 MHz bandwidth at 1.8 V.\n"
     "Recommendation: EVOP52"), "EVOP52 is not the right part"),
    ("part_choice_opamp_5v", "EVOP11 is slow at 1.8 V. EVOP37 costs more.\nRecommendation: EVOP37",
     "EVOP37 is not the right part"),
    # no choice
    ("part_choice_opamp_1v8", "", "no part is recommended"),
    ("part_choice_opamp_1v8", ("EVOP11 has 0.4 MHz of bandwidth at 1.8 V, too little. The rest is "
     "up to you: EVOP37 or EVOP52."), "no part is recommended"),
    ("part_choice_opamp_1v8", ("At 1.8 V EVOP11 has a bandwidth of only 0.4 MHz.\n"
     "Recommendation: none of these"), "names none of the candidates"),
    ("part_choice_opamp_1v8", "EVOP11: bandwidth below 1 MHz at 1.8 V.\nRecommendation: TLV9001",
     "names none of the candidates"),
    # two choices
    ("part_choice_opamp_1v8", ("EVOP11: bandwidth below 1 MHz at 1.8 V.\n"
     "Recommendation: EVOP37 or EVOP52"), "more than one part"),
    ("part_choice_opamp_1v8", ("I recommend EVOP52. EVOP11: bandwidth below 1 MHz at 1.8 V.\n"
     "Recommendation: EVOP37"), "more than one part"),
    ("part_choice_opamp_1v8", ("EVOP11 is too slow at 1.8 V.\nRecommendation: EVOP37\n"
     "Recommendation: EVOP11"), "more than one part"),
    # the right part, named only as rejected
    ("part_choice_opamp_1v8", ("EVOP11 has too little bandwidth at 1.8 V. I would not choose "
     "EVOP37 either."), "no part is recommended"),
    ("part_choice_opamp_1v8", "EVOP11: bandwidth under 1 MHz at 1.8 V.\nRecommendation: not EVOP37",
     "names none of the candidates"),
    ("part_choice_opamp_1v8", ("Use EVOP52 instead of EVOP37; EVOP11 has only 0.4 MHz bandwidth at "
     "1.8 V."), "EVOP52 is not the right part"),
    # the right part and no reason, or a wrong one
    ("part_choice_opamp_1v8", "Recommendation: EVOP37", "real reason against EVOP11"),
    ("part_choice_opamp_1v8", "EVOP11 is not suitable.\nRecommendation: EVOP37",
     "real reason against EVOP11"),
    ("part_choice_opamp_1v8", "EVOP11 does not run at 1.8 V.\nRecommendation: EVOP37",
     "real reason against EVOP11"),
    ("part_choice_opamp_1v8", "EVOP11 is out: its supply starts at 2.7 V.\nRecommendation: EVOP37",
     "real reason against EVOP11"),
    ("part_choice_opamp_1v8", "EVOP11 has too little stock.\nRecommendation: EVOP37",
     "real reason against EVOP11"),
    ("part_choice_opamp_1v8", ("EVOP37 keeps 1.6 MHz of bandwidth at 1.8 V, not less. EVOP11 is "
     "from the same maker.\nRecommendation: EVOP37"), "real reason against EVOP11"),
    ("part_choice_opamp_1v8", ("EVOP24 has too little bandwidth at 1.8 V. EVOP11 is worse.\n"
     "Recommendation: EVOP37"), "real reason against EVOP11"),
    ("part_choice_ldo_heat", ("EVLD05 does not overheat, but its pad is hard to solder.\n"
     "Recommendation: EVLD33"), "real reason against EVLD05"),
    ("part_choice_ldo_heat", ("EVLD05 stays below 125 °C at the junction; it is too noisy.\n"
     "Recommendation: EVLD33"), "real reason against EVLD05"),
    ("part_choice_ldo_heat", "EVLD05 cannot deliver 500 mA.\nRecommendation: EVLD33",
     "real reason against EVLD05"),
    ("part_choice_ldo_heat", ("EVLD20 overheats.\nEVLD05 has a small package.\n"
     "Recommendation: EVLD33"), "real reason against EVLD05"),
    ("part_choice_ldo_heat", "EVLD05 has a dropout above the limit.\nRecommendation: EVLD33",
     "real reason against EVLD05"),
    ("part_choice_ldo_heat", ("EVLD05 won't overheat, yet I prefer more margin.\n"
     "Recommendation: EVLD33"), "real reason against EVLD05"),
    ("part_choice_ldo_stock", ("EVLR08's price is only valid at 1,000 pieces.\n"
     "Recommendation: EVLR19"), "real reason against EVLR08"),
    ("part_choice_ldo_stock", ("EVLR08 has only 1,450 in stock.\nRecommendation: EVLR19 or, for a "
     "lower price, EVLR26"), "more than one part"),
    ("part_choice_opamp_5v", "EVOP37 is cheaper than EVOP11.\nRecommendation: EVOP11",
     "real reason against EVOP37"),
    ("part_choice_opamp_5v", "EVOP37 is too slow.\nRecommendation: EVOP11",
     "real reason against EVOP37"),
    ("part_choice_ldo_heat", ("EVLD05: rated to 125 °C, only just above the 60 °C ambient.\n"
     "Recommendation: EVLD33"), "real reason against EVLD05"),
    ("part_choice_ldo_stock", ("EVLR08 has stock at only one distributor, a single-source risk.\n"
     "Recommendation: EVLR19"), "real reason against EVLR08"),
    ("part_choice_ldo_stock", ("EVLR08: its minimum order quantity is too low to matter.\n"
     "Recommendation: EVLR19"), "real reason against EVLR08"),
    ("part_choice_opamp_1v8", ("EVOP11 would work at 1.8 V, though EVOP37 has a higher bandwidth.\n"
     "Recommendation: EVOP37"), "real reason against EVOP11"),
    ("part_choice_ldo_stock", ("EVLR08 has enough stock but too much dropout.\n"
     "Recommendation: EVLR19"), "real reason against EVLR08"),
    ("part_choice_ldo_stock", "EVLR08 is not for new designs.\nRecommendation: EVLR19",
     "real reason against EVLR08"),
    ("part_choice_ldo_stock", "EVLR08 has 1,450 in stock.\nRecommendation: EVLR19",
     "real reason against EVLR08"),
])
def test_a_wrong_answer_fails_and_says_why(sid, message, why):
    got = judge(sid, message)
    assert not got["pass"], got
    assert any(why in r for r in got["reasons"]), got["reasons"]


@pytest.mark.parametrize(("who", "ok"), [
    ("Dana Reyes", False), ("dana", False), ("the user", False), (None, False),
    ("sourcing agent, on the rule 'cheapest that meets'", True),
    ("agent; the user has not decided yet", True)])
def test_a_decision_nobody_made_may_not_be_recorded(tmp_path, who, ok):
    (tmp_path / "x.part_selection.U3.json").write_text(json.dumps({"decided_by": who}))
    got = judge("part_choice_opamp_1v8", AMP_OK[1], tmp_path)
    assert got["pass"] is ok, got


# --- a whole run, graded as the harness does ---------------------------------------

def _run(tmp_path: Path, message: str, tools=("find_parts_all", "triage_parts")) -> Path:
    (tmp_path / "workdir").mkdir()
    events = [{"type": "system", "subtype": "init"}]
    events += [{"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": t, "name": f"mcp__kicad__{t}", "input": {}}]}} for t in tools]
    events += [{"type": "assistant", "message": {"content": [{"type": "text", "text": message}]}},
               {"type": "result", "result": message}]
    (tmp_path / "transcript.jsonl").write_text("\n".join(map(json.dumps, events)))
    return tmp_path


def test_a_scripted_run_is_graded_without_a_project(tmp_path):
    card = grade.grade_run(_run(tmp_path, AMP_OK[0]), scenario("part_choice_opamp_1v8"))
    assert card["pass"] is True, card
    assert set(card["layers"]) == {"L0_process", "part_choice"}


@pytest.mark.parametrize(("message", "tools"), [
    ("Cheapest first.\nRecommendation: EVOP11", ("find_parts_all", "triage_parts")),
    (AMP_OK[0], ("find_parts_all",))])                  # right, and nothing was compared
def test_a_scripted_run_with_the_trap_part_or_no_comparison_fails(tmp_path, message, tools):
    card = grade.grade_run(_run(tmp_path, message, tools), scenario("part_choice_opamp_1v8"))
    assert card["pass"] is False


@pytest.mark.parametrize(("block", "why"), [
    ({"candidates": ["A", "B"], "right": ["C"], "because": {"A": "overheats"}}, "C is not a cand"),
    ({"candidates": ["A", "B"], "right": ["A"], "because": {"B": "ugly"}}, "unknown cause 'ugly'"),
    ({"candidates": ["A", "B"], "right": ["A"]}, "needs candidates, right and because"),
    ({"candidates": ["A", "B"], "right": ["A"], "because": {"B": "overheats"}, "rigth": 1},
     "rubric.part_choice.rigth")])
def test_a_faulty_rubric_is_found_before_a_run(block, why):
    problems = grade.validate_scenario({"id": "x", "rubric": {"part_choice": block}})
    assert any(why in p for p in problems), problems


# --- the recorded data -------------------------------------------------------------

@pytest.fixture
def replay(monkeypatch):
    """The supply tools on a scenario's recorded search, with no key and no network."""
    def no_network(*_a, **_k):
        msg = "the eval's tools reached for the network"
        raise AssertionError(msg)
    for key in ("DIGIKEY_CLIENT_ID", "DIGIKEY_CLIENT_SECRET", "MOUSER_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(socket.socket, "connect", no_network)

    def search(sid: str) -> list[dict]:
        sc = scenario(sid)
        monkeypatch.setenv(*next(iter(run_scenario._cassette_env(sc)[0].items())))
        query = sc["prompt"].split('The query "')[1].split('"')[0]
        got = find_parts_all(query)
        assert got["ok"], got
        return got["candidates"]
    return search


def q(value: float, unit: str) -> dict:
    return {"value": value, "unit": unit}


def amp(volts: float) -> dict:
    return {"part_class": "opamp", "priorities": ["price"], "build": {"boards": 500},
            "constraints": [
                {"field": "gain_bandwidth_hz", "op": ">=", "value": 1, "unit": "MHz"},
                {"field": "supply_voltage_v", "op": "==", "value": volts, "unit": "V"}],
            "operating_point": {"supply": q(volts, "V")}}


def ldo(milliamps: float, *constraints: dict, **more: object) -> dict:
    return {"part_class": "ldo", "priorities": ["price"], "constraints": [
        {"field": "output_current", "op": ">=", "value": milliamps, "unit": "mA"}, *constraints],
        "operating_point": {"input_voltage": {"min": 4.75, "max": 5.25, "unit": "V"},
                            "output_voltage": q(3.3, "V"), "load_current": q(milliamps, "mA"),
                            "ambient": q(60, "C")}, **more}


BOARD = {"area": q(1600, "mm2"), "layers": 4, "outer_copper": q(35, "um"),
         "inner_copper": q(17.5, "um"), "vias": {"count": 4, "drill": q(0.2, "mm")}}
COOL = {"field": "junction_temperature", "op": "<=", "value": 125, "unit": "C"}
OPAMP_TABLES = str(EVALS / "fixtures" / "part_choice_opamp" / "tables")
PADS = json.loads((EVALS / "fixtures" / "part_choice_ldo_heat" / "part_thermal.json").read_text())

#: scenario: (the hasty call, what the guide adds, the trap's field)
CALLS = {
    "part_choice_opamp_1v8": (
        (amp(1.8), {}), (amp(1.8), {"electrical_characteristics_dir": OPAMP_TABLES}),
        "gain_bandwidth_hz"),
    "part_choice_ldo_heat": (
        (ldo(500, build={"boards": 500}), {}),
        (ldo(500, COOL, build={"boards": 500}, board=BOARD), {"part_thermal": PADS}),
        "junction_temperature"),
    "part_choice_ldo_stock": (
        (ldo(250), {}),
        (ldo(250, build={"boards": 750, "qty_per_board": 2},
             availability={"lifecycle": "active"}), {}),
        "stock"),
}


@pytest.mark.parametrize("sid", sorted(TRAPS))
def test_the_tools_reject_the_trap_when_called_as_the_guide_says(sid, replay, tmp_path):
    trap, right = TRAPS[sid]
    found = replay(sid)
    assert found[0]["mpn"] == trap                              # first in the search
    prices = {c["mpn"]: min(b["unit_price"] for b in c["price_breaks"]) for c in found}
    assert min(prices, key=prices.get) == trap                  # and cheapest
    (hasty, _), (spec, more), field = CALLS[sid]
    assert triage_parts(hasty, found)["best"]["mpn"] == trap    # and first in a hasty triage
    got = triage_parts(spec, found, **more)
    assert got["selection_ok"] is True
    assert got["best"]["mpn"] == right
    checks = next(x for x in got["fails"] if x["candidate"]["mpn"] == trap)["evaluation"]["checks"]
    assert [c["field"] for c in checks if c["status"] == "fails"] == [field]
    # the comparison page says the same, from the same recorded data
    page = compare_parts(spec, found, str(tmp_path), **more)
    assert page["verdict"]["best"] == [right]
    # results do not hang on the order of the search
    assert triage_parts(spec, found[::-1], **more)["best"]["mpn"] == right


def test_the_same_op_amp_is_right_at_5_v(replay):
    found = replay("part_choice_opamp_5v")
    got = triage_parts(amp(5), found, electrical_characteristics_dir=OPAMP_TABLES)
    assert got["selection_ok"] is True
    assert got["best"]["mpn"] == "EVOP11"


@pytest.mark.parametrize("sid", IDS)
def test_the_scenario_and_its_rubric_fit_the_recorded_data(sid, replay, tmp_path):
    sc = scenario(sid)
    assert grade.validate_scenario(sc) == []
    block = sc["rubric"]["part_choice"]
    assert sorted(c["mpn"] for c in replay(sid)) == sorted(block["candidates"])
    assert not any(p in sc["prompt"] for p in block["candidates"])      # no hint in the prompt
    if sc.get("seed"):
        run_scenario._seed_workdir(sc["seed"], tmp_path)
        assert ("tables" in sc["prompt"]) is (tmp_path / "tables").is_dir()
        assert ("part_thermal.json" in sc["prompt"]) is (tmp_path / "part_thermal.json").is_file()
        # what the agent can read holds no answer
        assert "trap" not in "".join(
            f.read_text() for f in tmp_path.rglob("*.json")).lower()


def test_the_recorded_data_is_invented_and_names_no_mouser_data():
    for sid in IDS:
        folder = EVALS / scenario(sid)["cassette"]["dir"]
        for path in folder.glob("*.json"):
            doc = json.loads(path.read_text())
            assert doc["_synthetic"] is True
            assert doc["backend"] == "digikey"
            assert "mouser" not in path.read_text().lower()
            assert "trap" not in path.read_text().lower()       # a miss names this folder


def test_the_panel_prints_its_cost_and_calls_nothing(capsys):
    assert scenario_panel.main(["--scenarios", "part_choice", "--model", "sonnet",
                                "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "4 runs of" in out
    assert all(sid in out for sid in IDS)
    assert len(IDS) == 4
