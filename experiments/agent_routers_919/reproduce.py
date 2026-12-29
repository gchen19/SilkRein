"""Route the boards of the 2026-12-26 router comparison (#919) again and compare.

Run it from the root of the checkout, after setup_routers.sh:

    kicad_mcp/.venv/bin/python experiments/agent_routers_919/reproduce.py                       # everything, 8 to 9 hours
    kicad_mcp/.venv/bin/python experiments/agent_routers_919/reproduce.py rs485_node            # one board
    kicad_mcp/.venv/bin/python experiments/agent_routers_919/reproduce.py rs485_node -e trouting krt

It routes one setup at a time and prints what KiCad finds next to the
recorded result (design/router_bench/2026-12-26-919-krt-025-and-agent-routers.md).
Boards: runs/work/<board>/pre.kicad_pcb (no tracks) and <engine>.rep0.kicad_pcb (routed).
route_made.sh routes the same boards with the agent-written routers.
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path.cwd()
KRT = Path.home() / ".local/opt/krt-0.25.0"      # where setup_routers.sh put it
SPECS = REPO / "experiments/authoring_ab_1792/specs"

# setup in the record: name of the engine in router_bench.py
SETUPS = {
    "trouting": "tool:trouting",
    "krt": "tool:krt",
    "krt_guarded": "tool:krt_guarded",
    "freerouting_alone": "fr",
    "gridless": "tool:gridless",
    "freerouting": "tool:freerouting",       # the default: Freerouting, then KRT
    "trouting_then_krt": "tool:trouting_then_krt",
    "trouting_then_fr": "tool:trouting_then_fr",
    "krt_then_fr": "tool:krt_then_fr",
    "krt_then_trouting": "tool:krt_then_trouting",
    "fr_then_trouting": "tool:fr_then_trouting",
    "gridless_then_fr": "tool:gridless_then_fr",
    "gridless_then_trouting": "tool:gridless_then_trouting",
}

# Seconds a setup may take: 900, but for these.
BUDGET = {
    "rp2040_min": {"trouting": 1800, "trouting_then_krt": 2400, "trouting_then_fr": 2400,
                   "krt_then_fr": 1200, "fr_then_trouting": 1200, "krt_then_trouting": 1200,
                   "gridless_then_fr": 1200, "gridless_then_trouting": 1200},
    "bga100_stm32f103": {"trouting_then_krt": 1500, "krt_then_fr": 1200},
    "bga216_stm32f429_sdram": {"trouting_then_krt": 2400, "krt_then_fr": 1200,
                               "krt_then_trouting": 1200},
}

# The recorded results: open connections, new errors, vias, mm of track. None: no board in time.
PAGE = {
    "rs485_node": {
        "trouting": (1, 0, 120, 1335),
        "krt": (0, 0, 117, 1492),
        "krt_guarded": (0, 0, 133, 1469),
        "freerouting_alone": (0, 0, 75, 1486),
        "gridless": (0, 2, 67, 1531),
        "freerouting": (0, 0, 72, 1493),
        "trouting_then_krt": (0, 0, 122, 1301),
        "trouting_then_fr": (0, 0, 122, 1301),
        "krt_then_fr": (0, 0, 117, 1492),
        "krt_then_trouting": (0, 0, 117, 1492),
        "fr_then_trouting": (0, 0, 72, 1493),
        "gridless_then_fr": (0, 63, 95, 1654),
        "gridless_then_trouting": (0, 3, 98, 1448),
    },
    "rp2040_min": {
        "trouting": (4, 0, 245, 2329),
        "krt": (31, 0, 98, 1336),
        "krt_guarded": (29, 0, 108, 1331),
        "freerouting_alone": (14, 0, 139, 2158),
        "gridless": (10, 206, 163, 3054),
        "freerouting": (12, 0, 137, 2125),
        "trouting_then_krt": (2, 0, 251, 2339),
        "trouting_then_fr": (2, 0, 254, 2383),
        "krt_then_fr": (31, 0, 99, 1337),
        "krt_then_trouting": (32, 0, 100, 1293),
        "fr_then_trouting": (9, 0, 164, 2475),
        "gridless_then_fr": (28, 35, 110, 1862),
        "gridless_then_trouting": (None, None, None, None),
    },
    "bga100_stm32f103": {
        "trouting": (12, 0, 73, 666),
        "krt": (1, 0, 89, 1276),
        "krt_guarded": (1, 0, 96, 1377),
        "freerouting_alone": (17, 0, 58, 756),
        "gridless": (2, 236, 129, 1201),
        "freerouting": (3, 0, 84, 1056),
        "trouting_then_krt": (8, 0, 81, 826),
        "trouting_then_fr": (8, 0, 79, 819),
        "krt_then_fr": (1, 0, 89, 1290),
        "krt_then_trouting": (0, 0, 90, 1333),
        "fr_then_trouting": (3, 0, 84, 1062),
        "gridless_then_fr": (3, 13, 85, 1083),
        "gridless_then_trouting": (12, 1, 76, 685),
    },
    "bga216_stm32f429_sdram": {
        "krt": (4, 0, 154, 2307),
        "krt_guarded": (7, 0, 148, 2055),
        "freerouting": (45, 0, 111, 1090),
        "trouting_then_krt": (21, 0, 175, 1482),
        "krt_then_fr": (4, 0, 154, 2321),
        "krt_then_trouting": (4, 0, 154, 2307),
    },
}


def bench(argv: list[str]) -> int:
    """SilkRein's own router benchmark, with the two boards it does not list by itself."""
    sys.path[:0] = [str(REPO / "kicad_mcp"), str(REPO / "kicad_mcp/scripts")]
    import router_bench
    for board in ("rs485_node", "rp2040_min"):
        router_bench.SPEC_BOARDS[board] = SPECS / f"{board}.spec.json"
    return router_bench.main(argv)


def route(board: str, setup: str, out: Path) -> dict:
    rows = out / "rows" / f"{board}.{setup}.jsonl"
    rows.parent.mkdir(parents=True, exist_ok=True)
    rows.unlink(missing_ok=True)
    budget = BUDGET.get(board, {}).get(setup, 900)
    argv = ["run", board, "--engines", SETUPS[setup], "--reuse-pre", "--timeout", str(budget),
            "--out", str(rows), "--work", str(out / "work")]
    # Freerouting may otherwise stop early at a pass number learned from an earlier run
    env = os.environ | {"SILKREIN_FR_PASS_CAPS": "off", "KICAD_ROUTING_TOOLS_DIR": str(KRT)}
    with rows.with_suffix(".log").open("w") as log:
        code = subprocess.run([sys.executable, __file__, "--bench", *argv], env=env,
                              stdout=log, stderr=subprocess.STDOUT, check=False).returncode
    done = [json.loads(x) for x in rows.read_text().splitlines()] if rows.exists() else []
    done = [r for r in done if r.get("engine")]
    return done[-1] if done else {"reason": f"stopped with code {code}, see {log.name}"}


def main() -> int:
    if sys.argv[1:2] == ["--bench"]:
        return bench(sys.argv[2:])
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("boards", nargs="*", metavar="board", help=", ".join(PAGE))
    p.add_argument("-e", "--engine", nargs="+", choices=SETUPS, help="default: every setup recorded for the board")
    p.add_argument("--out", type=Path, default=Path("runs"))
    a = p.parse_args()
    if unknown := set(a.boards) - set(PAGE):
        p.error(f"unknown board {', '.join(sorted(unknown))}; choose from {', '.join(PAGE)}")
    if not (REPO / "kicad_mcp/scripts/router_bench.py").exists():
        p.error("run this from the root of the SilkRein checkout")

    def cell(r) -> str:
        if r is None:
            return "not run"
        return ("{:>4} open {:>4} err {:>4} vias {:>5} mm".format(*r) if r[0] is not None
                else "no board")
    for board in a.boards or PAGE:
        for setup in a.engine or PAGE[board]:
            r = route(board, setup, a.out.resolve())
            mm = r.get("track_mm")
            now = [r.get("unconnected"), r.get("net_new_errors"), r.get("vias"),
                   None if mm is None else round(mm)]
            was = PAGE[board].get(setup)
            print(f"{board:24}{setup:23} now {cell(now):38} then {cell(was)}"
                  + (f"   {r.get('error') or r.get('reason') or 'see the log in ' + str(a.out / 'rows')}" if now[0] is None else ""), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
