"""What the IBIS reader does with each keyword, and the few ``ibischk`` rules
it repeats as warnings — SR-2636.

The reader (:mod:`kicad_mcp.analysis.ibis`) is not a specification checker.
Cross-checking it against the IBIS Open Forum's golden parser (``ibischk8``
8.0.0, run on the hand-written fixtures and 20 public sample files) showed
which of the files that ``ibischk`` refuses this reader accepted without a
word. The cheap structural rules behind those refusals are repeated here as
warnings, each naming the ``ibischk`` message it mirrors:

* ``E0050`` — ``[IBIS Ver]`` is not the first keyword;
* ``E1014`` — ``[File Name]`` is not the name of the file read;
* ``E1109`` — an I-V table's first or last row is ``NA`` in a column that
  has data (the table has no end point there);
* ``E0185`` — ``[Rgnd]`` / ``[Rpower]`` / ``[Rac]`` / ``[Cac]`` on a model
  that is not a ``Terminator`` (the reader keeps them; nothing uses them).

Everything else ``ibischk`` checks (monotonicity, waveform / I-V
consistency, line length, AMI side files, …) stays its job.
:data:`IGNORED_KEYWORD_REASONS` is the per-keyword decision for every keyword
the reader reads past: why ignoring it does not change what the derivation
reports. The keywords that *do* change a buffer are not ignored — they land
in ``IbisModel.unsupported`` and ``ibis_derive`` refuses or flags the model
by name.
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from silkroute.analysis.analysis.ibis import IbisFile

#: Keyword (normalised: lower case, ``_`` → space) → why the reader may read
#: past it. A keyword the reader names in an ``ignored`` list and that is not
#: here has no recorded decision (``explain_keywords`` says so).
IGNORED_KEYWORD_REASONS = {
    "submodel":
        "a submodel acts only through the [Add Submodel] of a [Model], and "
        "that model is flagged by name",
    "define package model":
        "coupled package matrices; the lumped [Package] and [Pin] R/L/C "
        "values, which the specification still requires, are what is read",
    "package model":
        "names a [Define Package Model]; the lumped [Package] and [Pin] "
        "R/L/C values are what is read",
    "interconnect model set":
        "IBIS 7 package / on-die interconnect (Touchstone or IBIS-ISS); the "
        "lumped [Package] and [Pin] R/L/C values are what is read",
    "interconnect model set selector":
        "selects an [Interconnect Model Set], which is read past",
    "pin mapping":
        "maps pins to supply and ground buses for power-aware simulation; "
        "the rails here are ideal, at the model's own reference voltages",
    "isso pu": "power-aware (SSO) currents; the rails here are ideal",
    "isso pd": "power-aware (SSO) currents; the rails here are ideal",
    "composite current": "power-aware (SSO) currents; the rails here are ideal",
    "ttgnd":
        "clamp transit time (a diffusion capacitance for SPICE); the "
        "receiver load is C_comp",
    "ttpower":
        "clamp transit time (a diffusion capacitance for SPICE); the "
        "receiver load is C_comp",
    "series pin mapping":
        "connects series models between two pins; those models are refused "
        "by name",
    "series switch groups":
        "on / off states of series switches; those models are refused by name",
    "external circuit":
        "a circuit in another language, connected through [Circuit Call]; "
        "only the pins' [Pin] models are read",
    "circuit call":
        "connects an [External Circuit] to pins; only the pins' [Pin] "
        "models are read",
    "test data": "golden waveforms for validating a model, not the buffer",
    "test load": "the load the [Test Data] waveforms were taken into",
    "begin emi component": "EMI data, not electrical behaviour",
    "emi component": "EMI data, not electrical behaviour",
    "emi model": "EMI data, not electrical behaviour",
    "model data": "EMI data, not electrical behaviour",
    "bus label": "a bus name for power-aware simulation; the rails are ideal",
    "die supply pads": "power-aware die pads; the rails here are ideal",
    "node declarations": "for the package's [Define Package Model]",
    "repeater pin": "names the other half of a repeater, not a buffer",
    "alternate package models": "selects among package models, read past",
}

_TERMINATOR_ONLY = ("rgnd", "rpower", "rac", "cac")


def conformance_warnings(f: IbisFile) -> list[str]:
    """The ``ibischk`` rules this reader repeats, as warning strings."""
    out: list[str] = []
    if f.first_keyword not in (None, "ibis ver"):
        out.append(f"[IBIS Ver] is not the first keyword (the file starts "
                   f"with [{f.first_keyword}]); ibischk refuses the file "
                   "(E0050)")
    name = f.header.get("file_name", "").split()
    if f.path and name and name[0] != Path(f.path).name:
        out.append(f"[File Name] says {name[0]!r} but the file read is "
                   f"{Path(f.path).name!r} (ibischk E1014)")
    for m in f.models.values():
        for table, iv in m.iv.items():
            out.extend(_na_end_rows(m.name, table, iv.rows))
        mtype = (m.model_type or "").lower()
        stray = [k for k in _TERMINATOR_ONLY if k in m.terminator]
        if stray and mtype != "terminator":
            out.append(
                f"[Model] {m.name} (Model_type {m.model_type}) states "
                + ", ".join(f"[{k.capitalize()}]" for k in stray)
                + ", which only a Terminator may; they are not used "
                "(ibischk E0185)")
    return out


def _na_end_rows(model: str, table: str, rows: list[tuple]) -> list[str]:
    out = []
    if not rows:
        return out
    for idx, corner in ((1, "typ"), (2, "min"), (3, "max")):
        if all(r[idx] is None for r in rows):
            continue
        for row, where in ((rows[0], "first"), (rows[-1], "last")):
            if row[idx] is None:
                out.append(f"[Model] {model} [{table}]: the {where} row is NA "
                           f"in the {corner} column, so that column has no "
                           "end point there (ibischk E1109)")
    return out


def explain_keywords(f: IbisFile) -> dict[str, str]:
    """``{keyword as written: what the reader / derivation does with it}`` for
    every keyword this file has that the reader does not model."""
    from silkroute.analysis.analysis.ibis_derive import (  # local: ibis_derive imports ibis
        model_flags,
    )

    out: dict[str, str] = {}
    tags = list(f.ignored)
    for c in f.components:
        tags.extend(c.ignored)
    for m in f.models.values():
        tags.extend(t for t in m.ignored if t.startswith("["))
        flags = model_flags(m)
        for verdict in ("refuse", "warn"):
            for entry in flags[verdict]:
                kw, _, why = entry.partition(": ")
                out[kw] = f"{verdict}s the model: {why}"
    for tag in tags:
        shown = tag.split("]")[0] + "]"
        norm = " ".join(shown.strip("[]").replace("_", " ").lower().split())
        out.setdefault(shown, "ignored: " + IGNORED_KEYWORD_REASONS.get(
            norm, "no recorded decision for this keyword"))
    return out
