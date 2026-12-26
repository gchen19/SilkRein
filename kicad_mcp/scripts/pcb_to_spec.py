#!/usr/bin/env python3
"""CLI for the ``.kicad_pcb -> sch_gd spec`` extractor (epic SR-188 / SR-190).

Three subcommands:

  extract  <board.kicad_pcb> [-o spec.json]
      Parse one board and print / write its sch_gd spec.

  validate <board.kicad_pcb | spec.json> [--timeout S] [--render DIR]
      Run the full sch_gd path on ONE spec: run_on_spec -> emit ->
      kicad-cli sch erc + netlist compare -> diagnose -> (optional) render.
      Prints a one-line scorecard.

  corpus   [--validate] [--timeout S]
      (Re)generate the held-out corpus under tests/datasets/held_out/ from the
      six KRT bench boards (one subdir each: spec.json + provenance.json), and
      optionally validate every board, writing a SCORECARD.md.

Run with the kicad_mcp venv: ``.venv/bin/python scripts/pcb_to_spec.py ...``

The held-out fixtures are a TEST SET — never tune a lever or record a golden
against them (see tests/datasets/held_out/README.md).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

# repo root = kicad_mcp/ (holds this scripts/ dir one down) -> parents[1]
_KM_ROOT = Path(__file__).resolve().parents[1]          # .../kicad_mcp (outer)
_REPO_ROOT = _KM_ROOT.parent                            # worktree root
if str(_KM_ROOT) not in sys.path:
    sys.path.insert(0, str(_KM_ROOT))

from kicad_mcp.authoring.sch_gd.pcb_to_spec import extract_spec, extraction_stats  # noqa: E402

_KRT = _REPO_ROOT / "references" / "KiCadRoutingTools"

# name -> (relative source path under references/KiCadRoutingTools). These six
# are the KRT bench corpus (fork gchen19/KiCadRoutingTools-silkroute, 
# branch silkroute; upstream drandyhaas/KiCadRoutingTools).
BOARDS: dict[str, str] = {
    "bq25622_planes": "bench/boards/bq25622_planes.kicad_pcb",
    "esp_prog": "bench/boards/esp_prog.kicad_pcb",
    "sonde_u": "bench/boards/sonde_u.kicad_pcb",
    "interf_u": "bench/boards/interf_u.kicad_pcb",
    "tigard": "bench/boards/tigard.kicad_pcb",
    "kit": "kicad_files/kit-dev-coldfire-xilinx_5213.kicad_pcb",
}

HELD_OUT = _KM_ROOT / "tests" / "datasets" / "held_out"


# --- validation -------------------------------------------------------------


def _erc_counts(sch_path: Path, td: Path, timeout: int) -> tuple[int, int]:
    from kicad_mcp.authoring.sch_gd.verification.netlist import KICAD_CLI
    rep = td / "erc.json"
    subprocess.run([KICAD_CLI, "sch", "erc", "--format", "json",
                    "-o", str(rep), str(sch_path)],
                   capture_output=True, text=True, timeout=timeout)
    if not rep.exists():
        return -1, -1
    data = json.loads(rep.read_text())
    errs = warns = 0
    for sh in data.get("sheets", []):
        for v in sh.get("violations", []):
            sev = v.get("severity")
            if sev == "error":
                errs += 1
            elif sev == "warning":
                warns += 1
    return errs, warns


def validate_spec(name: str, spec: dict, *, timeout: int = 600,
                  render_dir: Path | None = None, entry: str = "single") -> dict:
    """Full sch_gd path on one spec. Returns a scorecard dict; never raises
    (a crash/timeout is captured as ``ok=False`` + ``error``).

    ``entry`` selects the emit path: ``"single"`` = one deterministic
    ``_run_once`` pass (the production base emit — used for tractability, since
    at real scale the auto-select sweep is the bottleneck), or ``"auto"`` =
    ``run_on_spec`` (the production auto lever-selection sweep)."""
    import time
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec, _run_once
    from kicad_mcp.authoring.sch_gd.verification.netlist import (
        emit_bundle, spec_netlist, emitted_netlist_kicadcli, compare)
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose

    card: dict = {"board": name, **extraction_stats(spec), "ok": False,
                  "entry": entry}
    t0 = time.time()
    try:
        run = run_on_spec(spec) if entry == "auto" else _run_once(spec)
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            sch = emit_bundle(run, td, name)
            card["built"] = True
            errs, warns = _erc_counts(sch, td, timeout)
            card["erc_errors"] = errs
            card["erc_warnings"] = warns
            nl, _ = emitted_netlist_kicadcli(run, td, name + "_nl")
            ok, diff = compare(nl, spec_netlist(spec))
            card["netlist_ok"] = ok
            if not ok:
                card["netlist_diff"] = {
                    "spec_partition": diff.get("spec_partition_size"),
                    "emit_partition": diff.get("emit_partition_size"),
                    "spec_only": len(diff.get("spec_only", [])),
                    "emit_only": len(diff.get("emit_only", [])),
                }
            circuit = parse_spec(spec, strict=False)
            diag = diagnose(sch, circuit)
            card["diag_lex"] = diag["lex"]
            kinds: dict[str, int] = {}
            for v in diag["violations"]:
                k = f"{v['tier']}:{v['kind']}"
                kinds[k] = kinds.get(k, 0) + 1
            card["defect_kinds"] = dict(sorted(kinds.items(),
                                               key=lambda kv: -kv[1]))
            if render_dir is not None:
                from kicad_mcp.rendering import render_schematic
                render_dir.mkdir(parents=True, exist_ok=True)
                png = render_dir / f"{name}.png"
                # persist the sch next to the render for eyeballing
                (render_dir / f"{name}.kicad_sch").write_text(sch.read_text())
                r = render_schematic(sch, png, dpi=120)
                card["render_ok"] = bool(r.get("ok"))
                card["render_png"] = str(png)
            card["ok"] = (errs == 0 and ok)
    except Exception as e:  # crash / timeout / hang-kill IS the finding
        card["error"] = f"{type(e).__name__}: {e}"
    card["seconds"] = round(time.time() - t0, 1)
    return card


# --- provenance / corpus ----------------------------------------------------


def _provenance(name: str, rel_src: str, spec: dict) -> dict:
    st = extraction_stats(spec)
    return {
        "board": name,
        "source_path": f"references/KiCadRoutingTools/{rel_src}",
        "origin": {
            "corpus": "KiCadRoutingTools bench corpus",
            "fork": "gchen19/KiCadRoutingTools-silkroute (branch silkroute)",
            "upstream": "drandyhaas/KiCadRoutingTools",
        },
        "parts": st["parts"],
        "nets": st["nets"],
        "pinfunction_pins": st["pinfunction_pins"],
        "custom_symbols": st["custom_symbols"],
        "layers": st["layers"],
        "fidelity": st["fidelity"],
        "extractor": "kicad_mcp.authoring.sch_gd.pcb_to_spec.extract_spec",
        "extracted": date.today().isoformat(),
        "note": ("HELD-OUT TEST SET. Never tune a lever or record a golden "
                 "against this fixture (see held_out/README.md)."),
    }


def _validate_in_subprocess(name: str, spec_path: Path, *, timeout: int,
                            render: bool, entry: str) -> dict:
    """Run ``validate`` in a fresh interpreter so a hang/OOM/crash on ONE board
    (the whole point of the scale test) is caught as a data point, not a kill of
    the corpus run. The child prints its scorecard JSON on the last line."""
    cmd = [sys.executable, str(Path(__file__).resolve()), "validate",
           str(spec_path), "--timeout", str(timeout), "--entry", entry]
    if render:
        cmd += ["--render", str(spec_path.parent / "render")]
    # wall clock: give the child the emit timeout + slack for erc/netlist/render
    wall = timeout + 180
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=wall)
    except subprocess.TimeoutExpired:
        return {"board": name, "ok": False, "built": False,
                "error": f"WALL-TIMEOUT >{wall}s (emit did not finish)",
                "seconds": wall}
    for line in (p.stdout or "").splitlines():
        if line.startswith(_SCORECARD_SENTINEL):
            try:
                card = json.loads(line[len(_SCORECARD_SENTINEL):])
                card["board"] = name  # child sees the spec.json stem ("spec")
                return card
            except json.JSONDecodeError:
                break
    tail = (p.stderr or p.stdout or "")[-300:]
    return {"board": name, "ok": False, "built": False,
            "error": f"CHILD-FAILED rc={p.returncode}: {tail}"}


_SCORECARD_SENTINEL = "SCORECARD_JSON:"


def cmd_corpus(args: argparse.Namespace) -> int:
    HELD_OUT.mkdir(parents=True, exist_ok=True)
    cards: list[dict] = []
    for name, rel in BOARDS.items():
        src = _KRT / rel
        if not src.exists():
            print(f"  SKIP {name}: {src} missing (submodule not init'd?)")
            continue
        spec = extract_spec(src)
        d = HELD_OUT / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "spec.json").write_text(json.dumps(spec, indent=2) + "\n")
        (d / "provenance.json").write_text(
            json.dumps(_provenance(name, rel, spec), indent=2) + "\n")
        st = extraction_stats(spec)
        print(f"  wrote {name:16s} {st}", flush=True)
        if args.validate:
            card = _validate_in_subprocess(name, HELD_OUT / name / "spec.json",
                                           timeout=args.timeout,
                                           render=args.render, entry=args.entry)
            cards.append(card)
            print(f"    -> built={card.get('built')} erc={card.get('erc_errors')}"
                  f" netlist_ok={card.get('netlist_ok')} lex={card.get('diag_lex')}"
                  f" {card.get('error','')} ({card.get('seconds')}s)", flush=True)
    if cards:
        _write_scorecard(cards)
    return 0


def _write_scorecard(cards: list[dict]) -> None:
    lines = [
        "# Held-out corpus validation scorecard",
        "",
        f"Generated {date.today().isoformat()} by `scripts/pcb_to_spec.py corpus --validate`.",
        "First-ever scale test of the sch_gd motif-solver on real, unseen boards.",
        "",
        "| board | parts | nets | fidelity | built | ERC err | netlist_ok | diag lex | top defects | secs |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for c in cards:
        top = "; ".join(f"{k} x{v}" for k, v in
                        list((c.get("defect_kinds") or {}).items())[:3]) or "-"
        err = c.get("error", "")
        built = "yes" if c.get("built") else f"**NO** {err}"[:40]
        lines.append(
            f"| {c['board']} | {c.get('parts')} | {c.get('nets')} | "
            f"{c.get('fidelity')} | {built} | {c.get('erc_errors','-')} | "
            f"{c.get('netlist_ok','-')} | {c.get('diag_lex','-')} | {top} | "
            f"{c.get('seconds','-')} |")
    (HELD_OUT / "SCORECARD.md").write_text("\n".join(lines) + "\n")
    print(f"\nwrote {HELD_OUT/'SCORECARD.md'}")


# --- single-board subcommands ----------------------------------------------


def _load_spec_arg(path: Path) -> dict:
    if path.suffix == ".json":
        return json.loads(path.read_text())
    return extract_spec(path)


def cmd_extract(args: argparse.Namespace) -> int:
    spec = extract_spec(args.board)
    text = json.dumps(spec, indent=2) + "\n"
    if args.out:
        Path(args.out).write_text(text)
        print(f"wrote {args.out}: {extraction_stats(spec)}")
    else:
        sys.stdout.write(text)
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    p = Path(args.target)
    spec = _load_spec_arg(p)
    name = p.stem
    card = validate_spec(name, spec, timeout=args.timeout,
                         render_dir=Path(args.render) if args.render else None,
                         entry=args.entry)
    print(_SCORECARD_SENTINEL + json.dumps(card))
    print(json.dumps(card, indent=2))
    return 0 if card.get("ok") else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("extract", help="board -> spec.json")
    e.add_argument("board")
    e.add_argument("-o", "--out")
    e.set_defaults(func=cmd_extract)

    v = sub.add_parser("validate", help="run the sch_gd path on one spec/board")
    v.add_argument("target", help="a .kicad_pcb or a spec .json")
    v.add_argument("--timeout", type=int, default=600)
    v.add_argument("--render", help="dir to write a render PNG into")
    v.add_argument("--entry", choices=["single", "auto"], default="single",
                   help="single = one _run_once pass (default); auto = run_on_spec sweep")
    v.set_defaults(func=cmd_validate)

    c = sub.add_parser("corpus", help="(re)generate + optionally validate held_out/")
    c.add_argument("--validate", action="store_true")
    c.add_argument("--render", action="store_true")
    c.add_argument("--timeout", type=int, default=600)
    c.add_argument("--entry", choices=["single", "auto"], default="single")
    c.set_defaults(func=cmd_corpus)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
