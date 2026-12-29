"""Parts a SPICE deck cannot carry, and why a failed run failed.

``kicad-cli sch export netlist --format spice`` writes a symbol that has no
SPICE model as a bare placeholder line, ``<REF> __<REF>`` — no nodes, a model
name nobody defines. ngspice then stops on it ("Unable to find definition of
model") and says so on STDERR, while the run's exit code is just 1. A pin
header is the common case: every board has one, and none has a model.

Three things live here:

* :func:`exclude_unsimulatable` — drops the placeholder line of a part whose
  role has nothing to simulate (a connector, a test point, a mounting hole, a
  fiducial), the same as ``Sim.Enable = 0`` would, and lists each one. A
  placeholder of any OTHER part (an IC with no model) is kept: leaving it out
  would simulate a different circuit, so the run fails and names it.
* :func:`with_spec_names` — gives a net that the sheet draws as a bare wire its name of the
  spec back, so that it can be probed.
* :func:`diagnose_failure` — the ``errors`` of a failed ngspice run, read from
  both streams, with each refused deck line mapped back to its part. It never
  returns an empty list.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

#: ``R1 __R1`` — KiCad's line for a symbol with no SPICE model.
_PLACEHOLDER = re.compile(r"^\s*(\S+)\s+__(\S+)\s*$")

_LIBSOURCE = re.compile(
    r'\(comp\s+\(ref "((?:[^"\\]|\\.)*)"\).*?'
    r'\(libsource\s+\(lib "((?:[^"\\]|\\.)*)"\)\s+\(part "((?:[^"\\]|\\.)*)"\)',
    re.DOTALL)

# (role, symbol-name prefixes) checked against the symbol's part name.
_PART_ROLES = (
    ("test_point", ("TestPoint",)),
    ("mounting_hole", ("MountingHole",)),
    ("fiducial", ("Fiducial",)),
)
# Reference prefixes, used when the symbol's library does not settle it.
_REF_ROLES = (
    ("test_point", ("TP",)),
    ("fiducial", ("FID", "FD")),
    ("mounting_hole", ("MH", "H")),
    ("connector", ("CN", "CON", "J", "P")),
)
# A symbol from one of these libraries is a device: its reference prefix says
# nothing about a role (``J1`` there can be a JFET).
_DEVICE_LIBS = ("Device", "Transistor_", "Simulation_SPICE", "Amplifier_",
                "Diode", "Regulator_")

_ERR_LINE = re.compile(r"Error on line (\d+)", re.IGNORECASE)


def with_spec_names(netlist: str, sch_path: Path) -> str:
    """The deck with the spec's names of the nets the sheet carries no label for (#366).

    KiCad names such a net after a pin, ``Net-(C1-Pad1)``, and writes ``Net-_C1-Pad1_`` into
    the deck. ``build_project`` keeps the pairs in ``<name>.kicad_mcp.board.json``. A name that
    SPICE cannot take, or that the deck uses already, is left as KiCad has it."""
    try:
        record = json.loads(sch_path.with_name(f"{sch_path.stem}.kicad_mcp.board.json").read_text())
        pairs = dict(record["net_names"])
    except (OSError, ValueError, KeyError, TypeError):
        return netlist
    used = {t.lstrip("/").upper() for t in netlist.split()}
    names = {re.sub(r"[()]", "_", kicad): spec for spec, kicad in pairs.items()
             if re.fullmatch(r"[A-Za-z_]\w*", spec) and spec.upper() not in used}
    return re.sub(r"(?<=\s)Net-_\S+", lambda m: names.get(m.group(), m.group()), netlist)


def part_libraries(kicad_netlist: str) -> dict[str, tuple[str, str]]:
    """``{REF: (lib, part)}`` from a ``kicadsexpr`` netlist's ``libsource``."""
    return {ref.upper(): (lib, part)
            for ref, lib, part in _LIBSOURCE.findall(kicad_netlist)}


def sim_role(ref: str, lib: str | None = None, part: str | None = None) -> str | None:
    """The no-simulation role of a part (``"connector"``, ``"test_point"``,
    ``"mounting_hole"``, ``"fiducial"``), or ``None`` for a part that has
    something to simulate."""
    for role, prefixes in _PART_ROLES:
        if part and part.startswith(prefixes):
            return role
    if lib and lib.startswith("Connector"):
        return "connector"
    if lib == "Mechanical":
        return "mounting_hole" if part and "Hole" in part else "mechanical"
    if lib and lib.startswith(_DEVICE_LIBS):
        return None
    letters = re.match(r"[A-Za-z]+", ref)
    prefix = letters.group(0).upper() if letters else ""
    for role, prefixes in _REF_ROLES:
        if prefix in prefixes:
            return role
    return None


def _ref_order(row: dict) -> tuple[str, int, str]:
    """By reference, ``J2`` before ``J10``."""
    ref = row["ref"].upper()
    prefix, number, rest = re.match(r"(\D*)(\d*)(.*)", ref).groups()
    return prefix, int(number or 0), rest


def placeholder_refs(netlist: str) -> list[str]:
    """References whose deck line is still a ``<REF> __<REF>`` placeholder."""
    out = []
    for line in netlist.splitlines():
        m = _PLACEHOLDER.match(line)
        if m and m.group(1).upper() == m.group(2).upper():
            out.append(m.group(1))
    return out


def exclude_unsimulatable(
    netlist: str, libraries: dict[str, tuple[str, str]] | None = None,
) -> tuple[str, list[dict]]:
    """``(netlist, excluded)``: every placeholder line of a part with a
    no-simulation role is commented out, and listed as ``{ref, role, lib_id,
    line}``, in order of reference. Other lines, other placeholders included, are
    untouched.

    The deck's own order says nothing: kicad-cli writes the parts as it meets them on
    the sheet, so a part moved on the drawing changes places in the deck (#977)."""
    libraries = libraries or {}
    excluded: list[dict] = []
    lines = netlist.splitlines(keepends=True)
    for i, line in enumerate(lines):
        m = _PLACEHOLDER.match(line)
        if not m or m.group(1).upper() != m.group(2).upper():
            continue
        ref = m.group(1)
        lib, part = libraries.get(ref.upper(), (None, None))
        role = sim_role(ref, lib, part)
        if role is None:
            continue
        excluded.append({"ref": ref, "role": role,
                         "lib_id": f"{lib}:{part}" if lib else None,
                         "line": line.strip()})
        lines[i] = f"* excluded from simulation ({role}, no SPICE model): {line.lstrip()}"
    return "".join(lines), sorted(excluded, key=_ref_order)


def exclude_with_netlist_file(netlist: str, kicad_netlist=None) -> tuple[str, list[dict]]:
    """:func:`exclude_unsimulatable`, the libraries read from a ``kicadsexpr``
    netlist file when there is one (a ``.cir`` source has none: the
    reference prefix alone decides)."""
    try:
        libs = part_libraries(kicad_netlist.read_text()) if kicad_netlist else {}
    except OSError:
        libs = {}
    return exclude_unsimulatable(netlist, libs)


def _placeholder_message(ref: str) -> str:
    return (f"{ref}: no SPICE model — the netlist carries it as "
            f"'{ref} __{ref}'. Give the symbol Sim.* fields, pass a vendor "
            f"model with \"ref\": \"{ref}\" in models, or set Sim.Enable = 0 "
            f"on it to leave it out of the simulation")


def _line_errors(deck: str, log: str) -> list[str]:
    """``Error on line N`` reports, each named by the part on that deck line."""
    deck_lines = deck.splitlines()
    log_lines = log.splitlines()
    out = []
    for i, ln in enumerate(log_lines):
        m = _ERR_LINE.search(ln)
        if not m:
            continue
        follow = [t.strip() for t in log_lines[i + 1:i + 4] if t.strip()]
        echoed = follow[0] if follow else ""
        reason = follow[1] if len(follow) > 1 else ""
        n = int(m.group(1))
        text = deck_lines[n - 1].strip() if 0 < n <= len(deck_lines) else echoed
        ref = text.split()[0] if text.split() else "?"
        out.append(f"{ref}: ngspice refused deck line {n} {text!r}"
                   + (f": {reason}" if reason else ""))
    return out


_GAVE_UP = re.compile(r"doAnalyses:\s*(.*)|(?:simulation\(s\)|analysis) aborted", re.IGNORECASE)
_AT_TIME = re.compile(r"\btime\s*=\s*([-+.\deE]+)")


def gave_up(stderr: str) -> list[str]:
    """What ngspice says when it abandons an analysis part way (#596).

    It prints this on stderr, exits with 0 and writes the points it has, so a run that
    stopped at a tenth of its time used to come back as a finished one."""
    said = [m.group(1) for ln in stderr.splitlines() if (m := _GAVE_UP.search(ln))]
    if not said:
        return []
    why = next((s.strip() for s in said if s), "")
    at = _AT_TIME.search(why)
    return [f"the analysis stopped at {at.group(1)} s, before its end: {why}" if at else
            f"the analysis was stopped before its end{': ' + why if why else ''}"]


def diagnose_failure(deck: str, stdout: str, stderr: str, returncode: int,
                     scan) -> list[str]:
    """The ``errors`` of a failed run: parts left as placeholders, refused deck
    lines named by part, and the error lines of BOTH streams (``scan`` is the
    marker scanner). With none of those, the tail of the log — never empty."""
    errors = [_placeholder_message(r) for r in placeholder_refs(deck)]
    errors += _line_errors(deck, stderr + "\n" + stdout)
    errors += gave_up(stderr)
    errors += [e for e in scan(stdout) + scan(stderr)
               if e not in errors and not _ERR_LINE.search(e)]
    if not errors:
        tail = [ln.strip() for ln in (stderr or stdout).splitlines() if ln.strip()][-12:]
        errors.append(f"ngspice exited with code {returncode} and printed no "
                      f"recognised error; last log lines: {' | '.join(tail) or '(none)'}")
    return errors


def failure_report(deck: str, run: dict, log_path, scan) -> dict:
    """``{errors, log_tail}`` for a failed ngspice ``run`` (``backend.run``'s
    dict); ``log_tail`` is the last 20 non-blank lines of the saved log."""
    tail = [ln for ln in log_path.read_text().splitlines() if ln.strip()][-20:]
    return {"errors": diagnose_failure(deck, run["stdout"], run["stderr"],
                                       run["returncode"], scan),
            "log_tail": tail}


__all__ = ["diagnose_failure", "exclude_unsimulatable", "exclude_with_netlist_file",
           "failure_report", "gave_up",
           "part_libraries",
           "placeholder_refs", "sim_role"]
