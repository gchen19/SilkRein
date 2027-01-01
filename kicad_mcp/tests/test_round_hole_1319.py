"""#1319: ``check_placement`` tests a hole as it is drilled, not the square round it. KiCad is the
oracle for a hole in a courtyard."""

from __future__ import annotations

import json
import math
import random
import shutil
import subprocess

import pytest
from silkrein.layout.authoring.pcb.placement_check import check_placement

from .placement_1892_boards import chip, toy_board

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


def hole(x, y, rot=0, *, drill="3.2", size=(3.2, 3.2), crt=None):
    return {"ref": "MH1", "at": (x, y, rot), "crt": crt, "pads": [("", 0, 0, *size, "", drill)]}


def rows(tmp_path, *parts, name="toy"):
    pcb = tmp_path / f"{name}.kicad_pcb"
    pcb.write_text(toy_board(list(parts)))
    got = check_placement(pcb, run_drc=False)
    return [r["in_courtyard_of"] for r in got["pth_in_courtyard"]], [
        r["refs"] for r in got["courtyard_overlaps"]
    ]


def test_a_resistor_at_the_corner_of_the_square_round_a_hole_is_clear_of_it(tmp_path):
    """Its courtyard's corner is 1.52 and 1.49 mm from the centre of the 3.2 mm hole, as on
    t5_adcfront: inside the square, 0.53 mm clear of the edge."""
    turned = chip("R1", 10 - 1.52 - 0.73, 10 + 1.49 + 1.48, 270)
    assert rows(tmp_path, hole(10, 10), turned) == ([], [])


def test_a_resistor_over_the_edge_of_the_hole_is_reported_both_ways(tmp_path):
    beside = chip("R1", 10 - 1.5 - 1.48, 10)
    assert rows(tmp_path, hole(10, 10), beside) == (["R1"], [["MH1", "R1"]])


def test_a_part_without_a_courtyard_that_is_more_than_a_hole_keeps_its_box(tmp_path):
    two = hole(10, 10)
    two["pads"].append(("1", 0, 2, 1, 1, "A"))
    near = chip("R1", 10 - 1.52 - 0.73, 10 - 1.49 - 1.48, 270)
    assert rows(tmp_path, two, near) == ([], [["MH1", "R1"]])


def test_a_slot_is_as_wide_as_it_is_drilled(tmp_path):
    """4 mm long, 1 mm wide: a part above its middle is clear, one at its end is not."""
    slot = hole(10, 10, drill="oval 4 1", size=(4.4, 1.4), crt=(-0.1, -0.1, 0.1, 0.1))
    assert rows(tmp_path, slot, chip("R1", 10, 10 - 0.6 - 0.73))[0] == []
    assert rows(tmp_path, slot, chip("R1", 10 + 1.9 + 1.48, 10))[0] == ["R1"]


def kicad(pcb):
    rep = pcb.with_suffix(".drc.json")
    subprocess.run(
        ["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all", "-o", rep, pcb],
        capture_output=True, timeout=120, check=False, stdin=subprocess.DEVNULL,
    )  # fmt: skip
    kinds = {v["type"] for v in json.loads(rep.read_text())["violations"]}
    return bool(kinds & {"pth_inside_courtyard", "npth_inside_courtyard"})


@needs_kicad
@pytest.mark.parametrize("drill", ["3.2", "oval 4 1.2"])
def test_kicad_says_the_same_of_holes_near_the_edge(tmp_path, drill):
    rng, said = random.Random(1319), []
    for n in range(12):
        turn, far = rng.uniform(0, 2 * math.pi), rng.uniform(1.6, 3.4)
        part = chip("R1", 10 + far * math.cos(turn), 10 + far * math.sin(turn), rng.choice([0, 90]))
        drilled = hole(10, 10, rng.choice([0, 90]), drill=drill, crt=(-0.1, -0.1, 0.1, 0.1))
        ours = bool(rows(tmp_path, drilled, part, name=f"toy{n}")[0])
        said.append((ours, kicad(tmp_path / f"toy{n}.kicad_pcb")))
    assert all(a == b for a, b in said), said
    assert {a for a, _ in said} == {True, False}


def test_copper_that_is_off_its_hole_is_held_where_the_copper_is(tmp_path):
    """A 6 mm round pad 2 mm to the right of its hole reaches 5 mm out on that side."""
    pad = hole(10, 10, drill="1 (offset 2 0)", size=(6, 6))
    assert rows(tmp_path, pad, chip("R1", 15.3, 10))[1] == [["MH1", "R1"]]
    assert rows(tmp_path, pad, chip("R1", 4.7, 10))[1] == []
