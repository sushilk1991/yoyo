# Handoff: `feat/modularize-yoyo`

Branch `feat/modularize-yoyo` splits the 10,749-LOC `bin/yoyo` monolith into
`bin/yoyo` (entrypoint + runtime core) and `bin/yoyo_lib/` (stdlib-only helpers).
No CLI flags, output, state paths, or version (`0.38.3`) changed. Not pushed.

## Module map

`bin/yoyo` stays the entrypoint and keeps the runtime core and every test-patched
seam (`utc_now`, `run_to_files`, `execute_agent_call`, `quota_for_agent`,
`convert_image`, `model_catalog`, `stream` decode, `pid_is_running`,
`load_thread_turns`, `run_result`, skills/doctor functions, etc.) so existing
`mock.patch.object(yoyo, ...)` tests keep working unchanged.

`bin/yoyo_lib/` (all re-exported from `bin/yoyo` for namespace parity):

- `common.py` — VERSION/constants, `AgentSpec`, `DEFAULT_AGENTS`, errors, stderr,
  delegation depth/env, path/input/stdin/timeout helpers.
- `state.py` — state/run path storage, atomic writes, ISO time parsing, run metadata.
- `text.py` — surrogate cleaning, terminal sanitizing, compact durations/excerpts.
- `citations.py` — file:line citation parsing, on-disk resolution, co-citation grouping.
- `queue_loop.py` — loop prompt blocks, state/spec/brief/queue helpers, DONE verification.
- `agents.py` — agent config loading and per-flavor `command_for_agent`.
- `imagegen.py` — image format sniffing, prompts, staging/publish, route candidates.
- `video.py` — video prompts/job records, ffprobe checks, HTTP/flow route helpers.
- `fanout.py` — judge fencing/blinding/labels and answer spill files.
- `review.py` — review prompts, git diff capture, review call args.
- `research.py` — research lenses/prompts/call args.

`install.sh` now installs `bin/yoyo` to `$PREFIX/bin/yoyo` and `bin/yoyo_lib/`
to `$PREFIX/lib/yoyo/yoyo_lib/`. `bin/yoyo` resolves either checkout layout
(`bin/yoyo_lib`) or installed layout (`../lib/yoyo/yoyo_lib`).

## Verification

- `python3 -m py_compile bin/yoyo bin/yoyo_lib/*.py` — exit 0, no output.
- `python3 tests/run.py` — 651 tests, `OK`, ~10s with 12 jobs.
- `python3 bin/yoyo doctor` — exit 0 (skills in sync; existing orphan notices only).
- Temp-prefix `./install.sh` -> installed `yoyo --version` / `--help` / `doctor` exit 0.

## Follow-ups (optional)

- Further extraction is possible for commands that call patched seams; the clean
  next step would be dependency injection or updating tests to patch submodules.
- `bin/yoyo` is now ~8.5k lines; parser and runtime remain together intentionally.
