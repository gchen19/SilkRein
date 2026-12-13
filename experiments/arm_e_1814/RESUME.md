# Resuming SR-1814

- **Done:** 19 of 29 TEST fixtures. All 19 pass `verify_e.py`: unchanged spec, and exact parity against the original.
- **To do:** 10 fixtures, each with only its PROMPT.md:
  - cm5_minima_3_usb_sheet
  - jetson_agx_thor_baseboard_som_io2_blk0
  - one_air_max_root_blk6
  - royalblue54l_feather_npm1300_sheet
  - solar_charger_charge_and_usb_pd_blk1
  - solar_charger_mcu_touch_display_gdey0213b74_t11_blk2
  - stickhub_root_blk1
  - stickhub_root_blk5
  - tinytapeout_demo_root_blk3
  - tinytapeout_demo_root_blk6

## Launch
- **Concurrency:** 3 at a time.
- **Agent:** `general-purpose`, **model fable**.
- **Message:** "Read <dir>/PROMPT.md and carry out its instructions exactly. ... keep every scratch or helper file inside that fixture's own directory".
- **Cost:** log each agent's tokens, tool uses and wall time in `data/cost_E_test.jsonl`.

## Then
    PYTHONPATH=<wt>/kicad_mcp python verify_e.py --split test
    PYTHONPATH=<wt>/kicad_mcp python build_judging.py --out judging/test

Then 3 blind judges per batch, model fable. J2 gets the `_m` images; each judge's prompt is `judging/test/bN/prompt_JN.txt`. Finish with:

    python analyze.py judging/test
