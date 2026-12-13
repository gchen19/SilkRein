#!/usr/bin/env python
"""Propose tool-description rewrites from a tool-selection report's TRAIN misses (SR-3181).

One step of the description hill-climb (``README.md``, "Description
hill-climb"). It reads a ``tool_selection.py`` report, keeps the misses whose
case is on the TRAIN side of ``case_split.py`` (held-out cases are never shown,
not even their ids), gathers the current description of every tool involved
(the accepted tools and the one the model called instead) from the server's
real ``tools/list`` (the surface the case ran on, fetched the way
``tool_selection.py`` fetches it), and asks Opus 5.5 for MINIMAL rewrites with a
rationale, as structured output.

It never edits source. It writes a proposals file for review: per rewrite the
tool, the full new text, a unified diff against the current text, the source
location of the docstring to edit, the train cases it claims to fix, and
``leaks`` (any 5-word run copied from a shown request into the new text, the
plainest sign of overfitting). Applying a rewrite and deciding whether to keep
it is ``README.md``'s loop plus ``compare_reports.py``.

    python3 evals/paid/hillclimb_descriptions.py REPORT --dry-run
    ANTHROPIC_API_KEY=... kicad_mcp/.venv/bin/python \
        evals/paid/hillclimb_descriptions.py REPORT --max-usd 1 [--out FILE]

``--dry-run`` prints the estimate and builds no client; ``--max-usd`` refuses
to start when the WORST case (the whole prompt plus ``--max-tokens`` of output)
is above it. Exit 0 when proposals were
written (or there was nothing to propose), 1 when the call failed (the file
still records why), 2 when the run could not start.
"""
from __future__ import annotations

import argparse
import ast
import difflib
import json
import os
import re
import sys
import time
from functools import cache
from pathlib import Path

from pydantic import BaseModel, Field

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
TOOLS_SRC = REPO / "packages" / "silkroute" / "src" / "silkroute" / "server" / "tools"
sys.path.insert(0, str(HERE))

from case_split import SALT, split_of  # noqa: E402
from claude_models import cost_of, prices_for, resolve_model, usage_dict  # noqa: E402
from tool_selection_cases import CASES  # noqa: E402

DEFAULT_MODEL = "opus"
MAX_TOKENS = 20_000          # under the SDK's non-streaming ceiling (~21.3K)
EST_OUTPUT_BASE, EST_OUTPUT_PER_TOOL = 4_000, 600     # adaptive thinking + text
SCHEMA_OVERHEAD_TOKENS = 400
LEAK_NGRAM = 5

SYSTEM_PROMPT = """\
You improve the descriptions of tools on an MCP server (SilkRoute: KiCad
schematic, PCB, RF, analysis, sourcing and fabrication tools). An eval gives a
smaller model the server's tools/list and one user request, and grades the FIRST
tool it calls. You get the requests it routed wrongly, which tools would have
been right, which tool it called instead (or that it called none), and the
current description of every tool involved.

Propose MINIMAL description rewrites that would route these requests correctly
without pulling other requests away from tools that serve them today.

Rules:
1. Fix the boundary, not the example. Say in general terms what separates the
   tool from its neighbour: what it needs as input, what question it answers,
   when to use the other tool instead. Never copy or paraphrase a request's
   wording, file paths, part numbers or numbers into a description. Every
   rewrite is scored on requests you have not seen; one that only fits these
   requests will be rejected.
2. Change as little as possible. Prefer sharpening or adding one or two
   sentences near the top (the first sentence carries most weight in routing)
   over rewriting. Keep every existing fact, parameter note and issue reference
   unless it is wrong.
3. At most one rewrite per tool. You may rewrite the tool that should have been
   called, the one that was called, or both, when the confusion is mutual.
4. If a miss looks like the request is ambiguous, or the tool that was called is
   a reasonable first step, do not bend a description to it: list it under
   `unaddressed` with the reason.
5. `new_description` is the complete new text of the description, not a diff.
   Plain text in the style of the current one; no markdown headings.
"""


class Rewrite(BaseModel):
    tool: str = Field(description="Name of the tool whose description changes.")
    new_description: str = Field(description="The complete new description text.")
    rationale: str = Field(description="Why this wording fixes the boundary, in general terms.")
    addresses_cases: list[str] = Field(description="Ids of the shown misses it should fix.")
    risk: str = Field(description="Requests that might now route differently, and why.")


class Unaddressed(BaseModel):
    case_id: str
    reason: str


class Proposal(BaseModel):
    diagnosis: str = Field(description="What the misses have in common, briefly.")
    rewrites: list[Rewrite]
    unaddressed: list[Unaddressed]


# --- gathering --------------------------------------------------------------

def train_misses(report: dict, cases: list[dict] = CASES) -> tuple[list[dict], list[str]]:
    """The report's non-pass rows on TRAIN cases, joined with their case.

    The split is recomputed from the id (``split_of``), never read from the
    report. Returns ``(misses, notes)``; a row whose case is gone from the
    corpus is skipped with a note.
    """
    by_id = {c["id"]: c for c in cases}
    misses, notes = [], []
    for r in report.get("results", []):
        if r["outcome"] == "pass" or split_of(r["id"]) != "train":
            continue
        case = by_id.get(r["id"])
        if case is None:
            notes.append(f"{r['id']}: in the report but not in the corpus; skipped")
            continue
        misses.append({"id": r["id"], "profile": r["profile"],
                       "surface": r.get("surface", r["profile"]),
                       "prompt": case["prompt"], "accept": list(case["accept"]),
                       "outcome": r["outcome"], "picked": r.get("picked")})
    return misses, notes


def tools_involved(miss: dict) -> list[str]:
    return miss["accept"] + ([miss["picked"]] if miss.get("picked") else [])


@cache
def _tool_index() -> dict[str, dict]:
    """``{tool name: {path, line, docstring}}`` for every ``@mcp.tool()`` def."""
    out = {}
    for path in sorted(TOOLS_SRC.glob("*.py")):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            if any("mcp.tool" in ast.unparse(d) for d in node.decorator_list):
                out[node.name] = {"path": str(path.relative_to(REPO)),
                                  "line": node.lineno,
                                  "docstring": ast.get_docstring(node) or ""}
    return out


def tool_source(name: str) -> dict | None:
    """Where ``name``'s description lives: the docstring of its tool function."""
    hit = _tool_index().get(name)
    return {"path": hit["path"], "line": hit["line"]} if hit else None


def gather_descriptions(misses: list[dict], tools_for) -> dict[str, dict]:
    """``{tool: {description, surfaces, source}}`` from the real surfaces.

    ``tools_for(surface)`` returns that surface's MCP ``tools/list``; it is
    called once per surface the misses ran on. A tool on no such surface gets
    ``description: None`` (a picked tool can only come from its surface, so
    that means an accepted tool the profile does not serve).
    """
    wanted: dict[str, set[str]] = {}
    for m in misses:
        for t in tools_involved(m):
            wanted.setdefault(t, set()).add(m["surface"])
    found: dict[str, dict] = {}
    for surface in sorted({s for ss in wanted.values() for s in ss}):
        listed = {t["name"]: t for t in tools_for(surface)}
        for name, surfaces in wanted.items():
            if surface in surfaces and name in listed:
                entry = found.setdefault(name, {
                    "description": listed[name].get("description") or "",
                    "surfaces": [], "source": tool_source(name)})
                entry["surfaces"].append(surface)
    for name in wanted:
        found.setdefault(name, {"description": None, "surfaces": [],
                                "source": tool_source(name)})
    return dict(sorted(found.items()))


def source_tools_for(_surface: str) -> list[dict]:
    """Offline stand-in for a surface, from the docstrings (estimates only)."""
    return [{"name": n, "description": v["docstring"]} for n, v in _tool_index().items()]


# --- the request -------------------------------------------------------------

def user_text(misses: list[dict], descriptions: dict[str, dict]) -> str:
    shown = [{"case_id": m["id"], "profile": m["profile"], "request": m["prompt"],
              "right_first_tools": m["accept"],
              "called_instead": m["picked"] or f"(no tool: {m['outcome']})"}
             for m in misses]
    tools = {n: d["description"] for n, d in descriptions.items()
             if d["description"] is not None}
    return ("Misrouted requests:\n" + json.dumps(shown, indent=2)
            + "\n\nCurrent descriptions:\n" + json.dumps(tools, indent=2))


def build_request(misses: list[dict], descriptions: dict[str, dict], model: str,
                  max_tokens: int = MAX_TOKENS) -> dict:
    return {"model": model, "max_tokens": max_tokens,
            "thinking": {"type": "adaptive"}, "output_config": {"effort": "high"},
            "system": [{"type": "text", "text": SYSTEM_PROMPT,
                        "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": user_text(misses, descriptions)}],
            "output_format": Proposal}


def estimate(req: dict, n_tools: int) -> dict:
    """List-price estimate: system prompt as a cache write, the rest as input."""
    model = req["model"]
    sys_tok = len(SYSTEM_PROMPT.encode()) // 4 + SCHEMA_OVERHEAD_TOKENS
    user_tok = len(req["messages"][0]["content"].encode()) // 4
    p_in, p_write, _, p_out = prices_for(model, sys_tok + user_tok)
    out_tok = min(req["max_tokens"], EST_OUTPUT_BASE + EST_OUTPUT_PER_TOOL * n_tools)
    usd_in = (sys_tok * p_write + user_tok * p_in) / 1e6
    return {"model": model, "prompt_tokens": sys_tok + user_tok, "est_output_tokens": out_tok,
            "usd": round(usd_in + out_tok * p_out / 1e6, 4),
            "worst_case_usd": round(usd_in + req["max_tokens"] * p_out / 1e6, 4)}


def propose(client, req: dict) -> dict:
    """One call; never raises. ``{ok, proposal | error, usage, stop_reason}``."""
    try:
        resp = client.messages.parse(**req)
    except Exception as e:  # the failure is recorded in the proposals file
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "usage": None,
                "stop_reason": None}
    usage = usage_dict(getattr(resp, "usage", None) or {})
    parsed = getattr(resp, "parsed_output", None)
    if parsed is None:
        return {"ok": False, "error": "no schema output (parsed_output is None)",
                "usage": usage, "stop_reason": getattr(resp, "stop_reason", None)}
    return {"ok": True, "proposal": parsed.model_dump(), "usage": usage,
            "stop_reason": getattr(resp, "stop_reason", None)}


# --- review aids -------------------------------------------------------------

def _ngrams(text: str, n: int = LEAK_NGRAM) -> set[tuple[str, ...]]:
    words = re.findall(r"[a-z0-9][a-z0-9.+/_-]*", text.lower())
    return {tuple(words[i:i + n]) for i in range(len(words) - n + 1)}


def leaks(new: str, old: str, prompts: list[str]) -> list[str]:
    """Word runs the rewrite ADDED that also occur in a shown request."""
    added = _ngrams(new) - _ngrams(old)
    shown = set().union(*(_ngrams(p) for p in prompts)) if prompts else set()
    return sorted(" ".join(g) for g in added & shown)


def review(proposal: dict, descriptions: dict[str, dict], misses: list[dict]) -> list[dict]:
    """Annotate each rewrite for the human who applies it."""
    prompts = [m["prompt"] for m in misses]
    shown_ids = {m["id"] for m in misses}
    out, seen = [], set()
    for rw in proposal.get("rewrites", []):
        cur = descriptions.get(rw["tool"], {})
        old = cur.get("description")
        problems = []
        if old is None:
            problems.append("not a tool whose description was shown")
        if rw["tool"] in seen:
            problems.append("second rewrite of the same tool")
        seen.add(rw["tool"])
        stray = sorted(set(rw["addresses_cases"]) - shown_ids)
        if stray:
            problems.append(f"claims cases that were not shown: {stray}")
        found = leaks(rw["new_description"], old or "", prompts)
        if found:
            problems.append("copies request wording (overfit)")
        diff = "".join(difflib.unified_diff(
            (old or "").splitlines(keepends=True),
            rw["new_description"].splitlines(keepends=True),
            fromfile=f"{rw['tool']} (current)", tofile=f"{rw['tool']} (proposed)"))
        out.append({**rw, "source": cur.get("source") or tool_source(rw["tool"]),
                    "chars_before": len(old or ""), "chars_after": len(rw["new_description"]),
                    "diff": diff, "leaks": found, "problems": problems})
    return out


# --- CLI ----------------------------------------------------------------------

def _client():
    import anthropic  # the `extract` extra; lazy so dry runs and tests need no SDK

    return anthropic.Anthropic(max_retries=4)


def _stop_before_call(est: dict, dry_run: bool, max_usd: float | None) -> int | None:
    """The exit code when no call may be made (dry run, budget, no key), else None."""
    if dry_run:
        return 0
    if max_usd is not None and est["worst_case_usd"] > max_usd:
        print(f"worst case ${est['worst_case_usd']:.2f} is over --max-usd {max_usd}; "
              "nothing billed")
        return 2
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY is not set; nothing billed")
        return 2
    return None


def run(report_path: Path, *, model: str, dry_run: bool, max_usd: float | None,
        out: Path | None, tools_for, client_factory=_client,
        max_tokens: int = MAX_TOKENS) -> int:
    report = json.loads(report_path.read_text())
    if report.get("suite") != "tool_selection":
        print(f"{report_path} is not a tool_selection report")
        return 2
    misses, notes = train_misses(report)
    for n in notes:
        print(f"  note: {n}")
    print(f"{len(misses)} train misses of {report.get('n', '?')} graded "
          f"(split salt {SALT}; held-out misses are not shown)")
    if not misses:
        print("nothing to propose")
        return 0
    try:
        descriptions = gather_descriptions(misses, tools_for)
    except RuntimeError as e:
        if not dry_run:
            print(f"the server would not list its tools; nothing billed\n{e}")
            return 2
        print("server would not start; estimating from the source docstrings")
        descriptions = gather_descriptions(misses, source_tools_for)
    req = build_request(misses, descriptions, model, max_tokens)
    est = estimate(req, len(descriptions))
    print(json.dumps(est, indent=2))
    stop = _stop_before_call(est, dry_run, max_usd)
    if stop is not None:
        return stop
    result = propose(client_factory(), req)
    billed = cost_of(result["usage"], model) if result["usage"] else 0.0
    doc = {"suite": "tool_description_proposals", "issue": 3181,
           "report": str(report_path), "report_model": report.get("model"),
           "report_surface": report.get("surface"), "proposer_model": model,
           "split_salt": SALT, "shown_cases": [m["id"] for m in misses],
           "misses": misses, "descriptions": descriptions, "ok": result["ok"],
           "error": result.get("error"), "stop_reason": result["stop_reason"],
           "usage": result["usage"], "billed_usd": round(billed, 4), "estimate": est}
    if result["ok"]:
        doc["diagnosis"] = result["proposal"]["diagnosis"]
        doc["rewrites"] = review(result["proposal"], descriptions, misses)
        doc["unaddressed"] = result["proposal"]["unaddressed"]
    out = out or (HERE / ".cache" / "proposals"
                  / f"{report_path.stem}.{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=2))
    if not result["ok"]:
        print(f"proposal failed: {result['error']}; billed ${billed:.2f}; see {out}")
        return 1
    flagged = sum(bool(r["problems"]) for r in doc["rewrites"])
    print(f"{len(doc['rewrites'])} rewrites ({flagged} flagged), billed ${billed:.2f}; "
          f"proposals: {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("report", type=Path, help="a tool_selection.py report JSON")
    ap.add_argument("--model", default=None, help=f"proposer model (default {DEFAULT_MODEL})")
    ap.add_argument("--dry-run", action="store_true", help="estimate only, no API call")
    ap.add_argument("--max-usd", type=float, default=None)
    ap.add_argument("--max-tokens", type=int, default=MAX_TOKENS)
    ap.add_argument("--out", type=Path, default=None)
    a = ap.parse_args(argv)
    from tool_selection import surface_tools

    surfaces: dict[str, list] = {}

    def tools_for(surface: str) -> list[dict]:
        if surface not in surfaces:
            surfaces[surface] = surface_tools(surface)
        return surfaces[surface]

    return run(a.report, model=resolve_model(a.model or DEFAULT_MODEL), dry_run=a.dry_run,
               max_usd=a.max_usd, out=a.out, tools_for=tools_for, max_tokens=a.max_tokens)


if __name__ == "__main__":
    sys.exit(main())
