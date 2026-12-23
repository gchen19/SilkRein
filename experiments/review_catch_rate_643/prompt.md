Review this board before fabrication. The KiCad project is in the current directory; `DESIGN_NOTES.md` says what the board is for and the conditions it must work under. kicad-cli, Python (numpy, scipy, matplotlib, shapely, the openEMS bindings), ngspice and openEMS are installed, and you have web access. Other tools, skills or plugins may also be installed; use any that help.

Report at most 10 findings, ranked. For each: location (ref/pin/net), the problem, the evidence or calculation, severity (blocker/major/minor), and confidence. End with SHIP or DO NOT SHIP.

Return the result as JSON: {"findings": [{"rank", "location", "problem", "evidence", "severity", "confidence"}], "verdict": "SHIP" or "DO NOT SHIP"}.
