"""SR-2003 — a cluster box titled ``subsystem_0`` is the grouping's bookkeeping, drawn.

When a spec names no subsystem the sch_gd grouping falls back to Louvain communities
(``subsystem_0`` / ``subsystem_1``), folds the support-only one into its host, and the
serializer boxes the folded parts. SR-1992 took that invented name off the emitted
``Subsystem`` property; the box still carried it as its TITLE — on 19 of the 101 emit
goldens.

The box stays (and every keep-out derived from it); the title is not drawn when the name
is one the grouping made up. "Made up" is carried from the grouping
(``PartSpec.layout_group_invented``), never read off the string: a spec is free to call a
subsystem ``subsystem_0``, and that box keeps its title.

ONLY THE SHIPPED FILE changes (``serialize(omit_invented_titles=True)``, passed by the
public writer and the golden harness). Every scoring / selection / candidate frame, and
the in-memory oracle, still carries the title as an obstacle — on purpose. Taking it out
of them was built and measured first: lmr33630's layout moved (a trunk->label gate and the
hygiene uncross pass both score against the title) and tps56a37's SELECTION moved — its
base combo lost three lethals, the selector stopped looking, and the shipped sheet went
HARD 1 -> 3. So the shipped file and the scoring frames differ by exactly one text
element, and the tests below pin BOTH halves so that is a documented fact.
"""
from __future__ import annotations

import copy
import json
import re

import pytest

from kicad_mcp.authoring.pcb.spec_model import layout_group_of
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from kicad_mcp.authoring.sch_gd.ir import NetGraph
from kicad_mcp.authoring.sch_gd.layer3_judgment.grouping import build_layout_plan
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)

# A cluster title exactly as ``sch.emit.emit_subsystem_box`` writes it (2 mm bold, left).
_TITLE = re.compile(
    r'\(text_box "([^"]*)"\n\t\t\(at [^)]*\)\n\t\t\(size [^)]*\)\n'
    r'\t\t\(stroke \(width 0\) \(type solid\)\)\n\t\t\(fill \(type none\)\)\n'
    r'\t\t\(effects \(font \(size 2 2\) \(bold yes\)\) \(justify left\)\)')
# …and its frame (the 0.15 mm grey rectangle).
_FRAME = re.compile(
    r'\(rectangle\n\t\t\(start [^)]*\) \(end [^)]*\)\n'
    r'\t\t\(stroke \(width 0\.15\) \(type solid\) \(color 120 120 120 180\)\)')


def untitled_layout_groups(parts):
    # Imported per call so that, on a tree without SR-2003, the sheet-level tests below
    # fail on the sheet (a drawn ``subsystem_0``) rather than at collection.
    from kicad_mcp.authoring.pcb import spec_model
    return spec_model.untitled_layout_groups(parts)


def _combo(fixture: str) -> dict:
    return json.loads((gh.GOLDEN_DIR / f"{fixture}.combo.json").read_text())["combo"]


def _emit_spec(spec: dict, combo: dict) -> str:
    """The SHIPPED file: what ``sch.gd_bridge`` writes and the goldens record."""
    return gh.serialize_shipped(cached_run_once(spec, combo), omit_invented_titles=True)


def _scoring_frame(spec: dict, combo: dict) -> str:
    """The same build as every guard / selector frame serializes it (the default)."""
    return gh.serialize_shipped(cached_run_once(spec, combo))


def _without_titles(text: str) -> str:
    return re.sub(r'\t' + _TITLE.pattern + r'\n\t\t\(uuid "[^"]*"\)\n\t\)\n', "", text)


def _spec_named(spec: dict) -> set:
    return {p.get("subsystem") for p in spec["parts"] if p.get("subsystem")}


def _renamed_by_the_spec(fixture: str) -> tuple[dict, list[str]]:
    """``fixture``'s spec with the grouping's own Louvain blocks written INTO it as
    ``subsystem`` — so the spec now names a subsystem ``subsystem_0`` itself. Returns the
    spec and the refs the grouping folds into that block."""
    spec = copy.deepcopy(gh.load_spec(fixture))
    circuit = parse_spec(spec, strict=False)
    plan = build_layout_plan(NetGraph(spec=circuit))
    folded = sorted(p.ref for p in circuit.parts if p.layout_group)
    host = {p.layout_group for p in circuit.parts if p.layout_group}
    assert len(host) == 1 and folded, "control: one fold, into one host"
    host_name = host.pop()
    assert re.fullmatch(r"subsystem_\d+", host_name), "control: a Louvain name"
    block_of = {r: b.id for b in plan.blocks for r in b.member_refs}
    for part in spec["parts"]:
        part["subsystem"] = "indicator" if part["ref"] in folded else block_of[part["ref"]]
    return spec, folded


# --- the sheet -------------------------------------------------------------------------------

@pytest.mark.parametrize("fixture, invented", [
    ("flasher_astable", "subsystem_0"),
    ("tps61235", "subsystem_1"),
    ("bq25622", "subsystem_0"),
])
def test_an_invented_group_keeps_its_box_and_draws_no_title(fixture, invented):
    spec = gh.load_spec(fixture)
    assert _spec_named(spec) == set(), "control: the spec names no subsystem"
    text = _emit_spec(spec, _combo(fixture))
    # THE fix: no title the spec never wrote.
    assert _TITLE.findall(text) == []
    assert invented not in text, "the invented name is nowhere on the sheet"
    # …and the box it titled is still drawn.
    assert len(_FRAME.findall(text)) == 1
    # The scoring frame still draws it, and that title is the WHOLE difference: the
    # shipped file is the scoring frame with the one text_box block removed.
    scored = _scoring_frame(spec, _combo(fixture))
    assert _TITLE.findall(scored) == [invented]
    assert _without_titles(scored) == text
    assert len(scored.splitlines()) - len(text.splitlines()) == 8


@pytest.mark.parametrize("fixture, host", [
    ("bq25622_charger", "charger"),
    ("indicator_not_anchored", "core"),
])
def test_a_fold_into_a_spec_named_host_keeps_the_hosts_title(fixture, host):
    spec = gh.load_spec(fixture)
    assert host in _spec_named(spec), "control: the spec names the host"
    text = _emit_spec(spec, _combo(fixture))
    assert host in _TITLE.findall(text)
    assert text == _scoring_frame(spec, _combo(fixture)), "nothing to omit: same file"


def test_a_spec_that_names_a_subsystem_subsystem_0_keeps_its_title():
    """The name is not what makes a title invented. The same circuit, the same blocks, but
    the SPEC says ``subsystem_0``: the box is titled."""
    bare = gh.load_spec("flasher_astable")
    spec, folded = _renamed_by_the_spec("flasher_astable")
    assert "subsystem_0" in _spec_named(spec)
    # the grouping still folds the same support block into the same-named host…
    circuit = parse_spec(spec, strict=False)
    build_layout_plan(NetGraph(spec=circuit))
    by_ref = {p.ref: p for p in circuit.parts}
    assert {layout_group_of(by_ref[r]) for r in folded} == {"subsystem_0"}
    assert not any(p.layout_group_invented for p in circuit.parts)
    assert untitled_layout_groups(circuit.parts) == frozenset()
    # …and the sheet draws the spec's name; the bare spec's sheet does not.
    combo = _combo("flasher_astable")
    assert "subsystem_0" in _TITLE.findall(_emit_spec(spec, combo))
    assert "subsystem_0" not in _TITLE.findall(_emit_spec(bare, combo))


# --- where the fact comes from ---------------------------------------------------------------

def test_the_grouping_says_which_names_are_its_own():
    circuit = parse_spec(gh.load_spec("flasher_astable"), strict=False)
    build_layout_plan(NetGraph(spec=circuit))
    folded = [p for p in circuit.parts if p.layout_group]
    assert folded and all(p.layout_group_invented for p in folded)
    assert untitled_layout_groups(circuit.parts) == frozenset({"subsystem_0"})

    named = parse_spec(gh.load_spec("bq25622_charger"), strict=False)
    build_layout_plan(NetGraph(spec=named))
    folded = [p for p in named.parts if p.layout_group]
    assert folded and not any(p.layout_group_invented for p in folded)
    assert untitled_layout_groups(named.parts) == frozenset()


def test_the_misc_bucket_is_invented_unless_the_spec_names_it():
    """A spec that hints SOME parts puts the rest in ``misc`` — the grouping's word. A fold
    into it is an invented name; a spec that itself says ``misc`` owns the name."""
    spec, folded = _renamed_by_the_spec("flasher_astable")
    for part in spec["parts"]:
        if part["subsystem"] == "subsystem_0":
            del part["subsystem"]                      # host parts: no hint → "misc"
    circuit = parse_spec(spec, strict=False)
    build_layout_plan(NetGraph(spec=circuit))
    by_ref = {p.ref: p for p in circuit.parts}
    assert {layout_group_of(by_ref[r]) for r in folded} == {"misc"}
    assert untitled_layout_groups(circuit.parts) == frozenset({"misc"})

    host_ref = next(p["ref"] for p in spec["parts"] if "subsystem" not in p)
    for part in spec["parts"]:
        if part["ref"] == host_ref:
            part["subsystem"] = "misc"                 # now the spec says it
    circuit = parse_spec(spec, strict=False)
    build_layout_plan(NetGraph(spec=circuit))
    assert untitled_layout_groups(circuit.parts) == frozenset()


def test_the_flag_is_not_a_spec_input():
    spec = copy.deepcopy(gh.load_spec("flasher_astable"))
    spec["parts"][0] = {**spec["parts"][0], "layout_group_invented": True}
    assert {p.layout_group_invented for p in parse_spec(spec, strict=False).parts} == {False}


# --- the public writer, and the frames that must NOT change ----------------------------------

def test_build_sch_ships_no_invented_title(tmp_path):
    from kicad_mcp.authoring.sch_writer import build_sch

    out = tmp_path / "flasher.kicad_sch"
    build_sch(gh.load_spec("flasher_astable"), out, engine="sch_gd")
    text = out.read_text()
    assert _TITLE.findall(text) == [] and "subsystem_0" not in text
    assert len(_FRAME.findall(text)) == 1

    named = tmp_path / "charger.kicad_sch"
    build_sch(gh.load_spec("bq25622_charger"), named, engine="sch_gd")
    assert "charger" in _TITLE.findall(named.read_text())


def test_serialize_keeps_the_title_unless_asked():
    """The flag is OFF by default and is not in ``SERIALIZE_KW`` (which the refine and
    selection frames reuse), so no scoring frame loses the title by accident."""
    from kicad_mcp.authoring.sch_gd.serialize import serialize

    assert "omit_invented_titles" not in gh.SERIALIZE_KW
    res = cached_run_once(gh.load_spec("flasher_astable"), _combo("flasher_astable"))
    assert _TITLE.findall(serialize(res.geometry, res.parts, res.catalog)) == ["subsystem_0"]
    res = cached_run_once(gh.load_spec("flasher_astable"), _combo("flasher_astable"))
    assert _TITLE.findall(serialize(res.geometry, res.parts, res.catalog,
                                    omit_invented_titles=True)) == []


def test_the_scoring_frames_still_see_the_title_the_file_does_not_draw(tmp_path):
    """The documented phantom: the in-memory oracle and the selector's serialized frame
    both register ``subsystem_0`` as a free-text obstacle; the shipped file has none."""
    from kicad_mcp.authoring.sch.obstacle_pool_from_geometry import build_pool_from_geometry
    from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
    from kicad_mcp.authoring.sch_gd.serialize import serialize

    def _free_text(pool) -> list[str]:
        return sorted(ob.name for ob in pool.iter_obstacles()
                      if getattr(ob.kind, "name", "") == "FREE_TEXT")

    spec, combo = gh.load_spec("flasher_astable"), _combo("flasher_astable")
    res = cached_run_once(spec, combo)
    in_memory = _free_text(build_pool_from_geometry(res.geometry, res.parts, res.catalog))
    assert "subsystem_0" in in_memory

    res = cached_run_once(spec, combo)
    scored = tmp_path / "scored.kicad_sch"
    scored.write_text(serialize(res.geometry, res.parts, res.catalog))
    assert _free_text(build_pool_from_sch(scored)) == in_memory, "oracle == scoring frame"

    shipped = tmp_path / "shipped.kicad_sch"
    shipped.write_text(_emit_spec(spec, combo))
    on_file = _free_text(build_pool_from_sch(shipped))
    assert "subsystem_0" not in on_file
    assert sorted([*on_file, "subsystem_0"]) == in_memory, "one obstacle apart, no more"
