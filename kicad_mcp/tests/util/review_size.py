"""The size of a ``design_review`` table, the same on every machine (#715)."""
from __future__ import annotations

import json
from pathlib import Path


def table_size(review: dict, project_folder: Path) -> int:
    """The characters of ``review`` as JSON, without the paths of the ERC and DRC reports.

    Those paths start with the machine's home or temporary folder, so a limit on the whole
    table would depend on where the test runs. Any other path of the machine in the table
    fails here, because it would bring that back."""
    reports = [row["full_report"] for row in review["checks"].values() if "full_report" in row]
    text = json.dumps({**review, "checks": {
        name: {k: v for k, v in row.items() if k != "full_report"}
        for name, row in review["checks"].items()}})
    for folder in {str(project_folder), *(str(Path(p).parent) for p in reports)}:
        assert json.dumps(folder)[1:-1] not in text, f"{folder} is in the table"
    return len(text)
