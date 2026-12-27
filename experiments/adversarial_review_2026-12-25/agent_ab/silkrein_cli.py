"""Prototype CLI over the MCP tool registry (experiment only).

  silkrein tools [WORD ...]              one line per tool (all words must match)
  silkrein help TOOL                     description and flags
  silkrein TOOL [FIRST_ARG] [--flag value ...] [--json-args '{...}']

SILKREIN_CLI_MODE=thin  prints the tool's JSON unchanged, exit 0 unless the call was refused.
SILKREIN_CLI_MODE=lean  first line is a verdict, then a short result; full JSON goes to a file;
                        exit 0 = ran, nothing found; 1 = findings; 2 = refused / crashed;
                        3 = ran but something it should judge was not assessed.
"""
import asyncio, contextlib, difflib, io, json, os, sys, tempfile
from pathlib import Path

REPO = Path(os.environ["SILKREIN_REPO"])
MODE = os.environ.get("SILKREIN_CLI_MODE", "lean")
sys.path.insert(0, str(REPO / "kicad_mcp"))


def registry():
    with contextlib.redirect_stderr(io.StringIO()):
        import kicad_mcp  # noqa: F401
        from silkrein.server import server  # noqa: F401
        from silkrein.server.mcp_app import mcp
    return mcp


def first_line(text):
    para = (text or "").strip().split("\n\n")[0]
    return " ".join(para.split())


def list_tools(mcp, words):
    for t in sorted(mcp._tool_manager.list_tools(), key=lambda t: t.name):
        line = first_line(t.description)
        if all(w.lower() in f"{t.name} {t.description}".lower() for w in words):
            print(f"{t.name:34} {line[:110]}")


def ptype(p):
    if "type" in p:
        return p["type"]
    return "|".join(x.get("type", "?") for x in p.get("anyOf", [])) or "any"


def show_help(t):
    print(first_line(t.description) if MODE == "lean" else t.description)
    req = t.parameters.get("required", [])
    print("\nflags:")
    for k, p in t.parameters.get("properties", {}).items():
        print(f"  --{k} <{ptype(p)}>" + ("  required" if k in req else f"  default {p.get('default')!r}"))
    if MODE == "lean":
        print(f"\nfull text: SILKREIN_CLI_MODE=thin silkrein help {t.name}")


def value(raw):
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def parse(t, argv):
    props = t.parameters.get("properties", {})
    order = list(t.parameters.get("required", [])) or list(props)
    args, i = {}, 0
    while i < len(argv):
        a = argv[i]
        if a.startswith("--"):
            k, eq, v = a[2:].partition("=")
            k = k.replace("-", "_")
            if k == "json_args":
                args.update(json.loads(v if eq else argv[i + 1])); i += 1 if eq else 2; continue
            if eq:
                i += 1
            elif i + 1 < len(argv) and not argv[i + 1].startswith("--"):
                v = argv[i + 1]; i += 2
            else:
                v = "true"; i += 1
            args[k] = v if props.get(k, {}).get("type") == "string" else value(v)
        else:
            if not order:
                sys.exit("too many positional arguments")
            k = order.pop(0); args[k] = a if props[k].get("type") == "string" else value(a); i += 1
    return args


DROP = {"command", "stdout", "stderr", "artifacts", "returncode", "elapsed_s", "seconds", "uuid", "uuid_path",
        "$schema", "coordinate_units", "date", "ignored_checks", "included_severities", "kicad_version", "source",
        "graphic_shorts", "track_shorts", "chain_shorts", "duplicate_violations", "omitted", "sheet_path"}


def lean(x, depth=0, rows=5):
    if isinstance(x, dict):
        out = {k: lean(v, depth + 1, rows) for k, v in x.items() if k not in DROP}
        return {k: v for k, v in out.items() if v not in (None, [], {}, "")}
    if isinstance(x, list):
        cut = [lean(v, depth + 1, rows) for v in x[:rows]]
        return cut + [f"... {len(x) - rows} more"] if len(x) > rows else cut
    if isinstance(x, float):
        return float(f"{x:.5g}")
    if isinstance(x, str) and len(x) > 400:
        return x[:400] + "..."
    return x


def verdict(name, r):
    """(word, why, exit code)"""
    if not isinstance(r, dict):
        return "done", "", 0
    if "_refused" in r or r.get("ok") is False and (r.get("error") or r.get("reason")):
        why = r.get("reason") or r.get("_refused") or r.get("error")
        return "refused", str(why)[:500], 2
    if name == "verify":
        bits, bad, gap = [], False, []
        ec, dr = r.get("erc_completeness") or {}, r.get("drc") or {}
        if ec.get("errors") is None:
            gap.append("ERC (" + str(ec.get("skipped") or "no report: the schematic did not load") + ")")
        else:
            bits.append(f"ERC {ec['errors']} errors"); bad |= ec["errors"] > 0
        c = (dr.get("report") or {}).get("counts")
        if not c:
            gap.append("DRC (" + str(dr.get("skipped") or dr.get("reason") or "no report: the board did not load") + ")")
        else:
            n = {k: (v.get("total", 0) if isinstance(v, dict) else v) for k, v in c.items()}
            bits.append("DRC " + ", ".join(f"{v} {k}" for k, v in n.items())); bad |= any(n.values())
        for b in ("bring_up", "legibility"):
            s = (r.get(b) or {}).get("status")
            if s == "findings":
                bits.append(f"{b} findings"); bad = True
            elif s != "no_findings":
                gap.append(b)
        why = "; ".join(bits) + (f"; NOT ASSESSED: {', '.join(gap)}" if gap else "")
        return ("findings", why, 1) if bad else ("incomplete", why, 3) if gap else ("clean", why, 0)
    if name == "design_review":
        v = r.get("verdict")
        why = f"findings in {', '.join(r.get('with_findings') or ['none'])}; "
        if r.get("failed"):
            why += f"COULD NOT RUN: {', '.join(r['failed'])}; "
        why += f"{len(r.get('passed') or [])} passed, {len(r.get('not_assessed') or {})} not assessed"
        return v, why, {"findings": 1, "pass": 0}.get(v, 3)
    if r.get("ok") is False:
        return "findings", "the tool reports ok: false", 1
    return "ran", "read the figures below: the tool gives no verdict of its own", 0


def main():
    argv = sys.argv[1:]
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.split("SILKREIN_CLI_MODE")[0].strip()); return 0
    mcp = registry()
    if argv[0] == "tools":
        list_tools(mcp, argv[1:]); return 0
    helping = argv[0] == "help"
    name = argv[1] if helping else argv[0]
    t = mcp._tool_manager.get_tool(name)
    if t is None:
        names = [x.name for x in mcp._tool_manager.list_tools()]
        near = difflib.get_close_matches(name, names, 4, 0.5)
        print(f"no tool {name!r}. Close: {', '.join(near) or 'none'}. List: silkrein tools", file=sys.stderr); return 2
    if helping or argv[1:] in (["--help"], ["-h"]):
        show_help(t); return 0
    args = parse(t, argv[1:])
    try:
        r = asyncio.run(mcp.call_tool(name, args))
        c = r[0] if isinstance(r, tuple) else r
        txt = "".join(getattr(x, "text", "") for x in c)
        try:
            out = json.loads(txt)
        except ValueError:
            out = {"text": txt}
    except Exception as exc:  # noqa: BLE001
        out = {"_refused": str(exc)}
    if MODE == "thin":
        print(json.dumps(out)); return 2 if isinstance(out, dict) and ("_refused" in out or "error_type" in out) else 0
    word, why, code = verdict(name, out)
    print(f"{word.upper()}: {why}" if why else word.upper())
    if code != 2:
        f = Path(tempfile.gettempdir()) / f"silkrein-{name}-{os.getpid()}.json"
        f.write_text(json.dumps(out, indent=1))
        print(json.dumps(lean(out), ensure_ascii=False, separators=(",", ":")))
        print(f"full: {f}")
    return code


sys.exit(main())
