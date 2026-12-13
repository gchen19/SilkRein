"""SR-3502 — two pads of one number in a catalog footprint get two uuids.

``_emit_pad`` seeded a pad's uuid with ``<ref>:pad:<num>``, so SOT-223's tab
and centre lead (both pad 2) were one item to KiCad, which resolves a DRC item
by uuid: a clearance violation at the tab was reported at the centre lead,
6.3 mm away, and an open between the two named the same pad twice.

The first pad of a number keeps the old seed, so a footprint without a repeated
number is emitted byte for byte as before.
"""
from __future__ import annotations

import collections
import re
import shutil

import pytest

from kicad_mcp import sexpr
from kicad_mcp.authoring.pcb.sexpr_emit import _deterministic_uuid, _pad_uuid_seeds
from kicad_mcp.authoring.pcb_writer import (
    FOOTPRINT_CATALOG,
    STATIC_FOOTPRINT_FAMILIES,
    build_pcb,
    register_footprint,
)

_UUID = re.compile(r'\((?:uuid|tstamp) "?([0-9a-f-]{36})"?\)')
SPLIT = "11d:split_3502"

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


@pytest.fixture(autouse=True)
def _restore_catalog():
    before = dict(FOOTPRINT_CATALOG)
    yield
    FOOTPRINT_CATALOG.clear()
    FOOTPRINT_CATALOG.update(before)


def _spec(fp: str, *, layer: str = "F.Cu", rot: float = 0.0, extra=()) -> dict:
    nums = sorted({str(n) for n, _pos, _size in FOOTPRINT_CATALOG[fp]["pads"]})
    part = {"ref": "U1", "value": "v", "footprint": fp, "pcb_at_mm": [100, 60],
            "layer": layer, "pcb_rotation_deg": rot}
    nets = [{"name": f"N{n}", "nodes": [["U1", n]]} for n in nums]
    nets += [{"name": f"{ref}_{n}", "nodes": [[ref, n]]}
             for ref, _fp, _at in extra for n in ("1", "2")]
    return {"parts": [part, *({"ref": r, "value": "v", "footprint": f, "pcb_at_mm": list(at)}
                              for r, f, at in extra)],
            "nets": nets}


def _repeated(text: str) -> dict[str, int]:
    return {u: n for u, n in collections.Counter(_UUID.findall(text)).items() if n > 1}


def _pads(text: str, ref: str = "U1") -> list[tuple[str, tuple[float, float], str]]:
    """``(number, (x, y), uuid)`` of ``ref``'s pads, in file order."""
    for fp in sexpr.find_all(sexpr.loads(text), "footprint"):
        if any(p[1] == "Reference" and p[2] == ref for p in sexpr.find_all(fp, "property")):
            return [(str(p[1]), tuple(float(v) for v in sexpr.first(p, "at")[1:3]),
                     str(sexpr.first(p, "uuid")[1])) for p in sexpr.find_all(fp, "pad")]
    raise AssertionError(ref)


def _split_entry() -> dict:
    """What ``footprint_to_catalog_entry`` hands the catalog emitter for a
    package with a split exposed pad: one number on three lands."""
    return {"pads": [("1", (-1.5, 0.0), (0.6, 0.6)),
                     ("2", (0.5, -1.0), (0.8, 0.8)),
                     ("2", (0.5, 0.0), (0.8, 0.8)),
                     ("2", (0.5, 1.0), (0.8, 0.8)),
                     ("3", (1.8, 0.0), (0.6, 0.6))],
            "attr": "smd", "namespace": "Split3502"}


# --- the seeds ---------------------------------------------------------------


def test_first_pad_of_a_number_keeps_the_seed_and_later_ones_count_up():
    assert _pad_uuid_seeds("U1:pad", ["2", "1", "2", "3", "2"]) == [
        "U1:pad:2", "U1:pad:1", "U1:pad:2:1", "U1:pad:3", "U1:pad:2:2"]
    assert _pad_uuid_seeds("U1:pad", ["1", "2", "A1"]) == ["U1:pad:1", "U1:pad:2", "U1:pad:A1"]


def test_an_ordinal_never_lands_on_another_pads_own_seed():
    seeds = _pad_uuid_seeds("U1:pad", ["2", "2", "2:1", "2", "2:1"])
    assert seeds == ["U1:pad:2", "U1:pad:2:2", "U1:pad:2:1", "U1:pad:2:3", "U1:pad:2:1:1"]
    assert len(set(seeds)) == len(seeds)


# --- SOT-223: the one static family with a repeated number -------------------


def test_sot223_is_the_only_static_family_that_repeats_a_pad_number():
    """The census the fix rests on. A new family that repeats a number is
    covered by the same code; this only keeps the statement in the issue true."""
    repeats = {}
    for key in STATIC_FOOTPRINT_FAMILIES:
        counts = collections.Counter(str(n) for n, _p, _s in FOOTPRINT_CATALOG[key]["pads"])
        if max(counts.values()) > 1:
            repeats[key] = {n: k for n, k in counts.items() if k > 1}
    assert repeats == {"SOT-223": {"2": 2}}


def test_sot223_tab_keeps_its_uuid_and_the_centre_lead_gets_its_own(tmp_path):
    out = tmp_path / "o.kicad_pcb"
    build_pcb(_spec("SOT-223"), out, place_board=False)
    text = out.read_text()
    assert not _repeated(text)
    two = [(at, u) for n, at, u in _pads(text) if n == "2"]
    assert [at for at, _u in two] == [(3.15, 0.0), (-3.15, 0.0)]       # tab, then lead
    assert [u for _at, u in two] == [_deterministic_uuid("U1:pad:2"),
                                     _deterministic_uuid("U1:pad:2:1")]


@pytest.mark.parametrize("layer", ["F.Cu", "B.Cu"])
@pytest.mark.parametrize("rot", [0.0, 90.0])
def test_no_static_family_repeats_a_uuid_and_first_pads_keep_the_old_seed(tmp_path, layer, rot):
    for key in sorted(STATIC_FOOTPRINT_FAMILIES):
        out = tmp_path / "o.kicad_pcb"
        build_pcb(_spec(key, layer=layer, rot=rot), out, place_board=False,
                  silk_label_pins="all", emit_project=False)
        text = out.read_text()
        assert not _repeated(text), key
        first: dict[str, str] = {}
        for n, _at, u in _pads(text):
            first.setdefault(n, u)
        assert first == {n: _deterministic_uuid(f"U1:pad:{n}") for n in first}, key


def test_pin_labels_of_two_pads_of_one_number_have_two_uuids(tmp_path):
    """The per-pad silk label was seeded ``<ref>:pinlabel:<num>`` the same way."""
    out = tmp_path / "o.kicad_pcb"
    res = build_pcb(_spec("SOT-223"), out, place_board=False, silk_label_pins="all")
    assert res["silk_pin_labels"] == 4
    texts = [t for t in sexpr.find_all(sexpr.loads(out.read_text()), "gr_text") if t[1] == "N2"]
    assert len(texts) == 2
    assert {str(sexpr.first(t, "uuid")[1]) for t in texts} == {
        _deterministic_uuid("U1:pinlabel:2"), _deterministic_uuid("U1:pinlabel:2:1")}


# --- a run-time entry on the catalog emitter ---------------------------------


def test_an_ingested_split_pad_gets_one_uuid_per_land(tmp_path):
    register_footprint(SPLIT, _split_entry())
    out = tmp_path / "o.kicad_pcb"
    build_pcb(_spec(SPLIT), out, place_board=False, silk_label_pins="all")
    text = out.read_text()
    assert not _repeated(text)
    assert [(n, u) for n, _at, u in _pads(text)] == [
        ("1", _deterministic_uuid("U1:pad:1")),
        ("2", _deterministic_uuid("U1:pad:2")),
        ("2", _deterministic_uuid("U1:pad:2:1")),
        ("2", _deterministic_uuid("U1:pad:2:2")),
        ("3", _deterministic_uuid("U1:pad:3"))]


def test_the_same_spec_emits_the_same_bytes_twice(tmp_path):
    register_footprint(SPLIT, _split_entry())
    a, b = tmp_path / "a" / "o.kicad_pcb", tmp_path / "b" / "o.kicad_pcb"
    for out in (a, b):
        out.parent.mkdir()
        build_pcb(_spec(SPLIT), out, place_board=False, silk_label_pins="all")
    assert a.read_bytes() == b.read_bytes()


# --- what KiCad and a uuid consumer say --------------------------------------


@needs_cli
def test_kicad_reports_a_violation_at_the_tab_at_the_tab(tmp_path):
    """An 0603 pad 0.10 mm off the tab's edge: one clearance error, between the
    tab and that pad. With one uuid on both pads 2 KiCad placed it at the centre
    lead (x = 96.85); the open between tab and lead named one pad twice, and
    ``list_unrouted_nets`` counted one pad on the net."""
    from kicad_mcp.autorouter.tools import list_unrouted_nets
    from kicad_mcp.cli import KiCadCli

    out = tmp_path / "o.kicad_pcb"
    # tab: centre x 103.15, 2.0 wide -> right edge 104.15
    tab = next(p for p in FOOTPRINT_CATALOG["SOT-223"]["pads"] if p[1][0] > 0)
    r = FOOTPRINT_CATALOG["0603"]["pads"][0]
    r1_x = 100 + tab[1][0] + tab[2][0] / 2 + 0.10 + r[2][0] / 2 + abs(r[1][0])
    build_pcb(_spec("SOT-223", extra=[("R1", "0603", (r1_x, 60))]), out, place_board=False)

    report = KiCadCli().drc(out, schematic_parity=False, rules_from=out).report
    clearance = [v for v in report["violations"] if v["type"] == "clearance"]
    assert len(clearance) == 1
    at_u1 = next(i for i in clearance[0]["items"] if "of U1" in i["description"])
    assert (at_u1["pos"]["x"], at_u1["pos"]["y"]) == pytest.approx((100 + tab[1][0], 60.0))

    opens = [u for u in report["unconnected_items"]
             if all("[N2]" in i["description"] for i in u["items"])]
    assert len(opens) == 1
    assert sorted(i["pos"]["x"] for i in opens[0]["items"]) == pytest.approx([96.85, 103.15])
    assert len({i["uuid"] for i in opens[0]["items"]}) == 2

    n2 = next(n for n in list_unrouted_nets(out)["nets"] if n["name"] == "N2")
    assert n2["pad_count"] == 2
