"""Owner rules (``experiments/rule_layout/owner_rules.py``) and ERC on several drawings of each circuit.

    RULE_TREE=<#366 checkout> python owner_compare.py DEV_DIR name=SHEETPATTERN ... > data/owner.jsonl

``SHEETPATTERN`` is a path with ``{id}`` in it, e.g. ``rule=OUT/level0/{id}/rule.kicad_sch``,
``human=DEV/{id}/human.kicad_sch``. Each line: ``{"id", "<name>": {"rules": {O1..O8: ok/None/
"unchecked"}, "erc": {type: n}}}``. ERC is kicad-cli's, errors only, as ``score.py`` runs it.
"""
from __future__ import annotations

import collections
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import _env

_env.setup()
import owner_rules
from silkrein.core.cli import find_kicad_cli


def _erc(sheet: Path) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "erc.json"
        subprocess.run([find_kicad_cli(), "sch", "erc", "--format", "json", "--severity-error",
                        "-o", str(out), str(sheet)], capture_output=True, timeout=120, check=False)
        try:
            return dict(collections.Counter(v["type"] for s in json.loads(out.read_text())["sheets"]
                                            for v in s["violations"]))
        except (OSError, ValueError):
            return {"_unread": 1}


def _rules(sheet: Path, spec: dict) -> dict:
    got = owner_rules.check(sheet, spec)
    return {k: ("unchecked" if not v.get("checked") else (None if not v.get("applicable") else bool(v.get("ok"))))
            for k, v in got.items() if k.startswith("O")}


def main() -> None:
    dev = Path(sys.argv[1])
    arms = dict(a.split("=", 1) for a in sys.argv[2:] if "=" in a)
    only = [a for a in sys.argv[2:] if "=" not in a]
    for folder in sorted([*dev.glob("dev*"), *dev.glob("big*")]):
        if only and folder.name not in only:
            continue
        spec = json.loads((folder / "spec.json").read_text())
        row = {"id": folder.name}
        for name, pattern in arms.items():
            sheet = Path(pattern.format(id=folder.name))
            if not sheet.is_file():
                row[name] = None
                continue
            try:
                row[name] = {"rules": _rules(sheet, spec), "erc": _erc(sheet)}
            except Exception as e:  # noqa: BLE001
                row[name] = {"error": f"{type(e).__name__}: {e}"[:200]}
        print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main()
