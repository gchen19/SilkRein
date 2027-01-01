"""Synthesized filter fixture corpus for filter-aware placement (SR-94).

The SR-94 scoping exercise (2026-07-01 issue comment): before any placement
lever exists, the track needs (1) a fixture corpus **generated from
``synthesize_filter``**, not hand-authored, (2) placement metrics defined
up front (:mod:`.filter_metrics`), and (3) a generic-placer baseline table
to ratchet against. This module owns (1): the canonical corpus of synthesis
requests, the spec-builder that turns a synthesis result into a checked-in
fixture, and the board builder the harness/tests share.

Corpus shape
------------
One fixture per topology × band across the four synthesizer topologies:

===============  ==========================================================
class            fixtures
===============  ==========================================================
``rc``           ``rc_lp_1k``, ``rc_hp_1k`` — first-order RC (trivial case)
``passive_lc``   ``lc_lp_1meg`` / ``lc_hp_1meg`` — order-5 Butterworth
                 ladders (shunt-first ⇒ the odd-order LP is the classic
                 **pi** network); ``lc_bp_10meg`` — order-3 Butterworth BP
                 ladder (series-LC / parallel-LC branches)
``sallen_key``   ``sk_lp_10k`` (order 4, two biquads), ``sk_hp_10k``
``mfb``          ``mfb_lp_10k``, ``mfb_bp_10k`` (order 2 → two Geffe stages)
===============  ==========================================================

Notes on coverage:

* **T ladders are not emittable** — ``filter_synthesis`` denormalizes
  shunt-first only, so odd-order LP ladders are pi networks; there is no
  series-first (T) variant to fixture. Recognizers in later sessions should
  treat "ladder" as shunt-first.
* **Active fixtures use the synthesizer's generic op-amp** — the stock
  stock single op-amp ``Amplifier_Operational:OPA197xD`` symbol + SOIC-8
  footprint with a ``spice`` pin-role map (``3=in+ 2=in- 7=vcc 4=vee
  6=out``; 1/5/8 are no-connect). Until #191 it
  was a ``Connector_Generic:Conn_01x08`` stand-in, which no op-amp motif
  recognizer can read.

Fixture JSON contract (``tests/datasets/filter_corpus/<name>.json``)::

    {"name": ..., "request": <FILTER_CORPUS entry>,
     "meets_spec": true, "circuit_spec": <synthesize_filter output>}

The **request is the source of truth**; the checked-in ``circuit_spec`` is
the frozen synthesis output so the corpus is stable byte-for-byte, and the
round-trip test (``test_filter_placement_baseline.py``) re-runs
``synthesize_filter(request)`` and asserts it still reproduces the frozen
spec — a synthesis change that alters the corpus must regenerate the
fixtures (``scripts/filter_placement_baseline.py --regen-fixtures``)
deliberately, not silently.

Boards are **regenerated** by the harness (never checked in):
:func:`build_fixture_board` runs the plain generic path
``build_project(circuit_spec, out, place_board=True)`` — no recipes, no
intent, no filter lever — which is exactly the baseline SR-94's sessions 2-3
ratchet against.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from silkrein.authoring.authoring.filter_synthesis import synthesize_filter

__all__ = [
    "FILTER_CORPUS",
    "TOPOLOGY_CLASSES",
    "default_corpus_dir",
    "synthesis_fixture",
    "write_corpus",
    "load_fixture",
    "load_corpus",
    "build_fixture_board",
]


#: Canonical corpus: fixture name → ``synthesize_filter`` request.
#: One per topology × band; every entry must synthesize ``meets_spec=True``
#: and build ERC/DRC-clean (enforced by the baseline tests).
FILTER_CORPUS: dict[str, dict] = {
    # rc — the trivial first-order case
    "rc_lp_1k": {"kind": "lowpass", "family": "butterworth", "topology": "rc",
                 "order": 1, "cutoff_hz": 1e3},
    "rc_hp_1k": {"kind": "highpass", "family": "butterworth", "topology": "rc",
                 "order": 1, "cutoff_hz": 1e3},
    # passive_lc — doubly-terminated Butterworth ladders (RS1/RL1 included so
    # the board carries the real source/load parts the io-isolation metric
    # anchors on)
    "lc_lp_1meg": {"kind": "lowpass", "family": "butterworth",
                   "topology": "passive_lc", "order": 5, "cutoff_hz": 1e6,
                   "include_terminations": True},
    "lc_hp_1meg": {"kind": "highpass", "family": "butterworth",
                   "topology": "passive_lc", "order": 5, "cutoff_hz": 1e6,
                   "include_terminations": True},
    # NOTE: the BP ladder is checked in UNTERMINATED to keep the placement
    # baselines stable. With include_terminations=True the legacy schematic
    # emitter dropped the drawn ``M2_1`` net's mid-wire label onto the OUT
    # pin's stub, merging the two nets on one wire group (ERC
    # ``multiple_net_names`` + ``label_multiple_wires`` — a visual short in the
    # DRAWING; the spec netlist and the emitted PCB were always correct, DRC +
    # parity clean). Fixed in SR-151: ``build_project(...,
    # relocate_labels_off_foreign_wires=True)`` slides such a label off the
    # foreign wire (default-off, so this fixture stays byte-identical). See
    # design/filter_placement_baseline_2026-07-03.md §gaps and
    # tests/test_lc_bandpass_label_short.py.
    "lc_bp_10meg": {"kind": "bandpass", "family": "butterworth",
                    "topology": "passive_lc", "order": 3, "center_hz": 10e6,
                    "bandwidth_hz": 2e6},
    # sallen_key — LP (order 4 ⇒ two cascaded biquads) + HP
    "sk_lp_10k": {"kind": "lowpass", "family": "butterworth",
                  "topology": "sallen_key", "order": 4, "cutoff_hz": 10e3},
    "sk_hp_10k": {"kind": "highpass", "family": "butterworth",
                  "topology": "sallen_key", "order": 2, "cutoff_hz": 10e3},
    # mfb — LP + BP (order 2 → two Geffe-transformed BP stages)
    "mfb_lp_10k": {"kind": "lowpass", "family": "butterworth",
                   "topology": "mfb", "order": 2, "cutoff_hz": 10e3},
    "mfb_bp_10k": {"kind": "bandpass", "family": "butterworth",
                   "topology": "mfb", "order": 2, "center_hz": 10e3,
                   # each stage at unity, which was the default before a band-pass
                   # with no gain came to mean unity at the centre
                   "bandwidth_hz": 2e3, "gain": 0.5},
}

#: topology class (the recognizer target of SR-94 session 1) per fixture.
TOPOLOGY_CLASSES: dict[str, str] = {
    name: req["topology"] for name, req in FILTER_CORPUS.items()
}


def default_corpus_dir() -> Path:
    """``tests/datasets/filter_corpus`` in the repo checkout (dev-tree only)."""
    return (Path(__file__).resolve().parents[6] / "kicad_mcp" / "tests" / "datasets"
            / "filter_corpus")


def synthesis_fixture(name: str, request: Optional[dict] = None) -> dict:
    """Run ``synthesize_filter`` and shape the result into a corpus fixture.

    ``request`` defaults to :data:`FILTER_CORPUS`\\ [``name``]. Raises if the
    synthesis does not meet its own spec — a fixture that fails its analytic
    verification has no business anchoring placement baselines.
    """
    if request is None:
        request = FILTER_CORPUS[name]
    result = synthesize_filter(dict(request))
    if not result.get("meets_spec"):
        raise ValueError(
            f"fixture {name!r}: synthesize_filter did not meet spec — "
            f"verification: {result.get('verification')}")
    return {
        "name": name,
        "request": dict(request),
        "meets_spec": True,
        "circuit_spec": result["circuit_spec"],
    }


def write_corpus(corpus_dir: Optional[Path] = None) -> list[Path]:
    """(Re)generate every corpus fixture JSON. Returns the written paths."""
    corpus_dir = Path(corpus_dir or default_corpus_dir())
    corpus_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name in FILTER_CORPUS:
        fx = synthesis_fixture(name)
        path = corpus_dir / f"{name}.json"
        path.write_text(json.dumps(fx, indent=2, sort_keys=True) + "\n")
        written.append(path)
    return written


def load_fixture(name: str, corpus_dir: Optional[Path] = None) -> dict:
    """Load one checked-in fixture JSON."""
    corpus_dir = Path(corpus_dir or default_corpus_dir())
    return json.loads((corpus_dir / f"{name}.json").read_text())


def load_corpus(corpus_dir: Optional[Path] = None) -> dict[str, dict]:
    """Load the whole checked-in corpus, keyed by fixture name."""
    return {name: load_fixture(name, corpus_dir) for name in FILTER_CORPUS}


def build_fixture_board(fixture: dict, out_dir: Path | str, **build_kwargs) -> dict:
    """Build a fixture through the **generic** placer path.

    ``build_project(circuit_spec, out_dir, project_name=<name>,
    place_board=True)`` — deterministic cascade placer, no recipes, no
    filter awareness. Extra ``build_kwargs`` pass through (tests use none;
    keep the baseline path bare so the numbers stay comparable).

    Returns the ``build_project`` result dict (``files.sch`` / ``files.pcb``).
    """
    from silkrein.authoring.authoring import (
        build_project,  # local import: authoring/__init__ imports are heavy
    )

    kwargs = {"place_board": True}
    kwargs.update(build_kwargs)
    return build_project(fixture["circuit_spec"], Path(out_dir),
                         project_name=fixture["name"], **kwargs)
