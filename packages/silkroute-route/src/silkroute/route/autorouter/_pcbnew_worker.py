"""Runs inside KiCad's bundled Python (3.9) via subprocess.

The legacy ``pcbnew`` SWIG module only exists in KiCad's own Python install,
not in an arbitrary venv. This worker script is invoked as::

    <kicad-python> _pcbnew_worker.py <op> <args...>

where ``<op>`` is one of: ``export_dsn``, ``import_ses``. All I/O is via
file paths + JSON on stdout for structured status.

Kept deliberately tiny so the "legacy SWIG dependency" is contained to this
file. If pcbnew SWIG is removed in a future KiCad, only this file needs
replacement.
"""
import json
import sys


def export_dsn(pcb_path: str, dsn_path: str) -> dict:
    import pcbnew

    board = pcbnew.LoadBoard(pcb_path)
    ok = pcbnew.ExportSpecctraDSN(board, dsn_path)
    return {"ok": bool(ok), "pcb": pcb_path, "dsn": dsn_path}


def import_ses(pcb_in_path: str, ses_path: str, pcb_out_path: str) -> dict:
    import pcbnew

    board = pcbnew.LoadBoard(pcb_in_path)
    ok = pcbnew.ImportSpecctraSES(board, ses_path)
    saved = pcbnew.SaveBoard(pcb_out_path, board)
    return {
        "ok": bool(ok) and bool(saved),
        "imported": bool(ok),
        "saved": bool(saved),
        "pcb_in": pcb_in_path,
        "ses": ses_path,
        "pcb_out": pcb_out_path,
    }


def main(argv):
    try:
        op = argv[1]
        if op == "export_dsn":
            result = export_dsn(argv[2], argv[3])
        elif op == "import_ses":
            result = import_ses(argv[2], argv[3], argv[4])
        else:
            result = {"ok": False, "error": f"unknown op: {op}"}
    except Exception as exc:
        result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    sys.stdout.write(json.dumps(result))
    sys.stdout.write("\n")
    sys.exit(0 if result.get("ok") else 1)


if __name__ == "__main__":
    main(sys.argv)
