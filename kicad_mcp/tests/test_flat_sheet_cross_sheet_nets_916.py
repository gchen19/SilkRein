"""#916 — a spec that names sheets but is drawn as ONE flat sheet has no cross-sheet nets.

Since #767 a spec with some parts on no sheet is a hierarchy; only one that also spreads a
part's units over two named sheets is drawn flat. The specs here are simpler than that, so
the ``flat`` fixture takes the generated sheet away and leaves the engine's reading of a flat
page, which is what this file is about.

The search engine draws one page. It used to read ``PartSpec.sheet`` anyway, so on a flat
page a rail that touches parts of two named sheets was drawn as a port: a local ``GND``
label on every pin, no ground symbol, and the net renamed ``/GND``.

What this file locks:

1. two named sheets plus a root part, drawn flat: every rail pin gets a power symbol, no
   rail label is drawn and no net is renamed;
2. the drawing does not depend on the sheet names at all: the same spec without them gives
   the same labels, power symbols and wires;
3. the same spec with every part on a named sheet still builds a hierarchy whose signal
   crosses pages on a hierarchical or global label.
"""
from __future__ import annotations

import json
import re
import shutil
from collections import Counter
from pathlib import Path

import pytest
from silkrein.authoring.authoring import project_builder, project_builder_stages

from kicad_mcp.authoring import build_project

_CROSS = Path(__file__).resolve().parent / "datasets" / "cross_sheet"

pytestmark = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")


@pytest.fixture
def flat(monkeypatch):
    """A mixed spec is planned flat, as it was before #767."""
    for module in (project_builder, project_builder_stages):
        monkeypatch.setattr(module, "seat_root_parts", lambda circuit, _name=None: circuit)


def _spec(name: str, rootless: tuple[str, ...] | None = ()) -> dict:
    """The fixture with ``rootless`` parts on the root; ``None`` names no sheet at all."""
    spec = json.loads((_CROSS / f"{name}.spec.json").read_text())
    for part in spec["parts"]:
        if rootless is None or part["ref"] in rootless:
            part.pop("sheet")
    return spec


def _build(spec: dict, out: Path) -> tuple[dict, str]:
    # "search": the rule layout draws sheets this small, and never read the sheet names.
    result = build_project(spec, out, project_name="p", sheet_layout="search")
    assert result["ok"]
    return result, (out / "p.kicad_sch").read_text()


def _labels(text: str) -> Counter:
    return Counter(re.findall(r'\((?:label|global_label|hierarchical_label) "([^"]+)"', text))


def _power(text: str) -> Counter:
    return Counter(re.findall(r'\(lib_id "power:([^"]+)"\)', text))


def _drawn(text: str) -> tuple[Counter, Counter, int]:
    return _labels(text), _power(text), text.count("(wire")


def test_a_rail_across_named_sheets_is_power_symbols_on_a_flat_sheet(tmp_path, flat):
    spec = _spec("multi_sheet_power_rail", ("U1",))
    assert [p.get("sheet") for p in spec["parts"]] == [None, "sheet_bb", "sheet_cc"]

    result, text = _build(spec, tmp_path)

    assert [f.name for f in tmp_path.glob("*.kicad_sch")] == ["p.kicad_sch"]
    power = _power(text)
    assert (power["GND"], power["+3V3"]) == (3, 3)       # one per pin
    assert not {"GND", "+3V3"} & set(_labels(text))
    # KiCad's own netlist: a local label would have named the net ``/GND``.
    assert result["netlist_partition"]["checked"] is True
    assert result["netlist_partition"]["renamed"] == []


def test_the_sheet_names_do_not_change_a_flat_drawing(tmp_path, flat):
    """Signal nets too: SIG_AB runs between the two named sheets."""
    _, mixed = _build(_spec("mixed_local_and_global", ("R1",)), tmp_path / "mixed")
    _, plain = _build(_spec("mixed_local_and_global", None), tmp_path / "plain")
    assert _drawn(mixed) == _drawn(plain)


def test_a_hierarchy_still_labels_the_net_that_crosses_its_pages(tmp_path):
    _build(_spec("mixed_local_and_global"), tmp_path)
    pages = {f.name: f.read_text() for f in tmp_path.glob("*.kicad_sch")}
    assert len(pages) == 3
    for name in ("sheet_a.kicad_sch", "sheet_b.kicad_sch"):
        assert re.search(r'\((?:global_label|hierarchical_label) "SIG_AB"', pages[name])
        assert _power(pages[name])["GND"] > 0
