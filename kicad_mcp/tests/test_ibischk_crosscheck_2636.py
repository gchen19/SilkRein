"""SR-2636 — cross-check the IBIS reader against the IBIS golden parser.

Opt-in: set ``IBISCHK_BIN`` to an ``ibischk`` executable (8.0.0 was used;
``.github/provision_ibischk.py`` fetches and verifies it). Skipped when it is
absent. Since SR-2695 CI sets it on the Linux x86-64 runners
(``.github/actions/provision-ibischk``); Windows and macOS lanes skip.
Runs on the hand-written fixtures, the committed public samples, and every
``*.ibs`` in ``KICAD_MCP_IBIS_SAMPLES``.

``ibischk`` prints no structure (no model, pin or row counts), so agreement
is checked through what it does print:

1. **Round trip through ibischk.** The reader's view of a file, written back
   by ``dump_ibis``, is checked again. A file with nothing the reader reads
   past must draw *exactly* the same messages (code + text, line numbers
   aside) as the original — the same tables read the same way give the same
   monotonicity, end-point and waveform-against-I-V verdicts, with the
   numbers ibischk prints. A file that has such keywords may lose the
   messages about them; messages the dump *gains* must be in
   :data:`DUMP_GAINS`, a consequence of a keyword the dump does not write.
2. **Mirrored rules.** For every rule in ``ibis_conformance`` the reader
   warns exactly when ibischk reports that code.
3. **Refusal is never silent.** A file ibischk fails draws at least one
   warning or one refused / flagged keyword from the reader.
4. **Names.** Every model and pin an ibischk message names exists in the
   reader's view (a submodel is in ``ignored``).
"""
from __future__ import annotations

import collections
import os
import re
from pathlib import Path

import pytest

from kicad_mcp.analysis import ibis_conformance
from kicad_mcp.analysis.ibis import dump_ibis, parse_ibis
from kicad_mcp.analysis.ibischk import find_ibischk, run_ibischk

DATA = Path(__file__).parent / "data" / "ibis"

#: ibischk codes the reader repeats as warnings (``ibis_conformance``).
MIRRORED = ("E0050", "E1014", "E1109", "E0185")

#: Messages the dump may draw that the original does not: each follows from
#: a keyword ``dump_ibis`` does not write (it writes supported keywords only).
DUMP_GAINS = {
    "E0193": "a Series_switch model written without its [On] block",
    "E0194": "a Series_switch model written without its [Off] block",
    "W0219": "a series model whose [Series Pin Mapping] is not written, so "
             "nothing references it",
    "W1500": "an [External Model] driver written without the block, so its "
             "placeholder I-V tables are now checked against Vmeas",
}

_NAMED_MODEL = re.compile(
    r"(?<!Package )(?<!Interconnect )Model '([^']+)'|Model (\S+?):")
_NAMED_PIN = re.compile(r"CMPT '([^']+)',\s*Pin '([^']+)'")


def _files() -> list[Path]:
    files = [*DATA.glob("*.ibs"), *(DATA / "public").glob("*.ibs")]
    extra = os.environ.get("KICAD_MCP_IBIS_SAMPLES")
    if extra and Path(extra).is_dir():
        files.extend(Path(extra).glob("*.ibs"))
    return sorted(files, key=lambda p: (p.name, str(p)))


def _key(msg: dict) -> tuple[str, str]:
    return msg["code"], re.sub(r"[Ll]ine\s+\d+", "line N", msg["text"])


def _checked(path: Path) -> dict:
    r = run_ibischk(path)
    assert r["ok"], r.get("error")
    assert r["verdict"] in ("passed", "failed") or any(
        m["code"] == "E0050" for m in r["messages"]), r["raw"][-2000:]
    return r


pytestmark = pytest.mark.skipif(
    find_ibischk() is None,
    reason="IBISCHK_BIN not set (ibischk is not shipped; see "
           ".github/provision_ibischk.py)")


_CACHE: dict[Path, tuple] = {}


@pytest.fixture(params=_files(), ids=lambda p: p.name)
def case(request, tmp_path_factory):
    path = request.param
    if path not in _CACHE:
        f = parse_ibis(path)
        # same file name, so [File Name] still matches (or still does not)
        dumped = tmp_path_factory.mktemp("dump") / path.name
        dumped.write_text(dump_ibis(f))
        _CACHE[path] = (path, f, _checked(path), _checked(dumped))
    return _CACHE[path]


def test_round_trip_draws_the_same_ibischk_messages(case):
    path, f, orig, dump = case
    a = collections.Counter(_key(m) for m in orig["messages"])
    b = collections.Counter(_key(m) for m in dump["messages"])
    read_past = bool(f.unsupported() or f.ignored
                     or any(c.ignored for c in f.components)
                     or any(m.ignored for m in f.models.values()))
    gained = {k: n for k, n in (b - a).items() if k[0] not in DUMP_GAINS}
    assert gained == {}, (path.name, gained)
    if not read_past:
        assert b == a, (path.name, a - b)
        assert dump["verdict"] == orig["verdict"]


def test_mirrored_rules_agree_with_ibischk(case):
    path, f, orig, _ = case
    theirs = {m["code"] for m in orig["messages"]} & set(MIRRORED)
    ours = {code for code in MIRRORED
            if any(f"ibischk {code}" in w or f"({code})" in w
                   for w in f.warnings)}
    assert ours == theirs, (path.name, sorted(ours), sorted(theirs))


def test_a_file_ibischk_fails_is_never_accepted_silently(case):
    path, f, orig, _ = case
    if orig["verdict"] == "passed":
        return
    assert f.warnings or f.unsupported(), path.name


def test_models_and_pins_ibischk_names_exist(case):
    path, f, orig, _ = case
    submodels = {t.split()[1] for t in f.ignored
                 if t.startswith("[Submodel]")}
    known = set(f.models) | submodels | set(f.model_selectors)
    pins = {(c.name, p) for c in f.components for p in c.pins}
    for msg in orig["messages"]:
        for m in _NAMED_MODEL.finditer(msg["text"]):
            name = m.group(1) or m.group(2)
            if "not defined" in msg["text"] or "find definition" in msg["text"]:
                assert name not in f.models, (path.name, msg)
                continue
            assert name in known, (path.name, msg)
        for comp, pin in _NAMED_PIN.findall(msg["text"]):
            assert (comp, pin) in pins, (path.name, msg)


def test_mirrored_is_the_conformance_modules_own_list():
    """SR-2695: MIRRORED must be the rule list ``ibis_conformance`` documents.

    A rule added there and not here would never be cross-checked. Importing
    the module also makes ``ci_affected.py`` select this file when the rules
    change — the reader imports it relatively, which the selector cannot see.
    """
    documented = re.findall(r"^\* ``([EW]\d{4})``", ibis_conformance.__doc__,
                            re.MULTILINE)
    assert sorted(documented) == sorted(MIRRORED)
