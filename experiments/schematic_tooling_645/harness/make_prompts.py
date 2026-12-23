"""Fill the arm prompts of one stage: make_prompts.py WORK STAGE. Writes WORK/arms/<ARM>_<caller>/<fixture>/{PROMPT.md,<fixture>.spec.json}.

No model is called. The commands that would run the arms are printed, not executed.
"""
import json
import sys
from pathlib import Path

import run_free as R

CALLERS = {1: {"opus": "all", "sonnet": "all", "haiku": 4}, 2: {"opus": "all", "sonnet": "all"}}
MODELS = {"opus": ("claude-opus-5-5", 14), "sonnet": ("claude-sonnet-5-5", 8), "haiku": ("claude-haiku-5-5", 1)}


def main():
    work, stage = Path(sys.argv[1]).resolve(), int(sys.argv[2])
    P, tool = R.HERE.parent / "prompts", R.HERE.parent / "arms"
    pick = R.stage_fixtures(stage)
    common, n = (P / "common.md").read_text(), 0
    small_first = sorted(pick, key=lambda f: len(json.loads(pick[f].read_text())["parts"]))
    for caller, which in CALLERS[stage].items():
        for f in (small_first if which == "all" else small_first[:which]):
            spec = R.netlist_only(work, f, pick[f])
            parts = len({p["ref"] for p in json.loads(spec.read_text())["parts"]})
            for arm in ("P", "A"):
                out = work / "arms" / f"{arm}_{caller}" / f
                out.mkdir(parents=True, exist_ok=True)
                (out / f"{f}.spec.json").write_bytes(spec.read_bytes())
                text = (P / f"arm_{arm}.md").read_text().replace("{COMMON}", common)
                for k, v in {"OUT": out, "NAME": f, "DESC": f"{parts} parts", "MINUTES": 25 if parts <= 15 else 60 if parts <= 50 else 100,
                             "TOOLDIR": tool, "TOOL": f"$SHEET_PY {tool / 'sheet_tool.py'}",
                             "SYMBOLS": "$KICAD_SYMBOL_DIR"}.items():
                    text = text.replace("{" + k + "}", str(v))
                (out / "PROMPT.md").write_text(text)
                model, cap = MODELS[caller]
                print(f"arm_headless.sh {out / 'PROMPT.md'} {out} {model} {cap} KEY_FILE")
                n += 1
    print(f"# {n} arms prepared, none started", file=sys.stderr)


if __name__ == "__main__":
    main()
