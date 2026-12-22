"""#110 part C — the reader-task question generator, grader, relabelling and the
label-soup positive control (experiments/reader_task_110/). The kicad-cli tests read
the committed sch_gd goldens of the two pilot circuits; the grader and netlist
comparison tests are synthetic."""

import importlib.util
import math
import re
import shutil
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
EXP = REPO / "experiments/reader_task_110"
GOLDENS = REPO / "kicad_mcp/tests/goldens/sch_gd_emit"
PILOT = ("crystal_load_caps", "ldo_3v3_board")
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")


def load(name):
    if str(EXP) not in sys.path:
        sys.path.insert(0, str(EXP))
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, EXP / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # a dataclass needs its module registered
    spec.loader.exec_module(mod)
    return mod


Q = load("reader_questions")


def sheet(tmp_path, fx):
    p = tmp_path / f"{fx}.kicad_sch"
    p.write_text((GOLDENS / f"{fx}.canon.sch").read_text())
    return p


# ---------------------------------------------------------------------- synthetic netlists
def nl(nets, comps=None, pintype=None):
    comps = comps or {r: {"value": "1k", "lib": "Device:R"} for n in nets.values() for r, _ in n}
    return Q.Netlist(comps, {k: frozenset(v) for k, v in nets.items()}, pintype or {})


def test_grader_accepts_equivalent_forms():
    refset = {"answer_kind": "refset", "key": ["C1", "J1", "U1"]}
    for a in ("C1, J1, U1", "u1 j1 c1", "J1; C1 and U1", "C1,J1,U1.", ["U1", "C1", "J1"]):
        assert Q.grade(refset, a)["correct"] and not Q.grade(refset, a)["hedge"], a
    path = {"answer_kind": "path", "key": ["R1", "D1"]}
    for a in ("R1, D1", "R1 -> D1", "R1 → D1", "r1 > d1"):
        assert Q.grade(path, a)["correct"], a
    net = {"answer_kind": "net", "key": "VIN"}
    for a in ("VIN", "/VIN", "net VIN", " vin ", '"VIN"'):
        assert Q.grade(net, a)["correct"], a
    for key, a in (
        ("22pF", "22 pF"),
        ("22pF", "22p"),
        ("10uF", "10µF"),
        ("4.7k", "4k7"),
        ("1k", "1 kΩ"),
        ("1k", "1000"),
        ("12MHz", "12 MHz"),
        ("27R", "27"),
        ("GRN", "grn"),
    ):
        assert Q.grade({"answer_kind": "value", "key": key}, a)["correct"], (key, a)


def test_grader_rejects_wrong_answers_and_flags_hedges():
    refset = {"answer_kind": "refset", "key": ["C1", "J1", "U1"]}
    for a in ("C1, J1", "C1, J1, U1, C2", "C2"):
        g = Q.grade(refset, a)
        assert not g["correct"] and not g["hedge"] and not g["lenient"], a
    assert not Q.grade({"answer_kind": "path", "key": ["R1", "D1"]}, "D1, R1")[
        "correct"
    ]  # order matters
    assert not Q.grade({"answer_kind": "net", "key": "VIN"}, "+3V3")["correct"]
    assert not Q.grade({"answer_kind": "value", "key": "22pF"}, "22nF")["correct"]
    assert not Q.grade({"answer_kind": "value", "key": "1M"}, "1m")["correct"]  # mega != milli
    for a in (Q.CANT_TELL, "can't tell", "Cannot tell", "", None):
        assert Q.grade(refset, a) == {
            "correct": False,
            "hedge": True,
            "lenient": False,
            "misread": False,
        }, a
    # a bare number is an answer, not a hedge (the pilot's first report graded "470" as a hedge)
    ok = Q.grade({"answer_kind": "value", "key": "470"}, "470")
    assert ok["correct"] and not ok["hedge"]
    bad = Q.grade({"answer_kind": "value", "key": "470"}, "47")
    assert not bad["correct"] and not bad["hedge"]


def test_same_netlist_sees_a_moved_pin_a_renamed_net_and_a_changed_value():
    a = nl(
        {
            "/VIN": [("C1", "1"), ("U1", "3")],
            "GND": [("C1", "2"), ("U1", "1")],
            "Net-(U1-2)": [("U1", "2")],
        }
    )
    assert Q.same_netlist(a, a) == {}
    moved = nl(
        {
            "/VIN": [("C1", "1")],
            "GND": [("C1", "2"), ("U1", "1"), ("U1", "3")],
            "Net-(U1-2)": [("U1", "2")],
        }
    )
    assert "partition" in Q.same_netlist(a, moved)
    renamed = nl(
        {
            "/VCC": [("C1", "1"), ("U1", "3")],
            "GND": [("C1", "2"), ("U1", "1")],
            "Net-(U1-2)": [("U1", "2")],
        }
    )
    assert Q.same_netlist(a, renamed)["names"] == [("/VIN", "/VCC")]
    auto = nl(
        {
            "/VIN": [("C1", "1"), ("U1", "3")],
            "GND": [("C1", "2"), ("U1", "1")],
            "Net-(C9-1)": [("U1", "2")],
        }
    )
    assert Q.same_netlist(a, auto) == {}  # an auto-name is compared by its pins only
    named = nl(
        {
            "/VIN": [("C1", "1"), ("U1", "3")],
            "GND": [("C1", "2"), ("U1", "1")],
            "/N1": [("U1", "2")],
        }
    )
    assert Q.same_netlist(a, named)["names"] == [("Net-(U1-2)", "/N1")]
    assert Q.same_netlist(a, named, b_may_name_auto=True) == {}
    value = Q.Netlist({**a.comps, "C1": {"value": "2k", "lib": "Device:R"}}, a.nets, {})
    assert "comps" in Q.same_netlist(a, value)


@needs_cli
@pytest.mark.parametrize("fx", PILOT)
def test_same_netlist_gives_the_same_questions(tmp_path, fx):
    s = sheet(tmp_path, fx)
    ids = Q.sheet_pin_ids(s.read_text())
    one = Q.generate(Q.load_netlist(s), ids, "seed-a")
    two = Q.generate(Q.load_netlist(s), ids, "seed-a")
    assert one == two
    assert 8 <= len(one) <= Q.MAX_QUESTIONS
    fams = [q["family"] for q in one]
    assert all(fams.count(f) <= Q.PER_FAMILY for f in set(fams))
    assert len(set(fams)) >= 4
    for q in one:  # every key is the netlist's own, and non-empty
        assert q["key"] and Q.solve(q["spec"], Q.load_netlist(s)) == q["key"]
    assert Q.generate(Q.load_netlist(s), ids, "seed-b") != one or len(one) < 3


@needs_cli
def test_pins_the_drawing_hides_are_never_asked(tmp_path):
    """crystal_load_caps' "MCU" is a Conn_01x08 with pin numbers AND names hidden, so no
    question names a U1 pin; ldo_3v3_board's AMS1117 shows both, so its pins are named as
    number + name."""
    ids = Q.sheet_pin_ids(sheet(tmp_path, "crystal_load_caps").read_text())
    assert ids["U1"] == {} and ids["Y1"] == {} and ids["Cl1"] == {}
    qs = Q.generate(Q.load_netlist(sheet(tmp_path, "crystal_load_caps")), ids, "seed-a")
    assert not any(re.search(r"\bpin \w+ \(|\bpin \d", q["text"]) for q in qs)
    ids = Q.sheet_pin_ids(sheet(tmp_path, "ldo_3v3_board").read_text())
    assert ids["U1"] == {"1": "pin 1 (GND)", "2": "pin 2 (VO)", "3": "pin 3 (VI)"}
    assert ids["J1"] == {"1": "pin 1", "2": "pin 2"}


@needs_cli
def test_path_questions_refuse_rail_endpoints_and_a_route_through_an_ic(tmp_path):
    """The pilot's first set asked "from VIN to GND" (key [C1]); the model read
    VIN -> U1 -> +3V3 -> R1 -> D1 -> GND on the soup. Rail endpoints are refused, and a
    chain through an IC counts as a second chain."""
    n = Q.load_netlist(sheet(tmp_path, "ldo_3v3_board"))
    ids = Q.sheet_pin_ids(sheet(tmp_path, "ldo_3v3_board").read_text())
    assert Q.candidates(n, ids)["path"] == []
    assert len(Q._loose_chains(n, {"/VIN"}, {"GND"})) > 1


@needs_cli
@pytest.mark.parametrize("fx", PILOT)
def test_relabelled_sheet_rederives_the_relabelled_key(tmp_path, fx):
    s = sheet(tmp_path, fx)
    n = Q.load_netlist(s)
    ids = Q.sheet_pin_ids(s.read_text())
    qs = Q.generate(n, ids, "seed-a")
    refs, nets = Q.relabel_maps(n, "seed-a")
    assert sorted(refs) == sorted(n.comps) and len(set(refs.values())) == len(refs)
    assert all(
        Q.ref_prefix(new) == Q.ref_prefix(old) for old, new in refs.items()
    )  # LED1 stays LEDn
    r = tmp_path / f"{fx}_relabelled.kicad_sch"
    r.write_text(Q.relabel_sheet(s.read_text(), refs, nets))
    n2 = Q.load_netlist(r)
    assert sorted(n2.comps) == sorted(refs.values())
    rq = Q.relabel_questions(qs, ids, refs, nets)
    assert [q["id"] for q in rq] == [q["id"] for q in qs]
    for q in rq:
        assert Q.solve(q["spec"], n2) == q["key"], q
    if fx == "ldo_3v3_board":  # the one local net is renamed in the sheet and the questions
        assert nets == {"VIN": nets["VIN"]} and nets["VIN"].startswith("SIG")
        assert f"/{nets['VIN']}" in n2.nets and "/VIN" not in n2.nets


@needs_cli
def test_a_pair_whose_netlists_differ_is_refused(tmp_path):
    a = sheet(tmp_path, "ldo_3v3_board")
    b = tmp_path / "moved.kicad_sch"
    b.write_text(a.read_text().replace('(label "VIN"', '(label "VIN_B"'))  # renames the drawn net
    with pytest.raises(Q.PairRefused, match="netlists differ"):
        Q.generate_pair(a, b, "seed-a")
    c = tmp_path / "other.kicad_sch"
    c.write_text((GOLDENS / "crystal_load_caps.canon.sch").read_text())
    with pytest.raises(Q.PairRefused):
        Q.generate_pair(a, c, "seed-a")
    assert Q.generate_pair(a, a, "seed-a") == Q.generate(
        Q.load_netlist(a), Q.sheet_pin_ids(a.read_text()), "seed-a"
    )


@needs_cli
@pytest.mark.parametrize("fx", PILOT)
def test_label_soup_carries_the_shipped_netlist_and_is_erc_clean(tmp_path, fx):
    soup_mod = load("label_soup")
    build = load("build_reader_ballot")
    s = sheet(tmp_path, fx)
    out = tmp_path / f"{fx}_soup.kicad_sch"
    out.write_text(soup_mod.soup(s))
    a, b = Q.load_netlist(s), Q.load_netlist(out)
    assert Q.same_netlist(a, b, b_may_name_auto=True) == {}
    text = out.read_text()
    assert (
        "(junction" not in text and '(lib_id "power:GND")' not in text and "(text_box" not in text
    )
    # every wire is a single 2.54 mm pin stub: no wire joins two parts
    for x1, y1, x2, y2 in re.findall(
        r"\(pts \(xy ([\d.]+) ([\d.]+)\) \(xy ([\d.]+) ([\d.]+)\)\)", text
    ):
        assert abs(abs(float(x1) - float(x2)) + abs(float(y1) - float(y2)) - 2.54) < 1e-6
    erc = build.erc(out)
    assert erc["errors"] == 0, erc
    qs = Q.generate_pair(
        s, out, "seed-a", b_may_name_auto=True
    )  # keys re-derived from the soup too
    assert qs and all(Q.solve(q["spec"], b) == q["key"] for q in qs)


# ------------------------------------------------- session 2: lenient grade, value-question rule
NAMES = {"refs": ["C1", "C2", "D1", "J1", "J2", "U1"], "nets": ["+3V3", "GND", "VIN"]}


def test_lenient_refset_keeps_only_the_sheets_refdes_and_strict_stays():
    q = {"answer_kind": "refset", "key": ["C1", "C2", "D1", "J1", "J2", "U1"]}
    for a in (
        "(GND) so, C1,U1,C2,J2,D1,J1",
        "all to GND: C1, C2, D1, J1, J2, U1",
        "C1 C2 D1 J1 J2 U1 (all have GND)",
    ):
        g = Q.grade(q, a, NAMES)
        assert g["lenient"] and not g["correct"], a  # the old strict grade is kept beside it
    assert Q.grade(q, "C1 C2 D1 J1 J2 U1")["correct"]
    assert not Q.grade(q, "so: C1, U1", NAMES)["lenient"]  # a missing part is still a miss
    assert not Q.grade(q, "(GND) so, C1,U1,C2,J2,D1,J1")[
        "lenient"
    ]  # no sheet names: lenient = strict
    path = {"answer_kind": "path", "key": ["C1", "D1"]}
    assert Q.grade(path, "first C1 then D1", NAMES)["lenient"]
    assert not Q.grade(path, "D1 then C1", NAMES)["lenient"]


def test_lenient_net_accepts_a_rail_without_its_plus_only_when_unambiguous():
    q = {"answer_kind": "net", "key": "+3V3"}
    g = Q.grade(q, "3v3", NAMES)
    assert g["lenient"] and not g["correct"]
    both = {"refs": NAMES["refs"], "nets": ["+3V3", "3V3", "GND"]}  # a bare 3V3 net exists too
    assert not Q.grade(q, "3v3", both)["lenient"]
    assert not Q.grade({"answer_kind": "net", "key": "VIN"}, "+VIN", NAMES)["lenient"]


def test_lenient_value_reads_the_one_value_token_and_flags_a_refdes_answer():
    q = {"answer_kind": "value", "key": "10uF"}
    g = Q.grade(q, "10uF (both C1 and C2 are the same)", NAMES)
    assert g["lenient"] and not g["correct"] and not g["misread"]
    assert not Q.grade(q, "10uF or 1uF", NAMES)["lenient"]  # two values: no reading wins
    m = Q.grade(q, "C2", NAMES)
    assert m["misread"] and not m["lenient"] and not m["correct"]
    assert not Q.grade(q, "1uF", NAMES)["misread"]


def _two_caps(v2):
    comps = {
        "C1": {"value": "10uF", "lib": "Device:C"},
        "C2": {"value": v2, "lib": "Device:C"},
        "Q1": {"value": "Q", "lib": "Device:Q_NPN_BCE"},
        "Q2": {"value": "Q", "lib": "Device:Q_NPN_BCE"},
    }
    return nl(
        {
            "/A": [("Q1", "1"), ("C1", "1")],
            "/B": [("Q2", "1"), ("C1", "2")],
            "/C": [("Q2", "3"), ("C2", "1")],
            "/D": [("Q1", "3"), ("C2", "2")],
        },
        comps,
    )


def test_a_value_question_that_needs_no_locating_is_dropped():
    spec = {
        "family": "value",
        "kind": "capacitor",
        "a": {"t": "pin", "ref": "Q1", "pin": "1"},
        "b": {"t": "pin", "ref": "Q2", "pin": "1"},
    }
    same = _two_caps("10uF")
    assert "C1, C2" in Q.value_without_locating(spec, same)
    assert Q.value_without_locating(spec, _two_caps("1uF")) is None
    ids = {"Q1": {"1": "pin 1", "3": "pin 3"}, "Q2": {"1": "pin 1", "3": "pin 3"}}
    assert Q.candidates(same, ids)["value"] == []
    assert Q.candidates(_two_caps("1uF"), ids)["value"]
    other = {"family": "net_members", "net": "A"}
    old = [
        {
            "id": "q01",
            "family": "net_members",
            "answer_kind": "refset",
            "spec": other,
            "text": "old",
            "key": ["C1", "Q1"],
        },
        {
            "id": "q02",
            "family": "value",
            "answer_kind": "value",
            "spec": spec,
            "text": "old",
            "key": "10uF",
        },
    ]
    kept, dropped = Q.session_questions(old, same, ids)
    assert (
        [q["id"] for q in kept] == ["q01"]
        and kept[0]["spec"] == other
        and kept[0]["key"] == ["C1", "Q1"]
    )
    assert dropped == [
        {"id": "q02", "family": "value", "reason": Q.value_without_locating(spec, same)}
    ]
    kept, dropped = Q.session_questions(old, _two_caps("1uF"), ids)
    assert dropped == [] and kept[1]["text"].endswith(Q.VALUE_HINT)


def test_value_question_and_page_say_what_to_type():
    spec = {
        "family": "value",
        "kind": "capacitor",
        "a": {"t": "net", "name": "VCC"},
        "b": {"t": "net", "name": "GND"},
    }
    assert Q.render(spec, {}).endswith("Give the value (e.g. 10uF), not the reference designator.")
    build = load("build_reader_ballot")
    html = build.page({"ballot_id": "x", "build": "y", "answers_name": "a.json", "sheets": []})
    assert "reference designators only; no notes" in html
    assert build.leaks(html) == []


SH = load("score_human")


def test_sign_test_and_crossover_recover_a_planted_effect():
    assert (
        SH.sign_test(5, 5) == 1 / 32 and SH.sign_test(4, 5) == 6 / 32 and SH.sign_test(0, 3) == 1.0
    )
    tau, pi = 8.0, 3.0  # soup 8 s slower; period 1 is 3 s slower (learning)
    base = {"a": 10.0, "b": 14.0, "c": 20.0, "d": 12.0, "e": 16.0}
    soup_first = {"a", "c", "e"}  # a 3:2 split, as session 1 was

    def t(fx, cond, period):
        return base[fx] + (tau if cond == "soup" else 0) + (pi if period == 1 else 0)

    per = {}
    for fx in base:
        c1, c2 = ("soup", "shipped") if fx in soup_first else ("shipped", "soup")
        per[fx] = {1: (c1, t(fx, c1, 1)), 2: (c2, t(fx, c2, 2))}
    x = SH.crossover(per)
    assert math.isclose(x["period_effect_s"], pi) and math.isclose(x["soup_minus_shipped_s"], tau)
    for fx, r in x["circuits"].items():
        assert math.isclose(r["corrected"], tau)
        assert math.isclose(r["delta"], tau + (pi if fx in soup_first else -pi))
    assert x["soup_slower"] == 5 and x["n"] == 5 and x["sign_p_one_sided"] == 1 / 32
    one_order = SH.crossover({fx: per[fx] for fx in soup_first})
    assert one_order["period_effect_s"] is None and one_order["n"] == 0


def test_crossover_rows_compare_only_the_questions_both_sessions_asked():
    def row(s, cond, qid, secs):
        return {"session": s, "circuit": "c", "condition": cond, "id": qid, "seconds": secs}

    s1 = [row(1, "soup", "q01", 30), row(1, "soup", "q02", 50), row(1, "soup", "q03", 99)]
    s2 = [
        row(2, "shipped", "q01", 10),
        row(2, "shipped", "q02", 20),
    ]  # q03 was dropped before session 2
    per = SH.crossover_rows(s1, s2)
    assert per["c"] == {1: ("soup", 40), 2: ("shipped", 15), "questions": 2}


def test_relabel_keeps_the_whole_ref_prefix():
    n = nl({"/A": [("LED1", "1"), ("RL1", "1"), ("Cl1", "1"), ("Cvcc", "1"), ("C1", "1")]})
    refs, _ = Q.relabel_maps(n, "seed-a")
    assert {Q.ref_prefix(v) for v in refs.values()} == {"LED", "RL", "Cl", "Cvcc", "C"}
    assert len(set(refs.values())) == len(refs)
