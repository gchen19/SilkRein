# Do the command's short results make the MCP tools cheaper, faster or better? (#875, #165)

Written and committed before the first counted run.

## Question

The command cost 24 % less than the MCP tools with equal scores ([`README.md`](README.md)). It differs in
several ways at once: a verdict line, shortened results, several commands in one shell call, and no tool
descriptions to load. The owner asked whether the short results alone improve MCP.

## Arms

- `mcp`: the server as it is.
- `short`: the same server through `short_server.py`. A reply is what `silkrein TOOL` prints: the verdict, the
  short JSON, the path of a file with the full result. Tools, descriptions, instructions and refusals are the same.

Both have a shell and file tools, so `short` can open the full file. Everything else, the twelve tasks, two
models, three repetitions (144 runs) and one pair at a time, is as in [`PREREGISTRATION.md`](PREREGISTRATION.md).
Both arms are run anew; nothing is compared with runs of another hour.

## Expectation

In the 72 earlier MCP runs the tool results were about 15,000 characters a run (mid-size model) and 11,000 (small);
shortened they are 7,000 and 5,000. A run reads far more than that, so a saving of about 5 % in cost is expected,
and no change in time or score.

## Measures and decision rules

`score.py`, as corrected in the first eval, and `analyse.py SCORES mcp,short`.

- **Cheaper / faster**: the 95 % interval of the ratio `short` / `mcp` lies below 1. **Better**: the interval of the
  score difference lies above 0. **Not worse**: its lower end is above -0.05.
- **Recommend it as the default** only if it is cheaper or faster or better, and not worse.
- If no interval excludes "no change", the answer is that no improvement was found, with the size of effect that the
  interval still allows.

Also reported: characters of SilkRein results per run, and how often a `short` run opened the full file.
The rules on dropped runs, scorer corrections and product changes stay. Spending stops at 30 USD.
