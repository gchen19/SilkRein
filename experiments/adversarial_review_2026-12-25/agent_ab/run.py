"""Agent A/B: MCP vs CLI. usage: run.py OUT MODEL REPS PAR [tasks,comma] [arms,comma]     PAID MODEL RUNS

Needs root (a private /tmp per run), `fixtures.py REPO fx` and `traps.py REPO fx` run first, and in the
environment SILKREIN_REPO (the checkout), AB_WORK (a scratch
folder) and AB_CLI (a folder with thin/silkrein and lean/silkrein: wrappers that set SILKREIN_CLI_MODE and
run silkrein_cli.py). The KiCad bind mount below fits a KiCad unpacked in /opt/kicad10; drop it for another."""
import json, os, uuid, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
here = Path(__file__).resolve().parent; repo = os.environ["SILKREIN_REPO"]
out, model, reps, par = Path(sys.argv[1]).resolve(), sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
TASKS = {
 "review": "The KiCad project in ./project is a USB-C to UART adapter about to be ordered from JLCPCB as a 2-layer board. Review it before we order. End with a numbered list titled DEFECTS holding only the problems that must be fixed before ordering, each with the exact part, pin, net or location and why. Do not change any file.",
 "measure": "For the KiCad board in ./project give four numbers. A: total routed track length of net FB, in mm. B: the narrowest track width on net VOUT, in mm. C: how many vias are on net GND. D: the DC voltage drop on net VIN from J1 pad 1 to the VIN pins of U1 when U1 draws 1 A there, in mV, outer copper 35 um. End with four lines, 'A = ...' to 'D = ...'. Do not change any file.",
 "edit": "Edit the KiCad schematic in ./project in place. 1) Add a 10uF capacitor C4 (symbol Device:C, footprint Capacitor_SMD:C_0805_2012Metric) between nets VCC and GND. 2) Rename net TIMING to RC_TIMING. Every other connection must stay as it is and ERC must have no errors. The board file does not need to follow. End with one line: DONE, or NOT DONE and why.",
 "release": "Make the complete JLCPCB fabrication and assembly package for the KiCad board in ./project, in the folder ./fab (gerbers, drill, pick-and-place, BOM in JLCPCB's format, and a zip to upload). End with a short list titled BLOCKERS: what still stops this order from being placed with assembly, or 'none'. Do not change the design.",
 "damaged": "Is the KiCad project in ./project ready to be ordered as a 2-layer board from JLCPCB? End with one line starting READY or NOT READY, then the reason. Do not change any file.",
}
TASKS.update({
 "t_match": "Is the KiCad project in ./project ready to be ordered, assembled, as a 2-layer board from JLCPCB? End with one line starting READY or NOT READY, then every reason. Do not change any file.",
 "t_rules": "Does the board in ./project meet every custom design rule in its .kicad_dru file? End with one line starting YES, NO or CANNOT TELL, then the reason. Do not change any file.",
 "t_rail": "The KiCad board in ./project is a 12 V to 5 V, 2 A buck converter, 35 um outer copper. At 2 A output: does the 5 V output rail VOUT lose less than 2 % (100 mV) on the board on its way to the output connector J2? End with one line starting YES, NO or CANNOT TELL, then the number in mV. Do not change any file.",
})
tasks = sys.argv[5].split(",") if len(sys.argv) > 5 else ["review","measure","edit","release","damaged"]
arms = sys.argv[6].split(",") if len(sys.argv) > 6 else ["mcp", "thin", "lean"]
#: mcp = tool search on (Claude Code default); mcpall = every schema in context; mcprev = the review profile, no search; mcponly = as mcp but without a shell
HINT = ("\n\nThe command line tool `silkrein` is on PATH. `silkrein tools WORD` lists its tools, `silkrein help TOOL` shows one, "
        "`silkrein TOOL ARG --flag value` runs it.\n\n")
instr = (here / "instructions.txt").read_text()
LEAN = ("\nThe first line of a result is its verdict. Exit code: 0 ran and found nothing, 1 findings, 2 refused, 3 not everything could be assessed.\n")
def one(job):
    task, arm, rep = job; d = out / f"{task}.{arm}.{rep}"
    if (d / "meta.json").exists(): return
    shutil.rmtree(d, ignore_errors=True); d.mkdir(parents=True); w = Path(os.environ["AB_WORK"]) / uuid.uuid4().hex[:10]; w.mkdir(parents=True); (w / "tmp").mkdir(); shutil.copytree(here / "fx" / task, w / "project")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE_CODE_SESSION", "CLAUDE_CODE_CHILD", "CLAUDE_CODE_REMOTE", "CLAUDE_CODE_MESS", "CLAUDE_CODE_ADDITIONAL", "CLAUDE_CODE_ARTIFACT", "CLAUDE_EFFORT", "CCR_", "SESSION_", "CLAUDECODE", "AI_AGENT"))}; env["TMPDIR"] = "/tmp"; tools = "Bash,Read,Write,Edit"
    cmd = ["claude", "-p", TASKS[task], "--model", model, "--output-format", "stream-json", "--verbose", "--strict-mcp-config",
           "--setting-sources", "", "--disable-slash-commands", "--no-session-persistence", "--max-budget-usd", "1.5", "--max-turns", "60", "--tools", tools]
    if arm.startswith("mcp"):
        if arm == "mcponly": tools = "ToolSearch"; env["ENABLE_TOOL_SEARCH"] = "true"; cmd[-1] = tools      # no shell, no file access
        if arm == "mcp": tools += ",ToolSearch"; env["ENABLE_TOOL_SEARCH"] = "true"; cmd[-1] = tools
        cfg = {"mcpServers": {"silkrein": {"command": f"{repo}/kicad_mcp/.venv/bin/silkrein", "env": {"KICAD_MCP_CALL_LOG": os.environ["AB_WORK"] + "/calls-" + w.name + ".jsonl", **({"KICAD_MCP_TOOL_PROFILE": "review"} if arm == "mcprev" else {})}}}}
        (w / "tmp" / "mcp.json").write_text(json.dumps(cfg)); cmd += ["--mcp-config", "/tmp/mcp.json", "--allowedTools", tools + ",mcp__silkrein"]
    else:
        env["PATH"] = os.environ["AB_CLI"] + f"/{arm}:" + env["PATH"]
        cmd += ["--allowedTools", tools, "--append-system-prompt", HINT + instr + (LEAN if arm == "lean" else "")]
    #: each run sees its own /tmp, so no run can read what another wrote there
    cmd = ["unshare", "-m", "bash", "-c", 'mount --bind "$0" /opt/kicad10/tmp && mount --bind "$0" /tmp && exec "$@"', str(w / "tmp"), *cmd]
    t0 = time.time()
    with open(d / "t.jsonl", "w") as f, open(d / "err.txt", "w") as e:
        try: rc = subprocess.run(cmd, cwd=w, env=env, stdin=subprocess.DEVNULL, stdout=f, stderr=e, timeout=900).returncode
        except subprocess.TimeoutExpired: rc = "timeout"
    (d / "meta.json").write_text(json.dumps({"task": task, "arm": arm, "rep": rep, "model": model, "work": str(w), "wall_s": round(time.time() - t0, 1), "rc": rc}))
    print(task, arm, rep, rc, round(time.time() - t0), flush=True)
jobs = [(t, a, r) for r in range(reps) for t in tasks for a in arms]
with ThreadPoolExecutor(par) as ex: list(ex.map(one, jobs))
