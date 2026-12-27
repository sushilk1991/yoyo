# yoyo

Stdlib Python CLI: entrypoint and runtime in `bin/yoyo`, focused internal helpers in `bin/yoyo_lib/`. Skills in `skills/<name>/SKILL.md`. Tests in `tests/test_yoyo.py`. Flags in `docs/REFERENCE.md`.

## Commands

From the repo root. There is no package build.

```
python3 -m py_compile bin/yoyo bin/yoyo_lib/*.py
python3 tests/run.py
python3 -m unittest tests.test_yoyo.YoyoTests.test_version_outputs_current_release
python3 bin/yoyo --help
```

`py_compile` is silent on success. Tests print `OK` and exit 0. Host `ruff`/`black`/`pytest` are not this project's tools; do not run them here.

## Guardrails

- Need new behavior: add a function in the appropriate `bin/yoyo_lib/` module or in `bin/yoyo`. Stdlib only, Python 3.9+ (`from __future__ import annotations` is already there).
- `bin/yoyo` re-exports the helpers so callers and tests can still import it as one module. Tests patch attributes on `bin/yoyo` (`run_to_files`, `execute_agent_call`, `quota_for_agent`, `utc_now`, `convert_image`, `model_catalog`, ...); keep those functions and their call sites in `bin/yoyo`, because patching the root module does not reach submodule globals.
- `bin/yoyo_lib/` layout: `common` (constants/agents/input/stderr), `state` (state/run paths), `text`, `citations`, `queue_loop`, `agents` (config + command construction), `imagegen`, `video`, `fanout`, `review`, `research`. Never import `bin/yoyo` from a submodule.
- Installed layout is `$PREFIX/bin/yoyo` + `$PREFIX/lib/yoyo/yoyo_lib/`; `install.sh` copies both and `bin/yoyo` adds both candidate roots to `sys.path`.
- Need a test: subclass `CliTestCase` in `tests/test_yoyo.py` and call `run_cli`. Fake agents with `YOYO_AGENT_ECHO` / `YOYO_AGENT_SLOW`; keep `YOYO_STATE_DIR` isolated (already in `CliTestCase`).
- Change `VERSION` in `bin/yoyo_lib/common.py`: update the expected string in `test_version_outputs_current_release` in the same commit.
- Edit `skills/yoyo/SKILL.md`: keep every string in `SkillGuardTests.LOAD_BEARING_ANCHORS`. Quote a YAML `description:` that contains `: `.
- Flag or caller-recipe questions: read `docs/REFERENCE.md` and `skills/yoyo/SKILL.md`.

## Done

Both must exit 0:

```
python3 -m py_compile bin/yoyo bin/yoyo_lib/*.py
python3 tests/run.py
```

Skill edits also: `python3 -m unittest tests.test_yoyo.SkillGuardTests`

Version edits also: `python3 -m unittest tests.test_yoyo.YoyoTests.test_version_outputs_current_release`

Passing looks like unittest's `OK` line and empty `py_compile` output.

## Maintaining this file

Keep this file for knowledge useful to almost every future agent session in this project.
Do not repeat what the codebase already shows; point to the authoritative file or command instead.
Prefer rewriting or pruning existing entries over appending new ones.
When updating this file, preserve this bar for all agents and keep entries concise.
