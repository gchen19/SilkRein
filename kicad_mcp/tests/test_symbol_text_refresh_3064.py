"""SR-3064 — a ``.kicad_sym`` rewritten on disk must reach the next build, whole.

``_library_text`` was cached by path, so a long-lived process served the old
symbol until restart. Refreshing that cache alone is worse: the sch_gd memos are
keyed on the spec and ``decap_infer`` on the lib id, so a sheet came out with the
new pins on the old lever choice, and the board was placed on the old pin types.
"""
from __future__ import annotations

import importlib
import inspect
import json
import os
import pickle
import re
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from kicad_mcp import schematic_rename_power
from kicad_mcp.authoring import symbol_lib, symbol_text
from kicad_mcp.authoring.pcb import decap_infer
from kicad_mcp.authoring.sch_gd import build_memo
from kicad_mcp.authoring.sch_gd.glue_options import _RunOptions
from kicad_mcp.authoring.sch_gd.selection import _spec_key
from kicad_mcp.authoring.sch_gd.verification import emit_cache
from kicad_mcp.footprints import kicad_builtin
from tests.util.product_tree import product_files

LIB = "L3064"
PKG = Path(__file__).resolve().parents[1]


def _symbol(name="P", *, vin="1", vout="3", vin_type="power_in", vout_type="power_out",
            half="5.08", extra="") -> str:
    tip = f"{float(half) + 2.54:.2f}"

    def pin(kind, label, num, x, y, rot):
        return (f"\t\t\t(pin {kind} line (at {x} {y} {rot}) (length 2.54)\n"
                f'\t\t\t\t(name "{label}" (effects (font (size 1.27 1.27))))\n'
                f'\t\t\t\t(number "{num}" (effects (font (size 1.27 1.27)))))\n')
    return (f'\t(symbol "{name}"\n{extra}'
            '\t\t(property "Reference" "U" (at 0 6.35 0) (effects (font (size 1.27 1.27))))\n'
            '\t\t(property "Value" "P" (at 0 -8.89 0) (effects (font (size 1.27 1.27))))\n'
            f'\t\t(symbol "{name}_0_1"\n'
            f"\t\t\t(rectangle (start -{half} 5.08) (end {half} -5.08)"
            " (stroke (width 0.254) (type default)) (fill (type background)))\n\t\t)\n"
            f'\t\t(symbol "{name}_1_1"\n'
            + pin(vin_type, "IN", vin, f"-{tip}", "2.54", 0)
            + pin(vout_type, "OUT", vout, tip, "2.54", 180)
            + pin("power_in", "GND", "2", 0, "-7.62", 90) + "\t\t)\n\t)\n")


def _lib(*symbols: str) -> str:
    return '(kicad_symbol_lib\n\t(version 20251024)\n\t(generator "t")\n' + "".join(
        symbols or [_symbol()]) + ")\n"


VARIANTS = {
    "A": _lib(),
    "B": _lib(_symbol(vin="3", vout="1")),                                   # renumbered
    "C": _lib(_symbol(vin_type="power_out", vout_type="power_in")),          # retyped
    "D": _lib(_symbol(half="10.16")),                                        # wider
}


def _rewrite(path: Path, text: str) -> None:
    """New content that a stat cannot tell from the old."""
    st = path.stat()
    assert len(text.encode()) == st.st_size
    path.write_text(text)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    now = path.stat()
    assert (now.st_size, now.st_mtime_ns) == (st.st_size, st.st_mtime_ns)


@pytest.fixture(autouse=True)
def _no_snapshot_held_across_a_test():
    """No ``symbol_snapshot()`` may be open across a test boundary. One left
    open would freeze :func:`symbol_text.symbol_generation` for every later
    test in the worker (#298)."""
    assert symbol_text._held.get() is None, "a symbol_snapshot() leaked into this test"
    yield
    assert symbol_text._held.get() is None, "this test left a symbol_snapshot() open"


@pytest.fixture
def sym(tmp_path, monkeypatch):
    root = tmp_path / "symbols"
    root.mkdir()
    monkeypatch.setenv("KICAD_SYMBOL_DIR", str(root))
    p = root / f"{LIB}.kicad_sym"
    p.write_text(VARIANTS["A"])
    # Reads an earlier test left in the current generation go stale with the
    # KICAD_SYMBOL_DIR above, so the first check would replace it with an EMPTY
    # one that never saw this test's reads, and a rewrite after that check
    # would move no generation. Settle it before the test reads anything.
    symbol_text.symbol_generation()
    return p


def _pins(lib_id=f"{LIB}:P") -> dict[str, str]:
    block = symbol_lib.extract_symbol_block(lib_id)
    return {p["name"]: p["number"] for p in symbol_lib.parse_pins_from_symbol_block(block)}


# ── the text ────────────────────────────────────────────────────────────────


def test_a_same_size_same_mtime_rewrite_is_read(sym):
    assert _pins()["IN"] == "1"
    _rewrite(sym, VARIANTS["B"])
    assert _pins()["IN"] == "3"


def test_a_vanished_file_is_not_found_and_a_returned_one_is(sym):
    assert _pins()["IN"] == "1"
    sym.unlink()
    with pytest.raises(symbol_lib.SymbolNotFound):
        _pins()
    sym.write_text(VARIANTS["B"])
    assert _pins()["IN"] == "3"


def test_a_shadowing_library_on_an_earlier_root_is_read(sym, tmp_path, monkeypatch):
    # #298: a read the narrowed roots below can no longer find, as a stock
    # `Device:R` an earlier test read in this worker is. Seeded here so the test
    # always meets that ordering, not only after the right neighbour.
    stock = tmp_path / "stock"
    stock.mkdir()
    (stock / "S3064.kicad_sym").write_text(VARIANTS["A"])
    monkeypatch.setattr(symbol_lib, "_fixed_stock_library_roots",
                        lambda: [sym.parent, stock])
    symbol_lib.extract_symbol_block("S3064:P")
    monkeypatch.setattr(symbol_lib, "_fixed_stock_library_roots",
                        lambda: [tmp_path / "first", sym.parent])
    # Narrowing the roots makes that read stale. Settle again (the fixture's
    # settle came before it), or the check that takes `before` swaps in an
    # empty generation that never saw L3064 and the shadow below moves nothing.
    symbol_text.symbol_generation()
    assert _pins()["IN"] == "1"
    before = symbol_text.symbol_generation()
    (tmp_path / "first").mkdir()
    (tmp_path / "first" / sym.name).write_text(VARIANTS["B"])
    assert symbol_text.symbol_generation() != before
    assert _pins()["IN"] == "3"


def test_a_derived_symbol_follows_its_parents_own_file(sym):
    sym.unlink()
    d = sym.parent / f"{LIB}.kicad_symdir"
    d.mkdir()
    (d / "P.kicad_sym").write_text(VARIANTS["A"])
    (d / "Q.kicad_sym").write_text(_lib(
        '\t(symbol "Q"\n\t\t(extends "P")\n'
        '\t\t(property "Value" "Q" (at 0 0 0) (effects (font (size 1.27 1.27))))\n\t)\n'))
    assert _pins(f"{LIB}:Q")["IN"] == "1"
    before = symbol_text.symbol_generation()
    _rewrite(d / "P.kicad_sym", VARIANTS["B"])
    assert symbol_text.symbol_generation() != before
    assert _pins(f"{LIB}:Q")["IN"] == "3"


def test_the_error_is_raised_anew_each_time(sym):
    sym.unlink()
    raised = []
    for _ in range(2):
        with pytest.raises(symbol_lib.SymbolNotFound, match=LIB) as exc:
            _pins()
        raised.append(exc.value)
    assert raised[0] is not raised[1]


# ── the generation and the snapshot ─────────────────────────────────────────


def test_no_change_no_new_generation(sym):
    _pins()
    before = symbol_text.symbol_generation()
    sym.write_text(VARIANTS["A"])           # the same bytes again
    _pins()
    assert symbol_text.symbol_generation() == before


def test_a_snapshot_holds_text_and_generation_then_lets_go(sym):
    with symbol_text.symbol_snapshot():
        held = symbol_text.symbol_generation()
        assert _pins()["IN"] == "1"
        _rewrite(sym, VARIANTS["B"])
        with symbol_text.symbol_snapshot():
            assert _pins()["IN"] == "1"
        assert symbol_text.symbol_generation() == held
    assert _pins()["IN"] == "3"
    assert symbol_text.symbol_generation() != held


def test_a_symbol_first_read_in_a_snapshot_is_one_version_of_its_file(sym):
    """Two symbols of one library, the file rewritten between their first reads."""
    sym.write_text(_lib(_symbol(), _symbol("P2")))
    with symbol_text.symbol_snapshot():
        assert _pins()["IN"] == "1"
        sym.write_text(_lib(_symbol(vin="3", vout="1"), _symbol("P2", vin="3", vout="1")))
        assert _pins(f"{LIB}:P2")["IN"] == "1"
    assert _pins(f"{LIB}:P2")["IN"] == "3"


def test_a_build_in_another_thread_keeps_its_own_snapshot(sym):
    seen, opened, rewritten = {}, threading.Event(), threading.Event()

    def build():
        with symbol_text.symbol_snapshot():
            seen["first"] = _pins()["IN"], symbol_text.symbol_generation()
            opened.set()
            assert rewritten.wait(20)
            seen["last"] = _pins()["IN"], symbol_text.symbol_generation()

    t = threading.Thread(target=build)
    t.start()
    assert opened.wait(20)
    _rewrite(sym, VARIANTS["B"])
    with symbol_text.symbol_snapshot():
        mine = _pins()["IN"], symbol_text.symbol_generation()
    rewritten.set()
    t.join(20)
    assert seen["first"] == seen["last"]
    assert seen["last"][0] == "1"
    assert mine[0] == "3"
    assert mine[1] != seen["last"][1]


# ── the caches downstream ───────────────────────────────────────────────────


def test_decap_infer_follows_a_retyped_pin(sym):
    assert decap_infer._pin_info(f"{LIB}:P", "1") == ("power_in", "IN")
    sym.write_text(VARIANTS["C"])
    assert decap_infer._pin_info(f"{LIB}:P", "1") == ("power_out", "IN")
    sym.unlink()
    assert decap_infer._pin_info(f"{LIB}:P", "1") == ("", "")
    sym.write_text(VARIANTS["A"])
    assert decap_infer._pin_info(f"{LIB}:P", "1") == ("power_in", "IN")


def test_the_rename_tools_stock_power_symbol_follows(sym):
    def power(desc):
        return _lib(_symbol(extra=f'\t\t(power)\n\t\t(property "Description" "{desc}"'
                                  " (at 0 0 0) (effects (font (size 1.27 1.27))))\n"))
    sym.write_text(power("OLD"))
    assert "OLD" in str(schematic_rename_power.stock_block(f"{LIB}:P"))
    _rewrite(sym, power("NEW"))
    assert "NEW" in str(schematic_rename_power.stock_block(f"{LIB}:P"))


def test_the_stock_index_drops_and_gains_symbols(sym):
    root = str(sym.parent)

    def names():
        return sorted(e.name for e in kicad_builtin._build_index((root,)))
    sym.write_text(_lib(_symbol("P1")))
    assert names() == ["P1"]
    _rewrite(sym, _lib(_symbol("P2")))
    assert names() == ["P2"]
    d = sym.parent / "M3064.kicad_symdir"
    d.mkdir()
    (d / "Z.kicad_sym").write_text(_lib(_symbol("Z")))
    assert names() == ["P2", "Z"]
    (d / "Z.kicad_sym").unlink()
    assert names() == ["P2"]


_SPEC = {"parts": [{"ref": "U1", "symbol": f"{LIB}:P"}], "nets": []}


def _keys() -> tuple:
    return (_spec_key(_SPEC), build_memo.build_key(_SPEC, _RunOptions()),
            emit_cache._key(_SPEC, {}))


def test_every_sch_gd_memo_key_moves_with_a_symbol_and_only_then(sym):
    _pins()
    before = _keys()
    assert _keys() == before
    _rewrite(sym, VARIANTS["B"])
    assert all(a != b for a, b in zip(before, _keys(), strict=True))


def test_a_process_that_saw_no_rewrite_keeps_the_bare_keys():
    out = subprocess.run(
        [sys.executable, "-c",
         ("import json; from kicad_mcp.authoring.sch_gd.selection import _spec_key\n"
         "from kicad_mcp.authoring import symbol_text as t\n"
         "assert t.symbol_generation() == 0; print(_spec_key({'b': 1, 'a': 2}))")],
        cwd=PKG, env={**os.environ, "PYTHONPATH": str(PKG)}, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, timeout=120, check=True)
    assert out.stdout.strip() == json.dumps({"a": 2, "b": 1})


def test_no_sch_gd_memo_key_is_the_spec_alone():
    """Every ``json.dumps(spec`` in sch_gd is a memo key and goes through
    ``with_generation``; a new one that does not is stale after a rewrite."""
    bare = []
    for f in product_files("authoring/sch_gd").values():
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if re.search(r"dumps\(spec\b", line) and "``" not in line \
                    and "with_generation(" not in line:
                bare.append(f"{f.name}:{n}")
    assert bare == []


@pytest.mark.parametrize("mod", ["project_builder:build_project", "pcb.board_emit:build_pcb",
                                 "sch_gd.glue:run_on_spec", "pcb.decap_infer:_pin_info",
                                 "pcb.decap_infer:infer_decouples",
                                 "sch_gd.verification.emit_cache:cached_run_once"])
def test_a_snapshot_holder_is_still_its_modules_function(mod):
    """A patch of a name in the module reaches the body, and the function reads,
    inspects and pickles as itself. Only the two drivers may be wrapped."""
    name, _, attr = mod.partition(":")
    m = importlib.import_module(f"kicad_mcp.authoring.{name}")
    fn = getattr(m, attr)
    assert fn.__module__ == m.__name__
    assert inspect.unwrap(fn).__globals__ is vars(m)
    assert (fn.__globals__ is vars(m)) or attr in ("build_project", "build_pcb")
    assert inspect.getsourcefile(inspect.unwrap(fn)) == inspect.getsourcefile(m)
    assert inspect.signature(fn) == inspect.signature(inspect.unwrap(fn))
    assert pickle.loads(pickle.dumps(fn)) is fn


# ── end to end: one process that rewrites must build what fresh ones build ──

_DRIVER = """
import copy, hashlib, json, sys
from pathlib import Path
from kicad_mcp.authoring import symbol_lib
from kicad_mcp.authoring.project_builder import build_project
job = json.loads(sys.stdin.read())
lib, out = Path(job["lib"]), Path(job["out"])
for i, text in enumerate(job["texts"]):
    lib.unlink() if text is None else lib.write_text(text)
    d = out / str(i)
    try:
        build_project(copy.deepcopy(job["spec"]), d, project_name="x",
                      strict_wire_on_pin=False, strict_visual_short=False,
                      strict_wire_on_body=False, strict_net_merge=False)
        print("BUILT", *(hashlib.sha256((d / f"x.kicad_{k}").read_bytes()).hexdigest()
                         for k in ("sch", "pcb")))
    except Exception as exc:
        print("BUILT", type(exc).__name__, str(exc).split(" not found")[0])
"""


def _cap(ref, value):
    return {"ref": ref, "value": value, "symbol": "Device:C", "footprint": "0603"}


_BUILD_SPEC = {
    "parts": [{"ref": "U1", "value": "P", "symbol": f"{LIB}:P", "footprint": "SOT-23-5"},
              _cap("C1", "100nF"), _cap("C2", "10uF")],
    "nets": [{"name": "VBUS", "nodes": [["U1", "1"], ["C1", "1"]]},
             {"name": "VOUT", "nodes": [["U1", "3"], ["C2", "1"]]},
             {"name": "GND", "nodes": [["U1", "2"], ["C1", "2"], ["C2", "2"]]}],
}


def _builds(tmp_path, name, texts) -> list[str]:
    libdir = tmp_path / "symbols"
    libdir.mkdir(exist_ok=True)
    lib = libdir / f"{LIB}.kicad_sym"
    lib.write_text(VARIANTS["A"])
    out = subprocess.run(
        [sys.executable, "-c", _DRIVER], cwd=PKG, check=False, capture_output=True, text=True,
        timeout=900,
        input=json.dumps({"lib": str(lib), "out": str(tmp_path / name), "texts": texts,
                          "spec": _BUILD_SPEC}),
        env={**os.environ, "PYTHONPATH": str(PKG), "KICAD_SYMBOL_DIR": str(libdir)})
    assert out.returncode == 0, out.stderr
    return [ln for ln in out.stdout.splitlines() if ln.startswith("BUILT")]


def test_rewrite_then_rebuild_is_what_a_fresh_process_builds(tmp_path):
    seq = [None, VARIANTS["A"], VARIANTS["B"], VARIANTS["C"], VARIANTS["D"], None,
           VARIANTS["A"]]
    fresh = [_builds(tmp_path, f"f{i}", [t])[0] for i, t in enumerate(seq[:5])]
    assert len(set(fresh)) == 5, fresh       # each variant does draw differently
    assert _builds(tmp_path, "one", seq) == [*fresh, fresh[0], fresh[1]]
