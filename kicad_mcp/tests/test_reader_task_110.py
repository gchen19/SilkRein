"""#110 part C — the reader-task question generator, grader, relabelling and the
label-soup positive control (experiments/reader_task_110/). The kicad-cli tests read
the committed sch_gd goldens of the two pilot circuits; the grader and netlist
comparison tests are synthetic."""

import importlib.util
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
        assert Q.grade(refset, a) == {"correct": True, "hedge": False}, a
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
        assert Q.grade(refset, a) == {"correct": False, "hedge": False}, a
    assert not Q.grade({"answer_kind": "path", "key": ["R1", "D1"]}, "D1, R1")[
        "correct"
    ]  # order matters
    assert not Q.grade({"answer_kind": "net", "key": "VIN"}, "+3V3")["correct"]
    assert not Q.grade({"answer_kind": "value", "key": "22pF"}, "22nF")["correct"]
    assert not Q.grade({"answer_kind": "value", "key": "1M"}, "1m")["correct"]  # mega != milli
    for a in (Q.CANT_TELL, "can't tell", "Cannot tell", "", None):
        assert Q.grade(refset, a) == {"correct": False, "hedge": True}, a
    # a bare number is an answer, not a hedge (the pilot's first report graded "470" as a hedge)
    assert Q.grade({"answer_kind": "value", "key": "470"}, "470") == {
        "correct": True,
        "hedge": False,
    }
    assert Q.grade({"answer_kind": "value", "key": "470"}, "47") == {
        "correct": False,
        "hedge": False,
    }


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
    assert all(new[0] == old[0].upper() for old, new in refs.items())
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
