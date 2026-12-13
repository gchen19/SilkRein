# SR-1814 — deviations from the pre-registration

1. **2026-09-29, wave 1 rate limit.** All 5 wave-1 E agents were terminated
   early by an API session rate limit (HTTP 429), not by their own outcome:
   jetson dcdc_blk0, video_modul, solar usb_pd_blk0, tinytapeout blk5 and
   royalblue debugger. Their partial work directories were wiped, keeping only
   PROMPT.md, and each fixture was re-run by a fresh agent with the same frozen
   prompt. Concurrency dropped from 5 to 3.
2. **2026-09-29, shared scratch directory.** Some E agents wrote helper scripts
   to the session's shared scratchpad. There, the cm5_minima_3 agent overwrote the
   stickhub_root_blk4 agent's `run.sh`, which the stickhub agent reports did not
   affect any of its builds. From the 11th fixture on, each launch message adds
   "keep every scratch/helper file inside your {OUT} directory". The frozen
   prompt text is unchanged.
3. **2026-10-02, model pinning and a pause.** The orchestrating session switched
   to Opus 5.5. To keep arm E homogeneous, the remaining E agents are pinned
   to `fable` (Fable 5.1, the model of the first 19). The first 3 relaunches hit
   a Fable-specific usage limit at once (HTTP 429) and were wiped back to
   PROMPT.md. By the user's decision, the last 10 fixtures wait for the Fable
   limit to reset rather than switching model. Judges will also be pinned
   to `fable`.
4. **Observation, not a deviation: per-part `subsystem` set by the agent.** The
   one_air_max_root_blk6 E agent set `subsystem` on all ten parts, which adds
   a named box. The frozen prompt allows per-part fields "such as
   `rotation_deg` / `mirror` / `role`", so `subsystem` falls inside the
   allowed spec surface, and verify_e.py's parts/nets/parity invariants hold.
   Recorded so that a reader of the verdict knows.
