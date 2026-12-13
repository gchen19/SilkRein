"""SR-2452 — the ``cap_caption_decrowd`` lever's trigger and Improvement read
``(caption × foreign defects, caption × caption)`` off the serialized sheet, the
pair SR-1956 gives the refine pass, and compare it lexicographically.

Before: both read a caption × caption keep-out bbox count with a strict ``<``
compare, so a candidate that took a caption off another caption by putting it
on a foreign body was KEPT as an improvement, and a bbox touch could trigger
the lever.
"""
from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.sch_gd import registry_levers as rl
from kicad_mcp.authoring.sch_gd import scoring


def _lever(name):
    return next(lv for lv in rl.LEVERS if lv.name == name)


@pytest.fixture
def _fake_counts(monkeypatch):
    table = {}
    monkeypatch.setattr(rl, "_serialized_caption_overlaps",
                        lambda res, circuit=None: table[res])
    return table


def _ctx():
    return SimpleNamespace(spec={}, circuit=None, ref_map={})


def test_trading_caption_x_caption_for_caption_on_foreign_ink_is_not_an_improvement(
        _fake_counts):
    """The issue's ask 3: the candidate lowers caption × caption 2 → 0 but adds
    one caption × foreign HARD. The old strict scalar compare (0 < 2) kept it."""
    _fake_counts.update({"chosen": (0, 2), "cand": (1, 0)})
    imp = _lever("cap_caption_decrowd").improvement
    assert imp.fn(_ctx(), (None, "cand"), (None, "chosen")) is False


def test_lowering_caption_x_caption_with_foreign_held_is_an_improvement(_fake_counts):
    _fake_counts.update({"chosen": (0, 2), "cand": (0, 1), "same": (0, 2)})
    imp = _lever("cap_caption_decrowd").improvement
    assert imp.fn(_ctx(), (None, "cand"), (None, "chosen")) is True
    # ties keep the incumbent
    assert imp.fn(_ctx(), (None, "same"), (None, "chosen")) is False


def test_lowering_caption_x_foreign_wins_even_if_caption_x_caption_rises(_fake_counts):
    _fake_counts.update({"chosen": (1, 0), "cand": (0, 3)})
    imp = _lever("cap_caption_decrowd").improvement
    assert imp.fn(_ctx(), (None, "cand"), (None, "chosen")) is True


@pytest.mark.parametrize("pair, fires", [((0, 0), False), ((0, 1), True),
                                         ((2, 0), True)])
def test_trigger_fires_on_either_slot(_fake_counts, pair, fires):
    _fake_counts["chosen"] = pair
    assert _lever("cap_caption_decrowd").trigger(_ctx(), (None, "chosen")) is fires


# --- the measure, on a real serialized sheet ---------------------------------

def _t_filter_build():
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.verification import golden
    spec = golden.load_spec("t_filter")
    combo = json.loads((golden.GOLDEN_DIR / "t_filter.combo.json").read_text())["combo"]
    return _run_once(spec, **combo), parse_spec(spec, strict=False)


def test_serialized_caption_overlaps_sees_a_caption_on_a_foreign_body(monkeypatch):
    """Move C1's Reference onto L1's body in the serialized text: the old count
    (caption × caption only) could not see it; the first slot reads the scorer's
    HARD ``annotation_over_foreign_body``."""
    res, circuit = _t_filter_build()
    base = scoring._serialized_caption_overlaps(res, circuit)
    assert base == (0, 1), base   # t_filter's recorded emit: one caption pair

    from kicad_mcp.authoring.sch_gd import serialize as ser
    real = ser.serialize_to_file

    def _moved(*a, **kw):
        out = real(*a, **kw)
        path = a[3]
        text = path.read_text()
        # L1's symbol origin, read off the same file (its body centre).
        m = re.search(r'\(lib_id "Device:L"\)\s*\(at ([-\d.]+) ([-\d.]+)', text)
        assert m, "no Device:L instance on the sheet"
        text, n = re.subn(r'(\(property "Reference" "C1"\s*\(at )[-\d.]+ [-\d.]+',
                          rf"\g<1>{m.group(1)} {m.group(2)}", text)
        assert n == 1
        path.write_text(text)
        return out

    monkeypatch.setattr(ser, "serialize_to_file", _moved)
    moved = scoring._serialized_caption_overlaps(res, circuit)
    assert moved[0] >= 1, moved
    assert moved > base   # and so a decrowd candidate shipping it is no improvement
