"""Replay a fixed list of MCP tool calls and keep what a caller relies on (#903).

:data:`CALLS` are run in order by one real server over stdio, on a fresh copy of a
committed board. :func:`digest` reduces a result to

* ``outcome``: ``ok``, ``refused`` (the result says ``ok: false``) or ``error`` (the client
  is told that the call failed: a refusal, #871);
* ``fields``: every path in the JSON with the types found there. A list's items share
  the path ``[]``, and a key that is data (a net, a refdes) is ``*``;
* ``verdicts``: the values that decide something: each true/false/null, each status
  word, and how many findings, errors, violations or warnings there are. Inside a list,
  how many items hold each value: ``.findings[].severity: {"error": 2}``.

Figures and prose are left out on purpose: a millivolt or a reworded message is no
break, and the tests of each check hold its figures.

:func:`problems` compares two digests. New fields and new list items are allowed. A field,
a type or a call that is gone, and a verdict that moved, are not. The server sees no 3D
models and no ``gerbonara``, installed or not, so every machine records the same.

The same calls are then typed as ``silkrein TOOL --flag value``, one process each (#1188):
:func:`command_problems` holds the exit code and the first word against
``silkrein_command.json``, and the command's full result against the tool's record. After a
change that is meant, from ``kicad_mcp/``::

    .venv/bin/python -m tests.util.tool_replay          # rewrites goldens/tool_replay/

and read the diff: it is what a user of the tools will notice.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

PKG_DIR = Path(__file__).resolve().parents[2]
SEEDS = PKG_DIR.parent / "evals" / "fixtures" / "planted_defects"
GOLDENS = PKG_DIR / "tests" / "goldens" / "tool_replay"
CALL_TIMEOUT_S = 240

# Filled in per board: the files, and the spec read back from the schematic.
PCB, SCH, PRO, SPEC = "$pcb", "$sch", "$pro", "$spec"

#: A small spec on KiCad's own footprints, for the checks that read them.
_DIVIDER = {
    "parts": [
        {"ref": "J1", "value": "5V_IN", "footprint":
         "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
         "symbol": "Connector_Generic:Conn_01x02"},
        {"ref": "R1", "value": "10k", "footprint": "Resistor_SMD:R_0603_1608Metric",
         "symbol": "Device:R", "ratings": {"power_w": 0.1}},
        {"ref": "R2", "value": "10k", "footprint": "Resistor_SMD:R_0603_1608Metric",
         "symbol": "Device:R", "ratings": {"power_w": 0.1}},
        {"ref": "C1", "value": "100nF", "footprint": "Capacitor_SMD:C_0603_1608Metric",
         "symbol": "Device:C", "ratings": {"voltage_v": 16}}],
    "nets": [
        {"name": "+5V", "voltage_v": 5.0, "nodes": [["J1", "1"], ["R1", "1"], ["C1", "1"]]},
        {"name": "MID", "voltage_v": 2.5, "nodes": [["R1", "2"], ["R2", "1"]]},
        {"name": "GND", "nodes": [["J1", "2"], ["R2", "2"], ["C1", "2"]]}]}

_ISOLATION = {
    "requirement": {"working_voltage_v": 350, "working_voltage_basis": "vpk",
                    "min_creepage_mm": 8},
    "candidates": [{"mpn": "RATED", "type": "digital_isolator", "creepage_mm": 8.0,
                    "clearance_mm": 8.0, "working_voltage_v": 1414,
                    "working_voltage_basis": "vpk"},
                   {"mpn": "UNRATED"}]}
_BUCK_RAIL = {"net": "VOUT", "source": {"ref": "L1", "pad": "2"}, "rail_voltage_v": 5.0,
              "max_drop_pct": 2.0, "sinks": [{"ref": "J2", "pad": "1", "current_a": 2.0}]}
_LOWPASS = {"kind": "lowpass", "family": "butterworth", "topology": "passive_lc",
            "cutoff_hz": 1e6, "order": 3, "impedance_ohm": 50}

#: What every board is asked. The order matters: ``verify`` and ``design_review`` write
#: reports beside the board, so they come last.
COMMON: list[tuple[str, str, dict]] = [
    ("schematic_to_spec", "schematic_to_spec", {"sch_path": SCH}),
    ("check_spec", "check_spec", {"spec": SPEC}),
    *[(t.removesuffix("_tool"), t, {"project_path": PRO}) for t in (
        "analyze_enable_tree", "analyze_power_tree", "check_floating_pins",
        "check_pin_voltage_tolerance_tool", "check_power_cycles_tool",
        "check_strap_conflicts_tool", "check_voltage_mismatch_tool",
        "derive_boot_sequence_tool", "derive_layout_rules_tool", "describe_schematic",
        "enhanced_erc_report")],
    ("score_schematic", "score_schematic", {"sch_path": SCH}),
    *[(t.removesuffix("_tool"), t, {"pcb_path": PCB}) for t in (
        "analyze_impedance_tool", "analyze_length_match_tool",
        "analyze_reference_plane_crossings_tool",
        "check_ampacity_tool", "check_placement", "check_via_ampacity_tool",
        "report_board_craft", "report_placement_channels")],
    *[(t, t, {"pcb": PCB}) for t in (
        "component_heights", "copper_balance_report", "dft_coverage", "plan_test_points",
        "safety_spacing_report")],
    # The same calls under the name the schema shows since #874; those above use the older one.
    *[(t + "_new_name", t, {"pcb_path": PCB}) for t in (
        "component_heights", "dft_coverage", "safety_spacing_report")],
    ("dft_coverage_max_rows", "dft_coverage", {"pcb_path": PCB, "max_rows": 3}),
    ("score_schematic_max_rows", "score_schematic", {"sch_path": SCH, "max_rows": 3}),
    # An argument that does not exist, and a file that does not.
    ("refuses_unknown_argument", "check_placement", {"pcb_path": PCB, "no_such_argument": 1}),
    ("refuses_missing_board", "check_ampacity_tool", {"pcb_path": PCB + ".missing"}),
    ("verify", "verify", {"project_path": PRO}),
    ("design_review", "design_review", {"project_path": PRO}),
]

CALLS: dict[str, list[tuple[str, str, dict]]] = {
    # A 12 V to 5 V, 2 A switcher, so also the calls that need a current.
    "buck_5v_2a": [
        ("check_ampacity_2a", "check_ampacity_tool",
         {"pcb_path": PCB, "net_currents": {"VOUT": 2.0, "VIN": 1.0}}),
        ("check_via_ampacity_gnd", "check_via_ampacity_tool",
         {"pcb_path": PCB, "net_currents": {"GND": 2.0}}),
        ("segment_currents_vout", "segment_currents_tool", {"pcb_path": PCB, "load": _BUCK_RAIL}),
        ("analyze_pdn_vout", "analyze_pdn_tool", {"pcb_path": PCB, "load": _BUCK_RAIL}),
        ("analyze_all_power_rails", "analyze_all_power_rails_tool",
         {"pcb_path": PCB, "currents": {"VOUT": _BUCK_RAIL["sinks"]}}),
        ("audit_assembly_marks", "audit_assembly_marks", {"pcb": PCB}),
        ("check_derating", "check_derating_tool", {"spec": _DIVIDER}),
        ("describe_circuit", "describe_circuit", {"spec": _DIVIDER}),
        ("select_isolation_barrier", "select_isolation_barrier", _ISOLATION),
        ("synthesize_filter", "synthesize_filter", {"request": _LOWPASS}),
        ("calculate_land_pattern", "calculate_land_pattern",
         {"package": "soic", "lead_span_mm": [5.8, 6.2], "terminal_width_mm": [0.31, 0.51],
          "terminal_length_mm": [0.4, 1.27], "pitch_mm": 1.27, "pincount": 8,
          "body_mm": [3.8, 4.0]}),
        ("list_fab_profiles", "list_fab_profiles", {}),
        ("list_design_templates", "list_design_templates", {}),
        ("bom_variants_supported", "bom_variants_supported", {}),
        *COMMON],
    # A microcontroller with boot, reset and debug pins.
    "mcu_blink_swd": [
        ("check_pinmux", "check_pinmux", {"project_path": PRO}),
        ("suggest_pin_swaps", "suggest_pin_swaps", {"project_path": PRO}),
        *COMMON],
}

# --- the digest -----------------------------------------------------------------

_KEY = re.compile(r"[a-z][a-z0-9_]*")
_WORD = re.compile(r"[a-z][a-z_ -]{0,30}")
_STATUS = {"status", "verdict", "result", "outcome", "severity", "state"}
_COUNTED = {"findings", "errors", "violations", "warnings", "mismatches", "conflicts",
            "blockers", "not_assessed", "not_checked", "undetermined", "unverified"}


def _type(value) -> str:
    if value is None:
        return "null"
    return {bool: "bool", int: "number", float: "number", str: "string", list: "list",
            dict: "object"}[type(value)]


def _walk(value, path: str, exact: str | None, fields: dict[str, set], verdicts: dict) -> None:
    """``exact`` is the path with its real keys, or None inside a list."""
    fields.setdefault(path or ".", set()).add(_type(value))
    key = path.rsplit(".", 1)[-1]
    if value is None or isinstance(value, bool) or (
            key in _STATUS and isinstance(value, str) and _WORD.fullmatch(value)):
        if exact is not None:
            verdicts[exact] = value
        else:
            word = value if isinstance(value, str) else json.dumps(value)
            tally = verdicts.setdefault(path, {})
            tally[word] = tally.get(word, 0) + 1
    elif exact is not None and key in _COUNTED and isinstance(value, list | int):
        verdicts[exact + "#"] = value if isinstance(value, int) else len(value)
    if isinstance(value, dict):
        for k, v in value.items():
            name = k if _KEY.fullmatch(k) else "*"
            _walk(v, f"{path}.{name}", None if exact is None else f"{exact}.{k}", fields, verdicts)
    elif isinstance(value, list):
        for v in value:
            _walk(v, f"{path}[]", None, fields, verdicts)


def digest(result, is_error: bool = False) -> dict:
    fields: dict[str, set] = {}
    verdicts: dict = {}
    _walk(result, "", "", fields, verdicts)
    refused = isinstance(result, dict) and result.get("ok") is False
    return {"outcome": "error" if is_error else "refused" if refused else "ok",
            "fields": {p: "|".join(sorted(t)) for p, t in sorted(fields.items())},
            "verdicts": dict(sorted(verdicts.items()))}


def _moved(old, new) -> bool:
    """A tally moved when fewer items hold a value; more of them is a longer list."""
    if isinstance(old, dict) and isinstance(new, dict):
        return any(new.get(word, 0) < n for word, n in old.items())
    return new != old


def _parent(path: str) -> str:
    return (path[:-2] if path.endswith("[]") else path.rpartition(".")[0]) or "."


def problems(want: dict[str, dict], got: dict[str, dict]) -> list[str]:
    """What a caller of the recorded calls would notice, one line each."""
    out = []
    for call, old in want.items():
        new = got.get(call)
        if new is None:
            out.append(f"{call}: not called any more")
            continue
        if new["outcome"] != old["outcome"]:
            out.append(f"{call}: was {old['outcome']}, is {new['outcome']}")
        for path, types in old["fields"].items():
            if path not in new["fields"]:
                # Named once, not again for everything that was inside it.
                if _parent(path) in new["fields"]:
                    out.append(f"{call}{path}: field gone")
            elif lost := set(types.split("|")) - {"null"} - set(new["fields"][path].split("|")):
                out.append(f"{call}{path}: was {'/'.join(sorted(lost))}, is {new['fields'][path]}")
        out += [f"{call}{path}: was {value!r}, is {new['verdicts'].get(path, 'absent')!r}"
                for path, value in old["verdicts"].items()
                if _moved(value, new["verdicts"].get(path, "absent"))]
    return out + [f"{call}: not recorded yet" for call in got.keys() - want.keys()]


# --- the replay -----------------------------------------------------------------

def _fill(value, names: dict):
    if isinstance(value, dict):
        return {k: _fill(v, names) for k, v in value.items()}
    if isinstance(value, str):
        for name, real in names.items():
            if value == name:
                return real
            if isinstance(real, str) and value.startswith(name):
                return real + value[len(name):]
    return value


def _project_names(project: Path) -> dict:
    return {name: str(next(project.glob(f"*{ext}"))) for name, ext in (
        (PCB, ".kicad_pcb"), (SCH, ".kicad_sch"), (PRO, ".kicad_pro"))}


def _files(folder: Path) -> dict[str, bytes]:
    """The project's files, without kicad-cli's own window settings."""
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*"))
            if p.is_file() and p.suffix != ".kicad_prl"}


def _environment(home: Path) -> dict[str, str]:
    """The caller's, without its SilkRein settings, supplier keys or caches, and without
    what only some machines have: KiCad's 3D models and the ``gerber`` extra."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("KICAD_MCP_", "SILKREIN_", "MOUSER_", "DIGIKEY_"))
           and "3DMOD" not in k}
    absent, models = home / "absent", home / "no_models"
    absent.mkdir(exist_ok=True)
    models.mkdir(exist_ok=True)
    (absent / "gerbonara.py").write_text('raise ImportError("hidden by the replay")\n')
    return env | {"PYTHONPATH": os.pathsep.join((str(absent), str(PKG_DIR))),
                  "KICAD_3DMODEL_DIR": str(models), "KICAD_MCP_STALENESS": "0",
                  "SILKREIN_CERN_LIB": "off", "SILKREIN_CREDENTIALS_DIR": str(home / "none"),
                  "SILKREIN_MOUSER_RATE_STATE": "off"}


async def _replay(board: str, tmp: Path) -> dict[str, dict]:
    project = tmp / board
    shutil.copytree(SEEDS / board / "project", project)
    names = _project_names(project)
    server = StdioServerParameters(command=sys.executable, args=["-m", "kicad_mcp.server"],
                                   env=_environment(tmp), cwd=str(tmp))
    out = {}
    with (tmp / f"{board}.stderr").open("w") as log:
        async with stdio_client(server, errlog=log) as (r, w), ClientSession(r, w) as session:
            await session.initialize()
            readers = {t.name for t in (await session.list_tools()).tools
                       if t.annotations and t.annotations.readOnlyHint}
            for call, tool, args in CALLS[board]:
                before = _files(project)
                got = await asyncio.wait_for(
                    session.call_tool(tool, _fill(args, names)), CALL_TIMEOUT_S)
                if tool in readers and _files(project) != before:
                    msg = f"{tool} says that it only reads, and it changed the project"
                    raise AssertionError(msg)
                texts = [c.text for c in got.content if c.type == "text"]
                try:
                    # A list comes back as one text block per item.
                    parsed = [json.loads(t) for t in texts]
                    result = parsed[0] if len(parsed) == 1 else parsed
                except ValueError:
                    result = " ".join(texts)
                out[call] = digest(result, bool(got.isError))
                if tool == "schematic_to_spec":
                    names[SPEC] = result["spec"]
    return out


def replay(board: str, tmp: Path) -> dict[str, dict]:
    """``{call: digest}`` for one board, from a server of its own."""
    try:
        return asyncio.run(_replay(board, tmp))
    except Exception as exc:
        # A client only learns that the connection closed; the server's log says why.
        log = tmp / f"{board}.stderr"
        said = log.read_text(encoding="utf-8", errors="replace")[-3000:] if log.is_file() else ""
        msg = f"the replay on {board} stopped; the server said:\n{said}"
        raise RuntimeError(msg) from exc


def golden(board: str) -> Path:
    return GOLDENS / f"{board}.json"


# --- the same calls through the ``silkrein`` command (#1188) -----------------------

COMMAND = "from kicad_mcp.command import main; main()"
COMMAND_GOLDEN = GOLDENS / "silkrein_command.json"
COMMANDS_AT_ONCE = 4


class Answer(NamedTuple):
    """What one ``silkrein TOOL ...`` gave: ``said`` is the exit code and the first word."""

    said: str
    result: object


def silkrein(words: list[str], home: Path) -> subprocess.CompletedProcess[str]:
    """The command, in a process and a folder of its own."""
    return subprocess.run([sys.executable, "-c", COMMAND, *words], cwd=home,
                          env=_environment(home) | {"TMPDIR": str(home)}, input="",
                          capture_output=True, text=True, timeout=CALL_TIMEOUT_S, check=False)


def _words(tool: str, args: dict, home: Path) -> list[str]:
    """The call as a person types it: every argument by its flag, a structure from a file."""
    words = [tool]
    for key, value in args.items():
        word = str(value)
        if isinstance(value, dict | list):
            path = home / f"{key}.json"
            path.write_text(json.dumps(value), encoding="utf-8")
            word = f"@{path}"
        words += [f"--{key}", word]
    return words


def type_call(board: str, call: str, tmp: Path, *more: str,
              spec: dict | None = None) -> subprocess.CompletedProcess[str]:
    """One recorded call as a command, on a fresh copy of the board; ``more`` are the
    command's own options."""
    home = Path(tempfile.mkdtemp(prefix=f"{board}_{call}_", dir=tmp))
    shutil.copytree(SEEDS / board / "project", home / board)
    names = _project_names(home / board) | {SPEC: spec}
    tool, args = next((t, a) for c, t, a in CALLS[board] if c == call)
    return silkrein([*_words(tool, _fill(args, names), home), *more], home)


def read_answer(done: subprocess.CompletedProcess[str]) -> Answer:
    """Reads the output the way ``docs/command_line.md`` describes it. A command that did not
    run says so on stderr and leaves stdout empty."""
    lines = done.stdout.splitlines()
    result = None
    try:
        if lines and lines[-1].startswith("full result: "):
            full = Path(lines[-1].removeprefix("full result: "))
            result = json.loads(full.read_text(encoding="utf-8"))
        elif len(lines) > 1:
            result = json.loads(lines[1])
    except (OSError, ValueError) as exc:
        msg = f"cannot read the answer: {exc}\n{done.stdout[:500]}\n{done.stderr[-2000:]}"
        raise RuntimeError(msg) from exc
    stopped = re.search(r"^(REFUSED|FAILED):", done.stderr, re.MULTILINE)
    word = lines[0].partition(":")[0] if lines else stopped[1] if stopped else "(no word)"
    return Answer(f"{done.returncode} {word}", result)


def command_replay(board: str, tmp: Path) -> dict[str, Answer]:
    """``{call: answer}`` for one board, a few commands at a time."""
    calls = [c for c, _, _ in CALLS[board] if c != "schematic_to_spec"]
    first = read_answer(type_call(board, "schematic_to_spec", tmp))
    spec = first.result["spec"]
    with ThreadPoolExecutor(COMMANDS_AT_ONCE) as pool:
        answers = pool.map(lambda c: read_answer(type_call(board, c, tmp, spec=spec)), calls)
        return {"schematic_to_spec": first} | dict(zip(calls, answers, strict=True))


def command_problems(want: dict[str, str], tools: dict[str, dict],
                     got: dict[str, Answer]) -> list[str]:
    """``want``: the recorded codes and words. ``tools``: what the MCP tools are recorded to
    answer, which is what the command hands on, compared by :func:`problems`, so figures and
    prose are not held here either; a refusal has no full result to compare."""
    out = [f"{c}: not called any more" for c in want.keys() - got.keys()]
    for call, (said, result) in got.items():
        if call not in want:
            out.append(f"{call}: not recorded yet")
        elif said != want[call]:
            out.append(f"{call}: the command ended {want[call]!r}, now {said!r}")
        if tools.get(call, {}).get("outcome") == "ok":
            # The replay above keeps a list of words as one text.
            words = isinstance(result, list) and result and all(
                isinstance(v, str) for v in result)
            now = digest(" ".join(result) if words else result)
            out += [f"{p} (the command; the tool is recorded so)"
                    for p in problems({call: tools[call]}, {call: now})]
    return out


def recorded_commands() -> dict[str, dict[str, str]]:
    return json.loads(COMMAND_GOLDEN.read_text(encoding="utf-8"))


def main() -> None:
    GOLDENS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tool_replay_") as td, ThreadPoolExecutor() as pool:
        for board, got in zip(CALLS, pool.map(lambda b: replay(b, Path(td)), CALLS), strict=True):
            path = golden(board)
            if path.is_file():
                for line in problems(json.loads(path.read_text(encoding="utf-8")), got):
                    print(f"  {board}: {line}")
            path.write_text(json.dumps(got, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"wrote {path.relative_to(PKG_DIR)}: {len(got)} calls")
        said = {}
        for board in CALLS:
            answers = command_replay(board, Path(td))
            tools = json.loads(golden(board).read_text(encoding="utf-8"))
            before = recorded_commands().get(board, {}) if COMMAND_GOLDEN.is_file() else {}
            for line in command_problems(before, tools, answers):
                print(f"  {board}: {line}")
            said[board] = {call: answer.said for call, answer in answers.items()}
        COMMAND_GOLDEN.write_text(json.dumps(said, indent=1) + "\n", encoding="utf-8")
        print(f"wrote {COMMAND_GOLDEN.relative_to(PKG_DIR)}")


if __name__ == "__main__":
    main()
