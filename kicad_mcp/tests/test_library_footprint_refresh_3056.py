"""SR-3056 — a ``Lib:Footprint`` rewritten on disk must reach the next build.

``register_library_footprint`` returned early for a key already in the
catalog, so a long-lived process emitted the old footprint until restart. The
geometry caches were keyed ``(key, len(source))``: a same-length rewrite would
have kept the old courtyard under the new pads.
"""
from __future__ import annotations

import copy
import os
import re

import pytest

from kicad_mcp.authoring import library_footprint as lf
from kicad_mcp.authoring import symbol_resolver
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb_writer import (
    FOOTPRINT_CATALOG,
    STATIC_FOOTPRINT_FAMILIES,
    UnregisteredFootprintError,
    build_pcb,
    parse_spec,
    register_footprint,
)

FP = "Lib3056:P"


class _Part:
    footprint = FP
    rotation_deg = 0.0


def _text(attr="smd", x="1.5", c="3.0", pads=2) -> str:
    body = "\n".join(
        f'  (pad "{n}" smd rect (at {(-1) ** n * float(x)} {(n - 1) // 2 * 2}) (size 1 1)'
        f' (layers "F.Cu" "F.Mask"))' for n in range(1, pads + 1))
    return f'''(footprint "P" (version 20241229) (generator "t") (layer "F.Cu") (attr {attr})
  (property "Reference" "REF**" (at 0 -3 0) (layer "F.SilkS")
    (effects (font (size 1 1) (thickness 0.15))))
  (fp_rect (start -{c} -{c}) (end {c} {c}) (stroke (width 0.05) (type solid))
    (fill no) (layer "F.CrtYd"))
{body})
'''


@pytest.fixture(autouse=True)
def _restore_catalog():
    before = dict(FOOTPRINT_CATALOG)
    yield
    FOOTPRINT_CATALOG.clear()
    FOOTPRINT_CATALOG.update(before)


@pytest.fixture
def mod(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(tmp_path / "libs"))
    p = tmp_path / "libs" / "Lib3056.pretty" / "P.kicad_mod"
    p.parent.mkdir(parents=True)
    p.write_text(_text())
    return p


def _spec(fp=FP) -> dict:
    return {"parts": [{"ref": "J1", "value": "v", "footprint": fp, "at_mm": [50, 50]}],
            "nets": []}


def _build(tmp_path, spec=None) -> dict:
    out = tmp_path / "o.kicad_pcb"
    build_pcb(spec if spec is not None else _spec(), out)
    t = out.read_text()
    return {"attr": re.search(r"\(attr (\w+)\)", t).group(1),
            "pad2_x": float(re.search(r'\(pad "2"[^(]*\(at ([-\d.]+)', t).group(1))}


def _geometry() -> tuple:
    return (geom._library_envelope(FP)["gfx_bbox"],
            geom.library_courtyard_rects(_Part, 0.0),
            geom._drawn_courtyard_bbox(FP))


def test_rewrite_then_rebuild_emits_the_new_file(tmp_path, mod):
    mod.write_text(_text(attr="through_hole"))
    assert _build(tmp_path) == {"attr": "through_hole", "pad2_x": 1.5}
    mod.write_text(_text(attr="smd", x="2.25"))
    assert _build(tmp_path) == {"attr": "smd", "pad2_x": 2.25}


def test_same_size_same_mtime_rewrite_moves_pads_and_every_geometry_cache(tmp_path, mod):
    """A stat cannot see this one; nor could the old ``len(source)`` cache key."""
    assert _build(tmp_path)["pad2_x"] == 1.5
    old_geom, st = _geometry(), mod.stat()
    old = mod.read_text()
    mod.write_text(_text(x="2.5", c="5.0"))
    os.utime(mod, ns=(st.st_atime_ns, st.st_mtime_ns))
    now = mod.stat()
    assert (now.st_size, now.st_mtime_ns) == (st.st_size, st.st_mtime_ns)
    assert len(old) == len(mod.read_text())

    assert _build(tmp_path)["pad2_x"] == 2.5
    assert old_geom == ((-2.75, -2.75, 2.75, 2.75), [(-3.0, -3.0, 3.0, 3.0)],
                        (-3.0, -3.0, 3.0, 3.0))
    assert _geometry() == ((-4.75, -4.75, 4.75, 4.75), [(-5.0, -5.0, 5.0, 5.0)],
                           (-5.0, -5.0, 5.0, 5.0))


def test_mount_class_flip_at_the_same_source_changes_the_envelope(mod):
    """The envelope depends on the entry's mount class as well as its text."""
    lf.register_library_footprint(FP)
    smd = geom._library_envelope(FP)
    register_footprint(FP, {**FOOTPRINT_CATALOG[FP], "attr": "through_hole"})
    assert smd["ref"] is None and geom._library_envelope(FP)["ref"] is not None


def test_unchanged_file_keeps_the_entry_and_parses_once(mod, monkeypatch):
    parse_spec(_spec())
    entry, calls = FOOTPRINT_CATALOG[FP], []
    monkeypatch.setattr(lf, "build_catalog_entry", lambda *a: calls.append(a))
    os.utime(mod, (1, 1))                       # touched, same content
    parse_spec(_spec())
    parse_spec(_spec(), strict=False)
    assert FOOTPRINT_CATALOG[FP] is entry and not calls


def test_one_check_per_spec_however_many_parts(mod, monkeypatch):
    parse_spec(_spec())
    calls, real = [], lf._is_current
    monkeypatch.setattr(lf, "_is_current", lambda *a: calls.append(a) or real(*a))
    parse_spec({"parts": [{**_spec()["parts"][0], "ref": f"J{i}"} for i in range(40)],
                "nets": []})
    assert len(calls) == 1


def test_same_id_in_another_library_dir_follows_the_search_roots(tmp_path, mod, monkeypatch):
    assert _build(tmp_path)["pad2_x"] == 1.5
    other = tmp_path / "other" / "Lib3056.pretty" / "P.kicad_mod"
    other.parent.mkdir(parents=True)
    other.write_text(_text(x="3.5"))
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(tmp_path / "other"))
    assert _build(tmp_path)["pad2_x"] == 3.5
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(tmp_path / "libs"))
    assert _build(tmp_path)["pad2_x"] == 1.5


def test_vanished_file_is_refused_like_a_fresh_process(tmp_path, mod):
    _build(tmp_path)
    board = (tmp_path / "o.kicad_pcb").read_bytes()
    mod.unlink()
    with pytest.raises(lf.FootprintResolutionError, match="Lib3056:P"):
        _build(tmp_path)
    assert (tmp_path / "o.kicad_pcb").read_bytes() == board
    circuit = parse_spec(_spec(), strict=False)     # a sheet needs no land
    assert FP not in FOOTPRINT_CATALOG
    with pytest.raises(UnregisteredFootprintError):
        build_pcb(circuit, tmp_path / "o2.kicad_pcb")
    mod.write_text(_text(x="2.0"))                  # and it recovers
    assert _build(tmp_path)["pad2_x"] == 2.0


def test_broken_rewrite_is_refused_not_served_from_the_old_entry(tmp_path, mod):
    _build(tmp_path)
    mod.write_text('(footprint "P" (layer "F.Cu"))')
    with pytest.raises(lf.FootprintResolutionError, match="no numbered pads"):
        _build(tmp_path)
    assert FP not in FOOTPRINT_CATALOG


def test_builtin_families_are_never_invalidated(tmp_path, monkeypatch):
    before = {k: (FOOTPRINT_CATALOG[k], copy.deepcopy(FOOTPRINT_CATALOG[k]))
              for k in STATIC_FOOTPRINT_FAMILIES}
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(empty))
    assert lf.refresh_library_footprints(STATIC_FOOTPRINT_FAMILIES) == []
    for k in sorted(STATIC_FOOTPRINT_FAMILIES):
        parse_spec(_spec(k))
        assert lf.register_library_footprint("No_Such:Thing", catalog_key=k) == k
        assert FOOTPRINT_CATALOG[k] is before[k][0] and FOOTPRINT_CATALOG[k] == before[k][1]


def test_callers_own_entry_is_never_invalidated(tmp_path, mod):
    """A ``11d:`` resolver key looks like a library id but has no file, and a
    key a caller re-registered is the caller's."""
    mine = {"pads": [("1", (0.0, 0.0), (1.0, 1.0))], "attr": "smd", "namespace": "x"}
    register_footprint("11d:PART3056", mine)
    parse_spec(_spec("11d:PART3056"))
    assert FOOTPRINT_CATALOG["11d:PART3056"] is mine

    lf.register_library_footprint(FP)
    register_footprint(FP, mine)
    mod.write_text(_text(x="2.0"))
    parse_spec(_spec())
    assert FOOTPRINT_CATALOG[FP] is mine


def test_through_hole_alias_follows_its_file(tmp_path, mod, monkeypatch):
    p = mod.parent.parent / "Package_DIP.pretty" / "DIP-2_W7.62mm.kicad_mod"
    p.parent.mkdir()
    p.write_text(_text(x="1.5"))
    monkeypatch.delitem(FOOTPRINT_CATALOG, "DIP-2", raising=False)
    assert _build(tmp_path, _spec("DIP-2"))["pad2_x"] == 1.5
    p.write_text(_text(x="3.0"))
    assert _build(tmp_path, _spec("DIP-2"))["pad2_x"] == 3.0


def test_pin_pad_check_counts_the_rewritten_pads(mod):
    parse_spec(_spec())
    assert symbol_resolver._pad_count(FP) == 2
    mod.write_text(_text(pads=4))
    assert symbol_resolver._pad_count(FP) == 4


def test_pads_and_verbatim_text_come_from_one_read(mod, monkeypatch):
    """A file rewritten between two reads would register new text, old pads."""
    reads = []
    real = type(mod).read_text

    def read(self, *a, **k):
        if self == mod:
            reads.append(self)
        return real(self, *a, **k)

    monkeypatch.setattr(type(mod), "read_text", read)
    lf.build_catalog_entry(FP, mod)
    assert len(reads) == 1


def test_an_old_entry_put_back_by_a_restore_fixture_is_still_refreshed(mod):
    """The SR-960 fixtures put back the entry they saved: it must not become
    "somebody else's", stale for the rest of the process."""
    lf.register_library_footprint(FP)
    saved = FOOTPRINT_CATALOG[FP]
    mod.write_text(_text(x="2.0"))
    lf.register_library_footprint(FP)
    FOOTPRINT_CATALOG[FP] = saved
    parse_spec(_spec())
    assert [p[1][0] for p in FOOTPRINT_CATALOG[FP]["pads"]] == [-2.0, 2.0]


def test_refresh_resolves_in_the_search_order_and_lists_tmp_only_on_a_miss(
        tmp_path, mod, monkeypatch):
    """The re-check runs on every parse: it must agree with a fresh resolution
    without paying for the AppImage-mount listing when an earlier root answers."""
    lazy = list(lf._lazy_search_roots())
    assert lazy == lf.footprint_search_roots() and lazy[0] == tmp_path / "libs"
    parse_spec(_spec())
    calls, real = [], lf.footprint_search_roots
    monkeypatch.setattr(lf, "footprint_search_roots", lambda: calls.append(1) or real())
    parse_spec(_spec())
    assert calls == []
    mod.unlink()
    parse_spec(_spec(), strict=False)
    assert calls


def test_replayed_roots_survive_a_first_pass_that_stopped_early():
    seen = []
    roots = lf._Replay(seen.append(i) or i for i in range(4))
    assert next(iter(roots)) == 0 and seen == [0]
    assert list(roots) == [0, 1, 2, 3] == list(roots) == seen
