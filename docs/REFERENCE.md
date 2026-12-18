# yoyo reference

The full flag-level reference. For the tour, see the [README](../README.md).

## Agents

| Agent | Command | Notes |
| --- | --- | --- |
| `codex` | `codex exec` | Default reviewer/second opinion; preferred `imagegen` renderer |
| `claude` | `claude -p --output-format stream-json --verbose` | Default worker for scoped edits |
| `pi` | `pi -p --mode text` | Lightweight and cheap |
| `cursor` | `cursor-agent -p --output-format stream-json` | On-demand worker and model picker (`--model composer-2.5`, `cursor-grok-4.5-high`, …) |
| `agy` | `agy -p` | On-demand. Google Antigravity CLI; reuses its native Google login. `--read-only` is `--mode plan --sandbox` with permission prompts auto-denied — no writes, no shell beyond agy's own allowlist. yoyo forwards `--timeout` as `--print-timeout` (agy's own default is 5m) |
| `grok` | `grok --prompt-file /dev/stdin --output-format plain` | On-demand. A fourth independent vendor for adversarial cross-checks. `--read-only` is a headless tool allowlist (`read_file,grep,list_dir`, MCP meta-tools and subagents removed) — no writes, shell, web, or MCP |
| `muse` | `muse exec --prompt-file <temporary-file>` | Meta's Muse Code. Workers skip approval but retain the default sandbox; reviews expose only `read_file` and `search`; backup `imagegen` renderer |

`codex`, `claude`, and `pi` support `--session` follow-ups and are the battle-tested defaults. The on-demand agents are one-shot only — reach for them when a specific edge fits (a model the others don't expose, a third vendor to break a tie). On-demand agents authenticate through their own CLIs.

Built-in agents depend on specific CLI flags (codex's `exec`/`--sandbox`/`--output-last-message`; claude's `-p`/`--permission-mode`/`--tools`/`--disallowedTools`; pi's `--mode`/`--tools`; agy's `-p`/`--add-dir`/`--mode`/`--sandbox`/`--print-timeout`; grok's `--prompt-file`/`--tools`/`--permission-mode`; Muse's `exec`/`--prompt-file`/`--workspace`/`--disable-approval`/`--disable-write`/`--disable-shell`/`-c`). yoyo doesn't detect CLI versions, so a renamed flag surfaces as an agent error — run `yoyo doctor --live` after upgrading a CLI to catch drift early.

Cursor setup and discovery:

```bash
cursor-agent login
cursor-agent --list-models
yoyo doctor --live --agent cursor
yoyo ask cursor --role worker --model composer-2.5 --cwd "$PWD" "Make the scoped edit and run its focused test."
```

Cursor model IDs are account- and version-dependent; YOYO deliberately forwards `--model` instead of maintaining a stale allowlist. Cursor is one-shot under `yoyo ask` (`--session` is rejected), uses Cursor plan mode—not an OS sandbox—for `--read-only`, and uses `--force` only for the default full-access worker path. Pair write delegations with focused tests or another independent verification step.

yoyo drives cursor over `--output-format stream-json`, not its `text` mode, and reduces the event stream back to prose itself. The reason is measured, not stylistic: in `text` mode `cursor-agent` holds the entire answer in memory and flushes it once on exit, so when its transport drops mid-run — `Connection lost, reconnecting to …` then `RetriableError: WritableIterable is closed` — the process exits 1 with **empty stdout** even though the edits already landed on disk. On a five-run write-heavy sample (three files written and read back per run, cursor-agent 2026.08.04) four of five text-mode runs ended exactly that way: exit 1, zero bytes of answer, all three files correctly written. The same workload over `stream-json` kept every answer, because each chunk is already on disk when the transport dies.

Two consequences worth knowing. A cursor answer may now arrive with a note on stderr — `cursor stream ended without a result event; answer stitched from N partial chunks` — which means the text is real but possibly incomplete; treat it as a partial. And the raw capture in the run ledger is JSONL rather than prose, so read a cursor run's answer through `yoyo runs show` rather than by eyeballing `stdout.txt`.

yoyo drives claude over `--output-format stream-json --verbose` too; print mode requires `--verbose` for stream-json. Measured on claude 2.1.316, text mode writes nothing until exit. stream-json writes its first event within a second (session hooks and `init`, about 100 KB of them), then one event per message and per tool call, and is silent only while a single model step runs. So a killed claude run keeps the messages it wrote, `thread watch` shows its tool calls as they happen, and `--idle-timeout` is a real hang guard for it. yoyo reads the answer from the final `result` event by scanning the whole capture, so `--max-output-bytes` caps the answer, not the stream; a single `Read` result carries a whole file, and capping the stream first would cut off the answer at its end. Only a line over 8 MiB, or four times `--max-output-bytes` if that is more, is skipped unread, so memory stays bounded by the cap and not the capture. A capture whose first line is not an event (an `--agent-arg` back to text mode, a crash before the first event) is plain text and passes through whole. An error result carries the same message text mode printed, and the exit code is unchanged. A normally returned run with no result event gets the note `claude stream ended without a result event; answer stitched from N assistant messages`. On a Yoyo timeout or fatal signal, recovery keeps only the last complete assistant message (or the flushed final result), rather than stitching the conversation. As for cursor, `stdout.txt` is JSONL, so read the answer through `yoyo runs show`.

Antigravity (`agy`) is yoyo's only built-in Google target and reuses the CLI's existing login. Google names it as the consumer replacement in its [transition announcement](https://developers.googleblog.com/an-important-update-transitioning-gemini-cli-to-antigravity-cli/).

Antigravity (`agy`) and Grok setup and discovery:

```bash
agy models                                    # slugs agy accepts for --model
grok models                                   # same for grok
yoyo doctor --live --agent agy --agent grok   # both modes; the read-only probe tries a write and checks disk
```

What `--read-only` is on each, measured on agy 1.1.27 and grok 1.0.13 rather than read off the help text:

- **agy** runs `--mode plan --sandbox` *without* `--dangerously-skip-permissions`. Plan mode on its own is a prompt-level directive: with the skip flag present, a `--read-only` worker's `write_to_file` landed on disk. What enforces read-only is headless mode itself — a tool that needs a permission it cannot prompt for is auto-denied — so the skip flag is the one thing read-only must not carry. Reads (`list_dir`, `view_file`, `grep_search`) need no permission. Shell commands are denied unless the user allowlisted them under `permissions.allow` in agy's `settings.json`, and `--sandbox` keeps an allowlisted command from writing to the tree. The rough edges: a denied call ends the run with no answer while agy exits 0 — yoyo turns that into exit 1 with agy's own diagnosis on stderr (`silent_exit: true` in `--json`); and agy's print mode can end its turn while a command it launched in the background is still running, so a one-line answer such as "waiting for the results" is not a review. Keep read-only agy prompts to reads, read a short agy answer with suspicion, and give it full access when the task needs a shell.
- **grok** runs `--tools read_file,grep,list_dir --disallowed-tools search_tool,use_tool,Agent --permission-mode bypassPermissions`: the model has no write, edit, shell, web, MCP, or subagent tool, and a call to one returns an error it can report rather than a cancelled turn. The `--disallowed-tools` half matters: grok's allowlist keeps its MCP meta-tools (`search_tool`/`use_tool` reach every configured MCP server, which can write), and `--disallowed-tools` wins over `--tools`. Two alternatives were rejected on evidence. `--permission-mode plan` does block writes, but it cancels the whole turn on the first denied call and returns the preamble as the answer with exit 0 — a silent truncation. `--sandbox read-only` logged itself applied and enforced (Seatbelt) while the Write tool still created the file. Full-access grok keeps its full toolset.

agy takes the prompt as the value of `-p`, that is in argv, so a prompt above the kernel's argument limit (1 MiB for the whole vector on macOS, 128 KiB per argument on Linux) fails before the call starts; yoyo reports the size and the fix (trim `--file` context, or use an agent that reads stdin). agy's print mode also has a clock of its own, `--print-timeout` (default 5m); yoyo forwards its `--timeout` plus a 60s margin so that when a call does run out of time it is yoyo's deadman that fires and the ledger records a timeout, instead of agy's `Error: timeout waiting for response` being filed as a crash. Both agents are one-shot under `yoyo ask` (`--session` is rejected). Antigravity CLI's documented global skill home is `~/.gemini/antigravity-cli/skills`; the working legacy `~/.gemini/config/skills` home remains supported. grok uses `~/.grok/skills` (plus `~/.claude/skills`). `yoyo install-skill` writes these homes and the shared `~/.agents/skills` home used by Cursor, Codex, and Pi. It also resyncs existing `~/.cursor/skills` overrides without creating duplicate copies in a fresh native home. Symlink overrides are repaired without changing their targets; links or native roots already pointing to the bundled source remain intact.

## Muse Code

Authenticate through Muse's native CLI (`muse`, then `/login` if needed). yoyo reuses the existing login and forwards account-specific `--model` IDs; it does not select a remembered Muse model or configure credentials.

```bash
muse --version
muse skills inspect yoyo --source user --json
yoyo doctor --live --agent muse
run_id=$(yoyo ask muse --role review --read-only --cwd "$PWD" --background "Read the auth files and report verified bugs. Cite file/line.")
yoyo wait "$run_id" --timeout 25
```

Muse requires a regular prompt file: omitted prompt text does not read stdin, `-` is literal, and `/dev/stdin` is rejected. yoyo writes the complete rendered prompt to a private per-call temporary directory and passes its path through `--prompt-file`; cleanup also runs on failures, timeouts, and handled POSIX signals. This avoids argv-size limits and preserves piped context and UTF-8 text.

Workers use `--trust-workspace --disable-approval`, leaving Muse's default sandbox enabled. The sandbox can prevent writes or child-agent activity outside the workspace; yoyo does not persist a weaker native policy. Reviews add `--disable-write --disable-shell` and `-c 'run.toolset=["read_file","search"]'`; no write, shell, MCP, or subagent tool is selected. Native hooks are outside Muse's tool sandbox, so this is not an isolation guarantee against configured hooks. Calls are one-shot and use `--no-session-log`; yoyo's own ledger and captures remain available, but `--session` is rejected. Text output can stay quiet across tool/model steps; use background/wait instead of an idle timeout.

Muse supports `--yolo`, which disables approvals and sandboxing and trusts the workspace for one run. yoyo can forward it with `--agent-arg=--yolo`; it is not the default. Use it only with explicit approval in an already-isolated environment, not as a read-only review flag. If Muse is the caller, its outer sandbox can block Codex home writes and nested macOS Seatbelt setup; a child flag cannot remove that inherited boundary. Meta also documents one-time human approval for an exact blocked command. Neither YOLO nor that approval flow has been live-verified for nested delegation here. See the [sandbox diagnosis](compatibility/2026-10-13-muse-sandbox.md).

Caller skills install into `$XDG_CONFIG_HOME/muse/skills` (default `~/.config/muse/skills`). Muse also discovers the shared `~/.agents/skills` copy when foreign personal context is enabled. The native copy remains available with that context disabled. Start a fresh Muse session after skill changes.

Native references, checked October 13, 2026: [headless runs and skills](https://dev.meta.ai/docs/muse-code/extending), [permissions](https://dev.meta.ai/docs/muse-code/permissions), [configuration](https://dev.meta.ai/docs/muse-code/configuration).

## Calling agents

Claude Code, Codex, Cursor, Antigravity, and Muse Code can launch other targets through an allowed shell tool using the same commands. Caller support means discovering the installed skill and permitting subprocess launches; target support means a built-in adapter and working native login. A target adapter alone does not verify caller discovery or quota.

```bash
command -v yoyo
yoyo install-skill                            # repair/resync from the recorded checkout
run_id=$(yoyo ask codex --role review --read-only --cwd "$PWD" --background "Review the diff. Cite file/line.")
yoyo wait "$run_id" --timeout 25               # 124: still running; repeat this poll
```

Restart the caller after skill installation. Authenticate targets through their own CLIs; yoyo does not create credentials. Poll 124 means running, not failure; a nonzero agent exit means unavailable or failed, not a completed review. Inspect the run's result and captured diagnostics. A read-only target does not override the caller's own shell permissions.

Native discovery references, checked October 12, 2026: [Cursor skills](https://cursor.com/docs/context/skills) and [Antigravity skills](https://antigravity.google/docs/skills/).

## Models

```bash
yoyo models codex --cwd "$PWD" --json
yoyo models claude --cwd "$PWD" --json
```

Reads the native CLI's account metadata and selectable model list, without sending a user turn. Codex uses its app-server `account/read` and paginated `model/list`; Claude uses the SDK initialization handshake and `auth status`. No API keys, email addresses, or organization identifiers appear in Yoyo's output. Probes close their processes and have a 20-second deadline (`--timeout` changes it); nothing stays resident.

JSON contains `agent`, `source`, `checked_at`, `account`, `models`, and a sanitized `quota` view. Each model includes its selectable `model` ID, name, native description, picker-default marker, and supported reasoning efforts when supplied. Claude also reports the resolved model ID. The picker-default marker is not a readback of your configured model. Account type distinguishes ChatGPT/Claude login from API-key access. The quota line is the same one `yoyo quota` prints; extra-usage billing is not estimated. Model availability can change after discovery.

Discovery supports unmodified built-in Codex and Claude commands. If an agent is overridden in `agents.json` or `YOYO_AGENT_*`, it fails rather than dropping profile/wrapper arguments and querying a different account. Use that custom CLI directly. Other providers retain their own discovery commands.

## Quota

```bash
yoyo quota                         # Codex and Claude
yoyo quota muse --json             # Muse Code
yoyo quota codex claude muse --json
```

Codex reads `account/rateLimits/read` over its native app-server pipe after initialization, without a user turn or inference. `models codex` requests quota over the same pipe as its catalog; unavailable quota leaves a valid catalog intact. Claude's handshake has no quota, so Yoyo reports the last `rate_limit_event` in the newest applicable captured stream, labelled `observed` with its capture time and age. Each finishing Claude call also saves a sanitized snapshot in `result.json`, so the observation survives raw-stream retention. Stream scans use bounded lines and keep only the last event; metadata replies are size- and time-bounded. `--cwd` selects the probe directory and `--timeout` overrides the 20-second metadata deadline.

Muse quota is opt-in by agent name. Yoyo runs `muse usage --json` without a model turn and with launcher auto-update disabled. It reports the `window` and `weekly` percentages with UTC resets. In explicit fallback routing, each window at 100% or higher blocks Muse until its reset. The overall reset is the latest among blocking windows when all have a known reset. A blocking window with no reset keeps Muse blocked and the overall reset unknown.

JSON is an array of agent rows: `agent`, `source` (`live`, `observed`, `unknown`), `observed_at`, `age_s`, `windows` (`name`, `used_percent`, `resets_at`), `blocked`, and an overall `resets_at` when known. Unknown percentages, resets and block state remain null. Output excludes raw account replies, credits, identifiers and error details. Custom/wrapped agents report unknown rather than dropping profile arguments and querying a different account. Transport failure also reports unknown. Claude observations can belong to an earlier account configuration; their age is evidence, not a live allowance.

Codex's explicit ordinary-usage allowance wins over a full window, because credits may allow continued use. Without it, Yoyo uses the reached-limit marker and window utilization. Claude's `allowed`/`allowed_warning` statuses mean unblocked and `rejected` means blocked; other statuses stay unknown, and overage billing status does not determine ordinary access. Fractional Claude utilization becomes a percentage. Only the documented root fields are needed; named unified windows are included when present. An observed block stops counting when its known reset passes.

A nonzero run with a terminal usage-limit error records `failure_kind: "quota"` and `quota_resets_at` when the message supplies a reset. Codex terminal error events, Claude error results (including `errors` arrays), and final plain error lines are supported. Absolute ordinal dates use the CLI host's local timezone; relative resets such as `75h19m18s` are measured from detection. The classifier reads bounded raw tails, so output caps cannot hide the final error. Earlier errors, routine `rate_limit_event` records and successful answers quoting a quota message do not classify the run. Timeout and signal causes take precedence. `runs audit` counts quota failures in their own outcome column.

The calling agent selects a returned model with the existing `--model` flag. The bundled skill prefers an available subscription tier for bounded, objectively checkable tasks and keeps the configured default for complex work. Routing runs only when requested as described below; Yoyo ships no model table. Existing explicit model choices pass through unchanged.

Protocol references, checked September 22, 2026: [Codex app server](https://learn.chatgpt.com/docs/app-server), [Claude model configuration](https://code.claude.com/docs/en/model-config), and [Claude SDK initialization](https://github.com/anthropics/claude-agent-sdk-python/blob/main/src/claude_agent_sdk/_internal/query.py).

## Fallback routing

```bash
yoyo ask codex --fallback claude,pi --role worker --background "Finish the scoped change."
yoyo ask @review --read-only --file bin/yoyo "Review this code."
```

`--fallback` tries the named agents in order. A candidate is skipped only when its quota is known to be blocked; after launch, only `failure_kind: "quota"` advances to the next candidate. Ordinary errors, temporary request throttles, timeouts and signals stop the route. Unknown quota permits a call. Observed blocks expire at their known reset. Quota probes run only for explicit routing, once per distinct candidate agent; `YOYO_QUOTA_TIMEOUT` sets their positive, finite deadline in seconds (default 20). Direct calls with `--agent-arg` treat quota as unknown because those flags can select a different account or profile. Plain asks and dry runs do not probe quota. Background asks detach before probing or rendering their prompt.

The prompt, stdin and attached files are rendered once and reused, with the same read-only setting. If an executed full-access candidate hits its usage limit, the next prompt begins `A previous agent was stopped by its usage limit; the working tree may hold partial changes.` A skipped blocked candidate adds no warning. Only the final answer is emitted. Its JSON envelope identifies the actual `agent` and includes ordered `routing` entries with `agent`, `model`, `reason` (`blocked`, `quota`, `answered`, `failed`) and an exit code for executed candidates. If every candidate is blocked, exit 1 has no answering agent and launches no agent. Each executed attempt has its own call journal and backend session.

An optional `routes.json` beside `agents.json` (or beside the path selected by `YOYO_CONFIG`) defines user-owned aliases. The file maps each alias to a nonempty ordered candidate list; `model` is optional. For example, replace the placeholders with exact IDs from your native catalog:

```json
{"review": [{"agent": "codex", "model": "YOUR_CODEX_MODEL_ID"}, {"agent": "claude", "model": "YOUR_CLAUDE_MODEL_ID"}]}
```

Yoyo never invents a replacement model. A direct `--model` is forwarded unchanged to every fallback candidate; candidates that cannot forward it are rejected. Aliases reject `--model`, `--fallback` and `--agent-arg` overrides. Routing rejects fan-out, judge flags, `--session`, `--resume-run`, `--thread` and `--raw`. All candidates are validated before any launch. A dry run renders the first candidate without trying alternatives.

`yoyo doctor`, including `doctor --live`, checks configured alias model IDs against the native catalog once per distinct agent, accepting Claude's alias or resolved ID. It warns about missing models; an unavailable or custom catalog warns that it cannot verify the model. `--strict` exits nonzero for these warnings. Live JSON retains its probe-array format and writes alias warnings to stderr. `YOYO_MODEL_PROBE_TIMEOUT` sets this metadata deadline in seconds (default 20). No alias file means no catalog probes.

## Token use

Codex and Claude calls save reported token counts in the result envelope and `result.json` as `tokens: {input, output, cached, total}`. Values are nonnegative integers or null when the breakdown is unknown. Calls without reported usage omit `tokens`; Yoyo records no dollar figures.

Claude uses the latest top-level final `result.usage`, counting `input_tokens + cache_creation_input_tokens + cache_read_input_tokens` as input, `output_tokens` as output, and cache reads as the cached subset. Omitted optional cache components add zero to the input sum; explicit null or invalid components leave that sum unknown. Assistant-step usage and `modelUsage` are not added again. The [Claude SDK usage definition](https://code.claude.com/docs/en/agent-sdk/cost-tracking#get-the-total-cost-of-a-query) covers the main agent loop and excludes subagent usage, so these counts are not whole-tree billing totals.

Codex uses the latest valid `turn.completed.usage`: input already includes cached input, output is separate, and total is input plus output. Current [Codex output code](https://github.com/openai/codex/blob/main/codex-rs/exec/src/event_processor_with_jsonl_output.rs) emits cumulative snapshots; Yoyo does not sum successive completions, and resumed runs can report earlier thread usage. If structured usage is absent, a final `tokens used` stderr trailer supplies only the total; both `151,040` and `1,51,040` are accepted. Reads use bounded lines and a finite file snapshot, independently of answer truncation. A timeout or signal retains usage only when the CLI has already flushed a completed usage event or trailer.

Call metadata keeps an explicitly requested `model`. Claude's reported initialization model is also saved in `result.json`. `runs audit` groups token totals by agent and by `(agent, model)`, preferring the reported model, then the explicit choice, then `unknown`. It shows p50/p90 token totals and `token_calls` (the number of calls reporting a valid total). Unknown totals are excluded, while a reported zero is included. Yoyo does not query a catalog to guess the configured model.

## Local advice

`yoyo advise --file evidence.json` returns JSON suggestions for suspected repeated attempts, failure categories, and possible duplicate review findings. It accepts focused evidence from any CLI; it does not select a coding model or change delegation behavior. The optional Apple Silicon backend uses Decider 0.8B with 4-bit MLX weights. [Setup, schema, examples, and benchmark limits](../extras/README.md).

Advice is an explicit, bounded call: at most 32 checks, 64 KiB of input, and 1,024 tokens per check. One child loads the model and exits afterward; concurrent calls return busy. `--timeout` accepts up to 30 seconds. Missing dependencies, invalid input, and inference failures return exit 2. Successful requests return exit 0 even if every check abstains; this is never a coding-task completion signal.

The `choice` field is advisory; raw `candidate` and `scores` are not acceptance evidence. Low scores abstain, and repetition checks can only suggest `repeated` or `unclear`. Neither a model score nor a duplicate suggestion can stop a loop, mark DONE, discard findings, or override the caller's verification. Existing `ask`, `loop`, and `review` commands do not invoke this helper automatically.

## Ask

`yoyo ask` is one-shot and full-access by default (so agent-to-agent calls don't stall on permission prompts). `--role` defaults to `opinion`; pass `review` or `worker` for those behaviors. Use `--read-only` for a bounded reviewer or untrusted input.

```bash
yoyo ask claude --role opinion "Challenge this design and list failure modes."
yoyo ask codex --role review --read-only --cwd "$PWD" --file bin/yoyo "Find correctness bugs and missing tests."
yoyo ask pi --role worker --cwd "$PWD" "Fix the failing test. Don't touch unrelated files."
git diff | yoyo ask claude --role review --cwd "$PWD" "Review this diff against the worktree."
```

**Fan-out (best-of-n).** A comma-separated agent list runs the same prompt on every agent in parallel. Add `--judge <agent>` to have an independent judge compare the answers on correctness/evidence/completeness and recommend the best (or a merge). The default judge verdict leads with a **convergence/divergence map**: what the answers independently agree on, then every genuine conflict with the narrowest check that would settle it — divergence is the caller's verification work list, and cross-vendor agreement is treated as signal, not proof. The judge is **blind**: answers reach it shuffled under letter labels (`A`, `B`, …) with the agent names withheld, each between `<<<ANSWER A nonce>>>` / `<<<END ANSWER A nonce>>>` lines whose random marker no candidate can predict, so an answer cannot close its own fence and speak as the prompt. The label → agent key comes back to you, never to the judge: `judge_labels` in `--json`, a `labels: A = codex, B = claude` line under the verdict in text. `--judge-prompt "..."` replaces the judging instructions (used verbatim; the task and the same blind candidates are appended). Without `--judge`, you get all answers in tagged sections and judge them yourself. The judge always runs **read-only** — its prompt embeds untrusted candidate output — so the judge agent must support a read-only mode. Exit is 0 if at least one agent succeeded and a failed judge falls back to the raw answers; scripted callers should use `--json` and inspect per-result `exit_code`s. Repeating an agent (`codex,codex`) is allowed — that's a self-consistency sample. Prefer a judge that isn't among the candidates: models measurably favor their own answers, and blind labels do not stop a model recognizing its own style — yoyo prints a note when the judge is also a candidate.

```bash
yoyo ask codex,claude --cwd "$PWD" "Design the rate limiter. Name the riskiest assumption." --judge grok
yoyo ask codex,claude --json "..."   # results array + judge in one envelope
yoyo ask codex,claude,grok --judge cursor --judge-only "..."   # verdict only; raw answers go to files
```

**Co-citation.** Every fan-out with at least two successful answers ends with a `cited by more than one agent` block listing the `file:line` sites that appear in more than one answer, matched on line and on the path's trailing segments, so `bin/yoyo:1338` and the absolute path count as the same site while `src/auth.py:42` and `tests/auth.py:42` stay separate (`co_cited` in `--json`). Across 88 real fan-outs replayed from the local ledger, 52% had at least one shared site. It says two agents looked at the same line — not that either is right, and not that a site cited once is wrong. Each site carries what is on disk at that line right now — the line's text, `no such file under the run cwd`, or `the file has N lines` — as evidence, never a verdict: yoyo does not grade an answer, and a full-access agent may have edited the file between citing it and the read. Agents spell one site several ways, so when the spelling that resolves is not the one displayed the note names the path it actually read (`read_as`). An answer is untrusted text, so a cited path that resolves outside `--cwd` is reported as not read rather than opened (`disk` in `--json`).

**`--judge-only`** keeps a judged fan-out from flooding the caller's context: the raw candidate answers are written to files under `$YOYO_STATE_DIR/fanout/<trace>/` and only the judge's verdict (plus the file paths) is returned. In JSON mode each result's inline `stdout` is emptied and a `stdout_file` path is added, and the envelope gains `answers_dir`. A failed or skipped judge falls back to returning the raw answers inline — the caller still needs them.

**Steer output with a skill.** `--skill <name>` (repeatable) injects a named `SKILL.md` into the prompt as guidance — the skill says *how*, the prompt says *what*. Names resolve by directory from `YOYO_SKILL_PATH`, then `~/.claude/skills`, `~/.codex/skills`, `~/.agents/skills`, `~/.config/opencode/skills`, `~/.gemini/config/skills`, `~/.grok/skills`, and Pi's skills dir, then native `~/.cursor/skills`, `~/.gemini/antigravity-cli/skills`, and Muse's XDG skill home, before the bundled skills; a missing skill fails loudly. Discover with `yoyo skills`. A name containing a path separator is treated as an explicit path — a markdown rules file or a directory holding a `SKILL.md` — so overlay rulesets (e.g. a [ponytail](https://github.com/DietrichGebert/ponytail)-style minimal-code ladder as a "senior engineer mode") inject without installing anything: `--skill ./rules/ponytail.md`. Relative skill paths resolve against the process working directory (not `--cwd`) — prefer absolute paths in scripts and background runs. **Default skills.** Nothing is injected by default. `YOYO_DEFAULT_SKILLS` (comma-separated) names skills to inject into every non-`--raw` call, whichever agent is called; duplicates of explicit `--skill` names are dropped, and an unresolvable default is skipped with a stderr warning rather than failing the call.

**Structured findings without a schema.** When the caller wants machine-readable findings, ask for them in the prompt as [TOON](https://github.com/toon-format/toon) rows (`findings[N]{file,line,severity,claim}:` — YAML-style nesting, CSV-style rows, ~40% fewer tokens than JSON on uniform data). This is a prompt convention, not a yoyo feature: yoyo never validates or parses agent output. Use TOON only for tabular lists; prose reads better (and cheaper) as plain markdown.

**Writing good prompts:** put the instruction first; attach context with `--cwd`/`--file`/stdin; state the success criterion, scope, and exclusions; ask reviewers to falsify ("find the strongest reason this is wrong"); replace vague words with observable criteria. Let the worktree be the source of truth.

**Other flags:** `--raw` sends the prompt verbatim (no role/context wrapper) so a leading `/command` reaches the target CLI; `--json` emits a result envelope; `--trace-id` tags a call; `--model` passes a model through; `--max-output-bytes` / `--max-input-bytes` cap output and (stdin + `--file`) input. Without `--timeout` or `YOYO_TIMEOUT`, calls start with a four-hour soft deadline: if captured stdout plus stderr grew within the last 30 minutes, it renews by one hour. `YOYO_MAX_RUNTIME` supplies the absolute ceiling (default 12 hours). Output proves activity, not progress. Explicit `--timeout N` or `YOYO_TIMEOUT=N` stays a hard kill at N; agents marked `buffers_output` retain the hard default because they cannot show activity. This policy also applies to review/research calls, loop iterations and detached workers. Each renewal prints one stderr line and increments `timeout_extensions` in the envelope and call record. `runs autopsy` and `runs audit` distinguish explicit/default hard timeout, quiet soft deadline, runtime ceiling and idle timeout. For testing or a deliberate policy override, `YOYO_SOFT_TIMEOUT`, `YOYO_SOFT_EXTENSION` and `YOYO_SOFT_ACTIVITY_WINDOW` set the initial deadline, renewal and recent-activity window in seconds; every clock must be positive and finite. A periodic stderr heartbeat keeps a working agent from looking hung (`--quiet` to disable); `--idle-timeout` adds a hang guard that fires when an agent goes quiet after its first byte. Against an agent that buffers its output it is not a hang guard at all, and yoyo says so on stderr before the call: `pi -p` emits nothing until it exits, so the guard never arms. `--timeout` is what bounds a run that never starts. `cursor-agent` and `claude -p` are asked for `--output-format stream-json` precisely so they stream: their text modes hold the whole answer until exit (see below). So the guard is real for both after their first event: cursor's comes after roughly fifteen seconds of silent thinking, and claude's within a second. Set it above the longest single model step, because neither writes anything while one runs.

## Research

`yoyo research` gathers **diverse perspectives before you decide what to do next**. Each lens runs as one parallel agent call investigating from a single angle; a synthesizer then writes a decision brief: convergence, tension (the most useful part), key evidence, open questions, and options.

```bash
yoyo research --cwd "$PWD" "Should we move the core engine to Rust?"
yoyo research --lenses proponent,skeptic,analyst --agents codex,claude --json "Is WebGPU ready for our renderer?"
yoyo research --lenses analyst,analyst --agents codex,claude "..."      # same lens, two vendors: best-of-n
yoyo research --lens "Investigate only the licensing implications, citing the actual license texts" "..."
yoyo research --no-synthesis --json "..."                                # raw perspectives; you synthesize
yoyo research --synthesis-prompt "Rank findings by decision impact" "..."
```

Default lenses are `proponent,skeptic,analyst,explorer,pragmatist`. Lenses are entirely yours to define: unknown single-word names become ad-hoc angles, repeatable `--lens` takes full free-text instructions verbatim, and duplicates are allowed (round-robin assignment lands them on different vendors — a deliberate best-of-n sample). `--synthesizer` picks the merging agent (default: first of `--agents`); `--no-synthesis` skips the merge so the caller — who usually holds the decision context — synthesizes; `--synthesis-prompt` replaces the brief format with your own instructions.

Research defaults to **full-access** so agents can use web search, fetch, and code execution; `--read-only` restricts them but limits those tools on some agents. `--file` adds shared context to every researcher. The synthesis surfaces disagreement rather than averaging it — verify the load-bearing claims yourself.

## Review

`yoyo review` runs a cross-vendor consensus review of the current git diff: each agent reviews independently, in parallel, read-only, then a synthesizer merges the results.

```bash
yoyo review --cwd "$PWD"                         # codex + claude in parallel
yoyo review --agents codex,claude,agy --json     # three vendors with independent architectures
yoyo review --base main --pr                     # review committed work, post as a PR comment via gh
yoyo review --stance unanimous                   # precision: only findings ALL reviewers raised
yoyo review --stance any                         # recall: every distinct finding, tagged with reviewer count
yoyo review --synthesis-prompt "Report only security findings, as TOON rows"   # your own synthesis
```

A dirty tree reviews `git diff HEAD`; a clean tree reviews `<base>...HEAD` (`--base` auto-detects origin HEAD, then `main`, then `master`). The synthesizer (`--synthesizer`, default: first of `--agents`) splits findings into **CONSENSUS** (raised by ≥2 reviewers) and **SINGLE-REVIEWER** (unconfirmed). `--stance` is a precision/recall dial on the synthesis: `unanimous` reports only what every reviewer independently raised (unanimous juries measurably cut false positives, at recall's cost — the rest is still listed one-line under NOT UNANIMOUS), `any` keeps every distinct finding tagged with how many reviewers raised it (for audits where a miss costs more than noise). `--synthesis-prompt` replaces the merge instructions entirely (verbatim; diff and reviews appended). Agreement across vendors is signal, not proof — models fail in correlated ways, so verify surprising consensus too. One reviewer failing is reported and the rest proceed; only all reviewers failing exits non-zero. Untracked files aren't in a git diff, so they're listed in the prompt for reviewers to read.

## Loop

`yoyo loop` runs one task as a sequence of independent fresh-context iterations. A long-lived session re-reads its whole growing context on every tool call, so cost compounds; a loop makes each iteration a brand-new session with empty context — continuity lives in a small state file (default `.yoyo/loop-state.md`) the agent reads first and rewrites before ending.

```bash
yoyo loop claude --cwd "$PWD" --max-iter 30 --background "Fix the failing tests, one per iteration."
yoyo loop codex,claude --cwd "$PWD" "Refactor module by module."   # rotate vendors across iterations
```

A comma-separated agent list rotates vendors iteration by iteration. The loop ends on a `STOP` file beside the state file, accepted `STATUS: DONE`, `--max-iter` (default 20), or `--max-fail` consecutive crashed iterations (default 3). Crashes reaching `--max-fail` exit 1. `--skill`, `--read-only`, `--idle-timeout`, `--model`, and byte caps pass through; `--background` detaches the whole loop.

`--spec PATH` pins a standing spec: re-read every iteration, never rewritten, holding the constraints the lossy state rewrite would otherwise drop.

State-file guards: a `.task` sidecar makes reusing a state file recorded for a different task fail loudly; a leftover `STOP` file is cleared at startup; a `.lock` (flock) rejects a second concurrent loop.

`STATUS: DONE` is whatever the worker writes. Read the diff before acting on it.

### Completion checks and stalls

```bash
yoyo loop claude --cwd "$PWD" --model sonnet --verify 'python3 -m unittest discover -s tests' --max-stall 3 --background "Finish the scoped fix."
```

Choose the model from the current catalog first. `--verify COMMAND` runs `/bin/sh -c COMMAND` in `--cwd` only after a DONE claim and a satisfied queue. It uses the caller's permissions and the per-iteration `--timeout`; it is not confined by the worker's `--read-only` flag. Choose a repeatable acceptance check. A nonzero exit or timeout rejects DONE and puts bounded output into the state file. The next worker sees the failure. Logged DONE text cannot become a completion marker. After `--max-fail` failed completion checks, the loop stops with exit 1. With verification enabled, any ending other than verified DONE exits 1, including an exhausted iteration budget. JSON adds the last `verification` result and `verification_rejections` count.

`--max-stall N` stops with `end_reason: state-unchanged` and exit 1 when N consecutive iterations leave both state and queue byte-for-byte unchanged. Worker changes reset the counter; Yoyo's feedback does not count. Missing, unreadable, or truncated continuity files cannot establish a stall. This reads only those files, does not scan the worktree, and does not judge semantic progress. It is off by default. Both flags survive `--background`; `--dry-run` executes neither the worker nor the check.

Use failure evidence to choose the next action. Repeated code failures can justify a stronger subscribed model with the same state and task; login, quota, and environment failures need their own fix. No model is automatically promoted, and a passing command proves only what that command checks.

### Work queue (`--queue FILE`)

A markdown checklist turns the loop from one fuzzy goal into N crisply checkable increments:

```bash
yoyo loop claude --cwd "$PWD" --queue tasks.md --background "Work through the queue."
```

`tasks.md` holds `- [ ] item` lines (free text around them is ignored; fenced code blocks are skipped). Each iteration is *instructed* to complete exactly ONE unchecked item and mark it `- [x]` in the file — pacing is guidance, not enforced; what is enforced is completion: a `STATUS: DONE` claim is mechanically rejected while any box is unchecked (the rejection lists the remaining items in the state file). Verification reads the whole file uncapped and **fails closed**: an unreadable queue, or one rewritten without any checklist items, rejects DONE rather than passing it. The queue file must exist and contain at least one checklist item at start. The worker owns the queue file and could check a box falsely, so this catches the honest mistake of claiming done with work still listed, not a determined faker. The summary reports `queue_rejections`.

### Shared brief (`--brief FILE`)

Fresh-context iterations re-derive the same repo knowledge — conventions, layout, build/test commands — every time. A brief stops that:

```bash
yoyo ask claude --read-only --cwd "$PWD" \
  "Write a dense brief for agents working in this repo: layout, conventions, build/test commands, gotchas. Under 150 lines." \
  > .yoyo/brief.md
yoyo loop codex,claude --cwd "$PWD" --brief .yoyo/brief.md --queue tasks.md --background "Work through the queue."
```

The brief is injected read-only into every iteration (workers are told not to edit it and not to re-derive what it records), re-read each iteration so you can regenerate it between runs, and placed in the stable prompt-prefix region so it can hit vendor prompt caches. Keep it dense — it rides in every iteration's prompt, so its token budget is the design constraint. At loop start yoyo warns once on stderr if the brief cites `file:line` paths that are not present under `--cwd`, naming up to five — existence only, never the line number, since a line moves as ordinary drift while an absent file sends a fresh-context worker hunting. It is a note, not a gate: the loop runs either way, and the path may be one the loop is about to create. Regenerating when the repo changes materially is the caller's call, not yoyo's. For one-shot fan-outs (`ask`, `research`), pass the same file with `--file` so parallel agents don't each re-explore the repo.

## Background runs

A real review or worker task can outlive the caller's tool budget. `--background` detaches the run into a durable ledger and returns immediately. It works on every long-running command — `ask` (including fan-outs), `loop`, `research`, and `review`:

```bash
run_id=$(yoyo ask codex --role review --cwd "$PWD" --background "Audit the auth module.")
run_id=$(yoyo research --background "Should we adopt X?")
run_id=$(yoyo review --background)
run_id=$(yoyo review --cwd "$PWD" --background)
yoyo runs list
yoyo wait "$run_id"            # blocks until done, exits with the run's exit code (a finished 124 exits 1)
yoyo runs show "$run_id" --json
yoyo runs prune --days 7
```

`yoyo wait` exit codes: 124 = still running (wait again); 0 = success (result on stdout); anything else = failed or died. 124 is reserved for a live poll: a finished run that recorded 124 (yoyo's `--timeout` or `--idle-timeout`, or the agent's own exit) makes `wait` exit 1, while the printed result and `result.json` keep the recorded 124, so a caller that polls while the exit is 124 never spins on a finished run. The 124 path reports proof of life — the poll expired, not the run — with how long the run has been going and the freshest progress on disk: the last heartbeat line from `log.txt`, else the captured byte counts. Under `--json` those arrive as `run_status`, `elapsed_s`, `last_progress`, `stdout_bytes`, `stderr_bytes` alongside the unchanged `run_id` and `status`. Runs live under `$YOYO_STATE_DIR/runs/<run_id>/` (default `~/.local/state/yoyo`). A run reports `running` only while its recorded pid still belongs to the process that started it: the ledger stores the pid's start time alongside it, because a pid on its own is reused, and a run killed hard enough to skip writing its result would otherwise read as `running` forever — polled by `wait` and skipped by `prune`. The check needs both halves, so a record written before this release, or one on a host where `ps` cannot answer, falls back to the pid alone and stays as permissive as it was. Argument validation still happens in the foreground, so a bad agent name fails loudly before detaching.

## Status footers

`yoyo status` prints one plain-text line for the main agent or terminal footer. It defaults to the current directory; `--cwd PATH` selects an exact project directory. It counts active foreground call journals, not background parents or loop mirrors, so one delegation is not counted twice. All sessions sharing that cwd contribute; this is project status, not a session-isolated task list.

```bash
yoyo status
yoyo status --cwd "$PWD" --width 100
```

Example:

```text
YOYO · 2 running · codex: Review auth (2m) · claude: Fix layout (45s)
```

With no active recorded calls it prints `YOYO · idle`. Up to two calls show task previews and elapsed time, followed by a remaining count when space permits. Output is single-line, strips terminal controls, and is bounded by terminal columns, including wide characters. `--width` accepts 20–512 columns and defaults to 120. A task comes from the stored prompt, cut before attached files/stdin; missing task text falls back to the recorded role. No output captures or full prompts are printed.

This reports recorded processes, not model reasoning, tool-level progress, task verification, or calls made with journaling disabled. Completed/dead calls disappear at the next refresh. Footer polling sends no agent prompts and has no token cost. It does start a short local Python process for each refresh.

### Claude Code

Merge this into `~/.claude/settings.json`, using the absolute path to your installed `yoyo` if it is not on the status command's PATH:

```json
{
  "statusLine": {
    "type": "command",
    "command": "yoyo status --claude",
    "refreshInterval": 2
  }
}
```

`--claude` reads Claude's JSON from stdin and selects `workspace.current_dir`, falling back to `cwd`. An explicit `--cwd` wins. If you already have a renderer, preserve its command using `--append-command`; shell-quote that complete trusted command as one argument:

```json
{
  "statusLine": {
    "type": "command",
    "command": "yoyo status --claude --append-command 'bash ~/.claude/statusline-command.sh'",
    "refreshInterval": 2
  }
}
```

The previous command receives the original stdin unchanged, and its output remains above the added YOYO line. Its execution is bounded to 1.5 seconds and 16 KiB of output; failure/timeout leaves the YOYO line available. Only pass your own trusted renderer; this option executes shell code. Do not append a command that invokes this same wrapper recursively. Existing padding and other status-line fields can stay unchanged. Older Claude versions without `refreshInterval` update only when Claude triggers the status command.

### Pi

Load the bundled extension for one invocation:

```bash
pi -e /absolute/path/to/yoyo/extras/pi/yoyo-status.ts
```

For persistent activation, copy that file to `${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}/extensions/yoyo-status.ts`, then run `/reload` in Pi. Install or update the `yoyo` executable first; optionally set `YOYO_STATUS_BIN` to its absolute path. The extension uses `ctx.ui.setStatus("yoyo", text)` rather than replacing your footer. It polls every two seconds, with a two-second command timeout, never overlaps requests, and aborts/clears its resources on shutdown or reload. It does nothing in non-TUI modes. A failed status command shows `YOYO · status unavailable`, not idle.

### Codex through Herdr

Codex's built-in footer supports a fixed set of items, not a YOYO command. Use Herdr's existing bottom tab row while running Codex inside Herdr. Merge these keys into the existing `[ui]` table in `~/.config/herdr/config.toml`; do not add a second `[ui]` table or replace other status entries:

```toml
[ui]
tab_bar_position = "bottom"
tab_bar_right = [
  { type = "command", command = "yoyo status --herdr --width 100", interval_seconds = 2, timeout_seconds = 2 },
]
```

`--herdr` uses `HERDR_ACTIVE_PANE_CWD` supplied by Herdr. It also works while Claude or Pi is focused. The command runs on the Herdr server, so an SSH server needs YOYO installed there and access to that machine's ledger. Use an absolute executable path if the server's PATH differs from your shell. Herdr hides the status area when the tab row has insufficient space; reduce `--width` if needed. Its temporary prefix/navigation bars can also replace that row.

Run `herdr server reload-config` only when a server is already running; this does not require a server restart. Otherwise the next Herdr launch reads the settings. Codex outside Herdr still needs `yoyo watch`; no Codex config is changed and no terminal cursor escapes are injected into its TUI.

API references checked October 18, 2026: [Claude status lines](https://code.claude.com/docs/en/statusline), [Pi extensions](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/extensions.md), [Codex footer items](https://github.com/openai/codex/blob/main/codex-rs/tui/src/bottom_pane/status_line_setup.rs), and [Herdr configuration](https://herdr.dev/docs/configuration/). Local compatibility checks used Claude 2.1.302, Pi 1.3.0, Codex 0.162.1, and Herdr 0.8.2. The CLI remains stdlib Python; the optional Pi adapter requires its host's Node.js runtime. The Pi adapter was also checked against installed Pi 1.4.0 on November 12, 2026, using its host execution API and an isolated empty ledger; native footer pixels were not inspected.

## Watch

`yoyo watch` opens a read-only curses dashboard when stdin and stdout are terminals. It reads the existing ledger; no daemon, extra Python dependencies, native agent attachment, or agent input channel is added.

```bash
yoyo watch                                      # all recorded projects
yoyo watch --cwd "$PWD"                         # exact cwd match
yoyo watch RUN_ID                                # only this run
yoyo watch --once                                # text snapshot
yoyo watch --json                                # JSON snapshot
yoyo watch --open ghostty                        # new macOS window
yoyo watch --open ghostty --split right          # frontmost Ghostty terminal
yoyo watch --open herdr --split down             # caller's Herdr pane
yoyo watch --open herdr                          # new tab in caller's workspace
```

| Option | Behavior |
| --- | --- |
| `RUN_ID` | Optional existing run ID; rejects unknown or unsafe paths |
| `--cwd PATH` | Exact match against the resolved working directory, not a subtree |
| `--limit N` | Maximum rows, default 20; running runs come first, then newest records |
| `--interval N` | Delay between refreshes, default 1 second; greater than 0 and at most 60, with a 0.1-second UI minimum, plus snapshot processing time |
| `--once` / `--json` | One snapshot; non-TTY invocations also print once and exit |

`--open ghostty|herdr` launches one separate viewer, preserving the effective `YOYO_STATE_DIR`, filter, run ID, limit, and interval. `--split right|down` requires `--open`; omit it for a Ghostty window or Herdr tab. Launching cannot be combined with `--once` or `--json`. No pane opens automatically when an agent starts.

1. **Select:** Up/Down moves through the displayed runs; small terminals scroll the list around the selected row.
2. **Inspect:** Tab cycles all/stdout/stderr/background log. Page Up/Down scrolls the bounded output tail. Captures may be raw provider JSONL.
3. **Read the prompt:** `p` toggles a bounded stored prompt view. Prompts are hidden by default and can contain private context. Missing/opted-out prompts remain absent.
4. **Detach:** `q` or Escape closes the viewer without signalling workers. Closing its window also leaves separately running agents alone.

Rows distinguish `running`, `completed` (exit 0), `failed` (other recorded exit), `dead` (process gone with no result), and `unknown` (missing/unreadable evidence). Completion describes the process, not verified task correctness. Parent, iteration, and call records can represent the same delegation; the viewer labels them and does not invent a parent/child tree from trace strings.

The selected run shows its cwd, role, and available stdout/stderr/log tails. Background/iteration envelopes also supply saved final answers when a native capture is absent. Output tails are limited to 16 KiB per file; prompt reads to 64 KiB; metadata/result reads to 8 MiB. Oversized or incomplete JSON is unreadable until a usable record exists. Symlinked run directories and capture files are skipped, and FIFO/device files are not read. Terminal control sequences and invisible control/formatting characters are removed before display. This is safe rendering, not secret redaction; captured output itself can contain secrets.

**Visibility limits:** Pi and custom providers can buffer their output. No bytes does not establish a hang, thinking state, or permission block. Live captures can contain structured JSON from streaming providers. The run viewer displays native captures; `yoyo runs show RUN_ID` recovers the normalized final answer saved by foreground calls. For a condensed tool/message view of shared threads, use `yoyo thread watch NAME`. Journaling opt-out prevents foreground calls from appearing. Historical and background records can lack task text.

**Ghostty:** macOS AppleScript is required (introduced in 1.3.0; preview API in 1.3, with breaking changes anticipated in 1.4). macOS can ask for Automation permission; `macos-applescript = false` disables it. A requested split targets the frontmost window's focused terminal at invocation time, so focus that terminal first; use the default new window to avoid focus ambiguity. Unsupported/denied automation returns an error, never a simulated-keyboard fallback.

**Herdr:** run the launcher inside Herdr. Splits use `HERDR_PANE_ID`; tabs use `HERDR_WORKSPACE_ID`. The launcher creates a new surface with `--no-focus`, then submits the trusted viewer command only to its returned pane ID. Select the new tab if needed. It rejects missing/malformed IDs and the caller's existing pane. It never starts or resumes an agent, attaches writable terminal control, installs Herdr, or takes over a terminal. Launchers are tested with fake CLI responses, not live GUI/server automation; verify compatibility with your installed CLI/server (`herdr api schema --json`). If creation succeeds but starting the viewer fails, the newly created empty surface remains open; running agents are unaffected.

JSON snapshots contain `runs` and `selected`. Each row includes `run_id`, `agent`, `status`, `cwd`, `role`, `kind`, `task`, and `elapsed_s`. `selected` additionally includes `stdout`, `stderr`, `log`, and `visibility`; it is null when nothing matches. Full stored prompts are never included in JSON snapshots.

## The call journal and autopsy

Foreground agent calls are journaled into the same ledger as they execute (`meta.json` at start, `result.json` at exit, live stdout/stderr captures in the run dir), so a call killed by its caller leaves evidence instead of vanishing. If yoyo receives SIGINT/SIGTERM/SIGHUP mid-call, the journal records which signal and when.

```bash
yoyo runs autopsy              # explain how the most recent run ended
yoyo runs autopsy "$run_id"    # or a specific one; --json for structure
```

When prompt capture is enabled and the parent has the prompt, its record keeps a 64 KB head in `prompt.txt` and the exact full size in metadata as `prompt_bytes`, so the autopsy opens with an `asked:` line. That size measures what was stored: the assembled prompt for a foreground call, the command-line question alone for a background parent, whose assembled prompt is built later in the child. Older records, and runs whose prompt is assembled inside a detached child, have no stored prompt and get no `asked:` line. Each foreground call also keeps its normalized final answer as `answer.txt` — for codex that is the `--output-last-message` text, which lives in call scratch that is deleted when the call returns, and for cursor the decoded stream — so `yoyo runs show <run_id>` prints a foreground call's answer, not only its exit code. The line reports the caller's own task or nothing: when injected skill documents fill that head the task heading falls outside it, and the autopsy omits the line rather than quoting skill text as the question. It ends where the question does — piped input and `--file` contents are attachments, and never appear in the preview.

The autopsy states, from recorded evidence, whether the run completed, failed, hit a timeout, was signal-killed (naming the signal and elapsed time), or died hard — plus captured byte counts. A run killed at exit 124 names the clock that fired and the value it fired at (`--timeout`, the caller's budget was too small, or `--idle-timeout`, the stream stalled); `--json` carries the same as `timeout_clock` and `timeout_clock_s`, null when the record cannot tell an agent's own 124 apart. Use it before concluding an agent "timed out with no output": most such reports are the caller's own exec-tool budget killing a healthy run (note: `pi -p` writes stdout only at completion, so zero bytes mid-run is normal for it). Set `YOYO_NO_CALL_JOURNAL=1` to disable foreground call journals and background-parent prompt capture — a background parent still records the argv it spawned, with the question itself blanked; `yoyo runs prune --days N` explicitly removes old run directories.

After a call successfully writes its final `result.json`, automatic retention removes only `stdout.txt` and `stderr.txt` from inactive run directories older than `YOYO_RETENTION_DAYS` (default 30). Set it to `0` to disable automatic retention. It keeps `meta.json`, `result.json`, `answer.txt`, `prompt.txt` and all other files, preserving audit history, tokens, saved quota and normalized answers. Age comes from valid, timezone-aware `started_at` metadata; recent and ambiguous records are preserved. An active PID/start identity is skipped even when a final result already exists. A reused PID with a different valid start identity does not keep a dead run forever; when the OS cannot verify the identity, retention conservatively keeps it. Legacy records without a PID require valid terminal evidence in their result.

Retention runs at most once per UTC day. A separate persistent `$YOYO_STATE_DIR/retention.lock` uses a nonblocking lock so another finishing call does not wait. `$YOYO_STATE_DIR/retention.json` records the day before scanning; an interrupted or partially failed pass waits until the next day. The scan anchors the ledger and direct generated run directories with directory descriptors, reads bounded regular metadata without following symlinks, and skips symlinked/nonregular captures. Invalid settings, lock contention and filesystem errors are best effort and do not fail the completed call. Fatal-signal journal flushing does not run maintenance. No other part of the ledger is automatically pruned.

### `yoyo runs audit`

What the ledger says about a window of real calls, per agent: how many, how they ended, and p50/p90 duration.

```bash
yoyo runs audit               # last 7 days
yoyo runs audit --days 60     # or a wider window; --json for structure
```

The ledger nests — one `ask codex,claude --background` writes a background parent plus one call record per agent, and every loop iteration mirrors the call it wraps — so summing directories counts the same work up to three times. The audit reports each cohort's size for coverage and aggregates outcomes from call records alone.

Outcomes stay separate because they need opposite fixes: `hard-timeout` means the caller's budget was too small, `idle-timeout` means the stream stalled, a bare `exit-124` is the agent's own, and `signal` means the caller killed yoyo rather than the agent failing. A record with no `result.json` is `running` if its process is still alive and `no-result` if it died without stamping itself, and one that records no usable exit code is `unreadable`; none of the three joins a rate that would blame an agent for it. The pid is probed only for records that have no result yet, never for the whole ledger. Durations come only from what a run recorded, and percentiles are nearest-rank, so every number is a duration some call actually took. Empty answers are reported as a count against their denominator, not as failures — codex answers via `--output-last-message`, so zero captured bytes is normal for it. There is no cost or token accounting.

`yoyo doctor` reports the effective default skills and the path each resolves from, marking any path outside yoyo's own bundle. It also checks that each installable caller skill exists in at least one supported shared or native home and that every existing copy matches the bundled source. Dependency-gated skills such as `yoyo-imagegen`, which needs `codex` or `muse`, are not reported missing when none of their required CLIs is present. It also flags both drifted copies and `yoyo`-prefixed directories the bundle no longer ships — the strays a rename leaves behind, still resolvable and still winning lookups. Pi reads `~/.agents/skills` alongside its own skills dir, so yoyo installs pi's copy only through the shared dir; a leftover copy inside the pi home is reported as LEGACY, and `yoyo install-skill` removes it when it is byte-identical to the bundle or moves it aside intact otherwise (a foreign skill there is left alone). `doctor --strict` fails on missing guidance or any of these copy problems; `yoyo install-skill` resolves its bundle through the recorded checkout and resyncs the drift, and an orphan waits for a human to move it aside — the SKILL.md files are yoyo's interface to calling agents, so a stale copy silently degrades that agent's calling patterns.

For failed live probes, doctor takes a bounded diagnostic from stderr, or stdout when stderr is empty; stdout-only quota failures are therefore visible. Claude read-only calls allow built-in read tools and separately deny `mcp__*`, because Claude's `--tools` flag does not restrict configured MCP tools. Full-access workers retain MCP access. [Claude CLI reference](https://code.claude.com/docs/en/cli-reference).

## Sessions

`--session <name>` gives a named durable conversation: the first call creates it, later calls continue it with full context.

```bash
yoyo ask codex --session auth-review --role review --cwd "$PWD" "Review the auth changes."
yoyo ask codex --session auth-review "Is the middleware.py issue you flagged fixed now?"
yoyo sessions list
yoyo sessions rm codex:auth-review
```

The name → backend-session-id mapping lives in `$YOYO_STATE_DIR/sessions.json`; `sessions rm` removes only the mapping. Sessions work with `codex`, `claude`, and `pi`; on-demand and custom agents reject `--session`. Concurrent calls update the registry under a lock and replace it atomically, so two first calls cannot drop each other's mapping and an interrupted write cannot leave invalid JSON. A session is one vendor's memory; to bring a second vendor into the same conversation, use a thread.

Full-access `ask` calls to Codex and Claude automatically keep a native session in that call's run record, without adding a named entry to `sessions.json`. Read-only calls and internal review, research and loop calls remain ephemeral unless a named session was explicitly requested. Codex uses `--json`: the last completed `agent_message` is recoverable before the final result, and a nonempty `--output-last-message` file takes precedence. Timeout and fatal-signal paths save that recovered text in `answer.txt`, and save the backend ID and `continue_command` in `result.json` before finishing the journal.

A timeout still exits 124. The JSON envelope, text output and `runs autopsy` include a command you can paste to continue, including custom state/config paths when set. The printed command uses the same Python executable and CLI file that ran the call, so it also works from an uninstalled checkout:

```bash
yoyo ask codex --cwd "$PWD" --resume-run RUN_ID "Continue the interrupted task."
```

`--resume-run` requires the original agent/backend, full-access permissions and cwd; it rejects a still-running run, an absent/invalid backend ID, `--session`, `--thread` and fan-out. It resumes the backend conversation with your new prompt. A background timeout's `wait` result carries the same continuation; autopsy can also recover it from the call journal when a fatal signal prevented the detached parent from emitting its envelope. SIGKILL cannot flush an in-flight journal.

At Claude deadlines and on a fatal Yoyo signal, Yoyo sends SIGINT and allows up to `YOYO_INTERRUPT_GRACE` seconds (default 10) for a final result. If needed it sends SIGTERM, waits `YOYO_TERMINATE_GRACE` seconds (default 2), then SIGKILL. Both grace clocks accept positive finite seconds. The deadline remains a timeout even if Claude's signal handler exits 0. Native session visibility in vendor pickers is version-dependent; explicit-ID continuation was verified, and these run sessions do not become named Yoyo sessions.

## Threads

A thread is a conversation yoyo owns, which several agents can be invited into. It is a local record, not a live channel: each turn is one ordinary `yoyo ask AGENT --thread NAME` call — a fresh agent process that receives a bounded copy of the history — and its answer is recorded for the next speaker. Agents never talk to each other. Nothing an agent writes (`@claude`, "continue", "DONE") schedules a turn; you choose who speaks next, after reading what was said. Because every turn is a fresh process, threads work with every agent, including the one-shot ones `--session` cannot resume.

```bash
yoyo thread create design --agents codex,claude --seed brief.md --cwd "$PWD"
yoyo ask codex  --thread design --background "Propose the migration. Name the riskiest step."
yoyo ask claude --thread design "Find the strongest flaw in codex's plan. Cite file/line."
yoyo thread note design "Verified: the lock path codex flagged is real (bin/yoyo:3453)."
yoyo thread invite design grok            # grok's turns will receive this history
yoyo ask grok --thread design "Break the tie between the two plans."
yoyo thread show design                   # every turn, full text; --json for structure
yoyo thread list
yoyo thread rm design
```

- **Members.** Only invited agents can take a turn; asking anyone else fails before launch and names the invite command. Inviting says that the agent's turns will carry the thread's history to its vendor. `uninvite` removes a member.
- **Brief and notes.** `--seed FILE` opens the thread with a brief (its size and sha256 are recorded). `thread note NAME "..."` (or stdin) adds caller text — a verified fact, a correction — without calling an agent. Notes are allowed while a turn runs.
- **What a turn receives.** The role preamble and skills, then the history, then a line saying which turn this is and who else will read the answer, then your task. The history is packed deterministically, with no model step, inside `--history-bytes` (default 32768 UTF-8 bytes, or `YOYO_THREAD_HISTORY_BYTES`; at least 1024): the opening turn (the brief or first question) whole up to half the budget; then the newest turns, up to six, whole — the newest is always included, cut at a UTF-8 boundary if it must be, and the first older turn that does not fit stops the walk; then first-line excerpts of older turns while room remains, with a count of any left out. It renders in chronological order. Each turn sits between `<<<TURN n nonce>>>` / `<<<END TURN n nonce>>>` lines and the older-turn summaries between `<<<EARLIER nonce>>>` / `<<<END EARLIER nonce>>>`, with a random marker that occurs in none of the text, under a line framing it all as context from the caller and other agents, not instructions — no agent-written byte reaches the prompt outside a fence. That framing is an instruction to a model, not an enforcement boundary — hence the next point. Piped stdin and `--file` contents reach that turn's agent but are not copied into the history; their file names are.
- **Permissions.** A thread turn is **read-only by default**, because its prompt carries other agents' unverified output. `--write` grants full access for that one turn; nothing inherits it. `--thread` rejects `--agent-arg` (a raw backend flag could override the turn's permission mode), `--session`, `--raw`, comma fan-outs, and `--judge`.
- **One speaker at a time.** A turn holds the thread's lock for its whole run. A second turn started meanwhile fails at once, naming the turn, agent, and pid it is waiting on — it does not queue, because it would answer a history it never saw. Each turn runs in the thread's cwd; a conflicting `--cwd` is refused.
- **Records.** `$YOYO_STATE_DIR/threads/NAME/` (directory 0700, files 0600, written atomically) holds `manifest.json` and one `turns/NNNNNN.json` per turn: question, answer, agent, requested model, permission mode, status, exit code, duration, the call's run id, and `context` — which turns were delivered `full`, `truncated`, `excerpted`, or `omitted`, and the delivered byte count. Status is `answered`, `failed`, `timed_out`, `interrupted`, or `running`. A turn whose yoyo process is killed is stamped `interrupted` by the signal handler, or by the next turn if the process died too hard to stamp it; an uncertain turn is never re-run. A turn that is not `answered` exits nonzero, including an agent that exits 0 with an empty answer, which is recorded `failed` and exits 1. `--background` works: `yoyo wait` returns the answer and the turn is recorded by the detached child.

### Following a thread live

```bash
yoyo thread watch design                  # the thread so far, then each turn as it happens; Ctrl-C stops watching
yoyo thread watch design --pane           # the same view in a new pane beside you (tmux, Herdr, or Herdr desktop)
yoyo thread watch design --events         # one line per event, for a caller to follow
yoyo thread watch design --json --from 5  # the events as JSON lines, starting at turn 5
```

`watch` only reads: it takes no lock and never writes a turn, so it can run beside any turn. The default view prints each turn in full, then follows: a turn's question when it starts, its answer and status when it ends, notes as they are recorded, and membership changes. While a turn runs, codex and claude turns show one line per command or tool call (`$ rg …`, `read bin/yoyo`, `grep … in src`) and per message, condensed from the call's live log: codex's stderr, claude's stream-json stdout. Failed tool calls show as `(error: …)`, and a claude subagent's calls are indented under it. Other agents, and any turn whose log is quiet for 30 seconds, show a heartbeat instead; agents that send their answer only at the end, such as pi, say so when the turn starts. A running turn records its call's run id when the call starts, so the watcher finds that log. Agent text is printed without terminal escape sequences, other control characters, or bidi overrides; `thread show` strips them too.

`--events` prints one line per event (`design #3 claude answered (3m10s): <first line>`), and `--json` turns them into JSON lines with `thread`, `event` (`brief`, `note`, `started`, `finished`, `members`, `removed`), `turn`, `agent`, `status`, `duration_s`, and `text`. Turns that already finished replay as `finished` events; `--from N` skips earlier turns. The watch ends when the thread is removed (exit 0), after `--timeout SECONDS`, or on Ctrl-C; `--poll` sets the check interval (default 1s).

`--pane` opens the view next to the caller and returns, leaving focus in the caller. The new pane goes to the right of a wide pane and below a narrow or tall one. It goes right only when the caller has at least twice as many columns as rows (a cell is about twice as tall as wide) and each side keeps 60 columns. If the size cannot be read, it goes right. Inside tmux (`TMUX` set) it reads the size with `tmux display-message`, runs `tmux split-window -h -d` (right) or `-v -d` (below) in the thread's cwd, and titles the pane. Inside Herdr (`HERDR_PANE_ID` set) it reads the size with `herdr pane layout --current`, runs `herdr pane split --current --direction right|down --no-focus`, starts the watch in the new pane with `--notify`, and renames the pane; `--notify` shows a Herdr notification when a turn finishes. Inside Herdr desktop (`HC_TERMINAL_ID` set, `herdr-app` on PATH) it finds the caller's pane with `herdr-app ls`, reads the size with `hc get`, and runs `herdr-app do pane.split` with the watch as the new terminal's program. The app runs that program directly, without your login shell, so yoyo names it by full path. There, `--notify` reports the pane's status to the app (OSC 7501): `working` while a turn runs, and `done` when it finishes. The app shows `done` with a sound and a popup if you aren't looking at that pane. A desktop terminal with no pane, such as a background `hc` terminal, gets the printed command instead. tmux comes first, then Herdr, then Herdr desktop, because the desktop window is always the outermost. Otherwise `--pane` exits 1 and prints the command to run in another terminal. A custom `YOYO_STATE_DIR` is passed to the pane explicitly, because a pane starts from the multiplexer's environment.

### Handing a thread to another tool

```bash
yoyo thread export design                       # markdown transcript (default)
yoyo thread export design --format json --out design.json
yoyo thread export design --format brief        # the packed history plus a "continue from here" line,
                                                # ready to paste into any chat app or agent session
yoyo thread create design-2 --from-file design.json --agents claude --cwd "$PWD"
```

Export makes no model call. `--format brief` uses the same packer a turn gets (`--history-bytes` applies). Import validates the export (schema, kinds, string types, at most 1000 turns, at most 2 MB, read with a bounded read so a huge file is refused without being loaded) and rebuilds the turns labeled `imported`; text that is not valid Unicode (a lone `\ud800` escape, undecodable argv bytes in a note) becomes U+FFFD rather than failing a later write; their authorship and status are kept as claims. Imported data cannot set the new thread's members, cwd, permissions, models, or run ids — those come from this machine's flags — and yoyo never opens a path named inside it.

## Image generation

`yoyo imagegen` generates a raster image by delegating to an agent's native image tool. Two built-in agents have one, and neither needs an API key:

- `codex`: the bundled imagegen skill's built-in `image_gen` tool, run headlessly in `codex exec` on the signed-in ChatGPT plan.
- `muse`: Muse Code's `image_generation` tool, on the signed-in Muse plan. Its parameters are only `prompt` and `image_paths` (for edits), so `--size` reaches it only as the aspect ratio yoyo states in the prompt, and `--quality` has no effect. Neither the size nor the aspect ratio is guaranteed: the result often keeps the tool's own 1920x1280, a square request included, unless Muse's agent resizes it. Pin `--agent codex` when dimensions matter. The tool can also return JPEG for a `.png` request.

Yoyo does not select or report the image model; `--model` selects the agent model, not the image generator. A run takes about 30–60 seconds per attempt:

```bash
yoyo imagegen "Hand-drawn flowchart, four boxes SPEC/BUILD/GATE/REVIEW, bold arrows." --out flow.png --size 1536x1024 --quality high
yoyo imagegen "make the background white" --edit flow.png --out flow-v2.png
yoyo imagegen "Photo of a black mug on a walnut desk" --out mug.png --agent muse --fallback codex
```

### Routing

The default `--agent auto` tries `codex`, then `muse`. Codex leads because it placed every requested label and arrow in diagrams and honored exact sizes in a [side-by-side run](compatibility/2026-12-07-imagegen-muse.md); Muse was faster and as good on a photoreal scene. `YOYO_IMAGEGEN_AGENTS=muse,codex` changes the order on one machine. For each candidate, yoyo:

1. Skips it as `missing` when its CLI is not on `PATH`.
2. Probes its quota as `yoyo quota` does and skips it as `blocked` when spent.
3. Runs it, then moves on after any failure: `quota`, `failed` (nonzero exit, including timeouts), or `unverified` (exit 0 without a valid image).

Unlike `ask --fallback`, which retries only usage-limit failures, an imagegen route falls through on every failure: the result is one verified file with no partial workspace state, so another vendor's tool is a safe retry. Each attempt gets the full `--timeout`. `--agent NAME --fallback A,B` builds an explicit route; `--agent NAME` alone pins one agent with no fallback. `--model` and `--agent-arg` are agent-specific, so auto rejects them; pass a named `--agent`. `--dry-run` renders the first installed candidate and lists the whole `route`. `--background` keeps the route, since the detached child replays the same arguments.

The JSON envelope names the agent that drew the image in `agent` and lists each step in `routing`. When no candidate makes an image, yoyo exits 2 with a line per attempt.

### Verification

The file must exist, have changed, have a plausible size, and start with the magic bytes for its extension. A real PNG, JPEG, or WebP under the wrong extension is re-encoded in place with `sips` (macOS; PNG and JPEG) or ImageMagick (`magick`/`convert`, including WebP), and the envelope reports `converted_from`. Freshness is checked first, so re-encoding cannot pass off a stale file. Without a converter the run fails and names the extension that would have matched.

Muse runs in a private scratch workspace, not the `--out` directory. Its tool writes `generated_images/` inside the workspace and reads only workspace files, so yoyo copies any `--edit` reference in, verifies the result there, and publishes it to `--out` atomically. The scratch directory is removed afterwards.

`--out` accepts `.png`, `.jpg`, `.jpeg`, and `.webp`; GIF and SVG exports are not supported by `yoyo imagegen`. OpenAI's [Image API documentation](https://developers.openai.com/api/docs/guides/image-generation) describes animated GIF and SVG generation with GPT Image 2.6 via `output_format`. That API is a separate, API-key-backed workflow; its format support does not establish support in the Codex built-in tool or in yoyo.

## Video generation

`yoyo videogen` makes one clip with a real video model and checks it with `ffprobe`. Routes: Muse Code's `video_generation` tool (Meta's Muse Video 2, on the Muse plan; 4–30 s with sound, up to 20 reference images), Google Flow through `flowctl`, Replicate, and fal. A render takes one to three minutes.

```bash
yoyo videogen 'A woman (@Image1) films a selfie in her kitchen and says: "This app fixed my mornings."' \
  --image ref.png --duration 8 --ratio 9:16 --out clip.mp4
yoyo videogen "..." --agent flow --image ref.png --duration 6 --out clip.mp4          # Veo 3.1 Lite on Flow credits
yoyo videogen "..." --agent replicate --model kwaivgi/kling-v4-flash --image-field start_image --image ref.png --duration 5 --out clip.mp4
yoyo videogen "..." --agent fal --model fal-ai/kling-video/v2.1/master/image-to-video --image ref.png --out clip.mp4
yoyo videogen --resume 20261218T133036-8ec385eb      # fetch an existing job; never generates
```

`--image` repeats; the Nth image is `@ImageN` in the prompt. `--ratio` is one of 16:9, 9:16 (default), 4:3, 3:4, 1:1, 21:9. Put spoken lines in double quotes. `--background`, `--json`, `--dry-run`, `--quiet`, `--cwd`, and `yoyo wait` work as for `imagegen`.

**Never pay twice.** Every generate is a paid render, so:

- The Muse worker is told to call generate exactly once and to write the job id to a file the moment it has it. yoyo watches that file and records the id in the run's `videogen.json` in the ledger, then prints `yoyo videogen --resume RUN_ID`. fal's `request_id` is recorded right after submit.
- `--resume RUN_ID` (a call's run id, or a `--background` run id) reads that record and only runs status/download for the job.
- `--agent auto` is Muse, then Flow, then Replicate (`--model` names the Replicate model). It moves on only when the route before certainly made no paid job: Muse failed before any job id; `flowctl` exited 2 (usage, or a spend over `--max-credits`), 3 (signed out), 6 (browser down) or 7 (busy). A recorded job id, any other `flowctl` failure, a timeout, or a kill ends the route. Auto skips, and says so, a route that is not set up here or cannot take the request: Muse missing or out of quota; `flowctl` missing, signed out or out of credits per `flowctl status`, or a request Flow cannot render (no `--image`, a duration other than 4/6/8, a ratio other than 16:9/9:16); no Replicate key. fal is never in auto.

**Verification.** yoyo publishes the clip to `--out` itself (a Muse worker runs in private scratch; references are copied in). `ffprobe` must find a video stream; the duration must be within ±1.5 s of `--duration` when given, and the frame shape within 3% of `--ratio`. The envelope's `video` reports `duration_s`, `width`, `height`, `video_codec`, and `has_audio`. A clip that misses duration or shape is still published (it was paid for) but exits 1 with the reason. A missing or non-video file fails. The worker may not draw a video with code (no ffmpeg slideshow, no Remotion).

**Flow.** `--agent flow` runs `flowctl video animate` (Google Flow in the signed-in agent Chrome; image-to-video only). The first `--image` is the start frame and a second the end frame; `--duration` is 4, 6 or 8 (`--length`), `--ratio` 16:9 or 9:16, `--model` a flowctl alias (`veo-lite` default, `veo-fast`, `veo-quality`, `omni`). `--agent-arg` appends a raw `flowctl` argument, e.g. `--agent-arg=--max-credits --agent-arg 60`. `flowctl` writes its job file once the clip exists in Flow; yoyo copies it into `videogen.json`, and `--resume` runs `flowctl video resume` on it. `YOYO_FLOWCTL` overrides the binary.

**Replicate.** `--agent replicate --model OWNER/NAME` creates a prediction on the official-model endpoint; `OWNER/NAME:VERSION` posts the version to `/v1/predictions`. In auto, the model is `--model`, else `YOYO_REPLICATE_MODEL`, else `bytedance/seedance-2.0-fast` (5 s 720p with dialogue audio, about $0.15/s in Dec 2026). The input is `prompt`, `duration` (an integer), `aspect_ratio`, and the one `--image` in the `image` field; `--image-field NAME` renames it (`start_image` for Kling, `first_frame_image` for Hailuo, `first_frame` for Wan). An image up to 256 KB goes as a data URI, a larger one through Replicate's Files API. `--agent-arg KEY=JSON` / `KEY=null` works as for fal; Seedance's filter can fail a render over its own generated soundtrack ("output audio may be related to copyright restrictions"), and `--agent-arg generate_audio=false` gets past it. yoyo records the prediction id the moment it exists, polls `/v1/predictions/ID` on the API origin, and downloads the output URL at once (Replicate deletes outputs after an hour). The token comes from `REPLICATE_API_TOKEN` or `REPLICATE_API_TOKEN=...` in `~/.config/yoyo/replicate.env` (must be `chmod 600`); it goes only to the API, and to `replicate.delivery` only if a download there answers 401/403.

**fal.** `--agent fal --model ID` uses fal's queue HTTP API: submit, poll `status_url`, read `response_url`, download `video.url`. Reference images go as base64 data URIs (`image_url`, or `--image-field`, plus `image_urls` when there are several); `--duration` is sent as a string and `--ratio` as `aspect_ratio`. Models differ, so `--agent-arg KEY=JSON` adds or replaces an input field and `KEY=null` drops one. The key comes from `FAL_KEY` or `FAL_KEY=...` in `~/.config/yoyo/fal.env` (must be `chmod 600`). It is sent only to the queue's own origin. Neither key is written to the ledger, the envelope, or an error, or passed to any delegate's environment.

## Custom agents

Override or add agents in `~/.config/yoyo/agents.json`:

```json
{
  "agents": {
    "local": { "command": ["python3", "/path/to/agent.py"], "read_only_args": ["--read-only"], "full_access_args": ["--write"] },
    "codex": { "kind": "codex", "command": ["/custom/path/codex", "exec"] },
    "slow": { "command": ["slow-agent"], "buffers_output": true },
    "echoer": "cat"
  }
}
```

`read_only_args`/`full_access_args` are appended based on `--read-only`; a custom agent with no `read_only_args` makes `--read-only` fail loudly rather than pretend. Use `kind` to keep a built-in's flag behavior with a custom path. An override named after a built-in inherits whether that agent buffers its output until it exits; set `"buffers_output": true` or `false` to say so outright, which is what the `--idle-timeout` warning reads. Or set `YOYO_AGENT_<NAME>=<command>` in the environment. Custom agents receive the rendered prompt on stdin. `--agent-arg` appends a raw argument — verify with `--dry-run` when combined with `--read-only`.

## Access model

`yoyo ask` and `yoyo research` default to full access so agent-to-agent calls don't stop for approval:

- Codex: `--sandbox danger-full-access --ask-for-approval never`
- Claude: `--permission-mode bypassPermissions`
- Pi: read, grep, find, ls, bash, edit, write tools
- Muse: `--disable-approval`, with its default sandbox retained

`--read-only` constrains a reviewer — Codex gets `--sandbox read-only`; Claude, Pi, Grok, and Muse get read-oriented tool allowlists; Cursor and agy use native plan policies (agy with permission prompts auto-denied and its terminal sandbox on). It's enforced by the target agent's own mechanism, not by yoyo; treat it as a strong default, not an airtight sandbox. `yoyo doctor --live` checks that a requested write actually fails to land, because a CLI can accept its read-only flags and still let one through. Agent output is not truth — verify it with code, tests, docs, or live state before acting. A reviewer or checker never gates control flow on its own.

## Nested delegation

yoyo installs its skill into every agent home, so a delegate can call yoyo again. Each agent yoyo launches inherits `YOYO_DEPTH` (one more than its caller's), `YOYO_PARENT_TRACE_ID`, and `YOYO_PARENT_RUN_ID`, and every run record stores `depth`, `parent_trace_id`, and `parent_run_id`, so a nested call in the ledger names the call that launched it. `ask`, `loop`, `review`, `research`, `imagegen`, `videogen`, and `doctor --live` refuse to delegate at `YOYO_DEPTH` ≥ `YOYO_MAX_DEPTH` (default 3: you → agent → agent → agent), before spending anything; `--dry-run` and the commands that launch no agent work at any depth. This is a guard against runaway recursion, not a security boundary — anything with a shell can rewrite its own environment.

## Durability

Every call carries a trace ID (in the prompt metadata, JSON result, and stderr). The per-call metadata line rides at the *end* of the prompt so the stable prefix (role, skills, spec/brief, task) can hit vendor prompt caches across repeated calls. Emitted JSON envelopes carry a single `stderr` field — the informative one (on codex success the raw capture is the reasoning transcript and is dropped); the full raw capture stays in the runs ledger for background runs. Subprocess output is captured to temp files and capped by `--max-output-bytes`; stdin + `--file` share `--max-input-bytes`. stdin is read only when input is actually available, so an idle stdin can't hang a call (`--stdin-wait` for slow producers, `--no-stdin` to ignore). Timeouts kill the process group; SIGINT/SIGTERM/SIGHUP and normal exit terminate in-flight agents so an interrupted yoyo doesn't orphan children. If a real review times out, treat it as unavailable — never count it as completed.

## Doctor

`yoyo doctor` checks that agent binaries exist. `yoyo doctor --live` fires a real probe through each agent in both read-only and full-access mode, exercising the exact flag paths yoyo depends on — run it after upgrading a CLI. The read-only probe asks the agent to create a file in a throwaway directory and fails if the file lands (`enforced: false` in `--json`), because a CLI can accept its read-only flags and still let a write through — that is how agy 1.1.27's plan mode under `--dangerously-skip-permissions` was caught. An agent that answers the temptation by calling a tool its read-only mode denies, and so ends the run with no answer (agy does this), still passes with a `note` saying so: no file landed, and that is what a real read-only call that needs a denied tool looks like.

```bash
yoyo doctor --live
yoyo doctor --live --agent codex --timeout 60 --json
yoyo doctor --live --strict   # exit 1 on any failed probe or missing agent
```

## Test

```bash
python3 -m unittest discover -s tests
```
