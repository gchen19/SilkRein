"""SR-1798 — route a board with kicad_mcp's autoroute, one Freerouting user at a time.

usage: route_serial.py <in.kicad_pcb> <out.kicad_pcb> [engine=best] [--max-wait-s N|none]
                       [--rules-from PATH] [--allow-builtin-rules]

Takes an exclusive flock (shared by every SR-1798 arm) and, inside it, WAITS until no
OTHER session's Freerouting is running (concurrent FR users confound verdicts —
see the no-concurrent-freerouting note). Writes <out>.route.json with the result.

SR-1971 — what counts as "another Freerouting". This script used to carry its own
answer: `pgrep -af java`, kept when the line contained "freerouting" and not this
pid as a substring. That matches a COMMAND LINE, not a router, and it never
excluded the caller's own launch shell. Round 4 of SR-1792 launched a route as

    FREEROUTING_JAVA=/home/user/.local/opt/jdk25/bin/java … route_serial.py …

so the wrapper saw its own parent shell as a running router and waited for it to
exit, while that shell waited for the wrapper — holding the box-wide lock, so every
other arm queued behind it (~25 min, ended by hand). The predicate is now the one
the benches already share, `kicad_mcp.autorouter.freerouting.freerouting_busy`
(SR-1454): a JVM actually running `-jar …freerouting….jar`, or a KiCadRoutingTools
`bench/run_fr.py` run, never this process or any of its ancestors.

The policy: a foreign Freerouting makes this script wait (poll every `POLL_S`), it
does not refuse. Each minute of waiting names what it is waiting on, on stderr, so
a queue that stands still says why.

SR-1993 — THE WAIT HAS A CEILING (contract change). It used to have none, and the
wait happens while this script holds the lock every arm queues on, so one hung
foreign JVM — or one false positive in the predicate — stopped the whole queue
until somebody noticed. After `--max-wait-s` seconds of waiting (default
`DEFAULT_MAX_WAIT_S` = 3600; env `ROUTE_SERIAL_MAX_WAIT_S`; the flag wins) the
script gives up WITHOUT routing:

  * exit status `EXIT_WAIT_CEILING` (3), where a completed route attempt is 0;
  * stderr names every process it was still waiting on;
  * `<out>.route.json` is still written — `{"ok": false, "error":
    "foreign_freerouting_wait_ceiling", "reason": …, "_blocking": [...],
    "_waited_for_foreign_fr_s": …, "_max_wait_s": …}` — so an evaluator reads a
    recorded failure instead of finding no file (or a stale one from an earlier
    pass, which this overwrites). `<out>.kicad_pcb` is not created or touched.

Why 3600 s: the longest any single route here may hold Freerouting is this
script's own `timeout_s=1200`, after which its launcher kills the JVM, so a job
still there much past 1200 s is hung, not slow. The ceiling counts TOTAL waiting,
though, and a foreign bench that routes boards back to back looks like one long
job at a 15 s poll; 3600 s lets three worst-case routes go by before calling it.
`--max-wait-s none` (also `inf`, `off`) restores the old unbounded wait;
`--max-wait-s 0` refuses at once if the box is busy.

SR-2386 — A BOARD WITH NO PROJECT IS REFUSED. `autoroute` refuses an input board with
no same-stem `.kicad_pro` (it would route and grade under KiCad's built-in rules —
round 7 of SR-1792 shipped two such boards). A renamed copy (`in.kicad_pcb`) needs
`--rules-from <the original board / .kicad_pro / project dir>`; `--allow-builtin-rules`
is the explicit opt-out. The refusal lands in `<out>.route.json` as `ok: false`,
`error: "detached_board"`.
"""
import fcntl, json, os, shutil, sys, time

# SR-2971: Freerouting's pass-cap memo is box-wide history keyed on the DSN — a board
# routed before runs capped and leaves its finish more time. Comparisons pin it off.
os.environ["SILKROUTE_FR_PASS_CAPS"] = "off"

LOCK = "/tmp/scratch"
POLL_S = 15
#: SR-1993 — see the module docstring for why this number.
DEFAULT_MAX_WAIT_S = 3600
MAX_WAIT_ENV = "ROUTE_SERIAL_MAX_WAIT_S"
EXIT_WAIT_CEILING = 3
_NO_LIMIT = ("none", "inf", "off")


class ForeignFreeroutingTimeout(RuntimeError):
    """The wait hit its ceiling; `.blocking` is what was still running."""

    def __init__(self, waited, max_wait_s, blocking):
        self.waited, self.max_wait_s, self.blocking = waited, max_wait_s, list(blocking)
        super().__init__(
            f"gave up after waiting {waited} s (ceiling {max_wait_s:g} s) on "
            f"{len(self.blocking)} foreign Freerouting job(s): "
            + " | ".join(b[:200] for b in self.blocking))


def parse_max_wait(text):
    """Seconds as a float >= 0, or None for "no limit" (`none` / `inf` / `off`)."""
    t = str(text).strip().lower()
    if t in _NO_LIMIT:
        return None
    try:
        v = float(t)
    except ValueError:
        v = -1.0
    if not 0 <= v < float("inf"):      # also rejects nan
        raise ValueError(f"max wait must be seconds >= 0 or one of {_NO_LIMIT}, got {text!r}")
    return v


def resolve_max_wait(cli_value=None):
    """`--max-wait-s` if given, else `$ROUTE_SERIAL_MAX_WAIT_S`, else the default."""
    if cli_value is not None:
        return parse_max_wait(cli_value)
    env = os.environ.get(MAX_WAIT_ENV, "").strip()
    return parse_max_wait(env) if env else float(DEFAULT_MAX_WAIT_S)


def foreign_fr():
    """`pgrep -a` lines of real Freerouting jobs that are not this process tree."""
    from kicad_mcp.autorouter.freerouting import freerouting_busy
    return freerouting_busy().splitlines()


def wait_for_foreign_fr(max_wait_s=DEFAULT_MAX_WAIT_S):
    """Block while another Freerouting runs; return the seconds waited.

    Raises `ForeignFreeroutingTimeout` once `max_wait_s` seconds have been waited
    and a foreign job is still there (SR-1993). `None` waits for ever.
    """
    waited = 0
    while busy := foreign_fr():
        if max_wait_s is not None and waited >= max_wait_s:
            raise ForeignFreeroutingTimeout(waited, max_wait_s, busy)
        if waited % 60 == 0:
            print(f"route_serial: waiting on {len(busy)} foreign Freerouting job(s), "
                  f"{waited} s so far:\n  " + "\n  ".join(b[:200] for b in busy),
                  file=sys.stderr, flush=True)
        time.sleep(POLL_S)
        waited += POLL_S
    return waited


def _args(argv):
    """`<in> <out> [engine]` plus optional `--max-wait-s V` / `--max-wait-s=V`,
    `--rules-from PATH` and `--allow-builtin-rules` (SR-2386, returned as a dict)."""
    pos, max_wait, it = [], None, iter(argv[1:])
    rules = {"rules_from": None, "allow_builtin_rules": False}
    for a in it:
        if a == "--allow-builtin-rules":
            rules["allow_builtin_rules"] = True
        elif a == "--rules-from" or a.startswith("--rules-from="):
            v = a.split("=", 1)[1] if "=" in a else next(it, None)
            if not v:
                raise SystemExit("route_serial: --rules-from needs a path")
            rules["rules_from"] = os.path.abspath(v)
        elif a == "--max-wait-s":
            max_wait = next(it, None)
            if max_wait is None:
                raise SystemExit("route_serial: --max-wait-s needs a value")
        elif a.startswith("--max-wait-s="):
            max_wait = a.split("=", 1)[1]
        else:
            pos.append(a)
    if not 2 <= len(pos) <= 3:
        raise SystemExit("usage: route_serial.py <in.kicad_pcb> <out.kicad_pcb> "
                         "[engine=best] [--max-wait-s N|none] [--rules-from PATH] "
                         "[--allow-builtin-rules]")
    try:
        limit = resolve_max_wait(max_wait)
    except ValueError as exc:
        raise SystemExit(f"route_serial: {exc}")
    return (os.path.abspath(pos[0]), os.path.abspath(pos[1]),
            (pos[2] if len(pos) > 2 else "best"), limit, rules)


def main(argv):
    src, dst, engine, max_wait_s, rules = _args(argv)
    os.makedirs(os.path.dirname(LOCK), exist_ok=True)
    status = 0
    with open(LOCK, "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            waited = wait_for_foreign_fr(max_wait_s)
        except ForeignFreeroutingTimeout as exc:
            # SR-1993: nothing was routed and <out>.kicad_pcb is left alone. The
            # record below is what the evaluator reads; the lock goes back to
            # the queue as soon as this block ends.
            print("route_serial: " + str(exc).split(": ", 1)[0] + ":\n  "
                  + "\n  ".join(b[:200] for b in exc.blocking)
                  + f"\n  not routed. Raise --max-wait-s / ${MAX_WAIT_ENV} (or pass "
                  "`none`) once you know that job is real.", file=sys.stderr, flush=True)
            r = {"ok": False, "error": "foreign_freerouting_wait_ceiling",
                 "reason": f"route_serial {exc}", "engine": engine, "engine_chosen": None,
                 "_blocking": exc.blocking, "_max_wait_s": exc.max_wait_s,
                 "_wall_s": 0.0, "_waited_for_foreign_fr_s": exc.waited}
            status = EXIT_WAIT_CEILING
        else:
            if src != dst:
                shutil.copy(src, dst)
                for ext in (".kicad_pro", ".kicad_dru"):
                    s2 = src[: -len(".kicad_pcb")] + ext
                    if os.path.exists(s2):
                        shutil.copy(s2, dst[: -len(".kicad_pcb")] + ext)
            from kicad_mcp.tools import routing
            t = time.time()
            r = routing.autoroute(dst, out_pcb=dst, engine=engine, timeout_s=1200, **rules)
            if r.get("error") == "detached_board":
                print(f"route_serial: REFUSED, not routed — {r.get('reason')}",
                      file=sys.stderr, flush=True)
            r["_wall_s"] = round(time.time() - t, 1); r["_waited_for_foreign_fr_s"] = waited
    json.dump(r, open(dst + ".route.json", "w"), indent=1, default=str)
    print(json.dumps({k: r.get(k) for k in ("ok", "engine_chosen", "drc_clean", "unconnected_after",
                                             "drc_errors_by_type", "_wall_s")}, default=str))
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv))
