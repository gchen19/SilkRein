# Third-party reference designs

Real designs found in the wild, kept apart from `../hand_authored_references` (ours) so
an eval can tell the two apart (SR-2296).

**No upstream file is committed.** Each dataset directory holds:

- `source.json`: repo, full commit SHA, licence analysis, and the path, size and
  SHA-256 of every upstream file;
- what was measured from those files (`findings.json`, `README.md`).

`kicad_mcp.corpus.third_party.fetch_pinned("<name>")` downloads the files into
`~/.cache/silkroute/third_party/<repo>/<commit>/` (override with
`$SILKROUTE_THIRD_PARTY_CACHE`), verifies every hash, and returns the directory. A hash
mismatch raises; it never silently uses different bytes. Tests that need the files are
marked `network`. That marker is deselected by default but runs in the nightly lane,
and those tests skip when the download fails.

Why not vendor them: the OCP repos license hardware under the OWF CLA 1.0, a copyright
grant with an attribution condition (section 2.2), not MIT, even where the repo also
carries an MIT file for software.

| dataset | source | format |
|---|---|---|
| `discovery_power_board_v1_revB` | opencomputeproject/Discovery @ `08f154a` | KiCad 5.0.1 board + legacy schematic, full production files |
