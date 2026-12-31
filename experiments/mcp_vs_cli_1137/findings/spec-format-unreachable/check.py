"""Can a client that has only the server write a circuit spec? It can read what the server hands out: its instructions,
the tool descriptions, resources, prompts, and the answer of a tool that needs no input. Asked twice: is the `placement`
block described there, and are the keys of parts, nets and the spec itself. A text counts when it names the whole list,
each key in quotes or backticks: a key met by chance in the text of an antenna tool explains nothing. It must also say
something about them: a bare list of names, such as check_spec gives after an unknown key, is not enough."""
import asyncio
import json
import os
import re
import sys
from pathlib import Path

TITLE = "server: a client cannot learn how to write a spec: the placement block and many keys are explained in repo files only"

# docs/placement_brief.md, the table of keys
PLACEMENT = ["fixed", "edges", "regions", "keepouts", "near", "apart", "group"]
# the keys an author writes, from what check_spec itself lists as accepted (silkrein.core.authoring.spec_keys, 2026-12-29);
# left out are those another program fills in: distributor_pns, unit_price, stock, units, pins, type, package
SPEC = {"spec": ["parts", "nets", "board", "metadata", "annotations", "placement", "placement_prefs", "clusters", "sheets", "draw", "isolation"],
        "part": ["ref", "value", "footprint", "symbol", "unit", "sheet", "subsystem", "role", "edge", "dnp", "purpose", "decouples", "no_connect", "label_pins", "pin_labels", "pin_map", "properties", "mpn", "at_mm", "rotation_deg", "pcb_at_mm", "pcb_rotation_deg", "sch_at_mm", "sch_rotation_deg"],
        "net": ["name", "nodes", "net_style", "direction", "driver", "length_class", "net_class", "diff_pair_with", "impedance_ohm", "max_length_mm", "current_a", "voltage_v", "pwr_flag", "purpose"]}
REFERENCE = re.compile(r"spec\b.{0,60}\b(format|reference|schema|keys|guide)|\b(format|reference|schema|keys|guide)\b.{0,60}\bspec", re.IGNORECASE | re.DOTALL)

async def texts():
    """Everything the server says to a client that has not built anything yet: {where: text}."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    p = StdioServerParameters(command=str(Path(sys.executable).with_name("silkrein")), args=["serve"], env={**os.environ, "KICAD_MCP_STALENESS": "0"})
    async with stdio_client(p) as (r, w), ClientSession(r, w) as s:
        out = {"instructions": (await s.initialize()).instructions or ""}
        for t in (await s.list_tools()).tools:
            out[f"tool {t.name}"] = f"{t.description or ''}\n{json.dumps(t.inputSchema)}"
            ask = t.inputSchema.get("properties", {})
            need = t.inputSchema.get("required", [])
            if len(need) > 1 or not REFERENCE.search(f"{t.name.replace('_', ' ')} {(t.description or '')[:300]}"):
                continue  # a tool that hands out the reference needs nothing, or one topic
            topics = [{n: v} for n in ask for v in ask[n].get("enum", [])] or [{}]
            if need and topics == [{}]:  # a topic in free words: only a tool that is a guide by its name is asked
                named = re.search(r"guide|reference|help|format|schema", t.name) and ask[need[0]].get("type") == "string"
                topics = [{need[0]: v} for v in ("placement", "spec", "parts", "nets")] if named else []
            for a in topics:
                out[f"answer {t.name} {a}"] = "\n".join(getattr(c, "text", "") for c in (await s.call_tool(t.name, a)).content).replace('\\"', '"')
        for x in (await s.list_resources()).resources:
            out[f"resource {x.uri}"] = "\n".join(getattr(c, "text", "") for c in (await s.read_resource(x.uri)).contents)
        for x in (await s.list_prompts()).prompts:
            if not any(a.required for a in x.arguments or ()):
                out[f"prompt {x.name}"] = "\n".join(getattr(m.content, "text", "") for m in (await s.get_prompt(x.name)).messages)
        return out

def missing(text, keys):
    """The ``keys`` this text does not name. All of them when it only lists names: fewer than half of those it names are
    followed, at one mention or another, by three words that are not names in quotes."""
    named = [k for k in keys if re.search(rf"[`\"']{k}[`\"'?]", text)]
    said = sum(any(len(re.findall(r"[A-Za-z]{2,}", re.sub(r"([`\"']).*?\1", " ", text[m.end():m.end() + 80]))) >= 3
                   for m in re.finditer(rf"[`\"']{k}[`\"'?]+", text)) for k in named)
    return [k for k in keys if k not in named] if said * 2 >= len(named) else list(keys)

def best(where, keys):
    """The text that names most of ``keys``: (missing keys, where it is)."""
    return min(((missing(t, keys), w) for w, t in where.items()), key=lambda r: len(r[0]))

def judge(where):
    rows = {"placement": best(where, PLACEMENT), **{f"{level} keys": best(where, keys) for level, keys in SPEC.items()}}
    every = "\n".join(where.values())
    nowhere = [k for k in sorted({k for keys in SPEC.values() for k in keys}) if not re.search(rf"[`\"'.]{k}\b", every)]
    return {"fixed": not any(missing for missing, _ in rows.values()),
            "measured": {**{k: f"{len(m)} missing in the best text ({w})" for k, (m, w) in rows.items()}, "in_no_text_at_all": nowhere},
            "want": "for each list of keys one text of the server that names all of them"}

def check(run):
    return judge(asyncio.run(texts()))

def control(run):
    """The same texts, and with them the placement guide of the repo and a made-up key list, as a resource would give them."""
    guide = (run.here.parents[1] / "docs" / "placement_brief.md").read_text()
    keys = "\n".join(f"- `{k}` ({level}): what it means" for level, ks in SPEC.items() for k in ks)
    return judge({**asyncio.run(texts()), "resource guide": guide, "resource keys": keys})
